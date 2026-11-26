"""실데이터 백테스트와 새 위험 점수 (11/21 6부), 학습 기간 안 후보 고르기 (11/21 가). 가상 거래처로 시험한다. 모델은 부르지 않는다."""

from __future__ import annotations

import random
from datetime import date

import numpy as np
import pytest

from axagent.analysis import backtest as bt
from axagent.analysis import risk as rk


def _orders(n: int = 260, seed: int = 3, bump_after: str | None = None) -> list[dict]:
    """거래처 n곳, 2024-01 ~ 2025-12 월별 주문. 일부는 어느 달부터 매출이 반으로 줄고, 줄기 두 달 전부터 주문이 뜸해진다."""
    rnd = random.Random(seed)
    rows = []
    for i in range(n):
        code = f"K-{i:03d}"
        start = rnd.randrange(6, 30) if rnd.random() < 0.45 else 99
        for m in range(24):
            month = f"{2024 + m // 12}-{m % 12 + 1:02d}"
            k = 3 if m < start - 2 else (1 if m < start else 2)
            amt = 100_000 * (0.5 if m >= start else 1.0) * (0.8 + 0.4 * rnd.random())
            if bump_after and month >= bump_after and i % 2 == 0:
                amt *= 5           # 평가 기간 값만 바꿈(누수 시험). 모두 같이 바꾸면 시장 흐름으로 나눠 정답이 그대로라 반만
            for d in range(k):
                rows.append({"customer_code": code, "order_date": f"{month}-{5 + 7 * d:02d}", "amount": amt / k})
    return rows


def _tables(orders):
    return {"orders": orders, "customers": [{"customer_code": f"K-{i:03d}", "customer_type": "기업과 제휴처"} for i in range(260)],
            "responses": [], "devices": [], "device_links": [], "sales_memos": []}


def _rules():
    from axagent.analysis.blindspot import BlindSpotRules
    from axagent.refdata import load_refdata

    return BlindSpotRules.from_ref(load_refdata())


def _run(tables, **kw):
    args = dict(cutoff=date(2025, 7, 1), eval_months=6, drop=0.1, min_orders=10, k=None, boot=100, seed=7,
                rules=_rules(), l2=1.0, min_accounts=200, min_positives=20)
    args.update(kw)
    return bt.run_backtest(tables, **args)


def test_auc_and_topk_metrics():
    s = np.array([0.9, 0.8, 0.7, 0.1, 0.2, 0.3])
    y = np.array([True, True, False, False, False, True])
    assert rk.auc(s, y) == pytest.approx(8 / 9)
    assert rk.auc([1, 1, 1], [True, False, True]) == 0.5                # 동점은 평균 순위
    p, r, a, hits = bt.metrics(s, y, 2)
    assert (p, r, hits) == (1.0, 2 / 3, 2)


def test_logistic_regression_finds_the_signal():
    rng = np.random.default_rng(0)
    X = rng.normal(size=(500, 2))
    y = (X[:, 0] * 2 + rng.normal(size=500) > 0).astype(float)
    w = rk.fit_logistic(X, y, l2=1.0)
    assert w[1] > 1.0 and abs(w[2]) < 0.3


def test_backtest_runs_and_uses_no_evaluation_period_data():
    base = _run(_tables(_orders()))
    assert base["population"]["n"] > 200 and base["result"]["k"] == 15 and base["risk_model"]["used"]
    m = base["result"]["methods"]
    assert all(m[x]["ci"]["auc"] for x in m if x != bt.RANDOM)
    assert set(bt.METHODS) <= set(m) and bt.RANKAVG in m and bt.CHOSEN in m
    assert m[bt.RANDOM]["expected"] and m[bt.CHOSEN]["of"] == base["chosen"]
    pairs = [tuple(d["of"]) for d in base["result"]["diffs"]]
    assert (bt.RULE, bt.SAT) in pairs and (bt.CHOSEN, bt.TREND) in pairs and all(d["ci"]["auc"] for d in base["result"]["diffs"])
    assert base["hidden"] and bt.CHOSEN in base["hidden"]["methods"] and base["hidden"]["diffs"]
    # 기준일 뒤 값만 바꾸면 정답은 바뀌어도 가중치, 신호, 후보 비교(학습 기간 안 자료)는 그대로다
    other = _run(_tables(_orders(bump_after="2025-07")))
    assert other["risk_model"]["weights"] == base["risk_model"]["weights"]
    assert other["selection"]["auc"] == base["selection"]["auc"] and other["chosen"] == base["chosen"]
    assert other["population"]["positives"] != base["population"]["positives"]
    rows = bt.table_rows(base["result"])
    assert rows[0]["방법"] == bt.RULE and "맞힘" in rows[0]["건수"] and "(" in rows[-1]["AUC"]
    assert rows[-1]["방법"].startswith(bt.CHOSEN + " = ")
    text = bt.report_md(base)
    assert "돌리기 전에 정한 기준" in text and "학습 기간 안에서 고른 후보" in text and "지금 규칙 점수 - 설문 만족도 낮은 순" in text


def test_backtest_without_enough_training_falls_back_to_rule():
    r = _run(_tables(_orders()), min_accounts=10_000)
    assert not r["risk_model"]["used"] and bt.NEW not in r["result"]["methods"]
    assert "규칙 점수를 씀" in r["risk_model"]["reason"]
    assert not r["selection"]["ok"] and r["chosen"] == bt.RULE and r["result"]["methods"][bt.CHOSEN]["of"] == bt.RULE
    assert any("학습 조건 미달" in x[next(k for k in x if k.startswith("상위"))] for x in bt.table_rows(r["result"]))


def test_selection_picks_best_inner_auc_and_never_reads_evaluation_period():
    """후보 넷을 학습 기간 안 확인 구간 AUC로 비교해 가장 높은 것을 고른다. 평가 기간 자료를 지워도 고른 결과는 같다."""
    tables = _tables(_orders())
    r = _run(tables)
    sel = r["selection"]
    assert sel["ok"] and set(sel["auc"]) <= set(bt.CANDIDATES) and bt.RULE in sel["auc"] and bt.TREND_ADJ in sel["auc"]
    assert sel["basis"] == "숨은 문제만 AUC" and set(sel["auc_all"]) == set(sel["auc"])
    best = max((c for c in sel["auc"] if sel["auc"][c] is not None), key=lambda c: (sel["auc"][c], -bt.CANDIDATES.index(c)))
    assert sel["chosen"] == best and r["chosen"] == best
    assert sel["check"]["features_at"] == "2025-01-01" and sel["check"]["labels"] == "2025-01-01 ~ 2025-06"
    assert sel["fit"]["features_at"] == "2024-07-01"
    cut = _tables([o for o in _orders() if o["order_date"] < "2025-07"])          # 평가 기간 주문을 모두 지움
    from axagent.analysis.blindspot import BlindSpotRules  # noqa: F401
    sales = rk.sales_data(cut["orders"])
    F = bt._Feats(cut, sales, sorted(sales.monthly), _rules())
    types = {c: "기업과 제휴처" for c in sales.monthly}
    sel2, _ = bt.select_candidate(F, sorted(c for c in sales.monthly if len(sales.days[c]) >= 10), types, date(2025, 7, 1),
                                  eval_months=6, drop=0.1, l2=1.0, min_accounts=200, min_positives=20, min_orders=10)
    assert sel2["auc"] == sel["auc"] and sel2["chosen"] == sel["chosen"]


def test_sensitivity_is_post_hoc_and_keeps_main_result():
    main = _run(_tables(_orders()), boot=50)
    both = _run(_tables(_orders()), boot=50, sensitivity=(0.3,))
    assert both["result"] == main["result"] and both["criteria"] == main["criteria"]
    s = both["sensitivity"][0]
    assert s["drop"] == 0.3 and s["post_hoc"] and s["positives"] <= both["population"]["positives"]
    assert "사후 민감도: 하락 기준 30% (본 결과의 기준이 아님)" in bt.report_md(both)


def test_demo_runs_keep_rule_score_and_rows(tmp_path):
    """시연 데이터는 거래처가 적어 새 위험 점수를 학습하지 않는다. 사각지대 행에 risk 칸이 생기지 않고 결과는 그대로."""
    import importlib.util

    from axagent.state import Store

    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = {m[0]: m[1] for m in mod.seed(tmp_path / "d.sqlite", tmp_path / "demo")}
    store = Store(tmp_path / "d.sqlite")
    for label in ("E", "I", "J"):
        info = store.get(made[label], "risk_model")
        assert info and info["kind"] == rk.RULE_KIND and not info["used_for_rank"]
        assert info["mode"] == "자동" and not info["selection"]["ok"] and info["rank_by"] == bt.RULE
        assert all("risk" not in r for r in store.get(made[label], "blindspots"))


def _fixed_db():
    from pathlib import Path

    p = Path("data/runs/demo_fixed.sqlite")
    if not p.exists():
        pytest.skip("고정본(data/runs/demo_fixed.sqlite)이 없는 환경")
    return p


def test_fixed_db_rows_do_not_change_under_auto(tmp_path):
    """고정본의 학습 표와 사각지대 행으로 '자동'을 다시 돌려도 행(점수, 단계, 순서)이 그대로다. 고정본은 복사본으로 연다."""
    import shutil

    from axagent.analysis.blindspot import BlindSpotRow
    from axagent.state import Store

    src = _fixed_db()
    shutil.copyfile(src, tmp_path / "f.sqlite")          # 읽기 전용 권한은 옮기지 않는다(16부 고정본 보호)
    store = Store(tmp_path / "f.sqlite")
    checked = 0
    for run in store.list_runs(50):
        rid = run["run_id"]
        stored = store.get(rid, "blindspots")
        if not stored:
            continue
        rows = [BlindSpotRow.model_validate(d) for d in stored]
        before = [r.model_dump(mode="json") for r in rows]
        train = {k: store.get(rid, f"train:{k}") or [] for k in ("orders", "devices", "responses", "sales_memos")}
        train["customers"] = store.get(rid, "table:customers") or []
        info = bt.pipeline_risk(train, rows, _rules(), eval_months=6, drop=0.1, l2=1.0, min_accounts=200,
                                min_positives=20, mode="자동")
        assert info["rank_by"] == bt.RULE and not info["used_for_rank"]
        assert [r.model_dump(mode="json") for r in rows] == before
        checked += 1
    assert checked >= 3


def test_pipeline_risk_reranks_only_when_setting_is_on():
    from axagent.analysis.blindspot import BlindSpotRow
    from axagent.schemas import BlindSpotStage

    orders = [o for o in _orders() if o["order_date"] < "2025-07"]
    rows = [BlindSpotRow(code=f"K-{i:03d}", customer_type="기업과 제휴처", stage=BlindSpotStage.NORMAL, score=0.0,
                         top_share=None, group="기업과 제휴처", signals={"구조적 공백": 0.0}, reasons=[]) for i in range(260)]
    kw = dict(eval_months=6, drop=0.1, l2=1.0, min_accounts=200, min_positives=20)
    off = bt.pipeline_risk({"orders": orders}, rows, _rules(), mode="0", **kw)
    assert off["kind"] == rk.RULE_KIND and not off["used_for_rank"] and rows[0].risk and rows[0].score == 0.0
    assert "설정" in off["reason"]
    auto = bt.pipeline_risk({"orders": orders}, [r.model_copy(deep=True) for r in rows], _rules(), mode="자동", **kw)
    assert auto["selection"]["ok"] and auto["rank_by"] == auto["selection"]["chosen"] and "설정 자동" in auto["reason"]
    on = bt.pipeline_risk({"orders": orders}, rows, _rules(), mode="1", **kw)
    assert on["kind"] == rk.MODEL_KIND and on["used_for_rank"]
    assert rows[0].score == max(r.score for r in rows) and rows[0].risk["used_for_rank"]
    assert any(r.stage != BlindSpotStage.NORMAL for r in rows)


def test_auto_reranks_with_chosen_candidate():
    from axagent.analysis.blindspot import BlindSpotRow
    from axagent.schemas import BlindSpotStage

    orders = [o for o in _orders() if o["order_date"] < "2025-07"]
    rows = [BlindSpotRow(code=f"K-{i:03d}", customer_type="기업과 제휴처", stage=BlindSpotStage.NORMAL, score=0.0,
                         top_share=None, group="기업과 제휴처", signals={"구조적 공백": 0.0}, reasons=[]) for i in range(260)]
    kw = dict(eval_months=6, drop=0.1, l2=1.0, min_accounts=200, min_positives=20)
    sel, _ = bt.select_candidate(bt._Feats({"orders": orders}, rk.sales_data(orders), [r.code for r in rows], _rules()),
                                 [r.code for r in rows], {r.code: r.customer_type for r in rows}, date(2025, 7, 1), **kw)
    info = bt.pipeline_risk({"orders": orders}, rows, _rules(), mode="자동", **kw)
    assert info["rank_by"] == sel["chosen"]
    if sel["chosen"] != bt.RULE:
        assert info["used_for_rank"] and all(r.risk and r.risk["rank_by"] == sel["chosen"] for r in rows)
        assert 0 < min(r.score for r in rows) and max(r.score for r in rows) <= 1


def test_board_shows_backtest_with_synthetic_banner(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from axagent.state import Store
    from axagent.ui.board import SYNTHETIC

    store = Store(tmp_path / "d.sqlite")
    rid = store.create_run("survey", {"inputs": ["/x/data/scale_test/data/a.csv"]}, first_step="ingest")
    r = _run(_tables(_orders()))
    r["synthetic"] = True
    store.put(rid, "backtest", r, step="backtest")
    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "d.sqlite"))

    def page():
        from axagent.ui import board

        board.render()

    at = AppTest.from_function(page, default_timeout=60)
    at.session_state["run_id"] = rid
    at.run()
    assert not at.exception
    assert any("실데이터 백테스트" in s.value for s in at.subheader)
    assert any(SYNTHETIC in m.value for m in at.markdown)


# --------------------------------------------------------------------------- 11/22 7부: 점수 고르기 보완


def test_check_fold_uses_same_population_rule_as_evaluation():
    """확인 구간 대상은 그 구간 기준일(T1) 앞 주문 수로 정한다. T 앞에는 넘어도 T1 앞에 모자란 새 거래처는 확인 구간에서 빠진다."""
    orders = _orders()
    months = ["2024-10", "2024-11", "2024-12"] + [f"2025-{m:02d}" for m in range(1, 13)]
    late = [{"customer_code": f"N-{i:02d}", "order_date": f"{mo}-{10 + d}", "amount": 50_000}
            for i in range(30) for mo in months for d in range(2)]    # 2024-10부터 달마다 2건: T1 앞 6건, T 앞 18건
    tables = _tables(orders + late)
    tables["customers"] += [{"customer_code": f"N-{i:02d}", "customer_type": "기업과 제휴처"} for i in range(30)]
    r = _run(tables)
    sel = r["selection"]
    assert r["population"]["eligible"] >= 260 + 30 - 5             # T 앞 주문 18건이라 평가 대상에는 듦
    assert sel["check"]["min_orders"] == 10 and sel["check"]["n"] <= 260
    loose = _run(tables, min_orders=0)
    assert loose["selection"]["check"]["n"] > sel["check"]["n"]


def test_market_adjust_removes_common_flow_and_marks_short_history():
    """모든 거래처 매출이 같이 두 배가 되면 시장 흐름을 뺀 변화는 그대로다. 기록이 짧은 거래처는 '자료 부족'으로 적고 중앙값으로 채운다."""
    orders = [o for o in _orders() if o["order_date"] < "2025-07"]
    doubled = [dict(o, amount=o["amount"] * (2 if o["order_date"] >= "2025-04" else 1)) for o in orders]
    new = [{"customer_code": "NEW", "order_date": "2025-05-03", "amount": 10.0},
           {"customer_code": "NEW", "order_date": "2025-06-03", "amount": 10.0}]
    t = date(2025, 7, 1)
    out = []
    for rows in (orders + new, doubled + new):
        s = rk.sales_data(rows)
        codes = sorted(s.monthly)
        types = {c: "기업과 제휴처" for c in codes}
        feats = {c: rk.sales_features(s, c, t) for c in codes}
        adj, miss = rk.market_adjust(s, feats, codes, types, t)
        out.append((feats, adj, miss))
    (f0, a0, m0), (f1, a1, m1) = out
    c = "K-001"
    assert f1[c]["매출 3개월 변화"] != pytest.approx(f0[c]["매출 3개월 변화"])          # 그냥 변화율은 바뀜
    assert a1[c]["매출 3개월 변화"] == pytest.approx(a0[c]["매출 3개월 변화"], abs=1e-9)   # 흐름을 뺀 값은 그대로
    assert "매출 3개월 변화" not in f0["NEW"] and rk.short_history(m0) == ["NEW"]
    med = float(np.median([a0[x]["매출 3개월 변화"] for x in a0 if x != "NEW"]))
    assert a0["NEW"]["매출 3개월 변화"] == pytest.approx(med)


def test_selection_basis_is_hidden_auc_and_report_shows_both():
    r = _run(_tables(_orders()))
    sel = r["selection"]
    ck = sel["check"]
    assert ck["hidden_n"] <= ck["n"] and "short_share" in ck
    rows = bt.selection_rows(sel)
    assert "확인 구간 숨은 문제만 AUC(고르는 기준)" in rows[0] and "확인 구간 전체 AUC(참고)" in rows[0]
    text = bt.report_md(r)
    assert "숨은 문제" in sel["reason"] and "낙관적일 수 있음" in text and "자료 부족" in text
    assert r["criteria"]["method"] == bt.METHOD_VERSION
    # 표의 '매출 추세만'은 예전 그대로(시장 흐름을 빼지 않음), 후보 쪽은 따로 줄이 있음
    assert bt.TREND in r["result"]["methods"] and bt.TREND_ADJ in r["result"]["methods"]


def test_old_selection_records_still_render():
    """7부 앞에 저장한 선택 기록(후보가 '매출 추세만', 전체 AUC 하나)도 표로 그린다."""
    old = {"auc": {bt.RULE: 0.626, bt.TREND: 0.574, bt.RANKAVG: 0.618}, "excluded": {bt.NEW: "학습 조건 미달"},
           "chosen": bt.RULE, "ok": True}
    rows = bt.selection_rows(old)
    assert [r["후보"] for r in rows] == ["지금 규칙 점수", "매출 추세만", "규칙과 매출 추세 순위 평균", "새 위험 점수(로지스틱)"]
    assert rows[0][""] == "고름" and "학습 기간 안 확인 구간 AUC" in rows[0]
