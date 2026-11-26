"""화면 글의 영어 내부 값을 한국어로 (11/22 21부). 저장된 실행(고정본)의 글도 화면에서 바꿔 보인다.

- 근거 글의 표준 칸 이름: 'quantity 40.0; amount 480000.0' → '수량 40, 금액 480,000원'
- 도구 인자: {"customer_code": "S-101"} → '거래처 S-101'
- 만든 이·승인자: 'demo_seed' → '시연 DB 만들기(자동)'
- 모델 작업 이름: 'brief_review' → '방문 브리핑 검토'
"""

from __future__ import annotations

import re
from typing import Any

FIELD_KO = {"customer_code": "거래처", "customer_type": "고객 유형", "quantity": "수량", "amount": "금액", "prints": "출력",
            "device_id": "기기", "order_date": "주문일", "item": "품목", "round": "회차", "question_id": "문항",
            "region": "지역", "period": "기간", "code": "거래처", "segment": "세그먼트"}
WHO_KO = {"demo_seed": "시연 DB 만들기(자동)", "캐시 채우기": "응답 캐시 채우기(자동)", "append": "이어 붙이기(자동)"}
TASK_KO = {"brief": "방문 브리핑", "brief_review": "방문 브리핑 검토", "cases_plan": "시장 사례 검색어 정하기",
           "cases_search": "시장 사례 검색", "cases_extract": "시장 사례 뽑기", "cases_relevance": "시장 사례 관련도 검토",
           "cases_line": "시장 사례 한 줄", "cases_review": "시장 사례 검토", "map": "열 매핑", "knowledge": "지식 추출",
           "cause_coding": "원인 코딩", "orchestrate": "오케스트레이터", "interview": "인터뷰", "prescribe": "처방 조합",
           "card": "처방 카드", "review": "검토 에이전트", "evaluate": "평가", "actionplan": "안내문",
           "questionnaire": "다음 회차 설문", "changes": "달라진 점 요약", "lineless_table": "선 없는 표 정리"}

_QTY = re.compile(r"\bquantity ([0-9]+(?:\.[0-9]+)?)")
_AMT = re.compile(r"\bamount ([0-9]+(?:\.[0-9]+)?)")


def _num(s: str) -> str:
    v = float(s)
    return f"{int(v):,}" if v.is_integer() else f"{v:,.1f}"


def plain_fields(text: str) -> str:
    """근거 글 속 'quantity 40.0; amount 480000.0'을 '수량 40, 금액 480,000원'으로."""
    if not text or ("quantity" not in text and "amount" not in text):
        return text or ""
    t = _QTY.sub(lambda m: f"수량 {_num(m.group(1))}", text)
    t = _AMT.sub(lambda m: f"금액 {_num(m.group(1))}원", t)
    return t.replace("; 금액", ", 금액")


def args_text(args: dict[str, Any] | None) -> str:
    """도구 인자를 '거래처 S-101' 꼴로."""
    return ", ".join(f"{FIELD_KO.get(k, k)} {v}" for k, v in (args or {}).items()) or "인자 없음"


def who(by: str | None) -> str:
    """만든 이·승인자 이름. 자동 처리 이름은 한국어로."""
    return WHO_KO.get(str(by or "").strip(), str(by or "").strip())


def task(name: str | None) -> str:
    return TASK_KO.get(str(name or ""), str(name or ""))


def plain_events(text: str) -> str:
    """사건 글 속 '(demo_seed)' 같은 자동 처리 이름."""
    for k, v in WHO_KO.items():
        text = text.replace(f"({k})", f"({v})")
    return text
