"""발표용 다이어그램 11장 (11/23 35부, 11은 36부). 그림마다 HTML 원본, SVG, PNG(2배)를 ~/dev/ax-reports/diagrams/에 쓴다.

    .venv/bin/python scripts/diagrams/make.py              # 10장 모두, 점검 결과를 찍음
    .venv/bin/python scripts/diagrams/make.py 03 04        # 일부만

- 크기 1664×640(1배), PNG는 2배. 배경 #FAFAF8. 글꼴은 저장소의 Pretendard(Noto Sans KR이 이 컴퓨터에 없어 대신). 쓰인 글자만 뽑아
  SVG 안에 넣어 HTML·SVG·PNG가 같은 글꼴로 보인다.
- 색: 검정 상자에 흰 글은 AI, 빨강 상자에 흰 글은 사람 결정, 회색 상자에 검정 글은 코드와 결과물. 선과 화살표는 검정 6px.
- 점검(브라우저에서 글 상자 경계로 셈): 글이 자기 상자 밖으로 넘침, 글끼리 겹침, 선이 글을 지남, 26px보다 작은 글, 상자 12개 넘음,
  글 규칙(콜론, 화살표 문자, '~지만' 같은 연결) 위반. 하나라도 있으면 실패로 찍는다.
"""

from __future__ import annotations

import base64
import io
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path.home() / "dev" / "ax-reports" / "diagrams"
FONT = ROOT / "src" / "axagent" / "ui" / "static" / "fonts" / "PretendardVariable.woff2"
W, H = 1664, 640
BG, INK, RED, GRAY, WHITE = "#FAFAF8", "#121417", "#D93A26", "#E7E8EA", "#FFFFFF"
TITLE, SUB = 34, 26
STROKE = 6


@dataclass
class Box:
    id: str
    x: int
    y: int
    w: int
    h: int
    kind: str                 # ai | human | code | frame
    title: str
    lines: list[str] = field(default_factory=list)

    @property
    def cx(self):
        return self.x + self.w / 2

    @property
    def cy(self):
        return self.y + self.h / 2

    def r(self, dy=0):
        return (self.x + self.w, self.cy + dy)

    def l(self, dy=0):
        return (self.x, self.cy + dy)

    def t(self, dx=0):
        return (self.cx + dx, self.y)

    def b(self, dx=0):
        return (self.cx + dx, self.y + self.h)


@dataclass
class Arrow:
    pts: list[tuple[float, float]]
    head: bool = True


@dataclass
class Label:
    x: float
    y: float
    text: str
    anchor: str = "middle"
    bold: bool = False
    size: int = SUB


@dataclass
class Diagram:
    name: str
    title: str
    shows: str
    basis: str
    boxes: list[Box]
    arrows: list[Arrow]
    labels: list[Label] = field(default_factory=list)


def B(*a, **k) -> Box:
    return Box(*a, **k)


def A(*pts, head=True) -> Arrow:
    return Arrow(list(pts), head)


# --------------------------------------------------------------------------- 그림 정의 (내용은 저장소 코드와 docs/발표_근거.md 기준)


def d01() -> Diagram:
    inp = B("in", 30, 40, 300, 250, "code", "입력 자료", ["설문", "주문·출력 기록", "영업 메모", "회사 문서, 새 소식"])
    read = B("read", 390, 40, 300, 160, "code", "읽기와 표준 표", ["열 매핑, 표준 표", "가림 사전"])
    ana = B("ana", 750, 40, 300, 160, "code", "분석", ["점수, 매출 지표", "묶음 숫자"])
    frame = B("frame", 1110, 20, 524, 380, "frame", "경계 층(모든 모델 호출)", ["가림, 인용·숫자 검사, 금지 표현", "비용·턴 상한, 응답 캐시", "규칙 대체"])
    agent = B("agent", 1140, 46, 464, 140, "ai", "에이전트 층", ["오케스트레이터, 처방, 검토", "갱신, 기획 연결, 사례 조사"])
    state = B("state", 1110, 436, 380, 142, "code", "상태 저장", ["실행 기록", "승인 대기와 재개"])
    human = B("human", 690, 436, 340, 142, "human", "사람", ["승인함", "오늘 할 일"])
    ui = B("ui", 230, 436, 380, 142, "code", "화면", ["홈, 돌파구, 변화", "기대와 실제"])
    arrows = [A(inp.r(-45), read.l()), A(read.r(), ana.l()), A(ana.r(), (frame.x, ana.cy)),
              A((state.cx, frame.y + frame.h), state.t()), A(state.l(-30), (human.x + human.w, state.cy - 30)),
              A((human.x + human.w, state.cy + 30), state.l(30)), A(human.l(), ui.r())]
    return Diagram("01_전체구조", "전체 구조", "입력에서 화면까지 층과 경계 층, 사람 승인 위치",
                   "src/axagent/pipelines/survey.py, src/axagent/boundary/, src/axagent/llm/, src/axagent/state/, docs/발표_근거.md §1·§4",
                   [inp, read, ana, frame, agent, state, human, ui], arrows)


def d02() -> Diagram:
    y1, y2, w, h = 40, 300, 340, 120
    xs = [30, 440, 850, 1260]
    s = [B("s1", xs[0], y1, w, h, "ai", "1 읽기와 표준 표", ["열 매핑, 데이터 모드"]),
         B("s2", xs[1], y1, w, h, "ai", "2 지식 추출", ["회사 문서 사례"]),
         B("s3", xs[2], y1, w, h, "ai", "3 원인 코딩", ["인용 원문 검사"]),
         B("s4", xs[3], y1, w, h, "code", "4 분석과 사례 조사", ["점수, 묶음, 사례"]),
         B("s5", xs[3], y2, w, h, "ai", "5 다음 행동", ["오케스트레이터, 인터뷰"]),
         B("s6", xs[2], y2, w, h, "ai", "6 처방", ["고르기, 카드, 검토"]),
         B("s7", xs[1], y2, w, h, "code", "7 액션플랜과 설문", ["묶음, 안내문, 문항"])]
    hy1, hy2, hh = 186, 470, 86
    hm = [B("h1", xs[0], hy1, w, hh, "human", "매핑·모드 확인"),
          B("h2", xs[2], hy1, w, hh, "human", "원인 일부 확인"),
          B("h3", xs[3], hy2, w, hh, "human", "인터뷰 마감"),
          B("h4", xs[1], hy2, w, hh, "human", "승인 ② 처방 실행"),
          B("h5", xs[0], hy2, w, hh, "human", "승인 ① 다음 설문 배포")]
    ar = [A(s[0].r(), s[1].l()), A(s[1].r(), s[2].l()), A(s[2].r(), s[3].l()), A(s[3].b(), s[4].t()),
          A(s[4].l(), s[5].r()), A(s[5].l(), s[6].r()),
          A(s[0].b(), hm[0].t(), head=False), A(s[2].b(), hm[1].t(), head=False),
          A(s[4].b(), hm[2].t(), head=False), A(s[6].b(), hm[3].t(), head=False), A(hm[3].l(), hm[4].r())]
    return Diagram("02_한회차흐름", "한 회차 흐름", "일곱 단계와 사람 확인 지점. 처방 실행 승인 ② 다음에 다음 설문 배포 승인 ①",
                   "src/axagent/pipelines/survey.py build_pipeline(actionplan 다음 questionnaire), docs/발표_근거.md §1", s + hm, ar)


def d03() -> Diagram:
    r1, r2 = 40, 330
    news = B("news", 30, r1, 330, 150, "code", "새 소식 받기", ["새 소식, 영업 메모", "주간 주문"])
    num = B("num", 420, r1, 330, 150, "code", "숫자 다시 계산", ["주당 매출 변화", "위험 상태"])
    pick = B("pick", 810, r1, 330, 150, "code", "대상 고르기", ["상한 10곳", "급한 소식 먼저"])
    agent = B("agent", 1200, r1, 434, 150, "ai", "갱신 에이전트", ["다음 행동 두 개까지", "이유와 근거 ID"])
    orch = B("orch", 1200, r2, 434, 130, "ai", "오케스트레이터", ["다시 조사, 그 거래처 하나"])
    rx = B("rx", 700, r2, 440, 130, "ai", "처방 경로", ["고르기, 카드, 다른 모델 검토"])
    todo = B("todo", 30, r2, 330, 130, "code", "할 일과 알림", ["기한은 코드"])
    card = B("card", 290, 490, 440, 100, "human", "작은 승인 카드", [])
    ar = [A(news.r(), num.l()), A(num.r(), pick.l()), A(pick.r(), agent.l()),
          A(agent.b(), orch.t()), A(orch.b(-120), (orch.cx - 120, 520), (rx.x + 360, 520), (rx.x + 360, rx.y + rx.h)),
          A((agent.x + 40, agent.y + agent.h), (agent.x + 40, 260), (rx.x + 300, 260), (rx.x + 300, r2)),
          A((rx.x + 120, rx.y + rx.h), (rx.x + 120, 540), (card.x + card.w, 540)),
          A((agent.x + 20, agent.y + agent.h), (agent.x + 20, 230), (todo.cx, 230), todo.t())]
    labels = [Label(1430, 270, "다시 조사", anchor="start"), Label(940, 300, "처방 다시", anchor="middle"),
              Label(1290, 565, "처방 확정", anchor="middle")]
    return Diagram("03_회차사이갱신", "회차 사이 갱신", "새 소식부터 할 일·알림·작은 승인 카드까지, 다른 에이전트에게 넘기기",
                   "src/axagent/pipelines/update.py, src/axagent/track/update.py, src/axagent/track/handoff.py, docs/발표_근거.md §20·§22",
                   [news, num, pick, agent, orch, rx, todo, card], ar, labels)


def d04() -> Diagram:
    r1, r2 = 40, 330
    ap = B("ap", 30, r1, 300, 130, "human", "승인 ②", ["회차와 갱신"])
    todo = B("todo", 390, r1, 300, 130, "code", "오늘 할 일", ["담당 역할, 기본 기한"])
    done = B("done", 750, r1, 300, 130, "human", "할 일 완료", ["한 줄 메모"])
    rec = B("rec", 1110, r1, 300, 130, "code", "실행 기록", ["현장 기록과 같은 곳"])
    meas = B("meas", 1110, r2, 300, 130, "code", "다음 회차 측정", ["실행함과 승인만"])
    case = B("case", 750, r2, 300, 130, "code", "우리 처방 결과", ["성공, 실패, 모름"])
    sp = B("sp", 390, r2, 300, 130, "code", "성공 가능성", ["회사 문서 사례와 함께"])
    rank = B("rank", 30, r2, 300, 130, "code", "다음 순위", ["효과 × 성공 가능성 ÷ 비용"])
    wide = B("wide", 390, 490, 330, 100, "code", "후보 범위 넓힘", ["한 원인에서 성공 2건"])
    ar = [A(ap.r(), todo.l()), A(todo.r(), done.l()), A(done.r(), rec.l()), A(rec.b(), meas.t()),
          A(meas.l(), case.r()), A(case.l(), sp.r()), A(sp.l(), rank.r()), A(rank.t(), ap.b()),
          A(case.b(), (case.cx, wide.cy), wide.r()), A(wide.l(), (rank.cx, wide.cy), rank.b())]
    return Diagram("04_순환과학습", "순환과 학습", "승인한 처방이 실행 기록과 측정을 거쳐 다음 처방의 성공 가능성과 후보로 돌아오는 길",
                   "src/axagent/track/loop.py, src/axagent/decide/prescribe.py(case_stats, candidate_set), docs/발표_근거.md §24·§26",
                   [ap, todo, done, rec, meas, case, sp, rank, wide], ar)


def d05() -> Diagram:
    upd = B("upd", 30, 40, 360, 130, "ai", "갱신 에이전트", ["회차 사이 새 소식"])
    orch = B("orch", 490, 40, 360, 130, "ai", "오케스트레이터", ["다시 조사"])
    rx = B("rx", 490, 290, 360, 130, "ai", "처방 고르기", ["처방 다시, 처방 확정"])
    rev = B("rev", 950, 290, 330, 130, "ai", "검토 모델", ["반려하면 다시"])
    ap = B("ap", 1350, 290, 284, 130, "human", "승인 ②", [])
    mkt = B("mkt", 950, 40, 330, 130, "ai", "시장 사례 조사", ["묶음마다 웹 검색"])
    brief = B("brief", 1350, 40, 284, 130, "ai", "방문 브리핑", ["질문과 제안"])
    plan = B("plan", 30, 470, 360, 120, "ai", "기획 연결", ["기획안을 액션으로"])
    acts = B("acts", 490, 470, 360, 120, "code", "액션 목록", ["다음 처방 후보"])
    ar = [A(upd.r(), orch.l()), A(upd.b(), (upd.cx, rx.cy), rx.l()), A(orch.b(), rx.t()), A(rx.r(), rev.l()),
          A(rev.r(), ap.l()), A(mkt.l(), orch.r()), A(mkt.r(), brief.l()), A(plan.r(), acts.l()), A(acts.t(), rx.b())]
    return Diagram("05_에이전트끼리넘기기", "에이전트끼리 넘기기", "갱신·오케스트레이터·처방·검토·기획 연결·시장 사례·방문 브리핑 사이에 넘기는 것",
                   "src/axagent/track/handoff.py, src/axagent/decide/planlink.py, src/axagent/cases/, src/axagent/brief/visit.py, docs/발표_근거.md §22",
                   [upd, orch, rx, rev, ap, mkt, brief, plan, acts], ar)


def d06() -> Diagram:
    r1, r2 = 40, 320
    cause = B("cause", 30, r1, 330, 150, "code", "원인과 고객 유형", ["처방 확정 거래처", "바로 처방 세그먼트"])
    cand = B("cand", 420, r1, 360, 150, "code", "후보 거르기", ["액션 목록, 회사 사례", "우리 처방 결과"])
    pick = B("pick", 840, r1, 300, 150, "ai", "AI 고르기", ["1~2개와 이유"])
    num = B("num", 1200, r1, 434, 150, "code", "숫자 계산", ["수량, 효과, 비용, 기한"])
    rank = B("rank", 1160, r2, 474, 150, "code", "순위와 한도", ["효과 × 성공 가능성 ÷ 비용", "넘치면 보류"])
    cardw = B("cardw", 820, r2, 280, 150, "ai", "카드 글", ["상황, 이유, 행동"])
    rev = B("rev", 480, r2, 280, 150, "ai", "검토 모델", ["반려하면 다시"])
    unit = B("unit", 30, r2, 390, 150, "code", "묶음과 안내문", ["고객 유형 × 액션"])
    ap = B("ap", 30, 520, 300, 80, "human", "승인 ②", [])
    todo = B("todo", 390, 520, 300, 80, "code", "할 일", [])
    ar = [A(cause.r(), cand.l()), A(cand.r(), pick.l()), A(pick.r(), num.l()), A(num.b(), (num.cx, r2)),
          A(rank.l(), cardw.r()), A(cardw.l(), rev.r()), A(rev.l(), unit.r()), A(unit.b(-45), (unit.cx - 45, 520)),
          A(ap.r(), todo.l()),
          A(rev.t(), (rev.cx, 250), (pick.cx, 250), pick.b())]
    labels = [Label(rev.cx + 16, 284, "반려", anchor="start")]
    return Diagram("06_액션플랜만들기", "액션플랜 만들기", "원인에서 할 일까지. 후보는 코드, 고르기는 AI, 숫자는 코드, 승인은 사람",
                   "src/axagent/decide/prescribe.py, src/axagent/decide/card.py, src/axagent/decide/review.py, src/axagent/decide/actionplan.py",
                   [cause, cand, pick, num, rank, cardw, rev, unit, ap, todo], ar, labels)


def d07() -> Diagram:
    rows = [("열 매핑", "열 이름 짝짓기 제안", "값 변환, 중복, 표 잇기"),
            ("원인 코딩", "원인 코드와 인용", "인용이 원문에 있는지"),
            ("다음 행동", "도구로 거래처 조사", "출처 두 곳 조건, 상한"),
            ("처방", "액션 1~2개, 카드 글", "수량, 효과, 비용, 한도"),
            ("검토", "다른 모델의 반려와 사유", "금지 표현, 없는 숫자")]
    boxes, labels = [], [Label(470 + 270, 34, "AI", bold=True, size=30), Label(1050 + 270, 34, "코드", bold=True, size=30)]
    for i, (st, ai, code) in enumerate(rows):
        y = 56 + i * 106
        labels.append(Label(40, y + 56, st, anchor="start", bold=True, size=32))
        boxes.append(B(f"a{i}", 470, y, 540, 92, "ai", ai))
        boxes.append(B(f"c{i}", 1050, y, 540, 92, "code", code))
    return Diagram("07_AI와코드의역할", "AI와 코드의 역할", "단계마다 AI가 판단하는 일과 코드가 계산·검사하는 일",
                   "docs/발표_근거.md §2, src/axagent/decide/, src/axagent/coding/cause.py", boxes, [], labels)


def d08() -> Diagram:
    call = B("call", 640, 210, 384, 150, "ai", "모델 호출", ["단계별 모델"])
    mask = B("mask", 30, 60, 470, 130, "code", "가림", ["이름, 상호, 주소, 번호"])
    cost = B("cost", 30, 220, 470, 130, "code", "비용 검사", ["호출·비용·턴 상한"])
    cache = B("cache", 30, 440, 470, 130, "code", "응답 캐시", ["같은 요청은 다시 안 부름"])
    q = B("q", 1164, 30, 470, 110, "code", "인용 검사", ["원문에 있는지"])
    n = B("n", 1164, 160, 470, 110, "code", "입력에 없는 숫자", [])
    ban = B("ban", 1164, 290, 470, 110, "code", "금지 표현", [])
    own = B("own", 1164, 420, 470, 110, "code", "근거 ID 주인", [])
    fb = B("fb", 560, 440, 260, 130, "code", "규칙 대체", ["실패하면"])
    rv = B("rv", 846, 440, 230, 130, "ai", "다른 모델 검토", [])
    tx = 1100
    ar = [A(mask.r(), (590, mask.cy), (590, call.cy - 50), call.l(-50)), A(cost.r(), call.l(cost.cy - call.cy)),
          A(cache.r(), (540, cache.cy), (540, call.cy + 50), call.l(50)),
          A(call.r(), (tx, call.cy), head=False), A((tx, q.cy), (tx, own.cy), head=False),
          A((tx, q.cy), q.l()), A((tx, n.cy), n.l()), A((tx, ban.cy), ban.l()), A((tx, own.cy), own.l()),
          A(call.b(-120), (call.cx - 120, fb.y)), A(call.b(80), (call.cx + 80, rv.y))]
    return Diagram("08_안전장치", "안전장치", "모델 호출 하나를 가운데 두고 나가기 전 검사와 돌아온 뒤 검사, 실패하면 규칙 대체",
                   "src/axagent/boundary/(masker, guard, quoting), src/axagent/llm/(budget, client), src/axagent/review/safeguards.py, docs/발표_근거.md §4",
                   [call, mask, cost, cache, q, n, ban, own, fb, rv], ar)


def d09() -> Diagram:
    r1, r2 = 40, 330
    f = B("f", 30, r1, 340, 170, "code", "파일 형식", ["엑셀, CSV, PDF", "DOCX, HWP, PPTX"])
    rd = B("rd", 430, r1, 320, 170, "code", "읽기", ["인코딩, 머리글", "시트, 표 찾기"])
    rule = B("rule", 810, r1, 340, 130, "code", "열 매핑 규칙", ["열 이름 동의어"])
    ai = B("ai", 810, 200, 340, 100, "ai", "모델 제안", [])
    tpl = B("tpl", 1210, r1, 424, 130, "code", "매핑 틀", ["같은 열 구성이면 자동"])
    hm = B("hm", 1210, 200, 424, 100, "human", "데이터 담당자 확인", [])
    std = B("std", 1210, r2 + 50, 424, 150, "code", "표준 표", ["응답, 주문, 기기, 고객", "영업 메모, 수신 동의"])
    voc = B("voc", 810, r2 + 50, 340, 150, "code", "가림 사전", ["이름, 상호, 주소"])
    mode = B("mode", 380, r2 + 50, 370, 150, "code", "데이터 모드", ["고객 유형별 판정"])
    hm2 = B("hm2", 30, r2 + 50, 290, 150, "human", "모드 확인", [])
    ar = [A(f.r(), rd.l()), A(rd.r(-20), rule.l()), A(rule.r(), tpl.l()), A(rule.b(), ai.t()), A(ai.r(), hm.l()),
          A(hm.b(), std.t()), A(std.l(), voc.r()), A(voc.l(), mode.r()), A(mode.l(), hm2.r())]
    return Diagram("09_자료가표준표가되기까지", "자료가 표준 표가 되기까지", "여러 형식의 파일이 읽기, 열 매핑, 사람 확인을 거쳐 표준 표와 데이터 모드가 되는 길",
                   "src/axagent/ingest/(readers, mapping, standard, profile), src/axagent/track/templates.py, docs/발표_근거.md §1",
                   [f, rd, rule, ai, tpl, hm, std, voc, mode, hm2], ar)


def d10() -> Diagram:
    r1, r2 = 40, 330
    plan = B("plan", 30, r1, 330, 150, "code", "기획안", ["사람이 쓴 제목과 본문"])
    mask = B("mask", 420, r1, 300, 150, "code", "가림", ["기준 실행 가림 사전"])
    agent = B("agent", 780, r1, 410, 150, "ai", "기획 연결 에이전트", ["맞는 원인과 거래처 묶음"])
    tools = B("tools", 1250, r1, 384, 230, "code", "도구 4개", ["액션 목록 보기", "원인별 거래처 보기", "업종 보기", "사례 검색"])
    chk = B("chk", 780, r2, 410, 150, "code", "코드 검사", ["효과와 성공 가능성은 코드", "원문에 있는 숫자만"])
    ap = B("ap", 420, r2, 300, 150, "human", "승인", ["영업 팀장"])
    acts = B("acts", 30, r2, 330, 150, "code", "액션 목록", ["회사 추가 액션 파일"])
    nxt = B("nxt", 30, 520, 330, 80, "code", "다음 처방 후보", [])
    ar = [A(plan.r(), mask.l()), A(mask.r(), agent.l()), A(agent.r(-30), (tools.x, agent.cy - 30)),
          A((tools.x, agent.cy + 30), agent.r(30)), A(agent.b(), chk.t()), A(chk.l(), ap.r()), A(ap.l(), acts.r()),
          A(acts.b(), nxt.t())]
    return Diagram("10_기획안연결", "기획안 연결", "사람이 쓴 기획안에 맞는 원인과 거래처를 붙여 액션 목록과 다음 처방 후보로",
                   "src/axagent/decide/planlink.py, src/axagent/pipelines/plan.py, docs/발표_근거.md §20",
                   [plan, mask, agent, tools, chk, ap, acts, nxt], ar)


def d11() -> Diagram:
    r1, r2, w = 40, 300, 344
    xs = (30, 450, 870, 1290)
    find = B("find", xs[0], r1, w, 140, "code", "스스로 회복 찾기", ["하락 뒤 처방 없이 회복"])
    filt = B("filt", xs[1], r1, w, 140, "code", "업종 흐름 거르기", ["업종 흐름 뺀 회복 10% 이상"])
    ask = B("ask", xs[2], r1, w, 140, "human", "설문 문항 2개", ["승인 ①에서 빼거나 고침"])
    read = B("read", xs[3], r1, w, 140, "ai", "회복 방법 코드", ["자유응답 인용 검사"])
    ev = B("ev", xs[3], r2, w, 140, "code", "고객 노하우 근거", ["같은 원인 2곳 이상"])
    cand = B("cand", xs[2], r2, w, 140, "code", "액션 후보", ["같은 방법 3건 이상"])
    ap = B("ap", xs[1], r2, w, 140, "human", "영업 팀장 승인", ["액션 목록에 추가"])
    acts = B("acts", xs[0], r2, w, 140, "code", "액션 목록", ["다음 처방 후보"])
    show = B("show", xs[2] - 40, 490, w + 80, 110, "code", "보이는 곳", ["돌파구, 방문 브리핑, 사례 보기"])
    ar = [A(find.r(), filt.l()), A(filt.r(), ask.l()), A(ask.r(), read.l()), A(read.b(), ev.t()), A(ev.l(), cand.r()),
          A(cand.l(), ap.r()), A(ap.l(), acts.r()), A(ev.b(), (ev.cx, show.cy), show.r())]
    return Diagram("11_고객노하우", "고객 노하우", "처방 없이 스스로 회복한 거래처의 방법을 설문으로 묻고 다음 처방의 근거와 액션 후보로",
                   "src/axagent/cases/knowhow.py, src/axagent/pipelines/survey.py(questionnaire, breakthrough), "
                   "src/axagent/pipelines/plan.py, docs/발표_근거.md §28",
                   [find, filt, ask, read, ev, cand, ap, acts, show], ar)


DIAGRAMS = [d01, d02, d03, d04, d05, d06, d07, d08, d09, d10, d11]

# --------------------------------------------------------------------------- 그리기


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def font_face(chars: str) -> str:
    """쓰인 글자만 뽑은 Pretendard woff2(base64)."""
    from fontTools import subset
    from fontTools.ttLib import TTFont

    f = TTFont(str(FONT))
    opt = subset.Options()
    opt.flavor = "woff2"
    opt.layout_features = ["*"]
    sub = subset.Subsetter(opt)
    sub.populate(text=chars + " 0123456789")
    sub.subset(f)
    buf = io.BytesIO()
    f.flavor = "woff2"
    f.save(buf)
    b64 = base64.b64encode(buf.getvalue()).decode()
    return f"@font-face{{font-family:'DiagramKR';src:url(data:font/woff2;base64,{b64}) format('woff2');font-weight:100 900;}}"


LEGEND = [("AI", INK, WHITE), ("사람", RED, WHITE), ("코드", GRAY, INK)]


def svg(d: Diagram) -> str:
    chars = "".join(b.title + "".join(b.lines) for b in d.boxes) + "".join(l.text for l in d.labels) + \
        "".join(n for n, _, _ in LEGEND) + "검정빨강회색 ·"
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
           f"<style>{font_face(chars)} text{{font-family:'DiagramKR',sans-serif;}}</style>",
           f'<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="4.2" markerHeight="4.2" orient="auto-start-reverse">'
           f'<path d="M0,0 L10,5 L0,10 z" fill="{INK}"/></marker></defs>',
           f'<rect width="{W}" height="{H}" fill="{BG}"/>']
    for b in d.boxes:                                   # 틀 상자를 먼저(안쪽 상자가 위에 그려지게)
        if b.kind != "frame":
            continue
        out.append(f'<g class="box frame" data-id="{b.id}"><rect class="r" x="{b.x}" y="{b.y}" width="{b.w}" height="{b.h}" rx="6" '
                   f'fill="none" stroke="{INK}" stroke-width="{STROKE}"/>')
        inner = [o for o in d.boxes if o is not b and o.x >= b.x and o.y >= b.y and o.x + o.w <= b.x + b.w and o.y + o.h <= b.y + b.h]
        ty = (max(o.y + o.h for o in inner) if inner else b.y) + 52           # 안쪽 상자 아래에 틀 제목과 글
        out.append(f'<text class="t" x="{b.x + 30}" y="{ty}" font-size="{TITLE}" font-weight="700" fill="{INK}">{esc(b.title)}</text>')
        for k, line in enumerate(b.lines):
            out.append(f'<text class="t" x="{b.x + 30}" y="{ty + 46 + k * 38}" font-size="{SUB}" fill="{INK}">{esc(line)}</text>')
        out.append("</g>")
    for a in d.arrows:
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in a.pts)
        mk = ' marker-end="url(#ah)"' if a.head else ""
        out.append(f'<polyline class="ln" points="{pts}" fill="none" stroke="{INK}" stroke-width="{STROKE}" stroke-linejoin="round"{mk}/>')
    for b in d.boxes:
        if b.kind == "frame":
            continue
        fill, color = {"ai": (INK, WHITE), "human": (RED, WHITE), "code": (GRAY, INK)}[b.kind]
        n = len(b.lines)
        block = TITLE + n * (SUB + 10)
        top = b.y + (b.h - block) / 2 + TITLE * 0.85
        out.append(f'<g class="box" data-id="{b.id}"><rect class="r" x="{b.x}" y="{b.y}" width="{b.w}" height="{b.h}" rx="6" fill="{fill}"/>')
        out.append(f'<text class="t" x="{b.cx}" y="{top:.1f}" text-anchor="middle" font-size="{TITLE}" font-weight="700" fill="{color}">{esc(b.title)}</text>')
        for k, line in enumerate(b.lines):
            out.append(f'<text class="t" x="{b.cx}" y="{top + 12 + (k + 1) * (SUB + 10):.1f}" text-anchor="middle" font-size="{SUB}" fill="{color}">{esc(line)}</text>')
        out.append("</g>")
    for lb in d.labels:
        out.append(f'<text class="t free" x="{lb.x}" y="{lb.y}" text-anchor="{lb.anchor}" font-size="{lb.size}" '
                   f'font-weight="{700 if lb.bold else 400}" fill="{INK}">{esc(lb.text)}</text>')
    # 범례(오른쪽 아래)
    x = W - 30
    items = []
    for name, fill, color in reversed(LEGEND):
        tw = 26 * len(name) + 8
        x -= tw
        items.append(f'<text class="t legend" x="{x}" y="{H - 22}" font-size="26" fill="{INK}">{name}</text>')
        x -= 34
        items.append(f'<rect x="{x}" y="{H - 44}" width="26" height="26" rx="4" fill="{fill}" stroke="{INK}" stroke-width="1"/>')
        x -= 22
    out += items
    out.append("</svg>")
    return "\n".join(out)


def html(d: Diagram, s: str) -> str:
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>{esc(d.title)}</title>'
            f'<style>html,body{{margin:0;background:{BG};}}</style></head><body>{s}</body></html>')


CHECK_JS = r"""
() => {
  const out = {overflow: [], textOverlap: [], lineCross: [], small: [], boxes: 0};
  const pad = 6;
  const boxes = [...document.querySelectorAll('g.box')];
  out.boxes = boxes.length;
  const texts = [...document.querySelectorAll('text.t')].map(t => ({t, b: t.getBBox(), s: +t.getAttribute('font-size'), txt: t.textContent,
      box: t.closest('g.box')}));
  for (const x of texts) {
    if (x.s < 26) out.small.push(x.txt);
    if (x.box && !x.box.classList.contains('frame')) {
      const r = x.box.querySelector('rect.r').getBBox();
      if (x.b.x < r.x + pad || x.b.y < r.y + 2 || x.b.x + x.b.width > r.x + r.width - pad || x.b.y + x.b.height > r.y + r.height - 2)
        out.overflow.push(x.txt);
    }
    if (x.box && x.box.classList.contains('frame')) {
      const r = x.box.querySelector('rect.r').getBBox();
      if (x.b.x + x.b.width > r.x + r.width - pad || x.b.y + x.b.height > r.y + r.height - 4) out.overflow.push(x.txt);
    }
  }
  for (let i = 0; i < texts.length; i++) for (let j = i + 1; j < texts.length; j++) {
    const a = texts[i].b, b = texts[j].b;
    if (a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height)
      out.textOverlap.push(texts[i].txt + ' / ' + texts[j].txt);
  }
  // 글과 다른 상자(틀 제외)가 겹치는지
  for (const x of texts) for (const g of boxes) {
    if (g === x.box || g.classList.contains('frame')) continue;
    const r = g.querySelector('rect.r').getBBox(), a = x.b;
    if (a.x < r.x + r.width && r.x < a.x + a.width && a.y < r.y + r.height && r.y < a.y + a.height)
      out.textOverlap.push(x.txt + ' / 상자 ' + g.dataset.id);
  }
  const segs = [];
  for (const p of document.querySelectorAll('polyline.ln')) {
    const pts = p.getAttribute('points').trim().split(/\s+/).map(s => s.split(',').map(Number));
    for (let k = 0; k + 1 < pts.length; k++) segs.push([pts[k], pts[k + 1]]);
  }
  const hit = (s, r) => {   // 선분과 사각형(글 상자, 선 굵기 반만큼 넓힘)
    const [[x1, y1], [x2, y2]] = s, m = 3;
    const R = {x: r.x - m, y: r.y - m, w: r.width + 2 * m, h: r.height + 2 * m};
    for (let t = 0; t <= 1; t += 0.01) { const x = x1 + (x2 - x1) * t, y = y1 + (y2 - y1) * t;
      if (x >= R.x && x <= R.x + R.w && y >= R.y && y <= R.y + R.h) return true; }
    return false;
  };
  for (const x of texts) for (const s of segs) if (hit(s, x.b)) { out.lineCross.push(x.txt); break; }
  // 선이 상자를 가로지르는지(끝점이 붙는 상자 테두리는 허용: 상자를 2px 안으로 줄여 셈)
  out.lineThroughBox = [];
  for (const g of boxes) { if (g.classList.contains('frame')) continue;
    const r0 = g.querySelector('rect.r').getBBox(), r = {x: r0.x + 8, y: r0.y + 8, width: r0.width - 16, height: r0.height - 16};
    for (const s of segs) if (hit(s, r)) { out.lineThroughBox.push(g.dataset.id); break; } }
  return out;
}
"""

BAD = [(r"[:：]", "콜론"), ("→", "화살표 문자"), (r"지만|있어도|하는 것은", "문장형 연결"), (r"한다$|합니다$|했다$", "서술형 끝맺음")]


def text_rules(d: Diagram) -> list[str]:
    out = []
    for t in [b.title for b in d.boxes] + [l for b in d.boxes for l in b.lines] + [l.text for l in d.labels]:
        for pat, why in BAD:
            if re.search(pat, t):
                out.append(f"{why}: {t}")
    if len([b for b in d.boxes]) > 12:
        out.append(f"상자 {len(d.boxes)}개(12개 넘음)")
    return out


def build(names: list[str] | None = None) -> list[dict]:
    from playwright.sync_api import sync_playwright

    OUT.mkdir(parents=True, exist_ok=True)
    report = []
    with sync_playwright() as p:
        br = p.chromium.launch(channel="chrome")
        page = br.new_page(viewport={"width": W, "height": H}, device_scale_factor=2)
        for fn in DIAGRAMS:
            d = fn()
            if names and not any(d.name.startswith(n) for n in names):
                continue
            s = svg(d)
            (OUT / f"{d.name}.svg").write_text(s, encoding="utf-8")
            h = html(d, s)
            (OUT / f"{d.name}.html").write_text(h, encoding="utf-8")
            page.set_content(h)
            page.evaluate("document.fonts.ready")
            page.wait_for_timeout(300)
            chk = page.evaluate(CHECK_JS)
            chk["rules"] = text_rules(d)
            page.screenshot(path=str(OUT / f"{d.name}.png"), clip={"x": 0, "y": 0, "width": W, "height": H})
            ok = not (chk["overflow"] or chk["textOverlap"] or chk["lineCross"] or chk["small"] or chk["rules"] or chk["lineThroughBox"])
            report.append({"name": d.name, "title": d.title, "shows": d.shows, "basis": d.basis, "boxes": chk["boxes"], "ok": ok,
                           **{k: chk[k] for k in ("overflow", "textOverlap", "lineCross", "small", "rules", "lineThroughBox") if chk[k]}})
        br.close()
    return report


def write_index(report: list[dict]) -> None:
    lines = ["# 다이어그램 목록 (11/23 35부, 11은 36부, 02·04·08은 11/24 37부에 고침)", "",
             "그림마다 같은 이름으로 HTML 원본, SVG, PNG(2배, 3328×1280). 그리는 스크립트는 저장소 scripts/diagrams/make.py. "
             "색은 검정 AI, 빨강 사람 결정, 회색 코드와 결과물. 글꼴은 저장소의 Pretendard(이 컴퓨터에 Noto Sans KR이 없어 대신, SVG 안에 쓰인 글자만 넣음).", "",
             "| 파일 | 제목 | 보여 주는 것 | 근거 파일 | 점검 |", "|---|---|---|---|---|"]
    for r in report:
        lines.append(f"| {r['name']} | {r['title']} | {r['shows']} | {r['basis']} | {'통과' if r['ok'] else '실패'} (상자 {r['boxes']}개) |")
    lines += ["", "점검: 글이 자기 상자 밖으로 넘침, 글끼리·글과 다른 상자 겹침, 선이 글이나 상자를 지남, 26px보다 작은 글, 상자 12개 넘음, "
              "글 규칙(콜론, 화살표 문자, 문장형 연결, 서술형 끝맺음)을 브라우저에서 글 상자 경계로 셈(scripts/diagrams/make.py)."]
    (OUT / "목록.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    names = sys.argv[1:] or None
    rep = build(names)
    if not names:
        write_index(rep)
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0 if all(r["ok"] for r in rep) else 1


if __name__ == "__main__":
    raise SystemExit(main())
