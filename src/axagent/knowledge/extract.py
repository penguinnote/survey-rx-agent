"""지식 추출 줄인 판 (M11). [LLM 한 번 호출] + [코드] + [사람]

본선 당일 회사 문서(HWP 포함)를 처음 받는 단계다. 문서 본문과 매핑에서 '쓰지 않음'으로 둔 문서 속 표를 절 단위로 나누고,
조각마다 처방 사례, 회사 설문 문항, 문체 예시 후보를 뽑는다.

학습 기간 자료만 쓴다 (S15)
- 조각 날짜: 조각 안의 날짜 중 가장 늦은 것. 평가 시작일 이후면 그 조각은 뺀다.
- 날짜가 없는 조각은 문서 날짜로 보충한다. 문서 날짜는 표지, 제목, 머리말의 작성일(문서 앞부분)이나 파일 이름의 날짜.
  문서 날짜가 평가 시작일 이후면 그 문서의 날짜 없는 조각은 모두 뺀다. 문서 날짜도 없을 때만 '기간 확인 필요'로 넣는다.
- 결과가 적힌 사례는 항목 날짜, 조각 날짜, 문서 날짜가 모두 없으면 기본으로 뺀다('기본 제외'). 평가 기간 결과가
  학습에 새는 가장 쉬운 길이라서다. 확인 카드에서 사람이 넣을 수 있다. 설문 문항과 문체 예시 후보는 넣고 표시만 한다.
- 회차가 하나뿐이면(사례 분리) 결과가 적힌 사례의 20%(설정값 표)를 이 단계에서 평가용으로 떼어 낸다(D5).
  떼어 낸 사례는 사례집(cases)에 넣지 않아 M8, M9의 사례집 검색에 나오지 않는다.

코드가 검사하는 것
- 인용이 조각 원문(가린 글)에 그대로 있는지. 없으면 그 조각을 한 번 다시 묻고, 그래도 없으면 '확인 필요'.
- 원인 코드는 코드북에, 액션 ID는 액션 목록에 있는지. 목록에 없는 처방은 '새 액션 후보'로만 남긴다(액션 목록 표는 그대로).
- 원문 위치는 파일, 절 제목, 글자 위치로 붙인다. hwp5txt로 읽은 문서는 쪽 번호가 없다.

결과는 조각 글의 해시로 저장해 다시 실행해도 같은 조각은 LLM을 부르지 않는다. 조각들은 동시에 부른다.
문체 예시 후보는 지금은 저장만 하고, 문체 검사기로 거르는 것은 M10에서 붙인다.
"""

from __future__ import annotations

import hashlib
import math
import random
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from pydantic import BaseModel

from axagent.boundary.quoting import quote
from axagent.coding.cause import quote_in
from axagent.llm import LLMError
from axagent.llm.budget import DOC_CHUNK_CHARS, run_parallel

INCLUDED, PERIOD_CHECK, CHECK, DEFAULT_OUT, EVAL_OUT, HUMAN_OUT = (
    "포함", "기간 확인 필요", "확인 필요", "기본 제외", "평가 기간 제외", "사람이 제외")
CASE, QUESTION, STYLE = "사례", "문항", "문체"
RESULTS = ("성공", "실패", "모름")
MIN_CHUNK_CHARS = 30


# --------------------------------------------------------------------------- 문서와 조각


@dataclass
class Chunk:
    id: str                       # D1-C2
    file: str
    no: int
    heading: str
    offset: int                   # 문서 안 글자 위치
    text: str                     # 원문 (가리기 전)
    masked: str = ""              # 모델에 보낸 글
    date: date | None = None
    date_source: str = ""         # 조각 날짜 | 문서 날짜 | 없음
    period: str = INCLUDED        # 포함 | 평가 기간 제외 | 기간 확인 필요

    @property
    def hash(self) -> str:
        return hashlib.sha256(self.masked.encode("utf-8")).hexdigest()[:16]


_HEADING = re.compile(r"^\s*(\d{1,2}[.)]\s|\d{1,2}\.\d{1,2}\s|[①-⑳]|[■□○●◆▶◎※]|제\s*\d+\s*[장절]|\[[^\]]{1,30}\]|#{1,4}\s)")


def is_heading(line: str) -> bool:
    s = line.strip()
    return bool(s) and len(s) <= 60 and bool(_HEADING.match(s))


def sections_of(text: str) -> list[tuple[str, int, str]]:
    """제목 줄에서 절을 나눈다. (제목, 글자 위치, 글)."""
    out: list[tuple[str, int, str]] = []
    pos, heading, start, buf = 0, "", 0, []
    for line in text.splitlines(keepends=True):
        if is_heading(line) and buf:
            out.append((heading, start, "".join(buf)))
            heading, start, buf = line.strip(), pos, [line]
        else:
            if not buf:
                start = pos
                if is_heading(line):
                    heading = line.strip()
            buf.append(line)
        pos += len(line)
    if buf:
        out.append((heading, start, "".join(buf)))
    return [x for x in out if x[2].strip()]


def split_chunks(file: str, text: str, doc_no: int, limit: int = DOC_CHUNK_CHARS,
                 period_of: Callable[[str], str] | None = None) -> list[Chunk]:
    """절을 limit 글자 안에서 이어 붙여 조각을 만든다. period_of를 주면 기간(포함, 평가 기간 등)이 같은 절끼리만 잇는다.
    학습 기간 절과 평가 기간 절이 한 조각에 섞여 학습 기간 자료까지 빠지는 일을 막기 위해서다.
    한 절이 limit보다 길면 줄 단위로 자른다."""
    pieces: list[tuple[str, int, str]] = []
    for head, off, body in sections_of(text):
        if len(body) <= limit:
            pieces.append((head, off, body))
            continue
        part, part_off = "", off
        for ln in body.splitlines(keepends=True):
            if part and len(part) + len(ln) > limit:
                pieces.append((head, part_off, part))
                part_off += len(part)
                part = ""
            part += ln
        if part.strip():
            pieces.append((head, part_off, part))
    chunks: list[tuple[str, int, str]] = []
    cur_head, cur_off, cur, cur_period = "", 0, "", None
    for head, off, body in pieces:
        period = period_of(body) if period_of else None
        if cur and (len(cur) + len(body) > limit or period != cur_period):
            chunks.append((cur_head, cur_off, cur))
            cur = ""
        if not cur:
            cur_head, cur_off, cur_period = head, off, period
        cur += body
    if cur.strip():
        chunks.append((cur_head, cur_off, cur))
    # 제목 한 줄뿐인 조각('영업 사례집')은 뽑을 것이 없어 버린다
    chunks = [c for c in chunks if len(c[2].strip()) >= MIN_CHUNK_CHARS]
    return [Chunk(id=f"D{doc_no}-C{i}", file=file, no=i, heading=h, offset=o, text=t)
            for i, (h, o, t) in enumerate(chunks, start=1)]


def period_of_text(text: str, doc_day: date | None, eval_start: date | None) -> str:
    """절이나 조각의 기간. 안의 날짜 중 가장 늦은 것, 없으면 문서 날짜로 본다."""
    if eval_start is None:
        return INCLUDED
    ds = dates_in(text)
    d = max(ds) if ds else doc_day
    if d is None:
        return PERIOD_CHECK
    return EVAL_OUT if d >= eval_start else INCLUDED


def table_text(columns: list[str], rows: list[list[str]], title: str) -> str:
    """매핑에서 쓰지 않은 문서 속 표를 '열: 값' 줄로 바꾼다."""
    out = [f"[표 {title}]"]
    for r in rows:
        cells = [f"{c}: {v}" for c, v in zip(columns, r) if str(v).strip()]
        if cells:
            out.append(" | ".join(cells))
    return "\n".join(out)


# --------------------------------------------------------------------------- 날짜

_FULL = re.compile(r"(20\d{2})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})\s*일?")
_COMPACT = re.compile(r"(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)")
_YM = re.compile(r"(20\d{2})\s*[-./년]\s*(\d{1,2})\s*월?(?![\d.-]*\d)")
_LABEL = re.compile(r"(작성일|작성 일자|작성일자|일자|날짜|보고일|기준일|작성)\s*[:：]?\s*")


def _mk(y: str, m: str, d: str = "1") -> date | None:
    try:
        return date(int(y), int(m), int(d))
    except ValueError:
        return None


def dates_in(text: str) -> list[date]:
    out: list[date] = []
    taken: list[tuple[int, int]] = []
    for pat in (_FULL, _COMPACT):
        for m in pat.finditer(text):
            if (d := _mk(*m.groups())):
                out.append(d)
                taken.append(m.span())
    for m in _YM.finditer(text):
        if any(a <= m.start() < b for a, b in taken):
            continue
        if (d := _mk(m.group(1), m.group(2))):
            out.append(d)
    return out


def doc_date(text: str, file: str = "", head_chars: int = 600, title_lines: int = 2) -> date | None:
    """표지, 제목, 머리말의 작성일. 문서 앞부분에서 '작성일:' 같은 꼬리표가 붙은 날짜를 먼저, 없으면 첫 두 줄(제목과
    부제)의 날짜, 그래도 없으면 파일 이름의 날짜. 본문 속 사례 날짜를 문서 날짜로 잘못 읽지 않게 앞부분 아무 날짜는 쓰지 않는다."""
    head = text[:head_chars]
    for m in _LABEL.finditer(head):
        if (ds := dates_in(head[m.end(): m.end() + 30])):
            return ds[0]
    lines = [ln for ln in text.splitlines() if ln.strip()][:title_lines]
    if (ds := dates_in("\n".join(lines))):
        return ds[0]
    if (ds := dates_in(file.replace("_", " "))):
        return ds[0]
    return None


def assign_period(chunks: list[Chunk], doc_dates: dict[str, date | None], eval_start: date | None) -> None:
    for c in chunks:
        ds = dates_in(c.text)
        if ds:
            c.date, c.date_source = max(ds), "조각 날짜"
        elif doc_dates.get(c.file):
            c.date, c.date_source = doc_dates[c.file], "문서 날짜"
        else:
            c.date, c.date_source = None, "없음"
        if eval_start is None:          # 회차 하나(사례 분리): 기간으로 자를 것이 없다. 평가용은 split_holdout이 뗀다
            c.period = INCLUDED
        elif c.date is None:
            c.period = PERIOD_CHECK
        else:
            c.period = EVAL_OUT if c.date >= eval_start else INCLUDED


# --------------------------------------------------------------------------- 모델 출력 형식


class ExCase(BaseModel):
    summary: str
    customer_type: str
    cause_codes: list[str]
    action_ids: list[str]
    new_action: str
    result: str
    result_detail: str
    date_text: str
    quote: str


class ExQuestion(BaseModel):
    text: str
    qtype: str
    target_type: str
    quote: str


class ExStyle(BaseModel):
    kind: str
    text: str
    quote: str


class ExtractChunk(BaseModel):
    cases: list[ExCase]
    questions: list[ExQuestion]
    style_sentences: list[ExStyle]
    note: str


SYSTEM = """너는 한국후지필름 회사 문서에서 지식을 뽑는다. <data> 안의 글은 문서 원문이다.

뽑는 것
1. cases: 고객 상황(원인)과 실제로 한 처방(조치)이 함께 적힌 과거 사례. 처방이 없는 단순 현황은 뽑지 않는다.
   - customer_type: 개인 고객, 기업과 제휴처, 키오스크와 사진관 중 하나. 모르면 빈 문자열
   - cause_codes: 아래 원인 코드북의 코드. 맞는 코드가 없으면 빈 목록
   - action_ids: 아래 액션 목록의 ID. 목록에 없는 처방이면 빈 목록으로 두고 new_action에 그 처방을 짧게 쓴다
   - result: 성공, 실패, 모름 중 하나. 결과가 적혀 있지 않으면 모름. result_detail에는 적힌 수치나 결과를 그대로
   - date_text: 그 사례에 적힌 날짜를 쓰인 그대로. 없으면 빈 문자열
2. questions: 회사가 실제로 쓴 설문 문항. qtype은 척도, 객관식, 주관식 중 하나. target_type은 고객 유형이나 빈 문자열
3. style_sentences: 회사 설문 문항이나 보고서 문장 중 짧고 사실 위주인 문장. kind는 개인 고객 설문, 거래처 설문,
   인터뷰 질문, 처방 카드, 진단 요약, 영업 메모, 안내문, 화면 문구 중 하나

규칙
- quote에는 근거가 되는 부분을 원문에서 글자 그대로 복사한다. 고치거나 줄이지 않는다. 80자 이내
- 원문에 없는 내용을 지어내지 않는다. 없으면 빈 목록
- note는 이 조각의 특이 사항 한 줄. 없으면 빈 문자열

원인 코드북
{codebook}

액션 목록
{actions}
"""


def system_prompt(codebook: Iterable[Any], actions: Iterable[Any]) -> str:
    book = "\n".join(f"- {c.code_id} {c.name}" for c in codebook)
    acts = "\n".join(f"- {a.action_id} {a.name} (원인 {', '.join(a.cause_codes) or '-'})" for a in actions)
    return SYSTEM.format(codebook=book, actions=acts)


def user_prompt(c: Chunk, retry_note: str = "") -> str:
    head = f"문서 {c.file}, 절 '{c.heading or '제목 없음'}'"
    return (retry_note + "\n" if retry_note else "") + head + "\n" + quote(c.masked, c.id, "문서")


# --------------------------------------------------------------------------- 검사와 항목


class KnowledgeItem(BaseModel):
    id: str
    kind: str                         # 사례 | 문항 | 문체
    data: dict
    quote: str
    quote_ok: bool
    source: dict                      # file, chunk, heading, offset
    date: str | None = None
    date_source: str = ""             # 항목 날짜 | 조각 날짜 | 문서 날짜 | 없음
    status: str = INCLUDED
    flags: list[str] = []
    holdout: bool = False             # 사례 분리에서 평가용으로 떼어 낸 사례


def _normalize_type(v: str) -> str | None:
    from axagent.ingest.mapping import normalize_customer_type

    try:
        return normalize_customer_type(v)
    except ValueError:
        return None


def items_from_chunk(c: Chunk, out: ExtractChunk, *, codebook: set[str], action_ids: set[str],
                     eval_start: date | None, start_no: int) -> list[KnowledgeItem]:
    items: list[KnowledgeItem] = []
    src = {"file": c.file, "chunk": c.id, "heading": c.heading, "offset": c.offset}
    n = start_no

    def item_date(text: str) -> tuple[str | None, str]:
        ds = dates_in(text or "")
        if ds:
            return max(ds).isoformat(), "항목 날짜"
        return (c.date.isoformat() if c.date else None), c.date_source

    for x in out.cases:
        flags: list[str] = []
        codes = [k for k in x.cause_codes if k in codebook]
        if len(codes) < len(x.cause_codes):
            flags.append(f"코드북에 없는 원인 코드를 뺌: {', '.join(k for k in x.cause_codes if k not in codebook)}")
        acts = [a for a in x.action_ids if a in action_ids]
        new_action = x.new_action.strip()
        if len(acts) < len(x.action_ids):
            unknown = [a for a in x.action_ids if a not in action_ids]
            new_action = new_action or ", ".join(unknown)
            flags.append(f"액션 목록에 없는 ID를 뺌: {', '.join(unknown)}")
        if new_action and not acts:
            flags.append("새 액션 후보")
        result = x.result if x.result in RESULTS else "모름"
        d, dsrc = item_date(x.date_text)
        ok = quote_in(x.quote, c.masked)
        n += 1
        items.append(KnowledgeItem(
            id=f"K-{n:03d}", kind=CASE, quote=x.quote.strip() if ok else "", quote_ok=ok, source=src, date=d,
            date_source=dsrc, flags=flags,
            data={"summary": x.summary.strip(), "customer_type": _normalize_type(x.customer_type),
                  "cause_codes": codes, "action_ids": acts, "new_action": new_action, "result": result,
                  "result_detail": x.result_detail.strip()}))
    for x in out.questions:
        ok = quote_in(x.quote, c.masked)
        n += 1
        d, dsrc = item_date("")
        items.append(KnowledgeItem(
            id=f"K-{n:03d}", kind=QUESTION, quote=x.quote.strip() if ok else "", quote_ok=ok, source=src, date=d,
            date_source=dsrc,
            data={"text": x.text.strip(), "qtype": x.qtype if x.qtype in ("척도", "객관식", "주관식") else "",
                  "target_type": _normalize_type(x.target_type)}))
    for x in out.style_sentences:
        ok = quote_in(x.quote, c.masked)
        n += 1
        d, dsrc = item_date("")
        items.append(KnowledgeItem(
            id=f"K-{n:03d}", kind=STYLE, quote=x.quote.strip() if ok else "", quote_ok=ok, source=src, date=d,
            date_source=dsrc, data={"kind": x.kind.strip(), "text": x.text.strip()}))
    for it in items:
        set_status(it, eval_start)
    return items


def set_status(it: KnowledgeItem, eval_start: date | None) -> None:
    """항목 상태. 평가 기간이면 빼고, 날짜가 없으면 결과가 적힌 사례만 기본으로 빼고 나머지는 표시만 한다."""
    d = date.fromisoformat(it.date) if it.date else None
    if eval_start is None:              # 회차 하나: 기간 문제 없음
        it.status = INCLUDED if it.quote_ok else CHECK
    elif d is not None and d >= eval_start:
        it.status = EVAL_OUT
    elif d is None and it.kind == CASE and it.data.get("result") in ("성공", "실패"):
        it.status = DEFAULT_OUT
        it.flags.append("결과가 적힌 사례인데 날짜도 문서 날짜도 없어 기본으로 뺌 (평가 기간 결과가 새지 않게)")
    elif d is None:
        it.status = PERIOD_CHECK
    elif not it.quote_ok:
        it.status = CHECK
    else:
        it.status = INCLUDED
    if not it.quote_ok and "인용이 원문에 없음" not in it.flags:
        it.flags.append("인용이 원문에 없음")


# --------------------------------------------------------------------------- 실행


@dataclass
class ExtractResult:
    items: list[KnowledgeItem]
    chunks: list[Chunk]
    raw: dict[str, dict]              # 조각 해시 → 모델 답 (다시 실행할 때 씀)
    stats: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def extract(chunks: list[Chunk], *, call: Callable[[str, str], ExtractChunk], system: str, codebook: set[str],
            action_ids: set[str], eval_start: date | None, cached: dict[str, dict] | None = None,
            max_workers: int = 4, feedback: str | None = None) -> ExtractResult:
    """학습 기간에 들 수 있는 조각만 부른다. 평가 기간 조각은 부르지 않는다. 저장된 답이 있으면 다시 부르지 않는다.
    반려 의견(feedback)이 있으면 저장된 답을 쓰지 않고 의견을 붙여 다시 뽑는다."""
    cached = {} if feedback else dict(cached or {})
    note = f"검토 의견(반영할 것): {feedback}" if feedback else ""
    todo = [c for c in chunks if c.period != EVAL_OUT and c.hash not in cached]
    stats = Counter()

    def one(c: Chunk) -> ExtractChunk:
        out = call(system, user_prompt(c, note))
        bad = [x for x in [*out.cases, *out.questions, *out.style_sentences] if not quote_in(x.quote, c.masked)]
        if bad:
            stats["retried_chunks"] += 1
            out = call(system, user_prompt(c, "다시 묻는 조각이다. 지난 답의 인용이 원문에 없었다. 인용은 원문에서 글자 그대로 복사한다."))
        return out

    raw = dict(cached)
    for c, out in zip(todo, run_parallel(one, todo, max_workers)):
        if isinstance(out, LLMError):
            stats["failed_chunks"] += 1
            continue
        if isinstance(out, Exception):
            raise out
        raw[c.hash] = out.model_dump()
        stats["called_chunks"] += 1
    items: list[KnowledgeItem] = []
    for c in chunks:
        if c.period == EVAL_OUT or c.hash not in raw:
            continue
        items += items_from_chunk(c, ExtractChunk.model_validate(raw[c.hash]), codebook=codebook,
                                  action_ids=action_ids, eval_start=eval_start, start_no=len(items))
    items, merged = merge_exact(items)
    stats["merged_items"] = merged
    stats["chunks"] = len(chunks)
    stats["eval_chunks"] = sum(c.period == EVAL_OUT for c in chunks)
    stats["reused_chunks"] = sum(1 for c in chunks if c.period != EVAL_OUT and c.hash in cached)
    return ExtractResult(items, chunks, raw, dict(stats))


def _norm_value(v: Any) -> Any:
    if isinstance(v, str):
        return " ".join(v.split())
    if isinstance(v, list):
        return [_norm_value(x) for x in v]
    if isinstance(v, dict):
        return {k: _norm_value(x) for k, x in sorted(v.items())}
    return v


def merge_exact(items: list[KnowledgeItem]) -> tuple[list[KnowledgeItem], int]:
    """여러 문서의 같은 문구에서 겹쳐 뽑힌 항목을 합친다(11/21 다). 종류, 내용, 인용, 날짜, 상태가 모두 같은 것(띄어쓰기만 정리)만
    합치고, 합친 출처는 source['also']에 남긴다. 숫자만 다른 항목은 합치지 않고 서로를 표시해 사람이 보게 한다."""
    import json

    def key(it: KnowledgeItem) -> str:
        return json.dumps([it.kind, _norm_value(it.data), " ".join(it.quote.split()), it.date, it.status],
                          ensure_ascii=False, sort_keys=True)

    seen: dict[str, KnowledgeItem] = {}
    out: list[KnowledgeItem] = []
    merged = 0
    for it in items:
        k = key(it)
        if k in seen:
            first = seen[k]
            first.source.setdefault("also", []).append({x: it.source.get(x) for x in ("file", "chunk", "heading")})
            merged += 1
            continue
        seen[k] = it
        out.append(it)
    for it in out:
        if it.source.get("also"):
            it.flags.append(f"같은 내용이 {len(it.source['also']) + 1}곳에서 뽑혀 하나로 합침(완전히 같은 것만): "
                            + ", ".join(str(a.get("file")) for a in it.source["also"]))
    skeleton: dict[str, list[KnowledgeItem]] = defaultdict(list)
    for it in out:
        skeleton[re.sub(r"\d+(?:[.,]\d+)*", "#", key(it))].append(it)
    for group in skeleton.values():
        if len(group) > 1:
            for it in group:
                others = [x.id for x in group if x is not it]
                it.flags.append(f"숫자만 다른 항목이 있음(합치지 않음): {', '.join(others)}")
    return out, merged


def split_holdout(items: list[KnowledgeItem], share: float, seed: str) -> None:
    """사례 분리(회차 하나): 결과가 적힌 포함 사례의 share를 평가용으로 떼어 낸다(D5)."""
    pool = [it for it in items if it.kind == CASE and it.status == INCLUDED and it.data.get("result") in ("성공", "실패")]
    k = math.floor(len(pool) * share + 0.5)
    for it in random.Random(seed).sample(pool, min(k, len(pool))):
        it.holdout = True
        it.flags.append("사례 분리: 평가용으로 떼어 냄(D5). 사례집 검색에 나오지 않음")


def apply_overrides(items: list[KnowledgeItem], overrides: dict[str, str]) -> list[str]:
    """사람이 고친 포함, 제외. 값은 '포함' 또는 '제외'. 평가 기간 항목은 넣을 수 없다."""
    by = {it.id: it for it in items}
    errors = []
    for k, v in (overrides or {}).items():
        it = by.get(k)
        if it is None:
            errors.append(f"없는 항목 {k}")
            continue
        if v == "포함":
            if it.status == EVAL_OUT:
                errors.append(f"{k}: 평가 기간 자료라 넣을 수 없음")
                continue
            it.status = INCLUDED
            it.flags.append("사람이 넣음")
        elif v == "제외":
            it.status = HUMAN_OUT
            it.flags.append("사람이 뺌")
        else:
            errors.append(f"{k}: '포함'이나 '제외'만 쓸 수 있음")
    return errors


def library(items: list[KnowledgeItem], actions: Iterable[Any]) -> dict:
    """사례집. 학습용 사례(평가용으로 뗀 것 제외)와 원인 코드별 기본 템플릿 액션."""
    usable = (INCLUDED, PERIOD_CHECK)
    cases = [{"id": it.id, **it.data, "quote": it.quote, "source": it.source, "date": it.date, "status": it.status}
             for it in items if it.kind == CASE and it.status in usable and not it.holdout]
    holdout = [{"id": it.id, **it.data, "quote": it.quote, "source": it.source, "date": it.date}
               for it in items if it.kind == CASE and it.holdout]
    templates: dict[str, list[str]] = defaultdict(list)
    for a in actions:
        if a.is_default_template:
            for c in a.cause_codes:
                templates[c].append(a.action_id)
    by_code: dict[str, list[str]] = defaultdict(list)
    for c in cases:
        for code in c["cause_codes"]:
            by_code[code].append(c["id"])
    return {"cases": cases, "holdout": holdout, "by_cause": dict(by_code), "default_templates": dict(templates),
            "questions": [{"id": it.id, **it.data, "quote": it.quote, "source": it.source, "status": it.status}
                          for it in items if it.kind == QUESTION and it.status in usable + (CHECK,)],
            "style_candidates": [{"id": it.id, **it.data, "quote": it.quote, "source": it.source, "status": it.status}
                                 for it in items if it.kind == STYLE and it.status in usable + (CHECK,)],
            "new_actions": [{"id": it.id, "new_action": it.data["new_action"], "cause_codes": it.data["cause_codes"]}
                            for it in items if it.kind == CASE and it.data.get("new_action")
                            and it.status in usable]}
