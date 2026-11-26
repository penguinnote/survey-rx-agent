"""조사 모드 가상 응답과 시연 조사 (설계 A-7). 같은 씨앗이면 같은 조사, 같은 응답, 같은 DB.

생성 규칙은 docs/가상응답_생성규칙.md. 화면과 보고서에는 '가상' 표시.
"""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta
from typing import Any

from axagent.study import assets as A
from axagent.study import survey as S

STUDY_ID = "demo-instax"
N_TOTAL = 600
CHANNEL_N = {"외부 모집": 300, "자사몰": 150, "행사장 태블릿": 150}   # 외부 모집 300은 시험용 선택지. 시연 기본은 2,000(EXTERNAL_N)
EXTERNAL_N = 2000
Q6_OPTS = ["인스탁스를 모름", "알지만 사 본 적 없음", "사 본 적 있지만 지금은 없음", "지금 가지고 있음"]
# 노출 접점(자사몰, 행사장)은 근거 없는 시연값. 대표 숫자는 비노출만 쓰므로 KPI 영향 없음(근거표 시연·시험용)
EXPOSED_FIRST = {"인스탁스": 45, "코닥": 18, "후지": 8, "캐논": 5, "폴라로이드": 8, "기타 브랜드": 4, "대체재": 4, "없음": 6, "모름": 2}
EXPOSED_FUNNEL = [15, 45, 12, 28]
TEST_AGES = {"14~19세": 2, "60세 이상": 1}         # 걸러 내기 시험용 소량(시험용 표시). 근거 값은 20~59세
SUBSTITUTE = 3.0                                   # 대체재(휴대폰, 인생네컷류): '없음' 몫에서 떼어 씀(새 단서 시험용)
PLAN = {"계획 없음": 70, "내가 쓸 것": 12, "친구나 연인 선물": 9, "가족이나 자녀 선물": 6, "동료나 단체 선물": 3}   # 가정(선물 18, 본인 12)
TEXTS = {   # 1번 글(실제 응답처럼 오타, 영문, 띄어쓰기, 별칭)
    "인스탁스": ["인스탁스", "인스탁스 미니", "instax", "인스탁", "체키", "인스탁스 미니12", "인스닥스", "INSTAX mini"],
    "후지": ["후지", "후지필름", "fujifilm", "후지 필름", "fuji"],
    "폴라로이드": ["폴라로이드", "polaroid", "폴로라이드", "폴라로이드 카메라", "포라로이드"],
    "코닥": ["코닥", "kodak", "코닥", "Kodak", "코닥카메라"],
    "캐논": ["캐논", "canon", "캐논", "카논"],
    "소니": ["소니", "sony"], "삼성": ["삼성", "samsung"], "니콘": ["니콘", "nikon"], "LG": ["LG", "엘지", "LG 포토"],
    "라이카": ["라이카", "leica"],
    "대체재": ["휴대폰", "그냥 핸드폰", "인생네컷", "인생네컷 같은 거", "포토이즘", "아이폰"],
    "기타 브랜드": ["코니카", "코니카", "펜탁스", "리코", "샤오미", "파나소닉", "코니카 같은 거"],
    "없음": ["없음", "없어요", "딱히 없음", ""],
    "모름": ["모르겠어요", "잘 모름", "생각 안 나요", "글쎄요"],
}
DAY_SHARE = [12, 13, 14, 15, 15, 16, 15]              # 날짜별 응답 비율(%, 합 100)
V2_DAY = 4                                            # 4일차부터 v2(3일차 경고에서 채택한 후속 문항)
CAUSE_OPTS = ["사진을 둘 곳이 없어서", "찍을 일이 없어서", "필름 값이 부담돼서", "파는 곳을 찾기 어려워서", "인화하는 방법이 번거로워서",
              "카메라를 쓸 수 없게 돼서"]          # 원인 코드표 개인 고객 C01~C06 선택지 문구(C-추가9)
FOLLOW_QID = "F1"
FOLLOW_Q = {"qid": FOLLOW_QID, "text": "연말에 찍은 사진을 선물이나 편지에 넣을 생각이 있나요?", "qtype": "객관식",
            "options": ["넣을 생각 있음", "넣을 생각 없음", "모르겠음"], "source": A.AI, "added": True, "audience": "인스탁스를 모르고 연말 계획 없음",
            "condition": [{"qid": "Q6", "options": ["인스탁스를 모름"], "mode": "포함"},
                          {"qid": "Q10", "options": ["계획 없음"], "mode": "포함"}],
            "why": "3일차 경고(주관식과 객관식 불일치)에서 채택한 후속 문항", "evidence": ["W-MISMATCH"],
            "uses": {"metric": "선물 이야기 확인", "roles": ["브랜딩", "MD"]}, "added_version": 2}


def basis() -> dict:
    """가상 응답 근거 값(docs/assets/study/virtual_basis.json, 시연용으로 지어낸 가정 값)."""
    import json

    return json.loads((A.ROOT / "docs" / "assets" / "study" / "virtual_basis.json").read_text(encoding="utf-8"))


def _quota(n: int, dist: dict | list, keys: list | None = None) -> list:
    """정확한 몫(최대 나머지 방식)으로 n개를 나눈 목록."""
    items = list(dist.items()) if isinstance(dist, dict) else list(zip(keys, dist))
    tot = sum(w for _, w in items)
    raw = [(k, n * w / tot) for k, w in items]
    base = {k: int(v) for k, v in raw}
    rest = n - sum(base.values())
    for k, v in sorted(raw, key=lambda x: -(x[1] - int(x[1])))[:rest]:
        base[k] += 1
    out = []
    for k, _ in items:
        out += [k] * base[k]
    return out


def _pick_multi(rng: random.Random, probs: dict[str, float], none: str | None = None, max_n: int | None = None) -> list[str]:
    got = [k for k, p in probs.items() if rng.random() < p]
    if max_n and len(got) > max_n:
        got = rng.sample(got, max_n)
        got = [k for k in probs if k in got]
    return got or ([none] if none else [])


def owner_state(q6: str, q6f: str | None = None) -> str:
    from axagent.study.aggregate import owner_state as _os

    return _os({"Q6": q6, "Q6F": q6f})


def _sentence(rng: random.Random, bank: list[dict], moment: str | None, share: str | None, with_: str | None) -> dict:
    pool = [r for r in bank if r["종류"] != "새 묶음 후보"]
    for keys in ((moment, share, with_), (moment, share, None), (None, share, None), (moment, None, None), (None, None, None)):
        m, s, w = keys
        c = [r for r in pool if (not m or r["순간"] == m) and (not s or r["나눔"] == s) and (not w or r["함께"] == w)]
        if c:
            return rng.choice(c)
    return rng.choice(pool)


def first_dist(b: dict, age: str | None) -> dict[str, float]:
    """1번(최초 상기) 분포: 근거 값의 나이대 열(없으면 전체). 대체재는 '없음' 몫에서 떼어 씀(시험용)."""
    cols = b["first_recall"]["values"]
    d = dict(cols.get(age) or cols["전체"])
    take = min(SUBSTITUTE, d.get("없음", 0))
    d["없음"] = d.get("없음", 0) - take
    d["대체재"] = take
    return d


def _assign(rng: random.Random, slots: list[dict], b: dict, exposed: bool, ins_override: float | None = None) -> None:
    """한 묶음(비노출 또는 노출)의 정확한 몫: 나이, 성별, 즉석카메라 제품군, 깔때기, 1번 최초 상기."""
    n = len(slots)
    if exposed:
        ages = _quota(n, {"14~19세": 8, "20대": 38, "30대": 30, "40대": 16, "50대": 7, "60세 이상": 1})
    else:
        av = b["ages"]["values"]
        scale = (100 - sum(TEST_AGES.values())) / sum(av.values())
        ages = _quota(n, {**{k: v * scale for k, v in av.items()}, **TEST_AGES})
    rng.shuffle(ages)
    gender = _quota(n, b["gender"]["values"])
    rng.shuffle(gender)
    for s, a, g in zip(slots, ages, gender):
        s["Q3"], s["QG"] = a, g
    ic = b["instant_camera"]["values"]
    aware_n = round(n * ic["aware"] / 100) if not exposed else n - round(n * 0.02)
    order_ = list(range(n))
    rng.shuffle(order_)
    for j, i in enumerate(order_):
        slots[i]["aware"] = j < aware_n
    aw = [s for s in slots if s["aware"]]
    # 깔때기(인지, 구매 경험, 현재 보유)는 즉석카메라를 아는 사람 기준(가정)
    f = b["funnel"]["values"]
    fun = EXPOSED_FUNNEL if exposed else [100 - f["인지"], f["인지"] - f["구매경험"], f["구매경험"] - f["현 보유"], f["현 보유"]]
    q6 = _quota(len(aw), fun, Q6_OPTS)
    rng.shuffle(q6)
    for s, v in zip(aw, q6):
        s["Q6"] = v
    for s in slots:
        if not s["aware"]:
            s["Q6"] = "인스탁스를 모름"
    owners = [s for s in slots if s["Q6"] == "지금 가지고 있음"]
    fr = _quota(len(owners), b["frequency"]["values"])
    rng.shuffle(fr)
    for s, v in zip(owners, fr):
        s["Q6F"] = v
    # 1번: 나이대별 몫(근거 값). 인스탁스는 이름을 아는 사람부터(모르는 사람에게는 모순 3건만)
    by_age: dict[str, list[dict]] = {}
    for s in aw:
        by_age.setdefault(s["Q3"] if s["Q3"] in ("20대", "30대", "40대", "50대") else "전체", []).append(s)
    for age, grp in by_age.items():
        d = dict(EXPOSED_FIRST) if exposed else first_dist(b, age)
        if ins_override is not None:
            rest = sum(v for k, v in d.items() if k != "인스탁스")
            d = {k: (ins_override * 100 if k == "인스탁스" else v * (100 - ins_override * 100) / rest) for k, v in d.items()}
        cats = _quota(len(grp), d)
        n_ins = cats.count("인스탁스")
        known = [s for s in grp if s["Q6"] != "인스탁스를 모름"]
        w = {"알지만 사 본 적 없음": 1, "사 본 적 있지만 지금은 없음": 2, "지금 가지고 있음": 4}
        known.sort(key=lambda s: -w[s["Q6"]] * rng.random())
        for s in known[:n_ins]:
            s["q1cat"] = "인스탁스"
        others = [c for c in cats if c != "인스탁스"] + ["모름"] * max(0, n_ins - len(known))
        rng.shuffle(others)
        for s, c in zip([s for s in grp if "q1cat" not in s], others):
            s["q1cat"] = c
    first = [s for s in aw if s["Q6"] == "인스탁스를 모름" and s.get("q1cat") not in ("인스탁스",)]
    rng.shuffle(first)
    for s in first[:3]:                                # 한 응답자 안 모순(1번 인스탁스, 깔때기 모름) 묶음마다 3건(시험용)
        s["q1cat"] = "인스탁스"
    pl = _quota(n, PLAN)                                               # 연말 계획 몫(가정 30%)
    rng.shuffle(pl)
    for s, v in zip(slots, pl):
        s["plan"] = v
    q5 = _quota(n, b["polaroid_exact"]["values"], [0, 1, 2])          # 폴라로이드 정인지 몫(가정)
    rng.shuffle(q5)
    for s, v in zip(slots, q5):
        s["q5"] = v
    # 즉석카메라 제품군: 인스탁스 보유·구매 경험자는 산 적 있음, 보유자는 지금 가지고 있음 포함
    for s in slots:
        if not s["aware"]:
            s["QC"] = ["모두 해당 없음"]
            continue
        own = s["Q6"] == "지금 가지고 있음" or rng.random() < max(0.0, (ic["own"] - f["현 보유"] * ic["aware"] / 100) / ic["aware"])
        bought = own or s["Q6"] == "사 본 적 있지만 지금은 없음" or rng.random() < max(0.0, (ic["bought"] - ic["own"] - (f["구매경험"] - f["현 보유"]) * ic["aware"] / 100) / ic["aware"])
        consider = rng.random() < ic["consider"] / ic["aware"]
        s["QC"] = [o for o, on in (("알고 있음", True), ("구매를 고려해 봄", consider), ("산 적 있음", bought), ("지금 가지고 있음", own)) if on]


def make_responses(seed: int = S.DEFAULT_SEED, config: dict | None = None) -> list[dict]:
    """가상 응답 600건(꼬리표와 정답 꼬리표 포함). 비노출 비율은 virtual_basis.json(가정 값), 일부러 넣는 경우는 생성 규칙 문서 그대로."""
    cfg = config or S.default_config()
    rng = random.Random(seed)
    bank = A.sentences()
    b = basis()
    days = S.dates(cfg)[:7]
    ch_info = {c["name"]: c for c in cfg["channels"]}
    slots = []
    for ch, n in {**CHANNEL_N, "외부 모집": int(cfg.get("external_n") or CHANNEL_N["외부 모집"])}.items():   # 설정 없으면 300(시험용)
        slots += [{"channel": ch, "exposed": ch_info[ch]["exposed"]} for _ in range(n)]
    rng.shuffle(slots)
    day_list = _quota(len(slots), DAY_SHARE, list(range(1, 8)))
    for s, d in zip(slots, day_list):
        s["day"] = d
    for exp in (False, True):
        _assign(rng, [s for s in slots if s["exposed"] == exp], b, exp)
    slots.sort(key=lambda s: (s["day"], s["channel"]))
    out = []
    for i, s in enumerate(slots, 1):
        out.append(_answer(rng, s, i, bank, cfg, days, b))
    _inject(rng, out, cfg)
    _times(rng, out, cfg, days)
    return out


def _answer(rng: random.Random, s: dict, i: int, bank: list[dict], cfg: dict, days: list[str], b: dict | None = None) -> dict:
    b = b or basis()
    exp = s["exposed"]
    a: dict[str, Any] = {"Q3": s["Q3"], "QG": s["QG"], "QC": s["QC"]}
    if s["aware"]:
        a["Q1"] = rng.choice(TEXTS[s.get("q1cat", "모름")])
        first = s.get("q1cat")
        tot, fr = b["total_recall"]["values"], b["first_recall"]["values"]["전체"]
        more = []
        for br in ("코닥", "후지", "캐논", "인스탁스", "폴라로이드", "라이카"):
            if br == first:
                continue
            p = max(0.0, (tot.get(br, 0) - fr.get(br, 0)) / max(1.0, 100 - fr.get(br, 0)))
            if br == "인스탁스":           # 인스탁스를 아는 사람(깔때기 인지)만 그 밖에 떠오르는 브랜드로 적음
                kn = b["funnel"]["values"]["인지"]
                p = 0.0 if s["Q6"] == "인스탁스를 모름" else max(0.0, (tot.get(br, 0) - fr.get(br, 0)) / max(1.0, kn - fr.get(br, 0)))
            if rng.random() < p:
                more.append(rng.choice(TEXTS[br]))
        a["Q1B"] = ", ".join(more)
    known = s["Q6"] != "인스탁스를 모름"
    if exp:
        probs = {"코닥": 0.7, "폴라로이드": 0.75, "인스탁스": 0.98 if known else 0.4, "라이카": 0.2, "로모그래피": 0.06}
    else:
        c1 = b["aided"]["values"]
        probs = {k: v / 100 for k, v in c1.items() if k not in ("인스탁스", "아는 것 없음")}
        probs["인스탁스"] = 1.0 if known else 0.01
        probs = {k: probs[k] for k in ("코닥", "폴라로이드", "인스탁스", "라이카", "로모그래피")}
    a["Q4"] = _pick_multi(rng, probs) or ["아는 것 없음"]
    if "폴라로이드" in a["Q4"]:
        opts = next(q for q in S.build_draft(cfg) if q["qid"] == "Q5")["options"]
        a["Q5"] = opts[s["q5"]] if "q5" in s else rng.choices(opts, b["polaroid_exact"]["values"])[0]
    a["Q6"] = s["Q6"]
    if s.get("Q6F"):
        a["Q6F"] = s["Q6F"]
    a3 = b["interest"]["values"]
    a["QI"] = rng.choices(list(a3), [v + (6 if exp and k in ("조금 있음", "아주 많음") else 0) for k, v in a3.items()])[0]
    if a["QI"] in ("조금 있음", "아주 많음"):
        a["Q12"] = _pick_multi(rng, {k: v / 100 for k, v in b["interest_reason"]["values"].items()}) or [next(iter(b["interest_reason"]["values"]))]
    a["Q8"] = _pick_multi(rng, {"반려동물을 키움": b["pets"]["value"] / 100, "자녀가 있음": b["kids"]["value"] / 100 * (0.3 if s["Q3"] == "20대" else 1.52),
                                "여행": 0.35, "다이어리 꾸미기와 포토카드": 0.25, "팬덤과 공연": 0.05}, none="해당 없음")
    plan = s.get("plan") or rng.choices(list(PLAN), list(PLAN.values()))[0]
    q10 = [plan]
    if plan != "계획 없음" and rng.random() < 0.15:
        extra = rng.choice([k for k in PLAN if k not in ("계획 없음", plan)])
        q10 = [k for k in PLAN if k in (plan, extra)]
    a["Q10"] = q10
    state = owner_state(a["Q6"], a.get("Q6F"))
    gift = any("선물" in x for x in q10)
    tp = {k: v / 100 for k, v in b["touchpoints"]["values"].items() if k not in ("찾아보지 않음",)}
    a["Q9"] = _pick_multi(rng, tp) or ["찾아보지 않음"]
    # 11번: 순간·나누는 방식은 근거 값(가정) 비중, 관심사와 계획으로 기울임
    mw = b["moments"]["values"]
    moments = {"M-TRIP": mw.get("여행", 0), "M-XMAS": mw.get("연말 행사", 0),
               "M-PARTY": mw.get("모임", 0) * 0.6, "M-FAMILY": mw.get("모임", 0) * 0.4,
               "M-FAN": 4.0}
    if "자녀가 있음" in a["Q8"]:
        moments["M-FAMILY"] *= 2.5
    if "여행" in a["Q8"]:
        moments["M-TRIP"] *= 1.5
    if "팬덤과 공연" in a["Q8"]:
        moments["M-FAN"] *= 10
    moment = rng.choices(list(moments), list(moments.values()))[0]
    su = b["photo_use"]["values"]
    shares = {"S-HAND": b["interest_reason"]["values"].get("그 자리에서 나눠 줄 수 있어서", 40),
              "S-DIARY": su.get("앨범·다이어리", 0), "S-WALL": su.get("벽 꾸미기", 0), "S-GIFT": su.get("선물·편지", 0), "S-SNS": 15.0}
    if gift:
        shares["S-GIFT"] *= 4
    share = rng.choices(list(shares), list(shares.values()))[0]
    if state == "미경험" and plan == "계획 없음" and rng.random() < 0.5:     # 주관식과 객관식 불일치(시험용)
        share = "S-GIFT"
    with_ = {"친구나 연인 선물": rng.choice(["W-FRIEND", "W-LOVER"]), "가족이나 자녀 선물": "W-FAMILY",
             "동료나 단체 선물": "W-WORK"}.get(plan)
    if moment == "M-FAN" and rng.random() < 0.6:
        with_ = "W-FAN"
    row = _sentence(rng, bank, moment, share, with_)
    a["Q11"] = row["글"]
    truth = {"sid": row["문장 ID"], "순간": row["순간"], "함께": row["함께"], "나눔": row["나눔"]}
    if known:
        # 메시지 동의와 선물 고려: 4~5점 비율은 가정
        base = 0.30 + (0.12 if exp else 0) + (0.12 if state.startswith("보유") else 0)
        a["Q13"] = str(rng.choices([1, 2, 3, 4, 5], [6, 12, 100 - 18 - base * 100, base * 60, base * 40])[0])
        gb = 0.25 + (0.15 if gift else 0) + (0.08 if exp else 0)
        # A-2 고객층 차이(시연용 가정): 미경험·미보유 × 선물 계획은 선물 고려가 전체보다 높게, 보유·거의 안 씀 × 계획 없음은 낮게
        if state in ("미경험", "미보유") and gift:
            gb = 0.62
        elif state == "보유·거의 안 씀" and plan == "계획 없음":
            gb = 0.04
        a["Q14"] = str(rng.choices([1, 2, 3, 4, 5], [8, 14, 100 - 22 - gb * 100, gb * 60, gb * 40])[0])
    # 갈라지는 문항(역할 셋이 모두 켜진 시연 설정)
    qs = S.build_draft(cfg)
    key = f"V{i:04d}"
    bid = S.branch_of(qs, a, key, cfg.get("seed", S.DEFAULT_SEED))
    if bid == "B_NOOWN":
        a["N1"] = _pick_multi(rng, {k: v / 100 for k, v in b["barrier"]["values"].items()}, none="해당 없음")
        sc = b["join_condition"]["values"]
        a["N2"] = _pick_multi(rng, {"무료 체험": sc.get("무료 체험", 0) / 100 * 0.5, "체험단": sc.get("같은 취향 모임", 0) / 100 * 0.5,
                                    "팝업 체험": 0.15, "사진 공모전": sc.get("SNS 공유", 0) / 100,
                                    "필름 증정": sc.get("결과물 받기", 0) / 100 * 0.5,
                                    "할인": sc.get("사진 상품 쿠폰", 0) / 100, "선물 포장": 0.15 if gift else 0.04,
                                    "선물 이벤트": 0.2 if gift else 0.06}, none="해당 없음", max_n=2)
    elif bid == "B_ACTIVE":
        a["A2"] = rng.choices(CAUSE_OPTS + ["기타"], [10, 25, 40, 12, 8, 3, 2])[0]
    elif bid == "B_IDLE":
        a["I1"] = rng.choices(CAUSE_OPTS + ["기타"], [15, 30, 25, 5, 10, 12, 3])[0]
    elif bid == "B_PLAN":
        a["P1"] = rng.choices(["카메라 단품", "카메라와 필름", "필름 묶음", "앨범·꾸미기 세트"], [15, 45, 20, 20])[0]
        # 금액 구간은 가정 가격 기준(카메라 120,000원, 필름 한 팩 15,000원): 구성의 값이 든 구간이 80%, 옆 구간 20%
        price = {"카메라 단품": 120000, "카메라와 필름": 135000, "필름 묶음": 30000, "앨범·꾸미기 세트": 45000}[a["P1"]]
        bands = ["5만 원 미만", "5만~10만 원", "10만~15만 원", "15만~20만 원", "20만 원 이상"]
        k = min(4, price // 50000)
        if rng.random() < 0.2:
            k = max(0, min(4, k + rng.choice([-1, 1])))
        a["P2"] = bands[k]
    if s["day"] >= V2_DAY and a["Q6"] == "인스탁스를 모름" and a["Q10"] == ["계획 없음"]:
        a[FOLLOW_QID] = rng.choices(FOLLOW_Q["options"], [45, 30, 25])[0]
    ch = s["channel"]
    return {"resp_id": key, "version": 2 if s["day"] >= V2_DAY else 1, "channel": ch, "exposed": s["exposed"],
            "tablet": ch == "행사장 태블릿", "business": cfg["business"], "product": cfg["product"], "day": s["day"],
            "date": days[s["day"] - 1], "answers": a, "branch": bid, "virtual": True,
            "device": f"T{(i % 3) + 1}" if ch == "행사장 태블릿" else f"D{i:04d}", "truth": {"Q11": truth, "kind": "정상"}}


def _inject(rng: random.Random, out: list[dict], cfg: dict) -> None:
    """일부러 넣는 경우: 불량 약 5%, 14세 미만 4건, 같은 기기 반복, 반려동물 새 묶음 후보 8건(5~7일차)."""
    def contra(r: dict) -> bool:
        return r["answers"].get("Q6") == "인스탁스를 모름" and any(t in r["answers"].get("Q1", "") for t in TEXTS["인스탁스"])

    normal = [r for r in out if r["truth"]["kind"] == "정상" and not contra(r)]
    pick = rng.sample(normal, 34)
    kinds = ["빈 응답"] * 8 + ["같은 답 반복"] * 8 + ["너무 빠름"] * 8 + ["의미 없는 주관식"] * 6 + ["14세 미만"] * 4
    for r, k in zip(pick, kinds):
        a = r["answers"]
        r["truth"]["kind"] = k
        if k == "빈 응답":
            r["answers"] = {"Q1": "", "Q1B": "", "Q3": a["Q3"]}
        elif k == "같은 답 반복":
            qs = S.build_draft(cfg)
            for q in qs:
                if q["qid"] in a and q.get("options") and q["qid"] != "Q3":
                    a[q["qid"]] = [q["options"][0]] if q["qtype"] == "모두 고르기" else q["options"][0]
            a["Q1"] = a["Q1B"] = a["Q11"] = "ㅇㅇ"
        elif k == "의미 없는 주관식":
            a["Q1"], a["Q1B"], a["Q11"] = rng.choice(["ㅋㅋㅋ", "ㅋㅋㅋㅋ"]), "ㅎㅎ", rng.choice(["ㅋㅋㅋㅋㅋ", "ㅁㄴㅇㄹ", "..."])
        elif k == "14세 미만":
            r["answers"] = {"Q3": "14세 미만"}
            r["branch"] = None
    # 같은 기기 반복 제출(자사몰 5건): 앞 응답과 같은 기기로 다시 냄
    mall = [r for r in out if r["channel"] == "자사몰" and r["truth"]["kind"] == "정상"]
    for src, dup in zip(mall[:5], mall[5:10]):
        dup["device"] = src["device"]
        dup["truth"]["kind"] = "같은 기기 반복"
    # 반려동물과 찍는 연말(5~7일차 8건): 반려동물 관심사가 있는 정상 응답의 11번을 바꿈
    pets = [p for p in A.sentences() if p["종류"] == "새 묶음 후보"]
    late = [r for r in out if r["day"] >= 5 and r["truth"]["kind"] == "정상" and "반려동물을 키움" in r["answers"].get("Q8", [])]
    late = late[:8] if len(late) >= 8 else late + [r for r in out if r["day"] >= 5 and r["truth"]["kind"] == "정상"
                                                    and r not in late][:8 - len(late)]
    for r, p in zip(late, pets):
        r["answers"]["Q11"] = p["글"]
        r["truth"]["Q11"] = {"sid": p["문장 ID"], "순간": p["순간"], "함께": p["함께"], "나눔": p["나눔"]}


def _times(rng: random.Random, out: list[dict], cfg: dict, days: list[str]) -> None:
    """제출 시각과 소요 시간. 너무 빠름은 예상 시간의 1/5. 같은 날 안에서 9~21시 사이에 흩음."""
    qs1 = S.build_draft(cfg)
    qs2 = qs1 + [FOLLOW_Q]
    by_day: dict[int, list[dict]] = {}
    for r in out:
        by_day.setdefault(r["day"], []).append(r)
    for d, rows in by_day.items():
        base = datetime.fromisoformat(days[d - 1] + "T09:00:00")
        span = 12 * 3600
        for j, r in enumerate(rows):
            t = base + timedelta(seconds=int(span * (j + rng.random()) / len(rows)))
            qs = qs2 if r["version"] == 2 else qs1
            path = [q for q in S.full_path(qs, r["answers"], r["resp_id"]) if q in r["answers"]]
            exp_s = S.path_seconds(qs, path) or 30
            dur = exp_s * (0.2 if r["truth"]["kind"] == "너무 빠름" else rng.uniform(0.7, 1.6))
            r["path"] = path
            r["expected_seconds"] = exp_s
            r["seconds"] = round(dur, 1)
            r["submitted_at"] = t.timestamp()
            r["started_at"] = round(t.timestamp() - dur, 1)
            r["stage"] = S.stage_of(r["date"], cfg)
            r["week"] = S.week_of(r["date"], cfg)
    dup = [r for r in out if r["truth"]["kind"] == "같은 기기 반복"]
    src = {r["device"]: r for r in out if r["truth"]["kind"] != "같은 기기 반복"}
    for r in dup:                                    # 같은 기기 반복은 앞 응답 3분 뒤
        s = src.get(r["device"])
        if s:
            r["submitted_at"] = s["submitted_at"] + 180
            r["started_at"] = r["submitted_at"] - r["seconds"]
            r["date"], r["day"], r["version"] = s["date"], s["day"], s["version"]
            r["stage"], r["week"] = s["stage"], s["week"]


def demo_epoch(cfg: dict, day: int, hour: int = 8) -> float:
    return datetime.fromisoformat(f"{S.dates(cfg)[day - 1]}T{hour:02d}:00:00").timestamp()


def post_delta(external_n: int) -> tuple[float, float]:
    """사후 효과 시나리오(기본, 미리보기). 회당 300명이면 +10%p와 +4%p, 2,000명 선택지면 +4%p와 +2%p(감지 한계보다 큰 경우와 작은 경우)."""
    return (0.04, 0.02) if external_n >= 1000 else (0.10, 0.04)


def build_demo(ss, seed: int = S.DEFAULT_SEED, study_id: str = STUDY_ID, llm=None, external_n: int = 2000) -> dict:
    """시연 조사를 처음부터 다시 만든다: 설정, v1 공개(1일차), 1~3일차 응답, 3일차 중간 점검(묶음표 확정, 경고에서 후속 문항 채택),
    v2 공개(4일차), 4~7일차 응답, 주 마감 집계와 보고서 고정본. 실행안 결정과 KPI 잠금은 화면에서 한다(시연 동선)."""
    from axagent.study import aggregate as G
    from axagent.study import cluster as C
    from axagent.study import plans as P
    from axagent.study import report as Rp

    ss.delete(study_id)
    cfg = S.default_config()
    cfg["seed"] = seed
    cfg["sales_link"] = True                 # C-추가20 7장: demo-start 기본값은 '판매 자료 연결(가상)' 켬
    cfg["external_n"] = external_n         # C-추가22 선택지: 외부 모집 회당 응답 수
    ss.create(study_id, cfg, now=demo_epoch(cfg, 1, 6))
    qs = S.build_draft(cfg)
    r1 = S.publish(ss, study_id, qs, note="첫 공개", now=demo_epoch(cfg, 1, 7))
    resps = make_responses(seed, cfg)
    early = [r for r in resps if r["day"] <= 3]
    late = [r for r in resps if r["day"] > 3]
    ss.add_responses(study_id, early)
    mid = demo_epoch(cfg, 3, 22)
    C.confirm_table(ss, study_id, A.clusters(), "3일차 중간 점검에서 측면별 묶음표 확정", now=mid, by="담당자(시연)")
    m3 = G.run(ss, study_id, until=mid, now=mid, llm=llm)
    card = next((c for c in P.followups(m3, qs) if c["source"].startswith("W-MISMATCH")), None)
    if card:
        card["question"] = {**FOLLOW_Q}
        P.decide_followup(ss, study_id, card, "채택", by="브랜딩 마케터(시연)", now=mid + 60)
    v2q = ss.latest_version(study_id)["questions"]
    r2 = S.publish(ss, study_id, v2q, note="3일차 경고(주관식과 객관식 불일치)에서 후속 문항 F1 채택", now=demo_epoch(cfg, 4, 7))
    ss.add_responses(study_id, late)
    end = demo_epoch(cfg, 7, 23)
    m = G.run(ss, study_id, until=None, now=end, llm=llm)
    rep = Rp.build(m, cfg, now=end, llm=llm)
    Rp.freeze(ss, study_id, rep, now=end + 60)
    save_snapshot(ss, study_id, m, rep, cfg, llm, now=end + 90)
    ss.add_responses(study_id, make_post_responses(seed, cfg, n=external_n, delta=post_delta(external_n)[0]))
    seed_decision(ss, study_id, now=end + 120)
    from axagent.study import inbox as IB

    __import__("axagent.study.home", fromlist=["reset"]).reset(ss, study_id)   # C-추가25 M-5: 시연 시작 상태는 안건 0개
    IB.mark_all(ss, study_id, now=end + 130)          # C-추가25 R-3: 시연 시작 상태는 가상 응답 모두 읽음(배지 0)          # C-추가9 3장: 가상 사후 조사 회차(종료 후)
    return {"study_id": study_id, "v1": r1.get("version"), "v2": r2.get("version"), "responses": len(resps),
            "fingerprint": ss.fingerprint(study_id), "aggregate": m, "report": rep}


def seed_decision(ss, study_id: str = STUDY_ID, now: float | None = None) -> dict | None:
    """C-추가25 0-6: 시연 시작 상태에서 1순위 실행안(근거 강도 정렬, 예산 안)을 채택하고 KPI 계획을 잠근다. 결정 기록 1건."""
    from axagent.study import aggregate as G
    from axagent.study import plans as P
    from axagent.study import report as Rp

    if P.decisions(ss, study_id):
        return None
    from axagent.study import decisions as R

    R.reset_decisions(study_id)                    # 결정 기록은 1순위 채택 1건부터
    cfg = ss.get(study_id)["config"]
    m = G.run(ss, study_id, store_result=False)
    m["business"] = cfg["business"]
    rep = Rp.build(m, cfg, snapshot=ss.get_art(study_id, "ai_snapshot"))
    plans = P.sort_plans(P.filter_plans(P.combine(m, rep, cfg, role="브랜딩 마케터", over={}), budget=cfg["budget"]), "근거 강도")
    if not plans:
        return None
    r = P.decide(ss, study_id, plans[0], "채택", by="브랜딩 마케터(시연)", reason="근거 강도 1위, 측정 비용 포함 예산 안", now=now,
                 budget=cfg["budget"])
    revise_kpi(ss, study_id, plans[0], now=now)
    return r


KPI_POST_N, KPI_TARGET = 2000, 0.04               # C-추가26 H-10: 캠페인 후 조사 회당 2,000명, 목표 +4%p(실행안 순위 계산은 그대로)


def revise_kpi(ss, study_id: str, plan: dict, now: float | None = None) -> dict | None:
    """KPI 계획 카드를 캠페인 후 조사 규모에 맞춤. 새 계획 버전, 이전 버전 보존, 잠금 지문 갱신."""
    from axagent.study import kpi as K

    pid = plan.get("pid")
    cur = ss.get_art(study_id, f"kpi:{pid}")
    if not cur or (cur.get("post_n") == KPI_POST_N and cur.get("target_delta") == KPI_TARGET):
        return None
    return K.revise(ss, study_id, pid, {"post_n": KPI_POST_N, "target_delta": KPI_TARGET, "aware_share": (plan.get("measure") or {}).get("aware_share")},
                    by="브랜딩 마케터(시연)", reason="캠페인 후 조사 규모와 맞춤", now=(now + 60) if now else None)


def save_snapshot(ss, study_id: str, m: dict, rep: dict, cfg: dict, llm, now: float | None = None) -> dict:
    """AI 결과 저장(C-추가9). 시연 중 응답이 늘어 응답 캐시에 없을 때 화면이 이 결과를 '몇 건 기준'으로 그대로 쓴다.
    보고서 해석, 메시지, 브랜드 후보, 후속 질문 AI 문항(카드 ID별), 실행안 추천 이유와 한 줄 추천(실행안 서명별)."""
    from axagent.study import ai
    from axagent.study import plans as P

    snap = {"n": m["counts"]["kept"], "sentences": rep["sentences"], "ai": rep["ai"], "messages": rep["messages"],
            "brand": {n["term"]: n["guess"] for n in m["clues"] if n.get("guess")}, "followups": {}, "reasons": {}, "inspire": {}}
    if llm is not None:
        qs = ss.latest_version(study_id)["questions"]
        for c in P.followups(m, qs, llm=llm, cfg=cfg):
            if c.get("question") and str(c.get("author", "")).startswith("AI 작성"):
                snap["followups"][c["fid"]] = c["question"]
        plans = P.combine({**m, "business": cfg["business"]}, rep, cfg, role="브랜딩 마케터", staff_targets=None, staff_channels=None, over={})
        try:
            for pid, r in ai.plan_reasons(llm, P.sort_plans(list(plans), "근거 강도")[:5], study_id).items():
                p_ = next(x for x in plans if x["pid"] == pid)
                snap["reasons"][ai.signature(p_)] = r
            top3 = P.sort_plans([x for x in plans if x.get("origin") == "AI 안"], "근거 강도")[:3]
            for pid, r in ai.inspire_lines(llm, top3, m, study_id).items():
                p_ = next(x for x in plans if x["pid"] == pid)
                snap["inspire"][ai.signature(p_)] = r
        except Exception:  # noqa: BLE001  모델이 실패하면 추천 이유 없이
            pass
    ss.put(study_id, "ai_snapshot", snap, by="코드", now=now)
    return snap


POST_N = 300
POST_DELTA = 0.10          # 사후 조사 비보조 상기 +10%p 수준(가상)
POST_START = "2027-01-04"  # 캠페인 종료(12-25) 뒤, 사후 조사 시점(종료 1~2주 뒤)


def make_post_responses(seed: int = S.DEFAULT_SEED, cfg: dict | None = None, n: int = POST_N, delta: float = POST_DELTA,
                        start: str = POST_START) -> list[dict]:
    """가상 사후 조사 회차(C-추가9 3장): 조사 단계 '종료 후', 외부 모집(비노출)만, 같은 고정 문항과 같은 버전(v2).
    1번 인스탁스 최초 상기를 근거 값(즉석카메라 인지자 중)에서 delta만큼 올린 몫으로 정확히 나눈다(불량 응답 없음, 판정이 매번 같게).
    +10%p와 미리보기 +4%p는 예측이 아닌 시나리오(회당 감지 한계보다 큰 경우와 작은 경우)."""
    cfg = cfg or S.default_config()
    rng = random.Random(f"{seed}|post")
    bank = A.sentences()
    b = basis()
    d0 = date.fromisoformat(start)
    days = [(d0 + timedelta(days=i - 3)).isoformat() for i in range(7)]        # 4~7일차 칸이 1/4~1/7이 되게
    base = b["first_recall"]["values"]["전체"]["인스탁스"] / 100
    slots = [{"channel": "외부 모집", "exposed": False, "day": 4 + (i % 4)} for i in range(n)]
    _assign(rng, slots, {**b, "first_recall": {**b["first_recall"], "values": {"전체": b["first_recall"]["values"]["전체"]}}}, False,
            ins_override=base + delta)
    out = []
    for i, s in enumerate(slots):
        r = _answer(rng, s, 9000 + i, bank, cfg, days, b)
        r["resp_id"] = f"P{i + 1:04d}"
        r["version"] = 2
        out.append(r)
    _times(rng, out, cfg, days)
    for r in out:
        r["stage"] = "종료 후"
    return out
