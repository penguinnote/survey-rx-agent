import zipfile
from pathlib import Path

import pytest

from axagent.ingest import readers
from axagent.ingest.readers import ReadError, read_any, save_raw

FIXTURES = Path(__file__).parent / "fixtures" / "hwp"


# --------------------------------------------------------------------------- 표 형식


def test_csv_cp949_tab_delimited(tmp_path):
    p = tmp_path / "응답.csv"
    p.write_bytes("고객코드\t회차\t응답\nK-001\t1\t공급이 늦어요\nK-002\t1\t만족\n".encode("cp949"))
    f = read_any(p)
    t = f.tables[0]
    assert t.columns == ["고객코드", "회차", "응답"]
    assert t.rows[0] == ["K-001", "1", "공급이 늦어요"]
    assert "\\t" in f.via[0]


def test_csv_header_dedup_and_blank_names(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("응답,응답,\n1,2,3\n", encoding="utf-8-sig")
    assert read_any(p).tables[0].columns == ["응답", "응답_2", "열3"]


def test_xlsx_all_sheets_skip_blank_rows(tmp_path):
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "응답"
    ws.append([])
    ws.append(["고객코드", "점수"])
    ws.append(["P-1", 4.0])
    ws2 = wb.create_sheet("주문")
    ws2.append(["고객코드", "수량"])
    ws2.append(["P-1", 3])
    wb.create_sheet("빈 시트")
    p = tmp_path / "data.xlsx"
    wb.save(p)
    f = read_any(p)
    assert [t.source for t in f.tables] == ["sheet:응답", "sheet:주문"]
    assert f.tables[0].rows == [["P-1", "4"]]
    assert any("빈 시트" in w for w in f.warnings)


def test_old_xls_is_rejected_with_guidance(tmp_path):
    p = tmp_path / "old.xls"
    p.write_bytes(b"\xd0\xcf\x11\xe0")
    with pytest.raises(ReadError, match="xlsx로 저장"):
        read_any(p)


# --------------------------------------------------------------------------- 문서 형식


def test_docx_text_and_table(tmp_path):
    import docx

    d = docx.Document()
    d.add_paragraph("컨설팅 요약")
    tbl = d.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text, tbl.cell(0, 1).text = "원인", "처방"
    tbl.cell(1, 0).text, tbl.cell(1, 1).text = "공급 지연", "발주 주기 조정"
    p = tmp_path / "c.docx"
    d.save(p)
    f = read_any(p)
    assert "컨설팅 요약" in f.text
    assert f.tables[0].columns == ["원인", "처방"] and f.tables[0].rows == [["공급 지연", "발주 주기 조정"]]


def test_pptx_slide_text_table_and_group(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[5])
    s1.shapes.title.text = "현황 진단"
    grp = s1.shapes.add_group_shape()
    grp.shapes.add_textbox(Inches(1), Inches(2), Inches(3), Inches(1)).text_frame.text = "묶음 안 글자"
    s2 = prs.slides.add_slide(prs.slide_layouts[5])
    tb = s2.shapes.add_table(2, 2, Inches(1), Inches(1), Inches(4), Inches(1)).table
    tb.cell(0, 0).text, tb.cell(0, 1).text = "지역", "출력량"
    tb.cell(1, 0).text, tb.cell(1, 1).text = "서울", "1200"
    p = tmp_path / "deck.pptx"
    prs.save(p)
    f = read_any(p)
    assert "[1번 슬라이드]" in f.text and "현황 진단" in f.text and "묶음 안 글자" in f.text
    assert f.tables[0].source == "pptx:2번 슬라이드:표1"
    assert f.tables[0].rows == [["서울", "1200"]]


def _pdf_with_table(path: Path) -> None:
    """선으로 그린 2x2 표와 표 밖 문장 하나가 있는 최소 PDF (ASCII)."""
    ops = ["0.5 w"]
    for y in (700, 680, 660):
        ops.append(f"100 {y} m 300 {y} l S")
    for x in (100, 200, 300):
        ops.append(f"{x} 660 m {x} 700 l S")
    cells = [(105, 686, "Region"), (205, 686, "Prints"), (105, 666, "Seoul"), (205, 666, "1200")]
    for x, y, s in cells:
        ops.append(f"BT /F1 10 Tf {x} {y} Td ({s}) Tj ET")
    ops.append("BT /F1 12 Tf 100 750 Td (Summary outside table) Tj ET")
    stream = "\n".join(ops).encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{off:010d} 00000 n \n".encode() for off in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(bytes(out))


def test_pdf_table_preferred_over_scattered_text(tmp_path):
    p = tmp_path / "report.pdf"
    _pdf_with_table(p)
    f = read_any(p)
    assert f.via == ["pdfplumber"]
    assert f.tables and f.tables[0].columns == ["Region", "Prints"] and f.tables[0].rows == [["Seoul", "1200"]]
    assert "Summary outside table" in f.text
    assert "Seoul" not in f.text  # 표 영역 글자는 본문에 섞이지 않음


# --------------------------------------------------------------------------- HWPX


HP = "http://www.hancom.co.kr/hwpml/2011/paragraph"


def _hwpx(path: Path) -> None:
    section = f"""<?xml version="1.0" encoding="UTF-8"?>
<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" xmlns:hp="{HP}">
  <hp:p><hp:run><hp:t>설문 결과 요약</hp:t></hp:run></hp:p>
  <hp:p><hp:run><hp:tbl>
    <hp:tr><hp:tc><hp:subList><hp:p><hp:run><hp:t>문항</hp:t></hp:run></hp:p></hp:subList></hp:tc>
           <hp:tc><hp:subList><hp:p><hp:run><hp:t>평균</hp:t></hp:run></hp:p></hp:subList></hp:tc></hp:tr>
    <hp:tr><hp:tc><hp:subList><hp:p><hp:run><hp:t>공급 만족도</hp:t></hp:run></hp:p></hp:subList></hp:tc>
           <hp:tc><hp:subList><hp:p><hp:run><hp:t>3.2</hp:t></hp:run></hp:p></hp:subList></hp:tc></hp:tr>
  </hp:tbl></hp:run></hp:p>
  <hp:p><hp:run><hp:t>끝.</hp:t></hp:run></hp:p>
</hs:sec>"""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", section)


def test_hwpx_text_and_table(tmp_path):
    p = tmp_path / "보고서.hwpx"
    _hwpx(p)
    f = read_any(p)
    assert f.text.splitlines() == ["설문 결과 요약", "끝."]
    assert f.tables[0].columns == ["문항", "평균"] and f.tables[0].rows == [["공급 만족도", "3.2"]]


def test_hwp_extension_with_zip_content_is_read_as_hwpx(tmp_path):
    p = tmp_path / "사실은HWPX.hwp"
    _hwpx(p)
    assert read_any(p).kind == "hwpx"


# --------------------------------------------------------------------------- HWP5 경로


def _ole_file(path: Path) -> None:
    path.write_bytes(readers.OLE_MAGIC + b"\x00" * 512)


def test_hwp5_all_paths_fail_gives_guidance(tmp_path, monkeypatch):
    p = tmp_path / "x.hwp"
    _ole_file(p)
    monkeypatch.setattr(readers, "_tool", lambda name: None)
    monkeypatch.setattr(readers, "_soffice", lambda: None)
    with pytest.raises(ReadError) as e:
        read_any(p)
    msg = str(e.value)
    assert "PDF나 DOCX" in msg and "hwp5txt" in msg and "LibreOffice" in msg and "setup-hwp.md" in msg


def test_hwp5_falls_back_to_libreoffice(tmp_path, monkeypatch):
    p = tmp_path / "x.hwp"
    _ole_file(p)

    def fail(path):
        raise ReadError("hwp5txt 실패")

    def ok(path):
        return readers.LoadedFile(path, "hwp5", text="변환됨", via=["libreoffice", "python-docx"])

    monkeypatch.setattr(readers, "HWP5_PATHS", (fail, ok))
    f = read_any(p)
    assert f.text == "변환됨" and f.via[0] == "libreoffice"
    assert any("hwp5txt 실패" in w for w in f.warnings)


def _fixtures(*exts):
    if not FIXTURES.exists():
        return []
    return sorted(p for p in FIXTURES.iterdir() if p.suffix.lower() in exts)


@pytest.mark.skipif(not _fixtures(".hwp", ".hwpx"), reason="tests/fixtures/hwp/에 HWP 샘플이 아직 없음")
@pytest.mark.parametrize("path", _fixtures(".hwp", ".hwpx"), ids=lambda p: p.name)
def test_real_hwp_fixtures(path):
    try:
        f = read_any(path)
    except ReadError as e:
        pytest.skip(f"이 환경에 HWP5 도구가 없음: {e}")
    assert f.text.strip() or f.tables


# --------------------------------------------------------------------------- 기타


def test_unknown_extension(tmp_path):
    p = tmp_path / "a.key"
    p.write_text("x")
    with pytest.raises(ReadError, match="지원하지 않는"):
        read_any(p)


def test_save_raw_is_content_addressed(tmp_path):
    src = tmp_path / "응답.csv"
    src.write_text("a\n1\n", encoding="utf-8")
    d1, h1 = save_raw(src, tmp_path / "raw")
    d2, h2 = save_raw(src, tmp_path / "raw")
    assert d1 == d2 and h1 == h2 and d1.read_text(encoding="utf-8") == "a\n1\n"


# --------------------------------------------------------------------------- 11/19: 읽기 순서, 병합 칸, 시간 제한, 빈 결과


def test_hwp5_tries_libreoffice_first_then_hwp5txt_marks_table_lost(tmp_path, monkeypatch):
    from axagent.ingest import readers

    p = tmp_path / "a.hwp"
    p.write_bytes(readers.OLE_MAGIC + b"\x00" * 100)               # OLE 머리 (HWP5로 본다)
    order = []

    def lo(path):
        order.append("libreoffice")
        raise ReadError("LibreOffice 변환 결과가 비어 있음 (변환 실패)")

    def txt(path):
        order.append("hwp5txt")
        out = readers.LoadedFile(path, "hwp5", text="본문 글", via=["hwp5txt"])
        out.warnings.append("표 내용 빠짐: hwp5txt는 표 안의 글을 읽지 못합니다")
        return out

    monkeypatch.setattr(readers, "HWP5_PATHS", (lo, txt))
    f = read_any(p)
    assert order == ["libreoffice", "hwp5txt"] and f.via == ["hwp5txt"]
    assert any(w.startswith("표 내용 빠짐") for w in f.warnings) and any("변환 실패" in w for w in f.warnings)
    assert readers.HWP5_PATHS is not None


def test_default_hwp5_order_is_libreoffice_first():
    from axagent.ingest import readers

    assert [fn.__name__ for fn in readers.HWP5_PATHS] == ["hwp5_via_libreoffice", "hwp5_via_hwp5txt"]


def test_hwpx_merged_cells_are_filled():
    import xml.etree.ElementTree as ET

    from axagent.ingest.readers import hwpx_grid

    def tc(text, r, c, rs=1, cs=1):
        return (f'<hp:tc><hp:subList><hp:p><hp:run><hp:t>{text}</hp:t></hp:run></hp:p></hp:subList>'
                f'<hp:cellAddr colAddr="{c}" rowAddr="{r}"/><hp:cellSpan colSpan="{cs}" rowSpan="{rs}"/></hp:tc>')

    xml = (f'<hp:tbl xmlns:hp="{HP}"><hp:tr>{tc("담당 부서", 0, 0, rs=2)}{tc("책임자", 0, 1)}{tc("과장", 0, 2)}</hp:tr>'
           f'<hp:tr>{tc("담당자", 1, 1)}{tc("사무관", 1, 2)}</hp:tr></hp:tbl>')
    grid = hwpx_grid(ET.fromstring(xml))
    assert grid == [["담당 부서", "책임자", "과장"], ["담당 부서", "담당자", "사무관"]]   # 병합 칸 값이 채워져 열이 맞는다


def _fake_soffice(tmp_path, body):
    exe = tmp_path / "soffice"
    exe.write_text("#!/bin/sh\n" + body + "\n")
    exe.chmod(0o755)
    return str(exe)


def test_libreoffice_timeout_is_failure(tmp_path, monkeypatch):
    from axagent.ingest import readers

    monkeypatch.setenv("AX_LO_PROFILE", str(tmp_path / "profile"))
    monkeypatch.setattr(readers, "_soffice", lambda: _fake_soffice(tmp_path, "sleep 5"))
    with pytest.raises(ReadError, match="1초를 넘어 멈춤"):
        readers.libreoffice_convert(tmp_path / "x.hwp", timeout=1)


def test_libreoffice_empty_output_is_failure(tmp_path, monkeypatch):
    import docx

    from axagent.ingest import readers

    empty = tmp_path / "empty.docx"
    docx.Document().save(str(empty))
    # 가짜 soffice: --outdir 뒤 폴더에 빈 docx를 만든다
    body = ('out=""; prev=""; for a in "$@"; do if [ "$prev" = "--outdir" ]; then out="$a"; fi; prev="$a"; done; '
            f'cp "{empty}" "$out/x.docx"')
    monkeypatch.setenv("AX_LO_PROFILE", str(tmp_path / "profile"))
    monkeypatch.setattr(readers, "_soffice", lambda: _fake_soffice(tmp_path, body))
    with pytest.raises(ReadError, match="비어 있음"):
        readers.libreoffice_convert(tmp_path / "x.hwp")


def test_hwp5_conversion_refused_without_h2orestart(tmp_path, monkeypatch):
    """H2Orestart가 없으면 LibreOffice가 깨진 글을 내므로 HWP5 변환에 쓰지 않는다."""
    from axagent.ingest import readers

    monkeypatch.setenv("AX_LO_PROFILE", str(tmp_path / "profile"))
    monkeypatch.setattr(readers, "_default_lo_profile", lambda: None)
    monkeypatch.setattr(readers, "_soffice", lambda: _fake_soffice(tmp_path, "exit 0"))
    with pytest.raises(ReadError, match="H2Orestart가 없습니다"):
        readers.hwp5_via_libreoffice(tmp_path / "x.hwp")


LO_READY = None


def _lo_ready():
    from axagent.ingest import readers

    return readers._soffice() is not None and readers.has_h2orestart(readers.convert_profile())


@pytest.mark.skipif(not _fixtures(".hwp"), reason="tests/fixtures/hwp/에 HWP5 샘플이 아직 없음")
@pytest.mark.parametrize("path", _fixtures(".hwp"), ids=lambda p: p.name)
def test_real_hwp5_keeps_tables_via_libreoffice(path):
    if not _lo_ready():
        pytest.skip("LibreOffice와 H2Orestart가 없는 환경")
    f = read_any(path)
    assert f.via[0] == "libreoffice" and f.tables and not any(w.startswith("표 내용 빠짐") for w in f.warnings)


@pytest.mark.skipif(not _fixtures(".hwpx"), reason="tests/fixtures/hwp/에 HWPX 샘플이 아직 없음")
@pytest.mark.parametrize("path", _fixtures(".hwpx"), ids=lambda p: p.name)
def test_real_hwpx_tables_match_libreoffice(path):
    """직접 읽은 HWPX 표가 병합 칸까지 LibreOffice 변환 결과와 같다."""
    import re

    from axagent.ingest.readers import libreoffice_convert, read_hwpx

    if not _lo_ready():
        pytest.skip("LibreOffice가 없는 환경")
    ns = lambda s: re.sub(r"\s+", "", s or "")
    a, b = read_hwpx(path), libreoffice_convert(path)
    assert [t.shape for t in a.tables] == [t.shape for t in b.tables]
    for ta, tb in zip(a.tables, b.tables):
        assert [[ns(c) for c in r] for r in [ta.columns] + ta.rows] == [[ns(c) for c in r] for r in [tb.columns] + tb.rows]


def test_title_rows_above_header_are_skipped(tmp_path):
    """결함 시험(11/20): 엑셀 맨 위 제목 줄을 칸 이름으로 쓰던 것."""
    from openpyxl import Workbook

    from axagent.ingest.readers import make_table, read_any

    wb = Workbook()
    ws = wb.active
    ws.append(["2026 고객 설문 결과 (가상)"])
    ws.append([])
    ws.append(["작성: 영업지원팀", None, None])
    ws.append(["거래처번호", "구분", "차수", "Q1"])
    ws.append(["K-1", "키오스크", "1차", 4])
    wb.save(tmp_path / "a.xlsx")
    t = read_any(tmp_path / "a.xlsx").tables[0]
    assert t.columns == ["거래처번호", "구분", "차수", "Q1"] and t.rows == [["K-1", "키오스크", "1차", "4"]]
    sparse = make_table("csv", [["코드", "", "", "메모"], ["K-1", "a", "b", "c"]])      # 드문드문한 칸 이름은 그대로
    assert sparse.columns[0] == "코드" and sparse.rows == [["K-1", "a", "b", "c"]]
