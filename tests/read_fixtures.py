"""파일 읽기 정확도 시험의 기준 파일과 정답 (11/21 다). 실제 회사 자료는 쓰지 않고 모두 코드로 만든다.

    build_all(폴더) -> [Case]   # 형식마다 내용을 미리 아는 파일과 정답(표의 칸 값, 본문 글)

- 엑셀: 한글, 숫자, 날짜(날짜 형식이 붙은 숫자 포함), 수식(값이 저장된 것과 안 된 것), 병합된 칸(세로 병합, 맨 위 제목 줄 가로 병합),
  여러 시트, 숨긴 시트, 빈 시트, 칸 안 줄바꿈, 맨 위 제목 줄, 빈 행이 끼어 있는 표
- PDF: 글자 PDF(본문과 선으로 그린 표, 한글 CID 글꼴), 스캔한 PDF(글자가 그림), 글자가 적게 뽑히는 PDF
- CSV: UTF-8, UTF-8 BOM, CP949, 칸 안 줄바꿈과 쉼표와 따옴표, 탭과 세미콜론 구분자
- DOCX: 본문, 표, 머리글
- HWPX: 본문과 표(병합 칸). HWP5는 공개 픽스처(tests/fixtures/hwp)를 정답 없이 상태와 글자 수만 본다
- 파일 이름이 한글 NFD(맥 방식)인 파일, 깨진 파일(오류)
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path


@dataclass
class Case:
    name: str                       # 파일 이름(쓴 그대로, NFD일 수 있음)
    fmt: str                        # 보고 표의 형식 묶음
    path: Path
    tables: list[tuple[str, list[str], list[list[str]]]] = field(default_factory=list)   # (시트나 표 이름, 칸 이름, 행)
    text: str = ""                  # 본문 정답(비교 전 공백 정리)
    status: str = "정상"             # 기대 상태: 정상, 글자 없음, 적게 뽑힘, 오류
    warn: list[str] = field(default_factory=list)       # 경고에 있어야 할 낱말
    lost: set[tuple[str, int, int]] = field(default_factory=set)   # 읽을 수 없는 것이 맞는 칸(표 이름, 행, 열): 경고로 알리는 한계
    note: str = ""


# --------------------------------------------------------------------------- 엑셀

RESP_COLS = ["거래처코드", "응답일", "만족도", "의견", "금액", "금액2배"]


def _excel_serial(d: date) -> int:
    return (d - date(1899, 12, 30)).days


def make_xlsx(path: Path) -> Case:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "응답"
    ws["A1"] = "2026 고객 설문 결과"
    ws.merge_cells("A1:F1")                                          # 맨 위 제목 줄(가로 병합)
    for j, h in enumerate(RESP_COLS, 1):
        ws.cell(3, j, h)                                             # 2행은 빈 행
    ws["A4"] = "A-001"
    ws.merge_cells("A4:A5")                                          # 같은 거래처 두 응답(세로 병합)
    ws["B4"] = datetime(2026, 1, 5)
    ws["C4"], ws["D4"], ws["E4"], ws["F4"] = 4, "배송이 빨라요", 120000, "=E4*2"
    ws["B5"] = _excel_serial(date(2026, 1, 6))                       # 날짜 형식이 붙은 숫자
    ws["B5"].number_format = "yyyy-mm-dd"
    ws["C5"], ws["D5"], ws["E5"], ws["F5"] = 3, "포장이\n아쉬워요", 98000.5, "=E5*2"      # 칸 안 줄바꿈, 값이 저장 안 된 수식
    ws["A7"], ws["B7"], ws["C7"] = "A-002", datetime(2026, 1, 7, 14, 30), 5             # 6행은 빈 행
    ws["D7"], ws["E7"], ws["F7"] = "다음에도 주문할게요, 감사합니다", 75000, "=E7*2"
    o = wb.create_sheet("주문")
    for r in (["거래처코드", "주문일", "수량"], ["A-001", datetime(2026, 1, 3), 12], ["A-002", datetime(2026, 1, 4), 7],
              ["A-003", datetime(2026, 2, 1), 30]):
        o.append(r)
    h = wb.create_sheet("메모")
    h.append(["항목", "내용"])
    h.append(["담당", "2월에 다시 연락"])
    h.sheet_state = "hidden"                                         # 숨긴 시트
    wb.create_sheet("빈 시트")
    wb.save(path)
    _cache_formula_values(path, "xl/worksheets/sheet1.xml", {"F4": "240000", "F7": "150000"})   # F5는 값 없이 둠
    return Case(path.name, "엑셀", path, tables=[
        ("sheet:응답", RESP_COLS, [
            ["A-001", "2026-01-05", "4", "배송이 빨라요", "120000", "240000"],
            ["A-001", "2026-01-06", "3", "포장이\n아쉬워요", "98000.5", "197001"],
            ["A-002", "2026-01-07 14:30:00", "5", "다음에도 주문할게요, 감사합니다", "75000", "150000"]]),
        ("sheet:주문", ["거래처코드", "주문일", "수량"], [["A-001", "2026-01-03", "12"], ["A-002", "2026-01-04", "7"],
                                                     ["A-003", "2026-02-01", "30"]]),
        ("sheet:메모", ["항목", "내용"], [["담당", "2월에 다시 연락"]])],
        warn=["숨긴 시트", "값이 저장되지 않은 수식", "병합", "빈 시트"], lost={("sheet:응답", 1, 5)},
        note="F5 수식은 값이 저장되지 않아(엑셀에서 연 적 없이 만든 파일) 읽을 수 없음. 경고로 알림")


def _cache_formula_values(path: Path, member: str, values: dict[str, str]) -> None:
    """openpyxl은 수식의 계산 값을 쓰지 않는다. 엑셀이 저장한 것처럼 일부 수식 칸에 값(<v>)을 넣는다."""
    with zipfile.ZipFile(path) as z:
        items = {n: z.read(n) for n in z.namelist()}
    xml = items[member].decode()
    for ref, v in values.items():
        xml, n = re.subn(rf'(<c r="{ref}"[^>]*>)<f>([^<]*)</f>(?:<v\s*/>|<v></v>)?', rf"\1<f>\2</f><v>{v}</v>", xml)
        assert n == 1, ref
    items[member] = xml.encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in items.items():
            z.writestr(n, b)


# --------------------------------------------------------------------------- CSV

CSV_COLS = ["거래처코드", "의견", "금액"]
CSV_ROWS = [["A-001", "배송이 늦었는데, \"다음엔\" 빨랐으면\n좋겠어요", "12000"],
            ["A-002", "필름 값이 올라 부담돼요", "8000"],
            ["B-010", "만족합니다", "15000"]]


def _csv_text(delim: str = ",") -> str:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delim, lineterminator="\r\n")
    w.writerow(CSV_COLS)
    w.writerows(CSV_ROWS)
    return buf.getvalue()


def make_csvs(out: Path) -> list[Case]:
    specs = [("응답_utf8.csv", "utf-8", ",", "UTF-8"), ("응답_bom.csv", "utf-8-sig", ",", "UTF-8 BOM"),
             ("응답_cp949.csv", "cp949", ",", "CP949"), ("응답_탭.csv", "utf-8", "\t", "탭 구분"),
             ("응답_세미콜론.csv", "utf-8", ";", "세미콜론 구분")]
    cases = []
    for name, enc, delim, note in specs:
        p = out / name
        p.write_bytes(_csv_text(delim).encode(enc))
        cases.append(Case(name, "CSV", p, tables=[("csv", CSV_COLS, [list(r) for r in CSV_ROWS])], note=note))
    return cases


# --------------------------------------------------------------------------- DOCX

DOCX_HEADER = "롯데 고객 설문 보고서 · 대외비"
DOCX_BODY = ["2026년 1분기 고객 설문 결과를 정리했습니다.", "배송 지연 불만이 지난 분기보다 늘었습니다."]


def make_docx(path: Path) -> Case:
    import docx

    d = docx.Document()
    d.sections[0].header.paragraphs[0].text = DOCX_HEADER
    for t in DOCX_BODY:
        d.add_paragraph(t)
    tbl = d.add_table(rows=3, cols=2)
    for i, row in enumerate([["원인", "건수"], ["배송 지연", "14"], ["가격 부담", "9"]]):
        for j, v in enumerate(row):
            tbl.cell(i, j).text = v
    d.save(path)
    return Case(path.name, "DOCX", path, tables=[("docx:표1", ["원인", "건수"], [["배송 지연", "14"], ["가격 부담", "9"]])],
                text="\n".join([DOCX_HEADER, *DOCX_BODY]))


# --------------------------------------------------------------------------- PDF


def _hex(s: str) -> str:
    return "<" + s.encode("utf-16-be").hex().upper() + ">"


def _pdf(pages: list[dict]) -> bytes:
    """손으로 만든 PDF. 쪽마다 ops(그리기 명령, 한글은 CID 글꼴 F1), image(PIL 그림, 선택). 글꼴은 넣지 않고 Adobe-Korea1을 쓴다."""
    objs: list[bytes] = [b"", b""]          # 1: 카탈로그, 2: 쪽 목록 (뒤에서 채움)
    font = 3
    objs.append(b"<< /Type /Font /Subtype /Type0 /BaseFont /HYGoThic-Medium /Encoding /UniKS-UCS2-H /DescendantFonts [4 0 R] >>")
    objs.append(b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /HYGoThic-Medium /CIDSystemInfo << /Registry (Adobe) "
                b"/Ordering (Korea1) /Supplement 2 >> /FontDescriptor 5 0 R /DW 1000 >>")
    objs.append(b"<< /Type /FontDescriptor /FontName /HYGoThic-Medium /Flags 4 /FontBBox [0 -148 1001 880] /ItalicAngle 0 "
                b"/Ascent 880 /Descent -120 /CapHeight 880 /StemV 93 >>")
    kids = []
    for pg in pages:
        ops = list(pg.get("ops") or [])
        res = f"/Font << /F1 {font} 0 R >>"
        if pg.get("image") is not None:
            im = pg["image"].convert("L")
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=70)
            data = buf.getvalue()
            objs.append(f"<< /Type /XObject /Subtype /Image /Width {im.width} /Height {im.height} /ColorSpace /DeviceGray "
                        f"/BitsPerComponent 8 /Filter /DCTDecode /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream")
            res += f" /XObject << /Im1 {len(objs)} 0 R >>"
            ops.insert(0, "q 540 0 0 700 36 46 cm /Im1 Do Q")
        stream = "\n".join(ops).encode()
        objs.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
        content = len(objs)
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content} 0 R /Resources << {res} >> >>"
                    .encode())
        kids.append(len(objs))
    objs[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode()
    out = bytearray(b"%PDF-1.4\n")
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode()
    return bytes(out)


PDF_BODY = ["고객 설문 결과 요약입니다.", "배송 지연을 꼽은 거래처가 가장 많았습니다."]
PDF_TABLE = (["원인", "거래처 수", "비율"], [["배송 지연", "14", "35%"], ["가격 부담", "9", "22%"], ["품질 불만", "6", "15%"]])


def make_text_pdf(path: Path) -> Case:
    ops = ["0.5 w"]
    y0 = 700
    for k, line in enumerate(PDF_BODY):
        ops.append(f"BT /F1 12 Tf 72 {750 - 18 * k} Td {_hex(line)} Tj ET")
    head, rows = PDF_TABLE
    n = len(rows) + 1
    xs = [72, 202, 302, 392]
    for i in range(n + 1):
        ops.append(f"{xs[0]} {y0 - 20 * i} m {xs[-1]} {y0 - 20 * i} l S")
    for x in xs:
        ops.append(f"{x} {y0 - 20 * n} m {x} {y0} l S")
    for i, row in enumerate([head, *rows]):
        for j, v in enumerate(row):
            ops.append(f"BT /F1 10 Tf {xs[j] + 5} {y0 - 20 * i - 14} Td {_hex(v)} Tj ET")
    ops.append(f"BT /F1 12 Tf 72 {y0 - 20 * n - 30} Td {_hex('표는 거래처 40곳 기준입니다.')} Tj ET")
    page2 = [f"BT /F1 12 Tf 72 {740 - 18 * k} Td {_hex(t)} Tj ET" for k, t in enumerate(
        ["다음 분기에는 배송 일정을 미리 알리는 안내를 시험합니다.", "가격 부담 거래처에는 묶음 할인을 제안합니다.",
         "품질 불만은 교환 절차를 줄여 대응합니다.", "결과는 4월 회의에서 다시 봅니다."])]
    path.write_bytes(_pdf([{"ops": ops}, {"ops": page2}]))
    return Case(path.name, "PDF", path, tables=[("pdf:1쪽:표1", head, rows)],
                text="\n".join([*PDF_BODY, "표는 거래처 40곳 기준입니다.", "다음 분기에는 배송 일정을 미리 알리는 안내를 시험합니다.",
                                "가격 부담 거래처에는 묶음 할인을 제안합니다.", "품질 불만은 교환 절차를 줄여 대응합니다.",
                                "결과는 4월 회의에서 다시 봅니다."]))


def make_lineless_pdf(path: Path) -> Case:
    """선 없이 글자만 줄 맞춰 놓은 표. pdfplumber는 선으로 그린 표만 표로 찾아, 이 표는 글로만 들어온다(한계, 경고로 알림)."""
    head, rows = PDF_TABLE
    xs = [72, 202, 302]
    note = "표는 지난 분기 설문에서 원인 문항에 답한 거래처 40곳을 기준으로 셌습니다."
    ops = [f"BT /F1 12 Tf 72 750 Td {_hex('원인별 거래처 수')} Tj ET", f"BT /F1 10 Tf 72 730 Td {_hex(note)} Tj ET"]
    for i, row in enumerate([head, *rows]):
        for j, v in enumerate(row):
            ops.append(f"BT /F1 10 Tf {xs[j]} {700 - 18 * i} Td {_hex(v)} Tj ET")
    path.write_bytes(_pdf([{"ops": ops}]))
    lost = {("pdf:1쪽:표1", i, j) for i in range(-1, len(rows)) for j in range(len(head))}     # -1은 칸 이름 행
    return Case(path.name, "PDF", path, tables=[("pdf:1쪽:표1", head, rows)],
                text=f"원인별 거래처 수\n{note}\n" + "\n".join(" ".join(r) for r in [head, *rows]), warn=["표를 찾지 못함"],
                lost=lost,
                note="선이 없는 표는 표로 읽지 못하고 글로 들어옴(칸 이름도 못 읽음). 경고로 알리고 원본 엑셀이나 CSV를 요청")


def _scan_image(lines: list[str]):
    from PIL import Image, ImageDraw

    im = Image.new("L", (850, 1100), 255)
    d = ImageDraw.Draw(im)
    for k, t in enumerate(lines):
        d.text((60, 80 + 40 * k), t, fill=0)
    for k in range(6):                         # 표처럼 보이는 선
        d.line((60, 400 + 40 * k, 790, 400 + 40 * k), fill=0, width=2)
    return im


def make_scanned_pdf(path: Path) -> Case:
    lines = ["Survey result (scanned page)", "Delivery delay 14", "Price burden 9"]
    path.write_bytes(_pdf([{"image": _scan_image(lines)}, {"image": _scan_image(lines[:1])}]))
    return Case(path.name, "PDF", path, text="\n".join(lines), status="글자 없음", warn=["글자 인식"],
                note="글자가 그림이라 뽑을 글자가 없음(글자 인식 도구가 없어 읽지 못함)")


def make_sparse_pdf(path: Path) -> Case:
    pages = [{"image": _scan_image(["scanned body"]), "ops": [f"BT /F1 9 Tf 72 30 Td {_hex('1쪽')} Tj ET"]},
             {"image": _scan_image(["scanned body 2"]), "ops": [f"BT /F1 9 Tf 72 30 Td {_hex('2쪽')} Tj ET"]}]
    path.write_bytes(_pdf(pages))
    return Case(path.name, "PDF", path, text="1쪽\n2쪽", status="적게 뽑힘", warn=["적게 뽑힘"],
                note="본문은 그림이고 쪽 번호만 글자라 쪽당 글자 수가 기준보다 적음")


# --------------------------------------------------------------------------- HWPX

HP = "http://www.hancom.co.kr/hwpml/2011/paragraph"


def _tc(text: str, r: int, c: int, rs: int = 1, cs: int = 1) -> str:
    return (f'<hp:tc><hp:cellAddr colAddr="{c}" rowAddr="{r}"/><hp:cellSpan colSpan="{cs}" rowSpan="{rs}"/>'
            f'<hp:subList><hp:p><hp:run><hp:t>{text}</hp:t></hp:run></hp:p></hp:subList></hp:tc>')


def make_hwpx(path: Path) -> Case:
    rows = [[_tc("유형", 0, 0), _tc("원인", 0, 1), _tc("건수", 0, 2)],
            [_tc("기업과 제휴처", 1, 0, rs=2), _tc("배송 지연", 1, 1), _tc("11", 1, 2)],
            [_tc("가격 부담", 2, 1), _tc("4", 2, 2)],
            [_tc("키오스크와 사진관", 3, 0), _tc("기기 고장", 3, 1), _tc("7", 3, 2)]]
    tbl = "".join(f"<hp:tr>{''.join(r)}</hp:tr>" for r in rows)
    section = (f'<?xml version="1.0" encoding="UTF-8"?><hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
               f'xmlns:hp="{HP}"><hp:p><hp:run><hp:t>거래처 인터뷰 정리</hp:t></hp:run></hp:p>'
               f'<hp:p><hp:run><hp:tbl>{tbl}</hp:tbl></hp:run></hp:p>'
               f'<hp:p><hp:run><hp:t>다음 회차에서 배송 문항을 더 묻습니다.</hp:t></hp:run></hp:p></hs:sec>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", section)
    return Case(path.name, "HWPX", path, tables=[("hwpx:section0:표1", ["유형", "원인", "건수"], [
        ["기업과 제휴처", "배송 지연", "11"], ["기업과 제휴처", "가격 부담", "4"], ["키오스크와 사진관", "기기 고장", "7"]])],
        text="거래처 인터뷰 정리\n다음 회차에서 배송 문항을 더 묻습니다.")


# --------------------------------------------------------------------------- 이름과 오류


def make_nfd(out: Path) -> Case:
    name = unicodedata.normalize("NFD", "맥에서_보낸_응답.csv")
    p = out / name
    p.write_bytes(_csv_text().encode("utf-8"))
    return Case(name, "파일 이름 NFD", p, tables=[("csv", CSV_COLS, [list(r) for r in CSV_ROWS])],
                note="파일 이름이 맥 방식(NFD). 읽은 뒤 NFC 이름으로 기록되는지 봄")


def make_broken(out: Path) -> Case:
    p = out / "깨진파일.xlsx"
    p.write_bytes(b"PK\x03\x04 broken" + bytes(range(64)))
    return Case(p.name, "오류", p, status="오류")


def build_all(out: Path) -> list[Case]:
    out.mkdir(parents=True, exist_ok=True)
    return [make_xlsx(out / "설문결과.xlsx"), *make_csvs(out), make_docx(out / "보고서.docx"),
            make_text_pdf(out / "요약보고서.pdf"), make_lineless_pdf(out / "선없는표.pdf"), make_scanned_pdf(out / "스캔본.pdf"),
            make_sparse_pdf(out / "쪽번호만.pdf"),
            make_hwpx(out / "인터뷰정리.hwpx"), make_nfd(out), make_broken(out)]
