"""26부: Olist로 업종 흐름 뺀 변화 신호 검증 (모델 없음). 판정 기준은 docs/archive/백테스트_Olist.md '26부'에 돌리기 전에 적었다.

    .venv/bin/python scripts/olist_sector_signal.py <Olist 실행 DB 복사본> [--olist data/olist]

- 대상·정답·숨은 문제·부트스트랩은 기존 백테스트(analysis/backtest.py)와 같은 함수로 만든다.
- 판매자 업종: 기준일 앞 매출이 가장 큰 상품 분류. 신호는 sectors.measure(25부 정의, 평소 흔들림 기준 포함).
- 규칙 점수 + 신호: compute_blindspots의 extra_signals와 같은 식(쓸 수 있는 신호 평균에 신호 하나를 더해 평균).
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

RULE_ONLY, RULE_SIG = "규칙 점수만", "규칙 점수 + 업종 흐름 뺀 신호"


def load_tables(db: Path) -> dict[str, list[dict]]:
    from axagent.ingest.standard import TABLES

    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rid = c.execute("select run_id from runs order by created_at desc limit 1").fetchone()[0]
    out = {}
    for n in TABLES:
        r = c.execute("select data_json from artifacts where run_id=? and key=? order by version desc limit 1",
                      (rid, f"table:{n}")).fetchone()
        out[n] = json.loads(r[0]) if r else []
    return out


def categories(olist: Path) -> list[str]:
    """order_items 행 번호(1부터) → 상품 분류."""
    cat = {}
    with (olist / "olist_products_dataset.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            cat[r["product_id"]] = r.get("product_category_name") or "분류 없음"
    rows = [""]
    with (olist / "olist_order_items_dataset.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows.append(cat.get(r["product_id"], "분류 없음"))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("db", type=Path)
    ap.add_argument("--olist", type=Path, default=ROOT / "data" / "olist")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--basis", choices=["기본", "앞 기간 대비"], default="기본", help="사후 참고용(판정은 기본으로만)")
    a = ap.parse_args()

    from axagent.analysis import backtest as bt
    from axagent.analysis import risk as rk
    from axagent.analysis.blindspot import BlindSpotRules, deep_cap
    from axagent.refdata import ACCOUNT_TYPES, FALLBACK_TYPE, K, load_refdata
    from axagent.sectors import SK
    from axagent.sectors import index as ix
    from axagent.sectors import measure as ms

    ref = load_refdata()
    th = ref.th
    rules = BlindSpotRules.from_ref(ref)
    T = date(2018, 3, 1)
    drop, eval_months, min_orders = th.ratio(K.METRIC_DROP), th.int(K.BT_EVAL_MONTHS), th.int(K.BT_MIN_ORDERS)
    boot, seed = th.int(K.BT_BOOTSTRAP), 0
    tables = load_tables(a.db)
    sales = rk.sales_data(tables.get("orders") or [], tables.get("devices") or [], tables.get("device_links") or [])
    types = bt._types(tables.get("customers") or [], tables.get("responses") or [])
    for c in sales.monthly:
        types.setdefault(c, FALLBACK_TYPE)
    accounts = [c for c in sales.monthly if types.get(c) in ACCOUNT_TYPES]
    eligible = sorted(c for c in accounts if sum(1 for d in sales.days.get(c) or [] if d < T) >= min_orders)
    lab = rk.drop_labels(sales, eligible, types, T, eval_months, drop, end_month=sales.last_month)
    pop = sorted(lab["labels"])
    y = np.array([lab["labels"][c] for c in pop], dtype=bool)
    feats, _ = bt.features_at(tables, sales, pop, T, rules)
    rule = bt.rule_signals(tables, T, rules)
    hidden = bt.hidden_of(pop, feats, drop)
    k = deep_cap(len(pop), rules)

    # 판매자 월 매출(기준일 앞)과 업종
    cat_of_row = categories(a.olist)
    tcut = T.isoformat()[:7]
    vals: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    cat_rev: dict[str, Counter] = defaultdict(Counter)
    for o in tables["orders"]:
        code, d = str(o.get("customer_code") or ""), str(o.get("order_date") or "")[:7]
        if not code or len(d) < 7 or d >= tcut:
            continue
        v = float(o.get("amount") or 0.0)
        vals[code][d] += v
        r = o.get("_row")
        cat_rev[code][cat_of_row[r] if isinstance(r, int) and r < len(cat_of_row) else "분류 없음"] += v
    vals = {c: dict(v) for c, v in vals.items()}
    industry = {c: cnt.most_common(1)[0][0] for c, cnt in cat_rev.items() if cnt}
    idx = ix.build(values=vals, industry_of=industry, sector_of={i: "전체" for i in set(industry.values())},
                   unit_of={}, print_price=1.0, min_industry=int(SK.get(th, SK.MIN_INDUSTRY)), min_line=int(SK.get(th, SK.MIN_LINE)))
    months = idx["months"]
    total_flow = ix.chain(vals, months)["index"]
    basis = ms.default_basis(months) if a.basis == "기본" else ms.PREV
    kmul, full = SK.get(th, SK.SWING_K), SK.get(th, SK.ADJ_FULL) / 100
    sig, info = {}, Counter()
    for c in pop:
        v = vals.get(c) or {}
        ind = idx["industries"].get(industry.get(c)) or {}
        flow = ind["index"] if ind and not ind.get("small") else total_flow
        info["업종 흐름" if ind and not ind.get("small") else "전체 흐름(업종 표본 적음)"] += 1
        acc, fl = ms.change(v, months, 3, basis), ms.change(flow, months, 3, basis)
        adj = ms.adjusted(acc, fl)
        swing, _ = ms.usual_swing(v, flow, months, 3)
        small = ms.is_small(v, months, unit_price=1.0, min_months=int(SK.get(th, SK.SMALL_MONTHS)), min_revenue=0.0)
        verdict = ms.judge(adj, swing, k=kmul, small=small)
        info[verdict["state"]] += 1
        sig[c] = ms.signal(adj, verdict, full)
    base = np.array([rule[c][0] if c in rule else 0.0 for c in pop])
    comb = np.array([((rule[c][0] * len(rule[c][1]) + sig[c]) / (len(rule[c][1]) + 1)) if c in rule else sig[c] / 1
                     for c in pop])
    scores = {RULE_SIG: comb, RULE_ONLY: base}
    res_all = bt.evaluate(scores, y, k, boot, seed, pairs=((RULE_SIG, RULE_ONLY),))
    res_h = bt.evaluate({m: s[hidden] for m, s in scores.items()}, y[hidden], min(k, max(1, len(hidden))), boot, seed + 1,
                        pairs=((RULE_SIG, RULE_ONLY),))
    d = res_h["diffs"][0]
    lo = (d["ci"].get("auc") or [None])[0]
    effect = d["auc"] is not None and d["auc"] >= 0.02 and lo is not None and lo > 0
    out = {"cutoff": str(T), "n": len(pop), "positives": int(y.sum()), "hidden_n": len(hidden), "hidden_pos": int(y[hidden].sum()),
           "months": [months[0], months[-1]], "basis": basis, "industries": len(idx["industries"]),
           "small_industries": sum(1 for i in idx["industries"].values() if i["small"]), "flow_used": dict(info),
           "signal_nonzero": sum(1 for c in pop if sig[c] > 0),
           "all": {m: {"auc": res_all["methods"][m]["auc"], "ci": res_all["methods"][m]["ci"]["auc"],
                       "precision": res_all["methods"][m]["precision"]} for m in scores},
           "all_diff": res_all["diffs"][0], "hidden": {m: {"auc": res_h["methods"][m]["auc"], "ci": res_h["methods"][m]["ci"]["auc"]}
                                                     for m in scores},
           "hidden_diff": d, "effect": effect, "verdict": ("효과 있음" if effect else "효과 없음") if a.basis == "기본"
           else "사후 참고(판정에 쓰지 않음)"}
    text = json.dumps(out, ensure_ascii=False, indent=1, default=float)
    print(text)
    if a.out:
        a.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
