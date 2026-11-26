"""U2 '오늘 할 일' (11/20, 11/21부터 '더 보기' 메뉴. 첫 화면은 홈이고 test_home_theme.py가 본다). 역할별 승인 대기와 확인 필요를 먼저 보인다."""

from __future__ import annotations

import importlib.util

import pytest

from axagent.review import roles


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("home")
    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = {m[0]: m[1] for m in mod.seed(tmp / "d.sqlite", tmp / "demo")}
    return tmp, made


def test_today_items_by_role(seeded):
    from axagent.state import Store
    from axagent.ui import data

    tmp, made = seeded
    store = Store(tmp / "d.sqlite")
    lead = data.today_items(store, roles.LEAD)
    assert {a["run_id"] for a in lead["approvals"]} >= {made["E"], made["F"], made["I"]}
    assert any(c["종류"] == "안내문 빈칸" for c in lead["checks"]) and all(c["역할"] == roles.LEAD for c in lead["checks"])
    sales = data.today_items(store, roles.SALES)
    assert any(a["run_id"] == made["H"] for a in sales["approvals"])                    # 인터뷰 마감
    urgent = [c for c in sales["checks"] if c["종류"] == "담당자에게 넘긴 인터뷰"]
    assert urgent and {c["대상"] for c in urgent} == {"K-12"}
    alls = data.today_items(store, None)
    assert set(alls["by_role"]) >= {roles.DATA, roles.SALES, roles.LEAD}


def test_home_page_shows_counts_and_opens_inbox(seeded, monkeypatch):
    from streamlit.testing.v1 import AppTest

    tmp, made = seeded
    monkeypatch.setenv("AX_DB_PATH", str(tmp / "d.sqlite"))

    def page():
        from axagent.ui import today_page

        today_page.render()

    at = AppTest.from_function(page, default_timeout=30)
    at.session_state["user_role"] = roles.SALES
    at.run()
    assert not at.exception and at.title[0].value == "오늘 할 일"
    labels = [m.label for m in at.metric]
    assert labels[:3] == ["승인 대기", "확인 필요", "넘긴 인터뷰 (운영 중단 고민)"]
    assert any("바로 연락할 거래처" in e.value for e in at.error)
    btn = next(b for b in at.button if b.key and b.key.startswith("home_open:"))
    btn.click().run()
    assert at.session_state["inbox_choice"] == int(btn.key.split(":")[1])
