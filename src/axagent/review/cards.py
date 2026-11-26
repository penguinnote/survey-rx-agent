"""승인 카드 (U1). 승인을 받는 단계마다 사람이 볼 카드를 정해진 형식으로 만든다.

원칙
- 결정은 사람이 한다. 카드의 판단은 모두 '제안'이고, 누가 냈는지(AI 또는 규칙)를 적는다.
- 판단마다 이유 한 줄, 근거, 확신 정도(높음, 중간, 낮음)와 그 확신을 정한 기준을 붙인다.
- 가정이 든 숫자는 가정값, 범위, 출처를 같이 둔다.
- 카드에는 가린 값만 담는다. 상호 복원은 화면이 표시 규칙(reveal)으로 한다.

확신 정도
- AI가 낸 확신 값(매핑): 설정값 표의 '확신 높음 기준' 이상이면 높음, '확신 낮음 기준' 미만이면 낮음, 그 사이는 중간.
  검사에 걸린 판단은 값과 관계없이 낮음.
- 규칙 판정(데이터 모드): 기본은 높음. 연결률이 기준과 '판정 경계 근처 폭' 안이면 낮음(경계 근처). 경고가 있으면 중간.
- 원인 코딩: 모델에 확신 값을 묻지 않는다. 코드 검사 결과로 정한다.
  인용 확인, 유형 일치, 다시 묻지 않음이면 높음. 다시 물어 맞췄거나 코드가 둘이면 중간. 확인 필요면 낮음.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from typing import Any, Literal

from pydantic import BaseModel

from axagent.refdata import K, RefData

Confidence = Literal["높음", "중간", "낮음"]
HIGH, MID, LOW = "높음", "중간", "낮음"


class Evidence(BaseModel):
    label: str
    value: str
    ref: str | None = None            # 근거 ID (응답 ID, 원본 표 ID 등)


class AssumedNumber(BaseModel):
    """가정이 든 숫자. 값과 범위, 가정과 출처를 함께 보인다."""
    name: str
    value: str
    range: str
    assumption: str
    source: str


class Judgment(BaseModel):
    key: str                          # 고칠 때 쓰는 키 (열 이름, 고객 유형, 글 ID)
    number: str | None = None         # 승인 화면 번호 (원인 코딩)
    subject: str                      # 무엇에 대한 판단인가
    proposal: str                     # 제안
    proposed_by: Literal["AI", "규칙"]
    reason: str                       # 이유 한 줄
    evidence: list[Evidence] = []
    confidence: Confidence
    confidence_basis: str
    needs_check: bool = False
    group: str = ""                   # 화면에서 묶을 단위 (원본 표, 확인 필요/무작위 등)


class Metric(BaseModel):
    label: str
    value: str


class ApprovalCard(BaseModel):
    kind: Literal["mapping", "profile", "cause_coding", "knowledge", "questionnaire", "actionplan", "interview",
                  "update_rx", "plan_action"]
    step: str
    title: str
    approver: str
    headline: str
    metrics: list[Metric] = []
    judgments: list[Judgment] = []
    assumptions: list[AssumedNumber] = []
    warnings: list[str] = []
    edit: Literal["mapping", "cause_overrides", "knowledge_overrides", "action_decisions"] | None = None
    reject_to: str                    # 반려하면 돌아갈 단계 설명
    extra: dict[str, Any] = {}        # 카드 종류별 표 (코드 빈도, 새 코드 후보, 급한 응답 등)


def card_key(step: str) -> str:
    return f"approval_card:{step}"


# --------------------------------------------------------------------------- 확신 기준


class ConfidenceRules(BaseModel):
    high: float
    low: float
    near: float                       # 판정 경계 근처 폭 (비율, 5%p면 0.05)

    @classmethod
    def from_ref(cls, ref: RefData) -> ConfidenceRules:
        th = ref.th
        return cls(high=th.ratio(K.CONFIDENCE_HIGH), low=th.ratio(K.CONFIDENCE_LOW), near=th.ratio(K.NEAR_THRESHOLD))

    def of_score(self, score: float) -> Confidence:
        return HIGH if score >= self.high else LOW if score < self.low else MID

    def basis(self) -> str:
        return f"AI 확신 값 {self.high:g} 이상 높음, {self.low:g} 미만 낮음 (설정값 표)"


def _pct(x: float | None) -> str:
    return "해당 없음" if x is None else f"{x * 100:.0f}%"


# --------------------------------------------------------------------------- 매핑


def mapping_card(proposal: Any, summaries: Iterable[Any], issues: dict[str, list[str]], notes: list[str],
                 business_link: dict[str, int] | None, rules: ConfidenceRules, *, step: str, approver: str,
                 llm_used: bool, extras: dict[str, Any] | None = None) -> ApprovalCard:
    """extras(4부, mapping.enrich): 고객 코드가 없어 붙이지 못한 표([확인 필요]와 이을 수 있는 열), 표 잇기(키 일치율),
    고객 코드 점검(값이 거의 다 다르면 확신을 낮춤, 모델 확신보다 우선), 회차 나누기 단위, 유형 없을 때 기본 유형."""
    from axagent.ingest.mapping import JOIN_OK, ROUND_BY, describe_business_link
    from axagent.ingest.standard import TABLES

    extras = extras or {}
    pending = {x["source_id"]: x for x in extras.get("pending") or []}
    checks = extras.get("code_checks") or {}

    sums = {s.source_id: s for s in summaries}
    # 'source_id: LLM 제안이 … 규칙 제안을 씀' 노트가 있는 표는 규칙 제안이 남은 것이다
    fallback = {n.split(": ", 1)[0] for n in notes if "규칙 제안을 씀" in n}
    js: list[Judgment] = []
    for t in proposal.tables:
        s = sums.get(t.source_id)
        cols = {c.column: c for c in (s.columns if s else [])}
        errs = issues.get(t.source_id, [])
        by = "AI" if llm_used and t.source_id not in fallback else "규칙"
        label = TABLES[t.target_table].label if t.target_table in TABLES else "쓰지 않음"
        if (pd := pending.get(t.source_id)):              # 버리지 말고 묻기(4부)
            links = ", ".join(f"{x['column']} ↔ {x['table']}의 {x['other_column']} (값 겹침 {x['overlap'] * 100:.0f}%)"
                              for x in pd["links"]) or "없음(다른 표와 이름이나 값이 겹치는 열이 없음)"
            js.append(Judgment(
                key=t.source_id, subject=f"{t.source_id} 표 종류", proposal="확인 필요 (고객 코드가 없어 붙이지 못함)",
                proposed_by=by, reason=pd["why"], group=t.source_id,
                evidence=[Evidence(label="행 수", value=str(pd["rows"]), ref=t.source_id),
                          Evidence(label="쓸 만한 열", value=", ".join(f"{c}({k})" for c, k in pd["useful"][:6])),
                          Evidence(label="이을 수 있는 열", value=links)],
                confidence=LOW, needs_check=True,
                confidence_basis="표 종류와 고객 코드(또는 표 잇기)를 사람이 정해야 함. 정하지 않으면 쓰지 않음"))
        else:
            js.append(Judgment(
                key=t.source_id, subject=f"{t.source_id} 표 종류", proposal=f"{t.target_table or '쓰지 않음'} ({label})",
                proposed_by=by, reason=t.note or "열 구성으로 판단", group=t.source_id,
                evidence=[Evidence(label="행 수", value=str(s.n_rows) if s else "?", ref=t.source_id)],
                confidence=LOW if errs else HIGH, needs_check=bool(errs),
                confidence_basis="검사에 걸림: " + "; ".join(errs) if errs else "표 검사 통과"))
        for a in t.columns:
            c = cols.get(a.column)
            bad = [e for e in errs if a.column in e or a.target in e]
            ev = []
            if c is not None:
                ev.append(Evidence(label="값 예시(가린 값)", value=", ".join(c.examples[:3]) or "없음", ref=t.source_id))
                ev.append(Evidence(label="추정 타입", value=f"{c.inferred_type}, 빈칸 {c.blank_ratio * 100:.0f}%"))
            why = checks.get(f"{t.source_id}::{a.column}")
            js.append(Judgment(
                key=f"{t.source_id}::{a.column}", subject=f"열 '{a.column}'", proposal=a.target, proposed_by=by,
                reason=a.reason, evidence=ev, group=t.source_id,
                confidence=LOW if (bad or why) else rules.of_score(a.confidence), needs_check=bool(bad or why),
                confidence_basis=("검사에 걸림: " + "; ".join(bad)) if bad else
                (f"코드 점검(모델 확신 값보다 우선): {why}" if why else f"AI 확신 값 {a.confidence:.2f}. {rules.basis()}")))
        if t.question_columns:
            js.append(Judgment(
                key=f"{t.source_id}::문항 열", subject="가로형 문항 열", proposal=", ".join(t.question_columns),
                proposed_by=by, reason="문항 하나가 열 하나인 가로형이라 세로형으로 바꿈", group=t.source_id,
                confidence=MID, confidence_basis="문항 열 지정은 사람이 확인할 것을 권함"))
        for k in t.constants:
            fell = k.target == "customer_type" and t.source_id in (extras.get("type_fallback") or [])
            js.append(Judgment(
                key=f"{t.source_id}::상수::{k.target}", subject=f"상수 {k.target}", proposal=str(k.value),
                proposed_by="규칙" if fell else by, group=t.source_id,
                reason=(f"고객 유형 열이 없어 모두 설정 파일의 기본 유형('{k.value}')으로 둠" if fell else "열이 없어 값 하나로 채움"),
                confidence=LOW if fell else MID, needs_check=fell,
                confidence_basis=("유형이 다르면 상수를 고치거나 고객 기본 정보 표를 넣으세요(docs/assets/customer_types.csv)"
                                  if fell else "파일에 없는 값이라 사람이 확인할 것을 권함")))
        for j in t.joins or []:                               # 한 단계 표 잇기(4부)
            stt = (extras.get("joins") or {}).get(f"{t.source_id}:{j.target}") or {}
            rate = stt.get("rate")
            low = rate is None or rate < JOIN_OK
            ev = [Evidence(label="이어진 비율(키 일치율)",
                           value=f"{(rate or 0) * 100:.0f}% ({stt.get('matched', 0)}/{stt.get('rows', 0)}행)")]
            if stt.get("multi_rows"):
                ev.append(Evidence(label="한 키에 값이 여럿인 행",
                                   value=f"{stt['multi_rows']}행 (가장 많이 나온 값, 같으면 먼저 나온 값을 씀)"))
            js.append(Judgment(
                key=f"{t.source_id}::잇기::{j.target}", subject=f"칸 '{j.target}' (표 잇기)",
                proposal=f"{j.from_table}에서 {j.key_column}이 같은 행의 {j.from_value}", proposed_by=by,
                reason=j.reason, evidence=ev, group=t.source_id, confidence=LOW if low else MID, needs_check=low,
                confidence_basis=(f"이어진 비율이 {JOIN_OK * 100:.0f}% 미만" if low else
                                  "이어진 비율은 코드가 셈. 공통 키가 맞는지 사람이 확인할 것을 권함")))
        if t.round_by:
            js.append(Judgment(
                key=f"{t.source_id}::회차", subject="회차 나누기", proposal=f"응답 시각을 {t.round_by}로 나눔",
                proposed_by="규칙", reason="응답 표에 회차 열이 없어 응답 시각으로 회차를 나눔", group=t.source_id,
                confidence=MID, evidence=[Evidence(label="고를 수 있는 단위", value=", ".join(ROUND_BY))],
                confidence_basis="기본은 분기. 회차 단위가 다르면 바꾸세요"))
    lost: dict[str, list[dict[str, str]]] = {}
    for d in extras.get("dropped") or []:                     # 모델 제안 중 검사에 걸려 버린 칸(11/21 나)
        lost.setdefault(d["source_id"], []).append(d)
    for sid, items in lost.items():
        js.append(Judgment(
            key=f"{sid}::버린 칸", subject="AI 제안 중 버린 칸", proposal=", ".join(f"{d['kind']} {d['item']}" for d in items),
            proposed_by="규칙", reason="AI 제안 중 검사에 걸린 칸만 버리고 나머지는 살림", group=sid,
            evidence=[Evidence(label=f"{d['kind']} {d['item']}", value=d["reason"], ref=sid) for d in items[:8]],
            confidence=MID, needs_check=False,
            confidence_basis="버린 칸이 필요하면 아래 표에서 직접 짝지으세요"))
    reads = extras.get("read_summary") or []
    if reads:                                                 # 파일마다 읽기 요약을 맨 위에(11/21 다)
        bad = [r for r in reads if r["status"] != "정상"]
        js.insert(0, Judgment(
            key="파일 읽기 요약", subject=f"파일 읽기 요약 ({len(reads)}개 파일)",
            proposal=("모두 정상" if not bad else f"정상이 아닌 파일 {len(bad)}개: " + ", ".join(f"{r['file']}({r['status']})" for r in bad)),
            proposed_by="규칙", reason="파일마다 상태(정상, 글자 없음, 적게 뽑힘, 오류, 읽지 않음), 읽은 행 수, 열 수, 시트 수, 경고 수",
            group="파일 읽기 요약",
            evidence=[Evidence(label=r["file"], ref=r["file"], value=(
                f"{r['status']} · 행 {r['rows']} · 열 {r['cols']}" + (f" · 시트 {r['sheets']}" if r.get("sheets") else "")
                + (f" · 쪽 {r['pages']}" if r.get("pages") else "") + f" · 경고 {r['warnings']}"
                + (f" ({'; '.join(r['notes'][:3])})" if r.get("notes") else ""))) for r in reads],
            confidence=LOW if bad else HIGH, needs_check=bool(bad),
            confidence_basis=("정상이 아닌 파일은 내용이 빠졌을 수 있음. 원본을 다시 받거나 PDF·CSV로 요청" if bad else
                              "모든 파일을 읽었음. 경고(숨긴 시트, 값이 저장되지 않은 수식, 병합 칸)는 아래 근거에")))
    cands = extras.get("account_candidates") or []
    if cands:                                                 # 고객 코드가 붙지 않은 표가 있을 때 거래처 코드 후보(11/21 나)
        js.insert(1 if reads else 0, Judgment(
            key="거래처 코드 후보", subject="거래처 코드 후보 (고객 코드가 붙지 않은 표가 있음)",
            proposal=f"{cands[0]['table']}의 '{cands[0]['column']}'", proposed_by="규칙",
            reason="ID 모양 열 중 값 종류가 행 수의 절반 미만이고 같은 값이 여러 번 나오는 열. 다른 표와 값이 겹치면 앞에 둠",
            group="거래처 코드 후보",
            evidence=[Evidence(label=f"{c['table']} · {c['column']}", ref=c["table"], value=(
                f"값 종류 {c['distinct']}개 / {c['rows']}행({c['share'] * 100:.0f}%), 여러 번 나온 값 {c['repeat'] * 100:.0f}%"
                + (", 겹치는 열: " + ", ".join(f"{o['table']}의 {o['column']} {o['overlap'] * 100:.0f}%" for o in c["overlaps"])
                   if c["overlaps"] else ", 다른 표와 겹치는 값 없음"))) for c in cands],
            confidence=LOW, needs_check=True,
            confidence_basis="담당자가 후보를 고르면 그 표는 이 열을 고객 코드로 쓰고, 다른 표는 공통 키로 이어 가져옵니다"))
    link = describe_business_link(business_link or {})
    n_check = sum(j.needs_check for j in js)
    return ApprovalCard(
        kind="mapping", step=step, title="열 매핑 확인", approver=approver,
        headline=f"원본 표 {len(proposal.tables)}개의 열을 표준 테이블 칸에 짝지은 제안입니다. 확인 필요 {n_check}건.",
        metrics=[Metric(label="원본 표", value=str(len(proposal.tables))),
                 Metric(label="짝지은 열", value=str(sum(len(t.columns) for t in proposal.tables))),
                 Metric(label="확인 필요", value=str(n_check))],
        judgments=js, warnings=[*notes, *([link] if link else [])], edit="mapping",
        reject_to="같은 단계에서 반려 사유를 붙여 매핑 제안을 다시 받음",
        extra={"business_link": business_link or {}})


# --------------------------------------------------------------------------- 데이터 판정


def profile_card(res: Any, est: Any, rules: ConfidenceRules, *, step: str, approver: str,
                 business_link: str | None = None, signals: dict[str, dict[str, Any]] | None = None) -> ApprovalCard:
    from axagent.ingest.profile import SURVEY_ONLY, UNLINKED
    from axagent.llm.budget import ESTIMATE_RANGE, TOKENS

    js: list[Judgment] = []
    for p in res.profiles:
        if p.mode == SURVEY_ONLY:
            reason = "매출 지표 데이터(주문, 기기 기록)가 없어 설문만으로 분석"
        elif p.mode == UNLINKED:
            reason = f"연결률 {_pct(p.link_rate)}가 기준 {_pct(p.link_threshold)} 미만이라 고객 단위로 잇지 않음"
        else:
            reason = f"연결률 {_pct(p.link_rate)}가 기준 {_pct(p.link_threshold)} 이상이라 '{p.mode}'"
        near = p.link_rate is not None and abs(p.link_rate - p.link_threshold) < rules.near
        if near:
            conf, basis = LOW, f"연결률이 기준과 {rules.near * 100:.0f}%p 안이라 경계 근처 (설정값 표)"
        elif p.warnings:
            conf, basis = MID, "규칙 판정이지만 경고가 있음: " + "; ".join(p.warnings)
        else:
            conf, basis = HIGH, "정해진 규칙대로 판정했고 경계에서 떨어져 있음"
        js.append(Judgment(
            key=p.customer_type, subject=f"{p.customer_type} 데이터 모드", proposal=p.mode, proposed_by="규칙",
            reason=reason, confidence=conf, confidence_basis=basis, needs_check=near or bool(p.warnings),
            group="데이터 모드",
            evidence=[Evidence(label="응답 고객(익명 포함)", value=str(p.respondents)),
                      Evidence(label="매출 지표와 연결", value=str(p.linked)),
                      Evidence(label="매출 지표", value=p.metric or "없음"),
                      Evidence(label="데이터 기간", value=f"{p.data_months}개월" if p.data_months else "해당 없음")]))
        if p.seasonal_method:
            js.append(Judgment(
                key=f"{p.customer_type}::계절", subject=f"{p.customer_type} 계절 보정 방식", proposal=p.seasonal_method,
                proposed_by="규칙", group="기간",
                reason=f"데이터가 {p.data_months}개월이라 " + ("전년 같은 달이 있음" if p.data_months >= 13
                                                              else "13개월이 안 되어 전년 같은 달이 없음"),
                confidence=HIGH, confidence_basis="개월 수로 정하는 규칙"))
    s = res.split
    js.append(Judgment(
        key="기간 분리", subject="학습과 평가 기간", proposal=s.evaluation_method, proposed_by="규칙", group="기간",
        reason=(f"회차가 {len(s.rounds)}개라 마지막 회차({', '.join(s.eval_rounds)})를 평가용으로 둠"
                if s.eval_rounds else "회차가 1개라 결과가 적힌 사례 일부를 떼어 평가"),
        evidence=[Evidence(label="학습 회차", value=", ".join(s.train_rounds) or "없음"),
                  Evidence(label="평가 시작일", value=s.eval_start.isoformat() if s.eval_start else "없음",
                           ref=s.eval_start_source)],
        confidence=HIGH, confidence_basis="회차 수로 정하는 규칙"))
    for t, a in (signals or {}).items():
        dropped = a.get("unavailable") or {}
        js.append(Judgment(
            key=f"{t}::신호", subject=f"{t} 사각지대 신호", proposal=", ".join(a["used"]), proposed_by="규칙",
            group="사각지대 신호",
            reason=("뺀 신호: " + "; ".join(f"{k}({v})" for k, v in dropped.items()) + ". 0으로 넣지 않고 평균에서 뺌")
            if dropped else "네 신호를 모두 계산할 수 있음",
            evidence=[Evidence(label="내용 어긋남 근거", value=", ".join(a.get("mismatch_sources") or []) or "없음")],
            confidence=HIGH, confidence_basis="데이터에 그 칸과 자료가 있는지로 정하는 규칙"))
    lo, hi = ESTIMATE_RANGE
    assumed = []
    if est is not None:
        cost = f"${est.cost:.3f}" if est.cost is not None else "가격 모름"
        rng = f"${est.cost * lo:.3f} ~ ${est.cost * hi:.3f}" if est.cost is not None else "가격 모름"
        assumed.append(AssumedNumber(
            name="남은 단계 예상 비용", value=f"{cost} (호출 {est.calls}번)", range=rng,
            assumption="; ".join(f"{x.step} {x.calls}번 ({x.basis})" for x in est.lines),
            source=f"호출당 토큰 가정 {TOKENS['cause_coding_base']} 등 (budget.TOKENS, 11/19 실측 포함)"))
    warnings = [*res.warnings, *(est.warnings if est is not None else [])]
    if business_link:
        warnings.append(business_link)
    return ApprovalCard(
        kind="profile", step=step, title="데이터 모드와 기간 확인", approver=approver,
        headline="고객 유형별로 어떤 데이터로 분석할지와 학습, 평가 기간을 나눈 규칙 판정입니다.",
        metrics=[Metric(label="고객 유형", value=str(len(res.profiles))),
                 Metric(label="평가 방식", value=s.evaluation_method),
                 Metric(label="예상 호출", value=str(est.calls) if est is not None else "?")],
        judgments=js, assumptions=assumed, warnings=warnings,
        reject_to="매핑 확인으로 돌아감 (판정이 틀렸다면 대개 고객 코드나 고객 유형 열 매핑이 틀림)",
        extra={"profiles": [p.model_dump(mode="json") for p in res.profiles],
               "split": s.model_dump(mode="json")})


# --------------------------------------------------------------------------- 원인 코딩


def cause_reason(r: Any, names: dict[str, str]) -> str:
    """원인 코딩의 이유 한 줄. 모델에 묻지 않고 코드북 정의로 만든다."""
    if not r.codes:
        return "애로나 원인이 드러나지 않아 원인 없음"
    parts = []
    for h in r.codes:
        if h.code == "C99":
            parts.append("코드북에 맞는 코드가 없어 기타" + (f" (새 주제: {r.new_topic})" if r.new_topic else ""))
        elif h.quote:
            parts.append(f"'{h.quote}'가 {h.code} {names.get(h.code, '')}에 해당")
        else:
            parts.append(f"{h.code} {names.get(h.code, '')} (원문 인용 없음)")
    return "; ".join(parts)


def cause_confidence(r: Any) -> tuple[Confidence, str]:
    if r.status == "확인 필요":
        return LOW, "코드 검사에 걸림: " + "; ".join(r.reasons)
    if r.retried or len(r.codes) > 1:
        return MID, "다시 물어 맞췄거나 코드가 둘" if r.retried else "코드가 둘이라 사람이 볼 것을 권함"
    return HIGH, "인용이 원문에 있고 고객 유형과 맞으며 한 번에 분류됨"


def cause_card(results: list[Any], run: Any, col: Any, codebook: Iterable[Any], need: list[str], sample: list[str],
               *, step: str, approver: str, extra_notes: list[str]) -> ApprovalCard:
    from axagent.coding.cause import frequency, new_code_candidates, review_index

    names = {c.code_id: c.name or "" for c in codebook}
    by = {r.item_id: r for r in results}
    idx = review_index(need, sample)
    rev = {v: k for k, v in idx.items()}
    js = []
    for group, ids in (("확인 필요", need), ("무작위 확인", sample)):
        for i in ids:
            r = by[i]
            conf, basis = cause_confidence(r)
            js.append(Judgment(
                key=i, number=rev[i], subject=r.text, group=group,
                proposal=", ".join(f"{c} {names.get(c, '')}" for c in r.code_ids) or "원인 없음",
                proposed_by="AI" if r.source == "LLM" else "규칙", reason=cause_reason(r, names),
                evidence=[Evidence(label="원문 인용", value=h.quote, ref=i) for h in r.codes if h.quote]
                + [Evidence(label="고객 유형", value=r.customer_type or "모름"),
                   Evidence(label="종류", value=r.kind)]
                + ([Evidence(label="검사", value="; ".join(r.reasons))] if r.reasons else []),
                confidence=conf, confidence_basis=basis, needs_check=r.status == "확인 필요"))
    s = run.stats if run is not None else {}
    qf, ql = s.get("quote_ok_first"), s.get("quote_ok_final")
    return ApprovalCard(
        kind="cause_coding", step=step, title="원인 코딩 일부 확인", approver=approver,
        headline=(f"자유응답과 영업 메모 {col.total}개를 원인 코드북으로 분류한 AI 제안입니다. "
                  f"확인 필요 {len(need)}건과 무작위 {len(sample)}건을 봐 주세요."),
        metrics=[Metric(label="글", value=str(col.total)),
                 Metric(label="호출", value=f"{s.get('calls', 0)}번"),
                 Metric(label="인용 확인", value=_pct(ql)),
                 Metric(label="버린 ID", value=str(len(s.get("dropped_ids") or []))),
                 Metric(label="확인 필요", value=str(len(need)))],
        judgments=js, edit="cause_overrides",
        warnings=[f"같은 글을 묶어 {s.get('items', 0)}개로 보냄. 인용이 원문에 있는 비율: 첫 답 {_pct(qf)}, 최종 {_pct(ql)}",
                  *extra_notes],
        reject_to="같은 단계에서 반려 사유를 붙여 다시 분류함 (호출이 다시 듦)",
        extra={"frequency": frequency(results), "candidates": new_code_candidates(results)[:10],
               "urgent": [{"customer_code": r.customer_code, "customer_type": r.customer_type, "text": r.text}
                          for r in results if r.urgent],
               "review_index": idx, "code_names": names})



# --------------------------------------------------------------------------- 지식 추출


def knowledge_card(items: list[Any], stats: dict, n_docs: int, *, step: str, approver: str, seed: str,
                   n_random: int, notes: list[str], unread: dict[str, str] | None = None,
                   table_lost: list[str] | None = None) -> ApprovalCard:
    """기간 확인 필요 항목을 맨 위에, 그다음 기본 제외, 인용 확인 필요, 새 액션 후보, 무작위 확인 순서."""
    import random as _random

    from axagent.knowledge.extract import CASE, CHECK, DEFAULT_OUT, INCLUDED, PERIOD_CHECK

    def judge(it: Any, group: str) -> Judgment:
        d = it.data
        if it.kind == CASE:
            subject = d.get("summary") or it.quote
            proposal = (f"원인 {', '.join(d['cause_codes']) or '없음'} → 액션 {', '.join(d['action_ids']) or '없음'}"
                        + (f" (새 액션 후보: {d['new_action']})" if d.get("new_action") else "")
                        + f" / 결과 {d.get('result')}" + (f" {d['result_detail']}" if d.get("result_detail") else ""))
        else:
            subject = d.get("text", "")
            proposal = f"{it.kind} ({d.get('qtype') or d.get('kind') or ''})"
        src = it.source
        if not it.quote_ok:
            conf, basis = LOW, "인용이 원문에 없음"
        elif it.date is None or d.get("new_action"):
            conf, basis = MID, "날짜가 없거나 새 액션 후보라 사람이 볼 것을 권함"
        else:
            conf, basis = HIGH, "인용이 원문에 있고 날짜로 학습 기간이 확인됨"
        return Judgment(
            key=it.id, number=it.id, subject=subject, proposal=proposal, proposed_by="AI", group=group,
            reason=(f"원문 '{it.quote}'" if it.quote else "인용 없음") + (f". {'; '.join(it.flags)}" if it.flags else ""),
            evidence=[Evidence(label="원문 위치", value=f"{src['file']} · {src.get('heading') or '제목 없음'} · "
                                                          f"{src.get('offset')}자", ref=src.get("chunk")),
                      Evidence(label="날짜", value=f"{it.date or '없음'} ({it.date_source})")],
            confidence=conf, confidence_basis=basis, needs_check=group != "무작위 확인")

    groups = [("기간 확인 필요", [it for it in items if it.status == PERIOD_CHECK]),
              ("기본 제외 (결과 있는 사례, 날짜 없음)", [it for it in items if it.status == DEFAULT_OUT]),
              ("인용 확인 필요", [it for it in items if it.status == CHECK]),
              ("새 액션 후보", [it for it in items if it.status == INCLUDED and it.data.get("new_action")])]
    shown = {it.id for _, g in groups for it in g}
    rest = [it for it in items if it.kind == CASE and it.status == INCLUDED and it.id not in shown]
    sample = sorted(_random.Random(seed).sample(rest, min(n_random, len(rest))), key=lambda it: it.id)
    groups.append(("무작위 확인", sample))
    js = [judge(it, g) for g, its in groups for it in its]
    count = Counter(it.status for it in items)
    kinds = Counter(it.kind for it in items if it.status in (INCLUDED, PERIOD_CHECK))
    return ApprovalCard(
        kind="knowledge", step=step, title="지식 추출 확인", approver=approver,
        headline=(f"회사 문서 {n_docs}개에서 뽑은 사례, 설문 문항, 문체 예시 후보입니다. 원인 코드와 액션 연결이 맞는지, "
                  "기간이 확인되지 않은 항목을 넣을지 봐 주세요."),
        metrics=[Metric(label="조각", value=f"{stats.get('chunks', 0)} (평가 기간 {stats.get('eval_chunks', 0)} 뺌)"),
                 Metric(label="사례", value=str(kinds.get(CASE, 0))), Metric(label="문항", value=str(kinds.get("문항", 0))),
                 Metric(label="기간 확인 필요", value=str(count.get(PERIOD_CHECK, 0))),
                 Metric(label="기본 제외", value=str(count.get(DEFAULT_OUT, 0)))],
        judgments=js, edit="knowledge_overrides",
        # 읽지 못한 문서와 표 내용이 빠진 문서를 알림 맨 앞에 둔다
        warnings=[f"읽지 못한 문서: {f}. {e[:160]}" for f, e in (unread or {}).items()]
        + [f"표 내용 빠짐: {f} (LibreOffice 변환이 안 돼 hwp5txt로 읽음. 표 안의 글은 추출에 쓰이지 않음)"
           for f in table_lost or []] + notes,
        reject_to="같은 단계에서 반려 의견을 붙여 다시 뽑음 (호출이 다시 듦)",
        extra={"stats": stats, "status_counts": dict(count), "unread_docs": unread or {},
               "table_lost_docs": table_lost or []})



# --------------------------------------------------------------------------- 설문 배포 (승인 ①)


def questionnaire_card(questions: list[Any], materials: list[Any], *, step: str, approver: str, hyp_source: str,
                       missing_hyp: list[str], time_notes: list[str], recipients: dict[str, dict],
                       review_log: dict, draft_log: dict, seconds_cap: dict[str, int],
                       hypothesis_plan: list[dict] | None = None) -> ApprovalCard:
    """다음 회차 설문. 새 문항마다 출처(가설, 반복된 원인), 검사와 검수 결과. 바꾸지 않는 문항과 받는 사람도 함께."""
    from axagent.decide.questionnaire import BY_CAP, CUT_TIME, INCLUDED, option_label, survey_seconds

    by_mat = {m.mid: m for m in materials}
    js = []
    for q in questions:
        if q.fixed:
            continue
        r = q.review or {}
        st = r.get("status", "")
        if q.status != INCLUDED or st == "확인 필요" or q.checks and any(c.startswith("확인 필요") for c in q.checks):
            conf, basis = LOW, "검수에서 반려가 남았거나 응답 시간 상한으로 빠짐"
        elif q.rewritten or st == "반려 후 수정해 통과":
            conf, basis = MID, "코드 검사나 검수에 한 번 걸려 다시 씀"
        else:
            conf, basis = HIGH, "코드 검사와 검수를 한 번에 통과"
        m = by_mat.get(q.material)
        js.append(Judgment(
            key=q.qid, number=q.qid, subject=q.text, proposed_by="AI", group=q.survey,
            proposal=f"{q.qtype}" + (f" · {q.form}" if q.form else "")
            + (f" · 선택지 {'; '.join(option_label(o, cs) for o, cs in zip(q.options, q.option_codes or [[]] * len(q.options)))}"
               if q.options else "")
            + ("" if q.status == INCLUDED else f" · {q.status}"),
            reason=f"{q.source} {q.material}: {q.material_text}"[:200],
            evidence=[Evidence(label="근거 글", value=(", ".join(m.evidence_ids) if m else "") or "없음"),
                      Evidence(label="검수", value=st or "검수 안 함")]
            + ([Evidence(label="처음 걸린 것", value=" / ".join(q.hits_first)[:200])] if q.hits_first else []),
            confidence=conf, confidence_basis=basis, needs_check=conf != HIGH))
    surveys: dict[str, list[Any]] = {}
    for q in questions:
        surveys.setdefault(q.survey, []).append(q)
    def secs(k: str, qs: list[Any]) -> str:
        per = survey_seconds(qs, k)
        cap = seconds_cap.get(k) if isinstance(seconds_cap, dict) else seconds_cap
        body = ", ".join(f"{t} {s}초" if t else f"{s}초" for t, s in per.items())
        return body + (f" / 상한 {cap}초" if cap else "")

    metrics = [Metric(label=f"{k} 문항", value=f"{sum(q.status == INCLUDED for q in qs)}개, {secs(k, qs)}")
               for k, qs in surveys.items()]
    warns = [f"가설 {h} 문항 없음 (확인 필요)" for h in missing_hyp] + time_notes
    warns += [f"가설 {r['hypothesis']}: {BY_CAP} (설문마다 상한)" for r in hypothesis_plan or [] if r["status"] == BY_CAP]
    warns += [f"검수 안 됨: {t}" for t in review_log.get("not_reviewed") or []]
    warns += [f"문항 확인 필요: 재료 {k}. 다시 써도 코드 검사를 통과한 후보가 없음" for k in draft_log.get("needs_check") or []]
    return ApprovalCard(
        kind="questionnaire", step=step, title="다음 회차 설문 배포 (승인 ①)", approver=approver,
        headline=("다음 회차에 보낼 설문입니다. 회사 핵심 문항과 짧은 설문 템플릿은 바꾸지 않았습니다. 원인 문항은 코드가 "
                  "가설 코드와 지난 회차 빈도로 선택지를 골랐고(LLM 안 씀, 보이는 순서는 응답자마다 섞음), 가장 위 가설은 "
                  f"사실이나 정도를 묻는 문항으로 확인합니다(가설 출처: {hyp_source}). 새 문항은 코드 검사와 검수 모델 검수를 "
                  "거쳤습니다. "
                  "문자로 보내는 설문은 수신 동의 고객에게만 갑니다."),
        metrics=metrics, judgments=js, warnings=warns,
        reject_to="같은 단계에서 반려 의견을 붙여 새 문항을 다시 씀 (호출이 다시 듦)",
        extra={"surveys": {k: [q.model_dump() for q in qs] for k, qs in surveys.items()}, "recipients": recipients,
               "seconds_cap": seconds_cap, "missing_hypotheses": missing_hyp, "time_notes": time_notes,
               "hypothesis_plan": hypothesis_plan or [],
               "hypothesis_source": hyp_source, "cut": [q.qid for q in questions if q.status == CUT_TIME]})


# --------------------------------------------------------------------------- 승인 ② (M16)


def actionplan_card(units: list[Any], held: list[dict], *, asm: Any, limits: Any, rework_log: list[dict],
                    notice_log: dict, step: str, approver: str, carried: dict[str, dict],
                    retention_lines: dict[str, str] | None = None) -> ApprovalCard:
    """처방 실행 승인. 묶음(고객 유형 × 액션)마다 한 번, 비용이나 할인이 드는 처방은 한 건씩.
    판단마다 이유, 대상, 안내문 샘플, 비용. 한도 계산에 든 가정값과 반려 기록도 함께."""
    from axagent.decide.actionplan import BUNDLE, NO_NOTICE, NOTICE_CHECK, SINGLE, control_text, notice_blocked
    from axagent.refdata import A

    js = []
    for n, u in enumerate(units, start=1):
        low = [i for i in u.items if i.confidence.startswith("낮은 확신")]
        stop = notice_blocked(u)
        if u.flags or u.notice.status.startswith(NOTICE_CHECK) or low or stop:
            conf, basis = LOW, "; ".join(
                (["처방 확신 낮음 " + ", ".join(i.target for i in low)] if low else [])
                + (["안내문 " + u.notice.status] if u.notice.status.startswith(NOTICE_CHECK) else [])
                + list(u.flags) + ([f"승인 불가: {stop}"] if stop else []))
        elif any(i.rework for i in u.items):
            conf, basis = MID, "승인 ②에서 반려돼 다시 고른 처방"
        else:
            conf, basis = HIGH, "처방 확신과 안내문 검사를 모두 통과"
        reasons = [i.rejections[-1] for i in u.items if i.rejections]
        ev = [Evidence(label="대상", value=", ".join(u.targets)),
              Evidence(label="비용", value=f"{u.cost_total:,.0f}원" + (" (할인)" if any(i.discount for i in u.items) else "")),
              Evidence(label="안내문", value=(f"[{u.notice.channel}] {u.notice.title}: {u.notice.body}"
                                             if u.notice.body else u.notice.status or NO_NOTICE))]
        ev += [Evidence(label=f"{i.target} 거래 유지 가치", value=retention_lines[i.item_id])
               for i in u.items if retention_lines and i.item_id in retention_lines]       # 36부: 유지 가치 스위치가 켜졌을 때만
        if u.control or u.recipients:
            ev.append(Evidence(label="대조군", value=control_text(u) if u.control else
                               f"대상 {len(u.recipients)}명이라 대조군 없음 (기준 미만)"))
        ev += [Evidence(label="반려 반영", value=f"{r['action']} {r.get('action_name', '')} 반려 ({r['by']}: "
                                              f"{r['reason']}) → 다시 고름") for r in reasons]
        js.append(Judgment(
            key=u.unit_id, number=str(n), subject=u.title(), group=u.mode, proposed_by="AI",
            proposal=("묶음 승인" if u.mode == BUNDLE else "건별 확인") + f" · {u.channel} · 담당 {u.owner}",
            reason=next((i.reason for i in u.items if i.reason), "")[:200], evidence=ev, confidence=conf,
            confidence_basis=basis, needs_check=conf == LOW))
    nums = [asm.get(x) for x in (A.SALES_HEADCOUNT, A.SALES_VISITS_PER_MONTH, A.RX_VISIT_SHARE, A.MONTHLY_SEND_LIMIT)]
    assumed = [AssumedNumber(name=x.item, value=f"{x.value:g}{x.unit}", range=f"{x.low:g}~{x.high:g}{x.unit}",
                             assumption=x.label().split("(")[-1].rstrip(")").split(", ")[-1], source=x.source)
               for x in nums]
    warns = [f"한도나 검사로 보류: {h['target']} {h['action_id']} {h['action_name']} ({h['status']}"
             + (f": {h['notes'][-1]}" if h["notes"] else "") + ")" for h in held]
    warns += [f"안내문 확인 필요: {u.title()} ({u.notice.status})" for u in units
              if u.notice.status.startswith(NOTICE_CHECK)]
    warns += [f"{u.title()}: {f}" for u in units for f in u.flags]
    segs = {u.customer_type: u for u in units if u.control}
    warns += [f"{seg} 세그먼트: {control_text(u)}. 대조군은 이번 달 어떤 처방 안내문도 받지 않음(회차마다 새로 뽑음)"
              for seg, u in segs.items()]
    warns += [f"승인 불가 {u.title()}: {notice_blocked(u)}. 칸을 채우거나 고치면 검사를 다시 돌리고 승인할 수 있음"
              for u in units if notice_blocked(u)]
    if notice_log.get("error"):
        warns.append(f"안내문 빈칸 채우기 호출 실패: {notice_log['error']}")
    cost = sum(u.cost_total for u in units)
    metrics = [Metric(label="묶음", value=f"{sum(u.mode == BUNDLE for u in units)}개 "
                      f"({sum(len(u.items) for u in units if u.mode == BUNDLE)}건)"),
               Metric(label="비용 처방 (건별)", value=f"{sum(u.mode == SINGLE for u in units)}건"),
               Metric(label="비용 합계", value=f"{cost:,.0f}원"),
               Metric(label="보류", value=f"{len(held)}건"),
               Metric(label="영업 방문 한도", value=f"{limits.visits_cap}회")]
    return ApprovalCard(
        kind="actionplan", step=step, title="처방 실행 승인 (승인 ②)", approver=approver, edit="action_decisions",
        headline=("이번 달 실행할 처방입니다. 비용이 들지 않는 처방은 고객 유형과 액션별로 묶어 한 번에, 비용이나 "
                  "할인이 드는 처방은 한 건씩 확인합니다. 반려하면 그 처방만 사유를 붙여 다시 고르고, 다시 고른 처방이 "
                  "또 반려되면 보류합니다. 개인 고객 발송은 승인 뒤 수신 동의 고객에게만 갑니다."),
        metrics=metrics, judgments=js, assumptions=assumed, warnings=warns,
        reject_to="반려한 처방만 사유를 붙여 M9가 그 액션을 빼고 한 번 다시 고름. 또 반려되거나 남은 후보가 없으면 보류(반려)",
        extra={"units": [u.model_dump() for u in units], "held": held, "rework_log": rework_log,
               "carried": carried, "limit_basis": limits.basis})


# --------------------------------------------------------------------------- 인터뷰 (M17)


def interview_card(sessions: list[Any], *, step: str, approver: str, max_q: int) -> ApprovalCard:
    """인터뷰 마감. 승인하면 결과를 모아 처방으로 이어진다. 대화 내용은 화면이 저장된 대화를 바로 읽어 보인다."""
    js = [Judgment(key=s.sid, number=str(i), subject=f"{s.account} · {s.route}", group=s.route, proposed_by="AI",
                   proposal="인터뷰 진행" if s.route == "링크" else "담당자 연락(방문이나 전화)으로 같은 질문 진행",
                   reason=(s.hypothesis.get("reason") or "")[:200],
                   evidence=[Evidence(label="가설 원인", value=", ".join(s.hypothesis.get("cause_codes") or []) or "없음"),
                             Evidence(label="가설 근거", value=" / ".join(s.hypothesis.get("evidence") or [])[:200] or "없음")],
                   confidence=MID, confidence_basis="대화가 끝나야 원인이 정해짐")
          for i, s in enumerate(sessions, start=1)]
    return ApprovalCard(
        kind="interview", step=step, title="인터뷰 마감", approver=approver,
        headline=(f"오케스트레이터가 고른 거래처 {len(sessions)}곳과 인터뷰합니다. 질문은 최대 {max_q}개이고, 운영 중단 고민(C16)이 "
                  "나오면 바로 담당자에게 넘깁니다. 할인, 보상, 일정은 약속하지 않습니다. 마감(승인)하면 원인이 확인된 곳은 "
                  "인터뷰를 별도 출처로 세어 D4를 다시 보고, 처방으로 이어집니다. 시연 대화는 근거에서 뺍니다."),
        metrics=[Metric(label="인터뷰", value=f"{len(sessions)}곳"),
                 Metric(label="사장 직접", value=f"{sum(s.route == '링크' for s in sessions)}곳"),
                 Metric(label="담당자 연락", value=f"{sum(s.route != '링크' for s in sessions)}곳")],
        judgments=js, reject_to="같은 단계를 다시 돌려 빠진 대상의 대화를 엶 (이미 연 대화는 그대로)",
        extra={"sids": [s.sid for s in sessions], "max_q": max_q})
