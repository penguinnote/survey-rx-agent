"""기본 가림 (M2). LLM에 나가는 열 요약에 개인정보가 남지 않게 한다.

M4에서 전체 마스킹과 경계 장치를 만들 때 이 모듈을 출발점으로 쓴다.

- 값 안의 전화번호, 이메일, 주민번호 형태는 정규식으로 가린다.
- 이름은 두 경로로 가린다.
  - 열 이름에 이름, 성명, 대표자, 담당자, 고객명이 들어가면 그 열 값을 전부 가린다.
  - 값 안에 'OOO님', '성명: OOO' 같은 패턴이 있으면 그 부분을 가린다.
  - 열 이름 없이 값만 보고 이름을 알아내는 일은 오탐이 많아 하지 않는다.
- 상호, 업체명, 거래처명, 매장명 열은 가명 ID로 바꾼다. 대응표는 로컬에만 둔다.
- 주소 열은 값을 전부 가린다.
"""

from __future__ import annotations

import re
from typing import Literal

NAME_KEYWORDS = ("이름", "성명", "대표자", "담당자", "고객명", "대표")      # '대표'는 결함 시험(11/20)에서 더함
BUSINESS_KEYWORDS = ("상호", "업체명", "거래처명", "매장명")
ADDRESS_KEYWORDS = ("주소",)

NAME_MASK = "[이름]"
ADDRESS_MASK = "[주소]"
PHONE_MASK = "[전화번호]"
EMAIL_MASK = "[이메일]"
RRN_MASK = "[주민번호]"

SensitiveKind = Literal["name", "business", "address"]

_RRN = re.compile(r"(?<![\dA-Za-z/._=#:-])\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])[-\s]?[1-8]\d{6}(?!\d)")
_PHONE = re.compile(r"(?<!\d)(?:\+82[-.\s]?)?(?:01[016789]|02|0[3-6][1-5]|070|080)[-.\s)]?\d{3,4}[-.\s]?\d{4}(?!\d)")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_TITLES = "고객님|사장님|대표님|원장님|실장님|팀장님|부장님|과장님|차장님|대리님|주임님|매니저님|님|씨"
_NAME_WITH_TITLE = re.compile(rf"(?<![가-힣])(?P<name>[가-힣]{{2,4}})(?P<sp>\s?)(?P<title>{_TITLES})")
# 호칭 앞이 사람 이름이 아니라 호칭이나 보통 명사인 경우 ('사장님', '고객님', '선생님', '기사님')
_NOT_NAMES = {"사장", "고객", "대표", "원장", "실장", "팀장", "부장", "과장", "차장", "대리", "주임", "매니저", "선생",
              "기사", "손", "회원", "점장", "직원", "담당", "본부장", "이사", "상무", "전무", "사모", "어르신", "여러분",
              # 역할을 뜻하는 '~자' 낱말 ('담당자님'). 참조 표 문장 전체로 오탐 시험을 돌려 찾았다
              "담당자", "관리자", "책임자", "운영자", "사업자", "대표자", "작성자", "신청자", "응답자", "구매자",
              "이용자", "참여자", "수신자", "판매자", "점주", "가맹점주", "협력사", "거래처", "제휴처"}
# 쌍점이 있는 꼬리표('성명: 홍길동')는 뒤의 2~4글자를 이름으로 본다
_LABELED_NAME = re.compile(r"(이름|성명|대표자|담당자|고객명|작성자)(\s*[:：]\s*)[가-힣]{2,4}(?![가-힣])")
# 띄어쓰기만 있는 꼬리표('담당자 박철수와')는 흔한 성으로 시작하는 세 글자에 조사가 붙거나 끝날 때만 이름으로 본다.
# '담당자 의견', '이름 규칙' 같은 보통 낱말을 이름으로 가리지 않기 위해서다
_SURNAMES = "김이박최정강조윤장임한오서신권황안송류전홍고문양손배백허유남심노하곽성차주우구민진나지엄채원천방공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용"
_PARTICLE = r"(?:와|과|이|가|은|는|을|를|의|에게|께서|께|님|씨|도|만|한테)?"
_SPACED_NAME = re.compile(rf"(대표자|담당자|작성자)(\s+)(?P<name>[{_SURNAMES}][가-힣]{{2}})(?={_PARTICLE}(?![가-힣]))")
# 성으로 쓰이는 글자로 시작하지만 사람 이름이 아닌 낱말 ('담당자 변경에 따른', '담당자 부재로').
# 실제 모델 시험에서 오케스트레이터의 이유 '담당자 변경에 따른 연락 저하'를 이름으로 가려 출력이 막힌 일이 있었다
_NOT_SPACED_NAMES = ("변경", "교체", "변동", "부재", "공석", "연락", "정리", "조사", "이동", "확인", "요청", "문의", "안내",
                     "방문", "회신", "응대", "배정", "지정", "교육", "신규", "미정", "전환", "등록", "선임", "임명", "채용",
                     "퇴사", "휴가", "출장", "상담", "면담", "보고", "기록", "의견", "부서", "정보", "명단", "연결", "책임",
                     "인수", "인계", "이관", "이직", "전근", "변화", "지원", "소통", "응답", "반응", "주도", "주관", "관리")


def _norm(s: str) -> str:
    return re.sub(r"[\s_\-./()]+", "", s)


def sensitive_kind(column: str) -> SensitiveKind | None:
    """열 이름으로 가림 종류를 정한다. 상호류를 이름류보다 먼저 본다 ('업체명'에 '명'만 겹치는 일 방지)."""
    c = _norm(column)
    if any(k in c for k in BUSINESS_KEYWORDS):
        return "business"
    if any(k in c for k in NAME_KEYWORDS):
        return "name"
    if any(k in c for k in ADDRESS_KEYWORDS):
        return "address"
    return None


def mask_strong(value: str) -> str:
    """형태가 분명한 개인정보만 가린다. 주민번호, 이메일, 전화번호. 주민번호를 전화번호보다 먼저 본다."""
    if not value:
        return value
    s = _RRN.sub(RRN_MASK, value)
    s = _EMAIL.sub(EMAIL_MASK, s)
    return _PHONE.sub(PHONE_MASK, s)


# 자기소개('최가상 사장입니다'). 결함 시험(11/20)에서 사전에 없는 대표 이름이 모델로 갔다. 흔한 성으로 시작하는 2~3글자만
_SELF_INTRO = re.compile(rf"(?<![가-힣])(?P<name>[{_SURNAMES}][가-힣]{{1,2}})(?P<sp>\s?)(?P<title>사장|대표|원장|점장|실장)"
                         r"(?=입니다|이에요|예요|인데요|이고요|이요)")


def mask_names(value: str) -> str:
    """일반 이름 규칙. '성명: OOO', '담당자 OOO와', 'OOO님', 'OOO 사장입니다'. 사전 없이 모양으로만 보므로 오탐이 있을 수 있다."""
    if not value:
        return value
    s = _LABELED_NAME.sub(lambda m: f"{m.group(1)}{m.group(2)}{NAME_MASK}", value)
    s = _SELF_INTRO.sub(_name_with_title, s)
    s = _SPACED_NAME.sub(_spaced_name, s)
    return _NAME_WITH_TITLE.sub(_name_with_title, s)


def mask_text(value: str) -> str:
    """값 안의 개인정보 형태를 가린다. 분명한 형태를 먼저, 이름 규칙을 나중에."""
    return mask_names(mask_strong(value))


def _spaced_name(m: re.Match) -> str:
    if m.group("name")[:2] in _NOT_SPACED_NAMES:
        return m.group(0)
    return f"{m.group(1)}{m.group(2)}{NAME_MASK}"


def _name_with_title(m: re.Match) -> str:
    name = m.group("name")
    if name in _NOT_NAMES or any(name.endswith(w) for w in _NOT_NAMES if len(w) >= 2):
        return m.group(0)
    return NAME_MASK + m.group("sp") + m.group("title")


class Pseudonymizer:
    """상호를 가명 ID로 바꾼다. 같은 상호는 같은 ID가 된다.

    대응표(mapping)는 실행 산출물로 로컬 SQLite에만 저장하고 LLM에는 보내지 않는다.
    5단계에서 거래처 상호를 복원할 때 이 표를 쓴다.
    """

    def __init__(self, mapping: dict[str, str] | None = None, prefix: str = "ACC"):
        self.prefix = prefix
        self.mapping: dict[str, str] = dict(mapping or {})

    def __call__(self, name: str) -> str:
        key = " ".join(str(name).split())
        if not key:
            return ""
        if key not in self.mapping:
            self.mapping[key] = f"{self.prefix}-{len(self.mapping) + 1:04d}"
        return self.mapping[key]

    def restore(self, pid: str) -> str | None:
        for k, v in self.mapping.items():
            if v == pid:
                return k
        return None


def mask_cell(value: str, kind: SensitiveKind | None, pseudo: Pseudonymizer) -> str:
    """열 종류에 맞춰 값 하나를 가린다."""
    if value == "":
        return value
    if kind == "name":
        return NAME_MASK
    if kind == "address":
        return ADDRESS_MASK
    if kind == "business":
        return pseudo(value)
    return mask_text(value)
