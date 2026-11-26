"""본선 리허설 자료 (11/23 35부 3부). 시연 씨앗과 다른 가상 회사 '가상필름유통'의 자료를 일부러 낯선 형식으로 만든다.
가상 회사와 가상 상호만 쓴다. 같은 씨앗이면 늘 같은 파일이 나온다. 기본 출력 data/rehearsal/files(커밋하지 않음).

    .venv/bin/python scripts/rehearsal_data.py [--out data/rehearsal]

만드는 것
- 거래처관리.xlsx: 시트 셋. '거래처'는 두 줄 머리글(병합: 기본정보·분류), '개인회원'(수신동의 Y/N), '참고'(쓰지 않는 메모 시트)
- 주문내역_2024_2026.csv: cp949. 날짜 표기 섞임(2024.07.05, 2024-7-5, 20240705, 24/07/05), 금액 표기 섞임(1,234,000원, ￦1,234,000, 1234000)
- 키오스크_월별출력.xlsx: 기기번호, 설치처, '2024년 7월' 꼴 월, 출력장수. 기기와 거래처 연결은 같은 표 안
- 고객설문_3회차.xlsx: 가로형(응답자 한 줄, 문항마다 열), 회차 셋, 선택 문항은 번호로 답함
- 설문_보기코드표.csv: 선택 문항의 보기 번호와 연결 원인 코드(열 이름을 표준과 다르게)
- 영업활동기록.xlsx: 방문일, 거래처, 활동 내용
- 영업회의록_2026-01.hwpx, 월간영업보고_2026-02.pdf: 회사 문서(사례와 문항 후보)
정답(truth.json): 표 파일마다 표준 표와 열 짝짓기.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

SEED = "본선리허설-35"
N_PARTNER, N_KIOSK, N_PERSON = 80, 110, 120
REGIONS = ["가상시 북구", "가상시 남구", "가상군 동면", "가상시 중앙동", "가상도 서읍"]
SURNAMES = "김이박최정강조윤장임"
MONTHS = [f"2024-{m:02d}" for m in range(7, 13)] + [f"2025-{m:02d}" for m in range(1, 13)] + ["2026-01", "2026-02"]
ROUNDS = [("2025 상반기", "2025-05-12"), ("2025 하반기", "2025-11-10"), ("2026 1분기", "2026-02-16")]
TEXTS = {
    "기업과 제휴처": ["행사 때 필름이 모자라 급히 다른 데서 샀어요", "올해는 예식이 확 줄었습니다", "하객용 템플릿이 촌스럽다는 말이 많아요",
                 "단가가 올라서 남는 게 없네요", "본사 담당자가 바뀌고 연락이 뜸합니다", "발주하면 일주일 넘게 걸려요"],
    "키오스크와 사진관": ["인화지가 늦게 와서 손님을 돌려보냈어요", "기계가 자주 멈추는데 수리가 너무 늦습니다", "주변 상가가 비어서 손님이 줄었어요",
                   "손님들이 원하는 사이즈가 안 뽑혀요", "본사 지원이 거의 없어요", "전기료 빼면 남는 게 없습니다"],
    "개인 고객": ["필름 값이 너무 비싸요", "찍어도 둘 데가 없어요", "어디서 파는지 모르겠어요", "인화하러 가기가 번거로워요",
              "요즘은 찍을 일이 별로 없어요"],
}
CHOICES = [("1", "필름 값이 부담돼서", "C03"), ("2", "파는 곳을 찾기 어려워서", "C04"), ("3", "행사 중에 필름이 모자라서", "C07"),
           ("4", "인화지나 필름이 늦게 와서", "C10"), ("5", "기계가 자주 멈추거나 수리가 늦어서", "C11"), ("6", "기타", "")]


def _date(rng: random.Random, y: int, m: int, d: int) -> str:
    return rng.choice([f"{y}.{m:02d}.{d:02d}", f"{y}-{m}-{d}", f"{y}{m:02d}{d:02d}", f"{y % 100:02d}/{m:02d}/{d:02d}"])


def _won(rng: random.Random, v: int) -> str:
    return rng.choice([f"{v:,}원", f"￦{v:,}", str(v), f"{v:,}"])


def make(out: Path) -> dict:
    from fake_docs import write_hwpx
    from openpyxl import Workbook

    rng = random.Random(SEED)
    files = out / "files"
    files.mkdir(parents=True, exist_ok=True)
    partners = [f"GP-{1000 + i}" for i in range(1, N_PARTNER + 1)]
    kiosks = [f"KS-{2000 + i}" for i in range(1, N_KIOSK + 1)]
    people = [f"M24-{i:04d}" for i in range(1, N_PERSON + 1)]
    names = {c: f"가상{'웨딩홀' if c.startswith('GP') else '포토'}{c[3:]}" for c in partners + kiosks}
    truth: dict = {"files": {}, "accounts": len(partners) + len(kiosks), "people": len(people)}

    # 1) 거래처관리.xlsx (병합 머리글, 여러 시트)
    wb = Workbook()
    ws = wb.active
    ws.title = "거래처"
    ws.append(["기본정보", None, None, "분류", None, None])
    ws.merge_cells("A1:C1")
    ws.merge_cells("D1:F1")
    ws.append(["거래처번호", "상호명", "대표자", "업태", "권역", "등급"])
    for c in partners + kiosks:
        kind = "웨딩·연회" if c.startswith("GP") else "사진관·키오스크"
        ws.append([c, names[c], f"{rng.choice(SURNAMES)}가상{c[3:]}", kind, rng.choice(REGIONS), rng.choice(["A", "B", "C"])])
    w2 = wb.create_sheet("개인회원")
    w2.append(["회원번호", "회원구분", "수신동의", "가입일"])
    for p in people:
        w2.append([p, "일반회원", rng.choice(["Y", "Y", "N"]), _date(rng, 2024, rng.randint(1, 12), rng.randint(1, 28))])
    w3 = wb.create_sheet("참고")
    w3.append(["이 시트는 담당자 참고용 메모입니다"])
    w3.append(["분기마다 등급을 다시 정함"])
    wb.save(files / "거래처관리.xlsx")
    truth["files"]["거래처관리.xlsx#거래처"] = {"table": "customers", "columns": {"거래처번호": "customer_code", "업태": "customer_type",
                                                                         "권역": "region", "등급": "size"}}
    truth["files"]["거래처관리.xlsx#개인회원"] = {"table": "consent", "columns": {"회원번호": "customer_code", "수신동의": "consent"}}

    # 2) 주문내역 cp949, 날짜·금액 표기 섞임
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["거래처번호", "주문일", "품목명", "수량(EA)", "공급가액"])
    drop = set(rng.sample(partners, 12))
    for c in partners:
        base = rng.randint(15, 70)
        for i, mon in enumerate(MONTHS):
            y, m = int(mon[:4]), int(mon[5:])
            q = max(0, base + rng.randint(-6, 6) - (int(base * 0.5) if c in drop and i >= len(MONTHS) - 4 else 0))
            if q:
                w.writerow([c, _date(rng, y, m, rng.randint(3, 25)), rng.choice(["인스턴트 필름", "하객용 필름 팩"]), q, _won(rng, q * 11500)])
    for p in rng.sample(people, 70):
        for _ in range(rng.randint(1, 6)):
            mon = rng.choice(MONTHS)
            q = rng.randint(1, 4)
            w.writerow([p, _date(rng, int(mon[:4]), int(mon[5:]), rng.randint(1, 28)), "인스턴트 필름", q, _won(rng, q * 13900)])
    (files / "주문내역_2024_2026.csv").write_bytes(buf.getvalue().encode("cp949"))
    truth["files"]["주문내역_2024_2026.csv"] = {"table": "orders", "columns": {"거래처번호": "customer_code", "주문일": "order_date",
                                                                         "품목명": "item", "수량(EA)": "quantity", "공급가액": "amount"}}

    # 3) 키오스크 월별 출력
    wb = Workbook()
    ws = wb.active
    ws.title = "출력"
    ws.append(["기기번호", "설치처", "집계월", "출력장수"])
    slow = set(rng.sample(kiosks, 15))
    for i, c in enumerate(kiosks):
        dev = f"DV-{5000 + i}"
        base = rng.randint(300, 1400)
        for j, mon in enumerate(MONTHS):
            v = max(0, base + rng.randint(-120, 120) - (int(base * 0.45) if c in slow and j >= len(MONTHS) - 3 else 0))
            ws.append([dev, c, f"{mon[:4]}년 {int(mon[5:])}월", v])
    wb.save(files / "키오스크_월별출력.xlsx")
    truth["files"]["키오스크_월별출력.xlsx#출력"] = {"table": "devices", "columns": {"기기번호": "device_id", "설치처": "customer_code",
                                                                           "집계월": "period", "출력장수": "prints"}}

    # 4) 가로형 설문 3회차
    wb = Workbook()
    ws = wb.active
    ws.title = "응답"
    ws.append(["회차", "응답자번호", "응답구분", "응답일", "만족도", "재구매의향", "추천의향", "가격만족", "주된 불편(보기 번호)", "하고 싶은 말"])
    for rnd, day in ROUNDS:
        y, m, d = (int(x) for x in day.split("-"))
        for c in partners + kiosks:
            if rng.random() < 0.82:
                ctype = "기업과 제휴처" if c.startswith("GP") else "키오스크와 사진관"
                low = c in drop or c in slow
                base = rng.randint(2, 3) if low else rng.randint(3, 5)
                text = rng.choice(TEXTS[ctype]) if (low or rng.random() < 0.35) else ""
                ws.append([rnd, c, ctype, f"{y}-{m:02d}-{min(28, d + rng.randint(0, 9)):02d}", base, max(1, base - rng.randint(0, 1)),
                           base, rng.randint(1, 5), rng.choice(["3", "4", "5", "6"]) if low else rng.choice(["", "6"]), text])
        for p in rng.sample(people, 40):
            base = rng.randint(2, 5)
            ws.append([rnd, p, "개인 고객", f"{y}-{m:02d}-{min(28, d + rng.randint(0, 9)):02d}", base, base, base, rng.randint(1, 4),
                       rng.choice(["1", "2", "6", ""]), rng.choice(TEXTS["개인 고객"]) if rng.random() < 0.4 else ""])
    wb.save(files / "고객설문_3회차.xlsx")
    truth["files"]["고객설문_3회차.xlsx#응답"] = {"table": "responses", "wide": True,
                                            "columns": {"회차": "round", "응답자번호": "customer_code", "응답구분": "customer_type",
                                                        "응답일": "responded_at"},
                                            "question_columns": ["만족도", "재구매의향", "추천의향", "가격만족", "주된 불편(보기 번호)", "하고 싶은 말"]}

    # 5) 보기 코드표(열 이름을 표준과 다르게)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["설문명", "질문번호", "질문", "형식", "보기", "연결 원인"])
    for no, text, code in CHOICES:
        w.writerow(["고객설문", "주된 불편(보기 번호)", "가장 불편한 점은 무엇인가요", "단일선택", f"{no}. {text}", code])
    (files / "설문_보기코드표.csv").write_text(buf.getvalue(), encoding="utf-8-sig")
    truth["files"]["설문_보기코드표.csv"] = {"table": "question_bank", "columns": {"설문명": "survey", "질문번호": "question_id",
                                                                         "질문": "text", "형식": "qtype", "보기": "option",
                                                                         "연결 원인": "cause_codes"}}

    # 6) 영업 활동
    wb = Workbook()
    ws = wb.active
    ws.title = "활동"
    ws.append(["방문일", "거래처", "활동 내용"])
    for c in rng.sample(partners + kiosks, 60):
        mon = rng.choice(MONTHS[-8:])
        ctype = "기업과 제휴처" if c.startswith("GP") else "키오스크와 사진관"
        ws.append([f"{mon}-{rng.randint(1, 28):02d}", c, rng.choice(TEXTS[ctype]) + "라고 사장님이 말함"])
    wb.save(files / "영업활동기록.xlsx")
    truth["files"]["영업활동기록.xlsx#활동"] = {"table": "sales_memos", "columns": {"방문일": "memo_date", "거래처": "customer_code",
                                                                           "활동 내용": "content"}}

    # 7) 회사 문서: HWPX 회의록, PDF 영업 보고서
    write_hwpx(files / "영업회의록_2026-01.hwpx", [
        "2026년 1월 영업회의록 (가상필름유통)",
        "안건 1. 웨딩홀 거래처 행사 중 필름 부족 문제",
        "가상웨딩홀1012에서 지난달 행사 중 필름이 모자라 하객 사진을 다 못 찍었다. 행사 전에 예비 팩을 보내자 다음 행사부터 추가 주문이 늘었다.",
        "안건 2. 키오스크 인화지 공급 지연",
        "가상포토2031은 인화지가 열흘 늦게 들어와 매출이 줄었다. 발주 주기를 2주에서 1주로 당기자 다음 달 출력이 회복되었다.",
        "결정. 행사 일정을 미리 받아 예비 필름을 보내고, 인화지 발주 주기를 거래처별로 다시 정한다.",
    ])
    from playwright.sync_api import sync_playwright

    html = ("<html><head><meta charset='utf-8'><style>body{font-family:sans-serif;font-size:14px;margin:40px}"
            "table{border-collapse:collapse}td,th{border:1px solid #888;padding:4px 8px}</style></head><body>"
            "<h2>월간 영업 보고 2026년 2월 (가상필름유통 영업팀)</h2>"
            "<p>1. 개요: 웨딩·연회 거래처의 주문이 전년 대비 줄었고, 사진관·키오스크는 기기 고장 문의가 늘었다.</p>"
            "<table><tr><th>구분</th><th>사례</th><th>한 일</th><th>결과</th></tr>"
            "<tr><td>웨딩·연회</td><td>예식 감소로 주문 감소</td><td>비수기 기업 행사 연계 제안</td><td>두 곳에서 행사 주문 재개</td></tr>"
            "<tr><td>사진관·키오스크</td><td>기기 고장 수리 지연</td><td>수리 기사 우선 배정</td><td>출력 감소 멈춤</td></tr>"
            "<tr><td>개인</td><td>필름 값 부담</td><td>기한 있는 할인 쿠폰</td><td>쿠폰 사용률 18%</td></tr></table>"
            "<p>2. 다음 달 계획: 거래처 만족도 조사에 보기 번호 문항을 넣고 불편 원인을 직접 묻는다.</p></body></html>")
    with sync_playwright() as p:
        br = p.chromium.launch(channel="chrome")
        pg = br.new_page()
        pg.set_content(html)
        pg.pdf(path=str(files / "월간영업보고_2026-02.pdf"), format="A4")
        br.close()
    truth["files"]["영업회의록_2026-01.hwpx"] = {"kind": "문서"}
    truth["files"]["월간영업보고_2026-02.pdf"] = {"kind": "문서"}
    truth["planted"] = {"partner_drop": sorted(drop), "kiosk_slow": sorted(slow)}
    (out / "truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1), encoding="utf-8")
    return truth


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "data" / "rehearsal"))
    args = ap.parse_args()
    t = make(Path(args.out))
    print(json.dumps({"files": list(t["files"]), "accounts": t["accounts"], "people": t["people"]}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
