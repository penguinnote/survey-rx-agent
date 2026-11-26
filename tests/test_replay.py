"""응답 캐시 재생 (11/22 17부 결정 2). 시연 중 화면 승인도 실제 모델 결과로 잇는다. 실제 API는 부르지 않는다.
통과 기준
- 캐시는 고정본 파일 안에 있어 파일을 복사하면(USB 포함) 함께 옮겨진다. 복사본에서 같은 호출은 캐시에서 나오고 비용 0
- 판정 단계(검토, use_cache=False)도 재생에서는 캐시를 쓴다
- 캐시에 없고 키나 네트워크가 없을 때만 시연용 가상 모델로 대신하고, 회차 진행판(fallback_notes)에 알린다
- 오케스트레이터 에이전트 묶음 결과와 그때 부른 도구 기록도 재생한다
- 고정본 복사본에서 캐시를 채우고(fill_cache) 고정본에서 같은 승인을 누르면 대신한 호출 0번
"""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

from pydantic import BaseModel

from axagent.llm import LLM
from axagent.llm.client import REPLAY, UnavailableProvider, build_replay_llm
from axagent.llm.demo import DEMO, demo_provider
from axagent.llm.providers import FakeProvider

ROOT = Path(__file__).resolve().parents[1]


class Answer(BaseModel):
    text: str


def _openai_like(responders=None):
    """실제 공급자 흉내(이름이 openai라 캐시 키가 실제와 같다). 네트워크는 쓰지 않는다."""
    p = FakeProvider(model="gpt-5-mini", responders=responders or {"Answer": {"text": "실제 모델 답"}})
    p.name = "openai"
    return p


def _settings(db):
    import dataclasses

    from axagent.config import Settings

    return dataclasses.replace(Settings(), db_path=Path(db))


def test_cache_moves_with_the_file_and_judgement_calls_use_it(tmp_path):
    db = tmp_path / "fixed.sqlite"
    llm = build_replay_llm(_settings(db), real=_openai_like())          # 캐시 채우기(실제 공급자 흉내)
    first = llm.structured(Answer, system="s", user="u", task="review", use_cache=False)      # 판정 단계도 캐시에 남김
    usb = tmp_path / "usb" / "fixed.sqlite"
    usb.parent.mkdir()
    shutil.copyfile(db, usb)                                                                  # USB 복사
    replay = build_replay_llm(_settings(usb), real=UnavailableProvider("openai", "gpt-5-mini", "OPENAI_API_KEY가 없음"))
    again = replay.structured(Answer, system="s", user="u", task="review", use_cache=False)
    assert again == first and again.text == "실제 모델 답"
    row = replay._db.execute("SELECT cached, provider, cost_usd FROM llm_calls ORDER BY id DESC LIMIT 1").fetchone()
    assert row == (1, "openai", None)                                                         # 캐시에서 나옴, 비용 없음


def test_fallback_to_demo_only_without_cache_and_key_and_it_is_shown(tmp_path):
    from axagent.state import Store
    from axagent.ui.data import fallback_notes

    db = tmp_path / "w.sqlite"
    store = Store(db)
    rid = store.create_run("survey", {"llm_provider": REPLAY})
    fb = demo_provider()
    fb.register("Answer", {"text": "가상 답"})
    llm = build_replay_llm(_settings(db), real=UnavailableProvider("openai", "gpt-5-mini", "OPENAI_API_KEY가 없음"))
    llm.fallback_provider = fb
    out = llm.structured(Answer, system="s", user="캐시에 없는 질문", task="card", run_id=rid)
    assert out.text == "가상 답"
    assert llm._cache_get(llm._key("s", "캐시에 없는 질문", Answer, "gpt-5-mini", None)) is None   # 가상 답은 캐시에 넣지 않음
    notes = fallback_notes(store, rid)
    assert any("가상 모델로 대신한 결과" in n and "1번" in n for n in notes)


def test_network_error_falls_back_but_format_error_does_not(tmp_path):
    import pytest

    from axagent.llm import LLMError

    class Down(FakeProvider):
        name = "openai"
        handles_http_retries = True

        def structured(self, **kw):
            raise ConnectionError("Connection refused")

    class Bad(Down):
        def structured(self, **kw):
            raise ValueError("응답 형식이 맞지 않음")

    for prov, ok in ((Down(model="gpt-5-mini"), True), (Bad(model="gpt-5-mini"), False)):
        llm = build_replay_llm(_settings(tmp_path / f"{ok}.sqlite"), real=prov)
        llm.fallback_provider = FakeProvider(model="fake-demo", responders={"Answer": {"text": "가상 답"}})
        llm.fallback_provider.name = DEMO
        if ok:
            assert llm.structured(Answer, system="s", user="u").text == "가상 답"
        else:
            with pytest.raises(LLMError):
                llm.structured(Answer, system="s", user="u")


def test_orchestrator_agent_batch_and_tool_log_are_replayed(tmp_path, monkeypatch):
    from types import SimpleNamespace as NS

    from axagent.boundary import agents_setup as ag
    from axagent.decide import orchestrator as oc

    calls = []

    def fake_run(agent, text, boundary, **kw):
        calls.append(text)
        log.add(3, "get_account", {"code": "K-03"}, ["R:s:1:Q9"])
        return oc.OrchestratorBatch(decisions=[oc.Decision(target="K-03", action="인터뷰", reason="이유",
                                                           evidence_ids=["R:s:1:Q9"], cause_codes=[])], note=""), NS(raw_responses=[])

    monkeypatch.setattr(ag, "run_agent_with_result", fake_run)
    monkeypatch.setattr(ag, "guarded_agent", lambda *a, **k: object())
    monkeypatch.setattr(oc, "make_tools", lambda *a, **k: [])
    monkeypatch.setattr(oc, "system_prompt", lambda d: "시스템")
    llm = LLM(_openai_like(), db_path=tmp_path / "o.sqlite", cache=False)
    llm.force_cache = True
    log = oc.ToolLog()
    ask = oc.make_ask(None, masker=None, guard=None, llm=llm, run_id="r", model=object(), model_name="gpt-5-mini",
                      effort=None, max_turns=4, log=log, batch=3)
    out1, m1 = ask("묶음 입력")
    log = oc.ToolLog()                                     # 시연 때(새 기록)
    ask2 = oc.make_ask(None, masker=None, guard=None, llm=llm, run_id="r", model=object(), model_name="gpt-5-mini",
                       effort=None, max_turns=4, log=log, batch=3)
    out2, m2 = ask2("묶음 입력")
    assert len(calls) == 1 and out2 == out1 and m2.get("replayed") and m2["cost"] == 0.0
    assert log.calls == [{"batch": 3, "tool": "get_account", "args": {"code": "K-03"}, "ids": ["R:s:1:Q9"]}]


def _seed(db: Path, out: Path) -> dict:
    spec = importlib.util.spec_from_file_location("demo_seed", ROOT / "scripts" / "demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return {m[0]: m[1] for m in mod.seed(db, out)}


def _fixed_mod():
    spec = importlib.util.spec_from_file_location("demo_fixed", ROOT / "scripts" / "demo_fixed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _view(path: Path, tmp: Path):
    """고정본은 Store로 직접 열지 않는다(16부 보호). 읽을 때는 복사본으로."""
    from axagent.state import Store

    import uuid

    v = tmp / f"view_{path.stem}_{uuid.uuid4().hex[:6]}.sqlite"
    shutil.copyfile(path, v)
    return Store(v)


def test_fill_cache_on_copy_then_same_approval_replays_without_fallback(tmp_path):
    import os

    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    fm = _fixed_mod()
    seed_db = tmp_path / "seed.sqlite"
    made = _seed(seed_db, tmp_path / "demo")
    fixed = tmp_path / "demo_fixed.sqlite"
    fm._backup(seed_db, fixed, read_only=True)                      # 고정본은 읽기 전용 파일(16부)
    state_before = {r: _view(fixed, tmp_path).get_run(r)["current_step"] for r in made.values()}

    def factory(work):                       # 실제 공급자 흉내: 시연용 응답기를 openai 이름으로(네트워크 없음)
        real = demo_provider()
        real.name, real.model = "openai", "gpt-5-mini"
        return build_replay_llm(_settings(work), real=real)

    rep = fm.fill_cache(fixed, tmp_path / "work.sqlite", today="2026-11-23", llm_factory=factory)
    assert rep["cache_rows_added"] > 0
    assert not os.access(fixed, os.W_OK)                                                   # 새 고정본도 읽기 전용
    st = _view(fixed, tmp_path)
    assert {r: st.get_run(r)["current_step"] for r in made.values()} == state_before   # 고정본 실행 상태는 그대로
    rid = made["E"]
    assert st.get_run(rid)["config"]["llm_provider"] == REPLAY and st.get_run(rid)["config"]["today"]
    # 시연: 고정본을 복사한 작업본에서 키 없이 같은 승인을 누른다
    demo = tmp_path / "demo.sqlite"
    shutil.copyfile(fixed, demo)
    llm = build_replay_llm(_settings(demo), real=UnavailableProvider("openai", "gpt-5-mini", "OPENAI_API_KEY가 없음"))
    store = Store(demo)
    Runner(store, llm, registry()).approve(rid, comment="응답 캐시 채우기(복사본)", by="캐시 채우기")
    n_fb = store.db.execute("SELECT COUNT(*) FROM llm_calls WHERE run_id = ? AND error LIKE '대신함%'", (rid,)).fetchone()[0]
    n_hit = store.db.execute("SELECT COUNT(*) FROM llm_calls WHERE run_id = ? AND cached = 1 AND created_at > 0",
                             (rid,)).fetchone()[0]
    assert n_fb == 0 and n_hit > 0
    work = Store(tmp_path / "work.sqlite")
    assert store.get(rid, "questionnaire") == work.get(rid, "questionnaire")             # 캐시를 채울 때와 같은 결과


def test_ui_replay_llm_uses_cache_provider_even_when_env_is_fake(monkeypatch, tmp_path):
    """18부: .env가 가상 모델(AX_LLM_PROVIDER=fake)이어도 화면의 재생 LLM은 캐시를 채운 openai 이름과 단계 모델로 캐시를 찾는다."""
    from axagent.ui.data import llm_for

    monkeypatch.setenv("AX_LLM_PROVIDER", "fake")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "r.sqlite"))
    llm = llm_for({"config": {"llm_provider": REPLAY, "real_generated": {"provider": "openai"}}})
    assert llm.provider.name == "openai" and llm.force_cache and llm.fallback_provider is not None
    assert llm.resolve("review")[0] == "gpt-5" and llm.resolve("card")[0] == "gpt-5-mini"


def test_time_forward_allowed_on_replay_fixed_runs():
    """20부: 18부 fill-cache 뒤 고정본 실행은 llm_provider가 응답 캐시 재생이라, 시간 앞당기기(녹화 장면 11)가 '시연 실행에서만'으로
    막혔다. 재생 실행과 실제 모델로 만든 시연 실행(real_generated)도 시연 실행으로 본다. 실데이터 실행은 그대로 막는다."""
    from axagent.ui.data import is_showcase_run

    assert is_showcase_run({"config": {"llm_provider": REPLAY, "real_generated": {"provider": "openai"}}})
    assert is_showcase_run({"config": {"llm_provider": DEMO}})
    assert not is_showcase_run({"config": {}})


def test_waiting_text_and_run_label_for_fixed_runs(tmp_path, monkeypatch):
    """21부: 고정본(시연) 실행의 승인 카드는 만든 시각부터 세지 않고 '승인 대기'. 실행 표시는 '실행 A · 1122-…'."""
    from axagent.ui import data

    assert data.waited_for({"config": {"llm_provider": REPLAY}}, 0.0) == data.WAITING
    assert data.waited_for({"config": {}}, 0.0).endswith("일째")
    db = tmp_path / "demo.sqlite"
    (tmp_path / "demo_runs.txt").write_text("A 1122-123521-7b9d: waiting_approval @ map\n", encoding="utf-8")
    monkeypatch.setenv("AX_DB_PATH", str(db))
    assert data.run_label("1122-123521-7b9d") == "실행 A · 1122-123521-7b9d"
    assert data.run_label("1122-000000-0000") == "실행 1122-000000-0000"
