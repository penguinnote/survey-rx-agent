from types import SimpleNamespace

import pytest

from axagent.config import Settings
from axagent.llm import LLM, AnthropicProvider, FakeProvider, LLMError, LLMRefusal, OpenAIProvider
from axagent.llm.client import build_provider
from axagent.llm.providers import ProviderError, ProviderRefusal, synthesize
from axagent.schemas import ActionPlanDraft, PrescriptionDraftList, ReviewVerdict, SurveyDraft


def test_fake_synthesizes_every_llm_schema():
    for schema in (PrescriptionDraftList, ReviewVerdict, SurveyDraft, ActionPlanDraft):
        assert isinstance(synthesize(schema), schema)


def test_fake_registered_response():
    fake = FakeProvider(responders={ReviewVerdict: {"approved": False, "issues": [], "feedback_for_revision": "x"}})
    llm = LLM(fake)
    v = llm.structured(ReviewVerdict, system="s", user="u")
    assert v.approved is False


def test_cache_hits_skip_provider(tmp_path):
    fake = FakeProvider()
    llm = LLM(fake, db_path=tmp_path / "c.sqlite")
    a = llm.structured(ReviewVerdict, system="s", user="u", run_id="r1")
    b = llm.structured(ReviewVerdict, system="s", user="u", run_id="r1")
    assert a == b
    assert len(fake.calls) == 1
    s = llm.usage_summary("r1")
    assert s["calls"] == 2 and s["cache_hits"] == 1


def test_retry_then_fail(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)

    class Broken:
        name, model = "broken", "gpt-5-mini"
        n = 0

        def structured(self, **kw):
            Broken.n += 1
            raise TimeoutError("slow")

    llm = LLM(Broken(), db_path=tmp_path / "c.sqlite", retries=2)
    with pytest.raises(LLMError):
        llm.structured(ReviewVerdict, system="s", user="u")
    assert Broken.n == 3


def test_refusal_is_not_retried():
    class Refuser:
        name, model = "r", "gpt-5-mini"
        n = 0

        def structured(self, **kw):
            Refuser.n += 1
            raise ProviderRefusal("no")

    with pytest.raises(LLMRefusal):
        LLM(Refuser()).structured(ReviewVerdict, system="s", user="u")
    assert Refuser.n == 1


def test_openai_provider_calls_responses_parse():
    verdict = ReviewVerdict(approved=True, issues=[], feedback_for_revision="")
    captured = {}

    def parse(**kw):
        captured.update(kw)
        return SimpleNamespace(output_parsed=verdict, usage=SimpleNamespace(input_tokens=10, output_tokens=5))

    client = SimpleNamespace(responses=SimpleNamespace(parse=parse))
    out, usage = OpenAIProvider("m", client=client).structured(system="S", user="U", schema=ReviewVerdict)
    assert out == verdict and usage["input_tokens"] == 10
    assert captured["text_format"] is ReviewVerdict and captured["instructions"] == "S"
    # 응답을 OpenAI 쪽에 저장하지 않는다 (빼면 기본값 true)
    assert captured["store"] is False


def test_anthropic_provider_handles_refusal_and_parse():
    verdict = ReviewVerdict(approved=True, issues=[], feedback_for_revision="")
    resp = SimpleNamespace(stop_reason="end_turn", parsed_output=verdict,
                           usage=SimpleNamespace(input_tokens=1, output_tokens=2))
    captured = {}

    def parse(**kw):
        captured.update(kw)
        return resp

    client = SimpleNamespace(messages=SimpleNamespace(parse=parse))
    p = AnthropicProvider("claude-opus-5-5", client=client, fallbacks=True)
    out, _ = p.structured(system="S", user="U", schema=ReviewVerdict)
    assert out == verdict
    assert captured["output_format"] is ReviewVerdict
    assert captured["extra_body"] == {"fallbacks": "default"}

    resp.stop_reason = "refusal"
    with pytest.raises(ProviderRefusal):
        p.structured(system="S", user="U", schema=ReviewVerdict)


def test_provider_switch_by_settings():
    s = Settings(provider="fake")
    assert build_provider(s).name == "fake"
    assert Settings(provider="anthropic").resolved_model == "claude-opus-5-5"
    assert Settings(provider="openai", model="custom").resolved_model == "custom"


class _StatusError(Exception):
    def __init__(self, status):
        super().__init__(f"HTTP {status}")
        self.status_code = status


@pytest.mark.parametrize("exc,calls", [
    (_StatusError(401), 1),                       # 인증 오류는 재시도 안 함
    (_StatusError(400), 1),                       # 잘못된 요청
    (ProviderError("출력 잘림"), 1),               # 잘림
    (TypeError("코드 버그"), 1),                    # 코드 버그
    (_StatusError(429), 3),                       # 레이트리밋은 재시도
    (_StatusError(503), 3),
    (ProviderError("파싱 실패", retryable=True), 3),
])
def test_retry_classification(monkeypatch, exc, calls):
    monkeypatch.setattr("time.sleep", lambda s: None)
    n = {"c": 0}

    class P:
        name, model = "p", "gpt-5-mini"

        def structured(self, **kw):
            n["c"] += 1
            raise exc

    with pytest.raises(LLMError):
        LLM(P(), retries=2).structured(ReviewVerdict, system="s", user="u")
    assert n["c"] == calls


def _openai_client(resp):
    return SimpleNamespace(responses=SimpleNamespace(parse=lambda **kw: resp))


def test_openai_refusal_vs_truncation():
    refused = SimpleNamespace(output_parsed=None, status="completed", output=[
        SimpleNamespace(content=[SimpleNamespace(type="refusal", refusal="안 됩니다")])])
    with pytest.raises(ProviderRefusal):
        OpenAIProvider("m", client=_openai_client(refused)).structured(system="S", user="U", schema=ReviewVerdict)

    cut = SimpleNamespace(output_parsed=None, status="incomplete", output=[],
                          incomplete_details=SimpleNamespace(reason="max_output_tokens"))
    with pytest.raises(ProviderError) as e:
        OpenAIProvider("m", client=_openai_client(cut)).structured(system="S", user="U", schema=ReviewVerdict)
    assert not isinstance(e.value, ProviderRefusal) and e.value.retryable is False


def test_anthropic_fallbacks_off_by_default(monkeypatch):
    monkeypatch.delenv("AX_ANTHROPIC_FALLBACKS", raising=False)
    assert Settings().anthropic_fallbacks is False
    captured = {}

    def parse(**kw):
        captured.update(kw)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=ReviewVerdict(
            approved=True, issues=[], feedback_for_revision=""), usage=None)

    AnthropicProvider("claude-opus-5-5", client=SimpleNamespace(messages=SimpleNamespace(parse=parse))).structured(
        system="S", user="U", schema=ReviewVerdict)
    assert "extra_body" not in captured
