"""Olist 모양의 작은 가상 시험 데이터 (11/21 나). 공개 데이터 Olist의 표 구성(영어 열 이름, 고객 코드가 없는 리뷰와 주문 품목,
주문마다 새로 생기는 구매자 번호)을 흉내 낸다. 값은 모두 가상이다(실제 Olist 값을 쓰지 않음).

    .venv/bin/python scripts/fake_olist_like.py data/olist_like            # 영어 열 이름 그대로
    .venv/bin/python scripts/fake_olist_like.py data/olist_like --plain    # 열 이름 규칙에 없는 이름(거래처 코드 후보 시험)

- orders.csv: order_id, customer_id(주문마다 새 번호), order_status, order_purchase_timestamp
- order_items.csv: order_id, order_item_id, product_id, seller_id, shipping_limit_date, price, freight_value
  (주문 몇 개는 판매자가 둘)
- order_reviews.csv: review_id, order_id, review_score, review_comment_title, review_comment_message, review_creation_date,
  review_answer_timestamp
- sellers.csv: seller_id, seller_zip_code_prefix, seller_city, seller_state
--plain이면 주문 품목의 seller_id를 vend_no, order_id를 ord_ref, price를 amt로, 리뷰의 order_id를 ord_ref로 바꾼다.
"""

from __future__ import annotations

import csv
import random
import sys
from pathlib import Path

COMMENTS = ["배송이 늦었어요", "포장이 꼼꼼해요", "제품이 설명과 달라요", "다시 살게요", "", "", "판매자 답이 빨라요",
            "상자가 찌그러졌어요"]
CITIES = [("sao paulo", "SP"), ("rio de janeiro", "RJ"), ("curitiba", "PR"), ("belo horizonte", "MG")]


def _write(path: Path, header: list[str], rows: list[list]) -> str:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return str(path)


def write_olist_like(out: Path, *, plain: bool = False, n_orders: int = 300, n_sellers: int = 25, seed: int = 11) -> list[str]:
    rnd = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    sellers = [f"{rnd.getrandbits(128):032x}" for _ in range(n_sellers)]
    orders, items, reviews = [], [], []
    for i in range(n_orders):
        oid = f"{rnd.getrandbits(128):032x}"
        month = 1 + i * 12 // n_orders
        day = 1 + i % 27
        ts = f"2017-{month:02d}-{day:02d} 1{i % 10}:2{i % 6}:00"
        orders.append([oid, f"{rnd.getrandbits(128):032x}", "delivered" if i % 9 else "canceled", ts])
        sel = sellers[i % n_sellers]
        n_items = 1 + (i % 4 == 0)
        for k in range(n_items):
            s = sel if not (i % 37 == 0 and k == 1) else sellers[(i + 3) % n_sellers]   # 주문 몇 개는 판매자가 둘
            items.append([oid, k + 1, f"p{rnd.randrange(60):04d}", s, f"2017-{month:02d}-{min(28, day + 3):02d} 10:00:00",
                          f"{rnd.uniform(10, 300):.2f}", f"{rnd.uniform(5, 30):.2f}"])
        if i % 10 != 9:                                   # 리뷰가 없는 주문도 있음
            reviews.append([f"{rnd.getrandbits(128):032x}", oid, 1 + rnd.randrange(5), "" if i % 3 else "recomendo",
                            COMMENTS[i % len(COMMENTS)], f"2017-{month:02d}-{min(28, day + 7):02d} 00:00:00",
                            f"2017-{month:02d}-{min(28, day + 8):02d} 12:30:00"])
    master = [[s, f"{10000 + rnd.randrange(80000)}", *CITIES[j % len(CITIES)]] for j, s in enumerate(sellers)]
    ih = ["order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"]
    rh = ["review_id", "order_id", "review_score", "review_comment_title", "review_comment_message", "review_creation_date",
          "review_answer_timestamp"]
    if plain:
        ih = ["ord_ref", "order_item_id", "product_id", "vend_no", "shipping_limit_date", "amt", "freight_value"]
        rh = ["review_id", "ord_ref", "review_score", "review_comment_title", "review_comment_message", "review_creation_date",
              "review_answer_timestamp"]
    return [
        _write(out / "orders.csv", ["order_id", "customer_id", "order_status", "order_purchase_timestamp"], orders),
        _write(out / "order_items.csv", ih, items),
        _write(out / "order_reviews.csv", rh, reviews),
        _write(out / "sellers.csv", ["seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"], master),
    ]


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    print(write_olist_like(Path(args[0] if args else "data/olist_like"), plain="--plain" in sys.argv))
