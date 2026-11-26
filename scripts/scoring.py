"""심어 둔 정답과 채점 규칙. 11/19에 v1로 고정했다.

이 파일은 바꾸지 않는다. 결과를 본 뒤 채점을 바꿔야 하면 v1 함수는 그대로 두고 v2 함수를 따로 만든 뒤,
두 점수를 함께 남기고 따로 보고한다. tests/test_scoring_frozen.py가 이 파일의 지문을 확인한다.

M11은 고정 전에 한 번 바뀌었다(사례 찾기를 요약 열쇠말 하나에서 열쇠말 목록으로). 바뀌기 전 규칙은 score_m11_v0으로
남겨 두고 run_m11이 두 점수를 함께 적는다.
"""

from __future__ import annotations

SCORING_VERSION = "v1 (2026-11-19 고정)"

# --------------------------------------------------------------------------- M8 오케스트레이터

# 심어 둔 정답. 문제 거래처 10곳과 정답 원인 코드. 나머지 20곳은 문제없음
M8_GOLD = {
    # 매출이 떨어지고 글이나 메모로도 보이는 곳
    "K-03": "C10", "K-05": "C12", "K-08": "C11", "B-02": "C08", "B-05": "C07", "B-11": "C14",
    # 매출은 아직 그대로이고 무응답이나 글로만 보이는 곳 (사각지대)
    "K-07": "C12", "K-12": "C16", "B-04": "C09", "B-09": "C15",
}
M8_HIDDEN = {"K-07", "K-12", "B-04", "B-09"}
# 문제없는 곳 중 가벼운 불만 글 하나만 있는 곳. 매출도 괜찮고 다른 신호도 없어 관찰 유지를 받을 수 있어야 한다
M8_MILD = {"K-16", "B-16", "B-17"}


def score_m8_v1(cands: dict, finals: list[dict]) -> dict:
    """심어 둔 정답으로 잰다."""
    by = {f["target"]: f for f in finals if f["kind"] == "거래처"}
    known = cands.get("known") or {}
    blind_pool = set(cands.get("top") or []) | set(cands.get("random") or [])
    routes = {}
    for c in M8_GOLD:
        if c in known:
            routes[c] = "코드 처방" if known[c].get("cause") else "확인된 문제(원인 갈림, 오케스트레이터)"
        elif c in blind_pool:
            routes[c] = "사각지대 후보"
        else:
            routes[c] = "빠짐"
    pool = blind_pool | set(known)
    problems = set(M8_GOLD)
    in_pool = sorted(problems & pool)
    non_watch = [c for c in in_pool if c in by and by[c]["proposed_action"] not in (None, "관찰 유지")]
    non_watch_final = [c for c in in_pool if c in by and (by[c]["action"] not in (None, "관찰 유지")
                                                          or by[c]["status"] == "보류")]
    fine_pool = sorted(pool - problems)
    fine_watch = [c for c in fine_pool if c in by and by[c]["action"] == "관찰 유지"]
    confirms = [f for f in by.values() if f["action"] == "처방 확정"]
    right = [f["target"] for f in confirms if M8_GOLD.get(f["target"]) in (f.get("cause_codes") or [])]
    hidden = sorted(M8_HIDDEN & pool)
    mild = sorted(M8_MILD & pool)
    return {
        "scoring_version": SCORING_VERSION,
        "routes": routes,
        "mild_in_candidates": mild, "mild_watch": [c for c in mild if c in by and by[c]["action"] == "관찰 유지"],
        "problems_in_candidates": f"{len(in_pool)}/10", "problems_in_candidates_list": in_pool,
        "hidden_in_candidates": f"{len(hidden)}/4", "hidden_in_candidates_list": hidden,
        "problems_not_watch_proposed": f"{len(non_watch)}/{len(in_pool)}",
        "problems_not_watch_final": f"{len(non_watch_final)}/{len(in_pool)}",
        "problems_watched": sorted(set(in_pool) - set(non_watch)),
        "fine_in_candidates": len(fine_pool), "fine_watch": f"{len(fine_watch)}/{len(fine_pool)}",
        "confirm_cause_right": f"{len(right)}/{len(confirms)}",
        "confirm_wrong": [(f["target"], f.get("cause_codes"), M8_GOLD.get(f["target"])) for f in confirms
                          if f["target"] not in right],
        "investigated": sorted(f["target"] for f in by.values() if f.get("investigated")),
    }


# --------------------------------------------------------------------------- M11 지식 추출

# 사례를 찾을 때 쓰는 열쇠말. 요약, 인용, 결과 설명 중 하나에 들어 있으면 찾은 것으로 본다
GOLD_KEYWORDS = {"S-101": ["S-101", "발주 주기"], "S-102": ["S-102", "대형 인화"], "B-201": ["B-201", "하객"],
                 "S-103": ["S-103", "기계", "멈춤", "수리 기사"], "B-202": ["B-202", "직통", "답변 지연", "답이 늦"],
                 "필름 값": ["필름 값", "필름 가격", "쿠폰"]}

# 정답: (요약 열쇠말, 원인 코드, 액션 ID, 결과, 기대 상태)
GOLD_CASES = [
    ("S-101", "C10", "A11", "성공", "포함"),          # 발주 주기 조정
    ("S-102", "C12", "A16", "실패", "포함"),          # 대형 인화 상품 (상권 맞춤 출력 상품)
    ("B-201", "C07", "A08", "성공", "평가 기간 제외"),  # 2026-03 사례 → 빠져야 함
    ("S-103", "C11", "A13", "성공", "포함"),          # 수리 정기화 (기기 수리 우선 처리에 가까움)
    ("B-202", "C14", "A19", "성공", "기본 제외"),      # 날짜 없음 + 결과 있음 (문서 날짜도 없음)
    ("필름 값", "C03", "A03", "모름", "포함"),
]


def _find_v1(cases: list, key: str) -> list:
    words = GOLD_KEYWORDS.get(key, [key])
    return [it for it in cases if any(w in it.data.get("summary", "") + it.quote + it.data.get("result_detail", "")
                                      for w in words)]


def _find_v0(cases: list, key: str) -> list:
    """고정 전 규칙. 요약 열쇠말 하나만 본다(필름 값만 '필름'으로)."""
    return [it for it in cases if key in (it.data.get("summary", "") + it.quote + it.data.get("result_detail", ""))
            or (key == "필름 값" and "필름" in it.data.get("summary", "") + it.quote)]


def _score_m11(cases: list, find) -> dict:
    rows, found, cause_ok, action_ok, status_ok = [], 0, 0, 0, 0
    expected = [g for g in GOLD_CASES if g[4] != "평가 기간 제외"]
    for key, cause, action, result, status in GOLD_CASES:
        hits = find(cases, key)
        it = hits[0] if hits else None
        row = {"key": key, "gold": [cause, action, result, status], "found": bool(it)}
        if it:
            row.update(cause=it.data["cause_codes"], action=it.data["action_ids"], new_action=it.data["new_action"],
                       result=it.data["result"], status=it.status, quote_ok=it.quote_ok, date=it.date)
        if status == "평가 기간 제외":
            row["ok"] = it is None
            status_ok += it is None
        elif it:
            found += 1
            cause_ok += cause in it.data["cause_codes"]
            action_ok += action in it.data["action_ids"]
            status_ok += it.status == status
        rows.append(row)
    return {"case_recall": f"{found}/{len(expected)}", "cause_accuracy": f"{cause_ok}/{found}",
            "action_accuracy": f"{action_ok}/{found}", "status_correct": f"{status_ok}/{len(GOLD_CASES)}",
            "found": found, "rows": rows}


def score_m11_v1(cases: list) -> dict:
    return {"scoring_version": SCORING_VERSION, **_score_m11(cases, _find_v1)}


def score_m11_v0(cases: list) -> dict:
    """바뀌기 전 점수. v1과 함께 따로 보고한다."""
    return {"scoring_version": "v0 (고정 전, 열쇠말 하나)", **_score_m11(cases, _find_v0)}
