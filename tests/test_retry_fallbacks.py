"""재시도 뒤에만 대체, 규칙 대체 단위만 다시 돌리기 (11/21 3부 D). 실제 API는 부르지 않는다(가짜 전송, 가짜 공급자)."""

from __future__ import annotations

import pytest


def test_fallback_only_after_sdk_retries(monkeypatch):
    """429는 SDK가 AX_HTTP_RETRIES번 다시 보낸 뒤에야 LLMError가 되고, 그때 단계가 규칙으로 대신한다. 첫 429에서 바로 대신하지 않는다."""
    import httpx2 as httpx
    from pydantic import BaseModel

    from axagent.llm import LLM, LLMError
    from axagent.llm.providers import OpenAIProvider, openai_client

    class Out(BaseModel):
        x: int

    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(429, headers={"retry-after-ms": "1"},
                              json={"error": {"message": "rate limit (가짜)", "type": "rate_limit_error"}})

    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-not-a-real-key")
    client = openai_client(max_retries=3, base_url="http://127.0.0.1:9/v1",
                           http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    llm = LLM(OpenAIProvider("gpt-5-mini", client=client, http_retries=3), cache=False)
    with pytest.raises(LLMError):
        llm.structured(Out, system="s", user="u", task="card")
    assert len(seen) == 4 and all(p.endswith("/responses") for p in seen)     # 처음 1번 + 다시 3번


def test_http_timeout_setting_reaches_both_clients(monkeypatch):
    """AX_HTTP_TIMEOUT를 주면 구조화 호출과 에이전트 모델의 클라이언트에 같은 응답 대기 상한이 들어간다. 없으면 SDK 기본."""
    import openai

    from axagent.config import Settings
    from axagent.llm.client import build_provider

    seen = []

    class Spy:
        def __init__(self, **kw):
            seen.append(kw)

    monkeypatch.setattr(openai, "OpenAI", Spy)
    monkeypatch.setattr(openai, "AsyncOpenAI", Spy)
    monkeypatch.setenv("AX_LLM_PROVIDER", "openai")
    monkeypatch.setenv("AX_HTTP_TIMEOUT", "180")
    p = build_provider(Settings())
    p.agent_model("gpt-5-mini")
    assert [k.get("timeout") for k in seen] == [180.0, 180.0]
    monkeypatch.delenv("AX_HTTP_TIMEOUT")
    seen.clear()
    build_provider(Settings())
    assert "timeout" not in seen[0]


class FailCard:
    """카드 글(CardBatch)만 503으로 실패하는 시연용 가상 모델."""

    def __init__(self):
        from axagent.llm.demo import demo_provider

        self.inner = demo_provider()
        self.name, self.model = self.inner.name, self.inner.model
        self.handles_http_retries = True
        self.max_output_tokens = None

    def structured(self, *, system, user, schema, **kw):
        if schema.__name__ == "CardBatch":
            raise RuntimeError("HTTP 503 (가짜)")
        return self.inner.structured(system=system, user=user, schema=schema, **kw)


def _at_actionplan(tmp_path):
    from test_review import _demo_seed

    from axagent.llm import LLM
    from axagent.llm.demo import DEMO
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    files = _demo_seed().write_files(tmp_path / "files")
    db = tmp_path / "d.sqlite"
    store = Store(db)
    runner = Runner(store, LLM(FailCard(), db_path=db, cache=False, retries=0), registry())
    rid = runner.start("survey", {"inputs": files, "llm_mapping": False, "llm_provider": DEMO,
                                  "raw_dir": str(tmp_path / "raw")})
    run = runner.run(rid)
    for _ in range(8):
        if run["status"] != "waiting_approval" or run["current_step"] == "actionplan":
            break
        run = runner.approve(rid, by="t")
    assert run["current_step"] == "actionplan" and run["status"] == "waiting_approval", run
    return store, runner, rid, db


def test_retry_rewrites_only_fallback_cards_and_keeps_rules(tmp_path):
    from axagent.decide.card import FALLBACK_STATUS
    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider
    from axagent.pipelines.retry import RECHECK, RetryRefused, fallback_units, retry_fallbacks
    from axagent.state.machine import RunLocked

    store, runner, rid, db = _at_actionplan(tmp_path)
    before = fallback_units(store, rid)["cards"]
    assert before
    pending = store.pending_approval(rid)
    # 잠금: 다른 곳이 진행 중이면 다시 돌리지 않는다
    assert store.acquire_lock(rid, "작업자")
    with pytest.raises(RunLocked):
        retry_fallbacks(store, LLM(demo_provider(), db_path=db, cache=False), rid, by="시험")
    store.release_lock(rid)
    calls0 = store.db.execute("SELECT COUNT(*) FROM llm_calls WHERE run_id=? AND task='card'", (rid,)).fetchone()[0]
    r = retry_fallbacks(store, LLM(demo_provider(), db_path=db, cache=False), rid, by="시험")
    assert sorted(r["written"]) == sorted(before) and not r["still"]
    cards = store.get(rid, "rx_cards")
    assert not any((c.get("style") or {}).get("status") == FALLBACK_STATUS for c in cards)
    assert all((c.get("review") or {}).get("status") == RECHECK for c in cards if c["target"] in before)
    assert (store.get(rid, "card_log") or {}).get("fallback_batches") == 0
    calls1 = store.db.execute("SELECT COUNT(*) FROM llm_calls WHERE run_id=? AND task='card'", (rid,)).fetchone()[0]
    assert calls1 > calls0                                                    # 같은 LLM 계층(호출 기록)으로 불렀다
    assert store.pending_approval(rid)["id"] == pending["id"]                 # 승인 기록은 그대로
    assert any(e["kind"] == "retried" for e in store.events(rid))
    # 승인 ② 뒤에는 다시 쓰지 않는다
    store.put(rid, "rx_cards", [c | {"style": {"status": FALLBACK_STATUS}} for c in cards], step="시험")
    runner.approve(rid, by="t", resume=False)
    with pytest.raises(RetryRefused, match="승인 ②"):
        retry_fallbacks(store, LLM(demo_provider(), db_path=db, cache=False), rid, by="시험")


def test_retry_respects_budget(tmp_path):
    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider
    from axagent.pipelines.retry import retry_fallbacks

    store, runner, rid, db = _at_actionplan(tmp_path)
    used = store.db.execute("SELECT COUNT(*) FROM llm_calls WHERE run_id=? AND cached=0", (rid,)).fetchone()[0]
    r = retry_fallbacks(store, LLM(demo_provider(), db_path=db, cache=False, max_calls_per_run=used), rid, by="시험")
    assert r["still"] and not r["written"] and "비용 상한" in r["message"]
