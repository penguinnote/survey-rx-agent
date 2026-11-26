"""처방 조합 (M9). 처방 확정된 거래처와 '바로 처방' 세그먼트에 액션을 붙인다.

나누는 일
- LLM: 대상마다 코드가 걸러 준 후보에서 액션 ID 1~2개를 고르고 이유를 한 줄 쓴다. 수치는 내지 않는다.
- 코드: 후보 거르기, 수치(수량, 비용, 기대 효과 범위, 기한), 실행 한도에 맞춰 고르기, 근거 대조, 할인 검사,
  사례가 없을 때 기본 템플릿과 '낮은 확신', 규칙 기반과 무작위 추천(D5 비교용), 저장.

기대 효과 (월 기대 이익, 원)
- 확인된 문제(매출 하락): 줄어든 수량(계절 보정한 기대 수준 - 최근 달) × 매출 회복률 × 마진
- 그 밖: 레버 기준 수량 × 레버 증가율 × 마진. 범위는 증가율(또는 회복률)의 하한과 상한만 쓰고 마진은 기본값
- 36부(스위치 '유지 가치 계산'이 켜졌을 때만): 해지 위험 거래처의 유지형 처방은 거래 유지 가치
  (월 이익 × 해지 위험 가중 × 전망 개월 수, decide.retention). 위 두 계산과 더하지 않고 바꾼다

실행 한도
- 처방용 영업 방문 = 영업 담당 인원 × 1인 월 방문 가능 횟수 × 처방에 쓸 수 있는 방문 비율
- 개인 발송 = 월 개인 발송 한도
- (기대 효과 × 성공 가능성) ÷ 비용이 큰 순서로 고르고, 넘치면 '이번 달 한도 초과(보류)'. 본사 실행은 한도에 세지 않는다

성공 가능성 (M10)
- (성공 수 + 사전값 × 강도) ÷ (결과가 적힌 사례 수 + 강도). 설정값 표는 사전값 0.5, 강도 2라 (성공 수 + 1) ÷ (사례 수 + 2)
- 결과가 적힌 사례가 기준(3건)보다 적으면 '낮은 확신'
"""

from __future__ import annotations

import math
import random
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Callable

from pydantic import BaseModel

from axagent.boundary.quoting import quote
from axagent.decide.names import match_target
from axagent.refdata import ALL_ACCOUNTS, A, K, RefData

ACCOUNT, SEGMENT = "거래처", "세그먼트"
CONFIRM, CAMPAIGN = "처방 확정", "바로 처방"
from axagent.refdata import PERSONAL  # noqa: E402  (고객 유형 설정 파일)
SELECTED, OVER_LIMIT, BLOCKED, NEEDS_CHECK = "선택", "이번 달 한도 초과(보류)", "막힘", "확인 필요"
AI, RULE, RANDOM = "AI", "규칙", "무작위"
LOW = "낮은 확신"
OUR_SOURCE = "우리 처방 결과"     # 33부: 실행한 처방의 결과 사례(track.loop). 성공 가능성 계산에 더한다
OWN_PROMOTE = ("우리 처방 결과 후보 기준 성공 수", 2)   # 34부: 한 원인에서 이 수 이상 성공한 액션은 회사 문서 사례가 없어도 후보
OWN_TAG = "우리 처방 결과로 들어온 후보"
KNOWN_ROUTE = "확인된 문제(코드 판단)"
MAX_ACTIONS = 2


# --------------------------------------------------------------------------- 가정값


@dataclass(frozen=True)
class Assume:
    item: str
    value: float
    low: float
    high: float
    unit: str
    source: str
    demo: bool = False        # 시연용으로 바꾼 값

    def label(self) -> str:
        tag = "시연용 가정" if self.demo else ("본선 당일 확인" if "본선 당일" in self.source else "가정")
        return f"{self.item} {self.value:g}{self.unit}({self.low:g}~{self.high:g}{self.unit}, {tag})"


class Assumptions:
    """assumptions.csv 값. overrides는 시연용으로 바꾼 값(항목 → 값)."""

    def __init__(self, ref: RefData, overrides: dict[str, float] | None = None):
        self.rows = ref.assumptions_by_item
        self.overrides = {k: float(v) for k, v in (overrides or {}).items()}
        self.retention = None     # 36부: 거래 유지 가치 판정 재료(decide.retention.Retention). 스위치가 켜진 실행만 채운다
        unknown = [k for k in self.overrides if k not in self.rows]
        if unknown:
            raise ValueError(f"assumptions.csv에 없는 항목을 바꾸려 함: {', '.join(unknown)}")

    def get(self, item: str) -> Assume:
        r = self.rows.get(item)
        if r is None or r.value is None:
            raise ValueError(f"assumptions.csv: '{item}' 값이 없습니다")
        v = self.overrides.get(item, r.value)
        lo = r.low if r.low is not None else r.value
        hi = r.high if r.high is not None else r.value
        return Assume(item, v, min(lo, v), max(hi, v), r.unit or "", r.source or "", demo=item in self.overrides)

    def lever_rate(self, lever: str) -> Assume | None:
        item = next((k for k in self.rows if k.startswith(f"{lever} ")), None)
        return self.get(item) if item else None


# --------------------------------------------------------------------------- 대상


class Target(BaseModel):
    target: str
    kind: str                               # 거래처 | 세그먼트
    customer_type: str | None
    decision: str                           # 처방 확정 | 바로 처방
    cause_codes: list[str]
    evidence_ids: list[str] = []
    evidence: list[dict] = []               # {id, source, text(가린 글)}
    sources: list[str] = []
    reason: str = ""
    route: str = ""
    dropped: bool = False                   # 매출 하락이 기준 이상 (확인된 문제)
    metric_change: float | None = None
    current: float | None = None            # 최근 달 수량 (주문 수량 또는 출력 매수)
    expected: float | None = None           # 계절 보정한 기대 수준
    table: str | None = None                # orders | devices
    recipients: int = 0                     # 세그먼트: 수신 동의 인원
    per_person: float | None = None         # 세그먼트: 1인 월 필름 구매 팩 수
    sector: dict | None = None              # 24부: 섹터 문맥(sector, industry, occasion, stage). 섹터를 켠 실행만


def build_targets(decisions: list[dict], blindspots: list[dict], *, metric_drop: float, consent: list[dict],
                  customers: list[dict], orders: list[dict]) -> list[Target]:
    rows = {r["code"]: r for r in blindspots}
    personal = {str(c["customer_code"]) for c in customers if c.get("customer_type") == PERSONAL}
    agreed = sorted({str(r["customer_code"]) for r in consent if r.get("consent") is True} & personal)
    per_person = _packs_per_person(orders, personal)
    out = []
    for f in decisions:
        act = f.get("action")
        if not ((f["kind"] == ACCOUNT and act == CONFIRM) or (f["kind"] == SEGMENT and act == CAMPAIGN)):
            continue
        base = dict(target=f["target"], kind=f["kind"], decision=act, cause_codes=f.get("cause_codes") or [],
                    evidence_ids=f.get("evidence_ids") or [], evidence=f.get("evidence") or [],
                    sources=f.get("sources") or [], reason=f.get("reason") or "", route=f.get("route") or "")
        if f["kind"] == ACCOUNT:
            r = rows.get(f["target"], {})
            mc = r.get("metric_change")
            out.append(Target(**base, customer_type=f.get("customer_type") or r.get("customer_type"),
                              dropped=f.get("route") == KNOWN_ROUTE or (mc is not None and mc <= -metric_drop),
                              metric_change=mc, current=r.get("metric_current"), expected=r.get("metric_expected"),
                              table=r.get("metric_table")))
        else:
            out.append(Target(**base, customer_type=PERSONAL, recipients=len(agreed), per_person=per_person))
    return out


def _packs_per_person(orders: list[dict], personal: set[str]) -> float | None:
    by: dict[str, float] = defaultdict(float)
    months = set()
    for o in orders:
        c = str(o.get("customer_code") or "")
        q = o.get("quantity")
        if c in personal and q not in (None, ""):
            by[c] += float(q)
            months.add(str(o.get("order_date") or "")[:7])
    if not by or not months:
        return None
    return sum(by.values()) / len(by) / len(months)


# --------------------------------------------------------------------------- 사례와 후보


@dataclass
class CaseStats:
    ids: list[str] = field(default_factory=list)
    with_result: int = 0
    success: int = 0
    own_with_result: int = 0                # 33부: 그중 우리 처방 결과(실행한 처방의 다음 회차 판정)
    own_success: int = 0

    @property
    def n(self) -> int:
        return len(self.ids)

    def text(self) -> str:
        if not self.ids:
            return "사례 없음"
        own = f", 우리 처방 결과 {self.own_with_result}" if self.own_with_result else ""
        return f"사례 {self.n}건(결과 있음 {self.with_result}{own}, 성공 {self.success}: {', '.join(self.ids[:3])})"


@dataclass(frozen=True)
class SuccessRule:
    prior: float = 0.5
    strength: float = 2.0
    low_n: int = 3

    @classmethod
    def from_ref(cls, ref: RefData) -> SuccessRule:
        return cls(ref.th.num(K.SUCCESS_PRIOR), ref.th.num(K.SUCCESS_SHRINK), ref.th.int(K.SUCCESS_LOW_N))

    def p(self, st: CaseStats) -> float:
        return (st.success + self.prior * self.strength) / (st.with_result + self.strength)

    def basis(self, st: CaseStats) -> str:
        own = (f" · 결과가 적힌 사례 {st.with_result}건 중 회사 문서 사례 {st.with_result - st.own_with_result}건, "
               f"우리 처방 결과 {st.own_with_result}건(성공 {st.own_success})") if st.own_with_result else ""
        return (f"(성공 {st.success} + {self.prior * self.strength:g}) ÷ (결과가 적힌 사례 {st.with_result} + "
                f"{self.strength:g}) = {self.p(st) * 100:.0f}%{own}")


def case_stats(cases: list[dict], causes: list[str], action_id: str) -> CaseStats:
    s = CaseStats()
    for c in cases:
        if action_id in (c.get("action_ids") or []) and set(c.get("cause_codes") or []) & set(causes):
            s.ids.append(c["id"])
            if c.get("result") in ("성공", "실패"):          # '모름'은 세지 않음
                s.with_result += 1
                s.success += c.get("result") == "성공"
                if c.get("source") == OUR_SOURCE:
                    s.own_with_result += 1
                    s.own_success += c.get("result") == "성공"
    return s


def _fits_type(action, t: Target) -> bool:
    segs = action.segments or []
    return t.customer_type in segs or (t.kind == ACCOUNT and ALL_ACCOUNTS in segs)


def own_promote_min(ref: RefData) -> int:
    name, default = OWN_PROMOTE
    try:
        return int(ref.th.num(name)) if name in ref.th else default
    except Exception:  # noqa: BLE001
        return default


def promoted(t: Target, own: list[dict], ref: RefData) -> dict[str, int]:
    """34부: 대상 원인 코드 하나에서 '우리 처방 결과' 성공이 기준 수 이상인 액션 → 그 성공 수(원인마다 세고 가장 큰 값).
    own은 부르는 쪽이 이미 걸렀다(실제 실행이면 가상 사례가 빠져 있음)."""
    if not own:
        return {}
    need = own_promote_min(ref)
    cnt: dict[tuple[str, str], int] = defaultdict(int)
    for c in own:
        if c.get("source") != OUR_SOURCE or c.get("result") != "성공":
            continue
        for cause in set(c.get("cause_codes") or []) & set(t.cause_codes):
            for aid in c.get("action_ids") or []:
                cnt[(cause, aid)] += 1
    best: dict[str, int] = {}
    for (_, aid), n in cnt.items():
        best[aid] = max(best.get(aid, 0), n)
    return {a: n for a, n in best.items() if n >= need}


def own_tag(n: int) -> str:
    return f"{OWN_TAG} (성공 {n}건)"


def candidate_set(t: Target, ref: RefData, cases: list[dict], own: list[dict] = ()) -> tuple[list[Any], str, dict[str, int]]:
    """(후보, 확신 메모, 우리 처방 결과로 들어온 후보 → 성공 수). 우리 사례가 없으면 candidates와 같다."""
    from axagent.sectors.plan import fits

    fit, note = candidates(t, ref, cases)
    added: dict[str, int] = {}
    if own:
        pool = ref.all_actions if t.sector else ref.actions
        have = {a.action_id for a in fit}
        for aid, n in sorted(promoted(t, list(own), ref).items()):
            a = next((x for x in pool if x.action_id == aid), None)
            if a is None or aid in have or not _fits_type(a, t) or not fits(a, t.sector):
                continue
            fit.append(a)
            added[aid] = n
    return fit, note, added


def candidates(t: Target, ref: RefData, cases: list[dict]) -> tuple[list[Any], str]:
    """(후보 액션, 확신 메모). 원인 코드와 고객 유형이 맞는 액션. 그 원인 코드의 사례가 하나도 없으면 기본 템플릿만.
    후보가 모두 할인 액션이면 같은 레버의 할인 아닌 액션을 함께 쓸 후보로 붙인다(할인 단독 처방 금지).
    24부: 대상 섹터·업종·상황·구매 단계 칸이 찬 액션은 그 문맥(t.sector)에 맞을 때만. 섹터 문맥이 없으면 쓰지 않는다."""
    from axagent.sectors.plan import fits

    pool = ref.all_actions if t.sector else ref.actions       # 섹터 문맥이 없으면 대상 칸 찬 액션은 아예 보지 않음
    fit = [a for a in pool if _fits_type(a, t) and set(a.cause_codes) & set(t.cause_codes) and fits(a, t.sector)]
    note = ""
    if not any(set(c.get("cause_codes") or []) & set(t.cause_codes) for c in cases):
        fit = [a for a in fit if a.is_default_template]
        note = f"{LOW}: 이 원인 코드의 사례가 없어 기본 템플릿만 후보로 씀"
    if fit and all(a.is_discount for a in fit):
        levers = {a.lever for a in fit}
        fit += [a for a in pool if _fits_type(a, t) and not a.is_discount and a.lever in levers
                and a not in fit and (a.is_default_template or not note) and fits(a, t.sector)]
    return fit, note


def is_companion(a, t: Target) -> bool:
    """원인 코드 밖에서 할인과 함께 쓰려고 붙인 후보인가."""
    return not set(a.cause_codes) & set(t.cause_codes)


# --------------------------------------------------------------------------- 수치


class Numbers(BaseModel):
    quantity: int
    unit_cost: float
    cost: float
    visits: int = 0
    sends: int = 0
    effect_lo: float | None = None
    effect_mid: float | None = None
    effect_hi: float | None = None
    effect_basis: str = ""
    assumptions: list[str] = []
    estimated: bool = False
    due: str = ""
    success_p: float = 0.5                  # 성공 가능성 (M10)
    success_basis: str = ""
    success_n: int = 0                      # 결과가 적힌 사례 수

    @property
    def ratio(self) -> float:
        """(기대 효과 × 성공 가능성) ÷ 비용. 비용 0원이면 가장 앞, 효과를 못 세면 가장 뒤."""
        if self.effect_mid is None:
            return -1.0
        if self.cost <= 0:
            return math.inf
        return self.effect_mid * self.success_p / self.cost


def margin_item(table: str | None, lever: str) -> str:
    """효과를 이익으로 바꿀 때 쓴 마진 항목. 사업 효과 화면(U3)이 효과를 수량으로 되돌릴 때도 같은 규칙을 쓴다."""
    if lever == "L2":
        return A.PHOTO_MARGIN
    if lever in ("L4", "L5") or table == "devices":
        return A.PRINT_MARGIN
    return A.FILM_MARGIN


def _margin(t: Target, lever: str, asm: Assumptions) -> Assume:
    return asm.get(margin_item(t.table, lever))


def fill(t: Target, action, asm: Assumptions, today: date, *, type_avg: dict[str, float] | None = None) -> Numbers:
    """수량과 금액 채우기. 모델이 낸 수치는 쓰지 않고 여기서만 센다."""
    lever = action.lever or ""
    unit = float(action.unit_cost or 0)
    if t.kind == SEGMENT and action.channel in ("발송", "본사"):
        qty = t.recipients
    else:
        qty = 1
    n = Numbers(quantity=qty, unit_cost=unit, cost=unit * qty,
                visits=1 if (t.kind == ACCOUNT and action.channel == "영업") else 0,
                sends=qty if (t.kind == SEGMENT and action.channel == "발송") else 0,
                due=(today + timedelta(days=int(action.default_due_days or 0))).isoformat())
    margin = _margin(t, lever, asm)
    ret = getattr(asm, "retention", None)
    if ret is not None and ret.applies(t, action):          # 36부: 해지 위험 거래처의 유지형 처방은 거래 유지 가치
        from axagent.decide import retention as rt

        kind = ret.kind_of(t.target)
        w = asm.get(rt.weight_item(kind)) if rt.weight_item(kind) in asm.rows else None
        v = rt.value(t, margin, w, ret.months) if w else None
        if v:
            lo, mid, hi, profit, base, what = v
            n.effect_lo, n.effect_mid, n.effect_hi = lo, mid, hi
            n.effect_basis = rt.basis(profit, base, what, margin, kind, w, ret.months, ret.risk[t.target]["evidence"])
            n.assumptions = [w.label(), margin.label()]
            return n
    if t.dropped and t.expected is not None and t.current is not None and t.expected > t.current:
        rate = asm.get(A.RECOVERY_RATE)
        lost = t.expected - t.current
        k = lost * margin.value / 100
        n.effect_lo, n.effect_mid, n.effect_hi = k * rate.low, k * rate.value, k * rate.high
        n.effect_basis = (f"매출 회복: 줄어든 수량 {lost:,.0f}(기대 수준 {t.expected:,.0f} - 최근 달 {t.current:,.0f}) "
                          f"× 회복률 {rate.value:g}% × 마진 {margin.value:,.0f}원")
        n.assumptions = [rate.label(), margin.label()]
        return n
    rate = asm.lever_rate(lever)
    if rate is None:
        n.effect_basis = f"레버 {lever}의 증가율 가정이 없어 효과를 세지 못함"
        return n
    if t.kind == SEGMENT:
        if lever != "L1" or not t.per_person or not t.recipients:
            n.effect_basis = ("기준 수량 없음(인화 주문 자료 없음)" if lever == "L2"
                              else "기준 수량 없음(수신 동의 인원이나 필름 구매 자료 없음)")
            return n
        base, what = t.recipients * t.per_person, f"수신 동의 {t.recipients}명 × 1인 월 {t.per_person:.1f}팩"
    else:
        base = t.current
        what = f"최근 달 {'출력' if t.table == 'devices' else '주문'} {base:,.0f}" if base is not None else ""
        if base is None and type_avg and t.customer_type in type_avg:
            base, n.estimated = type_avg[t.customer_type], True
            what = f"같은 유형 평균 {base:,.0f}(추정)"
        if base is None:
            n.effect_basis = "기준 수량 없음(주문이나 출력 자료 없음)"
            return n
    k = base * margin.value / 100
    n.effect_lo, n.effect_mid, n.effect_hi = k * rate.low, k * rate.value, k * rate.high
    if lever == "L6":
        n.effect_basis = f"거래 유지: 월 이익({what} × 마진 {margin.value:,.0f}원) × 유지 확률 개선 {rate.value:g}%"
    else:
        n.effect_basis = f"{what} × 증가율 {rate.value:g}% × 마진 {margin.value:,.0f}원"
    n.assumptions = [rate.label(), margin.label()]
    return n


def type_averages(targets: list[Target]) -> dict[str, float]:
    by: dict[str, list[float]] = defaultdict(list)
    for t in targets:
        if t.kind == ACCOUNT and t.current is not None and t.customer_type:
            by[t.customer_type].append(t.current)
    return {k: sum(v) / len(v) for k, v in by.items()}


# --------------------------------------------------------------------------- 고른 결과와 처방 기록


class Pick(BaseModel):
    target: str
    action_ids: list[str]
    reason: str = ""
    case_ids: list[str] = []
    evidence_ids: list[str] = []            # 첫 액션의 근거
    second_evidence_ids: list[str] = []     # 두 번째 액션의 근거 (첫 액션이 풀지 못하는 다른 근거)
    proposed_by: str = AI


class Prescription(BaseModel):
    plan: str                                # AI | 규칙 | 무작위
    target: str
    kind: str
    customer_type: str | None
    cause_codes: list[str]
    route: str = ""
    dropped: bool = False
    action_id: str
    action_name: str = ""
    lever: str = ""
    channel: str = ""
    owner: str = ""
    discount: bool = False
    numbers: Numbers
    cases: dict = {}
    confidence: str = ""
    reason: str = ""
    case_ids: list[str] = []
    evidence_ids: list[str] = []
    status: str = SELECTED
    notes: list[str] = []
    proposed_by: str = AI


def make_prescriptions(plan: str, picks: list[Pick], targets: dict[str, Target], ref: RefData, cases: list[dict],
                       asm: Assumptions, today: date, type_avg: dict[str, float], own: list[dict] = ()) -> list[Prescription]:
    """own(33부): 우리 처방 결과 사례. 성공 가능성 계산에만 함께 센다."""
    acts = ref.actions_by_id
    rule = SuccessRule.from_ref(ref)
    out = []
    for p in picks:
        t = targets[p.target]
        _, conf_note, added = candidate_set(t, ref, cases, own)
        discount_only = ref.th.is_forbidden(K.DISCOUNT_ONLY) and all(acts[a].is_discount for a in p.action_ids)
        for i, aid in enumerate(p.action_ids):
            a = acts[aid]
            st = case_stats(list(cases) + list(own), t.cause_codes, aid)
            notes, why = [], []
            if conf_note and plan != RANDOM:
                why.append(conf_note.removeprefix(f"{LOW}: "))
            if st.with_result < rule.low_n:
                why.append(f"결과가 적힌 사례 {st.with_result}건({rule.low_n}건 미만)")
            if plan != RANDOM and len(set(t.sources)) < 2:
                why.append(f"근거 출처가 {len(set(t.sources))}곳(채널 기준)")
            if aid in added:
                why.append(own_tag(added[aid]))
            conf = f"{LOW}: " + "; ".join(why) if why else ""
            nums = fill(t, a, asm, today, type_avg=type_avg)
            nums.success_p, nums.success_basis, nums.success_n = rule.p(st), rule.basis(st), st.with_result
            if discount_only:
                notes.append("할인 단독 처방은 쓸 수 없음")
            if plan == RANDOM:
                notes.append("무작위 추천(원인 코드를 보지 않음, D5 비교용)")
            elif aid in added:
                notes.append(own_tag(added[aid]))
            elif is_companion(a, t):
                notes.append("원인 코드 밖 액션. 할인 액션과 함께 쓰려고 붙인 후보")
            out.append(Prescription(
                status=BLOCKED if discount_only else SELECTED, plan=plan, target=t.target, kind=t.kind, customer_type=t.customer_type, cause_codes=t.cause_codes,
                route=t.route, dropped=t.dropped, action_id=aid, action_name=a.name or "", lever=a.lever or "",
                channel=a.channel or "", owner=a.owner or "", discount=bool(a.is_discount),
                numbers=nums,
                cases={"n": st.n, "with_result": st.with_result, "success": st.success, "ids": st.ids},
                confidence=conf, reason=p.reason, case_ids=p.case_ids,
                evidence_ids=p.second_evidence_ids if i == 1 and p.second_evidence_ids else p.evidence_ids, notes=notes,
                proposed_by=p.proposed_by))
    return out


def plan_totals(rx: list[Prescription]) -> dict:
    """고른 처방의 합계. 기대 효과는 액션마다 따로 센 값이라 같은 대상의 두 액션은 더하지 않고 큰 쪽만 센다."""
    sel = [p for p in rx if p.status == SELECTED]
    best: dict[str, Prescription] = {}
    for p in sel:
        if p.numbers.effect_mid is not None and (p.target not in best or
                                                 p.numbers.effect_mid > best[p.target].numbers.effect_mid):
            best[p.target] = p
    return {"selected": len(sel), "held": sum(p.status == OVER_LIMIT for p in rx),
            "blocked": sum(p.status == BLOCKED for p in rx), "targets": len({p.target for p in sel}),
            "cost": sum(p.numbers.cost for p in sel),
            "effect_lo": sum(p.numbers.effect_lo for p in best.values()),
            "effect_mid": sum(p.numbers.effect_mid for p in best.values()),
            "effect_hi": sum(p.numbers.effect_hi for p in best.values())}


# --------------------------------------------------------------------------- 실행 한도와 할인 검사


class Limits(BaseModel):
    visits_cap: int
    sends_cap: int
    visits_used: int = 0
    sends_used: int = 0
    basis: list[str] = []
    demo: list[str] = []                     # 시연용으로 바꾼 가정


def limits_of(asm: Assumptions) -> Limits:
    head, per, share = asm.get(A.SALES_HEADCOUNT), asm.get(A.SALES_VISITS_PER_MONTH), asm.get(A.RX_VISIT_SHARE)
    sends = asm.get(A.MONTHLY_SEND_LIMIT)
    cap = math.floor(head.value * per.value * share.value / 100 + 1e-9)
    demo = [x.label() for x in (head, per, share, sends) if x.demo]
    return Limits(visits_cap=cap, sends_cap=int(sends.value), demo=demo,
                  basis=[f"처방용 영업 방문 {cap}회 = {head.label()} × {per.label()} × {share.label()}",
                         f"개인 발송 {int(sends.value):,}건 = {sends.label()}"])


def discount_rules(ref: RefData) -> tuple[float, bool]:
    """(한 고객 처방 안의 할인 액션 비율 상한, 할인 단독 처방 금지 여부). 설정값 표에서 읽는다."""
    return ref.th.ratio(K.DISCOUNT_MAX_SHARE), ref.th.is_forbidden(K.DISCOUNT_ONLY)


def apply_limits(rx: list[Prescription], limits: Limits, *, discount_share: float = 0.5,
                 discount_only_banned: bool = True) -> Limits:
    """비용 대비 기대 효과가 큰 순서로 한도 안에서 고른다. 본사 실행은 한도에 세지 않는다.
    그다음 대상마다 할인 검사: 한 고객 처방 안의 할인 액션은 비율 상한 이하, 할인 단독은 금지
    (함께 쓸 할인 아닌 액션이 한도로 보류돼 할인만 남은 경우도 보류)."""
    lim = limits.model_copy()
    order = sorted([p for p in rx if p.status == SELECTED],
                   key=lambda p: (-p.numbers.ratio, -(p.numbers.effect_mid or 0), p.target, p.action_id))
    for p in order:
        v, s = p.numbers.visits, p.numbers.sends
        if lim.visits_used + v > lim.visits_cap:
            p.status = OVER_LIMIT
            p.notes.append(f"처방용 영업 방문 한도 {lim.visits_cap}회를 넘음 (이미 {lim.visits_used}회)")
            continue
        if lim.sends_used + s > lim.sends_cap:
            p.status = OVER_LIMIT
            p.notes.append(f"월 개인 발송 한도 {lim.sends_cap:,}건을 넘음 (이미 {lim.sends_used:,}건, 이번 {s:,}건)")
            continue
        lim.visits_used += v
        lim.sends_used += s
    by: dict[str, list[Prescription]] = defaultdict(list)
    for p in order:
        if p.status == SELECTED:
            by[p.target].append(p)
    for mine in by.values():
        disc = sorted([p for p in mine if p.discount], key=lambda p: (p.numbers.ratio, p.action_id))
        if not disc:
            continue
        if discount_only_banned and len(disc) == len(mine):
            drop, why = disc, "함께 쓸 할인 아닌 액션이 없어 할인 단독 처방이 되므로 보류"
        else:
            drop = disc[:max(0, len(disc) - math.floor(len(mine) * discount_share + 1e-9))]
            why = f"한 고객 처방 안의 할인 액션이 {discount_share * 100:.0f}%를 넘어 보류"
        for p in drop:
            p.status = OVER_LIMIT
            p.notes.append(why)
            lim.visits_used -= p.numbers.visits
            lim.sends_used -= p.numbers.sends
    return lim


# --------------------------------------------------------------------------- AI 고르기의 입력과 검사


class RxPick(BaseModel):
    target: str
    action_ids: list[str]
    reason: str
    case_ids: list[str]
    evidence_ids: list[str]
    second_evidence_ids: list[str]


class RxBatch(BaseModel):
    picks: list[RxPick]
    note: str


SYSTEM = """너는 한국후지필름 영업 처방을 조합한다. 대상마다 아래 '후보 액션'에서 액션 ID를 1개나 2개 고른다.

고르는 기준
- 근거 글(<data> 안)과 원인 코드에 가장 직접 맞는 액션 하나를 먼저 고른다
- 두 번째 액션은 첫 액션이 풀지 못하는 다른 근거 글이 있을 때만 붙인다. 같은 문제를 다른 방법으로 한 번 더 다루는
  것은 두 번째 액션의 이유가 아니다. 그런 근거가 없으면 액션은 하나만 고른다
- 성공한 사례가 있는 액션을 먼저 본다. 사례 ID는 후보 줄에 적힌 것만 쓴다
- 기대 효과와 비용은 코드가 이미 센 값이다. 비교만 하고 새 수치를 만들지 않는다
- 할인 액션만으로 처방하지 않는다. 할인 액션을 고르면 할인이 아닌 액션을 함께 고른다
- 같은 효과라면 비용이 낮고 실행이 빠른 쪽

출력
- picks: 대상마다 하나. target은 대상 이름 그대로, action_ids는 후보 ID만
- reason: 한 줄. 왜 이 액션이 이 원인에 맞는지. 입력에 없는 수치는 쓰지 않는다
- case_ids: 근거로 삼은 사례 ID (없으면 빈 목록)
- evidence_ids: 첫 액션의 근거 글 ID (<data id>, 없으면 빈 목록)
- second_evidence_ids: 두 번째 액션을 고른 경우에만, 첫 액션이 풀지 못하는 그 다른 근거 글 ID. evidence_ids와 겹치면 안 됨.
  액션이 하나면 빈 목록
- note: 특이 사항 한 줄. 없으면 빈 문자열
"""


def _won(v: float | None) -> str:
    return "계산 불가" if v is None else f"{v:,.0f}원"


def target_block(t: Target, cands: list[Any], nums: dict[str, Numbers], stats: dict[str, CaseStats],
                 codebook: dict[str, str], rule: SuccessRule | None = None, added: dict[str, int] | None = None) -> str:
    causes = ", ".join(f"{c} {codebook.get(c, '')}".strip() for c in t.cause_codes) or "없음"
    lines = [f"대상 {t.target} ({t.kind}, {t.customer_type}) 원인 {causes}"]
    if t.reason:
        lines.append(f"오케스트레이터 이유: {t.reason}")
    if t.dropped and t.expected is not None and t.current is not None:
        lines.append(f"매출: 최근 달 {t.current:,.0f}, 계절 보정한 기대 수준 {t.expected:,.0f}")
    if t.kind == SEGMENT:
        lines.append(f"수신 동의 인원 {t.recipients}명")
    if t.evidence:
        lines.append("근거")
        lines += [quote(e.get("text", ""), e.get("id"), e.get("source")) for e in t.evidence[:3]]
    lines.append("후보 액션")
    for a in cands:
        n = nums[a.action_id]
        own_in = (added or {}).get(a.action_id)
        tags = [x for x in ("기본 템플릿" if a.is_default_template else "", "할인" if a.is_discount else "",
                            own_tag(own_in) if own_in else "",
                            "할인과 함께 쓸 후보(원인 코드 밖)" if is_companion(a, t) and not own_in else "") if x]
        sp = f" | 성공 가능성 {(rule or SuccessRule()).p(stats[a.action_id]) * 100:.0f}%"
        from axagent.decide import retention as rt

        eff = (f"{rt.TAG} {_won(n.effect_lo)}~{_won(n.effect_hi)}({rt.months_of(n.effect_basis)}개월 합)"
               if rt.is_retention_basis(n.effect_basis) else f"기대 효과 월 {_won(n.effect_lo)}~{_won(n.effect_hi)}")
        lines.append(f"- {a.action_id} {a.name} | {a.channel} | 비용 {_won(n.cost)} | {eff} | "
                     f"{stats[a.action_id].text()}{sp}" + (f" | {', '.join(tags)}" if tags else ""))
    return "\n".join(lines)


_NUM_UNIT = re.compile(r"(\d[\d,.]*)\s*(원|%|건|회|매|팩|명)")


def check_picks(out: RxBatch, block_of: dict[str, str], cand_ids: dict[str, set[str]], targets: dict[str, Target],
                case_ids: set[str], ref: RefData) -> tuple[dict[str, Pick], list[str]]:
    """받아 줄 고르기와 문제 목록. 문제는 'target: 설명'."""
    ok, problems, seen = {}, [], set()
    acts = ref.actions_by_id
    for p in out.picks:
        t = match_target(p.target, block_of) or p.target.strip()
        if t not in block_of:
            problems.append(f"{t}: 이 묶음의 대상이 아님")
            continue
        if t in seen:
            problems.append(f"{t}: 같은 대상을 두 번 고름")
            continue
        seen.add(t)
        mine = []
        ids = list(dict.fromkeys(a.strip() for a in p.action_ids))
        if not 1 <= len(ids) <= MAX_ACTIONS:
            mine.append(f"액션은 1~{MAX_ACTIONS}개 (지금 {len(ids)}개)")
        bad = [a for a in ids if a not in cand_ids[t]]
        if bad:
            where = "액션 목록에 없음" if any(a not in acts for a in bad) else "이 대상의 후보가 아님"
            mine.append(f"{', '.join(bad)}: {where}")
        good = [a for a in ids if a in cand_ids[t]]
        if good and all(acts[a].is_discount for a in good) and ref.th.is_forbidden(K.DISCOUNT_ONLY):
            mine.append("할인 단독 처방은 쓸 수 없음")
        if miss := [c for c in p.case_ids if c not in case_ids]:
            mine.append(f"사례집에 없는 사례 ID: {', '.join(miss)}")
        if miss := [e for e in p.evidence_ids + p.second_evidence_ids if e not in targets[t].evidence_ids]:
            mine.append(f"이 대상의 근거가 아닌 글 ID: {', '.join(miss)}")
        if len(ids) == 2:
            if not p.second_evidence_ids:
                mine.append("두 번째 액션의 근거(second_evidence_ids)가 없음. 첫 액션이 풀지 못하는 다른 근거가 없으면 "
                            "액션은 하나만")
            elif set(p.second_evidence_ids) & set(p.evidence_ids):
                mine.append("두 번째 액션의 근거가 첫 액션의 근거와 겹침")
        if not p.reason.strip():
            mine.append("이유가 비어 있음")
        for num, unit in _NUM_UNIT.findall(p.reason):
            if num not in block_of[t]:
                mine.append(f"입력에 없는 수치 '{num}{unit}'")
        if mine:
            problems += [f"{t}: {m}" for m in mine]
            continue
        ok[t] = Pick(target=t, action_ids=ids, reason=p.reason.strip(), case_ids=p.case_ids,
                     evidence_ids=p.evidence_ids, second_evidence_ids=p.second_evidence_ids if len(ids) == 2 else [])
    for t in block_of:
        if t not in seen:
            problems.append(f"{t}: 고른 액션이 없음")
    return ok, problems


# --------------------------------------------------------------------------- 규칙 기반과 무작위 (D5 비교용)


def _with_non_discount(first, pool: list[Any]) -> list[str]:
    ids = [first.action_id]
    if first.is_discount:
        other = next((a for a in pool if not a.is_discount and a.action_id != first.action_id), None)
        if other is not None:
            ids.append(other.action_id)
    return ids


def rule_ranking(t: Target, ref: RefData, cases: list[dict], exclude: set[str] | None = None,
                 own: list[dict] = ()) -> list[Any]:
    """D5 규칙 기반 추천 순서. 학습 기간 사례집에서 그 원인 코드에 가장 많이 쓰인 액션 순서, 모자라면 기본 템플릿
    (액션 목록 순서). 후보는 고객 유형과 원인 코드가 맞는 액션. 평가용으로 뗀 사례는 사례집에 없다."""
    from collections import Counter

    cands, _, added = candidate_set(t, ref, cases, own)
    cands = [a for a in cands if a.action_id not in (exclude or set())]
    used = Counter(aid for c in cases if set(c.get("cause_codes") or []) & set(t.cause_codes)
                   for aid in c.get("action_ids") or [])
    order = {a.action_id: i for i, a in enumerate(ref.all_actions)}
    ranked = sorted([a for a in cands if used[a.action_id]], key=lambda a: (-used[a.action_id], order[a.action_id]))
    # 34부: 사례집 액션 다음에 우리 처방 결과로 들어온 후보(성공 많은 순), 그다음 기본 템플릿
    mine = sorted([a for a in cands if a.action_id in added and a not in ranked],
                  key=lambda a: (-added[a.action_id], order[a.action_id]))
    return ranked + mine + [a for a in cands if not used[a.action_id] and a.is_default_template and a not in mine]


def rule_pick(t: Target, ref: RefData, cases: list[dict], exclude: set[str] | None = None,
              own: list[dict] = ()) -> Pick | None:
    """규칙 기반 추천(D5): 사례집 최다 액션, 모자라면 기본 템플릿. 할인 액션이면 할인이 아닌 다음 후보를 하나 더 붙인다."""
    ranked = rule_ranking(t, ref, cases, exclude, own)
    if not ranked:
        return None
    return Pick(target=t.target, action_ids=_with_non_discount(ranked[0], ranked), proposed_by=RULE,
                reason="사례집에서 가장 많이 쓰인 액션(모자라면 기본 템플릿)")


def random_pick(t: Target, ref: RefData, seed: str) -> Pick | None:
    """고객 유형에 맞는 액션 중 무작위 하나 (원인 코드는 보지 않음). 씨앗은 실행 번호와 대상."""
    pool = [a for a in ref.actions if _fits_type(a, t)]
    if not pool:
        return None
    rng = random.Random(f"{seed}:{t.target}")
    first = rng.choice(pool)
    rest = [a for a in pool if not a.is_discount and a.action_id != first.action_id]
    ids = [first.action_id] + ([rng.choice(rest).action_id] if first.is_discount and rest else [])
    return Pick(target=t.target, action_ids=ids, reason="무작위 추천 (비교용)", proposed_by=RANDOM)


# --------------------------------------------------------------------------- 묶음 실행


@dataclass
class RxResult:
    picks: dict[str, Pick]
    meta: dict


def run_batch(no: int, batch: list[Target], *, ref: RefData, cases: list[dict], asm: Assumptions, today: date,
              type_avg: dict[str, float], ask: Callable[[str], tuple[RxBatch, dict]] | None,
              exclude: dict[str, set[str]] | None = None, feedback: dict[str, str] | None = None,
              own: list[dict] = ()) -> RxResult:
    """exclude와 feedback은 검토 에이전트(M12)가 반려해 다시 고를 때 쓴다. 반려된 액션은 후보에서 빼고 사유를 붙인다."""
    codebook = {c.code_id: c.name or "" for c in ref.cause_codes}
    blocks, cand_ids = {}, {}
    for t in batch:
        cands, _, added = candidate_set(t, ref, cases, own)
        cands = [a for a in cands if a.action_id not in (exclude or {}).get(t.target, set())]
        nums = {a.action_id: fill(t, a, asm, today, type_avg=type_avg) for a in cands}
        stats = {a.action_id: case_stats(list(cases) + list(own), t.cause_codes, a.action_id) for a in cands}
        cand_ids[t.target] = {a.action_id for a in cands}
        blocks[t.target] = target_block(t, cands, nums, stats, codebook, SuccessRule.from_ref(ref), added=added)
        if (feedback or {}).get(t.target):
            blocks[t.target] += f"\n검토 반려 사유 (반려된 액션은 후보에서 뺐다)\n{feedback[t.target]}"
    targets = {t.target: t for t in batch}
    case_ids = {c["id"] for c in list(cases) + list(own)}
    meta: dict[str, Any] = {"batch": no, "targets": [t.target for t in batch], "model_calls": 0, "cost": 0.0,
                            "retried": False, "problems_first": [], "problems_final": [], "mode": "AI" if ask else "규칙"}
    no_cands = [t for t in batch if not cand_ids[t.target]]
    askable = {k: v for k, v in blocks.items() if cand_ids[k]}
    ok: dict[str, Pick] = {}
    if ask and askable:
        text = "\n\n".join(askable.values())
        try:
            out, m = ask(text)
            meta["model_calls"] += m.get("model_calls", 1)
            meta["cost"] += m.get("cost") or 0.0
            ok, problems = check_picks(out, askable, cand_ids, targets, case_ids, ref)
            meta["problems_first"] = problems
            bad = [k for k in askable if k not in ok]
            if bad:
                meta["retried"] = True
                retry = ("\n\n".join(askable[k] for k in bad) + "\n\n지난 답에 아래 문제가 있었다. 이 대상들만 다시 고른다.\n"
                         + "\n".join(f"- {p}" for p in problems if p.split(":")[0] in bad))
                out2, m2 = ask(retry)
                meta["model_calls"] += m2.get("model_calls", 1)
                meta["cost"] += m2.get("cost") or 0.0
                ok2, problems2 = check_picks(out2, {k: askable[k] for k in bad}, cand_ids, targets, case_ids, ref)
                ok.update(ok2)
                meta["problems_final"] = problems2
        except Exception as e:  # noqa: BLE001
            from axagent.llm.budget import BudgetExceeded

            if isinstance(e, BudgetExceeded):
                meta["budget_stopped"] = str(e)[:200]
                meta["unfinished"] = [k for k in askable if k not in ok]
                return RxResult(ok, meta)
            meta["fallback"] = f"{type(e).__name__}: {str(e)[:160]}. 규칙 기반으로 대신함"
            meta["mode"] = "규칙(AI 실패)"
    # AI가 끝내 못 고른 대상과 AI를 쓰지 않는 실행은 규칙 기반으로
    for t in batch:
        if t.target not in ok and t not in no_cands:
            p = rule_pick(t, ref, cases, (exclude or {}).get(t.target), own)
            if p is not None:
                if ask and "fallback" not in meta:
                    p.reason = "AI 고르기가 검사를 통과하지 못해 기본 템플릿으로 대신함"
                ok[t.target] = p
    meta["no_candidates"] = [t.target for t in no_cands]
    # 모델이 낸 순서나 다시 묻기 순서가 아니라 입력(대상) 순서로
    return RxResult({t.target: ok[t.target] for t in batch if t.target in ok}, meta)
