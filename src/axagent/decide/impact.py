"""사업 효과 (U3). 고객 유형(개인 고객, 기업과 제휴처, 키오스크와 사진관)마다, 그리고 전체를 합쳐 처방을 실행했을 때의
기대 매출과 실제 매출, 목표, 더 영업할 곳을 센다. 전부 코드가 한다(LLM 없음).

단위
- 기본은 월 매출(원). 이익 보기로 바꿀 수 있다. 주문이 있는 유형은 주문 금액, 기기 기록 유형은 출력 매수 × 출력 판매 단가(가정).
- 이익은 수량 × 마진(가정값 표). 처방 효과는 처방 조합(M9)이 센 이익을 그 마진으로 나눠 수량으로 되돌린 뒤 단가나 마진을 곱한다.
- 단가는 주문 자료의 금액 합 ÷ 수량 합. 금액이나 수량이 없으면 가정값 표의 판매 단가를 쓰고 '가정'으로 표시한다.

두 범위 (11/21)
- 처방 대상: 승인된 처방(승인 ② 전이면 제안)을 받는 고객. 거래처는 그 거래처, 개인 고객 발송은 받는 사람(대조군 뺌).
- 전체 고객: 처방 대상 + 나머지 고객. 전체 = 처방 대상 + 나머지가 정확히 맞고, 처방 효과는 처방 대상에서만 생긴다.
  전체 매출 안에서 1%인 효과도 처방 대상 안에서는 크게 보인다.

선 (오늘 = 자료의 마지막 달)
- 실제: 지금까지의 월별 값. 시간 앞당기기(시연)로 만든 오늘 뒤의 값은 '가상 결과 예시'다.
- 조치하지 않으면: 오늘 실제에서 시작해, 최근 '조치하지 않으면 추세 개월 수' 동안 계절 보정한 값의 기울기를 달마다 '감쇠 계수'
  만큼 줄여 이어 그린다(감쇠 추세. 계수 1이면 직선). 계수가 '자동'이면 평가 회차에서 학습 기간만으로 그린 선의 오차가 가장 작은
  감쇠 후보(0.5~0.9)를 쓴다. 추세는 유형 전체로 잡고 처방 대상과 나머지 고객에는 오늘 매출 몫대로 나눈다.
  범위 띠는 직선과 평평한 선(더 떨어지지 않음) 사이에 최근 추세 둘레의 흔들림(80%)을 더한 것. 0 아래로는 안 간다.
- 처방 실행 시 기대: 조치하지 않으면 + 승인된 처방의 기대 효과 × 성공 가능성. 실행 다음 달부터 '처방 효과가 다 들어오는 개월 수'에
  걸쳐 고르게 들어온다. 매출 회복 처방은 떨어진 수량을 넘지 않는다.
- 범위: 낮은 경우는 효과 하한, 높은 경우는 효과 상한(둘 다 성공 가능성을 곱함). 최악은 효과가 없는 '조치하지 않으면'.
  그래서 늘 최악 ≤ 낮은 경우 ≤ 기대 ≤ 높은 경우.
- 처방으로 지키는 매출: 달마다 기대 − 조치하지 않으면(낮은~높은 범위)과 그 누적.
- 목표: 기본값은 처방 실행 시 기대. 영업 팀장이 고친 유형별 월 매출 목표가 있으면 전체 고객 범위는 그 값,
  처방 대상 범위는 그 값에서 나머지 고객의 조치하지 않으면을 뺀 값(처방 대상이 채워야 할 몫).

두 번 세지 않기
- 효과는 고객 단위로 센다. 한 고객에 처방이 여럿이면(액션 둘, 묶음 여럿) 기대 효과가 가장 큰 처방 하나만 센다.
- 고객마다 유형이 하나라 전체는 유형별 합과 정확히 같다.

오늘 뒤 실제 (시연의 시간 앞당기기만, '가상 결과 예시')
- 처방 대상: 기대값 둘레에서 낮은~높은 범위 안으로 흔들린다(범위 반폭의 30~80%, 달마다 위아래가 섞이게).
- 나머지 고객: 조치하지 않으면과 같게 둔다. 그래서 실제와 기대의 차이는 처방 대상에서만 생긴다.
- 실행 여부(followup.execution)도 가상이고, 처방 실행률과 지킨 매출 추정에만 쓴다.

승인 ② 전 실행
- 액션플랜이 아직 없으면 처방 조합에서 고른 처방(제안)으로 계산하고 화면에 '승인 전 제안'이라고 적는다.
"""

from __future__ import annotations

import math
import random
import re
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable

from axagent.decide.prescribe import AI, NEEDS_CHECK, OVER_LIMIT, SEGMENT, SELECTED, Assumptions, margin_item
from axagent.refdata import A, K, RefData

from axagent.refdata import ACCOUNT_TYPES, PERSONAL  # noqa: E402  (고객 유형 설정 파일, 11/21 4부)
from axagent.refdata import CUSTOMER_TYPES as TYPES  # noqa: E402
TOTAL = "전체"
REVENUE, PROFIT = "매출", "이익"
VIEWS = (REVENUE, PROFIT)
TARGETS, ALL = "처방 대상", "전체 고객"
SCOPES = (TARGETS, ALL)
ASSUMED = "가정"
VIRTUAL = "가상 결과 예시"
HORIZON = 12                             # 계산하는 개월 수(화면 기본은 설정값 표의 전망 개월 수)
HORIZONS = (3, 6, 12)
LAG = 1                                  # 실행 다음 달부터 효과
SEASONAL_MIN_MONTHS = 13                 # M3와 같은 기준(13개월 이상이면 전년 같은 달)
PHI_GRID = (0.5, 0.6, 0.7, 0.8, 0.9)        # 감쇠 후보(직선 1.0은 평가 오차 비교용으로만 셈)
BAND_Z = 1.28                            # 조치하지 않으면 범위 띠: 80%
SWING = (0.3, 0.8)                       # 가상 결과: 기대 둘레 흔들림(범위 반폭에 대한 비율)
LINES = ("actual", "baseline", "base_lo", "base_hi", "low", "expected", "high", "target")

APPROVED, PROPOSED, HELD, CHECK = "승인", "승인 전 제안", "한도 초과 보류", "확인 필요"
PRICE_OF = {A.FILM_MARGIN: A.FILM_PRICE, A.PRINT_MARGIN: A.PRINT_PRICE, A.PHOTO_MARGIN: A.PHOTO_PRICE}
UNIT_OF = {A.FILM_MARGIN: "팩", A.PRINT_MARGIN: "매", A.PHOTO_MARGIN: "건"}


# --------------------------------------------------------------------------- 달


def month_of(v: Any) -> str | None:
    s = str(v or "")[:7]
    return s if len(s) == 7 and s[4] == "-" and s[:4].isdigit() and s[5:].isdigit() else None


def shift(m: str, k: int) -> str:
    n = int(m[:4]) * 12 + int(m[5:7]) - 1 + k
    return f"{n // 12:04d}-{n % 12 + 1:02d}"


def span(a: str, b: str) -> list[str]:
    out, m = [], a
    while m <= b:
        out.append(m)
        m = shift(m, 1)
    return out


def ramp(h: int, months: int, lag: int = LAG) -> float:
    """오늘 뒤 h번째 달에 들어온 효과의 몫. 실행 다음 달부터 months개월에 걸쳐 고르게 늘어 1이 된다."""
    if months <= 0:
        return 1.0 if h >= lag else 0.0
    return max(0.0, min(1.0, (h - lag + 1) / months))


# --------------------------------------------------------------------------- 설정과 단가


@dataclass(frozen=True)
class Settings:
    ramp_months: int = 3
    trend_months: int = 6
    outlook_months: int = 6
    metric_drop: float = 0.1
    damping: float | None = None          # None이면 자동
    damping_default: float = 0.8

    @classmethod
    def from_ref(cls, ref: RefData) -> "Settings":
        raw = str(ref.th.text(K.DAMPING) or "").strip()
        damping = None if raw in ("", "자동") else float(raw)
        return cls(ramp_months=ref.th.int(K.RAMP_MONTHS), trend_months=ref.th.int(K.TREND_MONTHS),
                   outlook_months=ref.th.int(K.OUTLOOK_MONTHS), metric_drop=ref.th.ratio(K.METRIC_DROP),
                   damping=damping, damping_default=ref.th.num(K.DAMPING_DEFAULT))


@dataclass
class UnitValue:
    """단위 하나(필름 1팩, 출력 1매, 인화 1건)의 판매 단가와 마진."""
    margin_item: str
    unit: str
    price: float
    margin: float
    price_basis: str
    price_assumed: bool
    margin_label: str

    def value(self, view: str) -> float:
        return self.price if view == REVENUE else self.margin


class Units:
    """유형과 마진 항목별 단가. 필름 단가는 그 유형의 주문 자료(금액 합 ÷ 수량 합), 없으면 가정값."""

    def __init__(self, asm: Assumptions, orders_by_type: dict[str, tuple[float, float]]):
        self.asm = asm
        self.orders = orders_by_type
        self._cache: dict[tuple[str, str], UnitValue] = {}

    def get(self, ctype: str, item: str) -> UnitValue:
        key = (ctype, item)
        if key in self._cache:
            return self._cache[key]
        m = self.asm.get(item)
        q, amt = self.orders.get(ctype, (0.0, 0.0))
        if item == A.FILM_MARGIN and q > 0 and amt > 0:
            price, basis, assumed = amt / q, f"주문 자료: 금액 합 {amt:,.0f}원 ÷ 수량 합 {q:,.0f}{UNIT_OF[item]}", False
        else:
            pa = self.asm.get(PRICE_OF[item])
            price, assumed = pa.value, True
            basis = f"{pa.label()} (주문 자료에 금액이나 수량이 없음)" if item == A.FILM_MARGIN else pa.label()
        u = UnitValue(item, UNIT_OF[item], price, m.value, basis, assumed, m.label())
        self._cache[key] = u
        return u


# --------------------------------------------------------------------------- 월별 실제


@dataclass
class TypeSeries:
    ctype: str
    table: str | None                     # orders | devices | None(매출 자료 없음)
    unit: UnitValue | None
    qty: dict[str, float] = field(default_factory=dict)
    rev: dict[str, float] = field(default_factory=dict)
    by_customer_qty: dict[str, dict[str, float]] = field(default_factory=dict)
    by_customer_rev: dict[str, dict[str, float]] = field(default_factory=dict)
    first: str | None = None
    last: str | None = None
    note: str = ""

    @property
    def has_revenue(self) -> bool:
        return self.table is not None and self.last is not None

    def value(self, view: str) -> dict[str, float]:
        if view == REVENUE:
            return self.rev
        return {m: q * self.unit.margin for m, q in self.qty.items()} if self.unit else {}

    def customer_value(self, code: str, view: str) -> dict[str, float]:
        if view == REVENUE:
            return self.by_customer_rev.get(code, {})
        return {m: q * self.unit.margin for m, q in self.by_customer_qty.get(code, {}).items()} if self.unit else {}

    def part(self, codes: Iterable[str], view: str) -> dict[str, float]:
        """고객 묶음의 월 값. 기록 없는 달은 0."""
        out = {m: 0.0 for m in span(self.first, self.last)} if self.last else {}
        for c in codes:
            for m, v in self.customer_value(c, view).items():
                out[m] = out.get(m, 0.0) + v
        return out


def customer_types(customers: Iterable[dict]) -> dict[str, str]:
    from axagent.ingest.mapping import normalize_customer_type

    out = {}
    for c in customers:
        code, t = c.get("customer_code"), normalize_customer_type(c.get("customer_type"))
        if code and t in TYPES:
            out[str(code)] = t
    return out


def build_series(*, customers: list[dict], orders: list[dict], devices: list[dict], device_links: list[dict],
                 profiles: list[dict], asm: Assumptions) -> tuple[dict[str, TypeSeries], Units]:
    """유형별 월 수량과 매출. 매출 지표 표는 데이터 판정(M3)의 metric_table을 따른다(처방 효과도 같은 표로 셌다)."""
    types = customer_types(customers)
    prof = {p.get("customer_type"): p for p in profiles or []}
    sums: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for r in orders or []:
        t = types.get(str(r.get("customer_code")))
        q, a = _num(r.get("quantity")), _num(r.get("amount"))
        if t and q and a and q > 0 and a > 0:
            sums[t][0] += q
            sums[t][1] += a
    units = Units(asm, {t: (v[0], v[1]) for t, v in sums.items()})
    link = {str(r["device_id"]): str(r["customer_code"]) for r in device_links or []
            if r.get("device_id") and r.get("customer_code")}
    out: dict[str, TypeSeries] = {}
    for t in TYPES:
        p = prof.get(t) or {}
        table = p.get("metric_table") if prof else ("devices" if t == "키오스크와 사진관" and devices else "orders")
        if p.get("mode") == "설문만":
            table = None
        ts = TypeSeries(t, table, None)
        if table == "orders":
            ts.unit = units.get(t, A.FILM_MARGIN)
            for r in orders or []:
                code = str(r.get("customer_code"))
                m = month_of(r.get("order_date"))
                if types.get(code) != t or not m:
                    continue
                q, a = _num(r.get("quantity")), _num(r.get("amount"))
                if q is None and a is None:
                    continue
                q = q if q is not None else a / ts.unit.price
                a = a if a is not None else q * ts.unit.price
                _add(ts, code, m, q, a)
        elif table == "devices":
            ts.unit = units.get(t, A.PRINT_MARGIN)
            for r in devices or []:
                code = str(r.get("customer_code") or link.get(str(r.get("device_id"))) or "")
                m = month_of(r.get("period"))
                q = _num(r.get("prints"))
                if types.get(code) != t or not m or q is None:
                    continue
                _add(ts, code, m, q, q * ts.unit.price)
        if ts.qty:
            ts.first, ts.last = min(ts.qty), max(ts.qty)
            for m in span(ts.first, ts.last):          # 기록 없는 달은 0 (M7과 같은 규칙)
                ts.qty.setdefault(m, 0.0)
                ts.rev.setdefault(m, 0.0)
        else:
            ts.table = None
            ts.note = "매출 자료(주문이나 기기 기록)가 이 유형 고객과 이어지지 않음" if table else "설문만 있는 모드"
        out[t] = ts
    return out, units


def _num(v: Any) -> float | None:
    if v in (None, ""):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) else x


def _add(ts: TypeSeries, code: str, m: str, q: float, a: float) -> None:
    ts.qty[m] = ts.qty.get(m, 0.0) + q
    ts.rev[m] = ts.rev.get(m, 0.0) + a
    ts.by_customer_qty.setdefault(code, {})
    ts.by_customer_rev.setdefault(code, {})
    ts.by_customer_qty[code][m] = ts.by_customer_qty[code].get(m, 0.0) + q
    ts.by_customer_rev[code][m] = ts.by_customer_rev[code].get(m, 0.0) + a


# --------------------------------------------------------------------------- 조치하지 않으면


@dataclass
class Baseline:
    values: dict[str, float]               # 미래 달 → 값
    lo: dict[str, float]
    hi: dict[str, float]
    seasonal: bool
    slope: float
    note: str


def baseline(y: dict[str, float], months: list[str], future: list[str], *, trend_months: int,
             phi: float = 1.0) -> Baseline:
    """계절 보정한 최근 추세. 기울기는 최근 trend_months개월(계절 보정한 값)의 최소제곱이고, h달 뒤까지 쌓이는 기울기는
    φ + φ² + … + φʰ배(감쇠 추세, φ=1이면 직선). 범위 띠는 직선과 평평한 선 사이 + 추세 둘레 흔들림(80%). 0 아래 없음."""
    vals = [float(y.get(m, 0.0)) for m in months]
    n = len(vals)
    idx = {c: 1.0 for c in range(1, 13)}
    seasonal = False
    if n >= SEASONAL_MIN_MONTHS:
        by_c: dict[int, list[float]] = defaultdict(list)
        for m, v in zip(months, vals):
            by_c[int(m[5:7])].append(v)
        mean = sum(vals) / n
        if mean > 0 and len(by_c) == 12:
            raw = {c: (sum(v) / len(v)) / mean for c, v in by_c.items()}
            norm = sum(raw.values()) / 12
            if norm > 0 and all(r > 0 for r in raw.values()):
                idx, seasonal = {c: r / norm for c, r in raw.items()}, True
    d = [v / idx[int(m[5:7])] for m, v in zip(months, vals)]
    k = max(1, min(trend_months, n))
    tail = d[-k:]
    sigma = 0.0
    if k >= 2:
        xs = list(range(k))
        mx, my = statistics.fmean(xs), statistics.fmean(tail)
        sxx = sum((x - mx) ** 2 for x in xs)
        slope = sum((x - mx) * (v - my) for x, v in zip(xs, tail)) / sxx if sxx else 0.0
        level = tail[-1]                          # 오늘(마지막 달) 실제에서 시작해 선이 이어지게
        res = [v - (my + slope * (x - mx)) for x, v in zip(xs, tail)]
        sigma = math.sqrt(sum(r * r for r in res) / (k - 2)) if k > 2 else 0.0
    else:
        slope, level = 0.0, tail[-1] if tail else 0.0
    out, lo, hi = {}, {}, {}
    cum = 0.0
    for h, f in enumerate(future, start=1):
        cum += phi ** h
        s = idx[int(f[5:7])]
        damped, linear, flat = level + slope * cum, level + slope * h, level
        spread = BAND_Z * sigma * math.sqrt(h)
        out[f] = max(0.0, damped * s)
        lo[f] = max(0.0, (min(damped, linear, flat) - spread) * s)
        hi[f] = max(0.0, (max(damped, linear, flat) + spread) * s)
    note = (f"최근 {k}개월 추세" + (" (직선)" if phi >= 1 else f", 하락 폭이 달마다 {phi:g}배로 줄어드는 감쇠 추세")
            + (", 달별 계절 지수로 보정(자료 13개월 이상)" if seasonal
               else ", 계절 보정 없음(자료 12개월 이하)" if n < SEASONAL_MIN_MONTHS
               else ", 계절 보정 없음(평균이 0인 달이 있어 계절 지수를 잡지 못함)"))
    return Baseline(out, lo, hi, seasonal, slope, note)


def _scaled(b: Baseline, k: float) -> Baseline:
    return Baseline({m: v * k for m, v in b.values.items()}, {m: v * k for m, v in b.lo.items()},
                    {m: v * k for m, v in b.hi.items()}, b.seasonal, b.slope * k, b.note)


def choose_phi(series: dict[str, "TypeSeries"], period_split: dict | None, s: Settings) -> tuple[float, str, dict]:
    """감쇠 계수. 설정값이 숫자면 그 값. '자동'이면 평가 회차에서 학습 기간만으로 그린 선(매출, 유형별 합)의 평가 기간 오차가
    가장 작은 값을 감쇠 후보 0.5~0.9에서 고른다(같으면 1에 가까운 쪽). 평가 회차가 없으면 기본값."""
    if s.damping is not None:
        return s.damping, "설정값 표의 값", {}
    eval_m = month_of((period_split or {}).get("eval_start"))
    errs: dict[float, float] = {}
    if eval_m and (period_split or {}).get("eval_rounds"):
        for phi in PHI_GRID:
            tot, n = 0.0, 0
            for ts in series.values():
                if not ts.has_revenue:
                    continue
                train = [m for m in span(ts.first, ts.last) if m < eval_m]
                ev = [m for m in span(ts.first, ts.last) if m >= eval_m]
                if len(train) < 2 or not ev:
                    continue
                b = baseline(ts.rev, train, [shift(train[-1], h) for h in range(1, len(span(train[-1], ev[-1])))],
                             trend_months=s.trend_months, phi=phi)
                tot += sum(abs(ts.rev.get(m, 0.0) - b.values[m]) for m in ev)
                n += 1
            if n:
                errs[phi] = tot
    if not errs:
        return s.damping_default, "평가 회차가 없어 기본값", {}
    best = min(errs, key=lambda p: (round(errs[p], 6), -p))
    return best, "평가 회차 오차가 가장 작은 값", errs


# --------------------------------------------------------------------------- 처방 효과


@dataclass
class RxEffect:
    """처방 하나. 효과는 다 들어온 뒤의 월 수량(성공 가능성 곱함)을 받는 고객 하나당으로 나눠 둔다."""
    rx: dict
    status: str                           # 승인 | 승인 전 제안 | 한도 초과 보류 | 확인 필요
    executed: bool | None                 # 시간 앞당기기 뒤 실행 여부(가상). 그 전은 None
    item: str                             # 마진 항목
    keys: list[tuple[str, str, str]]      # (고객 키, 유형, 지역)
    q_lo: float = 0.0
    q_mid: float = 0.0
    q_hi: float = 0.0
    capped: bool = False
    counted: bool = True                  # 효과를 셀 수 있었나
    retention: bool = False               # 36부: 해지 위험 거래처의 유지형 처방(되돌리는 값, 효과 들어오는 개월 수 없이 다음 달부터)

    @property
    def target(self) -> str:
        return self.rx["target"]

    @property
    def action_id(self) -> str:
        return self.rx["action_id"]

    @property
    def cause(self) -> str:
        return (self.rx.get("cause_codes") or ["원인 코드 없음"])[0]


def rx_effects(*, prescriptions: list[dict], targets: list[dict], plan: dict | None, time_forward: dict | None,
               consent: list[dict], customers: list[dict], asm: Assumptions) -> list[RxEffect]:
    """처방마다 고객 단위 효과. 승인 기준: 액션플랜이 있으면 그 줄, 없으면 처방 조합에서 고른 처방(승인 전 제안)."""
    types = customer_types(customers)
    region = {str(c.get("customer_code")): (c.get("region") or "지역 모름") for c in customers}
    tmap = {t["target"]: t for t in targets or []}
    rows = (plan or {}).get("rows") or []
    approved = {(r["대상"], str(r["액션"]).split(" ")[0]) for r in rows}
    held = {(h["target"], h["action_id"]): h.get("status") for h in (plan or {}).get("held") or []}
    sent: dict[str, list[str]] = defaultdict(list)
    for r in (plan or {}).get("send_list") or []:
        sent[str(r.get("액션", "")).split(" ")[0]].append(str(r["회사 고객 ID"]))
    agreed = sorted({str(r["customer_code"]) for r in consent or [] if r.get("consent") is True
                     and types.get(str(r.get("customer_code"))) == PERSONAL})
    executed = None
    if time_forward:
        ex = time_forward.get("executed")
        executed = ({(e["대상"], str(e["액션"]).split(" ")[0]) for e in ex if e.get("실행")} if ex is not None
                    else approved)                                  # 예전 기록(실행 여부 없음)은 모두 실행으로 본다
    out = []
    for p in sorted(prescriptions or [], key=lambda x: (x["target"], x["action_id"])):
        if p.get("plan", AI) != AI:
            continue
        key = (p["target"], p["action_id"])
        st = held.get(key) or p.get("status")
        if plan is not None:                    # 승인 ②에서 안내문 빈칸 등으로 멈춘 것은 확인 필요, 한도는 보류
            status = (APPROVED if key in approved else HELD if st == OVER_LIMIT or "한도" in str(st)
                      else CHECK if st == NEEDS_CHECK or str(st).startswith("보류") else None)
        else:
            status = PROPOSED if st == SELECTED else HELD if st == OVER_LIMIT else CHECK if st == NEEDS_CHECK else None
        if status is None:
            continue
        t = tmap.get(p["target"], {})
        n = p.get("numbers") or {}
        item = margin_item(t.get("table"), p.get("lever") or "")
        e = RxEffect(p, status, (key in executed) if (executed is not None and status == APPROVED) else None, item, [])
        if p.get("kind") == SEGMENT:
            people = (sent.get(p["action_id"]) or agreed) if plan is not None and status == APPROVED else agreed
            share = int(t.get("recipients") or 0) or len(people or [])
            e.keys = [(c, PERSONAL, region.get(c, "지역 모름")) for c in sorted(set(people or []))]
            if not e.keys and share:                            # 받는 사람 목록이 없으면 세그먼트를 한 덩어리로
                e.keys, share = [(f"세그먼트:{p['target']}", PERSONAL, "지역 여러 곳")], 1
        else:
            ctype = p.get("customer_type") or types.get(p["target"]) or ""
            e.keys = [(p["target"], ctype, region.get(p["target"], "지역 모름"))]
            share = 1
        margin = asm.get(item).value
        if n.get("effect_mid") is None or margin <= 0 or not share:
            e.counted = False
            out.append(e)
            continue
        sp = float(n.get("success_p") if n.get("success_p") is not None else 0.5)
        lost = None
        if t.get("dropped") and t.get("expected") is not None and t.get("current") is not None:
            lost = max(0.0, float(t["expected"]) - float(t["current"]))     # 매출 회복은 떨어진 만큼까지

        def q(v):
            x = float(v) / margin
            if lost is not None and x > lost:
                e.capped = True
                x = lost
            return x / share

        e.q_lo, e.q_mid, e.q_hi = q(n["effect_lo"]) * sp, q(n["effect_mid"]) * sp, q(n["effect_hi"]) * sp
        out.append(e)
    return out


@dataclass
class KeyEffect:
    """고객 하나에 실제로 세는 효과(가장 큰 처방 하나). 값은 보기 단위(원)."""
    key: str
    ctype: str
    region: str
    lo: float
    mid: float
    hi: float
    best: RxEffect
    executed_mid: float = 0.0             # 실행된 처방 중 가장 큰 기대 효과


def per_customer(effects: list[RxEffect], units: Units, view: str, *, statuses: tuple[str, ...]) -> dict[str, KeyEffect]:
    """고른 상태의 처방을 고객 단위로 모아, 고객마다 기대 효과가 가장 큰 처방 하나만 센다(같으면 액션 ID 순)."""
    out: dict[str, KeyEffect] = {}
    for e in effects:
        if not e.counted or e.status not in statuses:
            continue
        for k, ctype, reg in e.keys:
            uv = units.get(ctype, e.item).value(view)
            lo, mid, hi = e.q_lo * uv, e.q_mid * uv, e.q_hi * uv
            cur = out.get(k)
            if cur is None or mid > cur.mid:         # 처방은 (대상, 액션 ID) 순으로 오므로 같으면 앞의 것
                prev_ex = cur.executed_mid if cur else 0.0
                out[k] = cur = KeyEffect(k, ctype, reg, lo, mid, hi, e, prev_ex)
            if e.executed:
                cur.executed_mid = max(cur.executed_mid, mid)
    return out


# --------------------------------------------------------------------------- 한 실행의 사업 효과


@dataclass
class Inputs:
    customers: list[dict]
    orders: list[dict]
    devices: list[dict]
    device_links: list[dict]
    profiles: list[dict]
    prescriptions: list[dict]
    targets: list[dict]
    plan: dict | None
    consent: list[dict]
    time_forward: dict | None = None
    period_split: dict | None = None
    blindspots: list[dict] = field(default_factory=list)
    cause_results: list[dict] = field(default_factory=list)
    decisions: list[dict] = field(default_factory=list)
    responses: list[dict] = field(default_factory=list)
    target_overrides: dict[str, dict] = field(default_factory=dict)
    seed: str = ""
    work_times: list[dict] = field(default_factory=list)      # 승인 카드마다 사람이 쓴 시간 (11/21)
    events: list[dict] = field(default_factory=list)          # 단계 시작과 끝 (AI 처리 시간)
    cost_usd: float = 0.0                                     # 이 실행의 모델 호출 비용
    retention: dict | None = None                             # 36부: 유지 가치 스위치가 켜진 실행의 해지 위험 재료
    natural: dict | None = None                               # 36부: 자연 회복 비율 보정 스위치가 켜진 실행의 재료


def load_inputs(store: Any, run_id: str) -> Inputs:
    run = store.get_run(run_id)
    tf = store.get(run_id, "time_forward")
    base = (run.get("config") or {}).get("seed") or store.get(run_id, "data_seed") or run_id
    return Inputs(customers=store.get(run_id, "table:customers") or [], orders=store.get(run_id, "table:orders") or [],
                  devices=store.get(run_id, "table:devices") or [], device_links=store.get(run_id, "table:device_links") or [],
                  profiles=store.get(run_id, "data_profiles") or [],
                  prescriptions=store.get(run_id, "action_rx") or store.get(run_id, "prescriptions") or [],
                  targets=store.get(run_id, "rx_targets") or [], plan=store.get(run_id, "action_plan"),
                  consent=store.get(run_id, "table:consent") or [], time_forward=tf,
                  period_split=store.get(run_id, "period_split"), blindspots=store.get(run_id, "blindspots") or [],
                  cause_results=store.get(run_id, "cause_codes") or [],
                  decisions=store.get(run_id, "orchestrator_decisions") or [],
                  responses=store.get(run_id, "table:responses") or [],
                  target_overrides=store.get(run_id, "impact_targets") or {},
                  seed=(tf or {}).get("seed") or f"{base}|사업 효과",
                  work_times=store.work_times(run_id) if hasattr(store, "work_times") else [],
                  events=store.events(run_id), cost_usd=_run_cost(store, run_id))


def _run_cost(store: Any, run_id: str) -> float:
    """이 실행의 모델 호출 비용(달러). 호출 기록 표가 없으면(시연용 가상 모델만 쓴 DB 등) 0."""
    try:
        row = store.db.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_calls WHERE run_id = ?", (run_id,)).fetchone()
        return float(row[0] or 0.0)
    except Exception:  # noqa: BLE001  표가 없는 DB
        return 0.0


def swings(n: int, rng: random.Random) -> list[float]:
    """가상 결과의 달별 흔들림(범위 반폭에 대한 비율). 크기는 SWING 사이, 부호는 무작위이되 두 달 이상이면 위아래가 섞이게."""
    mag = [rng.uniform(*SWING) for _ in range(n)]
    sign = [rng.choice((1, -1)) for _ in range(n)]
    if n >= 2 and len(set(sign)) == 1:
        sign[n // 2] = -sign[n // 2]
    return [m * s for m, s in zip(mag, sign)]


def view_of(res: dict, group: str, view: str, scope: str = ALL) -> dict | None:
    return ((res["groups"].get(group) or {}).get("scopes", {}).get(scope) or {}).get(view)


def compute(inp: Inputs, ref: RefData, asm: Assumptions) -> dict[str, Any]:
    s = Settings.from_ref(ref)
    series, units = build_series(customers=inp.customers, orders=inp.orders, devices=inp.devices,
                                 device_links=inp.device_links, profiles=inp.profiles, asm=asm)
    rev_types = [t for t in TYPES if series[t].has_revenue]
    today = max((series[t].last for t in rev_types), default=None)
    effects = rx_effects(prescriptions=inp.prescriptions, targets=inp.targets, plan=inp.plan,
                         time_forward=inp.time_forward, consent=inp.consent, customers=inp.customers, asm=asm)
    proposal = inp.plan is None
    live = (PROPOSED,) if proposal else (APPROVED,)
    risk = apply_retention(effects, inp, asm, live[0]) if inp.retention else None
    for ctype, by in (risk or {}).items():
        for rv in by.values():
            rv["loss"] = {v: rv["loss_q"] * units.get(ctype, rv["item"]).value(v) for v in VIEWS}
    nat = apply_natural(effects, inp, risk) if inp.natural else None     # 36부: 해지 위험 거래처는 빼고(유지 가치가 먼저)
    for ctype, by in (nat or {}).items():
        for rv in by.values():
            rv["gain"] = {v: rv["gain_q"] * units.get(ctype, rv["item"]).value(v) for v in VIEWS}
    tf = inp.time_forward
    vmonths = [shift(today, h) for h in range(1, int((tf or {}).get("months") or 0) + 1)] if (tf and today) else []
    phi, phi_basis, phi_errs = choose_phi(series, inp.period_split, s)
    future = [shift(today, h) for h in range(1, HORIZON + 1)] if today else []
    out: dict[str, Any] = {"today": today, "proposal": proposal, "virtual": bool(vmonths), "virtual_months": vmonths,
                           "settings": {**s.__dict__, "phi": phi, "phi_basis": phi_basis, "phi_errors": phi_errs},
                           "groups": {}, "notes": [], "effects": effects, "future": future, "units": {},
                           "unit_table": units,
                           "names": {"cause": {c.code_id: c.short_name or c.name or c.code_id for c in ref.cause_codes},
                                     "action": {a.action_id: a.name or a.action_id for a in ref.actions}}}
    if today is None:
        out["notes"].append("매출 자료(주문이나 기기 기록)가 고객 유형과 이어지지 않아 매출 그래프를 그릴 수 없습니다")
    rng = random.Random(f"사업 효과 가상 결과|{inp.seed}")
    sw = dict(zip(vmonths, swings(len(vmonths), rng)))      # 모든 유형에 같은 흔들림: 전체에서도 위아래가 섞이게
    swing = {t: sw for t in TYPES}
    live_keys = per_customer(effects, units, REVENUE, statuses=live)
    for t in TYPES:
        ts = series[t]
        g = out["groups"].setdefault(t, {"type": t, "scopes": {TARGETS: {}, ALL: {}}, "series": ts,
                                         "revenue": ts.has_revenue})
        if not ts.has_revenue:
            continue
        out["units"][t] = ts.unit
        codes = set(ts.by_customer_qty)
        tgt = {k.key for k in live_keys.values() if k.ctype == t} & codes
        g["target_codes"] = sorted(tgt)
        g["target_without_data"] = sorted({k.key for k in live_keys.values() if k.ctype == t} - codes)
        hist = span(ts.first, ts.last)
        fut = [shift(ts.last, h) for h in range(1, len(span(ts.last, future[-1])))] if future else []
        for view in VIEWS:
            keys = [k for k in per_customer(effects, units, view, statuses=live).values() if k.ctype == t]
            rkeys = [k for k in keys if k.best.retention]                 # 36부: 되돌리는 값은 다음 달부터 그대로
            keys = [k for k in keys if not k.best.retention]
            full = {"lo": sum(k.lo for k in keys), "mid": sum(k.mid for k in keys), "hi": sum(k.hi for k in keys)}
            back = {"lo": sum(k.lo for k in rkeys), "mid": sum(k.mid for k in rkeys), "hi": sum(k.hi for k in rkeys)}
            keys += rkeys
            done = sum(k.executed_mid for k in keys)
            # 추세는 유형 전체로 한 번 잡고, 처방 대상과 나머지 고객에는 오늘(마지막 달) 몫대로 나눈다. 처방 대상의 하락은
            # 수준이 한 번 내려간 것으로 보고 유형 전체의 흐름을 따른다(작은 묶음만 따로 이으면 몇 달 만에 0이 되는 과장을 막음).
            y_all = ts.value(view)
            b_all = baseline(y_all, hist, fut, trend_months=s.trend_months, phi=phi)
            y_tgt = ts.part(tgt, view)
            share = (y_tgt.get(ts.last, 0.0) / y_all[ts.last]) if y_all.get(ts.last) else (
                sum(y_tgt.get(m, 0.0) for m in hist[-s.trend_months:]) /
                (sum(y_all.get(m, 0.0) for m in hist[-s.trend_months:]) or 1.0))
            parts = {"대상": ({m: y_tgt.get(m, 0.0) for m in hist}, _scaled(b_all, share)),
                     "나머지": ({m: y_all.get(m, 0.0) - y_tgt.get(m, 0.0) for m in hist}, _scaled(b_all, 1 - share))}
            g["baseline_note"] = b_all.note
            g.setdefault("target_share", {})[view] = share
            override = _target(inp.target_overrides.get(t), ts, view)
            for scope in SCOPES:
                rows = []
                loss = 0.0                       # 36부: 해지 위험 거래처의 달마다 줄어드는 값(조치하지 않으면)
                for code, rv in ((risk or {}).get(t) or {}).items():
                    if scope == ALL or code in tgt:
                        loss += rv["loss"][view]
                gain = 0.0                       # 36부: 자연 회복(조치하지 않아도 돌아오는 몫, 효과 들어오는 개월 수에 걸쳐)
                for code, rv in ((nat or {}).get(t) or {}).items():
                    if scope == ALL or code in tgt:
                        gain += rv["gain"][view]
                for m in span(ts.first, future[-1] if future else ts.last):
                    h = len(span(ts.last, m)) - 1
                    r = {"month": m, "virtual": False, **{f: None for f in LINES}}
                    use = ("대상",) if scope == TARGETS else ("대상", "나머지")
                    if m <= ts.last:
                        r["actual"] = sum(parts[p][0].get(m, 0.0) for p in use)
                        if m == ts.last:
                            for f in ("baseline", "base_lo", "base_hi", "low", "expected", "high"):
                                r[f] = r["actual"]
                    else:
                        w = ramp(h, s.ramp_months)
                        b = sum(parts[p][1].values[m] for p in use)
                        r.update(baseline=b, base_lo=sum(parts[p][1].lo[m] for p in use),
                                 base_hi=sum(parts[p][1].hi[m] for p in use),
                                 low=b + full["lo"] * w, expected=b + full["mid"] * w, high=b + full["hi"] * w)
                        if gain:                 # 36부: 자연 회복 비율 보정(켜졌을 때만). 네 선 모두 같은 몫을 더함
                            b = b + gain * w
                            r.update(baseline=b, base_lo=r["base_lo"] + gain * w, base_hi=r["base_hi"] + gain * w,
                                     low=r["low"] + gain * w, expected=r["expected"] + gain * w, high=r["high"] + gain * w)
                        if risk is not None:     # 36부: 같은 가정. 조치하지 않으면 − 줄어드는 값, 처방 실행 시 + 되돌리는 값
                            b2 = max(0.0, b - loss)
                            r.update(baseline=b2, base_lo=max(0.0, r["base_lo"] - loss), base_hi=max(0.0, r["base_hi"] - loss),
                                     low=b2 + full["lo"] * w + back["lo"],
                                     expected=b2 + full["mid"] * w + back["mid"], high=b2 + full["hi"] * w + back["hi"])
                        if override is None:
                            r["target"] = r["expected"]
                        elif scope == ALL:
                            r["target"] = override
                        else:                    # 처방 대상이 채워야 할 몫 = 목표 - 나머지 고객의 조치하지 않으면
                            r["target"] = max(0.0, override - parts["나머지"][1].values[m])
                        if m in vmonths:
                            half = (r["high"] - r["low"]) / 2
                            r["actual"] = r["expected"] + half * swing[t][m]
                            r["virtual"] = True
                    r["protect"] = None if r["expected"] is None else r["expected"] - r["baseline"]
                    r["protect_lo"] = None if r["low"] is None else r["low"] - r["baseline"]
                    r["protect_hi"] = None if r["high"] is None else r["high"] - r["baseline"]
                    rows.append(r)
                g["scopes"][scope][view] = {"rows": rows, "effect": full, "executed": done,
                                            "target_override": override is not None}
    for scope in SCOPES:
        for view in VIEWS:
            _total(out, rev_types, view, scope)
    for g in out["groups"].values():
        for scope, views in g.get("scopes", {}).items():
            for v in views.values():
                v["summary"] = summary(v["rows"], future)
                v["gap"] = [{"month": r["month"], "gap": r["actual"] - r["expected"], "virtual": r["virtual"]}
                            for r in v["rows"] if r["month"] > (today or "") and r["actual"] is not None
                            and r["expected"] is not None]
    out["assumptions"] = assumption_notes(effects, units, series, s, asm, out["settings"])
    if nat is not None:
        out["natural"] = {"rates": inp.natural.get("rates") or {},
                          "accounts": {c: dict(rv, ctype=t) for t, by in nat.items() for c, rv in by.items()}}
        out["assumptions"].append("자연 회복 비율 보정: 조치하지 않으면에 하락 거래처의 떨어진 몫 × 원인별 자연 회복 비율을 "
                                  "효과 들어오는 개월 수에 걸쳐 더하고, 그 거래처의 매출 회복 처방 효과는 (1 - 비율)만 셈. 해지 위험 거래처는 뺌")
    if risk is not None:
        out["retention"] = {"accounts": {c: dict(rv, ctype=t) for t, by in risk.items() for c, rv in by.items()},
                            "picks": inp.retention.get("picks") or {}, "months": inp.retention.get("months")}
        out["assumptions"] += retention_notes(out["retention"], asm)
    return out


def apply_retention(effects: list[RxEffect], inp: Inputs, asm: Assumptions, live: str) -> dict[str, dict[str, dict]]:
    """36부 (유지 가치 스위치가 켜졌을 때만). 해지 위험 거래처마다 달마다 줄어드는 값(보기마다)을 돌려주고, 승인된 유지형 처방이
    있는 거래처는 그 처방의 효과를 '되돌리는 값'(줄어드는 수량 × 성공 가능성)으로 바꾼다. 그 거래처의 다른 처방 효과는 0으로 둔다.
    회차 처방에 없는 승인된 갱신 처방은 처방 하나로 더한다. 돌려주는 값: 유형 → 코드 → {loss: {보기: 원}, q, w}."""
    from axagent.decide import retention as rt

    ret = inp.retention or {}
    types = customer_types(inp.customers)
    region = {str(c.get("customer_code")): (c.get("region") or "지역 모름") for c in inp.customers}
    out: dict[str, dict[str, dict]] = defaultdict(dict)
    qloss: dict[str, tuple[float, Any]] = {}
    for code, acc in (ret.get("accounts") or {}).items():
        ctype = types.get(code) or ""
        item = margin_item(acc.get("table"), "")
        w = asm.get(rt.weight_item(acc["kind"])) if rt.weight_item(acc["kind"]) in asm.rows else None
        if acc.get("q") is None or not ctype or w is None:
            continue
        q = float(acc["q"])
        qloss[code] = (q, w)
        out[ctype][code] = {"q": q, "w": w.value, "w_lo": w.low, "w_hi": w.high, "item": item, "kind": acc["kind"],
                            "evidence": acc.get("evidence") or [], "loss_q": q * w.value / 100}
    picks = ret.get("picks") or {}
    seen = set()
    for e in effects:
        if e.target not in picks or e.target not in qloss:
            continue
        if e.action_id == picks[e.target]["action_id"] and e.target not in seen:
            seen.add(e.target)
            e.retention, e.counted, e.capped = True, True, False
            e.status = live if e.status in (APPROVED, PROPOSED) else e.status
            e.q_lo, e.q_mid, e.q_hi = _restore(qloss[e.target], picks[e.target]["success_p"])
        else:
            e.q_lo = e.q_mid = e.q_hi = 0.0          # 고객 하나에 처방 하나: 유지형 처방만 셈
    for code, pk in sorted(picks.items()):
        if code in seen or code not in qloss:
            continue
        ctype = types.get(code) or ""
        acc = ret["accounts"][code]
        e = RxEffect({"target": code, "action_id": pk["action_id"], "kind": "거래처", "customer_type": ctype,
                      "cause_codes": list(pk.get("cause_codes") or []),
                      "plan": AI, "source": pk.get("source"), "numbers": {"success_p": pk["success_p"]}},
                     live, None, margin_item(acc.get("table"), ""), [(code, ctype, region.get(code, "지역 모름"))])
        e.retention = True
        e.q_lo, e.q_mid, e.q_hi = _restore(qloss[code], pk["success_p"])
        effects.append(e)
    return out


def apply_natural(effects: list[RxEffect], inp: Inputs, risk: dict | None) -> dict[str, dict[str, dict]]:
    """36부 (자연 회복 비율 보정 스위치가 켜졌을 때만). 하락 거래처마다 조치하지 않아도 돌아오는 월 수량(떨어진 수량 × 비율)을
    돌려주고, 그 거래처의 처방 효과(유지형 제외)는 (1 - 비율)만 남긴다(자연 회복 몫을 두 번 세지 않음).
    해지 위험 거래처(유지 가치가 켜졌을 때)는 빼서 두 보정이 겹치지 않는다."""
    types = customer_types(inp.customers)
    at_risk = {c for by in (risk or {}).values() for c in by}
    out: dict[str, dict[str, dict]] = defaultdict(dict)
    for code, a in ((inp.natural or {}).get("accounts") or {}).items():
        ctype = types.get(code) or ""
        if not ctype or code in at_risk:
            continue
        out[ctype][code] = {"gain_q": a["lost_q"] * a["rate"], "rate": a["rate"], "cause": a["cause"],
                            "item": margin_item(a.get("table"), ""), "lost_q": a["lost_q"]}
    rate = {c: rv["rate"] for by in out.values() for c, rv in by.items()}
    for e in effects:
        if e.target in rate and not e.retention:
            k = 1 - rate[e.target]
            e.q_lo, e.q_mid, e.q_hi = e.q_lo * k, e.q_mid * k, e.q_hi * k
    return out


def _restore(ql: tuple[float, Any], sp: float) -> tuple[float, float, float]:
    """되돌리는 월 수량: 기대 수준 × 가중(하한, 값, 상한) × 성공 가능성. 줄어드는 수량(가중 값)을 넘지 않는다."""
    q, w = ql
    cap = q * w.value / 100
    return (min(cap, q * w.low / 100 * sp), min(cap, q * w.value / 100 * sp), min(cap, q * w.high / 100 * sp))


def retention_notes(r: dict, asm: Assumptions) -> list[str]:
    from axagent.decide import retention as rt

    kinds = sorted({a["kind"] for a in r["accounts"].values()})
    out = [f"해지 위험 거래처 {len(r['accounts'])}곳: '조치하지 않으면'에서 다음 달부터 월 값(기대 수준 × 단가 또는 마진) × "
           f"해지 위험 가중을 뺌. 승인된 유지형 처방이 있는 {len(r['picks'])}곳은 처방 실행 시 기대에서 그 값 × 성공 가능성을 되돌림"]
    for k in kinds:
        w = asm.get(rt.weight_item(k))
        out.append(w.label())
    return out


def _target(override: dict | None, ts: TypeSeries, view: str) -> float | None:
    """영업 팀장이 고친 월 매출 목표. 이익 보기는 마진 ÷ 단가를 곱한다."""
    if not override or override.get("value") is None:
        return None
    v = float(override["value"])
    return v if view == REVENUE else v * ts.unit.margin / ts.unit.price if ts.unit and ts.unit.price else None


def _total(out: dict, rev_types: list[str], view: str, scope: str) -> None:
    """전체 = 유형별 합. 모든 유형에 값이 있는 달만 더한다(한 유형이라도 비면 비움)."""
    groups = out["groups"]
    tot = groups.setdefault(TOTAL, {"type": TOTAL, "scopes": {TARGETS: {}, ALL: {}}, "revenue": bool(rev_types)})
    tot["baseline_note"] = "유형별 '조치하지 않으면' 선의 합"
    if not rev_types:
        return
    by = {t: {r["month"]: r for r in groups[t]["scopes"][scope][view]["rows"]} for t in rev_types}
    months = sorted({m for t in rev_types for m in by[t]})
    rows = []
    for m in months:
        r = {"month": m, "virtual": any(by[t].get(m, {}).get("virtual") for t in rev_types)}
        for f in (*LINES, "protect", "protect_lo", "protect_hi"):
            vals = [by[t].get(m, {}).get(f) for t in rev_types]
            r[f] = sum(vals) if all(v is not None for v in vals) else None
        rows.append(r)
    src = [groups[t]["scopes"][scope][view] for t in rev_types]
    tot["scopes"][scope][view] = {"rows": rows, "effect": {k: sum(v["effect"][k] for v in src) for k in ("lo", "mid", "hi")},
                                  "executed": sum(v["executed"] for v in src),
                                  "target_override": any(v["target_override"] for v in src)}


def summary(rows: list[dict], future: list[str]) -> dict[int, dict[str, float]]:
    """앞으로 3, 6, 12개월 누적. 최악(조치하지 않으면), 낮은 경우, 기대, 높은 경우."""
    by = {r["month"]: r for r in rows}
    out = {}
    for n in HORIZONS:
        ms = [m for m in future[:n] if by.get(m) and by[m]["baseline"] is not None]
        if len(ms) < n:
            continue
        out[n] = {k: sum(by[m][f] for m in ms) for k, f in (("최악", "baseline"), ("낮은 경우", "low"),
                                                            ("기대", "expected"), ("높은 경우", "high"))}
    return out


def protected(v: dict, future: list[str], months: int = HORIZON) -> dict[str, float]:
    """앞으로 months개월 동안 처방으로 지키는 매출(기대 − 조치하지 않으면)의 합과 범위."""
    ms = set(future[:months])
    rows = [r for r in v["rows"] if r["month"] in ms and r["protect"] is not None]
    return {"mid": sum(r["protect"] for r in rows), "lo": sum(r["protect_lo"] for r in rows),
            "hi": sum(r["protect_hi"] for r in rows), "months": len(rows)}


def assumption_notes(effects: list[RxEffect], units: Units, series: dict[str, TypeSeries], s: Settings,
                     asm: Assumptions, st: dict) -> list[str]:
    """기대와 범위에 쓴 가정값. 화면의 '가정값 설명'에 그대로 보인다."""
    errs = st.get("phi_errors") or {}
    lines = [f"효과가 들어오는 방식: 실행 다음 달부터 {s.ramp_months}개월에 걸쳐 고르게 늘어 다 들어옴 (설정값 표 "
             f"'{K.RAMP_MONTHS}')",
             f"조치하지 않으면: 최근 {s.trend_months}개월 추세, 하락 폭이 달마다 {st['phi']:g}배로 줄어듦 "
             f"(설정값 표 '{K.DAMPING}', {st['phi_basis']}" + (", 후보별 평가 기간 오차 " + ", ".join(
                 f"{p:g}: {won(e)}" for p, e in sorted(errs.items())) if errs else "") + "). 자료 13개월 이상이면 계절 보정",
             "조치하지 않으면 범위 띠: 직선 추세와 더 떨어지지 않는 평평한 선 사이 + 최근 추세 둘레 흔들림(80%)",
             "성공 가능성: 처방 조합(M10)의 (성공 수 + 1) ÷ (결과가 적힌 사례 수 + 2). 하한, 기대, 상한 모두에 곱함"]
    for t in TYPES:
        u = series[t].unit
        if u:
            lines.append(f"{t} 단가: {u.price:,.0f}원/{u.unit} · {u.price_basis}" + (" (가정)" if u.price_assumed else ""))
            lines.append(f"{t} 마진: {u.margin_label}")
    seen = set()
    for e in effects:
        for a in (e.rx.get("numbers") or {}).get("assumptions") or []:
            a = re.sub(r"^L\d+ ", "", a)              # 화면에는 레버 코드 대신 이름만
            if a not in seen:
                seen.add(a)
                lines.append(f"처방 효과: {a}")
        if e.item not in (A.FILM_MARGIN, A.PRINT_MARGIN) and e.item not in seen:
            seen.add(e.item)
            u = units.get(PERSONAL, e.item)
            lines.append(f"{u.unit} 단가: {u.price:,.0f}원 · {u.price_basis}")
    if any(e.capped for e in effects):
        lines.append("매출 회복 처방은 떨어진 수량(계절 보정한 기대 수준 - 최근 달)을 넘지 않게 잘랐음")
    demo = [k for k in asm.overrides]
    if demo:
        lines.append("시연용으로 바꾼 가정: " + ", ".join(asm.get(k).label() for k in demo))
    return lines


# --------------------------------------------------------------------------- 지금 얼마나 잘하고 있나


def response_rates(responses: list[dict], customers: list[dict], rounds: list[str]) -> dict[str, dict[str, float]]:
    """회차별 응답률 = 그 회차에 답한 고객 ÷ 고객 정보의 고객. 유형별과 전체."""
    types = customer_types(customers)
    n_type = defaultdict(int)
    for t in types.values():
        n_type[t] += 1
    got: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    for r in responses or []:
        code, rnd = str(r.get("customer_code") or ""), str(r.get("round") or "")
        if code in types and rnd and str(r.get("answer") or "").strip():
            got[rnd][types[code]].add(code)
    out = {}
    for rnd in rounds:
        row = {t: len(got[rnd][t]) / n_type[t] for t in TYPES if n_type[t]}
        tot = sum(n_type.values())
        row[TOTAL] = sum(len(got[rnd][t]) for t in TYPES) / tot if tot else 0.0
        out[rnd] = row
    return out


def survey_trend(ctype: str, responses: list[dict], customers: list[dict], cause_results: list[dict],
                 rounds: list[str]) -> list[dict]:
    """매출 자료가 없는 유형: 회차별 응답률, 만족도(척도 답 평균), 원인 비율(답한 고객 중 원인 코드가 나온 비율)."""
    types = customer_types(customers)
    n = sum(1 for t in types.values() if t == ctype)
    rates = response_rates(responses, customers, rounds)
    out = []
    for rnd in rounds:
        who = {str(r["customer_code"]) for r in responses if str(r.get("round")) == rnd
               and types.get(str(r.get("customer_code"))) == ctype and str(r.get("answer") or "").strip()}
        scale = [float(r["answer"]) for r in responses if str(r.get("round")) == rnd
                 and types.get(str(r.get("customer_code"))) == ctype and str(r.get("answer") or "").strip().isdigit()
                 and 1 <= float(r["answer"]) <= 5]
        coded = {str(x["customer_code"]) for x in cause_results if str(x.get("round")) == rnd and x.get("codes")
                 and types.get(str(x.get("customer_code"))) == ctype}
        out.append({"회차": rnd, "응답률": rates.get(rnd, {}).get(ctype, 0.0) if n else 0.0,
                    "만족도": statistics.fmean(scale) if scale else None,
                    "원인 비율": len(coded & who) / len(who) if who else None, "답한 고객": len(who)})
    return out


def kpis(res: dict, inp: Inputs, ref: RefData, view: str, months: int | None = None) -> dict[str, Any]:
    """맨 위 숫자 칸 (11/21 두 줄).
    - 처방하면: 앞으로 (고른 전망) 지키는 매출과 범위, 남은 기회 금액, 목표까지 남은 금액
    - 실행 결과: 지킨 매출, 처방 실행률, 목표 달성률(목표 달성 그래프와 같은 달, 같은 값), 회복된 거래처.
      승인 ② 전이거나 실행 전이면 집계하지 않는다(화면에 '실행 뒤에 집계').
    - 조치 전 현황: 진단 뒤 조치 없이 지난 기간(평가 기간)의 처방 대상 하락 거래처 변화. 처방이 필요한 근거로 보인다.
    - 응답률: 이번 회차, 앞당긴 뒤는 다음 회차(가상)
    변화량은 비교한 값과 그 이름(compare)을 함께 둔다. 비교할 값이 없으면 prev가 None이고 화면은 화살표를 뺀다."""
    months = int(months or res["settings"]["outlook_months"])
    tot = view_of(res, TOTAL, view, ALL)
    today = res["today"]
    units = res["unit_table"]
    opps = opportunities(res, units, view)
    fill = fill_list(res, opps, view)
    out: dict[str, Any] = {"plan": {}, "result": {}, "pre": None, "response": None}
    out["plan"]["지키는 매출"] = ({**protected(tot, res["future"], months), "label_months": months} if tot else None)
    out["plan"]["남은 기회 금액"] = {"value": sum(o["value"] for o in opps), "n": len(by_prescription(opps))}
    out["plan"]["목표까지 남은 금액"] = {"value": fill.get("gap"), "month": fill.get("month"), "basis": fill.get("basis"),
                                   "virtual": fill.get("virtual", False)}
    executed = bool(inp.time_forward) and inp.plan is not None
    r = out["result"]
    r["집계"] = executed
    r["why"] = "" if executed else ("승인 ② 전" if inp.plan is None else "실행 전")
    if executed:
        approved = [e for e in res["effects"] if e.status == APPROVED]
        ran = [e for e in approved if e.executed]
        r["처방 실행률"] = {"value": len(ran) / len(approved) if approved else None, "n": len(ran), "of": len(approved)}
        mid, done = (tot["effect"]["mid"], tot["executed"]) if tot else (0.0, 0.0)
        r["지킨 매출"] = {"value": done, "share": (done / mid) if mid else None, "of": mid}
        goal = goal_of((tot or {}).get("rows", []), today)
        if goal:
            r["목표 달성률"] = goal
        r["회복된 거래처"] = {"value": None, "note": "거래처별 실적이 들어오면 집계(가상 결과는 거래처별로 만들지 않음)",
                         "rate": exec_recovery(res, inp, view)}
    out["pre"] = pre_action(res, inp, ref, view)
    rounds = list((inp.period_split or {}).get("rounds") or sorted({str(x.get("round")) for x in inp.responses
                                                                   if x.get("round")}))
    rates = response_rates(inp.responses, inp.customers, rounds)
    if inp.time_forward and inp.time_forward.get("deadline"):
        dl = inp.time_forward["deadline"]
        n = int(inp.time_forward.get("recipients") or 0)
        v = (len(dl.get("responded") or []) + len(dl.get("late") or [])) / n if n else None
        out["response"] = {"value": v, "round": "다음 회차", "virtual": True,
                           "prev": rates[rounds[-1]][TOTAL] if rounds else None,
                           "compare": f"{rounds[-1]}회차 대비" if rounds else ""}
    elif rounds:
        out["response"] = {"value": rates[rounds[-1]][TOTAL], "round": f"{rounds[-1]}회차", "virtual": False,
                           "prev": rates[rounds[-2]][TOTAL] if len(rounds) > 1 else None,
                           "compare": f"{rounds[-2]}회차 대비" if len(rounds) > 1 else ""}
    return out


def goal_of(rows: list[dict], today: str | None) -> dict | None:
    """목표 달성률: 오늘 뒤 실제가 있는 마지막 달의 실제 ÷ 목표. 같은 달의 조치하지 않으면과 앞 달 달성률을 함께 둔다.
    사업 효과 숫자 칸(전체)과 홈(전체와 유형별)이 같이 쓴다."""
    rows = [x for x in rows if today and x["month"] > today and x["actual"] is not None and x["target"]]
    if not rows:
        return None
    g, prev = rows[-1], (rows[-2] if len(rows) > 1 else None)
    return {"value": g["actual"] / g["target"], "month": g["month"], "actual": g["actual"], "target": g["target"],
            "baseline": g.get("baseline"), "virtual": bool(g.get("virtual")),
            "prev": (prev["actual"] / prev["target"]) if prev else None, "compare": f"{prev['month']} 대비" if prev else ""}


def goals_by_type(res: dict, view: str = REVENUE, scope: str = ALL) -> list[dict]:
    """전체와 고객 유형마다 목표 달성(사업 효과 유형별 탭과 같은 줄에서). 매출 자료가 없는 유형은 이유를 둔다.
    처방 대상 기준이면 그 유형에 처방 대상이 없을 때 '처방 대상 없음'."""
    out = []
    for name in (TOTAL, *TYPES):
        v = view_of(res, name, view, scope)
        codes = [c for t in ((name,) if name != TOTAL else TYPES) for c in res["groups"].get(t, {}).get("target_codes") or []]
        why, na = "", False
        if scope == TARGETS and v and not codes:            # 그 유형에 승인된 처방을 받는 고객이 없다(줄이 모두 0)
            v, na = None, True
        if not v:
            na = na or (scope == TARGETS and bool(view_of(res, name, view, ALL)))
            why = "처방 대상 없음(승인된 처방을 받는 고객이 없음)" if na else "매출 자료 없음"
        out.append({"name": name, "goal": goal_of(v["rows"], res["today"]) if v else None, "why": why, "na": na})
    return out


def cause_opportunity(res: dict, units: Units, view: str = REVENUE, top: int = 3) -> dict:
    """원인별 남은 기회 금액(월) 비중. 사업 효과 '어디를 더 영업해야 하나'의 원인별 막대와 같은 셈(opportunities: 승인됐지만
    실행 전, 확인 필요, 한도 초과 보류, 승인 전 제안의 기대 효과 × 성공 가능성, 고객마다 가장 큰 처방 하나, 첫 번째 원인).
    상위 top개와 기타. 홈 원인 도넛(11/21 3부 C)."""
    ranked = [(r["cause"], r["value"]) for r in group_sum(opportunities(res, units, view), "cause") if r["value"] > 0]
    total = sum(v for _, v in ranked)
    rows = [{"code": c, "name": res["names"]["cause"].get(c, c), "value": v, "share": v / total if total else 0.0}
            for c, v in ranked[:top]]
    rest = sum(v for _, v in ranked[top:])
    if rest > 0:
        rows.append({"code": "", "name": "기타", "value": rest, "share": rest / total})
    return {"rows": rows, "total": total}


def exec_recovery(res: dict, inp: Inputs, view: str) -> dict | None:
    """실행한 기간(앞당긴 뒤, 가상)의 처방 대상 하락 거래처 매출 회복률 = 그 거래처들의 기대 효과 × (가상 실제가 기대만큼 난
    비율) ÷ 떨어진 매출. 거래처별 가상 결과가 없어 처방 대상 전체의 마지막 가상 달 비율을 쓴다."""
    rows = _dropped_targets(res, inp)
    tv = view_of(res, TOTAL, view, TARGETS)
    vrows = [x for x in (tv or {}).get("rows", []) if x["virtual"]]
    if not rows or not vrows:
        return None
    last = vrows[-1]
    f = (last["actual"] - last["baseline"]) / (last["expected"] - last["baseline"]) if last["expected"] > last["baseline"] else 1.0
    eff = per_customer(res["effects"], res["unit_table"], view, statuses=(APPROVED,))
    lost = got = 0.0
    for t in rows:
        ts = next((res["groups"][x]["series"] for x in ACCOUNT_TYPES
                   if t["target"] in res["groups"][x]["series"].by_customer_qty), None)
        if ts is None or ts.unit is None:
            continue
        lost += (float(t["expected"]) - float(t["current"])) * ts.unit.value(view)
        got += (eff[t["target"]].mid if t["target"] in eff else 0.0) * max(0.0, f)
    return {"value": got / lost, "month": last["month"], "n": len(rows)} if lost > 0 else None


def pre_action(res: dict, inp: Inputs, ref: RefData, view: str) -> dict | None:
    """조치 전 현황. 처방 대상 중 진단 때 떨어진 거래처의 매출이 진단 뒤 조치 없이 지난 기간(평가 기간)에 어떻게 됐나.
    처방이 실행된 결과가 아니라 처방이 필요한 근거다(실행 결과 줄에 넣지 않는다)."""
    eval_m = month_of((inp.period_split or {}).get("eval_start"))
    rows = _dropped_targets(res, inp)
    if not eval_m or not rows:
        return None
    before = after = 0.0
    last_m = None
    for t in rows:
        ts = next((res["groups"][x]["series"] for x in ACCOUNT_TYPES
                   if t["target"] in res["groups"][x]["series"].by_customer_qty), None)
        if ts is None or ts.unit is None:
            continue
        ms = sorted(m for m in ts.by_customer_qty[t["target"]] if m >= eval_m)
        if not ms:
            continue
        uv = ts.unit.value(view)
        before += float(t["current"]) * uv
        after += ts.by_customer_qty[t["target"]][ms[-1]] * uv
        last_m = max(last_m or ms[-1], ms[-1])
    if before <= 0 or last_m is None:
        return None
    rec = recovered(res, inp, ref)
    return {"change": after / before - 1, "before": before, "after": after, "n": len(rows),
            "from": shift(eval_m, -1), "to": last_m, "vs_lost": recovery_rate(res, inp, view).get("value"),
            "recovered": rec["value"], "dropped": rec["of"]}


def _dropped_targets(res: dict, inp: Inputs) -> list[dict]:
    """처방 대상 중 진단 때 매출 지표가 떨어진 거래처(기대 수준과 최근 달이 있는 것)."""
    live = {e.target for e in res["effects"] if e.status in (APPROVED, PROPOSED) and e.rx.get("kind") != SEGMENT}
    return [t for t in inp.targets if t["target"] in live and t.get("dropped") and t.get("expected") is not None
            and t.get("current") is not None and float(t["expected"]) > float(t["current"])]


def recovery_rate(res: dict, inp: Inputs, view: str) -> dict:
    """처방 대상 하락 거래처의 매출 회복률 = 되찾은 매출 ÷ 떨어진 매출(진단 때 기대 수준 − 최근 달).
    진단 뒤 실제 자료(평가 기간)가 있으면 그 마지막 달로 '실제', 없으면 처방 기대 효과로 '기대(가정)'.
    화면은 평가 기간 값을 실행 결과가 아니라 '조치 전 현황'에서만 쓴다."""
    rows = _dropped_targets(res, inp)
    if not rows:
        return {"value": None, "note": "처방 대상 중 매출이 떨어진 거래처가 없음", "n": 0}
    eval_m = month_of((inp.period_split or {}).get("eval_start"))
    lost = got = 0.0
    real = True
    exp_eff = per_customer(res["effects"], res["unit_table"], view, statuses=(APPROVED, PROPOSED))
    for t in rows:
        ts = next((res["groups"][x]["series"] for x in ACCOUNT_TYPES
                   if t["target"] in res["groups"][x]["series"].by_customer_qty), None)
        if ts is None or ts.unit is None:
            continue
        uv = ts.unit.value(view)
        lost += (float(t["expected"]) - float(t["current"])) * uv
        after = sorted(m for m in ts.by_customer_qty[t["target"]] if eval_m and m >= eval_m)
        if after:
            got += (ts.by_customer_qty[t["target"]][after[-1]] - float(t["current"])) * uv
        else:
            real = False
            got += exp_eff[t["target"]].mid if t["target"] in exp_eff else 0.0
    if lost <= 0:
        return {"value": None, "note": "떨어진 매출을 셀 수 없음", "n": len(rows)}
    return {"value": got / lost, "lost": lost, "got": got, "n": len(rows), "kind": "실제(평가 기간)" if real else "기대(가정)",
            "prev": 0.0 if real else None}


def recovered(res: dict, inp: Inputs, ref: RefData) -> dict:
    """진단 때 매출 지표가 떨어졌던 거래처 중, 진단 뒤 실제 자료(평가 기간)에서 계절 보정한 기대 수준의
    (1 - 하락 기준) 이상으로 돌아온 곳. 거래처별 가상 결과는 만들지 않아 시간 앞당기기는 이 수를 바꾸지 않는다."""
    s = Settings.from_ref(ref)
    eval_m = month_of((inp.period_split or {}).get("eval_start"))
    dropped = {t["target"]: t for t in inp.targets if t.get("dropped") and t.get("kind") != SEGMENT
               and t.get("expected")}
    for b in inp.blindspots:
        mc = b.get("metric_change")
        if mc is not None and mc <= -s.metric_drop and b["code"] not in dropped and b.get("metric_expected"):
            dropped[b["code"]] = {"target": b["code"], "expected": b["metric_expected"], "customer_type": b.get("customer_type")}
    back = []
    for code, t in sorted(dropped.items()):
        ts = next((res["groups"][x]["series"] for x in ACCOUNT_TYPES if code in res["groups"][x]["series"].by_customer_qty),
                  None)
        if ts is None or not eval_m:
            continue
        after = {m: v for m, v in ts.by_customer_qty[code].items() if m >= eval_m}
        if after and max(after.values()) >= float(t["expected"]) * (1 - s.metric_drop):
            back.append(code)
    return {"value": len(back), "of": len(dropped), "codes": back, "prev": 0 if dropped else None,
            "note": ("진단 뒤 실제 자료(평가 기간)가 없음" if not eval_m else "")}


# --------------------------------------------------------------------------- 일하는 시간 (사업 효과 두 번째 축)


ROLES = ("데이터 담당자", "영업 담당자", "영업 팀장")
CURRENT_PREFIX = "지금 방식 시간: "
CURRENT_TASKS = ("설문 취합", "분석", "보고서 작성", "처방 회의")


def step_seconds(events: list[dict]) -> float:
    """AI 처리 시간 = 단계마다 시작부터 끝(완료, 승인 대기, 실패)까지의 합. 사람 승인을 기다린 시간은 들어가지 않는다."""
    started: dict[str, float] = {}
    total = 0.0
    for e in sorted(events, key=lambda x: (x.get("created_at") or 0, x.get("id") or 0)):
        step, kind = e.get("step"), e.get("kind")
        if kind == "started" and step:
            started[step] = e["created_at"]
        elif kind in ("done", "waiting_approval", "failed") and step in started:
            total += max(0.0, e["created_at"] - started.pop(step))
    return total


def work_summary(inp: Inputs, ref: RefData, asm: Assumptions) -> dict[str, Any]:
    """한 회차(이 실행)에 역할별로 사람이 쓴 시간(승인 카드를 연 때부터 저장까지, 카드마다 상한에서 자름), AI 처리 시간,
    실행 비용(달러, 원). '지금 방식' 시간은 가정값 표에서 읽고, 비어 있으면 '본선 당일 확인'."""
    roles = {r: {"seconds": 0.0, "cards": 0} for r in ROLES}
    for w in inp.work_times:
        if w.get("seconds") is not None and w.get("role") in roles:
            roles[w["role"]]["seconds"] += float(w["seconds"])
            roles[w["role"]]["cards"] += 1
    fx = asm.get(A.FX_KRW)
    rows = ref.assumptions_by_item
    current = {}
    for role in ROLES:
        vals = {task: (rows.get(f"{CURRENT_PREFIX}{role} · {task}").value
                       if rows.get(f"{CURRENT_PREFIX}{role} · {task}") else None) for task in CURRENT_TASKS}
        known = [v for v in vals.values() if v is not None]
        hours = sum(known) if known else None
        saved = (hours * 3600 - roles[role]["seconds"]) if (hours is not None and roles[role]["cards"]) else None
        current[role] = {"hours": hours, "filled": len(known), "of": len(vals), "tasks": vals, "saved_seconds": saved}
    return {"roles": roles, "recorded": any(v["cards"] for v in roles.values()), "ai_seconds": step_seconds(inp.events),
            "cost_usd": inp.cost_usd, "cost_krw": inp.cost_usd * fx.value, "fx": fx.label(), "current": current,
            "cap_minutes": ref.th.num(K.CARD_TIME_CAP)}


def duration(seconds: float | None) -> str:
    """화면용 시간. 10초 미만은 소수 한 자리 초(시연용 가상 모델은 1초도 안 걸림), 1시간 미만은 분과 초, 그 위는 시간과 분."""
    if seconds is None:
        return "—"
    if seconds < 10:
        return f"{seconds:.1f}초"
    s = int(round(seconds))
    if s < 60:
        return f"{s}초"
    if s < 3600:
        return f"{s // 60}분 {s % 60}초" if s % 60 else f"{s // 60}분"
    return f"{s // 3600}시간 {s % 3600 // 60}분" if s % 3600 // 60 else f"{s // 3600}시간"


# --------------------------------------------------------------------------- 어디를 더 영업해야 하나


def opportunities(res: dict, units: Units, view: str) -> list[dict]:
    """남은 기회: 승인됐지만 실행 안 된 처방, 한도 초과 보류, 확인 필요의 기대 효과(월, 다 들어온 뒤, 성공 가능성 곱함).
    고객마다 가장 큰 처방 하나만 세고, 그 고객에 이미 실행된 처방이 있으면 그만큼 뺀다."""
    effects = res["effects"]
    remaining = [e for e in effects if e.counted and (
        e.status in (HELD, CHECK, PROPOSED) or (e.status == APPROVED and not e.executed))]
    done = per_customer([e for e in effects if e.executed], units, view, statuses=(APPROVED,))
    best: dict[str, tuple[float, RxEffect, str, str]] = {}
    rank = {APPROVED: 0, PROPOSED: 1, HELD: 2, CHECK: 3}          # 금액이 같으면 이미 승인된 처방, 그다음 액션 ID 순
    for e in remaining:
        for k, ctype, reg in e.keys:
            v = e.q_mid * units.get(ctype, e.item).value(view)
            cur = best.get(k)
            if cur is None or (v, -rank[e.status], _neg(e.action_id)) > (cur[0], -rank[cur[1].status], _neg(cur[1].action_id)):
                best[k] = (v, e, ctype, reg)
    rows = []
    for k, (v, e, ctype, reg) in sorted(best.items()):
        left = v - (done[k].mid if k in done else 0.0)
        if left > 0:
            rows.append({"key": k, "value": left, "type": ctype, "region": reg, "cause": e.cause, "status": e.status,
                         "target": e.target, "action_id": e.action_id, "action": e.rx.get("action_name") or "",
                         "kind": e.rx.get("kind")})
    return rows


def _neg(s: str) -> tuple:
    """문자열을 거꾸로 비교하기 위한 키(큰 쪽을 고르는 비교에서 ID가 작은 쪽이 이기게)."""
    return tuple(-ord(c) for c in s)


def group_sum(rows: list[dict], by: str) -> list[dict]:
    acc: dict[str, float] = defaultdict(float)
    for r in rows:
        acc[r[by]] += r["value"]
    return sorted(({by: k, "value": v} for k, v in acc.items()), key=lambda x: (-x["value"], str(x[by])))


def by_prescription(rows: list[dict]) -> list[dict]:
    """기회 금액을 처방(대상 × 액션)별로. 개인 고객 발송은 받는 사람 몫을 더한다. 큰 순, 같으면 거래처 코드 순."""
    acc: dict[tuple[str, str], dict] = {}
    for r in rows:
        k = (r["target"], r["action_id"])
        x = acc.setdefault(k, {**{f: r[f] for f in ("target", "action_id", "action", "type", "cause", "status", "kind")},
                               "value": 0.0, "people": 0})
        x["value"] += r["value"]
        x["people"] += 1
    return sorted(acc.values(), key=lambda x: (-round(x["value"], 6), x["target"], x["action_id"]))


def protect(res: dict, inp: Inputs, view: str) -> list[dict]:
    """지킬 매출: 끊김 단계이거나 운영 중단 고민(C16) 거래처의 연 매출(최근 12개월 합, 모자라면 월 평균 × 12)."""
    c16 = set()
    for x in inp.cause_results:
        if any((c.get("code") if isinstance(c, dict) else c) == "C16" for c in x.get("codes") or []):
            c16.add(str(x.get("customer_code")))
    for d in list(inp.decisions) + list(inp.targets):
        if "C16" in (d.get("cause_codes") or []):
            c16.add(str(d.get("target")))
    stage = {b["code"]: b.get("stage") for b in inp.blindspots}
    codes = sorted({c for c, s in stage.items() if s == "끊김"} | c16)
    out = []
    for code in codes:
        ts = next((res["groups"][t]["series"] for t in ACCOUNT_TYPES
                   if code in res["groups"][t]["series"].by_customer_qty), None)
        why = " · ".join(x for x in ("끊김 단계" if stage.get(code) == "끊김" else "",
                                     "운영 중단 고민" if code in c16 else "") if x)
        if ts is None:
            out.append({"code": code, "type": "", "why": why, "codes": ["C16"] if code in c16 else [], "annual": None,
                        "basis": "매출 자료 없음"})
            continue
        vals = ts.customer_value(code, view)
        ms = sorted(vals)[-12:]
        total = sum(vals[m] for m in ms)
        annual, basis = (total, "최근 12개월 합") if len(ms) >= 12 else (
            total / len(ms) * 12 if ms else 0.0, f"최근 {len(ms)}개월 월 평균 × 12")
        out.append({"code": code, "type": ts.ctype, "why": why, "codes": ["C16"] if code in c16 else [], "annual": annual,
                    "basis": basis})
    return sorted(out, key=lambda r: (-(r["annual"] or 0), r["code"]))


def fill_list(res: dict, opps: list[dict], view: str, group: str = TOTAL) -> dict:
    """목표까지 남은 금액과 그 금액을 채울 수 있는 처방(기회 금액 큰 순, 누적)."""
    g = view_of(res, group, view, ALL)
    today = res["today"]
    if not g or not today:
        return {"gap": None, "rows": []}
    after = [r for r in g["rows"] if r["month"] > today]
    real = [r for r in after if r["actual"] is not None and r["target"] is not None]
    s = res["settings"]
    if real:
        r = real[-1]
        gap, month, basis, virtual = r["target"] - r["actual"], r["month"], "목표 - 실제", r["virtual"]
    else:
        full_m = shift(today, LAG + max(1, s["ramp_months"]) - 1)
        r = next((x for x in after if x["month"] == full_m), after[0] if after else None)
        if r is None:
            return {"gap": None, "rows": []}
        gap, month, basis, virtual = r["target"] - r["baseline"], r["month"], "목표 - 조치하지 않으면 (실행된 처방 없음)", False
    mine = [o for o in opps if group == TOTAL or o["type"] == group]
    rows, acc = [], 0.0
    for p in by_prescription(mine):
        acc += p["value"]
        rows.append({**p, "cum": acc, "covers": gap > 0 and acc - p["value"] < gap})
    return {"gap": gap, "month": month, "basis": basis, "virtual": virtual, "rows": rows,
            "covered": gap <= 0 or acc >= gap}


# --------------------------------------------------------------------------- 이 선을 믿을 수 있나 (평가 회차)


def backtest(res: dict, inp: Inputs, ref: RefData, view: str) -> dict[str, dict]:
    """학습 기간 자료만으로 그린 '조치하지 않으면'(감쇠와 직선)과 평가 기간 실제. 전체 고객 기준, 유형별과 전체(유형별 합)."""
    s = Settings.from_ref(ref)
    phi = res["settings"]["phi"]
    eval_m = month_of((inp.period_split or {}).get("eval_start"))
    if not eval_m or not (inp.period_split or {}).get("eval_rounds"):
        return {}
    out = {}
    for t in TYPES:
        g = res["groups"].get(t) or {}
        ts: TypeSeries | None = g.get("series")
        if not ts or not ts.has_revenue:
            continue
        y = ts.value(view)
        train = [m for m in span(ts.first, ts.last) if m < eval_m]
        ev = [m for m in span(ts.first, ts.last) if m >= eval_m]
        if len(train) < 2 or not ev:
            continue
        fut = [shift(train[-1], h) for h in range(1, len(span(train[-1], ev[-1])))]
        bd = baseline(y, train, fut, trend_months=s.trend_months, phi=phi)
        bl = baseline(y, train, fut, trend_months=s.trend_months, phi=1.0)
        rows = [{"month": m, "actual": y.get(m, 0.0), "damped": None, "linear": None} for m in train]
        rows[-1]["damped"] = rows[-1]["linear"] = y.get(train[-1], 0.0)
        rows += [{"month": m, "actual": y.get(m, 0.0), "damped": bd.values[m], "linear": bl.values[m]} for m in ev]
        out[t] = {"rows": rows, "eval_months": ev, "note": bd.note,
                  "error": _err([y.get(m, 0.0) for m in ev], [bd.values[m] for m in ev]),
                  "error_linear": _err([y.get(m, 0.0) for m in ev], [bl.values[m] for m in ev])}
    if out and all(t in out for t in TYPES if res["groups"].get(t, {}).get("revenue")):
        months = sorted({r["month"] for v in out.values() for r in v["rows"]})
        rows = []
        for m in months:
            r = {"month": m}
            for f in ("actual", "damped", "linear"):
                xs = [next((x[f] for x in v["rows"] if x["month"] == m), None) for v in out.values()]
                r[f] = sum(xs) if all(x is not None for x in xs) else None
            rows.append(r)
        ev = sorted(set.intersection(*[set(v["eval_months"]) for v in out.values()]))
        sel = [r for r in rows if r["month"] in ev and r["actual"] is not None and r["damped"] is not None]
        out[TOTAL] = {"rows": rows, "eval_months": ev, "note": "유형별 선의 합",
                      "error": _err([r["actual"] for r in sel], [r["damped"] for r in sel]),
                      "error_linear": _err([r["actual"] for r in sel], [r["linear"] for r in sel])}
    return out


def _err(actual: list[float], pred: list[float]) -> float | None:
    """평균 절대 오차 ÷ 실제 평균."""
    if not actual or sum(actual) <= 0:
        return None
    return sum(abs(a - p) for a, p in zip(actual, pred)) / sum(actual)


# --------------------------------------------------------------------------- 금액 쓰기


def won(v: float | None, *, sign: bool = False) -> str:
    """화면용 금액. 1억 이상은 억, 100만 이상은 만 원, 1만 이상은 소수 한 자리 만 원."""
    if v is None:
        return "—"
    s = "+" if sign and v > 0 else "−" if v < 0 else ""
    a = abs(v)
    if a >= 1e8:
        return f"{s}{a / 1e8:,.1f}억 원"
    if a >= 1e6:
        return f"{s}{a / 1e4:,.0f}만 원"
    if a >= 1e4:
        return f"{s}{a / 1e4:,.1f}만 원".replace(".0만", "만")
    return f"{s}{a:,.0f}원"
