"""규모별 가상 데이터 (11/22 밤 12부). 소(거래처 300, 응답 3천, 주문 3만), 중(3천, 3만, 30만), 대(1만, 10만, 100만).
씨앗을 고정해 늘 같은 파일이 나온다. 이름·상호는 넣지 않는다(크기 시험이라 가림 속도는 scripts/fake_large.py가 본다).
저장소 밖이나 data/ 아래에 쓴다.

    .venv/bin/python scripts/fake_sized.py --size 소 --out ~/dev/ax-scale/소
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

SIZES = {"소": (300, 3_000, 30_000), "중": (3_000, 30_000, 300_000), "대": (10_000, 100_000, 1_000_000)}
ROUNDS = {"1": "2025-09-02", "2": "2025-12-02", "3": "2026-03-03"}
MONTHS = [f"2025-{m:02d}" for m in range(3, 13)] + [f"2026-{m:02d}" for m in range(1, 4)]
TEXTS = {"기업과 제휴처": ["하객이 많은 날은 필름이 모자라요", "올해 예식이 많이 줄었어요", "행사용 템플릿이 있으면 좋겠어요",
                    "본사 응대가 늦어요", "팔아도 남는 게 없어요"],
         "키오스크와 사진관": ["인화지를 주문하면 열흘 넘게 걸려요", "기계가 자주 멈춰요 수리도 늦고", "근처에 셀프 사진관이 생겼어요",
                     "소모품 단가가 올라서 힘들어요"],
         "개인 고객": ["필름 값이 너무 올라서 부담돼요", "앨범이 없어서 사진 둘 데가 없어요", "필름 파는 곳을 못 찾겠어요"]}
ENDINGS = ["", " 정말이에요", " 개선해 주세요", " 지난달에도 그랬어요", " 몇 달째예요", " 요즘 특히 그래요"]


def write(out: Path, size: str, seed: str = "규모") -> list[str]:
    n_acc, n_resp, n_ord = SIZES[size]
    rng = random.Random(f"{seed}-{size}")
    out.mkdir(parents=True, exist_ok=True)
    accs = [(f"{'B' if i % 2 else 'K'}-{i:05d}", "기업과 제휴처" if i % 2 else "키오스크와 사진관") for i in range(n_acc)]
    drop = {c for c, _ in accs if rng.random() < 0.25}                       # 매출이 떨어지는 거래처
    with open(out / "고객정보.csv", "w", encoding="utf-8") as f:
        f.write("고객코드,고객유형,지역\n")
        for c, t in accs:
            f.write(f"{c},{t},{rng.choice(['서울', '부산', '대구', '인천', '광주', '대전', '경기'])}\n")
    with open(out / "주문.csv", "w", encoding="utf-8") as f:
        f.write("고객번호,주문일자,품목,수량,금액\n")
        per = max(1, n_ord // n_acc)
        k = 0
        for c, t in accs:
            for j in range(per):
                m = MONTHS[j % len(MONTHS)]
                q = rng.randint(1, 20)
                if c in drop and m >= "2025-12":
                    q = max(1, q // 2)
                f.write(f"{c},{m}-{rng.randint(1, 28):02d},{'필름' if t == '기업과 제휴처' else '인화지'},{q},{q * 12000}\n")
                k += 1
    n_personal = max(0, n_resp - n_acc * 3 * 3)
    with open(out / "응답.csv", "w", encoding="utf-8") as f:
        f.write("고객코드,고객유형,회차,문항ID,응답,응답일시\n")
        written = 0
        for rnd, day in ROUNDS.items():
            for c, t in accs:
                if written >= n_resp:
                    break
                for q in ("Q1", "Q2"):
                    f.write(f"{c},{t},{rnd},{q},{rng.randint(1, 5)},{day} 10:00\n")
                    written += 1
                if rng.random() < 0.4:
                    txt = rng.choice(TEXTS[t]) + rng.choice(ENDINGS)
                    f.write(f'{c},{t},{rnd},Q9,"{txt}",{day} 10:00\n')
                    written += 1
        i = 0
        while written < n_resp:
            rnd = list(ROUNDS)[i % 3]
            code = f"P-{i % max(1, n_personal // 3 + 1):06d}"
            f.write(f"{code},개인 고객,{rnd},Q1,{rng.randint(1, 5)},{ROUNDS[rnd]} 11:00\n")
            written += 1
            if rng.random() < 0.3 and written < n_resp:
                f.write(f'{code},개인 고객,{rnd},Q9,"{rng.choice(TEXTS["개인 고객"]) + rng.choice(ENDINGS)}",{ROUNDS[rnd]} 11:00\n')
                written += 1
            i += 1
    return [str(out / n) for n in ("응답.csv", "주문.csv", "고객정보.csv")]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", choices=list(SIZES), required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    files = write(Path(a.out).expanduser(), a.size)
    print("\n".join(files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
