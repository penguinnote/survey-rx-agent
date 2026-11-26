"""모델 호출 경로 점검 (11/21 3부 A). 모든 모델 호출이 공통 클라이언트(LLM 계층)를 거친다.

- 모델 클라이언트(OpenAI, AsyncOpenAI, Anthropic, 에이전트 모델)는 llm/providers.py에서만 만든다.
- Agents SDK 실행(Runner.run)은 boundary/agents_setup.py의 run_agent_async에서만 한다(가림, 가드레일, 추적과 저장 끔, 상한).
- 가상 모델 모드에서는 에이전트 모드를 줘도 실제 클라이언트를 만들지 않는다(11/21 장애 시험에서 실제 키로 2번 나간 일).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CLIENTS = {"OpenAI", "AsyncOpenAI", "AzureOpenAI", "AsyncAzureOpenAI", "Anthropic", "AsyncAnthropic",
           "AnthropicBedrock", "AnthropicVertex", "OpenAIResponsesModel", "OpenAIChatCompletionsModel", "LitellmModel"}
RUNS = {"run", "run_sync", "run_streamed"}
CLIENT_HOME = ROOT / "src/axagent/llm/providers.py"
RUNNER_HOME = ROOT / "src/axagent/boundary/agents_setup.py"


def _files():
    for base in ("src", "scripts"):
        yield from sorted((ROOT / base).rglob("*.py"))


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def test_model_clients_are_built_only_in_the_common_client():
    bad = []
    for f in _files():
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = _name(node.func)
            if name in CLIENTS and f != CLIENT_HOME:
                bad.append(f"{f.relative_to(ROOT)}:{node.lineno} {name}(...)")
            if (name in RUNS and isinstance(node.func, ast.Attribute) and _name(node.func.value) == "Runner"
                    and f != RUNNER_HOME):
                bad.append(f"{f.relative_to(ROOT)}:{node.lineno} Runner.{name}(...)")
    assert not bad, "공통 클라이언트 밖에서 모델 클라이언트를 만들거나 에이전트를 돌림: " + ", ".join(bad)


def test_runner_run_only_inside_run_agent_async():
    tree = ast.parse(RUNNER_HOME.read_text(encoding="utf-8"))
    where = [fn.name for fn in ast.walk(tree) if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
             for n in ast.walk(fn) if isinstance(n, ast.Call) and _name(n.func) in RUNS
             and isinstance(n.func, ast.Attribute) and _name(n.func.value) == "Runner"]
    assert where == ["run_agent_async"]


def test_fake_llm_has_no_agent_model():
    from axagent.llm import LLM, LLMError
    from axagent.llm.demo import demo_provider
    from axagent.llm.providers import FakeProvider

    for p in (FakeProvider(), demo_provider()):
        llm = LLM(p, cache=False)
        assert llm.can_run_agents is False
        with pytest.raises(LLMError, match="가상 모델"):
            llm.agent_model("gpt-5-mini")


def test_openai_agent_model_comes_from_provider(monkeypatch):
    """에이전트 모델의 비동기 클라이언트도 공급자가 같은 주소와 재시도 횟수로 만든다."""
    import openai

    from axagent.llm import LLM
    from axagent.llm.providers import OpenAIProvider

    seen = []

    class Spy:
        def __init__(self, **kw):
            seen.append(kw)

    monkeypatch.setattr(openai, "OpenAI", Spy)
    monkeypatch.setattr(openai, "AsyncOpenAI", Spy)
    llm = LLM(OpenAIProvider("gpt-5-mini", base_url="http://127.0.0.1:9/v1", http_retries=4), cache=False)
    assert llm.can_run_agents
    m = llm.agent_model("gpt-5")
    assert m.model == "gpt-5"
    assert seen[-1] == {"max_retries": 4, "base_url": "http://127.0.0.1:9/v1"}


def test_fake_mode_forced_agent_builds_no_client_and_runs_rules(tmp_path, monkeypatch):
    """config에 orchestrator='agent'를 줘도 가상 모델이면 실제 클라이언트를 만들지 않고 규칙으로 돌린다."""
    import openai
    from test_review import _demo_seed

    from axagent.llm import LLM
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.pipelines.survey import ORCH_NO_AGENT
    from axagent.state import Runner, Store

    def boom(*a, **k):
        raise AssertionError("가상 모델 모드에서 실제 클라이언트를 만듦")

    monkeypatch.setattr(openai, "OpenAI", boom)
    monkeypatch.setattr(openai, "AsyncOpenAI", boom)
    files = _demo_seed().write_files(tmp_path / "files")
    store = Store(tmp_path / "d.sqlite")
    runner = Runner(store, LLM(demo_provider(), db_path=tmp_path / "d.sqlite", cache=False), registry())
    rid = runner.start("survey", {"inputs": files, "llm_mapping": False, "llm_provider": DEMO,
                                  "raw_dir": str(tmp_path / "raw"), "orchestrator": "agent"})
    run = runner.run(rid)
    for _ in range(4):
        if store.get(rid, "orchestrator_log") or run["status"] != "waiting_approval":
            break
        run = runner.approve(rid, by="t")
    log = store.get(rid, "orchestrator_log")
    assert log and log["mode"] == "규칙" and log["mode_note"] == ORCH_NO_AGENT, (run["status"], run.get("error"))
    rows = store.db.execute("SELECT COUNT(*) FROM llm_calls WHERE task = 'orchestrate'").fetchone()
    assert rows[0] == 0


def test_agent_calls_use_rate_limiter_and_real_provider_checks(tmp_path):
    """에이전트 호출도 분당 제한기를 거치고, 실제로 보내는 공급자 기준으로 가격 검사를 하고 기록한다."""
    pytest.importorskip("agents")
    import asyncio
    import json

    from agents.testing import ScriptedModel, assistant_message

    from axagent.boundary import Guard, Masker
    from axagent.boundary.agents_setup import Boundary, guarded_agent, run_agent_async
    from axagent.llm import LLM, LLMError
    from axagent.llm.providers import FakeProvider
    from axagent.refdata import load_refdata

    class RealStub:
        name, model = "openai", "gpt-5-mini"

        def agent_model(self, m):
            return ScriptedModel([[assistant_message(json.dumps({"ok": True}))]])

    llm = LLM(FakeProvider(), db_path=tmp_path / "l.sqlite", cache=False, agent_provider=RealStub(), max_calls_per_run=5)
    seen = []
    llm.limiter.acquire = lambda tokens: seen.append(tokens) or 0.0
    model = llm.agent_model("gpt-5-mini")
    model.model = "gpt-5-mini"
    agent = guarded_agent("시험", "짧게 답한다", model=model)
    b = Boundary(Masker(), Guard(load_refdata().banned), llm=llm, run_id="r1", task="orchestrate")
    asyncio.run(run_agent_async(agent, "안녕", b))
    assert len(seen) == 1 and seen[0] > 0
    row = llm._db.execute("SELECT provider, model, ok, cost_usd FROM llm_calls").fetchone()
    assert row[:3] == ("openai", "gpt-5-mini", 1)
    with pytest.raises(LLMError, match="가격표에 없는 모델"):
        llm.precheck("r1", "no-price-model", "안녕", "orchestrate", provider=RealStub())
    assert llm.precheck("r1", "no-price-model", "안녕", "orchestrate") == 0.0     # 가상 공급자 자신은 검사 안 함


def test_replacement_models_have_prices_and_virtual_path_runs(tmp_path, monkeypatch):
    """11/22 17부: gpt-5·gpt-5-mini는 2026-12-11 지원 종료. 권장 대체(gpt-6.1-terra, gpt-6.1-sol)로 바꿔도 가격표 검사를 통과하고
    시연용 가상 경로(실제 호출 없음)가 끝까지 돈다. 바꾸는 방법: AX_LLM_MODEL, AX_STEP_MODEL(당일운영 장애 표)."""
    import importlib.util
    from pathlib import Path

    from axagent.config import Settings
    from axagent.llm.budget import call_ceiling, call_cost

    monkeypatch.setenv("AX_LLM_PROVIDER", "openai")
    monkeypatch.setenv("AX_LLM_MODEL", "gpt-6.1-terra")
    monkeypatch.setenv("AX_STEP_MODEL", "review=gpt-6.1-sol,questionnaire=gpt-6.1-sol,actionplan=gpt-6.1-sol")
    s = Settings()
    assert s.resolved_model == "gpt-6.1-terra" and s.step_models["review"] == "gpt-6.1-sol"
    assert call_ceiling("gpt-6.1-terra", 1000, 1000) is not None and call_ceiling("gpt-6.1-sol", 1000, 1000) is not None
    assert abs(call_cost("gpt-6.1-terra", 1_000_000, 0, 1_000_000) - 6.0) < 1e-9
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("demo_seed", root / "scripts" / "demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = mod.seed(tmp_path / "d.sqlite", tmp_path / "demo")
    assert all(m[4] in (None, "") for m in made), [m for m in made if m[4]]      # 실패한 실행 없음
