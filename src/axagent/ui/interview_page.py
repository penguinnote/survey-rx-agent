"""인터뷰 (M17). 담당자 화면(이 컴퓨터에서만)에서 대화 기록, 뽑힌 원인과 인용, 담당자에게 넘긴 대화를 확인하고,
대화 화면 주소와 QR, 시연 대화(우리가 사업자 역할, 근거에서 뺌)를 연다. 대화 화면은 `axagent respond`가 연다."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from axagent.decide import interview as iv
from axagent.ui import data, qr, shell

DEFAULT_BASE = "http://127.0.0.1:8502"


def _url(base: str, run_id: str, key: str, replay: bool = False) -> str:
    from urllib.parse import urlencode

    q = {"r": run_id, "i": key} | ({"replay": "1"} if replay else {})
    return f"{base.rstrip('/')}/?{urlencode(q)}"


def render() -> None:
    store = data.open_store()
    rid = shell.header(store, "인터뷰", screen="interview")
    st.caption("오케스트레이터가 '인터뷰'나 '담당자 연락'을 고른 거래처와 짧은 대화를 합니다. 질문은 최대 6개, 운영 중단 고민(C16)은 "
               "바로 담당자에게 넘깁니다. 원인 코드와 사장 답 속 인용은 코드가 확인한 것만 근거가 됩니다.")
    if not rid or not store.get(rid, "orchestrator_decisions"):
        st.info("오케스트레이터 결정까지 간 실행이 없습니다." if not rid else
                "이 실행은 아직 오케스트레이터 결정까지 가지 않았습니다. 위에서 다른 실행을 고르세요.")
        return
    rv = data.revealer(store, rid)
    base = st.text_input("대화 화면 주소 앞부분", value=st.session_state.get("field_base", DEFAULT_BASE), key="field_base")
    sessions = iv.load_sessions(store, rid)
    accounts = [d for d in store.get(rid, "orchestrator_decisions") or [] if d.get("kind") == "거래처"]

    with st.expander("시연 인터뷰 열기 (우리가 사업자 역할, 근거와 평가에서 뺌)", expanded=not sessions):
        if accounts:
            pick = st.selectbox("거래처", accounts, format_func=lambda d: f"{rv.customer(d['target'], d.get('customer_type'))}"
                                f" · {d.get('action') or d.get('status')}", key="iv_demo_pick")
            if st.button("시연 대화 만들기", key="iv_demo_make"):
                s = iv.new_session(rid, pick, route=iv.LINK_ROUTE, demo=True)
                iv.save_session(store, s, by=f"ui:{st.session_state.get('user_name') or '담당자'}")
                st.session_state["flash_iv"] = f"시연 대화를 만들었습니다: {s.sid}"
                st.rerun()
    if msg := st.session_state.pop("flash_iv", None):
        st.success(msg)
    if not sessions:
        st.info("아직 대화가 없습니다.")
        return
    lat = iv.latency(sessions)
    st.caption(f"대화 {len(sessions)}건 · 인터뷰어 턴 {lat['turns']}번 · 응답 평균 {lat['mean']}초, 가장 긴 {lat['max']}초")
    for s in [x for x in sessions if x.urgent]:
        st.error(f"담당자에게 넘김: {rv.customer(s.account, s.customer_type)} · {s.urgent['code']} '{s.urgent['quote']}' · "
                 f"대화 요약: {s.urgent['summary']}")
    st.dataframe(pd.DataFrame([{
        "대화": s.sid, "거래처": rv.customer(s.account, s.customer_type), "경로": s.route, "시연": "예" if s.demo else "",
        "상태": s.status, "질문 수": s.questions,
        "원인": ", ".join(f"{c['code']} '{c['quote']}'" for c in s.causes), "모델 호출": s.calls} for s in sessions]),
        hide_index=True, width="stretch")
    for s in sessions:
        with st.expander(f"{rv.customer(s.account, s.customer_type)} · {s.route} · {s.status} · 질문 {s.questions}개"
                         + (" · 시연" if s.demo else "")):
            c1, c2 = st.columns([1, 2])
            u = _url(base, rid, s.key)
            c1.image(qr.png(u, scale=4), width=170, caption="대화 화면 QR")
            c2.code(u, language=None)
            c2.caption("실시간이 막히면 재생: " + _url(base, rid, s.key, replay=True))
            c2.caption(f"가설: {', '.join(s.hypothesis.get('cause_codes') or []) or '없음'} · "
                       f"{rv.text(s.hypothesis.get('reason') or '')}")
            for t in s.turns:
                with st.chat_message("assistant" if t.role == iv.INTERVIEWER else "user"):
                    st.write(rv.text(t.text))
                    if t.role == iv.INTERVIEWER and (t.first_hits or t.fallback or t.handoff or t.seconds):
                        st.caption(" · ".join(x for x in (
                            f"{t.seconds}초" if t.seconds else "",
                            ("첫 초안 걸림: " + "; ".join(t.first_hits)) if t.first_hits else "",
                            "안전한 질문으로 바꿈" if t.fallback else "", "넘기는 답 붙임" if t.handoff else "") if x))
            if s.rejected_quotes:
                st.caption("근거로 받지 않은 인용: " + "; ".join(f"{x['code']} '{x['quote']}' ({x['why']})"
                                                       for x in s.rejected_quotes))
