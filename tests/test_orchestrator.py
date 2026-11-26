import json

import pytest

from axagent.decide.evidence import EvidenceIndex, EvidenceItem
from axagent.decide.orchestrator import (
    BLOCKED,
    CHANGED,
    CONFIRM,
    HELD,
    INTERVIEW,
    NEXT_SURVEY,
    PASS,
    VISIT_INTERVIEW,
    Batch,
    DecideData,
    Decision,
    DecisionRules,
    OrchestratorBatch,
    ToolLog,
    batch_input,
    check_batch,
    estimate_full_scale,
    finalize,
    hypothesis_candidates,
    make_batches,
    run_batch,
)

KIOSK = "키오스크와 사진관"


def item(eid, source, code, ctype=KIOSK, period="학습", text="글"):
    return EvidenceItem(eid, source, code, ctype, period, text)


def row(code, score, stage="사각지대"):
    return {"code": code, "customer_type": KIOSK, "stage": stage, "score": score, "top_share": 0.1,
            "signals": {"응답 지연": score, "구조적 공백": 0.0}, "unavailable_signals": ["내용 어긋남"],
            "reasons": ["응답이 평소보다 30.0시간 늦음"], "metric_change": None, "metric_basis": None}


@pytest.fixture
def d():
    idx = EvidenceIndex()
    for it in [item("R:s:1:Q9", "설문 응답", "S-1", text="1회차 Q9: 인화지가 늦어요"),
               item("M:m:1", "영업 메모", "S-1", text="2026-01-20 인화지 재고 바닥"),
               item("O:o:1", "주문", "S-1", text="2026-01-10 인화지 수량 3"),
               item("R:s:2:Q9", "설문 응답", "S-2", text="1회차 Q9: 기계가 멈춰요"),
               item("R:s:9:Q9", "설문 응답", "S-1", period="평가", text="2회차 Q9: 또 늦어요"),
               item("R:p:1:Q9", "설문 응답", "P-1", ctype="개인 고객", text="1회차 Q9: 필름이 비싸요"),
               item("R:p:2:Q9", "설문 응답", "P-2", ctype="개인 고객", text="1회차 Q9: 둘 데가 없어요")]:
        idx.add(it)
    return DecideData(
        index=idx, rows={"S-1": row("S-1", 0.6), "S-2": row("S-2", 0.4), "S-3": row("S-3", 0.1, "정상")},
        candidates=["S-1", "S-2"], random_codes={"S-2"}, segments=["개인 고객"], consent={"S-2"},
        codebook={"C10": "소모품 공급 지연", "C11": "기기 고장과 관리 불만", "C03": "필름 가격 부담"},
        causes={"S-1": [{"item_id": "R:s:1:Q9", "kind": "자유응답", "text": "인화지가 늦어요",
                         "codes": [{"code": "C10", "quote": "인화지가 늦어요"}]}]},
        diag_ids={"S-1": ["R:s:1:Q9"], "S-2": ["R:s:2:Q9"]}, metric_ids={"S-1": ["O:o:1"]},
        memo_ids={"S-1": ["M:m:1"]},
        segment_info={"개인 고객": {"segment": "개인 고객", "respondents_by_round": {"1": 2},
                                   "top_causes": [{"code": "C03", "count": 1}]}},
        actions=[], rules=DecisionRules(cap=1, confirm_sources=2, confirm_quotes=2),
        item_codes={"R:s:1:Q9": {"C10"}, "M:m:1": {"C10"}, "R:s:2:Q9": {"C11"}, "R:p:1:Q9": {"C03"}})


def dec(target, action, ids, reason="이유 한 줄", codes=()):
    return Decision(target=target, action=action, reason=reason, evidence_ids=list(ids), cause_codes=list(codes))


T, SEG = ["S-1", "S-2"], ["개인 고객"]


# --------------------------------------------------------------------------- 체크리스트 테스트


def test_cannot_pick_customer_outside_d3_candidates(d):
    """오케스트레이터가 D3 상한 밖의 고객을 고르지 못한다."""
    out = OrchestratorBatch(decisions=[dec("S-1", CONFIRM, ["R:s:1:Q9", "M:m:1"], codes=["C10"]), dec("S-2", CONFIRM, ["R:s:2:Q9"], codes=["C11"]),
                                       dec("S-3", INTERVIEW, ["R:s:1:Q9"]), dec("개인 고객", NEXT_SURVEY, ["R:p:1:Q9"])],
                            note="")
    ok, problems = check_batch(out, T, SEG, 1, d)
    assert "S-3" not in ok and any("S-3: 이 묶음의 후보가 아님" in p for p in problems)


def test_segment_interview_is_rejected(d):
    """개인 고객 세그먼트에 인터뷰를 고르면 거부된다. (S03)"""
    out = OrchestratorBatch(decisions=[dec("개인 고객", INTERVIEW, ["R:p:1:Q9"])], note="")
    ok, problems = check_batch(out, [], SEG, 0, d)
    assert ok == {} and any("세그먼트에는 인터뷰를 쓸 수 없음" in p for p in problems)
    finals = finalize(ok, [], SEG, 0, d, batch=1, by="AI", problems=problems, tools={})
    assert finals[0].status == BLOCKED and finals[0].action is None


def test_every_decision_needs_reason_and_evidence(d):
    """모든 결정에 이유와 근거 ID가 있다. (S01)"""
    out = OrchestratorBatch(decisions=[dec("S-1", INTERVIEW, [], reason="x"), dec("S-2", INTERVIEW, ["R:s:2:Q9"], reason=" ")],
                            note="")
    ok, problems = check_batch(out, T, [], 1, d)
    assert ok == {} and any("S-1: 근거 ID가 없음" in p for p in problems) and any("S-2: 이유가 없음" in p for p in problems)
    finals = finalize(ok, T, [], 1, d, batch=1, by="AI", problems=problems, tools={})
    assert all(f.action is None for f in finals)


@pytest.mark.parametrize("eid,why", [("R:s:2:Q9", "S-1의 자료가 아님"), ("R:s:9:Q9", "평가 기간 자료"),
                                     ("R:nope:1:Q1", "없는 근거 ID")])
def test_evidence_must_belong_to_target_and_train_period(d, eid, why):
    out = OrchestratorBatch(decisions=[dec("S-1", INTERVIEW, [eid])], note="")
    ok, problems = check_batch(out, ["S-1"], [], 1, d)
    assert "S-1" not in ok and any(why in p for p in problems)


def test_segment_evidence_must_be_from_segment(d):
    out = OrchestratorBatch(decisions=[dec("개인 고객", NEXT_SURVEY, ["R:s:1:Q9"])], note="")
    _, problems = check_batch(out, [], SEG, 0, d)
    assert any("개인 고객 세그먼트의 자료가 아님" in p for p in problems)


def test_confirm_with_one_source_becomes_next_survey(d):
    """출처가 하나뿐인 '처방 확정'은 '다음 설문에서 확인'으로 바뀌고 이유가 남는다."""
    out = OrchestratorBatch(decisions=[dec("S-1", CONFIRM, ["R:s:1:Q9"], codes=["C10"])], note="")
    ok, problems = check_batch(out, ["S-1"], [], 1, d)
    f = finalize(ok, ["S-1"], [], 1, d, batch=1, by="AI", problems=problems, tools={})[0]
    assert (f.proposed_action, f.action, f.status) == (CONFIRM, NEXT_SURVEY, CHANGED)
    assert "D4 기준" in f.changes[0] and f.sources == ["설문 응답"]


def test_confirm_with_two_sources_passes(d):
    out = OrchestratorBatch(decisions=[dec("S-1", CONFIRM, ["R:s:1:Q9", "M:m:1"], codes=["C10"])], note="")
    ok, problems = check_batch(out, ["S-1"], [], 1, d)
    f = finalize(ok, ["S-1"], [], 1, d, batch=1, by="AI", problems=problems, tools={})[0]
    assert (f.action, f.status) == (CONFIRM, PASS) and f.sources == ["설문 응답", "영업 메모"]
    assert [e["text"] for e in f.evidence] == ["1회차 Q9: 인화지가 늦어요", "2026-01-20 인화지 재고 바닥"]


def test_confirm_threshold_comes_from_table(d):
    d.rules = DecisionRules(cap=1, confirm_sources=3, confirm_quotes=3)          # 정확도를 보고 더 엄격하게
    out = OrchestratorBatch(decisions=[dec("S-1", CONFIRM, ["R:s:1:Q9", "M:m:1"], codes=["C10"])], note="")
    ok, problems = check_batch(out, ["S-1"], [], 1, d)
    assert finalize(ok, ["S-1"], [], 1, d, batch=1, by="AI", problems=problems, tools={})[0].action == NEXT_SURVEY
    from axagent.decide.orchestrator import DecisionRules as R
    from axagent.refdata import load_refdata

    r = R.from_ref(load_refdata(), cap=15)
    assert (r.confirm_sources, r.confirm_quotes) == (2, 2)


def test_interview_without_consent_becomes_visit_interview(d):
    """수신 동의가 없는 거래처의 인터뷰는 영업 방문 인터뷰가 된다."""
    out = OrchestratorBatch(decisions=[dec("S-1", INTERVIEW, ["R:s:1:Q9"]), dec("S-2", INTERVIEW, ["R:s:2:Q9"])],
                            note="")
    ok, problems = check_batch(out, T, [], 2, d)
    by = {f.target: f for f in finalize(ok, T, [], 2, d, batch=1, by="AI", problems=problems, tools={})}
    assert by["S-1"].action == VISIT_INTERVIEW and "태블릿" in by["S-1"].changes[0]
    assert by["S-2"].action == INTERVIEW and by["S-2"].status == PASS


def test_d3_quota_counts_next_survey_and_interview(d):
    out = OrchestratorBatch(decisions=[dec("S-1", NEXT_SURVEY, ["R:s:1:Q9"]), dec("S-2", INTERVIEW, ["R:s:2:Q9"])],
                            note="")
    ok, problems = check_batch(out, T, [], 1, d)
    assert any("이 묶음은 1곳까지" in p for p in problems)
    by = {f.target: f for f in finalize(ok, T, [], 1, d, batch=1, by="AI", problems=problems, tools={})}
    assert by["S-1"].action == NEXT_SURVEY and by["S-2"].status == HELD      # 점수 낮은 쪽부터 보류


def test_retry_once_then_accept(d):
    answers = [OrchestratorBatch(decisions=[dec("S-3", INTERVIEW, ["R:s:1:Q9"])], note=""),
               OrchestratorBatch(decisions=[dec("S-1", INTERVIEW, ["R:s:1:Q9"]), dec("S-2", CONFIRM, ["R:s:2:Q9"], codes=["C11"])],
                                 note="")]
    seen = []

    def ask(text):
        seen.append(text)
        return answers[len(seen) - 1], {"model_calls": 2, "cost": 0.001}

    r = run_batch(Batch(1, T, [], 1), d, ask=ask, log=ToolLog())
    assert r.log["retried"] and r.log["problems_first"] and r.log["problems_final"] == []
    assert "지난 답에 아래 문제가 있었다" in seen[1] and "S-3: 이 묶음의 후보가 아님" in seen[1]
    by = {f.target: f for f in r.finals}
    assert by["S-1"].action == VISIT_INTERVIEW
    # S-2의 처방 확정은 출처 1곳이라 D4로 '다음 설문에서 확인'이 되고, 그러면 묶음 몫 1곳을 넘어 보류된다
    assert by["S-2"].status == HELD and "D4 기준" in by["S-2"].changes[0] and "D3 상한" in by["S-2"].changes[1]
    assert r.log["model_calls"] == 4


def test_random_pick_is_hidden_from_input_and_kept_in_record(d):
    text = batch_input(T, SEG, 1, d)
    assert "무작위" not in text and "random" not in text
    r = run_batch(Batch(1, T, [], 1), d, ask=None, log=ToolLog())
    assert {f.target: f.random_pick for f in r.finals} == {"S-1": False, "S-2": True}
    assert r.log["random_codes"] == ["S-2"]


def test_batches_shuffle_and_split_cap(d):
    d.candidates = [f"K-{i:02d}" for i in range(50)]
    d.rows.update({c: row(c, 0.5) for c in d.candidates})
    d.rules = DecisionRules(cap=15, confirm_sources=2, confirm_quotes=2)
    bs = make_batches(d, 8, seed="r1")
    accounts = [b for b in bs if b.targets]
    assert len(accounts) == 7 and bs[-1].segments == SEG and bs[-1].targets == []
    assert sum(b.quota for b in accounts) == 15
    assert [c for b in accounts for c in b.targets] != d.candidates                # 섞임
    assert make_batches(d, 8, seed="r1")[0].targets == bs[0].targets              # 같은 실행이면 같음


def test_hypothesis_candidates_come_from_next_survey(d):
    out = OrchestratorBatch(decisions=[dec("S-1", CONFIRM, ["R:s:1:Q9"], reason="공급 지연 가설", codes=["C10"])],
                            note="")
    ok, problems = check_batch(out, ["S-1"], [], 1, d)
    hs = hypothesis_candidates(finalize(ok, ["S-1"], [], 1, d, batch=1, by="AI", problems=problems, tools={}))
    assert hs[0]["id"] == "H1" and hs[0]["text"].startswith("공급 지연 가설") and "D4" in hs[0]["text"]
    assert hs[0]["cause_codes"] == ["C10"]


def test_full_scale_estimate():
    e = estimate_full_scale(cap=15, multiple=3, random_share=1 / 3, segments=1, batch_size=8, calls_per_batch=3,
                            cost_per_call=0.004)
    assert e["candidates"] == 50 and e["batches"] == 8 and e["calls"] == 24 and e["cost"] == 0.096


# --------------------------------------------------------------------------- 에이전트 경로 (가짜 모델)


def test_agent_path_with_scripted_model(d):
    pytest.importorskip("agents")
    from agents.testing import ScriptedModel, assistant_message, function_call

    from axagent.boundary import DATA_RULE, Guard, Masker
    from axagent.decide.orchestrator import make_ask
    from axagent.llm import LLM, FakeProvider
    from axagent.refdata import load_refdata

    final = {"decisions": [
        {"target": "S-1", "action": CONFIRM, "reason": "인화지 지연이 설문과 메모 두 곳에서 보여 처방 확정",
         "evidence_ids": ["R:s:1:Q9", "M:m:1"], "cause_codes": ["C10"]},
        {"target": "S-2", "action": INTERVIEW, "reason": "기기 문제만 보여 원인을 직접 확인",
         "evidence_ids": ["R:s:2:Q9"], "cause_codes": ["C11"]}], "note": ""}
    model = ScriptedModel([[function_call("search_texts", {"query": "인화지", "customer_code": "S-1"}, call_id="c1")],
                           [assistant_message(json.dumps(final, ensure_ascii=False))]])
    log = ToolLog()
    llm = LLM(FakeProvider(model="fake-1"), db_path=":memory:", cache=False, max_calls_per_run=10)
    ask = make_ask(d, masker=Masker(), guard=Guard(load_refdata().banned), llm=llm, run_id="r1", model=model,
                   model_name="fake-1", effort="medium", max_turns=6, log=log, batch=1)
    r = run_batch(Batch(1, T, [], 1), d, ask=ask, log=log)
    by = {f.target: f for f in r.finals}
    assert by["S-1"].action == CONFIRM and by["S-1"].proposed_by == "AI"
    assert by["S-1"].tools == ["원문 검색(query=인화지, customer_code=S-1)"]
    assert by["S-2"].action == INTERVIEW                                         # 수신 동의 있음
    assert r.log["model_calls"] == 2 and r.log["tool_calls"][0]["ids"] == ["R:s:1:Q9", "M:m:1"]
    call = model.calls[0]
    assert DATA_RULE in call.system_instructions and "[공통 원칙]" in call.system_instructions
    assert call.model_settings.store is False and call.model_settings.reasoning.effort == "medium"
    assert "무작위" not in str(call.input)
    assert llm.spent("r1")[0] == 2                                                # 호출 기록과 상한에 들어감


def test_agent_turn_cap_falls_back_to_rules(d):
    pytest.importorskip("agents")
    from agents.testing import ScriptedModel, function_call

    from axagent.boundary import Guard, Masker
    from axagent.decide.orchestrator import make_ask
    from axagent.llm import LLM, FakeProvider
    from axagent.refdata import load_refdata

    model = ScriptedModel([[function_call("get_stats", {"customer_type": KIOSK}, call_id=f"c{i}")] for i in range(5)])
    log = ToolLog()
    ask = make_ask(d, masker=Masker(), guard=Guard(load_refdata().banned), llm=LLM(FakeProvider(), cache=False),
                   run_id="r1", model=model, model_name="fake-1", effort=None, max_turns=2, log=log, batch=1)
    r = run_batch(Batch(1, T, [], 1), d, ask=ask, log=log)
    assert "규칙 기반 결정으로 대신함" in r.log["fallback"] and all(f.proposed_by == "규칙" for f in r.finals)


# --------------------------------------------------------------------------- 파이프라인과 화면


def test_pipeline_rules_mode_and_board(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from test_review import _demo_seed

    from axagent.llm import LLM
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    files = _demo_seed().write_files(tmp_path / "files")
    store = Store(tmp_path / "d.sqlite")
    runner = Runner(store, LLM(demo_provider(), db_path=tmp_path / "d.sqlite", cache=False), registry())
    rid = runner.start("survey", {"inputs": files, "llm_mapping": False, "llm_provider": DEMO,
                                  "raw_dir": str(tmp_path / "raw")})
    runner.run(rid)
    for _ in range(3):
        run = runner.approve(rid, by="t")
    assert run["status"] == "waiting_approval" and run["current_step"] == "actionplan"           # 처방 실행 승인 ②에서 기다림
    decisions = store.get(rid, "orchestrator_decisions")
    assert decisions and all(f["reason"] and f["evidence_ids"] for f in decisions if f["action"])
    assert all(e["text"] for f in decisions for e in f["evidence"])
    assert "김가상" not in json.dumps(decisions, ensure_ascii=False)
    log = store.get(rid, "orchestrator_log")
    assert log["mode"] == "규칙" and log["full_scale_estimate"]["candidates"] == 50
    assert store.pending_approval(rid)["step"] == "actionplan"     # 결정 바로 뒤 승인은 없고, 고객에게 나가기 전 승인 ②에서 멈춤

    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "d.sqlite"))

    def app():
        from axagent.ui import progress

        progress.render()

    at = AppTest.from_function(app, default_timeout=30)
    at.run()
    assert not at.exception
    assert any("오케스트레이터 결정 (읽기 전용)" in m.value for m in at.markdown)


def test_ids_in_input_match_index_exactly(d):
    """입력의 데이터 태그와 근거 목록에 보이는 ID가 색인의 ID와 글자 하나까지 같다."""
    import re

    d.index.add(item("R:응답.csv#csv:38:Q9", "설문 응답", "S-1", text="인화지가 늦어요"))
    d.causes["S-1"] = [{"item_id": "R:응답.csv#csv:38:Q9", "kind": "자유응답", "text": "인화지가 늦어요",
                        "codes": [{"code": "C10", "quote": "인화지가 늦어요"}]}]
    text = batch_input(["S-1"], [], 1, d)
    ids = re.findall(r'id="([^"]+)"', text) + re.findall(r"[RMOD]:[^\s,\]\"<>]+", text)
    assert "R:응답.csv#csv:38:Q9" in ids
    assert all(d.index.get(i) for i in ids), [i for i in ids if not d.index.get(i)]


def test_tool_names_follow_api_pattern(d):
    """도구 이름은 API 규칙(^[a-zA-Z0-9_-]+$)을 따라야 한다. 한국어 이름은 400 오류가 난다."""
    import re

    pytest.importorskip("agents")
    from axagent.boundary import Masker
    from axagent.decide.orchestrator import make_tools

    names = [t.name for t in make_tools(d, Masker(), ToolLog(), 1)]
    assert names == ["search_texts", "search_cases", "get_stats", "get_account", "view_group_cases"]   # 8부 사례 보기
    assert all(re.fullmatch(r"[a-zA-Z0-9_-]+", n) for n in names)


@pytest.mark.parametrize("raw,want", [("거래처 K-03", "K-03"), ("K-03 (키오스크와 사진관)", "K-03"),
                                      ("세그먼트 개인 고객", "개인 고객"), (" S-1 ", "S-1")])
def test_target_names_copied_from_headings_are_accepted(d, raw, want):
    from axagent.decide.orchestrator import normalize_target

    assert normalize_target(raw) == want


def test_model_factory_is_called_per_ask(d):
    """비동기 클라이언트를 루프마다 새로 만들도록 모델 함수를 호출마다 부른다 (실제 시험의 'Event loop is closed')."""
    pytest.importorskip("agents")
    from agents.testing import ScriptedModel, assistant_message

    from axagent.boundary import Guard, Masker
    from axagent.decide.orchestrator import make_ask
    from axagent.llm import LLM, FakeProvider
    from axagent.refdata import load_refdata

    bad = {"decisions": [{"target": "거래처 S-9", "action": INTERVIEW, "reason": "x", "evidence_ids": ["R:s:1:Q9"],
                          "cause_codes": []}], "note": ""}
    good = {"decisions": [{"target": "거래처 S-1", "action": INTERVIEW, "reason": "x", "evidence_ids": ["R:s:1:Q9"],
                           "cause_codes": []},
                          {"target": "S-2", "action": CONFIRM, "reason": "y", "evidence_ids": ["R:s:2:Q9"],
                           "cause_codes": ["C11"]}], "note": ""}
    made = []

    def factory():
        made.append(1)
        return ScriptedModel([[assistant_message(json.dumps(bad if len(made) == 1 else good, ensure_ascii=False))]])

    log = ToolLog()
    ask = make_ask(d, masker=Masker(), guard=Guard(load_refdata().banned), llm=LLM(FakeProvider(), cache=False),
                   run_id="r1", model=factory, model_name="fake-1", effort=None, max_turns=4, log=log, batch=1)
    r = run_batch(Batch(1, T, [], 2), d, ask=ask, log=log)
    assert len(made) == 2 and r.log["retried"] and "fallback" not in r.log
    assert {f.target for f in r.finals if f.action} == {"S-1", "S-2"}



def test_metric_rows_count_for_d4_only_when_metric_fell(d):
    """주문, 기기 기록 근거는 매출 지표가 기준 이상 떨어졌을 때만 D4 출처로 센다 (실제 모델 시험에서 찾은 문제)."""
    out = OrchestratorBatch(decisions=[dec("S-1", CONFIRM, ["R:s:1:Q9", "O:o:1"], codes=["C10"])], note="")
    d.rows["S-1"]["metric_change"] = 0.11                          # 오름
    ok, problems = check_batch(out, ["S-1"], [], 1, d)
    f = finalize(ok, ["S-1"], [], 1, d, batch=1, by="AI", problems=problems, tools={})[0]
    assert f.action == NEXT_SURVEY and "D4 출처로 세지 않음" in f.changes[0] and "+11%" in f.changes[0]
    d.rows["S-1"]["metric_change"] = -0.25                         # 25% 하락
    f = finalize(ok, ["S-1"], [], 1, d, batch=1, by="AI", problems=problems, tools={})[0]
    assert (f.action, f.status) == (CONFIRM, PASS) and f.sources == ["설문 응답", "주문"]



def test_blocked_output_is_asked_once_more(d):
    from axagent.boundary.agents_setup import AgentBlocked

    pytest.importorskip("agents")
    calls = []
    good = OrchestratorBatch(decisions=[dec("S-1", INTERVIEW, ["R:s:1:Q9"]), dec("S-2", CONFIRM, ["R:s:2:Q9"], codes=["C11"])], note="")

    def ask(text):
        calls.append(text)
        if len(calls) == 1:
            raise AgentBlocked("에이전트 오케스트레이터 출력이 막혔습니다: {'pii_left': True}")
        return good, {"model_calls": 1, "cost": 0.0}

    r = run_batch(Batch(1, T, [], 2), d, ask=ask, log=ToolLog())
    assert len(calls) == 2 and "출력 검사에서 막혔다" in calls[1] and "fallback" not in r.log
    assert r.log["blocked"] and {f.target for f in r.finals if f.action} == {"S-1", "S-2"}



def test_quota_keeps_agent_chosen_checks_before_d4_downgrades(d):
    """D4로 바뀐 '다음 설문에서 확인'이 오케스트레이터가 직접 고른 조사를 밀어내지 않는다 (실제 모델 시험에서 찾은 문제)."""
    d.rows["S-2"]["score"] = 0.9                       # 점수는 S-2가 높다
    out = OrchestratorBatch(decisions=[dec("S-1", NEXT_SURVEY, ["R:s:1:Q9"]), dec("S-2", CONFIRM, ["R:s:2:Q9"], codes=["C11"])],
                            note="")
    ok, problems = check_batch(out, T, [], 1, d)
    by = {f.target: f for f in finalize(ok, T, [], 1, d, batch=1, by="AI", problems=problems, tools={})}
    assert by["S-1"].action == NEXT_SURVEY and by["S-2"].status == HELD


# --------------------------------------------------------------------------- 관찰 유지 (11/19 추가)


def test_watch_is_allowed_and_not_counted_in_d3(d):
    from axagent.decide.orchestrator import WATCH

    d.rows["S-1"]["stage"], d.rows["S-2"]["stage"] = "정상", "주의"
    d.rows["S-1"]["signals"] = {"응답 지연": 0.0, "구조적 공백": 0.0}     # 원인 코드 글 하나만 있는 건강한 거래처
    out = OrchestratorBatch(decisions=[dec("S-1", WATCH, ["R:s:1:Q9"], reason="신호가 약하고 매출 지표도 괜찮음"),
                                       dec("S-2", WATCH, ["R:s:2:Q9"], reason="같은 이유"),
                                       dec("개인 고객", WATCH, ["R:p:1:Q9"], reason="원인 응답이 적음")], note="")
    ok, problems = check_batch(out, T, SEG, 0, d, investigated={"S-1", "S-2"})   # 몫이 0이어도 관찰 유지는 된다
    assert problems == []
    finals = finalize(ok, T, SEG, 0, d, batch=1, by="AI", problems=problems, tools={})
    assert [f.action for f in finals] == [WATCH, WATCH, WATCH] and all(f.status == PASS for f in finals)


def test_watch_needs_reason_and_evidence(d):
    from axagent.decide.orchestrator import WATCH

    out = OrchestratorBatch(decisions=[dec("S-1", WATCH, []), dec("S-2", WATCH, ["R:s:2:Q9"], reason="")], note="")
    _, problems = check_batch(out, T, [], 1, d)
    assert any("S-1: 근거 ID가 없음" in p for p in problems) and any("S-2: 이유가 없음" in p for p in problems)


@pytest.mark.parametrize("stage,change,why", [("끊김", None, "끊김 단계라"), ("주의", -0.25, "25% 떨어져")])
def test_watch_is_blocked_for_cut_or_falling_accounts(d, stage, change, why):
    from axagent.decide.orchestrator import WATCH

    d.rows["S-1"]["stage"], d.rows["S-1"]["metric_change"] = stage, change
    out = OrchestratorBatch(decisions=[dec("S-1", WATCH, ["R:s:1:Q9"])], note="")
    ok, problems = check_batch(out, ["S-1"], [], 1, d)
    assert "S-1" not in ok and any(why in p and "관찰 유지(조치 없음)로 넘길 수 없음" in p for p in problems)


def test_watch_split_by_top_and_random(d):
    from axagent.decide.orchestrator import WATCH, watch_split

    d.rows["S-1"]["stage"] = d.rows["S-2"]["stage"] = "정상"
    out = OrchestratorBatch(decisions=[dec("S-1", INTERVIEW, ["R:s:1:Q9"]), dec("S-2", WATCH, ["R:s:2:Q9"])], note="")
    ok, problems = check_batch(out, T, [], 1, d, investigated={"S-2"})
    w = watch_split(finalize(ok, T, [], 1, d, batch=1, by="AI", problems=problems, tools={}), d)
    assert w == {"top": 0, "top_total": 1, "random": 1, "random_total": 1}


# --------------------------------------------------------------------------- D4: 원인 코드가 붙은 글만


def test_confirm_requires_cause_code(d):
    out = OrchestratorBatch(decisions=[dec("S-1", CONFIRM, ["R:s:1:Q9", "M:m:1"])], note="")
    ok, problems = check_batch(out, ["S-1"], [], 1, d)
    assert "S-1" not in ok and any("원인 코드북의 원인 코드가 필요" in p for p in problems)


def test_d4_counts_only_texts_with_the_decided_cause(d):
    """설문 응답과 영업 메모는 처방 확정의 원인 코드가 붙은 글만 출처로 센다."""
    out = OrchestratorBatch(decisions=[dec("S-1", CONFIRM, ["R:s:1:Q9", "M:m:1"], codes=["C11"])], note="")
    ok, problems = check_batch(out, ["S-1"], [], 1, d)
    f = finalize(ok, ["S-1"], [], 1, d, batch=1, by="AI", problems=problems, tools={})[0]
    assert f.action == NEXT_SURVEY and "원인 코드 C11가 붙지 않은 글 2개" in f.changes[0]



# --------------------------------------------------------------------------- 관찰 유지 보강: 조사 뒤에만, 긴급 코드 막기


def test_watch_on_signaled_account_needs_investigation(d):
    """무응답이나 원인 코드 글이 있는 거래처는 도구로 조사한 뒤에만 관찰 유지 (실제 모델 시험의 K-07)."""
    from axagent.decide.orchestrator import WATCH

    d.rows["S-1"]["stage"] = "주의"
    d.rows["S-1"]["signals"] = {"응답 지연": 0.0, "구조적 공백": 0.0}     # 원인 코드(C10) 글 하나만 있다
    out = OrchestratorBatch(decisions=[dec("S-1", WATCH, ["R:s:1:Q9"], reason="매출이 괜찮음")], note="")
    ok, problems = check_batch(out, ["S-1"], [], 1, d, investigated=set())
    assert "S-1" not in ok and any("도구(get_account나 search_texts)로 조사한 뒤 다시 판단" in p for p in problems)
    ok, problems = check_batch(out, ["S-1"], [], 1, d, investigated={"S-1"})
    assert "S-1" in ok and problems == []


def test_watch_blocked_when_urgent_c16_text(d):
    from axagent.decide.orchestrator import WATCH

    d.causes["S-2"] = [{"item_id": "R:s:2:Q9", "kind": "자유응답", "text": "기기 반납할까 해요",
                        "codes": [{"code": "C16", "quote": "기기 반납"}]}]
    out = OrchestratorBatch(decisions=[dec("S-2", WATCH, ["R:s:2:Q9"])], note="")
    ok, problems = check_batch(out, ["S-2"], [], 1, d, investigated={"S-2"})
    assert "S-2" not in ok and any("긴급 코드(C16)" in p for p in problems)


def test_investigation_counts_from_tool_log_and_shows_on_decision(d):
    from axagent.decide.orchestrator import WATCH, investigated_targets

    d.rows["S-1"]["signals"] = {"응답 지연": 0.0, "구조적 공백": 0.0}
    log = ToolLog()
    log.add(1, "원문 검색", {"query": "인화지", "customer_code": ""}, ["R:s:1:Q9"])    # 결과에 S-1 자료
    log.add(1, "거래처 보기", {"customer_code": "거래처 S-2"}, [])
    assert investigated_targets(log, 1, d) == {"S-1", "S-2"}
    answers = [OrchestratorBatch(decisions=[dec("S-1", WATCH, ["R:s:1:Q9"], reason="조사해 보니 일시적"),
                                            dec("S-2", INTERVIEW, ["R:s:2:Q9"])], note="")]

    def ask(text):
        return answers[0], {"model_calls": 1, "cost": 0.0}

    r = run_batch(Batch(1, T, [], 1), d, ask=ask, log=log)
    by = {f.target: f for f in r.finals}
    assert by["S-1"].action == WATCH and by["S-1"].investigated and by["S-1"].tools
    assert by["S-2"].investigated



def test_watch_blocked_for_cause_text_with_behavior_signal_even_after_investigation(d):
    """원인 코드 글과 무응답, 응답 지연, 형식적 응답이 함께 있으면 조사해도 관찰 유지 불가 (숨은 문제의 전형, K-07)."""
    from axagent.decide.orchestrator import WATCH

    d.rows["S-1"]["signals"] = {"응답 지연": 0.0, "구조적 공백": 1.0}     # 무응답과 원인 코드(C10) 글
    out = OrchestratorBatch(decisions=[dec("S-1", WATCH, ["R:s:1:Q9"], reason="매출이 괜찮음")], note="")
    ok, problems = check_batch(out, ["S-1"], [], 1, d, investigated={"S-1"})
    assert "S-1" not in ok and any("숨은 문제의 전형" in p and "구조적 공백" in p for p in problems)


# --------------------------------------------------------------------------- 드러난 문제는 코드가 처방 확정


def test_known_problem_is_confirmed_by_code(d):
    from axagent.decide.orchestrator import code_decisions

    d.rows["S-1"]["metric_change"] = -0.4
    d.known = {"S-1": {"cause": "C10", "tied": [], "counts": {"C10": 2},
                       "evidence": {"C10": ["R:s:1:Q9", "M:m:1"]}}}
    f = code_decisions(d)[0]
    assert (f.action, f.status, f.proposed_by, f.route) == (CONFIRM, PASS, "코드", "확인된 문제(코드 판단)")
    assert f.cause_codes == ["C10"] and set(f.sources) >= {"설문 응답", "영업 메모", "주문"}
    assert "D4 충족" in f.reason and "40% 하락" in f.reason


def test_known_problem_with_tied_causes_goes_to_agent_outside_d3(d):
    d.known = {"S-2": {"cause": None, "tied": ["C10", "C11"], "counts": {"C10": 1, "C11": 1}, "evidence": {}}}
    d.known_ties = {"S-2"}
    text = batch_input(["S-2"], [], 0, d)
    assert "확인된 문제" in text and "C10 1개" in text
    out = OrchestratorBatch(decisions=[dec("S-2", INTERVIEW, ["R:s:2:Q9"])], note="")
    ok, problems = check_batch(out, ["S-2"], [], 0, d)                 # 몫이 0이어도 상한에 세지 않는다
    assert problems == []
    f = finalize(ok, ["S-2"], [], 0, d, batch=1, by="AI", problems=problems, tools={})[0]
    assert f.action == INTERVIEW and f.route == "확인된 문제(원인 갈림)"


# --------------------------------------------------------------------------- 비용 상한에 닿아도 결정은 남긴다


def test_budget_stop_keeps_first_answer_and_marks_rest(d):
    """상한에 닿으면 첫 답에서 검사를 통과한 결정은 남기고, 못 끝낸 대상은 '확인 필요'(비용 상한)."""
    from axagent.decide.orchestrator import NEEDS_CHECK
    from axagent.llm.budget import BudgetExceeded

    calls = []

    def ask(text):
        calls.append(text)
        if len(calls) == 1:            # 첫 답: S-1은 통과, S-2는 문제(근거 없음) → 다시 묻는 중에 상한
            return OrchestratorBatch(decisions=[dec("S-1", INTERVIEW, ["R:s:1:Q9"]), dec("S-2", INTERVIEW, [])],
                                     note=""), {"model_calls": 1, "cost": 0.01}
        raise BudgetExceeded("실행 r1의 LLM 비용 $0.060이 상한 $0.06에 닿았습니다 (AX_MAX_COST_USD)")

    r = run_batch(Batch(1, T, [], 2), d, ask=ask, log=ToolLog())
    by = {f.target: f for f in r.finals}
    assert by["S-1"].action == VISIT_INTERVIEW
    assert by["S-2"].status == NEEDS_CHECK and "비용 상한" in by["S-2"].problems[0]
    assert "AX_MAX_COST_USD" in r.log["budget_stopped"]


def test_budget_stop_before_any_answer_marks_all(d):
    from axagent.decide.orchestrator import NEEDS_CHECK
    from axagent.llm.budget import BudgetExceeded

    def ask(text):
        raise BudgetExceeded("실행 r1의 LLM 호출이 상한 3번에 닿았습니다 (AX_MAX_CALLS)")

    r = run_batch(Batch(1, T, SEG, 1), d, ask=ask, log=ToolLog())
    assert [f.status for f in r.finals] == [NEEDS_CHECK] * 3


def test_budget_stopped_run_is_saved_and_shown_on_board(tmp_path, monkeypatch):
    """파이프라인 단계가 실패하지 않고 끝난 결정을 저장하며, 회차 진행판에 '일부만 처리됨'이 보인다."""
    from streamlit.testing.v1 import AppTest
    from test_review import _demo_seed

    import axagent.decide.orchestrator as orch
    from axagent.llm import LLM
    from axagent.llm.budget import BudgetExceeded
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    def fake_make_ask(d, **kw):
        def ask(text):
            raise BudgetExceeded("실행 r1의 LLM 비용이 상한에 닿았습니다 (AX_MAX_COST_USD)")
        return ask

    monkeypatch.setattr(orch, "make_ask", fake_make_ask)
    files = _demo_seed().write_files(tmp_path / "files")
    store = Store(tmp_path / "d.sqlite")
    class AgentStub:                       # 에이전트 모드를 열기만 한다(make_ask를 바꿔 끼워 모델은 만들지 않음)
        name, model = "openai", "gpt-5-mini"

        def agent_model(self, m):
            raise AssertionError("모델을 만들면 안 됨")

    runner = Runner(store, LLM(demo_provider(), db_path=tmp_path / "d.sqlite", cache=False, agent_provider=AgentStub()),
                    registry())
    rid = runner.start("survey", {"inputs": files, "llm_mapping": False, "llm_provider": DEMO,
                                  "raw_dir": str(tmp_path / "raw"), "orchestrator": "agent"})
    runner.run(rid)
    for _ in range(4):
        run = runner.approve(rid, by="t")
        if run["status"] != "waiting_approval":
            break
    assert run["status"] == "done", run.get("error")
    log = store.get(rid, "orchestrator_log")
    assert log["partial"] == "비용 상한으로 일부만 처리됨"
    decisions = store.get(rid, "orchestrator_decisions")
    assert decisions and any(f["status"] == "확인 필요" for f in decisions)
    assert all(f["status"] == "확인 필요" and "비용 상한" in f["problems"][0] for f in decisions
               if f["route"] == "사각지대 후보")
    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "d.sqlite"))

    def app():
        from axagent.ui import progress

        progress.render()

    at = AppTest.from_function(app, default_timeout=30)
    at.run()
    assert not at.exception, at.exception
    assert any("비용 상한으로 일부만 처리됨" in w.value for w in at.warning), [w.value for w in at.warning]


# --------------------------------------------------------------------------- D3 남은 자리 채우기


def _held(target, proposed, held, batch, score=0.5):
    from axagent.decide.orchestrator import FinalDecision

    return FinalDecision(target=target, kind="거래처", proposed_action=proposed, action=None, status="보류",
                         changes=["D3 상한 몫(1곳)을 넘어 이번 회차에는 보류"], held_action=held, batch=batch,
                         score=score)


def test_fill_d3_uses_free_slots_model_choice_first_then_rank(d):
    """묶음 1에서 몫을 넘어 보류된 곳은, 다른 묶음이 몫을 다 쓰지 않았으면 남은 자리로 채운다.
    오케스트레이터가 직접 고른 것(S-2)이 D4로 바뀐 것(S-1)보다 먼저다. S-1이 후보 순위는 더 높아도 그렇다."""
    from axagent.decide.orchestrator import D3_FILLED_NOTE, FinalDecision, fill_d3

    d.rules = DecisionRules(cap=2, confirm_sources=2, confirm_quotes=2)
    used = FinalDecision(target="S-3", kind="거래처", proposed_action=INTERVIEW, action=VISIT_INTERVIEW,
                         status="바뀜", batch=2)
    a = _held("S-1", "처방 확정", NEXT_SURVEY, 1)          # D4가 바꾼 것
    b = _held("S-2", NEXT_SURVEY, NEXT_SURVEY, 1)          # 오케스트레이터가 직접 고른 것
    finals = [used, a, b]
    assert fill_d3(finals, d) == ["S-2"]                   # 자리 1개
    assert b.action == NEXT_SURVEY and b.status == "바뀜" and b.changes == [D3_FILLED_NOTE] and b.held_action is None
    assert a.action is None and a.status == "보류"


def test_fill_d3_breaks_ties_by_candidate_rank(d):
    from axagent.decide.orchestrator import fill_d3

    d.rules = DecisionRules(cap=1, confirm_sources=2, confirm_quotes=2)
    later = _held("S-2", NEXT_SURVEY, NEXT_SURVEY, 1, score=0.9)   # 점수가 높아도 후보 순위는 S-1 다음
    first = _held("S-1", INTERVIEW, VISIT_INTERVIEW, 2, score=0.1)
    assert fill_d3([later, first], d) == ["S-1"] and first.action == VISIT_INTERVIEW


def test_fill_d3_does_nothing_when_cap_is_used(d):
    from axagent.decide.orchestrator import FinalDecision, fill_d3

    used = FinalDecision(target="S-3", kind="거래처", proposed_action=NEXT_SURVEY, action=NEXT_SURVEY,
                         status="통과")
    h = _held("S-1", NEXT_SURVEY, NEXT_SURVEY, 1)
    assert fill_d3([used, h], d) == [] and h.status == "보류"


def test_held_decision_keeps_its_action_for_later(d):
    r = run_batch(Batch(1, T, [], 1), d,
                  ask=lambda text: (OrchestratorBatch(decisions=[dec("S-1", NEXT_SURVEY, ["R:s:1:Q9"]),
                                                                 dec("S-2", INTERVIEW, ["R:s:2:Q9"])], note=""),
                                    {"model_calls": 1, "cost": 0.0}), log=ToolLog())
    held = [f for f in r.finals if f.status == "보류"]
    assert len(held) == 1 and held[0].held_action == INTERVIEW     # S-2는 수신 동의가 있어 인터뷰 그대로


def test_type_mismatched_codes_are_dropped_from_decisions():
    """결함 시험(11/20): 원인 코딩이 '유형 불일치'로 표시한 C07(제휴처 코드)이 확인 없이 승인되어 키오스크 가설로 넘어갔다."""
    from axagent.decide.orchestrator import FinalDecision, drop_type_mismatch
    from axagent.refdata import load_refdata

    f = FinalDecision(target="K-01", kind="거래처", customer_type="키오스크와 사진관", batch=1, status="통과",
                      action="다음 설문에서 확인", proposed_by="규칙", cause_codes=["C07", "C10"])
    assert drop_type_mismatch([f], load_refdata()) == 1
    assert f.cause_codes == ["C10"] and f.status == "바뀜" and "C07" in f.changes[-1]


def test_reason_drops_evidence_ids(d):
    """11/22 16부: 실제 실행 E·G·J에서 이유 글에 '설문(R:응답.csv#csv:6:Q9)과'처럼 근거 ID가 섞여 회차 진행판에 그대로 보였다.
    근거 ID는 evidence_ids로 따로 붙으므로 이유 글에서는 코드가 뺀다."""
    out = OrchestratorBatch(decisions=[dec("S-1", CONFIRM, ["R:s:1:Q9", "M:m:1"], codes=["C10"])], note="")
    out.decisions[0].reason = "설문(R:s:1:Q9)과 영업 메모(M:m:1)에 인화지 지연이 반복되어 처방 확정"
    ok, problems = check_batch(out, ["S-1"], [], 1, d)
    f = finalize(ok, ["S-1"], [], 1, d, batch=1, by="AI", problems=problems, tools={})[0]
    assert f.reason == "설문과 영업 메모에 인화지 지연이 반복되어 처방 확정"
    assert f.evidence_ids == ["R:s:1:Q9", "M:m:1"]           # 근거 ID 자체는 그대로 남는다


@pytest.mark.parametrize("text, want", [
    ("설문(R:응답.csv#csv:6:Q9)과 영업메모(M:영업메모.csv#csv:3)에 C10,C99 근거가 있고 매출 지표(D:기기.csv#csv:2 외)가 "
     "+0%로 안정해 관찰 유지.", "설문과 영업메모에 C10,C99 근거가 있고 매출 지표가 +0%로 안정해 관찰 유지."),
    ("필름 가격 부담(R:응답.csv#csv:36:Q9), 구매처 접근 어려움(R:응답.csv#csv:65:Q9) 확인돼 처방",
     "필름 가격 부담, 구매처 접근 어려움 확인돼 처방"),
    ("긴급 코드 C16(운영 지속 의향 낮음)이 있어 인터뷰(I:I-0129eef2 결과 반영)", "긴급 코드 C16(운영 지속 의향 낮음)이 있어 인터뷰(결과 반영)"),
    ("원인 코드 C10가 출처 2곳에서 확인되어 처방 확정 (K-03, 10:30)", "원인 코드 C10가 출처 2곳에서 확인되어 처방 확정 (K-03, 10:30)"),
])
def test_drop_evidence_ids_keeps_other_text(text, want):
    from axagent.decide.evidence import drop_evidence_ids, evidence_ids_in

    assert drop_evidence_ids(text) == want
    assert not evidence_ids_in(drop_evidence_ids(text))
