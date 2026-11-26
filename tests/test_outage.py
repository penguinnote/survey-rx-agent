"""OpenAI 전체 장애 시험 (11/21). 모든 모델 호출이 실패해도 실행이 끝까지 돌고, 규칙 대체 표시가 붙고, 비용이 0이고, 실패
기록이 남는다. 실제 API는 부르지 않는다(가짜 공급자, 오케스트레이터 에이전트 모델도 그 공급자가 만든 가짜)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _mod():
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("outage_test", ROOT / "scripts" / "outage_test.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_total_outage_runs_to_the_end_with_rule_fallbacks(tmp_path, monkeypatch):
    m = _mod()
    monkeypatch.setenv("OPENAI_API_KEY", m.FAKE_KEY)
    monkeypatch.setenv("OPENAI_BASE_URL", m.DEAD)
    monkeypatch.setenv("ANTHROPIC_API_KEY", m.FAKE_KEY)
    r = m.run(tmp_path / "outage", block=False)
    failed = [(name, why) for name, ok, why in r["checks"] if not ok]
    assert not failed, failed
    assert r["status"] == "done"
    assert all(c["ok"] == 0 for c in r["calls"]) and sum(c["cost"] or 0 for c in r["calls"]) == 0
    assert {c["task"] for c in r["calls"]} >= {"map", "cause_coding", "orchestrate", "prescribe", "card", "review"}
    report = m.report(r)
    assert "확인 24/24 통과" in report and "규칙 대체로 낸 결과" in report


def test_failed_agent_call_is_logged(tmp_path):
    """에이전트 모델 호출이 실패해 끝 이벤트가 안 와도 호출 기록에 실패로 남는다."""
    from axagent.boundary.agents_setup import BudgetHooks, Boundary
    from axagent.llm import LLM
    from axagent.llm.providers import FakeProvider

    llm = LLM(FakeProvider(), db_path=tmp_path / "l.sqlite", cache=False)
    b = Boundary(masker=None, guard=None, llm=llm, run_id="r1", task="orchestrate")
    h = BudgetHooks(b)
    h._pending, h._t0, h._model = True, None, "gpt-5-mini"
    h.log_failure(ConnectionError("닫힌 포트"))
    h.log_failure(ConnectionError("두 번째는 남기지 않음"))
    rows = llm._db.execute("SELECT task, ok, error FROM llm_calls").fetchall()
    assert rows == [("orchestrate", 0, "ConnectionError: 닫힌 포트")]


def test_budget_blocked_call_is_recorded(tmp_path):
    import pytest

    from axagent.llm import LLM, BudgetExceeded
    from axagent.llm.providers import FakeProvider

    llm = LLM(FakeProvider(), db_path=tmp_path / "l.sqlite", cache=False, max_calls_per_run=0)
    with pytest.raises(BudgetExceeded):
        llm.precheck("r1", "fake-1", "안녕", "card")
    rows = llm._db.execute("SELECT run_id, task, reason FROM llm_blocked").fetchall()
    assert len(rows) == 1 and rows[0][:2] == ("r1", "card") and "AX_MAX_CALLS" in rows[0][2]
