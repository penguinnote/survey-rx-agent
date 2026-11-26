"""세부 업종 자동 분류 (11/23 24부, 사람 승인 없음).

순서: 매핑된 고객 표에 업종이나 섹터 열이 있으면 그 값을 다른 이름으로 맞춰 쓴다 → 없으면 AI가 영업 메모와 주문 품목을 보고 세부
업종, 확신도, 근거 한 줄을 정한다 → 가상 모델 경로에서는 sectors.csv 다른 이름 낱말로 정하고 '가상 분류'로 표시한다.
확신도가 '분류 확인 필요 확신도'보다 낮으면 '분류 확인 필요'로 표시하되 막지 않는다. 사람은 분야 화면과 거래처 상세에서 언제든
고친다(누가 언제 무엇을 바꿨는지 남기고 지수를 다시 계산).

상호(거래처 이름): 이 프로젝트는 상호를 가명 ID로 바꿔 모델에 보내지 않는다. 그래서 기본은 상호를 보내지 않고 영업 메모(가린 글)와
주문 품목만 보낸다. 회사가 동의하면 실행 설정 sector_names_to_model=true로 상호도 보낸다(24부 결정, 보고서에 일치율 비교).
"""

from __future__ import annotations

import time
from typing import Any, Callable

from pydantic import BaseModel

from axagent.sectors import NEEDS_CHECK, VIRTUAL_TAG, SectorBook, norm

COLUMN_HEADERS = ("업종", "세부업종", "세부 업종", "섹터", "업태", "분야", "industry", "sector", "segment", "category", "업종구분")
BATCH = 25


class IndustryItem(BaseModel):
    code: str
    industry: str
    confidence: float                    # 0~1
    basis: str                           # 근거 한 줄(입력 글에 있는 낱말로)


class IndustryBatch(BaseModel):
    items: list[IndustryItem]


SYS = ("너는 B2B 거래처 분류 도우미다. 거래처마다 영업 메모와 주문 품목을 보고 아래 세부 업종 목록 중 하나를 고른다. 목록에 없는 "
       "이름을 만들지 않는다. confidence는 0~1, basis는 판단에 쓴 낱말이 든 짧은 한 줄(입력 글에 있는 말로). 근거가 약하면 "
       "confidence를 낮게 준다. 모든 거래처에 하나씩 낸다(code는 입력 그대로).")


def header_hits(columns: list[str]) -> list[str]:
    wants = {norm(h) for h in COLUMN_HEADERS}
    return [c for c in columns if norm(c) in wants]


def from_column(raw_rows: list[dict[str, Any]], code_col: str, col: str, book: SectorBook) -> dict[str, dict[str, Any]]:
    """원본 고객 표의 업종(섹터) 열 값을 다른 이름으로 맞춘다. 못 맞춘 값은 '분류 확인 필요'(업종 없음)."""
    out = {}
    for r in raw_rows:
        code = str(r.get(code_col) or "").strip()
        if not code:
            continue
        val = str(r.get(col) or "").strip()
        ind = book.match(val)
        out[code] = {"industry": ind.name if ind else "", "sector": ind.sector if ind else "", "confidence": 1.0 if ind else 0.0,
                     "basis": f"'{col}' 열 값 '{val}'", "source": "열", "needs_check": ind is None}
    return out


PERSONAL_TYPE = "개인 고객"                   # 개인 고객 업종(사용 상황)은 거래처 분류 후보가 아님


def virtual(accounts: list[dict[str, Any]], book: SectorBook, low: float) -> dict[str, dict[str, Any]]:
    """가상 모델 경로: 다른 이름 낱말 수로 정한다. 낱말이 없으면 그 고객 유형에 대응하는 첫 업종(확신 낮음)."""
    out = {}
    for a in accounts:
        types = {a.get("customer_type")} if a.get("customer_type") else None
        text = " ".join([a.get("name") or "", a.get("memos") or "", a.get("items") or ""])
        hits = [h for h in book.keyword_hits(text, types=types) if h[0].customer_type != PERSONAL_TYPE]
        if hits:
            ind, n = hits[0]
            conf = min(0.9, 0.5 + 0.1 * n)
            basis = f"낱말 {', '.join(x for x in ind.aliases if norm(x) in norm(text))[:40]}"
        else:
            cand = ([i for i in book.industries if types and i.customer_type in types]
                    or [i for i in book.industries if i.customer_type != PERSONAL_TYPE])
            ind, conf, basis = cand[0], 0.3, "낱말 없음(고객 유형의 첫 업종)"
        out[a["code"]] = {"industry": ind.name, "sector": ind.sector, "confidence": round(conf, 2), "basis": basis,
                          "source": VIRTUAL_TAG, "needs_check": conf < low}
    return out


def ai(accounts: list[dict[str, Any]], book: SectorBook, ask: Callable[[str, str], IndustryBatch], low: float,
       *, names: bool = False) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """AI 분류. ask(system, user) → IndustryBatch. 목록 밖 업종이나 빠진 거래처는 가상 분류로 채우고 '분류 확인 필요'."""
    out, notes = {}, []
    cats = "\n".join(f"- {i.name} (섹터 {i.sector}{', 고객 유형 ' + i.customer_type if i.customer_type else ''}): {i.description}"
                     for i in book.industries)
    for k in range(0, len(accounts), BATCH):
        part = accounts[k:k + BATCH]
        lines = []
        for a in part:
            bits = [f"코드 {a['code']}", f"고객 유형 {a.get('customer_type') or '모름'}"]
            if names and a.get("name"):
                bits.append(f"이름 {a['name']}")
            if a.get("memos"):
                bits.append(f"영업 메모 {a['memos'][:300]}")
            if a.get("items"):
                bits.append(f"주문 품목 {a['items'][:120]}")
            lines.append(" / ".join(bits))
        try:
            res = ask(SYS, f"세부 업종 목록\n{cats}\n\n거래처\n" + "\n".join(lines))
        except Exception as e:  # noqa: BLE001 — 그 묶음만 가상 분류로
            notes.append(f"AI 분류 실패({type(e).__name__}): 거래처 {len(part)}곳은 가상 분류")
            out.update(virtual(part, book, low))
            continue
        got = {it.code: it for it in res.items}
        for a in part:
            it = got.get(a["code"])
            ind = book.industry(it.industry) if it else None
            types = {a.get("customer_type")} if a.get("customer_type") else None
            if ind and types and ind.customer_type and ind.customer_type not in types:
                ind = None                                      # 고객 유형과 섹터가 맞지 않으면 믿지 않음
            if ind and ind.customer_type == PERSONAL_TYPE:
                ind = None                                      # 거래처를 개인 고객 사용 상황 업종으로 두지 않음
            if not ind:
                v = virtual([a], book, low)[a["code"]]
                v.update(needs_check=True, basis=("AI 답이 목록 밖이거나 고객 유형과 맞지 않음 · " + v["basis"]))
                out[a["code"]] = v
                continue
            conf = max(0.0, min(1.0, float(it.confidence)))
            out[a["code"]] = {"industry": ind.name, "sector": ind.sector, "confidence": round(conf, 2),
                              "basis": (it.basis or "")[:80], "source": "AI", "needs_check": conf < low}
    return out, notes


def apply_overrides(assign: dict[str, dict[str, Any]], overrides: dict[str, dict[str, Any]], book: SectorBook) -> dict[str, dict[str, Any]]:
    """사람이 고친 분류를 덮는다(고친 사람과 시각은 overrides에)."""
    out = {k: dict(v) for k, v in assign.items()}
    for code, o in (overrides or {}).items():
        ind = book.industry(o.get("industry"))
        if not ind:
            continue
        out[code] = {**out.get(code, {}), "industry": ind.name, "sector": ind.sector, "confidence": 1.0,
                     "basis": f"사람이 고침({o.get('by', '')}, {o.get('at', '')})", "source": "사람", "needs_check": False}
    return out


def override_entry(code: str, before: dict[str, Any] | None, industry: str, by: str) -> dict[str, Any]:
    return {"code": code, "industry": industry, "before": (before or {}).get("industry", ""), "by": by,
            "at": time.strftime("%Y-%m-%d %H:%M")}
