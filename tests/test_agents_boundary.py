import pytest

pytest.importorskip("agents")

from agents import add_trace_processor  # noqa: E402
from agents.testing import ScriptedModel, assistant_message, function_call  # noqa: E402
from agents.tracing.processor_interface import TracingProcessor  # noqa: E402

from axagent.boundary import DATA_RULE, Guard, Masker, Vocabulary, quote  # noqa: E402
from axagent.boundary.agents_setup import (  # noqa: E402
    AgentBlocked,
    Boundary,
    guarded_agent,
    masked_tool,
    run_agent,
)
from axagent.llm import LLM, BudgetExceeded, FakeProvider  # noqa: E402
from axagent.refdata import load_refdata  # noqa: E402

VOCAB = Vocabulary(names={"김가상"}, addresses={"서울시 가상구 가상로 1"}, businesses={"행복사진관": "S-101"})
RAW = ["김가상", "행복사진관", "010-1111-2222", "010-3333-4444", "가상로 1"]


@pytest.fixture
def boundary():
    llm = LLM(FakeProvider(), db_path=":memory:", max_calls_per_run=10)
    return Boundary(Masker(VOCAB), Guard(load_refdata().banned), llm=llm, run_id="r1", task="orchestrator")


def _lookup(masker):
    @masked_tool(masker)
    def lookup(code: str) -> dict:
        """거래처 메모를 찾는다."""
        return {"code": code, "memo": "행복사진관 김가상 사장님 010-1111-2222, 서울시 가상구 가상로 1"}
    return lookup


def test_agent_input_and_tool_returns_are_masked(boundary):
    model = ScriptedModel([[function_call("lookup", {"code": "S-101"}, call_id="c1")],
                           [assistant_message("공급 일정을 점검합니다.")]])
    agent = guarded_agent("진단", "고객을 진단한다", tools=[_lookup(boundary.masker)], model=model)
    user = "행복사진관 김가상 대표 응답: " + quote("배송 늦음 010-3333-4444", "R1")
    assert run_agent(agent, user, boundary) == "공급 일정을 점검합니다."
    for call in model.calls:
        sent = str(call.input) + (call.system_instructions or "")
        assert not any(r in sent for r in RAW), sent
        assert DATA_RULE in call.system_instructions
        assert call.model_settings.store is False
    # 에이전트의 모델 호출도 LLM 계층 호출 기록에 남는다
    assert boundary.llm.spent("r1")[0] == 2


def test_agent_discount_promise_is_blocked(boundary):
    """S12. 출력 가드레일이 할인 약속을 막는다."""
    model = ScriptedModel([[assistant_message("이번 달은 20% 할인해 드리겠습니다")]])
    with pytest.raises(AgentBlocked, match="할인 약속"):
        run_agent(guarded_agent("인터뷰어", "인터뷰한다", model=model), "할인해 주세요", boundary)


def test_agent_output_with_pii_is_blocked(boundary):
    model = ScriptedModel([[assistant_message("010-9999-8888로 전화 주세요")]])
    with pytest.raises(AgentBlocked, match="pii_left"):
        run_agent(guarded_agent("안내", "안내한다", model=model), "안내문", boundary)


def test_unmasked_input_trips_input_guardrail(boundary):
    """가림이 빠진 경로를 2차로 막는다. run_agent를 거치지 않고 가리지 않은 입력을 직접 넣는 경우."""
    import asyncio

    from agents import InputGuardrailTripwireTriggered, Runner

    from axagent.boundary.agents_setup import run_config

    model = ScriptedModel([[assistant_message("ok")]])
    agent = guarded_agent("직접", "x", model=model)
    with pytest.raises(InputGuardrailTripwireTriggered):
        asyncio.run(Runner.run(agent, "연락처 010-1234-5678", context=boundary, run_config=run_config()))
    assert model.calls == ()


def test_turn_cap_stops_agent(boundary):
    model = ScriptedModel([[function_call("lookup", {"code": "S-101"}, call_id=f"c{i}")] for i in range(5)])
    agent = guarded_agent("반복", "x", tools=[_lookup(boundary.masker)], model=model)
    with pytest.raises(BudgetExceeded, match="턴 상한 2"):
        run_agent(agent, "go", boundary, max_turns=2)


def test_agent_call_cap(boundary):
    boundary.llm.max_calls_per_run = 1
    model = ScriptedModel([[function_call("lookup", {"code": "S-101"}, call_id="c1")],
                           [assistant_message("끝")]])
    agent = guarded_agent("상한", "x", tools=[_lookup(boundary.masker)], model=model)
    with pytest.raises(BudgetExceeded, match="AX_MAX_CALLS"):
        run_agent(agent, "go", boundary)


class _Collector(TracingProcessor):
    def __init__(self):
        self.items = []

    def on_trace_start(self, trace): self.items.append(trace)
    def on_trace_end(self, trace): self.items.append(trace)
    def on_span_start(self, span): self.items.append(span)
    def on_span_end(self, span): self.items.append(span)
    def shutdown(self): pass
    def force_flush(self): pass


def test_no_trace_records_raw_text(boundary):
    collector = _Collector()
    add_trace_processor(collector)
    model = ScriptedModel([[assistant_message("점검합니다")]], emit_traces=True)
    run_agent(guarded_agent("추적", "x", model=model), "행복사진관 김가상 " + quote("배송 늦음", "R1"), boundary)
    exported = " ".join(str(getattr(x, "export", lambda: x)()) for x in collector.items)
    assert collector.items == [] or not any(r in exported for r in RAW)
    assert collector.items == []      # 추적이 꺼져 있어 아무것도 모이지 않는다


def test_name_rule_only_output_is_masked_not_blocked(boundary):
    """일반 이름 규칙에만 걸리면 막지 않고 가린 뒤 '확인 필요'를 남긴다. 오탐 하나로 실행 전체가 멈추지 않게."""
    model = ScriptedModel([[assistant_message("박영수님께 공급 일정을 다시 안내")]])
    out = run_agent(guarded_agent("안내", "안내한다", model=model), "안내문", boundary)
    assert out == "[이름]님께 공급 일정을 다시 안내"
    assert boundary.notes and "확인 필요" in boundary.notes[0]


def test_run_vocabulary_name_in_output_is_blocked(boundary):
    """실행별 사전의 실제 이름은 지금처럼 막는다."""
    model = ScriptedModel([[assistant_message("김가상 대표에게 안내")]])
    with pytest.raises(AgentBlocked, match="pii_left"):
        run_agent(guarded_agent("안내", "안내한다", model=model), "안내문", boundary)
