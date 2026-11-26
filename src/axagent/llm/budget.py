"""호출 상한, 비용 계산, 속도 제한, 실행 전 예상 (M4).

- 실행 하나의 호출 수와 비용에 상한을 둔다. 넘으면 BudgetExceeded로 그 단계를 멈춘다.
  BudgetExceeded는 LLMError가 아니다. LLM 실패 때 규칙으로 대신하는 단계(매핑)도 상한에서는 멈춰야 하기 때문이다.
- 계정의 분당 요청 수(RPM)와 분당 토큰 수(TPM)에 맞춰 보내는 속도를 늦춘다.
- 실행을 시작할 때 데이터 규모로 예상 호출 수와 비용을 계산해 상한과 비교한다.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

# 달러 / 100만 토큰: (입력, 캐시된 입력, 출력). 출력에는 추론 토큰이 포함된다.
# 2026-11-19에 공개 가격으로 확인. 현장 모델이 표에 없으면 AX_PRICE로 넣는다(아래 price_for. 모든 호출 경로에 같은 방식으로 적용).
# 단위: 달러/100만 토큰 (입력, 캐시된 입력, 출력). Standard, 짧은 문맥.
PRICES: dict[str, tuple[float, float, float]] = {
    "gpt-5-mini": (0.25, 0.025, 2.00),
    # 2026-11-20 OpenAI 공식 가격 페이지(developers.openai.com/api/docs/pricing, Standard)에서 확인
    "gpt-5": (1.25, 0.125, 10.00),
    # 2026-11-22 17부: gpt-5·gpt-5-mini는 2026-12-11 지원 종료(developers.openai.com/api/docs/deprecations). 권장 대체 모델의
    # 공식 가격(같은 가격 페이지 Standard, 짧은 문맥). 바꾸는 방법은 당일운영 장애 표 '모델 지원 종료'
    # 2026-11-24 본선 지시문 C-추가3: 같은 페이지(Standard, 짧은 문맥, '모든 모델' 펼침)에서 다시 확인. gpt-6.1-terra는 페이지가
    # 입력 1.00, 캐시 0.05, 출력 5.00이라(지시문 요약의 0.50/0.025/2.50과 다름) 페이지 값 그대로 둠
    "gpt-6.1-terra": (1.00, 0.05, 5.00),      # gpt-5-mini 대체
    "gpt-6.1-sol": (2.00, 0.10, 10.00),       # gpt-5 대체(검토, 설문, 안내문)
    "gpt-6.2-sol": (2.00, 0.10, 10.00),       # 2026-11-24 확인
    "gpt-6.2-astra": (8.00, 0.40, 40.00),     # 2026-11-24 확인
    "gpt-6-luna": (0.10, 0.01, 0.50),         # 2026-11-24 확인
    "fake": (0.0, 0.0, 0.0),          # 시험용, 시연용 가상 LLM (fake-1, fake-demo)
}


# web_search 도구 호출 단가(달러/호출). 2026-11-22 OpenAI 공식 가격 페이지(developers.openai.com/api/docs/pricing):
# 'Web search $10.00 / 1k calls + 검색 내용 토큰은 모델 입력 단가'. 검색 내용 토큰은 응답 usage의 입력 토큰에 들어 있다
WEB_SEARCH_PER_CALL = 0.01


class BudgetExceeded(RuntimeError):
    """실행 하나의 호출 수나 비용 상한을 넘음."""


def parse_price(raw: str | None) -> tuple[float, float, float] | None:
    if not raw:
        return None
    parts = [float(x) for x in raw.split(",")]
    if len(parts) == 2:
        parts = [parts[0], parts[0], parts[1]]
    if len(parts) != 3:
        raise ValueError(f"AX_PRICE는 '입력,캐시,출력' 꼴이어야 합니다: {raw!r}")
    return parts[0], parts[1], parts[2]


def parse_price_env(raw: str | None, model: str) -> tuple[float, float, float] | None:
    """AX_PRICE 읽기. '입력,캐시,출력'(모든 실제 모델) 또는 '모델=입력,캐시,출력;모델2=…'(그 모델만).
    가상 모델(fake…)에는 적용하지 않는다."""
    if not raw or model.startswith("fake"):
        return None
    if "=" not in raw:
        return parse_price(raw)
    for part in raw.split(";"):
        if "=" in part:
            name, val = part.split("=", 1)
            name = name.strip()
            if model == name or model.startswith(name + "-"):
                return parse_price(val.strip())
    return None


def price_for(model: str, override: str | None = None) -> tuple[float, float, float] | None:
    """모델 가격. 순서: 넘겨준 덮어쓰기 → 환경 변수 AX_PRICE → 가격표 → 날짜 붙은 스냅숏 이름.
    11/24: LLM을 직접 만드는 경로(api_check 등)가 덮어쓰기를 넘기지 않아 가격표에 없는 모델은 호출 0번이었다.
    AX_PRICE를 여기서 읽어 모든 호출 경로에 같은 방식으로 적용한다."""
    import os

    if override:
        p = parse_price_env(override, model) if "=" in override else (None if model.startswith("fake") else parse_price(override))
        if p is not None:
            return p
    env = parse_price_env(os.getenv("AX_PRICE"), model)
    if env is not None:
        return env
    if model in PRICES:
        return PRICES[model]
    # 날짜가 붙은 스냅숏 이름(gpt-5-mini-2025-08-07 등)은 앞부분으로 찾는다
    for name, p in PRICES.items():
        if model.startswith(name + "-"):
            return p
    return None


def call_ceiling(model: str, input_tokens: int, max_output_tokens: int | None,
                 override: str | None = None) -> float | None:
    """호출 하나의 최대 예상 비용. 입력은 캐시 할인 없이, 출력은 최대 출력 토큰을 다 쓴다고 본다. 가격을 모르면 None."""
    p = price_for(model, override)
    if p is None:
        return None
    return (input_tokens * p[0] + (max_output_tokens or 0) * p[2]) / 1_000_000


def call_cost(model: str, input_tokens: int | None, cached_tokens: int | None, output_tokens: int | None,
              override: str | None = None) -> float | None:
    p = price_for(model, override)
    if p is None:
        return None
    inp, cached, out = input_tokens or 0, cached_tokens or 0, output_tokens or 0
    return ((inp - cached) * p[0] + cached * p[1] + out * p[2]) / 1_000_000


# --------------------------------------------------------------------------- 속도 제한


class RateLimiter:
    """최근 60초의 요청 수와 토큰 수를 세어 한도를 넘지 않게 기다린다. 스레드 안전."""

    def __init__(self, rpm: int | None, tpm: int | None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.rpm, self.tpm = rpm, tpm
        self._clock, self._sleep = clock, sleep
        self._events: deque[tuple[float, int]] = deque()
        self._lock = threading.Lock()

    def acquire(self, tokens: int) -> float:
        """보낼 수 있을 때까지 기다리고, 기다린 초를 돌려준다."""
        if not self.rpm and not self.tpm:
            return 0.0
        waited = 0.0
        while True:
            with self._lock:
                now = self._clock()
                while self._events and now - self._events[0][0] >= 60:
                    self._events.popleft()
                n = len(self._events)
                used = sum(t for _, t in self._events)
                ok_r = not self.rpm or n < self.rpm
                ok_t = not self.tpm or used + tokens <= self.tpm or n == 0
                if ok_r and ok_t:
                    self._events.append((now, tokens))
                    return waited
                wait = 60 - (now - self._events[0][0]) + 0.01
            self._sleep(wait)
            waited += wait


def estimate_tokens(text: str) -> int:
    """한글이 많은 프롬프트 기준의 거친 추정. 실측(2026-11-19 매핑 요청)에서 글자 수의 약 0.7배."""
    return int(len(text) * 0.7) + 1


def suggest_concurrency(max_concurrency: int, rpm: int | None, tpm: int | None,
                        tokens_per_call: int, latency_s: float) -> tuple[int, str]:
    """계정 한도와 호출 하나의 크기, 걸리는 시간으로 동시 실행 수를 정한다."""
    n, why = max_concurrency, f"설정 상한 {max_concurrency}"
    if rpm:
        by_rpm = max(1, math.floor(rpm * latency_s / 60))
        if by_rpm < n:
            n, why = by_rpm, f"분당 요청 {rpm}회 기준"
    if tpm:
        by_tpm = max(1, math.floor(tpm * latency_s / 60 / max(tokens_per_call, 1)))
        if by_tpm < n:
            n, why = by_tpm, f"분당 토큰 {tpm:,} 기준"
    return max(1, n), why


def run_parallel(fn: Callable[[Any], Any], items: Iterable[Any], max_workers: int) -> list[Any]:
    """items마다 fn을 동시에 부른다. 결과 순서는 입력 순서. 실패한 항목은 예외 객체로 돌려준다."""
    items = list(items)

    def safe(x):
        try:
            return fn(x)
        except Exception as e:  # 한 묶음 실패가 다른 묶음을 멈추지 않게. 부르는 쪽이 예외를 보고 판단한다
            if isinstance(e, BudgetExceeded):
                raise
            return e

    if max_workers <= 1 or len(items) <= 1:
        return [safe(x) for x in items]
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        return list(ex.map(safe, items))


# --------------------------------------------------------------------------- 실행 전 예상

# 단계별 호출 하나의 토큰 (입력, 출력). 출력은 추론 토큰 포함.
# map은 2026-11-19 gpt-5-mini 실측(입력 약 2,900, 출력 약 1,500).
# cause_coding도 같은 날 실측: 25건 묶음 하나에 입력 약 2,850(둘째 묶음부터 코드북 1,800토큰 캐시), 출력 1,800~2,800.
# 나머지는 아직 만들지 않은 단계라 보수적으로 잡은 값
# 예상 비용을 보일 때의 범위 (예상값의 배수). 원인 코딩 실측에서 묶음 출력이 1,800~2,800토큰으로 흔들린 폭을 보고 잡았다
ESTIMATE_RANGE = (0.7, 1.5)

TOKENS = {
    "map": (3000, 1500),
    "cause_coding_base": (2500, 600),     # 지시와 코드북, 추론 몫
    "cause_coding_item": (0, 90),         # 응답 하나당 출력 (코드, 인용, 확신)
    "knowledge": (4500, 1500),            # 문서 조각 하나
    "orchestrator_turn": (5000, 800),
    "prescribe": (3500, 1500),
    "review": (3000, 1000),
    # 11/21 추가(실제 모델 기준 참고값용). 11/20 실제 모델 기록의 호출당 평균
    "card": (2300, 550),                  # 결함 시험 gpt-5-mini 3번
    "questionnaire": (2500, 1700),        # 결함 시험과 승인 ① 시험 gpt-5
    "actionplan": (1300, 1000),           # 안내문 시험 gpt-5, gpt-5-mini
    "evaluate": (1700, 1050),             # 결함 시험 원인 코드 다시 분류 gpt-5-mini 2번
    "interview_turn": (700, 100),         # 인터뷰 시험 gpt-5-mini 13턴
}
DOC_CHUNK_CHARS = 6000


@dataclass
class EstimateLine:
    step: str
    calls: int
    input_tokens: int
    output_tokens: int
    cost: float | None
    basis: str


@dataclass
class Estimate:
    lines: list[EstimateLine]
    max_calls: int
    max_cost: float
    concurrency: int
    concurrency_reason: str
    warnings: list[str] = field(default_factory=list)

    @property
    def calls(self) -> int:
        return sum(x.calls for x in self.lines)

    @property
    def cost(self) -> float | None:
        if any(x.cost is None for x in self.lines):
            return None
        return sum(x.cost or 0 for x in self.lines)

    def to_json(self) -> dict:
        return {"lines": [x.__dict__ for x in self.lines], "calls": self.calls, "cost": self.cost,
                "max_calls": self.max_calls, "max_cost": self.max_cost, "concurrency": self.concurrency,
                "concurrency_reason": self.concurrency_reason, "warnings": self.warnings}


def estimate_run(*, n_tables: int, text_items: list[str], doc_chars: list[int], model: str,
                 batch_size: int, deep_cap: int, max_turns: int, max_revisions: int,
                 max_calls: int, max_cost: float, max_concurrency: int,
                 rpm: int | None = None, tpm: int | None = None, price_override: str | None = None,
                 already_spent: tuple[int, float] = (0, 0.0)) -> Estimate:
    """남은 단계의 호출 수와 비용을 보수적으로 잡는다. 검토는 최대 수정 횟수까지 다 쓴다고 본다."""

    def line(step, calls, tin, tout, basis):
        cost = call_cost(model, calls * tin, 0, calls * tout, price_override)
        return EstimateLine(step, calls, calls * tin, calls * tout, cost, basis)

    lines = []
    n_text = len(text_items)
    if n_text:
        n_batches = math.ceil(n_text / batch_size)
        avg = sum(estimate_tokens(t) for t in text_items) / n_text
        base_in, base_out = TOKENS["cause_coding_base"]
        tin = base_in + int(avg * min(batch_size, n_text))
        tout = base_out + TOKENS["cause_coding_item"][1] * min(batch_size, n_text)
        lines.append(line("cause_coding", n_batches, tin, tout, f"자유응답과 메모 {n_text}건, {batch_size}건씩 묶음"))
    n_chunks = sum(math.ceil(c / DOC_CHUNK_CHARS) for c in doc_chars if c)
    if n_chunks:
        lines.append(line("knowledge", n_chunks, *TOKENS["knowledge"], f"문서 {len(doc_chars)}개, 조각 {n_chunks}개"))
    lines.append(line("orchestrator", max_turns, *TOKENS["orchestrator_turn"], f"턴 상한 {max_turns}"))
    lines.append(line("prescribe", deep_cap, *TOKENS["prescribe"], f"심층 조사 상한 {deep_cap}곳"))
    n_review = deep_cap * (1 + max_revisions)
    lines.append(line("review", n_review, *TOKENS["review"], f"{deep_cap}곳 × (1 + 최대 수정 {max_revisions}회)"))

    per_call = TOKENS["cause_coding_base"][0] + 1500
    conc, why = suggest_concurrency(max_concurrency, rpm, tpm, per_call, latency_s=20)
    est = Estimate(lines, max_calls, max_cost, conc, why)
    spent_calls, spent_cost = already_spent
    total_calls = est.calls + spent_calls
    if total_calls > max_calls:
        est.warnings.append(f"예상 호출 {total_calls}번(이미 쓴 {spent_calls}번 포함)이 상한 {max_calls}번을 넘습니다. "
                            "AX_MAX_CALLS를 올리거나 묶음 크기(AX_CAUSE_BATCH)를 키우세요")
    if est.cost is None:
        est.warnings.append(f"모델 {model}의 가격을 몰라 비용 상한을 검사할 수 없습니다. AX_PRICE로 넣어 주세요")
    elif est.cost + spent_cost > max_cost:
        est.warnings.append(f"예상 비용 ${est.cost + spent_cost:.2f}이 상한 ${max_cost:.2f}를 넘습니다. AX_MAX_COST_USD를 확인하세요")
    return est


def describe_estimate(est: Estimate) -> list[str]:
    cost = f"${est.cost:.3f}" if est.cost is not None else "가격 모름"
    out = [f"- 남은 단계 예상: 호출 {est.calls}번, 비용 {cost} (상한 {est.max_calls}번, ${est.max_cost:.2f}). "
           f"동시 실행 {est.concurrency} ({est.concurrency_reason})"]
    for x in est.lines:
        c = f"${x.cost:.3f}" if x.cost is not None else "?"
        out.append(f"    {x.step}: {x.calls}번, 입력 {x.input_tokens:,} 출력 {x.output_tokens:,} 토큰, {c} ({x.basis})")
    out += [f"- [확인 필요] {w}" for w in est.warnings]
    return out
