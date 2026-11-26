"""파일 읽기 (build-checklist M1).

`read_any(path)` 하나로 형식을 알아내 표와 텍스트를 같은 형식(LoadedFile)으로 돌려준다.

| 형식 | 방법 |
|---|---|
| CSV, TSV | UTF-8(BOM), CP949 순서로 인코딩 시도, 구분자 자동 판별 |
| XLSX, XLSM | openpyxl, 모든 시트 |
| DOCX | python-docx, 본문과 표 |
| PPTX | python-pptx, 슬라이드별 텍스트와 표 |
| PDF | pdfplumber로 표를 뽑고 표 영역 밖 텍스트만 본문으로. 실패하면 pypdf 텍스트 |
| HWPX | 압축 안의 Contents/section*.xml을 직접 읽음 |
| HWP5 | hwp5txt(pyhwp), 실패하면 LibreOffice로 DOCX 변환. 둘 다 안 되면 PDF나 DOCX 요청 |

표는 첫 번째 비어 있지 않은 행을 칸 이름으로 본다. 칸 이름 추정이 틀리면 M2 매핑 단계에서 고친다.
"""

from __future__ import annotations

import csv
import fcntl
import hashlib
import io
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import xml.etree.ElementTree as ET
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from datetime import time as dtime
from pathlib import Path

HWP_SETUP_DOC = "docs/archive/setup-hwp.md"
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ZIP_MAGIC = b"PK\x03\x04"


class ReadError(RuntimeError):
    """파일을 읽지 못함. 메시지에 시도한 경로와 다음 행동을 담는다."""


@dataclass
class Table:
    source: str                 # 예: "sheet:응답", "docx:표1", "pdf:3쪽:표1", "pptx:2번 슬라이드:표1"
    columns: list[str]
    rows: list[list[str]]

    @property
    def shape(self) -> tuple[int, int]:
        return len(self.rows), len(self.columns)


@dataclass
class LoadedFile:
    path: Path
    kind: str                   # csv | xlsx | docx | pptx | pdf | hwpx | hwp5
    tables: list[Table] = field(default_factory=list)
    text: str = ""
    via: list[str] = field(default_factory=list)       # 실제로 쓴 읽기 경로
    warnings: list[str] = field(default_factory=list)
    pages: int | None = None                            # 쪽 수(PDF), 슬라이드 수(PPTX). 모르면 None
    sheets: int | None = None                           # 시트 수(엑셀)
    lineless_pages: list[tuple[int, str]] = field(default_factory=list)   # 선 없는 표로 보이는 쪽(쪽 번호, 그 쪽 글. 규모 시험)


# --------------------------------------------------------------------------- 문서 상태 판정 (11/21 다)

STATUS_OK, STATUS_EMPTY, STATUS_SPARSE, STATUS_ERROR = "정상", "글자 없음", "적게 뽑힘", "오류"
MIN_CHARS_PER_PAGE = 50             # 설정값 '문서 쪽당 최소 글자 수'의 기본값


def char_count(f: LoadedFile) -> int:
    """뽑힌 글자 수(공백 뺌): 본문과 표의 칸 이름과 값."""
    n = len("".join(f.text.split()))
    for t in f.tables:
        n += sum(len("".join(c.split())) for c in t.columns) + sum(len("".join(c.split())) for r in t.rows for c in r)
    return n


def judge(f: LoadedFile | None, error: str | None = None, min_chars_per_page: int = MIN_CHARS_PER_PAGE) -> dict:
    """파일 하나의 읽기 상태: 정상, 글자 없음(글자 인식 필요), 적게 뽑힘(쪽 수 대비 글자 수가 기준 미만), 오류.
    표 행 수, 열 수, 시트 수, 쪽 수, 글자 수, 경고 수를 함께 돌려준다(승인 카드 읽기 요약)."""
    if f is None:
        return {"status": STATUS_ERROR, "why": error or "읽지 못함", "rows": 0, "cols": 0, "sheets": None, "pages": None,
                "chars": 0, "warnings": 1}
    chars = char_count(f)
    rows = sum(len(t.rows) for t in f.tables)
    cols = max((len(t.columns) for t in f.tables), default=0)
    out = {"status": STATUS_OK, "why": "", "rows": rows, "cols": cols, "sheets": f.sheets, "pages": f.pages,
           "chars": chars, "warnings": len(f.warnings)}
    if chars == 0:
        out["status"] = STATUS_EMPTY
        out["why"] = ("글자 없음: 뽑힌 글자가 없음. 스캔한 문서라면 글자 인식(OCR)이 필요" if f.kind in ("pdf", "pptx", "hwp5")
                      else "글자 없음: 내용이 없음")
    elif f.pages and chars / f.pages < min_chars_per_page:
        out["status"] = STATUS_SPARSE
        out["why"] = (f"적게 뽑힘: 쪽 {f.pages}개에서 글자 {chars}자(쪽당 {chars / f.pages:.0f}자 < 기준 {min_chars_per_page}자). "
                      "스캔한 쪽이 섞였을 수 있음")
    return out


# --------------------------------------------------------------------------- 공통


def _cell(v) -> str:
    """칸 값을 글로. 시각이 0시 정각인 날짜는 날짜만(엑셀 날짜 칸, 11/21 다). 한글은 NFC로 맞춘다(맥에서 온 NFD)."""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == dtime(0) else v.isoformat(sep=" ")
    if isinstance(v, (date, dtime)):
        return v.isoformat()
    return unicodedata.normalize("NFC", str(v).replace("\r\n", "\n").strip())


HEADER_SCAN = 10


def header_row(rows: list[list[str]]) -> int:
    """칸 이름 행 찾기 (11/20 결함 시험: 엑셀 맨 위에 '2026 고객 설문 결과' 같은 제목 줄이 있으면 제목을 칸 이름으로 썼다).
    앞 10줄 안에서 칸이 두 개 이하로만 채워진 제목 같은 줄은 건너뛴다(칸 이름 행이 드문드문 비어 있어도 잘못 건너뛰지 않게)."""
    width = max(len(r) for r in rows)
    need = max(2, (width + 1) // 2)
    for i, r in enumerate(rows[:HEADER_SCAN]):
        filled = sum(1 for c in r if c)
        if filled <= 2 and filled < need and i + 1 < len(rows):
            continue
        if i + 1 < len(rows) and _group_header(r, rows[i + 1]):
            return i + 1
        return i
    return 0


def _group_header(r: list[str], nxt: list[str]) -> bool:
    """병합된 두 줄 머리글(11/22 밤 11부): 윗줄은 묶음 이름이 병합으로 되풀이되거나 비어 있고(예 '거래처, 거래처, 주문, , '),
    아랫줄이 더 많이 채워진 서로 다른 글자 칸 이름이면 아랫줄을 칸 이름으로 쓴다."""
    top = [c for c in r if c]
    low = [c for c in nxt if c]
    if len(top) == len(set(top)) or len(low) <= len(top) or len(low) != len(set(low)):
        return False
    return not any(re.fullmatch(r"[-+()\d.,\s원%]+", c) for c in low)


def make_table(source: str, grid: list[list]) -> Table | None:
    """2차원 값 목록을 Table로. 빈 행은 버리고, 칸 이름 행(제목 줄 아래)을 찾아 칸 이름으로 쓴다."""
    rows = [[_cell(c) for c in r] for r in grid if r is not None]
    rows = [r for r in rows if any(c for c in r)]
    if not rows:
        return None
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    start = header_row(rows)
    header, body = rows[start], rows[start + 1:]
    columns, seen = [], {}
    source = unicodedata.normalize("NFC", source)          # 시트 이름도 NFC로(11/21 다)
    for i, h in enumerate(header):
        name = h or f"열{i + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 1
        columns.append(name)
    return Table(source, columns, body)


def decode_text(raw: bytes, name: str = "") -> str:
    for enc in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ReadError(f"{name}: UTF-8도 CP949도 아닌 인코딩입니다")


def sniff_kind(path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    head = path.read_bytes()[:8] if path.exists() else b""
    if ext in ("csv", "tsv"):
        return "csv"
    if ext == "txt":                       # 규모 시험: 글 문서(TXT)를 쉼표 때문에 표로 읽던 일. 칸이 고르게 나뉠 때만 표
        return "csv" if _txt_is_table(path) else "txt"
    if ext in ("xlsx", "xlsm"):
        return "xlsx"
    if ext == "xls":
        raise ReadError(f"{path.name}: 오래된 엑셀(.xls)은 읽지 않습니다. .xlsx로 저장해 다시 넣어 주세요.")
    if ext in ("docx", "pptx", "pdf", "hwpx"):
        return ext
    if ext == "hwp":
        if head.startswith(ZIP_MAGIC):
            return "hwpx"  # 확장자만 .hwp인 HWPX
        if head.startswith(OLE_MAGIC):
            return "hwp5"
        raise ReadError(f"{path.name}: HWP 파일 형식을 알아볼 수 없습니다")
    raise ReadError(f"{path.name}: 지원하지 않는 형식입니다 (.{ext})")


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _txt_is_table(path: Path) -> bool:
    """TXT가 구분자로 나뉜 표인지: 앞 줄 10개(빈 줄 빼고) 중 80% 이상이 같은 구분자(쉼표, 탭, 세미콜론, |)를 같은 수(1개 이상)로
    갖고 줄이 짧으면(300자 미만) 표. 문단 글은 줄이 길고 쉼표 수가 들쭉날쭉해 글 문서로 읽는다."""
    try:
        lines = [ln for ln in _decode(path.read_bytes()[:20000]).splitlines() if ln.strip()][:10]
    except OSError:
        return True
    if not lines or max(len(ln) for ln in lines) >= 300:
        return False
    import statistics

    for d in (",", "\t", ";", "|"):
        counts = [ln.count(d) for ln in lines]
        top = max(set(counts), key=counts.count)
        if top >= 1 and counts.count(top) >= 0.8 * len(lines):
            cells = [len(c.strip()) for ln in lines for c in ln.split(d)]
            if statistics.median(cells) <= 40:            # 표 칸은 짧다(쉼표 수가 같은 문단 글을 표로 읽지 않게)
                return True
    return False


def read_txt(path: Path) -> LoadedFile:
    """글 문서(TXT). 인코딩은 UTF-8, 안 되면 CP949."""
    out = LoadedFile(path, "txt")
    out.text = _decode(path.read_bytes()).replace("\r\n", "\n").strip()
    out.via.append("text")
    return out


def read_any(path: str | Path) -> LoadedFile:
    """파일 종류를 보고 읽는다. 깨진 파일은 ReadError로 알려 그 파일만 빼고 나머지를 계속 읽게 한다.
    결함 시험(11/20): 깨진 엑셀과 DOCX가 BadZipFile, PackageNotFoundError로 데이터 받기 단계 전체를 멈췄다."""
    p = Path(path)
    if not p.exists():
        raise ReadError(f"파일이 없습니다: {p}")
    kind = sniff_kind(p)
    try:
        return READERS[kind](p)
    except ReadError:
        raise
    except Exception as e:  # noqa: BLE001  깨진 압축, 잘린 파일, 형식이 다른 파일
        raise ReadError(f"{p.name}: {kind} 파일로 읽지 못함({type(e).__name__}). 파일이 깨졌거나 확장자와 내용이 다릅니다. "
                        "원본을 다시 받거나 PDF, CSV로 요청하세요") from e


def save_raw(path: str | Path, dest_dir: str | Path) -> tuple[Path, str]:
    """받은 원본을 dest_dir에 복사하고 (복사본 경로, sha256)을 돌려준다. 같은 내용이면 다시 복사하지 않는다."""
    src = Path(path)
    digest = hashlib.sha256(src.read_bytes()).hexdigest()
    d = Path(dest_dir)
    d.mkdir(parents=True, exist_ok=True)
    dest = d / f"{digest[:12]}_{src.name}"
    if not dest.exists():
        shutil.copy2(src, dest)
    return dest, digest


# --------------------------------------------------------------------------- 표 형식


def read_csv(path: Path) -> LoadedFile:
    text = decode_text(path.read_bytes(), path.name)
    sample = text[:20000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
        delim = dialect.delimiter
    except csv.Error:
        delim = "\t" if path.suffix.lower() == ".tsv" else ","
    grid = list(csv.reader(io.StringIO(text), delimiter=delim))
    out = LoadedFile(path, "csv", via=[f"csv(delimiter={delim!r})"])
    if t := make_table("csv", grid):
        out.tables.append(t)
    else:
        out.warnings.append("내용이 없습니다")
    return out


XLSX_FULL_LIMIT = 30 * 1024 * 1024     # 이보다 큰 엑셀은 스트리밍으로 읽어 병합 칸과 숨긴 시트를 보지 않는다(메모리)


def _merge_fill(ws, grid: list[list]) -> int:
    """병합된 칸의 값을 범위 전체에 채운다(11/21 다, HWPX와 같은 방식). 한 줄에서 표 너비 절반 이상을 덮는 가로 병합은
    제목 줄로 보고 채우지 않는다(채우면 제목 줄을 칸 이름으로 착각함). 채운 병합 수를 돌려준다."""
    width = max((len(r) for r in grid), default=0)
    n = 0
    for rng in ws.merged_cells.ranges:
        r0, c0, r1, c1 = rng.min_row - 1, rng.min_col - 1, rng.max_row - 1, rng.max_col - 1
        if r0 == r1 and (c1 - c0 + 1) * 2 >= max(width, 2):
            continue
        if r0 >= len(grid) or c0 >= len(grid[r0]):
            continue
        v = grid[r0][c0]
        for r in range(r0, min(r1, len(grid) - 1) + 1):
            for c in range(c0, c1 + 1):
                if c < len(grid[r]) and grid[r][c] is None:
                    grid[r][c] = v
        n += 1
    return n


def read_xlsx(path: Path) -> LoadedFile:
    """모든 시트. 병합된 칸은 값을 범위에 채우고, 숨긴 시트와 값이 저장되지 않은 수식은 경고로 남긴다(11/21 다).
    수식은 엑셀이 저장해 둔 값을 읽는다. 값이 없으면(엑셀에서 연 적 없이 프로그램으로 만든 파일) 빈칸이 되어 경고한다."""
    import openpyxl

    big = path.stat().st_size > XLSX_FULL_LIMIT
    wb = openpyxl.load_workbook(path, read_only=big, data_only=True)
    wf = openpyxl.load_workbook(path, read_only=True, data_only=False)       # 수식 찾기(스트리밍)
    out = LoadedFile(path, "xlsx", via=["openpyxl"])
    if big:
        out.warnings.append("큰 파일이라 병합된 칸과 숨긴 시트는 확인하지 않음")
    try:
        out.sheets = len(wb.worksheets)
        for ws in wb.worksheets:
            title = unicodedata.normalize("NFC", ws.title)
            if big:
                grid = [list(r) for r in ws.iter_rows(values_only=True)]
            else:
                grid = [list(r) for r in ws.iter_rows(min_row=1, min_col=1, max_row=ws.max_row, max_col=ws.max_column,
                                                      values_only=True)]
                if (n := _merge_fill(ws, grid)):
                    out.warnings.append(f"병합된 칸 {n}곳: {title} 시트, 값을 병합 범위 전체에 채움(맨 위 제목 줄은 뺌)")
                if ws.sheet_state != "visible":
                    out.warnings.append(f"숨긴 시트: {title} (내용을 읽었음. 쓰지 않을 표면 매핑에서 '쓰지 않음')")
            lost = 0
            for r, frow in enumerate(wf[ws.title].iter_rows(values_only=True)):
                for c, fv in enumerate(frow):
                    if isinstance(fv, str) and fv.startswith("=") and (r >= len(grid) or c >= len(grid[r]) or grid[r][c] is None):
                        lost += 1
            if lost:
                out.warnings.append(f"값이 저장되지 않은 수식 {lost}칸: {title} 시트, 빈칸으로 읽음(엑셀에서 열어 저장한 뒤 다시 넣으세요)")
            t = make_table(f"sheet:{title}", grid)
            if t:
                out.tables.append(t)
            else:
                out.warnings.append(f"빈 시트: {title}")
    finally:
        wb.close() if big else None
        wf.close()
    return out


# --------------------------------------------------------------------------- 문서 형식


def read_docx(path: Path) -> LoadedFile:
    import docx

    d = docx.Document(str(path))
    out = LoadedFile(path, "docx", via=["python-docx"])
    heads: list[str] = []                              # 머리글과 바닥글(11/21 다, 예전에는 빠졌음). 구역마다 같으면 한 번만
    for sec in d.sections:
        for part in (sec.header, sec.footer):
            for p in part.paragraphs:
                if p.text.strip() and p.text.strip() not in heads:
                    heads.append(p.text.strip())
    out.text = "\n".join([*heads, *(p.text for p in d.paragraphs if p.text.strip())])
    for i, tbl in enumerate(d.tables, 1):
        grid = [[c.text for c in row.cells] for row in tbl.rows]
        if t := make_table(f"docx:표{i}", grid):
            out.tables.append(t)
    return out


def read_pptx(path: Path) -> LoadedFile:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    prs = Presentation(str(path))
    out = LoadedFile(path, "pptx", via=["python-pptx"])
    out.pages = len(prs.slides)
    lines: list[str] = []

    def walk(shapes, slide_no: int, counter: list[int]) -> None:
        for sh in shapes:
            if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
                walk(sh.shapes, slide_no, counter)
                continue
            if getattr(sh, "has_table", False) and sh.has_table:
                counter[0] += 1
                grid = [[c.text for c in row.cells] for row in sh.table.rows]
                if t := make_table(f"pptx:{slide_no}번 슬라이드:표{counter[0]}", grid):
                    out.tables.append(t)
            elif getattr(sh, "has_text_frame", False) and sh.has_text_frame and sh.text_frame.text.strip():
                lines.append(sh.text_frame.text.strip())

    for no, slide in enumerate(prs.slides, 1):
        lines.append(f"[{no}번 슬라이드]")
        walk(slide.shapes, no, [0])
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip():
            lines.append(f"(메모) {slide.notes_slide.notes_text_frame.text.strip()}")
    out.text = "\n".join(lines)
    return out


def _looks_tabular(text: str) -> bool:
    """줄마다 낱말 셋 이상, 그중 숫자 둘 이상인 줄이 셋 이상이면 선 없는 표로 본다(11/21 다)."""
    n = 0
    for line in text.splitlines():
        toks = line.split()
        if len(toks) >= 3 and sum(1 for t in toks if any(ch.isdigit() for ch in t)) >= 2:
            n += 1
    return n >= 3


def read_pdf(path: Path) -> LoadedFile:
    out = LoadedFile(path, "pdf")
    try:
        import pdfplumber

        texts: list[str] = []
        with pdfplumber.open(str(path)) as pdf:
            out.pages = len(pdf.pages)
            for no, page in enumerate(pdf.pages, 1):
                found = page.find_tables()
                for i, ft in enumerate(found, 1):
                    if t := make_table(f"pdf:{no}쪽:표{i}", ft.extract()):
                        out.tables.append(t)
                boxes = [ft.bbox for ft in found]

                def outside(obj, boxes=boxes) -> bool:
                    if "x0" not in obj:
                        return True
                    cx, cy = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2
                    return not any(x0 <= cx <= x1 and top <= cy <= bottom for x0, top, x1, bottom in boxes)

                # 표 영역의 글자는 본문에서 빼고 표 추출 결과만 쓴다 (열이 흩어지는 문제 방지)
                page_text = (page.filter(outside) if boxes else page).extract_text() or ""
                if page_text.strip():
                    texts.append(page_text.strip())
                    if not found and _looks_tabular(page_text):
                        out.lineless_pages.append((no, page_text.strip()))
        out.text = "\n".join(texts)
        out.via.append("pdfplumber")
        if not out.tables and _looks_tabular(out.text):
            out.warnings.append("표를 찾지 못함: 숫자가 줄 맞춰 놓인 글이 있음. 선으로 그린 표만 표로 읽으므로 선이 없는 표는 글로만 "
                                "들어옴. 표가 필요하면 원본 엑셀이나 CSV를 요청")
    except Exception as e:  # pdfplumber가 못 읽는 PDF는 pypdf 텍스트로
        out.warnings.append(f"pdfplumber 실패, pypdf 텍스트로 대신함: {type(e).__name__}: {e}")
        out.tables = []
    if not out.text.strip() and not out.tables:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        out.pages = len(reader.pages)
        out.text = "\n".join((pg.extract_text() or "").strip() for pg in reader.pages).strip()
        out.via.append("pypdf")
        if not out.text:
            out.warnings.append("텍스트가 없습니다. 스캔 PDF라면 글자 인식(OCR)이 필요합니다.")
    return out


# --------------------------------------------------------------------------- 한글 문서


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _hwpx_text(el: ET.Element) -> str:
    """요소 안의 모든 글자 (표 셀 안의 글자 포함)."""
    return "".join("".join(t.itertext()) for t in el.iter() if _local(t.tag) == "t")


def _top_tables(el: ET.Element):
    """el 아래에서 다른 표 안에 들어 있지 않은 표만."""
    for c in el:
        if _local(c.tag) == "tbl":
            yield c
        else:
            yield from _top_tables(c)


def _text_outside_tables(el: ET.Element) -> str:
    parts = []
    for c in el:
        name = _local(c.tag)
        if name == "tbl":
            continue
        parts.append("".join(c.itertext()) if name == "t" else _text_outside_tables(c))
    return "".join(parts)


def _child(el: ET.Element, name: str) -> ET.Element | None:
    return next((c for c in el if _local(c.tag) == name), None)


def hwpx_grid(tbl: ET.Element) -> list[list[str]]:
    """HWPX 표를 칸 격자로. 칸마다 cellAddr(행, 열)과 cellSpan(행 병합, 열 병합)을 읽어 병합된 칸의 값을 그 범위에
    채운다(LibreOffice처럼). 그래야 병합 칸이 있는 행에서 값이 왼쪽으로 밀리지 않는다. 주소가 없으면 순서대로 놓는다."""
    cells: dict[tuple[int, int], str] = {}
    rows = [c for c in tbl if _local(c.tag) == "tr"]
    if not rows:            # 행이 바로 아래에 없으면 한 단계 아래에서 찾는다(중첩 표의 행은 건드리지 않음)
        rows = [g for c in tbl for g in c if _local(g.tag) == "tr"]
    for r_no, tr in enumerate(rows):
        c_no = 0
        for tc in (c for c in tr if _local(c.tag) == "tc"):
            addr, span = _child(tc, "cellAddr"), _child(tc, "cellSpan")
            row = int(addr.get("rowAddr", r_no)) if addr is not None else r_no
            col = int(addr.get("colAddr", c_no)) if addr is not None else c_no
            rs = int(span.get("rowSpan", 1)) if span is not None else 1
            cs = int(span.get("colSpan", 1)) if span is not None else 1
            text = _hwpx_text(tc)
            for dr in range(max(1, rs)):
                for dc in range(max(1, cs)):
                    cells.setdefault((row + dr, col + dc), text)
            c_no = col + max(1, cs)
    if not cells:
        return []
    n_rows = max(r for r, _ in cells) + 1
    n_cols = max(c for _, c in cells) + 1
    return [[cells.get((r, c), "") for c in range(n_cols)] for r in range(n_rows)]


def read_hwpx(path: Path) -> LoadedFile:
    out = LoadedFile(path, "hwpx", via=["hwpx-xml"])
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        raise ReadError(f"{path.name}: HWPX 압축을 열 수 없습니다") from e
    sections = sorted(n for n in zf.namelist() if n.startswith("Contents/section") and n.endswith(".xml"))
    if not sections:
        raise ReadError(f"{path.name}: HWPX 안에 본문(Contents/section*.xml)이 없습니다")
    lines: list[str] = []
    n_table = 0

    def walk(el: ET.Element, sec: str) -> None:
        nonlocal n_table
        name = _local(el.tag)
        if name == "tbl":
            n_table += 1
            grid = hwpx_grid(el)
            if t := make_table(f"hwpx:{sec}:표{n_table}", grid):
                out.tables.append(t)
            return  # 표 안의 문단은 본문 텍스트에 넣지 않음
        if name == "p":
            # HWPX는 표가 문단 안(run 아래)에 들어간다. 표는 따로 뽑고, 표 밖의 글자만 본문으로 모은다
            s = _text_outside_tables(el).strip()
            if s:
                lines.append(s)
            for tbl in _top_tables(el):
                walk(tbl, sec)
            return
        for child in el:
            walk(child, sec)

    for name in sections:
        root = ET.fromstring(zf.read(name))
        walk(root, Path(name).stem)
    out.text = "\n".join(lines)
    return out


def _tool(name: str) -> str | None:
    """PATH나 현재 가상환경 bin에서 실행 파일을 찾는다."""
    found = shutil.which(name)
    if found:
        return found
    cand = Path(sys.executable).parent / name
    return str(cand) if cand.exists() else None


def _soffice() -> str | None:
    for c in ("soffice", "libreoffice"):
        if found := shutil.which(c):
            return found
    mac = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")
    return str(mac) if mac.exists() else None


def hwp5_via_hwp5txt(path: Path) -> LoadedFile:
    exe = _tool("hwp5txt")
    if not exe:
        raise ReadError("hwp5txt가 없습니다 (pip install pyhwp)")
    r = subprocess.run([exe, str(path)], capture_output=True, timeout=120)
    if r.returncode != 0:
        raise ReadError(f"hwp5txt 실패 (exit {r.returncode}): {r.stderr.decode('utf-8', 'replace')[-300:]}")
    text = r.stdout.decode("utf-8", "replace").strip()
    if not text:
        raise ReadError("hwp5txt 결과가 비어 있습니다")
    if len("".join(text.replace("<표>", "").split())) < MIN_CONVERTED_CHARS:
        raise ReadError("hwp5txt 결과가 거의 비어 있음 (읽기 실패)")
    out = LoadedFile(path, "hwp5", text=text, via=["hwp5txt"])
    out.warnings.append("표 내용 빠짐: hwp5txt는 표 안의 글을 읽지 못합니다(표 자리에 '<표>'만 남음). "
                        "LibreOffice와 H2Orestart로 다시 읽거나 원본을 PDF, DOCX로 요청하세요.")
    return out


CONVERT_TIMEOUT = 60          # 파일 하나 변환 시간 제한(초). 넘으면 변환 실패
MIN_CONVERTED_CHARS = 20      # 변환 결과의 글자(공백 제외)가 이보다 적고 표도 없으면 변환 실패로 본다
_CONVERT_LOCK = threading.Lock()


def _default_lo_profile() -> Path | None:
    """사용자의 LibreOffice 기본 설정 폴더 (H2Orestart가 등록된 곳)."""
    for p in (Path.home() / "Library/Application Support/LibreOffice/4/user",
              Path.home() / ".config/libreoffice/4/user"):
        if p.exists():
            return p
    return None


def convert_profile() -> Path:
    """변환 전용 LibreOffice 사용자 설정. 사용자의 기본 설정을 한 번 복사해 쓴다(등록된 H2Orestart를 그대로 쓰려고).

    기본 설정을 같이 쓰면, 사용자가 LibreOffice를 열어 둔 채로 변환할 때 열린 창에 일을 넘기고 결과 없이 끝난다.
    위치는 AX_LO_PROFILE로 바꿀 수 있다.
    """
    base = Path(os.getenv("AX_LO_PROFILE") or Path.home() / ".cache" / "axagent" / "libreoffice")
    user = base / "user"
    if not user.exists():
        base.mkdir(parents=True, exist_ok=True)
        if (src := _default_lo_profile()) is not None:
            shutil.copytree(src, user, ignore=shutil.ignore_patterns(".lock", "*.lock"))
    return base


def has_h2orestart(profile: Path) -> bool:
    pkgs = profile / "user" / "uno_packages"
    return pkgs.exists() and any("H2Orestart" in p.name for p in pkgs.rglob("*"))


def libreoffice_convert(path: Path, fmt: str = "docx", timeout: int = CONVERT_TIMEOUT) -> LoadedFile:
    """LibreOffice로 docx로 바꿔 읽는다. 한 번에 하나씩(프로세스 안에서는 잠금, 프로세스 사이에는 파일 잠금),
    전용 사용자 설정, 시간 제한. 결과 파일이 없거나 글자가 거의 없으면 변환 실패."""
    exe = _soffice()
    if not exe:
        raise ReadError("LibreOffice(soffice)가 없습니다")
    profile = convert_profile()
    with _CONVERT_LOCK, open(profile / ".axagent-convert.lock", "w") as lockf:
        fcntl.flock(lockf, fcntl.LOCK_EX)
        with tempfile.TemporaryDirectory() as tmp:
            cmd = [exe, f"-env:UserInstallation={profile.resolve().as_uri()}", "--headless", "--norestore",
                   "--convert-to", fmt, "--outdir", tmp, str(path)]
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
            try:
                out, err = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
                raise ReadError(f"LibreOffice 변환이 {timeout}초를 넘어 멈춤 (변환 실패)") from None
            produced = Path(tmp) / (path.stem + "." + fmt)
            msg = (err or out).decode("utf-8", "replace")
            msg = "\n".join(ln for ln in msg.splitlines() if "Fontconfig" not in ln).strip()[-300:]
            if proc.returncode != 0 or not produced.exists():
                raise ReadError(f"LibreOffice 변환 실패 (exit {proc.returncode}): {msg or '출력 파일 없음'}")
            loaded = read_docx(produced)
    if len("".join(loaded.text.split())) < MIN_CONVERTED_CHARS and not loaded.tables:
        raise ReadError("LibreOffice 변환 결과가 비어 있음 (변환 실패)")
    return loaded


def hwp5_via_libreoffice(path: Path) -> LoadedFile:
    """HWP5는 H2Orestart가 있어야 제대로 바뀐다. 없으면 LibreOffice가 실패하지 않고 엉뚱한 글을 내므로 쓰지 않는다
    (실제 샘플에서 H2Orestart 없는 설정으로 바꾸면 1,052자 문서가 17,269자의 깨진 글이 됐다)."""
    if _soffice() and not has_h2orestart(convert_profile()):
        raise ReadError(f"변환 전용 LibreOffice 설정에 H2Orestart가 없습니다 ({HWP_SETUP_DOC})")
    loaded = libreoffice_convert(path)
    loaded.path, loaded.kind = path, "hwp5"
    loaded.via = ["libreoffice", *loaded.via]
    return loaded


# LibreOffice와 H2Orestart가 표를 살리므로 먼저 쓰고, 실패하면 hwp5txt(표 내용은 빠짐)로 넘어간다
HWP5_PATHS = (hwp5_via_libreoffice, hwp5_via_hwp5txt)
TABLE_LOST = "표 내용 빠짐"


def read_hwp5(path: Path) -> LoadedFile:
    tried: list[str] = []
    for fn in HWP5_PATHS:
        try:
            out = fn(path)
            if tried:
                out.warnings.append("앞선 경로 실패: " + " | ".join(tried))
            return out
        except (ReadError, OSError, subprocess.TimeoutExpired) as e:
            tried.append(f"{fn.__name__}: {e}")
    raise ReadError(
        f"{path.name}: HWP5 파일을 읽지 못했습니다. 운영진에게 PDF나 DOCX로 다시 요청하세요. "
        f"설치 방법은 {HWP_SETUP_DOC}. 시도한 경로: " + " | ".join(tried)
    )


READERS = {
    "txt": read_txt,
    "csv": read_csv,
    "xlsx": read_xlsx,
    "docx": read_docx,
    "pptx": read_pptx,
    "pdf": read_pdf,
    "hwpx": read_hwpx,
    "hwp5": read_hwp5,
}
