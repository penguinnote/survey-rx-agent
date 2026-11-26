"""시연용 가상 사업자 (11/22 밤, 고정본 재생성). 실제 인터뷰어의 질문 뜻에 맞춰 정해 둔 답을 고른다. 모델은 부르지 않는다.

가상 고객 쪽은 정해진 답을 쓴다(실제 모델은 우리 에이전트 쪽만). 예전 가상 사업자는 질문과 상관없이 그 거래처의 학습 기간
자유응답을 차례로 냈다. 실제 인터뷰어는 '몇 번', '언제부터', '셋 중 무엇' 같은 질문을 하므로, 질문 뜻으로 답을 고른다.

- 끝내는 말(물음표 없음, 감사·전달) → 답하지 않음(None)
- 고르기 질문('…중에 가장 가까운 게') → 첫 보기(코드가 가설 원인 영역을 맨 앞에 둔다)
- 횟수·빈도·양('몇', '얼마나', '며칠', '자주', '어느 정도') → 정해 둔 횟수 답
- 시기('언제', '시기', '시점', '시간대') → 정해 둔 시기 답
- 그 밖(무엇, 어떤, 어떻게, 있나요) → 학습 기간 자유응답을 차례로, 다 쓰면 '잘 모르겠어요'
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

COUNT_ANSWER = "한 달에 서너 번쯤 그래요"
WHEN_ANSWER = "두 달쯤 전부터 그랬어요"
UNKNOWN = "잘 모르겠어요"

_CHOICE = re.compile(r"(.+?)\s*중에\s*(?:가장|제일)?\s*가까운")
_COUNT = re.compile(r"몇|얼마나|며칠|자주|횟수|빈도|어느\s*정도|건수가|퍼센트")
_WHEN = re.compile(r"언제|시기|시점|시간대")


def intent(question: str) -> str:
    """질문 뜻: 끝 | 고르기 | 횟수 | 시기 | 열린."""
    q = (question or "").strip()
    if "?" not in q:
        return "끝"
    body = q.split(". ")[-1] if ". " in q else q           # 넘기는 답이 앞에 붙은 질문은 뒷부분으로 본다
    if _CHOICE.search(body):
        return "고르기"
    if _WHEN.search(body):
        return "시기"
    if _COUNT.search(body):
        return "횟수"
    return "열린"


def choice_of(question: str) -> str:
    m = _CHOICE.search(question.split(". ")[-1])
    first = m.group(1).split(",")[0].strip() if m else ""
    return f"{first} 쪽이 제일 가까워요" if first else UNKNOWN


@dataclass
class VirtualOwner:
    """그 거래처의 학습 기간 자유응답(answers)으로 답하는 가상 사업자."""

    answers: list[str]
    used: int = 0
    log: list[tuple[str, str, str]] = field(default_factory=list)     # (질문, 뜻, 답)

    def reply(self, question: str) -> str | None:
        kind = intent(question)
        if kind == "끝":
            return None
        if kind == "고르기":
            out = choice_of(question)
        elif kind == "횟수":
            out = COUNT_ANSWER
        elif kind == "시기":
            out = WHEN_ANSWER
        elif self.used < len(self.answers):
            out = self.answers[self.used]
            self.used += 1
        else:
            out = UNKNOWN
        self.log.append((question, kind, out))
        return out
