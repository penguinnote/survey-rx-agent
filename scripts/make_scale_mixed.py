"""규모 시험 자료 (11/22 규모 시험). 본선 데이터의 위쪽 한계로 본 한 가지 크기: 거래처 800, 파일 300개.
씨앗을 고정해 늘 같은 파일이 나온다. 이름·상호는 넣지 않는다. 저장소 밖(예: ~/dev/ax-scale-mixed)에 쓴다.

    .venv/bin/python scripts/make_scale_mixed.py --out ~/dev/ax-scale-mixed

- 크기: 거래처 800, 응답 8천(거래처당 10), 주문 8만(거래처당 100, 12부와 같은 비율). 문서 글은 약 1천만 자(연금 과제의 본문 조각
  약 1만 5천 개를 조각당 700자 안팎으로 본 분량).
- 형식 섞기(고유 파일 150개): 표 30개(CSV와 엑셀, 주문은 월별 13개, 응답은 회차·지역별 9개, 기기는 분기별 4개, 11부 낯선 형식
  일부: cp949, 세미콜론, 제목 줄 두 개, 엑셀 날짜 숫자), 문서 120개(PDF 48, DOCX 30, HWPX 24, TXT 18, 1~60쪽, PDF에는 선 있는 표와
  선 없는 표).
- 같은 내용 다른 파일(150개): 표는 같은 데이터를 다른 형식으로(CSV ↔ 엑셀), 문서는 다시 저장하거나 다시 스캔한 것처럼(바이트는
  다르고 글은 같거나 거의 같음: 띄어쓰기·줄바꿈 차이, 쪽마다 글자 한두 개 다름).
- 선 없는 표 시험 파일 5개(정답 포함)는 따로 lineless/ 아래에(규모 시험 6, 실제 모델 시험용).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import random
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from read_fixtures import _hex, _pdf, _tc  # noqa: E402

N_ACC, PER_RESP, PER_ORD = 800, 10, 100
ROUNDS = {"1": "2025-09-02", "2": "2025-12-02", "3": "2026-03-03"}
MONTHS = [f"2025-{m:02d}" for m in range(3, 13)] + [f"2026-{m:02d}" for m in range(1, 4)]
REGIONS = ["서울", "부산", "대구", "인천", "광주", "대전", "경기"]
REGION_GROUPS = {"수도권": ["서울", "인천", "경기"], "영남": ["부산", "대구"], "기타": ["광주", "대전"]}
TEXTS = {"기업과 제휴처": ["하객이 많은 날은 필름이 모자라요", "올해 예식이 많이 줄었어요", "행사용 템플릿이 있으면 좋겠어요",
                    "본사 응대가 늦어요", "팔아도 남는 게 없어요"],
         "키오스크와 사진관": ["인화지를 주문하면 열흘 넘게 걸려요", "기계가 자주 멈춰요 수리도 늦고", "근처에 셀프 사진관이 생겼어요",
                     "소모품 단가가 올라서 힘들어요"]}
CAUSES = ["소모품 공급 지연", "행사 중 필름 부족", "행사 수요 감소", "기기 고장과 관리 불만", "상권 변화", "본사 지원 불만", "가격 부담"]
ACTIONS = ["발주 주기 조정", "행사 규모별 필름 수량 제안", "비수기 행사 연계 제안", "기기 수리 우선 처리", "상권 맞춤 출력 상품 추천",
           "본사 지원 강화", "묶음 단가 제안"]
RESULTS = ["결품이 줄었다", "주문이 회복되었다", "재계약했다", "변화가 없었다", "문의가 늘었다", "거래가 끊겼다"]
DOC_KINDS = (("pdf", 48), ("docx", 30), ("hwpx", 24), ("txt", 18))
PAGE_CHARS = 2900


def accounts() -> list[tuple[str, str, str]]:
    rng = random.Random("규모시험-거래처")
    return [(f"{'B' if i % 2 else 'K'}-{i:04d}", "기업과 제휴처" if i % 2 else "키오스크와 사진관", rng.choice(REGIONS))
            for i in range(N_ACC)]


# --------------------------------------------------------------------------- 표


def _write_table(path: Path, head: list[str], rows: list[list], *, fmt: str, variant: str = "") -> None:
    """fmt: csv | xlsx. variant: cp949 | semicolon | title_rows | excel_serial (11부 낯선 형식)."""
    if fmt == "csv":
        delim = ";" if variant == "semicolon" else ","
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=delim, lineterminator="\n")
        w.writerow(head)
        w.writerows(rows)
        path.write_bytes(buf.getvalue().encode("cp949" if variant == "cp949" else "utf-8"))
        return
    import openpyxl
    from datetime import date

    wb = openpyxl.Workbook()
    ws = wb.active
    if variant == "title_rows":
        ws.append(["거래처 주문 내역(가상)"])
        ws.append(["작성: 영업지원팀"])
    ws.append(head)
    for r in rows:
        if variant == "excel_serial":
            r = [(date.fromisoformat(v) - date(1899, 12, 30)).days if isinstance(v, str) and len(v) == 10 and v[4] == "-" else v
                 for v in r]
        ws.append(r)
    wb.save(path)


def write_tables(out: Path, accs: list) -> list[dict]:
    """고유 표 파일과 같은 내용 다른 형식 파일. 돌려주는 목록: {file, kind, dup_of}."""
    rng = random.Random("규모시험-표")
    made: list[dict] = []
    tdir = out / "표"
    tdir.mkdir(parents=True, exist_ok=True)

    def add(name: str, head: list[str], rows: list[list], fmt: str, variant: str = "") -> None:
        p = tdir / f"{name}.{fmt}"
        _write_table(p, head, rows, fmt=fmt, variant=variant)
        other = "xlsx" if fmt == "csv" else "csv"
        q = tdir / f"{name}_사본.{other}"                      # 같은 데이터를 다른 형식으로(낯선 꼴은 빼고 보통 꼴로)
        _write_table(q, head, rows, fmt=other)
        made.append({"file": str(p), "kind": "표", "dup_of": None})
        made.append({"file": str(q), "kind": "표", "dup_of": str(p)})

    add("고객정보", ["고객코드", "고객유형", "지역"], [[c, t, r] for c, t, r in accs], "csv")
    drop = {c for c, _, _ in accs if rng.random() < 0.25}
    variants = {"2025-05": "cp949", "2025-08": "semicolon", "2025-11": "title_rows", "2026-02": "excel_serial"}
    for k, m in enumerate(MONTHS):                           # 주문: 월별 13개(CSV와 엑셀 섞음, 낯선 꼴 넷)
        rows = []
        for c, t, _ in accs:
            for _ in range(PER_ORD // len(MONTHS) + (1 if rng.random() < (PER_ORD % len(MONTHS)) / len(MONTHS) else 0)):
                q = rng.randint(1, 20)
                if c in drop and m >= "2025-12":
                    q = max(1, q // 2)
                rows.append([c, f"{m}-{rng.randint(1, 28):02d}", "필름" if t == "기업과 제휴처" else "인화지", q, q * 12000])
        v = variants.get(m, "")
        fmt = "xlsx" if v in ("title_rows", "excel_serial") or (not v and k % 2) else "csv"
        add(f"주문_{m}", ["고객번호", "주문일자", "품목", "수량", "금액"], rows, fmt, v)
    for rnd, day in ROUNDS.items():                          # 응답: 회차 × 지역 묶음 9개
        for g, regs in REGION_GROUPS.items():
            rows = []
            for c, t, r in accs:
                if r not in regs:
                    continue
                for q in ("Q1", "Q2", "Q3"):
                    rows.append([c, t, rnd, q, rng.randint(1, 5), f"{day} 10:00"])
                if rng.random() < 0.4:
                    rows.append([c, t, rnd, "Q9", rng.choice(TEXTS[t]), f"{day} 10:00"])
            add(f"응답_{rnd}회차_{g}", ["고객코드", "고객유형", "회차", "문항ID", "응답", "응답일시"], rows,
                "xlsx" if g == "영남" else "csv")
    kiosks = [(c, r) for c, t, r in accs if t == "키오스크와 사진관"]
    for qn, ms in enumerate((MONTHS[0:3], MONTHS[3:6], MONTHS[6:9], MONTHS[9:13]), start=1):   # 기기: 분기별 4개
        rows = [[f"D-{c[2:]}", c, f"{r} 가상로", m, rng.randint(600, 1400) // (2 if c in drop and m >= "2025-12" else 1)]
                for c, r in kiosks for m in ms]
        add(f"기기_{qn}분기", ["기기ID", "고객코드", "설치위치", "집계월", "출력매수"], rows, "csv" if qn % 2 else "xlsx")
    memos = [[c, f"2025-{rng.randint(4, 12):02d}-{rng.randint(1, 28):02d}", f"{rng.choice(CAUSES)} 이야기가 나옴"]
             for c, _, _ in rng.sample(accs, 400)]
    add("영업메모", ["고객코드", "방문일", "메모내용"], memos, "xlsx")
    add("수신동의", ["고객코드", "수신동의"], [[c, "Y" if rng.random() < 0.7 else "N"] for c, _, _ in accs], "csv")
    wide = [[c, t, "4", rng.randint(1, 5), rng.randint(1, 5), rng.randint(1, 5), "2026-03-20"] for c, t, _ in accs[:200]]
    add("추가설문_가로형", ["고객코드", "고객유형", "회차", "만족도", "재구매 의향", "추천 의향", "응답일"], wide, "xlsx",
        "title_rows")                                        # 11부 낯선 꼴: 가로형 설문 + 제목 줄 두 개
    return made


# --------------------------------------------------------------------------- 문서


def _paragraphs(rng: random.Random, accs: list, n_chars: int, doc_no: int) -> list[str]:
    """컨설팅 기록·영업 보고 흉내 문단. 거래처 코드, 원인, 한 일, 결과, 날짜를 섞는다."""
    out, total = [], 0
    while total < n_chars:
        c, t, r = rng.choice(accs)
        y, m = rng.choice([(2025, mm) for mm in range(3, 13)] + [(2026, mm) for mm in range(1, 4)])
        cause, act, res = rng.choice(CAUSES), rng.choice(ACTIONS), rng.choice(RESULTS)
        p = (f"{y}년 {m}월 {c}({t}, {r}) 방문 기록. 사장님은 {cause} 때문에 최근 주문이 줄었다고 했다. 담당자는 {act}을(를) "
             f"제안했고 다음 달 다시 확인하기로 했다. 그 뒤 {res}. 같은 지역의 다른 거래처도 비슷한 이야기를 했으며, 본사에는 "
             f"재고와 배송 일정을 함께 알려 달라는 요청이 있었다. 문서 {doc_no}번의 이 절은 학습 기간 사례로 정리한다.")
        out.append(p)
        total += len(p)
    return out


def _pages(paras: list[str]) -> list[list[str]]:
    pages, cur, n = [], [], 0
    for p in paras:
        cur.append(p)
        n += len(p)
        if n >= PAGE_CHARS:
            pages.append(cur)
            cur, n = [], 0
    if cur:
        pages.append(cur)
    return pages


def _wrap(text: str, width: int = 38) -> list[str]:
    return [text[i:i + width] for i in range(0, len(text), width)]


def _table_rows(rng: random.Random) -> tuple[list[str], list[list[str]]]:
    head = ["원인", "거래처 수", "회복"]
    return head, [[c, str(rng.randint(3, 40)), str(rng.randint(0, 20))] for c in rng.sample(CAUSES, 4)]


def _pdf_page_ops(lines: list[str], table: tuple | None = None, lineless: bool = False) -> list[str]:
    ops = ["0.5 w"]
    y = 760
    for ln in lines[:44]:
        ops.append(f"BT /F1 9 Tf 40 {y} Td {_hex(ln)} Tj ET")
        y -= 14
    if table:
        head, rows = table
        xs, y0 = [60, 220, 330, 430], y - 20
        n = len(rows) + 1
        if not lineless:
            for i in range(n + 1):
                ops.append(f"{xs[0]} {y0 - 18 * i} m {xs[-1]} {y0 - 18 * i} l S")
            for x in xs:
                ops.append(f"{x} {y0 - 18 * n} m {x} {y0} l S")
        for i, row in enumerate([head, *rows]):
            for j, v in enumerate(row):
                ops.append(f"BT /F1 9 Tf {xs[j] + 4} {y0 - 18 * i - 13} Td {_hex(v)} Tj ET")
    return ops


def _noisy(text: str, rng: random.Random) -> str:
    """다시 스캔한 것처럼: 띄어쓰기 한두 곳과 글자 하나를 바꾼다(글은 거의 같음)."""
    chars = list(text)
    for _ in range(2):
        i = rng.randrange(len(chars))
        if chars[i] == " ":
            chars[i] = ""
    i = rng.randrange(len(chars))
    if chars[i] and chars[i] in "다는":
        chars[i] = {"다": "디", "는": "늠"}[chars[i]]
    return "".join(chars)


def write_doc(path: Path, kind: str, pages: list[list[str]], rng: random.Random, *, noisy: bool = False,
              tables: dict[int, tuple] | None = None, lineless: set[int] = frozenset()) -> None:
    tables = tables or {}
    if noisy:
        pages = [[_noisy(p, rng) for p in pg] for pg in pages]
    if kind == "pdf":
        path.write_bytes(_pdf([{"ops": _pdf_page_ops([ln for p in pg for ln in _wrap(p)], tables.get(i), i in lineless)}
                               for i, pg in enumerate(pages)]))
    elif kind == "docx":
        import docx

        d = docx.Document()
        for i, pg in enumerate(pages):
            for p in pg:
                d.add_paragraph(p)
            if i in tables:
                head, rows = tables[i]
                t = d.add_table(rows=len(rows) + 1, cols=len(head))
                for r, row in enumerate([head, *rows]):
                    for c, v in enumerate(row):
                        t.cell(r, c).text = v
            if i < len(pages) - 1:
                d.add_page_break()
        d.core_properties.comments = "다시 저장" if noisy else ""
        d.save(path)
    elif kind == "hwpx":
        body = []
        for i, pg in enumerate(pages):
            body += [f"<hp:p><hp:run><hp:t>{p}</hp:t></hp:run></hp:p>" for p in pg]
            if i in tables:
                head, rows = tables[i]
                trs = "".join("<hp:tr>" + "".join(_tc(v, r, c) for c, v in enumerate(row)) + "</hp:tr>"
                              for r, row in enumerate([head, *rows]))
                body.append(f"<hp:p><hp:run><hp:tbl>{trs}</hp:tbl></hp:run></hp:p>")
        section = ('<?xml version="1.0" encoding="UTF-8"?><hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
                   'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">' + "".join(body) + "</hs:sec>")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED if noisy else zipfile.ZIP_STORED) as z:
            z.writestr("mimetype", "application/hwp+zip")
            z.writestr("Contents/section0.xml", section)
    else:
        text = "\n\n".join("\n".join(pg) for pg in pages)
        path.write_bytes(text.replace("\n", "\r\n").encode("cp949") if noisy else text.encode("utf-8"))


def write_docs(out: Path, accs: list) -> list[dict]:
    rng = random.Random("규모시험-문서")
    ddir = out / "문서"
    ddir.mkdir(parents=True, exist_ok=True)
    made: list[dict] = []
    no = 0
    for kind, n in DOC_KINDS:
        for _ in range(n):
            no += 1
            n_pages = rng.choice([1, 2, 3, 5, 8, 12, 20, 30, 40, 50, 60, rng.randint(1, 60)])
            pages = _pages(_paragraphs(rng, accs, n_pages * PAGE_CHARS, no))
            tables = {i: _table_rows(rng) for i in rng.sample(range(len(pages)), min(2, len(pages)))} if kind != "txt" else {}
            lineless = {i for i in tables if kind == "pdf" and rng.random() < 0.5}
            p = ddir / f"문서{no:03d}.{kind}"
            write_doc(p, kind, pages, random.Random(no), tables=tables, lineless=lineless)
            q = ddir / f"문서{no:03d}_다시저장.{kind}"
            write_doc(q, kind, pages, random.Random(no + 1000), noisy=(no % 2 == 0), tables=tables, lineless=lineless)
            made.append({"file": str(p), "kind": "문서", "dup_of": None, "pages": len(pages), "format": kind,
                         "tables": len(tables), "lineless": len(lineless)})
            made.append({"file": str(q), "kind": "문서", "dup_of": str(p), "pages": len(pages), "format": kind,
                         "near": no % 2 == 0})
    return made


def write_lineless_tests(out: Path) -> list[dict]:
    """선 없는 표 PDF 5개와 정답(실제 모델 시험용). 쪽마다 설명 글과 표 하나."""
    rng = random.Random("규모시험-선없는표")
    d = out / "lineless"
    d.mkdir(parents=True, exist_ok=True)
    cases = []
    for k in range(1, 6):
        head, rows = _table_rows(rng)
        if k % 2 == 0:
            head = ["지역", "거래처 수", "평균 주문"]
            rows = [[r, str(rng.randint(5, 90)), f"{rng.randint(10, 99)}건"] for r in rng.sample(REGIONS, 4)]
        lines = _wrap(f"{2025}년 {k + 3}월 영업 회의 자료. 아래 표는 지난 분기 집계이며 숫자는 거래처 기준이다.", 40)
        p = d / f"선없는표_{k}.pdf"
        p.write_bytes(_pdf([{"ops": _pdf_page_ops(lines, (head, rows), lineless=True)}]))
        cases.append({"file": str(p), "head": head, "rows": rows})
    (d / "정답.json").write_text(json.dumps(cases, ensure_ascii=False, indent=1), encoding="utf-8")
    return cases


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    accs = accounts()
    made = write_tables(out, accs) + write_docs(out, accs)
    tests = write_lineless_tests(out)
    (out / "목록.json").write_text(json.dumps(made, ensure_ascii=False, indent=1), encoding="utf-8")
    n_chars = sum(Path(m["file"]).stat().st_size for m in made if m["kind"] == "문서" and m["dup_of"] is None)
    print(f"파일 {len(made)}개(표 {sum(m['kind'] == '표' for m in made)}, 문서 {sum(m['kind'] == '문서' for m in made)}, "
          f"같은 내용 {sum(1 for m in made if m['dup_of'])}), 선 없는 표 시험 {len(tests)}개, 고유 문서 바이트 {n_chars:,}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
