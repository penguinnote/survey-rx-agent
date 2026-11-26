"""공급자별 구조화 출력 호출. 모두 같은 인터페이스(structured)를 따른다.

- OpenAIProvider: Responses API `responses.parse(text_format=...)`
- AnthropicProvider: Messages API `messages.parse(output_format=...)`
- FakeProvider: 네트워크 없이 스키마에 맞는 응답을 만든다 (테스트, 오프라인 리허설)
"""

from __future__ import annotations

import datetime
import enum
import types
import typing
from collections.abc import Callable
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class ProviderError(RuntimeError):
    """공급자 호출 실패. retryable=True면 다시 불러 볼 만한 실패다.

    usage에는 실패했어도 쓴 토큰을 담는다(출력 잘림 등). 호출 기록과 비용 상한에 반영한다.
    """

    def __init__(self, message: str, retryable: bool = False, usage: dict[str, Any] | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.usage = usage or {}


class ProviderRefusal(ProviderError):
    """모델이 안전 사유로 답을 거절함. 재시도하지 않는다."""

    def __init__(self, message: str, usage: dict[str, Any] | None = None):
        super().__init__(message, retryable=False, usage=usage)


def _openai_usage(resp: Any) -> dict[str, Any]:
    u = getattr(resp, "usage", None)
    if u is None:
        return {}
    return {
        "input_tokens": getattr(u, "input_tokens", None),
        "output_tokens": getattr(u, "output_tokens", None),
        "cached_tokens": getattr(getattr(u, "input_tokens_details", None), "cached_tokens", None),
        "reasoning_tokens": getattr(getattr(u, "output_tokens_details", None), "reasoning_tokens", None),
    }


def _openai_refusal(resp: Any) -> str | None:
    for item in getattr(resp, "output", None) or []:
        for part in getattr(item, "content", None) or []:
            if getattr(part, "type", None) == "refusal":
                return getattr(part, "refusal", None) or "refusal"
    return None


class Provider(Protocol):
    name: str
    model: str
    handles_http_retries: bool   # True면 429, 5xx 재시도는 SDK가 한다

    def structured(self, *, system: str, user: str, schema: type[T], model: str | None = None,
                   effort: str | None = None) -> tuple[T, dict[str, Any]]:
        """(파싱된 결과, 사용량 정보)를 돌려준다. model과 effort가 None이면 공급자 기본값."""
        ...


# --------------------------------------------------------------------------- 크레딧 부족이면 모두 멈춤 (11/22 밤)


class QuotaExhausted(BaseException):
    """크레딧 부족(HTTP 429 insufficient_quota). 다시 보내지 않고 이 프로세스의 실제 호출을 모두 멈춘다.
    BaseException이라 단계의 규칙 대체(except Exception)가 삼키지 않는다. 그 오류로 생긴 규칙 대체 결과가 저장되지 않게."""


_QUOTA = {"stopped": False}


def quota_stopped() -> bool:
    return _QUOTA["stopped"]


def _quota_seen(status: int, text: str) -> None:
    if status == 429 and "insufficient_quota" in (text or ""):
        _QUOTA["stopped"] = True
        raise QuotaExhausted("OpenAI 크레딧 부족(insufficient_quota). 재시도하지 않고 실제 호출을 모두 멈춤")


def _quota_request(_req: Any) -> None:
    if _QUOTA["stopped"]:
        raise QuotaExhausted("크레딧 부족으로 실제 호출을 멈춘 뒤라 보내지 않음")


def _quota_response(resp: Any) -> None:
    if resp.status_code == 429:
        resp.read()
        _quota_seen(resp.status_code, resp.text)


async def _aquota_request(_req: Any) -> None:
    _quota_request(_req)


async def _aquota_response(resp: Any) -> None:
    if resp.status_code == 429:
        await resp.aread()
        _quota_seen(resp.status_code, resp.text)


def quota_http_client(*, sync: bool = True) -> Any:
    """크레딧 부족을 잡는 HTTP 클라이언트(SDK 기본 설정 유지). OpenAIProvider(stop_on_quota=True)만 쓴다."""
    import openai

    if sync:
        return openai.DefaultHttpxClient(event_hooks={"request": [_quota_request], "response": [_quota_response]})
    return openai.DefaultAsyncHttpxClient(event_hooks={"request": [_aquota_request], "response": [_aquota_response]})


# --------------------------------------------------------------------------- OpenAI
#
# 모델 클라이언트는 이 파일에서만 만든다(tests/test_model_paths.py가 다른 곳에서 만들면 실패시킨다). 그래야 모든 호출이
# LLM 계층(호출 전 비용 검사, 호출·비용 상한, 분당 제한, 호출 기록)을 거친다.


def openai_client(*, base_url: str | None = None, max_retries: int = 3, http_client: Any = None,
                  timeout: float | None = None) -> Any:
    """동기 OpenAI 클라이언트. OpenAIProvider와 실제 API 시험(scripts/api_check.py)만 쓴다. timeout이 없으면 SDK 기본."""
    try:
        import openai
    except ImportError as e:  # pragma: no cover
        raise ProviderError("openai 패키지가 없습니다: pip install -e '.[openai]'") from e
    kw: dict[str, Any] = {"max_retries": max_retries}
    if timeout:
        kw["timeout"] = timeout
    if base_url:
        kw["base_url"] = base_url
    if http_client is not None:
        kw["http_client"] = http_client
    return openai.OpenAI(**kw)


def async_openai_client(*, base_url: str | None = None, max_retries: int = 3, http_client: Any = None,
                        timeout: float | None = None) -> Any:
    """비동기 OpenAI 클라이언트. 에이전트 모델(OpenAIProvider.agent_model)만 쓴다."""
    from openai import AsyncOpenAI

    kw: dict[str, Any] = {"max_retries": max_retries}
    if timeout:
        kw["timeout"] = timeout
    if base_url:
        kw["base_url"] = base_url
    if http_client is not None:
        kw["http_client"] = http_client
    return AsyncOpenAI(**kw)


class OpenAIProvider:
    name = "openai"
    handles_http_retries = True

    def __init__(self, model: str, *, base_url: str | None = None, max_output_tokens: int = 16000,
                 client: Any = None, http_retries: int = 3, async_http_client: Callable[[], Any] | None = None,
                 timeout: float | None = None, stop_on_quota: bool = False):
        """async_http_client: 에이전트 모델의 비동기 HTTP 클라이언트를 만드는 함수(실제 API 시험이 요청을 기록할 때만).
        stop_on_quota: 크레딧 부족(insufficient_quota)이면 재시도하지 않고 QuotaExhausted로 모두 멈춤(AX_STOP_ON_QUOTA)."""
        self.model = model
        self.max_output_tokens = max_output_tokens
        self.base_url = base_url
        self.http_retries = http_retries
        if stop_on_quota and async_http_client is None:
            async_http_client = lambda: quota_http_client(sync=False)   # noqa: E731
        self._async_http = async_http_client
        self.timeout = timeout
        # 추론 강도를 받는지. None은 아직 모름. 받지 않는 모델이면 첫 400 오류 뒤 False로 두고 다시는 보내지 않는다
        self.supports_reasoning: bool | None = None
        # 429, 5xx, 연결 오류는 SDK가 Retry-After를 지키며 다시 보낸다
        self._client = client if client is not None else openai_client(
            base_url=base_url, max_retries=http_retries, timeout=timeout,
            http_client=quota_http_client() if stop_on_quota else None)

    def agent_model(self, model: str) -> Any:
        """오케스트레이터 에이전트(Agents SDK)용 모델. 부를 때마다 새 비동기 클라이언트(이벤트 루프마다 하나).
        응답 저장(store)과 추적은 boundary.agents_setup.run_config가 끈다. LLM.agent_model로만 부른다."""
        from agents import OpenAIResponsesModel

        http = self._async_http() if self._async_http else None
        return OpenAIResponsesModel(model=model, openai_client=async_openai_client(
            base_url=self.base_url, max_retries=self.http_retries, http_client=http, timeout=self.timeout))

    def structured(self, *, system: str, user: str, schema: type[T], model: str | None = None,
                   effort: str | None = None, max_output_tokens: int | None = None) -> tuple[T, dict[str, Any]]:
        kwargs: dict[str, Any] = dict(
            model=model or self.model,
            instructions=system,
            input=user,
            text_format=schema,
            max_output_tokens=max_output_tokens or self.max_output_tokens,
            # Responses API는 store를 빼면 true로 보고 응답을 OpenAI 쪽에 30일 이상 저장한다.
            # 본선에서는 주최 측 실데이터를 보내므로 항상 끈다. 이전 응답을 이어 쓰는 기능(previous_response_id)은 쓰지 않는다.
            store=False,
        )
        name = kwargs["model"]
        if effort and self.supports_reasoning is not False and reasoning_allowed(name):
            kwargs["reasoning"] = {"effort": effort}
        try:
            resp = self._client.responses.parse(**kwargs)
        except Exception as e:
            # 추론 강도를 받지 않는 모델이면 한 번만 빼고 다시 보낸다(그 모델만 다시는 보내지 않음)
            if "reasoning" in kwargs and getattr(e, "status_code", None) == 400 and "reasoning" in str(e).lower():
                _NO_REASONING_SEEN.add(name)
                if name == self.model:
                    self.supports_reasoning = False
                kwargs.pop("reasoning")
                resp = self._client.responses.parse(**kwargs)
            else:
                raise
        usage = _openai_usage(resp)
        parsed = resp.output_parsed
        if parsed is None:
            if (reason := _openai_refusal(resp)) is not None:
                raise ProviderRefusal(f"OpenAI가 응답을 거절했습니다: {reason}", usage=usage)
            details = getattr(resp, "incomplete_details", None)
            if getattr(resp, "status", None) == "incomplete":
                why = getattr(details, "reason", None)
                if why == "max_output_tokens":
                    raise ProviderError("출력이 max_output_tokens에서 잘렸습니다. AX_MAX_OUTPUT_TOKENS를 늘리세요.",
                                        usage=usage)
                raise ProviderError(f"OpenAI 응답이 끝나지 않았습니다 (reason={why})", usage=usage)
            raise ProviderError(f"OpenAI 응답을 {schema.__name__}로 파싱하지 못했습니다", retryable=True, usage=usage)
        if effort and "reasoning" in kwargs:
            self.supports_reasoning = True
        return parsed, usage


class WebSearchOut(BaseModel):
    """web_search 한 번의 결과(8부). 링크는 citations(url_citation 주석)와 sources(web_search_call.action.sources)에서만."""
    text: str = ""
    citations: list[dict] = []          # {url, title, start_index, end_index} (위치는 text 안, 17부)
    sources: list[dict] = []            # {url}
    calls: int = 0                      # web_search_call 수(과금 단위)


def parse_web_search(resp: Any) -> WebSearchOut:
    """Responses API 응답에서 본문, url_citation 주석, 검색 출처, 검색 호출 수를 꺼낸다. 본문 속 주소는 따로 뽑지 않는다."""
    out = WebSearchOut()
    texts: list[str] = []
    offset = 0                                      # 합친 본문 안에서 이 조각이 시작하는 곳(인용 위치를 합친 본문 기준으로)
    for item in getattr(resp, "output", None) or []:
        kind = getattr(item, "type", None)
        if kind == "web_search_call":
            out.calls += 1
            action = getattr(item, "action", None)
            for src in getattr(action, "sources", None) or []:
                u = getattr(src, "url", None) if not isinstance(src, dict) else src.get("url")
                if u:
                    out.sources.append({"url": u})
        elif kind == "message":
            for part in getattr(item, "content", None) or []:
                if getattr(part, "type", None) == "output_text":
                    txt = getattr(part, "text", "") or ""
                    texts.append(txt)
                    for a in getattr(part, "annotations", None) or []:
                        if getattr(a, "type", None) == "url_citation" and getattr(a, "url", None):
                            s, e = getattr(a, "start_index", None), getattr(a, "end_index", None)
                            out.citations.append({"url": a.url, "title": getattr(a, "title", "") or "",
                                                  "start_index": None if s is None else offset + int(s),
                                                  "end_index": None if e is None else offset + int(e)})
                    offset += len(txt) + 1
    out.text = "\n".join(texts)
    return out


def _openai_web_search(self, *, system: str, query: str, model: str | None = None, effort: str | None = None,
                       max_output_tokens: int | None = None, max_tool_calls: int | None = None) -> tuple[WebSearchOut, dict[str, Any]]:
    """web_search 도구로 한 번 묻는다(8부). gpt-5 계열은 추론 강도 minimal에서 검색을 못 하므로 low 이상."""
    eff = effort if effort and effort != "minimal" else "low"
    kwargs: dict[str, Any] = dict(model=model or self.model, instructions=system, input=query,
                                  tools=[{"type": "web_search"}], include=["web_search_call.action.sources"],
                                  max_output_tokens=max_output_tokens or self.max_output_tokens, store=False,
                                  reasoning={"effort": eff})
    if max_tool_calls:                  # 17부 후속: 원인 하나당 검색 호출 상한(한 요청이 검색을 여러 번 하는 것을 막음)
        kwargs["max_tool_calls"] = int(max_tool_calls)
    resp = self._client.responses.create(**kwargs)
    return parse_web_search(resp), _openai_usage(resp)


OpenAIProvider.web_search = _openai_web_search


# --------------------------------------------------------------------------- Anthropic


class AnthropicProvider:
    name = "anthropic"
    handles_http_retries = True

    def __init__(self, model: str, *, fallbacks: bool = False, max_output_tokens: int = 16000, client: Any = None,
                 http_retries: int = 3):
        self.model = model
        self.fallbacks = fallbacks
        self.max_output_tokens = max_output_tokens
        if client is None:
            try:
                import anthropic
            except ImportError as e:  # pragma: no cover
                raise ProviderError("anthropic 패키지가 없습니다: pip install -e '.[anthropic]'") from e
            client = anthropic.Anthropic(max_retries=http_retries)
        self._client = client

    def structured(self, *, system: str, user: str, schema: type[T], model: str | None = None,
                   effort: str | None = None, max_output_tokens: int | None = None) -> tuple[T, dict[str, Any]]:
        # effort는 아직 Claude 쪽에 연결하지 않았다. 본선 에이전트 경로는 OpenAI로 고정이다
        kwargs: dict[str, Any] = {}
        if self.fallbacks:
            # 안전 분류기 거절 시 서버가 알아서 다른 모델로 다시 처리 (beta)
            kwargs["extra_headers"] = {"anthropic-beta": "server-side-fallback-2026-07-01"}
            kwargs["extra_body"] = {"fallbacks": "default"}
        resp = self._client.messages.parse(
            model=model or self.model,
            max_tokens=max_output_tokens or self.max_output_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_format=schema,
            **kwargs,
        )
        if resp.stop_reason == "refusal":
            raise ProviderRefusal(f"Claude가 응답을 거절했습니다: {getattr(resp, 'stop_details', None)}")
        if resp.stop_reason == "max_tokens":
            raise ProviderError("출력이 max_tokens에서 잘렸습니다. AX_MAX_OUTPUT_TOKENS를 늘리세요.")
        parsed = resp.parsed_output
        if parsed is None:
            raise ProviderError(f"Claude 응답을 {schema.__name__}로 파싱하지 못했습니다", retryable=True)
        usage = getattr(resp, "usage", None)
        return parsed, {
            "input_tokens": getattr(usage, "input_tokens", None),
            "output_tokens": getattr(usage, "output_tokens", None),
        }


# --------------------------------------------------------------------------- Fake

Responder = Callable[[str, str, type[BaseModel]], BaseModel | dict]


_NO_REASONING_SEEN: set[str] = set()


def reasoning_allowed(model: str) -> bool:
    """모델별로 추론 강도를 보낼지(11/24 C-추가3). AX_NO_REASONING_MODELS="모델,모델"에 든 모델과, 400 오류로 받지 않는다고 확인된
    모델에는 보내지 않는다. 날짜가 붙은 스냅숏 이름은 앞부분으로 맞춘다."""
    import os

    names = {x.strip() for x in (os.getenv("AX_NO_REASONING_MODELS") or "").split(",") if x.strip()} | _NO_REASONING_SEEN
    return not any(model == n or model.startswith(n + "-") for n in names)


class FakeProvider:
    """네트워크 없이 동작하는 공급자.

    responders에 스키마 이름(또는 스키마 클래스)별 응답을 등록하면 그것을 쓰고,
    없으면 스키마를 보고 그럴듯한 기본값을 채운 객체를 만든다.
    응답 값으로는 BaseModel, dict, 또는 (system, user, schema)를 받는 함수를 줄 수 있다.
    """

    name = "fake"
    handles_http_retries = False

    def __init__(self, model: str = "fake-1", responders: dict[Any, Any] | None = None):
        self.model = model
        self.responders: dict[str, Any] = {}
        self.calls: list[dict[str, Any]] = []
        for k, v in (responders or {}).items():
            self.register(k, v)

    def register(self, schema: type[BaseModel] | str, response: Any) -> None:
        key = schema if isinstance(schema, str) else schema.__name__
        self.responders[key] = response

    def structured(self, *, system: str, user: str, schema: type[T], model: str | None = None,
                   effort: str | None = None, max_output_tokens: int | None = None) -> tuple[T, dict[str, Any]]:
        self.calls.append({"system": system, "user": user, "schema": schema.__name__,
                           "model": model or self.model, "effort": effort, "max_output_tokens": max_output_tokens})
        r = self.responders.get(schema.__name__)
        if r is None:
            out = synthesize(schema)
        else:
            if callable(r) and not isinstance(r, BaseModel) and not isinstance(r, type):
                r = r(system, user, schema)
            out = schema.model_validate(r.model_dump() if isinstance(r, BaseModel) else r)
        return out, {"input_tokens": 0, "output_tokens": 0}


def synthesize(schema: type[T]) -> T:
    """스키마의 필수 필드를 타입에 맞는 자리표시 값으로 채운다."""
    data = {}
    for name, field in schema.model_fields.items():
        if not field.is_required():
            continue
        data[name] = _placeholder(field.annotation, name)
    return schema.model_validate(data)


def _placeholder(tp: Any, name: str) -> Any:
    origin = typing.get_origin(tp)
    args = typing.get_args(tp)
    if origin is typing.Annotated:
        return _placeholder(args[0], name)
    if origin in (typing.Union, types.UnionType):
        non_none = [a for a in args if a is not type(None)]
        return _placeholder(non_none[0], name) if non_none else None
    if origin is typing.Literal:
        return args[0]
    if origin in (list, set, tuple, frozenset):
        return [_placeholder(args[0], name)] if args else []
    if origin is dict:
        return {}
    if isinstance(tp, type):
        if issubclass(tp, BaseModel):
            return synthesize(tp).model_dump()
        if issubclass(tp, enum.Enum):
            return next(iter(tp)).value
        if issubclass(tp, datetime.datetime):
            return datetime.datetime.now().isoformat()
        if issubclass(tp, datetime.date):
            return datetime.date.today().isoformat()
        if issubclass(tp, bool):
            return True
        if issubclass(tp, int):
            return 1
        if issubclass(tp, float):
            return 0.5
        if issubclass(tp, str):
            return f"<{name}>"
    return None
