"""입력에서 뺄 파일 (11/21 나 6, 다 6). 에이전트가 만든 출력물, 이 저장소의 내부 파일과 설정 파일, 작업 지시용 문서는 읽지 않고
경고를 남긴다. 회사 파일은 빈 폴더에 따로 모아 넣는 것이 원칙이고(docs/당일운영.md), 이 규칙은 섞여 들어왔을 때의 안전장치다.
이름은 비교하기 전에 NFC로 맞춘다(맥에서 온 NFD 한글 이름).
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

# 에이전트가 내보내는 파일(실행 ID가 앞에 붙기도 함). 다음회차_선택지코드.csv는 다음 회차 응답의 선택지를 원인 코드로 바꾸려고
# 일부러 다시 넣는 파일(선택지 코드표)이라 빼지 않는다
AGENT_OUTPUTS = (
    re.compile(r"^(.+_)?다음회차_설문\.(csv|xlsx)$"),
    re.compile(r"^(.+_)?(액션플랜|발송목록|대조군|현장응답|성과표)\.(csv|md|xlsx)$"),
    re.compile(r"^eval_slide\.(md|csv)$"),
    re.compile(r"^(e2e|outage|backtest)_report\.md$"),
)
# 에이전트 설정 파일(docs/assets). 회사 파일 이름이 우연히 같으면 이름을 바꿔 넣는다
ASSET_FILES = frozenset({
    "thresholds.csv", "levers.csv", "actions.csv", "cause_codebook.csv", "notice_templates.csv", "notice_values.csv",
    "banned_expressions.csv", "ai_style_patterns.csv", "style_examples.csv", "style_guide.md", "assumptions.csv",
    "customer_types.csv", "dormant_survey.csv", "real_reference.json"})
INTERNAL_NAMES = frozenset({"claude.md", "agents.md", ".ds_store", "thumbs.db", "desktop.ini", ".env", ".gitignore"})
INTERNAL_DIRS = frozenset({".claude", ".git", "__macosx", ".venv", "node_modules", "__pycache__"})
INSTRUCTION_MD = re.compile(r"(claude|agents|readme|지시|instruction|prompt|checklist|체크리스트|당일운영|녹화대본|작업)", re.I)


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def excluded(path: str | Path) -> str | None:
    """읽지 않을 파일이면 이유, 아니면 None."""
    p = Path(path)
    parts = [nfc(x).lower() for x in p.parts]
    name = nfc(p.name)
    low = name.lower()
    if any(x in INTERNAL_DIRS for x in parts[:-1]):
        return "저장소 내부 폴더(.claude, .git 등) 안의 파일"
    if low in INTERNAL_NAMES:
        return "저장소 내부 파일(CLAUDE.md 등)"
    if name.startswith(("~$", ".~lock")):
        return "열려 있는 문서의 임시 잠금 파일"
    if any(r.match(name) for r in AGENT_OUTPUTS):
        return "에이전트가 만든 출력 파일(다음 회차 설문, 액션플랜, 성과표 등)"
    if low in ASSET_FILES:
        return "에이전트 설정 파일(docs/assets)과 이름이 같음. 회사 파일이면 이름을 바꿔 넣으세요"
    if low.endswith(".md") and INSTRUCTION_MD.search(name):
        return "작업 지시용 문서(.md)"
    return None


def expand_inputs(paths: list[str | Path]) -> tuple[list[Path], list[tuple[str, str]]]:
    """입력 경로를 파일 목록으로 펼친다(폴더면 안의 파일을 이름 순으로). 뺀 파일은 (이름, 이유)로 돌려준다."""
    files: list[Path] = []
    skipped: list[tuple[str, str]] = []
    for raw in paths:
        p = Path(raw)
        cands = sorted((x for x in p.rglob("*") if x.is_file()), key=lambda x: nfc(str(x))) if p.is_dir() else [p]
        for f in cands:
            why = excluded(f.relative_to(p) if p.is_dir() else f)
            if why:
                skipped.append((nfc(f.name), why))
            else:
                files.append(f)
    return files, skipped
