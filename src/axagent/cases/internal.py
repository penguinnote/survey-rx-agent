"""회사 안의 회복 사례 (8부 방안 2). 숫자는 모두 코드가 센다. AI는 코드가 낸 사실 목록만 받아 한 줄을 쓰고, 한 줄 속 숫자가
사실 목록에 없으면 코드가 막는다.

- 하락 사건: 과거(학습 기간) 분기 경계 t마다 [t-3개월, t)와 [t, t+3개월)을 같은 시기 같은 유형 흐름을 빼고 비교해
  '매출 지표 하락 기준'(기본 10%) 이상 떨어진 거래처(정답 정의와 같은 risk.drop_labels). 거래처마다 가장 이른 사건 하나.
- 회복: 하락 뒤 '회복 확인 분기 수'(기본 2) 안의 어느 분기 월평균이 하락 전 월평균의 '회복 기준 비율'(기본 90%) 이상.
  뒤 기간 자료가 모자라면 그 사건은 뺀다(관찰 기간 부족).
- 비교 거래처: 하락 전 매출 규모 구간(3분위)과 하락 폭 구간(-10~-30%, -30~-60%, -60% 아래)이 묶음의 대표 구간과 같은 사건 중
  (11/22 16부) 1단계 같은 고객 유형(묶음 안 유형들)이면서 같은 원인 코드 → 5곳 미만이면 2단계 같은 원인 코드만(유형을 넓힘) →
  그래도 5곳 미만이면 3단계 같은 고객 유형만(원인을 넓힘). 넓힌 단계를 결과(basis, step)에 남겨 화면에 보인다. 3단계도 5곳 미만이면
  '비슷한 사례 부족'.
- 변화 찾기: 하락 뒤 기간(회복 확인 기간)을 하락 전과 비교해 거래처마다 변화가 있었는지 본다(주문 빈도 회복, 주문당 금액 증가,
  품목 가짓수 증가, 설문 점수 상승, 현장 기록 있음). 회복한 곳과 못 한 곳의 비율 차이가 큰 순으로 3개까지.
- 항상 '함께 나타난 변화이며 원인이라고 단정하지 않음'을 붙인다.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Any

from axagent.analysis import risk as rk

CAVEAT = "함께 나타난 변화이며 원인이라고 단정하지 않음"
FEW = "비슷한 사례 부족"
MIN_COMPARABLE = 5
BANDS = ((-0.3, "-10~-30%"), (-0.6, "-30~-60%"), (-9.0, "-60% 아래"))
FIELD_SOURCE = "현장 기록"


@dataclass
class Event:
    code: str
    ctype: str
    t: date
    pre: float          # 하락 전 월평균
    change: float       # 시장 흐름을 뺀 변화율
    recovered: bool
    tercile: int = 0
    band: str = ""
    cause: str = ""


def band_of(change: float) -> str:
    for lo, name in BANDS:
        if change > lo:
            return name
    return BANDS[-1][1]


def _months_between(a: str, b: str) -> int:
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def drop_events(sales: rk.Sales, codes: list[str], types: dict[str, str], *, drop: float, quarters: int = 2,
                ratio: float = 0.9, before: date | None = None) -> tuple[list[Event], dict[str, int]]:
    """거래처마다 가장 이른 하락 사건과 회복 여부. before를 주면 회복 확인 기간까지 before 앞에 끝나는 사건만."""
    if not sales.last_month:
        return [], {"events": 0, "no_followup": 0}
    first = min(min(m) for c in codes if (m := sales.monthly.get(c))) if codes else sales.last_month
    last = rk.month(before) if before else rk.shift(sales.last_month, 1)       # 이 달 앞까지 씀
    follow = 3 * quarters
    seen: set[str] = set()
    events: list[Event] = []
    skipped = 0
    t_m = rk.shift(first, 3)
    while _months_between(t_m, last) >= 3:
        t = date(int(t_m[:4]), int(t_m[5:7]), 1)
        lab = rk.drop_labels(sales, [c for c in codes if c not in seen], types, t, 3, drop,
                             end_month=rk.shift(t_m, 2))
        for c, fell in sorted(lab["labels"].items()):
            if not fell:
                continue
            seen.add(c)
            if _months_between(t_m, last) < 3 + follow:
                skipped += 1
                continue
            pre = sales.value_in(c, lab["base_months"]) / 3
            rec = any(sales.value_in(c, rk.months_range(rk.shift(t_m, 3 + 3 * q), 3)) / 3 >= ratio * pre
                      for q in range(quarters))
            events.append(Event(c, types.get(c, ""), t, pre, lab["changes"][c], rec))
        t_m = rk.shift(t_m, 3)
    by_type: dict[str, list[Event]] = defaultdict(list)
    for e in events:
        by_type[e.ctype].append(e)
    for evs in by_type.values():
        pres = sorted(e.pre for e in evs)
        cuts = (pres[len(pres) // 3], pres[2 * len(pres) // 3]) if len(pres) >= 3 else (pres[0], pres[-1]) if pres else (0, 0)
        for e in evs:
            e.tercile = 0 if e.pre < cuts[0] else 1 if e.pre < cuts[1] else 2
            e.band = band_of(e.change)
    return events, {"events": len(events), "no_followup": skipped}


def _orders_by(orders: list[dict]) -> dict[str, list[tuple[date, str, float]]]:
    out: dict[str, list] = defaultdict(list)
    for o in orders or []:
        d = rk.to_day(o.get("order_date"))
        if not o.get("customer_code") or d is None:
            continue
        try:
            amt = float(o.get("amount")) if o.get("amount") not in (None, "") else float(o.get("quantity") or 0)
        except (TypeError, ValueError):
            amt = 0.0
        out[str(o["customer_code"])].append((d, str(o.get("item") or ""), amt))
    return out


def _scores_by(responses: list[dict]) -> dict[str, list[tuple[date, float]]]:
    out: dict[str, list] = defaultdict(list)
    for r in responses or []:
        d = rk.to_day(r.get("responded_at"))
        a = str(r.get("answer") or "").strip()
        if d is None or not r.get("customer_code") or not re.fullmatch(r"\d{1,2}", a):
            continue
        out[str(r["customer_code"])].append((d, float(a)))
    return out


def _window(xs, lo: date, hi: date):
    return [x for x in xs if lo <= x[0] < hi]


def _add(t: date, months: int) -> date:
    m = rk.shift(rk.month(t), months)
    return date(int(m[:4]), int(m[5:7]), 1)


FEATURES = ("주문 빈도가 하락 전의 90% 이상으로 돌아옴", "주문당 금액이 5% 이상 늘어남", "주문 품목 가짓수가 늘어남",
            "설문 점수가 올라감", "현장 기록(우리가 실제로 한 일)이 있음")


def event_features(e: Event, orders: dict, scores: dict, field_codes: set[str], quarters: int) -> dict[str, bool | None]:
    pre_lo, pre_hi = _add(e.t, -3), e.t
    post_lo, post_hi = _add(e.t, 3), _add(e.t, 3 + 3 * quarters)
    pre_o, post_o = _window(orders.get(e.code, []), pre_lo, pre_hi), _window(orders.get(e.code, []), post_lo, post_hi)
    f: dict[str, bool | None] = {k: None for k in FEATURES}
    if pre_o:
        pre_rate, post_rate = len(pre_o) / 3, len(post_o) / (3 * quarters)
        f[FEATURES[0]] = post_rate >= 0.9 * pre_rate
        if post_o:
            aov_pre = sum(x[2] for x in pre_o) / len(pre_o)
            aov_post = sum(x[2] for x in post_o) / len(post_o)
            f[FEATURES[1]] = aov_pre > 0 and aov_post >= 1.05 * aov_pre
            items_pre = {x[1] for x in pre_o if x[1]}
            items_post = {x[1] for x in post_o if x[1]}
            f[FEATURES[2]] = bool(items_pre) and len(items_post) > len(items_pre)
    s_pre = [x[1] for x in _window(scores.get(e.code, []), _add(e.t, -6), pre_hi)]
    s_post = [x[1] for x in _window(scores.get(e.code, []), e.t, post_hi)]
    if s_pre and s_post:
        f[FEATURES[3]] = statistics.mean(s_post) > statistics.mean(s_pre)
    f[FEATURES[4]] = e.code in field_codes if field_codes else None
    return f


def compare(events: list[Event], orders: list[dict], responses: list[dict], *, field_codes: set[str] = frozenset(),
            quarters: int = 2, top: int = 3) -> dict[str, Any]:
    """회복한 곳과 못 한 곳의 변화 비율 차이. 사실 목록(facts)은 모두 코드가 센 숫자다."""
    ob, sb = _orders_by(orders), _scores_by(responses)
    feats = {e.code: event_features(e, ob, sb, set(field_codes), quarters) for e in events}
    rec = [e for e in events if e.recovered]
    nor = [e for e in events if not e.recovered]
    facts = []
    for k in FEATURES:
        r_have = [e for e in rec if feats[e.code][k] is not None]
        n_have = [e for e in nor if feats[e.code][k] is not None]
        if not r_have or not n_have:
            continue
        r_yes = sum(1 for e in r_have if feats[e.code][k])
        n_yes = sum(1 for e in n_have if feats[e.code][k])
        diff = r_yes / len(r_have) - n_yes / len(n_have)
        facts.append({"change": k, "recovered": [r_yes, len(r_have)], "not_recovered": [n_yes, len(n_have)],
                      "diff": round(diff, 3), "source": FIELD_SOURCE if k == FEATURES[4] else "주문·설문 기록"})
    facts.sort(key=lambda f: (-abs(f["diff"]), f["change"]))
    return {"facts": [f for f in facts if f["diff"] != 0][:top], "recovered": sorted(e.code for e in rec),
            "not_recovered": sorted(e.code for e in nor), "features": feats}


def for_group(group: dict, events: list[Event], orders: list[dict], responses: list[dict], *,
              sales: rk.Sales, t: date | None, causes: dict[str, str], field_codes: set[str] = frozenset(),
              quarters: int = 2) -> dict[str, Any]:
    """묶음 하나의 회사 안 사례. 묶음 대표 구간(규모 3분위, 하락 폭)과 같은 과거 사건끼리 비교한다."""
    members = set(group["members"])
    ctypes = set(group.get("types") or {}) or {group.get("customer_type") or ""}
    everyone = [e for e in events if e.code not in members]
    for e in everyone:
        e.cause = causes.get(e.code, "")
    pool = [e for e in everyone if e.ctype in ctypes]                 # 규모 3분위는 묶음 유형들의 사건으로 자른다
    base = pool or everyone
    if t is not None and base:
        tm = rk.month(t)
        prev3 = rk.months_range(rk.shift(tm, -6), 3)
        pres = sorted(e.pre for e in base)
        cuts = (pres[len(pres) // 3], pres[2 * len(pres) // 3]) if len(pres) >= 3 else (pres[0], pres[-1])
        terc = Counter(0 if (v := sales.value_in(c, prev3) / 3) < cuts[0] else 1 if v < cuts[1] else 2
                       for c in group["members"])
        tercile = terc.most_common(1)[0][0] if terc else 1
    else:
        tercile = 1
    band = band_of(group.get("sales_change") or -0.2)
    like = [e for e in everyone if e.tercile == tercile and e.band == band]
    cause = group.get("cause")
    ladder = [("같은 고객 유형·같은 원인", [e for e in like if e.ctype in ctypes and e.cause and e.cause == cause]),
              ("같은 원인(고객 유형을 넓힘)", [e for e in like if e.cause and e.cause == cause]),
              ("같은 고객 유형(원인을 넓힘)", [e for e in like if e.ctype in ctypes])]
    step, (basis, use) = next(((i, x) for i, x in enumerate(ladder, start=1) if len(x[1]) >= MIN_COMPARABLE),
                              (3, ladder[2]))
    out = {"gid": group["gid"], "tercile": ["하위", "중간", "상위"][tercile], "band": band, "basis": basis, "step": step,
           "steps": [{"basis": b, "n": len(xs)} for b, xs in ladder], "comparable": len(use), "caveat": CAVEAT}
    if len(use) < MIN_COMPARABLE:
        out.update(status=FEW, facts=[], recovered=[], not_recovered=[])
        return out
    cmp = compare(use, orders, responses, field_codes=field_codes, quarters=quarters)
    out.update(status="있음" if cmp["facts"] else "뚜렷한 차이 없음", facts=cmp["facts"], recovered=cmp["recovered"],
               not_recovered=cmp["not_recovered"])
    return out


# --------------------------------------------------------------------------- 한 줄과 숫자 검사


def allowed_numbers(facts: list[dict]) -> set[str]:
    out: set[str] = set()
    for f in facts:
        out |= set(re.findall(r"\d+(?:\.\d+)?", f.get("change") or ""))      # 변화 이름 속 숫자(예 '90% 이상')
        for k in ("recovered", "not_recovered"):
            a, b = f[k]
            out |= {str(a), str(b), str(round(100 * a / b)) if b else "0"}
    return out


def numbers_ok(line: str, facts: list[dict]) -> tuple[bool, list[str]]:
    """한 줄 속 숫자가 모두 사실 목록의 숫자인가. 밖의 숫자를 돌려준다."""
    allowed = allowed_numbers(facts)
    bad = [n for n in re.findall(r"\d+(?:\.\d+)?", line or "") if n not in allowed]
    return not bad, bad


def template_line(facts: list[dict]) -> str:
    """가상 모드에서 쓰는 코드 한 줄(모델을 부르지 않음)."""
    if not facts:
        return ""
    f = facts[0]
    return f"회복한 {f['recovered'][1]}곳 중 {f['recovered'][0]}곳에서 '{f['change']}'"


def facts_text(facts: list[dict]) -> str:
    return "\n".join(f"- {f['change']}: 회복 {f['recovered'][1]}곳 중 {f['recovered'][0]}곳, 회복 못 함 "
                     f"{f['not_recovered'][1]}곳 중 {f['not_recovered'][0]}곳" for f in facts)
