"""가상 회사 문서 만들기 (M11 시험용). HWPX(컨설팅 기록), DOCX(사례집, 지난 설문지). 모두 가상이다.

정답(scoring.GOLD_CASES)을 심었다. 평가 기간 사례 1건, 날짜 없는 결과 사례 1건이 들어 있다.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

HP = "http://www.hancom.co.kr/hwpml/2011/paragraph"

# 컨설팅 기록 (HWPX). 표지에 작성일 2026-01-20. 절마다 날짜가 있고 마지막 절은 평가 기간(2026-03 이후)
CONSULT = [
    "가상 거래처 컨설팅 기록",
    "작성일: 2026년 1월 20일",
    "1. 키오스크 S-101 인화지 공급",
    "2025년 11월 10일 방문. 인화지 주문 후 열흘 넘게 걸린다는 불만. 원인은 소모품 공급 지연으로 봄.",
    "조치: 발주 주기를 2주에서 1주로 조정. 결과: 12월 출력량 18% 회복, 성공.",
    "2. 사진관 S-102 상권 변화",
    "2025년 12월 5일 방문. 근처에 셀프 사진관이 생겨 젊은 손님이 줄었다고 함.",
    "조치: 대형 인화 상품을 매장 앞에 진열. 결과: 1월 매출 변화 없음, 실패.",
    "3. 예식장 B-201 필름 부족",
    "2026년 3월 15일 방문. 하객이 많아 필름이 중간에 모자람.",
    "조치: 행사 규모별 필름 수량 안내. 결과: 4월 행사에서 부족 없음, 성공.",
]
# 사례집 (DOCX). 표지 날짜 없음. 사례 하나는 날짜가 있고, 하나는 날짜가 없다
CASEBOOK = [
    "영업 사례집",
    "■ 기기 고장 대응",
    "2025.10.03 키오스크 사업자 S-103. 기계가 하루에 몇 번씩 멈춰 손님이 돌아감. 조치: 수리 기사 방문 주기를 월 1회로 정기화. 결과: 고장 신고 절반으로 감소, 성공.",
    "■ 본사 지원 불만",
    "제휴처 B-202. 문의하면 답이 늦다는 불만. 조치: 담당자 직통 연락망 안내. 결과: 재문의 줄어 성공.",
    "■ 결과 없는 사례",
    "2025년 9월 1일 개인 고객 대상. 필름 값이 부담된다는 응답이 많음. 조치: 기한 있는 필름 쿠폰 발송 검토.",
]
QUESTIONNAIRE = [
    "2025년 하반기 거래처 설문지",
    "작성일 2025-12-01",
    "담당자: 김가상 010-0000-7777",
    "1. 최근 한 달 인화지 주문 후 받기까지 며칠 걸렸나요?",
    "2. 키오스크 고장으로 영업을 멈춘 날이 한 달에 며칠인가요?",
    "3. 본사 문의 응대 속도는 어떻게 느끼시나요? (1~5)",
]

PLANTED = ["김가상", "010-0000-7777"]
# 정답(GOLD_CASES)과 열쇠말(GOLD_KEYWORDS)은 scripts/scoring.py에 채점 규칙과 함께 고정해 두었다


def write_hwpx(path: Path, paragraphs: list[str]) -> None:
    body = "".join(f"<hp:p><hp:run><hp:t>{p}</hp:t></hp:run></hp:p>" for p in paragraphs)
    section = (f'<?xml version="1.0" encoding="UTF-8"?><hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
               f'xmlns:hp="{HP}">{body}</hs:sec>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", section)


def write_docx(path: Path, paragraphs: list[str]) -> None:
    import docx

    d = docx.Document()
    for p in paragraphs:
        d.add_paragraph(p)
    d.save(str(path))


def write_m11_docs(d: Path) -> list[str]:
    d.mkdir(parents=True, exist_ok=True)
    write_hwpx(d / "컨설팅기록.hwpx", CONSULT)
    write_docx(d / "영업사례집.docx", CASEBOOK)
    write_docx(d / "거래처설문지.docx", QUESTIONNAIRE)
    return [str(d / "컨설팅기록.hwpx"), str(d / "영업사례집.docx"), str(d / "거래처설문지.docx")]
