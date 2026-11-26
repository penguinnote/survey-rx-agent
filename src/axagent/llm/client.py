"""모든 LLM 호출의 단일 진입점.

    llm = build_llm()                       # AX_LLM_PROVIDER에 따라 공급자 선택
    card = llm.structured(PrescriptionDraftList, system=..., user=..., task="prescribe")

- 같은 (공급자, 모델, 프롬프트, 스키마) 요청은 SQLite 캐시에서 돌려준다.
- 모든 호출은 llm_calls 테이블에 기록된다 (시연 때 "몇 번, 몇 토큰" 보여주기).
- 실패 시 짧게 재시도하고, 그래도 안 되면 LLMError를 올린다.
- 실행별 호출 수, 비용 상한을 넘으면 BudgetExceeded를 올린다 (LLMError가 아님).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from axagent.config import Settings
from axagent.llm.budget import BudgetExceeded, RateLimiter, call_cost, estimate_tokens
from axagent.llm.providers import (
    AnthropicProvider,
    FakeProvider,
    OpenAIProvider,
    Provider,
    ProviderError,
    ProviderRefusal,
)

T = TypeVar("T", bound=BaseModel)

# 실행 config의 llm_provider가 이 값이면 '응답 캐시 재생'(11/22 17부 결정 2): 시연 중 화면 승인도 실제 모델 결과로 잇는다.
# 모든 호출이 캐시를 먼저 보고(판정 단계도), 캐시에 없으면 실제 모델을 부르고, 키나 네트워크가 없으면 시연용 가상 모델로 대신한다.
REPLAY = "replay-cache"
REPLAY_PROVIDER = "openai"          # 고정본 응답 캐시를 채운 공급자(demo_fixed.py fill-cache는 AX_LLM_PROVIDER=openai로 돎)
_UNAVAILABLE_HINTS = ("APIConnection", "Connection", "Timeout", "Authentication", "PermissionDenied", "ConnectError",
                      "ProviderUnavailable", "api_key", "OPENAI_API_KEY", "Name or service not known")


class ProviderUnavailable(RuntimeError):
    """키가 없거나 네트워크가 없어 실제 공급자를 쓸 수 없음(응답 캐시 재생에서 가상 모델로 대신할 때만)."""


class UnavailableProvider:
    """키가 없을 때 실제 공급자 자리에 두는 것. 이름과 모델은 실제 공급자와 같게 둬 캐시 키가 맞는다."""

    available = False
    handles_http_retries = True

    def __init__(self, name: str, model: str, why: str):
        self.name, self.model, self.why = name, model, why

    def structured(self, **_: Any) -> Any:
        raise ProviderUnavailable(self.why)

    def web_search(self, **_: Any) -> Any:
        raise ProviderUnavailable(self.why)


def unavailable(e: BaseException) -> bool:
    """실제 공급자를 쓸 수 없는 오류(키 없음, 인증 실패, 연결 실패, 시간 초과)인가. 응답 형식 오류나 코드 오류는 아니다."""
    if isinstance(e, ProviderUnavailable):
        return True
    text = f"{type(e).__name__} {e}"
    return any(h in text for h in _UNAVAILABLE_HINTS)


class LLMError(RuntimeError):
    pass


class LLMRefusal(LLMError):
    pass


_RETRY_NAME_HINTS = ("Timeout", "Connection", "RateLimit", "InternalServer", "ServiceUnavailable", "Overloaded")


def _err_text(e: Exception | None) -> str:
    """오류 글. HTTP 상태 코드가 있으면 앞에 붙인다(결함 시험 11/20: '429'가 메시지에 없어 한도 초과인지 알 수 없었다)."""
    if e is None:
        return ""
    status = getattr(e, "status_code", None)
    text = f"{type(e).__name__}: {e}" if not str(e) else str(e)
    return f"HTTP {status} {text}" if status and str(status) not in text else text


def is_retryable(e: Exception) -> bool:
    """다시 부르면 나아질 수 있는 오류인지.

    - HTTP 상태가 있으면 408, 409, 429, 5xx만 재시도한다 (401 인증, 400 잘못된 요청, 404 모델 없음은 안 함).
    - ProviderError는 스스로 retryable 값을 가진다 (출력 잘림은 False, 파싱 실패는 True).
    - 상태가 없으면 네트워크, 시간 초과 계열만 재시도한다. 그 밖의 예외는 코드 버그로 보고 바로 올린다.
    """
    if isinstance(e, ProviderError):
        return e.retryable
    status = getattr(e, "status_code", None)
    if isinstance(status, int):
        return status in (408, 409, 429) or status >= 500
    if isinstance(e, (TimeoutError, ConnectionError)):
        return True
    return any(h in type(e).__name__ for h in _RETRY_NAME_HINTS)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_cache (
    key TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    schema_name TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS llm_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    task TEXT,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    schema_name TEXT NOT NULL,
    cached INTEGER NOT NULL,
    ok INTEGER NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    latency_ms INTEGER,
    error TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS llm_blocked (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    task TEXT,
    model TEXT,
    reason TEXT,
    created_at REAL NOT NULL
);
"""


_NEW_COLUMNS = {"cached_tokens": "INTEGER", "reasoning_tokens": "INTEGER", "effort": "TEXT", "cost_usd": "REAL",
                "web_search_calls": "INTEGER"}


class LLM:
    """모든 LLM 호출의 입구.

    - 단계(task)마다 모델과 추론 강도를 따로 쓸 수 있다 (step_models, step_efforts).
    - 실행(run_id)마다 호출 수와 비용 상한을 검사한다. 넘으면 BudgetExceeded.
    - 계정의 분당 요청 수와 토큰 한도에 맞춰 기다렸다 보내고, 동시 호출 수를 제한한다. 스레드에서 같이 불러도 된다.
    - 429와 5xx 재시도는 SDK가 Retry-After를 지키며 한다. 이 계층은 응답 파싱 실패만 다시 부른다.
    """

    def __init__(
        self,
        provider: Provider,
        *,
        db_path: Path | str | None = None,
        cache: bool = True,
        retries: int = 2,
        step_models: dict[str, str] | None = None,
        step_efforts: dict[str, str] | None = None,
        step_max_output: dict[str, int] | None = None,
        max_calls_per_run: int | None = None,
        max_cost_per_run: float | None = None,
        price_override: str | None = None,
        rpm: int | None = None,
        tpm: int | None = None,
        max_concurrency: int = 4,
        agent_provider: Provider | None = None,
    ):
        """agent_provider: 에이전트(오케스트레이터)만 다른 공급자로 부를 때(실제 API 시험이 앞 단계는 가상 모델로 돌릴 때)."""
        self.provider = provider
        self.agent_provider = agent_provider
        self.cache_enabled = cache
        self.force_cache = False                     # 응답 캐시 재생: 판정 단계까지 모든 호출이 캐시를 먼저 보고 저장한다
        self.fallback_provider: Provider | None = None   # 재생에서 캐시에 없고 실제 공급자를 쓸 수 없을 때만 대신 부름
        self.retries = retries
        self.step_models = step_models or {}
        self.step_efforts = step_efforts or {}
        self.step_max_output = step_max_output or {}
        self._reserved: dict[str, float] = {}        # 실행별로 지금 날아가는 호출의 최대 예상 비용 (동시 호출 대비)
        self.max_calls_per_run = max_calls_per_run
        self.max_cost_per_run = max_cost_per_run
        self.price_override = price_override
        self.max_concurrency = max(1, max_concurrency)
        self.limiter = RateLimiter(rpm, tpm)
        self._slots = threading.BoundedSemaphore(self.max_concurrency)
        self._lock = threading.RLock()
        self._db: sqlite3.Connection | None = None
        if db_path is not None:
            from axagent.state.store import guard_protected

            guard_protected(db_path)                 # 고정본 파일은 호출 기록·캐시를 쓰려고도 열지 않는다(16부)
            p = Path(db_path)
            if str(p) != ":memory:":
                p.parent.mkdir(parents=True, exist_ok=True)
            self._db = sqlite3.connect(str(p), check_same_thread=False)
            self._db.executescript(_SCHEMA)
            have = {r[1] for r in self._db.execute("PRAGMA table_info(llm_calls)")}
            for col, typ in _NEW_COLUMNS.items():
                if col not in have:
                    self._db.execute(f"ALTER TABLE llm_calls ADD COLUMN {col} {typ}")
            self._db.commit()

    # ------------------------------------------------------------------ public

    @property
    def label(self) -> str:
        return f"{self.provider.name}:{self.provider.model}"

    def resolve(self, task: str, model: str | None = None, effort: str | None = None) -> tuple[str, str | None]:
        """이 호출에 쓸 (모델, 추론 강도). 직접 준 값, 단계 설정, 공급자 기본값 순서."""
        m = model or self.step_models.get(task) or self.provider.model
        e = effort if effort is not None else self.step_efforts.get(task)
        if e is not None and e.lower() in ("", "none", "off"):
            e = None
        return m, e

    @property
    def can_run_agents(self) -> bool:
        """에이전트 모델을 만들 수 있는 공급자인지. 가상 모델(fake, fake-demo)은 False라 에이전트 모드가 규칙으로 바뀐다."""
        return callable(getattr(self.agent_provider or self.provider, "agent_model", None))

    def agent_model(self, model: str) -> Any:
        """Agents SDK용 모델. 모든 에이전트 모델은 여기서만 만든다(공급자가 만든 클라이언트, 이 계층의 상한과 기록).
        가상 모델 모드에서는 만들지 않는다(실제 호출 0)."""
        p = self.agent_provider or self.provider
        if not callable(getattr(p, "agent_model", None)):
            raise LLMError(f"공급자 {p.name}은 에이전트 모델이 없습니다(가상 모델 모드라 실제 API를 부르지 않음)")
        return p.agent_model(model)

    @property
    def can_web_search(self) -> bool:
        """web_search를 부를 수 있는 공급자인지(8부). 가상 모델은 False라 시장 사례 조사를 하지 않는다(가짜 링크를 만들지 않음)."""
        return callable(getattr(self.provider, "web_search", None)) and not str(self.provider.name).startswith("fake")

    def web_search(self, *, system: str, query: str, task: str = "cases_search", run_id: str | None = None,
                   use_cache: bool | None = None, model: str | None = None, max_calls_estimate: int = 3,
                   max_tool_calls: int | None = None) -> dict:
        """web_search 한 번(8부). 응답 캐시를 쓴다(같은 입력이면 다시 부르지 않음, '다시 찾기'만 건너뜀). 비용은 토큰 + 검색 호출 수 ×
        단가로 기록하고 실행 비용 상한 안에서 막는다. 돌려주는 링크는 주석과 검색 출처뿐이다(본문 주소를 뽑지 않음)."""
        from axagent.llm.budget import WEB_SEARCH_PER_CALL
        from axagent.llm.providers import WebSearchOut

        if not self.can_web_search:
            raise LLMError(f"공급자 {self.provider.name}은 web_search가 없습니다(가상 모드라 시장 사례 조사를 하지 않음)")
        use_cache = True if self.force_cache else (self.cache_enabled if use_cache is None else use_cache)
        model, effort = self.resolve(task, model, None)
        key = self._key(system, query + (f"\n#max_tool_calls={max_tool_calls}" if max_tool_calls else ""), WebSearchOut, model,
                        effort)
        if use_cache and (hit := self._cache_get(key)) is not None:
            self._log(run_id, task, WebSearchOut, model, effort, cached=True, ok=True)
            return WebSearchOut.model_validate_json(hit).model_dump()
        if max_tool_calls:
            max_calls_estimate = min(max_calls_estimate, max_tool_calls)
        est = self.precheck(run_id, model, system + query, task) + WEB_SEARCH_PER_CALL * max_calls_estimate
        if run_id is not None:
            with self._lock:
                try:
                    self._check_budget(run_id, WEB_SEARCH_PER_CALL * max_calls_estimate)
                except BudgetExceeded as e:
                    self._log_blocked(run_id, task, model, str(e))
                    raise
        with self._slots:
            self.limiter.acquire(estimate_tokens(system) + estimate_tokens(query))
            t0 = time.perf_counter()
            try:
                extra = {"max_tool_calls": max_tool_calls} if max_tool_calls else {}
                out, usage = self.provider.web_search(system=system, query=query, model=model, effort=effort,
                                                      max_output_tokens=self.max_output_for(task), **extra)
            except Exception as e:
                self._log(run_id, task, WebSearchOut, model, effort, cached=False, ok=False,
                          error=f"{type(e).__name__}: {e}", latency_ms=int((time.perf_counter() - t0) * 1000))
                self.release(run_id, est)
                raise LLMError(f"[{self.provider.name}:{model}] web_search 실패: {_err_text(e)}") from e
        self._log(run_id, task, WebSearchOut, model, effort, cached=False, ok=True,
                  latency_ms=int((time.perf_counter() - t0) * 1000), web_search_calls=out.calls,
                  extra_cost=WEB_SEARCH_PER_CALL * out.calls, **usage)
        self.release(run_id, est)
        if use_cache:
            self._cache_put(key, WebSearchOut, model, out)
        return out.model_dump()

    def max_output_for(self, task: str) -> int | None:
        """이 단계의 최대 출력 토큰. 단계 설정, 공급자 설정 순서. 호출 전 비용 예측과 요청에 같은 값을 쓴다."""
        return self.step_max_output.get(task) or getattr(self.provider, "max_output_tokens", None)

    def precheck(self, run_id: str | None, model: str, prompt_text: str, task: str, *,
                 provider: Provider | None = None) -> float:
        """부르기 전 검사. 가격표에 없는 모델은 부르지 않는다(비용 상한이 아무것도 못 막으므로). 입력 토큰과 최대 출력 토큰으로
        센 최대 예상 비용을 더해 상한을 넘으면 BudgetExceeded. 시험용 가상 공급자(fake)는 가격 검사를 하지 않는다.
        provider는 이번 호출을 실제로 보내는 공급자(에이전트는 agent_provider). 없으면 기본 공급자."""
        from axagent.llm.budget import call_ceiling

        if str(getattr(provider or self.provider, "name", "")).startswith("fake"):
            est = 0.0
        else:
            est = call_ceiling(model, estimate_tokens(prompt_text), self.max_output_for(task), self.price_override)
            if est is None:
                raise LLMError(f"가격표에 없는 모델 '{model}'은 부르지 않습니다. 비용 상한이 막을 수 없습니다. "
                               "llm/budget.py의 PRICES에 공식 가격을 넣거나 AX_PRICE='입력,캐시,출력'으로 주세요")
        with self._lock:                 # 검사와 예약을 한 번에. 동시에 나가는 호출이 같은 남은 예산을 보지 않게
            try:
                self._check_budget(run_id, est)
            except BudgetExceeded as e:   # 호출 전 비용 검사로 막힌 호출을 남긴다(성과판 안전장치 기록, 11/21)
                self._log_blocked(run_id, task, model, str(e))
                raise
            if run_id is not None and est:
                self._reserved[run_id] = self._reserved.get(run_id, 0.0) + est
        return est

    def release(self, run_id: str | None, est: float) -> None:
        """호출이 끝나면(성공이든 실패든) 예약을 푼다. 실제 비용은 호출 기록에 남는다."""
        if run_id is None or not est:
            return
        with self._lock:
            self._reserved[run_id] = max(0.0, self._reserved.get(run_id, 0.0) - est)

    def _provider_kwargs(self, task: str) -> dict[str, Any]:
        import inspect

        try:
            ok = "max_output_tokens" in inspect.signature(self.provider.structured).parameters
        except (TypeError, ValueError):
            ok = False
        mo = self.max_output_for(task)
        return {"max_output_tokens": mo} if ok and mo else {}

    def structured(
        self,
        schema: type[T],
        *,
        system: str,
        user: str,
        task: str = "",
        run_id: str | None = None,
        use_cache: bool | None = None,
        model: str | None = None,
        effort: str | None = None,
    ) -> T:
        use_cache = True if self.force_cache else (self.cache_enabled if use_cache is None else use_cache)
        model, effort = self.resolve(task, model, effort)
        key = self._key(system, user, schema, model, effort)

        if use_cache and (hit := self._cache_get(key)) is not None:
            self._log(run_id, task, schema, model, effort, cached=True, ok=True)
            return schema.model_validate_json(hit)
        if self.fallback_provider is not None and getattr(self.provider, "available", True) is False:
            return self._fallback(schema, system, user, task, run_id, getattr(self.provider, "why", "실제 공급자 없음"))
        try:
            return self._call(schema, system, user, task, run_id, model, effort, key, use_cache)
        except LLMError as e:
            if self.fallback_provider is not None and unavailable(e.__cause__ or e):
                return self._fallback(schema, system, user, task, run_id, _err_text(e.__cause__ or e))
            raise

    def _fallback(self, schema: type[T], system: str, user: str, task: str, run_id: str | None, why: str) -> T:
        """응답 캐시 재생에서 캐시에 없고 키나 네트워크가 없을 때만. 시연용 가상 모델로 대신하고 기록한다(캐시에는 넣지 않는다:
        나중에 실제 모델로 다시 채울 수 있게). 회차 진행판이 이 기록(공급자 이름)을 읽어 알린다."""
        fb = self.fallback_provider
        t0 = time.perf_counter()
        out, _usage = fb.structured(system=system, user=user, schema=schema, model=fb.model, effort=None)
        self._log(run_id, task, schema, fb.model, None, cached=False, ok=True, provider=fb.name,
                  error=f"대신함(캐시 없음, 실제 모델을 쓸 수 없음): {why[:150]}",
                  latency_ms=int((time.perf_counter() - t0) * 1000))
        return out

    def _call(self, schema: type[T], system: str, user: str, task: str, run_id: str | None, model: str,
              effort: str | None, key: str, use_cache: bool) -> T:
        last_err: Exception | None = None
        extra = self._provider_kwargs(task)
        for attempt in range(self.retries + 1):
            est = self.precheck(run_id, model, system + user, task)
            with self._slots:
                self.limiter.acquire(estimate_tokens(system) + estimate_tokens(user))
                t0 = time.perf_counter()
                try:
                    out, usage = self.provider.structured(system=system, user=user, schema=schema,
                                                          model=model, effort=effort, **extra)
                except ProviderRefusal as e:
                    self._log(run_id, task, schema, model, effort, cached=False, ok=False, error=str(e),
                              latency_ms=int((time.perf_counter() - t0) * 1000), **e.usage)
                    self.release(run_id, est)
                    raise LLMRefusal(str(e)) from e
                except Exception as e:
                    last_err = e
                    self._log(run_id, task, schema, model, effort, cached=False, ok=False,
                              error=f"{type(e).__name__}: {e}", latency_ms=int((time.perf_counter() - t0) * 1000),
                              **getattr(e, "usage", {}))
                    self.release(run_id, est)
                    if not self._should_retry(e):
                        # 인증 오류, 잘못된 요청, 출력 잘림, 코드 버그, SDK가 이미 재시도한 HTTP 오류는 바로 올린다
                        raise LLMError(f"[{self.provider.name}:{model}] {task or schema.__name__} 호출 실패 (재시도 안 함): "
                                       f"{type(e).__name__}: {_err_text(e)}") from e
                    retry = True
                else:
                    retry = False
            if retry:
                if attempt < self.retries:
                    time.sleep(min(2 ** attempt, 8))
                continue
            latency = int((time.perf_counter() - t0) * 1000)
            self._log(run_id, task, schema, model, effort, cached=False, ok=True, latency_ms=latency, **usage)
            self.release(run_id, est)
            if use_cache:
                self._cache_put(key, schema, model, out)
            return out
        raise LLMError(f"[{self.provider.name}:{model}] {task or schema.__name__} 호출 실패: {_err_text(last_err)}") from last_err

    def spent(self, run_id: str) -> tuple[int, float]:
        """이 실행에서 실제로 보낸 호출 수(캐시 제외)와 비용."""
        if self._db is None:
            return 0, 0.0
        with self._lock:
            row = self._db.execute(
                "SELECT COUNT(*), COALESCE(SUM(cost_usd), 0) FROM llm_calls WHERE run_id = ? AND cached = 0",
                (run_id,)).fetchone()
        return int(row[0]), float(row[1])

    def usage_summary(self, run_id: str | None = None) -> dict[str, Any]:
        if self._db is None:
            return {}
        where, params = ("WHERE run_id = ?", (run_id,)) if run_id else ("", ())
        with self._lock:
            row = self._db.execute(
                f"""SELECT COUNT(*), SUM(cached), SUM(1-ok), COALESCE(SUM(input_tokens),0), COALESCE(SUM(output_tokens),0),
                    COALESCE(SUM(reasoning_tokens),0), COALESCE(SUM(cost_usd),0)
                    FROM llm_calls {where}""",
                params,
            ).fetchone()
        return {"calls": row[0], "cache_hits": row[1] or 0, "errors": row[2] or 0,
                "input_tokens": row[3], "output_tokens": row[4], "reasoning_tokens": row[5],
                "cost_usd": round(row[6], 4)}

    # ------------------------------------------------------------------ internals

    def _should_retry(self, e: Exception) -> bool:
        if isinstance(e, ProviderError):
            return e.retryable
        if getattr(self.provider, "handles_http_retries", False):
            return False      # SDK가 이미 Retry-After를 지키며 재시도했다
        return is_retryable(e)

    def _check_budget(self, run_id: str | None, next_call: float = 0.0) -> None:
        """next_call은 이번 호출의 최대 예상 비용. 지금까지 쓴 비용에 더해 상한을 넘으면 부르지 않는다."""
        if run_id is None or (self.max_calls_per_run is None and self.max_cost_per_run is None):
            return
        calls, cost = self.spent(run_id)
        cost += self._reserved.get(run_id, 0.0)       # 아직 끝나지 않은 동시 호출의 최대 예상 비용
        if self.max_calls_per_run is not None and calls >= self.max_calls_per_run:
            raise BudgetExceeded(f"실행 {run_id}의 LLM 호출이 상한 {self.max_calls_per_run}번에 닿았습니다 (AX_MAX_CALLS)")
        if self.max_cost_per_run is not None and cost >= self.max_cost_per_run:
            raise BudgetExceeded(f"실행 {run_id}의 LLM 비용 ${cost:.3f}이 상한 ${self.max_cost_per_run:.2f}에 닿았습니다 "
                                 "(AX_MAX_COST_USD)")
        if self.max_cost_per_run is not None and next_call and cost + next_call > self.max_cost_per_run:
            raise BudgetExceeded(f"실행 {run_id}의 LLM 비용 ${cost:.3f}에 이번 호출의 최대 예상 비용 ${next_call:.3f}"
                                 f"(입력과 최대 출력 토큰으로 셈)을 더하면 상한 ${self.max_cost_per_run:.2f}을 넘어 부르지 않습니다 "
                                 "(AX_MAX_COST_USD)")

    def _log_blocked(self, run_id: str | None, task: str, model: str, reason: str) -> None:
        if self._db is None:
            return
        try:
            self._db.execute("INSERT INTO llm_blocked (run_id, task, model, reason, created_at) VALUES (?, ?, ?, ?, ?)",
                             (run_id, task, model, reason[:300], time.time()))
            self._db.commit()
        except sqlite3.Error:
            pass

    # ------------------------------------------------------------------ 응답 캐시 재생(에이전트 묶음 결과처럼 구조화 호출이 아닌 것)

    def json_key(self, kind: str, *parts: Any) -> str:
        payload = json.dumps({"p": self.provider.name, "kind": kind, "parts": parts}, ensure_ascii=False, sort_keys=True,
                             default=str)
        return hashlib.sha256(payload.encode()).hexdigest()

    def cache_json_get(self, key: str) -> dict | None:
        hit = self._cache_get(key)
        return json.loads(hit) if hit is not None else None

    def cache_json_put(self, key: str, kind: str, model: str, data: dict) -> None:
        if self._db is None:
            return
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO llm_cache VALUES (?,?,?,?,?,?)",
                             (key, self.provider.name, model, kind, json.dumps(data, ensure_ascii=False), time.time()))

    def log_cached(self, run_id: str | None, task: str, kind: str, model: str) -> None:
        from types import SimpleNamespace

        self._log(run_id, task, SimpleNamespace(__name__=kind), model, None, cached=True, ok=True)

    def _key(self, system: str, user: str, schema: type[BaseModel], model: str, effort: str | None) -> str:
        payload = json.dumps(
            {
                "p": self.provider.name,
                "m": model,
                "e": effort,
                "s": system,
                "u": user,
                "schema": schema.__name__,
                "json_schema": schema.model_json_schema(),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    def _cache_get(self, key: str) -> str | None:
        if self._db is None:
            return None
        with self._lock:
            row = self._db.execute("SELECT response_json FROM llm_cache WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def _cache_put(self, key: str, schema: type[BaseModel], model: str, out: BaseModel) -> None:
        if self._db is None:
            return
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO llm_cache VALUES (?,?,?,?,?,?)",
                (key, self.provider.name, model, schema.__name__, out.model_dump_json(), time.time()),
            )

    def _log(self, run_id, task, schema, model, effort, *, cached, ok, input_tokens=None, output_tokens=None,
             cached_tokens=None, reasoning_tokens=None, latency_ms=None, error=None, provider: str | None = None,
             web_search_calls: int | None = None, extra_cost: float = 0.0) -> None:
        if self._db is None:
            return
        cost = None if cached else call_cost(model, input_tokens, cached_tokens, output_tokens, self.price_override)
        if cost is not None and extra_cost:
            cost += extra_cost
        with self._lock, self._db:
            self._db.execute(
                """INSERT INTO llm_calls (run_id, task, provider, model, schema_name, cached, ok,
                   input_tokens, output_tokens, latency_ms, error, created_at,
                   cached_tokens, reasoning_tokens, effort, cost_usd, web_search_calls)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (run_id, task, provider or self.provider.name, model, schema.__name__, int(cached), int(ok),
                 input_tokens, output_tokens, latency_ms, error, time.time(),
                 cached_tokens, reasoning_tokens, effort, cost, web_search_calls),
            )


def build_provider(settings: Settings) -> Provider:
    model = settings.resolved_model
    if settings.provider == "openai":
        return OpenAIProvider(model, base_url=settings.openai_base_url, max_output_tokens=settings.max_output_tokens,
                              http_retries=settings.http_retries, timeout=settings.http_timeout,
                              stop_on_quota=settings.stop_on_quota)
    if settings.provider == "anthropic":
        return AnthropicProvider(model, fallbacks=settings.anthropic_fallbacks,
                                 max_output_tokens=settings.max_output_tokens, http_retries=settings.http_retries)
    if settings.provider == "fake":
        return FakeProvider(model)
    raise ProviderError(f"알 수 없는 공급자: {settings.provider} (openai | anthropic | fake)")


def build_replay_llm(settings: Settings | None = None, *, real: Provider | None = None, provider: str | None = None) -> LLM:
    """응답 캐시 재생용 LLM(11/22 17부 결정 2). 실제 공급자(키가 없으면 같은 이름의 '쓸 수 없음' 자리)를 기본으로, 시연용 가상
    모델을 대신할 공급자로 둔다. 캐시 키에 공급자 이름과 모델이 들어가므로 캐시를 채운 공급자(provider, 기본 openai) 설정으로
    맞춘다. .env가 가상 모델(fake)이어도 재생은 openai 이름과 단계 모델로 캐시를 찾는다(18부: 그대로 두면 캐시를 하나도 못 찾음)."""
    import dataclasses
    import os

    from axagent.llm.demo import demo_provider

    settings = settings or Settings()
    want = (provider or REPLAY_PROVIDER).strip().lower()
    if real is None and settings.provider != want:
        settings = dataclasses.replace(settings, provider=want)
    if real is None:
        key_name = "OPENAI_API_KEY" if settings.provider == "openai" else "ANTHROPIC_API_KEY"
        if not os.environ.get(key_name):
            real = UnavailableProvider(settings.provider, settings.resolved_model, f"{key_name}가 없음")
        else:
            try:
                real = build_provider(settings)
            except Exception as e:  # noqa: BLE001 — 키 형식 오류 등도 '쓸 수 없음'으로
                real = UnavailableProvider(settings.provider, settings.resolved_model, f"{type(e).__name__}: {e}")
    llm = build_llm(settings, provider=real)
    llm.force_cache = True
    llm.fallback_provider = demo_provider()
    return llm


def build_llm(settings: Settings | None = None, provider: Provider | None = None) -> LLM:
    settings = settings or Settings()
    efforts = settings.step_efforts if settings.reasoning_enabled else {}
    return LLM(
        provider or build_provider(settings), db_path=settings.db_path, cache=settings.cache_enabled,
        step_models=settings.step_models, step_efforts=efforts, step_max_output=settings.step_max_output,
        max_calls_per_run=settings.max_calls_per_run, max_cost_per_run=settings.max_cost_per_run,
        price_override=settings.price_override, rpm=settings.rpm_limit, tpm=settings.tpm_limit,
        max_concurrency=settings.max_concurrency,
    )
