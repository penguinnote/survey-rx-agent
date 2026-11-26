"""낯선 파일 시험용 파일 만들기 (11/22 밤 11부). 본선에서 받을 회사 파일 형식을 모르므로, 회사에서 흔히 나오는 형식을 흉내 낸
파일 40종 이상과 정답 매핑을 만든다. 저장소 밖(기본 ~/dev/ax-strange-files/)에 쓴다. 무작위를 쓰지 않아 늘 같은 파일이 나온다.
이름, 상호, 전화번호는 모두 가상이다.

정답(truth.json): 파일마다 {kind: 표|문서, table: 표준 표 이름, columns: {원본 열: 표준 칸}, rows: 데이터 행 수, note}.
문서는 {kind: 문서, status: 정상|글자 없음}.

    .venv/bin/python scripts/make_strange_files.py --out ~/dev/ax-strange-files
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODES = ["D-0012", "D-0037", "D-0101", "S-2001", "S-2002", "K-3001"]
NAMES = ["가상포토㈜", "주식회사 가상스튜디오", "가상 사진관", "가상인화센터", "(주)가상미니랩", "가상 포토북"]
TYPES = ["대리점", "대리점", "사진관", "사진관", "사진관", "키오스크"]
MONTHS = ["2026-01", "2026-02", "2026-03"]


def _csv(path: Path, header: list[str], rows: list[list], *, encoding="utf-8", delimiter=",", bom=False) -> None:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delimiter, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    data = buf.getvalue()
    path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + data.encode(encoding))


def _orders(fmt_date=lambda m, d: f"{m}-{d:02d}", amount=lambda v: v, codes=CODES, n_days=(5, 20)) -> list[list]:
    rows = []
    for i, c in enumerate(codes):
        for m in MONTHS:
            for d in n_days:
                q = 10 + i * 3
                rows.append([c, fmt_date(m, d), "인화지" if i % 2 == 0 else "포토북", q, amount(q * 12000)])
    return rows


def make(out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    T: dict[str, dict] = {}
    ord_cols = {"거래처코드": "customer_code", "주문일자": "order_date", "품목": "item", "수량": "quantity", "금액": "amount"}

    def table(name, table, columns, rows, note):
        T[name] = {"kind": "표", "table": table, "columns": columns, "rows": rows, "note": note}

    # --- CSV 변형
    for enc, label in (("cp949", "CP949"), ("euc-kr", "EUC-KR")):
        n = f"주문_{label}.csv"
        _csv(out / n, list(ord_cols), _orders(), encoding=enc)
        table(n, "orders", ord_cols, 36, f"인코딩 {label}")
    _csv(out / "주문_BOM.csv", list(ord_cols), _orders(), bom=True)
    table("주문_BOM.csv", "orders", ord_cols, 36, "UTF-8 BOM")
    _csv(out / "주문_탭.tsv", list(ord_cols), _orders(), delimiter="\t")
    table("주문_탭.tsv", "orders", ord_cols, 36, "탭 구분")
    _csv(out / "주문_세미콜론.csv", list(ord_cols), _orders(), delimiter=";")
    table("주문_세미콜론.csv", "orders", ord_cols, 36, "세미콜론 구분")
    resp_cols = {"거래처코드": "customer_code", "회차": "round", "문항": "question_id", "응답": "answer", "응답일": "responded_at"}
    rows = [[c, "1", "Q9", f"인화지가 늦게 와요\n두 번째 줄: {i}건 밀림", "2026-01-10"] for i, c in enumerate(CODES)]
    _csv(out / "응답_따옴표줄바꿈.csv", list(resp_cols), rows)
    table("응답_따옴표줄바꿈.csv", "responses", resp_cols, 6, "따옴표 안 줄바꿈")
    # --- 날짜 형식
    fmts = {"점": lambda m, d: f"{m.replace('-', '.')}.{d:02d}", "슬래시2자리": lambda m, d: f"{m[2:4]}/{m[5:7]}/{d:02d}",
            "년월": lambda m, d: f"{m[:4]}년 {int(m[5:7])}월", "연월": lambda m, d: m,
            "엑셀숫자": lambda m, d: str(46022 + (int(m[5:7]) - 1) * 30 + d)}
    for k, f in fmts.items():
        n = f"주문_날짜{k}.csv"
        _csv(out / n, list(ord_cols), _orders(fmt_date=f))
        table(n, "orders", ord_cols, 36, f"날짜 {k}")
    q_cols = {"거래처코드": "customer_code", "분기": "round", "문항": "question_id", "응답": "answer"}
    for k, qs in (("3Q", ["2026 1Q", "2026 2Q", "2026 3Q"]), ("분기", ["26년 1분기", "26년 2분기", "26년 3분기"])):
        n = f"응답_회차{k}.csv"
        _csv(out / n, list(q_cols), [[c, q, "Q1", str(1 + (i + j) % 5)] for i, c in enumerate(CODES) for j, q in enumerate(qs)])
        table(n, "responses", q_cols, 18, f"분기 표기 {k}")
    # --- 금액 표기
    amts = {"원": lambda v: f"{v:,}원", "괄호음수": lambda v: f"({v:,})" if v % 7 == 0 else f"{v:,}",
            "공백": lambda v: f"{v:,}".replace(",", " ")}
    for k, f in amts.items():
        n = f"주문_금액{k}.csv"
        _csv(out / n, list(ord_cols), _orders(amount=f))
        table(n, "orders", ord_cols, 36, f"금액 {k}")
    cols_k = dict(ord_cols)
    cols_k.pop("금액")
    cols_k["금액(천원)"] = "amount"
    _csv(out / "주문_천원단위.csv", list(cols_k), [r[:4] + [r[4] // 1000] for r in _orders()])
    table("주문_천원단위.csv", "orders", cols_k, 36, "천원 단위 표기")
    # --- 거래처 코드와 이름
    num = [f"{i:05d}" for i in (12, 37, 101, 2001, 2002, 3001)]
    _csv(out / "주문_코드앞0.csv", list(ord_cols), _orders(codes=num))
    table("주문_코드앞0.csv", "orders", ord_cols, 36, "코드 앞자리 0")
    mix = ["A12B", "B7C3", "AB-9", "Z01Q", "K3K3", "M0N1"]
    _csv(out / "주문_문자숫자코드.csv", list(ord_cols), _orders(codes=mix))
    table("주문_문자숫자코드.csv", "orders", ord_cols, 36, "문자와 숫자 섞인 코드")
    cust_cols = {"거래처코드": "customer_code", "거래처명": None, "업태": "customer_type", "지역": "region"}
    _csv(out / "거래처_이름표기.csv", list(cust_cols),
         [[c, n, t, "서울"] for c, n, t in zip(CODES, NAMES, TYPES)] + [["D-0012", "가상포토 주식회사", "대리점", "서울"]])
    T["거래처_이름표기.csv"] = {"kind": "표", "table": "customers", "columns": {k: v for k, v in cust_cols.items() if v},
                             "rows": 7, "note": "같은 거래처 이름 표기 차이(㈜, 주식회사, 띄어쓰기)"}
    # --- 설문
    wide_cols = {"거래처코드": "customer_code", "회차": "round"}
    rows = [[c, "1", str(1 + i % 5), str(1 + (i + 1) % 5), "포장이 아쉬워요 😢"] for i, c in enumerate(CODES)]
    _csv(out / "설문_가로형.csv", ["거래처코드", "회차", "만족도", "재구매의향", "의견"], rows)
    T["설문_가로형.csv"] = {"kind": "표", "table": "responses", "columns": wide_cols, "question_columns": ["만족도", "재구매의향", "의견"],
                         "rows": 18, "note": "가로형, 이모지(6행 × 문항 3개 = 세로 18행)"}
    rows = [[c, "1", q, a] for c in CODES for q, a in (("만족도", "매우 만족"), ("추천", "불만족"))]
    _csv(out / "설문_글자척도.csv", ["거래처코드", "회차", "문항", "응답"], rows)
    table("설문_글자척도.csv", "responses", {"거래처코드": "customer_code", "회차": "round", "문항": "question_id", "응답": "answer"},
          12, "글자 척도(매우 만족~매우 불만족)")
    rows = [[c, "1", "NPS", str((i * 3) % 11)] for i, c in enumerate(CODES)]
    _csv(out / "설문_0to10.csv", ["거래처코드", "회차", "문항", "점수"], rows)
    table("설문_0to10.csv", "responses", {"거래처코드": "customer_code", "회차": "round", "문항": "question_id", "점수": "answer"},
          6, "0~10점")
    rows = [[c, r, "만족도", str(s), d] for i, c in enumerate(CODES) for r, s, d in (("1", 1 + i % 5, "2026-01-10"),
                                                                                    ("2", 1 + i % 7, "2026-02-10"))]
    _csv(out / "설문_5점7점.csv", ["거래처코드", "회차", "문항", "응답", "응답일"], rows)
    table("설문_5점7점.csv", "responses", {"거래처코드": "customer_code", "회차": "round", "문항": "question_id", "응답": "answer",
                                       "응답일": "responded_at"}, 12, "5점과 7점 섞인 회차")
    rows = [[c, "1", "의견", f"첫 줄 의견이에요 👍\n둘째 줄: 미니랩 수리가 {i + 2}일 걸려요"] for i, c in enumerate(CODES)]
    _csv(out / "설문_자유응답.csv", ["거래처코드", "회차", "문항", "응답"], rows)
    table("설문_자유응답.csv", "responses", {"거래처코드": "customer_code", "회차": "round", "문항": "question_id", "응답": "answer"},
          6, "자유 응답 줄바꿈과 이모지")
    # --- 후지필름 맥락 용어
    dev_cols = {"미니랩ID": "device_id", "사진관코드": "customer_code", "집계월": "period", "출력매수": "prints"}
    _csv(out / "미니랩_출력.csv", list(dev_cols), [[f"ML-{i}", c, m, 1000 + i * 37] for i, c in enumerate(CODES) for m in MONTHS])
    table("미니랩_출력.csv", "devices", dev_cols, 18, "미니랩 출력 매수")
    ins = {"대리점코드": "customer_code", "판매일": "order_date", "모델": "item", "판매대수": "quantity", "판매금액": "amount"}
    _csv(out / "인스탁스_대리점판매.csv", list(ins),
         [[c, f"{m}-15", "인스탁스 미니 12", 5 + i, (5 + i) * 99000] for i, c in enumerate(CODES) for m in MONTHS])
    table("인스탁스_대리점판매.csv", "orders", ins, 18, "인스탁스 대리점 판매")
    pb = {"사진관": "customer_code", "주문월": "order_date", "포토북권수": "quantity", "매출": "amount"}
    _csv(out / "포토북_주문.csv", list(pb), [[c, m, 3 + i, (3 + i) * 25000] for i, c in enumerate(CODES) for m in MONTHS])
    table("포토북_주문.csv", "orders", pb, 18, "포토북 주문(사진관 열에 코드)")
    paper = {"거래처": "customer_code", "발주일": "order_date", "인화지규격": "item", "박스": "quantity"}
    _csv(out / "인화지_발주.csv", list(paper), [[c, f"{m}-03", "6x8", 2 + i] for i, c in enumerate(CODES) for m in MONTHS])
    table("인화지_발주.csv", "orders", paper, 18, "인화지 발주(금액 없음, 수량만)")
    memo = {"거래처코드": "customer_code", "방문일": "memo_date", "메모": "content"}
    _csv(out / "영업메모_사진관.csv", list(memo), [[c, "2026-02-11", "미니랩 롤러 교체 요청, 인화지 재고 부족"] for c in CODES])
    table("영업메모_사진관.csv", "sales_memos", memo, 6, "영업 메모")
    # --- 엑셀
    _excel(out, T, ord_cols)
    # --- 문서
    _docs(out, T)
    (out / "truth.json").write_text(json.dumps(T, ensure_ascii=False, indent=1), encoding="utf-8")
    return T


def _excel(out: Path, T: dict, ord_cols: dict) -> None:
    from openpyxl import Workbook

    def ws_rows(ws, rows):
        for r in rows:
            ws.append(r)

    def put(name, table, rows, note, columns=None, **kw):
        T[name] = {"kind": "표", "table": table, "columns": columns or ord_cols, "rows": rows, "note": note, **kw}

    head = list(ord_cols)
    wb = Workbook()
    wb.remove(wb.active)
    for m in MONTHS:                                     # 시트마다 다른 기간(시트 여러 개)
        ws = wb.create_sheet(m)
        ws.append(head)
        ws_rows(ws, [r for r in _orders() if r[1].startswith(m)])
    wb.save(out / "주문_월별시트.xlsx")
    put("주문_월별시트.xlsx", "orders", 36, "시트 여러 개, 시트마다 다른 기간", sheets=3)
    wb = Workbook()
    ws = wb.active
    ws.append(["2026년 1분기 주문 내역"])
    ws.append(["작성: 영업지원팀(가상)"])
    ws.append(head)
    ws_rows(ws, _orders())
    wb.save(out / "주문_제목2줄.xlsx")
    put("주문_제목2줄.xlsx", "orders", 36, "제목 행 2줄")
    wb = Workbook()
    ws = wb.active
    ws.append(["거래처", None, "주문", None, None])
    ws.append(["거래처코드", "주문일자", "품목", "수량", "금액"])
    ws.merge_cells("A1:B1")
    ws.merge_cells("C1:E1")
    ws_rows(ws, _orders())
    wb.save(out / "주문_병합머리글.xlsx")
    put("주문_병합머리글.xlsx", "orders", 36, "병합된 두 줄 머리글")
    wb = Workbook()
    ws = wb.active
    for line in ("※ 이 표는 시험용 가상 자료입니다", "※ 금액 단위: 원", "※ 문의: 영업지원팀(가상)"):
        ws.append([line])
    ws.append(head)
    ws_rows(ws, _orders())
    wb.save(out / "주문_설명줄.xlsx")
    put("주문_설명줄.xlsx", "orders", 36, "위쪽 설명 줄 3개")
    wb = Workbook()
    ws = wb.active
    ws.append(head)
    ws_rows(ws, _orders())
    ws.append(["합계", None, None, sum(r[3] for r in _orders()), sum(r[4] for r in _orders())])
    wb.save(out / "주문_합계행.xlsx")
    put("주문_합계행.xlsx", "orders", 36, "아래쪽 합계 행(데이터가 아님)")
    wb = Workbook()
    ws = wb.active
    ws.append(head + ["내부메모"])
    ws_rows(ws, [r + ["비공개"] for r in _orders()])
    ws.column_dimensions["F"].hidden = True
    wb.save(out / "주문_숨긴열.xlsx")
    put("주문_숨긴열.xlsx", "orders", 36, "숨긴 열(내부메모)")
    wb = Workbook()
    ws = wb.active
    ws.append(head)
    for i, r in enumerate(_orders()):
        ws.append(r)
        if i % 9 == 8:
            ws.append([None] * 5)
    wb.save(out / "주문_빈행.xlsx")
    put("주문_빈행.xlsx", "orders", 36, "빈 행이 섞인 표")
    wb = Workbook()
    ws = wb.active
    ws.append(["거래처코드", "회차", "만족도", "가격", "의견"])
    for i, c in enumerate(CODES):
        ws.append([c, "1차", 1 + i % 5, 1 + (i + 2) % 5, "인스탁스 필름 가격이 부담돼요"])
    wb.save(out / "설문_가로형.xlsx")
    T["설문_가로형.xlsx"] = {"kind": "표", "table": "responses", "columns": {"거래처코드": "customer_code", "회차": "round"},
                          "question_columns": ["만족도", "가격", "의견"], "rows": 18, "note": "엑셀 가로형 설문(세로 18행)"}


def _docs(out: Path, T: dict) -> None:
    sys.path.insert(0, str(ROOT / "tests"))
    import read_fixtures as rf

    from docx import Document

    d = Document()
    d.add_heading("2월 영업 회의록(가상)", 1)
    d.add_paragraph("참석: 영업 1팀. 안건: 미니랩 거래처 인화지 공급 지연과 대리점 인스탁스 재고.")
    t = d.add_table(rows=3, cols=3)
    for i, row in enumerate([["거래처", "이슈", "조치"], ["D-0012", "인화지 지연", "발주 주기 조정"], ["S-2001", "미니랩 고장", "수리 요청"]]):
        for j, v in enumerate(row):
            t.cell(i, j).text = v
    d.save(out / "영업회의록.docx")
    T["영업회의록.docx"] = {"kind": "문서", "status": "정상", "note": "영업 회의록 DOCX(표 포함)"}
    rf.make_text_pdf(out / "표가있는.pdf")
    T["표가있는.pdf"] = {"kind": "문서", "status": "정상", "note": "표가 있는 PDF"}
    rf.make_scanned_pdf(out / "스캔.pdf")
    T["스캔.pdf"] = {"kind": "문서", "status": "글자 없음", "note": "스캔 PDF(글자 인식 없음)"}
    rf.make_hwpx(out / "회의자료.hwpx")
    T["회의자료.hwpx"] = {"kind": "문서", "status": "정상", "note": "HWPX"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path.home() / "dev" / "ax-strange-files"))
    a = ap.parse_args()
    T = make(Path(a.out).expanduser())
    print(f"파일 {len(T)}개 → {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
