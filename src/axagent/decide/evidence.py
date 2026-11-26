"""근거 ID 색인 (M8). 근거 ID가 무엇을 가리키는지, 누구의 자료인지, 학습 기간 자료인지 코드가 확인한다.

근거 ID 형식 (원본 표 ID와 행 번호로 만든다. 원본 표 ID는 '파일#표')
- R:<표>:<행>:<문항>  설문 응답
- M:<표>:<행>        영업 메모
- O:<표>:<행>        주문
- D:<표>:<행>        기기 기록
- I:<인터뷰 ID>       인터뷰 (M17에서 채움)

출처는 ID 앞 글자로 센다(D4). 설문 응답, 영업 메모, 주문, 기기 기록, 인터뷰.
화면에 보일 근거 원문은 가린 글이다. 주문과 기기 기록은 날짜와 수치로 적는다.
설문 응답은 종류를 나눈다(11/20): 선택지 코드표에 있는 문항의 답은 '고른 선택지'(선택지 문구를 보임), 고객이 직접 쓴 답은
'고객이 쓴 글'. 같은 응답에서 '기타'를 고르고 글을 쓰면 둘을 함께 적는다.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

# 이유 글에 섞인 근거 ID. 근거 ID는 evidence_ids로 따로 붙고 화면이 '근거 따라가기'로 보여 주므로 이유 글에서는 뺀다(11/22 16부:
# 프롬프트에 '이유에는 근거 ID를 다시 적지 않는다'가 있는데도 실제 실행 E·G·J에서 '설문(R:응답.csv#csv:6:Q9)과'처럼 섞임)
_ID_BODY = r"(?:[RMOD]:[^\s:,()]+:\d+(?::[A-Za-z0-9_-]+)?|I:I-[0-9a-f]{8})"
_ID_ANY = re.compile(rf"(?<![A-Za-z0-9]){_ID_BODY}")
_ID_PAREN = re.compile(rf"\s*\(\s*{_ID_BODY}(?:\s*(?:,|및|와|과|/)?\s*{_ID_BODY})*\s*(?:외|등)?\s*\)")


def evidence_ids_in(text: str) -> list[str]:
    """글 속 근거 ID(R:표:행:문항, M:표:행, O:표:행, D:표:행, I:인터뷰 ID)."""
    return _ID_ANY.findall(text or "")


def drop_evidence_ids(text: str) -> str:
    """이유 글에서 근거 ID를 뺀다. '설문(R:응답.csv#csv:6:Q9)과' → '설문과'. 괄호 안이 ID뿐이면 괄호째 뺀다."""
    if not text or ":" not in text:
        return text or ""
    s = _ID_PAREN.sub("", text)
    s = _ID_ANY.sub("", s)
    s = re.sub(r"\(\s*(?:외|등)?\s*\)", "", s)
    s = re.sub(r"\s+([,.)])", r"\1", s)
    s = re.sub(r"\(\s*,?\s*", "(", s)
    return re.sub(r"[ \t]{2,}", " ", s).strip()


SOURCE = {"R": "설문 응답", "M": "영업 메모", "O": "주문", "D": "기기 기록", "I": "인터뷰"}
CHOSEN, TYPED = "고른 선택지", "고객이 쓴 글"
TRAIN, EVAL = "학습", "평가"


@dataclass(frozen=True)
class EvidenceItem:
    id: str
    source: str                 # 설문 응답, 영업 메모, 주문, 기기 기록, 인터뷰
    customer_code: str | None
    customer_type: str | None
    period: str                 # 학습 | 평가
    text: str                   # 가린 글이나 날짜와 수치
    kind: str = ""              # 설문 응답이면 '고른 선택지' | '고객이 쓴 글' | ''(척도 숫자 등)


def round_label(r: Any) -> str:
    """'3' → '3회차', '2차'나 '2회차'는 그대로 (결함 시험 11/20: '2차회차'로 나왔다)."""
    s = str(r)
    return s if s.endswith(("차", "회")) else f"{s}회차"


def response_id(r: dict) -> str:
    return f"R:{r.get('_source')}:{r.get('_row')}:{r.get('question_id')}"


def row_id(prefix: str, r: dict) -> str:
    if prefix == "M" and r.get("evidence_id"):        # 33부: 다음 회차로 넘어온 새 소식 메모는 갱신 때 근거 ID(N-001)를 그대로
        return str(r["evidence_id"])
    return f"{prefix}:{r.get('_source')}:{r.get('_row')}"


class EvidenceIndex:
    def __init__(self) -> None:
        self.items: dict[str, EvidenceItem] = {}

    def add(self, item: EvidenceItem) -> None:
        # 같은 ID가 학습과 평가에 둘 다 있으면(있으면 안 됨) 평가 쪽을 남겨 학습 근거로 쓰지 못하게 한다
        old = self.items.get(item.id)
        if old is None or item.period == EVAL:
            self.items[item.id] = item

    def get(self, eid: str) -> EvidenceItem | None:
        return self.items.get(eid)

    @classmethod
    def build(cls, *, train: dict[str, list[dict]], eval: dict[str, list[dict]], customers: Iterable[dict] = (),
              device_links: Iterable[dict] = (), masker: Any = None, bank: Any = None) -> EvidenceIndex:
        """train/eval은 표 이름 → 행 목록. responses, sales_memos, orders, devices를 본다.
        bank(선택지 코드표, ChoiceBank)가 있으면 그 문항의 답은 고른 선택지로 적는다."""
        from axagent.coding.cause import is_codable
        from axagent.ingest.mapping import normalize_customer_type

        mask = masker.mask_text if masker is not None else (lambda s: s)
        types: dict[str, str] = {}
        for c in customers:
            try:
                t = normalize_customer_type(c.get("customer_type"))
            except ValueError:
                t = None
            if c.get("customer_code") and t:
                types[str(c["customer_code"])] = t
        link = {str(r["device_id"]): str(r["customer_code"]) for r in device_links
                if r.get("device_id") and r.get("customer_code")}

        def ctype(r: dict, code: str | None) -> str | None:
            t = r.get("customer_type")
            if t:
                try:
                    return normalize_customer_type(t)
                except ValueError:
                    return None
            return types.get(code or "")

        idx = cls()
        for period, tables in ((TRAIN, train), (EVAL, eval)):
            for r in tables.get("responses") or []:
                code = r.get("customer_code")
                head = f"{round_label(r.get('round'))} {r.get('question_id')}"
                ans = str(r.get("answer") or "")
                if bank and r.get("question_id") in bank:
                    chosen, typed = bank.read(r.get("question_id"), ans)
                    text = f"{head}: [{CHOSEN}] {' / '.join(chosen) or '없음'}"
                    if typed:
                        text += f" · [{TYPED}] {mask(typed)}"
                    kind = CHOSEN
                else:
                    text, kind = f"{head}: {mask(ans)}", TYPED if is_codable(ans) else ""
                idx.add(EvidenceItem(response_id(r), SOURCE["R"], code, ctype(r, code), period, text, kind))
            for m in tables.get("sales_memos") or []:
                code = m.get("customer_code")
                idx.add(EvidenceItem(row_id("M", m), SOURCE["M"], code, ctype(m, code), period,
                                     f"{m.get('memo_date') or '날짜 없음'} {mask(str(m.get('content') or ''))}"))
            for o in tables.get("orders") or []:
                code = o.get("customer_code")
                val = "; ".join(f"{k} {o[k]}" for k in ("quantity", "amount") if o.get(k) not in (None, ""))
                idx.add(EvidenceItem(row_id("O", o), SOURCE["O"], code, ctype(o, code), period,
                                     f"{o.get('order_date')} {o.get('item') or ''} {val}".replace("  ", " ")))
            for d in tables.get("devices") or []:
                code = d.get("customer_code") or link.get(str(d.get("device_id")))
                idx.add(EvidenceItem(row_id("D", d), SOURCE["D"], code, ctype(d, code), period,
                                     f"{d.get('period')} 기기 {d.get('device_id')} 출력 {d.get('prints')}매"))
        return idx

    def add_interviews(self, entries: Iterable[dict]) -> None:
        for e in entries:
            self.add(EvidenceItem(f"I:{e.get('id')}", SOURCE["I"], e.get("customer_code"), e.get("customer_type"),
                                  str(e.get("period") or TRAIN), str(e.get("quote") or "")))

    def check(self, eid: str, *, code: str | None = None, segment: str | None = None) -> str | None:
        """문제가 없으면 None, 있으면 이유. code는 거래처 결정, segment는 세그먼트 결정의 대상."""
        it = self.items.get(eid)
        if it is None:
            return f"{eid}: 없는 근거 ID"
        if it.period != TRAIN:
            return f"{eid}: 평가 기간 자료라 근거로 쓸 수 없음"
        if code is not None and str(it.customer_code) != str(code):
            return f"{eid}: {code}의 자료가 아님"
        if segment is not None and it.customer_type != segment:
            return f"{eid}: {segment} 세그먼트의 자료가 아님"
        return None

    def sources(self, ids: Iterable[str]) -> list[str]:
        return sorted({self.items[i].source for i in ids if i in self.items})
