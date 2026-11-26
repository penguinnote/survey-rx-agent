"""37부 1부분: 본선 측정 도구. 35부 리허설 자료(낯선 형식)로 가상 모델 실행부터 코딩 시트 왕복, 측정 표까지 끝까지 돈다.
실제 모델 호출 없음."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


@pytest.fixture(scope="module")
def rehearsal(tmp_path_factory, monkeypatch_module):
    pytest.importorskip("playwright", reason="리허설 자료의 PDF를 만드는 playwright가 없는 환경(새 clone 기본 설치)")
    import rehearsal_data
    import rehearsal_run

    out = tmp_path_factory.mktemp("reh")
    monkeypatch_module.setenv("AX_COMPANY_DIR", str(out / "company"))
    for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch_module.delenv(k, raising=False)
    rehearsal_data.make(out)
    r = rehearsal_run.run(out, real=False, budget=1.0, tag="fake")
    assert r["status"] == "done", r
    from axagent.state import Store

    return Store(Path(r["db"])), r["run"], out


@pytest.fixture(scope="module")
def monkeypatch_module():
    mp = pytest.MonkeyPatch()
    yield mp
    mp.undo()


def _fill(path: Path, key: dict, wrong_every: int = 5) -> None:
    """가상 답: 다섯 건마다 하나는 다른 코드(또는 없음), 나머지는 모델 코드 그대로. 처방 확정은 셋마다 하나 반대."""
    from openpyxl import load_workbook

    from axagent.review import finals

    wb = load_workbook(path)
    ws = wb[finals.SHEET_CAUSE]
    by = {r["no"]: r for r in key["rows"]}
    for row in ws.iter_rows(min_row=2):
        k = by[int(row[0].value)]
        codes = list(k["model"])
        if k["no"] % wrong_every == 0:
            codes = ["C99"] if codes else ["C02"]
        row[5].value = ";".join(codes) if codes else "없음"
    if finals.SHEET_RX in wb.sheetnames:
        rx = {r["no"]: r for r in key["rx_rows"]}
        for row in wb[finals.SHEET_RX].iter_rows(min_row=2):
            k = rx[int(row[0].value)]
            yes = k["code_confirm"] if k["no"] % 3 else not k["code_confirm"]
            row[5].value = finals.RX_YES if yes else finals.RX_NO
    wb.save(path)


def test_round_trip_and_metrics(rehearsal):
    from openpyxl import load_workbook

    from axagent.review import finals

    store, rid, out = rehearsal
    sheet = out / "sheet.xlsx"
    key = finals.export_sheet(store, rid, sheet)
    assert key["n"] == 40 and len(key["rx_rows"]) == 20
    # 모델 코드는 시트에 없다
    wb = load_workbook(sheet)
    ws = wb[finals.SHEET_CAUSE]
    assert [c.value for c in ws[1]] == list(finals.CAUSE_HEAD)
    assert all(row[5].value in (None, "") for row in ws.iter_rows(min_row=2))
    assert "모델" not in "".join(str(c.value or "") for row in ws.iter_rows() for c in row[:5])
    # 층화: 첫 코드 층이 여러 개
    assert len({s.split(" · ")[0] for s in key["strata"]}) >= 3
    # 같은 실행이면 같은 표본
    again = finals.export_sheet(store, rid, out / "sheet2.xlsx")
    assert [r["item_id"] for r in again["rows"]] == [r["item_id"] for r in key["rows"]]
    _fill(sheet, key)
    res = finals.import_sheet(store, rid, sheet)
    ca = res["cause"]
    assert res["filled"] == 40 and not res["bad"]
    assert ca["same"] == 40 - 8 and abs(ca["value"] - 0.8) < 1e-9
    assert ca["kappa"] is not None and 0 < ca["kappa"] < 1
    assert any(x["human_only"] for x in ca["by_code"])
    m = finals.write(store, rid, out / "본선_측정.md")
    txt = (out / "본선_측정.md").read_text(encoding="utf-8")
    j = json.loads((out / "본선_측정.json").read_text(encoding="utf-8"))
    assert j["run_id"] == rid and "80%(40건 중 32건)" in txt
    assert m["results"]["rx_confirm"]["n"] == 20
    assert "지키는 이익(6개월, 이익 보기)" in txt and "유지 가치 스위치 꺼짐" in txt
    assert m["business"]["protect"]["lo"] <= m["business"]["protect"]["mid"] <= m["business"]["protect"]["hi"]
    assert finals.NEED_ANSWER in txt                     # 지금 방식 시간이 비어 있음
    assert m["business"]["cost"]["total"] > 0
    assert "판정 기준 파일" in txt and "실행 시각" in txt
    assert m["results"]["files"]["files"] == 8


def test_bad_rows_are_reported(rehearsal):
    from openpyxl import load_workbook

    from axagent.review import finals

    store, rid, out = rehearsal
    sheet = out / "bad.xlsx"
    key = finals.export_sheet(store, rid, sheet, n=10, n_rx=0)
    wb = load_workbook(sheet)
    ws = wb[finals.SHEET_CAUSE]
    vals = ["C01", "X77", "없음;C01", "", "c03, c05"] + ["없음"] * 5
    for row, v in zip(ws.iter_rows(min_row=2), vals):
        row[5].value = v
    wb.save(sheet)
    res = finals.import_sheet(store, rid, sheet)
    assert res["filled"] == 7 and res["empty"] == 1 and len(res["bad"]) == 2
    assert any("X77" in b for b in res["bad"])
    assert finals.rx_confirm(res)["value"] is None              # 판정 시트를 만들지 않음 → 셀 수 없음
    assert key["n"] == 10


def test_auc_needs_both_classes(rehearsal):
    from axagent.review import finals

    store, rid, _ = rehearsal
    a = finals.hidden_auc(store, rid)
    assert (a["value"] is None and a["status"] == finals.NA and a["why"]) or 0 <= a["value"] <= 1


def test_kappa_and_strata():
    from axagent.review import finals

    assert finals.kappa(["a", "b", "a", "b"], ["a", "b", "a", "b"]) == 1.0
    assert finals.kappa(["a", "a"], ["a", "a"]) is None
    items = [{"g": "x"}] * 90 + [{"g": "y"}] * 9 + [{"g": "z"}]
    pick = finals.stratified(items, 10, lambda i: i["g"], "s")
    from collections import Counter

    c = Counter(i["g"] for i in pick)
    assert len(pick) == 10 and c["z"] == 1 and c["y"] >= 1


def test_criteria_template_parses():
    from axagent.review import finals

    c = finals.criteria()
    names = {"사람 시간", "지키는 이익", "처방 비용 배수", "모델 비용", "원인 코드 일치율",
             "숨은 문제 찾기", "처방 확정 정확도", "사람 확인 일치율", "파일 읽기"}
    assert names == set(c)
    assert all(c[n] for n in names), "본선 전에 기준 칸을 모두 채운다"


def test_cli_wired():
    from axagent import cli

    src = Path(cli.__file__).read_text(encoding="utf-8")
    assert '"finals-metrics"' in src and '"coding-sheet"' in src
