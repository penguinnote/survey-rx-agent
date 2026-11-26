"""사각지대 점수와 요약 목록 (M7). 전부 코드가 한다.

대상은 거래처(기업과 제휴처, 키오스크와 사진관)다. 개인 고객은 세그먼트로 요약만 한다(휴면 판정은 B6).
진단 회차는 학습 기간의 마지막 회차다. 평가 회차 자료는 쓰지 않는다.

신호 네 가지 (각각 0~1, 점수는 쓸 수 있는 신호 값의 평균)
- 응답 지연: 발송 시각(없으면 회차 시작)부터 응답까지 걸린 시간이 그 고객의 평소 값과 같은 유형의 중앙값보다 늦은 만큼.
  늦은 고객끼리 늦은 정도의 순위로 0~1을 준다.
- 형식적 응답: 품질 필터에 걸린 제출(같은 답 반복, 너무 빠름), 회차마다 똑같은 응답.
  높은 점수 일관 응답(모두 척도 최고값)은 그것만으로는 형식적 응답이 아니다. 아래 둘 중 하나일 때만 센다.
  1) 그 고객이 지난 회차에는 고르게 답했는데 이번에만 모두 최고값
  2) 내용 어긋남 근거(영업 메모나 자유응답의 원인 코드, 매출 지표 하락)가 함께 있음
- 내용 어긋남: 설문 만족도가 높은데 영업 메모나 자유응답에 원인 코드가 있거나 매출 지표가 떨어짐. 값은 만족도(0~1).
  매출 지표 하락은 M3의 계절 보정 방식대로 본다. 13개월 이상이면 전년 같은 달 대비, 미만이면 같은 시기 같은 유형
  평균 대비. 비교 값이 설정값 표의 '매출 지표 하락 기준'(기본 10%) 이상 떨어지면 하락이다.
- 구조적 공백: 진단 회차 무응답(빈 응답 포함), 인터뷰 무응답, 응답 기록이 아예 없음.

쓸 수 없는 신호
- 데이터에 없어 계산할 수 없는 신호는 0으로 넣지 않고 평균에서 뺀다. 고객 유형별로 정한다.
  응답 지연은 응답 시각이 없으면, 형식적 응답은 척도 답과 소요 시간이 없으면,
  내용 어긋남은 척도 답이 없거나 근거(영업 메모, 자유응답, 매출 지표)가 모두 없으면 뺀다. 구조적 공백은 늘 쓴다.
- 어떤 신호를 썼는지는 데이터 판정 승인 카드와 요약 목록에 보인다.

세 단계 판정 (기준은 설정값 표)
- 점수 상위 20% 주의, 10% 사각지대, 5% 끊김. 점수가 0이면 판정하지 않는다(정상).
- 두 회차 연속 무응답이면 점수와 관계없이 끊김. 인터뷰 무응답도 그 회차의 무응답으로 센다.
  무응답 한 번(구조적 공백 신호만 있음)으로는 점수가 상위 5%여도 끊김이 아니라 사각지대로 둔다(S11).
- 백분위는 고객 유형별로 센다. 한 유형이 50곳 미만이면 거래처 전체를 합쳐 센다.
- 학습 회차가 하나뿐이면 축소 진단: 평소 값 비교, 연속 무응답, 회차 간 같은 응답을 보지 않는다.

심층 조사 후보 (D3)
- 상한은 15곳, 거래처가 150곳 미만이면 거래처 수의 10%.
- 점수 상위(상한의 3배)와 나머지에서 무작위 일부(상한의 3분의 1)를 넘긴다.

요약 목록에는 고객 코드(가명)와 등급 값만 담는다. 원문과 실명은 넣지 않는다.
"""

from __future__ import annotations

import math
import random
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from axagent.ingest.mapping import normalize_customer_type
from axagent.ingest.profile import SEASONAL_YOY, months_between, seasonal_method, to_date
from axagent.ingest.responses import CHAT, EMPTY, ResponseBook, _NUM, question_types, scale_tops
from axagent.refdata import K, RefData
from axagent.schemas import BlindSpotReason, BlindSpotStage

from axagent.refdata import ACCOUNT_TYPES  # noqa: E402  (고객 유형 설정 파일)
PERSONAL = "개인 고객"
ALL_ACCOUNTS = "거래처 전체"

LATE, FORMAL, MISMATCH, GAP = (BlindSpotReason.LATE_RESPONSE, BlindSpotReason.PERFUNCTORY,
                               BlindSpotReason.MISMATCH, BlindSpotReason.STRUCTURAL_GAP)
STAGE_ORDER = {BlindSpotStage.CUT: 3, BlindSpotStage.BLIND: 2, BlindSpotStage.WATCH: 1, BlindSpotStage.NORMAL: 0}


@dataclass(frozen=True)
class BlindSpotRules:
    watch_top: float
    blind_top: float
    cut_top: float
    min_group: int
    cut_consecutive: int
    straight_min: int
    deep_cap: int
    deep_cap_ratio: float
    deep_cap_min_accounts: int
    candidate_multiple: float
    random_share: float
    metric_drop: float

    @classmethod
    def from_ref(cls, ref: RefData) -> BlindSpotRules:
        th = ref.th
        return cls(watch_top=th.ratio(K.WATCH_TOP), blind_top=th.ratio(K.BLIND_TOP), cut_top=th.ratio(K.CUT_TOP),
                   min_group=th.int(K.PERCENTILE_MIN_GROUP), cut_consecutive=th.int(K.CUT_CONSECUTIVE),
                   straight_min=th.int(K.STRAIGHT_MIN), deep_cap=th.int(K.DEEP_CAP),
                   deep_cap_ratio=th.ratio(K.DEEP_CAP_RATIO), deep_cap_min_accounts=th.int(K.DEEP_CAP_MIN_ACCOUNTS),
                   candidate_multiple=th.num(K.CANDIDATE_MULTIPLE), random_share=th.ratio(K.RANDOM_SHARE),
                   metric_drop=th.ratio(K.METRIC_DROP))


class BlindSpotRow(BaseModel):
    code: str
    customer_type: str
    stage: BlindSpotStage
    score: float
    top_share: float | None              # 점수 상위 몇 %인가 (0~1). 점수가 0이면 None
    group: str                           # 백분위를 센 묶음 (고객 유형 이름 또는 거래처 전체)
    signals: dict[str, float]            # 쓴 신호 이름(한글) → 0~1. 쓸 수 없는 신호는 넣지 않는다
    unavailable_signals: list[str] = []  # 데이터에 없어 평균에서 뺀 신호
    reasons: list[str]                   # 사람이 읽는 이유. 원문은 넣지 않는다
    consistent_high: bool = False        # 높은 점수 일관 응답 (형식적 응답과 따로 구분)
    consecutive_missing: int = 0
    missing_rounds: list[str] = []
    evidence_ids: list[str] = []         # 근거 ID (원인 코딩 글 ID 등)
    reduced: bool = False
    metric_change: float | None = None   # 계절 보정한 매출 지표 변화율 (-0.25면 25% 하락)
    metric_basis: str | None = None      # 비교 방식
    metric_current: float | None = None  # 가장 최근 달 수량 (주문 수량 또는 출력 매수)
    metric_expected: float | None = None  # 계절 보정한 기대 수준 (전년 같은 달, 또는 앞선 달 평균 × 유형 계절 지수)
    metric_table: str | None = None      # orders | devices
    risk: dict | None = None             # 새 위험 점수(학습했을 때만): prob, contrib(신호별 기여도), used_for_rank (11/21 6부)


@dataclass
class BlindSpotResult:
    rows: list[BlindSpotRow]
    diagnosis_round: str | None
    train_rounds: list[str]
    reduced: bool
    notes: list[str]
    availability: dict[str, dict[str, Any]] = None   # 고객 유형 → 쓴 신호, 뺀 신호와 이유


# --------------------------------------------------------------------------- 도움 함수


def _dt(v: Any) -> datetime | None:
    if v in (None, ""):
        return None
    try:
        return datetime.fromisoformat(str(v))
    except ValueError:
        return None


def _type(v: Any) -> str | None:
    try:
        return normalize_customer_type(v)
    except ValueError:
        return None


def _hours(a: datetime, b: datetime) -> float:
    return (a - b).total_seconds() / 3600


def _scale_answers(rows: Iterable[dict], qtypes: dict) -> dict[str, float]:
    out = {}
    for r in rows:
        a = str(r.get("answer") or "")
        if qtypes.get((str(r["round"]), str(r["question_id"]))) == "척도" and _NUM.match(a):
            out[str(r["question_id"])] = float(a)
    return out


def _monthly(rows: Iterable[dict], date_field: str, value_fields: tuple[str, ...]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in rows:
        code, d = r.get("customer_code"), str(r.get(date_field) or "")[:7]
        if not code or not d:
            continue
        v = next((r.get(f) for f in value_fields if r.get(f) not in (None, "")), None)
        if v is not None:
            out[str(code)][d] += float(v)
    return out


def _shift_month(m: str, k: int) -> str:
    n = int(m[:4]) * 12 + int(m[5:7]) - 1 + k
    return f"{n // 12:04d}-{n % 12 + 1:02d}"


def metric_changes(series: dict[str, dict[str, float]], codes: Iterable[str], method: str | None
                   ) -> dict[str, tuple[float, str]]:
    """같은 유형 거래처들의 가장 최근 달 매출 지표 변화율. 코드 → (변화율, 비교 방식 설명).

    - 전년 같은 달 대비: 가장 최근 달 ÷ 12개월 전 같은 달 - 1
    - 같은 시기 같은 유형 평균 대비: (그 거래처의 최근 달 ÷ 앞선 달 평균) ÷ (같은 유형 합계의 같은 비율) - 1.
      같은 시기에 유형 전체가 함께 줄었다면(계절 영향) 그만큼은 하락으로 보지 않는다.
    기록이 없는 달은 0으로 본다. 비교할 기준값이 0이면 그 거래처는 계산하지 않는다.
    """
    codes = [c for c in codes if c in series]
    months = sorted({m for c in codes for m in series[c]})
    if len(months) < 2 or method is None:
        return {}
    last = months[-1]
    out: dict[str, tuple[float, str]] = {}
    if method == SEASONAL_YOY:
        prev = _shift_month(last, -12)
        if prev < months[0]:
            return {}
        for c in codes:
            v0 = series[c].get(prev, 0.0)
            if v0 > 0:
                out[c] = (series[c].get(last, 0.0) / v0 - 1, f"전년 같은 달({prev}) 대비")
        return out
    base = months[:-1]
    tot_base = sum(series[c].get(m, 0.0) for c in codes for m in base) / len(base)
    tot_last = sum(series[c].get(last, 0.0) for c in codes)
    if tot_base <= 0 or tot_last <= 0:
        return {}
    type_idx = tot_last / tot_base
    for c in codes:
        b = sum(series[c].get(m, 0.0) for m in base) / len(base)
        if b > 0:
            out[c] = ((series[c].get(last, 0.0) / b) / type_idx - 1,
                      f"같은 시기 같은 유형 평균 대비({last}, 앞선 {len(base)}개월과 비교)")
    return out


def metric_levels(series: dict[str, dict[str, float]], codes: Iterable[str], method: str | None
                  ) -> dict[str, tuple[float, float]]:
    """metric_changes와 같은 비교에서 쓴 수준. 코드 → (최근 달 수량, 계절 보정한 기대 수준).
    처방(M9)의 매출 회복 효과는 기대 수준과 최근 달의 차이로 센다."""
    codes = [c for c in codes if c in series]
    months = sorted({m for c in codes for m in series[c]})
    if len(months) < 2 or method is None:
        return {}
    last = months[-1]
    if method == SEASONAL_YOY:
        prev = _shift_month(last, -12)
        if prev < months[0]:
            return {}
        return {c: (series[c].get(last, 0.0), series[c][prev]) for c in codes if series[c].get(prev, 0.0) > 0}
    base = months[:-1]
    tot_base = sum(series[c].get(m, 0.0) for c in codes for m in base) / len(base)
    tot_last = sum(series[c].get(last, 0.0) for c in codes)
    if tot_base <= 0 or tot_last <= 0:
        return {}
    type_idx = tot_last / tot_base
    out = {}
    for c in codes:
        b = sum(series[c].get(m, 0.0) for m in base) / len(base)
        if b > 0:
            out[c] = (series[c].get(last, 0.0), b * type_idx)
    return out


def signal_availability(responses: Iterable[dict], memos: Iterable[dict] = (), *, customers: Iterable[dict] = (),
                        profiles: Iterable[dict] = (), cause_results: Iterable[dict] = (),
                        metric_methods: dict[str, str] | None = None) -> dict[str, dict[str, Any]]:
    """고객 유형별로 쓸 수 있는 신호. 유형 → {"used": [신호], "unavailable": {신호: 이유}, "mismatch_sources": [...]}.

    metric_methods(유형 → 계절 보정 방식)를 주면 실제로 매출 지표 변화를 계산한 유형만 매출 지표 근거로 센다.
    주지 않으면(데이터 판정 단계) 데이터 판정 결과의 매출 지표와 데이터 기간으로 본다.
    """
    from axagent.coding.cause import is_codable

    lookup = {str(c["customer_code"]): _type(c.get("customer_type")) for c in customers if c.get("customer_code")}
    by_type: dict[str, list[dict]] = defaultdict(list)
    for r in responses:
        t = _type(r.get("customer_type")) or lookup.get(str(r.get("customer_code") or ""))
        if t in ACCOUNT_TYPES:
            by_type[t].append(r)
    memo_types = Counter(lookup.get(str(m.get("customer_code") or "")) for m in memos if str(m.get("content") or "").strip())
    prof = {p["customer_type"]: p for p in profiles}
    cause_kinds: dict[str, set[str]] = defaultdict(set)
    for x in cause_results:
        t = _type(x.get("customer_type")) or lookup.get(str(x.get("customer_code") or ""))
        if t and x.get("kind"):
            cause_kinds[t].add(x["kind"])
    out = {}
    for t, rows in by_type.items():
        numeric = any(_NUM.match(str(r.get("answer") or "")) for r in rows)
        unavailable: dict[str, str] = {}
        if not any(r.get("responded_at") for r in rows):
            unavailable[LATE.label] = "응답 시각 칸이 없음"
        if not numeric and not any(r.get("duration_sec") not in (None, "") for r in rows):
            unavailable[FORMAL.label] = "척도 답과 소요 시간이 없음"
        sources = []
        if memo_types.get(t):
            sources.append("영업 메모")
        if any(r.get("channel") != CHAT and is_codable(str(r.get("answer") or "")) for r in rows):
            sources.append("자유응답")
        sources += sorted(k for k in cause_kinds.get(t, ()) if k not in sources)
        p = prof.get(t) or {}
        if metric_methods is not None:
            if t in metric_methods:
                sources.append(f"매출 지표({metric_methods[t]})")
        elif p.get("metric_table") and (p.get("data_months") or 0) >= 2:
            sources.append(f"매출 지표({p.get('seasonal_method') or '계절 보정'})")
        if not numeric:
            unavailable[MISMATCH.label] = "척도 답이 없어 만족도를 알 수 없음"
        elif not sources:
            unavailable[MISMATCH.label] = "영업 메모, 자유응답, 매출 지표가 모두 없음"
        used = [s.label for s in (LATE, FORMAL, MISMATCH, GAP) if s.label not in unavailable]
        out[t] = {"used": used, "unavailable": unavailable, "mismatch_sources": sources}
    return out


def describe_availability(av: dict[str, dict[str, Any]]) -> list[str]:
    lines = []
    for t in ACCOUNT_TYPES:
        if t not in av:
            continue
        a = av[t]
        line = f"{t}: {', '.join(a['used'])}"
        if a["unavailable"]:
            line += " (뺀 신호: " + "; ".join(f"{k} - {v}" for k, v in a["unavailable"].items()) + ")"
        lines.append(line)
    return lines


# --------------------------------------------------------------------------- 신호 모으기


def compute_blindspots(book: ResponseBook, train_rounds: list[str], rules: BlindSpotRules, *,
                       customers: list[dict] | None = None, cause_results: list[dict] | None = None,
                       orders: list[dict] | None = None, devices: list[dict] | None = None,
                       device_links: list[dict] | None = None, memos: list[dict] | None = None,
                       profiles: list[dict] | None = None,
                       interview_missing: Iterable[dict] = (),
                      extra_signals: dict[str, dict[str, Any]] | None = None) -> BlindSpotResult:
    rounds = [r for r in book.order if r in set(train_rounds)]
    notes: list[str] = []
    if not rounds:
        return BlindSpotResult([], None, [], True, ["학습 회차 응답이 없어 사각지대 점수를 낼 수 없음"])
    diag = rounds[-1]
    reduced = len(rounds) == 1
    if reduced:
        notes.append("학습 회차가 하나라 축소 진단: 평소 값 비교, 연속 무응답, 회차 간 같은 응답은 보지 않음")

    # 거래처 목록과 유형
    types: dict[str, str] = {}
    for c in customers or []:
        t = _type(c.get("customer_type"))
        if c.get("customer_code") and t:
            types[str(c["customer_code"])] = t
    per_round: dict[str, dict[str, dict[str, Any]]] = {}
    for r in rounds:
        rd = book.rounds[r]
        seen: dict[str, dict[str, Any]] = defaultdict(lambda: {"rows": [], "flags": [], "marks": []})
        for row in rd.rows + rd.flagged_rows:
            if row.get("customer_code"):
                seen[str(row["customer_code"])]["rows"].append(row)
                if row.get("customer_type"):
                    types.setdefault(str(row["customer_code"]), _type(row["customer_type"]) or "")
        for f in rd.flags:
            if f.get("customer_code"):
                seen[str(f["customer_code"])]["flags"].append(f)
                types.setdefault(str(f["customer_code"]), _type(f.get("customer_type")) or "")
        for m in rd.marks:
            if m.get("customer_code"):
                seen[str(m["customer_code"])]["marks"].append(m)
        per_round[r] = seen
    accounts = sorted(c for c, t in types.items() if t in ACCOUNT_TYPES)
    if not accounts:
        return BlindSpotResult([], diag, rounds, reduced, notes + ["거래처 응답이 없어 사각지대 점수를 내지 않음"], {})
    train_rows = [x for r in rounds for x in book.rounds[r].rows + book.rounds[r].flagged_rows]
    profiles = list(profiles or [])

    imiss = {(str(x.get("customer_code")), str(x.get("round"))) for x in interview_missing}

    def responded(code: str, r: str) -> bool:
        s = per_round[r].get(code)
        if not s:
            return False
        if s["flags"] and all(f["reasons"] == [EMPTY] for f in s["flags"]) and not s["rows"]:
            return False                       # 빈 응답은 무응답으로 센다
        return True

    def missing(code: str, r: str) -> bool:
        return not responded(code, r) or (code, r) in imiss

    # 회차 시작과 응답 지연
    def round_start(r: str) -> datetime | None:
        rows = book.rounds[r].rows + book.rounds[r].flagged_rows
        for f in ("sent_at", "responded_at"):
            ds = [d for d in (_dt(x.get(f)) for x in rows) if d]
            if ds:
                return min(ds)
        return None

    starts = {r: round_start(r) for r in rounds}

    def delay(code: str, r: str) -> float | None:
        s = per_round[r].get(code)
        if not s or not s["rows"]:
            return None
        resp = [d for d in (_dt(x.get("responded_at")) for x in s["rows"]) if d]
        sent = [d for d in (_dt(x.get("sent_at")) for x in s["rows"]) if d]
        base = min(sent) if sent else starts[r]
        if not resp or base is None:
            return None
        return max(0.0, _hours(min(resp), base))

    delays = {c: delay(c, diag) for c in accounts}
    type_median = {}
    for t in ACCOUNT_TYPES:
        vals = [v for c, v in delays.items() if v is not None and types[c] == t]
        type_median[t] = statistics.median(vals) if vals else None

    # 원인 코드와 매출 지표
    causes: dict[str, list[dict]] = defaultdict(list)
    for x in cause_results or []:
        if x.get("customer_code") and x.get("codes"):
            causes[str(x["customer_code"])].append(x)
    link = {str(r["device_id"]): str(r["customer_code"]) for r in device_links or []
            if r.get("device_id") and r.get("customer_code")}
    dev_rows = [{**d, "customer_code": d.get("customer_code") or link.get(str(d.get("device_id")))} for d in devices or []]
    order_series = _monthly(orders or [], "order_date", ("quantity", "amount"))
    device_series = _monthly(dev_rows, "period", ("prints",))
    prof = {p["customer_type"]: p for p in profiles}
    changes: dict[str, tuple[float, str]] = {}
    levels: dict[str, tuple[float, float, str]] = {}
    methods: dict[str, str] = {}
    for t in ACCOUNT_TYPES:
        codes = [c for c in accounts if types[c] == t]
        table = prof.get(t, {}).get("metric_table") if prof else ("devices" if t == "키오스크와 사진관"
                                                                   and device_series else "orders")
        series = device_series if table == "devices" else order_series if table == "orders" else {}
        method = prof.get(t, {}).get("seasonal_method") if prof else None
        if method is None and series:
            months = sorted({m for c in codes if c in series for m in series[c]})
            if months:
                method = seasonal_method(months_between(to_date(months[0] + "-01"), to_date(months[-1] + "-01")))
        got = metric_changes(series, codes, method)
        if got:
            methods[t] = method
        changes.update(got)
        levels.update({c: (*v, table) for c, v in metric_levels(series, codes, method).items()})
    av = signal_availability(train_rows, memos or [], customers=[{"customer_code": c, "customer_type": t}
                                                                 for c, t in types.items()], profiles=profiles,
                             cause_results=cause_results or [], metric_methods=methods)
    notes += ["쓴 신호 " + x for x in describe_availability(av)]

    # 만족도는 진단 회차에서 통과한 척도 답을 척도 최고값으로 나눠 0~1로 본다
    diag_rows = book.rounds[diag].rows
    qtypes = question_types([x for r in rounds for x in book.rounds[r].rows + book.rounds[r].flagged_rows])
    per_q, overall = scale_tops(diag_rows, qtypes)

    raw: dict[str, dict[str, Any]] = {}
    diag_by: dict[str, list[dict]] = defaultdict(list)          # 12부: 거래처마다 진단 회차 행을 한 번에 묶음(전에는 거래처마다 전체를 훑음)
    for r in diag_rows:
        diag_by[str(r.get("customer_code"))].append(r)
    for c in accounts:
        t = types[c]
        reasons: list[str] = []
        evidence: list[str] = []
        s = per_round[diag].get(c, {"rows": [], "flags": [], "marks": []})

        # 구조적 공백
        on_panel = any(responded(c, r) for r in rounds)
        miss_rounds = [r for r in rounds if missing(c, r)]
        consecutive = 0
        if on_panel and not reduced:
            for r in reversed(rounds):
                if not missing(c, r):
                    break
                consecutive += 1
        elif on_panel and missing(c, diag):
            consecutive = 1
        gap = 0.0
        if not on_panel:
            gap = 1.0
            reasons.append("학습 기간 응답 기록이 없음 (발송 여부 모름)")
        elif missing(c, diag):
            gap = 1.0
            why = "인터뷰 무응답" if responded(c, diag) and (c, diag) in imiss else "설문 무응답"
            reasons.append(f"{diag}회차 {why}")

        # 응답 지연 (값은 뒤에서 순위로 정한다)
        d = delays[c]
        own_prev = [v for v in (delay(c, r) for r in rounds[:-1]) if v is not None] if not reduced else []
        base = max([x for x in (statistics.median(own_prev) if own_prev else None, type_median[t]) if x is not None],
                   default=None)
        excess = (d - base) if d is not None and base is not None else 0.0

        # 내용 어긋남
        answers = _scale_answers(diag_by.get(c, []), qtypes)
        sat = (sum(v / per_q[q] for q, v in answers.items() if per_q.get(q)) / len(answers)) if answers else None
        contra = []
        coded = causes.get(c, [])
        if coded:
            kinds = sorted({x.get("kind") or "" for x in coded})
            codes = sorted({h["code"] for x in coded for h in x["codes"]})
            contra.append(f"{', '.join(kinds)}에 원인 코드 {', '.join(codes)}")
            evidence += [x["item_id"] for x in coded]
        if c in changes and changes[c][0] <= -rules.metric_drop:
            contra.append(f"{changes[c][1]} 매출 지표 {abs(changes[c][0]) * 100:.0f}% 하락")
        mismatch = round(sat, 4) if sat is not None and contra else 0.0
        if mismatch:
            reasons.append(f"설문 만족도 {sat * 100:.0f}%인데 " + "; ".join(contra))

        # 형식적 응답과 높은 점수 일관 응답
        formal_reasons = [f"{diag}회차 {', '.join(f['reasons'])}" for f in s["flags"] if f["reasons"] != [EMPTY]]
        high = bool(s["marks"])
        if not reduced and len(rounds) >= 2:
            prev = rounds[-2]
            a_prev = _scale_answers([r for r in book.rounds[prev].rows if str(r.get("customer_code")) == c], qtypes)
            common = sorted(set(a_prev) & set(answers))
            if len(common) >= rules.straight_min and all(a_prev[q] == answers[q] for q in common):
                top = overall is not None and all(answers[q] == per_q.get(q) == overall for q in common)
                if top:
                    high = True
                else:
                    formal_reasons.append(f"{prev}, {diag}회차 응답이 똑같음")
            if high and a_prev and len(set(a_prev.values())) > 1 and not formal_reasons:
                formal_reasons.append("지난 회차에는 고르게 답했는데 이번에는 모두 최고값")
        if high and contra and not formal_reasons:
            formal_reasons.append("높은 점수 일관 응답인데 내용 어긋남 근거가 있음")
        formal = 1.0 if formal_reasons else 0.0
        reasons += [f"형식적 응답: {x}" for x in formal_reasons]
        if high and not formal:
            reasons.append("높은 점수 일관 응답 (다른 신호가 없어 형식적 응답으로 보지 않음)")

        raw[c] = dict(type=t, gap=gap, excess=excess, delay=d, base=base, mismatch=mismatch, formal=formal,
                      reasons=reasons, evidence=evidence, high=high, consecutive=consecutive, missing=miss_rounds)

    # 백분위 묶음
    n_by_type = Counter(raw[c]["type"] for c in accounts)
    group = {c: raw[c]["type"] if n_by_type[raw[c]["type"]] >= rules.min_group else ALL_ACCOUNTS for c in accounts}
    small = [t for t, n in n_by_type.items() if n < rules.min_group]
    if small:
        notes.append(f"{', '.join(sorted(small))}은(는) {rules.min_group}곳 미만이라 거래처 전체를 합쳐 백분위를 셈")

    # 응답 지연 값: 같은 묶음에서 늦은 고객끼리 늦은 정도의 순위
    late_value: dict[str, float] = {}
    for g in set(group.values()):
        late = sorted((raw[c]["excess"], c) for c in accounts if group[c] == g and raw[c]["excess"] > 0)
        for i, (_, c) in enumerate(late, start=1):
            late_value[c] = round(i / len(late), 4)
    for c, v in late_value.items():
        r = raw[c]
        r["reasons"].insert(0, f"응답이 평소와 같은 유형 중앙값보다 {r['excess']:.1f}시간 늦음")

    rows: list[BlindSpotRow] = []
    scores = {}
    for c in accounts:
        r = raw[c]
        every = {LATE.label: late_value.get(c, 0.0), FORMAL.label: r["formal"], MISMATCH.label: r["mismatch"],
                 GAP.label: r["gap"]}
        used = av.get(r["type"], {}).get("used") or list(every)
        sig = {k: v for k, v in every.items() if k in used}       # 쓸 수 없는 신호는 0으로 넣지 않고 뺀다
        if extra_signals and c in extra_signals:                  # 24부: 섹터를 켠 실행만(업종 흐름 뺀 하락). 없으면 예전과 같음
            x = extra_signals[c]
            sig[x.get("label") or ADJ_LABEL] = float(x.get("signal") or 0.0)
            if x.get("reason"):
                r["reasons"].append(x["reason"])
        scores[c] = round(sum(sig.values()) / len(sig), 4)
        r["signals"] = sig
        r["unavailable"] = [k for k in every if k not in used]
    for c in accounts:
        r = raw[c]
        score = scores[c]
        members = [scores[x] for x in accounts if group[x] == group[c]]
        share = sum(1 for x in members if x >= score) / len(members) if score > 0 else None
        stage = BlindSpotStage.NORMAL
        if share is not None:
            if share <= rules.cut_top:
                stage = BlindSpotStage.CUT
            elif share <= rules.blind_top:
                stage = BlindSpotStage.BLIND
            elif share <= rules.watch_top:
                stage = BlindSpotStage.WATCH
        reasons = list(r["reasons"])
        only_gap = all(v == 0 for k, v in r["signals"].items() if k != GAP.label)
        if stage == BlindSpotStage.CUT and only_gap and r["consecutive"] < rules.cut_consecutive:
            stage = BlindSpotStage.BLIND
            reasons.append("무응답 한 번만으로는 끊김으로 보지 않음 (두 회차 연속일 때 끊김)")
        if r["consecutive"] >= rules.cut_consecutive:
            stage = BlindSpotStage.CUT
            reasons.insert(0, f"{r['consecutive']}회차 연속 무응답이라 점수와 관계없이 끊김")
        rows.append(BlindSpotRow(
            code=c, customer_type=r["type"], stage=stage, score=score, top_share=share, group=group[c],
            signals=r["signals"], unavailable_signals=r["unavailable"], reasons=reasons, consistent_high=r["high"],
            consecutive_missing=r["consecutive"], missing_rounds=r["missing"], evidence_ids=r["evidence"],
            reduced=reduced, metric_change=round(changes[c][0], 4) if c in changes else None,
            metric_basis=changes[c][1] if c in changes else None,
            metric_current=round(levels[c][0], 2) if c in levels else None,
            metric_expected=round(levels[c][1], 2) if c in levels else None,
            metric_table=levels[c][2] if c in levels else None))
    rows.sort(key=rank_key)
    return BlindSpotResult(rows, diag, rounds, reduced, notes, av)


ADJ_LABEL = "업종 흐름 뺀 하락"           # 24부 섹터 신호 이름


def rank_key(x: BlindSpotRow) -> tuple:
    """후보 순서. 단계, 점수 다음으로 동점이면 매출 하락이 큰 순서, 그다음 신호 수가 많은 순서. 이름순은 마지막에만."""
    return (-STAGE_ORDER[x.stage], -x.score, x.metric_change if x.metric_change is not None else 0.0,
            -sum(1 for v in x.signals.values() if v > 0), x.code)


# --------------------------------------------------------------------------- 심층 조사 후보 (D3)


def deep_cap(n_accounts: int, rules: BlindSpotRules) -> int:
    if n_accounts < rules.deep_cap_min_accounts:
        return max(1, math.floor(n_accounts * rules.deep_cap_ratio + 0.5))
    return rules.deep_cap


def known_problems(rows: list[BlindSpotRow], cause_results: list[dict] | None, metric_drop: float) -> dict[str, dict]:
    """확인된 문제. 원인 코드 글(설문 자유응답이나 영업 메모, C99 제외)이 있고 매출 지표가 하락 기준 이상 떨어진 거래처.

    글(설문, 영업 메모)과 매출 하락(주문, 기기 기록)이 서로 다른 출처라 D4를 이미 넘는다. 원인 코드는 근거 글이 가장 많은
    코드이고, 같은 수의 코드가 둘 이상이면 cause를 비우고 오케스트레이터로 보낸다.
    """
    fell = {r.code for r in rows if r.metric_change is not None and r.metric_change <= -metric_drop}
    texts: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for x in cause_results or []:
        code = x.get("customer_code")
        if code not in fell or x.get("kind") not in ("자유응답", "영업 메모"):
            continue
        for h in x.get("codes") or []:
            if h["code"] != "C99":
                texts[code][h["code"]].append(x["item_id"])
    out = {}
    for code, by in texts.items():
        counts = {c: len(ids) for c, ids in by.items()}
        best = max(counts.values())
        top = sorted(c for c, n in counts.items() if n == best)
        out[code] = {"cause": top[0] if len(top) == 1 else None, "tied": top if len(top) > 1 else [],
                     "counts": counts, "evidence": {c: ids for c, ids in by.items()}}
    return out


def pick_candidates(rows: list[BlindSpotRow], rules: BlindSpotRules, seed: str,
                    exclude: set[str] | None = None) -> dict[str, Any]:
    """점수 상위(상한의 배수)와 나머지에서 무작위 일부를 고른다. 무작위 몫은 기준선 치우침을 막기 위한 것.

    exclude(확인된 문제 거래처)는 빼서 남은 자리가 숨은 문제 후보에게 가게 한다. 상한은 거래처 전체 수로 정한다.
    """
    exclude = exclude or set()
    cap = deep_cap(len(rows), rules)
    n_top = math.floor(cap * rules.candidate_multiple + 0.5)
    n_rand = math.floor(cap * rules.random_share + 0.5)
    pool = [r for r in rows if r.code not in exclude]
    flagged = [r for r in pool if r.stage != BlindSpotStage.NORMAL or r.score > 0]
    top = [r.code for r in flagged[:n_top]]
    rest = [r.code for r in pool if r.code not in set(top)]
    rnd = sorted(random.Random(seed).sample(rest, min(n_rand, len(rest))))
    return {"cap": cap, "n_accounts": len(rows), "top": top, "random": rnd, "excluded_known": sorted(exclude),
            "rule": f"상한 {cap}곳, 점수 상위 {n_top}곳까지, 무작위 {n_rand}곳"
                    + (f", 확인된 문제 {len(exclude)}곳은 따로" if exclude else "")}


# --------------------------------------------------------------------------- 요약 목록


def summary_list(result: BlindSpotResult, book: ResponseBook, *, cause_results: list[dict] | None = None,
                 profiles: list[dict] | None = None) -> dict[str, Any]:
    """오케스트레이터에 넘길 요약. 고객 코드(가명)와 등급 값만 담고 원문과 실명은 넣지 않는다."""
    modes = {p["customer_type"]: p["mode"] for p in profiles or []}
    by_code: dict[str, Counter] = defaultdict(Counter)
    personal_causes: Counter = Counter()
    for x in cause_results or []:
        codes = [h["code"] for h in x.get("codes") or []]
        if x.get("customer_code"):
            by_code[str(x["customer_code"])].update(codes)
        if x.get("customer_type") == PERSONAL:
            personal_causes.update(codes)
    accounts = [{
        "code": r.code, "customer_type": r.customer_type, "stage": r.stage.value, "score": round(r.score, 3),
        "top_share": None if r.top_share is None else round(r.top_share, 3),
        "signals": [k for k, v in r.signals.items() if v > 0], "consistent_high": r.consistent_high,
        "consecutive_missing": r.consecutive_missing, "cause_codes": [c for c, _ in by_code[r.code].most_common(3)],
        "data_mode": modes.get(r.customer_type),
    } for r in result.rows]
    seg_rounds = {}
    flagged = Counter()
    high = 0
    for rnd in result.train_rounds:
        rd = book.rounds[rnd]
        seg_rounds[rnd] = len({x["submission_id"] for x in rd.rows if x.get("customer_type") == PERSONAL})
        flagged.update(x for f in rd.flags if f.get("customer_type") == PERSONAL for x in f["reasons"])
        high += sum(1 for m in rd.marks if m.get("customer_type") == PERSONAL)
    personal = {"segment": PERSONAL, "data_mode": modes.get(PERSONAL), "respondents_by_round": seg_rounds,
                "quality_flags": dict(flagged), "consistent_high": high,
                "top_causes": [{"code": c, "count": n} for c, n in personal_causes.most_common(5)]}
    return {"diagnosis_round": result.diagnosis_round, "reduced": result.reduced, "accounts": accounts,
            "segments": [personal], "stages": dict(Counter(a["stage"] for a in accounts)),
            "signals_by_type": {t: {"used": a["used"], "unavailable": a["unavailable"]}
                                for t, a in (result.availability or {}).items()}}


def describe_blindspots(result: BlindSpotResult, cands: dict[str, Any]) -> str:
    st = Counter(r.stage.value for r in result.rows)
    lines = [f"진단 회차 {result.diagnosis_round}, 거래처 {len(result.rows)}곳: "
             + ", ".join(f"{s.value} {st.get(s.value, 0)}" for s in
                         (BlindSpotStage.CUT, BlindSpotStage.BLIND, BlindSpotStage.WATCH, BlindSpotStage.NORMAL)),
             f"심층 조사 후보: {cands['rule']} → 상위 {len(cands['top'])}곳, 무작위 {len(cands['random'])}곳"]
    lines += [f"- {n}" for n in result.notes]
    return "\n".join(lines)
