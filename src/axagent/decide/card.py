"""처방 카드 (M10). 처방 조합(M9) 결과를 사람이 읽는 카드로 만든다.

나누는 일
- 코드: 우선순위 목록(B2B, B2C) 나누기, 목록마다 공식 하나, 성공 가능성과 수치 줄, 확신 표시, 카드 조립, 문체 검사, 수치 대조
- LLM: 카드마다 상황 한두 줄, 액션마다 제안 한 줄, 판단 이유 한 줄. 수치는 입력에 있는 것만 쓴다

우선순위 공식 (목록마다 하나, 섞지 않음)
- 이익 공식: 주문이나 출력 자료가 있는 대상이 연결률 기준(70%) 이상인 목록. 대상 점수 = 고른 액션 중 가장 큰
  (기대 효과 × 성공 가능성) ÷ 비용
- 심각도×규모: 그 밖의 목록. 심각도는 처방의 원인 코드 심각도(원인 코드북, 3 높음 2 중간 1 낮음, 원인 코드가 여럿이면
  가장 높은 것). 사각지대 점수는 숨은 문제를 찾는 점수라 쓰지 않는다. 규모는 거래처의 계절 보정한 기대 수준(없으면 최근 달),
  세그먼트는 응답자 중 그 원인 코드 비율. 규모를 모르면 1로 두고 표시

문체 (style_guide.md의 처방 카드 기준)
- 시스템 지시 앞부분에 공통 원칙, 처방 카드 기준, 숫자와 표기, 예시를 고정해서 넣는다
- LLM이 쓴 칸만 검사한다. 코드가 쓴 줄(템플릿)과 근거 원문은 검사하지 않는다
- 걸리면 걸린 표현과 이유를 붙여 한 번 다시 쓰게 하고, 다시 쓴 글도 걸리면 '문체 확인 필요'
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any, Callable

from pydantic import BaseModel

from axagent.boundary.quoting import quote
from axagent.decide.names import match_targets
from axagent.boundary.style import NEEDS_CHECK, check_text, rewrite_note, style_prefix
from axagent.decide.prescribe import BLOCKED, LOW, OVER_LIMIT, SELECTED, Target
from axagent.refdata import K, RefData

KIND = "처방 카드"
B2B, B2C = "B2B", "B2C"
LIST_NAMES = {B2B: "B2B 목록 (영업 방문 한도)", B2C: "B2C 목록 (개인 발송 한도)"}
PROFIT, SEVERITY = "이익 공식", "심각도×규모"
STYLE_OK, STYLE_REWRITTEN = "통과", "다시 써서 통과"
_NUM_UNIT = re.compile(r"(\d[\d,.]*)\s*(원|%|건|회|매|팩|명|일|개월|달)")
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
_EVIDENCE_ID = re.compile(r"\b[RMOD]:[^\s,)]+")


def numbers_in(text: str) -> set[str]:
    """글 속 숫자 토큰. 쉼표가 있든 없든 같은 숫자로 본다."""
    out = set()
    for n in _NUM.findall(text):
        out |= {n, n.replace(",", "")}
    return out


# --------------------------------------------------------------------------- 카드 자료


class CardAction(BaseModel):
    action_id: str
    name: str
    channel: str
    owner: str
    due: str
    status: str
    cost: float
    effect_lo: float | None
    effect_mid: float | None
    effect_hi: float | None
    effect_basis: str
    assumptions: list[str] = []
    estimated: bool = False
    success_p: float
    success_basis: str
    confidence: str = ""
    notes: list[str] = []
    line: str = ""                       # LLM이 쓴 제안 한 줄

    def effect_text(self) -> str:
        if self.effect_mid is None:
            return f"효과 계산 불가 ({self.effect_basis})"
        from axagent.decide import retention as rt

        if rt.is_retention_basis(self.effect_basis):        # 36부: 거래 유지 가치(스위치가 켜졌을 때만 생김)
            return rt.effect_text(self.effect_lo, self.effect_hi, self.effect_basis)
        return f"예상 효과 월 {self.effect_lo:,.0f}~{self.effect_hi:,.0f}원(추정)"

    def score(self) -> float | None:
        if self.effect_mid is None or self.status != SELECTED:
            return None
        return math.inf if self.cost <= 0 else self.effect_mid * self.success_p / self.cost


class Card(BaseModel):
    target: str
    kind: str
    customer_type: str | None
    list_key: str
    formula: str = ""
    rank: int = 0
    score: float | None = None
    score_text: str = ""
    cause_codes: list[str] = []
    cause_names: list[str] = []
    route: str = ""
    dropped: bool = False
    situation: str = ""                  # LLM
    reason: str = ""                     # LLM
    actions: list[CardAction] = []
    evidence: list[dict] = []            # 근거 원문(가린 글). 문체 검사 안 함
    facts: list[str] = []                # 가설 문항(사실·정도)의 다음 회차 답. 카드 근거 숫자로 쓴다
    confidence: str = ""
    style: dict = {}                     # status, first, final
    checks: list[str] = []
    proposed_by: str = "AI"
    review: dict = {}                    # 검토 에이전트(M12) 결과. 반려되면 수정 전후 카드

    def written(self) -> str:
        """LLM이 쓴 칸만. 문체 검사와 수치 대조의 대상."""
        return "\n".join([self.situation, *[a.line for a in self.actions], self.reason]).strip()

    def text(self) -> str:
        """카드 전체 글. 순서는 대상, 원인과 근거, 제안 행동, 예상 효과, 확신 정도 (검토 에이전트가 읽는다)."""
        head = f"{self.target} · {self.customer_type or ''} · {LIST_NAMES[self.list_key]} {self.rank}위"
        out = [head, f"원인 {', '.join(f'{c} {n}' for c, n in zip(self.cause_codes, self.cause_names))}"]
        out += [f"근거 숫자(설문 답) {f}" for f in self.facts]
        if self.situation:
            out.append(self.situation)
        for a in self.actions:
            tag = "" if a.status == SELECTED else f" [{a.status}]"
            out.append(f"- {a.line or a.name}{tag}")
            out.append(f"  {a.action_id} {a.name} · {a.channel} · {a.owner} · {ko_date(a.due)}까지")
            out.append(f"  {a.effect_text()} · 비용 {a.cost:,.0f}원 · 성공 가능성 {a.success_p * 100:.0f}%")
            out += [f"  {n}" for n in a.notes if n.startswith("우리 처방 결과로 들어온 후보")]   # 34부: 있을 때만(없으면 예전 글)
        if self.reason:
            out.append(self.reason)
        out.append(self.confidence or "확신 보통")
        return "\n".join(out)


def ko_date(iso: str) -> str:
    """'2026-11-26' → '11월 26일' (문체 가이드의 날짜 표기)."""
    try:
        return f"{int(iso[5:7])}월 {int(iso[8:10])}일"
    except (ValueError, IndexError):
        return iso


def build_cards(rx: list[dict], targets: list[Target], ref: RefData, *, segment_info: dict[str, dict]) -> list[Card]:
    """처방 기록(AI 추천)을 대상별 카드로 모으고, 목록마다 공식 하나로 순위를 매긴다."""
    by_t: dict[str, list[dict]] = defaultdict(list)
    for p in rx:
        by_t[p["target"]].append(p)
    names = {c.code_id: c.name or "" for c in ref.cause_codes}
    cards = []
    for t in targets:
        mine = by_t.get(t.target) or []
        if not mine:
            continue
        acts = [CardAction(
            action_id=p["action_id"], name=p["action_name"], channel=p["channel"], owner=p["owner"],
            due=p["numbers"]["due"], status=p["status"], cost=p["numbers"]["cost"],
            effect_lo=p["numbers"]["effect_lo"], effect_mid=p["numbers"]["effect_mid"],
            effect_hi=p["numbers"]["effect_hi"], effect_basis=p["numbers"]["effect_basis"],
            assumptions=p["numbers"]["assumptions"], estimated=p["numbers"]["estimated"],
            success_p=p["numbers"].get("success_p", 0.5), success_basis=p["numbers"].get("success_basis", ""),
            confidence=p.get("confidence") or "", notes=p.get("notes") or []) for p in mine]
        # 효과를 계산할 수 없는 액션은 계산 가능한 액션 뒤
        acts.sort(key=lambda a: (a.status == BLOCKED, a.effect_mid is None, -(a.score() or -1), a.action_id))
        why = []
        for a in acts:
            for w in a.confidence.removeprefix(f"{LOW}: ").split("; ") if a.confidence.startswith(LOW) else []:
                if w not in why:
                    why.append(w)
        cards.append(Card(target=t.target, kind=t.kind, customer_type=t.customer_type,
                          list_key=B2B if t.kind == "거래처" else B2C, cause_codes=t.cause_codes,
                          cause_names=[names.get(c, "") for c in t.cause_codes], route=t.route, dropped=t.dropped,
                          actions=acts, evidence=t.evidence[:3], confidence=f"{LOW} ({'; '.join(why)})" if why else "",
                          proposed_by=mine[0].get("proposed_by", "AI")))
    rank_lists(cards, targets, ref, segment_info=segment_info)
    return cards


def _effect_word(a: CardAction) -> str:
    from axagent.decide import retention as rt

    return (f"{rt.TAG}({rt.formula_text(a.effect_basis)})"
            if rt.is_retention_basis(a.effect_basis) else "기대 효과")


def has_volume(t: Target) -> bool:
    return t.per_person is not None if t.kind == "세그먼트" else t.current is not None


def rank_lists(cards: list[Card], targets: list[Target], ref: RefData, *, segment_info: dict[str, dict]) -> dict[str, str]:
    """목록마다 공식 하나. 주문이나 출력 자료가 있는 대상이 연결률 기준 이상이면 이익 공식, 아니면 심각도×규모."""
    by_target = {t.target: t for t in targets}
    cut = ref.th.ratio(K.LINK_RATE)
    formulas = {}
    for key in (B2B, B2C):
        mine = [c for c in cards if c.list_key == key]
        if not mine:
            continue
        share = sum(has_volume(by_target[c.target]) for c in mine) / len(mine)
        formula = PROFIT if share >= cut else SEVERITY
        formulas[key] = formula
        for c in mine:
            c.formula = formula
            t = by_target[c.target]
            if formula == PROFIT:
                best = max((a for a in c.actions if a.score() is not None), key=lambda a: a.score(), default=None)
                c.score = best.score() if best else None
                c.score_text = (f"{best.action_id} {_effect_word(best)} {best.effect_mid:,.0f}원 × 성공 가능성 "
                                f"{best.success_p * 100:.0f}% ÷ 비용 {best.cost:,.0f}원" if best else
                                "고른 액션의 효과를 계산할 수 없어 맨 뒤")
            else:
                sev, sev_txt = severity(t, ref)
                size, size_txt = scale(t, segment_info)
                c.score = sev * size
                c.score_text = f"심각도 {sev:g}({sev_txt}) × 규모 {size:,.2f}({size_txt})".replace(".00(", "(")
        mine.sort(key=lambda c: (c.score is None, -(c.score if c.score is not None else 0), c.target))
        for i, c in enumerate(mine, start=1):
            c.rank = i
    return formulas


def severity(t: Target, ref: RefData) -> tuple[float, str]:
    """처방의 원인 코드 심각도. 여럿이면 가장 높은 것. 비어 있으면 1."""
    book = ref.cause_codes_by_id
    best = max(((book[c].severity or 1.0, c) for c in t.cause_codes if c in book), default=(1.0, ""))
    tag = "가정" if "가정" in (book[best[1]].severity_basis or "") else "원인 코드북" if best[1] else "원인 코드 없음"
    return best[0], f"{best[1]} 원인 코드 심각도, {tag}" if best[1] else tag


def scale(t: Target, segment_info: dict[str, dict]) -> tuple[float, str]:
    if t.kind == "세그먼트":
        info = segment_info.get(t.target) or {}
        n = max((info.get("respondents_by_round") or {}).values(), default=0)
        hit = sum(x.get("count", 0) for x in info.get("top_causes") or [] if x.get("code") in t.cause_codes)
        return (hit / n, "응답자 중 원인 코드 비율") if n else (1.0, "규모 정보 없음")
    if t.expected is not None:
        return t.expected, "계절 보정한 기대 수준"
    if t.current is not None:
        return t.current, "최근 달 수량"
    return 1.0, "규모 정보 없음"


# --------------------------------------------------------------------------- LLM 글


class ActionLine(BaseModel):
    action_id: str
    text: str


class CardText(BaseModel):
    target: str
    situation: str
    action_lines: list[ActionLine]
    reason: str


class CardBatch(BaseModel):
    cards: list[CardText]
    note: str


TASK = """너는 위 기준대로 처방 카드 글을 쓴다. 대상마다 아래 세 칸을 쓴다.
- situation: 원인과 근거 숫자 한두 줄. 근거 글(<data> 안), 매출 숫자, 설문 답(가설 문항의 며칠, 몇 번 같은 답)에서 나온 사실만
- action_lines: 고른 액션마다 무엇을 할지 한 줄. action_id는 입력 그대로. 담당, 기한, 비용, 효과는 코드가 따로 붙이므로 쓰지 않음
- reason: 이 액션을 고른 판단 이유 한 줄. 근거나 사례에서 나와야 함

규칙
- 개조식 명사형으로 끝냄. 한 줄은 40자 안쪽
- 숫자는 입력에 있는 것만 씀. 새 숫자를 만들지 않음. 예상 효과와 비용은 코드가 따로 붙이므로 다시 쓰지 않아도 됨
- 고객의 말을 옮길 때는 따옴표로 감싸고 원래 말투 그대로
- 근거 글 ID(R:..., M:... 같은 <data id>)는 카드 글에 쓰지 않음. 근거는 코드가 카드 아래에 따로 붙임
- target은 대상 이름 그대로. note는 특이 사항 한 줄, 없으면 빈 문자열
"""


def system_prompt(ref: RefData, company: list[dict] | None = None) -> str:
    """앞부분은 늘 같은 순서(캐시가 잘 맞게). 문체 기준과 예시 다음에 할 일."""
    return style_prefix(KIND, ref, company or []) + "\n\n" + TASK


def card_block(c: Card, t: Target) -> str:
    lines = [f"대상 {c.target} ({c.kind}, {c.customer_type})",
             f"원인 {', '.join(f'{k} {n}' for k, n in zip(c.cause_codes, c.cause_names)) or '없음'}"]
    if t.dropped and t.expected is not None and t.current is not None:
        drop = (1 - t.current / t.expected) * 100 if t.expected else 0
        what, unit = ("월 출력", "매") if t.table == "devices" else ("월 주문 수량", "개")
        lines.append(f"{what} 최근 달 {t.current:,.0f}{unit}, 계절 보정한 기대 수준 {t.expected:,.0f}{unit} "
                     f"({drop:.0f}% 낮음)")
    if t.kind == "세그먼트" and t.recipients:
        lines.append(f"수신 동의 {t.recipients}명")
    if t.reason:
        lines.append(f"오케스트레이터 판단 이유 {t.reason}")
    lines += [f"설문 답(근거 숫자로 쓸 수 있음) {f}" for f in c.facts]
    if t.evidence:
        counts: dict[str, int] = defaultdict(int)
        for e in t.evidence:
            counts[e.get("source") or "기타"] += 1
        lines.append("근거 " + ", ".join(f"{k} {v}건" for k, v in counts.items()))
        lines += [quote(e.get("text", ""), e.get("id"), e.get("source")) for e in c.evidence]
    lines.append("고른 액션")
    for a in c.actions:
        lines.append(f"- {a.action_id} {a.name} | {a.channel}, {a.owner}, {ko_date(a.due)}까지 | 비용 {a.cost:,.0f}원 | "
                     f"{a.effect_text()} | 성공 가능성 {a.success_p * 100:.0f}% | 상태 {a.status}")
    return "\n".join(lines)


def _apply(c: Card, out: CardText) -> None:
    c.situation, c.reason = out.situation.strip(), out.reason.strip()
    lines = {x.action_id.strip(): x.text.strip() for x in out.action_lines}
    for a in c.actions:
        a.line = lines.get(a.action_id, "")


def problems_of(c: Card, block: str, ref: RefData, hard: Callable[[str], list[str]] | None = None) -> tuple[list[str], Any]:
    """(수치 문제, 문체 결과). 수치는 입력에 있는 것만, 액션마다 한 줄. hard(37부): 막는 금지 표현과 지시문 원문."""
    have = numbers_in(block)
    probs = [f"입력에 없는 수치 '{n}{u}'" for n, u in _NUM_UNIT.findall(c.written()) if n not in have]
    if ids := _EVIDENCE_ID.findall(c.written()):     # 실제 시험에서 다시 쓴 글에 'R:응답.csv#csv:28:Q9'가 들어간 일 때문
        probs.append(f"근거 글 ID를 카드 글에 씀({', '.join(sorted(set(ids))[:3])}). 근거는 코드가 따로 붙임")
    probs += [f"{a.action_id} 제안 줄이 비어 있음" for a in c.actions if not a.line]
    if not c.situation or not c.reason:
        probs.append("상황이나 판단 이유가 비어 있음")
    if hard is not None:
        probs += hard(c.written())
    return probs, check_text(c.written(), KIND, ref.style_patterns)


HARD_NOTE = "모델 글을 쓰지 않음(막는 표현이나 지시문 원문이 다시 써도 남음)"


def _hard_check(ref: RefData) -> Callable[[str], list[str]]:
    from axagent.boundary.guard import Guard, hard_problems, prompt_lines

    guard, lines = Guard(ref.banned), prompt_lines(TASK + "\n" + style_prefix(KIND, ref, []))
    return lambda text: hard_problems(text, guard, lines)


def _blank(c: Card, why: list[str]) -> None:
    """모델이 쓴 글(상황, 판단 이유, 제안 줄)을 비우고 코드가 쓴 숫자와 근거만 남긴다."""
    c.situation, c.reason = "", ""
    for a in c.actions:
        a.line = ""
    c.checks.append(f"{FALLBACK_NOTE}: {HARD_NOTE}. " + "; ".join(why[:3]))


FALLBACK_NOTE = "규칙 대체로 낸 결과"
FALLBACK_STATUS = "쓰지 않음(모델 호출 실패, 규칙 대체)"


def write_cards(cards: list[Card], targets: dict[str, Target], *, ref: RefData,
                ask: Callable[[str], CardBatch] | None, feedback: dict[str, str] | None = None) -> dict:
    """한 묶음의 카드 글을 쓴다. 걸린 카드만 걸린 표현과 이유를 붙여 한 번 다시 쓰게 한다.
    feedback은 검토 에이전트(M12)의 반려 사유. 있으면 지난 글과 사유를 붙여 쓰게 한다."""
    meta: dict[str, Any] = {"targets": [c.target for c in cards], "model_calls": 0, "rewritten": [],
                            "style_hits_first": 0, "style_hits_final": 0, "needs_check": []}
    blocks = {c.target: card_block(c, targets[c.target]) for c in cards}
    asks = dict(blocks)
    for t, note in (feedback or {}).items():
        if t in asks:
            asks[t] += f"\n\n검토 반려 사유. 이 사유를 고쳐 새로 쓴다\n{note}"
    if ask is None:
        for c in cards:
            c.style = {"status": "쓰지 않음(규칙 기반 실행)"}
        return meta
    from axagent.llm import LLMError

    try:
        out = ask("\n\n".join(asks.values()))
    except LLMError as e:                 # 모델 장애(11/21 전체 장애 시험): 코드가 쓴 줄과 근거만으로 카드를 남긴다
        meta["model_calls"] += 1
        meta["fallback"] = f"{type(e).__name__}: {str(e)[:160]}"
        for c in cards:
            c.style = {"status": FALLBACK_STATUS}
            c.checks.append(f"{FALLBACK_NOTE}: 모델 호출이 실패해 카드 글(상황, 판단 이유, 제안 줄)을 쓰지 못함. "
                            "코드가 쓴 숫자와 근거만 있음")
        meta["needs_check"] = [c.target for c in cards]
        return meta
    meta["model_calls"] += 1
    hard = _hard_check(ref)
    names = match_targets([x.target for x in out.cards], [c.target for c in cards])
    got = {names[x.target]: x for x in out.cards if x.target in names}
    redo: dict[str, str] = {}
    for c in cards:
        if c.target in got:
            _apply(c, got[c.target])
        probs, st = problems_of(c, blocks[c.target], ref, hard)
        meta["style_hits_first"] += len(st.hits)
        c.style = {"status": STYLE_OK, "first": st.summary(), "first_problems": probs}
        if st.rewrite or probs:
            redo[c.target] = (asks[c.target] + "\n\n지난 글\n" + c.written() + "\n\n" + rewrite_note(st, ref)
                              + ("\n고칠 점\n" + "\n".join(f"- {p}" for p in probs) if probs else ""))
    if redo:
        try:
            out2 = ask("아래 대상의 카드 글만 다시 쓴다.\n\n" + "\n\n".join(redo.values()))
        except LLMError as e:             # 다시 쓰기 호출이 실패하면 첫 글을 두고 사람이 확인
            meta["fallback"] = f"{type(e).__name__}: {str(e)[:160]}"
            out2 = CardBatch(cards=[], note="")
        meta["model_calls"] += 1
        names2 = match_targets([x.target for x in out2.cards], [c.target for c in cards])
        got2 = {names2[x.target]: x for x in out2.cards if x.target in names2}
        for c in cards:
            if c.target not in redo:
                continue
            meta["rewritten"].append(c.target)
            if c.target in got2:
                _apply(c, got2[c.target])
            probs, st = problems_of(c, blocks[c.target], ref, hard)
            c.style.update(final=st.summary(), final_problems=probs)
            if (left := hard(c.written())):
                _blank(c, left)
            if st.rewrite or probs:
                c.style["status"] = NEEDS_CHECK
                meta["needs_check"].append(c.target)
                c.checks.append(f"{NEEDS_CHECK}: " + "; ".join([h.line() for h in st.hits] + probs))
            else:
                c.style["status"] = STYLE_REWRITTEN
    for c in cards:
        meta["style_hits_final"] += len(check_text(c.written(), KIND, ref.style_patterns).hits)
        strip_ids(c)
    return meta


def strip_ids(c: Card) -> None:
    """카드 글(상황, 판단 이유, 제안 줄)에 남은 근거 ID를 코드가 뺀다(16부). 근거는 카드 아래 근거 원문으로 따로 붙는다.
    다시 쓰기에서 걸러지지 않았을 때의 마지막 장치."""
    from axagent.decide.evidence import drop_evidence_ids

    c.situation, c.reason = drop_evidence_ids(c.situation), drop_evidence_ids(c.reason)
    for a in c.actions:
        a.line = drop_evidence_ids(a.line)


__all__ = ["B2B", "B2C", "PROFIT", "SEVERITY", "Card", "CardAction", "CardBatch", "CardText", "build_cards",
           "rank_lists", "system_prompt", "write_cards", "OVER_LIMIT"]
