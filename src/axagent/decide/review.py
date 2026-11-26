"""검토 에이전트 (M12, 옛 B1). 처방 카드 글까지 보고 코드가 못 하는 판단만 한다.

맡는 판단
- 근거와 액션 불일치: 근거 원문이 말하는 문제를 그 액션이 풀지 않음 → M9로 되돌려 그 대상만 다시 고름(반려된 액션은 후보에서 뺌)
- 이유와 근거 불일치: 상황이나 판단 이유 문장이 근거 원문에서 나오지 않음 → M10으로 되돌려 카드 글만 다시 씀
- 대구, 비유: 정규식이 못 잡는 문체 → M10

맡기지 않는 판단 (코드가 이미 함)
- 액션 목록과 후보, 사례 ID, 근거 ID의 주인, 입력에 없는 수치, 할인 규칙, 정규식 문체 검사, D4 출처 수, 실행 한도

흐름
- 반려에는 사유 종류, 카드 글에서 그대로 옮긴 문제 문장, 근거 ID가 붙는다. 코드가 반려 자체를 검사한다
  (문제 문장이 카드 글에 있는가, 근거 ID가 그 대상의 것인가, 반려된 액션이 카드에 있는가). 맞지 않는 지적은 버리고 기록한다
- 설정값 표 '검토 후 최대 수정 횟수'(1)만큼 되돌리고, 그 뒤에도 반려면 '확인 필요'로 사람에게 넘긴다
- 판정 단계라 LLM 캐시를 쓰지 않는다
- 검토 답이 없거나 대상을 맞출 수 없거나 답을 읽을 수 없으면 그 대상만 한 번 다시 묻는다. 그래도 없으면 '검토 안 됨'으로
  표시하고 '확인 필요'로 사람에게 넘긴다. 검토가 고장 나도 카드가 조용히 통과하지 않게
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from pydantic import BaseModel

from axagent.boundary.quoting import quote
from axagent.decide.card import Card
from axagent.decide.names import match_targets
from axagent.decide.prescribe import Target
from axagent.refdata import RefData

ACTION_MISMATCH = "근거와 액션 불일치"
REASON_MISMATCH = "이유와 근거 불일치"
PARALLEL, METAPHOR = "대구", "비유"
ISSUE_KINDS = (ACTION_MISMATCH, REASON_MISMATCH, PARALLEL, METAPHOR)
PASS, REJECT = "통과", "반려"
NOT_REVIEWED = "검토 안 됨"           # 검토 답이 없거나 읽을 수 없어 다시 물어도 없음 → 확인 필요
PASSED, FIXED, NEEDS_CHECK = "통과", "반려 후 수정해 통과", "확인 필요"
TO_M9, TO_M10 = "M9 다시 고르기", "M10 다시 쓰기"


class Issue(BaseModel):
    kind: str
    action_id: str          # 근거와 액션 불일치일 때 그 액션 ID. 아니면 빈 문자열
    sentence: str           # 카드 글에서 문제 문장을 그대로
    evidence_ids: list[str]
    note: str


class Review(BaseModel):
    target: str
    verdict: str
    issues: list[Issue]


class ReviewBatch(BaseModel):
    reviews: list[Review]
    note: str


SYSTEM = f"""너는 한국후지필름 처방 카드를 검토한다. 대상마다 카드 글, 고른 액션, 근거 원문(<data> 안)을 보고
통과나 반려를 정한다. 코드가 이미 검사한 것은 다시 보지 않는다
(액션 목록, 사례 ID, 근거 ID 주인, 입력에 없는 숫자, 할인 규칙, 정규식 문체 검사, 근거 출처 수, 실행 한도).

반려 사유는 네 가지뿐이다
1. {ACTION_MISMATCH}: 근거 원문이 말하는 문제를 이 액션이 풀지 않는다. 예를 들어 인화지 공급이 늦다는 근거에
   기기 추가 설치. action_id에 그 액션 ID를 적는다
2. {REASON_MISMATCH}: 카드의 상황이나 판단 이유 문장이 근거 원문에서 나오지 않는다. 근거가 다른 문제를 말하는데
   이 액션의 근거로 인용한 경우도 여기에 든다
3. {PARALLEL}: 'A는 X, B는 Y'처럼 짝을 맞춘 문장
4. {METAPHOR}: 비유나 꾸밈. 예를 들어 '일상의 모든 순간이 작품', '손님을 빨아들이는 블랙홀'

보는 순서
- '검토할 문장'은 글 쓰는 모델이 쓴 문장이다. 한 문장씩 읽으며 대구, 비유, 근거와 맞지 않는 내용이 있는지 본다
- 그다음 고른 액션이 근거 원문이 말하는 문제를 푸는지 본다
- '카드 글'의 나머지 줄(액션 ID, 담당, 기한, 비용, 효과, 성공 가능성, 확신)은 코드가 쓴 줄이라 문체를 보지 않는다

규칙
- target은 '대상' 줄의 이름 그대로 쓴다(예: K-03, 개인 고객)
- 반려할 때는 문제마다 issues를 하나씩 쓴다. sentence는 검토할 문장이나 카드 글에서 글자 그대로 복사한다. 고치거나 줄이지 않는다
- evidence_ids에는 판단에 쓴 근거 글 ID(<data id>)를 적는다. 카드 글 자체의 ID는 적지 않는다
- 위 네 가지가 아니면 통과다. 취향이나 더 좋은 표현 제안은 반려 사유가 아니다
- verdict는 통과나 반려. 통과면 issues는 빈 목록. note는 특이 사항 한 줄, 없으면 빈 문자열
"""


def review_block(c: Card, t: Target, ref: RefData) -> str:
    book = ref.cause_codes_by_id
    acts = ref.actions_by_id
    lines = [f"대상 {c.target} ({c.kind}, {c.customer_type})", "원인"]
    for code in c.cause_codes:
        cc = book.get(code)
        lines.append(f"- {code} {cc.name if cc else ''}. {cc.definition if cc and cc.definition else ''}".rstrip(". "))
    lines.append("고른 액션")
    for a in c.actions:
        x = acts.get(a.action_id)
        lines.append(f"- {a.action_id} {a.name} (적용 원인 {', '.join(x.cause_codes) if x else ''}, {a.status})")
    facts = []
    if t.expected is not None and t.current is not None:
        unit = "매" if t.table == "devices" else "개"
        facts.append(f"매출 지표 최근 달 {t.current:,.0f}{unit}, 계절 보정한 기대 수준 {t.expected:,.0f}{unit}")
    if t.kind == "세그먼트":
        facts.append(f"수신 동의 인원 {t.recipients}명")
    if t.evidence:
        facts.append(f"근거 글 {len(t.evidence)}건")
    if facts:
        lines.append("코드가 준 숫자 (자료에서 센 값. 근거 원문에 없어도 맞는 숫자다)")
        lines += [f"- {f}" for f in facts]
    if t.evidence:
        lines.append("근거 원문")
        lines += [quote(e.get("text", ""), e.get("id"), e.get("source")) for e in t.evidence[:5]]
    written = [("상황", c.situation)] + [(f"제안 {a.action_id}", a.line) for a in c.actions] + [("판단 이유", c.reason)]
    written = [(k, v) for k, v in written if v]
    if written:
        lines.append("검토할 문장 (글 쓰는 모델이 쓴 문장)")
        lines += [f"- {k}: {v}" for k, v in written]
    lines.append("카드 글 (위 문장과 코드가 쓴 줄을 합친 전체)")
    lines.append(quote(c.text(), f"card-{c.target}", "카드 글"))
    return "\n".join(lines)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


_LABEL = re.compile(r"^\s*-?\s*(?:(?:상황|판단 이유|제안\s*A\d+|문항|질문|선택지)\s*:\s*)?")


def clean_sentence(s: str) -> str:
    """'검토할 문장' 목록의 꼬리표를 뗀다. 실제 시험에서 gpt-5가 '- 판단 이유: 손님은 감소, ...'처럼 꼬리표째 옮겨
    네 건을 모두 맞게 짚고도 '카드 글에 없음'으로 버려진 일 때문."""
    return _LABEL.sub("", s or "", count=1).strip()


# --------------------------------------------------------------------------- 검토 대상에 상관없는 틀 (카드, 설문 문항)


@dataclass
class Spec:
    """검토할 것의 모양. 처방 카드(M12)와 설문 문항(M14 자동 검수)이 같은 틀을 쓴다.
    대상 객체에는 review(dict)와 checks(list) 칸이 있어야 한다."""
    kinds: tuple[str, ...]
    key: Callable[[Any], str]                     # 대상 이름
    block: Callable[[Any], str]                   # 검토 입력 한 덩어리
    text: Callable[[Any], str]                    # 문제 문장을 찾을 글 전체
    evidence: Callable[[Any], set[str]] = field(default=lambda x: set())
    actions: Callable[[Any], list[str]] = field(default=lambda x: [])
    action_kind: str | None = None                # 이 사유면 action_id가 대상의 액션이어야 함
    route: Callable[[list[dict]], str] = field(default=lambda iss: "")
    again: str = "다시 검토. 지난 반려 뒤 고친 카드다."
    where: str = "카드 글"


def validate_issues(r: Review, item: Any, spec: Spec) -> tuple[list[Issue], list[str]]:
    """받아 줄 지적과 버린 지적(이유). 문제 문장이 글에 있어야 하고, 근거 ID는 그 대상의 것이어야 한다."""
    text = _norm(spec.text(item))
    ev = spec.evidence(item)
    acts = set(spec.actions(item))
    ok, dropped = [], []
    for i in r.issues:
        i = i.model_copy(update={"sentence": clean_sentence(i.sentence)})
        why = []
        if i.kind not in spec.kinds:
            why.append(f"정해진 사유가 아님('{i.kind}')")
        if not _norm(i.sentence) or _norm(i.sentence) not in text:
            why.append(f"문제 문장이 {spec.where}에 없음")
        if bad := [e for e in i.evidence_ids if e not in ev]:
            why.append(f"이 대상의 근거가 아닌 글 ID {', '.join(bad)}")
        if spec.action_kind and i.kind == spec.action_kind and i.action_id not in acts:
            why.append(f"카드에 없는 액션 '{i.action_id}'")
        if why:
            dropped.append(f"{i.kind}: {'; '.join(why)}")
        else:
            ok.append(i)
    return ok, dropped


def review_items(items: list[Any], spec: Spec, ask: Callable[[str], ReviewBatch], *,
                 round_no: int = 1) -> dict[str, dict]:
    """묶음 하나를 검토. 대상 → {verdict, issues(받은 지적), dropped(버린 지적)}.
    반려인데 받아 줄 지적이 하나도 없으면 통과로 본다(버린 지적은 기록).
    답이 없는 대상은 그 대상만 한 번 다시 묻고, 그래도 없으면 '검토 안 됨'."""
    from axagent.llm.budget import BudgetExceeded

    blocks = {spec.key(x): spec.block(x) for x in items}
    head = f"{spec.again}\n\n" if round_no > 1 else ""

    def one(xs: list[Any], note: str = "") -> tuple[dict[str, Review], str]:
        try:
            out = ask(head + note + "\n\n".join(blocks[spec.key(x)] for x in xs))
        except BudgetExceeded as e:
            return {}, f"비용 상한: {str(e)[:120]}"
        except Exception as e:  # noqa: BLE001  답을 읽을 수 없거나 호출이 실패함
            return {}, f"{type(e).__name__}: {str(e)[:120]}"
        names = match_targets([r.target for r in out.reviews], [spec.key(x) for x in xs])
        return {names[r.target]: r for r in out.reviews if r.target in names and r.verdict in (PASS, REJECT)}, ""

    got, err = one(items)
    missing = [x for x in items if spec.key(x) not in got]
    if missing and not err.startswith("비용 상한"):
        got2, err = one(missing, "지난 답에 아래 대상의 검토가 없었거나 읽을 수 없었다. 이 대상만 다시 검토한다.\n\n")
        got.update(got2)
    retried = {spec.key(x) for x in missing}
    res = {}
    for x in items:
        k = spec.key(x)
        r = got.get(k)
        if r is None:
            res[k] = {"verdict": NOT_REVIEWED, "issues": [], "retried": True,
                      "dropped": ["검토 답이 없음(그 대상만 다시 물어도 없음)" + (f". {err}" if err else "")]}
            continue
        issues, dropped = validate_issues(r, x, spec) if r.verdict == REJECT else ([], [])
        res[k] = {"verdict": REJECT if issues else PASS, "issues": [i.model_dump() for i in issues],
                  "retried": k in retried,
                  "dropped": dropped + (["반려했지만 받아 줄 지적이 없어 통과로 봄"]
                                        if r.verdict == REJECT and not issues else [])}
    return res


def rejected_text(review: dict, mask=lambda s: s) -> str:
    """검토가 끝까지 반려해 사람에게 넘긴 카드의 안내(11/22 16부 결정 4). 몇 번 반려했는지와 회차마다 반려 사유."""
    rounds = [h for h in review.get("rounds") or [] if h.get("verdict") == REJECT]
    parts = []
    for h in rounds:
        why = "; ".join(f"{i.get('kind', '')} '{mask(i.get('sentence') or '')}'" + (f" ({mask(i['note'])})" if i.get("note") else "")
                        for i in h.get("issues") or []) or "사유 없음"
        parts.append(f"{h.get('round', '')}차 반려: {why}")
    times = {1: "한", 2: "두", 3: "세", 4: "네"}.get(len(rounds), str(len(rounds)))
    return f"검토가 {times} 번 반려해 사람이 확인해야 함" + (". " + " / ".join(parts) if parts else "")


def run_review_items(items: list[Any], spec: Spec, *, ask: Callable[[str], ReviewBatch],
                     revise: Callable[[dict[str, list[dict]]], list[Any]], max_revisions: int, batch_size: int = 6,
                     map_fn: Callable[[Callable, list], list] | None = None) -> tuple[list[Any], dict]:
    """검토와 되돌리기. revise(대상 → 받은 지적)는 고친 대상들을 돌려준다(어디로 되돌릴지는 부르는 쪽)."""
    from axagent.llm.budget import BudgetExceeded

    mapper = map_fn or (lambda f, xs: [f(x) for x in xs])
    log: dict[str, Any] = {"rounds": [], "model_calls": 0}
    current = {spec.key(x): x for x in items}
    first_text = {k: spec.text(x) for k, x in current.items()}
    first_actions = {k: spec.actions(x) for k, x in current.items()}
    pending = list(current)
    history: dict[str, list[dict]] = {k: [] for k in current}
    for round_no in range(1, max_revisions + 2):
        todo = [current[k] for k in pending]
        batches = [todo[i:i + batch_size] for i in range(0, len(todo), batch_size)]
        results: dict[str, dict] = {}
        for part in mapper(lambda b: review_items(b, spec, ask, round_no=round_no), batches):
            if isinstance(part, Exception):
                raise part
            results.update(part)
        log["model_calls"] += len(batches)
        log["rounds"].append({"round": round_no, "reviewed": pending,
                              "rejected": [k for k, r in results.items() if r["verdict"] == REJECT]})
        for k, r in results.items():
            history[k].append({"round": round_no, **r})
        rejected = {k: r["issues"] for k, r in results.items() if r["verdict"] == REJECT}
        if not rejected or round_no > max_revisions:
            break
        for k, iss in rejected.items():
            history[k][-1]["route"] = spec.route(iss)
        try:
            revised = revise(rejected)
        except BudgetExceeded as e:     # 고치다가 비용 상한: 반려된 것은 고치지 못한 채 사람에게
            for k in rejected:
                history[k].append({"round": round_no + 1, "verdict": NOT_REVIEWED, "issues": [],
                                   "dropped": [f"비용 상한으로 고치지 못함: {str(e)[:120]}"]})
            log["budget_stopped"] = str(e)[:200]
            break
        current.update({spec.key(x): x for x in revised})
        pending = list(rejected)
    out = []
    for k, x in current.items():
        h = history[k]
        last = h[-1]["verdict"] if h else PASS
        status = PASSED if len(h) <= 1 and last == PASS else FIXED if last == PASS else NEEDS_CHECK
        x.review = {"status": status, "rounds": h}
        if len(h) > 1 or status == NEEDS_CHECK:
            x.review.update(before=first_text[k], after=spec.text(x), before_actions=first_actions[k],
                            after_actions=spec.actions(x), route=h[0].get("route", ""))
        if status == NEEDS_CHECK and last == NOT_REVIEWED:
            x.review["not_reviewed"] = True
            x.checks.append(f"{NEEDS_CHECK}: {NOT_REVIEWED} ({'; '.join(h[-1].get('dropped') or [])})")
        elif status == NEEDS_CHECK:
            x.checks.append(f"{NEEDS_CHECK}: " + rejected_text({"rounds": h}))
        out.append(x)
    log["status"] = {st: sum(x.review["status"] == st for x in out) for st in (PASSED, FIXED, NEEDS_CHECK)}
    log["not_reviewed"] = [spec.key(x) for x in out if x.review.get("not_reviewed")]
    return out, log


# --------------------------------------------------------------------------- 처방 카드 (M12)


def route_of(issues: list[dict]) -> str:
    return TO_M9 if any(i["kind"] == ACTION_MISMATCH for i in issues) else TO_M10


def card_spec(targets: dict[str, Target], ref: RefData) -> Spec:
    return Spec(kinds=ISSUE_KINDS, key=lambda c: c.target, block=lambda c: review_block(c, targets[c.target], ref),
                text=lambda c: c.text(),
                evidence=lambda c: set(targets[c.target].evidence_ids) | {e.get("id") for e in targets[c.target].evidence},
                actions=lambda c: [a.action_id for a in c.actions], action_kind=ACTION_MISMATCH, route=route_of)


def validate(r: Review, c: Card, t: Target) -> tuple[list[Issue], list[str]]:
    return validate_issues(r, c, card_spec({c.target: t}, None))


def issue_note(issues: list[Issue]) -> str:
    """되돌릴 때 붙이는 사유. 사유 종류, 문제 문장, 근거 ID."""
    return "\n".join(f"- {i.kind}: '{i.sentence}'"
                     + (f" (액션 {i.action_id})" if i.action_id else "")
                     + (f" 근거 {', '.join(i.evidence_ids)}" if i.evidence_ids else "")
                     + (f". {i.note}" if i.note else "") for i in issues)


def review_cards(cards: list[Card], targets: dict[str, Target], ref: RefData,
                 ask: Callable[[str], ReviewBatch], *, round_no: int = 1) -> dict[str, dict]:
    return review_items(cards, card_spec(targets, ref), ask, round_no=round_no)


def run_review(cards: list[Card], targets: dict[str, Target], ref: RefData, *,
               ask: Callable[[str], ReviewBatch], revise: Callable[[dict[str, list[dict]]], list[Card]],
               max_revisions: int, batch_size: int = 6,
               map_fn: Callable[[Callable, list], list] | None = None) -> tuple[list[Card], dict]:
    """처방 카드 검토와 되돌리기(M9 다시 고르기와 M10 다시 쓰기는 부르는 쪽)."""
    return run_review_items(cards, card_spec(targets, ref), ask=ask, revise=revise, max_revisions=max_revisions,
                            batch_size=batch_size, map_fn=map_fn)
