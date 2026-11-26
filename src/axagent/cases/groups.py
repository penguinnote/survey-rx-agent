"""묶음 만들기 (8부 공통 단위, 11/22 16부에 원인 단위로 바꿈). 모델은 부르지 않는다.

- 대상: 분석 표에서 매출 지표가 하락 기준 이상 떨어진 거래처(개인 고객 제외). 오케스트레이터 앞이라 처방 대상 후보다.
- 묶음: 주요 원인 코드(원인 단위). 주요 원인 코드는 그 거래처의 원인 코딩 글에서 가장 많이 나온 코드(C99 제외, 같으면 코드 순).
  글이 없으면 '원인 미확인'(조사하지 않음). 고객 유형이 여럿이면 묶음 안에 유형별 거래처 수를 적고, 사례 조사에는 가장 많은
  유형을 '고객 관계'로 넘긴다. 고객 정보에 지역이 매핑되어 있으면 (지역 × 주요 원인 코드) 묶음도 참고로 만든다.
  (8부에는 고객 유형 × 원인이었는데, 시연 데이터처럼 떨어진 거래처가 적고 원인이 제각각이면 최소 3곳 기준으로 모두 '기타'가 되어
  돌파구가 비었다. 다른 회사가 같은 위기를 어떻게 넘겼는지는 거래처 수와 무관해 원인 단위로 바꿈)
- 거래처가 '사례 묶음 최소 거래처'(기본 1)보다 적은 묶음은 같은 단위의 '기타'로 합친다.
- 숫자(코드 계산): 거래처 수, 매출 변화율(분석 표의 계절 보정 변화율 평균), 주문 빈도 변화(최근 3개월 ÷ 그 앞 3개월 주문 수 - 1),
  남은 기회 금액(월: 그 앞 3개월 월평균 매출 - 최근 3개월 월평균, 양수만 더함. 주문 금액이 없으면 셀 수 없음).
- 조사 대상: 매출 변화율이 '사례 조사 묶음 하락 기준' 이하인 원인 묶음, 남은 기회 금액이 큰 순으로 '사례 조사 묶음 상한'(기본 8)까지.
"""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

from axagent.analysis import risk as rk

PERSONAL = "개인 고객"
OTHER = "기타"
NO_CAUSE = "원인 미확인"
NO_DECLINE = "지금 하락 중인 거래처 없음"
CAUSE_UNIT, REGION_UNIT = "원인", "지역"
NO_AMOUNT = "금액 없음(출력 매수 기준)"   # 19부: 주문 금액이 없는 거래처(기기 출력 매수만 있는 키오스크와 사진관)
TYPE_UNIT = "고객 유형"           # 8부 단위(지난 실행 결과를 읽을 때만)


@dataclass
class Group:
    gid: str
    unit: str                     # 원인 | 지역 (8부 결과는 고객 유형)
    key: str                      # 사람이 읽는 묶음 이름 (예: 'C10 소모품 공급 지연')
    customer_type: str            # 묶음에서 가장 많은 고객 유형(사례 조사의 고객 관계). 지역 단위면 ''
    region: str
    cause: str                    # 원인 코드 또는 '원인 미확인' / '기타'
    cause_name: str
    members: list[str]
    n: int = 0
    sales_change: float | None = None
    freq_change: float | None = None
    opportunity: float | None = None   # 원/월
    months: str = ""                   # 비교 기간 설명
    investigate: bool = False
    why: str = ""
    member_causes: dict[str, str] = field(default_factory=dict)
    types: dict[str, int] = field(default_factory=dict)   # 고객 유형별 거래처 수(원인 단위)
    breakdown: list[dict] = field(default_factory=list)    # 세부 표: 고객 유형별·지역별 거래처 수와 매출 변화율(16부)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def main_causes(cause_results: list[dict]) -> dict[str, str]:
    """거래처마다 주요 원인 코드(한 번에 셈, 12부). 없는 거래처는 사전에 없음(main_cause가 '원인 미확인')."""
    cnt: dict[str, Counter] = defaultdict(Counter)
    for x in cause_results or []:
        if not x.get("customer_code") or x.get("kind") not in ("자유응답", "영업 메모"):
            continue
        for h in x.get("codes") or []:
            if h.get("code") and h["code"] != "C99":
                cnt[str(x["customer_code"])][h["code"]] += 1
    out = {}
    for code, c in cnt.items():
        best = max(c.values())
        out[code] = sorted(k for k, n in c.items() if n == best)[0]
    return out


def main_cause(code: str, cause_results: list[dict], table: dict[str, str] | None = None) -> str:
    t = table if table is not None else main_causes(cause_results)
    return t.get(code, NO_CAUSE)


def _gid(unit: str, key: str) -> str:
    return "G-" + hashlib.sha1(f"{unit}|{key}".encode()).hexdigest()[:6]


def _window_metrics(sales: rk.Sales, members: list[str], t: date | None) -> tuple[float | None, float | None, str]:
    """주문 빈도 변화와 남은 기회 금액(월). t는 학습 자료 마지막 달의 다음 달 1일."""
    if t is None or not members:
        return None, None, ""
    tm = rk.month(t)
    last3, prev3 = rk.months_range(rk.shift(tm, -3), 3), rk.months_range(rk.shift(tm, -6), 3)
    n_last = sum(1 for c in members for d in sales.days.get(c) or [] if rk.month(d) in last3)
    n_prev = sum(1 for c in members for d in sales.days.get(c) or [] if rk.month(d) in prev3)
    freq = (n_last / n_prev - 1) if n_prev else None
    opp = 0.0
    for c in members:
        gap = (sales.value_in(c, prev3) - sales.value_in(c, last3)) / 3
        if gap > 0:
            opp += gap
    return freq, opp, f"{prev3[0]}~{prev3[-1]} 대비 {last3[0]}~{last3[-1]}"


def build_groups(rows: list[dict], cause_results: list[dict], customers: list[dict], orders: list[dict], *,
                 drop: float, codebook: dict[str, str], min_size: int = 3, cap: int = 8,
                 group_drop: float | None = None) -> dict[str, Any]:
    """묶음과 조사 대상. rows는 분석 표(blindspots, dict). orders는 학습 기간 주문(train:orders)."""
    group_drop = drop if group_drop is None else group_drop
    fell = [r for r in rows if r.get("metric_change") is not None and r["metric_change"] <= -drop
            and r.get("customer_type") != PERSONAL]
    region_of = {str(c.get("customer_code")): str(c.get("region") or "").strip() for c in customers or []}
    has_amount = any(o.get("amount") not in (None, "") for o in orders or [])
    sales = rk.sales_data([o for o in orders or [] if o.get("amount") not in (None, "")]) if has_amount else rk.Sales()
    t = None
    if sales.last_month:
        nxt = rk.shift(sales.last_month, 1)
        t = date(int(nxt[:4]), int(nxt[5:7]), 1)
    mc = main_causes(cause_results)
    causes = {r["code"]: mc.get(r["code"], NO_CAUSE) for r in fell}
    change = {r["code"]: float(r["metric_change"]) for r in fell}

    ctype = {r["code"]: r.get("customer_type") or "" for r in fell}

    def make(unit: str, buckets: dict[tuple[str, str], list[str]]) -> list[Group]:
        out, rest = [], []
        for (a, cause), mem in sorted(buckets.items()):
            if len(mem) < min_size:
                rest += mem
                continue
            out.append((a, cause, sorted(mem)))
        if rest:
            out.append((OTHER, OTHER, sorted(rest)))
        groups = []
        for a, cause, mem in out:
            cname = codebook.get(cause, cause) if cause not in (OTHER, NO_CAUSE) else cause
            if cause == OTHER:
                key = f"{OTHER}(거래처 {min_size}곳 미만 묶음)"
            elif unit == CAUSE_UNIT:
                key = cause if cause == NO_CAUSE else f"{cause} {cname}"
            else:
                key = f"{a} · {cause} {cname}".replace(f"{cause} {cause}", cause)
            types = dict(sorted(Counter(ctype[c] for c in mem).items(), key=lambda kv: (-kv[1], kv[0])))
            main_type = next(iter(types), "") if unit == CAUSE_UNIT and cause != OTHER else ""
            g = Group(gid=_gid(unit, key), unit=unit, key=key, customer_type=main_type,
                      region=a if unit == REGION_UNIT and a != OTHER else "", cause=cause, cause_name=cname, members=mem,
                      n=len(mem), member_causes={c: causes[c] for c in mem}, types=types)
            g.sales_change = sum(change[c] for c in mem) / len(mem)
            for label, key_of in (("고객 유형", lambda c: ctype[c] or "(유형 없음)"),
                                  ("지역", lambda c: (region_of.get(c) or "").split()[0] if region_of.get(c) else "(지역 없음)")):
                by: dict[str, list[str]] = defaultdict(list)
                for c in mem:
                    by[key_of(c)].append(c)
                for name, cs in sorted(by.items(), key=lambda kv: (-len(kv[1]), kv[0])):
                    g.breakdown.append({"단위": label, "값": name, "거래처": len(cs),
                                        "매출 변화율": round(sum(change[c] for c in cs) / len(cs), 4)})
            g.freq_change, g.opportunity, g.months = _window_metrics(sales, mem, t)
            if not has_amount:
                g.opportunity = None
            groups.append(g)
        return groups

    by_cause: dict[tuple[str, str], list[str]] = defaultdict(list)
    for r in fell:
        by_cause[("", causes[r["code"]])].append(r["code"])
    groups = make(CAUSE_UNIT, by_cause)
    mapped = [c for c in change if region_of.get(c)]
    if fell and len(mapped) >= max(min_size, len(fell) // 2):
        by_region: dict[tuple[str, str], list[str]] = defaultdict(list)
        for c in mapped:
            by_region[(region_of[c].split()[0], causes[c])].append(c)
        groups += make(REGION_UNIT, by_region)
    cand = [g for g in groups if g.unit == CAUSE_UNIT and g.cause not in (OTHER, NO_CAUSE) and g.sales_change is not None
            and g.sales_change <= -group_drop]
    cand.sort(key=lambda g: (-(g.opportunity or 0.0), -g.n, g.key))
    chosen = {g.gid for g in cand[:cap]}
    for g in groups:
        g.investigate = g.gid in chosen
        if g.investigate:
            g.why = f"매출 변화율 {g.sales_change * 100:+.0f}%로 묶음 하락 기준(-{group_drop * 100:.0f}%) 이하"
        elif g.cause == OTHER:
            g.why = "작은 묶음을 합친 '기타'라 조사하지 않음"
        elif g.cause == NO_CAUSE:
            g.why = "원인 코드가 붙은 글이 없어 같은 위기의 사례를 찾을 수 없음"
        elif g.unit == REGION_UNIT:
            g.why = "지역 단위 묶음은 참고로만 보임(조사는 원인 단위)"
        elif g.gid not in chosen and g in cand:
            g.why = f"조사 상한({cap}개) 밖"
        else:
            g.why = "묶음 하락 기준보다 덜 떨어짐"
    return {"groups": [g.to_json() for g in groups], "declining": len(fell), "min_size": min_size, "cap": cap,
            "drop": drop, "group_drop": group_drop, "has_amount": has_amount,
            "investigate": [g.gid for g in groups if g.investigate]}


def amount_view(get: Any, g: dict) -> dict[str, Any]:
    """19부: 묶음 남은 기회를 금액으로 셀 수 있는지. 주문 금액이 없는 거래처(기기 출력 매수만 있는 키오스크와 사진관)는 0원이
    아니라 셀 수 없는 것이라, 그 거래처의 출력 매수 차이(최근 3개월 월평균 − 그 앞 3개월 월평균)를 함께 준다. get은 산출물 읽기
    (저장된 실행에도 그대로 쓴다: 고정본을 다시 만들지 않고 화면에서 셈)."""
    import re

    members = [str(c) for c in g.get("members") or []]
    with_amount = {str(o.get("customer_code")) for o in get("train:orders") or [] if o.get("amount") not in (None, "")}
    no_amount = [c for c in members if c not in with_amount]
    out: dict[str, Any] = {"no_amount": no_amount, "all_no_amount": bool(members) and len(no_amount) == len(members),
                           "prints_prev": None, "prints_last": None, "prints_gap": None}
    m = re.match(r"(\d{4}-\d{2})~\d{4}-\d{2} 대비 (\d{4}-\d{2})~\d{4}-\d{2}", g.get("months") or "")
    if not no_amount or not m:
        return out
    prev3, last3 = rk.months_range(m.group(1), 3), rk.months_range(m.group(2), 3)
    link = {str(r["device_id"]): str(r["customer_code"]) for r in get("table:device_links") or []
            if r.get("device_id") and r.get("customer_code")}
    want, tot, seen = set(no_amount), {"prev": 0.0, "last": 0.0}, False
    for r in get("train:devices") or get("table:devices") or []:
        code = str(r.get("customer_code") or link.get(str(r.get("device_id"))) or "")
        mon = str(r.get("period") or "")[:7]
        try:
            q = float(r.get("prints"))
        except (TypeError, ValueError):
            continue
        if code in want and mon in prev3 + last3:
            seen = True
            tot["prev" if mon in prev3 else "last"] += q
    if seen:
        out["prints_prev"], out["prints_last"] = tot["prev"] / 3, tot["last"] / 3
        out["prints_gap"] = out["prints_last"] - out["prints_prev"]
    return out


def amount_text(av: dict[str, Any], *, short: bool = False) -> str:
    """금액이 없는 거래처의 표시 글. 'NO_AMOUNT · 출력 -650매/월'(short면 '출력 -650매/월'만)."""
    gap = av.get("prints_gap")
    prints = "" if gap is None else f"출력 {gap:+,.0f}매/월"
    if short:
        return prints or NO_AMOUNT
    return NO_AMOUNT + (f" · {prints}" if prints else "")
