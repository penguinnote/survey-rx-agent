"""U3 사업 효과 (11/21). 손으로 셀 수 있는 작은 가상 자료로 숫자 정의를 확인한다.

- 최악 ≤ 낮은 경우 ≤ 기대 ≤ 높은 경우 (달마다, 유형과 전체, 매출과 이익)
- 전체 = 유형별 합 (달마다 모든 선)
- 같은 고객을 두 번 세지 않음 (한 거래처의 액션 둘, 같은 사람에게 간 발송 둘)
- 매출 회복은 떨어진 수량을 넘지 않음, 조치하지 않으면은 0 아래로 안 감
- 가상(시간 앞당기기)과 가정 표시, 매출 자료 없는 모드
"""

from __future__ import annotations

import copy

import pytest

from axagent.decide import impact as im
from axagent.decide.prescribe import Assumptions
from axagent.refdata import load_refdata

MONTHS = [f"2025-{m:02d}" for m in range(1, 13)] + ["2026-01", "2026-02"]
P, B, K = "개인 고객", "기업과 제휴처", "키오스크와 사진관"


def _rx(target, aid, *, kind="거래처", ctype=B, lever="L3", mid=12000.0, p=0.5, status="선택", causes=("C07",)):
    return {"plan": "AI", "target": target, "kind": kind, "customer_type": ctype, "action_id": aid, "action_name": aid,
            "lever": lever, "cause_codes": list(causes), "status": status,
            "numbers": {"effect_lo": mid / 2, "effect_mid": mid, "effect_hi": mid * 1.5, "success_p": p,
                        "assumptions": ["필름 1팩 마진 3000원(가정)"]}}


def make_inputs(*, plan: bool = True, survey_only: tuple[str, ...] = (), drop_to_zero: bool = False) -> im.Inputs:
    customers = ([{"customer_code": f"P-{i}", "customer_type": P, "region": "서울 마포구"} for i in range(1, 5)]
                 + [{"customer_code": "B-1", "customer_type": B, "region": "서울 송파구"},
                    {"customer_code": "B-2", "customer_type": B, "region": "부산 해운대구"},
                    {"customer_code": "K-1", "customer_type": K, "region": "대전 유성구"},
                    {"customer_code": "K-2", "customer_type": K, "region": "대전 유성구"}])
    orders = []
    for j, m in enumerate(MONTHS):
        for code in ("B-1", "B-2"):
            q = 40 if code == "B-1" or j < len(MONTHS) - 3 else 20          # B-2는 마지막 3개월 반토막
            if drop_to_zero:
                q = max(0, 400 - 40 * j)                                     # 가파르게 떨어짐
            orders.append({"customer_code": code, "order_date": f"{m}-15", "quantity": q, "amount": q * 12000})
        for i in range(1, 5):
            orders.append({"customer_code": f"P-{i}", "order_date": f"{m}-10", "quantity": 3, "amount": 3 * 11000})
    devices = [{"device_id": f"D-{c}", "customer_code": None, "period": f"{m}-01", "prints": 1000 + (j % 3) * 10}
               for c in ("K-1", "K-2") for j, m in enumerate(MONTHS)]
    links = [{"device_id": "D-K-1", "customer_code": "K-1"}, {"device_id": "D-K-2", "customer_code": "K-2"}]
    profiles = [{"customer_type": P, "mode": "설문과 주문", "metric_table": "orders"},
                {"customer_type": B, "mode": "설문과 주문", "metric_table": "orders"},
                {"customer_type": K, "mode": "기기 기록까지", "metric_table": "devices"}]
    for p in profiles:
        if p["customer_type"] in survey_only:
            p.update(mode="설문만", metric_table=None)
    rx = [_rx("B-1", "A08", mid=12000), _rx("B-1", "A10", mid=18000),                     # 같은 거래처 액션 둘
          _rx("B-2", "A10", mid=150000, p=1.0),                                           # 떨어진 수량(20)을 넘는 효과
          _rx(P, "A03", kind="세그먼트", ctype=P, lever="L1", mid=3600, causes=("C03",)),   # 같은 사람들에게 발송 둘
          _rx(P, "A01", kind="세그먼트", ctype=P, lever="L1", mid=3600, causes=("C01",)),
          _rx("K-1", "A11", ctype=K, lever="L4", mid=10000, status="이번 달 한도 초과(보류)", causes=("C10",)),
          _rx("K-2", "A13", ctype=K, lever="L4", mid=8000, causes=("C11",))]
    targets = [{"target": "B-1", "kind": "거래처", "dropped": False, "table": "orders", "current": 40, "expected": 40},
               {"target": "B-2", "kind": "거래처", "dropped": True, "table": "orders", "current": 20, "expected": 40},
               {"target": P, "kind": "세그먼트", "recipients": 4, "table": None},
               {"target": "K-1", "kind": "거래처", "table": "devices"}, {"target": "K-2", "kind": "거래처", "table": "devices"}]
    send = [{"회사 고객 ID": f"P-{i}", "액션": a} for a in ("A03 쿠폰", "A01 미션") for i in (1, 2, 3)]   # P-4는 대조군
    the_plan = {"rows": [{"대상": t, "액션": f"{a} 이름"} for t, a in (("B-1", "A08"), ("B-1", "A10"), ("B-2", "A10"),
                                                                    (P, "A03"), (P, "A01"))],
                "send_list": send,
                "held": [{"target": "K-1", "action_id": "A11", "status": "이번 달 한도 초과(보류)"},
                         {"target": "K-2", "action_id": "A13", "status": "보류(안내문 빈칸)"}]} if plan else None
    consent = [{"customer_code": f"P-{i}", "consent": True} for i in range(1, 5)]
    responses = [{"customer_code": c["customer_code"], "round": r, "answer": "4"} for r in ("1", "2")
                 for c in customers[: (8 if r == "1" else 5)]]
    return im.Inputs(customers=customers, orders=orders, devices=devices, device_links=links, profiles=profiles,
                     prescriptions=rx, targets=targets, plan=the_plan, consent=consent,
                     period_split={"rounds": ["1", "2"], "eval_rounds": ["2"], "eval_start": "2026-02-01"},
                     blindspots=[{"code": "K-2", "stage": "끊김", "customer_type": K}], responses=responses,
                     cause_results=[{"customer_code": "B-1", "round": "1", "codes": [{"code": "C16"}]}], seed="시험")


@pytest.fixture(scope="module")
def ref():
    return load_refdata()


def run(inp, ref):
    return im.compute(inp, ref, Assumptions(ref))


def V(res, group, view=im.REVENUE, scope=im.ALL):
    return im.view_of(res, group, view, scope)


def future_rows(res, group, view, scope=im.ALL):
    return [r for r in V(res, group, view, scope)["rows"] if r["month"] > res["today"]]


# --------------------------------------------------------------------------- 순서와 합


def test_worst_low_expected_high_in_order(ref):
    res = run(make_inputs(), ref)
    for g in (im.TOTAL, *im.TYPES):
        for view in im.VIEWS:
            for sc in im.SCOPES:
                rows = future_rows(res, g, view, sc)
                assert rows
                for r in rows:
                    assert 0 <= r["baseline"] <= r["low"] <= r["expected"] <= r["high"], (g, view, sc, r)
                    assert r["base_lo"] <= r["baseline"] <= r["base_hi"]
                    assert r["protect"] == pytest.approx(r["expected"] - r["baseline"])
                for n, s in V(res, g, view, sc)["summary"].items():
                    assert s["최악"] <= s["낮은 경우"] <= s["기대"] <= s["높은 경우"]
    assert set(V(res, im.TOTAL)["summary"]) == {3, 6, 12}


def test_total_equals_sum_of_types_every_month(ref):
    res = run(make_inputs(), ref)
    for view in im.VIEWS:
        for sc in im.SCOPES:
            tot = {r["month"]: r for r in V(res, im.TOTAL, view, sc)["rows"]}
            for m, r in tot.items():
                for f in (*im.LINES, "protect"):
                    parts = [{x["month"]: x for x in V(res, t, view, sc)["rows"]}[m][f] for t in im.TYPES]
                    if r[f] is not None:
                        assert r[f] == pytest.approx(sum(parts), rel=1e-12), (view, sc, m, f)
            eff = V(res, im.TOTAL, view, sc)["effect"]
            assert eff["mid"] == pytest.approx(sum(V(res, t, view, sc)["effect"]["mid"] for t in im.TYPES))


def test_same_customer_is_counted_once_and_recovery_is_capped(ref):
    res = run(make_inputs(), ref)
    eff = {t: V(res, t)["effect"]["mid"] for t in im.TYPES}
    # B-1: 액션 둘 중 큰 것(18,000원 이익 = 6팩) × 성공 0.5 × 단가 12,000원 = 36,000원 (더하면 60,000원)
    # B-2: 50팩이지만 떨어진 수량 20팩까지 × 성공 1.0 × 12,000원 = 240,000원
    assert eff[B] == pytest.approx(36000 + 240000)
    # 개인 고객: 3,600원 이익 = 1.2팩 ÷ 수신 동의 4명 × 성공 0.5 = 1인 0.15팩, 보낸 3명(대조군 1명 뺌) × 단가 11,000원.
    # 같은 3명에게 간 A03과 A01은 한 번만 센다
    assert eff[P] == pytest.approx(0.15 * 3 * 11000)
    assert eff[K] == 0                                                   # 보류와 확인 필요는 기대 선에 넣지 않음
    capped = [e for e in res["effects"] if e.capped]
    assert [e.target for e in capped] == ["B-2"]
    assert any("넘지 않게" in a for a in res["assumptions"])
    # 이익 보기: 같은 수량 × 마진(필름 3,000원)
    assert V(res, B, im.PROFIT)["effect"]["mid"] == pytest.approx((3 + 20) * 3000)


def test_effect_ramps_in_after_the_execution_month(ref):
    res = run(make_inputs(), ref)
    rows = future_rows(res, B, im.REVENUE)
    full = V(res, B)["effect"]["mid"]
    gaps = [r["expected"] - r["baseline"] for r in rows[:4]]
    assert gaps == pytest.approx([full / 3, full * 2 / 3, full, full])


def test_baseline_never_goes_below_zero(ref):
    res = run(make_inputs(drop_to_zero=True), ref)
    rows = future_rows(res, B, im.REVENUE)
    assert rows[-1]["baseline"] == 0 and all(r["baseline"] >= 0 for r in rows)
    assert "계절 지수를 잡지 못함" in res["groups"][B]["baseline_note"]
    assert "계절 지수로 보정" in run(make_inputs(), ref)["groups"][B]["baseline_note"]   # 14개월이라 계절 보정
    assert all(r["base_lo"] >= 0 for r in rows)


def test_prices_come_from_orders_and_assumed_values_are_marked(ref):
    res = run(make_inputs(), ref)
    u = res["units"]
    assert u[P].price == pytest.approx(11000) and not u[P].price_assumed
    assert u[K].price_assumed and u[K].unit == "매"                    # 기기 기록에는 금액이 없음
    assert any("가정" in a and K in a for a in res["assumptions"])


# --------------------------------------------------------------------------- 상태, 기회, 목표


def test_statuses_without_plan_are_proposals(ref):
    res = run(make_inputs(plan=False), ref)
    assert res["proposal"]
    st = {(e.target, e.action_id): e.status for e in res["effects"]}
    assert st[("B-1", "A10")] == im.PROPOSED and st[("K-1", "A11")] == im.HELD
    res2 = run(make_inputs(), ref)
    st2 = {(e.target, e.action_id): e.status for e in res2["effects"]}
    assert st2[("B-1", "A10")] == im.APPROVED and st2[("K-1", "A11")] == im.HELD and st2[("K-2", "A13")] == im.CHECK


def test_opportunities_and_fill_list(ref):
    res = run(make_inputs(), ref)
    _, units = im.build_series(customers=make_inputs().customers, orders=make_inputs().orders,
                               devices=make_inputs().devices, device_links=make_inputs().device_links,
                               profiles=make_inputs().profiles, asm=Assumptions(ref))
    opps = im.opportunities(res, units, im.REVENUE)
    by_type = {r["type"]: r["value"] for r in im.group_sum(opps, "type")}
    # 실행 기록이 없으면 승인된 처방 모두 + 보류(K-1 10,000원 이익 = 50매) + 확인 필요(K-2 40매)
    assert by_type[B] == pytest.approx(36000 + 240000)
    assert by_type[K] == pytest.approx((50 * 0.5 + 40 * 0.5) * res["units"][K].price)
    assert sum(r["value"] for r in im.group_sum(opps, "region")) == pytest.approx(sum(o["value"] for o in opps))
    f = im.fill_list(res, opps, im.REVENUE)
    assert f["gap"] == pytest.approx(V(res, im.TOTAL)["effect"]["mid"])
    vals = [r["value"] for r in f["rows"]]
    assert vals == sorted(vals, reverse=True) and f["covered"]


def test_protect_counts_cut_and_c16_accounts(ref):
    inp = make_inputs()
    res = run(inp, ref)
    rows = {r["code"]: r for r in im.protect(res, inp, im.REVENUE)}
    assert set(rows) == {"K-2", "B-1"}
    assert rows["B-1"]["annual"] == pytest.approx(40 * 12000 * 12) and rows["B-1"]["basis"] == "최근 12개월 합"
    assert "끊김" in rows["K-2"]["why"] and rows["B-1"]["why"] == "운영 중단 고민" and rows["B-1"]["codes"] == ["C16"]
    assert "C16" not in rows["B-1"]["why"]                                    # 화면에는 이름, 코드는 마우스를 올릴 때만


def test_target_override_and_profit_conversion(ref):
    inp = make_inputs()
    inp.target_overrides = {B: {"value": 1_000_000, "by": "김팀장", "at": 0}}
    res = run(inp, ref)
    assert all(r["target"] == 1_000_000 for r in future_rows(res, B, im.REVENUE))
    u = res["units"][B]
    assert all(r["target"] == pytest.approx(1_000_000 * u.margin / u.price) for r in future_rows(res, B, im.PROFIT))
    p = future_rows(res, P, im.REVENUE)
    assert all(r["target"] == r["expected"] for r in p)                # 고치지 않은 유형은 기본값


def test_save_target_only_by_lead_and_logged(tmp_path):
    from axagent.review.roles import LEAD, SALES
    from axagent.state import Store
    from axagent.ui import data

    store = Store(tmp_path / "t.sqlite")
    rid = store.create_run("survey", {})
    with pytest.raises(PermissionError):
        data.save_impact_target(store, rid, B, 500000, "이담당", SALES)
    data.save_impact_target(store, rid, B, 500000, "김팀장", LEAD)
    data.save_impact_target(store, rid, B, None, "김팀장", LEAD)
    log = store.get(rid, "impact_target_log")
    assert [(e["전"], e["후"], e["누가"]) for e in log] == [(None, 500000, "김팀장"), (500000, None, "김팀장")]
    assert all(e["언제"] for e in log) and store.get(rid, "impact_targets") == {}


# --------------------------------------------------------------------------- 가상 결과와 평가 회차


def _forwarded(inp):
    inp = copy.deepcopy(inp)
    inp.time_forward = {"months": 3, "seed": "시험",
                        "executed": [{"대상": r["대상"], "액션": r["액션"], "실행": r["대상"] != "B-1"}
                                     for r in inp.plan["rows"]],
                        "effects": [{"대상": "B-2", "액션": "A10 이름", "_v": 90000.0},
                                    {"대상": P, "액션": "A03 이름", "_v": 3000.0},
                                    {"대상": P, "액션": "A01 이름", "_v": 3000.0}],
                        "deadline": {"responded": ["P-1", "B-1"], "late": ["K-1"]}, "recipients": 8}
    return inp


def test_time_forward_fills_virtual_actuals_and_gap(ref):
    before = run(make_inputs(), ref)
    assert not before["virtual"] and V(before, im.TOTAL)["gap"] == []
    inp = _forwarded(make_inputs())
    res = run(inp, ref)
    assert res["virtual"] and len(res["virtual_months"]) == 3
    for g in (im.TOTAL, *im.TYPES):
        rows = future_rows(res, g, im.REVENUE)
        assert [r["virtual"] for r in rows[:4]] == [True, True, True, False]
        assert all(r["actual"] is not None for r in rows[:3]) and rows[3]["actual"] is None
        gap = V(res, g)["gap"]
        assert len(gap) == 3 and all(x["virtual"] for x in gap)
        for r in rows[:3]:
            assert r["low"] - 1e-6 <= r["actual"] <= r["high"] + 1e-6         # 가상 결과는 범위 안
        if g in (im.TOTAL, B, P):                                          # 처방 대상이 있는 유형은 위아래가 섞임
            signs = {x["gap"] > 0 for x in gap}
            assert signs == {True, False}, (g, gap)
        assert [x["gap"] for x in V(res, g, scope=im.TARGETS)["gap"]] == pytest.approx([x["gap"] for x in gap])
    k = im.kpis(res, inp, ref, im.REVENUE)
    r = k["result"]
    assert r["집계"] and r["처방 실행률"]["n"] == 3 and r["처방 실행률"]["of"] == 5
    g = r["목표 달성률"]
    last = [x for x in future_rows(res, im.TOTAL, im.REVENUE) if x["actual"] is not None][-1]
    assert g["month"] == last["month"] and g["value"] == pytest.approx(last["actual"] / last["target"])   # 그래프와 같은 달, 같은 값
    assert g["compare"].endswith("대비") and k["response"]["virtual"]
    assert k["response"]["value"] == pytest.approx(3 / 8)
    before = im.kpis(run(make_inputs(), ref), make_inputs(), ref, im.REVENUE)["result"]
    assert not before["집계"] and before["why"] == "실행 전" and "처방 실행률" not in before
    assert im.kpis(run(make_inputs(plan=False), ref), make_inputs(plan=False), ref, im.REVENUE)["result"]["why"] == "승인 ② 전"
    # B-1(실행 안 됨)은 남은 기회로 남고, 실행된 처방의 고객은 빠진다
    _, units = im.build_series(customers=inp.customers, orders=inp.orders, devices=inp.devices,
                               device_links=inp.device_links, profiles=inp.profiles, asm=Assumptions(ref))
    left = {o["key"] for o in im.opportunities(res, units, im.REVENUE)}
    assert "B-1" in left and "B-2" not in left and "P-1" not in left


def test_backtest_uses_training_months_only(ref):
    inp = make_inputs()
    res = run(inp, ref)
    bt = im.backtest(res, inp, ref, im.REVENUE)
    assert bt[B]["eval_months"] == ["2026-02"]
    assert all(r["damped"] is None and r["linear"] is None for r in bt[B]["rows"][:-2])
    assert bt[B]["error"] is not None and bt[B]["error_linear"] is not None and im.TOTAL in bt


# --------------------------------------------------------------------------- 매출 자료 없는 모드


def test_survey_only_types_show_trends_not_revenue(ref):
    inp = make_inputs(survey_only=(P,))
    res = run(inp, ref)
    assert not res["groups"][P]["revenue"] and P not in res["units"]
    tot = V(res, im.TOTAL)
    b = {r["month"]: r for r in V(res, B)["rows"]}
    k = {r["month"]: r for r in V(res, K)["rows"]}
    assert all(r["expected"] == pytest.approx(b[r["month"]]["expected"] + k[r["month"]]["expected"])
               for r in tot["rows"] if r["expected"] is not None)     # 전체 = 매출 자료가 있는 유형의 합
    trend = im.survey_trend(P, inp.responses, inp.customers, inp.cause_results, ["1", "2"])
    assert [t["응답률"] for t in trend] == [1.0, 1.0] and trend[0]["만족도"] == 4.0
    all_survey = run(make_inputs(survey_only=im.TYPES), ref)
    assert all_survey["today"] is None and not all_survey["groups"][im.TOTAL]["revenue"]


# --------------------------------------------------------------------------- 화면


def _seed_store(path, inp: im.Inputs, *, demo: bool = True) -> tuple:
    from axagent.state import Store

    store = Store(path)
    rid = store.create_run("survey", {"llm_provider": "fake-demo"} if demo else {})
    put = {"table:customers": inp.customers, "table:orders": inp.orders, "table:devices": inp.devices,
           "table:device_links": inp.device_links, "data_profiles": inp.profiles, "action_rx": inp.prescriptions,
           "rx_targets": inp.targets, "table:consent": inp.consent, "period_split": inp.period_split,
           "blindspots": inp.blindspots, "table:responses": inp.responses, "cause_codes": inp.cause_results}
    if inp.plan:
        put["action_plan"] = inp.plan
    if inp.time_forward:
        put["time_forward"] = inp.time_forward
    for k, v in put.items():
        store.put(rid, k, v)
    return store, rid


def _page(path, rid):
    from streamlit.testing.v1 import AppTest

    def app():
        from axagent.ui import impact_page

        impact_page.render()

    at = AppTest.from_function(app, default_timeout=60)
    at.session_state["run_id"] = rid
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def _titles(at) -> list[str]:
    import json

    out = []
    for el in at.get("vega_lite_chart"):
        spec = json.loads(el.proto.spec)
        t = spec.get("title")
        t = " ".join(t["text"]) if isinstance(t, dict) and isinstance(t.get("text"), list) else \
            (t.get("text") if isinstance(t, dict) else t)
        out.append((t or "", json.dumps(spec, ensure_ascii=False)))
    return out


def test_page_labels_virtual_and_assumed(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "p.sqlite"))
    store, rid = _seed_store(tmp_path / "p.sqlite", make_inputs())
    at = _page(tmp_path, rid)
    charts = _titles(at)
    assert charts
    for title, spec in charts:
        if "처방 실행 시 기대" in spec or "낮은 경우" in spec:
            assert "가정" in title, title                                  # 기대와 범위에는 '가정'
        assert im.VIRTUAL not in title                                     # 앞당기기 전에는 가상 꼬리표 없음
    assert any(e.label == "가정값 보기 (기대, 범위, 기본 목표에 쓴 값)" for e in at.expander)
    assert any("가정" in m.value for m in at.markdown)

    store2, rid2 = _seed_store(tmp_path / "q.sqlite", _forwarded(make_inputs()))
    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "q.sqlite"))
    at2 = _page(tmp_path, rid2)
    for title, spec in _titles(at2):
        if f"실제 ({im.VIRTUAL})" in spec or "실제가 기대보다" in spec or "달성률" in title:
            assert im.VIRTUAL in title, title                              # 가상 실제가 든 그래프마다
    assert any(im.VIRTUAL in w.value for w in at2.warning)
    goal = [m.value for m in at2.markdown if m.value.startswith("**목표 달성")]
    assert goal and all(im.VIRTUAL in g for g in goal)                 # 목표 달성 막대 제목
    labels = [m.label for m in at2.metric]
    assert all("가상" in lb for lb in labels if lb.startswith(("목표 달성률", "처방 실행률", "지킨 매출", "응답률")))
    assert any(lb.startswith("목표 달성률 (") for lb in labels)                # 칸에 어느 달인지


def test_page_without_revenue_data_says_connect_revenue(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "s.sqlite"))
    store, rid = _seed_store(tmp_path / "s.sqlite", make_inputs(survey_only=im.TYPES))
    at = _page(tmp_path, rid)
    texts = [i.value for i in at.info]
    assert any("매출 자료를 연결하면 보입니다" in t for t in texts)


# --------------------------------------------------------------------------- 11/21: 처방 대상, 감쇠 추세, 지키는 매출, 순서


def test_targets_scope_plus_rest_is_all_and_effect_is_bigger_share(ref):
    res = run(make_inputs(), ref)
    assert res["groups"][B]["target_codes"] == ["B-1", "B-2"] and res["groups"][P]["target_codes"] == ["P-1", "P-2", "P-3"]
    assert res["groups"][K]["target_codes"] == []                      # 보류와 확인 필요만 있는 유형
    tg, al = future_rows(res, P, im.REVENUE, im.TARGETS), future_rows(res, P, im.REVENUE, im.ALL)
    for a, b in zip(tg, al):
        assert a["expected"] - a["baseline"] == pytest.approx(b["expected"] - b["baseline"])   # 효과는 같고
        assert a["baseline"] < b["baseline"]                                                  # 바탕은 작아서
    today_t = next(r for r in V(res, P, scope=im.TARGETS)["rows"] if r["month"] == res["today"])["actual"]
    today_a = next(r for r in V(res, P)["rows"] if r["month"] == res["today"])["actual"]
    assert today_t == pytest.approx(3 * 3 * 11000) and today_a == pytest.approx(4 * 3 * 11000)
    gain_t = (tg[5]["expected"] - tg[5]["baseline"]) / today_t
    gain_a = (al[5]["expected"] - al[5]["baseline"]) / today_a
    assert gain_t > gain_a                                             # 처방 대상 안에서는 비율이 더 큼


def test_damped_trend_falls_less_than_a_straight_line():
    months = [f"2025-{m:02d}" for m in range(7, 13)]
    y = {m: 100.0 - 10 * i for i, m in enumerate(months)}            # 달마다 10씩 떨어짐
    fut = [f"2026-{m:02d}" for m in range(1, 13)]
    lin = im.baseline(y, months, fut, trend_months=6, phi=1.0)
    dmp = im.baseline(y, months, fut, trend_months=6, phi=0.8)
    assert lin.values["2026-01"] == pytest.approx(40) and lin.values["2026-06"] == 0      # 직선은 반년 만에 0
    assert dmp.values["2026-01"] == pytest.approx(50 - 8)                                  # 50 − 10×0.8
    assert dmp.values["2026-12"] == pytest.approx(50 - 10 * sum(0.8 ** h for h in range(1, 13)))
    assert all(dmp.values[m] >= lin.values[m] for m in fut)
    assert all(dmp.lo[m] <= dmp.values[m] <= dmp.hi[m] for m in fut)
    assert dmp.hi["2026-12"] >= 50                                     # 띠의 위쪽은 더 떨어지지 않는 평평한 선까지


def test_damping_is_chosen_by_eval_error_or_read_from_settings(ref, tmp_path):
    import shutil

    from axagent.refdata import load_refdata

    res = run(make_inputs(), ref)
    st = res["settings"]
    assert st["phi"] in im.PHI_GRID and st["phi_basis"] == "평가 회차 오차가 가장 작은 값"
    assert st["phi_errors"] and st["phi"] == min(st["phi_errors"], key=lambda p: (round(st["phi_errors"][p], 6), -p))
    inp = make_inputs()
    inp.period_split = {"rounds": ["1"], "eval_rounds": [], "eval_start": None}
    assert run(inp, ref)["settings"]["phi"] == pytest.approx(0.8)     # 평가 회차가 없으면 기본값
    assets = tmp_path / "assets"
    shutil.copytree(ref.assets_dir, assets)
    p = assets / "thresholds.csv"
    p.write_text(p.read_text(encoding="utf-8").replace("조치하지 않으면 감쇠 계수,자동", "조치하지 않으면 감쇠 계수,0.6"),
                 encoding="utf-8")
    fixed = run(make_inputs(), load_refdata(assets))["settings"]
    assert fixed["phi"] == 0.6 and fixed["phi_basis"] == "설정값 표의 값"
    assert res["settings"]["outlook_months"] == 6


def test_protected_revenue_and_recovery_rate(ref):
    inp = make_inputs()
    res = run(inp, ref)
    for months in (6, 12):                                                   # 위에서 고른 전망과 같은 기간
        p = im.kpis(res, inp, ref, im.REVENUE, months)["plan"]["지키는 매출"]
        rows = future_rows(res, im.TOTAL, im.REVENUE)[:months]
        assert p["mid"] == pytest.approx(sum(r["expected"] - r["baseline"] for r in rows)) and p["months"] == months
        assert p["lo"] <= p["mid"] <= p["hi"]
    pre = im.kpis(res, inp, ref, im.REVENUE)["pre"]
    assert pre["change"] == pytest.approx(0.0) and pre["from"] == "2026-01" and pre["to"] == "2026-02"   # 조치 전 현황
    rr = im.recovery_rate(res, inp, im.REVENUE)
    # B-2는 진단 때 20팩(기대 40팩). 평가 기간(2026-02)도 20팩이라 되찾은 것 없음: 실제 0%
    assert rr["kind"] == "실제(평가 기간)" and rr["value"] == pytest.approx(0.0) and rr["lost"] == pytest.approx(20 * 12000)
    inp2 = make_inputs()
    inp2.period_split = {"rounds": ["1"], "eval_rounds": [], "eval_start": None}
    rr2 = im.recovery_rate(run(inp2, ref), inp2, im.REVENUE)
    assert rr2["kind"] == "기대(가정)" and rr2["value"] == pytest.approx(240000 / (20 * 12000))   # 떨어진 만큼까지 회복 기대


def test_ties_are_broken_by_account_code():
    rows = [{"target": t, "action_id": "A10", "action": "", "type": B, "cause": "C07", "status": "승인", "kind": "거래처",
             "value": 5000.0, "key": t, "region": "r"} for t in ("B-9", "B-1", "B-5")]
    assert [r["target"] for r in im.by_prescription(rows)] == ["B-1", "B-5", "B-9"]
    assert [r["target"] for r in im.group_sum(rows, "target")] == ["B-1", "B-5", "B-9"]


def test_prescribe_batch_result_follows_input_order():
    from datetime import date

    from axagent.decide import prescribe as px
    from axagent.refdata import load_refdata

    ref = load_refdata()
    asm = px.Assumptions(ref)
    ts = [px.Target(target=c, kind="거래처", customer_type=B, decision="처방 확정", cause_codes=["C07"], current=40,
                    table="orders") for c in ("B-9", "B-1", "B-5")]
    out = px.run_batch(1, ts, ref=ref, cases=[], asm=asm, today=date(2026, 3, 1), type_avg={}, ask=None)
    assert list(out.picks) == ["B-9", "B-1", "B-5"]


# --------------------------------------------------------------------------- 11/21 둘째: 첫인상, 이름, 가상 응답률, 그래프


def test_virtual_response_rate_stays_within_five_points():
    from axagent.decide import followup as fu

    people = [f"P-{i:03d}" for i in range(35)]
    for cur in (0.26, 0.5, 0.95, 0.02):
        for seed in ("a", "b", "c", "d", "e"):
            dl = fu.deadline(people, seed=seed, current_rate=cur)
            rate = (len(dl["responded"]) + len(dl["late"])) / len(people)
            assert abs(rate - cur) <= fu.RATE_BAND + 1e-9, (cur, seed, rate)
            assert sorted(dl["responded"] + dl["late"] + dl["missing"]) == people
            assert set(dl["late"]) <= set(dl["resent"])


def test_target_line_only_when_overridden_and_end_labels(ref):
    import json

    from axagent.ui import impact_page as pg

    res = run(make_inputs(), ref)
    rows = V(res, B)["rows"]
    spec = json.dumps(pg.scenario_chart(rows, res["today"], "t", own_target=False).to_dict(), ensure_ascii=False)
    assert "목표 = 기대" in spec and '"목표"' not in spec
    assert "조치하지 않으면 대비 +" in spec                                    # 선 끝 숫자
    inp = make_inputs()
    inp.target_overrides = {B: {"value": 1_000_000}}
    res2 = run(inp, ref)
    spec2 = json.dumps(pg.scenario_chart(V(res2, B)["rows"], res2["today"], "t", own_target=True).to_dict(),
                       ensure_ascii=False)
    assert '"목표"' in spec2 and "목표 = 기대" not in spec2


def test_names_replace_codes_and_units_are_split(ref):
    from axagent.ui import impact_page as pg

    res = run(make_inputs(), ref)
    assert pg.cause_name(res, "C11") == "기계 고장" and pg.cause_name(res, "C16") == "운영 중단 고민"
    assert pg.action_name(res, "A10") != "A10"
    assert 'title="C11"' in pg._hover("기계 고장", "C11")
    codes = res["groups"][B]["target_codes"] + res["groups"][P]["target_codes"]
    assert pg.who_counts(res, codes) == "거래처 2곳, 개인 고객 3명"
    assert not any(a.startswith("처방 효과: L") for a in res["assumptions"])          # 레버 코드도 빼고 이름만


# --------------------------------------------------------------------------- 일하는 시간 (11/21)


def test_work_summary_by_role_ai_time_and_current_method(ref, tmp_path):
    import shutil

    from axagent.refdata import load_refdata

    inp = make_inputs()
    inp.work_times = [{"role": "데이터 담당자", "seconds": 120.0}, {"role": "데이터 담당자", "seconds": 60.0},
                      {"role": "영업 팀장", "seconds": 1800.0}, {"role": "영업 담당자", "seconds": None}]   # 저장 전 카드는 빼고
    inp.events = [{"step": "map", "kind": "started", "created_at": 0}, {"step": "map", "kind": "waiting_approval", "created_at": 4},
                  {"step": "build", "kind": "started", "created_at": 900}, {"step": "build", "kind": "done", "created_at": 901}]
    inp.cost_usd = 0.5
    ws = im.work_summary(inp, ref, Assumptions(ref))
    assert ws["roles"]["데이터 담당자"] == {"seconds": 180.0, "cards": 2} and ws["roles"]["영업 담당자"]["cards"] == 0
    assert ws["ai_seconds"] == pytest.approx(5.0)                     # 승인을 기다린 시간(4초 → 900초)은 빠짐
    assert ws["cost_krw"] == pytest.approx(0.5 * 1400) and ws["recorded"]
    assert all(ws["current"][r]["hours"] is None for r in im.ROLES)  # 기본값은 비어 있음(본선 당일 확인)
    assets = tmp_path / "assets"
    shutil.copytree(ref.assets_dir, assets)
    p = assets / "assumptions.csv"
    p.write_text(p.read_text(encoding="utf-8").replace("지금 방식 시간: 데이터 담당자 · 설문 취합,,", "지금 방식 시간: 데이터 담당자 · 설문 취합,8,")
                 .replace("지금 방식 시간: 데이터 담당자 · 분석,,", "지금 방식 시간: 데이터 담당자 · 분석,4,"), encoding="utf-8")
    ref2 = load_refdata(assets)
    ws2 = im.work_summary(inp, ref2, Assumptions(ref2))
    cur = ws2["current"]["데이터 담당자"]
    assert cur["hours"] == 12 and cur["filled"] == 2 and cur["saved_seconds"] == pytest.approx(12 * 3600 - 180)
    assert ws2["current"]["영업 담당자"]["saved_seconds"] is None    # 기록이 없으면 비교하지 않음


def test_page_work_row_waits_for_rehearsal_then_shows_times(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "w.sqlite"))
    store, rid = _seed_store(tmp_path / "w.sqlite", make_inputs())
    at = _page(tmp_path, rid)
    assert any("리허설 뒤에 집계" in m.value for m in at.markdown)
    assert any(m.label == "AI 처리 시간" for m in at.metric) and any(m.label == "실행 비용" for m in at.metric)
    assert any("본선 당일 확인" in c.value for c in at.caption)
    store.db.execute("INSERT INTO approvals (run_id, step, status, created_at, approver) VALUES (?, 'map', 'approved', 0, ?)",
                     (rid, "데이터 담당자"))
    aid = store.db.execute("SELECT MAX(id) FROM approvals").fetchone()[0]
    store.open_card(aid, rid, "map", "데이터 담당자", at=100.0)
    store.close_card(aid, "승인", "김", 1800, at=175.0)
    at2 = _page(tmp_path, rid)
    m = next(m for m in at2.metric if m.label == "데이터 담당자 (사람)")
    assert m.value == "1분 15초"


def test_control_group_shows_sizes_and_small_sample():
    from axagent.decide import followup as fu

    c = fu.control_compare(["a"] * 24, ["b"] * 3, base=3.0, uplift=0.025, seed="x", min_n=30)
    assert c["보낸 쪽"] == 24 and c["대조군"] == 3 and c["표본 적음"] and c["최소 인원"] == 30
    big = fu.control_compare(["a"] * 40, ["b"] * 30, base=3.0, uplift=0.025, seed="x", min_n=30)
    assert not big["표본 적음"]
