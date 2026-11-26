"""M15 평가 코드 정답 데이터 v2 (2026-11-20). v1(scoring_m15.py, 고정)에 11/20에 더한 항목을 손계산 값으로 더한다.
v1 파일은 바꾸지 않는다. 이 파일도 고정한다.

더한 것
- 에이전트 판단(관찰 유지가 아닌 결정을 내린 거래처): H1, H2, H5에 심음 → 숨은 문제 평가 대상 안에서 3곳, 정답 H1, H2
  → 정밀도 2/3, 재현율 2/3. 같은 수(3곳)의 비교 기준: 설문 만족도 낮은 순 H5, H4, H3 → 1/3, 무작위 기대값 1.29/3
- 설문 만족도 순으로 볼 수 없는 정답: 정답 H1, H2, H4 중 진단 회차 무응답 H2 → 1/3. 사각지대 점수 상위 3곳(H1, H2, H3)이
  H2를 잡음 → 1/1. 에이전트 판단도 H2를 잡음
- 상위 3개 적중은 후보가 4개 이상인 원인 코드만(C12, 후보 4개). AI [A16, A17, A14]에 A15 없음 → 0/1,
  규칙 기반 [A14, A15, A16] → 1/1, 무작위 기대값 3/9 = 0.33/1. 후보 3개 이하인 C10, C11, C07 3건은 뺌
"""

from __future__ import annotations

import copy

from scoring_m15 import GOLD_INPUT as V1_INPUT

SCORING_M15_V2_VERSION = "v2 (2026-11-20)"
GOLD_INPUT = copy.deepcopy(V1_INPUT)
for a in GOLD_INPUT["accounts"]:
    a["agent_pick"] = a["code"] in ("H1", "H2", "H5")

EXPECTED = {
    "agent": {"k": 3, "picked": ["H1", "H2", "H5"], "precision": (2, 3), "recall": (2, 3),
              "설문 만족도 낮은 순": {"picked": ["H5", "H4", "H3"], "precision": (1, 3)}, "무작위": {"precision": (1.29, 3)}},
    "unranked_positives": {"codes": ["H2"], "rate": (1, 3), "blind_caught": ["H2"], "agent_caught": ["H2"]},
    "top3_meaningful": {"AI": (0, 1), "규칙 기반": (1, 1), "무작위": (0.33, 1), "excluded": 3},
}
