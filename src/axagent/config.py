"""환경 변수에서 설정을 읽는다. 공급자 전환은 AX_LLM_PROVIDER 한 줄로 한다."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # dotenv 없이도 동작
    pass

DEFAULT_MODELS = {
    # 현장에서 허용된 모델명이 다르면 AX_LLM_MODEL로 덮어쓴다.
    "openai": "gpt-5-mini",
    "anthropic": "claude-opus-5-5",
    "fake": "fake-1",
}


# 단계별 추론 강도 기본값. 매핑과 원인 코딩은 정해진 틀에 맞추는 일이라 낮게, 처방 조합과 검토는 판단이 필요해 중간
DEFAULT_STEP_EFFORT = {
    "map": "low",
    "cause_coding": "low",
    "knowledge": "low",
    "orchestrate": "medium",
    "prescribe": "medium",
    "card": "low",
    "review": "medium",
    "questionnaire": "low",
    "interview": "minimal",       # 실시간 대화. 11/20 시험: minimal 턴당 평균 2.9초, low는 8.5초 (기준 8초)
    "actionplan": "low",
    "update_agent": "medium",     # 32부
    # 본선 지시문 C-추가3: 조사 모드 단계(거래처 단계와 이름을 따로 둠)
    "study_coding": "low", "study_brand": "low", "study_question": "low", "study_report": "low",
    "study_message": "low", "study_idea": "low", "study_plan": "low", "study_review": "medium",
}
EFFORTS = {"minimal", "low", "medium", "high"}

# 단계별 모델 기본값 (OpenAI일 때만). 검토는 쓰는 모델(gpt-5-mini)과 다른 큰 모델로 한다. 11/20 결정.
# 큰 모델이 오류나 시간 초과로 실패하면 기본 모델로 한 번 넘어가고 기록에 표시한다(검토 단계)
# 설문 문항과 안내문은 고객이 직접 읽는 글 (11/20). 안내문은 mini가 근거와 반대 사실을 쓴 일로 gpt-5
DEFAULT_STEP_MODEL_OPENAI = {"review": "gpt-5", "questionnaire": "gpt-5", "actionplan": "gpt-5",
                             "update_agent": "gpt-5"}   # 32부: 갱신 에이전트는 대상이 적어 큰 모델
# 본선 지시문 C-추가3(11/24): 조사 모드 단계별 모델. 거래처 단계 모델은 바꾸지 않는다(시연 고정본 응답 캐시 때문).
# 주관식 묶기와 브랜드 후보는 gpt-6.1-terra(11/24 m6 점검 12초, 적중 98%), 쓰는 단계는 gpt-6.2-sol(11/24 m6 점검 통과),
# 다른 모델 검토는 쓴 모델과 다른 gpt-6.1-sol. AX_STEP_MODEL로 덮어쓸 수 있다(같은 방식)
STUDY_STEP_MODEL_OPENAI = {"study_coding": "gpt-6.1-terra", "study_brand": "gpt-6.1-terra",
                           "study_question": "gpt-6.2-sol", "study_report": "gpt-6.2-sol", "study_message": "gpt-6.2-sol",
                           "study_idea": "gpt-6.2-sol", "study_plan": "gpt-6.2-sol", "study_review": "gpt-6.1-sol"}
STUDY_FALLBACK_MODEL = "gpt-6.1-sol"      # 2장 점검이 실패하면 쓰는 단계를 이 모델로
DEFAULT_STEP_MODEL_OPENAI.update(STUDY_STEP_MODEL_OPENAI)
# 단계별 최대 출력 토큰. 호출 전 비용 예측(입력 + 최대 출력)에 쓰이고 요청에도 그대로 보낸다. 없으면 AX_MAX_OUTPUT_TOKENS
# 결함 시험(11/20 실제 모델): 설문 쓰기(gpt-5)가 기본 16000토큰으로 호출당 최대 0.16달러로 셈해져, 실제로는 0.02달러인
# 호출을 상한 0.30달러 안에서 막았다. 잰 출력의 두 배쯤으로 둔다(설문 쓰기 최대 2,900토큰, 안내문 1,000토큰 안쪽)
DEFAULT_STEP_MAX_OUTPUT = {"review": 12000, "questionnaire": 6000, "actionplan": 4000,
                           "study_coding": 12000, "study_brand": 3000, "study_question": 3000, "study_report": 4000,
                           "study_message": 3000, "study_idea": 4000, "study_plan": 3000, "study_review": 4000}


def parse_step_map(raw: str | None) -> dict[str, str]:
    """'map=low, prescribe=medium' 꼴을 dict로. 값이 none이나 빈 값이면 그 단계는 보내지 않음(None)."""
    out: dict[str, str] = {}
    for part in (raw or "").split(","):
        if "=" not in part:
            continue
        k, v = (x.strip() for x in part.split("=", 1))
        if k:
            out[k] = v
    return out


def _int_or_none(name: str) -> int | None:
    raw = os.getenv(name)
    return int(raw) if raw and raw.strip() else None


def _flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    provider: str = field(default_factory=lambda: os.getenv("AX_LLM_PROVIDER", "fake").strip().lower())
    model: str | None = field(default_factory=lambda: os.getenv("AX_LLM_MODEL") or None)
    db_path: Path = field(default_factory=lambda: Path(os.getenv("AX_DB_PATH", "data/runs/axagent.sqlite")))
    cache_enabled: bool = field(default_factory=lambda: _flag("AX_LLM_CACHE", True))
    openai_base_url: str | None = field(default_factory=lambda: os.getenv("OPENAI_BASE_URL") or None)
    # Claude가 안전 분류기로 거절할 때 서버가 다른 모델로 넘겨 주는 옵션 (beta).
    # 실제 호출로 확인하기 전까지 기본은 끔
    anthropic_fallbacks: bool = field(default_factory=lambda: _flag("AX_ANTHROPIC_FALLBACKS", False))
    max_output_tokens: int = field(default_factory=lambda: int(os.getenv("AX_MAX_OUTPUT_TOKENS", "16000")))

    # 단계별 모델과 추론 강도. 예: AX_STEP_MODEL="prescribe=gpt-5", AX_STEP_EFFORT="map=minimal,review=high"
    # 추론 강도를 받지 않는 모델(현장 모델이 그럴 수 있음)이면 AX_REASONING=0으로 아예 보내지 않는다
    step_models: dict[str, str] = field(default_factory=lambda: parse_step_map(os.getenv("AX_STEP_MODEL")))
    # 예: AX_STEP_MAX_OUTPUT="review=8000,knowledge=8000"
    step_max_output: dict[str, int] = field(default_factory=lambda: {
        **DEFAULT_STEP_MAX_OUTPUT, **{k: int(v) for k, v in parse_step_map(os.getenv("AX_STEP_MAX_OUTPUT")).items() if v}})
    step_efforts: dict[str, str] = field(
        default_factory=lambda: {**DEFAULT_STEP_EFFORT, **parse_step_map(os.getenv("AX_STEP_EFFORT"))})
    reasoning_enabled: bool = field(default_factory=lambda: _flag("AX_REASONING", True))

    # 429와 5xx는 SDK가 Retry-After를 지키며 다시 보낸다. 그 횟수
    http_retries: int = field(default_factory=lambda: int(os.getenv("AX_HTTP_RETRIES", "3")))
    # 호출 하나의 응답 대기 상한(초). 비우면 SDK 기본(읽기 600초). 재시도마다 다시 기다리므로 최악은 (재시도+1) × 이 값
    http_timeout: float | None = field(default_factory=lambda: float(os.getenv("AX_HTTP_TIMEOUT")) if os.getenv("AX_HTTP_TIMEOUT") else None)
    # 크레딧 부족(insufficient_quota)이면 재시도하지 않고 실제 호출을 모두 멈춤 (11/22 밤 비용 규칙). 기본은 끔
    stop_on_quota: bool = field(default_factory=lambda: _flag("AX_STOP_ON_QUOTA", False))
    # 계정 한도(분당 요청 수, 분당 토큰 수). 모르면 비워 두고 동시 실행 수만 쓴다
    rpm_limit: int | None = field(default_factory=lambda: _int_or_none("AX_RPM"))
    tpm_limit: int | None = field(default_factory=lambda: _int_or_none("AX_TPM"))
    max_concurrency: int = field(default_factory=lambda: int(os.getenv("AX_MAX_CONCURRENCY", "4")))

    # 실행 하나의 상한. 넘으면 그 단계에서 멈추고 기록을 남긴다
    max_calls_per_run: int = field(default_factory=lambda: int(os.getenv("AX_MAX_CALLS", "150")))
    max_cost_per_run: float = field(default_factory=lambda: float(os.getenv("AX_MAX_COST_USD", "3")))
    max_agent_turns: int = field(default_factory=lambda: int(os.getenv("AX_MAX_TURNS", "12")))
    # 원인 코딩 한 번에 묶는 응답 수
    cause_batch_size: int = field(default_factory=lambda: int(os.getenv("AX_CAUSE_BATCH", "25")))
    # 오케스트레이터 한 번에 넘기는 거래처 수. 턴 상한(AX_MAX_TURNS) 안에서 끝나도록 묶는다
    orchestrator_batch_size: int = field(default_factory=lambda: int(os.getenv("AX_ORCH_BATCH", "8")))
    # 현장 모델 가격이 표에 없으면 "입력,캐시 입력,출력" (달러/100만 토큰)
    price_override: str | None = field(default_factory=lambda: os.getenv("AX_PRICE") or None)

    def __post_init__(self) -> None:
        if self.provider == "openai":       # 환경 변수로 준 단계 모델이 먼저
            self.step_models = {**DEFAULT_STEP_MODEL_OPENAI, **self.step_models}

    @property
    def resolved_model(self) -> str:
        return self.model or DEFAULT_MODELS.get(self.provider, "unknown")

    def step_llm(self, step: str) -> tuple[str | None, str | None]:
        """단계의 (모델, 추론 강도). None이면 공급자 기본값."""
        effort = self.step_efforts.get(step) if self.reasoning_enabled else None
        if effort is not None and effort.lower() in ("", "none", "off"):
            effort = None
        return self.step_models.get(step) or None, effort
