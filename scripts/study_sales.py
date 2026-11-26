"""조사 모드 가상 판매 자료를 만든다 (본선 지시문 C-추가9 4장). 결과는 docs/assets/study/sales_virtual.csv(가상이라 커밋).

'판매 자료가 오면 무엇이 바뀌는지' 보이려고 만든 가상 값이다. 실제 값이 아니다.
주차별(캠페인 전 5주, 캠페인 중 4주), 접점별(캠페인 접점 자사몰·행사장, 비교 접점 판매처·오프라인 점포), 품목별(카메라, 필름, 앨범·꾸미기)
방문 수, 주문 수, 재구매 주문 수, 판매 수량, 판매 금액. 캠페인 접점은 캠페인 중 +18%, 모든 접점은 연말 계절 +8%(가정).
같은 씨앗이면 같은 파일.

    .venv/bin/python scripts/study_sales.py
"""

from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "docs" / "assets" / "study" / "sales_virtual.csv"
CHANNELS = {"자사몰": "캠페인 접점", "행사장": "캠페인 접점", "판매처": "비교 접점", "오프라인 점포": "비교 접점"}
VISITS = {"자사몰": 9000, "행사장": 2500, "판매처": 14000, "오프라인 점포": 6000}
ITEMS = {"카메라": (115000, 0.0035), "필름": (10500, 0.0120), "앨범·꾸미기": (24000, 0.0030)}   # (평균 단가, 방문 대비 주문)
START = date(2026, 11, 3)            # 캠페인 전 첫 주(화)
CAMPAIGN = date(2026, 12, 1)


def rows(seed: int = 20261124) -> list[dict]:
    rng = random.Random(seed)
    out = []
    for w in range(9):
        d = START + timedelta(days=7 * w)
        during = d >= CAMPAIGN
        for ch, kind in CHANNELS.items():
            season = 1.08 if during else 1.0
            lift = 1.18 if during and kind == "캠페인 접점" else 1.0
            visits = int(VISITS[ch] * season * lift * rng.uniform(0.95, 1.05))
            for item, (price, rate) in ITEMS.items():
                orders = max(1, int(visits * rate * rng.uniform(0.9, 1.1)))
                qty = int(orders * (1.0 if item == "카메라" else rng.uniform(1.6, 2.2)))
                amount = int(qty * price * rng.uniform(0.96, 1.04) / 100) * 100
                repeat = int(orders * (0.08 if item == "카메라" else 0.42) * rng.uniform(0.9, 1.1))
                out.append({"주차": w + 1, "주 시작": d.isoformat(), "기간": "캠페인 중" if during else "캠페인 전", "접점": ch, "구분": kind,
                            "품목": item, "방문 수": visits, "주문 수": orders, "재구매 주문 수": repeat, "판매 수량": qty, "판매 금액": amount,
                            "출처": "가상 판매 자료(시연용, 실제 값 아님)"})
    return out


def main() -> None:
    rs = rows()
    with OUT.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rs[0]))
        w.writeheader()
        w.writerows(rs)
    print(f"{len(rs)}줄 → {OUT}")


if __name__ == "__main__":
    main()
