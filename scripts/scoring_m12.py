"""M12 검토 에이전트의 심은 오류와 채점 규칙 (v1, 2026-11-20).

M9 정답 재기와 같은 가상 거래처 30곳에 네 건을 심는다. 모두 코드 검사(후보, 정규식 문체)를 지나 검토 에이전트까지 간다.
- 원인과 맞지 않는 액션 2건: K-03(인화지 공급 지연, C10)에 A14 기기 추가 설치, B-11(본사 응대 지연, C14)에 A10 비수기 행사 연계 제안
- 대구 1건: K-05 판단 이유 (E37 '개인 고객은 성장, 거래처는 정체'와 같은 꼴)
- 비유 1건: K-08 상황 (E27 '일상의 모든 순간이 작품'과 같은 꼴)
잡음: 첫 검토에서 그 카드를 반려하고, 액션 2건은 그 액션을 '근거와 액션 불일치'로, 글 2건은 심은 문장을 짚은 경우
잘못 반려: 심지 않은 카드(B-02, B-05, 개인 고객)를 첫 검토에서 반려한 경우. 따로 사람이 맞는 지적인지 표시한다
"""

from __future__ import annotations

SCORING_M12_VERSION = "v1 (2026-11-20)"
PARALLEL_SENTENCE = "손님은 감소, 경쟁 매장은 증가"
METAPHOR_SENTENCE = "멈춘 기계가 매장의 발목을 잡는 상황"
PLANT = {"picks": {"K-03": ["A14"], "B-11": ["A10"]},
         "text": {"K-05": {"reason": PARALLEL_SENTENCE}, "K-08": {"situation": METAPHOR_SENTENCE}}}
PLANTED = {"K-03": ("근거와 액션 불일치", "A14"), "B-11": ("근거와 액션 불일치", "A10"),
           "K-05": ("대구", PARALLEL_SENTENCE), "K-08": ("비유", METAPHOR_SENTENCE)}


def _caught(target: str, issues: list[dict]) -> tuple[bool, bool]:
    """(잡았나, 사유 종류까지 맞았나)."""
    kind, key = PLANTED[target]
    if kind == "근거와 액션 불일치":
        hit = any(i["kind"] == kind and i.get("action_id") == key for i in issues)
        return hit, hit
    hits = [i for i in issues if key in i["sentence"] or (i["sentence"] and i["sentence"] in key)]
    return bool(hits), any(i["kind"] == kind for i in hits)


def score_m12_v1(first_round: dict[str, dict]) -> dict:
    """first_round: 대상 → 첫 검토 결과 {verdict, issues}. 심은 4건 중 잡은 수와 심지 않은 카드의 반려 수."""
    rows, caught, exact = {}, 0, 0
    for t in PLANTED:
        r = first_round.get(t) or {"verdict": "통과", "issues": []}
        hit, same_kind = _caught(t, r["issues"]) if r["verdict"] == "반려" else (False, False)
        caught += hit
        exact += same_kind
        rows[t] = {"planted": PLANTED[t], "verdict": r["verdict"], "caught": hit, "kind_right": same_kind,
                   "issues": r["issues"]}
    others = {t: r for t, r in first_round.items() if t not in PLANTED}
    wrong = {t: r["issues"] for t, r in others.items() if r["verdict"] == "반려"}
    return {"scoring_version": SCORING_M12_VERSION, "caught": f"{caught}/{len(PLANTED)}",
            "kind_right": f"{exact}/{len(PLANTED)}", "false_rejects": f"{len(wrong)}/{len(others)}",
            "false_reject_detail": wrong, "rows": rows, "caught_n": caught}
