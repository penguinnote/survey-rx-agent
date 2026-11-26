"""주간 집계 (설계 A-6). 응답 수와 비율은 코드, 주관식 해석은 AI(P1은 규칙 대체).

단계: 1 받기와 꼬리표, 2 걸러 내기, 3 고객층 나누기, 4 브랜드 글 세기, 5 주관식 묶기(cluster.py), 6 지표 계산,
7 비교 문장, 8 경고와 새 단서, 9 쌓기(주차 단위, 같은 주를 다시 넣으면 그 주만 교체).
같은 입력이면 같은 숫자. 모든 숫자에 분자, 분모, 응답 ID를 붙인다(근거 창).
"""

from __future__ import annotations

import random
import re
import statistics
from collections import Counter, defaultdict
from typing import Any

from axagent.study import assets as A
from axagent.study import cluster as C
from axagent.study import survey as S
from axagent.study.stats import Rate, diff_ci, overlap, pct, sample_short

INSTAX, FUJI, POLAROID = "인스탁스", "후지필름", "폴라로이드"
STATES = ("미경험", "미보유", "보유·최근 사용", "보유·거의 안 씀")
PURPOSES = ("선물용", "본인용", "계획 없음")
NEW_STATES, NEW_PURPOSES = ("미경험", "미보유"), ("선물용", "본인용")
_JAMO = re.compile(r"^[\sㄱ-ㅎㅏ-ㅣ.,!?~;:^ㅋㅎㅠㅜ]*$")
_DONTKNOW = re.compile(r"(모르|모름|글쎄|생각 안|없어요|없음)")
_STRIP = re.compile(r"(같은것|같은거|카메라|사진기|요)$")


_PHONE = re.compile(r"폰|셀카|셀피")
_PARTICLES = ("이요", "이랑", "이나", "요", "랑", "나", "은", "는", "이", "가", "을", "를", "도", "만", "에", "의", "로", "같은", "같", "꺼", "거",
              "카메라", "필름", "사진기", "제품")
_OTHER_WORDS = ("인스타", "인스타그램")
_NUM_KO = {"1": "한", "2": "두", "3": "세", "4": "네"}


def _canon(text: str) -> str:
    """숫자와 한글 수사 맞춤(4컷 = 네컷)."""
    return re.sub(r"([1-4])\s*컷", lambda m_: _NUM_KO[m_.group(1)] + "컷", text or "")


def _trap(low: str, k: str) -> bool:
    """두 글자 사전 낱말이 다른 말의 일부인지. 나오는 자리마다 바로 뒤가 한글이고 조사·일반 명사로 시작하지 않으면 함정."""
    hits = [m_.end() for m_ in re.finditer(re.escape(k), low)]
    if not hits:
        return False
    for e in hits:
        rest = low[e:]
        if not rest or not re.match(r"[가-힣]", rest) or rest.startswith(_PARTICLES):
            return False
    return True


def _jamo(s: str) -> str:
    out = []
    for ch in s:
        c = ord(ch) - 0xAC00
        if 0 <= c < 11172:
            out += [chr(0x1100 + c // 588), chr(0x1161 + (c % 588) // 28)] + ([chr(0x11A7 + c % 28)] if c % 28 else [])
        else:
            out.append(ch)
    return "".join(out)


def _edit(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


# --------------------------------------------------------------------------- 1, 4. 꼬리표와 브랜드 사전
def norm(t: str) -> str:
    return re.sub(r"[\s\-_.,!?~'\"()\[\]]", "", (t or "").lower())


class BrandDict:
    """브랜드 사전 대조. 공백, 대소문자, 흔한 오타(사전의 오타 줄)를 정리하고 긴 표기부터 맞춘다."""

    def __init__(self, rows: list[dict]):
        self.rows = sorted(rows, key=lambda r: -len(norm(r["term"])))
        self.version = max([r.get("version", 1) for r in rows] or [1])

    def match(self, text: str) -> list[dict]:
        text = _canon(text)
        t, out, used = norm(text), [], set()
        low = (text or "").lower()
        for r in self.rows:
            k = norm(r["term"])
            if k and k in t and r["brand"] not in used:
                if len(k) == 2 and _trap(low, k):          # C-추가29 2-1: 두 글자 낱말 바로 뒤에 한글이 이어지면(조사·일반 명사 제외) 확인 필요
                    continue
                used.add(r["brand"])
                out.append({"brand": r["brand"], "kind": r["kind"]})
                t = t.replace(k, "|")
        if not out and _PHONE.search(low):                 # 폰이 들어간 말과 셀카는 휴대폰(대체재)
            out.append({"brand": "휴대폰", "kind": "대체재"})
        if not out:
            fix = self.correct(text)
            if fix:
                out.append({"brand": fix, "kind": "브랜드", "auto": "자동 교정"})
        return out

    def correct(self, text: str) -> str | None:
        """사전 밖 오탈자를 자모 편집 거리로 한 브랜드에만 가까울 때 교정(한글 3글자·영문 5자 이상, 다른 낱말이 따로 있는 말은 제외)."""
        best: dict[str, int] = {}
        for tok in re.findall(r"[가-힣]{3,}|[a-z]{5,}", (text or "").lower()):
            tok = _STRIP.sub("", tok) or tok
            if tok in _OTHER_WORDS or tok.startswith("인스타그램"):
                continue
            hangul = bool(re.match(r"[가-힣]", tok))
            for r in self.rows:
                k = norm(r["term"])
                if r["kind"] != "브랜드" or not k or (hangul != bool(re.match(r"[가-힣]", k))) or len(k) < (3 if hangul else 5):
                    continue
                d = _edit(_jamo(tok), _jamo(k)) if hangul else _edit(tok, k)
                best[r["brand"]] = min(best.get(r["brand"], 99), d)
        if not best:
            return None
        ranked = sorted(best.items(), key=lambda x: x[1])
        top, dist = ranked[0]
        limit = 2 if any(re.match(r"[가-힣]", c) for c in (text or "")) else 1
        if top != INSTAX or dist == 0 or dist > limit or (len(ranked) > 1 and ranked[1][1] <= dist + 1):
            return None                            # 교정은 인스탁스 표기와 가까운 말만(한 브랜드에만 가까울 때)
        return top

    def unknown(self, text: str) -> str | None:
        """사전에 없는 글(모름류 빼고). 끝의 '같은 거', '카메라', '요'를 떼고 돌려준다."""
        if not (text or "").strip() or _DONTKNOW.search(text) or _JAMO.match(text):
            return None
        if self.match(text):
            return None
        t = norm(text)
        for _ in range(3):
            t = _STRIP.sub("", t)
        return t or None


def brands_of(text: str, bd: BrandDict) -> set[str]:
    return {m["brand"] for m in bd.match(text)}


def kinds_of(text: str, bd: BrandDict) -> set[str]:
    return {m["kind"] for m in bd.match(text)}


# --------------------------------------------------------------------------- 2. 걸러 내기
def _blank(v: Any) -> bool:
    return v is None or v == "" or v == []


def meaningless(t: str) -> bool:
    return bool(t) and (len(t.strip()) < 2 or bool(_JAMO.match(t)))


def screen(resps: list[dict], questions_by_version: dict[int, list[dict]]) -> tuple[list[dict], list[dict], list[dict]]:
    """(남긴 응답, 뺀 응답, 14세 미만 종료). 뺀 응답에는 이유. 행사장 태블릿은 같은 기기 검사에서 뺀다."""
    from axagent.ingest.responses import QualityRules

    rules = QualityRules.from_ref(S._ref())          # 기존 품질 필터 기준(너무 빠름 1/3, 같은 답 반복 최소 문항 수)
    fast, straight_min = rules.speed_ratio, max(rules.straight_min, 4)
    kept, out, under = [], [], []
    seen_dev: set[str] = set()
    for r in sorted(resps, key=lambda x: (x["submitted_at"], x["resp_id"])):
        a = r["answers"]
        if a.get("Q3") == "14세 미만":
            under.append(r)
            continue
        why = None
        filled = [k for k, v in a.items() if k != "Q3" and not _blank(v)]
        if len(filled) <= 1:
            why = "빈 응답"
        elif not r.get("tablet") and r.get("device") and r["device"] in seen_dev:
            why = "같은 기기 반복 제출"
        else:
            qs = {q["qid"]: q for q in questions_by_version.get(int(r.get("version", 1)), [])}
            choice = [(k, v) for k, v in a.items() if k in qs and qs[k].get("options") and not _blank(v)]
            first = sum(1 for k, v in choice if (v[0] if isinstance(v, list) else v) == qs[k]["options"][0])
            texts = [a.get(k, "") for k in ("Q1", "Q1B", "Q11") if k in a]
            if (len(choice) >= straight_min and first / len(choice) >= 0.9) or (len(texts) == 3 and len(set(texts)) == 1 and texts[0]):
                why = "같은 답 반복"
            elif texts and all(_blank(t) or meaningless(t) for t in texts) and any(meaningless(t) for t in texts):
                why = "의미 없는 주관식"
            elif r.get("expected_seconds") and r.get("seconds") is not None and r["seconds"] < r["expected_seconds"] * fast:
                why = "너무 빠름"
        if not r.get("tablet") and r.get("device"):
            seen_dev.add(r["device"])
        if why:
            out.append({**r, "excluded": why})
        else:
            kept.append(r)
    return kept, out, under


# --------------------------------------------------------------------------- 3. 고객층
RARE_USE = ("반년에 한 번", "일 년에 한 번 이하", "거의 안 씀")   # 이용 빈도 보기 중 반년에 한 번 이하


def owner_state(a: dict) -> str | None:
    """보유 상태 넷(C-추가20): 깔때기 단계(인스탁스 경험)와 보유자 이용 빈도에서 만든다."""
    q6 = a.get("Q6")
    if not q6:
        return None
    if q6 in ("인스탁스를 모름", "알지만 사 본 적 없음"):
        return "미경험"
    if q6 == "사 본 적 있지만 지금은 없음":
        return "미보유"
    return "보유·거의 안 씀" if a.get("Q6F") in RARE_USE else "보유·최근 사용"


def purpose(a: dict) -> str | None:
    q10 = a.get("Q10")
    if not q10:
        return None
    if any("선물" in x for x in q10):
        return "선물용"
    if "내가 쓸 것" in q10:
        return "본인용"
    return "계획 없음"


def box_of(a: dict) -> str | None:
    s, p = owner_state(a), purpose(a)
    return f"{s}|{p}" if s and p else None


# --------------------------------------------------------------------------- 6. 지표
def rate(rows: list[dict], den_f, num_f) -> dict:
    den = [r for r in rows if den_f(r)]
    num = [r for r in den if num_f(r)]
    out = Rate(len(num), len(den)).as_dict()
    out["ids"] = [r["resp_id"] for r in num]
    out["den_ids"] = [r["resp_id"] for r in den]
    return out


def _top45(v: Any) -> bool:
    return str(v) in ("4", "5")


def _has(qid: str):
    return lambda r: not _blank(r["answers"].get(qid))


def _reached(qid: str):
    return lambda r: qid in r["answers"]


def _pos(text: str, brand: str, bd: BrandDict) -> int:
    t = norm(text)
    ps = [t.find(norm(r["term"])) for r in bd.rows if r["brand"] == brand and norm(r["term"]) and norm(r["term"]) in t]
    return min(ps) if ps else 10 ** 6


class Ctx:
    def __init__(self, kept: list[dict], bd: BrandDict, labels: dict[str, dict]):
        self.kept, self.bd, self.labels = kept, bd, labels
        self.U = [r for r in kept if not r.get("exposed")]
        self.E = [r for r in kept if r.get("exposed")]

    def q1(self, r: dict) -> set[str]:
        """최초 상기 칸(처음 적은 브랜드). 한 칸에 여럿 적었으면 맨 앞 브랜드만."""
        t = r["answers"].get("Q1", "")
        ms = self.bd.match(t)
        if len(ms) <= 1:
            return {m["brand"] for m in ms}
        first = min(ms, key=lambda m: _pos(t, m["brand"], self.bd))
        return {first["brand"]}

    def q1b(self, r: dict) -> set[str]:
        return brands_of(r["answers"].get("Q1B", ""), self.bd)


def brand_metrics(rows: list[dict], cx: Ctx) -> dict[str, dict]:
    bd = cx.bd
    q1 = _reached("Q1")
    return {
        "recall": rate(rows, q1, lambda r: INSTAX in cx.q1(r)),
        "recall_total": rate(rows, q1, lambda r: INSTAX in cx.q1(r) | cx.q1b(r)),
        "recall_fuji": rate(rows, q1, lambda r: FUJI in cx.q1(r) | cx.q1b(r)),
        "recall_company": rate(rows, q1, lambda r: bool({INSTAX, FUJI} & cx.q1(r))),
        "substitute": rate(rows, q1, lambda r: "대체재" in kinds_of(r["answers"].get("Q1", ""), bd)),
        "generic": rate(rows, _has("Q5"), lambda r: str(r["answers"].get("Q5", "")).startswith("즉석카메라를 흔히 폴라로이드라고")),
        "distinction": rate(rows, _has("Q5"), lambda r: str(r["answers"].get("Q5", "")).startswith("폴라로이드 브랜드를 알고")),
        "message": rate(rows, _has("Q13"), lambda r: _top45(r["answers"].get("Q13"))),
        "gift": rate(rows, _has("Q14"), lambda r: _top45(r["answers"].get("Q14"))),
    }


METRIC_NAMES = {"recall": "인스탁스 최초 상기율", "recall_total": "인스탁스 총상기율", "recall_fuji": "후지 총상기율",
                "recall_company": "최초 상기(인스탁스 또는 후지)", "substitute": "대체재 언급",
                "generic": "폴라로이드 통칭", "distinction": "폴라로이드 정인지", "message": "메시지 인식", "gift": "연말 선물 고려율"}
METRIC_Q = {"recall": "Q1", "recall_total": "Q1B", "recall_fuji": "Q1B", "recall_company": "Q1", "substitute": "Q1", "generic": "Q5",
            "distinction": "Q5", "message": "Q13",
            "gift": "Q14"}


def option_rates(rows: list[dict], qid: str, options: list[str]) -> list[dict]:
    den = [r for r in rows if not _blank(r["answers"].get(qid))]
    out = []
    for o in options:
        num = [r for r in den if o in (r["answers"][qid] if isinstance(r["answers"][qid], list) else [r["answers"][qid]])]
        d = Rate(len(num), len(den)).as_dict()
        d.update({"option": o, "ids": [r["resp_id"] for r in num]})
        out.append(d)
    return out


def by_group(rows: list[dict], key, f) -> dict[str, Any]:
    g: dict[str, list] = defaultdict(list)
    for r in rows:
        g[key(r)].append(r)
    return {k: f(v) for k, v in sorted(g.items())}


# --------------------------------------------------------------------------- 7. 비교 문장
def compare(name: str, a_label: str, a: dict, b_label: str, b: dict) -> dict:
    """구간이 겹치지 않을 때만 높음, 낮음. 겹치면 차이 판단 보류. AI는 이 문장의 해석만."""
    ca = (a["lo"], a["hi"]) if a.get("lo") is not None else None
    cb = (b["lo"], b["hi"]) if b.get("lo") is not None else None
    if overlap(ca, cb):
        text, kind = f"{a_label}와 {b_label}의 {name} 차이 판단 보류", "보류"
    elif a["p"] > b["p"]:
        text, kind = f"{a_label}의 {name}이 {b_label}보다 높음", "높음"
    else:
        text, kind = f"{a_label}의 {name}이 {b_label}보다 낮음", "낮음"
    return {"metric": name, "a": a_label, "b": b_label, "text": text, "kind": kind,
            "a_rate": {k: a[k] for k in ("num", "den", "p", "lo", "hi")}, "b_rate": {k: b[k] for k in ("num", "den", "p", "lo", "hi")}}


# --------------------------------------------------------------------------- 지도
def box_map(cx: Ctx, rows_all: list[dict], seed: int, interest: str | None = None) -> dict:
    """고객군 지도. 행 보유 상태 넷, 열 연말 목적 셋. 크기 전체 응답 수, 색 비노출 상기율(비노출 30명 미만이면 행·열 값)."""
    rows = [r for r in rows_all if not interest or interest in (r["answers"].get("Q8") or [])]
    U = [r for r in rows if not r.get("exposed")]
    total = len(rows)
    overall = rate(U, _reached("Q1"), lambda r: INSTAX in cx.q1(r))
    row_rate = {s: rate([r for r in U if owner_state(r["answers"]) == s], _reached("Q1"), lambda r: INSTAX in cx.q1(r))
                for s in STATES}
    col_rate = {p: rate([r for r in U if purpose(r["answers"]) == p], _reached("Q1"), lambda r: INSTAX in cx.q1(r))
                for p in PURPOSES}
    boxes = []
    for s in STATES:
        for p in PURPOSES:
            key = f"{s}|{p}"
            allr = [r for r in rows if box_of(r["answers"]) == key]
            ur = [r for r in allr if not r.get("exposed")]
            rec = rate(ur, _reached("Q1"), lambda r: INSTAX in cx.q1(r))
            short = len(ur) < 30
            color = rec if not short else (row_rate[s] if row_rate[s]["den"] >= 30 else col_rate[p])
            brands = Counter(b for r in allr for b in cx.q1(r))
            reps = representatives(allr, rows, seed, key)
            boxes.append({
                "key": key, "state": s, "purpose": p, "n_all": len(allr), "n_u": len(ur),
                "share": len(allr) / total if total else 0, "recall": rec, "color_rate": color["p"],
                "color_from": "상자" if not short else ("행" if row_rate[s]["den"] >= 30 else "열"), "short": short,
                "gift": rate(allr, _has("Q14"), lambda r: _top45(r["answers"].get("Q14"))),
                "top_brands": [b for b, _ in brands.most_common(3)], "reps": reps["reps"], "against": reps["against"],
                "ids": [r["resp_id"] for r in allr]})
    targets = []
    for b in boxes:
        if b["state"] in NEW_STATES and b["purpose"] in NEW_PURPOSES and b["share"] >= A.setting_num("기회 타깃 응답 비율", 10) / 100:
            if b["recall"]["p"] is not None and overall["p"] is not None and b["recall"]["p"] < overall["p"]:
                targets.append(b["key"])
    targets.sort(key=lambda k: -next(x["share"] for x in boxes if x["key"] == k))
    return {"boxes": boxes, "overall": overall, "rows": row_rate, "cols": col_rate, "targets": targets, "interest": interest,
            "total": total}


def representatives(members: list[dict], pool: list[dict], seed: int, salt: str, qid: str = "Q11", k: int = 3) -> dict:
    """대표 답변: 묶음마다 무작위 셋(씨앗 고정). 반대 의견: 같은 고객층에서 14번 1~2점 응답자의 답 하나(없으면 묶음 밖 무작위 하나)."""
    texts = [r for r in members if (r["answers"].get(qid) or "").strip() and not meaningless(r["answers"][qid])]
    rng = random.Random(f"{seed}|{salt}")
    reps = rng.sample(texts, min(k, len(texts))) if texts else []
    rep_ids = {r["resp_id"] for r in reps}
    boxes = {box_of(r["answers"]) for r in reps}
    against = [r for r in pool if box_of(r["answers"]) in boxes and str(r["answers"].get("Q14")) in ("1", "2")
               and r["resp_id"] not in rep_ids and (r["answers"].get(qid) or "").strip()]
    against.sort(key=lambda r: r["resp_id"])
    if not against:
        against = sorted([r for r in pool if r not in members and (r["answers"].get(qid) or "").strip()],
                         key=lambda r: r["resp_id"])
    ag = rng.choice(against) if against else None
    return {"reps": [{"id": r["resp_id"], "text": r["answers"][qid]} for r in reps],
            "against": {"id": ag["resp_id"], "text": ag["answers"][qid], "q14": ag["answers"].get("Q14")} if ag else None}


# --------------------------------------------------------------------------- 문항 품질
def quality(rows: list[dict], questions: list[dict]) -> list[dict]:
    out = []
    durs = [r["seconds"] for r in rows if r.get("seconds")]
    med = statistics.median(durs) if durs else None
    for q in S.order(questions):
        shown = [r for r in rows if q["qid"] in (r.get("path") or r["answers"].keys())]
        skip = [r for r in shown if _blank(r["answers"].get(q["qid"]))]
        def has(o: str) -> int:
            return sum(1 for r in shown if o in (r["answers"].get(q["qid"]) if isinstance(r["answers"].get(q["qid"]), list)
                                                 else [r["answers"].get(q["qid"])]))
        none_n = sum(has(o) for o in q.get("options", []) if o in ("해당 없음", "아는 것 없음", "본 적 없음", "계획 없음"))
        other_n = has("기타")
        n = len(shown)
        out.append({"qid": q["qid"], "no": q.get("no"), "text": q["text"], "shown": n, "skip": len(skip) / n if n else None,
                    "none": none_n / n if n else None, "other": other_n / n if n else None,
                    "seconds": S.seconds_of(q["qtype"]), "median_total": med,
                    "suggest": "기타가 20%를 넘음. 기타에 적힌 글로 새 보기 제안" if n and other_n / n > 0.2 else ""})
    return out


# --------------------------------------------------------------------------- 8. 경고와 새 단서
def warnings_and_clues(cx: Ctx, m: dict, versions: list[dict], cfg: dict, prev: dict | None) -> tuple[list[dict], list[dict]]:
    W, N = [], []
    kept = cx.kept
    # 표본 부족(빗금 상자)
    for b in m["map"]["boxes"]:
        if b["n_all"] and b["short"]:
            st, pu = b["state"], b["purpose"]
            W.append({"wid": f"W-SHORT-{st}-{pu}", "kind": "표본 부족", "title": f"{st} × {pu} 상자 비노출 응답 {b['n_u']}명",
                      "detail": f"30명 미만이라 행이나 열 값으로 칠함. 상기율 {pct(b['recall']['p'])}는 판단 보류",
                      "ids": b["ids"], "box": b["key"], "need": max(0, 30 - b["n_u"]),
                      "follow": {"type": "추가 모집", "segment": b["key"], "need": max(0, 30 - b["n_u"]),
                                 "touchpoint": "팬덤과 공연 접점" if "보유" in st else "외부 모집"}})
    # 고객층 차이 판단 불가
    hold = [c for c in m["comparisons"] if c["kind"] == "보류" and c["metric"] == "인스탁스 최초 상기율" and "상자" in c["a"]]
    if hold:
        W.append({"wid": "W-OVERLAP", "kind": "고객층 차이 판단 불가", "title": f"상자와 전체의 상기율 차이 판단 보류 {len(hold)}곳",
                  "detail": " / ".join(c["a"] for c in hold[:4]), "ids": [],
                  "follow": {"type": "추가 모집", "segment": "", "need": 0, "touchpoint": "외부 모집"}})
    # 한 응답자 안 모순
    contra = [r for r in kept if INSTAX in cx.q1(r) and r["answers"].get("Q6") == "처음 들음"]
    if contra:
        W.append({"wid": "W-CONTRA", "kind": "한 응답자 안 모순", "title": f"1번에 인스탁스, 6번은 처음 들음 {len(contra)}명",
                  "detail": "이름을 알지만 경험 단계 문항을 다르게 읽었을 수 있음", "ids": [r["resp_id"] for r in contra],
                  "follow": {"type": "문항", "question": {"qid": "F-CONTRA", "text": "인스탁스 카메라를 직접 본 적이 있나요?",
                                                          "qtype": "객관식", "options": ["본 적 있음", "본 적 없음", "모르겠음"],
                                                          "audience": "6번 처음 들음",
                                                          "condition": [{"qid": "Q6", "options": ["처음 들음"], "mode": "포함"}]}}})
    # 주관식과 객관식 불일치(상자별)
    for b in m["map"]["boxes"]:
        rows = [r for r in kept if r["resp_id"] in set(b["ids"])]
        if len(rows) < 20:
            continue
        gift_txt = [r for r in rows if "S-GIFT" in (cx.labels.get(r["resp_id"], {}).get("나눔"),)]
        plan = [r for r in rows if purpose(r["answers"]) == "선물용"]
        g, pl = len(gift_txt) / len(rows), len(plan) / len(rows)
        if (pl == 0 and g >= 0.2) or (pl > 0 and g >= 2 * pl):
            W.append({"wid": f"W-MISMATCH-{b['state']}-{b['purpose']}", "kind": "주관식과 객관식 불일치",
                      "title": f"{b['state']} × {b['purpose']} 11번 선물 이야기 {pct(g)}, 10번 선물 계획 {pct(pl)}",
                      "detail": "선물 계획이 없다고 답했지만 연말 순간에는 선물 이야기가 많음", "ids": [r["resp_id"] for r in gift_txt],
                      "box": b["key"],
                      "follow": {"type": "문항", "question": {k: v for k, v in _follow_q().items()
                                                              if k in ("qid", "text", "qtype", "options", "audience", "condition")}}})
    # 접점 쏠림
    if kept:
        e = len(cx.E) / len(kept)
        if e > A.setting_num("접점 쏠림", 70) / 100:
            W.append({"wid": "W-SKEW", "kind": "접점 쏠림", "title": f"노출 접점 응답 {pct(e)}", "detail": "기존 고객 쏠림",
                      "ids": [], "follow": {"type": "추가 모집", "segment": "", "need": 0, "touchpoint": "외부 모집"}})
    # 주차별 큰 변동
    if prev and prev.get("metrics", {}).get("recall"):
        pr, cur = prev["metrics"]["recall"], m["metrics"]["recall"]
        if pr.get("lo") is not None and cur.get("p") is not None and not (pr["lo"] <= cur["p"] <= pr["hi"]):
            W.append({"wid": "W-WEEK", "kind": "주차별 큰 변동", "title": f"인스탁스 최초 상기율이 전주 구간 밖({pct(cur['p'])})",
                      "detail": "", "ids": [], "follow": None})
    # 질문 버전 변경
    for v in versions[1:]:
        added = [q for q in v["questions"] if q.get("added_version") == v["version"] or
                 (q.get("added") and q["qid"] not in {x["qid"] for x in versions[0]["questions"]})]
        n = sum(1 for r in kept if int(r.get("version", 1)) == v["version"])
        W.append({"wid": f"W-VERSION-{v['version']}", "kind": "질문 버전 변경",
                  "title": f"v{v['version']} 시작 {_day(v.get('published_at'))}, 응답 {n}건",
                  "detail": " / ".join(f"{q['qid']} 추가({q.get('why', '')})" for q in added) or "문항 변경",
                  "ids": [], "follow": None, "version": v["version"]})
    # 응답과 참고 자료 엇갈림(참고 자료가 있을 때)
    for x in m.get("reference_conflicts", []):
        W.append(x)
    # 새 단서
    sub = [r for r in cx.U if "대체재" in kinds_of(r["answers"].get("Q1", ""), cx.bd)]
    if sub:
        kinds = Counter(b for r in sub for b in brands_of(r["answers"]["Q1"], cx.bd)
                        if b in ("포토부스·인생네컷류", "휴대폰", "포토프린터"))
        N.append({"nid": "N-SUB", "kind": "대체재 언급", "title": f"1번에 대체재 {len(sub)}명(비노출)",
                  "detail": ", ".join(f"{k} {v}" for k, v in kinds.most_common()), "ids": [r["resp_id"] for r in sub],
                  "quotes": [{"id": r["resp_id"], "text": r["answers"]["Q1"]} for r in sub[:3]],
                  "follow": {"type": "문항", "question": {"qid": "F-SUB", "text": "연말 사진은 사진관과 즉석카메라 중 무엇으로 찍나요?",
                                                          "qtype": "객관식", "options": ["사진관(인생네컷류)", "즉석카메라", "휴대폰", "기타"],
                                                          "audience": "전원", "condition": []}}})
    for cand in m["clusters"]["candidates"]:
        if cand["n"] >= A.setting_num("새 묶음 후보 단서", 5):
            N.append({"nid": f"N-NEW-{cand['key']}", "kind": "새 묶음 후보", "title": f"새 묶음 후보 '{cand['name']}' {cand['n']}건",
                      "detail": f"{cand['aspect']} 측면. 묶음표 v{m['clusters']['table_version']}에 없음", "ids": cand["ids"],
                      "quotes": cand["quotes"],
                      "follow": {"type": "문항", "question": {"qid": "F-PET", "text": "연말에 반려동물과 사진을 찍을 계획이 있나요?",
                                                              "qtype": "객관식", "options": ["찍을 계획 있음", "찍을 계획 없음", "반려동물 없음"],
                                                              "audience": "8번에서 반려동물을 고른 사람",
                                                              "condition": [{"qid": "Q8", "options": ["반려동물을 키움"], "mode": "포함"}]}}})
    unk = Counter()
    unk_ids: dict[str, list] = defaultdict(list)
    for r in kept:
        u = cx.bd.unknown(r["answers"].get("Q1", ""))
        if u:
            unk[u] += 1
            unk_ids[u].append(r["resp_id"])
    guesses = {}
    llm = m.get("_llm")
    rep_terms = [{"term": t, "n": n, "examples": [next(r["answers"]["Q1"] for r in kept if r["resp_id"] == i) for i in unk_ids[t][:2]]}
                 for t, n in unk.most_common() if n >= 3]
    if llm is not None and rep_terms:
        try:
            from axagent.study import ai

            guesses = {g["term"]: g for g in ai.brand_candidates(llm, rep_terms, m["study_id"])}
        except Exception:  # noqa: BLE001  모델 실패면 저장해 둔 후보(캐시 재생), 없으면 후보 없이(사람이 확인)
            guesses = dict((m.get("_snapshot") or {}).get("brand") or {})
    for term, n in unk.most_common():
        if n >= 3:
            N.append({"nid": f"N-UNK-{term}", "kind": "사전에 없는 브랜드 반복", "title": f"사전에 없는 '{term}' {n}건",
                      "detail": "사람이 확인하면 브랜드 사전 다음 버전에 들어감", "ids": unk_ids[term], "term": term,
                      "quotes": [{"id": i, "text": next(r["answers"]["Q1"] for r in kept if r["resp_id"] == i)} for i in unk_ids[term][:3]],
                      "guess": guesses.get(term), "follow": {"type": "사전", "term": term,
                                                             "brand": (guesses.get(term) or {}).get("brand") or term,
                                                             "kind": (guesses.get(term) or {}).get("kind") or "브랜드"}})
    return W, N


def _follow_q() -> dict:
    from axagent.study.demo import FOLLOW_Q

    return FOLLOW_Q


def _day(ts: float | None) -> str:
    from datetime import datetime

    return "" if not ts else datetime.fromtimestamp(ts).strftime("%m/%d")


# --------------------------------------------------------------------------- 묶기
def run(ss, study_id: str, *, until: float | None = None, now: float | None = None, store_result: bool = True,
        llm: Any = None, interest: str | None = None, stage: str | None = "auto") -> dict:
    """한 조사의 집계(지금까지의 응답 또는 until 전까지). 주차 키로 저장하면 같은 주는 교체된다.
    stage: 조사 단계로 거른다. 'auto'면 기준선 응답이 있을 때 기준선만(사후 조사 회차는 ⑥ 판정에서 따로 셈, C-추가9)."""
    st = ss.get(study_id)
    cfg = st["config"]
    versions = [v for v in ss.versions(study_id) if v["published_at"] is not None and (until is None or v["published_at"] < until)]
    qbv = {v["version"]: v["questions"] for v in versions}
    resps = ss.responses(study_id, until=until)
    if stage == "auto":
        stage = "기준선" if any((r.get("stage") or "기준선") == "기준선" for r in resps) else None
    if stage:
        resps = [r for r in resps if (r.get("stage") or "기준선") == stage]
    kept, out, under = screen(resps, qbv)
    extra = (ss.get_art(study_id, "brand_dict") or {}).get("rows", [])
    bd = BrandDict(A.brand_rows(extra))
    clus = C.label_all(ss, study_id, kept, until=until, llm=llm)
    cx = Ctx(kept, bd, clus["labels"])
    seed = int(cfg.get("seed", S.DEFAULT_SEED))
    latest_q = versions[-1]["questions"] if versions else S.build_draft(cfg)
    by_ch = by_group(kept, lambda r: r["channel"], lambda rows: brand_metrics(rows, cx))
    metrics = brand_metrics(cx.U, cx)
    metrics_e = brand_metrics(cx.E, cx)
    qs = {q["qid"]: q for q in latest_q}
    opt = lambda qid, rows: option_rates(rows, qid, qs[qid]["options"]) if qid in qs else []    # noqa: E731
    funnel = {"Q6": opt("Q6", cx.U), "by_channel": {ch: opt("Q6", [r for r in kept if r["channel"] == ch])
                                                    for ch in sorted({r["channel"] for r in kept})}}
    q6 = qs.get("Q6", {}).get("options", [])
    if q6:
        funnel["aware"] = rate(cx.U, _has("Q6"), lambda r: r["answers"]["Q6"] != q6[0])
        funnel["tried"] = rate(cx.U, _has("Q6"), lambda r: r["answers"]["Q6"] in q6[2:])
        funnel["own"] = rate(cx.U, _has("Q6"), lambda r: r["answers"]["Q6"] in q6[3:])
    q4 = {"all": opt("Q4", cx.U), "by_channel": {ch: opt("Q4", [r for r in kept if r["channel"] == ch])
                                                for ch in sorted({r["channel"] for r in kept})}}
    seen = [r for r in cx.U if r["answers"].get("Q15") and "본 적 없음" not in r["answers"]["Q15"]]
    unseen = [r for r in cx.U if r["answers"].get("Q15") and "본 적 없음" in r["answers"]["Q15"]]
    gap_a = rate(seen, _reached("Q1"), lambda r: INSTAX in cx.q1(r))
    gap_b = rate(unseen, _reached("Q1"), lambda r: INSTAX in cx.q1(r))
    dc = diff_ci(gap_b["num"], gap_b["den"], gap_a["num"], gap_a["den"])
    gap = {"seen": gap_a, "unseen": gap_b, "diff": dc[0] if dc else None, "lo": dc[1] if dc else None,
           "hi": dc[2] if dc else None, "note": "상관으로만 봄"}
    mp = box_map(cx, kept, seed, interest)
    seg_tp = {}
    for t in mp["targets"]:
        rows = [r for r in kept if box_of(r["answers"]) == t]
        seg_tp[t] = opt("Q9", rows)
    box_branch = {t: {qid: opt(qid, [r for r in kept if box_of(r["answers"]) == t]) for qid in ("N2", "N1")}
                  for t in mp["targets"]}
    branch = {qid: opt(qid, kept) for qid in ("N1", "N2", "A1", "A2", "I1", "P1", "P2", "F1") if qid in qs}
    # 날짜별 누적(비노출 상기율), 날짜별 응답 수, 버전 표시
    days = sorted({r["date"] for r in kept})
    trend = []
    for d in days:
        upto = [r for r in cx.U if r["date"] <= d]
        rc = rate(upto, _reached("Q1"), lambda r: INSTAX in cx.q1(r))
        trend.append({"date": d, "recall": {k: rc[k] for k in ("num", "den", "p", "lo", "hi")},
                      "n_day": sum(1 for r in kept if r["date"] == d), "n_u_day": sum(1 for r in cx.U if r["date"] == d)})
    stages = by_group(cx.U, lambda r: r.get("stage") or "기준선", lambda rows: rate(rows, _reached("Q1"), lambda r: INSTAX in cx.q1(r)))
    # 비교 문장
    comps = []
    if cx.E and cx.U:
        comps.append(compare("인스탁스 최초 상기율", "노출 접점", metrics_e["recall"], "외부 모집(비노출)", metrics["recall"]))
    for b in mp["boxes"]:
        if b["n_u"]:
            comps.append(compare("인스탁스 최초 상기율", f"{b['state']} × {b['purpose']} 상자", b["recall"], "비노출 전체", mp["overall"]))
    m = {"study_id": study_id, "until": until, "virtual": any(r.get("virtual") for r in resps),
         "counts": {"total": len(resps), "kept": len(kept), "excluded": len(out), "under14": len(under),
                    "excluded_by": dict(Counter(r["excluded"] for r in out)),
                    "by_channel": dict(Counter(r["channel"] for r in kept)), "unexposed": len(cx.U), "exposed": len(cx.E),
                    "excluded_ids": {k: [r["resp_id"] for r in out if r["excluded"] == k] for k in sorted({r["excluded"] for r in out})},
                    "under14_ids": [r["resp_id"] for r in under]},
         "metrics": metrics, "metrics_exposed": metrics_e, "by_channel": by_ch, "funnel": funnel, "q4": q4, "gap": gap,
         "u_ids": [r["resp_id"] for r in cx.U], "aware_share": (len([r for r in cx.U if "Q1" in r["answers"]]) / len(cx.U)) if cx.U else None, "map": mp, "segment_touchpoints": seg_tp, "values": opt("Q12", kept), "touchpoints": opt("Q9", kept),
         "exposure": opt("Q15", cx.U), "branch": branch, "box_branch": box_branch, "trend": trend, "stages": stages,
         "versions": [{"version": v["version"], "published_at": v["published_at"], "note": v["note"]} for v in versions],
         "clusters": clus["summary"], "comparisons": comps, "quality": quality(kept, latest_q),
         "brand_dict_version": bd.version, "basis": "응답자 기준(가중치 없음)", "reference_conflicts": []}
    from axagent.study import reference as R

    m["reference_conflicts"] = R.conflicts(m)
    from axagent.study import sales as SL

    m["sales_data"] = SL.summary(cfg) if cfg.get("sales_link") else None
    m["sales_causes"] = sales_causes(kept, latest_q, cfg, m["sales_data"])
    prev = None
    week = max([r.get("week", 1) for r in kept] or [1])
    if week > 1:
        prev = ss.get_art(study_id, f"agg:w{week - 1}")
    m["_llm"] = llm
    m["_snapshot"] = ss.get_art(study_id, "ai_snapshot")
    W, N = warnings_and_clues(cx, m, versions, cfg, prev)
    m.pop("_llm", None)
    m.pop("_snapshot", None)
    m["_texts"] = {r["resp_id"]: r["answers"].get("Q11", "") for r in kept if (r["answers"].get("Q11") or "").strip()}
    m["warnings"], m["clues"] = W, N
    m["week"] = week
    m["stage"] = stage
    if store_result:
        ss.put(study_id, f"agg:w{week}", m, by="코드", now=now)
        ss.put(study_id, "cluster_labels", clus["store"], by="코드", now=now)
    return m


# --------------------------------------------------------------------------- 영업 연결(C-추가2, C-추가9 6장)
def sales_causes(kept: list[dict], questions: list[dict], cfg: dict, sales: dict | None = None) -> dict:
    """필름 살 때 망설이는 이유(A2)와 안 쓰게 된 이유(I1)를 원인 코드(보기와 1대1)로 바꾸고, 개인 고객 액션 중 원인 코드가 맞는 것을
    영업 실행안 후보로. 순위: 판매 자료가 없으면 원인 응답 비율의 구간 하한 ÷ 액션 단위 비용, 판매 자료(가상)를 켜면 기존 처방 순위 공식 자리
    (기대 효과 = 응답 비율 × 1,000명 × 구매 전환율 × 객단가, × 성공 가능성 ÷ 비용)."""
    import csv

    from axagent.refdata import load_refdata

    by = {q["qid"]: q for q in questions}
    codes: dict[str, dict] = {}
    asked = []
    for qid in ("A2", "I1"):
        q = by.get(qid)
        if not q or not q.get("option_codes"):
            continue
        for r in kept:
            v = r["answers"].get(qid)
            if v in (None, ""):
                continue
            asked.append(r)
            c = q["option_codes"].get(v)
            if c:
                d = codes.setdefault(c, {"code": c, "option": v, "ids": [], "from": set()})
                d["ids"].append(r["resp_id"])
                d["from"].add(qid)
    den = len({r["resp_id"] for r in asked})
    ref = load_refdata()
    names = {c.code_id: c.name for c in ref.cause_codes}
    rows = []
    for c, d in sorted(codes.items()):
        rt = Rate(len(d["ids"]), den).as_dict()
        rows.append({"code": c, "name": names.get(c, c), "option": d["option"], "from": sorted(d["from"]), **rt, "ids": d["ids"]})
    rows.sort(key=lambda x: -(x["p"] or 0))
    acts = list(csv.DictReader((A.ROOT / "docs" / "assets" / "actions.csv").open(encoding="utf-8-sig")))
    cands = []
    aov = (sales or {}).get("aov")
    conv = (sales or {}).get("conv")
    for r in rows:
        for a in acts:
            if "개인 고객" not in a["대상 고객 유형"] or r["code"] not in a["적용 원인 코드"].split(";"):
                continue
            cost = float(a["단위 비용"] or 0) or 1.0
            if aov and conv:
                effect = (r["p"] or 0) * 1000 * conv * aov
                score, basis = effect * 0.3 / (cost * 1000), "판매 자료(가상) 기준 기대 효과 × 성공 가능성 ÷ 비용"
            else:
                effect, score, basis = None, (r["lo"] or 0) / cost, "원인 응답 비율 구간 하한 ÷ 단위 비용"
            cands.append({"action": a["액션 ID"], "name": a["이름"], "code": r["code"], "cause": r["name"], "unit_cost": cost,
                          "rate": {k: r[k] for k in ("num", "den", "p", "lo", "hi")}, "effect_per_1000": effect, "score": score,
                          "basis": basis, "ids": r["ids"][:20], "kpi": a["성과 지표"]})
    cands.sort(key=lambda x: (-x["score"], x["action"]))
    seen, uniq = set(), []
    for c in cands:                         # 같은 액션은 가장 높은 순위의 원인으로 한 번만
        if c["action"] not in seen:
            seen.add(c["action"])
            uniq.append(c)
    return {"den": den, "causes": rows, "candidates": uniq[:8], "basis": uniq[0]["basis"] if uniq else ""}
