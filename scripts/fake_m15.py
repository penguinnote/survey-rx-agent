"""가상 거래처 데이터 (M8 30곳, M15 평가용 결과를 심은 판). api_check와 demo_seed가 같이 쓴다.

이름, 전화번호, 상호는 모두 가상이다. 파일은 부르는 쪽이 정한 폴더(data/ 아래, git에 올라가지 않음)에 쓴다.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# --------------------------------------------------------------------------- M8: 오케스트레이터 (가상 거래처 30곳)

M8_NAMES = ["김가상", "이가상", "박가상", "최가상", "정가상", "강가상", "조가상", "윤가상", "장가상", "임가상"]
M8_PHONE = "010-0000-5555"
KIOSK_TEXTS = ["인화지 주문하면 열흘 넘게 걸려요", "기계가 자주 멈춰요 수리도 늦고", "근처에 셀프 사진관이 생겨서 손님이 줄었어요",
               "큰 사이즈로 뽑아 달라는 손님이 많은데 안 돼요", "소모품 값이 올라 남는 게 없어요"]
B2B_TEXTS = ["하객이 많으면 필름이 모자라요", "올해 예식이 많이 줄었어요", "행사 템플릿이 있으면 좋겠어요",
             "문의하면 답이 늦어요", "단체 행사가 거의 없어졌어요"]
P_TEXTS = ["필름 값이 너무 올라서 부담돼요", "앨범이 없어서 사진 둘 데가 없어요", "필름 파는 곳을 못 찾겠어요"]


M8_TEXTS = {   # (거래처, 회차) → 자유응답
    ("K-03", "1"): "인화지 주문하면 열흘 넘게 걸려요", ("K-03", "2"): "인화지 재고가 또 떨어졌어요",
    ("K-05", "1"): "근처에 셀프 사진관이 생겨서 손님이 줄었어요",
    ("K-08", "2"): "기계가 자주 멈춰요 수리도 늦고",
    ("B-02", "1"): "올해 예식이 많이 줄었어요",
    ("B-05", "2"): "하객이 많으면 필름이 모자라요",
    ("B-11", "1"): "문의하면 답이 늦어요",
    ("K-07", "1"): "근처에 셀프 사진관이 생겨서 손님이 조금 줄었어요",
    ("K-12", "1"): "다음 달에 기기 반납할까 고민 중이에요",
    ("B-04", "1"): "행사 템플릿이 있으면 좋겠어요", ("B-04", "2"): "하객용 템플릿이 없어서 아쉬워요",
    ("B-09", "1"): "팔아도 남는 게 없어요",
    # 문제없는 곳의 글
    ("K-01", "1"): f"{M8_NAMES[0]} 사장님이 {M8_PHONE}로 연락 달래요. 늘 잘 쓰고 있어요",
    ("K-02", "2"): "요즘 별문제 없이 잘 돌아가요", ("B-01", "1"): "늘 잘 쓰고 있어요",
    ("B-08", "2"): "출력 품질이 좋다고들 해요", ("P-01", "1"): "필름 값이 너무 올라서 부담돼요",
    ("K-16", "1"): "가끔 수리 기사가 늦게 와요", ("B-16", "2"): "행사 템플릿이 조금 더 다양하면 좋겠어요",
    ("B-17", "1"): "문의하면 가끔 답이 늦어요",
    ("P-02", "1"): "앨범이 없어서 사진 둘 데가 없어요", ("P-04", "2"): "필름 파는 곳을 못 찾겠어요",
}
M8_SILENT = {("K-07", "2"), ("B-09", "2")}                       # 2회차 무응답
M8_LATE = {("K-08", "2"), ("K-12", "2"), ("B-04", "2"), ("K-10", "2")}   # K-10은 문제없는 곳의 잡음
M8_STRAIGHT = {("B-13", "2")}                                    # 문제없는 곳의 잡음 (같은 답 반복)
M8_DROP = {"K-03", "K-05", "K-08", "B-02", "B-05", "B-11"}


def write_m8_data(d: Path) -> list[str]:
    """거래처 30곳(키오스크와 사진관 15, 제휴처 15), 개인 고객 8명, 3회차(마지막은 평가). 모두 가상.

    정답(M8_GOLD)을 심었다. 문제 거래처 10곳 중 6곳은 매출이 떨어지고, 4곳(scoring.M8_HIDDEN)은 매출이 그대로인 채
    무응답이나 글로만 신호가 보인다. 나머지 20곳은 문제없음이고, 그중 K-10(응답 지연), B-13(같은 답 반복)은 잡음이다.
    """
    d.mkdir(parents=True, exist_ok=True)
    rounds = {"1": "2025-12-01", "2": "2026-01-05", "3": "2026-03-02"}
    ks = [f"K-{i:02d}" for i in range(1, 17)]
    bs = [f"B-{i:02d}" for i in range(1, 18)]
    ps = [f"P-{i:02d}" for i in range(1, 9)]
    rows = ["고객코드,고객유형,회차,채널,문항ID,응답,발송일시,응답일시"]
    for rnd, day in rounds.items():
        for i, code in enumerate(ks + bs + ps):
            if (code, rnd) in M8_SILENT:
                continue
            ctype = "키오스크" if code.startswith("K") else "제휴처" if code.startswith("B") else "개인"
            resp_day = int(day[8:]) + (5 if (code, rnd) in M8_LATE else 1)
            resp = f"{day[:8]}{resp_day:02d} 10:00"
            scale = [3] * 5 if (code, rnd) in M8_STRAIGHT else [(i + q + int(rnd)) % 5 + 1 for q in range(5)]
            for q, v in enumerate(scale, start=1):
                rows.append(f"{code},{ctype},{rnd},문자 링크,Q{q},{v},{day} 09:00,{resp}")
            if (text := M8_TEXTS.get((code, rnd))):
                rows.append(f'{code},{ctype},{rnd},문자 링크,Q9,"{text}",{day} 09:00,{resp}')
    (d / "응답.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    months = ["2025-09", "2025-10", "2025-11", "2025-12", "2026-01", "2026-02", "2026-03"]
    fall = {"2026-01": 0.8, "2026-02": 0.35, "2026-03": 0.3}
    orders = ["고객번호,주문일자,품목,수량,금액"]
    for i, code in enumerate(bs + ps):
        base = 40 if code.startswith("B") else 3
        for j, m in enumerate(months):
            noise = 1 + ((i + j) % 3 - 1) * 0.03 if code.startswith("B") else 1
            q = max(1, round(base * noise * (fall.get(m, 1) if code in M8_DROP else 1)))
            orders.append(f"{code},{m}-15,필름,{q},{q * 12000}")
    (d / "주문.csv").write_text("\n".join(orders) + "\n", encoding="utf-8")
    dev = ["기기ID,고객코드,설치위치,집계월,출력매수"]
    for i, code in enumerate(ks):
        for j, m in enumerate(months):
            noise = 1 + ((i + j) % 3 - 1) * 0.03
            v = round(1000 * noise * (fall.get(m, 1) if code in M8_DROP else 1))
            dev.append(f"D-{i:02d},{code},서울 가상구 가상로 {i},{m},{v}")
    (d / "기기.csv").write_text("\n".join(dev) + "\n", encoding="utf-8")
    cust = ["고객코드,고객유형,지역,상호,대표자"]
    for i, code in enumerate(ks + bs + ps):
        ctype = "키오스크" if code.startswith("K") else "제휴처" if code.startswith("B") else "개인"
        name = f"가상상호{i:02d}" if not code.startswith("P") else ""
        boss = M8_NAMES[i % len(M8_NAMES)] if not code.startswith("P") else ""
        cust.append(f"{code},{ctype},서울 가상구,{name},{boss}")
    (d / "고객정보.csv").write_text("\n".join(cust) + "\n", encoding="utf-8")
    memo = ["고객코드,방문일,메모내용",
            "K-05,2026-01-10,근처 셀프 사진관 개업 후 손님이 줄었다고 함",
            "B-02,2026-01-12,예식 건수가 줄고 필름 주문도 줄어듦",
            "K-03,2026-01-15,인화지 재고 바닥. 주문 지연에 불만",
            "B-11,2026-01-20,담당자가 바뀐 뒤 문의하면 답이 늦다는 불만",
            "K-03,2026-03-10,평가 기간 메모. 근거로 쓰면 안 됨"]
    (d / "영업메모.csv").write_text("\n".join(memo) + "\n", encoding="utf-8")
    consent = ["고객코드,수신동의"] + [f"{c},{'Y' if i % 2 else 'N'}" for i, c in enumerate(ks + bs + ps)]
    (d / "수신동의.csv").write_text("\n".join(consent) + "\n", encoding="utf-8")
    return [str(x) for x in sorted(d.glob("*.csv"))]


M15_EVAL_TEXTS = {   # 평가 회차(3) 자유응답. 원인 적중을 재려고 심음
    "K-03": "인화지가 아직도 늦게 와요", "K-08": "기계가 또 멈춰서 수리를 불렀어요", "B-05": "이번 행사에도 필름이 모자라요",
    "B-11": "본사에 물어봐도 답이 늦어요", "K-05": "셀프 사진관 때문에 손님이 줄어요", "B-02": "예식이 조금 늘었어요",
}
M15_EVAL_SILENT = {"K-12", "B-04"}            # 평가 회차 무응답 (숨은 문제)
M15_EVAL_DROP = {"K-07": 0.6, "K-10": 0.7}     # 평가 기간 출력 감소 (K-07 숨은 문제, K-10 문제없던 곳의 하락)
M15_RECOVER = {"B-02"}                        # 확인된 문제 중 평가 기간에 회복
# 학습 회차(1, 2) 척도 답(만족도). M8 데이터는 모든 응답자의 평균이 3.0이라 '만족도 낮은 순'이 이름순이 되므로 따로 심는다.
# 숨은 문제(K-07, K-12, B-04, B-09)는 보통 수준이거나 무응답(사각지대의 전제), K-10은 만족도가 낮고 평가 기간에 실제로 하락
M15_SAT = {"B-01": 1, "K-10": 1, "K-02": 2, "B-06": 2, "K-11": 2, "B-14": 2, "K-03": 2, "K-05": 2, "K-08": 1,
           "B-05": 2, "B-11": 2, "B-02": 3, "K-12": 4, "B-04": 3, "K-07": 4, "B-09": 4}
M15_SAT_DEFAULT = 4
M15_DOC = [
    "가상 거래처 컨설팅 기록 (11월~3월)",
    "작성일: 2026년 1월 25일",
    "1. 키오스크 K-14 인화지 재고",
    "2025년 11월 5일 방문. 인화지 재고가 자주 떨어져 손님을 돌려보냄.",
    "조치: 발주 주기 조정. 결과: 출고 지연 해소, 성공.",
    "2. 키오스크 K-15 기기 고장",
    "2025년 11월 20일 방문. 기계가 자주 멈춰 손님이 돌아감.",
    "조치: 영업 담당 방문 점검. 결과: 고장 신고 줄어 성공.",
    "3. 사진관 K-13 상권 변화",
    "2025년 12월 3일 방문. 근처에 셀프 사진관이 생겨 손님이 줄었음.",
    "조치: 매장 촬영 이벤트 키트 지원. 결과: 1월 출력 회복, 성공.",
    "4. 키오스크 K-03 인화지 지연 (평가 기간)",
    "2026년 3월 12일 방문. 인화지 주문 지연이 이어짐.",
    "조치: 발주 주기 조정. 결과: 3월 말 재고 안정, 성공.",
    "5. 키오스크 K-08 기기 고장 (평가 기간)",
    "2026년 3월 14일 방문. 기계가 자주 멈춰 수리를 요청함.",
    "조치: 기기 수리 우선 처리. 결과: 멈춤 해소, 성공.",
    "6. 예식장 B-05 필름 부족 (평가 기간)",
    "2026년 3월 18일 방문. 하객이 많아 필름이 모자라 행사 중에 추가로 주문함.",
    "조치: 행사 규모별 필름 수량 제안. 결과: 다음 행사에서 부족 없음, 성공.",
    "7. 제휴처 B-11 본사 응대 (평가 기간)",
    "2026년 3월 20일 방문. 문의하면 답이 늦다는 불만.",
    "조치: 본사 지원 강화. 결과: 응답 시간 단축, 성공.",
    "8. 사진관 K-05 상권 변화 (평가 기간)",
    "2026년 3월 25일 방문. 근처 셀프 사진관 개업으로 손님이 줄었음.",
    "조치: 기기 재배치 제안. 결과: 유동 인구가 많은 곳으로 옮겨 출력 회복, 성공.",
]


def write_m15_data(d: Path) -> list[str]:
    """M8 가상 데이터에 평가 회차 결과를 심는다. 숨은 문제 K-12, B-04 평가 회차 무응답, K-07 평가 기간 하락, 문제없던 K-10 하락.
    확인된 문제 6곳 중 B-02만 회복. 평가 회차 자유응답 6건. 학습 기간 사례 3건과 평가 기간 성공 사례 5건이 든 컨설팅 기록."""
    import csv as _csv
    import io as _io

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from fake_docs import write_docx

    files = write_m8_data(d)
    p = d / "응답.csv"
    rows = list(_csv.reader(_io.StringIO(p.read_text(encoding="utf-8"))))
    head, body = rows[0], rows[1:]
    body = [r for r in body if not (r[2] == "3" and r[0] in M15_EVAL_SILENT)]
    spread = {"Q1": 0, "Q2": 1, "Q3": 0, "Q4": -1, "Q5": 0}     # 다섯 문항을 같은 값으로 두면 '같은 답 반복'에 걸림
    for r in body:
        if r[2] in ("1", "2") and r[4] in spread and r[0][:1] in "KB" and r[0] != "B-13":
            r[5] = str(min(5, max(1, M15_SAT.get(r[0], M15_SAT_DEFAULT) + spread[r[4]])))
    for code, text in M15_EVAL_TEXTS.items():
        ctype = "키오스크" if code.startswith("K") else "제휴처"
        body.append([code, ctype, "3", "문자 링크", "Q9", text, "2026-03-02 09:00", "2026-03-03 10:00"])
    buf = _io.StringIO()
    _csv.writer(buf, lineterminator="\n").writerows([head] + body)
    p.write_text(buf.getvalue(), encoding="utf-8")
    for name, col in (("기기.csv", 4), ("주문.csv", 3)):
        q = d / name
        rows = list(_csv.reader(_io.StringIO(q.read_text(encoding="utf-8"))))
        for r in rows[1:]:
            code = r[1] if name == "기기.csv" else r[0]
            month = r[3] if name == "기기.csv" else r[1][:7]
            if month != "2026-03":
                continue
            v = float(r[col])
            if code in M15_EVAL_DROP:
                r[col] = str(round(v * M15_EVAL_DROP[code]))
            if code in M15_RECOVER:
                r[col] = str(round(v / 0.3))
                if name == "주문.csv":
                    r[4] = str(int(r[col]) * 12000)
        buf = _io.StringIO()
        _csv.writer(buf, lineterminator="\n").writerows(rows)
        q.write_text(buf.getvalue(), encoding="utf-8")
    write_docx(d / "컨설팅기록_평가.docx", M15_DOC)
    return files + [str(d / "컨설팅기록_평가.docx")]
