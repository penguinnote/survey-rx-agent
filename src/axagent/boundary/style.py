"""문체 가이드와 문체 검사기 (M10).

- guide_sections: 글 쓰는 단계의 시스템 지시 앞부분에 고정해서 넣을 가이드 구절(캐시가 잘 맞게 늘 같은 순서)
- check_text: ai_style_patterns.csv로 글을 검사한다. '다시 쓰기'가 하나라도 걸리거나 '경고'가 세 개 이상이면 다시 쓰게 한다
- 검사에서 빼는 것: 사람이 미리 쓴 템플릿 문장(부르는 쪽이 넘기지 않음), 따옴표 안의 인용(작은따옴표, 큰따옴표, 「」),
  근거 원문 칸(부르는 쪽이 넘기지 않음)
- '서술형 어미'는 보고서에만, 줄 단위로 끝을 검사한다
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from axagent.refdata import DEFAULT_ASSETS_DIR, STYLE_CATEGORY

REWRITE, WARN = "다시 쓰기", "경고"
WARN_LIMIT = 3
REPORT = "보고서"
LINE_END_KINDS = {"서술형 어미"}
NEEDS_CHECK = "문체 확인 필요"
_QUOTED = re.compile(r"'[^'\n]*'|\"[^\"\n]*\"|「[^」]*」|‘[^’\n]*’|“[^”\n]*”")


@lru_cache(maxsize=4)
def _sections(path: str) -> dict[str, str]:
    text = Path(path).read_text(encoding="utf-8")
    out: dict[str, str] = {}
    for m in re.finditer(r"^(#{2,3}) ([^\n]+)\n(.*?)(?=^#{2,3} |\Z)", text, re.M | re.S):
        out[m.group(2).strip()] = m.group(3).strip()
    return out


def guide_sections(*names: str, assets_dir: Path | str | None = None) -> str:
    """style_guide.md에서 이름이 같은 절을 순서대로 이어 붙인다. 없는 절은 건너뛴다."""
    secs = _sections(str(Path(assets_dir or DEFAULT_ASSETS_DIR) / "style_guide.md"))
    parts = [f"[{n}]\n{secs[n]}" for n in names if n in secs]
    return "\n\n".join(parts)


@dataclass
class Hit:
    kind: str           # 패턴 종류 (예: 서술형 어미)
    severity: str
    match: str
    advice: str = ""

    def line(self) -> str:
        return f"'{self.match.strip()}' ({self.kind}, {self.severity}){f'. {self.advice}' if self.advice else ''}"


@dataclass
class StyleResult:
    hits: list[Hit] = field(default_factory=list)

    @property
    def rewrites(self) -> list[Hit]:
        return [h for h in self.hits if h.severity == REWRITE]

    @property
    def warnings(self) -> list[Hit]:
        return [h for h in self.hits if h.severity == WARN]

    @property
    def rewrite(self) -> bool:
        return bool(self.rewrites) or len(self.warnings) >= WARN_LIMIT

    def summary(self) -> str:
        return "; ".join(h.line() for h in self.hits) or "걸린 표현 없음"


def strip_quotes(text: str) -> str:
    """따옴표 안의 인용은 고객이나 회사가 쓴 말이라 검사하지 않는다."""
    return _QUOTED.sub(" ", text)


def check_text(text: str, kind: str, patterns: Iterable[Any]) -> StyleResult:
    """kind는 결과물 유형(처방 카드, 거래처 설문 등). 패턴의 적용 대상이 전체이거나 그 유형의 묶음인 것만 쓴다."""
    cat = STYLE_CATEGORY.get(kind)
    body = strip_quotes(text or "")
    res = StyleResult()
    for p in patterns:
        if "전체" not in p.targets and cat not in p.targets:
            continue
        if p.kind in LINE_END_KINDS and cat != REPORT:
            continue
        if p.is_regex:
            rx = re.compile(p.pattern, re.M)
            lines = body.splitlines() if p.kind in LINE_END_KINDS else [body]
            for ln in lines:
                for m in rx.finditer(ln):
                    res.hits.append(Hit(p.kind or "", p.severity or "", m.group(0), p.advice or ""))
        elif p.pattern and p.pattern in body:
            res.hits.append(Hit(p.kind or "", p.severity or "", p.pattern, p.advice or ""))
    return res


def examples_for(kind: str, examples: Iterable[Any], company: Iterable[dict] = (), n: int = 5) -> list[tuple[str, str]]:
    """그 유형의 예시 (나쁜 예, 좋은 예) 최대 n쌍. 회사 문장(지식 추출의 문체 예시 후보)이 있으면 먼저 쓴다."""
    out = [("", c["text"]) for c in company if c.get("kind") == kind and c.get("text")]
    out += [(x.bad or "", x.good or "") for x in examples if x.kind == kind]
    return out[:n]


def style_prefix(kind: str, ref: Any, company: Iterable[dict] = ()) -> str:
    """글 쓰는 단계의 시스템 지시 앞부분. 공통 원칙, 그 결과물 기준, 숫자와 표기, 예시 3~5쌍. 늘 같은 순서."""
    parts = [guide_sections("공통 원칙", kind, "숫자와 표기", assets_dir=ref.assets_dir)]
    ex = examples_for(kind, ref.style_examples, company)
    if ex:
        parts.append("[예시]\n" + "\n".join(f"- 나쁜 예: {b}\n  좋은 예: {g}" if b else f"- 회사 문장: {g}"
                                             for b, g in ex))
    return "\n\n".join(parts)


def rewrite_note(hits: StyleResult, ref: Any) -> str:
    """다시 쓰기 지시. 가이드의 '다시 쓰기 지시 문구'에 걸린 표현과 이유를 붙인다."""
    head = guide_sections("다시 쓰기 지시 문구", assets_dir=ref.assets_dir).split("\n", 1)[-1]
    return head + "\n걸린 표현\n" + "\n".join(f"- {h.line()}" for h in hits.hits)
