"""응답함 화면과 상단 배지 (C-추가25 R장, GitHub 알림함 구성)."""

from __future__ import annotations

import streamlit as st

from axagent.study import inbox as IB
from axagent.ui import study_common as U
from axagent.ui import theme

INBOX_SVG = ("<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='#F4F3F1' stroke-width='2' stroke-linecap='round' "
             "stroke-linejoin='round'><path d='M22 12h-6l-2 3h-4l-2-3H2'/><path d='M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6"
             "l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z'/></svg>")


def _sid() -> str | None:
    from axagent.study import demo as D

    s = U.ss()
    sid = st.session_state.get("study_id") or D.STUDY_ID
    return sid if s.get(sid) else None


@st.fragment(run_every=5)
def badge() -> None:
    """상단 메뉴 줄 오른쪽 끝 응답함 버튼과 새 응답 수 배지(5초마다 이 부분만 다시 그림)."""
    sid = _sid()
    n = IB.unread_count(U.ss(), sid) if sid else 0
    b = IB.badge_text(n)
    dot = (f"<span style='position:absolute;top:-9px;right:-11px;background:#E5484D;color:#fff;border-radius:12px;font-size:16px;"
           f"font-weight:700;min-width:24px;height:24px;line-height:24px;text-align:center;padding:0 5px'>{b}</span>") if b else ""
    st.markdown(f"<a href='/study-inbox' target='_self' title='새 응답 {n}건' style='position:fixed;top:10px;right:72px;z-index:999990;"
                f"width:36px;height:36px;border:1.5px solid #5A5254;border-radius:8px;display:flex;align-items:center;justify-content:center;"
                f"background:#171415'>{INBOX_SVG}{dot}</a>", unsafe_allow_html=True)


def page() -> None:
    s = U.ss()
    sid = U.head("응답함", s, "inbox")
    if not sid:
        st.info("조사가 없음")
        return
    rows = IB.items(s, sid)
    c = IB.counts(rows)
    left, main = st.columns([1, 3.4])
    with left:
        st.markdown(f"<div style='font-size:20px;font-weight:700'>응답함 <span style='font-size:16px;color:#A9A6A8'>새 응답 {c['unread']}</span></div>",
                    unsafe_allow_html=True)
        st.markdown("<div class='dsh-sub' style='margin-top:12px'>거름</div>", unsafe_allow_html=True)
        opts = ["전체"] + [f"채널 · {k}" for k in ("자사몰 QR", "행사장 태블릿", "외부 모집")] + \
               [f"고객층 · {k}" for k in ("미경험", "미보유", "보유·최근 사용", "보유·거의 안 씀")] + ["걸러 낸 응답"]
        labels = {"전체": c["total"], "걸러 낸 응답": c["excluded"]}
        labels.update({f"채널 · {k}": v for k, v in c["channel"].items()})
        labels.update({f"고객층 · {k}": v for k, v in c["state"].items()})
        flt = st.radio("거름", opts, key="ib_filter", label_visibility="collapsed", format_func=lambda o: f"{o} · {labels.get(o, 0):,}")
        st.markdown("<div class='dsh-sub' style='margin-top:12px'>조사</div>", unsafe_allow_html=True)
        cfg = s.get(sid)["config"]
        st.markdown(f"<div style='font-size:16px'>{theme.esc(cfg.get('product', sid))}</div>"
                    + "".join(f"<div class='dsh-sub'>{k} · {v:,}건</div>" for k, v in sorted(c["version"].items())), unsafe_allow_html=True)
    with main:
        top = st.columns([1.4, 2.2, 1.6, 1.4])
        tab = top[0].radio("보기", ["전체", "새 응답"], horizontal=True, key="ib_tab", label_visibility="collapsed")
        q = top[1].text_input("찾기", key="ib_q", placeholder="응답 ID나 주관식 글로 찾기", label_visibility="collapsed")
        top[2].markdown("<div class='dsh-sub' style='padding-top:8px'>최신순 · 날짜별</div>", unsafe_allow_html=True)
        if top[3].button("모두 읽음 표시", key="ib_all"):
            IB.mark_all(s, sid)
            st.rerun()
        sel = rows
        if tab == "새 응답":
            sel = [r for r in sel if r["unread"]]
        if flt.startswith("채널 · "):
            sel = [r for r in sel if r["channel"] == flt.split(" · ", 1)[1]]
        elif flt.startswith("고객층 · "):
            sel = [r for r in sel if r["state"] == flt.split(" · ", 1)[1]]
        elif flt == "걸러 낸 응답":
            sel = [r for r in sel if r["excluded"]]
        if q.strip():
            sel = [r for r in sel if q.strip() in r["resp_id"] or q.strip() in r["q11"]]
        limit = st.session_state.get("ib_limit", 30)
        st.markdown(f"<div class='dsh-sub'>{len(sel):,}건 중 {min(limit, len(sel))}건</div>", unsafe_allow_html=True)
        group = None
        opened = st.session_state.setdefault("ib_open", set())
        for r in sel[:limit]:
            if r["group"] != group:
                group = r["group"]
                st.markdown(f"<div style='font-size:16px;color:#A9A6A8;margin-top:10px'>{group}</div>", unsafe_allow_html=True)
            with st.container(border=True, key=f"ib_row_{r['resp_id']}"):
                a, b = st.columns([5, 1.3], vertical_alignment="center")
                dot = "<span style='display:inline-block;width:10px;height:10px;border-radius:5px;background:#4C8DFF;margin-right:8px'></span>" \
                    if r["unread"] else "<span style='display:inline-block;width:10px;margin-right:8px'></span>"
                gray = "color:#A9A6A8;" if r["excluded"] else ""
                tag = (f" <span style='font-size:16px;color:#A9A6A8;border:1px dashed #5A5254;border-radius:10px;padding:1px 8px'>걸러 냄 · "
                       f"{theme.esc(r['excluded'])}</span>") if r["excluded"] else ""
                a.markdown(f"<div style='font-size:16px;color:#A9A6A8'>{dot}{theme.esc(r['head'])}{tag}</div>"
                           f"<div style='font-size:18px;font-weight:700;{gray}margin-left:18px'>{theme.esc(r['core'])}</div>", unsafe_allow_html=True)
                b.markdown(f"<div style='font-size:16px;text-align:right;color:#A9A6A8'>{theme.esc(r['channel'])} · {r['ago']}</div>",
                           unsafe_allow_html=True)
                is_open = r["resp_id"] in opened
                if st.button("접기" if is_open else "펼치기", key=f"ib_t_{r['resp_id']}", type="tertiary"):
                    if is_open:
                        opened.discard(r["resp_id"])
                    else:
                        opened.add(r["resp_id"])
                        IB.mark_read(s, sid, [r["resp_id"]])
                    st.rerun()
                if is_open:
                    secs = f"{r['seconds']:.0f}초" if r.get("seconds") else "-"
                    st.markdown(
                        f"<div style='font-size:16px;line-height:1.7;margin-left:18px'>고객층 {theme.esc(r['state'] or '-')} × {theme.esc(r['purpose'] or '-')}<br>"
                        f"가장 먼저 떠올린 브랜드 {theme.esc(r['first'] or '-')} · 연말 계획 {theme.esc(r['plan'] or '-')}<br>"
                        + (f"주관식 “{theme.esc(r['q11'])}”<br>" if r["q11"] else "")
                        + f"답한 문항 {r['n_answers']}개 · 걸린 시간 {secs} · {'걸러 냄 · ' + theme.esc(r['excluded']) if r['excluded'] else '남김'}"
                        + (" · 가상 응답" if r["virtual"] else "") + "</div>", unsafe_allow_html=True)
        if len(sel) > limit and st.button("더 보기", key="ib_more"):
            st.session_state["ib_limit"] = limit + 30
            st.rerun()
