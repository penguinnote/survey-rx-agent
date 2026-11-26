"""선 없는 PDF 표 (11/22 규모 시험). pdfplumber는 선으로 그린 표만 표로 찾아, 줄 맞춰 놓은 표는 글로만 들어왔다.

표로 보이는 쪽(줄마다 낱말 셋 이상, 숫자 둘 이상인 줄이 셋 이상)은 그 쪽 글을 모델에 주고 표로 정리하게 한다. 모델은 글에 있는
글자 그대로만 칸에 쓴다. 코드는 모든 칸 값(칸 이름 포함)이 그 쪽 원문에 실제로 있는지 확인하고(띄어쓰기는 봐줌), 통과하지 못한
칸은 비운 뒤 '확인 필요'로 표시한다. 실제 모델일 때만 부른다. 가상 모델 경로에서는 예전처럼 한계로 둔다(경고만).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Callable

from pydantic import BaseModel

from axagent.ingest.readers import Table

NEEDS_CHECK = "확인 필요"
SYSTEM = ("너는 문서 정리 도우미다. 아래는 PDF 한 쪽에서 뽑은 글이다. 선 없이 줄을 맞춰 놓은 표가 있으면 표로 정리한다. "
          "칸 이름과 칸 값은 글에 있는 글자를 그대로 옮긴다(계산하거나 고치거나 단위를 붙이지 않는다). 표가 아닌 문단은 넣지 않는다. "
          "표가 없으면 tables를 빈 목록으로 둔다.")


class PageTable(BaseModel):
    columns: list[str]
    rows: list[list[str]]


class PageTables(BaseModel):
    tables: list[PageTable]


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFC", s or ""))


def check_cells(t: PageTable, page_text: str) -> tuple[list[str], list[list[str]], int, int]:
    """칸 값이 원문에 있는지. 없으면 비운다. (칸 이름, 행, 비운 칸 수, 모든 칸 수)."""
    body = _squash(page_text)

    def ok(v: str) -> bool:
        v = _squash(v)
        return bool(v) and v in body

    cols = [c if ok(c) else "" for c in t.columns]
    width = len(cols)
    rows, blanked, total = [], sum(1 for c in t.columns if not ok(c)), len(t.columns)
    for r in t.rows:
        r = (list(r) + [""] * width)[:width]
        out = []
        for v in r:
            total += 1
            if v and ok(v):
                out.append(v.strip())
            else:
                blanked += 1 if v else 0
                out.append("")
        rows.append(out)
    return cols, rows, blanked, total


def tables_from_pages(pages: list[tuple[int, str]], ask: Callable[[str], PageTables], *, max_pages: int = 30
                      ) -> tuple[list[Table], list[str], list[dict]]:
    """쪽마다 모델에 묻고 검사한다. (표 목록, 경고, 쪽별 기록)."""
    tables, warns, log = [], [], []
    for no, text in pages[:max_pages]:
        try:
            out = ask(f"{no}쪽 글\n{text}")
        except Exception as e:  # noqa: BLE001 — 그 쪽만 예전처럼 글로 둔다
            warns.append(f"{no}쪽 선 없는 표 정리 실패({type(e).__name__}): 글로만 들어옴")
            log.append({"page": no, "error": f"{type(e).__name__}: {str(e)[:120]}"})
            continue
        for i, t in enumerate(out.tables, start=1):
            cols, rows, blanked, total = check_cells(t, text)
            if not any(cols) and not any(any(r) for r in rows):
                continue
            src = f"pdf:{no}쪽:선 없는 표{i}"
            cols = [c or f"칸{j + 1}({NEEDS_CHECK})" for j, c in enumerate(cols)]
            tables.append(Table(src, cols, rows))
            log.append({"page": no, "table": src, "cells": total, "blanked": blanked})
            warns.append(f"{src}: 선 없는 표를 모델로 정리함. 원문에 없는 칸 {blanked}개는 비우고 {NEEDS_CHECK}"
                         if blanked else f"{src}: 선 없는 표를 모델로 정리함(모든 칸이 원문에 있음)")
    if len(pages) > max_pages:
        warns.append(f"선 없는 표로 보이는 쪽 {len(pages)}쪽 중 {max_pages}쪽만 정리함(나머지는 글로만)")
    return tables, warns, log


def asker(llm: Any, run_id: str | None, masker: Any = None) -> Callable[[str], PageTables]:
    def ask(text: str) -> PageTables:
        if masker is not None:
            text = masker.mask_text(text)
        return llm.structured(PageTables, system=SYSTEM, user=text, task="lineless_table", run_id=run_id)
    return ask
