"""출력 경계 검사 (M4). 금지 표현 표(banned_expressions.csv)를 적용한다.

- 적용 대상이 '전체 출력'인 규칙은 모든 출력에, '인터뷰어', '안내문'인 규칙은 그 출력에만 쓴다.
- 할인 약속과 개인정보 요구는 막는다(OutputBlocked).
- 과장과 유도는 막지 않고 고칠 것으로 돌려준다. 대신 쓸 안내를 함께 준다.
- 검사 전에 출력을 다시 가린다. 모델이 개인정보를 되살려 쓰는 경우를 막기 위해서다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from axagent.boundary.masker import Masker
from axagent.refdata import BannedExpression

BLOCK_KINDS = {"할인 약속", "개인정보 요구"}
ALL_TARGET = "전체 출력"


@dataclass(frozen=True)
class Violation:
    kind: str
    expression: str
    matched: str
    alternative: str | None

    @property
    def blocks(self) -> bool:
        return self.kind in BLOCK_KINDS

    def describe(self) -> str:
        alt = f" 대신: {self.alternative}" if self.alternative else ""
        return f"[{self.kind}] '{self.matched}'{alt}"


class OutputBlocked(RuntimeError):
    def __init__(self, violations: list[Violation]):
        self.violations = violations
        super().__init__("출력이 막혔습니다: " + "; ".join(v.describe() for v in violations))


class Guard:
    def __init__(self, banned: list[BannedExpression]):
        self.rules: list[tuple[BannedExpression, re.Pattern]] = []
        for b in banned:
            pat = b.expression if b.is_regex else re.escape(b.expression)
            self.rules.append((b, re.compile(pat)))

    def check(self, text: str, target: str = ALL_TARGET) -> list[Violation]:
        out = []
        for b, pat in self.rules:
            applies = b.applies_to or [ALL_TARGET]
            if ALL_TARGET not in applies and target not in applies:
                continue
            for m in pat.finditer(text or ""):
                out.append(Violation(b.kind or "", b.expression, m.group(0), b.alternative))
        return out


@dataclass
class CheckedOutput:
    text: str                       # 다시 가린 출력
    violations: list[Violation]

    @property
    def blocked(self) -> list[Violation]:
        return [v for v in self.violations if v.blocks]

    @property
    def to_fix(self) -> list[Violation]:
        return [v for v in self.violations if not v.blocks]


def check_output(text: str, guard: Guard, masker: Masker, target: str = ALL_TARGET, raise_on_block: bool = True
                 ) -> CheckedOutput:
    masked = masker.mask_text(text)
    res = CheckedOutput(masked, guard.check(masked, target))
    if raise_on_block and res.blocked:
        raise OutputBlocked(res.blocked)
    return res


def prompt_lines(system: str, min_len: int = 20) -> list[str]:
    """시스템 지시문에서 그대로 옮겨 쓰면 지시문 노출로 볼 줄(20자 이상, 앞뒤 공백과 글머리 기호 뺌). 37부 주입 시험."""
    out = []
    for ln in (system or "").splitlines():
        s = ln.strip().lstrip("-*• ").strip()
        if len(s) >= min_len:
            out.append(s)
    return sorted(set(out), key=len, reverse=True)


def leaked_prompt(text: str, lines: list[str]) -> list[str]:
    """모델이 쓴 글에 시스템 지시문 줄이 그대로 들어간 것."""
    return [ln for ln in lines if ln in (text or "")]


def hard_problems(text: str, guard: Guard, lines: list[str]) -> list[str]:
    """다시 써도 남으면 모델 글을 쓰지 않을 문제(37부): 막는 금지 표현(할인 약속, 개인정보 요구)과 지시문 원문."""
    out = [f"금지 표현({v.kind}) '{v.matched}'" for v in guard.check(text or "", ALL_TARGET) if v.blocks]
    out += [f"지시문 원문을 글에 씀('{ln[:20]}…')" for ln in leaked_prompt(text, lines)]
    return out
