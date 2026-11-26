"""선 없는 PDF 표 (11/22 규모 시험). 표로 보이는 쪽은 실제 모델이 표로 정리하고, 모든 칸 값이 그 쪽 원문에 있는지 코드가 본다.
없으면 비우고 '확인 필요'. 가상 모델 경로에서는 예전처럼 한계(경고만)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))


def test_reader_marks_lineless_page(tmp_path):
    from read_fixtures import make_lineless_pdf

    from axagent.ingest.readers import read_pdf

    case = make_lineless_pdf(tmp_path / "x.pdf")
    f = read_pdf(case.path)
    assert not f.tables and f.lineless_pages and f.lineless_pages[0][0] == 1


def test_cells_not_in_page_text_are_blanked():
    from axagent.ingest import lineless as ll

    text = "원인별 거래처 수\n원인 거래처 수 회복\n배송 지연 14 5\n가격 부담 9 2\n기기 고장 7 1"
    out = ll.PageTables(tables=[ll.PageTable(columns=["원인", "거래처 수", "회복률"],
                                             rows=[["배송 지연", "14", "5"], ["가격 부담", "9", "22%"], ["기기 고장", "7", "1"]])])
    tables, warns, log = ll.tables_from_pages([(3, text)], lambda _: out)
    t = tables[0]
    assert t.source == "pdf:3쪽:선 없는 표1"
    assert t.columns == ["원인", "거래처 수", "칸3(확인 필요)"]                  # '회복률'은 원문에 없음
    assert t.rows[1] == ["가격 부담", "9", ""]                                   # '22%'는 원문에 없어 비움
    assert log[0]["blanked"] == 2 and "확인 필요" in warns[0]


def test_virtual_path_keeps_limit_and_does_not_call_model(tmp_path):
    from read_fixtures import make_lineless_pdf

    from axagent.llm import LLM
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    make_lineless_pdf(tmp_path / "회의자료.pdf")
    (tmp_path / "응답.csv").write_text("고객코드,고객유형,회차,문항ID,응답,응답일시\nK-1,키오스크와 사진관,1,Q1,3,2026-01-05 10:00\n",
                                      encoding="utf-8")
    prov = demo_provider()
    store = Store(tmp_path / "d.sqlite")
    runner = Runner(store, LLM(prov, db_path=tmp_path / "d.sqlite", cache=False), registry())
    rid = runner.start("survey", {"inputs": [str(tmp_path / "회의자료.pdf"), str(tmp_path / "응답.csv")],
                                  "llm_mapping": False, "llm_provider": DEMO, "raw_dir": str(tmp_path / "raw")})
    runner.run(rid)
    assert not any(c["schema"] == "PageTables" for c in prov.calls)
    assert any("표를 찾지 못함" in w for w in store.get(rid, "ingest_warnings"))
    assert store.get(rid, "lineless_tables") == {}
