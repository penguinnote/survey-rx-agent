"""37부 2부분: 요청 시 실제 실행. 실제 호출 없이(가상 공급자) 복사본, 대기열 보류, 기록, 규칙 대체 표시를 본다."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from axagent.track import live

pytestmark = pytest.mark.skipif(not live.FIXED.exists(), reason="고정본(data/runs/demo_fixed.sqlite)이 없는 환경")


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_run_one_on_copy_with_rule_fallback(tmp_path, monkeypatch):
    from axagent.llm import LLM
    from axagent.llm.providers import FakeProvider
    from axagent.state import Store
    from axagent.track import update as up

    monkeypatch.setenv("AX_COMPANY_DIR", str(tmp_path / "co"))
    before = _sha(live.FIXED)
    db = live.reset(tmp_path / "live.sqlite")
    llm = LLM(FakeProvider(), db_path=db, cache=False, retries=0)        # 에이전트를 만들 수 없는 공급자 → 규칙 대체
    x = live.run_one(db, llm=llm, by="시험")
    assert _sha(live.FIXED) == before                                     # 고정본 원본은 그대로
    assert x["mode"] == live.FALLBACK and x["status"] == "done"
    assert [d["target"] for d in x["decisions"]] == [live.NEWS["customer_code"]]   # 한 건만 판단
    assert x["held"] >= 4 and x["cost_usd"] == 0.0 and x["seconds"] >= 0
    st = Store(db)
    base = live.fixed_run("I")
    saved = st.get(base, live.KEY)
    assert saved["run"] == x["run"] and len(saved["history"]) == 1
    q = up.queue(st, base)
    assert all(n["status"] != "대기" for k in ("news", "memos", "orders") for n in q[k])
    assert any(n["status"] == live.HELD for n in q["news"])
    assert "규칙 대체" in live.summary_line(x)
    # 되돌리면 처음 상태
    live.reset(db)
    assert Store(db).get(base, live.KEY) is None


def test_mode_label():
    from axagent.ui.agent_trace import _mode_label

    assert _mode_label("규칙(에이전트 실패)") == "규칙 대체(에이전트 실패)"
    assert _mode_label("AI") == "AI" and _mode_label("규칙") == "규칙"


def test_live_box_hidden_without_record():
    src = (Path(live.__file__).parents[1] / "ui" / "news_ui.py").read_text(encoding="utf-8")
    assert 'os.getenv("AX_LIVE_ONE") == "1"' in src and "if not x and not allow:" in src
