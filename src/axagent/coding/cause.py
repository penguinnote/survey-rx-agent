"""원인 코딩 (M6). [LLM 한 번 호출] + [코드] + [사람]

대상은 학습 기간의 자유응답(품질 필터를 통과한 것)과 영업 메모다.
인터뷰 답(대화형 채널)은 다시 분류하지 않는다. 인터뷰어가 저장한 코드(interview_codes)를 검사해 그대로 쓴다.

부르는 방식
- 글을 묶어(AX_CAUSE_BATCH, 기본 25) 한 번에 부르고, 묶음은 동시에 부른다.
  단계 이름이 cause_coding이라 추론 강도 기본값은 낮음이다.
- 코드북(정의, 예시, 구분 기준)은 시스템 지시에 넣는다. 묶음마다 앞부분이 같아 공급자 캐시를 받는다.
- 글은 가린 뒤 <data> 태그로 감싸고, 묶음 안에서만 쓰는 짧은 ID(R1, M1…)를 붙인다.
- 같은 고객 유형의 같은 글은 한 번만 보낸다.

코드가 검사하는 것
- 입력에 없던 ID는 버린다. (실제 모델 시험에서 태그 탈출 시도가 없는 ID R9를 만들어 낸 일이 있었다)
- 코드북에 없는 코드는 C99로 두고 '확인 필요'.
- 인용이 원문(모델이 본 가린 글)에 그대로 없으면 그 글만 모아 한 번 다시 묻는다.
  그래도 없으면 인용을 비우고 '확인 필요'. 답이 빠진 ID도 한 번 다시 묻는다.
- 코드의 '해당 고객 유형'에 글의 고객 유형이 없으면 '확인 필요'.
- 한 글에 코드는 2개까지.
- C99는 새 코드 후보로 모은다. C16(운영 지속 의향 낮음)은 급한 응답으로 표시한다.

사람 확인
- '확인 필요'인 글 전부와, 나머지에서 무작위로 고른 20건(설정값 표 '사람 라벨 건수')을 승인 화면에 보인다.
- 고칠 것은 cause_overrides로 넣고 승인한다. 무작위 20건에서 고친 비율로 원인 코드 정확도를 잰다.
"""

from __future__ import annotations

import random
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel

from axagent.boundary.quoting import neutralize, quote
from axagent.ingest.mapping import normalize_customer_type
from axagent.ingest.responses import CHAT
from axagent.llm import LLMError
from axagent.llm.budget import run_parallel
from axagent.refdata import ALL_ACCOUNTS, CUSTOMER_TYPES, CauseCode

OTHER = "C99"
URGENT = "C16"
NO_CAUSE = "없음"
FREE_TEXT, MEMO, INTERVIEW = "자유응답", "영업 메모", "인터뷰"
OK, CHECK, NONE = "확인됨", "확인 필요", "원인 없음"
MAX_CODES = 2
MAX_CHARS = 800

Status = Literal["확인됨", "확인 필요", "원인 없음"]


# --------------------------------------------------------------------------- 모델 출력 형식


class CodedLine(BaseModel):
    id: str
    code: str
    quote: str
    new_topic: str


class CodedBatch(BaseModel):
    items: list[CodedLine]
    note: str


# --------------------------------------------------------------------------- 결과


class CodingItem(BaseModel):
    item_id: str
    kind: str
    text: str                              # 가린 글. 모델이 본 그대로
    customer_code: str | None = None
    customer_type: str | None = None
    round: str | None = None
    question_id: str | None = None
    truncated: bool = False
    same_text: list[str] = []              # 같은 글이라 이 결과를 함께 받는 다른 글 ID
    same_meta: list[dict] = []             # 그 글들의 고객 코드, 회차, 문항, 종류 (결과를 붙일 때 그대로 옮긴다)


class CodeHit(BaseModel):
    code: str
    quote: str
    quote_ok: bool


class CauseResult(BaseModel):
    item_id: str
    kind: str
    text: str
    customer_code: str | None = None
    customer_type: str | None = None
    round: str | None = None
    question_id: str | None = None
    codes: list[CodeHit] = []
    status: Status = OK
    reasons: list[str] = []
    new_topic: str = ""
    urgent: bool = False
    source: Literal["LLM", "인터뷰어", "사람", "선택지"] = "LLM"
    retried: bool = False

    @property
    def code_ids(self) -> list[str]:
        return [c.code for c in self.codes]


# --------------------------------------------------------------------------- 대상 고르기

_NO_CONTENT = re.compile(
    r"^(특별히|딱히|별로|아직|그런\s*거)?\s*(없(음|어요|습니다|다|네요|슴)|모름|모르겠(어요|습니다|음)|해당\s*없음|무응답)"
    r"[.!~\s]*$")
_NUMERIC = re.compile(r"[\d.,\s/%-]+")


def is_codable(text: str, min_chars: int = 5) -> bool:
    """분류할 만한 글인가. 숫자(척도), 너무 짧은 답, '없음' 같은 답은 뺀다."""
    t = (text or "").strip()
    return len(t) >= min_chars and not _NUMERIC.fullmatch(t) and not _NO_CONTENT.match(t)


def _type(v: Any) -> str | None:
    try:
        return normalize_customer_type(v)
    except ValueError:
        return None


CHOICE_SOURCE = "선택지"
CHOICE_KIND = "고른 선택지"          # 응답에서 고른 선택지 (코드표가 바로 원인 코드로 바꿈, LLM 안 씀)
TYPED_KIND = "기타에 쓴 글"          # '기타(직접 작성)'에 고객이 쓴 글 (LLM이 분류)
_OTHER_ANSWER = re.compile(r"^기타(?:\s*\(직접\s*작성\))?\s*[:：\-]?\s*(?P<t>.*)$")


class ChoiceBank:
    """다음 회차 선택지 코드표 (table:question_bank). 문항 번호 → 선택지 → 원인 코드.
    코드표에 있는 문항의 답은 고른 선택지로 읽고, 선택지마다 붙은 원인 코드를 그대로 쓴다."""

    def __init__(self, rows: Iterable[dict] = ()) -> None:
        self.options: dict[str, dict[str, list[str]]] = {}
        self.qtypes: dict[str, str] = {}
        self.facts: dict[str, tuple[str, str]] = {}      # 사실·정도 문항: 문항 번호 → (원인 코드, 문구)
        for r in rows:
            qid, opt = str(r.get("question_id") or "").strip(), str(r.get("option") or "").strip()
            if not qid or not opt:
                continue
            if r.get("fact_code"):
                self.facts[qid] = (str(r["fact_code"]).strip(), str(r.get("text") or "").strip())
            codes = [c for c in re.split(r"[\s,;+/]+", str(r.get("cause_codes") or "")) if c]
            self.options.setdefault(qid, {})[opt] = codes
            if r.get("qtype"):
                self.qtypes[qid] = str(r["qtype"])

    def __contains__(self, qid: Any) -> bool:
        return str(qid) in self.options

    def __bool__(self) -> bool:
        return bool(self.options)

    def read(self, qid: Any, answer: str) -> tuple[list[str], str]:
        """(고른 선택지, '기타'에 쓴 글). 모두 고르기는 ';'로 이어 온다. 선택지에 없는 답은 고객이 쓴 글로 본다."""
        opts = self.options.get(str(qid)) or {}
        other = next((o for o in opts if o.startswith("기타")), "기타(직접 작성)")
        chosen, typed = [], []
        for part in (p.strip() for p in str(answer or "").split(";")):
            if not part:
                continue
            if part in opts:
                chosen.append(part)
            elif m := _OTHER_ANSWER.match(part):
                chosen.append(other)
                t = m["t"].strip().strip("()").strip()
                if t:
                    typed.append(t)
            else:
                typed.append(part)
        return chosen, " ".join(typed)

    def fact_lines(self, responses: Iterable[dict], codes: list[str], customers: set[str] | None = None) -> list[str]:
        """사실·정도 문항의 답을 처방 카드 근거 숫자로 (11/20 셋째). codes(카드의 원인)에 이어진 문항만.
        customers가 하나면 그 거래처의 답, 여럿이면(세그먼트) 답별 인원."""
        out = []
        for qid, (code, text) in self.facts.items():
            if code not in codes:
                continue
            rows = [r for r in responses if str(r.get("question_id")) == qid and r.get("answer")
                    and (customers is None or str(r.get("customer_code")) in customers)]
            if not rows:
                continue
            from axagent.decide.evidence import round_label

            rnd = max(str(r.get("round")) for r in rows)
            rows = [r for r in rows if str(r.get("round")) == rnd]
            label = text or qid
            if customers is not None and len(customers) == 1:
                out.append(f"{round_label(rnd)} {qid} '{label}' 답: {rows[-1]['answer']}")
            else:
                cnt = Counter(str(r["answer"]) for r in rows)
                order = list(self.options.get(qid, {}))
                parts = sorted(cnt.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else len(order))
                out.append(f"{round_label(rnd)} {qid} '{label}' 답 {len(rows)}명: " + ", ".join(f"{a} {n}명" for a, n in parts))
        return out

    def codes(self, qid: Any, chosen: list[str]) -> list[tuple[str, str]]:
        """고른 선택지의 (원인 코드, 그 선택지). 같은 코드는 한 번."""
        opts = self.options.get(str(qid)) or {}
        out, seen = [], set()
        for o in chosen:
            for c in opts.get(o, []):
                if c not in seen:
                    seen.add(c)
                    out.append((c, o))
        return out


@dataclass
class Collected:
    items: list[CodingItem]
    total: int = 0                 # 분류 대상 글 수 (같은 글을 묶기 전)
    interview_rows: int = 0        # 대화형 채널이라 뺀 답
    skipped: int = 0               # 분류할 내용이 없어 뺀 답
    choices: list = field(default_factory=list)   # 고른 선택지로 바로 분류한 결과 (CauseResult)
    choice_rows: int = 0           # 코드표에 있는 문항의 답 수 (원인 코드가 없는 선택지 포함)


def collect_items(responses: Iterable[dict], memos: Iterable[dict] = (), customers: Iterable[dict] = (), *,
                  masker: Any = None, max_chars: int = MAX_CHARS, bank: ChoiceBank | None = None) -> Collected:
    """분류할 글을 모은다. 가린 뒤 같은 고객 유형의 같은 글은 하나로 묶는다.
    bank(선택지 코드표)에 있는 문항은 고른 선택지를 코드가 바로 원인 코드로 바꾸고, '기타'에 쓴 글만 LLM에 보낸다.
    지난 회차처럼 코드표가 없으면 예전대로 모든 글을 LLM이 분류한다."""
    types = {str(c["customer_code"]): _type(c.get("customer_type")) for c in customers if c.get("customer_code")}
    mask = masker.mask_text if masker is not None else (lambda s: s)
    out: dict[tuple[str, str | None], CodingItem] = {}
    col = Collected([])

    def add(item_id: str, kind: str, raw: str, row: dict, rnd: Any = None, qid: Any = None) -> None:
        text = mask(raw.strip())
        cut = len(text) > max_chars
        text = text[:max_chars] if cut else text
        code = row.get("customer_code")
        ctype = _type(row.get("customer_type")) or types.get(str(code or ""))
        col.total += 1
        key = (text, ctype)
        if key in out:
            out[key].same_text.append(item_id)
            out[key].same_meta.append({"item_id": item_id, "kind": kind, "customer_code": code,
                                       "round": str(rnd) if rnd is not None else None,
                                       "question_id": str(qid) if qid is not None else None})
            return
        out[key] = CodingItem(item_id=item_id, kind=kind, text=text, customer_code=code, customer_type=ctype,
                              round=str(rnd) if rnd is not None else None,
                              question_id=str(qid) if qid is not None else None, truncated=cut)

    for r in responses:
        a = str(r.get("answer") or "")
        if r.get("channel") == CHAT:
            col.interview_rows += 1
            continue
        qid = r.get("question_id")
        if bank is not None and qid in bank:
            col.choice_rows += 1
            chosen, typed = bank.read(qid, a)
            rid = f"R:{r.get('_source')}:{r.get('_row')}:{qid}"
            hits = bank.codes(qid, chosen)
            if hits:
                code = r.get("customer_code")
                col.choices.append(CauseResult(
                    item_id=rid, kind=CHOICE_KIND, text=f"고른 선택지 '{' / '.join(chosen)}'", customer_code=code,
                    customer_type=_type(r.get("customer_type")) or types.get(str(code or "")),
                    round=str(r.get("round")) if r.get("round") is not None else None, question_id=str(qid),
                    codes=[CodeHit(code=c, quote=o, quote_ok=True) for c, o in hits], source=CHOICE_SOURCE))
            if typed and is_codable(typed):
                add(rid, TYPED_KIND, typed, r, r.get("round"), qid)
            elif typed.strip():
                col.skipped += 1
            continue
        if not is_codable(a):
            if a.strip() and not _NUMERIC.fullmatch(a.strip()):     # 척도 숫자는 세지 않는다
                col.skipped += 1
            continue
        add(f"R:{r.get('_source')}:{r.get('_row')}:{r.get('question_id')}", FREE_TEXT, a, r, r.get("round"),
            r.get("question_id"))
    for m in memos:
        c = str(m.get("content") or "")
        if is_codable(c):
            add(m.get("evidence_id") or f"M:{m.get('_source')}:{m.get('_row')}", MEMO, c, m)   # 33부: 새 소식 근거 ID 유지
        elif c.strip():
            col.skipped += 1
    # 고객 유형별로 모아 두면 한 묶음 안의 글이 비슷해 모델이 덜 헷갈린다
    order = {t: i for i, t in enumerate(CUSTOMER_TYPES)}
    col.items = sorted(out.values(), key=lambda x: order.get(x.customer_type or "", len(order)))
    return col


# --------------------------------------------------------------------------- 코드북과 프롬프트


def applies_to(code: CauseCode, ctype: str | None) -> bool:
    if ctype is None or code.code_id == OTHER or not code.segments:
        return True
    segs = set(code.segments)
    if ALL_ACCOUNTS in segs:
        segs |= {"기업과 제휴처", "키오스크와 사진관"}
    return ctype in segs


def codebook_text(codes: Iterable[CauseCode]) -> str:
    lines = []
    for c in codes:
        seg = ", ".join(c.segments) or "전체"
        parts = [f"- {c.code_id} {c.name} [{seg}]: {c.definition or ''}"]
        if c.examples:
            parts.append(f"예: {c.examples}")
        if c.distinguish:
            parts.append(f"구분: {c.distinguish}")
        lines.append(" / ".join(parts))
    return "\n".join(lines)


SYSTEM_PROMPT = """너는 한국후지필름 고객의 설문 자유응답과 영업 메모를 원인 코드북으로 분류한다.

규칙
1. <data> 하나마다 원인 코드를 붙인다. 원인이 분명히 둘이면 2개까지 붙이고, 코드마다 items에 한 줄씩 쓴다.
2. 코드는 아래 코드북의 코드 ID만 쓴다. 글의 고객 유형(type 속성)이 코드의 [해당 고객 유형]에 드는 코드를 고른다.
3. quote에는 그 코드의 근거가 되는 부분을 원문에서 글자 그대로 복사한다. 고치거나 줄이거나 이어 붙이지 않는다. 80자 이내.
4. 애로, 불만, 원인이 없는 글(칭찬, 단순 만족, 관계없는 말)은 code를 "없음", quote를 빈 문자열로 쓴다.
5. C99는 애로가 있는데 어느 코드에도 맞지 않을 때만 쓴다. 이때 new_topic에 그 애로를 15자 이내 명사구로 쓴다.
   다른 코드면 new_topic은 빈 문자열이다.
6. id는 입력에 있는 것만 쓰고, 입력의 모든 id에 한 줄 이상 쓴다.
7. note에는 분류 중 특이 사항을 한 문장으로 쓴다. 없으면 빈 문자열이다.

원인 코드북
"""

RETRY_HEADER = ("다시 묻는 글이다. 지난번 답의 인용이 원문에 없었거나 답이 빠졌다. "
                "인용은 원문에서 글자 그대로, 이어진 한 부분만 복사한다.")


def system_prompt(codes: Iterable[CauseCode]) -> str:
    return SYSTEM_PROMPT + codebook_text(codes)


def user_prompt(batch: list[tuple[str, CodingItem]], *, retry: bool = False, feedback: str | None = None) -> str:
    lines = []
    if retry:
        lines.append(RETRY_HEADER)
    if feedback:
        lines.append(f"검토 의견(반영할 것): {feedback}")
    lines.append(f"분류할 글 {len(batch)}개")
    lines += [quote(it.text, sid, it.kind, type=it.customer_type or "모름") for sid, it in batch]
    return "\n".join(lines)


def short_ids(items: list[CodingItem]) -> list[tuple[str, CodingItem]]:
    n: Counter = Counter()
    out = []
    for it in items:
        p = "M" if it.kind == MEMO else "R"
        n[p] += 1
        out.append((f"{p}{n[p]}", it))
    return out


# --------------------------------------------------------------------------- 인용 검사

_EDGE = " \"'“”‘’「」『』.…,·"


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", s or "")).strip()


def quote_in(q: str, text: str) -> bool:
    """인용이 원문에 이어진 그대로 있는가. 띄어쓰기 차이와 앞뒤 따옴표, 마침표는 봐준다."""
    qq = _squash(q).strip(_EDGE)
    if not qq:
        return False
    t = _squash(text)
    if len(qq) < min(2, len(t.strip(_EDGE))):
        return False
    for body in (t, _squash(neutralize(text))):
        if qq in body or qq.replace(" ", "") in body.replace(" ", ""):
            return True
    return False


# --------------------------------------------------------------------------- 한 묶음 결과 검사


@dataclass
class _Parsed:
    results: dict[str, CauseResult] = field(default_factory=dict)   # item_id → 결과
    retry: list[CodingItem] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    lines: int = 0
    quotes_ok: int = 0


def _result(it: CodingItem, **kw: Any) -> CauseResult:
    return CauseResult(item_id=it.item_id, kind=it.kind, text=it.text, customer_code=it.customer_code,
                       customer_type=it.customer_type, round=it.round, question_id=it.question_id, **kw)


def parse_batch(batch: list[tuple[str, CodingItem]], out: CodedBatch, book: dict[str, CauseCode], *,
                final: bool) -> _Parsed:
    """모델 답을 검사한다. final=False면 인용이 틀리거나 답이 빠진 글을 retry로 돌린다."""
    by_sid = dict(batch)
    got: dict[str, list[CodedLine]] = defaultdict(list)
    p = _Parsed()
    for line in out.items:
        sid = line.id.strip()
        if sid not in by_sid:
            p.dropped.append(sid)
            continue
        got[sid].append(line)
    for sid, it in batch:
        lines = got.get(sid)
        if not lines:
            if final:
                p.results[it.item_id] = _result(it, status=CHECK, reasons=["분류 결과 없음"], retried=True)
            else:
                p.retry.append(it)
            continue
        reasons: list[str] = []
        hits: list[CodeHit] = []
        topic = ""
        coded = [ln for ln in lines if ln.code.strip().upper() not in ("없음", "NONE", "")]
        if not coded:
            p.results[it.item_id] = _result(it, status=NONE, retried=final)
            continue
        for ln in coded:
            raw = ln.code.strip().upper()
            code = raw if raw in book else OTHER
            if code != raw:
                reasons.append(f"코드북에 없는 코드 {ln.code.strip()[:10]}")
            if any(h.code == code for h in hits):
                continue
            if len(hits) == MAX_CODES:
                reasons.append(f"코드 {MAX_CODES}개 넘음, 앞의 {MAX_CODES}개만 씀")
                break
            ok = quote_in(ln.quote, it.text)
            p.lines += 1
            p.quotes_ok += ok
            hits.append(CodeHit(code=code, quote=ln.quote.strip() if ok else "", quote_ok=ok))
            if code == OTHER and ln.new_topic.strip():
                topic = ln.new_topic.strip()[:30]
            if code != OTHER and not applies_to(book[code], it.customer_type):
                reasons.append(f"유형 불일치: {code}는 {', '.join(book[code].segments)} 코드")
        if not all(h.quote_ok for h in hits):
            if not final:
                p.retry.append(it)
                continue
            reasons.append("인용이 원문에 없음")
        p.results[it.item_id] = _result(it, codes=hits, status=CHECK if reasons else OK, reasons=reasons,
                                        new_topic=topic, urgent=URGENT in [h.code for h in hits], retried=final)
    return p


# --------------------------------------------------------------------------- 묶음 실행


Call = Callable[[type[BaseModel], str, str], Any]


@dataclass
class CodingRun:
    results: list[CauseResult]
    stats: dict[str, Any]
    notes: list[str]


def batches_of(items: list[CodingItem], size: int) -> list[list[CodingItem]]:
    size = max(1, size)
    return [items[i:i + size] for i in range(0, len(items), size)]


def code_items(items: list[CodingItem], *, call: Call, codebook: Iterable[CauseCode], batch_size: int = 25,
               max_workers: int = 4, feedback: str | None = None) -> CodingRun:
    """글을 묶어 분류하고 검사한다. 인용이 틀리거나 빠진 글은 모아 한 번 다시 묻는다."""
    codes = list(codebook)
    book = {c.code_id: c for c in codes}
    system = system_prompt(codes)
    results: dict[str, CauseResult] = {}
    stats: Counter = Counter()
    dropped: list[str] = []
    notes: list[str] = []

    def run(chunks: list[list[CodingItem]], *, retry: bool) -> list[CodingItem]:
        prepared = [short_ids(c) for c in chunks]

        def one(batch: list[tuple[str, CodingItem]]) -> CodedBatch:
            return call(CodedBatch, system, user_prompt(batch, retry=retry, feedback=feedback))

        again: list[CodingItem] = []
        for batch, out in zip(prepared, run_parallel(one, prepared, max_workers)):
            stats["calls"] += 1
            if isinstance(out, LLMError):
                for _, it in batch:
                    results[it.item_id] = _result(it, status=CHECK, reasons=[f"호출 실패: {str(out)[:80]}"],
                                                  retried=retry)
                stats["failed_batches"] += 1
                continue
            if isinstance(out, Exception):
                raise out
            p = parse_batch(batch, out, book, final=retry)
            results.update(p.results)
            again += p.retry
            dropped.extend(p.dropped)
            stats["lines_retry" if retry else "lines_first"] += p.lines
            stats["quotes_ok_retry" if retry else "quotes_ok_first"] += p.quotes_ok
            if out.note.strip():
                notes.append(out.note.strip()[:200])
        return again

    first = batches_of(items, batch_size)
    retry_items = run(first, retry=False)
    if retry_items:
        run(batches_of(retry_items, batch_size), retry=True)

    ordered = [results[it.item_id] for it in items]
    final_lines = sum(len(r.codes) for r in ordered)
    final_ok = sum(h.quote_ok for r in ordered for h in r.codes)
    s = {
        "items": len(items),
        "batches": len(first),
        "calls": stats["calls"],
        "retry_items": len(retry_items),
        "failed_batches": stats["failed_batches"],
        "dropped_ids": dropped,
        "quote_ok_first": _rate(stats["quotes_ok_first"], stats["lines_first"]),
        "quote_ok_final": _rate(final_ok, final_lines),
        # 원문에 없어서 버린 인용 수(첫 물음과 다시 물음 합). 성과판 'AI 안전장치 작동 기록'이 센다 (11/21)
        "quotes_dropped": (stats["lines_first"] - stats["quotes_ok_first"]) + (stats["lines_retry"] - stats["quotes_ok_retry"]),
        "status": dict(Counter(r.status for r in ordered)),
    }
    return CodingRun(ordered, s, notes)


def _rate(a: int, b: int) -> float | None:
    return round(a / b, 4) if b else None


def expand_same_text(results: list[CauseResult], items: list[CodingItem]) -> list[CauseResult]:
    """같은 글이라 한 번만 보낸 결과를 다른 글에도 붙인다. 고객 코드, 회차, 문항은 그 글의 것으로 바꾼다."""
    by_id = {it.item_id: it for it in items}
    out = []
    for r in results:
        out.append(r)
        it = by_id.get(r.item_id)
        if it is None:
            continue
        metas = {m["item_id"]: m for m in it.same_meta}
        for other in it.same_text:
            m = metas.get(other, {"item_id": other})
            out.append(r.model_copy(update={k: v for k, v in m.items() if k in ("item_id", "kind", "customer_code",
                                                                              "round", "question_id")}))
    return out


# --------------------------------------------------------------------------- 인터뷰어가 저장한 코드


def interview_results(entries: Iterable[dict], codebook: Iterable[CauseCode]) -> list[CauseResult]:
    """인터뷰 답은 다시 분류하지 않는다. 코드가 코드북에 있는지, 인용이 대화 기록에 있는지만 검사한다."""
    book = {c.code_id: c for c in codebook}
    out = []
    for e in entries:
        raw = str(e.get("code") or "").strip().upper()
        transcript = str(e.get("transcript") or "")
        q = str(e.get("quote") or "")
        reasons = []
        code = raw if raw in book else OTHER
        if code != raw:
            reasons.append(f"코드북에 없는 코드 {raw[:10]}")
        ok = quote_in(q, transcript)
        if not ok:
            reasons.append("인용이 대화 기록에 없음")
        ctype = _type(e.get("customer_type"))
        if code != OTHER and not applies_to(book[code], ctype):
            reasons.append(f"유형 불일치: {code}는 {', '.join(book[code].segments)} 코드")
        out.append(CauseResult(
            item_id=str(e.get("id") or e.get("item_id")), kind=INTERVIEW, text=q if ok else "",
            customer_code=e.get("customer_code"), customer_type=ctype, round=e.get("round"),
            codes=[CodeHit(code=code, quote=q if ok else "", quote_ok=ok)],
            status=CHECK if reasons else OK, reasons=reasons, new_topic=str(e.get("new_topic") or ""),
            urgent=code == URGENT, source="인터뷰어"))
    return out


# --------------------------------------------------------------------------- 집계


def frequency(results: Iterable[CauseResult]) -> dict[str, dict[str, int]]:
    """고객 유형별 코드별 글 수. 한 글에 코드가 둘이면 둘 다 센다."""
    out: dict[str, Counter] = defaultdict(Counter)
    for r in results:
        for c in r.code_ids:
            out[r.customer_type or "모름"][c] += 1
    return {k: dict(v) for k, v in out.items()}


def _topic_key(t: str) -> str:
    return re.sub(r"[\s\W_]+", "", t)


def new_code_candidates(results: Iterable[CauseResult]) -> list[dict]:
    """C99로 모인 글을 주제별로 묶는다. 주제가 정확히 같은 것끼리만 묶는다."""
    groups: dict[str, list[CauseResult]] = defaultdict(list)
    for r in results:
        if OTHER in r.code_ids:
            groups[_topic_key(r.new_topic) or "주제 없음"].append(r)
    out = []
    for key, rs in groups.items():
        names = Counter(r.new_topic for r in rs if r.new_topic)
        out.append({
            "topic": names.most_common(1)[0][0] if names else "주제 없음",
            "count": len(rs),
            "item_ids": [r.item_id for r in rs],
            "customer_types": dict(Counter(r.customer_type or "모름" for r in rs)),
            "quotes": [h.quote for r in rs for h in r.codes if h.code == OTHER and h.quote][:3],
        })
    return sorted(out, key=lambda d: (-d["count"], d["topic"]))


# --------------------------------------------------------------------------- 사람 확인


def review_sets(results: list[CauseResult], n_random: int, seed: str) -> tuple[list[str], list[str]]:
    """(확인 필요 글 전부, 나머지에서 무작위 n건). 무작위 몫으로 정확도를 잰다."""
    need = [r.item_id for r in results if r.status == CHECK]
    # 같은 글을 받은 사본이 표본에 겹쳐 들어가지 않게 글마다 하나만 후보로 둔다
    seen: set[tuple[str, str | None]] = set()
    rest = []
    for r in results:
        if r.status != CHECK and (r.text, r.customer_type) not in seen:
            seen.add((r.text, r.customer_type))
            rest.append(r.item_id)
    rng = random.Random(seed)
    sample = sorted(rng.sample(rest, min(n_random, len(rest))), key=rest.index)
    return need, sample


def review_index(need: list[str], sample: list[str]) -> dict[str, str]:
    """승인 화면 번호 → 글 ID. 확인 필요 글이 앞, 무작위 몫이 뒤."""
    return {str(i): item_id for i, item_id in enumerate(need + sample, start=1)}


def _codes_of(v: Any) -> list[str]:
    vals = v if isinstance(v, list) else [v]
    return [str(x).strip().upper() if str(x).strip() != NO_CAUSE else NO_CAUSE for x in vals]


def apply_overrides(results: list[CauseResult], overrides: dict[str, Any], index: dict[str, str],
                    codebook: Iterable[CauseCode]) -> tuple[list[CauseResult], set[str]]:
    """사람이 고친 코드를 반영한다. 키는 승인 화면 번호나 글 ID, 값은 코드, 코드 목록, '없음'.

    잘못된 키나 코드가 있으면 하나도 반영하지 않고 ValueError (고친 뒤 다시 run).
    돌려주는 집합은 코드가 실제로 바뀐 글 ID.
    """
    book = {c.code_id for c in codebook}
    by_id = {r.item_id: r for r in results}
    errors, plan = [], {}
    for k, v in (overrides or {}).items():
        item_id = index.get(str(k), str(k))
        if item_id not in by_id:
            errors.append(f"없는 번호나 글 ID: {k}")
            continue
        codes = _codes_of(v)
        bad = [c for c in codes if c != NO_CAUSE and c not in book]
        if bad or (NO_CAUSE in codes and len(codes) > 1) or not codes or len(codes) > MAX_CODES:
            errors.append(f"{k}: 코드를 읽을 수 없음 {v!r}")
            continue
        plan[item_id] = [] if codes == [NO_CAUSE] else codes
    if errors:
        raise ValueError("cause_overrides를 고쳐 주세요. " + "; ".join(errors))
    changed: set[str] = set()
    out = []
    for r in results:
        if r.item_id not in plan:
            out.append(r)
            continue
        codes = plan[r.item_id]
        if sorted(codes) != sorted(r.code_ids):
            changed.add(r.item_id)
        old = {h.code: h for h in r.codes}
        hits = [old.get(c) or CodeHit(code=c, quote="", quote_ok=False) for c in codes]
        out.append(r.model_copy(update={
            "codes": hits, "status": NONE if not codes else OK, "source": "사람",
            "reasons": r.reasons + ["사람이 확인함"], "urgent": URGENT in codes,
            "new_topic": r.new_topic if OTHER in codes else ""}))
    return out, changed


# --------------------------------------------------------------------------- 승인 화면


def _cell(s: str, n: int = 50) -> str:
    s = re.sub(r"\s+", " ", s or "").replace("|", "/")
    return s if len(s) <= n else s[: n - 1] + "…"


def describe_coding(results: list[CauseResult], run: CodingRun, col: Collected, codebook: Iterable[CauseCode],
                    need: list[str], sample: list[str], *, extra: list[str] | None = None) -> str:
    codes = {c.code_id: c for c in codebook}
    s = run.stats
    by = {r.item_id: r for r in results}
    lines = ["원인 코딩 결과를 확인해 주세요", ""]
    lines.append(f"- 글 {col.total}개(같은 글을 묶어 {s['items']}개), 묶음 {s['batches']}개, 호출 {s['calls']}번"
                 f"(다시 묻기 {s['retry_items']}건)")
    if col.interview_rows:
        lines.append(f"- 대화형 채널의 인터뷰 답 {col.interview_rows}개는 다시 분류하지 않음")
    if n_int := sum(1 for r in results if r.source == "인터뷰어"):
        lines.append(f"- 인터뷰어가 저장한 코드 {n_int}건을 검사해 씀")
    qf, ql = s.get("quote_ok_first"), s.get("quote_ok_final")
    lines.append(f"- 인용이 원문에 있는 비율: 첫 답 {_pct(qf)}, 최종 {_pct(ql)}. 입력에 없던 ID {len(s['dropped_ids'])}개 버림")
    st = Counter(r.status for r in results)
    lines.append(f"- 확인됨 {st.get(OK, 0)}, 확인 필요 {st.get(CHECK, 0)}, 원인 없음 {st.get(NONE, 0)}")
    lines += [f"- {x}" for x in extra or []]

    freq = frequency(results)
    types = [t for t in (*CUSTOMER_TYPES, "모름") if t in freq]
    if types:
        lines += ["", "| 코드 | 이름 | " + " | ".join(types) + " | 합계 |", "|" + "---|" * (len(types) + 3)]
        for cid in [c for c in codes if any(c in freq.get(t, {}) for t in types)]:
            row = [freq.get(t, {}).get(cid, 0) for t in types]
            lines.append(f"| {cid} | {codes[cid].name} | " + " | ".join(map(str, row)) + f" | {sum(row)} |")
    cands = new_code_candidates(results)
    if cands:
        lines += ["", "새 코드 후보 (C99)"]
        lines += [f"- {c['topic']} ({c['count']}건)" + (f": \"{_cell(c['quotes'][0], 40)}\"" if c["quotes"] else "")
                  for c in cands[:10]]
    urgent = [r for r in results if r.urgent]
    if urgent:
        lines += ["", f"급한 응답 (C16, 담당자에게 넘길 것) {len(urgent)}건"]
        lines += [f"- {r.customer_code or '고객 모름'} ({r.customer_type or '유형 모름'}): \"{_cell(r.text, 60)}\""
                  for r in urgent[:10]]

    index = review_index(need, sample)
    rev = {v: k for k, v in index.items()}

    def table(ids: list[str], with_reason: bool) -> list[str]:
        head = ["번호", "유형", "글", "코드", "인용"] + (["사유"] if with_reason else [])
        rows = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
        for i in ids:
            r = by[i]
            cells = [rev[i], r.customer_type or "모름", _cell(r.text), ", ".join(r.code_ids) or NO_CAUSE,
                     _cell(" / ".join(h.quote for h in r.codes if h.quote), 40)]
            if with_reason:
                cells.append(_cell("; ".join(r.reasons), 40))
            rows.append("| " + " | ".join(cells) + " |")
        return rows

    if need:
        lines += ["", f"확인이 필요한 글 {len(need)}건"] + table(need, True)
    if sample:
        lines += ["", f"무작위 확인 {len(sample)}건 (원인 코드 정확도를 잼)"] + table(sample, False)
    lines += ["", "고칠 것이 있으면 번호와 코드를 넣고 승인하세요:",
              "  axagent put <run_id> cause_overrides --value '{\"3\": \"C05\", \"7\": [\"C10\", \"C11\"], \"9\": \"없음\"}'",
              "다시 분류하려면 reject에 의견을 적으세요. 의견은 다음 분류 지시에 붙습니다."]
    return "\n".join(lines)


def _pct(x: float | None) -> str:
    return "해당 없음" if x is None else f"{x * 100:.0f}%"
