"""시연용 실행 만들기 (U1). 가상 데이터로 실행 10개를 각 승인 지점까지 진행해 둔다. API는 부르지 않는다.

    .venv/bin/python scripts/demo_seed.py            # 기본 DB(AX_DB_PATH, 기본 data/runs/axagent.sqlite)에 만든다
    .venv/bin/python scripts/demo_seed.py --db data/runs/demo.sqlite

만드는 실행
- A: 열 매핑 확인 대기 (데이터 담당자)
- B: 데이터 모드와 기간 확인 대기 (데이터 담당자)
- C: 지식 추출 확인 대기 (영업 담당자). 가상 회사 문서 3개(학습과 평가 기간이 섞인 컨설팅 기록 HWPX,
  사례집 DOCX, 지난 설문지 DOCX)에서 뽑은 사례와 문항. 평가 기간 사례는 빠지고, 날짜 없는 결과 사례는 '기본 제외'
- D: 원인 코딩 확인 대기 (영업 담당자). 지식 추출을 승인해 사례집이 다음 단계(오케스트레이터, M9 처방, M10 카드)로 넘어감
- E: 처방 카드와 검토까지 돈 실행. 오케스트레이터 결정, 처방 조합(M9), 처방 카드(M10), 검토(M12)가 회차 진행판에 보인다.
  시연용 가정으로 처방용 방문 한도를 줄여 '이번 달 한도 초과(보류)'가 한 건 이상 나온다. 처방 실행 승인 ②(영업 팀장)에서
  기다린다. 묶음 승인, 비용 처방 건별 확인, 안내문 샘플이 보인다
- F: 승인 ②까지 승인해 액션플랜(수신 동의 확인 포함)이 확정된 실행. 다음 회차 설문 배포 승인 ①(영업 팀장)에서 기다린다
- G: 승인 ①까지 끝난 실행. 다음 회차 설문을 엑셀과 CSV로 내보냈고, 담당자 화면 '현장 응답'에서 응답 화면 주소와
  시연용 QR이 보인다(`axagent respond`로 응답 화면을 띄움). 재생용 인터뷰 대화 4개(docs/assets/interview_replays.json, 실제
  모델 시험 기록 그대로)가 시연 대화로 들어 있어 '인터뷰'에서 재생되고, S-101 처방 카드에 시연 근거로 보인다
- H: 거래처 30곳 가상 데이터(scripts/fake_m15.py). 규칙 오케스트레이터가 B-04(C09)와 K-12(C16)에 '인터뷰'를 골라
  인터뷰 단계에서 영업 담당자의 마감을 기다린다. 두 대화는 시연용 가상 LLM 인터뷰어와 가상 사업자(그 거래처의 학습 기간
  자유응답으로 답함)로 진행해 두었다. B-04는 원인 확인, K-12는 운영 중단 고민으로 담당자에게 넘김
- I: H와 같고 인터뷰를 마감해, B-04가 인터뷰를 별도 출처로 세어 처방 확정으로 바뀌고 처방 조합으로 이어진 실행.
  승인 ②에서 기다린다
- J: 수신 동의 개인 고객을 24명 더한 데이터. 승인 ②까지 승인해 액션플랜과 대조군(사람 단위)이 있고 설문 승인 ①에서
  기다린다. '실행 재생'의 시간 앞당기기와 '기대와 실제'의 대조군 비교(가상 결과 예시)를 이 실행으로 보인다
- 방문 브리핑(18부): 실행 I의 원인 묶음 거래처 3곳(기회 금액 큰 순)을 만들어 둔다
- K(18부): J를 기준으로 다음 분기(2026-04~06) 가상 응답·주문·기기·영업 메모를 이어 붙인 실행. 변화 화면에 새로 위험해진 곳
  (B-202 주문 급감), 회복 중인 곳(S-102 출력이 4월에 떨어졌다가 5월에 돌아옴), 처방 반응(B-201: J의 비수기 행사 연계 제안 뒤
  주문이 늘어남)이 보인다. 승인 ②에서 기다린다
- 모든 실행의 오늘(처방 기한 계산)은 DEMO_TODAY로 고정한다(18부: 시연 날에도 같은 프롬프트와 화면). 시장 사례 실제 검색은
  실행 I만(cases_market), 다른 실행에는 '이 실행은 시장 사례를 찾지 않음'이 보인다

실행 config에 llm_provider="fake-demo"를 넣어, 화면에서 승인해 다음 단계가 돌아도 실제 API를 부르지 않는다. 고정본은 이 뒤에
demo_fixed.py fill-cache가 응답 캐시 재생(결정 2)으로 바꾼다: 승인 뒤 단계는 미리 실제 모델로 만들어 둔 응답을 다시 쓰고, 캐시에
없을 때만 시연용 모델로 내려가며 그때는 표시가 뜬다.
가상 파일은 data/demo/ 아래에 쓴다(git에 올라가지 않음). 이름, 전화번호, 상호는 모두 가상이다.

--real (11/22 밤, 고정본 재생성): 우리 에이전트 쪽 AI 단계(열 매핑, 지식 추출, 원인 코딩, 오케스트레이터 에이전트, 인터뷰어,
처방, 처방 카드, 검토, 설문, 안내문)를 실제 모델(설정의 단계별 기본 모델)로 돌린다. 가상 고객 쪽(응답, 다음 회차 응답, 인터뷰에
답하는 가상 사업자, 시간 앞당기기 결과)은 정해진 답 그대로다. 가상 사업자는 질문 뜻에 맞춰 답한다(decide/virtual_owner.py).
응답 캐시는 켠다. --budget(달러)을 넘지 않게 실행마다 남은 금액을 그 실행의 비용 상한으로 둔다. 크레딧 부족이면 바로 멈춘다
(AX_STOP_ON_QUOTA). 다 만든 뒤 각 실행 config를 시연용 가상 LLM으로 바꾼다(real_generated에 기록). 고정본에서는 fill-cache가
응답 캐시 재생으로 바꿔, 승인 뒤 단계가 미리 실제 모델로 만든 응답을 다시 쓴다.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CUSTOMERS = [
    # 코드, 유형, 지역, 상호, 대표자
    ("S-101", "키오스크", "서울 강남구", "행복사진관가상", "김가상"),
    ("S-102", "사진관", "부산 해운대구", "스마일포토가상", "이가상"),
    ("S-103", "키오스크", "대전 유성구", "하늘스튜디오가상", "박가상"),
    ("B-201", "제휴처", "서울 송파구", "가상웨딩홀", "최가상"),
    ("B-202", "제휴처", "경기 성남시", "가상컨벤션", "정가상"),
    *[(f"P-00{i}", "개인", r, "", "") for i, r in
      enumerate(["서울 마포구", "인천 연수구", "광주 북구", "대구 수성구", "서울 노원구", "경기 수원시"], start=1)],
]

# 회차별 자유응답(Q9). 없으면 척도만 답함
TEXTS = {
    "1": {
        "S-101": "김가상 사장님 말로는 인화지가 2주째 안 와요. 010-0000-1111로 연락 주세요",
        "S-102": "근처에 셀프 사진관이 생겨서 손님이 줄었어요",
        "S-103": "기계가 자주 멈춰요 수리도 늦고",
        "B-201": "하객이 많은 날은 필름이 모자라요",
        "B-202": "올해 예식이 많이 줄어서 계약 끝나면 그만할까 해요",
        "P-001": "필름 값이 너무 올라서 부담돼요",
        "P-002": "인화지 질감이 생각보다 별로예요",
        "P-003": "앨범이 없어서 사진 둘 데가 없어요",
        "P-005": "늘 잘 쓰고 있어요",
        "P-006": "필름 파는 곳을 못 찾겠어요",
    },
    "2": {
        "S-101": "인화지 재고가 또 떨어졌어요",
        "S-103": "다음 달에 기기 반납할까 고민 중이에요",
        "B-201": "행사 템플릿이 있으면 좋겠어요",
        "P-001": "여전히 비싸요",
        "P-003": "사진 뽑아도 둘 데가 없어서 고민이에요",
    },
}
SCALES = {"1": [4, 3, 4, 2, 3], "2": [3, 3, 4, 2, 2]}
ROUNDS = {"1": ("2026-01-05", "2026-01-07 10:00"), "2": ("2026-03-02", "2026-03-04 11:00")}


def write_files(out: Path, docs: bool = False, extra_personal: int = 0) -> list[str]:
    """가상 파일을 쓴다. docs=True면 가상 회사 문서 3개(scripts/fake_docs.py)도 함께.
    extra_personal이면 응답 없는 수신 동의 개인 고객을 그만큼 더한다(대조군이 생기게, 실행 J)."""
    out.mkdir(parents=True, exist_ok=True)
    rows = ["고객코드,고객유형,회차,채널,문항ID,응답,발송일시,응답일시,소요시간"]
    for rnd, (sent, resp) in ROUNDS.items():
        for code, ctype, *_ in CUSTOMERS:
            if rnd == "2" and code in ("S-102", "P-006"):
                continue                                   # 2회차 무응답
            ch = "방문" if code.startswith("S-") else "문자 링크"
            scale = SCALES[rnd]
            if code == "P-004":
                scale = [5, 5, 5, 5, 5]                     # 같은 답 반복
            for q, v in enumerate(scale, start=1):
                rows.append(f"{code},{ctype},{rnd},{ch},Q{q},{v},{sent},{resp},{95 if code != 'P-005' else 12}")
            if (t := TEXTS[rnd].get(code)):
                rows.append(f'{code},{ctype},{rnd},{ch},Q9,"{t}",{sent},{resp},95')
    (out / "응답.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")

    orders = ["고객번호,주문일자,품목,수량,금액"]
    for code, ctype, *_ in CUSTOMERS:
        if ctype in ("개인", "제휴처"):
            for m in ("2025-11", "2025-12", "2026-01", "2026-02", "2026-03"):
                qty = 3 if ctype == "개인" else 40
                orders.append(f"{code},{m}-15,필름,{qty},{qty * 12000}")
    (out / "주문.csv").write_text("\n".join(orders) + "\n", encoding="utf-8")

    dev = ["기기ID,고객코드,설치위치,집계월,출력매수"]
    for i, (code, ctype, region, *_) in enumerate(CUSTOMERS[:3], start=1):
        for m in ("2025-11", "2025-12", "2026-01", "2026-02", "2026-03"):
            dev.append(f"D-0{i},{code},{region} 가상로 {i},{m},{1200 - 50 * i}")
    (out / "기기.csv").write_text("\n".join(dev) + "\n", encoding="utf-8")

    extra = [(f"P-{i:03d}", "개인", "서울 가상구", "", "") for i in range(101, 101 + extra_personal)]
    cust = ["고객코드,고객유형,지역,상호,대표자"] + [",".join(c) for c in CUSTOMERS + extra]
    (out / "고객정보.csv").write_text("\n".join(cust) + "\n", encoding="utf-8")

    memo = ["고객코드,방문일,메모내용",
            "S-102,2026-01-20,스마일포토가상 근처에 셀프 사진관 개업. 손님이 줄었다고 함",
            "B-201,2026-02-03,예식 건수가 줄고 행사 중 필름이 모자란다고 함",
            "S-101,2026-01-25,카드 결제만 돼서 현금 내는 손님이 불편해한다고 함"]
    (out / "영업메모.csv").write_text("\n".join(memo) + "\n", encoding="utf-8")

    consent = ["고객코드,수신동의"] + [f"P-00{i},{'Y' if i % 2 else 'N'}" for i in range(1, 7)] + [f"{c[0]},Y" for c in extra]
    (out / "수신동의.csv").write_text("\n".join(consent) + "\n", encoding="utf-8")
    files = [str(p) for p in sorted(out.glob("*.csv"))]
    if docs:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from fake_docs import write_m11_docs

        files += write_m11_docs(out / "문서")
    return files


def write_next_quarter(out: Path) -> list[str]:
    """실행 K(18부): 실행 J 다음 분기(2026-04~06) 파일. 새로 위험해진 곳(B-202 주문 40 → 15, 12), 회복 중인 곳(S-102 출력
    1100 → 4월 700 → 5월 1250), 처방 반응(B-201 주문 40 → 46, 50, 개인 고객 3 → 5, 6)이 변화 화면에 보이게. 고객 정보와 수신 동의는
    J 것을 쓴다."""
    out.mkdir(parents=True, exist_ok=True)
    rnd, sent, resp = NEXT_ROUND
    rows = ["고객코드,고객유형,회차,채널,문항ID,응답,발송일시,응답일시,소요시간"]
    scale = {"B-202": [2, 2, 3, 1, 2], "S-102": [4, 4, 4, 3, 4], "B-201": [4, 4, 4, 3, 4]}
    for code, ctype, *_ in CUSTOMERS:
        ch = "방문" if code.startswith("S-") else "문자 링크"
        for q, v in enumerate(scale.get(code, SCALES["2"]), start=1):
            rows.append(f"{code},{ctype},{rnd},{ch},Q{q},{v},{sent},{resp},95")
        if (t := NEXT_TEXTS.get(code)):
            rows.append(f'{code},{ctype},{rnd},{ch},Q9,"{t}",{sent},{resp},95')
    (out / "응답_2026Q2.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    qty = {"B-201": (46, 50, 52), "B-202": (15, 12, 10)}
    qty |= {f"P-00{i}": (5, 6, 6) for i in range(1, 7)}     # 개인 고객: 쿠폰·템플릿(J의 세그먼트 처방) 뒤 주문이 늘어남
    orders = ["고객번호,주문일자,품목,수량,금액"]
    for code, ctype, *_ in CUSTOMERS:
        if ctype in ("개인", "제휴처"):
            for m, q in zip(("2026-04", "2026-05", "2026-06"), qty.get(code, (3 if ctype == "개인" else 40,) * 3)):
                orders.append(f"{code},{m}-15,필름,{q},{q * 12000}")
    (out / "주문_2026Q2.csv").write_text("\n".join(orders) + "\n", encoding="utf-8")
    prints = {"S-102": (700, 1250, 1300)}
    dev = ["기기ID,고객코드,설치위치,집계월,출력매수"]
    for i, (code, ctype, region, *_) in enumerate(CUSTOMERS[:3], start=1):
        for m, v in zip(("2026-04", "2026-05", "2026-06"), prints.get(code, (1200 - 50 * i,) * 3)):
            dev.append(f"D-0{i},{code},{region} 가상로 {i},{m},{v}")
    (out / "기기_2026Q2.csv").write_text("\n".join(dev) + "\n", encoding="utf-8")
    memo = ["고객코드,방문일,메모내용", "B-202,2026-05-12,다른 업체 견적을 받고 있다고 함. 예식 건수가 더 줄었다고 함",
            "S-102,2026-05-20,행사 사진 이벤트를 시작해 손님이 다시 늘었다고 함"]
    (out / "영업메모_2026Q2.csv").write_text("\n".join(memo) + "\n", encoding="utf-8")
    return [str(p) for p in sorted(out.glob("*.csv"))]


STOPS = (("A", 0), ("B", 1), ("C", 2), ("D", 3), ("E", 4), ("F", 5), ("G", 6))   # 실행 이름, 승인 횟수
# 시연용 가정. 가상 거래처가 몇 곳뿐이라 본래 값(5명, 20%)으로는 처방용 방문 한도(40회)를 넘지 않는다.
# '이번 달 한도 초과(보류)'를 화면에서 보이려고 한도를 1명 × 40회 × 5% = 2회로 줄인다. 화면에 '시연용 가정'으로 표시된다
DEMO_ASSUMPTIONS = {"영업 담당 인원": 1, "처방에 쓸 수 있는 방문 비율": 5}
# 시연용 회사 고정값(안내문의 담당자 연락처, 주문 링크). 본선 당일 회사 값으로 바꾼다
DEMO_NOTICE_VALUES = {"담당자 연락처": "인스탁스 영업지원팀(시연용)", "주문 링크": "자사몰 주문 페이지(시연용)"}


DEMO_SEED = "시연"
DEMO_TODAY = "2026-11-24"           # 18부: 본선 첫날로 고정(처방 기한, 캐시 재생 프롬프트가 날마다 바뀌지 않게)
BRIEF_COUNT = 3                     # 방문 브리핑을 만들어 둘 거래처 수(실행 I의 원인 묶음 거래처, 기회 금액 큰 순)
NEXT_ROUND = ("3", "2026-06-01", "2026-06-03 10:00")
NEXT_TEXTS = {"S-101": "인화지는 이제 제때 와요", "S-102": "4월에 손님이 확 줄었다가 새 행사 사진 덕에 다시 늘었어요",
              "S-103": "기계는 고쳤는데 수리가 또 늦을까 걱정돼요", "B-201": "비수기 행사 제안 덕분에 문의가 늘었어요",
              "B-202": "예식이 더 줄어서 다음 달부터 필름 주문을 줄이려고요", "P-001": "쿠폰 덕분에 필름을 다시 샀어요",
              "P-003": "보관 템플릿 받아서 앨범을 만들었어요"}
REPLAY_ACCOUNTS = {"정상 대화": "S-101", "할인 요구 넘기기": "B-201", "운영 중단 고민 넘기기": "S-102",
                   "막연한 답 좁히기": "S-103"}


def _interview_run(runner, store, config: dict, files: list[str], *, close: bool, real: bool = False,
                   before_run=None) -> dict:
    """거래처 30곳 데이터로 인터뷰 단계까지 가서, 인터뷰어와 가상 사업자로 대화를 진행해 둔다. close면 영업 담당자 마감까지
    승인한다. real이 아니면 인터뷰어는 시연용 가상 LLM, 가상 사업자는 학습 기간 자유응답을 차례로(예전 그대로).
    real이면 인터뷰어는 실제 모델(LLM 계층, 호출 기록과 상한), 가상 사업자는 질문 뜻에 맞춰 답한다.
    실제 오케스트레이터가 인터뷰를 고르지 않으면 승인 ②(actionplan)에서 멈춘다(밤사이 보고에 단계 차이로 기록)."""
    if before_run:
        before_run()
    rid = runner.start("survey", {**config, "inputs": files})
    run = runner.run(rid)
    for _ in range(8):
        if run["status"] != "waiting_approval" or run["current_step"] in ("interview", "actionplan"):
            break
        run = runner.approve(rid, by="demo_seed")
    if run["current_step"] != "interview":
        return run | {"run_id": rid}
    _talk(runner, store, rid, real=real)
    if close:
        run = runner.approve(rid, by="demo_seed")
    return run | {"run_id": rid}


def _talk(runner, store, rid: str, *, real: bool) -> None:
    """인터뷰 단계에서 기다리는 실행의 대화를 진행해 둔다(인터뷰어와 가상 사업자)."""
    from axagent.boundary.masker import Masker, Vocabulary
    from axagent.decide import interview as iv
    from axagent.decide.virtual_owner import VirtualOwner
    from axagent.llm.demo import demo_provider
    from axagent.refdata import K, load_refdata

    ref = load_refdata()
    max_q = ref.th.int(K.INTERVIEW_MAX_Q)
    if real:
        ask = iv.make_ask(runner.llm, rid)
    else:
        prov = demo_provider()
        ask = lambda system, user: prov.structured(system=system, user=user, schema=iv.InterviewStep)[0]  # noqa: E731
    masker = Masker(Vocabulary.from_json(store.get(rid, "vocabulary")))
    eval_rounds = set((store.get(rid, "period_split") or {}).get("eval_rounds") or [])
    rows = store.get(rid, "table:responses") or []
    for s in iv.load_sessions(store, rid):
        answers = [r["answer"] for r in rows if r.get("customer_code") == s.account and str(r.get("round")) not in eval_rounds
                   and r.get("answer") and not str(r["answer"]).strip().isdigit()]
        if real:
            s.owner_note = ("가상 사업자(정해 둔 답을 질문 뜻에 맞춰 고름: 그 거래처의 학습 기간 자유응답, 횟수·시기 답, "
                            "고르기 질문은 첫 보기. 시연 데이터)")
            owner = VirtualOwner(answers)
            iv.advance(s, None, ask=ask, masker=masker, ref=ref, max_q=max_q)
            for _ in range(max_q + 4):
                if s.done:
                    break
                qs = [t.text for t in s.turns if t.role == iv.INTERVIEWER]
                a = owner.reply(qs[-1] if qs else "")
                if a is None:
                    break
                iv.advance(s, a, ask=ask, masker=masker, ref=ref, max_q=max_q)
        else:
            s.owner_note = "가상 사업자(그 거래처의 학습 기간 자유응답으로 답함, 시연 데이터)"
            iv.advance(s, None, ask=ask, masker=masker, ref=ref, max_q=max_q)
            for a in answers + ["잘 모르겠어요"] * 4:
                if s.done:
                    break
                iv.advance(s, a, ask=ask, masker=masker, ref=ref, max_q=max_q)
        iv.save_session(store, s, by="demo_seed")


# --real에서 실행마다 멈출 단계(None이면 끝까지). 실제 오케스트레이터가 인터뷰를 고르면 승인 횟수로는 단계가 밀리므로(11/22 밤 1차
# 시도에서 E가 인터뷰에서 멈춤) 단계 이름까지 승인한다. 가는 길의 인터뷰 단계는 가상 사업자와 대화한 뒤 마감한다
REAL_TARGET = {"A": "map", "B": "profile", "C": "knowledge", "D": "cause_coding", "E": "actionplan",
               "F": "questionnaire", "G": None, "J": "questionnaire", "K": "actionplan"}


def _advance_to(runner, store, rid: str, run: dict, target: str | None, *, real: bool) -> dict:
    for _ in range(12):
        if run["status"] != "waiting_approval" or run["current_step"] == target:
            break
        if run["current_step"] == "interview":
            _talk(runner, store, rid, real=real)
        run = runner.approve(rid, by="demo_seed")
    return run


class BudgetStop(RuntimeError):
    """--real의 비용 상한(--budget)에 닿아 남은 실행을 만들지 않음."""


class StageMismatch(RuntimeError):
    """--real에서 실행이 정한 단계에서 멈추지 않음(실제 모델 판단이 달라, 예: 처방 대상이 없어 승인 ②를 건너뜀). 남은 실행에 돈을
    쓰기 전에 멈춘다(18부: 실행 E가 처방 없이 설문 단계로 넘어간 일)."""


EXPECT_STOP = {**REAL_TARGET, "H": "interview", "I": "actionplan"}


def _check_stop(label: str, run: dict, real: bool) -> None:
    want = EXPECT_STOP.get(label)
    if real and want and (run["status"] != "waiting_approval" or run["current_step"] != want):
        raise StageMismatch(f"실행 {label}이 {want}가 아니라 {run['current_step'] or run['status']}에서 멈춤")


TIMES: dict[str, float] = {}       # 실행 이름 → 걸린 초 (--real 보고용)


def spent_usd(db: Path) -> float:
    """이 DB에 기록된 실제 호출 비용 합(캐시 아님)."""
    import sqlite3

    with sqlite3.connect(db) as c:
        try:
            return float(c.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_calls WHERE cached = 0 "
                                   "AND provider NOT LIKE 'fake%'").fetchone()[0])
        except sqlite3.OperationalError:
            return 0.0


def seed(db: Path, out: Path, *, real: bool = False, budget: float | None = None) -> list[tuple]:
    import time as _t

    from axagent.llm import LLM
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    files = write_files(out, docs=True)
    store = Store(db)
    if real:
        from axagent.config import Settings
        from axagent.llm import build_llm

        st = Settings()
        if st.provider != "openai" or Path(st.db_path).resolve() != Path(db).resolve():
            raise RuntimeError("--real은 AX_LLM_PROVIDER=openai, AX_DB_PATH=--db 로 돌린다")
        llm = build_llm(st)
        per_run = st.max_cost_per_run
    else:
        llm = LLM(demo_provider(), db_path=db, cache=False)
    runner = Runner(store, llm, registry())
    # 씨앗을 고정해 리허설과 본선에서 시연 화면(후보, 결정, 가상 결과)이 같게 한다
    config = {"inputs": files, "llm_mapping": False, "llm_provider": DEMO, "raw_dir": str(out / "raw"),
              "assumption_overrides": DEMO_ASSUMPTIONS, "notice_values": DEMO_NOTICE_VALUES, "seed": DEMO_SEED,
              "synthetic": True,         # 정답을 심은 가상 데이터(성과판에 '성능 주장 아님' 표시)
              "no_template": True,       # 같은 파일로 실행 여러 개를 만드므로 매핑 틀 자동 적용(9부)을 쓰지 않는다
              "today": DEMO_TODAY,       # 18부: 처방 기한과 캐시 재생 프롬프트가 날마다 바뀌지 않게
              "cases_market": False}     # 18부: 시장 사례 실제 검색은 실행 I만(비용)
    if real:
        config.pop("llm_provider")
        config["llm_mapping"] = True

    def before_run() -> None:
        """--real: 남은 금액을 이 실행의 비용 상한으로. 거의 다 썼으면 멈춘다."""
        if not real or budget is None:
            return
        left = budget - spent_usd(db)
        if left < 0.05:
            raise BudgetStop(f"비용 상한 {budget}달러에 닿음(쓴 돈 {budget - left:.4f}달러)")
        llm.max_cost_per_run = min(per_run, left)

    made = []
    for label, approvals in STOPS:
        t0 = _t.perf_counter()
        before_run()
        rid = runner.start("survey", config)
        run = runner.run(rid)
        if real:
            run = _advance_to(runner, store, rid, run, REAL_TARGET[label], real=True)
            _check_stop(label, run, real)
        else:
            for _ in range(approvals):
                run = runner.approve(rid, by="demo_seed")
        made.append((label, rid, run["status"], run["current_step"], run.get("error")))
        TIMES[label] = round(_t.perf_counter() - t0, 1)
    # G에 재생용 인터뷰 대화(실제 모델 시험 기록 그대로)를 시연 대화로 넣는다
    from axagent.decide import interview as iv

    g = next(m[1] for m in made if m[0] == "G")
    for s in iv.replay_sessions(ROOT / "docs" / "assets" / "interview_replays.json", g, REPLAY_ACCOUNTS):
        iv.save_session(store, s, by="demo_seed")
    # H, I: 거래처 30곳 데이터로 원래 인터뷰 흐름(판단, 인터뷰, 마감, 처방 확정)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from fake_m15 import write_m15_data

    m15 = write_m15_data(out / "m15")
    for label, close in (("H", False), ("I", True)):
        t0 = _t.perf_counter()
        run = _interview_run(runner, store, {**config, "cases_market": label == "I"}, m15, close=close, real=real,
                             before_run=before_run)
        made.append((label, run["run_id"], run["status"], run["current_step"], run.get("error")))
        TIMES[label] = round(_t.perf_counter() - t0, 1)
        _check_stop(label, run, real)
    # J: 수신 동의 개인 고객이 대조군 기준(20명)을 넘는 실행. 승인 ②까지 승인해 액션플랜과 대조군이 있다.
    # '실행 재생'의 시간 앞당기기와 '기대와 실제'의 대조군 비교(가상 결과 예시)를 보이는 데 쓴다
    t0 = _t.perf_counter()
    before_run()
    rid = runner.start("survey", {**config, "inputs": write_files(out / "j", docs=True, extra_personal=24)})
    run = runner.run(rid)
    if real:
        run = _advance_to(runner, store, rid, run, REAL_TARGET["J"], real=True)
        _check_stop("J", run, real)
    else:
        for _ in range(5):
            run = runner.approve(rid, by="demo_seed")
    made.append(("J", rid, run["status"], run["current_step"], run.get("error")))
    TIMES["J"] = round(_t.perf_counter() - t0, 1)
    j_rid = rid
    # 방문 브리핑(18부): 실행 I의 원인 묶음 거래처 중 기회 금액 큰 순 BRIEF_COUNT곳. 실제 모드면 질문과 검토를 실제 모델로
    t0 = _t.perf_counter()
    i_rid = next(m[1] for m in made if m[0] == "I")
    before_run()
    if real and budget is not None:     # 브리핑 호출은 실행 I의 비용으로 잡힌다: 실행 I가 쓴 돈 + 전체 남은 돈(18부 3차 시도에서 막힌 일)
        llm.max_cost_per_run = min(per_run, llm.spent(i_rid)[1] + budget - spent_usd(db))
    _briefs(store, i_rid, llm)
    TIMES["브리핑"] = round(_t.perf_counter() - t0, 1)
    if not real:                                    # 31부: 새 소식 대기열과 기획안(실제 고정본은 demo_fixed.py add-update로 더함)
        stage_update_demo(store, runner, i_rid, out / "update")
    # K(18부): J를 기준으로 다음 분기 파일을 이어 붙인 실행. 변화 화면에 새로 위험, 회복 중, 처방 반응
    from axagent.track.append import start_append

    t0 = _t.perf_counter()
    before_run()
    rid = start_append(store, runner, j_rid, write_next_quarter(out / "k"), by="demo_seed")
    run = runner.run(rid)
    run = _advance_to(runner, store, rid, run, REAL_TARGET["K"], real=real)
    _check_stop("K", run, real)
    made.append(("K", rid, run["status"], run["current_step"], run.get("error")))
    TIMES["K"] = round(_t.perf_counter() - t0, 1)
    if real:
        mark_real_generated(store, [m[1] for m in made], llm)
    return made


# --------------------------------------------------------------------------- 31부: 새 소식, 주간 주문, 기획안(가상)

DEMO_NEWS = [
    {"customer_code": "B-04", "date": "2026-11-20", "kind": "해지 예고", "content": "다음 달 계약이 끝나면 연장하지 않겠다고 통보함. 행사 템플릿보다 필름 단가가 부담이라는 이유",
     "author": "영업 담당자(가상)", "source": "화면"},
    {"customer_code": "K-03", "date": "2026-11-21", "kind": "방문 결과", "content": "인화지 재고가 또 바닥나 손님을 돌려보냈다고 함. 주문 주기를 앞당겨 달라고 요청",
     "author": "영업 담당자(가상)", "source": "화면"},
    {"customer_code": "B-17", "date": "2026-11-21", "kind": "경쟁사 접촉", "content": "다른 필름 업체 영업이 와서 단가 제안서를 두고 갔다고 함",
     "author": "영업 담당자(가상)", "source": "화면"},
    {"customer_code": "B-31", "date": "2026-11-22", "kind": "계약 체결", "content": "새 웨딩홀과 제휴 계약 체결. 다음 달부터 하객용 필름 납품", "customer_name": "가상웨딩홀31",
     "author": "영업 팀장(가상)", "source": "화면"},
]
DEMO_MEMOS = [{"customer_code": "B-08", "date": "2026-11-22", "content": "필름 단가가 올라 남는 게 없다며 다른 곳 가격을 알아보는 중이라고 함",
               "author": "영업 담당자(가상)", "source": "화면"}]
DEMO_PLAN = {"title": "웨딩홀 포토존 필름 키트 대여",
             "content": ("하객이 많은 주말 예식에서 필름이 중간에 떨어지는 웨딩홀에 포토존 소품과 필름 키트를 빌려준다. "
                         "키트 하나에 필름 10팩과 포토존 소품이 들어 있고 영업 담당자가 예식 전주에 방문해 설치한다. "
                         "키트당 비용 30000원, 기간 3개월 시범 운영."),
             "target": "기업과 제휴처(웨딩홀)", "cost": "키트당 30000원", "period": "3개월"}


def weekly_orders(store, i_rid: str) -> list[dict]:
    """주간 주문(가상): B-14는 주당 평균의 30%로 떨어지고 B-03은 평소대로. 금액은 기준 실행 주문에서 코드가 셈."""
    from axagent.track.update import weekly_change

    base = store.get(i_rid, "table:orders") or []
    probe = [{"customer_code": c, "order_date": "2026-03-22", "amount": 1.0} for c in ("B-14", "B-03")]
    avg = {c: v["base_week"] for c, v in weekly_change(base, probe).items()}
    return [{"customer_code": "B-14", "order_date": "2026-03-22", "amount": round(avg.get("B-14", 0) * 0.3), "item": "필름",
             "source": "파일:주간주문.csv"},
            {"customer_code": "B-03", "order_date": "2026-03-22", "amount": round(avg.get("B-03", 0)), "item": "필름",
             "source": "파일:주간주문.csv"}]


def stage_update_demo(store, runner, i_rid: str, out: Path | None = None) -> str:
    """실행 I에 새 소식 4건·가격 불만 영업 메모 1건·주간 주문을 대기열에 넣고(처리 전), 기획안 1건을 기획 연결해 승인 대기로 둔다.
    시연에서 '새 소식 확인'을 누르면 갱신 실행이 돌고, 승인함 '액션 목록에 추가'를 승인하면 회사 액션 목록에 저장된다."""
    import csv as _csv

    from axagent.pipelines.plan import start as plan_start
    from axagent.track import update as up

    orders = weekly_orders(store, i_rid)
    up.enqueue(store, i_rid, news=DEMO_NEWS, memos=DEMO_MEMOS, orders=orders, by="demo_seed")
    if out is not None:                                   # 감시 폴더 시연용 파일(같은 내용)
        out.mkdir(parents=True, exist_ok=True)
        with (out / "주간주문.csv").open("w", encoding="utf-8", newline="") as f:
            w = _csv.writer(f)
            w.writerow(["고객번호", "주문일자", "품목", "금액"])
            for o in orders:
                w.writerow([o["customer_code"], o["order_date"], o["item"], o["amount"]])
        (out / "기획안_웨딩홀_포토존_필름키트.txt").write_text(
            "\n".join([DEMO_PLAN["title"], DEMO_PLAN["content"], f"대상: {DEMO_PLAN['target']}"]), encoding="utf-8")
    return plan_start(store, runner, i_rid, plan=DEMO_PLAN)


def _briefs(store, run_id: str, llm) -> list[str]:
    """실행 I의 원인 묶음 거래처(조사한 묶음, 기회 금액 큰 순)로 방문 브리핑을 만들어 저장해 둔다."""
    from axagent.brief import visit as bv
    from axagent.refdata import load_refdata

    bt = store.get(run_id, "breakthrough") or {}
    groups = sorted([g for g in bt.get("groups") or [] if g.get("investigate")],
                    key=lambda g: (-(g.get("opportunity") or 0.0), g["key"]))
    codes = list(dict.fromkeys(c for g in groups for c in g["members"]))[:BRIEF_COUNT]
    ref = load_refdata()
    for code in codes:
        bv.get_or_build(store, run_id, code, llm=llm, ref=ref, refresh=True)
    return codes


def mark_real_generated(store, run_ids: list[str], llm) -> None:
    """--real로 만든 실행의 config를 시연용 가상 LLM으로 바꾼다(화면에서 승인해 이어지는 단계가 실제 API를 부르지 않게).
    실제 모델로 만들었다는 기록은 real_generated에 남긴다. 실행 목록 순서(갱신 시각)는 건드리지 않는다."""
    import json as _json
    import time as _t

    from axagent.llm.demo import DEMO

    for rid in run_ids:
        cfg = store.get_run(rid)["config"]
        cfg["real_generated"] = {"at": _t.strftime("%Y-%m-%d %H:%M"), "provider": llm.provider.name,
                                 "default_model": llm.provider.model, "step_models": dict(llm.step_models),
                                 "note": "우리 에이전트 쪽 AI 단계는 실제 모델로 만듦. 가상 고객 쪽은 정해진 답"}
        cfg["llm_provider"] = DEMO
        with store.tx():
            store.db.execute("UPDATE runs SET config_json = ? WHERE run_id = ?", (_json.dumps(cfg, ensure_ascii=False), rid))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None, help="실행 기록 DB. 기본은 AX_DB_PATH 또는 data/runs/axagent.sqlite")
    ap.add_argument("--fresh", action="store_true",
                    help="DB를 지우고 새로 만든다(전에 만든 실행이 승인함에 섞이지 않게). 실데이터 DB에는 쓰지 않는다")
    ap.add_argument("--real", action="store_true",
                    help="우리 에이전트 쪽 AI 단계를 실제 모델로(고정본 재생성, 비용 발생). --budget을 함께 준다")
    ap.add_argument("--budget", type=float, default=None, help="--real의 실제 호출 비용 상한(달러, 전체)")
    args = ap.parse_args()
    if args.real and (args.budget is None or not args.db):
        print("--real은 --db와 --budget을 함께 준다")
        return 2
    if args.db:
        os.environ["AX_DB_PATH"] = args.db
    if args.real:
        os.environ["AX_LLM_PROVIDER"] = "openai"
        os.environ["AX_LLM_CACHE"] = "1"
        os.environ["AX_STOP_ON_QUOTA"] = "1"
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT / "src"))

    from axagent.config import Settings

    db = Path(args.db or Settings().db_path)
    if args.fresh:
        if db.resolve() == Path(Settings().db_path).resolve() and not args.db:
            print("--fresh는 --db로 시연 DB를 따로 줄 때만 씁니다(기본 실행 기록 DB를 지우지 않게)")
            return 2
        for f in (db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
            f.unlink(missing_ok=True)
    from axagent.llm.providers import QuotaExhausted

    try:
        made = seed(db, ROOT / "data" / "demo" / datetime.now().strftime("%Y%m%d-%H%M%S"), real=args.real,
                    budget=args.budget)
    except QuotaExhausted as e:
        print(f"[멈춤] {e}. 새 고정본을 만들지 않는다")
        return 3
    except BudgetStop as e:
        print(f"[멈춤] {e}. 새 고정본을 만들지 않는다")
        return 4
    except StageMismatch as e:
        print(f"[멈춤] {e}. 새 고정본을 만들지 않는다(실제 호출 비용 {spent_usd(db):.4f}달러)")
        return 5
    print(f"[DB] {db}")
    if args.real:
        print(f"[실제 호출 비용] {spent_usd(db):.4f}달러, 실행별 초 {TIMES}")
    lines = [f"{label} {rid}: {status} @ {step}" + (f" 오류: {err}" if err else "") for label, rid, status, step, err in made]
    print("\n".join(lines))
    # 화면의 실행 목록은 마지막으로 바뀐 순서라, 승인을 누르면 순서가 바뀐다. 실행 이름과 ID를 DB 옆에 남긴다(녹화 대본에서 씀)
    db.with_name(db.stem + "_runs.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if all(s == ("done" if label == "G" else "waiting_approval") for label, _, s, _, _ in made) else 1


if __name__ == "__main__":
    sys.exit(main())
