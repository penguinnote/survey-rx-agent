"""방문 브리핑 (11/22 밤 10부). 실제 API는 부르지 않는다(가상 모델과 녹화한 응답).

통과 기준: 빈칸, 반려, 근거 없음 처리 / PDF가 A4 한 쪽에 들어가고 한글이 깨지지 않음."""

from __future__ import annotations

import pytest

from axagent.brief import visit as bv


class _LLM:
    can_web_search = True

    def __init__(self, questions, q_ok, p_ok):
        self.q, self.q_ok, self.p_ok = questions, q_ok, p_ok

    def resolve(self, task, model=None, effort=None):
        return ("gpt-5" if task == "review" else "gpt-5-mini"), None

    def structured(self, schema, *, system, user, task="", run_id=None, use_cache=None, model=None, effort=None):
        if task == "brief":
            return bv.BriefQuestions(questions=self.q)
        return bv.BriefCheck(question_ok=self.q_ok, proposal_ok=self.p_ok, reasons=["근거 없음"])


@pytest.fixture()
def demo(tmp_path):
    import importlib.util

    from axagent.state import Store

    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = {m[0]: m[1] for m in mod.seed(tmp_path / "d.sqlite", tmp_path / "demo")}
    return Store(tmp_path / "d.sqlite"), made


def test_virtual_mode_marks_questions_and_proposals(demo):
    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider
    from axagent.refdata import load_refdata

    store, made = demo
    b = bv.build(store, made["J"], "S-101", llm=LLM(demo_provider(), cache=False), ref=load_refdata())
    assert b["question_state"] == [bv.VIRTUAL] * 3 and not b["real"]
    titles = [t for t, _ in bv.sections(b, "S-101")]
    assert titles == ["왜 지금 이 거래처인가", "최근 변화", "고객의 말", "물어볼 질문", "제안", "피할 표현"]
    assert any("가상 모드" in x for x in dict(bv.sections(b, "S-101"))["물어볼 질문"])


def test_rejected_cells_are_blank_and_numbers_only_from_code(demo):
    from axagent.refdata import load_refdata

    store, made = demo
    llm = _LLM(["요즘 인화지는 며칠 만에 도착하나요?", "할인해 드리면 계속 쓰실 건가요?", "지난달 주문이 99건 줄었나요?"],
               [True, True, True], [False])
    b = bv.build(store, made["J"], "S-101", llm=llm, ref=load_refdata())
    assert b["questions"][0] and b["question_state"][0] == "통과"
    assert b["questions"][1] == "" and b["question_state"][1] == bv.REJECTED      # 금지 표현(할인 약속)은 코드가 막음
    assert b["questions"][2] == "" and b["question_state"][2] == bv.REJECTED      # 사실 목록에 없는 숫자
    assert b["proposal_state"][0] == bv.REJECTED and b["proposals"][0]["text"] == ""
    sec = dict(bv.sections(b, "S-101"))                                            # 19부: 한 장에는 검토를 통과한 것만
    assert sec["제안"] == [f"({bv.NO_EVIDENCE})"] and "검토 반려" not in str(sec)
    assert sec["물어볼 질문"] == [b["questions"][0]]
    dropped = bv.review_dropped(b)                                                 # 화면 펼친 곳에만: 뺀 항목과 사유
    assert len(dropped) == 3 and dropped[0].startswith("질문 2: 할인해") and bv.review_reasons(b) == ["근거 없음"]
    assert "할인해" not in bv.to_html(b, "S-101")                                  # PDF와 같은 본문에도 없음


def test_brief_uses_plain_words_and_hides_codes():
    """19부: 신호는 영업 담당이 읽는 말(점수는 펼친 곳에만), 처방과 원인 코드는 숨기고 이름만."""
    b = {"signals": [("형식적 응답", "1.00(0~1)"), ("내용 어긋남", "0.40(0~1)")], "metric_change": -0.6, "orders": (3, 3),
         "survey": {}, "changes": [], "questions": ["어디에서 답이 늦나요?"], "question_state": ["통과"],
         "proposals": [{"text": "A19 본사 지원 강화 안내하기", "source": "우리 처방 A19 본사 지원 강화"}], "proposal_state": ["통과"],
         "real": True, "voices": [], "avoid": [], "customer_type": "기업과 제휴처", "cause_names": ["본사 지원 불만"],
         "group": "C14 본사 지원 불만", "made_at": "2026-11-22 13:31"}
    sec = dict(bv.sections(b, "B-11"))
    assert sec["왜 지금 이 거래처인가"] == ["설문 모든 문항에 같은 점수를 줌", "설문 점수와 자유응답 내용이 맞지 않음"]
    assert sec["제안"] == ["본사 지원 강화 안내하기 — 우리 처방 본사 지원 강화"]
    html = bv.to_html(b, "B-11")
    assert "1.00" not in html and "A19" not in html and "C14" not in html and "묶음 본사 지원 불만" in html
    assert bv.signal_detail(b)[0] == "설문 모든 문항에 같은 점수를 줌 — 형식적 응답 1.00(0~1)"


def test_no_evidence_proposal(demo):
    from axagent.refdata import load_refdata

    store, made = demo
    b = bv.build(store, made["A"], "S-101", llm=_LLM(["어떤 점이 불편하세요?"] * 3, [True] * 3, []), ref=load_refdata())
    assert b["proposal_state"] == [bv.NO_EVIDENCE]
    assert dict(bv.sections(b, "S-101"))["제안"] == [f"({bv.NO_EVIDENCE})"]


def test_pdf_is_one_a4_page_with_korean(demo, tmp_path):
    from pypdf import PdfReader

    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider
    from axagent.refdata import load_refdata

    if bv.korean_font(20) is None:
        pytest.skip("한글 글꼴이 없는 환경")
    store, made = demo
    b = bv.build(store, made["J"], "S-101", llm=LLM(demo_provider(), cache=False), ref=load_refdata())
    b["voices"] = ["아주 긴 고객의 말 " * 30] * 2                     # 넘칠 만큼 길게: 글자를 줄여 한 쪽에 넣음
    p = bv.to_pdf(b, "행복사진관가상", tmp_path / "b.pdf")
    r = PdfReader(str(p))
    box = r.pages[0].mediabox
    assert len(r.pages) == 1 and abs(float(box.width) - 595.2) < 1 and abs(float(box.height) - 841.9) < 1
    f = bv.korean_font(20)
    assert f.getbbox("한")[2] > 0 and f.getmask("한글").getbbox() is not None
    assert "방문 브리핑" in bv.to_html(b, "행복사진관가상")


def test_avoid_section_has_avoid_and_instead_columns():
    """21부: '피할 표현'은 피할 말과 대신 쓸 말 두 칸. 예전 브리핑(피할 말 없음)은 금지 표현 표의 예시로 찾는다."""
    b = {"avoid": [{"kind": "과장", "instead": "개선을 위해 확인해 보겠습니다"},
                   {"kind": "유도", "instead": "어떻게 느끼셨는지 말씀해 주세요", "avoid": "만족하시죠?"}]}
    assert bv.avoid_rows(b) == [("반드시 해결됩니다", "개선을 위해 확인해 보겠습니다"), ("만족하시죠?", "어떻게 느끼셨는지 말씀해 주세요")]
    html = bv._avoid_table(b)
    assert "<th" in html and "피할 말" in html and "대신 쓸 말" in html and "반드시 해결됩니다" in html
