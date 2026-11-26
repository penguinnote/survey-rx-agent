"""오케스트레이터와 조사 도구 (M8). [에이전트] + [코드]

M7이 넘긴 심층 조사 후보(점수 상위와 무작위 몫)와 개인 고객 세그먼트마다 다음 행동 하나를 고른다.
결정은 제안이다. 결정 뒤 승인은 두지 않고, 회차 진행판에서 결정 목록을 읽기 전용으로 보인다.
고객에게 실제로 나가는 일(인터뷰 발송, 처방 실행)은 M16 승인 ②와 M17에서 사람이 결정한다.

결정
- 거래처: '다음 설문에서 확인', '인터뷰', '처방 확정', '관찰 유지'(조치 없음)
  - '다음 설문에서 확인'은 지금 자료로 부족해 다음 회차 설문으로 확인한다는 뜻. 도구로 하는 조사는 루프 안에서 끝낸다.
    이 결정의 이유는 D1 가설 후보(hypothesis_candidates)로 넘긴다.
- 개인 고객 세그먼트: '바로 처방', '다음 설문에서 확인'(세그먼트 확인용 짧은 설문), '관찰 유지'. 인터뷰는 쓸 수 없다.
- '관찰 유지'는 D3 상한에 세지 않는다. 이유와 근거 ID는 다른 행동과 똑같이 필수다.
  끊김 단계이거나 매출 지표가 하락 기준 이상 떨어진 거래처, 긴급 코드(C16) 글이 있는 거래처에는 고를 수 없다.
  매출 말고 다른 신호(무응답, 응답 지연, 형식적 응답, 원인 코드가 붙은 글)가 있는 거래처는 이번 실행에서 도구
  (거래처 보기나 원문 검색)로 한 번 이상 조사했을 때만 고를 수 있다. 실제 모델 시험에서 도구를 한 번도 부르지 않고
  무응답과 상권 변화 글이 있는 거래처를 관찰 유지로 넘긴 일이 있었다.

코드가 검사하고 바꾸는 것
- 후보 밖 대상, 세그먼트 인터뷰, 이유 없음, 근거 ID 없음은 막는다. 걸리면 이유를 붙여 한 번 다시 묻는다.
- 근거 ID는 있는 ID인지, 그 거래처나 세그먼트의 자료인지, 학습 기간 자료인지 본다.
- D3: '다음 설문에서 확인'과 인터뷰를 합친 수는 상한 안. 묶음마다 몫을 나눠 준다. 넘친 것은 점수 순으로 '보류'.
- D4: '처방 확정'은 대상 원인 코드가 있어야 하고, 서로 다른 출처(설문 응답, 주문, 기기 기록, 영업 메모)의 근거가
  설정값 표의 수 이상일 때만. 설문 응답과 영업 메모는 그 원인 코드가 붙은 글만 출처로 센다.
  주문과 기기 기록은 그 거래처의 매출 지표가 '매출 지표 하락 기준' 이상 떨어졌을 때만 출처로 센다
  (실제 모델 시험에서 매출이 오른 거래처의 주문 행을 근거로 들어 처방 확정한 일이 있었다).
  못 넘으면 '다음 설문에서 확인'으로 바꾸고 바뀐 이유를 남긴다.
- 수신 동의가 없는 거래처의 '인터뷰'는 '담당자 연락(방문이나 전화)'으로 바꿔 기록한다(D2. 담당자가 같은 질문을 진행).
  한국후지필름이 거래처를 정기 방문으로 관리하는지는 공개 자료로 확인되지 않아 '영업 방문'으로 못박지 않는다(11/20).

묶음
- 후보를 섞어(무작위 몫이 뒤로 몰리지 않게) AX_ORCH_BATCH곳씩 묶고 묶음은 동시에 돌린다. 세그먼트는 따로 한 묶음.
- 무작위 몫이라는 표시는 입력에 넣지 않고 기록에만 남긴다.

두 갈래
- 드러난 문제(원인 코드 글과 매출 하락이 함께 있는 거래처, M7의 deep_candidates.known)는 오케스트레이터를 거치지 않고
  코드가 '처방 확정'으로 정한다. 글과 매출 하락이 서로 다른 출처라 D4를 이미 넘는다. 원인 코드는 근거 글이 가장 많은 코드.
  근거 글 수가 같은 원인 코드가 둘 이상이면 오케스트레이터로 보내되 D3 상한에는 세지 않는다.
- 숨은 문제(사각지대 점수 후보)는 오케스트레이터가 도구로 조사하고 결정한다.

시연용 가상 LLM이나 에이전트를 쓸 수 없는 공급자면 같은 검사를 거치는 규칙 기반 결정을 쓴다.
"""

from __future__ import annotations

import math
import random
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from axagent.boundary.quoting import quote
from axagent.decide.evidence import EvidenceIndex, drop_evidence_ids, response_id, row_id
from axagent.decide.names import normalize_target  # noqa: F401  (도구 인자와 결정의 대상 이름)
from axagent.refdata import K, RefData

NEXT_SURVEY, INTERVIEW, CONFIRM = "다음 설문에서 확인", "인터뷰", "처방 확정"
VISIT_INTERVIEW = "담당자 연락(방문이나 전화)"
CAMPAIGN = "바로 처방"
WATCH = "관찰 유지"
URGENT_CODE = "C16"
ACCOUNT_ACTIONS = (NEXT_SURVEY, INTERVIEW, CONFIRM, WATCH)
SEGMENT_ACTIONS = (CAMPAIGN, NEXT_SURVEY, WATCH)
DEEP = {NEXT_SURVEY, INTERVIEW, VISIT_INTERVIEW}
PERSONAL = "개인 고객"
ACCOUNT, SEGMENT = "거래처", "세그먼트"
PASS, CHANGED, HELD, BLOCKED, NONE = "통과", "바뀜", "보류", "막힘", "결정 없음"
NEEDS_CHECK = "확인 필요"
BUDGET_REASON = "비용 상한(AX_MAX_COST_USD)에 닿아 이번 실행에서 처리하지 못함"


# --------------------------------------------------------------------------- 모델 출력 형식


class Decision(BaseModel):
    target: str
    action: str
    reason: str
    evidence_ids: list[str]
    cause_codes: list[str]


class OrchestratorBatch(BaseModel):
    decisions: list[Decision]
    note: str


class FinalDecision(BaseModel):
    """화면과 다음 단계가 읽는 결정 기록."""
    target: str
    kind: str                               # 거래처 | 세그먼트
    customer_type: str | None = None
    proposed_action: str | None = None      # 오케스트레이터가 고른 것
    action: str | None = None               # 코드 검사 뒤 최종. 막히거나 보류면 None
    status: str                             # 통과, 바뀜, 보류, 막힘, 결정 없음
    reason: str = ""
    changes: list[str] = []                 # 코드가 바꾼 이유 (D4, 수신 동의, 상한)
    problems: list[str] = []                # 막힌 이유
    evidence_ids: list[str] = []
    evidence: list[dict] = []               # {id, source, text(가린 글)}
    sources: list[str] = []
    cause_codes: list[str] = []
    tools: list[str] = []                   # 이 결정과 관련해 부른 도구
    proposed_by: str = "AI"                 # AI | 규칙
    batch: int = 0
    score: float | None = None
    stage: str | None = None
    random_pick: bool = False               # 기록에만. 오케스트레이터 입력에는 넣지 않는다
    checks: list[str] = []                  # 확인 필요 (일반 이름 규칙으로 가린 표현 등)
    investigated: bool = False              # 이번 실행에서 이 거래처를 도구로 조사했는가
    route: str = "사각지대 후보"            # 사각지대 후보 | 확인된 문제(코드 판단) | 확인된 문제(원인 갈림)
    held_action: str | None = None          # D3 몫을 넘어 보류된 결정. 남은 자리가 생기면 이것으로 되살린다


@dataclass(frozen=True)
class DecisionRules:
    cap: int
    confirm_sources: int
    confirm_quotes: int
    metric_drop: float = 0.10

    @classmethod
    def from_ref(cls, ref: RefData, cap: int) -> DecisionRules:
        return cls(cap=cap, confirm_sources=ref.th.int(K.CONFIRM_SOURCES), confirm_quotes=ref.th.int(K.CONFIRM_QUOTES),
                   metric_drop=ref.th.ratio(K.METRIC_DROP))


# --------------------------------------------------------------------------- 입력 자료


@dataclass
class DecideData:
    index: EvidenceIndex
    rows: dict[str, dict]                   # 거래처 코드 → 사각지대 행(json)
    candidates: list[str]
    random_codes: set[str]
    segments: list[str]
    consent: set[str]
    codebook: dict[str, str]                # 코드 → 이름
    causes: dict[str, list[dict]]           # 거래처 코드 또는 세그먼트 → 원인 코딩 결과
    diag_ids: dict[str, list[str]]          # 거래처 → 진단 회차 설문 응답 ID
    metric_ids: dict[str, list[str]]        # 거래처 → 최근 매출 지표 행 ID
    memo_ids: dict[str, list[str]]          # 거래처 → 학습 기간 영업 메모 ID
    segment_info: dict[str, dict]           # 세그먼트 → 요약 목록의 세그먼트 항목
    actions: list[dict]                     # 액션 목록 (사례집 검색의 기본 템플릿)
    cases: list[dict] = field(default_factory=list)   # 사례집 (M11에서 채움)
    rules: DecisionRules | None = None
    item_codes: dict[str, set[str]] = field(default_factory=dict)   # 글 ID → 원인 코드 (D4에서 출처를 셀 때)
    known: dict[str, dict] = field(default_factory=dict)             # 확인된 문제 (M7 deep_candidates.known)
    known_ties: set[str] = field(default_factory=set)                # 원인 코드가 갈려 오케스트레이터로 보낸 확인된 문제
    market_cases: dict = field(default_factory=dict)                 # 사례 조사 산출물(8부): 묶음, 시장 사례, 회사 안 사례
    knowhow: dict = field(default_factory=dict)                      # 36부: 원인 → 고객 노하우 근거(스위치가 켜졌을 때만 채움)


def build_data(*, blindspots: list[dict], candidates: dict, summary: dict, index: EvidenceIndex,
               train: dict[str, list[dict]], diag_round: str | None, consent_rows: list[dict],
               cause_results: list[dict], ref: RefData, cases: list[dict] | None = None,
               device_links: list[dict] | None = None) -> DecideData:
    rows = {r["code"]: r for r in blindspots}
    known = {c: k for c, k in (candidates.get("known") or {}).items() if c in rows}
    ties = [c for c, k in known.items() if not k.get("cause")]
    cands = [c for c in (candidates.get("top") or []) + (candidates.get("random") or []) if c in rows] + ties
    causes: dict[str, list[dict]] = defaultdict(list)
    for x in cause_results:
        if not x.get("codes"):
            continue
        if x.get("customer_code") in rows:
            causes[x["customer_code"]].append(x)
        if x.get("customer_type") == PERSONAL:
            causes[PERSONAL].append(x)
    diag_ids: dict[str, list[str]] = defaultdict(list)
    for r in train.get("responses") or []:
        if str(r.get("round")) == str(diag_round) and r.get("customer_code") in rows:
            diag_ids[r["customer_code"]].append(response_id(r))
    memo_ids: dict[str, list[str]] = defaultdict(list)
    for m in train.get("sales_memos") or []:
        if m.get("customer_code") in rows:
            memo_ids[m["customer_code"]].append(row_id("M", m))
    link = {str(r["device_id"]): str(r["customer_code"]) for r in device_links or []
            if r.get("device_id") and r.get("customer_code")}
    metric_ids: dict[str, list[str]] = defaultdict(list)
    for prefix, table, datef in (("O", "orders", "order_date"), ("D", "devices", "period")):
        by: dict[str, list[dict]] = defaultdict(list)
        for x in train.get(table) or []:
            code = x.get("customer_code") or link.get(str(x.get("device_id")))
            if code in rows:
                by[code].append(x)
        for code, xs in by.items():
            xs.sort(key=lambda x: str(x.get(datef) or ""))
            metric_ids[code] += [row_id(prefix, x) for x in xs[-3:]]       # 최근 3건
    segs = [s["segment"] for s in summary.get("segments") or [] if any((s.get("respondents_by_round") or {}).values())]
    return DecideData(
        index=index, rows=rows, candidates=cands, random_codes=set(candidates.get("random") or []),
        segments=segs, consent={str(r["customer_code"]) for r in consent_rows if r.get("consent") is True},
        codebook={c.code_id: c.name or "" for c in ref.cause_codes}, causes=causes, diag_ids=diag_ids,
        metric_ids=metric_ids, memo_ids=memo_ids,
        segment_info={s["segment"]: s for s in summary.get("segments") or []},
        actions=[{"action_id": a.action_id, "name": a.name, "segments": a.segments, "levers": a.levers,
                  "cause_codes": a.cause_codes, "default_template": bool(a.is_default_template)} for a in ref.actions],
        cases=list(cases or []),
        rules=DecisionRules.from_ref(ref, int(candidates.get("cap") or 0)),
        item_codes=_item_codes(cause_results),
        known=known, known_ties=set(ties))


def _item_codes(cause_results: list[dict]) -> dict[str, set[str]]:
    """글 ID → 원인 코드. 같은 응답에서 고른 선택지와 '기타'에 쓴 글이 둘 다 코드를 받으면 합친다."""
    out: dict[str, set[str]] = defaultdict(set)
    for x in cause_results:
        for h in x.get("codes") or []:
            out[x["item_id"]].add(h["code"])
    return dict(out)


# --------------------------------------------------------------------------- 입력 글 (가린 값, 무작위 표시 없음)


def account_dossier(code: str, d: DecideData) -> str:
    r = d.rows[code]
    idx = d.index
    lines = [f"거래처 {code} ({r['customer_type']})"]
    share = f", 점수 상위 {r['top_share'] * 100:.0f}%" if r.get("top_share") is not None else ""
    lines.append(f"- 사각지대 단계 {r['stage']}, 점수 {r['score']:.2f}{share}")
    if code in d.known_ties:
        k = d.known[code]
        lines.append(f"- 확인된 문제: 매출 하락과 원인 코드 글이 있으나 근거 글 수가 같은 원인 코드가 둘 이상 "
                     f"({', '.join(f'{c} {k['counts'][c]}개' for c in k['tied'])}). 원인을 하나로 정해 판단한다")
    sig = ", ".join(f"{k} {v:.2f}" for k, v in r["signals"].items())
    lines.append(f"- 쓴 신호: {sig}" + (f" (뺀 신호: {', '.join(r['unavailable_signals'])})"
                                         if r.get("unavailable_signals") else ""))
    for reason in r.get("reasons") or []:
        lines.append(f"- 판단 근거: {reason}")
    if (rk := r.get("risk")):                 # 새 위험 점수(학습했을 때만, 11/21 6부)와 고른 후보(11/21 가)
        top = [f"{k} {v:+.2f}" for k, v in list((rk.get("contrib") or {}).items())[:4]]
        by = rk.get("rank_by")
        if rk.get("prob") is not None:
            lines.append(f"- 새 위험 점수 {rk['prob']:.2f}" + (" (후보 순위에 씀)" if rk.get("used_for_rank") and by in (None, "새 위험 점수")
                                                         else " (참고)")
                         + (f", 위험을 올리거나 내린 신호: {', '.join(top)}" if top else ""))
        if by and by != "새 위험 점수" and rk.get("used_for_rank"):
            pt = rk.get("parts") or {}
            lines.append(f"- 후보 순위에 쓴 점수: {by}(학습 기간 안 비교로 고름) {rk.get('rank_score', 0):.2f}"
                         + (f", 규칙 점수 {pt['규칙 점수']:.2f}, " + _trend_part(pt) if pt else ""))
    if r.get("metric_change") is not None:
        ids = ", ".join(d.metric_ids.get(code, []))
        lines.append(f"- 매출 지표: {r['metric_basis']} {r['metric_change'] * 100:+.0f}% [근거 {ids}]")
    elif d.metric_ids.get(code):
        lines.append(f"- 매출 지표 최근 기록: [근거 {', '.join(d.metric_ids[code])}]")
    for x in d.causes.get(code, []):
        codes = ", ".join(f"{h['code']} {d.codebook.get(h['code'], '')}" for h in x["codes"])
        lines.append(f"- 원인 코딩 {codes}: {quote(x['text'], x['item_id'], x.get('kind'))}")
    coded = {x["item_id"] for x in d.causes.get(code, [])}
    for mid in d.memo_ids.get(code, []):
        if mid not in coded and (it := idx.get(mid)):
            lines.append(f"- 영업 메모: {quote(it.text, mid, '영업 메모')}")
    if d.diag_ids.get(code):
        lines.append(f"- 진단 회차 설문 응답 ID: {', '.join(d.diag_ids[code][:8])}")
    return "\n".join(lines)


def segment_dossier(seg: str, d: DecideData) -> str:
    s = d.segment_info.get(seg) or {}
    lines = [f"세그먼트 {seg}"]
    lines.append(f"- 회차별 응답자: {s.get('respondents_by_round')}, 품질 필터: {s.get('quality_flags') or '없음'}, "
                 f"높은 점수 일관 응답 {s.get('consistent_high', 0)}명")
    tops = ", ".join(f"{c['code']} {d.codebook.get(c['code'], '')} {c['count']}건" for c in s.get("top_causes") or [])
    lines.append(f"- 원인 코드 상위: {tops or '없음'}")
    for x in d.causes.get(seg, [])[:6]:
        codes = ", ".join(h["code"] for h in x["codes"])
        lines.append(f"- 원인 코딩 {codes}: {quote(x['text'], x['item_id'], x.get('kind'))}")
    return "\n".join(lines)


def batch_input(targets: list[str], segments: list[str], quota: int, d: DecideData) -> str:
    parts = [f"이 묶음에서 '다음 설문에서 확인'과 '인터뷰'를 합쳐 {quota}곳까지 고를 수 있다.",
             f"'처방 확정'은 서로 다른 출처의 근거가 {d.rules.confirm_sources}곳 이상일 때만 통과한다.", ""]
    parts += [account_dossier(c, d) + "\n" for c in targets]
    parts += [segment_dossier(s, d) + "\n" for s in segments]
    return "\n".join(parts)


# --------------------------------------------------------------------------- 조사 도구


@dataclass
class ToolLog:
    calls: list[dict] = field(default_factory=list)

    def add(self, batch: int, name: str, args: dict, ids: list[str]) -> None:
        self.calls.append({"batch": batch, "tool": name, "args": args, "ids": ids})


def _search_texts(d: DecideData, query: str, customer_code: str = "", limit: int = 8) -> list[dict]:
    """학습 기간 설문 응답과 영업 메모에서 낱말로 찾는다. 가린 글만 돌려준다."""
    q = "".join(query.split()).lower()
    out = []
    for it in d.index.items.values():
        if it.period != "학습" or it.source not in ("설문 응답", "영업 메모"):
            continue
        if customer_code and str(it.customer_code) != customer_code:
            continue
        if q and q not in "".join(it.text.split()).lower():
            continue
        out.append({"id": it.id, "source": it.source, "customer_code": it.customer_code, "text": it.text})
        if len(out) >= limit:
            break
    return out


def _search_cases(d: DecideData, cause_code: str = "") -> dict:
    """사례집(결과가 적힌 과거 처방)과 그 원인 코드에 맞는 액션 목록."""
    cases = [c for c in d.cases if not cause_code or cause_code in (c.get("cause_codes") or [])][:5]
    acts = [a for a in d.actions if not cause_code or cause_code in a["cause_codes"]]
    return {"cases": cases, "note": "" if d.cases else "사례집이 아직 없음. 액션 목록의 기본 템플릿만 있음",
            "actions": acts[:8]}


def _get_stats(d: DecideData, customer_type: str = "") -> dict:
    """사각지대 단계 수, 원인 코드 빈도, 매출 지표 평균 변화. 숫자와 등급 값만."""
    rows = [r for r in d.rows.values() if not customer_type or r["customer_type"] == customer_type]
    causes = Counter(h["code"] for code, xs in d.causes.items() if code in {r["code"] for r in rows}
                     for x in xs for h in x["codes"])
    ch = [r["metric_change"] for r in rows if r.get("metric_change") is not None]
    return {"accounts": len(rows), "stages": dict(Counter(r["stage"] for r in rows)),
            "top_causes": causes.most_common(5),
            "metric_change_mean": round(sum(ch) / len(ch), 3) if ch else None}


def make_tools(d: DecideData, masker: Any, log: ToolLog, batch: int) -> list:
    from axagent.boundary.agents_setup import masked_tool

    # 도구 이름은 API 규칙상 영문, 숫자, _, - 만 쓸 수 있다. 설명은 한국어로 둔다
    @masked_tool(masker)
    def search_texts(query: str, customer_code: str = "") -> list[dict]:
        """원문 검색. 학습 기간 설문 응답과 영업 메모에서 낱말로 찾는다. customer_code를 주면 그 거래처 것만."""
        out = _search_texts(d, query, customer_code)
        log.add(batch, "원문 검색", {"query": query, "customer_code": customer_code}, [x["id"] for x in out])
        return out

    @masked_tool(masker)
    def search_cases(cause_code: str = "") -> dict:
        """사례집 검색. 원인 코드에 맞는 과거 처방 사례와 액션 목록을 찾는다."""
        out = _search_cases(d, cause_code)
        log.add(batch, "사례집 검색", {"cause_code": cause_code}, [])
        return out

    @masked_tool(masker)
    def get_stats(customer_type: str = "") -> dict:
        """집계 조회. 고객 유형별 사각지대 단계 수, 원인 코드 빈도, 매출 지표 평균 변화를 본다."""
        out = _get_stats(d, customer_type)
        log.add(batch, "집계 조회", {"customer_type": customer_type}, [])
        return out

    @masked_tool(masker)
    def get_account(customer_code: str) -> str:
        """거래처 보기. 후보 거래처 하나의 자료를 다시 본다."""
        code = normalize_target(customer_code)
        out = account_dossier(code, d) if code in d.rows else f"{customer_code}: 후보에 없는 거래처"
        log.add(batch, "거래처 보기", {"customer_code": customer_code}, d.diag_ids.get(customer_code, []))
        return out

    @masked_tool(masker)
    def view_group_cases(group: str = "", customer_code: str = "") -> dict:
        """사례 보기(묶음). 묶음 ID나 거래처 코드로 그 묶음의 다른 업종 시장 사례와 회사 안 회복 사례를 본다.
        판단 이유에 사례를 쓰면 사례 ID(MC-로 시작)를 이유에 함께 적는다. 사례가 없거나 근거 부족이면 그렇게 답한다."""
        from axagent.cases.tool import view_cases

        out = view_cases(d.market_cases, group, normalize_target(customer_code) if customer_code else "", knowhow=d.knowhow)
        ids = [c["id"] for c in ((out.get("시장 사례") or {}).get("사례") or [])] if isinstance(out.get("시장 사례"), dict) else []
        log.add(batch, "사례 보기", {"group": group, "customer_code": customer_code}, ids)
        return out

    return [search_texts, search_cases, get_stats, get_account, view_group_cases]


# --------------------------------------------------------------------------- 검사


def other_signals(t: str, d: DecideData) -> list[str]:
    """매출 말고 다른 신호. 무응답(구조적 공백), 응답 지연, 형식적 응답, 원인 코드가 붙은 글."""
    sig = (d.rows.get(t) or {}).get("signals") or {}
    out = [k for k in ("구조적 공백", "응답 지연", "형식적 응답") if (sig.get(k) or 0) > 0]
    if d.causes.get(t):
        out.append("원인 코드가 붙은 글")
    return out


def has_urgent(t: str, d: DecideData) -> bool:
    return any(h["code"] == URGENT_CODE for x in d.causes.get(t, []) for h in x["codes"])


def investigated_targets(log: ToolLog, batch: int, d: DecideData) -> set[str]:
    """이 묶음에서 도구로 조사한 거래처. 인자로 그 거래처를 줬거나, 결과에 그 거래처의 자료가 나온 호출."""
    out: set[str] = set()
    for c in log.calls:
        if c["batch"] != batch:
            continue
        code = normalize_target(str(c["args"].get("customer_code") or ""))
        if code in d.rows:
            out.add(code)
        for i in c["ids"]:
            it = d.index.get(i)
            if it is not None and it.customer_code in d.rows:
                out.add(str(it.customer_code))
    return out


def check_batch(out: OrchestratorBatch, targets: list[str], segments: list[str], quota: int, d: DecideData,
                investigated: set[str] | None = None) -> tuple[dict[str, Decision], list[str]]:
    """오케스트레이터 답을 검사한다. (대상 → 받아 줄 결정, 다시 물을 문제 목록)."""
    investigated = investigated or set()
    ok: dict[str, Decision] = {}
    problems: list[str] = []
    for dec in out.decisions:
        t = normalize_target(dec.target)
        if t in ok:
            problems.append(f"{t}: 결정이 둘 이상. 하나만 쓴다")
            continue
        if t in targets:
            allowed, kind = ACCOUNT_ACTIONS, ACCOUNT
        elif t in segments:
            allowed, kind = SEGMENT_ACTIONS, SEGMENT
        else:
            problems.append(f"{t}: 이 묶음의 후보가 아님 (D3 상한 밖 대상은 고를 수 없음)")
            continue
        if kind == SEGMENT and dec.action == INTERVIEW:
            problems.append(f"{t}: 개인 고객 세그먼트에는 인터뷰를 쓸 수 없음. {', '.join(SEGMENT_ACTIONS)} 중 하나")
            continue
        if dec.action not in allowed:
            problems.append(f"{t}: '{dec.action}'은 고를 수 없는 행동. {', '.join(allowed)} 중 하나")
            continue
        if not dec.reason.strip():
            problems.append(f"{t}: 이유가 없음")
            continue
        if not dec.evidence_ids:
            problems.append(f"{t}: 근거 ID가 없음")
            continue
        if kind == ACCOUNT and dec.action == WATCH:
            r = d.rows.get(t, {})
            mc = r.get("metric_change")
            if r.get("stage") == "끊김":
                problems.append(f"{t}: 끊김 단계라 관찰 유지(조치 없음)로 넘길 수 없음")
                continue
            if mc is not None and mc <= -d.rules.metric_drop:
                problems.append(f"{t}: 매출 지표가 {abs(mc) * 100:.0f}% 떨어져 관찰 유지(조치 없음)로 넘길 수 없음")
                continue
            if has_urgent(t, d):
                problems.append(f"{t}: 긴급 코드({URGENT_CODE}) 글이 있어 관찰 유지(조치 없음)를 고를 수 없음")
                continue
            behave = [k for k in other_signals(t, d) if k != "원인 코드가 붙은 글"]
            if d.causes.get(t) and behave:
                problems.append(f"{t}: 원인 코드가 붙은 글과 {', '.join(behave)}이 함께 있어(숨은 문제의 전형) "
                                "관찰 유지(조치 없음)를 고를 수 없음")
                continue
            if (sig := other_signals(t, d)) and t not in investigated:
                problems.append(f"{t}: 매출 말고 다른 신호({', '.join(sig)})가 있어 도구(get_account나 search_texts)로 "
                                "조사한 뒤 다시 판단")
                continue
        if dec.action == CONFIRM and not [c for c in dec.cause_codes if c in d.codebook]:
            problems.append(f"{t}: 처방 확정에는 원인 코드북의 원인 코드가 필요")
            continue
        bad = [x for x in (d.index.check(e, **({"code": t} if kind == ACCOUNT else {"segment": t}))
                           for e in dec.evidence_ids) if x]
        if bad:
            problems += [f"{t}: {x}" for x in bad]
            if len(bad) == len(dec.evidence_ids):
                continue
        ok[t] = dec
    missing = [t for t in targets + segments if t not in ok and not any(p.startswith(f"{t}:") for p in problems)]
    problems += [f"{t}: 결정이 없음" for t in missing]
    deep = [t for t, dec in ok.items() if t in targets and dec.action in (NEXT_SURVEY, INTERVIEW)
            and t not in d.known_ties]
    if len(deep) > quota:
        problems.append(f"'다음 설문에서 확인'과 '인터뷰'가 {len(deep)}곳. 이 묶음은 {quota}곳까지")
    return ok, problems


def finalize(ok: dict[str, Decision], targets: list[str], segments: list[str], quota: int, d: DecideData, *,
             batch: int, by: str, problems: list[str], tools: dict[str, list[str]],
             investigated: set[str] | None = None, budget_stopped: bool = False) -> list[FinalDecision]:
    """받아 준 결정에 D4, 수신 동의, 상한을 적용해 최종 결정을 만든다."""
    out: list[FinalDecision] = []
    for t in targets + segments:
        kind = ACCOUNT if t in targets else SEGMENT
        row = d.rows.get(t, {})
        base = dict(target=t, kind=kind, customer_type=row.get("customer_type") if kind == ACCOUNT else t,
                    batch=batch, score=row.get("score"), stage=row.get("stage"), random_pick=t in d.random_codes,
                    proposed_by=by, tools=tools.get(t, []), investigated=t in (investigated or set()),
                    route="확인된 문제(원인 갈림)" if t in d.known_ties else "사각지대 후보")
        dec = ok.get(t)
        if dec is None and budget_stopped:
            out.append(FinalDecision(**base, status=NEEDS_CHECK, problems=[f"{t}: {BUDGET_REASON}"]))
            continue
        if dec is None:
            mine = [p for p in problems if p.startswith(f"{t}:")]
            blocked = [p for p in mine if not p.endswith("결정이 없음")]
            out.append(FinalDecision(**base, status=BLOCKED if blocked else NONE, problems=mine))
            continue
        scope = {"code": t} if kind == ACCOUNT else {"segment": t}
        good = [e for e in dec.evidence_ids if d.index.check(e, **scope) is None]
        dropped = [e for e in dec.evidence_ids if e not in good]
        evidence = [{"id": e, "source": d.index.get(e).source, "text": d.index.get(e).text} for e in good]
        sources = d.index.sources(good)
        action, changes = dec.action, []
        if dropped:
            changes.append(f"맞지 않는 근거 ID {len(dropped)}개를 뺌: {', '.join(dropped)}")
        # D4 출처 세기. 설문 응답, 영업 메모, 인터뷰는 이 결정의 원인 코드가 붙은 글만,
        # 주문과 기기 기록은 매출 지표가 기준 이상 떨어졌을 때만 원인을 받치는 출처로 센다
        mc = row.get("metric_change")
        fell = kind == ACCOUNT and mc is not None and mc <= -d.rules.metric_drop
        want = {c for c in dec.cause_codes if c in d.codebook}
        metric = [e for e in good if d.index.get(e).source in ("주문", "기기 기록")]
        texts = [e for e in good if e not in metric]
        coded = [e for e in texts if d.item_codes.get(e, set()) & want]
        counted = coded + (metric if fell else [])
        counted_sources = d.index.sources(counted)
        if action == CONFIRM and len(coded) < len(texts):
            changes.append(f"원인 코드 {', '.join(sorted(want)) or '없음'}가 붙지 않은 글 {len(texts) - len(coded)}개는 "
                           "D4 출처로 세지 않음")
        if action == CONFIRM and metric and not fell:
            changes.append(f"매출 지표가 {d.rules.metric_drop * 100:.0f}% 이상 떨어지지 않아 주문, 기기 기록 근거는 "
                           "D4 출처로 세지 않음" + (f" (변화 {mc * 100:+.0f}%)" if mc is not None else ""))
        if action == CONFIRM and (len(counted_sources) < d.rules.confirm_sources
                                  or len(counted) < d.rules.confirm_quotes):
            sources_for_msg = counted_sources
            action = NEXT_SURVEY
            changes.append(f"근거 출처 {len(sources_for_msg)}곳({', '.join(sources_for_msg) or '없음'}), "
                           f"근거 {len(counted)}개라 "
                           f"D4 기준(출처 {d.rules.confirm_sources}곳, 근거 {d.rules.confirm_quotes}개) 미달. "
                           "'다음 설문에서 확인'으로 바꿈")
        if action == INTERVIEW and t not in d.consent:
            action = VISIT_INTERVIEW
            changes.append("수신 동의가 없어(또는 정보 없음) 담당자가 방문이나 전화로 연락해 같은 질문을 진행 "
                           "(방문이면 태블릿, 전화면 통화하며 현장 응답 화면에 입력)")
        codes = [c for c in dec.cause_codes if c in d.codebook]
        if len(codes) < len(dec.cause_codes):
            changes.append(f"코드북에 없는 원인 코드를 뺌: {', '.join(c for c in dec.cause_codes if c not in d.codebook)}")
        checks = ["확인 필요: 이유 글에서 일반 이름 규칙에 걸린 표현을 가림"] if "[이름]" in dec.reason else []
        # 이유 글에 섞인 근거 ID는 코드가 뺀다(근거는 evidence_ids로 따로 붙고 화면이 '근거 따라가기'로 보임)
        out.append(FinalDecision(**base, proposed_action=dec.action, action=action,
                                 status=CHANGED if changes else PASS, reason=drop_evidence_ids(dec.reason).strip(),
                                 changes=changes,
                                 evidence_ids=good, evidence=evidence, sources=sources, cause_codes=codes,
                                 checks=checks))
    # D3: 바뀐 결정까지 합쳐 몫을 넘으면 보류한다. 오케스트레이터가 직접 고른 조사가 먼저, D4로 바뀐 것은 뒤.
    # 같은 묶음 안에서는 점수 높은 순
    deep = sorted([f for f in out if f.kind == ACCOUNT and f.action in DEEP and f.target not in d.known_ties],
                  key=lambda f: (f.proposed_action == CONFIRM, -(f.score or 0)))
    for f in deep[quota:]:
        f.changes.append(f"D3 상한 몫({quota}곳)을 넘어 이번 회차에는 보류")
        f.held_action, f.action, f.status = f.action, None, HELD
    return out


D3_HELD_NOTE = "D3 상한 몫("
D3_FILLED_NOTE = "다른 묶음에서 남은 D3 자리로 채움"


def fill_d3(finals: list[FinalDecision], d: DecideData) -> list[str]:
    """모든 묶음이 끝난 뒤 남은 D3 자리를 보류된 곳에 채운다.
    오케스트레이터가 직접 고른 조사가 먼저(D4로 '다음 설문에서 확인'으로 바뀐 것은 뒤), 그다음은 후보 순위(rank_key)."""
    used = sum(1 for f in finals if f.kind == ACCOUNT and f.action in DEEP and f.target not in d.known_ties)
    free = d.rules.cap - used
    if free <= 0:
        return []
    rank = {c: i for i, c in enumerate(d.rows)}            # 사각지대 목록은 rank_key 순서로 들어온다
    held = sorted([f for f in finals if f.status == HELD and f.held_action in DEEP],
                  key=lambda f: (f.proposed_action == CONFIRM, rank.get(f.target, len(rank)), f.target))
    filled = []
    for f in held[:free]:
        f.action, f.held_action, f.status = f.held_action, None, CHANGED
        f.changes = [c for c in f.changes if not c.startswith(D3_HELD_NOTE)] + [D3_FILLED_NOTE]
        filled.append(f.target)
    return filled


# --------------------------------------------------------------------------- 규칙 기반 결정 (시연용, 에이전트를 쓸 수 없을 때)


def rule_batch(targets: list[str], segments: list[str], quota: int, d: DecideData) -> OrchestratorBatch:
    decs = []
    used = 0
    for t in sorted(targets, key=lambda c: (-(d.rows[c].get("score") or 0), c)):     # 점수가 같으면 거래처 코드 순
        r = d.rows[t]
        cause_ids = [x["item_id"] for x in d.causes.get(t, [])]
        mc = r.get("metric_change")
        dropped = mc is not None and mc <= -d.rules.metric_drop        # 매출 지표가 기준 이상 떨어졌을 때만 근거로
        ids = cause_ids + (d.metric_ids.get(t, [])[-1:] if dropped else [])
        codes = sorted({h["code"] for x in d.causes.get(t, []) for h in x["codes"]})
        quiet = (r["stage"] == "정상" and not any(v > 0 for v in r["signals"].values()) and not dropped
                 and not d.causes.get(t))
        if quiet and d.diag_ids.get(t):
            decs.append(Decision(target=t, action=WATCH, evidence_ids=d.diag_ids[t][:2], cause_codes=[],
                                 reason="사각지대 신호가 없고 매출 지표 하락도 없어 이번 회차는 관찰 유지"))
            continue
        if cause_ids and len(d.index.sources(ids)) >= d.rules.confirm_sources:
            decs.append(Decision(target=t, action=CONFIRM, evidence_ids=ids, cause_codes=codes,
                                 reason=f"원인 코드 {', '.join(codes)}가 출처 {len(d.index.sources(ids))}곳에서 확인되어 처방 확정"))
            continue
        ev = cause_ids or d.diag_ids.get(t, [])[:2] or d.metric_ids.get(t, [])[:1] or d.memo_ids.get(t, [])[:1]
        if not ev:
            continue
        used += 1       # 몫을 넘은 결정도 내고, 넘친 것은 finalize가 점수 순으로 보류한다
        if r["stage"] in ("끊김", "사각지대"):
            decs.append(Decision(target=t, action=INTERVIEW, evidence_ids=ev, cause_codes=codes,
                                 reason=f"사각지대 단계 {r['stage']}이고 원인이 한 출처에서만 보여 직접 확인하려고 인터뷰"))
        else:
            decs.append(Decision(target=t, action=NEXT_SURVEY, evidence_ids=ev, cause_codes=codes,
                                 reason=f"신호({', '.join(k for k, v in r['signals'].items() if v > 0) or '없음'})만 있어 "
                                        "다음 설문 문항으로 원인을 확인"))
    for s in segments:
        xs = d.causes.get(s, [])
        ids = [x["item_id"] for x in xs][:4]
        codes = [c["code"] for c in (d.segment_info.get(s) or {}).get("top_causes") or []][:2]
        if not ids:
            continue
        action = CAMPAIGN if len(xs) >= 3 else NEXT_SURVEY
        decs.append(Decision(target=s, action=action, evidence_ids=ids, cause_codes=codes,
                             reason=(f"원인 코드 {', '.join(codes)}가 응답 {len(xs)}건에 반복되어 세그먼트 캠페인"
                                     if action == CAMPAIGN else f"원인 응답이 {len(xs)}건뿐이라 짧은 설문으로 확인")))
    return OrchestratorBatch(decisions=decs, note="규칙 기반 결정")


# --------------------------------------------------------------------------- 묶음 실행


@dataclass
class Batch:
    no: int
    targets: list[str]
    segments: list[str]
    quota: int


def make_batches(d: DecideData, size: int, seed: str) -> list[Batch]:
    """후보를 섞어 size곳씩 묶고, D3 상한을 묶음 크기에 비례해 나눈다. 세그먼트는 마지막 묶음 하나."""
    cands = list(d.candidates)
    random.Random(seed).shuffle(cands)
    chunks = [cands[i:i + max(1, size)] for i in range(0, len(cands), max(1, size))]
    blind = [c for c in cands if c not in d.known_ties]
    cap, n = d.rules.cap, max(1, len(blind))
    shares = [cap * sum(1 for x in c if x not in d.known_ties) / n for c in chunks]
    quotas = [math.floor(x) for x in shares]
    for i in sorted(range(len(chunks)), key=lambda i: -(shares[i] - quotas[i]))[: cap - sum(quotas)]:
        quotas[i] += 1
    out = [Batch(i + 1, c, [], q) for i, (c, q) in enumerate(zip(chunks, quotas))]
    if d.segments:
        out.append(Batch(len(out) + 1, [], list(d.segments), 0))
    return out


SYSTEM = """너는 한국후지필름 영업 조직의 오케스트레이터다. 사각지대 점수가 높은 거래처와 개인 고객 세그먼트마다 다음 행동 하나를 고른다.
결정은 담당자가 보는 제안이다.

고를 수 있는 행동
- 거래처: '다음 설문에서 확인', '인터뷰', '처방 확정', '관찰 유지' 중 하나
  - 처방 확정: 원인이 분명하고 서로 다른 출처(설문 응답, 주문, 기기 기록, 영업 메모)의 근거가 충분할 때.
    원인 코드를 반드시 넣고, 그 원인 코드가 붙은 글(입력의 '원인 코딩' 줄)과 떨어진 매출 지표를 근거로 든다.
    주문과 기기 기록은 매출 지표가 떨어졌을 때만 근거가 된다. 기록이 있다는 것만으로는 근거가 아니다
  - 인터뷰: 원인이 불분명하거나 근거가 엇갈려 거래처에 직접 물어야 할 때
  - 다음 설문에서 확인: 지금 자료로는 부족해 다음 회차 설문 문항으로 확인할 가설이 있을 때. 이유에 확인할 가설을 쓴다
  - 관찰 유지: 신호가 약하고 매출 지표도 괜찮아 이번 회차에 조치가 필요 없을 때. 끊김 단계이거나 매출 지표가
    10% 이상 떨어진 거래처, 긴급 코드(C16) 글이 있는 거래처에는 쓸 수 없다. 상한에 세지 않는다.
    무응답, 응답 지연, 형식적 응답, 원인 코드가 붙은 글이 있는 거래처는 먼저 도구(get_account나 search_texts)로 조사한
    뒤에만 관찰 유지를 고를 수 있다. 원인 코드가 붙은 글과 무응답, 응답 지연, 형식적 응답이 함께 있으면 매출이 괜찮아도
    관찰 유지를 고를 수 없다(매출이 아직 안 떨어진 숨은 문제). 매출이 괜찮다는 것만으로 넘기지 않는다
- 개인 고객 세그먼트: '바로 처방', '다음 설문에서 확인', '관찰 유지' 중 하나. 인터뷰는 쓸 수 없다

규칙
1. 입력에 있는 거래처와 세그먼트마다 정확히 하나씩 결정한다. 입력에 없는 대상은 쓰지 않는다.
   target에는 거래처 코드(예: K-03)나 세그먼트 이름(예: 개인 고객)만 쓴다
2. '다음 설문에서 확인'과 '인터뷰'를 합친 수는 입력 첫 줄의 수를 넘지 않는다
3. 결정마다 이유 한 줄과 근거 ID를 붙인다. 근거 ID는 입력이나 도구 결과에 나온 그 대상의 ID를 글자 그대로 쓴다.
   이유에는 근거 ID를 다시 적지 않는다
4. 원인 코드는 아래 코드북의 코드만 쓴다. 모르면 빈 목록
5. 도구는 입력만으로 부족할 때만 부른다
6. note는 묶음 전체의 특이 사항 한 줄. 없으면 빈 문자열

원인 코드북
{codebook}
"""


def system_prompt(d: DecideData) -> str:
    from axagent.boundary.style import guide_sections

    # 문체 가이드를 앞부분에 고정해 넣는다(묶음마다 같아 캐시가 맞는다). 판단 이유는 화면에 그대로 나온다
    style = guide_sections("공통 원칙", "화면 문구")
    book = "\n".join(f"- {c} {n}" for c, n in d.codebook.items())
    return f"문체 기준\n{style}\n\n" + SYSTEM.format(codebook=book)


@dataclass
class BatchResult:
    finals: list[FinalDecision]
    log: dict


def _tools_by_target(log: ToolLog, batch: int, targets: list[str], decisions: dict[str, Decision],
                     d: DecideData | None = None) -> dict[str, list[str]]:
    out: dict[str, list[str]] = defaultdict(list)
    for c in log.calls:
        if c["batch"] != batch:
            continue
        label = f"{c['tool']}({', '.join(f'{k}={v}' for k, v in c['args'].items() if v)})"
        owners = {str(it.customer_code) for i in c["ids"] if d is not None and (it := d.index.get(i))}
        for t in targets:
            dec = decisions.get(t)
            used = dec and set(dec.evidence_ids) & set(c["ids"])
            if normalize_target(str(c["args"].get("customer_code") or "")) == t or used or t in owners:
                out[t].append(label)
    return out


def _ask_once_more_if_blocked(ask: Callable, text: str, meta: dict) -> tuple[OrchestratorBatch, dict]:
    """가드레일이 출력을 막으면 이유를 붙여 한 번 더 묻는다. 또 막히면 예외를 올려 규칙 기반으로 대신한다."""
    from axagent.boundary.agents_setup import AgentBlocked

    try:
        return ask(text)
    except AgentBlocked as e:
        meta.setdefault("blocked", []).append(str(e)[:200])
        return ask(text + "\n\n지난 답이 출력 검사에서 막혔다. 사람 이름, 전화번호, 계좌번호 같은 개인정보 형태를 쓰지 않는다. "
                          "할인, 보상, 혜택을 약속하지 않는다.")


def run_batch(b: Batch, d: DecideData, *, ask: Callable[[str], tuple[OrchestratorBatch, dict]] | None,
              log: ToolLog) -> BatchResult:
    """묶음 하나. ask가 없으면 규칙 기반. ask(input) → (답, {model_calls, cost, ...})."""
    t0 = time.perf_counter()
    text = batch_input(b.targets, b.segments, b.quota, d)
    meta = {"batch": b.no, "targets": b.targets, "segments": b.segments, "quota": b.quota,
            "random_codes": sorted(set(b.targets) & d.random_codes), "model_calls": 0, "cost": 0.0,
            "retried": False, "problems_first": [], "problems_final": [], "mode": "AI" if ask else "규칙",
            "input_chars": len(text)}
    if ask is None:
        out = rule_batch(b.targets, b.segments, b.quota, d)
        ok, problems = check_batch(out, b.targets, b.segments, b.quota, d)
        meta["problems_final"] = problems
    else:
        ok, problems = {}, []
        try:
            out, m = _ask_once_more_if_blocked(ask, text, meta)
            meta["model_calls"] += m.get("model_calls", 0)
            meta["cost"] += m.get("cost") or 0.0
            meta.setdefault("notes", []).extend(m.get("notes") or [])
            ok, problems = check_batch(out, b.targets, b.segments, b.quota, d, investigated_targets(log, b.no, d))
            meta["problems_first"] = problems
            if problems:
                meta["retried"] = True
                retry = (text + "\n\n지난 답에 아래 문제가 있었다. 고쳐서 전체 결정을 다시 낸다.\n"
                         + "\n".join(f"- {p}" for p in problems)
                         + "\n\n지난 답\n" + out.model_dump_json())
                out2, m2 = _ask_once_more_if_blocked(ask, retry, meta)
                meta["model_calls"] += m2.get("model_calls", 0)
                meta["cost"] += m2.get("cost") or 0.0
                ok, problems = check_batch(out2, b.targets, b.segments, b.quota, d,
                                           investigated_targets(log, b.no, d))
                out = out2
            meta["problems_final"] = problems
        except Exception as e:  # 에이전트가 막히거나 턴 상한에 닿으면 이 묶음은 규칙 기반으로
            from axagent.llm.budget import BudgetExceeded

            if isinstance(e, BudgetExceeded) and "AX_MAX_TURNS" not in str(e):
                # 비용이나 호출 수 상한: 첫 답에서 검사를 통과한 결정은 남기고, 못 끝낸 대상은 '확인 필요'
                meta["budget_stopped"] = str(e)[:200]
                meta["problems_final"] = [p for p in problems if p.split(":")[0] not in ok]
                tools = _tools_by_target(log, b.no, b.targets, ok, d)
                finals = finalize(ok, b.targets, b.segments, b.quota, d, batch=b.no, by="AI", problems=[],
                                  tools=tools, investigated=investigated_targets(log, b.no, d), budget_stopped=True)
                meta["seconds"] = round(time.perf_counter() - t0, 2)
                meta["tool_calls"] = [c for c in log.calls if c["batch"] == b.no]
                return BatchResult(finals, meta)
            meta["fallback"] = f"{type(e).__name__}: {str(e)[:160]}. 규칙 기반 결정으로 대신함"
            meta["mode"] = "규칙(에이전트 실패)"
            out = rule_batch(b.targets, b.segments, b.quota, d)
            ok, problems = check_batch(out, b.targets, b.segments, b.quota, d)
            meta["problems_final"] = problems
    tools = _tools_by_target(log, b.no, b.targets, ok, d)
    finals = finalize(ok, b.targets, b.segments, b.quota, d, batch=b.no, by="AI" if meta["mode"] == "AI" else "규칙",
                      problems=meta["problems_final"], tools=tools, investigated=investigated_targets(log, b.no, d))
    meta["seconds"] = round(time.perf_counter() - t0, 2)
    meta["tool_calls"] = [c for c in log.calls if c["batch"] == b.no]
    return BatchResult(finals, meta)


def drop_type_mismatch(finals: list[FinalDecision], ref: Any) -> int:
    """고객 유형에 쓰지 않는 원인 코드를 결정에서 뺀다 (결함 시험 11/20). 원인 코딩이 '유형 불일치'로 표시하고도 사람이 확인하지
    않고 승인하면, 키오스크 거래처의 가설에 제휴처 코드(C07)가 붙어 다음 회차 가설 문항이 엉뚱한 유형을 물었다. 뺀 수를 돌려준다."""
    segs = {c.code_id: set(c.segments) for c in ref.cause_codes}
    n = 0
    for f in finals:
        t = f.customer_type
        if not t or not f.cause_codes:
            continue
        bad = [c for c in f.cause_codes if segs.get(c) and t not in segs[c]]
        if bad:
            f.cause_codes = [c for c in f.cause_codes if c not in bad]
            f.changes = [*f.changes, f"고객 유형({t})에 쓰지 않는 원인 코드를 뺌: {', '.join(bad)}"]
            if f.status == PASS:
                f.status = CHANGED
            n += len(bad)
    return n


def hypothesis_candidates(finals: list[FinalDecision]) -> list[dict]:
    """'다음 설문에서 확인' 결정의 이유를 D1 가설 후보로 넘긴다. M14 설문 생성에서 오케스트레이터가 3~5개를 고른다."""
    out = []
    for f in finals:
        if f.action == NEXT_SURVEY:
            text = f.reason + (f" ({'; '.join(f.changes)})" if f.changes else "")
            out.append({"id": f"H{len(out) + 1}", "target": f.target, "kind": f.kind, "text": text,
                        "cause_codes": f.cause_codes, "evidence_ids": f.evidence_ids})
    return out


def estimate_full_scale(*, cap: int, multiple: float, random_share: float, segments: int, batch_size: int,
                        calls_per_batch: float, cost_per_call: float | None) -> dict:
    """본선 규모 예상. 후보 = 상한×배수 + 상한×무작위 비율."""
    n = math.floor(cap * multiple + 0.5) + math.floor(cap * random_share + 0.5)
    batches = math.ceil(n / max(1, batch_size)) + (1 if segments else 0)
    calls = math.ceil(batches * calls_per_batch)
    return {"candidates": n, "batches": batches, "calls": calls,
            "cost": round(calls * cost_per_call, 4) if cost_per_call is not None else None,
            "basis": f"후보 {n}곳을 {batch_size}곳씩 묶고 세그먼트 묶음 1개, 묶음당 모델 호출 {calls_per_batch:.1f}번"}


# --------------------------------------------------------------------------- 에이전트 호출


def make_ask(d: DecideData, *, masker: Any, guard: Any, llm: Any, run_id: str | None, model: Any, model_name: str,
             effort: str | None, max_turns: int, log: ToolLog, batch: int,
             price_override: str | None = None) -> Callable[[str], tuple[OrchestratorBatch, dict]]:
    """묶음 하나를 에이전트로 묻는 함수. 경계 장치(가림, 가드레일, 추적과 저장 끔, 상한)는 run_agent가 건다."""
    from axagent.boundary.agents_setup import Boundary, guarded_agent, run_agent_with_result
    from axagent.boundary.guard import ALL_TARGET
    from axagent.llm.budget import call_cost

    system = system_prompt(d)

    def ask(text: str) -> tuple[OrchestratorBatch, dict]:
        b = Boundary(masker, guard, target=ALL_TARGET, llm=llm, run_id=run_id, task="orchestrate")
        # model이 함수면 호출마다 새 모델을 만든다. 비동기 HTTP 클라이언트는 이벤트 루프 하나에 묶여 있어
        # 묶음마다(그리고 다시 물을 때마다) 새 루프를 여는 이 구조에서 같은 클라이언트를 다시 쓰면 'Event loop is closed'가 난다
        m = model() if callable(model) and not hasattr(model, "get_response") else model
        agent = guarded_agent("오케스트레이터", system, tools=make_tools(d, masker, log, batch),
                              output_type=OrchestratorBatch, model=m)
        out, result = run_agent_with_result(agent, text, b, max_turns=max_turns, effort=effort)
        calls, cost = 0, 0.0
        for r in getattr(result, "raw_responses", None) or []:
            calls += 1
            u = getattr(r, "usage", None)
            if u is not None:
                cached = getattr(getattr(u, "input_tokens_details", None), "cached_tokens", 0) or 0
                c = call_cost(model_name, u.input_tokens, cached, u.output_tokens, price_override)
                cost += c or 0.0
        out = out if isinstance(out, OrchestratorBatch) else OrchestratorBatch.model_validate(out)
        return out, {"model_calls": calls, "cost": round(cost, 6), "notes": list(b.notes)}

    if not getattr(llm, "force_cache", False):
        return ask

    def replay(text: str) -> tuple[OrchestratorBatch, dict]:
        """응답 캐시 재생(11/22 17부 결정 2): 같은 묶음 입력이면 저장한 에이전트 결과와 그때 부른 도구 기록을 그대로 쓴다.
        캐시에 없으면 실제 에이전트를 부르고(키나 네트워크가 없으면 실패 → 이 묶음은 규칙으로, 회차 진행판에 표시) 저장한다."""
        key = llm.json_key("orchestrator-agent", system, text, model_name, effort)
        hit = llm.cache_json_get(key)
        if hit is not None:
            for c in hit.get("tools") or []:
                log.add(batch, c["tool"], c.get("args") or {}, c.get("ids") or [])
            llm.log_cached(run_id, "orchestrate", "OrchestratorBatch", model_name)
            return OrchestratorBatch.model_validate(hit["out"]), {"model_calls": 0, "cost": 0.0,
                                                                  "notes": hit.get("notes") or [], "replayed": True}
        n0 = len(log.calls)
        out, meta = ask(text)
        tools = [c for c in log.calls[n0:] if c["batch"] == batch]
        llm.cache_json_put(key, "OrchestratorBatch", model_name,
                           {"out": out.model_dump(), "tools": tools, "notes": meta.get("notes") or []})
        return out, meta

    return replay


def watch_split(finals: list[FinalDecision], d: DecideData) -> dict:
    """관찰 유지 수를 점수 상위 후보와 무작위 후보로 나눈다. 상위 후보에서도 많으면 사각지대 점수가 약하다는 신호."""
    accounts = [f for f in finals if f.kind == ACCOUNT and f.route == "사각지대 후보"]
    top = [f for f in accounts if not f.random_pick]
    rnd = [f for f in accounts if f.random_pick]
    return {"top": sum(f.action == WATCH for f in top), "top_total": len(top),
            "random": sum(f.action == WATCH for f in rnd), "random_total": len(rnd)}


def code_decisions(d: DecideData) -> list[FinalDecision]:
    """드러난 문제를 코드가 '처방 확정'으로 정한다. 원인 코드 글과 매출 하락이 서로 다른 출처라 D4를 넘는다."""
    out = []
    for t, k in d.known.items():
        cause = k.get("cause")
        if not cause:
            continue
        r = d.rows[t]
        texts = k["evidence"][cause]
        ids = texts + d.metric_ids.get(t, [])
        srcs = sorted({d.index.get(i).source for i in texts if d.index.get(i)})
        reason = (f"원인 코드 {cause} {d.codebook.get(cause, '')} 글 {len(texts)}개({', '.join(srcs)})와 "
                  f"매출 지표 {abs(r['metric_change']) * 100:.0f}% 하락이 서로 다른 출처라 D4 충족")
        dec = Decision(target=t, action=CONFIRM, reason=reason, evidence_ids=ids, cause_codes=[cause])
        f = finalize({t: dec}, [t], [], 0, d, batch=0, by="코드", problems=[], tools={})[0]
        f.route = "확인된 문제(코드 판단)"
        out.append(f)
    return out


def _trend_part(pt: dict) -> str:
    """후보 점수의 매출 추세 부분(11/22 7부 뒤에는 시장 흐름을 뺀 값, 기록이 짧으면 자료 부족)."""
    if pt.get("자료 부족"):
        return "매출 3개월 변화 자료 부족(대상 중앙값으로 채움)"
    if "매출 3개월 변화(시장 흐름 뺌)" in pt:
        return f"매출 3개월 변화(시장 흐름 뺌) {pt['매출 3개월 변화(시장 흐름 뺌)'] * 100:+.0f}%"
    return f"매출 3개월 변화 {pt.get('매출 3개월 변화', 0) * 100:+.0f}%"
