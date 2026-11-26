"""액션플랜과 승인 ② (M16). M9에서 고른 처방(AI)을 영업 팀장이 실행 승인할 단위로 묶고, 안내문 초안을 붙인다.

나누는 일
- 코드: 승인 단위 만들기(고객 유형 × 액션으로 묶음, 비용이나 할인이 드는 처방은 건별), 안내문의 이름, 수량, 기한 칸,
  금지 표현과 문체 검사, 반려 뒤 다시 고를 대상 정하기, 수신 동의 확인, 액션플랜 표.
- LLM: 안내문의 자유 문장 칸(미션 주제, 추천 상품, 대화 요약 등)만 한 번에 채운다. 숫자는 쓰지 않는다.
- 사람: 묶음마다 한 번, 비용 처방은 한 건씩 승인하거나 사유를 적어 반려한다.

반려
- 반려된 처방은 사유를 붙여 M9가 그 액션을 빼고 한 번 다시 고른다(설정값 표 '최대 수정 횟수').
- 이미 한 번 다시 고른 처방이 또 반려되거나, 뺀 뒤 남은 후보가 없으면 '보류(반려)'.
- 누가, 언제, 어떤 사유로, 무엇을 무엇으로 바꿨는지 남긴다.

수신 동의
- 개인 고객에게만 적용한다. 거래처는 기존 거래 관계라 적용하지 않는다.
- 동의 정보가 없으면 동의하지 않은 것으로 본다. 동의하지 않은 개인 고객은 발송, 실험 배정, 실명 복원에서 뺀다.
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from axagent.boundary.guard import Guard
from axagent.boundary.quoting import DATA_RULE, quote
from axagent.boundary.style import check_text
from axagent.decide.evidence import drop_evidence_ids
from axagent.refdata import RefData

from axagent.refdata import PERSONAL  # noqa: E402  (고객 유형 설정 파일)
BUNDLE, SINGLE = "묶음", "건별"
PENDING, APPROVED, REJECTED = "결정 전", "승인", "반려"
HELD_REJECTED = "보류(반려)"
SELECTED, OVER_LIMIT = "선택", "이번 달 한도 초과(보류)"
NOTICE_KIND = "안내문"
NO_NOTICE = "안내문 없음"
NOTICE_OK, NOTICE_REWRITTEN, NOTICE_CHECK = "통과", "다시 써서 통과", "확인 필요"
ROUTE_CHECK = "실행 경로 확인 필요"
SLOT_MAX = 40

# 보낼 때 받는 사람마다 회사 발송 시스템이 채우는 칸. 승인 화면에는 [칸 이름]으로 보이고 승인을 막지 않는다.
# 발송 목록 파일에 '발송 시스템이 채울 칸'으로 적는다
SEND_SYSTEM_SLOTS = {"고객명", "고유 링크"}
# 회사 고정값이라 우리가 채우는 칸. 값은 notice_values.csv(본선 당일 확인)나 실행 설정 notice_values. 비어 있으면
# '[확인 필요: 칸]'이 되어 승인을 막는다
COMPANY_SLOTS = {"담당자 연락처", "주문 링크"}
SEND_SLOTS = SEND_SYSTEM_SLOTS                     # 사람이 고칠 수 없는 칸 (보낼 때 채움)
# 근거 글을 보고 LLM이 짧게 채우는 칸. 숫자는 쓰지 않는다
LLM_SLOTS = {
    "미션 주제": "응답에서 드러난 촬영 상황에 맞는 미션 주제. 뒤에 '사진'이 붙으니 빼고 쓴다 (예: 가족 나들이)",
    "추천 상품": "근거에 나온 고객 수요에 맞는 출력 상품 종류 (근거에 없으면 빈칸)",
    "대화 요약": "근거 응답을 한 문장으로 줄인 것",
    "행사 유형": "근거에 나온 행사 종류 (근거에 없으면 빈칸)",
    "주요 보관 유형": "근거에 나온 사진 보관 방식 (앨범, 다이어리 등. 근거에 없으면 빈칸)",
    "보관 유형": "근거에 나온 사진 보관 방식 (근거에 없으면 빈칸)",
}
_SLOT = re.compile(r"\{([^{}]+)\}")
_DIGIT = re.compile(r"\d")
_PLACEHOLDER = re.compile(r"\[[^\[\]]*\]")


# --------------------------------------------------------------------------- 승인 단위


class Item(BaseModel):
    item_id: str                    # 대상|액션
    target: str
    kind: str
    customer_type: str | None
    action_id: str
    action_name: str = ""
    channel: str = ""               # 실행 방식 (영업, 발송, 본사)
    owner: str = ""
    cost: float = 0.0
    has_cost: bool = False
    discount: bool = False
    visits: int = 0
    sends: int = 0
    effect_mid: float | None = None
    success_p: float = 0.5
    due: str = ""
    reason: str = ""
    confidence: str = ""
    cause_codes: list[str] = []
    evidence_ids: list[str] = []
    rework: int = 0                 # 반려 뒤 다시 고른 횟수
    rejections: list[dict] = []     # {by, reason, at, action}


class Notice(BaseModel):
    edited_by: str = ""             # 승인 ②에서 사람이 칸을 채우거나 고친 경우
    template_id: str = ""
    channel: str = ""
    title: str = ""
    body: str = ""
    slots: dict[str, str] = {}
    llm_slots: list[str] = []
    status: str = ""
    hits: list[str] = []


class Unit(BaseModel):
    unit_id: str
    mode: str                       # 묶음 | 건별
    list_key: str                   # B2B | B2C
    customer_type: str
    action_id: str
    action_name: str = ""
    channel: str = ""
    owner: str = ""
    items: list[Item]
    cost_total: float = 0.0
    notice: Notice = Notice()
    flags: list[str] = []
    signature: str = ""             # 묶음 내용이 바뀌면 지난 결정을 버리려고 둔다
    recipients: list[str] = []      # 개인 고객 발송: 수신 동의 고객 ID
    control: list[str] = []         # 개인 고객 발송: 이번 달 보내지 않는 대조군 ID

    @property
    def targets(self) -> list[str]:
        return [i.target for i in self.items]

    def title(self) -> str:
        n = len(self.items)
        if self.list_key == "B2C":
            sends = sum(i.sends for i in self.items)
            who = f"세그먼트 {n}개" + (f", 수신 동의 {sends}명" if sends else "")
        else:
            who = self.items[0].target if self.mode == SINGLE else f"{n}곳"
        return f"[{self.mode}] {self.customer_type} · {self.action_name} · {who}"


def is_costly(action) -> bool:
    """비용이 드는 처방(비용 발생 여부 '예'이거나 할인)은 묶음에 넣지 않고 한 건씩 확인한다."""
    return bool(action.has_cost or action.is_discount)


def item_of(p: dict, ref: RefData) -> Item:
    a = ref.actions_by_id[p["action_id"]]
    n = p.get("numbers") or {}
    return Item(item_id=f"{p['target']}|{p['action_id']}", target=p["target"], kind=p.get("kind") or "",
                customer_type=p.get("customer_type"), action_id=p["action_id"], action_name=a.name or "",
                channel=a.channel or "", owner=a.owner or "", cost=float(n.get("cost") or 0), has_cost=bool(a.has_cost),
                discount=bool(a.is_discount), visits=int(n.get("visits") or 0), sends=int(n.get("sends") or 0),
                effect_mid=n.get("effect_mid"), success_p=float(n.get("success_p") or 0.5), due=n.get("due") or "",
                reason=p.get("reason") or "", confidence=p.get("confidence") or "",
                cause_codes=p.get("cause_codes") or [], evidence_ids=p.get("evidence_ids") or [])


def build_units(rx: list[dict], ref: RefData, history: dict[str, dict] | None = None) -> list[Unit]:
    """선택된 처방을 승인 단위로. 순서는 처방 조합의 순위(비용 대비 기대 효과) 그대로."""
    acts = ref.actions_by_id
    units: dict[str, Unit] = {}
    for p in rx:
        if p.get("status") != SELECTED:
            continue
        a = acts[p["action_id"]]
        it = item_of(p, ref)
        h = (history or {}).get(it.item_id) or {}
        it.rework, it.rejections = int(h.get("rework") or 0), list(h.get("rejections") or [])
        ctype = it.customer_type or "유형 모름"
        lk = "B2C" if ctype == PERSONAL else "B2B"
        if is_costly(a):
            uid, mode = f"{SINGLE}:{it.target}:{a.action_id}", SINGLE
        else:
            uid, mode = f"{BUNDLE}:{ctype}:{a.action_id}", BUNDLE
        u = units.get(uid)
        if u is None:
            u = units[uid] = Unit(unit_id=uid, mode=mode, list_key=lk, customer_type=ctype, action_id=a.action_id,
                                  action_name=a.name or "", channel=a.channel or "", owner=a.owner or "", items=[])
        u.items.append(it)
    out = list(units.values())
    for u in out:
        u.cost_total = sum(i.cost for i in u.items)
        u.signature = ",".join(sorted(i.item_id for i in u.items))
    return out


ROUTE_CHECK_WHY = ("본선 데이터에 영업 메모 표가 없어 거래처를 정기 방문으로 관리하는지 확인되지 않음. 방문 대신 전화나 "
                   "본사 연락으로 할지, 이 액션의 담당과 방법을 확인한 뒤 승인")


def flag_routes(units: list[Unit], has_memos: bool) -> list[str]:
    """영업 메모 표가 없으면 실행 방식이 '영업'인 단위에 '실행 경로 확인 필요'를 붙인다. 붙인 단위 ID를 돌려준다."""
    out = []
    for u in units:
        u.flags = [f for f in u.flags if not f.startswith(ROUTE_CHECK)]
        if not has_memos and u.channel == "영업":
            u.flags.append(f"{ROUTE_CHECK}: {ROUTE_CHECK_WHY}")
            out.append(u.unit_id)
    return out


def is_personal_send(u: Unit) -> bool:
    return u.list_key == "B2C" and u.channel == "발송"


def pick_control(agreed: list[str], *, share: float, min_n: int, segment: str, round_: str) -> list[str]:
    """세그먼트마다 대조군 하나(사람 단위). 대상이 min_n명 이상이면 무작위 share. 씨앗에 회차를 넣어 같은 사람이 매달
    대조군이 되지 않게 하고, 같은 회차를 다시 돌리면 같은 사람이 뽑힌다."""
    people = sorted(set(agreed))
    if len(people) < min_n:
        return []
    k = max(1, int(len(people) * share + 0.5))
    return sorted(random.Random(f"대조군|{segment}|{round_}").sample(people, k))


def assign_controls(units: list[Unit], agreed: list[str], *, share: float, min_n: int, round_: str) -> dict[str, int]:
    """개인 고객 발송 묶음에 세그먼트 대조군을 붙인다. 대조군에 든 사람은 그 달 어떤 처방 안내문도 받지 않는다
    (모든 발송 묶음에서 빠짐). 다음 회차에 보낸 쪽과 비교해 처방 효과를 잰다. 거래처 처방에는 두지 않는다.
    돌려주는 값은 세그먼트 → 대조군 인원."""
    control = pick_control(agreed, share=share, min_n=min_n, segment=PERSONAL, round_=round_)
    out = {}
    for u in units:
        u.recipients, u.control = [], []
        if not is_personal_send(u):
            continue
        u.recipients, u.control = sorted(set(agreed)), list(control)
        if control:
            out[u.customer_type] = len(control)
    return out


def control_text(u: Unit, min_n: int | None = None) -> str:
    """세그먼트 기준 인원. 대조군은 이 묶음뿐 아니라 그 달 어떤 처방 안내문도 받지 않는다.
    min_n을 주면 한쪽이라도 그보다 적을 때 '표본 적음, 효과 판단 불가'를 붙인다."""
    sent = len(u.recipients) - len(u.control)
    text = f"대조군 {len(u.control)}명은 이번 달 보내지 않음 (발송 {sent}명)"
    if min_n is not None and min(sent, len(u.control)) < min_n:
        text += f". 표본 적음, 효과 판단 불가({min_n}명 미만)"
    return text


def notice_gaps(n: Notice) -> list[str]:
    return [k for k, v in n.slots.items() if v.startswith("[확인 필요")]


def notice_blocked(u: Unit) -> str | None:
    """승인할 수 없는 안내문이면 그 이유. 빈칸이 든 안내문이 고객에게 나가면 안 된다. 템플릿이 없는 액션은 보낼 글이 없어 해당 없음."""
    if not u.notice.template_id:
        return None
    gaps = notice_gaps(u.notice)
    if gaps:
        return f"안내문에 채우지 않은 칸이 있음: {', '.join(gaps)}"
    if u.notice.hits:
        return "안내문이 금지 표현이나 문체 검사에 걸림: " + "; ".join(u.notice.hits)
    return None


def recheck(u: Unit, ref: RefData, guard: Guard | None = None) -> None:
    """안내문을 다시 조립하고 금지 표현과 문체 검사를 돌려 상태를 정한다. [고객명] 같은 보낼 때 채우는 칸은 검사하지 않는다."""
    t = template_for(u.action_id, ref)
    if t is None:
        return
    guard = guard or Guard(ref.banned)
    u.notice.body = compose(t, u.notice.slots)
    plain = _PLACEHOLDER.sub("○", u.notice.body)
    hits = [f"금지 표현 '{v.matched}'({v.kind})" for v in guard.check(plain, NOTICE_KIND)]
    hits += [h.line() for h in check_text(plain, NOTICE_KIND, ref.style_patterns).rewrites]
    u.notice.hits = hits
    gaps = notice_gaps(u.notice)
    if hits or gaps:
        u.notice.status = f"{NOTICE_CHECK}: " + "; ".join(([f"채우지 못한 칸 {', '.join(gaps)}"] if gaps else []) + hits)


EDIT_OK = "사람이 고쳐 통과"


def edit_notice(u: Unit, slots: dict[str, str], ref: RefData, *, by: str) -> dict:
    """승인 ②에서 사람이 칸을 채우거나 고친다. 보낼 때 채우는 칸(고객명, 고유 링크 등)은 고치지 않는다.
    고친 뒤 금지 표현과 문체 검사를 다시 돌린다. 걸리지 않고 빈칸이 없으면 승인할 수 있다."""
    t = template_for(u.action_id, ref)
    if t is None:
        raise ValueError(f"{u.unit_id}: 템플릿이 없는 액션이라 고칠 안내문이 없습니다")
    before = dict(u.notice.slots)
    for k, v in slots.items():
        if k not in t.variables or k in SEND_SLOTS:
            raise ValueError(f"고칠 수 없는 칸: {k}")
        v = (v or "").strip()
        u.notice.slots[k] = v if v else f"[확인 필요: {k}]"
    recheck(u, ref)
    if not notice_blocked(u):
        u.notice.status = EDIT_OK
    u.notice.edited_by = by
    return {"unit": u.unit_id, "by": by, "before": before, "after": dict(u.notice.slots), "status": u.notice.status}


def held_items(rx: list[dict]) -> list[dict]:
    """승인 대상이 아닌 처방: 한도 초과 보류, 할인 검사로 막힘, 반려 보류."""
    return [{"target": p["target"], "action_id": p["action_id"], "action_name": p.get("action_name") or "",
             "status": p.get("status"), "notes": p.get("notes") or []}
            for p in rx if p.get("status") != SELECTED]


# --------------------------------------------------------------------------- 안내문


def template_for(action_id: str, ref: RefData):
    return next((n for n in ref.notices if n.action_id == action_id), None)


def notice_values(ref: RefData, overrides: dict[str, str] | None = None) -> dict[str, str]:
    """회사 고정값(담당자 연락처, 주문 링크). docs/assets/notice_values.csv의 값, 실행 설정 notice_values가 있으면 그 값."""
    import csv

    out: dict[str, str] = {}
    path = ref.assets_dir / "notice_values.csv"
    if path.exists():
        with path.open(encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if r.get("칸") in COMPANY_SLOTS and (r.get("값") or "").strip():
                    out[r["칸"]] = r["값"].strip()
    out.update({k: v for k, v in (overrides or {}).items() if k in COMPANY_SLOTS and v})
    return out


def code_slots(u: Unit, target: Any, ref: RefData, asm: Any | None = None,
               values: dict[str, str] | None = None) -> dict[str, str]:
    """코드가 채우는 칸. 자료가 없는 수치 칸은 [확인 필요: 칸]으로 남긴다(LLM이 숫자를 지어내지 않게).
    발송 시스템이 채우는 칸은 [칸 이름], 회사 고정값은 values에서(없으면 [확인 필요: 칸])."""
    t = template_for(u.action_id, ref)
    if t is None:
        return {}
    a = ref.actions_by_id[u.action_id]
    first = u.items[0]
    book = ref.cause_codes_by_id
    ev = [e for e in (getattr(target, "evidence", None) or []) if e.get("text")]
    due = f"{a.default_due_days:g}" if a.default_due_days else ""
    out: dict[str, str] = {}
    for name in t.variables:
        if name in SEND_SYSTEM_SLOTS:
            out[name] = f"[{name}]"
        elif name in COMPANY_SLOTS:
            out[name] = (values or {}).get(name) or f"[확인 필요: {name}]"
        elif name == "거래처명":             # 샘플은 첫 대상 기준. 화면이 상호로 되돌려 보인다
            out[name] = first.target
        elif name == "원인 이름":
            out[name] = ", ".join(book[c].name or c for c in first.cause_codes if c in book) or "[확인 필요: 원인 이름]"
        elif name == "근거 요약":
            out[name] = f"'{ev[0]['text'][:60]}'" if ev else "[확인 필요: 근거 요약]"
        elif name in ("상담 기한", "미션 기간", "유효 기간") and due:
            out[name] = due
        elif name == "쿠폰 금액" and asm is not None:
            try:
                out[name] = f"{asm.get('쿠폰 1장 평균 비용').value:,.0f}"
            except ValueError:
                out[name] = "[확인 필요: 쿠폰 금액]"
        elif name in LLM_SLOTS:
            continue
        else:
            out[name] = f"[확인 필요: {name}]"
    return out


_JOSA = {"을": ("을", "를"), "를": ("을", "를"), "이": ("이", "가"), "가": ("이", "가"), "은": ("은", "는"),
         "는": ("은", "는"), "과": ("과", "와"), "와": ("과", "와")}
_SLOT_JOSA = re.compile(r"\{([^{}]+)\}(으로|로|을|를|이|가|은|는|과|와)(?![가-힣])")


def josa(word: str, particle: str) -> str:
    """채운 말의 마지막 글자 받침에 맞춰 조사를 고른다. 한글이 아니면(숫자, 괄호) 템플릿 조사를 그대로 둔다."""
    last = (word or "").rstrip()[-1:]
    if not ("가" <= last <= "힣"):
        return particle
    jong = (ord(last) - 0xAC00) % 28
    if particle in ("으로", "로"):
        return "로" if jong in (0, 8) else "으로"              # 받침 없음이나 ㄹ이면 '로'
    with_b, without_b = _JOSA[particle]
    return with_b if jong else without_b


def compose(template, slots: dict[str, str]) -> str:
    """템플릿에 칸을 채운다. 칸 바로 뒤 조사는 채운 말에 맞춘다('다이어리용 소형 인화을' → '인화를')."""
    def fill(name: str) -> str:
        return slots.get(name, f"[확인 필요: {name}]")

    body = _SLOT_JOSA.sub(lambda m: fill(m.group(1)) + josa(fill(m.group(1)), m.group(2)), template.body or "")
    return _SLOT.sub(lambda m: fill(m.group(1)), body)


class SlotText(BaseModel):
    name: str
    text: str


class NoticeFill(BaseModel):
    unit_id: str                    # 입력의 '## 단위' 뒤 번호 (U1, U2 …)
    slots: list[SlotText]


class NoticeBatch(BaseModel):
    items: list[NoticeFill]
    note: str


NOTICE_SYSTEM = (
    "너는 한국후지필름 인스탁스 고객 안내문의 빈칸을 채운다. 템플릿 문장은 고치지 않고, 요청한 칸만 채운다.\n"
    "- 칸마다 짧은 명사구 하나, 40자 이하. 숫자, 금액, 기간, 할인 약속은 쓰지 않는다(숫자는 코드가 채운다).\n"
    "- 근거 글에 없는 사실, 상품 이름, 행사 이름을 지어내지 않는다. 근거로 채울 수 없으면 빈 문자열을 준다.\n"
    "- 과장('최고', '반드시', '무조건'), 구매 재촉, 개인정보 요청은 쓰지 않는다.\n"
    "- 근거 속 [이름], [전화번호] 같은 가린 값은 옮기지 않는다.\n"
    f"{DATA_RULE}"
)


def notice_block(u: Unit, target: Any, ref: RefData, want: list[str], key: str | None = None) -> str:
    t = template_for(u.action_id, ref)
    book = ref.cause_codes_by_id
    causes = ", ".join(f"{c} {book[c].name}" for c in u.items[0].cause_codes if c in book)
    ev = [e for e in (getattr(target, "evidence", None) or []) if e.get("text")][:3]
    lines = [f"## 단위 {key or u.unit_id}", f"액션: {u.action_id} {u.action_name}", f"원인: {causes or '없음'}",
             f"템플릿: {t.body if t else ''}", "채울 칸:"]
    lines += [f"- {n}: {LLM_SLOTS[n]}" for n in want]
    lines += ["근거 글:"] + ([quote(e["text"], e.get("id")) for e in ev] or ["(없음)"])
    return "\n".join(lines)


def check_slot(text: str, guard: Guard) -> list[str]:
    probs = []
    if _DIGIT.search(text):
        probs.append("숫자를 씀")
    if len(text) > SLOT_MAX:
        probs.append(f"{SLOT_MAX}자를 넘음")
    if re.search(r"[{}\[\]<>]", text):
        probs.append("괄호나 태그를 씀")
    probs += [f"금지 표현 '{v.matched}'({v.kind})" for v in guard.check(text, NOTICE_KIND)]
    return probs


def draft_notices(units: list[Unit], targets: dict[str, Any], ref: RefData, *,
                  ask: Callable[[str], NoticeBatch] | None, asm: Any | None = None,
                  values: dict[str, str] | None = None) -> dict:
    """안내문 초안. 코드 칸을 먼저 채우고, 자유 문장 칸은 모든 단위를 모아 한 번 묻는다.
    검사에 걸린 칸만 한 번 더 묻고, 그래도 걸리면 [확인 필요: 칸]으로 둔다."""
    guard = Guard(ref.banned)
    log: dict[str, Any] = {"model_calls": 0, "rewritten": [], "needs_check": [], "no_template": [], "error": None}
    want: dict[str, list[str]] = {}
    for u in units:
        t = template_for(u.action_id, ref)
        if t is None:
            u.notice = Notice(status=NO_NOTICE, channel=u.channel)
            log["no_template"].append(u.unit_id)
            continue
        tgt = targets.get(u.items[0].target)
        u.notice = Notice(template_id=t.template_id, channel=t.channel or "", title=t.title or "",
                          slots=code_slots(u, tgt, ref, asm, values))
        need = [n for n in t.variables if n in LLM_SLOTS]
        u.notice.llm_slots = need
        if need:
            want[u.unit_id] = need
    by_id = {u.unit_id: u for u in units}
    filled: dict[str, dict[str, str]] = {k: {} for k in want}
    problems: dict[str, dict[str, list[str]]] = {}

    keys = {uid: f"U{n}" for n, uid in enumerate(want, start=1)}     # 모델에는 짧은 번호로 보인다
    back = {v: k for k, v in keys.items()}

    def resolve(got: str, todo: dict[str, list[str]]) -> str | None:
        """모델이 돌려준 단위 표시를 단위 ID로. 짧은 번호, 전체 ID, 끝부분(액션 ID)이 하나로 맞으면 받는다."""
        got = (got or "").strip().removeprefix("단위").strip()
        if got in back:
            return back[got]
        if got in todo:
            return got
        hits = [k for k in todo if k.endswith(f":{got}")]
        return hits[0] if len(hits) == 1 else None

    def run(todo: dict[str, list[str]], note: str = "") -> None:
        text = "\n\n".join(notice_block(by_id[k], targets.get(by_id[k].items[0].target), ref, v, keys[k])
                           for k, v in todo.items())
        out = ask(note + text)
        log["model_calls"] += 1
        for it in out.items:
            uid = resolve(it.unit_id, todo)
            if uid is None:
                log.setdefault("unmatched", []).append(it.unit_id)
                continue
            for s in it.slots:
                if s.name in todo[uid]:
                    filled[uid][s.name] = drop_evidence_ids(s.text.strip())   # 16부: 검사 전에 근거 ID를 뺀다

    if want and ask is not None:
        try:
            run(want)
            for k, names in want.items():
                for n in names:
                    v = filled[k].get(n, "")
                    if v and (p := check_slot(v, guard)):
                        problems.setdefault(k, {})[n] = p
            if problems:
                log["rewritten"] = sorted(problems)
                note = "지난 답에서 아래 칸이 검사에 걸렸다. 이 칸만 다시 채운다.\n" + "\n".join(
                    f"- {keys[k]} {n}: {'; '.join(p)}" for k, d in problems.items() for n, p in d.items()) + "\n\n"
                run({k: list(d) for k, d in problems.items()}, note)
        except Exception as e:  # noqa: BLE001  비용 상한, 모델 오류: 빈칸을 확인 필요로 두고 진행
            log["error"] = f"{type(e).__name__}: {str(e)[:160]}"
    for u in units:
        t = template_for(u.action_id, ref)
        if t is None:
            continue
        bad = []
        for n in u.notice.llm_slots:
            v = filled.get(u.unit_id, {}).get(n, "")
            if not v or check_slot(v, guard):
                bad.append(n)
                u.notice.slots[n] = f"[확인 필요: {n}]"
            else:
                u.notice.slots[n] = v
        recheck(u, ref, guard)                              # [고객명], [확인 필요: 칸] 같은 자리표시는 검사하지 않는다
        if u.notice.hits or notice_gaps(u.notice) or bad:
            log["needs_check"].append(u.unit_id)
        else:
            u.notice.status = NOTICE_REWRITTEN if u.unit_id in log["rewritten"] else NOTICE_OK
    return log


# --------------------------------------------------------------------------- 반려


def rejections_of(units: list[Unit], decisions: dict[str, dict], feedback: str | None) -> dict[str, str]:
    """반려된 단위 → 사유. 화면에서 단위마다 적은 사유가 우선이고, 단위 결정 없이 터미널에서 반려하면
    아직 승인하지 않은 모든 단위에 그 사유를 붙인다."""
    out = {uid: (d.get("reason") or "").strip() for uid, d in decisions.items()
           if d.get("decision") == REJECTED and any(u.unit_id == uid for u in units)}
    if not out and feedback:
        out = {u.unit_id: feedback for u in units if (decisions.get(u.unit_id) or {}).get("decision") != APPROVED}
    return out


def rework_plan(units: list[Unit], rejected: dict[str, str], max_rework: int) -> tuple[dict[str, set[str]],
                                                                                         dict[str, str], list[str]]:
    """(다시 고를 대상 → 뺄 액션, 대상 → 사유, 보류할 처방 ID). 이미 max_rework번 다시 고른 처방은 보류."""
    exclude: dict[str, set[str]] = {}
    reasons: dict[str, str] = {}
    hold: list[str] = []
    for u in units:
        why = rejected.get(u.unit_id)
        if why is None:
            continue
        for it in u.items:
            if it.rework >= max_rework:
                hold.append(it.item_id)
                continue
            exclude.setdefault(it.target, set()).add(it.action_id)
            for r in it.rejections:
                exclude[it.target].add(r.get("action") or "")
            reasons[it.target] = "; ".join(x for x in (reasons.get(it.target), f"{it.action_name}: {why}") if x)
    for t in exclude:
        exclude[t].discard("")
    return exclude, reasons, hold


# --------------------------------------------------------------------------- 승인 뒤 액션플랜


def recipients(customers: list[dict], consent: list[dict]) -> dict:
    """개인 고객 발송 대상. 동의(예)만 남기고, 동의 안 함과 동의 정보 없음을 따로 센다. 거래처는 세지 않는다."""
    personal = sorted({str(c["customer_code"]) for c in customers if c.get("customer_type") == PERSONAL})
    known = {str(r["customer_code"]): r.get("consent") for r in consent if r.get("customer_code")}
    agreed = [c for c in personal if known.get(c) is True]
    refused = [c for c in personal if c in known and known[c] is not True]
    unknown = [c for c in personal if c not in known]
    return {"segment_total": len(personal), "agreed": agreed, "refused": refused, "unknown": unknown,
            "excluded": len(refused) + len(unknown)}


PLAN_COLS = ("담당", "실행 방식", "대상", "고객 유형", "액션", "기한", "비용(원)", "받는 사람", "안내문", "승인")


def plan_rows(units: list[Unit], decisions: dict[str, dict], rec: dict, approver: str) -> list[dict]:
    rows = []
    for u in units:
        d = decisions.get(u.unit_id) or {}
        by = d.get("by") or approver
        for it in u.items:
            people = (len(u.recipients) - len(u.control)) if is_personal_send(u) else ""
            rows.append({"담당": it.owner, "실행 방식": it.channel, "대상": it.target,
                         "고객 유형": it.customer_type or "", "액션": f"{it.action_id} {it.action_name}",
                         "기한": it.due, "비용(원)": round(it.cost), "받는 사람": people,
                         "안내문": u.notice.title or u.notice.status, "승인": f"{by} ({u.mode})",
                         "_flags": "; ".join(u.flags + ([control_text(u)] if u.control else []))})
    return rows


_PHONE_LIKE = re.compile(r"^0\d{1,2}[-\s.]?\d{3,4}[-\s.]?\d{4}$")


def send_lists(units: list[Unit], ref: RefData | None = None) -> tuple[list[dict], list[dict], list[str]]:
    """(발송 목록, 대조군 목록, 알림). 회사 고객 ID만 넣고 전화번호는 넣지 않는다. 실제 발송은 회사 발송 시스템이 ID로 한다.
    발송 목록에는 그 안내문에서 발송 시스템이 받는 사람마다 채울 칸(고객명, 고유 링크)을 적는다.
    대조군은 세그먼트마다 한 번만 적는다(그 달 어떤 안내문도 받지 않음). ID가 전화번호 꼴이면 넣지 않고 알린다."""
    sends, controls, notes, seen = [], [], [], set()
    for u in units:
        if not is_personal_send(u):
            continue
        ctl = set(u.control)
        t = template_for(u.action_id, ref) if ref is not None else None
        by_system = ", ".join(v for v in (t.variables if t else []) if v in SEND_SYSTEM_SLOTS)
        for cid in u.recipients:
            if _PHONE_LIKE.match(cid):
                notes.append(f"{u.unit_id}: 전화번호 꼴인 고객 ID는 넣지 않음")
                continue
            if cid in ctl:
                if (u.customer_type, cid) not in seen:
                    seen.add((u.customer_type, cid))
                    controls.append({"회사 고객 ID": cid, "세그먼트": u.customer_type, "구분": "대조군(이번 달 보내지 않음)"})
                continue
            sends.append({"회사 고객 ID": cid, "묶음": u.unit_id, "액션": f"{u.action_id} {u.action_name}",
                          "안내문 템플릿": u.notice.template_id, "발송 시스템이 채울 칸": by_system})
    return sends, controls, sorted(set(notes))
