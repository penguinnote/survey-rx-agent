"""새 위험 점수 진단 (11/21 가). 백테스트에서 새 위험 점수가 낮을 때 원인을 본다. 모델은 부르지 않는다.

    AX_DB_PATH=<DB> .venv/bin/python scripts/backtest_diagnose.py <실행ID> --cutoff 2018-03-01 [--eval-months 6] [--min-orders 30]

- 신호 하나씩 단독(학습 기간 안 / 평가 AUC), 매출 추세 하나만 로지스틱, 규제와 표준화, 하나씩 빼기, 신호 분포와 시장 흐름 차이.
- 평가 기간 정답은 진단(사후 확인)에만 쓴다. 이 결과로 설정이나 기준을 고르지 않는다.
"""

from __future__ import annotations

import argparse
import os
from datetime import date
from pathlib import Path

import numpy as np

from axagent.analysis import backtest as bt
from axagent.analysis import risk as rk
from axagent.analysis.blindspot import BlindSpotRules
from axagent.ingest.standard import TABLES
from axagent.refdata import ACCOUNT_TYPES, FALLBACK_TYPE, K, load_refdata
from axagent.state import Store

ALL = [*rk.SALES, *rk.SURVEY, *rk.RULE]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id")
    ap.add_argument("--cutoff", required=True)
    ap.add_argument("--eval-months", type=int, default=6)
    ap.add_argument("--min-orders", type=int, default=30)
    ap.add_argument("--drop", type=float)
    a = ap.parse_args()
    store = Store(Path(os.environ.get("AX_DB_PATH", "data/runs/axagent.sqlite")))
    tables = {n: store.get(a.run_id, f"table:{n}") or [] for n in TABLES}
    ref = load_refdata()
    rules = BlindSpotRules.from_ref(ref)
    drop = a.drop if a.drop is not None else ref.th.ratio(K.METRIC_DROP)
    T, EM = bt._first(date.fromisoformat(a.cutoff)), a.eval_months
    sales = rk.sales_data(tables["orders"], tables["devices"], tables["device_links"])
    types = bt._types(tables["customers"], tables["responses"])
    for c in sales.monthly:
        types.setdefault(c, FALLBACK_TYPE)
    acc = [c for c in sales.monthly if types.get(c) in ACCOUNT_TYPES]
    elig = sorted(c for c in acc if sum(1 for d in sales.days.get(c) or [] if d < T) >= a.min_orders)
    lab = rk.drop_labels(sales, elig, types, T, EM, drop, end_month=sales.last_month)
    pop = sorted(lab["labels"])
    y = np.array([lab["labels"][c] for c in pop])
    feats, _ = bt.features_at(tables, sales, pop, T, rules)
    T1 = bt._back(T, EM)
    lab1 = rk.drop_labels(sales, elig, types, T1, EM, drop, end_month=rk.shift(rk.month(T), -1))
    tc = sorted(lab1["labels"])
    y1 = np.array([lab1["labels"][c] for c in tc])
    feats1, _ = bt.features_at(tables, sales, tc, T1, rules)
    print(f"평가: {len(pop)}곳 중 정답 {y.sum()} ({y.mean():.0%}) | 학습 기간 안: {len(tc)}곳 중 정답 {y1.sum()} ({y1.mean():.0%})")

    def fit_eval(names, l2=1.0, standardize=True):
        names = [k for k in names if sum(1 for c in tc if k in feats1[c]) >= max(10, len(tc) // 5)]
        mean = {k: float(np.mean([feats1[c][k] for c in tc if k in feats1[c]])) for k in names}
        std = {k: float(np.std([feats1[c].get(k, mean[k]) for c in tc])) for k in names}
        names = [k for k in names if std[k] > 1e-9]
        if not names:
            return None, None
        if not standardize:
            std = {k: 1.0 for k in names}
        m = lambda F, cs: np.array([[(F[c].get(k, mean[k]) - mean[k]) / (std[k] or 1) for k in names] for c in cs])  # noqa: E731
        w = rk.fit_logistic(m(feats1, tc), y1.astype(float), l2=l2)
        return rk.auc(m(feats1, tc) @ w[1:], y1), rk.auc(m(feats, pop) @ w[1:], y)

    fmt = lambda v: "—" if v is None else f"{v:.3f}"   # noqa: E731
    print("\n[신호 하나씩] 학습 기간 안 AUC / 평가 AUC / 자료 있는 비율(안, 평가)")
    for k in ALL:
        a1, a2 = fit_eval([k])
        c1 = sum(1 for c in tc if k in feats1[c]) / max(1, len(tc))
        c2 = sum(1 for c in pop if k in feats[c]) / max(1, len(pop))
        print(f"  {k}: {fmt(a1)} / {fmt(a2)} / {c1:.0%}, {c2:.0%}")
    tr = np.array([-feats[c].get("매출 3개월 변화", 0.0) for c in pop])
    tr1 = np.array([-feats1[c].get("매출 3개월 변화", 0.0) for c in tc])
    print(f"\n[매출 추세] 방법(없는 값 0): 평가 {fmt(rk.auc(tr, y))}, 학습 기간 안 {fmt(rk.auc(tr1, y1))}. "
          f"로지스틱 하나(없는 값 평균): {tuple(map(fmt, fit_eval(['매출 3개월 변화'])))}")
    print("\n[신호 전체] 규제와 표준화: 학습 기간 안 / 평가")
    for l2 in (0.0, 1.0, 10.0, 100.0):
        print(f"  규제 {l2}: {' / '.join(map(fmt, fit_eval(ALL, l2)))}")
    print(f"  표준화 없이(규제 1): {' / '.join(map(fmt, fit_eval(ALL, 1.0, False)))}")
    full = fit_eval(ALL)[1]
    print(f"\n[하나씩 빼기] 평가 AUC (전체 {fmt(full)})")
    for k in ALL:
        print(f"  {k} 뺌: {fmt(fit_eval([x for x in ALL if x != k])[1])}")
    for name, group in (("매출 신호만", rk.SALES), ("설문 신호만", rk.SURVEY), ("규칙 네 신호만", rk.RULE)):
        print(f"  {name}: {' / '.join(map(fmt, fit_eval(list(group))))}")
    print("\n[분포와 시장 흐름]")
    print(f"  유형별 시장 비율: 학습 기간 안 {lab1.get('index')}, 평가 {lab.get('index')}")
    for k in rk.SALES:
        v1 = [feats1[c][k] for c in tc if k in feats1[c]]
        v2 = [feats[c][k] for c in pop if k in feats[c]]
        if v1 and v2:
            print(f"  {k}: 학습 기간 안 중앙값 {np.median(v1):+.2f}, 평가 {np.median(v2):+.2f}")


if __name__ == "__main__":
    main()
