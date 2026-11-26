"""응답 테이블 (M5). 전부 코드가 한다.

표준 응답 테이블(table:responses)을 분석에 쓸 수 있게 다듬고 회차별로 쌓는다.

1. 같은 형식으로 변환
   - 채널: 받은 값을 링크, 박스 QR, 키오스크 QR, 방문, 대화형 중 하나로 정리한다. 못 읽으면 원래 값을 두고 알린다.
   - 지역: 키오스크 QR이면 기기 설치 위치, 박스 QR이면 시군구 문항의 답으로 정한다.
     그 밖에는 응답의 지역 칸, 그것도 없으면 고객 기본 정보의 지역을 쓴다. 어디서 정했는지 region_source에 남긴다.
   - 고객 유형: 응답에 없으면 고객 기본 정보에서 채운다.
   - 문항 버전: 없으면 '기본'.
   - 방문 응답은 채널이 '방문'으로 남아 3단계에서 따로 분석한다.
2. 품질 필터 (제출 단위 = 응답자 × 회차)
   - 빈 응답: 제출은 했으나 답이 하나도 없음 → 무응답 신호
   - 같은 답 반복: 척도 문항 N개 이상에 모두 같은 값 → 형식적 응답 신호
     단, 모두 척도의 가장 높은 값이면 '높은 점수 일관 응답'으로 따로 표시하고 분석에 남긴다(만족 고객을 거르지 않기 위해).
     이것이 형식적 응답인지는 3단계 사각지대 점수가 그 고객의 평소 응답과 다른 신호를 보고 정한다.
   - 너무 빠름: 소요 시간이 문항 유형별 예상 시간 합의 일정 비율 미만 → 형식적 응답 신호
   걸린 제출은 분석용 행에서 빼고, 사유와 행을 남겨 3단계 사각지대 점수가 신호로 쓴다.
   같은 제출에서 같은 문항에 답이 둘 이상이면 마지막 답만 분석에 남긴다. 답이 같으면 중복으로 합치고, 다르면 합치지 않고
   '값이 다른 재제출'로 따로 센다(11/21 다, 신호 아님).
3. 회차별 누적
   ResponseBook에 회차마다 따로 쌓는다. 같은 회차를 다시 넣으면 그 회차만 바뀌고 다른 회차는 그대로다.
   이전 실행의 책을 이어받으면 그 회차들 위에 이번 회차를 쌓는다.

기준값은 모두 설정값 표에서 읽는다. 문항 유형별 응답 시간, '같은 답 반복 최소 문항 수', '너무 빠른 응답 비율'.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from axagent.ingest.mapping import normalize_customer_type
from axagent.ingest.profile import _natural_key, respondent_key, to_date
from axagent.refdata import K, RefData, load_refdata

# --------------------------------------------------------------------------- 채널

LINK, BOX_QR, KIOSK_QR, VISIT, CHAT = "링크", "박스 QR", "키오스크 QR", "방문", "대화형"
CHANNELS = (LINK, BOX_QR, KIOSK_QR, VISIT, CHAT)

_CHANNEL_KEYS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (KIOSK_QR, ("키오스크", "kiosk")),
    (BOX_QR, ("박스", "box", "패키지", "포장")),
    (CHAT, ("대화", "챗", "chat", "인터뷰", "interview", "conversation")),
    (VISIT, ("방문", "대면", "태블릿", "tablet", "visit", "현장", "offline")),
    (LINK, ("링크", "link", "url", "웹", "web", "온라인", "online", "문자", "sms", "카카오", "카톡", "알림톡",
            "이메일", "email", "메일", "모바일")),
)


def normalize_channel(v: Any) -> str | None:
    """받은 채널 값을 표준 채널로. 'QR'만 있는 것처럼 어느 채널인지 모르면 None."""
    s = re.sub(r"\s+", "", str(v or "")).lower()
    if not s:
        return None
    for name, keys in _CHANNEL_KEYS:
        if s == name.replace(" ", "").lower() or any(k in s for k in keys):
            return name
    return None


# --------------------------------------------------------------------------- 지역

_SIDO = {
    "서울특별시": "서울", "서울시": "서울", "서울": "서울",
    "부산광역시": "부산", "부산시": "부산", "부산": "부산",
    "대구광역시": "대구", "대구시": "대구", "대구": "대구",
    "인천광역시": "인천", "인천시": "인천", "인천": "인천",
    "광주광역시": "광주", "광주": "광주",
    "대전광역시": "대전", "대전시": "대전", "대전": "대전",
    "울산광역시": "울산", "울산시": "울산", "울산": "울산",
    "세종특별자치시": "세종", "세종시": "세종", "세종": "세종",
    "경기도": "경기", "경기": "경기",
    "강원도": "강원", "강원특별자치도": "강원", "강원": "강원",
    "충청북도": "충북", "충북": "충북", "충청남도": "충남", "충남": "충남",
    "전라북도": "전북", "전북특별자치도": "전북", "전북": "전북",
    "전라남도": "전남", "전남": "전남",
    "경상북도": "경북", "경북": "경북", "경상남도": "경남", "경남": "경남",
    "제주특별자치도": "제주", "제주도": "제주", "제주": "제주",
}
_SIGUNGU = re.compile(r"^[가-힣]{1,6}(시|군|구)$")


def normalize_region(v: Any) -> str | None:
    """주소나 지역 값에서 '시도 시군구'까지만 남긴다. '서울특별시 강남구 테헤란로 1' → '서울 강남구'.

    시도나 시군구로 시작하지 않으면(매장 이름 등) 지역으로 보지 않고 None.
    """
    tokens = str(v or "").replace(",", " ").split()
    if not tokens:
        return None
    out: list[str] = []
    i = 0
    if tokens[0] in _SIDO:
        out.append(_SIDO[tokens[0]])
        i = 1
    # 시군구는 둘까지 ('성남시 분당구')
    while i < len(tokens) and len(out) < 3 and _SIGUNGU.match(tokens[i]) and tokens[i] not in _SIDO:
        out.append(tokens[i])
        i += 1
        if not out[-1].endswith("시"):
            break
    return " ".join(out) or None


_REGION_QUESTION = re.compile(r"시군구|지역|거주|사는\s*곳|사시는|region|area|district", re.IGNORECASE)


def find_region_questions(rows: Iterable[dict], override: str | None = None) -> set[str]:
    if override:
        return {override}
    return {str(r["question_id"]) for r in rows if _REGION_QUESTION.search(str(r.get("question_id") or ""))}


def device_locations(devices: list[dict]) -> dict[str, str]:
    """기기 ID → 가장 최근 기록의 설치 위치."""
    latest: dict[str, tuple[str, str]] = {}
    for d in devices:
        dev, loc = d.get("device_id"), str(d.get("location") or "").strip()
        if not dev or not loc:
            continue
        key = str(d.get("period") or "")
        if str(dev) not in latest or key >= latest[str(dev)][0]:
            latest[str(dev)] = (key, loc)
    return {k: v[1] for k, v in latest.items()}


# --------------------------------------------------------------------------- 품질 기준

SCALE, CHOICE, TEXT = "척도", "객관식", "주관식"

SIGNAL_FORMAL = "형식적 응답"
SIGNAL_SILENT = "무응답"
EMPTY, STRAIGHT, FAST = "빈 응답", "같은 답 반복", "너무 빠름"
HIGH_CONSISTENT = "높은 점수 일관 응답"      # 거르지 않고 표시만 한다


@dataclass(frozen=True)
class QualityRules:
    """품질 필터 기준. 값은 설정값 표에서 읽는다(from_ref)."""

    sec_choice: float
    sec_scale: float
    sec_text: float
    speed_ratio: float
    straight_min: int

    @classmethod
    def from_ref(cls, ref: RefData | None = None) -> QualityRules:
        th = (ref or load_refdata()).th
        return cls(
            sec_choice=th.num(K.SEC_CHOICE), sec_scale=th.num(K.SEC_SCALE), sec_text=th.num(K.SEC_SHORT_TEXT),
            speed_ratio=th.ratio(K.SPEED_RATIO), straight_min=th.int(K.STRAIGHT_MIN),
        )

    def seconds(self, qtype: str) -> float:
        return {SCALE: self.sec_scale, TEXT: self.sec_text}.get(qtype, self.sec_choice)


_NUM = re.compile(r"^\s*-?\d+(?:\.\d+)?\s*$")
_BLANK = re.compile(r"^[\s\-–—.·_/?]*$")


def is_blank(answer: Any) -> bool:
    return bool(_BLANK.match(str(answer or "")))


def question_types(rows: Iterable[dict]) -> dict[tuple[str, str], str]:
    """(회차, 문항 ID) → 척도, 객관식, 주관식. 문항 목록이 없으므로 답의 모양으로 정한다.

    - 답의 80% 이상이 0~10 사이 숫자면 척도
    - 평균 길이가 8자 이상이거나 서로 다른 답이 많으면 주관식
    - 나머지는 객관식
    """
    by: dict[tuple[str, str], list[str]] = defaultdict(list)
    for r in rows:
        a = str(r.get("answer") or "").strip()
        if a:
            by[(str(r["round"]), str(r["question_id"]))].append(a)
    out = {}
    for k, vals in by.items():
        nums = [float(a) for a in vals if _NUM.match(a)]
        if len(nums) >= 0.8 * len(vals) and all(0 <= n <= 10 for n in nums):
            out[k] = SCALE
        elif sum(map(len, vals)) / len(vals) >= 8 or len(set(vals)) > max(5, 0.5 * len(vals)):
            out[k] = TEXT
        else:
            out[k] = CHOICE
    return out


# --------------------------------------------------------------------------- 회차별 책


@dataclass
class RoundData:
    round: str
    rows: list[dict]                 # 품질 필터를 통과한 행 (분석용)
    flags: list[dict]                # 걸린 제출 기록 (사유, 신호)
    flagged_rows: list[dict]         # 걸린 제출의 행. 분석에는 쓰지 않고 신호로만 보존
    stats: dict[str, Any] = field(default_factory=dict)
    marks: list[dict] = field(default_factory=list)   # 거르지 않고 표시만 한 제출 (높은 점수 일관 응답)

    def to_json(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_json(cls, d: dict) -> RoundData:
        return cls(**d)


class ResponseBook:
    """회차별로 쌓는 응답 책. 회차 하나가 RoundData 하나다."""

    def __init__(self) -> None:
        self.rounds: dict[str, RoundData] = {}

    @property
    def order(self) -> list[str]:
        def key(r: str) -> tuple:
            start = self.rounds[r].stats.get("start")
            return (start is None, start or "", _natural_key(r))
        return sorted(self.rounds, key=key)

    def add(self, rd: RoundData) -> bool:
        """회차를 넣는다. 이미 있던 회차면 그 회차만 바꾸고 True."""
        replaced = rd.round in self.rounds
        self.rounds[rd.round] = rd
        return replaced

    def rows(self, rounds: Iterable[str] | None = None) -> list[dict]:
        keep = self.order if rounds is None else [r for r in self.order if r in set(rounds)]
        return [row for r in keep for row in self.rounds[r].rows]

    def flags(self, rounds: Iterable[str] | None = None) -> list[dict]:
        keep = self.order if rounds is None else [r for r in self.order if r in set(rounds)]
        return [f for r in keep for f in self.rounds[r].flags]

    # 저장: 회차마다 산출물 하나(responses:round:<회차>)와 목록 하나(response_book)
    def artifacts(self) -> dict[str, Any]:
        out: dict[str, Any] = {f"responses:round:{r}": self.rounds[r].to_json() for r in self.order}
        out["response_book"] = {"rounds": self.order, "stats": {r: self.rounds[r].stats for r in self.order}}
        return out

    @classmethod
    def load(cls, get: Callable[[str], Any]) -> ResponseBook:
        book = cls()
        index = get("response_book") or {}
        for r in index.get("rounds") or []:
            d = get(f"responses:round:{r}")
            if d:
                book.add(RoundData.from_json(d))
        return book


# --------------------------------------------------------------------------- 만들기


@dataclass
class PrepareResult:
    rounds: list[RoundData]
    notes: list[str]


def _customer_lookup(customers: list[dict]) -> dict[str, dict]:
    return {str(c["customer_code"]): c for c in customers if c.get("customer_code")}


def _safe_type(v: Any) -> str | None:
    try:
        return normalize_customer_type(v)
    except ValueError:
        return None


def _normalize_rows(rows: list[dict], customers: dict[str, dict], notes: Counter) -> list[dict]:
    """채널, 고객 유형, 문항 버전을 채우고 제출 ID를 붙인다. 지역은 제출 단위로 정해야 해서 따로 채운다."""
    out = []
    for r in rows:
        x = dict(r)
        raw = r.get("channel")
        ch = normalize_channel(raw)
        if raw and ch is None:
            notes[f"채널 값을 읽지 못함: {str(raw)[:20]}"] += 1
        x["channel_raw"] = raw
        x["channel"] = ch or (str(raw) if raw else None)
        cust = customers.get(str(r.get("customer_code") or ""), {})
        x["customer_type"] = r.get("customer_type") or _safe_type(cust.get("customer_type"))
        x["question_version"] = r.get("question_version") or "기본"
        x["submission_id"] = f"{r['round']}|{respondent_key(r)}"
        out.append(x)
    return out


def _fill_region(sub: list[dict], customers: dict[str, dict], qids_region: set[str],
                 dev_loc: dict[str, str], region_count: Counter) -> None:
    """제출 하나의 지역을 정한다. 한 제출의 행은 모두 같은 지역을 받는다."""
    ch = next((r["channel"] for r in sub if r.get("channel")), None)
    region, source = None, ""
    if ch == KIOSK_QR:
        dev = next((r.get("device_id") for r in sub if r.get("device_id")), None)
        if dev and (loc := dev_loc.get(str(dev))):
            region, source = normalize_region(loc), "기기 위치"
    elif ch == BOX_QR:
        ans = next((r.get("answer") for r in sub if str(r.get("question_id")) in qids_region and r.get("answer")), None)
        if ans:
            region, source = normalize_region(ans), "시군구 문항"
    if not region:
        own = next((r.get("region") for r in sub if r.get("region")), None)
        if own:
            region, source = normalize_region(own) or str(own), "응답"
    if not region:
        code = next((r.get("customer_code") for r in sub if r.get("customer_code")), None)
        reg = customers.get(str(code or ""), {}).get("region")
        if reg:
            region, source = normalize_region(reg) or str(reg), "고객 정보"
    if not region and ch in (KIOSK_QR, BOX_QR):
        region_count[f"{ch} 지역을 정하지 못함"] += 1
    region_count[source or "없음"] += 1
    for r in sub:
        r["region"], r["region_source"] = region, source


def _dedupe(sub: list[dict]) -> tuple[list[dict], int, list[dict]]:
    """같은 문항에 답이 둘 이상이면 응답 시각이 가장 늦은 것(같으면 뒤 행)만 분석에 남긴다. 답이 완전히 같은 행은 중복으로 합치고,
    답이 다른 행(숫자만 달라도)은 합치지 않고 '값이 다른 재제출'로 따로 세어 남긴다(11/21 다). 분석은 한 응답자 한 회차에
    문항당 답 하나라 가장 늦은 답을 쓰고, 다른 답은 품질 표와 기록에 보인다."""
    last: dict[str, dict] = {}
    for r in sorted(sub, key=lambda r: (str(r.get("responded_at") or ""), r.get("_row") or 0)):
        last[str(r["question_id"])] = r
    keep = [r for r in sub if last.get(str(r["question_id"])) is r]
    dups, conflicts = 0, []
    for r in sub:
        k = last.get(str(r["question_id"]))
        if k is r:
            continue
        if str(r.get("answer") or "").strip() == str(k.get("answer") or "").strip():
            dups += 1
        else:
            conflicts.append({"submission_id": r.get("submission_id"), "question_id": str(r["question_id"]),
                              "dropped": str(r.get("answer") or ""), "kept": str(k.get("answer") or "")})
    return keep, dups, conflicts


def scale_tops(rows: Iterable[dict], qtypes: dict[tuple[str, str], str]) -> tuple[dict[str, float], float | None]:
    """척도 문항마다 관측된 가장 높은 값, 그리고 모든 척도 문항을 통틀어 가장 높은 값.

    척도의 끝값은 문항 목록이 없어 관측값으로 정한다. 모두가 3을 준 문항처럼 끝값이 관측되지 않은 경우를 막으려고
    '높은 점수'는 그 문항의 최고값이면서 전체 척도의 최고값과도 같아야 한다.
    """
    tops: dict[str, float] = {}
    for r in rows:
        k = (str(r["round"]), str(r["question_id"]))
        a = str(r.get("answer") or "")
        if qtypes.get(k) == SCALE and _NUM.match(a):
            tops[k[1]] = max(tops.get(k[1], float("-inf")), float(a))
    return tops, (max(tops.values()) if tops else None)


def _check(sub: list[dict], qtypes: dict[tuple[str, str], str], rules: QualityRules,
           tops: tuple[dict[str, float], float | None] = ({}, None)) -> tuple[list[str], dict]:
    answered = [r for r in sub if not is_blank(r.get("answer"))]
    info: dict[str, Any] = {"answers": len(answered)}
    if not answered:
        return [EMPTY], info
    reasons = []
    scale_rows = [r for r in answered
                  if qtypes.get((str(r["round"]), str(r["question_id"]))) == SCALE and _NUM.match(str(r["answer"]))]
    scale = [float(r["answer"]) for r in scale_rows]
    if len(scale) >= rules.straight_min and len(set(scale)) == 1:
        per_q, overall = tops
        v = scale[0]
        high = overall is not None and v == overall and all(per_q.get(str(r["question_id"])) == v for r in scale_rows)
        info["straight_value"] = v
        info["scale_answers"] = len(scale)
        if high:
            info["consistent_high"] = True
        else:
            reasons.append(STRAIGHT)
    dur = next((r.get("duration_sec") for r in sub if r.get("duration_sec") not in (None, "")), None)
    if dur is not None and float(dur) > 0:
        expected = sum(rules.seconds(qtypes.get((str(r["round"]), str(r["question_id"])), CHOICE)) for r in answered)
        info["duration_sec"], info["expected_sec"] = float(dur), expected
        if float(dur) < rules.speed_ratio * expected:
            reasons.append(FAST)
    return reasons, info


def prepare_responses(rows: list[dict], *, empty_rows: list[dict] | None = None, devices: list[dict] | None = None,
                      customers: list[dict] | None = None,
                      rules: QualityRules | None = None, region_question: str | None = None) -> PrepareResult:
    """표준 응답 행을 같은 형식으로 다듬고 품질 필터를 거쳐 회차별 RoundData로 나눈다."""
    rules = rules or QualityRules.from_ref()
    cust = _customer_lookup(customers or [])
    dev_loc = device_locations(devices or [])
    qids_region = find_region_questions(rows, region_question)
    notes: Counter = Counter()
    region_count: Counter = Counter()
    norm = _normalize_rows(rows, cust, notes)
    # 빈 응답 행은 답이 없다는 표시만 하고 제출 하나로 센다
    empties = _normalize_rows([{**e, "question_id": e.get("question_id") or "", "answer": ""} for e in empty_rows or []],
                              cust, notes)
    qtypes = question_types(norm)
    tops = scale_tops(norm, qtypes)

    subs: dict[str, list[dict]] = defaultdict(list)
    for r in norm + empties:
        subs[r["submission_id"]].append(r)

    by_round: dict[str, RoundData] = {}
    dup_total = conflict_total = 0
    for sid, sub in subs.items():
        rnd = str(sub[0]["round"])
        rd = by_round.setdefault(rnd, RoundData(rnd, [], [], [], {}))
        _fill_region(sub, cust, qids_region, dev_loc, region_count)
        real = [r for r in sub if r.get("question_id")]
        real, dups, conflicts = _dedupe(real)
        dup_total += dups
        conflict_total += len(conflicts)
        rd.stats["duplicates"] = rd.stats.get("duplicates", 0) + dups
        if conflicts:
            rd.stats["conflicts"] = rd.stats.get("conflicts", 0) + len(conflicts)
            rd.stats.setdefault("conflict_examples", []).extend(conflicts[: max(0, 5 - len(rd.stats.get("conflict_examples", [])))])
        reasons, info = _check(real, qtypes, rules, tops)
        if info.get("consistent_high") and not reasons:
            first = sub[0]
            rd.marks.append({"submission_id": sid, "respondent": respondent_key(first),
                             "customer_code": first.get("customer_code"), "customer_type": first.get("customer_type"),
                             "round": rnd, "kind": HIGH_CONSISTENT, "value": info["straight_value"],
                             "scale_answers": info["scale_answers"]})
        if reasons:
            first = sub[0]
            rd.flags.append({
                "submission_id": sid, "respondent": respondent_key(first), "customer_code": first.get("customer_code"),
                "customer_type": first.get("customer_type"), "round": rnd, "channel": first.get("channel"),
                "region": first.get("region"), "reasons": reasons,
                "signal": SIGNAL_SILENT if reasons == [EMPTY] else SIGNAL_FORMAL, **info,
            })
            rd.flagged_rows += real
        else:
            rd.rows += [r for r in real if not is_blank(r.get("answer"))]

    has_duration = any(r.get("duration_sec") not in (None, "") for r in norm)
    for rnd, rd in by_round.items():
        all_rows = rd.rows + rd.flagged_rows
        dates = [d for r in all_rows for d in (to_date(r.get("sent_at")), to_date(r.get("responded_at"))) if d]
        submissions = {r["submission_id"] for r in all_rows} | {f["submission_id"] for f in rd.flags}
        reasons = Counter(x for f in rd.flags for x in f["reasons"])
        rd.stats.update({
            "start": min(dates).isoformat() if dates else None,
            "submissions": len(submissions),
            "passed": len(submissions) - len(rd.flags),
            "rows": len(rd.rows),
            "flagged": len(rd.flags),
            "reasons": dict(reasons),
            "channels": dict(Counter(r.get("channel") or "없음" for r in rd.rows)),
            "speed_checked": has_duration,
            "consistent_high": len(rd.marks),
        })
        rd.stats.setdefault("duplicates", 0)
        rd.stats.setdefault("conflicts", 0)
    out_notes = []
    if rows and not has_duration:
        out_notes.append("응답 소요 시간 칸이 없어 '너무 빠름' 검사를 하지 않음")
    if dup_total:
        out_notes.append(f"같은 제출에서 같은 문항에 같은 답이 다시 들어온 행 {dup_total}개는 하나로 합침")
    if conflict_total:
        out_notes.append(f"같은 응답자가 같은 회차 같은 문항에 다른 답을 낸 행 {conflict_total}개: 합치지 않고 '값이 다른 재제출'로 "
                         "따로 셈. 분석에는 가장 늦은 답을 씀")
    out_notes += [f"{k} ({v}행)" for k, v in notes.items()]
    sources = {k: v for k, v in region_count.items() if not k.endswith("정하지 못함")}
    if sources:
        out_notes.append("지역을 정한 출처(제출 수): " + ", ".join(f"{k} {v}" for k, v in sources.items()))
    out_notes += [f"{k}: 제출 {v}개" for k, v in region_count.items() if k.endswith("정하지 못함")]
    rounds = sorted(by_round.values(), key=lambda rd: (rd.stats["start"] is None, rd.stats["start"] or "",
                                                       _natural_key(rd.round)))
    return PrepareResult(rounds, out_notes)


# --------------------------------------------------------------------------- 요약


def describe_book(book: ResponseBook, notes: list[str] | None = None, eval_rounds: Iterable[str] = ()) -> str:
    ev = set(eval_rounds)
    head = ["회차", "용도", "제출", "통과", EMPTY, STRAIGHT, FAST, "중복 행", "값이 다른 재제출", HIGH_CONSISTENT, "채널"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in book.order:
        s = book.rounds[r].stats
        rs = s.get("reasons", {})
        fast = str(rs.get(FAST, 0)) if s.get("speed_checked") else "검사 안 함"
        ch = ", ".join(f"{k} {v}" for k, v in sorted(s.get("channels", {}).items())) or "없음"
        lines.append("| " + " | ".join([r, "평가" if r in ev else "학습", str(s.get("submissions", 0)),
                                         str(s.get("passed", 0)), str(rs.get(EMPTY, 0)), str(rs.get(STRAIGHT, 0)),
                                         fast, str(s.get("duplicates", 0)), str(s.get("conflicts", 0)),
                                         str(s.get("consistent_high", 0)),
                                         ch]) + " |")
    lines += [f"- {n}" for n in notes or []]
    return "\n".join(lines)
