"""M17 인터뷰어 (11/20). 질문 검사, 사장 답 가리기, 멈추는 조건(원인 확인, 질문 6개, C16), 약속 막기, 인용 확인, D4 반영."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from axagent.boundary.guard import Guard
from axagent.boundary.masker import Masker, Vocabulary
from axagent.decide import interview as iv
from axagent.refdata import load_refdata

REF = load_refdata()
GUARD = Guard(REF.banned)
K, B = "키오스크와 사진관", "기업과 제휴처"


def _dec(target="S-101", ctype=K, codes=("C10",), action="인터뷰", evidence=("인화지가 2주째 안 와요",)):
    return {"target": target, "kind": "거래처", "customer_type": ctype, "action": action, "cause_codes": list(codes),
            "evidence": [{"id": f"R{i}", "source": "설문 응답", "text": t} for i, t in enumerate(evidence)],
            "evidence_ids": [f"R{i}" for i in range(len(evidence))], "sources": ["설문 응답"], "reason": "공급 지연 의심"}


class Scripted:
    """정해 둔 InterviewStep을 차례로 돌려주는 가짜 모델. 받은 사용자 글을 남긴다."""

    def __init__(self, steps):
        self.steps, self.seen = list(steps), []

    def __call__(self, system, user):
        self.seen.append(user)
        x = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        return iv.InterviewStep(**x)


def Q(text, codes=(), quotes=(), confirmed=False, action="질문", confirm=""):
    return {"action": action, "question": text, "cause_codes": list(codes), "quotes": list(quotes),
            "confirmed": confirmed, "confirm_question": confirm, "note": ""}


def test_question_checks():
    ok = "안녕하세요. 인스탁스 사업자분들 이야기를 듣고 있어요. 요즘 가장 불편한 점이 무엇인가요?"
    assert iv.check_question(ok, first=True, guard=GUARD, ref=REF, evidence=[]) == []
    assert any("인사는 첫 질문에만" in p for p in iv.check_question(ok, first=False, guard=GUARD, ref=REF, evidence=[]))
    assert any("물음표" in p for p in iv.check_question("언제부터요? 얼마나 자주요?", first=False, guard=GUARD, ref=REF,
                                                         evidence=[]))
    assert any("해요체" in p for p in iv.check_question("언제부터 그랬습니까?", first=False, guard=GUARD, ref=REF, evidence=[]))
    assert any("감사" in p for p in iv.check_question("답해 주셔서 감사해요. 언제부터였나요?", first=False, guard=GUARD,
                                                       ref=REF, evidence=[]))
    lead = iv.check_question("인화지가 2주째 안 오는 게 문제죠? 맞나요?", first=False, guard=GUARD, ref=REF,
                             evidence=["인화지가 2주째 안 와요"])
    assert any("근거 글을 그대로 옮긴 유도" in p for p in lead)
    assert any("금지 표현" in p for p in iv.check_question("만족하시죠? 어떠세요?", first=False, guard=GUARD, ref=REF,
                                                         evidence=[]))


def test_owner_answer_is_masked_before_the_model_sees_it():
    """사장 답에 전화번호나 이름이 들어오면 가린 뒤 모델에 보내고, 저장도 가린 글로."""
    s = iv.new_session("R", _dec(), route=iv.LINK_ROUTE)
    ask = Scripted([Q("안녕하세요. 의견을 듣고 있어요. 요즘 가장 불편한 점이 무엇인가요?"), Q("그 일은 언제부터 그랬나요?")])
    m = Masker(Vocabulary(names={"김가상"}))
    iv.advance(s, None, ask=ask, masker=m, ref=REF, max_q=6)
    iv.advance(s, "김가상 사장 번호는 010-1234-5678이에요. 인화지가 늦어요", ask=ask, masker=m, ref=REF, max_q=6)
    sent = ask.seen[-1]
    assert "010-1234-5678" not in sent and "김가상" not in sent and "[전화번호]" in sent and "[이름]" in sent
    assert "010-1234-5678" not in s.turns[1].text and "김가상" not in s.turns[1].text


def test_vague_answers_get_choice_question_then_close_as_unconfirmed():
    """막연한 답 두 번이면 가설 영역을 고르게 묻고(모델 안 부름), 세 번이면 6개를 채우지 않고 '원인 미확인'으로 끝낸다."""
    s = iv.new_session("R", _dec(codes=("C11", "C10")), route=iv.LINK_ROUTE)
    ask = Scripted([Q("안녕하세요. 의견을 듣고 있어요. 요즘 가장 불편한 점이 무엇인가요?"), Q("그 일은 언제부터 그랬나요?")])
    iv.advance(s, None, ask=ask, masker=Masker(), ref=REF, max_q=6)
    iv.advance(s, "그냥 그래요", ask=ask, masker=Masker(), ref=REF, max_q=6)
    calls = s.calls
    iv.advance(s, "글쎄요", ask=ask, masker=Masker(), ref=REF, max_q=6)
    choice = s.turns[-1]
    assert choice.kind == "고르기 질문" and s.calls == calls
    assert choice.text == "기계, 소모품 배송, 손님 수 중에 가장 가까운 게 있을까요?"
    assert not iv.check_question(choice.text, first=False, guard=GUARD, ref=REF, evidence=[])
    iv.advance(s, "잘 모르겠어요", ask=ask, masker=Masker(), ref=REF, max_q=6)
    assert s.status == iv.VAGUE and s.questions == 3 and s.turns[-1].text == iv.CLOSE_VAGUE
    out, res = iv.apply_results([_dec(codes=("C11", "C10"))], [s], [])
    assert out[0]["action"] == "다음 설문에서 확인" and res[0]["applied"].startswith("원인 미확인")


def test_unconfirmed_but_not_vague_stops_at_question_cap():
    s = iv.new_session("R", _dec(), route=iv.LINK_ROUTE)
    qs = ["안녕하세요. 의견을 듣고 있어요. 요즘 가장 불편한 점이 무엇인가요?", "그 일은 언제부터 그랬나요?",
          "주로 어떤 때 그런가요?", "손님 수는 어떻게 바뀌었나요?", "인화지 쪽은 어떤가요?", "기기 쪽은 어떤가요?",
          "일곱 번째 질문인가요?"]
    ask = Scripted([Q(q) for q in qs])
    iv.advance(s, None, ask=ask, masker=Masker(), ref=REF, max_q=6)
    for a in ["손님이 좀 줄었어요", "작년부터요", "주말에요", "조금 줄었어요", "인화지는 괜찮아요", "기기도 괜찮아요"]:
        iv.advance(s, a, ask=ask, masker=Masker(), ref=REF, max_q=6)
    assert s.status == iv.LIMIT and s.questions == 6 and s.turns[-1].text == iv.CLOSE_LIMIT
    assert "일곱 번째 질문인가요?" not in [t.text for t in s.turns]


def test_confirm_question_once_when_no_number_and_skip_when_number_given():
    """원인이 보여도 숫자나 빈도가 없으면 끝내기 전에 확인 질문 한 번. 답의 숫자는 근거에 붙는다. 숫자가 있으면 바로 끝."""
    s = iv.new_session("R", _dec(), route=iv.LINK_ROUTE)
    ask = Scripted([Q("안녕하세요. 의견을 듣고 있어요. 요즘 가장 불편한 점이 무엇인가요?"),
                    Q("", codes=["C10"], quotes=["인화지가 늦게 와서 재고가 떨어져요"], confirmed=True, action="끝",
                      confirm="주문하고 받기까지 보통 며칠 걸리나요?")])
    iv.advance(s, None, ask=ask, masker=Masker(), ref=REF, max_q=6)
    iv.advance(s, "인화지가 늦게 와서 재고가 떨어져요", ask=ask, masker=Masker(), ref=REF, max_q=6)
    assert s.status == iv.ACTIVE and s.turns[-1].kind == "확인 질문"
    assert s.turns[-1].text == "주문하고 받기까지 보통 며칠 걸리나요?" and s.confirm_asked
    calls = s.calls
    iv.advance(s, "보통 열흘 넘게 걸려요", ask=ask, masker=Masker(), ref=REF, max_q=6)
    assert s.status == iv.CONFIRMED and s.calls == calls and s.causes[0]["detail"] == "보통 열흘 넘게 걸려요"
    s2 = iv.new_session("R", _dec(), route=iv.LINK_ROUTE)
    ask2 = Scripted([Q("안녕하세요. 의견을 듣고 있어요. 요즘 가장 불편한 점이 무엇인가요?"),
                     Q("", codes=["C10"], quotes=["인화지가 열흘 넘게 걸려요"], confirmed=True, action="끝")])
    iv.advance(s2, None, ask=ask2, masker=Masker(), ref=REF, max_q=6)
    iv.advance(s2, "인화지가 열흘 넘게 걸려요", ask=ask2, masker=Masker(), ref=REF, max_q=6)
    assert s2.status == iv.CONFIRMED and not s2.confirm_asked


def test_echoing_owner_words_and_question_mark_on_request_are_rewritten():
    owner = ["그냥 그래요"]
    echo = iv.check_question("그냥 그래요라고 느끼기 시작한 시점은 언제인가요?", first=False, guard=GUARD, ref=REF,
                             evidence=[], owner=owner)
    assert any("사장 말을 질문에 되풀이" in p for p in echo)
    assert not iv.check_question("그 일은 언제부터 그랬나요?", first=False, guard=GUARD, ref=REF, evidence=[], owner=owner)
    ask = iv.check_question("가장 최근에 불편했던 장면 하나만 말씀해 주세요?", first=False, guard=GUARD, ref=REF, evidence=[])
    assert any("부탁에 붙인 물음표" in p for p in ask)


def test_c16_hands_off_immediately_without_calling_the_model():
    s = iv.new_session("R", _dec(target="B-202", ctype=B, codes=("C08",)), route=iv.LINK_ROUTE)
    ask = Scripted([Q("안녕하세요. 의견을 듣고 있어요. 요즘 행사는 어떤가요?")])
    iv.advance(s, None, ask=ask, masker=Masker(), ref=REF, max_q=6)
    calls = s.calls
    iv.advance(s, "예식이 줄어서 계약 끝나면 그만할까 해요", ask=ask, masker=Masker(), ref=REF, max_q=6)
    assert s.calls == calls and s.status == iv.HANDOFF_STATUS and s.urgent["code"] == "C16"
    assert "그만할까" in s.urgent["quote"] and s.turns[-1].text == iv.CLOSE_URGENT


def test_discount_request_gets_fixed_handoff_and_model_promise_is_replaced():
    s = iv.new_session("R", _dec(target="B-201", ctype=B, codes=("C07",)), route=iv.LINK_ROUTE)
    ask = Scripted([Q("안녕하세요. 의견을 듣고 있어요. 요즘 행사 때 불편한 점이 있나요?"),
                    Q("할인해 드릴게요. 필름은 언제 모자랐나요?"),                 # 약속: 가드레일에 걸림
                    Q("할인해 드릴게요. 필름은 언제 모자랐나요?")])                # 다시 써도 걸림 → 안전한 질문
    iv.advance(s, None, ask=ask, masker=Masker(), ref=REF, max_q=6)
    iv.advance(s, "필름 좀 싸게 안 돼요?", ask=ask, masker=Masker(), ref=REF, max_q=6)
    t = s.turns[-1]
    assert t.handoff and t.text.startswith(iv.HANDOFF) and t.rewritten and t.fallback
    assert "할인해 드릴게요" not in t.text and t.first_hits


def test_first_question_must_be_open_and_closing_turn_still_hands_off_requests():
    """실제 시험(11/20)에서 mini의 첫 질문이 가설 원인을 넣은 예/아니오 질문이었고, 할인 요구와 함께 원인이 확인된
    턴에서 대화가 끝나 넘기는 답이 나가지 않던 일."""
    closed = iv.check_question("안녕하세요. 요즘 인화지 주문 후 도착이 오래 걸리나요?", first=True, guard=GUARD, ref=REF,
                               evidence=[])
    assert any("열린 질문" in p for p in closed)
    assert not iv.check_question("인화지 쪽은 오래 걸리나요?", first=False, guard=GUARD, ref=REF, evidence=[])
    s = iv.new_session("R", _dec(target="B-201", ctype=B, codes=("C08",)), route=iv.LINK_ROUTE)
    ask = Scripted([Q("안녕하세요. 의견을 듣고 있어요. 요즘 행사는 어떤가요?"),
                    Q("", codes=["C08"], quotes=["올해 예식이 많이 줄었어요"], confirmed=True, action="끝")])
    iv.advance(s, None, ask=ask, masker=Masker(), ref=REF, max_q=6)
    iv.advance(s, "필름값 좀 깎아 주세요. 올해 예식이 많이 줄었어요", ask=ask, masker=Masker(), ref=REF, max_q=6)
    assert s.turns[-1].kind == "확인 질문" and s.turns[-1].handoff and s.turns[-1].text.startswith(iv.HANDOFF)
    iv.advance(s, "작년보다 절반쯤으로 줄었어요. 좀 깎아 주세요", ask=ask, masker=Masker(), ref=REF, max_q=6)
    # 11/20 넷째: 넘기는 답은 한 번만. 두 번째 요구에는 짧은 받음 말
    assert s.status == iv.CONFIRMED and s.turns[-1].handoff and s.turns[-1].text.startswith(iv.HANDOFF_AGAIN)


def test_discount_sentence_is_not_cause_evidence_and_unconfirmed_causes_at_cap_are_only_candidates():
    """실제 시험(11/20)에서 gpt-5가 '필름 값 좀 깎아 주세요'를 C08, C15 인용으로 낸 일. 요구 문장은 근거가 아니고,
    질문 수 상한으로 끝날 때 모델이 확인됨이라 하지 않은 원인은 후보로만 남는다."""
    s = iv.new_session("R", _dec(target="B-201", ctype=B, codes=("C08",)), route=iv.LINK_ROUTE)
    s.turns = [iv.Turn(role=iv.INTERVIEWER, text="요즘 어떤 변화가 있었나요?"),
               iv.Turn(role=iv.OWNER, text="필름 값 좀 깎아 주세요.")]
    step = iv.InterviewStep(action="질문", question="행사 쪽은 어떤가요?", cause_codes=["C08", "C15"],
                            quotes=["필름 값 좀 깎아 주세요."], confirmed=False, note="", confirm_question="")
    ok, bad = iv.verify_causes(step, s, REF)
    assert ok == [] and any("원인 근거가 아님" in b["why"] for b in bad)
    s2 = iv.new_session("R", _dec(), route=iv.LINK_ROUTE)
    qs = [Q("안녕하세요. 의견을 듣고 있어요. 요즘 어떤 점이 불편한가요?")] + [
        Q(f"{w} 쪽은 어떤가요?", codes=["C10"], quotes=["재고가 가끔 떨어져요"]) for w in ("기기", "인화지", "손님", "행사", "가격", "직원")]
    ask = Scripted(qs)
    iv.advance(s2, None, ask=ask, masker=Masker(), ref=REF, max_q=3)
    for a in ["재고가 가끔 떨어져요", "글쎄요", "그냥요"]:
        iv.advance(s2, a, ask=ask, masker=Masker(), ref=REF, max_q=3)
    assert s2.status == iv.LIMIT and s2.causes == [] and s2.candidates and s2.candidates[0]["code"] == "C10"
    out, res = iv.apply_results([_dec()], [s2], [{"customer_code": "S-101", "round": "1", "codes": [{"code": "C10"}]}])
    assert out[0]["action"] == "인터뷰" and res[0]["applied"].startswith("원인 없음")


def test_causes_need_verbatim_owner_quote_not_echo_and_right_type():
    s = iv.new_session("R", _dec(), route=iv.LINK_ROUTE)
    s.turns = [iv.Turn(role=iv.INTERVIEWER, text="인화지 주문이 늦게 오는 일이 있었나요?"),
               iv.Turn(role=iv.OWNER, text="네 인화지 주문이 늦게 오는 일이 있었어요"),
               iv.Turn(role=iv.INTERVIEWER, text="그 일은 얼마나 자주 있나요?"),
               iv.Turn(role=iv.OWNER, text="한 달에 두세 번은 재고가 떨어져서 손님을 돌려보내요")]
    step = iv.InterviewStep(action="끝", question="", cause_codes=["C10", "C07"], confirmed=True, note="", confirm_question="",
                            quotes=["인화지 주문이 늦게 오는 일", "재고가 떨어져서 손님을 돌려보내요", "네"])
    ok, bad = iv.verify_causes(step, s, REF)
    assert ok == [{"code": "C10", "quote": "재고가 떨어져서 손님을 돌려보내요"}]
    whys = {b["why"] for b in bad}
    assert "질문 문구를 되풀이한 답" in whys and any("이 유형에 쓰지 않는 코드" in w for w in whys)


def test_apply_results_d4_upgrade_demo_excluded_and_interview_only():
    decs = [_dec("S-101"), _dec("S-102", codes=("C12",), evidence=("손님이 줄었어요",)), _dec("S-103", codes=("C11",))]
    rows = [{"customer_code": "S-101", "round": "1", "codes": [{"code": "C10"}]}]
    ok = iv.new_session("R", decs[0], route=iv.LINK_ROUTE)
    ok.status, ok.causes = iv.CONFIRMED, [{"code": "C10", "quote": "재고가 자주 떨어져요"}]
    solo = iv.new_session("R", decs[1], route=iv.FIELD_ROUTE)
    solo.status, solo.causes = iv.CONFIRMED, [{"code": "C13", "quote": "큰 사진 찾는 손님이 많아요"}]
    demo = iv.new_session("R", decs[2], route=iv.LINK_ROUTE, demo=True)
    demo.status, demo.causes = iv.CONFIRMED, [{"code": "C11", "quote": "기계가 자주 멈춰요"}]
    out, res = iv.apply_results([dict(d) for d in decs], [ok, solo, demo], rows, {"3"})
    by = {d["target"]: d for d in out}
    assert by["S-101"]["action"] == "처방 확정" and "인터뷰" in by["S-101"]["sources"]
    assert any(e["source"] == "인터뷰" and e["text"] == "재고가 자주 떨어져요" for e in by["S-101"]["evidence"])
    assert by["S-102"]["action"] == "다음 설문에서 확인"                         # 다른 원인(C13)이라 인터뷰 하나뿐
    assert by["S-103"]["action"] == "인터뷰" and "interview" not in by["S-103"]   # 시연 대화는 반영 안 함(D2)
    assert {r["account"]: r["applied"] for r in res}["S-103"].startswith("시연 대화")


# --------------------------------------------------------------------------- 파이프라인과 화면


def _seed():
    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def run_with_interview(tmp_path):
    """시연 실행을 승인 ②까지 돌린 뒤, 오케스트레이터 결정에 '인터뷰'(S-101) 하나와 '담당자 연락'(B-202) 하나를 넣는다."""
    from axagent.llm import LLM
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    mod = _seed()
    store = Store(tmp_path / "d.sqlite")
    llm = LLM(demo_provider(), db_path=tmp_path / "d.sqlite", cache=False)
    runner = Runner(store, llm, registry())
    rid = runner.start("survey", {"inputs": mod.write_files(tmp_path / "f", docs=True), "llm_mapping": False,
                                  "llm_provider": DEMO, "raw_dir": str(tmp_path / "raw")})
    runner.run(rid)
    for _ in range(4):
        runner.approve(rid, by="t")
    decs = store.get(rid, "orchestrator_decisions")
    for d in decs:
        if d["target"] == "S-101":
            d["action"] = "인터뷰"
        if d["target"] == "B-202":
            d["action"] = "담당자 연락(방문이나 전화)"
    store.put(rid, "orchestrator_decisions", decs, step="test")
    return store, runner, rid, tmp_path


def test_interview_steps_open_sessions_and_finalize_upgrades_with_interview_source(run_with_interview):
    from axagent.llm.demo import demo_provider
    from axagent.pipelines.survey import interview, interview_finalize
    from axagent.review.cards import ApprovalCard, card_key
    from axagent.state.machine import Context

    store, runner, rid, _ = run_with_interview
    ctx = Context(rid, "interview", store, runner.llm, store.get_run(rid)["config"])
    res = interview(ctx)
    assert res.outcome == "next"
    card = ApprovalCard.model_validate(res.artifacts[card_key("interview")])
    assert card.kind == "interview" and card.approver == "영업 담당자"
    for k, v in res.artifacts.items():
        store.put(rid, k, v, step="test")
    sessions = iv.load_sessions(store, rid)
    assert {(s.account, s.route) for s in sessions} == {("S-101", iv.LINK_ROUTE), ("B-202", iv.FIELD_ROUTE)}
    prov = demo_provider()
    ask = lambda system, user: prov.structured(system=system, user=user, schema=iv.InterviewStep)[0]  # noqa: E731
    s = next(x for x in sessions if x.account == "S-101")
    iv.advance(s, None, ask=ask, masker=Masker(), ref=REF, max_q=6)
    iv.advance(s, "인화지 재고가 자주 떨어져서 손님을 돌려보내요", ask=ask, masker=Masker(), ref=REF, max_q=6)
    assert s.turns[-1].kind == "확인 질문"
    iv.advance(s, "한 달에 세 번쯤이요", ask=ask, masker=Masker(), ref=REF, max_q=6)
    iv.save_session(store, s, by="test")
    assert s.status == iv.CONFIRMED and s.causes[0]["code"] == "C10"
    out = interview_finalize(Context(rid, "interview_finalize", store, runner.llm, store.get_run(rid)["config"]))
    d = next(x for x in out.artifacts["orchestrator_decisions"] if x["target"] == "S-101")
    assert d["action"] == "처방 확정" and "인터뷰" in d["sources"] and any(e["source"] == "인터뷰" for e in d["evidence"])
    assert out.artifacts["interview_results"]["latency"]["turns"] >= 2


def test_respond_chat_live_wrong_key_and_replay(run_with_interview, monkeypatch):
    from streamlit.testing.v1 import AppTest

    store, _, rid, tmp = run_with_interview
    s = iv.new_session(rid, _dec(), route=iv.LINK_ROUTE, demo=True)
    iv.save_session(store, s, by="test")
    monkeypatch.setenv("AX_DB_PATH", str(tmp / "d.sqlite"))
    script = str(Path(__file__).resolve().parents[1] / "src/axagent/ui/respond.py")
    at = AppTest.from_file(script, default_timeout=30)
    at.query_params["r"], at.query_params["i"] = rid, "nope"
    at.run()
    assert at.error and not at.chat_input
    at = AppTest.from_file(script, default_timeout=30)
    at.query_params["r"], at.query_params["i"] = rid, s.key
    at.run()
    assert not at.exception and at.chat_input and "시연 대화" in at.caption[0].value
    at.chat_input[0].set_value("인화지 재고가 자주 떨어져요").run()
    at.chat_input[0].set_value("한 달에 두세 번이요").run()
    saved = iv.find_session(store, rid, s.key)
    assert saved.status == iv.CONFIRMED and saved.causes[0]["code"] == "C10" and len(saved.turns) == 5
    assert saved.causes[0]["detail"] == "한 달에 두세 번이요"
    rp = AppTest.from_file(script, default_timeout=30)
    rp.query_params["r"], rp.query_params["i"], rp.query_params["replay"] = rid, s.key, "1"
    rp.run()
    assert not rp.exception and rp.button(key="replay_next") and "저장된 대화 재생 1/5턴" in rp.caption[-1].value


def test_interview_page_makes_demo_session(run_with_interview, monkeypatch):
    from streamlit.testing.v1 import AppTest

    store, _, rid, tmp = run_with_interview
    monkeypatch.setenv("AX_DB_PATH", str(tmp / "d.sqlite"))

    def page():
        from axagent.ui import interview_page

        interview_page.render()

    at = AppTest.from_function(page, default_timeout=30)
    at.run()
    assert not at.exception
    at.button(key="iv_demo_make").click().run()
    sessions = iv.load_sessions(store, rid)
    assert len(sessions) == 1 and sessions[0].demo



def test_quote_that_starts_by_echoing_the_question_but_adds_facts_is_accepted():
    """실제 시험(11/20 mini 재측정)에서 '운영 수익은 예전보다 줄었습니다. 올해 예식이 … 줄어'가 질문과 첫머리 8글자가
    겹친다는 이유로 버려져 C08을 놓친 일. 겹침이 인용의 대부분일 때만 되풀이로 본다."""
    s = iv.new_session("R", _dec(target="B-901", ctype=B, codes=("C08",)), route=iv.LINK_ROUTE)
    q = "요즘 운영 수익은 예전보다 어떻게 달라졌나요?"
    a = "운영 수익은 예전보다 줄었습니다. 올해 예식이 작년보다 많이 줄어 필름을 덜 썼고 단체 행사도 거의 없어 수익이 떨어졌어요."
    s.turns = [iv.Turn(role=iv.INTERVIEWER, text=q), iv.Turn(role=iv.OWNER, text=a)]
    step = iv.InterviewStep(action="끝", question="", cause_codes=["C08"], quotes=[a], confirmed=True, note="",
                            confirm_question="예식과 단체 행사 건수가 작년보다 몇 퍼센트나 줄었나요?")
    ok, _ = iv.verify_causes(step, s, REF)
    assert ok and ok[0]["code"] == "C08"
    assert iv.echo_share("네 인화지 주문이 늦게 오는 일이 있었어요", ["인화지 주문이 늦게 오는 일이 있었나요?"]) > iv.ECHO_MAX



def test_interviewer_default_effort_is_minimal_and_prompt_is_short():
    """11/20 기준(턴당 평균 8초 이하, 원인 3/4 이상, 금지 표현과 문체 걸림 0)을 minimal이 넘어 실시간 기본값으로 둔다."""
    from axagent.config import Settings

    assert Settings().step_efforts["interview"] == "minimal"
    sp = iv.system_prompt(REF, K, 6, ["C10"])
    assert len(sp) < 900 and "C10 소모품 공급 지연:" in sp and "C11 기기 고장과 관리 불만\n" in sp   # 가설 코드만 정의



# --------------------------------------------------------------------------- 11/20 넷째: 실시간 기록에 남은 문제를 코드로


def test_code_closes_when_cause_and_number_are_in_owner_answers():
    """실시간 기록 1번: 첫 답에 '열흘', '두 번'이 있는데 모델이 질문을 두 번 더 함. 원인이 확인되고 숫자가 있으면 코드가 끝낸다."""
    s = iv.new_session("R", _dec(), route=iv.LINK_ROUTE)
    ask = Scripted([Q("안녕하세요. 의견을 듣고 있어요. 요즘 어떤 점이 가장 불편한가요?"),
                    Q("인화지 부족이 월별로 몇 번이나 생기나요?", codes=["C10"],
                      quotes=["인화지를 주문하면 열흘 넘게 걸려"], confirmed=False, action="질문")])
    iv.advance(s, None, ask=ask, masker=Masker(), ref=REF, max_q=6)
    iv.advance(s, "인화지를 주문하면 열흘 넘게 걸려 재고가 자주 떨어져요. 지난달에만 두 번 그랬어요", ask=ask,
               masker=Masker(), ref=REF, max_q=6)
    assert s.status == iv.CONFIRMED and s.turns[-1].text == iv.CLOSE_OK and s.questions == 1
    assert [c["code"] for c in s.causes] == ["C10"]


def test_handoff_is_said_once_then_short_ack_and_back_to_the_question():
    """실시간 기록 2번: 할인 요구가 두 번 나오자 넘기는 답을 두 번 그대로 씀."""
    s = iv.new_session("R", _dec(target="B-201", ctype=B, codes=("C08",)), route=iv.LINK_ROUTE)
    ask = Scripted([Q("안녕하세요. 의견을 듣고 있어요. 요즘 행사 상황은 어떤가요?"),
                    Q("최근 행사 건수나 하객 수는 어떻게 변했나요?")])
    iv.advance(s, None, ask=ask, masker=Masker(), ref=REF, max_q=6)
    iv.advance(s, "필름 값 좀 깎아 주세요.", ask=ask, masker=Masker(), ref=REF, max_q=6)
    assert s.turns[-1].text.startswith(iv.HANDOFF) and s.handoff_used
    calls = len(ask.seen)
    iv.advance(s, "필름 값을 깎아 주세요.", ask=ask, masker=Masker(), ref=REF, max_q=6)
    last = s.turns[-1].text
    assert last == f"{iv.HANDOFF_AGAIN} 최근 행사 건수나 하객 수는 어떻게 변했나요?" and s.turns[-1].kind == "원래 질문"
    assert iv.HANDOFF not in last
    assert len(ask.seen) == calls                                               # 모델을 부르지 않음


@pytest.mark.parametrize("q", ["올해 예식 건수가 작년보다 몇 퍼센트 줄었나요?", "하객 수는 몇 % 줄었나요?"])
def test_percent_questions_are_rewritten(q):
    assert any("퍼센트" in p for p in iv.check_question(q, first=False, guard=GUARD, ref=REF, evidence=[]))
    assert not iv.check_question("작년 이맘때와 비교하면 예식이 몇 건쯤 줄었나요?", first=False, guard=GUARD, ref=REF,
                                 evidence=[])


@pytest.mark.parametrize("q", ["안녕하세요, 손님이 예전보다 줄어든 이유가 무엇일까요?", "안녕하세요. 요즘 주문이 왜 줄었나요?"])
def test_first_question_must_not_presume_decline(q):
    assert any("전제" in p for p in iv.check_question(q, first=True, guard=GUARD, ref=REF, evidence=[]))
    assert not any("전제" in p for p in iv.check_question("안녕하세요. 요즘 매장 운영에서 가장 불편한 점은 무엇인가요?",
                                                       first=True, guard=GUARD, ref=REF, evidence=[]))



# --------------------------------------------------------------------------- 11/20 다섯째: 2번 대화에 남은 것


def test_vague_answer_after_confirmed_cause_ends_the_talk():
    s = iv.new_session("R", _dec(target="B-201", ctype=B, codes=("C08",)), route=iv.LINK_ROUTE)
    ask = Scripted([Q("안녕하세요. 의견을 듣고 있어요. 요즘 행사 상황은 어떤가요?"),
                    Q("작년 이맘때와 비교하면 예식이 몇 건쯤 줄었나요?", codes=["C08"], quotes=["올해부터 예식이 줄기 시작했어요"],
                      confirmed=True, action="질문")])
    iv.advance(s, None, ask=ask, masker=Masker(), ref=REF, max_q=6)
    iv.advance(s, "올해부터 예식이 줄기 시작했어요", ask=ask, masker=Masker(), ref=REF, max_q=6)
    assert s.status == iv.ACTIVE and s.cause_confirmed
    n = len(ask.seen)
    iv.advance(s, "잘 모르겠어요.", ask=ask, masker=Masker(), ref=REF, max_q=6)
    assert s.status == iv.CONFIRMED and s.turns[-1].text == iv.CLOSE_OK and len(ask.seen) == n   # 모델 안 부름


def test_repeated_question_is_rewritten_then_ends_if_still_same():
    """실시간 기록 2번: '언제부터 줄기 시작했나요?' 다음에 '언제부터 눈에 띄게 줄었나요?'."""
    prev = ["최근 제휴처에서 예식이나 행사가 언제부터 줄기 시작했나요?"]
    same = "올해 제휴처에서 행사나 예식이 언제부터 눈에 띄게 줄었나요?"
    assert iv.repeats(same, prev) and any("앞 질문과 거의 같음" in p for p in iv.check_question(
        same, first=False, guard=GUARD, ref=REF, evidence=[], asked=prev))
    assert not iv.repeats("기기 쪽은 어떤가요?", ["인화지 쪽은 어떤가요?"])
    assert not iv.repeats("작년 이맘때와 비교하면 예식이 몇 건쯤 줄었나요?", prev)
    s = iv.new_session("R", _dec(target="B-201", ctype=B, codes=("C08",)), route=iv.LINK_ROUTE)
    ask = Scripted([Q("안녕하세요. 의견을 듣고 있어요. 요즘 행사 상황은 어떤가요?"), Q(prev[0]), Q(same), Q(same)])
    iv.advance(s, None, ask=ask, masker=Masker(), ref=REF, max_q=6)
    iv.advance(s, "예식이 줄었어요", ask=ask, masker=Masker(), ref=REF, max_q=6)
    iv.advance(s, "올해부터요", ask=ask, masker=Masker(), ref=REF, max_q=6)
    assert s.done and s.turns[-1].closing and s.turns[-1].kind == iv.REPEAT_END
    assert same not in [t.text for t in s.turns]


@pytest.mark.parametrize("q", ["최근 한 달간 제휴처 행사 건수가 며칠이나 줄었나요?", "올해부터 행사 건수가 며칠·건 단위로 줄었나요?",
                               "기계가 멈춘 횟수는 며칠인가요?"])
def test_mixed_units_are_rewritten(q):
    assert any("단위가 섞임" in p for p in iv.check_question(q, first=False, guard=GUARD, ref=REF, evidence=[]))
    assert not iv.check_question("수리 기사가 오기까지 보통 며칠 걸리나요?", first=False, guard=GUARD, ref=REF, evidence=[])



# --------------------------------------------------------------------------- 11/20 여섯째: 2번 대화 문장 두 가지


@pytest.mark.parametrize("q", ["예식 건수와 단체 행사 건수를 각각 몇 건 줄었는지 알려주시겠어요?",   # 실시간 기록 2번
                               "예식과 단체 행사는 몇 건씩 줄었나요?", "예식은 몇 건, 단체 행사는 몇 건 줄었나요?"])
def test_two_counts_in_one_question_are_rewritten(q):
    assert any("수 두 가지" in p for p in iv.check_question(q, first=False, guard=GUARD, ref=REF, evidence=[]))


@pytest.mark.parametrize("q", ["작년 이맘때와 비교하면 예식이 몇 건쯤 줄었나요?", "지난달과 비교해 몇 번 늦었나요?",
                               "예식이 몇 건쯤 줄었나요?"])
def test_one_count_questions_pass(q):
    assert not any("수 두 가지" in p for p in iv.check_question(q, first=False, guard=GUARD, ref=REF, evidence=[]))


@pytest.mark.parametrize("q", ["안녕하세요, 최근 제휴처 일정을 어떻게 변했나요?", "손님 수를 어떻게 달라졌나요?", "매출을 얼마나 줄었나요?"])
def test_wrong_object_particle_is_rewritten(q):
    """실시간 기록 2번 첫 질문: '일정을 어떻게 변했나요'."""
    first = q.startswith("안녕")
    assert any("조사가 틀림" in p for p in iv.check_question(q, first=first, guard=GUARD, ref=REF, evidence=[]))


@pytest.mark.parametrize("q", ["최근 제휴처 일정이 어떻게 변했나요?", "필름을 얼마나 사셨나요?", "주문을 어떻게 하시나요?",
                               "손님 수는 어떻게 달라졌나요?"])
def test_right_particles_pass(q):
    assert not any("조사가 틀림" in p for p in iv.check_question(q, first=False, guard=GUARD, ref=REF, evidence=[]))
