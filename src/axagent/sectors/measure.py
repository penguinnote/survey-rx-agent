"""변화율 한 곳 (11/23 25부 A). 지도, 목록, 거래처 상세, 기여도, 숨은 문제 신호, 화면 머리 문구가 모두 이 함수를 쓴다.

- 기간 N개월 변화(앞 기간 대비) = 최근 N개월 합 ÷ 그 앞 N개월 합 − 1.
- 작년 같은 기간 대비 = 최근 N개월 합 ÷ 작년 같은 N개월 합 − 1.
- 거래처는 월 값(없는 달은 0), 업종·섹터·전체는 지수 수준에 같은 식을 쓴다. 업종 흐름 뺀 변화 = 거래처 변화 − 업종 변화(같은 기간, 같은 기준).
- 평소 흔들림: 지난 12개월(고른 기간 앞) 업종 흐름 뺀 월 변화의 표준편차. 업종 흐름 뺀 변화가 −(배수 × 흔들림)보다 낮을 때만 '벗어난 하락'.
  매출이 있는 달이 적거나 연 매출이 작으면 '표본 적음'.
"""

from __future__ import annotations

import math
from typing import Any

PREV, YOY = "앞 기간 대비", "작년 같은 기간 대비"
BASES = (YOY, PREV)


def shift(m: str, k: int) -> str:
    y, mm = int(m[:4]), int(m[5:7]) + k
    while mm <= 0:
        y, mm = y - 1, mm + 12
    while mm > 12:
        y, mm = y + 1, mm - 12
    return f"{y:04d}-{mm:02d}"


def default_basis(months: list[str]) -> str:
    """자료가 13개월 이상이면 작년 같은 기간 대비, 아니면 앞 기간 대비."""
    return YOY if len(months) >= 13 else PREV


def periods(months: list[str], n: int, basis: str) -> tuple[list[str], list[str]] | None:
    """(최근 기간, 비교 기간). 자료 범위를 벗어나면 None."""
    if n <= 0 or len(months) < n:
        return None
    last = months[-n:]
    if basis == YOY:
        prev = [shift(m, -12) for m in last]
    else:
        if len(months) < 2 * n:
            return None
        prev = months[-2 * n:-n]
    if prev[0] < months[0]:
        return None
    return last, prev


def change(series: dict[str, float] | None, months: list[str], n: int, basis: str) -> float | None:
    """기간 변화율. series는 거래처 월 값이나 지수 수준({달: 값}), 없는 달은 0."""
    if not series:
        return None
    pp = periods(months, n, basis)
    if not pp:
        return None
    last, prev = pp
    a = sum(series.get(m, 0.0) or 0.0 for m in last)
    b = sum(series.get(m, 0.0) or 0.0 for m in prev)
    return None if b <= 0 else a / b - 1


def adjusted(acc: float | None, flow: float | None) -> float | None:
    return None if acc is None or flow is None else acc - flow


def label(n: int, basis: str) -> str:
    return f"최근 {n}개월 합, {basis}"


def usual_swing(values: dict[str, float], flow_index: dict[str, float] | None, months: list[str], n: int,
                *, lookback: int = 12) -> tuple[float | None, int]:
    """평소 흔들림(업종 흐름 뺀 월 변화의 표준편차)과 쓴 달 수. 고른 기간(끝 n개월) 앞 lookback개월에서 잰다."""
    end = len(months) - n
    span = months[max(0, end - lookback - 1):end]
    diffs = []
    for p, m in zip(span, span[1:]):
        a0, a1 = values.get(p, 0.0), values.get(m, 0.0)
        if a0 <= 0:
            continue
        r = a1 / a0 - 1
        if flow_index and flow_index.get(p):
            r -= flow_index.get(m, 0.0) / flow_index[p] - 1
        diffs.append(r)
    if len(diffs) < 3:
        return None, len(diffs)
    mu = sum(diffs) / len(diffs)
    return math.sqrt(sum((d - mu) ** 2 for d in diffs) / (len(diffs) - 1)), len(diffs)


def judge(adj: float | None, swing: float | None, *, k: float, small: bool) -> dict[str, Any]:
    """업종 흐름 뺀 변화를 평소 흔들림 범위와 견준다. s = 변화 ÷ (배수 × 흔들림). |s| ≤ 1이면 범위 안(회색)."""
    if small:
        return {"state": "표본 적음", "s": None}
    if adj is None or not swing:
        return {"state": "모름", "s": None}
    s = adj / (k * swing)
    return {"state": "벗어난 하락" if s < -1 else ("벗어난 상승" if s > 1 else "범위 안"), "s": s}


def is_small(values: dict[str, float], months: list[str], *, unit_price: float, min_months: int, min_revenue: float,
             lookback: int = 12) -> bool:
    """지난 lookback개월에 값이 있는 달이 min_months보다 적거나, 금액(기기 업종은 매수 × 단가)이 min_revenue보다 작으면 표본 적음."""
    span = months[-lookback:]
    active = sum(1 for m in span if values.get(m, 0) > 0)
    revenue = sum(values.get(m, 0.0) for m in span) * unit_price
    return active < min_months or revenue < min_revenue


def problem_kind(acc: float | None, flow: float | None, verdict: dict[str, Any], drop: float) -> str:
    """'거래처 문제': 평소 흔들림 밖으로 업종보다 더 떨어짐. '시장 문제': 업종과 함께 떨어졌고 흔들림 범위 안."""
    if verdict.get("state") == "벗어난 하락":
        return "거래처 문제"
    if acc is not None and flow is not None and acc <= -drop and flow <= -drop:
        return "시장 문제"
    return ""


def signal(adj: float | None, verdict: dict[str, Any], full: float) -> float:
    """숨은 문제 신호(0~1): 평소 흔들림 밖 하락일 때만, 업종 흐름 뺀 하락이 full이면 1."""
    if verdict.get("state") != "벗어난 하락" or adj is None or full <= 0:
        return 0.0
    return round(min(1.0, -adj / full), 4)


def sum_contrib(combined: dict[str, Any], months: list[str], n: int, basis: str) -> dict[str, float]:
    """기간 변화(합 정의)를 구성(업종이나 섹터)별 기여로 나눈다. 합 = change(combined['index'], months, n, basis)(정확히).
    지수 I(t) = I(t-1) × (1 + Σ c_i(t))이므로 I(t) = I(첫 달) + Σ_{s≤t} I(s-1)·c_i(s). 최근 기간 합 − 비교 기간 합에서
    첫 달 몫은 지워지고(달 수가 같음), 남은 몫을 구성별로 더해 비교 기간 지수 합으로 나눈다."""
    pp = periods(months, n, basis)
    idx = combined.get("index") or {}
    if not pp:
        return {}
    last, prev = pp
    base = sum(idx.get(m, 0.0) for m in prev)
    if base <= 0:
        return {}
    cum: dict[str, dict[str, float]] = {}
    run: dict[str, float] = {}
    for k, m in enumerate(months):
        if k > 0:
            lvl = idx.get(months[k - 1], 0.0)
            for c, x in (combined.get("contrib", {}).get(m) or {}).items():
                run[c] = run.get(c, 0.0) + lvl * x
        cum[m] = dict(run)
    out: dict[str, float] = {}
    for m in last:
        for c, x in cum.get(m, {}).items():
            out[c] = out.get(c, 0.0) + x
    for m in prev:
        for c, x in cum.get(m, {}).items():
            out[c] = out.get(c, 0.0) - x
    return {c: x / base for c, x in out.items()}
