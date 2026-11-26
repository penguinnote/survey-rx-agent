"""여러 표로 나뉜 작은 가상 시험 데이터 (11/21 4부). 회사 데이터가 여러 표로 나뉘어 올 때를 흉내 낸다.

    .venv/bin/python scripts/fake_multitable.py data/multitable      # 파일만 만든다

- 설문응답.csv: 주문번호, 응답일시, 만족도, 의견. 고객 코드, 회차, 고객 유형 열이 없다(거래처는 주문 표에 있음)
  뒤쪽 응답 unknown개의 주문번호는 주문 표에 없다(키 일치율 시험)
- 주문내역.csv: 주문번호, 거래처코드, 주문일, 금액. 주문 둘은 한 주문번호에 거래처가 둘(가장 많이 나온 값, 동점이면 첫 값)
- 결제기록.csv: 결제번호, 고객번호, 거래일, 결제금액. 고객번호가 결제마다 새로 생긴다(같은 고객이 다시 나오지 않음)
- 리뷰태그.csv: 태그ID, 점수, 메모. 고객 코드도 이을 열도 없다(버리지 말고 [확인 필요])
- 거래처.csv: 거래처코드, 지역. 고객 유형 열이 없다
값은 모두 가상이다(상호, 이름, 전화번호 없음).
"""

from __future__ import annotations

import csv
import random
import sys
from pathlib import Path

N_ACCOUNTS, N_ORDERS = 20, 60
COMMENTS = ["인화지가 늦게 와요", "필름 값이 올라 부담돼요", "기계가 자주 멈춰요", "행사 때 필름이 모자라요", "만족합니다",
            "배송이 빨라 좋아요", "템플릿이 더 있으면 좋겠어요", "답변이 늦어요"]


def _write(path: Path, header: list[str], rows: list[list]) -> str:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return str(path)


def write_multitable(out: Path, *, unknown: int = 3, seed: int = 7) -> list[str]:
    """unknown: 주문 표에 없는 주문번호를 단 응답 수(기본 3개 → 응답 60개 중 57개가 이어짐, 95%). 뒤쪽 응답부터."""
    rnd = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    accounts = [f"A-{i:03d}" for i in range(1, N_ACCOUNTS + 1)]
    orders = []
    for i in range(1, N_ORDERS + 1):
        orders.append([f"ORD{i:05d}", accounts[(i - 1) % N_ACCOUNTS], f"2026-{1 + (i % 6):02d}-{1 + i % 27:02d}",
                       10_000 * (1 + i % 9)])
    # 한 주문번호에 거래처가 둘: ORD00001은 A-001 둘, A-002 하나(가장 많이 나온 값 A-001),
    # ORD00002는 A-002, A-003 하나씩(동점이라 먼저 나온 A-002)
    orders += [["ORD00001", "A-001", "2026-01-02", 5_000], ["ORD00001", "A-002", "2026-01-02", 5_000],
               ["ORD00002", "A-003", "2026-02-03", 7_000]]
    responses = []
    for i in range(1, N_ORDERS + 1):
        oid = f"ORD{i:05d}" if i <= N_ORDERS - unknown else f"ORD9{i:04d}"   # 뒤의 unknown개는 주문 표에 없음
        month = 1 + (i % 6)
        responses.append([oid, f"2026-{month:02d}-{1 + i % 27:02d} 1{i % 10}:00", 1 + rnd.randrange(5),
                          COMMENTS[i % len(COMMENTS)]])
    pays = [[f"PAY{i:05d}", f"C{100000 + i}", f"2026-{1 + i % 6:02d}-{1 + i % 27:02d}", 3_000 * (1 + i % 5)]
            for i in range(1, 41)]
    tags = [[f"T-{i:03d}", 1 + i % 5, f"분류 메모 {i}"] for i in range(1, 31)]
    master = [[a, ["서울", "부산", "대구", "광주"][i % 4]] for i, a in enumerate(accounts)]
    return [
        _write(out / "설문응답.csv", ["주문번호", "응답일시", "만족도", "의견"], responses),
        _write(out / "주문내역.csv", ["주문번호", "거래처코드", "주문일", "금액"], orders),
        _write(out / "결제기록.csv", ["결제번호", "고객번호", "거래일", "결제금액"], pays),
        _write(out / "리뷰태그.csv", ["태그ID", "점수", "메모"], tags),
        _write(out / "거래처.csv", ["거래처코드", "지역"], master),
    ]


if __name__ == "__main__":
    print(write_multitable(Path(sys.argv[1] if len(sys.argv) > 1 else "data/multitable")))
