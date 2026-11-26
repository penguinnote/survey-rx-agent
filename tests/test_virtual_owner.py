"""시연용 가상 사업자 (11/22 밤): 실제 인터뷰어 질문(11/20 실제 모델 시험 기록에서 옮김)의 뜻에 맞춰 답한다."""

from __future__ import annotations

from axagent.decide import interview as iv
from axagent.decide.virtual_owner import COUNT_ANSWER, UNKNOWN, WHEN_ANSWER, VirtualOwner, intent

REAL = {   # 11/20 실제 인터뷰어(gpt-5-mini, gpt-5)가 낸 질문
    "안녕하세요, 요즘 매출이나 운영에서 어떤 불편 있으세요?": "열린",
    "불편함이 언제부터 느껴졌어요?": "시기",
    "최근 한 달에 그런 불편을 겪은 날이 며칠쯤 되나요?": "횟수",
    "그런 문제가 보통 얼마나 자주 생기나요?": "횟수",
    "기계, 소모품 배송, 손님 수 중에 가장 가까운 게 있을까요?": "고르기",
    "기계가 멈추거나 출력 안 될 때가 있나요?": "열린",
    "말씀하신 내용은 담당자에게 전달해서 따로 연락드리겠습니다. 언제부터 예약이나 하객 수가 줄기 시작했나요?": "시기",
    "최근 한 달 기준 행사 횟수는 주당 몇 건인가요?": "횟수",
    "말씀해 주셔서 감사합니다. 담당자에게 잘 전달하겠습니다.": "끝",
    "그런 불편이 하루 중 어느 시간대에 자주 일어나나요?": "시기",
}


def test_intent_of_real_interviewer_questions():
    assert {q: intent(q) for q in REAL} == REAL


def test_owner_answers_by_meaning_and_answers_are_specific():
    o = VirtualOwner(["행사 템플릿이 있으면 좋겠어요", "하객용 템플릿이 없어서 아쉬워요"])
    assert o.reply("안녕하세요, 요즘 어떤 점이 불편하세요?") == "행사 템플릿이 있으면 좋겠어요"
    assert o.reply("한 달에 몇 번쯤 그런가요?") == COUNT_ANSWER and iv.has_specific(COUNT_ANSWER)
    assert o.reply("언제부터 그랬나요?") == WHEN_ANSWER and iv.has_specific(WHEN_ANSWER)
    assert o.reply("템플릿, 가격, 구매처 중에 가장 가까운 게 있을까요?") == "템플릿 쪽이 제일 가까워요"
    assert o.reply("어떤 행사에서 특히 그래요?") == "하객용 템플릿이 없어서 아쉬워요"
    assert o.reply("다른 불편은 없으세요?") == UNKNOWN
    assert o.reply("말씀 감사합니다. 담당자에게 전달하겠습니다.") is None
    assert len(o.log) == 6 and not iv.is_vague(COUNT_ANSWER)


def test_quota_exhausted_stops_without_retry_and_is_not_swallowed(monkeypatch):
    """크레딧 부족(429 insufficient_quota)이면 재시도 없이 멈추고, 그 뒤 요청은 보내지 않는다. 실제 API는 부르지 않는다(가짜 전송)."""
    import httpx2 as httpx
    import pytest

    from axagent.llm import providers as pv

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-dummy")      # 가짜 전송이라 나가지 않음
    sent = []

    def handler(request):
        sent.append(request.url.path)
        return httpx.Response(429, json={"error": {"code": "insufficient_quota", "message": "You exceeded your quota"}})

    http = httpx.Client(transport=httpx.MockTransport(handler),
                        event_hooks={"request": [pv._quota_request], "response": [pv._quota_response]})
    client = pv.openai_client(max_retries=3, http_client=http)
    prov = pv.OpenAIProvider("gpt-5-mini", client=client)
    pv._QUOTA["stopped"] = False
    try:
        with pytest.raises(pv.QuotaExhausted):
            try:
                prov.structured(system="s", user="u", schema=_Schema)
            except Exception:          # 단계의 규칙 대체처럼 Exception만 잡으면 삼키지 못한다
                pytest.fail("QuotaExhausted가 Exception으로 잡힘")
        assert len(sent) == 1 and pv.quota_stopped()
        with pytest.raises(pv.QuotaExhausted):
            prov.structured(system="s", user="u", schema=_Schema)
        assert len(sent) == 1                       # 멈춘 뒤에는 보내지 않음
    finally:
        pv._QUOTA["stopped"] = False


from pydantic import BaseModel  # noqa: E402


class _Schema(BaseModel):
    x: int
