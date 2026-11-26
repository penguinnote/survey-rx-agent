"""화면마다 맞는 실행, 처음 고를 실행, 가상 데이터 표시 (11/21 3부 B)."""

from __future__ import annotations

import importlib.util

import pytest


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("fit")
    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = {m[0]: m[1] for m in mod.seed(tmp / "d.sqlite", tmp / "demo")}
    return tmp, made


def test_board_on_small_eval_run_points_to_bigger_one(seeded):
    from axagent.state import Store
    from axagent.ui import fit, shell

    tmp, made = seeded
    store = Store(tmp / "d.sqlite")
    runs = shell.run_ids(store)
    s = fit.check(store, made["J"], "board", runs)
    assert s and s["best"] == made["I"] and "숨은 문제 정답 1곳" in s["why_now"]
    assert fit.check(store, made["I"], "board", runs) is None                 # 이미 맞는 실행이면 안내 없음
    h = fit.check(store, made["A"], "home", runs)
    assert h and fit.SCREENS["home"](store, h["best"])[0] == 2               # 매핑 단계 실행은 처방이 있는 실행으로
    assert fit.check(store, made["J"], "impact", runs) is None               # 시간을 앞당긴 실행이 없으면 안내하지 않음


def test_board_page_shows_hint_and_switch_button_without_switching(seeded, monkeypatch):
    from streamlit.testing.v1 import AppTest

    tmp, made = seeded
    monkeypatch.setenv("AX_DB_PATH", str(tmp / "d.sqlite"))

    def page():
        from axagent.ui import board

        board.render()

    at = AppTest.from_function(page, default_timeout=60)
    at.session_state["run_id"] = made["J"]
    at.run()
    assert not at.exception
    assert any(f"실행 {made['I']}에서 보는 것이 맞습니다" in w.value for w in at.warning)
    assert at.session_state["run_id"] == made["J"]                           # 몰래 바꾸지 않는다
    btn = next(b for b in at.button if b.label == f"실행 {made['I']}로 바꾸기")
    btn.click().run()
    assert at.session_state["run_id"] == made["I"]


def test_default_run_is_cli_choice_then_latest_finished(seeded, monkeypatch):
    from axagent.state import Store
    from axagent.ui import shell

    tmp, made = seeded
    store = Store(tmp / "d.sqlite")
    runs = shell.run_ids(store)
    monkeypatch.delenv("AX_UI_RUN", raising=False)
    done = [r["run_id"] for r in store.list_runs(50) if r["status"] == "done"]
    assert shell.default_run(store, runs) == (done[0] if done else runs[0])
    monkeypatch.setenv("AX_UI_RUN", made["J"])
    assert shell.default_run(store, runs) == made["J"]
    monkeypatch.setenv("AX_UI_RUN", "없는-실행")
    assert shell.default_run(store, runs) == (done[0] if done else runs[0])


def test_cli_ui_run_option_passes_env(monkeypatch, tmp_path):
    import subprocess

    from axagent import cli

    seen = {}
    monkeypatch.setattr(subprocess, "call", lambda cmd, env: seen.update(env=env) or 0)
    assert cli.main(["ui", "--db", str(tmp_path / "d.sqlite"), "--run", "1121-112507-c824"]) == 0
    assert seen["env"]["AX_UI_RUN"] == "1121-112507-c824"


def test_synthetic_data_flag_and_folders(seeded):
    from axagent.state import Store
    from axagent.ui import data

    tmp, made = seeded
    store = Store(tmp / "d.sqlite")
    assert data.synthetic_data(store.get_run(made["J"]))                      # demo_seed가 synthetic=True
    assert data.synthetic_data({"config": {"inputs": ["/x/data/e2e_real/data/a.csv"]}})
    assert not data.synthetic_data({"config": {"inputs": ["/x/data/uploads/20261124/a.csv"]}})
    assert not data.synthetic_data({"config": {"inputs": ["/x/data/demo/a.csv"], "synthetic": False}})
