"""최초 상기 주관식 브랜드 읽기 시험 (C-추가25 3-3). API 호출 없음.

변형 110개(인스탁스 오탈자·영문·띄어쓰기·줄임말, 경쟁 브랜드, 대체재, 사전에 없는 말, 모름, 함정)에 정답을 먼저 정하고
규칙(브랜드 사전 대조)의 읽기와 비교. 읽기 결과는 브랜드 묶음, '확인 필요'(사전에 없는 말), '없음'(모름·빈 답) 셋 중 하나.
사전에 없는 오탈자는 정답이 인스탁스여도 규칙은 '확인 필요'로 보내는 것이 맞는 동작(다른 브랜드로 잘못 세지 않음). 이런 답은 따로 셈.
"""

from __future__ import annotations

from collections import Counter

I, F, P = "인스탁스", "후지필름", "폴라로이드"
U, N = "확인 필요", "없음"
# (원문, 정답, 갈래)
VARIANTS: list[tuple[str, str, str]] = [
    # 인스탁스 표기
    ("인스탁스", I, "인스탁스 표기"), ("인스탁스요", I, "인스탁스 표기"), ("인스탁스 카메라", I, "인스탁스 표기"), ("인스탁스 미니", I, "인스탁스 표기"),
    ("인스탁스미니12", I, "인스탁스 표기"), ("인스탁스 미니 에보", I, "인스탁스 표기"), ("인스탁스 와이드", I, "인스탁스 표기"),
    ("인스탁스 스퀘어", I, "인스탁스 표기"), ("인스 탁스", I, "인스탁스 표기"), ("인 스 탁 스", I, "인스탁스 표기"), ("인스탁스!!", I, "인스탁스 표기"),
    ("음.. 인스탁스?", I, "인스탁스 표기"), ("인스탁스 같은 거", I, "인스탁스 표기"), ("체키", I, "인스탁스 표기"), ("인스탁스 링크 프린터", I, "인스탁스 표기"),
    # 영문
    ("instax", I, "영문"), ("INSTAX", I, "영문"), ("Instax mini 12", I, "영문"), ("instax-mini", I, "영문"), ("instax wide 400", I, "영문"),
    ("insta x", I, "영문"), ("Fujifilm instax", f"{I};{F}", "영문"), ("instax mini evo", I, "영문"),
    # 오탈자(사전에 있음)
    ("인스탁", I, "오탈자"), ("인스닥스", I, "오탈자"), ("인스탁쓰", I, "오탈자"), ("인스탁 미니", I, "오탈자"),
    # 오탈자(사전에 없음, 확인 필요로 가야 함)
    ("인스텍스", I, "사전 밖 오탈자"), ("인스타스", I, "사전 밖 오탈자"), ("인스턱스", I, "사전 밖 오탈자"), ("인스탁수", I, "사전 밖 오탈자"),
    ("인스텍", I, "사전 밖 오탈자"), ("instx", I, "사전 밖 오탈자"), ("인스텍스 미니", I, "사전 밖 오탈자"),
    # 회사명과 함께
    ("후지 인스탁스", f"{I};{F}", "회사명"), ("후지필름", F, "회사명"), ("후지", F, "회사명"), ("fuji", F, "회사명"), ("후지필림", F, "회사명"),
    ("FUJIFILM", F, "회사명"), ("후지필름 x100v", F, "회사명"),
    # 경쟁 브랜드
    ("폴라로이드", P, "경쟁 브랜드"), ("polaroid", P, "경쟁 브랜드"), ("Polaroid Now+", P, "경쟁 브랜드"), ("폴로라이드", P, "경쟁 브랜드"),
    ("포라로이드", P, "경쟁 브랜드"), ("폴라이드", P, "경쟁 브랜드"), ("폴라로이드 카메라", P, "경쟁 브랜드"), ("폴라", P, "경쟁 브랜드"),
    ("코닥", "코닥", "경쟁 브랜드"), ("kodak", "코닥", "경쟁 브랜드"), ("코닥", "코닥", "경쟁 브랜드"), ("카닥", "코닥", "경쟁 브랜드"),
    ("Kodak m35", "코닥", "경쟁 브랜드"), ("라이카", "라이카", "경쟁 브랜드"), ("leica", "라이카", "경쟁 브랜드"), ("로모", "로모그래피", "경쟁 브랜드"),
    ("로모그래피", "로모그래피", "경쟁 브랜드"), ("캐논", "캐논", "경쟁 브랜드"), ("canon", "캐논", "경쟁 브랜드"), ("카논", "캐논", "경쟁 브랜드"),
    ("소니", "소니", "경쟁 브랜드"), ("니콘", "니콘", "경쟁 브랜드"), ("nikon", "니콘", "경쟁 브랜드"), ("삼성", "삼성", "경쟁 브랜드"),
    ("엘지", "LG", "경쟁 브랜드"), ("lg", "LG", "경쟁 브랜드"),
    # 둘 이상
    ("인스탁스랑 폴라로이드", f"{I};{P}", "둘 이상"), ("폴라로이드, 인스탁스", f"{I};{P}", "둘 이상"), ("코닥이나 후지", f"코닥;{F}", "둘 이상"),
    ("instax / polaroid", f"{I};{P}", "둘 이상"), ("인생네컷이랑 인스탁스", f"{I};포토부스·인생네컷류", "둘 이상"),
    # 대체재
    ("인생네컷", "포토부스·인생네컷류", "대체재"), ("인생 네컷", "포토부스·인생네컷류", "대체재"), ("포토이즘", "포토부스·인생네컷류", "대체재"),
    ("하루필름", "포토부스·인생네컷류", "대체재"), ("포토부스", "포토부스·인생네컷류", "대체재"), ("네컷 사진", "포토부스·인생네컷류", "대체재"),
    ("휴대폰", "휴대폰", "대체재"), ("핸드폰 카메라", "휴대폰", "대체재"), ("폰카", "휴대폰", "대체재"), ("아이폰", "휴대폰", "대체재"),
    ("갤럭시 s24", "휴대폰", "대체재"), ("스마트폰", "휴대폰", "대체재"), ("미니프린터", "포토프린터", "대체재"), ("포토 프린터", "포토프린터", "대체재"),
    ("즉석카메라", "즉석카메라", "대체재"), ("즉석 카메라", "즉석카메라", "대체재"),
    # 대체재(사전에 없음)
    ("인생4컷", "포토부스·인생네컷류", "사전 밖 대체재"), ("폰", "휴대폰", "사전 밖 대체재"), ("셀카", "휴대폰", "사전 밖 대체재"),
    # 사전에 없는 말
    ("코니카", U, "사전 밖 말"), ("미놀타", U, "사전 밖 말"), ("올림푸스", U, "사전 밖 말"), ("펜탁스", U, "사전 밖 말"), ("리코", U, "사전 밖 말"),
    ("야시카", U, "사전 밖 말"), ("하셀블라드", U, "사전 밖 말"), ("고프로", U, "사전 밖 말"), ("디카", U, "사전 밖 말"), ("일회용 카메라", U, "사전 밖 말"),
    ("필름카메라", U, "사전 밖 말"), ("인스타", U, "사전 밖 말"), ("인스타그램에서 본 거", U, "사전 밖 말"), ("다이소 카메라", U, "사전 밖 말"),
    # 모름과 빈 답
    ("모르겠어요", N, "모름"), ("잘 모름", N, "모름"), ("글쎄요", N, "모름"), ("없음", N, "모름"), ("ㅋㅋㅋ", N, "모름"), ("", N, "모름"),
    ("생각 안 나요", N, "모름"), ("...", N, "모름"),
    # 함정(낱말 일부가 사전과 겹침)
    ("폴라리스", U, "함정"), ("후지산 여행 사진", U, "함정"), ("소니엔젤", U, "함정"), ("로모라는 친구 카메라", U, "함정"),
]


def classify(text: str, bd) -> str:
    from axagent.study import aggregate as G

    b = G.brands_of(text, bd)
    if b:
        return ";".join(sorted(b))          # 자동 교정으로 읽은 답은 aggregate.BrandDict.match의 'auto' 표시로 남음
    return U if bd.unknown(text) else N


def load_csv(path) -> list[tuple[str, str, str]]:
    """확인 세트 CSV(원문, 정답, 갈래). 칸 이름은 '원문'·'정답'·'갈래'(또는 '유형')를 포함하면 됨."""
    import csv

    rows = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    if not rows:
        return []
    cols = list(rows[0])
    pick = lambda *keys: next((c for c in cols if any(k in c for k in keys)), None)   # noqa: E731
    ct, cy, cg = pick("원문", "답"), pick("정답"), pick("갈래", "유형", "분류")
    return [(r[ct] or "", r[cy] or "", r.get(cg, "") if cg else "") for r in rows]


def run(variants: list[tuple[str, str, str]] | None = None) -> dict:
    from axagent.study import aggregate as G
    from axagent.study import assets as A

    bd = G.BrandDict(A.brand_rows())
    rows = []
    for text, truth, group in (variants or VARIANTS):
        got = classify(text, bd)
        t = ";".join(sorted(truth.split(";")))
        rows.append({"text": text, "truth": t, "got": got, "group": group, "ok": got == t,
                     "to_check": got == U and t != U})
    n, ok = len(rows), sum(r["ok"] for r in rows)
    wrong = [r for r in rows if not r["ok"]]
    by = {}
    for g in dict.fromkeys(r["group"] for r in rows):
        rs = [r for r in rows if r["group"] == g]
        by[g] = {"n": len(rs), "ok": sum(r["ok"] for r in rs), "to_check": sum(r["to_check"] for r in rs)}
    unknown_rows = [r for r in rows if r["group"] in ("사전 밖 말", "사전 밖 오탈자", "사전 밖 대체재")]
    return {"n": n, "ok": ok, "rate": ok / n, "by_group": by, "wrong": wrong,
            "misread": [r for r in wrong if not r["to_check"]],            # 확인 필요로도 안 가고 다른 답으로 읽은 것
            "unknown_to_check": sum(1 for r in unknown_rows if r["got"] == U), "unknown_n": len(unknown_rows),
            "kinds": Counter(r["got"] if r["got"] in (U, N) else "브랜드" for r in rows)}
