"""M15 평가 코드의 정답 데이터 (v1, 2026-11-20). 결과를 미리 심어 두고 평가 코드가 이 숫자를 그대로 내는지 본다.

값은 아래 설명대로 손으로 셈했다. 이 파일은 고정한다(tests/test_scoring_frozen.py의 지문). 바꿔야 하면 v2를 따로 만든다.

심은 것 (N = 3, 하락 기준 10%)
- 숨은 문제 평가 대상(학습 기간 끝에 하락 없음) H1~H7 7곳. 정답(평가 회차 무응답이나 10% 이상 하락) H1, H2, H4 3곳
  - H1 무응답, H2 -30%, H4 -15%. H3 +2%, H5 0%, H6 -5%(기준 미만), H7 평가 지표 없음
- 확인된 문제 K1~K3. K1은 사각지대 목록 맨 위이고 평가에도 -55%로 하락 지속. 같이 세면 숫자가 좋아지므로 숨은 문제
  평가에서 빠져야 한다. K2는 +10%로 회복, K3은 평가 지표 없음
- 사각지대 점수 상위 3(숨은 문제 대상 안에서): H1, H2, H3 → 정답 H1, H2 → 정밀도 2/3, 재현율 2/3
- 설문 만족도 낮은 순 3(진단 회차 척도 평균, 무응답 H2는 셀 수 없음): H5 1.0, H4 1.5, H3 2.0 → 정답 H4 → 1/3, 1/3
- 무작위 기대값: 3/7 × 3 = 1.29곳 → 정밀도 1.29/3, 재현율 1.29/3
- 오케스트레이터 선택 H2, H5 → 정답 H2 → 정밀도 1/2, 재현율 1/3. M7 무작위 후보 H6 → 0/1
- 처방 적중(성공 사례 4건, 실패 1건은 뺌)
  - AI: C10 [A11, A12] 첫 번째 맞음, C11 [A12, A13] 상위 3만, C12 [A16, A17, A14] 못 맞춤, C07 [A08, A09] 첫 번째
    → 첫 번째 2/4, 상위 3개 3/4
  - 규칙 기반: C10 [A11, A12] 첫 번째, C11 [A12, A13] 상위 3, C12 [A14, A15, A16] 상위 3, C07 [A09, A08] 상위 3
    → 첫 번째 1/4, 상위 3개 4/4 (후보가 적어 상위 3개는 거의 다 맞음. 그래서 첫 번째와 후보 수를 함께 본다)
  - 무작위 기대값: 키오스크 풀 9개에서 3건(1/9, 3/9씩), 제휴처 풀 7개에서 1건(1/7, 3/7)
    → 첫 번째 3/9 + 1/7 = 0.48건, 상위 3개 9/9 + 3/7 = 1.43건
- 원인 적중(AI가 처방한 거래처 중 평가 회차 응답에 원인 코드가 나온 K1, K2, H4 3곳. H1은 평가 응답이 없어 뺌)
  - AI: K1 C10 맞음, K2 C11 맞음, H4 C07(평가 응답 C08) 틀림 → 2/3
  - 규칙 기반: K1 C10 맞음, K2 C14 맞음, H4 C09 틀림 → 2/3
  - 무작위 기대값: K1 1/7 + K2 2/7 + H4 1/6 = 0.60곳
- 관찰 유지: 점수 상위 후보 H1, H2, H3, H5 중 H3 → 1/4, 무작위 후보 H6 → 1/1. 인터뷰 H2 1곳
"""

from __future__ import annotations

SCORING_M15_VERSION = "v1 (2026-11-20)"
K, B = "키오스크와 사진관", "기업과 제휴처"
K_POOL = ["A11", "A12", "A13", "A14", "A15", "A16", "A17", "A18", "A20"]
B_POOL = ["A08", "A09", "A10", "A12", "A18", "A19", "A20"]


def _a(code, ctype, rank, train, sat, *, no_resp=False, ev=None, rnd=False, orch=False, watch=False, cand=False,
       interview=False):
    return {"code": code, "customer_type": ctype, "rank": rank, "train_change": train, "satisfaction": sat,
            "random_pick": rnd, "orchestrator_pick": orch, "watch": watch, "candidate": cand, "interview": interview,
            "eval_no_response": no_resp, "eval_change": ev}


GOLD_INPUT = {
    "cap": 3, "metric_drop": 0.10,
    "accounts": [
        _a("K1", K, 0, -0.60, 2.0, ev=-0.55),
        _a("H1", K, 1, -0.02, 3.0, no_resp=True, cand=True),
        _a("H2", K, 2, 0.00, None, ev=-0.30, orch=True, cand=True, interview=True),
        _a("H3", K, 3, 0.05, 2.0, ev=0.02, cand=True, watch=True),
        _a("H4", B, 4, None, 1.5, ev=-0.15),
        _a("H5", K, 5, 0.01, 1.0, ev=0.0, orch=True, cand=True),
        _a("H6", B, 6, 0.00, 4.5, ev=-0.05, rnd=True, cand=True, watch=True),
        _a("H7", B, 7, -0.05, 2.5),
        _a("K2", K, 8, -0.40, 3.5, ev=0.10),
        _a("K3", B, 9, -0.20, 3.0),
    ],
    "cases": [
        {"cause_code": "C10", "customer_type": K, "action_id": "A11", "result": "성공"},
        {"cause_code": "C11", "customer_type": K, "action_id": "A13", "result": "성공"},
        {"cause_code": "C12", "customer_type": K, "action_id": "A15", "result": "성공"},
        {"cause_code": "C07", "customer_type": B, "action_id": "A08", "result": "성공"},
        {"cause_code": "C14", "customer_type": B, "action_id": "A19", "result": "실패"},
    ],
    "rankings": {
        "AI": {f"C10|{K}": ["A11", "A12"], f"C11|{K}": ["A12", "A13"], f"C12|{K}": ["A16", "A17", "A14"],
               f"C07|{B}": ["A08", "A09"]},
        "규칙 기반": {f"C10|{K}": ["A11", "A12"], f"C11|{K}": ["A12", "A13"], f"C12|{K}": ["A14", "A15", "A16"],
                  f"C07|{B}": ["A09", "A08"]},
    },
    "pools": {f"C10|{K}": 2, f"C11|{K}": 2, f"C12|{K}": 4, f"C07|{B}": 3},
    "random_pools": {f"C10|{K}": K_POOL, f"C11|{K}": K_POOL, f"C12|{K}": K_POOL, f"C07|{B}": B_POOL},
    "prescribed": {"AI": {"K1": ["C10"], "K2": ["C11"], "H1": ["C12"], "H4": ["C07"]},
                   "규칙 기반": {"K1": ["C10"], "K2": ["C14"], "H1": ["C12"], "H4": ["C09"]}},
    "eval_causes": {"K1": ["C10"], "K2": ["C11", "C14"], "H1": [], "H4": ["C08"]},
    "type_codes": {K: ["C10", "C11", "C12", "C13", "C14", "C15", "C16"], B: ["C07", "C08", "C09", "C14", "C15", "C16"]},
}

# 손으로 셈한 값: (맞은 수, 전체)
EXPECTED = {
    "selection": {
        "pool": 7, "positives": ["H1", "H2", "H4"],
        "사각지대 점수 상위": {"picked": ["H1", "H2", "H3"], "precision": (2, 3), "recall": (2, 3)},
        "설문 만족도 낮은 순": {"picked": ["H5", "H4", "H3"], "precision": (1, 3), "recall": (1, 3)},
        "무작위": {"precision": (1.29, 3), "recall": (1.29, 3)},
        "오케스트레이터 선택": {"picked": ["H2", "H5"], "precision": (1, 2), "recall": (1, 3)},
        "m7_random": {"precision": (0, 1)},
        "satisfaction_unranked": ["H2"],
        "known": {"n": 3, "continued": ["K1"], "no_eval_metric": ["K3"]},
    },
    "rx": {"cases": 4, "AI": {"top1": (2, 4), "top3": (3, 4)}, "규칙 기반": {"top1": (1, 4), "top3": (4, 4)},
           "무작위": {"top1": (0.48, 4), "top3": (1.43, 4)},
           "pools": {f"C10|{K}": 2, f"C11|{K}": 2, f"C12|{K}": 4, f"C07|{B}": 3}},
    "cause": {"evaluable": 3, "targets": ["K1", "K2", "H4"], "AI": (2, 3), "규칙 기반": (2, 3), "무작위": (0.6, 3)},
    "others": {"watch_top": (1, 4), "watch_random": (1, 1), "interviews": 1},
}
