"""설문 내보내기와 현장 응답 (11/20). 승인 ① 뒤 엑셀과 CSV, 현장 응답 화면, QR."""

from __future__ import annotations

import csv
import importlib.util
import io
from pathlib import Path

import pytest

from axagent.decide import survey_export as sx
from axagent.ingest import field
from axagent.ui import qr

K, B, P = "키오스크와 사진관", "기업과 제휴처", "개인 고객"
QS = [
    {"qid": "Q1", "survey": "거래처 설문", "text": "회사 문항 Q1", "qtype": "척도", "options": [], "source": "회사 핵심 문항",
     "status": "포함"},
    {"qid": "N1", "survey": "거래처 설문", "text": "행복사진관가상 사장님, 최근 행사 수요가 줄었습니까? 010-1234-5678",
     "qtype": "객관식", "options": ["있었음", "없었음"], "source": "가설", "material": "H1", "status": "포함"},
    {"qid": "Q9", "survey": "거래처 설문", "text": "더 하실 말씀", "qtype": "짧은 주관식", "options": [], "source": "회사 핵심 문항",
     "status": "포함"},
    {"qid": "DS03", "survey": "개인 고객 설문", "text": "찍은 사진은 주로 어디에 두시나요?", "qtype": "객관식",
     "options": ["다이어리", "앨범"], "source": "사진 보관 위치", "status": "포함"},
    {"qid": "N9", "survey": "거래처 설문", "text": "시간 상한으로 뺀 문항", "qtype": "객관식", "options": ["예", "아니오"],
     "source": "반복된 원인", "status": "응답 시간 상한으로 뺌"},
]


def test_export_columns_rules_and_no_personal_info():
    rows, notes = sx.export_rows(QS, "R1", names=["행복사진관가상"])
    assert list(rows[0]) == list(sx.EXPORT_COLS)
    assert [r["문항 번호"] for r in rows] == ["Q1", "N1", "Q9", "DS03"]            # 뺀 문항은 내보내지 않음
    by = {r["문항 번호"]: r for r in rows}
    assert by["Q1"]["선택지"] == "1 / 2 / 3 / 4 / 5" and by["Q1"]["필수 여부"] == "예"
    assert by["Q9"]["필수 여부"] == "아니오" and by["N1"]["출처"] == "가설 H1"
    assert by["Q1"]["설문 ID"] == "SV-R1-B2B" and by["DS03"]["설문 ID"] == "SV-R1-B2C"
    assert by["Q1"]["대상 고객 유형"] == f"{B}; {K}" and by["DS03"]["대상 고객 유형"] == P
    text = sx.to_csv(rows)
    assert "행복사진관가상" not in text and "010-1234-5678" not in text and "[이름]" in text and "[전화번호]" in text
    assert notes and "N1" in notes[0]
    from openpyxl import load_workbook

    ws = load_workbook(io.BytesIO(sx.to_xlsx(rows))).active
    assert [c.value for c in ws[1]] == list(sx.EXPORT_COLS) and ws.max_row == 5


def test_access_keys_only_for_accounts_and_consenting_personal():
    customers = [{"customer_code": "S-1", "customer_type": K}, {"customer_code": "B-1", "customer_type": B},
                 {"customer_code": "P-1", "customer_type": P}, {"customer_code": "P-2", "customer_type": P},
                 {"customer_code": "P-3", "customer_type": P}]
    consent = [{"customer_code": "P-1", "consent": True}, {"customer_code": "P-2", "consent": False}]
    acc = field.make_access(customers, consent)
    assert sorted(v["code"] for v in acc["keys"].values()) == ["B-1", "P-1", "S-1"]
    k = next(k for k, v in acc["keys"].items() if v["code"] == "S-1")
    u = field.url("http://127.0.0.1:8502", "R1", key=k, route=field.QR)
    assert "S-1" not in u and f"k={k}" in u and "via=qr" in u
    assert field.next_round(["1", "2"]) == "3" and field.next_round(["봄"]) == "봄 다음"


def test_rows_use_response_table_fields_with_route_and_reingest():
    qs = field.questions_for(K, QS)
    assert [q["qid"] for q in qs] == ["Q1", "N1", "Q9"]
    assert field.missing(qs, {"Q1": "4"}) == ["N1"]                                   # 주관식은 선택
    rows = field.build_rows("S-1", K, "3", qs, {"Q1": "4", "N1": "없었음"}, field.FIELD, started=100.0, finished=160.0)
    assert [(r["question_id"], r["channel"], r["route"], r["duration_sec"]) for r in rows] == [
        ("Q1", "방문", "현장", 60.0), ("N1", "방문", "현장", 60.0)]
    with pytest.raises(ValueError):
        field.build_rows("S-1", K, "3", qs, {"Q1": "4"}, "우편", started=0)
    text = field.to_csv(rows)
    head = next(csv.reader(io.StringIO(text)))
    assert head[:6] == ["고객코드", "고객유형", "회차", "채널", "문항ID", "응답"] and head[-2:] == ["응답 경로", "선택지 순서"]
    # 다음 회차에 그대로 읽힌다: 규칙 매핑이 채널과 응답 경로를 따로 짝짓는다
    from axagent.ingest.mapping import name_score
    from axagent.ingest.standard import RESPONSES

    best = {c: max(RESPONSES.fields, key=lambda f: name_score(c, f)).name for c in head}
    assert best["채널"] == "channel" and best["응답 경로"] == "route" and best["응답"] == "answer"


def test_qr_matrix_structure_and_limits():
    m = qr.matrix("http://127.0.0.1:8502/?r=1120-152755-cc59&k=nsAOQbPVhiot&via=qr")
    n = len(m)
    assert n == 37 and all(len(r) == n for r in m)                                   # 버전 5
    for x0, y0 in ((0, 0), (n - 7, 0), (0, n - 7)):                                   # 위치 찾기 무늬
        assert all(m[y0][x0 + i] and m[y0 + 6][x0 + i] and m[y0 + i][x0] and m[y0 + i][x0 + 6] for i in range(7))
        assert all(m[y0 + 2 + i][x0 + 2 + j] for i in range(3) for j in range(3))
        assert not m[y0 + 1][x0 + 1]
    assert [m[6][i] for i in range(8, n - 8)] == [i % 2 == 0 for i in range(8, n - 8)]   # 타이밍 무늬
    assert m[n - 8][8]                                                               # 늘 검은 칸
    assert len(qr.matrix("a" * 200)) == 57                                           # 버전 10
    with pytest.raises(ValueError):
        qr.matrix("a" * 300)
    assert qr.png("hi")[:8] == b"\x89PNG\r\n\x1a\n" and qr.svg("hi").startswith("<svg")


# --------------------------------------------------------------------------- 파이프라인과 화면


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("field")
    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = {m[0]: m for m in mod.seed(tmp / "d.sqlite", tmp / "demo")}
    return tmp, made["G"][1]


def test_after_approval_one_files_and_access_are_ready(seeded):
    from pathlib import Path

    from axagent.state import Store

    tmp, rid = seeded
    store = Store(tmp / "d.sqlite")
    assert store.get_run(rid)["status"] == "done"
    exp = store.get(rid, "survey_export")
    assert exp["round"] == "3" and exp["rows"] and all(Path(f).exists() for f in exp["files"])
    text = Path(exp["files"][1]).read_text(encoding="utf-8-sig")
    assert "김가상" not in text and "행복사진관가상" not in text and "010-" not in text
    acc = store.get(rid, "field_access")
    assert len(acc["keys"]) == 8                                                      # 거래처 5곳 + 동의 개인 고객 3명


def _respond(tmp, monkeypatch, **params):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("AX_DB_PATH", str(tmp / "d.sqlite"))
    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "src/axagent/ui/respond.py"), default_timeout=30)
    for k, v in params.items():
        at.query_params[k] = v
    return at.run()


def test_respond_qr_saves_rows_and_wrong_key_shows_nothing(seeded, monkeypatch):
    from axagent.state import Store

    tmp, rid = seeded
    store = Store(tmp / "d.sqlite")
    acc = store.get(rid, "field_access")
    key = next(k for k, v in acc["keys"].items() if v["code"] == "S-103")
    at = _respond(tmp, monkeypatch, r=rid, k="nope", via="qr")
    assert at.error and not at.radio
    at = _respond(tmp, monkeypatch, r=rid, k=key, via="qr")
    assert not at.exception and at.title[0].value == "인스탁스 고객 설문"
    assert "S-103" not in " ".join(m.value for m in list(at.markdown) + list(at.caption))   # 화면에 코드나 이름 없음
    for r in at.radio:
        r.set_value(r.options[0])
    at.button[0].click().run()
    assert not at.exception and at.success
    rows = [r for r in field.all_rows(store, rid) if r["customer_code"] == "S-103"]
    assert rows and {r["route"] for r in rows} == {"QR"} and {r["channel"] for r in rows} == {"링크"}
    assert {r["round"] for r in rows} == {"3"} and {r["customer_type"] for r in rows} == {K}


def test_respond_field_mode_lets_rep_pick_account(seeded, monkeypatch):
    from axagent.state import Store

    tmp, rid = seeded
    store = Store(tmp / "d.sqlite")
    acc = store.get(rid, "field_access")
    at = _respond(tmp, monkeypatch, r=rid, f=acc["field_key"])
    assert not at.exception and at.title[0].value == "현장 설문 (담당자 진행)"
    box = at.selectbox(key="field_account")
    assert any("가상웨딩홀" in o for o in box.options)                               # 담당자 화면이라 상호가 보임
    box.set_value(("B-201", B))
    at.text_input(key="field_by").input("김영업")
    radios = list(at.radio)
    other_q = next((r for r in radios if any(o.startswith("기타") for o in r.options)), None)
    for r in radios:
        r.set_value(r.options[0])
    if other_q is not None:                      # 기타를 고르고 글을 비우면 다시 묻는다
        other_q.set_value(next(o for o in other_q.options if o.startswith("기타")))
        at.button[0].click().run()
        assert any("내용을 적어 주세요" in w.value for w in at.warning)
        assert not [r for r in field.all_rows(store, rid) if r["customer_code"] == "B-201"]
        qid = other_q.key.split(":", 1)[1]
        at.text_input(key=f"o:{qid}").input("행사장 냉방이 약해 필름이 상함")
    at.button[0].click().run()
    rows = [r for r in field.all_rows(store, rid) if r["customer_code"] == "B-201"]
    assert rows and {r["route"] for r in rows} == {"현장"} and {r["channel"] for r in rows} == {"방문"}
    if other_q is not None:
        assert any(r["answer"] == "기타(직접 작성): 행사장 냉방이 약해 필름이 상함" for r in rows)


def test_field_page_shows_qr_and_downloads(seeded, monkeypatch):
    from streamlit.testing.v1 import AppTest

    tmp, rid = seeded
    monkeypatch.setenv("AX_DB_PATH", str(tmp / "d.sqlite"))

    def page():
        from axagent.ui import field_page

        field_page.render()

    at = AppTest.from_function(page, default_timeout=30)
    at.session_state["run_id"] = rid                     # 머리 줄에서 고른 실행(화면을 옮겨도 유지)
    at.run()
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "시연용 QR" in text and "현장 (담당자 태블릿)" in text
    assert any("via=qr" in c.value for c in at.code)
