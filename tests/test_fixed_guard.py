"""고정본 보호 (11/22 16부). 밤사이 이전 고정본을 앱의 Store로 열어 파일 머리가 바뀐 일 뒤.
- demo_fixed.sqlite, demo_fixed_prev.sqlite는 앱의 Store와 LLM 계층이 열면 거부한다
- restore는 고정본을 읽기 전용으로만 열어 복사한다(고정본 바이트 그대로, 읽기 전용 그대로)
- make, keep-prev로 만든 고정본은 읽기 전용 파일이다
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _fm(monkeypatch, runs: Path):
    spec = importlib.util.spec_from_file_location("demo_fixed", ROOT / "scripts" / "demo_fixed.py")
    fm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fm)
    monkeypatch.setattr(fm, "RUNS", runs)
    for name, file in (("WORK", "demo.sqlite"), ("FIXED", "demo_fixed.sqlite"), ("WORK_LIST", "demo_runs.txt"),
                       ("FIXED_LIST", "demo_fixed_runs.txt"), ("PREV", "demo_fixed_prev.sqlite"),
                       ("PREV_LIST", "demo_fixed_prev_runs.txt")):
        monkeypatch.setattr(fm, name, runs / file)
    return fm


@pytest.mark.parametrize("name", ["demo_fixed.sqlite", "demo_fixed_prev.sqlite"])
def test_store_and_llm_refuse_fixed_files(tmp_path, name):
    from axagent.llm import LLM
    from axagent.llm.providers import FakeProvider
    from axagent.state import Store
    from axagent.state.store import ProtectedDB

    with pytest.raises(ProtectedDB):
        Store(tmp_path / name)
    with pytest.raises(ProtectedDB):
        LLM(FakeProvider(), db_path=tmp_path / name)
    assert not (tmp_path / name).exists()                       # 만들지도 않는다
    Store(tmp_path / "demo.sqlite")                              # 작업본은 연다


def test_make_restore_keep_prev_never_write_the_fixed_file(tmp_path, monkeypatch):
    from axagent.state import Store

    runs = tmp_path / "runs"
    runs.mkdir()
    fm = _fm(monkeypatch, runs)
    st = Store(runs / "demo.sqlite")
    rid = st.create_run("survey", {"x": 1})
    st.put(rid, "k", {"v": 1}, step="s")
    (runs / "demo_runs.txt").write_text(f"A {rid}\n", encoding="utf-8")
    assert fm.make() == 0
    fixed = runs / "demo_fixed.sqlite"
    assert not os.access(fixed, os.W_OK)                        # 읽기 전용 파일
    digest = hashlib.sha256(fixed.read_bytes()).hexdigest()
    st.put(rid, "k", {"v": 2}, step="s")                         # 작업본을 바꾼 뒤
    assert fm.restore() == 0                                     # 고정본에서 다시 만든다
    assert hashlib.sha256(fixed.read_bytes()).hexdigest() == digest and not os.access(fixed, os.W_OK)
    assert Store(runs / "demo.sqlite").get(rid, "k") == {"v": 1}
    assert fm.keep_prev() == 0
    prev = runs / "demo_fixed_prev.sqlite"
    assert not fixed.exists() and hashlib.sha256(prev.read_bytes()).hexdigest() == digest and not os.access(prev, os.W_OK)
