"""분야 시연용 가상 자료 (11/23 24부). 저장소 밖에 쓴다(기본 ~/dev/ax-sector-demo).

- 거래처 154곳(행사·제휴, 사진 서비스 매장, 판매 채널의 9개 업종)과 개인 고객 146명(5개 사용 상황) = 300, 14개 업종.
- 2025-01~2026-10(22개월) 주문·기기 기록. 업종마다 다른 흐름: 예식은 봄·가을 성수기와 장기 하락, 기업 행사는 연말 성수기,
  셀프 사진관은 성장, 대리점·카메라 매장은 최근 6개월 업종 전체 하락 등.
- 심은 정답: 업종 전체 하락(대리점·카메라 매장), 업종은 오르는데 그 거래처만 하락(셀프 사진관 한 곳), 거래처 중간 진입·이탈,
  업종 성장으로 리밸런싱 비중 변화, 각 거래처의 세부 업종과 개인 고객의 사용 상황.
- 업종 열이 있는 판(with_industry)과 없는 판(without_industry) 두 벌. 정답은 answers.json.
사용: python scripts/make_sector_demo.py [출력 폴더]
"""

from __future__ import annotations

import csv
import json
import math
import random
import sys
from pathlib import Path

SEED = "분야시연-24부"
MONTHS = [f"{y}-{m:02d}" for y in (2025, 2026) for m in range(1, 13) if f"{y}-{m:02d}" <= "2026-10"]
N = len(MONTHS)
ROUNDS = {"1": ("2026-03-02", "2026-03-04 10:00"), "2": ("2026-06-01", "2026-06-03 10:00"), "3": ("2026-09-01", "2026-09-03 10:00")}

# 업종: (섹터, 고객 유형 원문, 거래처 수, 기기 업종, 기본 월 값, 흐름 함수 이름, 상호 낱말, 메모 낱말, 주문 품목)
INDUSTRIES = {
    "웨딩·예식": ("행사·제휴", "제휴처", 30, False, 480000, "wedding", "웨딩홀", ["예식 일정", "하객용 필름", "웨딩 시즌"], "필름"),
    "기업 행사·컨벤션": ("행사·제휴", "제휴처", 22, False, 420000, "corporate", "컨벤션", ["기업 행사", "세미나 현장 출력", "연말 송년회"], "필름"),
    "축제·공공 행사": ("행사·제휴", "제휴처", 12, False, 360000, "festival", "축제추진단", ["지자체 축제", "박람회 부스", "관광 행사"], "필름"),
    "가족 행사": ("행사·제휴", "제휴처", 14, False, 300000, "family", "연회장", ["돌잔치", "칠순 잔치", "가족 모임 연회"], "필름"),
    "사진관·스튜디오": ("사진 서비스 매장", "사진관", 20, False, 260000, "studio", "스튜디오", ["증명사진 손님", "프로필 촬영", "사진관 인화"], "인화지"),
    "셀프 사진관": ("사진 서비스 매장", "키오스크", 22, True, 1000, "selfbooth", "포토부스", ["셀프 사진관", "무인 포토부스", "네컷 사진"], "포토부스 용지"),
    "인화 키오스크 설치처": ("사진 서비스 매장", "키오스크", 16, True, 900, "kiosk", "마트점", ["마트 인화기", "편의점 키오스크", "대형마트 설치"], "인화지"),
    "대리점·카메라 매장": ("판매 채널", "제휴처", 14, False, 520000, "dealer", "카메라", ["카메라 매장", "대리점 진열", "전자상가"], "필름"),
    "온라인 판매처": ("판매 채널", "제휴처", 4, False, 610000, "online", "몰", ["온라인 쇼핑몰", "오픈마켓 판매", "스마트스토어"], "필름"),
}
OCCASIONS = {   # 사용 상황: (사람 수, 계절 흐름, 자유응답 앞부분 낱말)
    "여행·나들이": (30, "travel", ["여행 가서 찍은 사진 뽑으려는데", "캠핑 사진 인화하려고 보니", "휴가 때 바다에서 찍었는데"]),
    "모임·파티": (30, "party", ["친구들 모임에서 찍어 나눠 주려는데", "송년회 파티 사진 뽑으려니", "동창 모임 때 찍었는데"]),
    "육아·가족 기록": (30, "baby", ["아이 크는 거 남기려고 찍는데", "아기 사진 앨범 만들려는데", "가족사진 모으려는데"]),
    "기념일": (28, "anniversary", ["기념일 선물로 뽑으려는데", "졸업식 사진 인화하려니", "어버이날 선물하려고 했는데"]),
    "꾸미기·수집": (28, "deco", ["다이어리 꾸미기에 붙이려는데", "사진 모으는 게 취미인데", "폴꾸 하려고 뽑으려니"]),
}
CAUSE_TEXT = {"제휴처": {"C07": "하객이 많아서 필름이 중간에 떨어졌어요", "C08": "올해는 예식이 확 줄었어요",
                         "C09": "하객용으로 쓸 만한 틀이 없어요", "C14": "문의하면 답이 늦어요", "C15": "팔아도 남는 게 없어요"},
              "키오스크": {"C10": "인화지 주문하면 열흘 넘게 걸려요", "C11": "기계가 자주 멈춰요", "C12": "근처에 셀프 사진관이 생겼어요",
                       "C13": "다이어리용 작은 사이즈를 찾아요", "C14": "홍보물을 받아 본 적이 없어요"},
              "사진관": {"C10": "재고가 자주 떨어져요", "C12": "젊은 손님이 줄었어요", "C15": "소모품 단가가 올라서 힘들어요"}}
PERSONAL_CAUSE = ["필름이 너무 비싸요", "어디서 뽑는지 몰라요", "둘 데가 없어서 서랍에 쌓여요", "필름 파는 데를 모르겠어요"]
REGIONS = ["서울 가상구", "부산 가상구", "대전 가상구", "광주 가상구", "인천 가상구"]


def flow(kind: str, k: int, month: int) -> float:
    """k: 0부터 달 순번, month: 1~12. 곱하는 흐름."""
    if kind == "wedding":
        return (1 + 0.4 * (month in (4, 5, 9, 10))) * (1 - 0.012) ** k
    if kind == "corporate":
        return 1 + 0.8 * (month == 12) + 0.3 * (month == 11)
    if kind == "festival":
        return 1 + 0.5 * (month in (5, 10)) + 0.2 * (month in (7, 8))
    if kind == "family":
        return 1 + 0.3 * (month == 5) + 0.2 * (month in (1, 2))
    if kind == "studio":
        return (1 - 0.003) ** k
    if kind == "selfbooth":
        return 1.025 ** k
    if kind == "kiosk":
        return 1 + 0.1 * (month in (7, 8))
    if kind == "dealer":
        return 1.0 if k < N - 6 else 1 - 0.3 * (k - (N - 7)) / 6
    if kind == "online":
        return 1.03 ** k
    if kind == "travel":
        return 1 + 0.9 * (month in (7, 8)) + 0.3 * (month in (5, 10))
    if kind == "party":
        return 1 + 0.9 * (month == 12) + 0.3 * (month == 1)
    if kind == "baby":
        return 1.0
    if kind == "anniversary":
        return 1 + 0.6 * (month in (2, 5))
    if kind == "deco":
        return 1.015 ** k
    return 1.0


def build(out: Path) -> dict:
    rng = random.Random(SEED)
    accounts, people = [], []
    n_b = n_k = 0
    for ind, (sec, raw_type, n, device, base, kind, name_word, memo_words, item) in INDUSTRIES.items():
        for j in range(n):
            if raw_type == "제휴처":
                n_b += 1
                code = f"B-{n_b:03d}"
            else:
                n_k += 1
                code = f"K-{n_k:03d}"
            accounts.append({"code": code, "industry": ind, "sector": sec, "type": raw_type, "device": device, "kind": kind,
                             "base": base * rng.uniform(0.6, 1.5), "name": f"가상{name_word}{j + 1:02d}",
                             "memo": rng.choice(memo_words), "item": item, "region": rng.choice(REGIONS),
                             "start": 0, "stop": len(MONTHS), "shock": None})
    # 심은 정답
    plant = {}
    selfb = [a for a in accounts if a["industry"] == "셀프 사진관"]
    selfb[3]["shock"] = (len(MONTHS) - 4, 0.5)
    plant["업종은 오르는데 그 거래처만 하락"] = selfb[3]["code"]
    plant["업종 전체 하락"] = "대리점·카메라 매장"
    for a in (accounts[5], accounts[40], accounts[70]):
        a["start"] = 6                                                    # 2025-07 진입
    for a in (accounts[12], accounts[90]):
        a["stop"] = N - 6                                                 # 2026-04까지
    plant["중간 진입"] = [accounts[i]["code"] for i in (5, 40, 70)]
    plant["중간 이탈"] = [accounts[i]["code"] for i in (12, 90)]
    plant["리밸런싱 비중 변화"] = "셀프 사진관(성장)과 대리점·카메라 매장(하락)으로 사진 서비스 매장·판매 채널 섹터 안 비중이 분기마다 바뀜"
    # 일부 거래처는 메모에 업종 낱말이 없게(분류가 쉽지만은 않게)
    for a in rng.sample(accounts, k=len(accounts) // 7):
        a["memo"] = rng.choice(["방문 상담 진행", "다음 달 재방문 예정", "담당자 바뀜"])
        a["vague"] = True
    pn = 0
    for occ, (n, kind, phrases) in OCCASIONS.items():
        for j in range(n):
            pn += 1
            stage = rng.choice(["처음", "꾸준", "꾸준", "끊김"])
            people.append({"code": f"P-{pn:03d}", "occasion": occ, "kind": kind, "phrase": rng.choice(phrases),
                           "vague": rng.random() < 0.12, "stage": stage, "region": rng.choice(REGIONS)})
    write_files(out / "without_industry", accounts, people, rng=random.Random(SEED + "w"), industry_col=False)
    write_files(out / "with_industry", accounts, people, rng=random.Random(SEED + "w"), industry_col=True)
    answers = {"industry_of": {a["code"]: a["industry"] for a in accounts},
               "occasion_of": {p["code"]: p["occasion"] for p in people if not p["vague"]},
               "vague_memo": [a["code"] for a in accounts if a.get("vague")], "planted": plant,
               "counts": {"accounts": len(accounts), "people": len(people), "industries": len(INDUSTRIES) + len(OCCASIONS)}}
    (out / "answers.json").write_text(json.dumps(answers, ensure_ascii=False, indent=1), encoding="utf-8")
    return answers


def write_files(d: Path, accounts: list[dict], people: list[dict], *, rng: random.Random, industry_col: bool) -> None:
    d.mkdir(parents=True, exist_ok=True)
    w = lambda name, rows: _write(d / name, rows)  # noqa: E731
    head = ["고객코드", "고객유형", "지역", "상호", "대표자"] + (["업종"] if industry_col else [])
    cust = [head]
    for a in accounts:
        cust.append([a["code"], a["type"], a["region"], a["name"], "가상대표"] + ([a["industry"]] if industry_col else []))
    for p in people:
        cust.append([p["code"], "개인", p["region"], "", ""] + ([p["occasion"]] if industry_col else []))
    w("고객정보.csv", cust)
    orders, dev, links = [["고객번호", "주문일자", "품목", "수량", "금액"]], [["기기ID", "고객코드", "설치위치", "집계월", "출력매수"]], []
    for a in accounts:
        for k, m in enumerate(MONTHS):
            if k < a["start"] or k >= a["stop"]:
                continue
            v = a["base"] * flow(a["kind"], k, int(m[5:7])) * rng.uniform(0.92, 1.08)
            if a["shock"] and k >= a["shock"][0]:
                v *= a["shock"][1]
            if a["device"]:
                dev.append([f"D-{a['code']}", a["code"], a["region"], f"{m}-01", f"{v:.0f}"])
            else:
                qty = max(1, round(v / 12000))
                orders.append([a["code"], f"{m}-15", a["item"], str(qty), str(qty * 12000)])
    for p in people:
        for k, m in enumerate(MONTHS):
            pr = 0.35 * flow(p["kind"], k, int(m[5:7]))
            if p["stage"] == "처음" and k < len(MONTHS) - 3:
                continue
            if p["stage"] == "끊김" and k >= len(MONTHS) - 4:
                continue
            if p["stage"] == "꾸준":
                pr = max(pr, 0.75)
            if rng.random() < min(0.95, pr):
                qty = rng.choice([1, 2, 3])
                orders.append([p["code"], f"{m}-{rng.randint(1, 28):02d}", "필름", str(qty), str(qty * 12000)])
    w("주문.csv", orders)
    w("기기.csv", dev)
    resp = [["고객코드", "고객유형", "회차", "채널", "문항ID", "응답", "발송일시", "응답일시", "소요시간"]]
    for rnd, (sent, got) in ROUNDS.items():
        for a in accounts:
            if a["stop"] < N and rnd == "3":
                continue
            scale = [rng.randint(2, 5) for _ in range(5)]
            for q, v in enumerate(scale, start=1):
                resp.append([a["code"], a["type"], rnd, "방문", f"Q{q}", str(v), sent, got, "90"])
            texts = CAUSE_TEXT.get(a["type"]) or {}
            if texts and rng.random() < 0.7:
                c = rng.choice(sorted(texts))
                resp.append([a["code"], a["type"], rnd, "방문", "Q9", texts[c], sent, got, "90"])
        for p in people:
            if rng.random() < 0.25:
                continue
            for q in range(1, 6):
                resp.append([p["code"], "개인", rnd, "문자 링크", f"Q{q}", str(rng.randint(2, 5)), sent, got, "60"])
            tail = rng.choice(PERSONAL_CAUSE)
            text = tail if p["vague"] else f"{p['phrase']} {tail}"
            resp.append([p["code"], "개인", rnd, "문자 링크", "Q9", text, sent, got, "60"])
    w("응답.csv", resp)
    memo = [["고객코드", "방문일", "메모내용"]]
    for a in accounts:
        memo.append([a["code"], "2026-08-10", f"{a['memo']} 관련 상담. 다음 분기 주문 계획 확인"])
    w("영업메모.csv", memo)
    w("수신동의.csv", [["고객코드", "수신동의"]] + [[p["code"], "Y" if rng.random() < 0.85 else "N"] for p in people])


def _write(path: Path, rows: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows(rows)


if __name__ == "__main__":
    out = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else Path.home() / "dev" / "ax-sector-demo"
    a = build(out)
    print(out, a["counts"], a["planted"]["업종은 오르는데 그 거래처만 하락"])
