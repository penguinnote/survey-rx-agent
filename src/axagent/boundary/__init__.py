"""경계 장치 (M4). 모델로 나가고 들어오는 모든 글이 거치는 곳.

- masker: 실행별 가림기 (정규식 + 이 실행에서 알게 된 실제 값 사전), 상호 복원
- quoting: 자유응답을 <data> 태그로 감싸기
- guard: 금지 표현 검사 (할인 약속, 개인정보 요구는 막음)
- agents_setup: Agents SDK 추적 끄기, 가드레일, 도구 반환 가림
"""

from axagent.boundary.guard import CheckedOutput, Guard, OutputBlocked, Violation, check_output
from axagent.boundary.masker import Masker, Vocabulary, mask_patterns, normalize_business
from axagent.boundary.quoting import DATA_RULE, neutralize, quote, quote_items, with_data_rule

__all__ = [
    "CheckedOutput", "Guard", "OutputBlocked", "Violation", "check_output",
    "Masker", "Vocabulary", "mask_patterns", "normalize_business",
    "DATA_RULE", "neutralize", "quote", "quote_items", "with_data_rule",
]
