"""화면 표시 규칙 (U1). 로컬 화면에서만 쓰고, 여기서 되돌린 값은 LLM에 보내지 않는다.

- 거래처(기업과 제휴처, 키오스크와 사진관): 고객 코드나 가명 ID를 상호로 되돌려 보인다.
  대표자 같은 사람 이름은 되돌리지 않는다(가림기 사전에 이름의 대응표가 없다).
- 개인 고객: 수신 동의한 고객만 되돌린다. 동의가 없거나 모르면 코드만 보인다.
- 고객 유형을 모르면 개인 고객처럼 다룬다. 다만 상호 열에서 만든 가명 ID(ACC-…)는 상호이므로 거래처로 본다.
- 자유응답 속 [이름], [전화번호], [주소]는 그대로 둔다. 글 속 상호 ID는 위 규칙대로 되돌린다.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

PERSONAL = "개인 고객"
ACCOUNT_TYPES = ("기업과 제휴처", "키오스크와 사진관")


class Revealer:
    def __init__(self, names: dict[str, str] | None = None, consent: Iterable[str] = (),
                 types: dict[str, str] | None = None, business_ids: Iterable[str] = ()):
        self.names = dict(names or {})            # 고객 코드나 가명 ID → 상호
        self.consent = set(consent)
        self.types = dict(types or {})
        self.business_ids = set(business_ids)     # 상호 열에서 만든 가명 ID

    @classmethod
    def from_artifacts(cls, get: Any) -> Revealer:
        """실행 산출물(get(key))에서 만든다. vocabulary, pseudonyms, table:consent, table:customers를 쓴다."""
        from axagent.ingest.mapping import normalize_customer_type

        names: dict[str, str] = {}
        pseudo = get("pseudonyms") or {}
        for raw, pid in pseudo.items():
            names.setdefault(pid, raw)
        for raw, rid in ((get("vocabulary") or {}).get("businesses") or {}).items():
            names.setdefault(rid, raw)
        consent = {str(r["customer_code"]) for r in get("table:consent") or []
                   if r.get("customer_code") and r.get("consent") is True}
        types = {}
        for r in (get("table:customers") or []) + (get("table:responses") or []):
            code, t = r.get("customer_code"), r.get("customer_type")
            if code and t:
                try:
                    types.setdefault(str(code), normalize_customer_type(t))
                except ValueError:
                    pass
        return cls(names, consent, types, business_ids=pseudo.values())

    def allowed(self, code: str, ctype: str | None = None) -> bool:
        t = ctype or self.types.get(code)
        if t in ACCOUNT_TYPES or (t is None and code in self.business_ids):
            return True
        return code in self.consent           # 개인 고객이나 유형을 모르면 동의 고객만

    def customer(self, code: str | None, ctype: str | None = None) -> str:
        if not code:
            return "고객 모름"
        name = self.names.get(str(code))
        if name and self.allowed(str(code), ctype):
            return f"{name} ({code})"
        return str(code)

    code_names: dict[str, str] | None = None     # 34부: 화면용(ui.data.revealer만 채움). 원인·액션 코드 옆에 이름

    def text(self, text: str | None) -> str:
        """글 속 상호 ID를 규칙대로 되돌린다. 가린 이름, 전화번호, 주소는 그대로."""
        if not text:
            return text or ""
        from axagent.textko import plain_fields

        text = plain_fields(text)                  # 21부: 근거 글의 영어 칸 이름(quantity, amount)
        for rid in sorted(self.names, key=len, reverse=True):
            if self.allowed(rid):
                text = re.sub(rf"(?<![A-Za-z0-9-]){re.escape(rid)}(?![A-Za-z0-9-])", self.names[rid], text)
        if self.code_names:
            text = name_codes(text, self.code_names)
        return text


_CODE = re.compile(r"(?<![A-Za-z0-9_:#.-])([CA]\d{2})(?![A-Za-z0-9_-])")


def name_codes(text: str, names: dict[str, str]) -> str:
    """34부: 'C09' → 'C09 활용 템플릿 부족', 'A12' → 'A12 영업 담당 방문 점검'. 바로 뒤(괄호 안 포함)에 이름이 이미 있으면 그대로.
    화면 표시에만 쓴다(저장된 글은 바꾸지 않음)."""
    def one(m: re.Match) -> str:
        code = m.group(1)
        name = names.get(code)
        if not name:
            return code
        rest = text[m.end():m.end() + len(name) + 3].lstrip(" (")
        return code if rest.startswith(name) else f"{code} {name}"
    return _CODE.sub(one, text)
