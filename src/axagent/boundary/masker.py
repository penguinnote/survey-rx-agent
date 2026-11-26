"""실행별 가림기 (M4). 모델로 나가는 모든 글은 여기를 거친다.

M2의 정규식 가림(ingest/masking.py)에 이 실행에서 알게 된 실제 값 사전을 더한다.
- 이름 열(이름, 성명, 대표자, 담당자, 고객명)의 실제 값이 자유응답에 나오면 [이름]
- 주소 열의 실제 값이 나오면 [주소]
- 상호 열의 실제 값이 나오면 그 상호의 대체 ID (고객 기본 정보로 이어졌으면 고객 코드, 아니면 가명 ID)
사전에 있는 값은 정확히 찾으므로 패턴만 쓸 때보다 놓치는 일이 적다.

정규식으로 더 가리는 것: 사업자등록번호, 카드번호, 계좌번호 형태, 문장 속 도로명과 지번 주소.
대응표(사전)는 로컬 실행 기록에만 두고 모델에 보내지 않는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from axagent.ingest.masking import ADDRESS_MASK, NAME_MASK, mask_names, mask_strong
from axagent.ingest.masking import mask_text as _base_mask_text  # noqa: F401  (다른 모듈 호환)

BIZNO_MASK = "[사업자번호]"
CARD_MASK = "[카드번호]"
ACCOUNT_MASK = "[계좌번호]"

_BIZNO = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{5}(?!\d)")
_CARD = re.compile(r"(?<!\d)\d{4}[- ]\d{4}[- ]\d{4}[- ]\d{4}(?!\d)")
# 숫자 묶음 3~4개, 숫자가 모두 11개 이상인 것만. 날짜(8자리)와 전화번호(먼저 가림)는 걸리지 않는다
_ACCOUNT = re.compile(r"(?<![\d-])\d{2,6}(?:-\d{2,8}){2,3}(?![\d-])")
_ROAD_ADDR = re.compile(
    r"[가-힣]{1,10}(?:특별시|광역시|특별자치시|특별자치도|시|도)\s+"
    r"(?:[가-힣]{1,10}(?:시|군|구)\s+){1,2}"
    r"[가-힣0-9]{1,15}(?:로|길|동|읍|면|리)\s*\d{1,5}(?:-\d{1,5})?(?:번지)?")


def _account(m: re.Match) -> str:
    digits = sum(c.isdigit() for c in m.group(0))
    return ACCOUNT_MASK if digits >= 11 else m.group(0)


def mask_patterns(text: str, names: bool = True) -> str:
    """사전 없이 정규식만으로 가린다. 사업자번호와 카드번호를 전화번호보다 먼저 본다.

    names=False면 일반 이름 규칙은 빼고 형태가 분명한 것만 가린다(출력 가드레일의 '막기' 판단에 쓴다).
    """
    if not text:
        return text
    s = _BIZNO.sub(BIZNO_MASK, text)
    s = _CARD.sub(CARD_MASK, s)
    s = _ROAD_ADDR.sub(ADDRESS_MASK, s)
    s = mask_strong(s)                  # 주민번호, 이메일, 전화번호
    s = _ACCOUNT.sub(_account, s)
    return mask_names(s) if names else s


_CORP = re.compile(r"\(주\)|（주）|㈜|주식회사")


def normalize_business(name: str) -> str:
    """상호 비교용 정리. '(주)', '주식회사', '㈜', 띄어쓰기, 영문 대소문자 차이만 없앤다. 비슷한 이름끼리 잇지는 않는다."""
    s = re.sub(r"\s+", "", str(name or ""))
    s = _CORP.sub("", s)
    return s.lower()


@dataclass
class Vocabulary:
    """이 실행에서 알게 된 실제 값. 로컬에만 저장한다."""

    names: set[str] = field(default_factory=set)
    addresses: set[str] = field(default_factory=set)
    businesses: dict[str, str] = field(default_factory=dict)    # 상호 원문 → 대체 ID

    def to_json(self) -> dict:
        return {"names": sorted(self.names), "addresses": sorted(self.addresses), "businesses": self.businesses}

    @classmethod
    def from_json(cls, d: dict | None) -> Vocabulary:
        d = d or {}
        return cls(set(d.get("names", [])), set(d.get("addresses", [])), dict(d.get("businesses", {})))


class Masker:
    """사전과 정규식으로 가린다. 같은 입력은 늘 같은 결과가 되고, 두 번 가려도 바뀌지 않는다."""

    def __init__(self, vocab: Vocabulary | None = None):
        self.vocab = vocab or Vocabulary()
        self._rules = self._compile()

    def _compile(self) -> list[tuple[re.Pattern, str]]:
        rules: list[tuple[str, str]] = []
        for raw, rid in self.vocab.businesses.items():
            for variant in {raw.strip(), _CORP.sub("", raw).strip()}:
                if len(variant) >= 2:
                    rules.append((variant, rid))
        rules += [(a.strip(), ADDRESS_MASK) for a in self.vocab.addresses if len(a.strip()) >= 4]
        out = []
        # 긴 값부터 바꾼다 (짧은 값이 긴 값의 일부를 먼저 바꾸지 않게)
        for value, rep in sorted(set(rules), key=lambda x: -len(x[0])):
            out.append((re.compile(re.escape(value).replace(r"\ ", r"\s*")), rep))
        for name in sorted(self.vocab.names, key=len, reverse=True):
            name = name.strip()
            if len(name) >= 3:
                out.append((re.compile(re.escape(name)), NAME_MASK))
            elif len(name) == 2:
                # 두 글자 이름은 흔한 낱말과 겹치기 쉬워, 뒤에 한글이 바로 붙지 않거나 호칭이 올 때만 바꾼다
                out.append((re.compile(rf"(?<![가-힣]){re.escape(name)}(?=님|씨|\s|$|[^가-힣])"), NAME_MASK))
        return out

    def _dictionary(self, text: str) -> str:
        s = text
        for pat, rep in self._rules:
            s = pat.sub(rep, s)
        return s

    def mask_text(self, text: str) -> str:
        if not text:
            return text
        return mask_patterns(self._dictionary(text))

    def mask_strong(self, text: str) -> str:
        """실행별 사전(실제 이름, 주소, 상호)과 형태가 분명한 개인정보만 가린다. 일반 이름 규칙은 쓰지 않는다."""
        if not text:
            return text
        return mask_patterns(self._dictionary(text), names=False)

    def leak_check(self, text: str) -> tuple[bool, bool]:
        """(막을 것이 있나, 일반 이름 규칙에만 걸리나). 출력 가드레일이 쓴다."""
        strong = self.mask_strong(text) != text
        weak = not strong and mask_names(text) != text
        return strong, weak

    def mask_obj(self, obj: Any) -> Any:
        """dict, list, 튜플 안의 문자열까지 모두 가린다. 키는 그대로 둔다."""
        if isinstance(obj, str):
            return self.mask_text(obj)
        if isinstance(obj, dict):
            return {k: self.mask_obj(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return type(obj)(self.mask_obj(v) for v in obj)
        if hasattr(obj, "model_dump"):
            return type(obj).model_validate(self.mask_obj(obj.model_dump()))
        return obj

    def restore(self, text: str) -> str:
        """대체 ID를 상호로 되돌린다. 5단계에서 기업과 제휴처의 상호를 복원할 때 쓴다. 이름과 주소는 되돌리지 않는다."""
        if not text:
            return text
        reverse: dict[str, str] = {}
        for raw, rid in self.vocab.businesses.items():
            reverse.setdefault(rid, raw)
        for rid in sorted(reverse, key=len, reverse=True):
            # 'S-101과'처럼 조사가 바로 붙어도 되돌리되, 'S-1010'처럼 더 긴 ID의 일부는 건드리지 않는다
            text = re.sub(rf"(?<![A-Za-z0-9-]){re.escape(rid)}(?![A-Za-z0-9-])", reverse[rid], text)
        return text
