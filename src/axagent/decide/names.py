"""대상 이름 맞추기. 모델이 대상 이름을 입력에서 본 꼴 그대로 옮겨 쓰는 일이 잦아 모든 단계가 이 함수 하나를 쓴다.

지금까지 실제 시험에서 나온 꼴 (M8, M9, M12에서 네 번 버그가 났다)
- '거래처 K-03', '세그먼트 개인 고객'     M8 오케스트레이터 (입력 머리말)
- 'B-02 (거래처, 기업과 제휴처)'          M9 처방 조합 (입력 머리줄의 괄호)
- '대상 개인 고객 (세그먼트, 개인 고객)'  M12 검토 (입력 머리줄 전체)
- 'card-K-05', 'card-개인고객'           M12 검토 (카드 글의 data ID, 띄어쓰기가 빠짐)
- 'K-03 · 키오스크와 사진관 · B2B 목록 (영업 방문 한도) 1위'   M12 검토 (카드 머리줄)
"""

from __future__ import annotations

import re
from typing import Iterable

_PREFIX = re.compile(r"^\s*(대상|거래처|세그먼트)\s+")
_CARD_ID = re.compile(r"^\s*card-")
_PAREN_TAIL = re.compile(r"\s*\([^)]*\)\s*$")


def normalize_target(v: str | None) -> str:
    """모델이 쓴 대상 이름을 대상 이름 꼴로. 아는 대상 목록 없이 정리만 한다."""
    v = _CARD_ID.sub("", _PREFIX.sub("", v or ""))
    v = v.split(" · ")[0]
    return _PAREN_TAIL.sub("", v).strip()


def match_target(name: str | None, known: Iterable[str]) -> str | None:
    """아는 대상 중 하나로. 정리한 이름이 그대로 있거나 띄어쓰기를 빼면 같은 대상. 없으면 None."""
    known = list(known)
    v = normalize_target(name)
    if v in known:
        return v
    nospace = {k.replace(" ", ""): k for k in known}
    return nospace.get(v.replace(" ", ""))


def match_targets(names: Iterable[str], known: Iterable[str]) -> dict[str, str]:
    """모델이 쓴 이름 → 실제 대상. 맞는 대상이 없는 이름은 빠진다."""
    known = list(known)
    out = {}
    for n in names:
        hit = match_target(n, known)
        if hit is not None:
            out[n] = hit
    return out
