"""Agents SDK 경계 설정 (M4). 에이전트는 반드시 run_agent()로 돌린다.

세 곳에서 가린다.
- 도구 반환: masked_tool로 만든 도구는 돌려주는 값을 가린다.
- 에이전트 입력: run_agent가 입력을 가리고, 자유응답은 부르는 쪽이 quote()로 감싸 넘긴다.
- 에이전트 출력: run_agent가 최종 출력을 다시 가리고 금지 표현을 검사한다.

2차 차단은 SDK 가드레일로 한다. 입력에 가리지 않은 개인정보 형태가 남았거나, 출력에 할인 약속, 개인정보 요구,
가리지 않은 개인정보가 있으면 실행을 멈춘다.
출력에서 막는 개인정보는 실행별 사전(실제 이름, 주소, 상호)과 형태가 분명한 것(전화번호, 이메일, 주민번호, 카드번호,
계좌번호, 사업자번호, 도로명 주소)이다. 일반 이름 규칙('담당자 OOO' 같은 모양)에만 걸리면 막지 않고 그 부분을 가린 뒤
boundary.notes에 '확인 필요'를 남긴다. 오탐 하나로 실행 전체가 멈추지 않게 하려는 것이다.

추적은 세 겹으로 끈다. 환경 변수(OPENAI_AGENTS_DISABLE_TRACING=1), set_tracing_disabled(True),
RunConfig(tracing_disabled=True, trace_include_sensitive_data=False).
응답 저장도 끈다. ModelSettings.store는 기본값이 None이라 요청에서 빠지고, 그러면 OpenAI는 저장하는 쪽으로 본다.

상한
- 턴 수: max_turns. 넘으면 BudgetExceeded로 바꿔 올린다.
- 호출 수와 비용: 모델 호출마다 훅에서 LLM 계층의 호출 기록에 남기고(성공과 실패 모두), 부르기 전에 상한을 검사한다.
- 분당 요청 수와 토큰(AX_RPM, AX_TPM): 모델 호출마다 LLM 계층과 같은 제한기를 거친다(11/21).
- 동시 실행 수: LLM 계층과 같은 자리 수(semaphore)를 쓴다.

모델은 LLM.agent_model(공급자가 만든 클라이언트)로만 만든다. 가상 모델 모드에서는 에이전트 모델이 없어 실제 호출이 0이다.
"""

from __future__ import annotations

import asyncio
import functools
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any

from axagent.boundary.guard import ALL_TARGET, Guard, Violation
from axagent.boundary.masker import Masker, mask_patterns
from axagent.boundary.quoting import with_data_rule
from axagent.llm.budget import BudgetExceeded, estimate_tokens

os.environ.setdefault("OPENAI_AGENTS_DISABLE_TRACING", "1")

from agents import (  # noqa: E402  (환경 변수를 먼저 정한 뒤 불러온다)
    Agent,
    GuardrailFunctionOutput,
    InputGuardrailTripwireTriggered,
    MaxTurnsExceeded,
    ModelSettings,
    OutputGuardrailTripwireTriggered,
    RunConfig,
    RunContextWrapper,
    RunHooks,
    Runner,
    function_tool,
    input_guardrail,
    output_guardrail,
    set_tracing_disabled,
)

set_tracing_disabled(True)


@dataclass
class Boundary:
    """에이전트 실행 하나에 함께 다니는 경계 장치. Runner의 context로 넘긴다."""

    masker: Masker
    guard: Guard
    target: str = ALL_TARGET              # 금지 표현 적용 대상 (인터뷰어, 안내문, 전체 출력)
    llm: Any = None                       # 호출 기록과 상한을 쓰는 LLM 계층
    run_id: str | None = None
    task: str = "agent"
    violations: list[Violation] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)   # 막지 않고 가린 것 (확인 필요)


class AgentBlocked(RuntimeError):
    """가드레일이 에이전트 실행을 멈춤."""


def run_config(*, effort: str | None = None, model: str | None = None, max_tokens: int | None = None) -> RunConfig:
    """max_tokens는 호출 전 비용 예측에 쓴 최대 출력 토큰과 같은 값(예측이 실제 상한이 되게)."""
    kw: dict[str, Any] = {"store": False}
    if effort:
        kw["reasoning"] = {"effort": effort}
    if max_tokens:
        kw["max_tokens"] = max_tokens
    settings = ModelSettings(**kw)
    return RunConfig(model=model, model_settings=settings, tracing_disabled=True,
                     trace_include_sensitive_data=False)


# --------------------------------------------------------------------------- 도구 반환 가림


def masked_tool(masker: Masker, **tool_kwargs: Any):
    """도구 함수의 반환값을 가린 뒤 모델에 돌려주는 function_tool을 만든다."""

    def deco(fn):
        if asyncio.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def wrapper(*a, **k):
                return masker.mask_obj(await fn(*a, **k))
        else:
            @functools.wraps(fn)
            def wrapper(*a, **k):
                return masker.mask_obj(fn(*a, **k))
        return function_tool(wrapper, **tool_kwargs)

    return deco


# --------------------------------------------------------------------------- 가드레일 (2차 차단)


def _text_of(x: Any) -> str:
    if isinstance(x, str):
        return x
    if hasattr(x, "model_dump_json"):
        return x.model_dump_json()
    return str(x)


@input_guardrail(run_in_parallel=False)
def pii_input_guardrail(ctx: RunContextWrapper[Boundary], agent: Agent, input: Any) -> GuardrailFunctionOutput:
    """입력에 정규식으로 잡히는 개인정보 형태가 남아 있으면 멈춘다 (가림이 빠진 경로를 잡기 위한 2차 차단)."""
    text = _text_of(input)
    leaked = mask_patterns(text) != text
    return GuardrailFunctionOutput(output_info={"pii_left": leaked}, tripwire_triggered=leaked)


@output_guardrail
def boundary_output_guardrail(ctx: RunContextWrapper[Boundary], agent: Agent, output: Any) -> GuardrailFunctionOutput:
    b = ctx.context
    text = _text_of(output)
    violations = b.guard.check(b.masker.mask_text(text), b.target)
    b.violations = violations
    blocked = [v for v in violations if v.blocks]
    strong, weak = b.masker.leak_check(text)
    if weak:
        b.notes.append("확인 필요: 일반 이름 규칙에 걸린 표현을 가림 (실행별 사전과 분명한 개인정보 형태에는 걸리지 않음)")
    return GuardrailFunctionOutput(
        output_info={"blocked": [v.describe() for v in blocked], "pii_left": strong, "name_rule_only": weak},
        tripwire_triggered=bool(blocked) or strong,
    )


def guarded_agent(name: str, instructions: str, **kw: Any) -> Agent:
    """데이터 규칙과 가드레일을 붙인 에이전트."""
    return Agent(
        name=name,
        instructions=with_data_rule(instructions),
        input_guardrails=[pii_input_guardrail, *kw.pop("input_guardrails", [])],
        output_guardrails=[boundary_output_guardrail, *kw.pop("output_guardrails", [])],
        **kw,
    )


# --------------------------------------------------------------------------- 호출 기록과 상한


class BudgetHooks(RunHooks):
    """에이전트의 모델 호출도 LLM 계층의 호출 기록과 상한에 넣는다."""

    def __init__(self, boundary: Boundary):
        self.b = boundary
        self._t0: float | None = None
        self._est = 0.0                 # 지금 나간 호출의 예약 (끝나면 푼다)

    def _provider(self) -> Any:
        llm = self.b.llm
        return getattr(llm, "agent_provider", None) or getattr(llm, "provider", None)

    async def on_llm_start(self, context, agent, system_prompt, input_items) -> None:
        llm = self.b.llm
        self._model = None
        if llm is not None and hasattr(llm, "precheck"):
            m = getattr(agent, "model", None)
            model = m if isinstance(m, str) else getattr(m, "model", None) or self._provider().model
            text = (system_prompt or "") + json.dumps(input_items, ensure_ascii=False, default=str)
            self._est = llm.precheck(self.b.run_id, str(model), text, self.b.task, provider=self._provider()) or 0.0
            self._model = str(model)
            limiter = getattr(llm, "limiter", None)
            if limiter is not None:              # AX_RPM, AX_TPM: 구조화 호출과 같은 제한기
                await asyncio.to_thread(limiter.acquire, estimate_tokens(text))
        elif llm is not None and hasattr(llm, "_check_budget"):
            llm._check_budget(self.b.run_id)
        self._t0 = time.perf_counter()
        self._pending = True

    def log_failure(self, error: BaseException) -> None:
        """모델 호출이 실패해 on_llm_end가 안 불린 경우도 호출 기록에 실패로 남긴다(11/21 전체 장애 시험)."""
        llm = self.b.llm
        if not getattr(self, "_pending", False) or llm is None or not hasattr(llm, "_log"):
            return
        self._pending = False
        llm._log(self.b.run_id, self.b.task, type("AgentTurn", (), {"__name__": "AgentTurn"}),
                 self._model or str(getattr(self._provider(), "model", "")), None, cached=False, ok=False,
                 latency_ms=int((time.perf_counter() - (self._t0 or time.perf_counter())) * 1000),
                 error=f"{type(error).__name__}: {str(error)[:200]}", **self._prov_kw())

    def _prov_kw(self) -> dict:
        name = getattr(self._provider(), "name", None)
        return {"provider": name} if isinstance(name, str) else {}

    def release(self) -> None:
        llm = self.b.llm
        if self._est and llm is not None and hasattr(llm, "release"):
            llm.release(self.b.run_id, self._est)
        self._est = 0.0

    async def on_llm_end(self, context, agent, response) -> None:
        self._pending = False
        self.release()
        llm = self.b.llm
        if llm is None or not hasattr(llm, "_log"):
            return
        u = getattr(response, "usage", None)
        details_in = getattr(u, "input_tokens_details", None)
        details_out = getattr(u, "output_tokens_details", None)
        m = getattr(agent, "model", None)
        model = m if isinstance(m, str) else getattr(m, "model", None) or self._provider().model
        llm._log(self.b.run_id, self.b.task, type("AgentTurn", (), {"__name__": "AgentTurn"}),
                 str(model), None, cached=False, ok=True, **self._prov_kw(),
                 input_tokens=getattr(u, "input_tokens", None), output_tokens=getattr(u, "output_tokens", None),
                 cached_tokens=getattr(details_in, "cached_tokens", None),
                 reasoning_tokens=getattr(details_out, "reasoning_tokens", None),
                 latency_ms=int((time.perf_counter() - (self._t0 or time.perf_counter())) * 1000))


# --------------------------------------------------------------------------- 실행


def _max_tokens(boundary: Boundary) -> int | None:
    llm = boundary.llm
    return llm.max_output_for(boundary.task) if llm is not None and hasattr(llm, "max_output_for") else None


async def run_agent_async(agent: Agent, user_input: str, boundary: Boundary, *, max_turns: int = 12,
                          effort: str | None = None, model: Any = None, _holder: dict | None = None) -> Any:
    """입력을 가리고, 추적과 저장을 끄고, 상한과 가드레일을 건 채 에이전트를 돌린다. 최종 출력은 다시 가린다."""
    masked_input = boundary.masker.mask_text(user_input)
    slots = getattr(boundary.llm, "_slots", None)
    hooks = BudgetHooks(boundary)
    try:
        if slots is not None:
            await asyncio.to_thread(slots.acquire)
        try:
            result = await Runner.run(agent, masked_input, context=boundary, max_turns=max_turns,
                                      run_config=run_config(effort=effort, model=model, max_tokens=_max_tokens(boundary)),
                                      hooks=hooks)
        except Exception as e:
            hooks.log_failure(e)
            raise
        finally:
            hooks.release()             # 호출이 실패해 on_llm_end가 안 불려도 예약을 푼다
            if slots is not None:
                slots.release()
    except MaxTurnsExceeded as e:
        raise BudgetExceeded(f"에이전트 {agent.name}가 턴 상한 {max_turns}에 닿았습니다 (AX_MAX_TURNS)") from e
    except InputGuardrailTripwireTriggered as e:
        raise AgentBlocked(f"에이전트 {agent.name} 입력에 가리지 않은 개인정보 형태가 있어 멈췄습니다") from e
    except OutputGuardrailTripwireTriggered as e:
        info = e.guardrail_result.output.output_info
        raise AgentBlocked(f"에이전트 {agent.name} 출력이 막혔습니다: {info}") from e
    if _holder is not None:
        _holder["result"] = result
    return boundary.masker.mask_obj(result.final_output)


def run_agent(agent: Agent, user_input: str, boundary: Boundary, **kw: Any) -> Any:
    return asyncio.run(run_agent_async(agent, user_input, boundary, **kw))


def run_agent_with_result(agent: Agent, user_input: str, boundary: Boundary, **kw: Any) -> tuple[Any, Any]:
    """run_agent와 같고, 모델 호출 수와 도구 호출을 세려고 SDK 실행 결과도 함께 돌려준다."""
    holder: dict[str, Any] = {}

    async def go():
        out = await run_agent_async(agent, user_input, boundary, _holder=holder, **kw)
        return out

    out = asyncio.run(go())
    return out, holder.get("result")

