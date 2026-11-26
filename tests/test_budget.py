from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from axagent.llm import LLM, BudgetExceeded, FakeProvider, LLMError, OpenAIProvider
from axagent.llm.budget import (
    RateLimiter,
    call_cost,
    estimate_run,
    price_for,
    run_parallel,
    suggest_concurrency,
)
from axagent.llm.providers import ProviderError
from axagent.state import Pipeline, Runner, Step, StepResult, Store


class Out(BaseModel):
    ok: bool


# --------------------------------------------------------------------------- 비용


def test_call_cost_and_prices():
    # gpt-5-mini: 입력 0.25, 캐시 0.025, 출력 2.00 달러/100만
    assert call_cost("gpt-5-mini", 1_000_000, 0, 0) == pytest.approx(0.25)
    assert call_cost("gpt-5-mini", 2926, 2816, 1431) == pytest.approx((110 * 0.25 + 2816 * 0.025 + 1431 * 2) / 1e6)
    assert price_for("gpt-5-mini-2025-08-07") == price_for("gpt-5-mini")
    assert call_cost("unknown-model", 100, 0, 100) is None
    assert call_cost("unknown-model", 1_000_000, 0, 0, override="1,0.1,4") == pytest.approx(1.0)


# --------------------------------------------------------------------------- 상한


def test_call_cap_stops_run_and_leaves_record(tmp_path):
    def step(ctx):
        for i in range(3):
            ctx.structured(Out, system="s", user=f"u{i}")   # 같은 요청이면 캐시라 상한에 세지 않는다
        return StepResult.next()

    store = Store(tmp_path / "d.sqlite")
    llm = LLM(FakeProvider(), db_path=tmp_path / "llm.sqlite", cache=False, max_calls_per_run=2)
    runner = Runner(store, llm, {"p": Pipeline("p", [Step("s", step)])})
    rid = runner.start("p")
    run = runner.run(rid)
    assert run["status"] == "failed" and "BudgetExceeded" in run["error"] and "AX_MAX_CALLS" in run["error"]
    assert any(e["kind"] == "failed" and "BudgetExceeded" in e["message"] for e in store.events(rid))
    assert llm.spent(rid)[0] == 2


def test_cost_cap(tmp_path):
    fake = FakeProvider(model="gpt-5-mini")
    llm = LLM(fake, db_path=tmp_path / "llm.sqlite", cache=False, max_cost_per_run=0.001)
    # 가짜 공급자 사용량을 크게 기록해 비용 상한을 넘긴다
    llm._log("r", "t", Out, "gpt-5-mini", None, cached=False, ok=True, input_tokens=10_000, output_tokens=1000)
    with pytest.raises(BudgetExceeded, match="AX_MAX_COST_USD"):
        llm.structured(Out, system="s", user="u", run_id="r")


def test_budget_exceeded_is_not_an_llm_error():
    # 매핑처럼 LLMError를 받아 규칙으로 대신하는 단계도 상한에서는 멈춰야 한다
    assert not issubclass(BudgetExceeded, LLMError)


# --------------------------------------------------------------------------- 실패 호출의 토큰, 재시도


class _Failing:
    name, model, handles_http_retries = "x", "gpt-5-mini", True

    def __init__(self, exc):
        self.exc, self.n = exc, 0

    def structured(self, **kw):
        self.n += 1
        raise self.exc


def test_failed_call_tokens_are_logged(tmp_path):
    err = ProviderError("잘림", usage={"input_tokens": 2926, "output_tokens": 192, "reasoning_tokens": 192})
    llm = LLM(_Failing(err), db_path=tmp_path / "l.sqlite", cache=False)
    with pytest.raises(LLMError):
        llm.structured(Out, system="s", user="u", run_id="r")
    u = llm.usage_summary("r")
    assert u["input_tokens"] == 2926 and u["output_tokens"] == 192 and u["errors"] == 1 and u["cost_usd"] > 0


def test_http_errors_are_left_to_sdk_retries(tmp_path):
    class RateLimited(Exception):
        status_code = 429

    p = _Failing(RateLimited("429"))
    with pytest.raises(LLMError, match="재시도 안 함"):
        LLM(p, cache=False, retries=2).structured(Out, system="s", user="u")
    assert p.n == 1        # SDK가 이미 Retry-After를 지키며 재시도했으므로 이 계층은 다시 부르지 않는다


def test_parse_failures_are_retried_here(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    p = _Failing(ProviderError("파싱 실패", retryable=True))
    with pytest.raises(LLMError):
        LLM(p, cache=False, retries=2).structured(Out, system="s", user="u")
    assert p.n == 3


def test_openai_client_gets_http_retry_count(monkeypatch):
    import openai

    seen = {}

    class Spy:
        def __init__(self, **kw):
            seen.update(kw)

    monkeypatch.setattr(openai, "OpenAI", Spy)
    OpenAIProvider("m", http_retries=5)
    assert seen["max_retries"] == 5


# --------------------------------------------------------------------------- 단계별 모델과 추론 강도


def test_step_effort_and_model_reach_provider():
    fake = FakeProvider()
    llm = LLM(fake, cache=False, step_efforts={"map": "low", "prescribe": "medium"}, step_models={"prescribe": "big"})
    llm.structured(Out, system="s", user="u", task="map")
    llm.structured(Out, system="s", user="u", task="prescribe")
    llm.structured(Out, system="s", user="u", task="build")
    llm.structured(Out, system="s", user="u", task="map", effort="high")
    assert [(c["model"], c["effort"]) for c in fake.calls] == [
        ("fake-1", "low"), ("big", "medium"), ("fake-1", None), ("fake-1", "high")]


def test_cache_key_depends_on_effort(tmp_path):
    fake = FakeProvider()
    llm = LLM(fake, db_path=tmp_path / "c.sqlite")
    llm.structured(Out, system="s", user="u", effort="low")
    llm.structured(Out, system="s", user="u", effort="low")
    llm.structured(Out, system="s", user="u", effort="medium")
    assert len(fake.calls) == 2


def test_settings_step_map(monkeypatch):
    from axagent.config import Settings

    monkeypatch.setenv("AX_STEP_EFFORT", "map=minimal, review=none")
    monkeypatch.setenv("AX_STEP_MODEL", "prescribe=gpt-5")
    s = Settings()
    assert s.step_llm("map") == (None, "minimal")
    assert s.step_llm("review") == (None, None)
    assert s.step_llm("prescribe") == ("gpt-5", "medium")
    assert s.step_llm("cause_coding") == (None, "low")
    monkeypatch.setenv("AX_REASONING", "0")
    assert Settings().step_llm("map") == (None, None)


def _openai_with(parse):
    return OpenAIProvider("gpt-5-mini", client=SimpleNamespace(responses=SimpleNamespace(parse=parse)))


def test_openai_sends_reasoning_effort_and_store_false():
    seen = {}

    def parse(**kw):
        seen.update(kw)
        return SimpleNamespace(output_parsed=Out(ok=True), usage=None)

    _openai_with(parse).structured(system="s", user="u", schema=Out, effort="low")
    assert seen["reasoning"] == {"effort": "low"} and seen["store"] is False


def test_openai_drops_reasoning_once_when_model_rejects_it():
    calls = []

    class BadRequest(Exception):
        status_code = 400

    def parse(**kw):
        calls.append(kw)
        if "reasoning" in kw:
            raise BadRequest("Unsupported parameter: 'reasoning.effort' is not supported with this model.")
        return SimpleNamespace(output_parsed=Out(ok=True), usage=None)

    p = _openai_with(parse)
    p.structured(system="s", user="u", schema=Out, effort="low")
    p.structured(system="s", user="u", schema=Out, effort="low")
    assert ["reasoning" in c for c in calls] == [True, False, False]
    assert p.supports_reasoning is False


# --------------------------------------------------------------------------- 속도와 동시 실행


def test_rate_limiter_waits_for_rpm_window():
    now = [0.0]
    slept = []

    def sleep(s):
        slept.append(s)
        now[0] += s

    rl = RateLimiter(rpm=2, tpm=None, clock=lambda: now[0], sleep=sleep)
    assert rl.acquire(10) == 0 and rl.acquire(10) == 0
    waited = rl.acquire(10)
    assert waited == pytest.approx(60.01) and len(slept) == 1


def test_rate_limiter_tpm():
    now = [0.0]
    rl = RateLimiter(rpm=None, tpm=1000, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    rl.acquire(800)
    assert rl.acquire(300) > 0


def test_suggest_concurrency():
    assert suggest_concurrency(4, None, None, 5000, 20) == (4, "설정 상한 4")
    n, why = suggest_concurrency(8, 6, None, 5000, 20)        # 분당 6회, 호출당 20초 → 동시 2
    assert n == 2 and "분당 요청" in why
    n, why = suggest_concurrency(8, None, 30_000, 5000, 20)   # 분당 3만 토큰 → 동시 2
    assert n == 2 and "분당 토큰" in why


def test_run_parallel_keeps_order_and_captures_errors():
    def f(x):
        if x == 2:
            raise ValueError("boom")
        return x * 10

    out = run_parallel(f, [1, 2, 3], max_workers=3)
    assert out[0] == 10 and isinstance(out[1], ValueError) and out[2] == 30
    with pytest.raises(BudgetExceeded):
        run_parallel(lambda x: (_ for _ in ()).throw(BudgetExceeded("cap")), [1, 2], max_workers=2)


# --------------------------------------------------------------------------- 실행 전 예상


def _est(**kw):
    base = dict(n_tables=2, text_items=["공급이 늦어서 불편합니다"] * 100, doc_chars=[12000], model="gpt-5-mini",
                batch_size=25, deep_cap=15, max_turns=12, max_revisions=2, max_calls=80, max_cost=3.0,
                max_concurrency=4)
    return estimate_run(**{**base, **kw})


def test_estimate_counts_batches_and_flags_caps():
    est = _est()
    by = {x.step: x for x in est.lines}
    assert by["cause_coding"].calls == 4 and by["knowledge"].calls == 2 and by["review"].calls == 45
    assert est.calls == 4 + 2 + 12 + 15 + 45
    assert not est.warnings
    assert est.cost is not None and est.cost < 3
    assert any("상한 70번" in w for w in _est(max_calls=70).warnings)


def test_estimate_warns_unknown_price_and_counts_spent():
    assert any("AX_PRICE" in w for w in _est(model="mystery").warnings)
    assert any("이미 쓴 50번" in w for w in _est(max_calls=100, already_spent=(50, 0.1)).warnings)


def test_default_call_cap_is_150_and_cost_cap_3(monkeypatch):
    from axagent.config import Settings

    monkeypatch.delenv("AX_MAX_CALLS", raising=False)
    monkeypatch.delenv("AX_MAX_COST_USD", raising=False)
    s = Settings()
    assert s.max_calls_per_run == 150 and s.max_cost_per_run == 3.0


# --------------------------------------------------------------------------- 호출 전 비용 예측 (11/20)


class _Spy:
    """돈이 드는 공급자 흉내. 불렀는지와 받은 최대 출력 토큰을 남긴다."""

    name = "spy"
    handles_http_retries = True

    def __init__(self, model="gpt-5", max_output_tokens=16000, out_tokens=1000):
        self.model, self.max_output_tokens, self.out_tokens = model, max_output_tokens, out_tokens
        self.calls = []

    def structured(self, *, system, user, schema, model=None, effort=None, max_output_tokens=None):
        self.calls.append({"model": model, "max_output_tokens": max_output_tokens})
        return schema.model_validate({"approved": True, "issues": [], "feedback_for_revision": ""}), {
            "input_tokens": 100, "output_tokens": self.out_tokens}


def _schema():
    from axagent.schemas import ReviewVerdict

    return ReviewVerdict


def test_gpt5_price_is_from_official_page():
    from axagent.llm.budget import PRICES, call_ceiling

    assert PRICES["gpt-5"] == (1.25, 0.125, 10.00) and PRICES["gpt-5-mini"] == (0.25, 0.025, 2.00)
    assert call_ceiling("gpt-5", 4000, 12000) == pytest.approx(0.005 + 0.12)
    assert call_ceiling("모르는-모델", 4000, 12000) is None


def test_call_that_could_pass_the_cap_is_not_sent(tmp_path):
    """상한 0.03달러에 gpt-5 최대 출력 12,000토큰(0.12달러)이면 부르기 전에 막는다. 이번 gpt-5 0.045달러 호출 같은 일."""
    from axagent.llm import LLM
    from axagent.llm.budget import BudgetExceeded

    p = _Spy()
    llm = LLM(p, db_path=tmp_path / "l.sqlite", cache=False, step_max_output={"review": 12000}, max_cost_per_run=0.03)
    with pytest.raises(BudgetExceeded, match="최대 예상 비용"):
        llm.structured(_schema(), system="s", user="u" * 100, task="review", run_id="r1")
    assert p.calls == []


def test_call_within_cap_is_sent_with_the_same_max_output(tmp_path):
    from axagent.llm import LLM
    from axagent.llm.budget import BudgetExceeded

    p = _Spy(model="gpt-5-mini", out_tokens=4000)
    llm = LLM(p, db_path=tmp_path / "l.sqlite", cache=False, step_max_output={"card": 4000}, max_cost_per_run=0.02)
    llm.structured(_schema(), system="s", user="u", task="card", run_id="r1")
    assert p.calls[0]["max_output_tokens"] == 4000                         # 예측에 쓴 값을 요청에도 보냄
    llm.structured(_schema(), system="s", user="u", task="card", run_id="r1")          # 0.008 + 0.008 ≤ 0.02
    with pytest.raises(BudgetExceeded):                                    # 0.016 + 0.008 > 0.02
        llm.structured(_schema(), system="s", user="u", task="card", run_id="r1")
    assert len(p.calls) == 2


def test_model_missing_from_price_table_is_never_called(tmp_path):
    from axagent.llm import LLM, LLMError

    p = _Spy(model="gpt-9-unknown")
    llm = LLM(p, db_path=tmp_path / "l.sqlite", cache=False, max_cost_per_run=3.0)
    with pytest.raises(LLMError, match="가격표에 없는 모델 'gpt-9-unknown'"):
        llm.structured(_schema(), system="s", user="u", task="review", run_id="r1")
    assert p.calls == []
    ok = LLM(p, db_path=tmp_path / "l2.sqlite", cache=False, max_cost_per_run=3.0, price_override="1,0.1,8")
    ok.structured(_schema(), system="s", user="u", task="review", run_id="r1")     # AX_PRICE로 주면 부름
    assert len(p.calls) == 1


def test_ax_price_env_applies_on_every_path(tmp_path, monkeypatch):
    """11/24: LLM을 덮어쓰기 없이 만드는 경로(api_check m6 등)에도 AX_PRICE가 같은 방식으로 적용된다. 모델별 꼴도 받는다."""
    from axagent.llm import LLM, LLMError
    from axagent.llm.budget import call_ceiling, call_cost, price_for

    monkeypatch.setenv("AX_PRICE", "gpt-9-unknown=1,0.1,8;gpt-9-other=2,0.2,16")
    assert price_for("gpt-9-unknown") == (1.0, 0.1, 8.0) and price_for("gpt-9-other-2026-11-01") == (2.0, 0.2, 16.0)
    assert price_for("gpt-9-third") is None and price_for("fake-demo") == price_for("fake")
    assert call_cost("gpt-9-unknown", 1_000_000, 0, 0) == 1.0 and call_ceiling("gpt-9-unknown", 0, 1_000_000) == 8.0
    p = _Spy(model="gpt-9-unknown")
    llm = LLM(p, db_path=tmp_path / "l.sqlite", cache=False, max_cost_per_run=3.0)          # price_override를 넘기지 않음
    llm.structured(_schema(), system="s", user="u", task="review", run_id="r1")
    assert len(p.calls) == 1 and llm.spent("r1")[1] > 0
    q = _Spy(model="gpt-9-third")
    with pytest.raises(LLMError, match="가격표에 없는 모델"):
        LLM(q, db_path=tmp_path / "l2.sqlite", cache=False, max_cost_per_run=3.0).structured(
            _schema(), system="s", user="u", task="review", run_id="r1")
    monkeypatch.setenv("AX_PRICE", "1,0.1,8")                                                 # 모델 이름 없는 꼴은 모든 실제 모델
    assert price_for("gpt-9-third") == (1.0, 0.1, 8.0) and price_for("fake-1") == (0.0, 0.0, 0.0)


def test_new_prices_from_page():
    from axagent.llm.budget import price_for

    assert price_for("gpt-6.2-sol") == (2.00, 0.10, 10.00) and price_for("gpt-6.2-astra") == (8.00, 0.40, 40.00)
    assert price_for("gpt-6-luna") == (0.10, 0.01, 0.50) and price_for("gpt-6.1-terra") == (1.00, 0.05, 5.00)


def test_fake_provider_skips_price_check(tmp_path):
    from axagent.llm import LLM, FakeProvider

    llm = LLM(FakeProvider(model="아무-모델"), db_path=tmp_path / "l.sqlite", cache=False, max_cost_per_run=0.0001,
              step_models={"review": "gpt-5"})
    llm.structured(_schema(), system="s", user="u", task="review", run_id="r1")


def test_agent_path_sends_same_max_tokens_and_prechecks():
    from axagent.boundary.agents_setup import run_config

    rc = run_config(effort="medium", max_tokens=6000)
    assert rc.model_settings.max_tokens == 6000 and rc.model_settings.store is False
    import inspect

    import axagent.boundary.agents_setup as ag
    assert "llm.precheck(" in inspect.getsource(ag.BudgetHooks.on_llm_start)


def test_review_step_defaults_to_gpt5_on_openai(monkeypatch):
    from axagent.config import Settings

    monkeypatch.delenv("AX_STEP_MODEL", raising=False)
    monkeypatch.setenv("AX_LLM_PROVIDER", "openai")
    s = Settings()
    assert s.step_models["review"] == "gpt-5" and s.step_max_output["review"] == 12000
    monkeypatch.setenv("AX_STEP_MODEL", "review=gpt-5-mini")
    assert Settings().step_models["review"] == "gpt-5-mini"                     # 환경 변수가 먼저
    monkeypatch.setenv("AX_LLM_PROVIDER", "fake")
    monkeypatch.delenv("AX_STEP_MODEL")
    assert "review" not in Settings().step_models


def test_parallel_calls_reserve_their_ceiling(tmp_path):
    """동시에 나가는 호출이 같은 남은 예산을 보지 않는다. 실제 시험에서 두 검토 묶음이 동시에 검사를 통과해 상한을 넘은 일 때문."""
    import threading

    from axagent.llm import LLM
    from axagent.llm.budget import BudgetExceeded

    gate = threading.Event()

    class Slow(_Spy):
        def structured(self, **kw):
            gate.wait(2)
            return super().structured(**kw)

    p = Slow(model="gpt-5-mini", out_tokens=100)
    llm = LLM(p, db_path=tmp_path / "l.sqlite", cache=False, step_max_output={"review": 4000}, max_cost_per_run=0.012,
              retries=0)                                     # 한 호출 최대 약 0.008달러: 둘이 같이 나가면 넘음
    errors = []

    def call():
        try:
            llm.structured(_schema(), system="s", user="u", task="review", run_id="r1")
        except BudgetExceeded as e:
            errors.append(e)

    t1, t2 = threading.Thread(target=call), threading.Thread(target=call)
    t1.start()
    import time

    time.sleep(0.2)
    t2.start()
    t2.join(3)
    gate.set()
    t1.join(3)
    assert len(errors) == 1 and len(p.calls) == 1
    assert llm._reserved.get("r1", 0) == 0                   # 끝나면 예약을 푼다
    llm.structured(_schema(), system="s", user="u", task="review", run_id="r1")      # 실제 비용이 작아 다시 부를 수 있음
    assert len(p.calls) == 2


def test_reasoning_off_per_model(monkeypatch):
    """C-추가3: 추론 강도를 받지 않는 모델은 모델별로 끈다(AX_NO_REASONING_MODELS). 다른 모델에는 그대로 보낸다."""
    from axagent.llm.providers import OpenAIProvider, reasoning_allowed

    sent = []

    class _Resp:
        output_parsed = None
        usage = None
        output = []

    class _Client:
        class responses:  # noqa: N801
            @staticmethod
            def parse(**kw):
                sent.append(kw)
                raise RuntimeError("stop")

    monkeypatch.setenv("AX_NO_REASONING_MODELS", "gpt-9-plain")
    assert not reasoning_allowed("gpt-9-plain") and not reasoning_allowed("gpt-9-plain-2026-11-01") and reasoning_allowed("gpt-6.2-sol")
    prov = OpenAIProvider("gpt-6.2-sol", client=_Client())
    for model in ("gpt-9-plain", "gpt-6.2-sol"):
        with pytest.raises(RuntimeError):
            prov.structured(system="s", user="u", schema=_schema(), model=model, effort="low")
    assert "reasoning" not in sent[0] and sent[1]["reasoning"] == {"effort": "low"}
