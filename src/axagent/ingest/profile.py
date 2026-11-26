"""데이터 모드와 기간 (M3). 전부 코드가 한다.

고객 유형마다 DataProfile을 하나씩 만든다.

데이터 모드
- 개인 고객, 기업과 제휴처: 주문 데이터를 본다.
  주문이 없으면 '설문만', 연결률이 기준 이상이면 '설문과 주문', 미만이면 '연결 불가'.
- 키오스크와 사진관: 기기 기록의 출력량을 본다.
  연결률이 기준 이상이면 '기기 기록까지', 미만이면 '연결 불가'. 기기 기록이 없으면 주문으로 같은 판정.
- 연결률 = 설문 응답 고객 중 매출 지표 데이터(주문 또는 기기 기록)와 고객 코드로 연결된 비율.
  익명 응답도 분모에 든다. 기준값은 설정값 표의 '연결률 기준'.
- 기기 기록은 기기 기록의 고객 코드나 '기기와 거래처 연결' 표로 거래처와 잇는다. 둘 다 없으면 연결 불가.
- 연결률이 기준 이상이면 연결된 고객만 고객 단위로 분석하고, 나머지는 집계로만 쓴다.

기간
- 회차가 2개 이상이면 마지막 회차를 평가용으로 둔다(시간 분할). 주문, 기기 기록, 영업 메모는 평가 회차 시작일로 자른다.
- 회차가 1개면 응답은 모두 학습용이다(사례 분리). 결과가 적힌 사례 일부를 떼어 내는 일은 평가 단계에서 한다.
- 데이터 기간이 13개월 이상이면 계절 보정은 '전년 같은 달 대비', 미만이면 '같은 시기 같은 유형 평균 대비'.
  실제 보정 계산은 3단계 분석에서 한다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

from axagent.ingest.mapping import normalize_customer_type
from axagent.refdata import CUSTOMER_TYPES

Mode = Literal["설문만", "설문과 주문", "기기 기록까지", "연결 불가"]
SURVEY_ONLY: Mode = "설문만"
WITH_ORDERS: Mode = "설문과 주문"
WITH_DEVICES: Mode = "기기 기록까지"
UNLINKED: Mode = "연결 불가"

SEASONAL_YOY = "전년 같은 달 대비"
SEASONAL_PEER = "같은 시기 같은 유형 평균 대비"
SEASONAL_YOY_MIN_MONTHS = 13     # 전년 같은 달이 있으려면 13개월이 필요하다

EVAL_TIME_SPLIT = "시간 분할"
EVAL_HOLDOUT = "사례 분리"

KIOSK = "키오스크와 사진관"
METRIC_LABEL = {"orders": "주문", "devices": "출력량"}

SPLIT_BY_ROUND = ("responses",)
SPLIT_BY_DATE = {"orders": "order_date", "devices": "period", "sales_memos": "memo_date"}


class PeriodSplit(BaseModel):
    rounds: list[str]                 # 시간순
    train_rounds: list[str]
    eval_rounds: list[str]
    eval_start: date | None           # 기간 경계. 이날부터 평가 기간
    eval_start_source: str            # 설정값 | 발송 시각 | 응답 시각 | 없음
    evaluation_method: str            # 시간 분할 | 사례 분리
    holdout_share: float | None       # 사례 분리일 때 평가용으로 떼어 낼 비율
    monthly_tables: list[str]         # 월 단위로 보고 자른 표


class DataProfile(BaseModel):
    customer_type: str
    mode: Mode
    metric: str | None                # 주문 | 출력량. 설문만이면 None
    metric_table: str | None          # orders | devices
    respondents: int                  # 연결률 분모. 익명 응답 포함
    linked: int
    link_rate: float | None
    link_threshold: float
    linked_customers: list[str]       # 매출 지표와 연결된 응답 고객
    customer_level_customers: list[str]   # 고객 단위로 분석할 고객. 연결 불가나 설문만이면 빈 목록
    train_rounds: list[str]
    eval_rounds: list[str]
    eval_start: date | None
    data_start: date | None
    data_end: date | None
    data_months: int | None
    seasonal_method: str | None       # 매출 지표가 없으면 None
    evaluation_method: str
    profit_formula: bool              # 기기 기록까지 모드에서 이익 공식과 기기 추가, 재배치 제안을 켬
    warnings: list[str]


@dataclass
class ProfileResult:
    profiles: list[DataProfile]
    split: PeriodSplit
    train: dict[str, list[dict]]
    eval: dict[str, list[dict]]
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- 날짜와 회차


def to_date(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return datetime.fromisoformat(str(v)).date()


def months_between(start: date, end: date) -> int:
    """양 끝 달을 모두 센 개월 수. 1월~12월이면 12, 1월~다음 해 1월이면 13."""
    return (end.year - start.year) * 12 + end.month - start.month + 1


def seasonal_method(months: int | None) -> str | None:
    if months is None:
        return None
    return SEASONAL_YOY if months >= SEASONAL_YOY_MIN_MONTHS else SEASONAL_PEER


def _round_date(rows: list[dict]) -> date | None:
    """회차 시작일. 발송 시각이 있으면 그 가장 이른 날, 없으면 응답 시각의 가장 이른 날."""
    for f in ("sent_at", "responded_at"):
        ds = [to_date(r.get(f)) for r in rows if r.get(f)]
        if ds:
            return min(ds)
    return None


def _natural_key(s: str) -> tuple:
    nums = tuple(int(n) for n in re.findall(r"\d+", s))
    return (nums, s)


def order_rounds(responses: list[dict]) -> list[str]:
    """회차를 시간순으로 놓는다. 모든 회차에 날짜가 있으면 날짜로, 아니면 회차 이름의 숫자로."""
    by_round: dict[str, list[dict]] = {}
    for r in responses:
        by_round.setdefault(str(r["round"]), []).append(r)
    starts = {k: _round_date(v) for k, v in by_round.items()}
    if starts and all(starts.values()):
        return sorted(by_round, key=lambda k: (starts[k], _natural_key(k)))
    return sorted(by_round, key=_natural_key)


_Q_LABEL = re.compile(r"^\s*(?P<y>\d{2}|\d{4})\s*(?:년)?\s*(?:(?P<q>[1-4])\s*(?:Q|q|분기)|Q(?P<q2>[1-4]))\s*$")
_M_LABEL = re.compile(r"^\s*(?P<y>\d{4})\s*(?:[-./년]\s*)(?P<m>\d{1,2})\s*월?\s*$")


def round_label_date(label: str) -> date | None:
    """회차 이름이 분기나 달이면 그 시작일. 날짜가 없는 응답 파일에서 평가 회차 시작일을 정할 때만 쓴다."""
    s = str(label or "")
    if (m := _Q_LABEL.match(s)):
        y = int(m.group("y"))
        y = y + 2000 if y < 100 else y
        q = int(m.group("q") or m.group("q2"))
        return date(y, 3 * (q - 1) + 1, 1)
    if (m := _M_LABEL.match(s)) and 1 <= int(m.group("m")) <= 12:
        return date(int(m.group("y")), int(m.group("m")), 1)
    return None


def decide_split(responses: list[dict], holdout_share: float, eval_start: str | date | None = None) -> PeriodSplit:
    rounds = order_rounds(responses)
    if len(rounds) < 2:
        return PeriodSplit(rounds=rounds, train_rounds=rounds, eval_rounds=[], eval_start=None,
                           eval_start_source="없음", evaluation_method=EVAL_HOLDOUT,
                           holdout_share=holdout_share, monthly_tables=[])
    last = rounds[-1]
    if eval_start:
        start, source = to_date(eval_start), "설정값"
    else:
        eval_rows = [r for r in responses if str(r["round"]) == last]
        start = _round_date(eval_rows)
        source = "발송 시각" if any(r.get("sent_at") for r in eval_rows) else "응답 시각"
        if start is None and (start := round_label_date(last)):       # 11/22 밤 11부: '2026 3Q', '26년 3분기', '2026-03'
            source = "회차 이름"
    if start is None:
        raise ValueError(
            f"평가 회차({last})의 시작일을 정할 수 없습니다. 응답에 발송 시각이나 응답 시각이 없습니다. "
            "config에 eval_start(YYYY-MM-DD)를 넣거나 axagent put <run_id> eval_start --value '\"YYYY-MM-DD\"'로 지정하세요")
    return PeriodSplit(rounds=rounds, train_rounds=rounds[:-1], eval_rounds=[last], eval_start=start,
                       eval_start_source=source, evaluation_method=EVAL_TIME_SPLIT, holdout_share=None,
                       monthly_tables=[])


def _is_monthly(dates: list[date]) -> bool:
    return len(dates) >= 2 and all(d.day == 1 for d in dates)


def split_tables(tables: dict[str, list[dict]], split: PeriodSplit
                 ) -> tuple[dict[str, list[dict]], dict[str, list[dict]], list[str]]:
    """학습용과 평가용으로 나눈다. 평가 기간 자료는 학습 쪽에 들어가지 않는다.

    월 단위 표(날짜가 모두 1일)는 평가 시작일이 든 달부터 평가용으로 둔다. 그 달 기록에 평가 기간이 섞여 있기 때문이다.
    날짜가 없는 영업 메모는 자를 수 없어 학습용으로 두고 알린다.
    """
    train: dict[str, list[dict]] = {}
    ev: dict[str, list[dict]] = {}
    notes: list[str] = []
    train_rounds = set(split.train_rounds)
    rows = tables.get("responses") or []
    train["responses"] = [r for r in rows if str(r["round"]) in train_rounds]
    ev["responses"] = [r for r in rows if str(r["round"]) not in train_rounds]
    for name, fld in SPLIT_BY_DATE.items():
        rows = tables.get(name) or []
        if split.eval_start is None:
            train[name], ev[name] = list(rows), []
            continue
        dates = [to_date(r.get(fld)) for r in rows]
        cut = split.eval_start
        if _is_monthly([d for d in dates if d]):
            cut = date(cut.year, cut.month, 1)
            if name not in split.monthly_tables:
                split.monthly_tables.append(name)
        tr, e, undated = [], [], 0
        for r, d in zip(rows, dates):
            if d is None:
                undated += 1
                tr.append(r)
            elif d < cut:
                tr.append(r)
            else:
                e.append(r)
        train[name], ev[name] = tr, e
        if undated:
            notes.append(f"{name}: 날짜가 없는 {undated}건은 자를 수 없어 학습용으로 둠")
    return train, ev, notes


# --------------------------------------------------------------------------- 연결


def respondent_key(r: dict) -> str:
    if r.get("customer_code"):
        return str(r["customer_code"])
    if r.get("respondent_id"):
        return f"응답자:{r['respondent_id']}"
    return f"익명:{r.get('_source')}:{r.get('_row')}"


def _type_lookup(customers: list[dict]) -> dict[str, str]:
    out = {}
    for c in customers:
        if c.get("customer_code") and c.get("customer_type"):
            out[str(c["customer_code"])] = normalize_customer_type(c["customer_type"])
    return out


def device_customers(devices: list[dict], links: list[dict]) -> set[str]:
    """기기 기록과 이어지는 거래처 코드. 기기 기록의 고객 코드가 먼저, 없으면 연결 표."""
    link = {str(r["device_id"]): str(r["customer_code"]) for r in links if r.get("device_id") and r.get("customer_code")}
    out = set()
    for d in devices:
        code = d.get("customer_code") or link.get(str(d.get("device_id")))
        if code:
            out.add(str(code))
    return out


def _span(rows: list[dict], fld: str) -> tuple[date | None, date | None, int | None]:
    ds = [to_date(r.get(fld)) for r in rows if r.get(fld)]
    if not ds:
        return None, None, None
    a, b = min(ds), max(ds)
    return a, b, months_between(a, b)


# --------------------------------------------------------------------------- 판정


def build_profiles(tables: dict[str, list[dict]], *, link_threshold: float, holdout_share: float,
                   eval_start: str | date | None = None, print_margin: float | None = None) -> ProfileResult:
    responses = tables.get("responses") or []
    if not responses:
        raise ValueError("응답 표가 비어 있습니다. 매핑에서 응답 표를 지정했는지 확인하세요")
    split = decide_split(responses, holdout_share, eval_start)
    train, ev, notes = split_tables(tables, split)
    warnings = list(notes)

    orders = tables.get("orders") or []
    devices = tables.get("devices") or []
    order_codes = {str(r["customer_code"]) for r in orders if r.get("customer_code")}
    dev_codes = device_customers(devices, tables.get("device_links") or [])
    lookup = _type_lookup(tables.get("customers") or [])

    by_type: dict[str, list[dict]] = {}
    unknown = set()
    for r in responses:
        t = r.get("customer_type") or lookup.get(str(r.get("customer_code") or ""))
        if t:
            by_type.setdefault(t, []).append(r)
        else:
            unknown.add(respondent_key(r))
    if unknown:
        warnings.append(f"고객 유형을 알 수 없는 응답 고객 {len(unknown)}명은 판정에서 뺌")

    profiles = []
    for ctype in [t for t in CUSTOMER_TYPES if t in by_type]:
        rows = by_type[ctype]
        w: list[str] = []
        if ctype == KIOSK and devices:
            metric_table, codes = "devices", dev_codes
            if not dev_codes:
                w.append("기기와 거래처를 잇는 정보(기기 기록의 고객 코드나 기기와 거래처 연결 표)가 없어 연결 불가")
        elif orders:
            metric_table, codes = "orders", order_codes
        else:
            metric_table, codes = None, set()

        respondents = sorted({respondent_key(r) for r in rows})
        linked = sorted(k for k in respondents if k in codes)
        rate = len(linked) / len(respondents) if metric_table else None
        if metric_table is None:
            mode = SURVEY_ONLY
        elif len(linked) >= link_threshold * len(respondents) - 1e-9:
            mode = WITH_DEVICES if metric_table == "devices" else WITH_ORDERS
        else:
            mode = UNLINKED
        if metric_table and len(linked) == 0 and all(k.startswith(("익명:", "응답자:")) for k in respondents):
            w.append("응답에 고객 코드가 없는 익명 설문이라 연결률 0%. 지역, 기간, 채널 단위로 비교")

        fld = SPLIT_BY_DATE.get(metric_table or "", "")
        start, end, months = _span(tables.get(metric_table) or [], fld) if metric_table else (None, None, None)
        profit = mode == WITH_DEVICES
        if profit and print_margin is None:
            w.append("가정값 표의 출력 1매당 마진이 비어 있어 이익 공식을 계산할 수 없음")
        type_rounds = {str(r["round"]) for r in rows}
        tr = [x for x in split.train_rounds if x in type_rounds]
        er = [x for x in split.eval_rounds if x in type_rounds]
        if split.evaluation_method == EVAL_TIME_SPLIT and not tr:
            w.append("학습 회차 응답이 없음")
        profiles.append(DataProfile(
            customer_type=ctype, mode=mode, metric=METRIC_LABEL.get(metric_table or ""), metric_table=metric_table,
            respondents=len(respondents), linked=len(linked), link_rate=rate, link_threshold=link_threshold,
            linked_customers=linked, customer_level_customers=linked if mode in (WITH_ORDERS, WITH_DEVICES) else [],
            train_rounds=tr, eval_rounds=er, eval_start=split.eval_start,
            data_start=start, data_end=end, data_months=months, seasonal_method=seasonal_method(months),
            evaluation_method=split.evaluation_method, profit_formula=profit, warnings=w,
        ))
    return ProfileResult(profiles=profiles, split=split, train=train, eval=ev, warnings=warnings)


# --------------------------------------------------------------------------- 승인 화면


def _pct(p: DataProfile) -> str:
    if p.link_rate is None:
        return "해당 없음"
    return f"{p.link_rate * 100:.0f}% ({p.linked}/{p.respondents})"


def describe_profiles(res: ProfileResult) -> str:
    s = res.split
    head = ["유형", "모드", "매출 지표", "연결률", "학습 회차", "평가 회차", "데이터 기간", "계절 보정 방식", "평가 방식"]
    lines = ["데이터 모드와 기간을 확인해 주세요", "", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for p in res.profiles:
        months = f"{p.data_months}개월" if p.data_months else "해당 없음"
        method = p.evaluation_method + (f" ({s.holdout_share * 100:.0f}%)" if s.holdout_share else "")
        cells = [p.customer_type, p.mode, p.metric or "없음", _pct(p), ", ".join(p.train_rounds) or "없음",
                 ", ".join(p.eval_rounds) or "없음", months, p.seasonal_method or "해당 없음", method]
        lines.append("| " + " | ".join(cells) + " |")
    lines.append("")
    if s.eval_start:
        lines.append(f"- 기간 경계: {s.eval_start.isoformat()}부터 평가 기간 ({s.eval_start_source} 기준)")
        if s.monthly_tables:
            lines.append(f"- 월 단위로 본 표: {', '.join(s.monthly_tables)}. 경계가 든 달은 평가용")
    else:
        lines.append("- 회차가 1개라 응답은 모두 학습용. 평가용 사례는 평가 단계에서 떼어 냄")
    counts = [f"{k} {len(res.train.get(k, []))}/{len(res.eval.get(k, []))}" for k in res.train if res.train.get(k) or res.eval.get(k)]
    if counts:
        lines.append(f"- 학습/평가 행 수: {', '.join(counts)}")
    lines.append(f"- 연결률 기준: {res.profiles[0].link_threshold * 100:.0f}%" if res.profiles else "- 판정한 고객 유형이 없음")
    missing = [t for t in CUSTOMER_TYPES if t not in {p.customer_type for p in res.profiles}]
    if missing:
        lines.append(f"- 응답이 없는 고객 유형: {', '.join(missing)}")
    for p in res.profiles:
        lines += [f"- [확인 필요] {p.customer_type}: {x}" for x in p.warnings]
    lines += [f"- [참고] {x}" for x in res.warnings]
    return "\n".join(lines)
