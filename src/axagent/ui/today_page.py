"""오늘 할 일 (U2, 11/21부터 '더 보기' 메뉴. 첫 화면은 홈). 역할을 고르면 그 역할의 승인 대기와 확인 필요 건수를 먼저 보이고, 건마다 해당 화면으로 간다."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from axagent.review.roles import ROLES
from axagent.ui import data, nav, shell

ALL = "전체 보기"
PAGE_NAMES = {"inbox": "승인함", "progress": "회차 진행판", "interview": "인터뷰", "field": "현장 응답"}


def render() -> None:
    store = data.open_store()
    role = st.session_state.get("user_role", ALL)
    who = st.session_state.get("user_name") or "담당자"
    run_id = shell.header(store, "오늘 할 일")
    st.caption(f"{who} · {role}. 결정은 사람이 합니다. 에이전트가 만든 할 일, 승인할 일, 확인할 일을 모았습니다.")
    if msg := st.session_state.pop("flash", None):
        st.success(msg)
    if run_id:                                   # 31부: 새 소식과 갱신 에이전트
        from axagent.ui import news_ui

        news_ui.live_box(store, run_id)          # 37부: 요청 시 실제 실행(복사본에서만 보임)
        with st.container(border=True):
            news_ui.check_button(store, run_id, key="today_check")
            news_ui.todos_section(store, None, None if role == ALL else role, rx_base=run_id)
            news_ui.alerts_list(store, run_id)
        news_ui.news_form(store, run_id, key="today_news")
    t = data.today_items(store, None if role == ALL else role)
    appr, checks = t["approvals"], t["checks"]
    urgent = [c for c in checks if c["종류"] == "담당자에게 넘긴 인터뷰"]
    c1, c2, c3 = st.columns(3)
    c1.metric("승인 대기", f"{len(appr)}건")
    c2.metric("확인 필요", f"{sum(a['needs_check'] for a in appr) + len(checks)}건")
    c3.metric("넘긴 인터뷰 (운영 중단 고민)", f"{len(urgent)}건")
    for c in urgent:
        st.error(f"바로 연락할 거래처: {data.revealer(store, c['실행']).customer(c['대상'])} · {c['내용']} ({data.run_label(c['실행'])})")
    if role == ALL and t["by_role"]:
        st.markdown("**역할별**")
        cols = st.columns(len(ROLES))
        for col, r in zip(cols, ROLES):
            n = t["by_role"].get(r, {"승인": 0, "확인 필요": 0})
            col.metric(r, f"승인 {n['승인']}건")
            col.caption(f"확인 필요 {n['확인 필요']}건")

    st.subheader("승인할 일")
    if not appr:
        st.info("승인을 기다리는 일이 없습니다.")
    for a in appr:
        with st.container(border=True):
            st.markdown(f"**{a['title']}** · {a['approver']} · {a['waited']}"
                        + (f" · 확인 필요 {a['needs_check']}건" if a["needs_check"] else ""))
            st.caption(data.run_label(a["run_id"]))
            if st.button("승인함에서 열기", key=f"home_open:{a['approval_id']}"):
                st.session_state["inbox_choice"] = a["approval_id"]
                if "inbox" in nav.PAGES:
                    st.switch_page(nav.PAGES["inbox"])
    st.subheader("확인할 일")
    if not checks:
        st.info("확인이 필요한 일이 없습니다.")
    else:
        rvs = {}
        rows = []
        for c in checks:
            rv = rvs.setdefault(c["실행"], data.revealer(store, c["실행"]))
            rows.append({**c, "대상": rv.customer(c["대상"]) if c["대상"].count("-") == 1 and " " not in c["대상"]
                         else c["대상"], "화면": PAGE_NAMES.get(c["화면"], c["화면"])})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        for key in sorted({c["화면"] for c in checks}):
            nav.link(key, f"{PAGE_NAMES.get(key, key)}으로 가기")
