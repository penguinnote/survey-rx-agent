"""사례 품질 지표 (8부 화면 5). 성과판 '사례 품질' 카드. 숫자는 사례 조사 산출물에서 코드가 센다."""

from __future__ import annotations

from typing import Any

from axagent.cases import links as lk
from axagent.cases import market as mk


def quality(cases: dict | None, recovery_backtest: dict | None = None) -> dict[str, Any] | None:
    if not cases or not cases.get("groups"):
        return None
    market = cases.get("market") or {}
    checked = [c for m in market.values() for c in (m.get("links") or {}).values()]
    opened = [c for c in checked if c.get("state") == lk.OPEN]
    inv = [m for m in market.values()]
    two = [m for m in inv if len(((m.get("line") or {}).get("source_ids")) or []) >= 2]
    reviewed = [m for m in inv if m.get("review")]
    passed = [m for m in reviewed if (m["review"].get("verdict") or "").strip() == "통과"]
    rel = [c["relevance"] for m in inv for c in m.get("cases") or [] if c.get("relevance")]
    out = {"virtual": bool(cases.get("virtual")), "groups": len(inv),
           "link_open": (len(opened), len(checked)), "two_sources": (len(two), len(inv)),
           "review_pass": (len(passed), len(reviewed)), "mean_relevance": (sum(rel) / len(rel)) if rel else None,
           "weak": sum(1 for m in inv if m.get("status") == mk.WEAK),
           "failed": sum(1 for m in inv if m.get("status") == mk.FAILED)}
    if recovery_backtest:
        out["hold"] = recovery_backtest.get("hold")
    return out


def rows(q: dict) -> list[dict[str, str]]:
    def frac(t):
        a, b = t
        return f"{a}/{b} ({a / b * 100:.0f}%)" if b else "—"

    r = [{"지표": "링크 열림 비율", "값": frac(q["link_open"])},
         {"지표": "근거 2건 이상 비율(묶음)", "값": frac(q["two_sources"])},
         {"지표": "검토 통과율", "값": frac(q["review_pass"])},
         {"지표": "평균 관련도(1~5)", "값": "—" if q["mean_relevance"] is None else f"{q['mean_relevance']:.1f}"},
         {"지표": "근거 부족 묶음 수", "값": str(q["weak"])},
         {"지표": "조사 실패 묶음 수", "값": str(q["failed"])}]
    if q.get("hold") is not None:
        r.append({"지표": "회사 안 사례 기간 밖 유지(Olist 백테스트)", "값": q["hold"]})
    return r
