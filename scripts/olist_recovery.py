"""Olist 회복 사례 표 (11/22 밤 8부 방안 2-7). 모델을 부르지 않는다. 원본 CSV는 읽기만 한다(고치지 않음, 저장소에 넣지 않음).

    .venv/bin/python scripts/olist_recovery.py --csv data/olist --cutoff 2018-03-01 [--db 복사본.sqlite --run RUN] [--out 표.md]

- 판매자 월 매출(주문 품목 price, 날짜는 shipping_limit_date: 백테스트와 같은 기준)로 하락 사건과 회복을 찾는다(cases/internal.py와
  같은 정의: 분기 경계마다 시장 흐름을 뺀 10% 하락, 하락 뒤 2분기 안에 하락 전의 90% 이상이면 회복).
- 하락 전 3개월과 하락 뒤 회복 확인 기간(6개월)을 비교한 변화: 배송 기간 단축, 늦은 배송 비율 감소, 운임 감소, 가격 인하(5% 이상),
  상품 가짓수 증가(상품 분류 파일이 없어 product_id 가짓수), 리뷰 점수 상승, 주문 빈도 회복.
- 기준일 전: 회복 확인 기간까지 기준일 앞에 끝난 사건으로 변화를 찾는다. 기준일 뒤: 회복 확인 기간이 기준일 뒤로 걸친 사건으로 같은
  계산을 해서, 회복한 곳과 못 한 곳의 차이 방향이 같은지 본다.
- --db/--run을 주면 그 실행에 'recovery_backtest'로 저장한다(성과판 '사례 품질'의 기간 밖 유지). 복사본에만 쓴다.
"""

from __future__ import annotations

import argparse
import csv
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from axagent.analysis import risk as rk  # noqa: E402
from axagent.cases import internal as ic  # noqa: E402

FEATS = ("배송 기간이 짧아짐(0.5일 이상)", "늦은 배송 비율이 줄어듦", "품목당 운임이 줄어듦", "가격을 5% 이상 내림",
         "상품 가짓수가 늘어남", "리뷰 점수가 올라감", "주문 빈도가 하락 전의 90% 이상으로 돌아옴")


def _d(s: str) -> datetime | None:
    try:
        return datetime.fromisoformat(s[:19]) if s else None
    except ValueError:
        return None


def load(folder: Path):
    orders = {}
    with open(folder / "olist_orders_dataset.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            buy, got, est = _d(r["order_purchase_timestamp"]), _d(r["order_delivered_customer_date"]), \
                _d(r["order_estimated_delivery_date"])
            orders[r["order_id"]] = {"days": (got - buy).total_seconds() / 86400 if got and buy else None,
                                     "late": (got > est) if got and est else None}
    reviews = defaultdict(list)
    with open(folder / "olist_order_reviews_dataset.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                reviews[r["order_id"]].append(float(r["review_score"]))
            except ValueError:
                pass
    items = []
    with open(folder / "olist_order_items_dataset.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            d = _d(r["shipping_limit_date"])
            if not d:
                continue
            items.append({"seller": r["seller_id"], "date": d.date(), "order": r["order_id"], "product": r["product_id"],
                          "price": float(r["price"] or 0), "freight": float(r["freight_value"] or 0)})
    return items, orders, reviews


def _add(t: date, m: int) -> date:
    s = rk.shift(rk.month(t), m)
    return date(int(s[:4]), int(s[5:7]), 1)


def features(e: ic.Event, by_seller: dict, orders: dict, reviews: dict) -> dict[str, bool | None]:
    pre = [x for x in by_seller[e.code] if _add(e.t, -3) <= x["date"] < e.t]
    post = [x for x in by_seller[e.code] if _add(e.t, 3) <= x["date"] < _add(e.t, 9)]
    f: dict[str, bool | None] = {k: None for k in FEATS}
    if not pre or not post:
        f[FEATS[6]] = (len(post) / 6 >= 0.9 * len(pre) / 3) if pre else None
        return f

    def mean(xs):
        xs = [x for x in xs if x is not None]
        return statistics.mean(xs) if xs else None

    d0, d1 = mean(orders.get(x["order"], {}).get("days") for x in pre), mean(orders.get(x["order"], {}).get("days") for x in post)
    if d0 is not None and d1 is not None:
        f[FEATS[0]] = d1 <= d0 - 0.5
    l0 = mean(float(v) for x in pre if (v := orders.get(x["order"], {}).get("late")) is not None)
    l1 = mean(float(v) for x in post if (v := orders.get(x["order"], {}).get("late")) is not None)
    if l0 is not None and l1 is not None:
        f[FEATS[1]] = l1 < l0
    f[FEATS[2]] = mean(x["freight"] for x in post) < mean(x["freight"] for x in pre)
    f[FEATS[3]] = mean(x["price"] for x in post) <= 0.95 * mean(x["price"] for x in pre)
    f[FEATS[4]] = len({x["product"] for x in post}) > len({x["product"] for x in pre})
    r0 = mean(s for x in pre for s in reviews.get(x["order"], []))
    r1 = mean(s for x in post for s in reviews.get(x["order"], []))
    if r0 is not None and r1 is not None:
        f[FEATS[5]] = r1 > r0
    f[FEATS[6]] = len(post) / 6 >= 0.9 * len(pre) / 3
    return f


def diffs(events: list[ic.Event], feats: dict) -> list[dict]:
    rec = [e for e in events if e.recovered]
    nor = [e for e in events if not e.recovered]
    out = []
    for k in FEATS:
        a = [e for e in rec if feats[e.code][k] is not None]
        b = [e for e in nor if feats[e.code][k] is not None]
        if not a or not b:
            continue
        ay, by_ = sum(1 for e in a if feats[e.code][k]), sum(1 for e in b if feats[e.code][k])
        out.append({"change": k, "recovered": [ay, len(a)], "not_recovered": [by_, len(b)],
                    "diff": round(ay / len(a) - by_ / len(b), 3)})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=str(ROOT / "data" / "olist"))
    ap.add_argument("--cutoff", default="2018-03-01")
    ap.add_argument("--db")
    ap.add_argument("--run")
    ap.add_argument("--out")
    a = ap.parse_args()
    cutoff = date.fromisoformat(a.cutoff)
    items, orders, reviews = load(Path(a.csv))
    sales = rk.sales_data([{"customer_code": x["seller"], "order_date": x["date"], "amount": x["price"]} for x in items])
    by_seller = defaultdict(list)
    for x in items:
        by_seller[x["seller"]].append(x)
    active = sorted(c for c, ds in sales.days.items() if len(ds) >= 30)          # 백테스트와 같은 최소 주문 수
    types = {c: "기업과 제휴처" for c in active}
    events, st = ic.drop_events(sales, active, types, drop=0.1)
    feats = {e.code: features(e, by_seller, orders, reviews) for e in events}
    pre = [e for e in events if _add(e.t, 9) <= cutoff]
    post = [e for e in events if _add(e.t, 9) > cutoff]
    dp, dq = diffs(pre, feats), diffs(post, feats)
    q = {d["change"]: d for d in dq}
    rows, same, judged = [], 0, 0
    for d in sorted(dp, key=lambda x: -abs(x["diff"])):
        o = q.get(d["change"])
        hold = "—"
        if o and d["diff"] != 0 and o["diff"] != 0:
            judged += 1
            ok = (d["diff"] > 0) == (o["diff"] > 0)
            same += ok
            hold = "같은 방향" if ok else "반대 방향"
        rows.append((d, o, hold))
    lines = [f"- 전체 기간 주문(품목 행) 30건 이상 판매자 {len(active)}곳, 하락 사건 {st['events']}건"
             f"(회복 확인 기간이 자료 끝을 넘어 뺀 사건 {st['no_followup']}건)",
             f"- 기준일 전 사건 {len(pre)}건(회복 {sum(e.recovered for e in pre)}), 기준일 뒤로 걸친 사건 {len(post)}건"
             f"(회복 {sum(e.recovered for e in post)})", "",
             "| 함께 나타난 변화 | 기준일 전: 회복한 곳 | 기준일 전: 회복 못 한 곳 | 차이 | 기준일 뒤: 차이 | 기간 밖 유지 |",
             "|---|---|---|---|---|---|"]
    for d, o, hold in rows:
        lines.append(f"| {d['change']} | {d['recovered'][1]}곳 중 {d['recovered'][0]}곳 | "
                     f"{d['not_recovered'][1]}곳 중 {d['not_recovered'][0]}곳 | {d['diff'] * 100:+.0f}%p | "
                     f"{'—' if not o else f'{o['diff'] * 100:+.0f}%p'} | {hold} |")
    lines += ["", f"- 기간 밖 유지: 방향을 비교할 수 있는 변화 {judged}개 중 {same}개가 같은 방향", f"- {ic.CAVEAT}"]
    text = "\n".join(lines) + "\n"
    print(text)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    if a.db and a.run:
        from axagent.state import Store

        Store(a.db).put(a.run, "recovery_backtest", {"cutoff": a.cutoff, "pre": dp, "post": dq, "events": st,
                                                      "hold": f"{judged}개 중 {same}개 같은 방향"}, step="backtest")
    return 0


if __name__ == "__main__":
    sys.exit(main())
