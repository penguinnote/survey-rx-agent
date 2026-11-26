"""큰 가상 데이터 (11/20 크기 시험). 거래처 500곳(제휴처 250, 키오스크와 사진관 250), 개인 고객 응답 5,000건(약 1,700명),
3회차. 이름, 전화번호, 상호는 모두 가상이고 씨앗을 고정해 늘 같은 파일이 나온다.

자유 의견은 응답의 약 40%에 들어가고, 원인 코드북 예시 글을 조금씩 바꿔 대부분 서로 다른 글이 되게 한다(본선 실데이터처럼
같은 글이 적게). 일부 글에는 가상 이름과 전화번호를 넣어 가림의 속도도 본다.
"""

from __future__ import annotations

import random
from pathlib import Path

ROUNDS = {"1": ("2025-09-01", "2025-09-03"), "2": ("2025-12-01", "2025-12-03"), "3": ("2026-03-02", "2026-03-04")}
N_PARTNER, N_KIOSK, N_PERSONAL, PERSONAL_SUBMISSIONS = 250, 250, 1700, 5000
SURNAMES = "김이박최정강조윤장임한오서신권황안송류전홍"
REGIONS = ["서울 강남구", "서울 송파구", "부산 해운대구", "대구 수성구", "인천 연수구", "광주 북구", "대전 유성구", "경기 성남시",
           "경기 수원시", "경기 고양시", "울산 남구", "충북 청주시"]
TEXTS = {
    "개인 고객": ["필름 값이 너무 올라서 부담돼요", "앨범이 없어서 사진 둘 데가 없어요", "요즘은 찍을 일이 별로 없어요",
              "필름 파는 곳을 못 찾겠어요", "인화를 어디서 하는지 몰라 미뤄요", "카메라가 고장 나서 못 써요"],
    "기업과 제휴처": ["하객이 많은 날은 필름이 모자라요", "올해 예식이 많이 줄었어요", "행사용 템플릿이 있으면 좋겠어요",
                "본사 응대가 늦어요", "팔아도 남는 게 없어요"],
    "키오스크와 사진관": ["인화지를 주문하면 열흘 넘게 걸려요", "기계가 자주 멈춰요 수리도 늦고", "근처에 셀프 사진관이 생겼어요",
                   "손님이 원하는 사이즈를 못 뽑아요", "소모품 단가가 올라서 힘들어요"],
}
ENDINGS = ["", " 정말이에요", " 개선해 주세요", " 지난달에도 그랬어요", " 두 번이나 그랬어요", " 요즘 특히 그래요", " 몇 달째예요"]


def write_large_data(out: Path, *, seed: str = "크기시험") -> list[str]:
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    accounts = [(f"W-{i:03d}", "기업과 제휴처") for i in range(1, N_PARTNER + 1)] + \
               [(f"K-{i:03d}", "키오스크와 사진관") for i in range(1, N_KIOSK + 1)]
    people = [f"P-{i:04d}" for i in range(1, N_PERSONAL + 1)]

    cust = ["고객코드,고객유형,지역,상호,대표자"]
    for code, ctype in accounts:
        cust.append(f"{code},{ctype},{rng.choice(REGIONS)},가상상호{code[2:]},{rng.choice(SURNAMES)}가상{code[2:]}")
    for code in people:
        cust.append(f"{code},개인 고객,{rng.choice(REGIONS)},,")
    (out / "고객정보.csv").write_text("\n".join(cust) + "\n", encoding="utf-8")

    rows = ["고객코드,고객유형,회차,채널,문항ID,응답,발송일시,응답일시,소요시간"]

    def submit(code, ctype, rnd, n_text):
        sent, resp = ROUNDS[rnd]
        ch = "방문" if ctype != "개인 고객" else "문자 링크"
        base = rng.randint(2, 4)
        for q in range(1, 6):
            rows.append(f"{code},{ctype},{rnd},{ch},Q{q},{max(1, min(5, base + rng.randint(-1, 1)))},{sent},{resp} 10:00,"
                        f"{rng.randint(40, 200)}")
        if rng.random() < 0.4:
            t = rng.choice(TEXTS[ctype]) + rng.choice(ENDINGS) + f" ({rnd}회차 {n_text})"
            if rng.random() < 0.03:
                t = f"{rng.choice(SURNAMES)}가상 사장입니다. 010-{rng.randint(1000, 9999)}-{rng.randint(1000, 9999)}로 연락 주세요. " + t
            rows.append(f'{code},{ctype},{rnd},{ch},Q9,"{t}",{sent},{resp} 10:00,120')

    n = 0
    for rnd in ROUNDS:
        for code, ctype in accounts:
            if rng.random() < 0.9:
                n += 1
                submit(code, ctype, rnd, n)
    per_round = PERSONAL_SUBMISSIONS // len(ROUNDS)
    for i, rnd in enumerate(ROUNDS):
        k = per_round + (PERSONAL_SUBMISSIONS - per_round * len(ROUNDS) if i == 0 else 0)
        for code in rng.sample(people, k):
            n += 1
            submit(code, "개인 고객", rnd, n)
    (out / "응답.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")

    months = [f"2025-{m:02d}" for m in range(4, 13)] + [f"2026-{m:02d}" for m in range(1, 4)]
    orders = ["고객번호,주문일자,품목,수량,금액"]
    for code, ctype in accounts:
        if ctype == "기업과 제휴처":
            base = rng.randint(20, 60)
            for m in months:
                q = max(0, base + rng.randint(-8, 8))
                orders.append(f"{code},{m}-15,필름,{q},{q * 12000}")
    for code in people:
        for m in rng.sample(months, rng.randint(1, 6)):
            q = rng.randint(1, 4)
            orders.append(f"{code},{m}-{rng.randint(1, 28):02d},필름,{q},{q * 12000}")
    (out / "주문.csv").write_text("\n".join(orders) + "\n", encoding="utf-8")

    dev = ["기기ID,고객코드,설치위치,집계월,출력매수"]
    for code, ctype in accounts:
        if ctype == "키오스크와 사진관":
            base = rng.randint(600, 1500)
            for m in months:
                dev.append(f"D-{code[2:]},{code},가상 위치,{m},{max(0, base + rng.randint(-150, 150))}")
    (out / "기기.csv").write_text("\n".join(dev) + "\n", encoding="utf-8")

    memo = ["고객코드,방문일,메모내용"]
    for code, ctype in rng.sample(accounts, 300):
        memo.append(f"{code},2025-{rng.randint(9, 12):02d}-{rng.randint(1, 28):02d},{rng.choice(TEXTS[ctype])}고 함")
    (out / "영업메모.csv").write_text("\n".join(memo) + "\n", encoding="utf-8")

    consent = ["고객코드,수신동의"] + [f"{p},{'Y' if rng.random() < 0.6 else 'N'}" for p in people]
    (out / "수신동의.csv").write_text("\n".join(consent) + "\n", encoding="utf-8")
    return [str(p) for p in sorted(out.glob("*.csv"))]
