"""담당자 화면 진입점. `axagent ui`로 연다 (127.0.0.1에서만, 사용 통계 전송 끔).

위쪽 메뉴(사이드바 없음): '조사' 묶음(본선 조사 모드 화면 여섯), '확장'(34부 현업 중심 거래처 화면: 홈, 오늘 할 일, 승인함,
분야, 돌파구, 변화, 사업 효과, 기대와 실제), '더 보기'에 회차 진행판, 성과판, 현장 응답, 인터뷰, 고객 상세, 근거 따라가기, 실행 재생.
화면 테마는 .streamlit/config.toml(색, 글꼴)과 theme.py(카드 CSS, 그래프 테마)가 정한다.
"""

import streamlit as st

from axagent.ui import (board, breakthrough_page, changes_page, customer, evidence_page, field_page, home, impact_page,
                        inbox, interview_page, nav, progress, replay_page, results_page, sector_page, shell, study_pages, theme,
                        today_page)
from axagent.ui.data import open_store

st.set_page_config(page_title="설문 처방 에이전트", layout="wide", initial_sidebar_state="collapsed")
theme.inject_css()
st.markdown(__import__("axagent.ui.study_dash", fromlist=["CSS"]).CSS, unsafe_allow_html=True)   # C-추가23: 앱 전체 어두운 바탕
st.markdown(__import__("axagent.ui.study_dash", fromlist=["BACKDROP"]).BACKDROP, unsafe_allow_html=True)   # C-추가26 D장: 바탕, 위쪽 빛, 회로선
st.logo(str(__import__("pathlib").Path(__file__).with_name("static") / "lotte_logo.png"), size="large")   # D장: 왼쪽 위 롯데 로고 32px


def _waiting() -> int:
    """승인함 메뉴 옆 숫자: 지금 역할 몫의 승인 대기 건수(전체 보기면 모두)."""
    try:
        r = shell.role()
        return sum(1 for a in open_store().pending_approvals()
                   if r == shell.ALL_ROLES or not a.get("approver") or a["approver"] == r)
    except Exception:
        return 0


n = _waiting()


def _todos() -> int:
    """위 메뉴 '오늘 할 일' 옆 건수(34부): 고른 실행과 그 갱신의 끝나지 않은 할 일 전체(에이전트 할 일과 승인 처방 할 일).
    끝난 다른 실행은 세지 않는다."""
    try:
        from axagent.track.loop import rx_todos
        from axagent.track.update import all_todos

        store = open_store()
        run = shell.current_run(store)
        if not run:
            return 0
        return sum(1 for t in all_todos(store, run) + rx_todos(store, run) if t["status"] != "완료")
    except Exception:
        return 0


t_n = _todos()
pages = {
    "home": st.Page(home.render, title="홈", url_path="home"),
    "inbox": st.Page(inbox.render, title=f"승인함 {n}" if n else "승인함", url_path="inbox"),
    "progress": st.Page(progress.render, title="회차 진행판", url_path="progress"),
    "impact": st.Page(impact_page.render, title="사업 효과", url_path="impact"),
    "sectors": st.Page(sector_page.render, title="분야", url_path="sectors"),
    "breakthrough": st.Page(breakthrough_page.render, title="돌파구", url_path="breakthrough"),
    "results": st.Page(results_page.render, title="기대와 실제", url_path="results"),
    "board": st.Page(board.render, title="성과판", url_path="board"),
    "changes": st.Page(changes_page.render, title="변화", url_path="changes"),
    "today": st.Page(today_page.render, title=f"오늘 할 일 {t_n}" if t_n else "오늘 할 일", url_path="today"),
    "field": st.Page(field_page.render, title="현장 응답", url_path="field"),
    "interview": st.Page(interview_page.render, title="인터뷰", url_path="interview"),
    "customer": st.Page(customer.render, title="고객 상세", url_path="customer"),
    "evidence": st.Page(evidence_page.render, title="근거 따라가기", url_path="evidence"),
    "replay": st.Page(replay_page.render, title="실행 재생", url_path="replay"),
    "decisions": st.Page(study_pages.decisions_page, title="결정 기록", url_path="decisions"),
    "feedback": st.Page(__import__("axagent.ui.study_feedback", fromlist=["render"]).render, title="주관식 묶기 시험", url_path="feedback-test"),
}
HIDDEN = ("sectors", "breakthrough", "changes", "results")   # C-추가31 1-2: 시연 DB에서 내용이 없는 화면은 메뉴에서 숨김(코드는 그대로)
MAIN = ("home", "today", "inbox", "impact", "feedback")   # 34부: 현업 중심. 진행판·성과판은 더 보기
study = {   # 본선 지시문 C: 조사 모드 화면 여섯
    # C-추가6: 앱을 열면 ① 조사 설정이 처음 뜸(기존 홈은 '확장' 묶음). 메뉴 이름 옆에 발표 덱의 네 단계(묻기, 읽기, 다듬기, 판정하기)
    "study_home": st.Page(__import__("axagent.ui.study_home", fromlist=["page"]).page, title="홈", url_path="study-home", default=True),   # C-추가25 H-1
    "study_setup": st.Page(study_pages.setup, title="① 조사 설정 · 묻기", url_path="study-setup"),
    "study_draft": st.Page(study_pages.draft, title="② 설문 초안 · 묻기", url_path="study-draft"),
    "study_responses": st.Page(study_pages.responses, title="③ 고객 응답 · 묻기", url_path="study-responses"),
    "study_report": st.Page(study_pages.report_page, title="④ 주간 보고서 · 읽기", url_path="study-report"),
    "study_plans": st.Page(study_pages.plans_page, title="⑤ 실행안 · 다듬기", url_path="study-plans"),
    "study_kpi": st.Page(study_pages.kpi_page, title="⑥ 실행 후 지표 · 판정하기", url_path="study-kpi"),
    "study_inbox": st.Page(__import__("axagent.ui.study_inbox", fromlist=["page"]).page, title="응답함", url_path="study-inbox"),
}
__import__("axagent.ui.study_inbox", fromlist=["badge"]).badge()   # C-추가25 R-1: 상단 메뉴 줄 오른쪽 끝 응답함 배지(5초마다 부분 갱신)
nav.PAGES.update(pages)
nav.PAGES.update(study)
st.navigation({"조사": list(study.values()), "확장": [pages[k] for k in MAIN],
               "더 보기": [p for k, p in pages.items() if k not in MAIN and k not in HIDDEN]}, position="top").run()
