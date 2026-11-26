"""개인 고객 나누기 (11/23 24부).

- 사용 상황: 설문 자유응답에서 AI가 사용 상황 코드(occasion_codebook.csv)를 붙인다. 원인 코딩과 같이 인용이 원문에 글자 그대로
  있어야 쓰고(인용 확인), 사람 확인은 원인 코딩 승인에 붙여 한 번에 한다. 가상 모델 경로에서는 다른 이름 낱말로 정한다('가상 분류').
- 구매 단계: 구매 기록이 있으면 코드가 처음 구매, 꾸준히 구매, 재구매 끊김으로 나눈다(기준값은 thresholds.csv).
- 연령대·성별 열은 묶음 통계로만 보인다. 한 사람을 겨냥하거나 그 값만으로 정하는 처방에는 쓰지 않는다.
- 처방 묶음: 원인 × 사용 상황 × 구매 단계. '대조군 최소 대상 수'보다 작은 묶음은 원인 × 사용 상황, 그다음 원인으로 합친다.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from typing import Any, Callable

from pydantic import BaseModel

from axagent.sectors import VIRTUAL_TAG, SectorBook, norm

FIRST, STEADY, LAPSED, OCCASIONAL = "처음 구매", "꾸준히 구매", "재구매 끊김", "가끔 구매"
UNKNOWN = "모름"


class OccasionItem(BaseModel):
    item_id: str
    code: str                            # 상황 코드(O01 등) 또는 빈 글(해당 없음)
    quote: str                           # 판단에 쓴 원문 구절 그대로


class OccasionBatch(BaseModel):
    items: list[OccasionItem]


SYS = ("너는 설문 응답 분류 도우미다. 개인 고객의 자유응답마다 사진을 찍고 인화하는 사용 상황 코드를 하나 고른다. 글에 상황이 "
       "드러나지 않으면 code를 빈 글로 둔다. quote에는 판단에 쓴 원문 구절을 글자 그대로 옮긴다(바꾸거나 줄이지 않음). "
       "모든 응답에 하나씩 낸다(item_id는 입력 그대로).")
BATCH = 25


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFC", s or ""))


def quote_ok(quote: str, text: str) -> bool:
    q = _squash(quote)
    return bool(q) and q in _squash(text)


def virtual_occasions(items: list[dict[str, Any]], book: SectorBook) -> list[dict[str, Any]]:
    out = []
    for it in items:
        t = norm(it["text"])
        hits = sorted(((o, sum(1 for a in o.aliases if norm(a) and norm(a) in t)) for o in book.occasions), key=lambda x: -x[1])
        o, n = hits[0] if hits else (None, 0)
        word = next((a for a in (o.aliases if o else []) if norm(a) in t), "")
        out.append({"item_id": it["item_id"], "customer_code": it["customer_code"], "code": o.code if n else "",
                    "name": o.name if n else "", "quote": word, "quote_ok": bool(n), "source": VIRTUAL_TAG})
    return out


def ai_occasions(items: list[dict[str, Any]], book: SectorBook, ask: Callable[[str, str], OccasionBatch]) -> tuple[list[dict], list[str]]:
    cats = "\n".join(f"- {o.code} {o.name}: {o.definition} (예: {'; '.join(o.examples[:2])})" for o in book.occasions)
    out, notes = [], []
    for k in range(0, len(items), BATCH):
        part = items[k:k + BATCH]
        try:
            res = ask(SYS, f"사용 상황 코드\n{cats}\n\n응답\n" + "\n".join(f"{it['item_id']}: {it['text']}" for it in part))
        except Exception as e:  # noqa: BLE001
            notes.append(f"사용 상황 AI 분류 실패({type(e).__name__}): 응답 {len(part)}개는 가상 분류")
            out += virtual_occasions(part, book)
            continue
        got = {x.item_id: x for x in res.items}
        for it in part:
            x = got.get(it["item_id"])
            o = book.occasion(x.code) if x and x.code else None
            ok = bool(o) and quote_ok(x.quote, it["text"])
            out.append({"item_id": it["item_id"], "customer_code": it["customer_code"], "code": o.code if ok else "",
                        "name": o.name if ok else "", "quote": (x.quote if x else "")[:80], "quote_ok": ok, "source": "AI",
                        "dropped": bool(o) and not ok})
    return out, notes


def main_occasion(coded: list[dict[str, Any]]) -> dict[str, str]:
    """사람마다 가장 많이 나온 상황(같으면 코드 순)."""
    by: dict[str, Counter] = defaultdict(Counter)
    for c in coded:
        if c.get("code"):
            by[c["customer_code"]][c["code"]] += 1
    return {p: sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] for p, cnt in by.items()}


def purchase_stage(order_months: list[str], last_month: str, *, first_months: int, steady_months: int,
                   lapse_months: int) -> str:
    """월별 구매 기록(구매가 있는 달 목록)으로 구매 단계."""
    if not order_months:
        return UNKNOWN
    ms = sorted(set(order_months))

    def back(m: str, k: int) -> str:
        y, mm = int(m[:4]), int(m[5:7]) - k
        while mm <= 0:
            y, mm = y - 1, mm + 12
        return f"{y:04d}-{mm:02d}"

    if ms[0] > back(last_month, first_months):
        return FIRST
    if len(ms) >= 2 and ms[-1] <= back(last_month, lapse_months):
        return LAPSED
    recent = [m for m in ms if m > back(last_month, 6)]
    return STEADY if len(recent) >= steady_months else OCCASIONAL


def merge_groups(groups: dict[tuple[str, str, str], list[str]], min_n: int) -> list[dict[str, Any]]:
    """(원인, 상황, 단계) 묶음 중 min_n보다 작은 것은 (원인, 상황)으로, 그래도 작으면 (원인)으로 합친다."""
    out: list[dict[str, Any]] = []
    rest2: dict[tuple[str, str], list[str]] = defaultdict(list)
    for (cause, occ, stage), people in sorted(groups.items()):
        if len(people) >= min_n:
            out.append({"cause": cause, "occasion": occ, "stage": stage, "people": sorted(people), "level": "원인 × 상황 × 단계"})
        else:
            rest2[(cause, occ)] += people
    rest1: dict[str, list[str]] = defaultdict(list)
    for (cause, occ), people in sorted(rest2.items()):
        if len(people) >= min_n:
            out.append({"cause": cause, "occasion": occ, "stage": "", "people": sorted(people), "level": "원인 × 상황"})
        else:
            rest1[cause] += people
    for cause, people in sorted(rest1.items()):
        out.append({"cause": cause, "occasion": "", "stage": "", "people": sorted(people), "level": "원인",
                    "small": len(people) < min_n})
    return out


def group_stats(people: list[dict[str, Any]], fields: tuple[str, ...] = ("age_group", "gender")) -> dict[str, dict[str, int]]:
    """연령대·성별 묶음 통계(사람 수만). 처방 대상을 고르는 데 쓰지 않는다."""
    out: dict[str, dict[str, int]] = {}
    for f in fields:
        c = Counter(str(p.get(f)) for p in people if p.get(f) not in (None, ""))
        if c:
            out[f] = dict(sorted(c.items()))
    return out
