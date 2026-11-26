"""⑤ 내 아이디어 넣기 화면 (C-추가 A-14). 입력칸 하나와 '정리하기', 정리 결과, 계산, 피드백 카드, 디테일 답과 다음 버전."""

from __future__ import annotations

import time

import streamlit as st

from axagent.study import idea as I
from axagent.study import plans as P
from axagent.study.stats import pp
from axagent.ui import theme
from axagent.ui import study_common as U

STATE = {"근거 있음": "확인", "엇갈림": "판단 보류", "없음": "없음"}
FIELD_KO = {"target": "타깃", "message": "메시지", "channels": "채널", "participation": "참여 방식", "scale": "예산 규모", "schedule": "희망 일정"}


def _inspire(s, sid: str, d: dict, plans: list[dict], llm) -> None:
    """AI 실행안 후보마다 한 줄 추천(영감용, 숫자 없음, 고객 답 인용 하나)."""
    from axagent.study import ai

    top = P.sort_plans([p for p in plans if p.get("origin") == "AI 안"], "근거 강도")[:3]
    try:
        lines = ai.inspire_lines(llm, top, d["m"], sid)
    except Exception:  # noqa: BLE001
        lines = {}
    if lines:
        with st.expander("AI 실행안 후보 한 줄(영감용)"):
            for p in top:
                x = lines.get(p["pid"])
                if x:
                    U.html(f"<div style='font-size:.82rem'><b>{theme.esc(p['pid'])}</b> {theme.esc(x['text'])} "
                               f"<span style='color:#6F757D'>“{theme.esc(theme.clip(x['quote'], 50))}” {theme.esc(x['quote_id'])}</span> "
                               f"{U.ai_tag(x)}</div>")


def render(s, sid: str, d: dict, role: str) -> None:
    m, cfg = d["m"], d["cfg"]
    plans = U.plan_state(s, sid, d, role)["plans"]
    llm = U.study_llm()
    hist = [h["data"] for h in s.history(sid, "idea")]
    if st.session_state.pop("idea_fill", None):
        st.session_state["idea_text"] = I.MENTOR_EXAMPLE
    text = st.text_input("아이디어 한두 문장", value=hist[-1]["text"] if hist else "", placeholder=I.EXAMPLE, key="idea_text")
    c1, c2, c3 = st.columns([1, 1.4, 3])
    if c1.button("정리하기", type="primary", key="idea_go") and text.strip():
        I.step(s, sid, text.strip(), m, cfg, plans, llm=llm, role=role, by=st.session_state.get("hdr_user") or "담당자")
        st.rerun()
    if c2.button("예시 아이디어 넣기", key="idea_example", help="예시 아이디어"):
        st.session_state["idea_fill"] = True
        st.rerun()
    c3.caption("AI는 숫자를 만들지 않음. 아이디어에 없는 칸은 정해지지 않음으로 둠. 모델이 실패하면 열쇠말로 맞추고 코드 피드백만")
    _inspire(s, sid, d, plans, llm)
    if not hist:
        return
    r = hist[-1]
    f, p = r["fields"], r["plan"]
    with theme.card("idea-parsed", border=True):
        st.subheader(f"정리 결과 · 버전 {r['version']}", anchor=False)
        U.html(U.tags("담당자 안") + U.ai_tag({"author": "AI 작성", "model": r["method"].split("·", 1)[-1].strip()})
                   if r["method"].startswith("AI") else U.tags("담당자 안", "규칙 문장") + f" {theme.esc(r['method'])}")
        rows = [("타깃", f["target"].replace("|", " × ")), ("메시지", f["message"]), ("채널", ", ".join(f["channels"])),
                ("참여 방식", f["participation"]), ("예산 규모", f["scale"] or ("중(계산 기준)" if not f["scale"] else "")),
                ("희망 일정", f["schedule"])]
        U.html("".join(f"<div style='font-size:.85rem'><b>{theme.esc(k)}</b> {theme.esc(v) if v else U.tag(I.UNSET, '없음')}</div>"
                           for k, v in rows))
        if f["outside"]:
            st.warning("목록 밖 요소 · " + ", ".join(f["outside"]) + " · 가정값 표에 단가를 넣어 주세요")
        if r.get("loop_seconds") is not None:
            theme.metric(st, "피드백 한 바퀴", f"{r['loop_seconds']:.0f}초", None, help="앞 버전이 나온 때부터 이 버전이 나올 때까지")
        if r.get("changed") is not None:
            dl = r.get("delta") or {}
            st.caption(f"앞 버전에서 바뀐 칸 {', '.join(FIELD_KO.get(x, x) for x in r['changed']) or '없음'} · 근거 점수 {dl.get('evidence_score', 0):+d} · "
                       f"비용 {U.money(dl.get('cost'))} · 위험 {dl.get('risks', 0):+d}개 · 걸린 시간 {r['elapsed']}초")
    with theme.card("idea-calc", border=True):
        st.subheader("계산(코드)", anchor=False)
        U.html(f"<div style='font-size:.85rem'>예산 <b>{U.money(p['cost'])}</b>(측정 {U.money(p['measure_cost'])} 포함) {U.tag('가정')} · "
                   f"예상 노출 {p['reach']['lo'] / 1e4:,.0f}만~{p['reach']['hi'] / 1e4:,.0f}만, 참여 {p['joined']['lo']:,.0f}~{p['joined']['hi']:,.0f}명 "
                   f"{U.tag('가정')}<br>" + "".join(f"{theme.esc(k)} {U.tag(v)}" for k, v in p["evidence"].items())
                   + f"<br>측정 · 사후 {p['measure']['post_n']}명, 감지 가능한 최소 변화 {pp(p['measure']['mde'])}<br>"
                   + (f"위험 · {theme.esc(', '.join(p['risks']))}" if p["risks"] else "") + "</div>")
        U.html(U.flow_html(p["flow"], big=True))
    with theme.card("idea-fb", border=True):
        st.subheader("피드백", anchor=False)
        U.html("<b>근거 대조</b> " + U.tag("코드 계산"))
        for e in r["evidence_check"]:
            U.html(f"<div style='font-size:.82rem'>{theme.esc(e['field'])} {U.tag(e['state'], STATE.get(e['state']))} {theme.esc(e['why'])}"
                       + (f" <span style='color:#8A9099'>응답 {theme.esc(', '.join(e['ids'][:5]))}</span>" if e["ids"] else "") + "</div>")
        fb = r["feedback"]
        if fb.get("weaknesses"):
            st.markdown("**약점**")
            for wi, w in enumerate(fb["weaknesses"]):
                U.html(f"<div style='font-size:.82rem'>{theme.esc(w['text'])} <span style='color:#8A9099'>근거 {theme.esc(w['evidence'])}</span> "
                           f"{U.ai_tag({'author': 'AI 작성', 'model': fb.get('model')})}</div>")
                act, val = U.decision_buttons(f"idw_{r['version']}_{wi}", "반영", edit_text=w["text"])   # C-추가31 1-1: 채택 대신 반영
                if act:
                    from axagent.study import decisions as R

                    R.log_decision(sid, "⑤ 내 아이디어 피드백", f"약점 · {w['text'][:30]}", act, reason=val if act == "보류" else "",
                                   before=w["text"], after=val if act == "수정" else "")
                    st.success(f"{act} · 결정 기록에 남김")
            if fb.get("dropped"):
                st.caption(f"근거 ID가 없는 약점 {fb['dropped']}개는 코드가 뺌")
        else:
            st.caption(r["fb_method"])
        op = r["opposition"]
        if op["against"] or op["barriers"]:
            st.markdown("**반대 의견** " + "(코드)")
            for a in op["against"]:
                st.caption(f"“{a['text']}” {a['id']} · 14번 {a['q14']}점")
            if op["barriers"]:
                st.caption("관련 장벽 · " + ", ".join(f"{b['option']} {round((b['p'] or 0) * 100)}%({b['num']}/{b['den']})" for b in op["barriers"]))
        sm = r["similar"]
        if sm:
            st.markdown(f"**가장 비슷한 AI 안 {sm['pid']}** · 다른 칸만")
            for x in sm["diff"]:
                mine = U.money(x["mine"]) if x["field"] == "예산" else x["mine"]
                ai_ = U.money(x["ai"]) if x["field"] == "예산" else x["ai"]
                st.caption(f"{x['field']} · 내 안 {mine or I.UNSET} / AI 안 {ai_}")
        for i, q in enumerate(fb.get("verify_questions", [])):
            c1, c2 = st.columns([4, 1])
            c1.caption(f"검증 질문 · {q['text']} ({' / '.join(q['options'])})")
            if c2.button("다음 주 설문으로 보내기", key=f"idea_vq_{r['version']}_{i}"):
                rec = I.send_next_survey(s, sid, q)
                st.success(f"설문 다음 버전 후보에 넣음 · 기록 {rec['fid']} · 공개는 ② 검사를 다시 통과해야 함")
        answers, ans_ids = {}, {}
        opts_all = r.get("options") or {}
        for i, q in enumerate(fb.get("detail_questions", [])):
            opts = opts_all.get(q) or []
            labels = [o["text"] for o in opts] + ["직접 입력"]
            pick = st.radio(f"디테일 질문 · {q}", labels, index=None, key=f"idea_dqr_{r['version']}_{i}", horizontal=True)
            for o in opts:
                if o.get("quote"):
                    st.caption(f"{o['text']} · 고객 말 “{theme.clip(o['quote'], 50)}” {', '.join(o['ids'][:3])}")
                else:
                    st.caption(f"{o['text']} · 출처 응답 {', '.join(o['ids'][:3])}")
            if pick == "직접 입력" or (pick is None and not opts):
                answers[q] = st.text_input("직접 입력", key=f"idea_dq_{r['version']}_{i}", label_visibility="collapsed")
            elif pick:
                o = next(x for x in opts if x["text"] == pick)
                answers[q], ans_ids[q] = pick, o["ids"]
        c1, c2, c3 = st.columns(3)
        if c1.button("답하고 다음 버전", key=f"idea_next_{r['version']}") and any((v or "").strip() for v in answers.values()):
            I.step(s, sid, r["text"], m, cfg, plans, llm=llm, role=role, answers={k: v for k, v in answers.items() if (v or "").strip()},
                   answer_ids=ans_ids)
            st.rerun()
        if c2.button("비교표에 담당자 안으로 넣기", key=f"idea_cmp_{r['version']}"):
            pid = I.to_compare(s, sid, r)
            st.success(f"{pid}로 넣음. 실행안 비교와 결정 탭에서 안건화, 보류")
        with c3.popover("칸 직접 고치기"):
            opt = I.options(m, cfg, role)
            tg = st.selectbox("타깃", [""] + opt["targets"], index=([""] + opt["targets"]).index(f["target"]) if f["target"] in opt["targets"] else 0,
                              key=f"idea_tg_{r['version']}", format_func=lambda t: t.replace("|", " × ") or I.UNSET)
            ch = st.multiselect("채널", opt["channels"], default=f["channels"], key=f"idea_ch_{r['version']}")
            pa = st.selectbox("참여 방식", [""] + opt["participation"],
                              index=([""] + opt["participation"]).index(f["participation"]) if f["participation"] in opt["participation"] else 0,
                              key=f"idea_pa_{r['version']}", format_func=lambda x: x or I.UNSET)
            sc = st.selectbox("예산 규모", ["", *P.SCALES], index=["", *P.SCALES].index(f["scale"]), key=f"idea_sc_{r['version']}",
                              format_func=lambda x: x or I.UNSET)
            msg = st.text_input("메시지", value=f["message"], key=f"idea_msg_{r['version']}")
            if st.button("고친 칸으로 다음 버전", key=f"idea_edit_{r['version']}"):
                I.step(s, sid, r["text"], m, cfg, plans, llm=llm, role=role,
                       fields={**f, "target": tg, "channels": ch, "participation": pa, "scale": sc, "message": msg})
                st.rerun()
    if len(hist) > 1:
        import pandas as pd

        st.dataframe(pd.DataFrame([{"버전": h["version"], "바뀐 칸": ", ".join(FIELD_KO.get(x, x) for x in h.get("changed") or []),
                                    "고객 말에서 온 디테일": "; ".join(f"{a} ({', '.join((h.get('detail_ids') or {}).get(q, [])[:3])})"
                                                                 for q, a in (h.get("answers") or {}).items() if (h.get("detail_ids") or {}).get(q)),
                                    "근거 점수": h["plan"]["evidence_score"],
                                    "비용": U.money(h["plan"]["cost"]), "위험": len(h["plan"]["risks"]),
                                    "걸린 시간(초)": h.get("elapsed"), "시각": time.strftime("%H:%M:%S", time.localtime(h["at"]))} for h in hist]),
                     hide_index=True)
