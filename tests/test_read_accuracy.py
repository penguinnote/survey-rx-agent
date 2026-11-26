"""파일 읽기 정확도 (11/21 다). 내용을 미리 아는 기준 파일(tests/read_fixtures.py)을 읽어 정답과 칸 단위, 글자 단위로 비교한다.
문서 상태 판정, 승인 카드 읽기 요약, 한글 NFC, 중복 처리도 본다. 실제 회사 자료와 실제 API는 쓰지 않는다."""

from __future__ import annotations

import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import read_accuracy as ra  # noqa: E402
from read_fixtures import build_all  # noqa: E402


def test_every_reference_file_reads_as_expected(tmp_path):
    res = ra.run(tmp_path)
    for r in res:
        if "public" in r:                                  # 공개 HWP: 정답 없음. 읽히기만 하면 됨
            assert r["judge"]["status"] in ("정상", "오류")
            continue
        c, m, j = r["case"], r["cmp"], r["judge"]
        assert j["status"] == c.status, (c.name, j)
        assert r["hash_ok"], c.name                         # 원본 보관본 해시 = 원본 해시
        assert not r["missing_warn"], (c.name, r["missing_warn"], r["warnings"])
        if m["cells"]:
            assert m["ok"] + m["loss"] == m["cells"], (c.name, m["wrong"])     # 틀린 칸은 경고로 알리는 한계뿐
        if c.status == "정상" and c.text:
            assert m["text_rate"] == 1.0, (c.name, m["wrong"])


def test_xlsx_dates_merges_hidden_sheet_and_unsaved_formula(tmp_path):
    from axagent.ingest.readers import read_any

    case = build_all(tmp_path)[0]
    f = read_any(case.path)
    resp = next(t for t in f.tables if t.source == "sheet:응답")
    assert resp.rows[0][:2] == ["A-001", "2026-01-05"] and resp.rows[1][:2] == ["A-001", "2026-01-06"]
    assert resp.rows[0][5] == "240000" and resp.rows[1][5] == ""          # 저장된 수식 값은 읽고, 없는 값은 빈칸
    w = " ".join(f.warnings)
    assert "숨긴 시트: 메모" in w and "값이 저장되지 않은 수식 1칸" in w and "병합된 칸 1곳" in w and "빈 시트" in w
    assert f.sheets == 4


def test_status_judgement_uses_threshold_from_settings():
    from axagent.ingest.readers import LoadedFile, judge
    from axagent.refdata import K, load_refdata

    assert load_refdata().th.int(K.DOC_MIN_CHARS) == 50
    f = LoadedFile(Path("a.pdf"), "pdf", text="가" * 80, pages=2)
    assert judge(f, min_chars_per_page=50)["status"] == "적게 뽑힘" and judge(f, min_chars_per_page=30)["status"] == "정상"
    assert judge(LoadedFile(Path("b.pdf"), "pdf", pages=1))["status"] == "글자 없음"
    assert judge(None, "깨짐")["status"] == "오류"


def _run_ingest(tmp_path, files, extra=None):
    from axagent.llm import LLM
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    db = tmp_path / "d.sqlite"
    store = Store(db)
    runner = Runner(store, LLM(demo_provider(), db_path=db, cache=False), registry())
    rid = runner.start("survey", {"inputs": [str(f) for f in files], "llm_mapping": False, "llm_provider": DEMO,
                                  "raw_dir": str(tmp_path / "raw"), "synthetic": True, **(extra or {})})
    runner.run(rid)
    return store, rid


def test_card_shows_read_summary_and_nfc_names(tmp_path):
    from axagent.review.cards import ApprovalCard, card_key

    cases = {unicodedata.normalize("NFC", c.name): c for c in build_all(tmp_path / "fx")}
    files = [cases[n].path for n in ("설문결과.xlsx", "스캔본.pdf", "깨진파일.xlsx", "맥에서_보낸_응답.csv", "응답_cp949.csv")]
    store, rid = _run_ingest(tmp_path, files)
    info = store.get(rid, "read_info")
    assert "맥에서_보낸_응답.csv" in info and all(unicodedata.is_normalized("NFC", k) for k in info)
    assert info["스캔본.pdf"]["status"] == "글자 없음" and info["깨진파일.xlsx"]["status"] == "오류"
    assert info["설문결과.xlsx"]["sheets"] == 4 and info["설문결과.xlsx"]["n_warnings"] == 4
    card = ApprovalCard.model_validate(store.get(rid, card_key("map")))
    top = card.judgments[0]
    assert top.key == "파일 읽기 요약" and top.needs_check
    ev = {e.label: e.value for e in top.evidence}
    assert ev["설문결과.xlsx"].startswith("정상 · 행 7 · 열 6 · 시트 4") and "경고 4" in ev["설문결과.xlsx"]
    assert ev["스캔본.pdf"].startswith("글자 없음") and ev["깨진파일.xlsx"].startswith("오류")


def test_same_document_twice_is_read_once(tmp_path):
    import shutil

    cases = build_all(tmp_path / "fx")
    a = next(c for c in cases if c.name == "응답_utf8.csv").path
    b = tmp_path / "응답_사본.csv"
    shutil.copy(a, b)
    store, rid = _run_ingest(tmp_path, [a, b])
    assert len(store.get(rid, "raw_tables")) == 1
    assert store.get(rid, "ingest_skipped") == [{"file": "응답_사본.csv", "why": "내용이 응답_utf8.csv와 완전히 같아 한 번만 읽음"}]


def test_resubmission_with_different_answer_is_counted_not_merged():
    from axagent.ingest.responses import prepare_responses

    base = {"customer_code": "A-001", "customer_type": "기업과 제휴처", "round": "1차", "channel": "링크"}
    rows = [{**base, "question_id": "Q1", "answer": "4", "responded_at": "2026-01-05 10:00", "_row": 1},
            {**base, "question_id": "Q1", "answer": "4", "responded_at": "2026-01-05 10:00", "_row": 2},     # 완전히 같음
            {**base, "question_id": "Q2", "answer": "2", "responded_at": "2026-01-05 10:00", "_row": 3},
            {**base, "question_id": "Q2", "answer": "5", "responded_at": "2026-01-06 09:00", "_row": 4}]     # 숫자만 다름
    res = prepare_responses(rows)
    rd = res.rounds[0]
    assert rd.stats["duplicates"] == 1 and rd.stats["conflicts"] == 1
    assert rd.stats["conflict_examples"][0] | {"submission_id": None} == {"submission_id": None, "question_id": "Q2",
                                                                         "dropped": "2", "kept": "5"}
    assert sorted((r["question_id"], r["answer"]) for r in rd.rows) == [("Q1", "4"), ("Q2", "5")]
    assert any("다른 답을 낸 행 1개" in n and "합치지 않고" in n for n in res.notes)


def test_knowledge_items_merge_only_exact_duplicates():
    from axagent.knowledge.extract import CASE, KnowledgeItem, merge_exact

    def it(i, file, summary, quote):
        return KnowledgeItem(id=f"K-{i:03d}", kind=CASE, quote=quote, quote_ok=True, source={"file": file, "chunk": f"D{i}"},
                             date="2025-10-01", data={"summary": summary, "cause_codes": ["C03"], "result": "성공"})

    items = [it(1, "a.hwp", "배송 지연 거래처에 일정 안내", "배송 일정을 미리 알렸다"),
             it(2, "b.docx", "배송 지연  거래처에 일정 안내", "배송 일정을 미리  알렸다"),          # 띄어쓰기만 다름: 합침
             it(3, "c.pdf", "할인 14% 제안", "14% 할인을 제안했다"),
             it(4, "d.pdf", "할인 15% 제안", "15% 할인을 제안했다")]                            # 숫자만 다름: 합치지 않음
    out, merged = merge_exact(items)
    assert merged == 1 and [x.id for x in out] == ["K-001", "K-003", "K-004"]
    assert out[0].source["also"][0]["file"] == "b.docx" and any("하나로 합침" in f for f in out[0].flags)
    assert any("숫자만 다른 항목이 있음(합치지 않음): K-004" in f for f in out[1].flags)
