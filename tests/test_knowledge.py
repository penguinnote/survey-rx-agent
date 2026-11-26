import importlib.util
import re
from datetime import date
from pathlib import Path

import pytest

from axagent.ingest.readers import read_any
from axagent.knowledge.extract import (
    CASE,
    CHECK,
    DEFAULT_OUT,
    EVAL_OUT,
    INCLUDED,
    PERIOD_CHECK,
    ExtractChunk,
    apply_overrides,
    assign_period,
    doc_date,
    extract,
    library,
    period_of_text,
    split_chunks,
    split_holdout,
    system_prompt,
)
from axagent.refdata import load_refdata

ROOT = Path(__file__).resolve().parents[1]
REF = load_refdata()
BOOK = {c.code_id for c in REF.cause_codes}
ACTS = {a.action_id for a in REF.actions}
EVAL = date(2026, 3, 2)


def _fake_docs():
    spec = importlib.util.spec_from_file_location("fake_docs", ROOT / "scripts" / "fake_docs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


TAG = re.compile(r'<data id="([^"]+)"[^>]*>(.*?)</data>', re.S)
# 조각 글의 낱말 → 사례 (원인, 액션, 결과, 날짜, 인용). 가짜 모델의 답
FAKE = [
    ("S-101", dict(cause_codes=["C10"], action_ids=["A11"], result="성공", date_text="2025년 11월 10일",
                   quote="발주 주기를 2주에서 1주로 조정")),
    ("S-102", dict(cause_codes=["C12"], action_ids=["A16"], result="실패", date_text="2025년 12월 5일",
                   quote="대형 인화 상품을 매장 앞에 진열")),
    ("B-201", dict(cause_codes=["C07"], action_ids=["A08"], result="성공", date_text="2026년 3월 15일",
                   quote="행사 규모별 필름 수량 안내")),
    ("S-103", dict(cause_codes=["C11"], action_ids=["A99"], result="성공", date_text="2025.10.03",
                   quote="수리 기사 방문 주기를 월 1회로 정기화")),
    ("B-202", dict(cause_codes=["C14"], action_ids=["A19"], result="성공", date_text="", quote="담당자 직통 연락망 안내")),
    ("필름 값", dict(cause_codes=["C03", "C42"], action_ids=["A03"], result="모름", date_text="2025년 9월 1일",
                    quote="기한 있는 필름 쿠폰 발송 검토")),
]


def fake_model(bad_quote_once=False):
    calls = []

    def respond(system, user, schema=None):
        calls.append(user)
        sid, text = TAG.search(user).groups()
        cases = []
        for kw, c in FAKE:
            if kw in text:
                q = c["quote"]
                if bad_quote_once and kw == "S-101" and not user.startswith("다시 묻는"):
                    q = "발주 주기를 바꿈"                       # 원문에 없는 인용
                cases.append({"summary": f"{kw} 사례", "customer_type": "", "new_action": "", "result_detail": "",
                              **{k: v for k, v in c.items() if k != "quote"}, "quote": q})
        questions = [{"text": ln.strip(), "qtype": "주관식", "target_type": "거래처", "quote": ln.strip()}
                     for ln in text.splitlines() if re.match(r"\d\. .+\?", ln.strip())]
        style = [{"kind": "거래처 설문", "text": q["text"], "quote": q["quote"]} for q in questions[:1]]
        return {"cases": cases, "questions": questions, "style_sentences": style, "note": ""}

    return respond, calls


def chunks_of(tmp_path, eval_start=EVAL):
    files = _fake_docs().write_m11_docs(tmp_path / "docs")
    out, dates = [], {}
    for i, f in enumerate(files, start=1):
        lf = read_any(f)
        name = Path(f).name
        dates[name] = doc_date(lf.text, name)
        cs = split_chunks(name, lf.text, i, period_of=lambda b, d=dates[name]: period_of_text(b, d, eval_start))
        for c in cs:
            c.masked = c.text
        out += cs
    assign_period(out, dates, eval_start)
    return out, dates


def run_extract(chunks, respond, **kw):
    def call(system, user):
        return ExtractChunk.model_validate(respond(system, user))

    return extract(chunks, call=call, system=system_prompt(REF.cause_codes, REF.actions), codebook=BOOK,
                   action_ids=ACTS, eval_start=kw.pop("eval_start", EVAL), **kw)


# --------------------------------------------------------------------------- 날짜


@pytest.mark.parametrize("text,file,want", [
    ("가상 기록\n작성일: 2026년 1월 20일\n본문 2025년 5월 1일", "", date(2026, 1, 20)),
    ("보고서 2025-11-03\n본문", "", date(2025, 11, 3)),                 # 제목 줄의 날짜
    ("영업 사례집\n■ 고장\n2025.10.03 사례", "", None),                 # 본문 속 사례 날짜는 문서 날짜가 아님
    ("사례집\n본문", "사례집_20251201.docx", date(2025, 12, 1)),        # 파일 이름
])
def test_doc_date(text, file, want):
    assert doc_date(text, file) == want


def test_sections_with_different_periods_are_not_merged(tmp_path):
    chunks, dates = chunks_of(tmp_path)
    consult = [c for c in chunks if c.file == "컨설팅기록.hwpx"]
    assert [c.period for c in consult] == [INCLUDED, EVAL_OUT]           # 학습 기간 절은 남고 평가 기간 절만 빠진다
    assert "S-101" in consult[0].text and "B-201" in consult[1].text
    book = {c.text.split("\n")[0]: c for c in chunks if c.file == "영업사례집.docx"}
    assert book["■ 본사 지원 불만"].period == PERIOD_CHECK                # 날짜도 문서 날짜도 없음
    assert all(len(c.text.strip()) >= 30 for c in chunks)                # 제목 한 줄 조각은 버림
    q = next(c for c in chunks if c.file == "거래처설문지.docx")
    assert q.period == INCLUDED and q.date == date(2025, 12, 1)


def test_undated_chunk_takes_doc_date_and_late_doc_excludes_it():
    d_late, d_early = date(2026, 4, 1), date(2025, 12, 1)
    assert period_of_text("날짜 없는 절", d_late, EVAL) == EVAL_OUT
    assert period_of_text("날짜 없는 절", d_early, EVAL) == INCLUDED
    assert period_of_text("날짜 없는 절", None, EVAL) == PERIOD_CHECK
    assert period_of_text("날짜 없는 절", None, None) == INCLUDED       # 회차 하나면 기간으로 자르지 않는다


# --------------------------------------------------------------------------- 추출과 검사


def test_eval_period_is_not_used_for_extraction(tmp_path):
    """평가 기간 자료가 추출에 쓰이지 않는다. (S15)"""
    chunks, _ = chunks_of(tmp_path)
    respond, calls = fake_model()
    res = run_extract(chunks, respond)
    assert not any("B-201" in u for u in calls)                           # 평가 기간 조각은 부르지 않는다
    assert not any(it.data.get("summary", "").startswith("B-201") for it in res.items)
    assert res.stats["eval_chunks"] == 1


def test_statuses_codes_and_new_actions(tmp_path):
    chunks, _ = chunks_of(tmp_path)
    respond, _ = fake_model()
    res = run_extract(chunks, respond)
    by = {it.data.get("summary", "")[:5]: it for it in res.items if it.kind == CASE}
    assert by["S-101"].status == INCLUDED and by["S-101"].data["action_ids"] == ["A11"]
    assert by["B-202"].status == DEFAULT_OUT and "기본으로 뺌" in " ".join(by["B-202"].flags)
    s103 = by["S-103"]
    assert s103.data["action_ids"] == [] and s103.data["new_action"] == "A99" and "새 액션 후보" in s103.flags
    film = next(it for it in res.items if it.kind == CASE and "필름" in it.data["summary"])
    assert film.data["cause_codes"] == ["C03"] and film.status == INCLUDED     # 코드북에 없는 C42는 뺌
    assert by["S-101"].source["file"] == "컨설팅기록.hwpx" and by["S-101"].source["chunk"] == "D1-C1"
    qs = [it for it in res.items if it.kind == "문항"]
    assert len(qs) == 3 and all(it.status == INCLUDED and it.quote_ok for it in qs)


def test_bad_quote_is_asked_again(tmp_path):
    chunks, _ = chunks_of(tmp_path)
    respond, calls = fake_model(bad_quote_once=True)
    res = run_extract(chunks, respond)
    assert res.stats["retried_chunks"] == 1 and any(u.startswith("다시 묻는 조각") for u in calls)
    s101 = next(it for it in res.items if it.data.get("summary", "").startswith("S-101"))
    assert s101.quote_ok and s101.status == INCLUDED


def test_rerun_uses_saved_results(tmp_path):
    """다시 실행하면 저장된 결과를 쓴다."""
    chunks, _ = chunks_of(tmp_path)
    respond, calls = fake_model()
    first = run_extract(chunks, respond)
    n = len(calls)
    again = run_extract(chunks, respond, cached=first.raw)
    assert len(calls) == n and again.stats["reused_chunks"] > 0
    assert [it.model_dump() for it in again.items] == [it.model_dump() for it in first.items]
    run_extract(chunks, respond, cached=first.raw, feedback="S-102 결과를 다시 봐 주세요")
    assert len(calls) > n and "검토 의견(반영할 것): S-102" in calls[-1]


def test_single_round_holdout_and_library(tmp_path):
    chunks, _ = chunks_of(tmp_path, eval_start=None)
    respond, _ = fake_model()
    res = run_extract(chunks, respond, eval_start=None)
    result_cases = [it for it in res.items if it.kind == CASE and it.data["result"] in ("성공", "실패")]
    assert len(result_cases) == 5 and all(it.status == INCLUDED for it in result_cases)   # 회차 하나면 날짜로 빼지 않음
    split_holdout(res.items, 0.2, seed="r1")
    held = [it for it in res.items if it.holdout]
    assert len(held) == 1
    lib = library(res.items, REF.actions)
    assert held[0].id not in {c["id"] for c in lib["cases"]} and lib["holdout"][0]["id"] == held[0].id
    assert lib["default_templates"] and all(isinstance(v, list) for v in lib["default_templates"].values())


def test_overrides_include_default_out_but_not_eval(tmp_path):
    chunks, _ = chunks_of(tmp_path)
    respond, _ = fake_model()
    res = run_extract(chunks, respond)
    b202 = next(it for it in res.items if it.data.get("summary", "").startswith("B-202"))
    assert apply_overrides(res.items, {b202.id: "포함"}) == [] and b202.status == INCLUDED
    res.items[0].status = EVAL_OUT
    errors = apply_overrides(res.items, {res.items[0].id: "포함", "K-999": "제외", b202.id: "모름"})
    assert len(errors) == 3
    lib = library(res.items, REF.actions)
    assert b202.id in {c["id"] for c in lib["cases"]}


# --------------------------------------------------------------------------- 파이프라인


def test_pipeline_knowledge_step_waits_for_sales_and_builds_library(tmp_path):
    from test_review import _demo_seed

    from axagent.llm import LLM, FakeProvider
    from axagent.llm.demo import _code
    from axagent.pipelines import registry
    from axagent.review import roles
    from axagent.review.cards import ApprovalCard, card_key
    from axagent.state import Runner, Store
    from axagent.ui import data

    files = _demo_seed().write_files(tmp_path / "csv") + _fake_docs().write_m11_docs(tmp_path / "docs")
    respond, calls = fake_model()
    fake = FakeProvider(model="fake-1", responders={"CodedBatch": _code, "ExtractChunk": respond})
    store = Store(tmp_path / "d.sqlite")
    runner = Runner(store, LLM(fake, db_path=tmp_path / "d.sqlite", cache=False), registry())
    rid = runner.start("survey", {"inputs": files, "llm_mapping": False, "raw_dir": str(tmp_path / "raw"),
                                  "orchestrator": "rules"})
    runner.run(rid)
    runner.approve(rid)                     # 매핑
    run = runner.approve(rid)               # 데이터 판정 → 지식 추출 대기
    assert run["current_step"] == "knowledge" and store.pending_approval(rid)["approver"] == roles.SALES
    card = ApprovalCard.model_validate(store.get(rid, card_key("knowledge")))
    order = ["기간 확인 필요", "기본 제외 (결과 있는 사례, 날짜 없음)", "인용 확인 필요", "새 액션 후보", "무작위 확인"]
    seen = [order.index(j.group) for j in card.judgments]
    assert seen == sorted(seen)                                           # 기간 확인 필요가 있으면 맨 위
    assert any(j.group.startswith("기본 제외") for j in card.judgments)
    b202 = next(j for j in card.judgments if j.subject.startswith("B-202"))
    data.save_knowledge_overrides(store, rid, {b202.number: "포함"}, "김영업")
    run = runner.approve(rid)               # 지식 추출 확인 → 원인 코딩 대기
    assert run["current_step"] == "cause_coding"
    cases = {c["summary"][:5] for c in store.get(rid, "cases")}
    assert {"S-101", "S-102", "S-103", "B-202"} <= cases and "B-201" not in cases
    assert store.get(rid, "company_questions") and store.get(rid, "style_candidates")



def test_card_puts_period_check_items_first(tmp_path):
    from axagent.knowledge.extract import KnowledgeItem
    from axagent.review.cards import knowledge_card

    def it(i, status, kind="문항", result="모름"):
        return KnowledgeItem(id=f"K-{i:03d}", kind=kind, data={"text": f"문항 {i}", "summary": f"사례 {i}",
                             "cause_codes": [], "action_ids": [], "new_action": "", "result": result,
                             "result_detail": "", "qtype": "주관식"}, quote="q", quote_ok=True,
                             source={"file": "f", "chunk": "D1-C1", "heading": "", "offset": 0}, status=status)

    items = [it(1, INCLUDED, CASE), it(2, PERIOD_CHECK), it(3, DEFAULT_OUT, CASE, "성공"), it(4, CHECK)]
    card = knowledge_card(items, {"chunks": 1}, 1, step="knowledge", approver="영업 담당자", seed="s", n_random=5,
                          notes=[])
    assert [j.group for j in card.judgments][:3] == ["기간 확인 필요", "기본 제외 (결과 있는 사례, 날짜 없음)",
                                                     "인용 확인 필요"]
    assert card.edit == "knowledge_overrides" and card.approver == "영업 담당자"


def test_card_shows_unread_and_table_lost_documents_first():
    from axagent.review.cards import knowledge_card

    card = knowledge_card([], {"chunks": 0}, 1, step="knowledge", approver="영업 담당자", seed="s", n_random=5,
                          notes=["문서 날짜: a.hwp 없음"], unread={"b.hwp": "HWP5 파일을 읽지 못했습니다"},
                          table_lost=["a.hwp"])
    assert card.warnings[0].startswith("읽지 못한 문서: b.hwp") and card.warnings[1].startswith("표 내용 빠짐: a.hwp")
    assert card.extra["unread_docs"] == {"b.hwp": "HWP5 파일을 읽지 못했습니다"}
