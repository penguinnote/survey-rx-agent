"""시험은 운영자의 .env(호출 상한, 분당 한도 등)와 떨어져 기본값으로 돈다.

axagent.config가 불러올 때 .env를 읽으므로, 먼저 불러온 뒤 실행 상한과 한도 값만 지운다. 11/20 .env에 AX_MAX_CALLS=300,
AX_RPM, AX_TPM을 넣자 기본값을 보는 시험이 깨졌다. 본선 노트북의 .env 값과 관계없이 같은 결과가 나오게 한다.
11/24 본선 당일 .env에 AX_LLM_PROVIDER=openai를 넣자 단계 모델 기본값 시험이 깨졌다. 시험은 늘 가상 공급자(기본값)로 돌아
실제 모델을 부를 길이 없게, 공급자와 모델 이름도 지운다.
"""

import os

import axagent.config  # noqa: F401  .env를 먼저 읽게 한다

for _key in ("AX_MAX_CALLS", "AX_MAX_COST_USD", "AX_RPM", "AX_TPM", "AX_MAX_CONCURRENCY", "AX_LLM_PROVIDER", "AX_LLM_MODEL",
             "AX_STEP_MODEL", "AX_AGENT_PROVIDER", "AX_PRICE", "AX_NO_REASONING_MODELS"):
    os.environ.pop(_key, None)
# 결정 기록은 시험 전용 파일에(작업본 data/decisions.sqlite를 건드리지 않음)
os.environ["AX_DECISIONS_DB"] = os.path.join(os.path.dirname(__file__), "_decisions.sqlite")
