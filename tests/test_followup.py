"""B10 시간 앞당기기, 무응답 처리, 기대와 실제 (11/20). 가상 결과는 숫자와 그래프마다 '가상 결과 예시'."""

from __future__ import annotations

import importlib.util

import pytest

from axagent.decide import followup as fu


def test_deadline_resend_once_and_deterministic():
    r = fu.deadline([f"C-{i}" for i in range(40)], seed="R|1")
    assert r == fu.deadline([f"C-{i}" for i in range(40)], seed="R|1")
    assert set(r["resent"]) == set(f"C-{i}" for i in range(40)) - set(r["responded"])      # 답 없는 곳에 한 번
    assert set(r["late"]) | set(r["missing"]) == set(r["resent"]) and not set(r["late"]) & set(r["missing"])


def test_missing_goes_to_signal_and_cut_only_when_consecutive():
    bs = [{"code": "S-1", "stage": "정상", "consecutive_missing": 0}, {"code": "S-2", "stage": "사각지대",
                                                                      "consecutive_missing": 1}]
    out = {x["code"]: x for x in fu.next_signals(bs, ["S-1", "S-2"], cut_consecutive=2)}
    assert out["S-1"]["다음 회차"].startswith("구조적 공백 신호 반영") and out["S-1"]["연속 무응답"] == 1
    assert out["S-2"]["다음 회차"] == "끊김" and out["S-2"]["연속 무응답"] == 2


def test_virtual_effects_are_small_and_labeled():
    rows = [{"대상": "S-1", "액션": "A11 발주 주기 조정"}]
    rx = [{"target": "S-1", "action_id": "A11", "numbers": {"effect_lo": 1000.0, "effect_hi": 3000.0}}]
    e = fu.effects(rows, rx, seed="x")[0]
    assert 1000 <= e["_v"] <= 3000 and abs(e["_v"] - 2000) >= 1000 * fu.SWING[0] - 1e-9
    assert fu.VIRTUAL in e["가상 결과(월, 원)"]
    c = fu.control_compare(["a"] * 30, ["b"] * 3, base=2.0, uplift=0.025, seed="x")
    assert c["꼬리표"] == fu.VIRTUAL and c["심은 차이 비율"] == 0.025
    assert fu.control_compare(["a"], [], base=2.0, uplift=0.025, seed="x") is None


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("fu")
    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = {m[0]: m[1] for m in mod.seed(tmp / "d.sqlite", tmp / "demo")}
    return tmp, made


def test_time_forward_only_demo_runs_after_action_plan(seeded):
    from axagent.state import Store
    from axagent.ui import data

    tmp, made = seeded
    store = Store(tmp / "d.sqlite")
    with pytest.raises(ValueError):
        data.time_forward(store, made["E"], "t")                        # 승인 ② 전
    run = store.get_run(made["J"])
    cfg = dict(run["config"])
    tf = data.time_forward(store, made["J"], "김팀장")
    assert tf["label"] == fu.VIRTUAL and tf["control"] and tf["control"]["대조군"] == 3 and tf["control"]["보낸 쪽"] == 24
    assert any(e["kind"] == "time_forward" for e in store.events(made["J"]))
    import json
    import sqlite3

    con = sqlite3.connect(tmp / "d.sqlite")                             # 시연 실행이 아니면 막힘
    cfg.pop("llm_provider", None)
    con.execute("UPDATE runs SET config_json=? WHERE run_id=?", (json.dumps(cfg, ensure_ascii=False), made["F"]))
    con.commit()
    con.close()
    with pytest.raises(ValueError):
        data.time_forward(store, made["F"], "t")


def test_replay_and_results_pages_label_every_virtual_number(seeded, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from axagent.state import Store
    from axagent.ui import data

    tmp, made = seeded
    store = Store(tmp / "d.sqlite")
    if not store.get(made["J"], "time_forward"):
        data.time_forward(store, made["J"], "t")
    monkeypatch.setenv("AX_DB_PATH", str(tmp / "d.sqlite"))

    def replay():
        from axagent.ui import replay_page

        replay_page.render()

    at = AppTest.from_function(replay, default_timeout=30)
    at.session_state["run_id"] = made["J"]
    at.run()
    assert not at.exception and "단계" in at.progress[0].text if hasattr(at, "progress") else True
    at.button(key="rp_next").click().run()
    assert not at.exception
    assert all(fu.VIRTUAL in m.label for m in at.metric)                # 숫자마다 꼬리표

    def results():
        from axagent.ui import results_page

        results_page.render()

    rt = AppTest.from_function(results, default_timeout=30)
    rt.session_state["run_id"] = made["J"]
    rt.run()
    assert not rt.exception
    assert rt.metric and all(fu.VIRTUAL in m.label for m in rt.metric)
    assert any("보낸 쪽 24명" in m.label for m in rt.metric) and any("대조군 3명" in m.label for m in rt.metric)
    assert any(fu.SMALL_SAMPLE in w.value for w in rt.warning)          # 대조군 3명: 표본 적음, 효과 판단 불가
    assert any(fu.VIRTUAL in str(c) for df in rt.dataframe for c in df.value.columns)
    titles = [m.value for m in rt.markdown if "**" in m.value]
    assert titles and all(fu.VIRTUAL in t for t in titles)              # 표와 그래프 제목마다


def test_impact_page_is_filled_by_demo_runs_and_time_forward_changes_the_gap(seeded, monkeypatch):
    """U3 사업 효과: 시연 실행 I(승인 ② 전 제안)와 J(대조군, 시간 앞당기기)로 화면이 채워지고, 앞당기기 전에는 비어 있던
    이상과 현실 차이가 앞당긴 뒤에는 '가상 결과 예시'로 채워진다."""
    from streamlit.testing.v1 import AppTest

    from axagent.decide import impact as im
    from axagent.decide.prescribe import Assumptions
    from axagent.refdata import load_refdata
    from axagent.state import Store
    from axagent.ui import data

    tmp, made = seeded
    store = Store(tmp / "d.sqlite")
    res_i, _, _ = data.impact(store, made["I"])
    assert res_i["proposal"] and res_i["today"]
    assert im.view_of(res_i, im.TOTAL, im.REVENUE)["effect"]["mid"] > 0
    ref = load_refdata()
    asm = Assumptions(ref, store.get_run(made["J"])["config"].get("assumption_overrides"))
    inp = im.load_inputs(store, made["J"])
    inp.time_forward = None
    before = im.compute(inp, ref, asm)
    assert not before["proposal"] and im.view_of(before, im.TOTAL, im.REVENUE)["gap"] == []
    if not store.get(made["J"], "time_forward"):
        data.time_forward(store, made["J"], "t")
    tf = store.get(made["J"], "time_forward")
    assert tf["months"] == fu.NEXT_MONTHS and any(not e["실행"] for e in tf["executed"])
    after, inp2, _ = data.impact(store, made["J"])
    gap = im.view_of(after, im.TOTAL, im.REVENUE)["gap"]
    assert len(gap) == fu.NEXT_MONTHS and all(g["virtual"] for g in gap)
    assert {g["gap"] > 0 for g in gap} == {True, False}                 # 달마다 위아래가 섞임
    for g in (im.TOTAL, *im.TYPES):
        for sc in im.SCOPES:
            for r in im.view_of(after, g, im.REVENUE, sc)["rows"]:
                if r["month"] > after["today"]:
                    assert r["baseline"] <= r["low"] <= r["expected"] <= r["high"]
    monkeypatch.setenv("AX_DB_PATH", str(tmp / "d.sqlite"))

    def page():
        from axagent.ui import impact_page

        impact_page.render()

    for rid in (made["I"], made["J"]):
        at = AppTest.from_function(page, default_timeout=60)
        at.session_state["run_id"] = rid
        at.run()
        assert not at.exception and len(at.get("vega_lite_chart")) >= 6


def test_deadline_split_accounts_follow_assumption_and_personal_follow_current_rate():
    """21부: 거래처는 '마감 전 응답 70%, 다시 보낸 뒤 30%' 가정을 사람 수로 맞추고, 개인 고객은 지금 응답률 ±5%p. 매번 같다."""
    acc = [f"B-{i}" for i in range(10)]
    per = [f"P-{i:03d}" for i in range(30)]
    r = fu.deadline_split({fu.ACCOUNTS: acc, fu.PERSONAL: per}, seed="시연|2", rates={fu.PERSONAL: 0.167})
    assert r == fu.deadline_split({fu.ACCOUNTS: acc, fu.PERSONAL: per}, seed="시연|2", rates={fu.PERSONAL: 0.167})
    a, p = r["by_group"][fu.ACCOUNTS], r["by_group"][fu.PERSONAL]
    assert len(a["responded"]) == 7 and len(a["late"]) == 1 and len(a["missing"]) == 2      # 10곳의 70%, 남은 3곳의 30%
    answered = len(p["responded"]) + len(p["late"])
    assert 4 <= answered <= 6                                                              # 30명 × (16.7% ± 5%p)
    assert sorted(r["responded"]) == sorted(a["responded"] + p["responded"])
    five = fu.deadline_split({fu.ACCOUNTS: acc[:5]}, seed="x", rates={})["by_group"][fu.ACCOUNTS]
    assert len(five["responded"]) == 4                                                     # 3.5는 올림


def test_textko_plain_fields_args_and_who():
    """21부: 화면의 영어 내부 값을 한국어로(근거 글의 칸 이름, 도구 인자, 자동 처리 이름, 작업 이름)."""
    from axagent import textko

    assert textko.plain_fields("2025-12-15 필름 quantity 40.0; amount 480000.0") == "2025-12-15 필름 수량 40, 금액 480,000원"
    assert textko.args_text({"customer_code": "S-101"}) == "거래처 S-101"
    assert textko.who("demo_seed") == "시연 DB 만들기(자동)" and textko.task("brief_review") == "방문 브리핑 검토"


def test_replay_deadline_rows_split_late_and_missing_by_group():
    """22부: 늦게 온 답과 끝내 무응답도 거래처(곳)와 개인 고객(명)으로 나눈다(한 숫자로 더하면 단위가 맞지 않음)."""
    from axagent.ui.replay_page import deadline_rows

    acc = [f"B-{i}" for i in range(5)]
    per = [f"P-{i:03d}" for i in range(30)]
    dl = fu.deadline_split({fu.ACCOUNTS: acc, fu.PERSONAL: per}, seed="시연|2", rates={fu.PERSONAL: 0.167})
    rows = deadline_rows({"deadline": dl, "recipients": 35})
    a, p = dict(rows[0]), dict(rows[1])
    assert a["마감 전 응답 · 거래처"] == "4/5곳" and a["늦게 온 답 · 거래처"] == "0곳" and a["끝내 무응답 · 거래처"] == "1곳"
    assert p["마감 전 응답 · 개인 고객"].endswith("/30명") and p["끝내 무응답 · 개인 고객"].endswith("명")
    old = deadline_rows({"deadline": {"responded": ["a"], "resent": ["b"], "late": [], "missing": ["b"]}, "recipients": 2})
    assert dict(old[0])["끝내 무응답"] == "1곳"
