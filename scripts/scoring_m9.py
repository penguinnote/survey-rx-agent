"""M9 처방 조합의 정답과 채점 규칙 (v1, 2026-11-19).

scripts/scoring.py(M8, M11)는 고정해 두었으므로 M9는 이 파일에 따로 둔다. 결과를 본 뒤 바꿔야 하면
v1은 그대로 두고 v2를 더해 두 점수를 함께 보고한다.

정답은 M8 정답 재기의 매출이 떨어진 문제 거래처 6곳(코드 처방)에 심은 글에서 가장 직접 맞는 액션이다.
'맞음'은 고른 액션 중 하나라도 best에 들면 맞은 것으로 센다.
"""

from __future__ import annotations

SCORING_M9_VERSION = "v1 (2026-11-19)"

# 거래처 → (정답 원인 코드, 가장 맞는 액션들, 심은 글)
M9_GOLD = {
    "K-03": ("C10", {"A11"}, "인화지 주문하면 열흘 넘게 걸려요 / 인화지 재고가 또 떨어졌어요"),
    "K-05": ("C12", {"A16", "A17"}, "근처에 셀프 사진관이 생겨서 손님이 줄었어요"),
    "K-08": ("C11", {"A13"}, "기계가 자주 멈춰요 수리도 늦고"),
    "B-02": ("C08", {"A10"}, "올해 예식이 많이 줄었어요"),
    "B-05": ("C07", {"A08", "A09"}, "하객이 많으면 필름이 모자라요"),
    "B-11": ("C14", {"A19"}, "문의하면 답이 늦어요"),
}


def score_m9_v1(plans: dict[str, list[dict]]) -> dict:
    """plans: 추천 이름(AI, 규칙, 무작위) → 처방 기록 목록. 추천마다 정답 액션을 맞힌 거래처 수."""
    out = {"scoring_version": SCORING_M9_VERSION}
    for plan, rx in plans.items():
        by: dict[str, list[str]] = {}
        for p in rx:
            by.setdefault(p["target"], []).append(p["action_id"])
        rows = {t: {"picked": by.get(t, []), "best": sorted(best), "hit": bool(set(by.get(t, [])) & best)}
                for t, (_, best, _) in M9_GOLD.items()}
        out[plan] = {"hit": f"{sum(r['hit'] for r in rows.values())}/{len(M9_GOLD)}", "rows": rows}
    return out
