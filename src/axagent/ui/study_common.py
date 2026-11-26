"""조사 모드 화면 공통 (본선 지시문 C). 고른 조사, 집계·보고서·실행안 캐시, 꼬리표, 근거 창, 고객군 지도, 실행 흐름도, 흐름 차트.

화면 글은 짧은 명사형. 콜론과 화살표 대신 줄바꿈이나 쉼표.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import streamlit as st

from axagent.study import aggregate as G
from axagent.study import plans as P
from axagent.study import report as Rp
from axagent.study.stats import pct, pp
from axagent.study.store import StudyStore
from axagent.ui import theme
from axagent.ui.data import db_path, open_store

TAG = {"응답": ("#1F2328", "#FFFFFF", "solid"), "참고 자료": ("#E4E6EA", "#5E646C", "solid"),
       "가정": ("#FFFFFF", "#6B4400", "dashed"), "코드 계산": ("#E6F4F6", "#0E7C8C", "solid"),
       "AI 작성": ("#F3E8FF", "#6B21A8", "solid"), "규칙 문장": ("#F0F2F4", "#5E646C", "solid"),
       "확인": ("#E3F6EC", "#1B7A4B", "solid"), "판단 보류": ("#FFF1CC", "#6B4400", "solid"), "없음": ("#F0F2F4", "#8A9099", "solid"),
       "가상": ("#FFF1CC", "#6B4400", "solid"), "고정": ("#E4E6EA", "#2E3238", "solid"), "AI 제안": ("#F3E8FF", "#6B21A8", "solid"),
       "담당자 추가": ("#EAF1FB", "#2F5E9E", "solid"), "담당자 안": ("#EAF1FB", "#2F5E9E", "solid"),
       "AI 안": ("#F3E8FF", "#6B21A8", "solid")}


def html(markup: str, where: Any = None, **kw: Any) -> None:
    """theme.html과 같고, '~'를 글자 그대로 보이게(마크다운이 '12-08~12-21 … 12-31'을 취소선으로 읽지 않게)."""
    theme.html(markup.replace("~", "&#126;"), where, **kw)


SRC_TAG = {"응답": "color:#F4F3F1;border:1px solid #F4F3F1", "이번 조사 응답": "color:#F4F3F1;border:1px solid #F4F3F1",
           "참고 자료": "color:#C9A227;border:1px solid #C9A227", "가상": "color:#A9A6A8;border:1px dashed #5A5254",
           "근거 부족": "color:#A9A6A8;border:1px dashed #5A5254"}


def tag(text: str, kind: str | None = None) -> str:
    k = kind or text
    if k in SRC_TAG:                       # C-추가25 1-1: 출처 꼬리표 셋을 화면 전체에서 같은 모양으로
        return (f'<span style="background:transparent;{SRC_TAG[k]};font-size:16px;padding:1px 9px;border-radius:10px;white-space:nowrap;'
                f'margin-right:4px">{theme.esc(text)}</span>')
    bg, fg, border = TAG.get(k, ("#F0F2F4", "#5E646C", "solid"))
    bd = f"1px {border} {fg}" if border == "dashed" else f"1px solid {bg}"
    return (f'<span style="background:{bg};color:{fg};border:{bd};font-size:0.72rem;padding:1px 7px;border-radius:10px;'
            f'white-space:nowrap;margin-right:4px">{theme.esc(text)}</span>')


def table_html(rows: list[dict], size: int = 16) -> None:
    """캔버스 표 대신 HTML 표(글자 16px 이상, 어두운 테마)."""
    if not rows:
        return
    head = list(rows[0].keys())
    th = "".join(f"<th style='text-align:left;color:#A9A6A8;font-weight:500;padding:6px 8px;border-bottom:1px solid #3A3234'>{theme.esc(h)}</th>"
                 for h in head)
    tr = "".join("<tr>" + "".join(f"<td style='padding:6px 8px;border-bottom:1px solid #262122;vertical-align:top'>{theme.esc(str(r.get(h, '')))}</td>"
                                  for h in head) + "</tr>" for r in rows)
    html(f"<div style='overflow-x:auto'><table style='width:100%;border-collapse:collapse;font-size:{size}px'><tr>{th}</tr>{tr}</table></div>")


HOLD_REASONS = ("근거 부족", "예산·일정", "브랜드와 안 맞음")


def decision_buttons(key: str, primary: str, *, edit_text: str = "") -> tuple[str | None, str]:
    """AI 제안마다 같은 세 버튼(C-추가25 0-2, 1-3): 왼쪽에 [주 버튼] [수정] [보류]. 이유 칸은 수정이나 보류를 눌렀을 때만 펼침.
    돌려주는 값: (결정, 값). 결정은 주 버튼 이름, '수정'(고친 글), '보류'(이유), 아직 없으면 None."""
    sk = f"_db_{key}"
    st.markdown("<div style='height:12px'></div>", unsafe_allow_html=True)
    with st.container(horizontal=True, gap="small"):
        if st.button(primary, key=f"{sk}_p", type="primary"):
            st.session_state.pop(sk, None)
            return primary, ""
        if st.button("수정", key=f"{sk}_e"):
            st.session_state[sk] = "수정"
        if st.button("보류", key=f"{sk}_h"):
            st.session_state[sk] = "보류"
    mode = st.session_state.get(sk)
    if mode == "수정":
        txt = st.text_area("고친 글", value=edit_text, key=f"{sk}_t")
        if st.button("수정 저장", key=f"{sk}_ts"):
            st.session_state.pop(sk, None)
            return "수정", txt.strip()
    elif mode == "보류":
        pick = st.radio("보류 이유", list(HOLD_REASONS) + ["직접 입력"], horizontal=True, key=f"{sk}_r")
        own = st.text_input("직접 입력", key=f"{sk}_ri", label_visibility="collapsed", placeholder="보류 이유") if pick == "직접 입력" else ""
        if st.button("보류 저장", key=f"{sk}_rs"):
            reason = own.strip() if pick == "직접 입력" else pick
            if not reason:
                st.warning("보류는 이유가 필요함")
            else:
                st.session_state.pop(sk, None)
                return "보류", reason
    return None, ""


def tags(*items: str) -> str:
    return "".join(tag(x) for x in items if x)


def ss() -> StudyStore:
    return StudyStore(open_store(db_path()))       # 조사 화면은 조사 DB(거래처 화면은 AX_SECTOR_DB)


def current(s: StudyStore) -> str | None:
    studies = s.list()
    if not studies:
        return None
    ids = [x["study_id"] for x in studies]
    cur = st.session_state.get("study_id")
    if cur not in ids:
        cur = ids[0]
        st.session_state["study_id"] = cur
    return cur


def picker(s: StudyStore, key: str) -> str | None:
    studies = s.list()
    if not studies:
        return None
    ids = [x["study_id"] for x in studies]
    cur = current(s)
    names = {x["study_id"]: f"{x['config'].get('business')} · {x['title']}" for x in studies}
    pick = st.selectbox("조사", ids, index=ids.index(cur), key=f"pick_{key}", format_func=lambda i: names.get(i, i),
                        label_visibility="collapsed")
    if pick != cur:
        st.session_state["study_id"] = pick
        st.rerun()
    return pick


STAGES = {"setup": ("①", "묻기"), "draft": ("②", "묻기"), "resp": ("③", "묻기"), "report": ("④", "읽기"), "plans": ("⑤", "다듬기"),
          "kpi": ("⑥", "판정하기")}   # C-추가6: 발표 덱의 네 단계와 같은 말


def head(title: str, s: StudyStore, key: str, *, virtual: bool | None = None) -> str | None:
    from axagent.ui.study_dash import CSS     # C-추가23: 앱 전체를 대시보드와 같은 어두운 바탕, 같은 색과 글자 크기

    st.markdown(CSS, unsafe_allow_html=True)
    left, right = st.columns([6, 4], vertical_alignment="center")
    with left:
        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            num, stage = STAGES.get(key, ("", ""))
            st.title(f"{num} {title}".strip(), anchor=False, width="content")
            if virtual:
                html(tag("가상 응답", "가상"))
    with right:
        sid = picker(s, key)
    if key in ("report", "plans", "draft", "kpi"):
        from axagent.study import ai

        with st.expander("자세히 · AI 모드"):            # 기술 문구는 기본으로 숨김(모델 이름, 캐시 표시)
            html(tag(ai.mode_label(study_llm()), "규칙 문장"))
    return sid


def _stamp(s: StudyStore, sid: str) -> tuple:
    db = s.db
    n = db.execute("SELECT COUNT(*), MAX(submitted_at) FROM study_response WHERE study_id=?", (sid,)).fetchone()
    a = db.execute("SELECT MAX(id) FROM study_artifact WHERE study_id=? AND key NOT LIKE 'agg:%' AND key<>'log'", (sid,)).fetchone()
    v = db.execute("SELECT COUNT(*), MAX(published_at) FROM study_version WHERE study_id=?", (sid,)).fetchone()
    return (sid, n[0], n[1], a[0], v[0], v[1])


_CACHE: dict = {}  # 집계·보고서·실행안 캐시와 LLM


def state(s: StudyStore, sid: str, interest: str | None = None) -> dict:
    """집계(진행 중), 보고서(진행 중), 고정본, 실행안 재료. 응답이나 결정이 바뀌면 다시 계산."""
    key = _stamp(s, sid) + (interest,)
    if key in _CACHE:
        return _CACHE[key]
    st_ = s.get(sid)
    cfg = st_["config"]
    llm = study_llm()
    snap = s.get_art(sid, "ai_snapshot")
    m = G.run(s, sid, store_result=False, interest=interest, llm=llm)
    m["business"] = cfg["business"]
    rep = Rp.build(m, cfg, llm=llm, snapshot=snap)
    saved = s.get_art(sid, "messages")
    if saved:
        by = {x["mid"]: x for x in saved}
        for x in rep["messages"]:
            if x["mid"] in by:
                x.update({k: by[x["mid"]][k] for k in ("status", "text", "author") if k in by[x["mid"]]})
        for x in saved:
            if x["mid"] not in {y["mid"] for y in rep["messages"]}:
                rep["messages"].append(x)
    frozen = s.history(sid, "report")
    out = {"cfg": cfg, "m": m, "rep": rep, "frozen": frozen, "study": st_, "snapshot": snap}
    if len(_CACHE) > 32:
        keep = {k: v for k, v in _CACHE.items() if k and k[0] == "llm"}
        _CACHE.clear()
        _CACHE.update(keep)
    _CACHE[key] = out
    return out


def study_llm():
    """화면의 조사 모드 LLM(AX_STUDY_LLM, 기본 cache: 이 DB의 응답 캐시만, 없으면 시연용 가상 모델. 실제 호출 없음)."""
    from axagent.study import ai
    from axagent.ui.data import db_path

    key = ("llm", str(db_path()))
    if key not in _CACHE:
        _CACHE[key] = ai.study_llm(db_path())
    return _CACHE[key]


def ai_tag(x: dict) -> str:
    """작성 꼬리표: AI 작성은 모델 이름과 검사 통과를 함께. 몇 건 기준으로 쓴 문장인지도(C-추가9)."""
    a = x.get("author") or ""
    if a.startswith("AI 작성"):
        basis = f" · {x['basis_n']}건 기준" if x.get("basis_n") else ""
        return tag(f"AI 작성 · {x.get('model') or a.split('·', 1)[-1].strip()}" + (" · 검사 통과" if x.get("checked", True) else "") + basis, "AI 작성")
    return tag(a or "규칙 문장", "규칙 문장" if a in ("", "규칙 문장") else None)


def plan_state(s: StudyStore, sid: str, d: dict, role: str = "브랜딩 마케터") -> dict:
    over = s.get_art(sid, "assumption_override") or {}
    staff = s.get_art(sid, "plan_inputs") or {}
    key = ("plans", _stamp(s, sid), role, repr(sorted(over.items())), repr(staff))
    if key in _CACHE:
        return _CACHE[key]
    plans = P.combine(d["m"], d["rep"], d["cfg"], role=role, staff_targets=staff.get("targets"),
                      staff_channels=staff.get("channels"), over=over)
    ideas = [h["data"] for h in s.history(sid, "idea_plan")]
    for i, ip in enumerate(ideas, 1):
        p = P.compute({k: ip[k] for k in ("target", "message", "channels", "participation", "scale", "role")} | {"origin": "담당자 안"},
                      d["m"], d["cfg"], over=over)
        p["pid"] = ip.get("pid") or f"H{i:02d}"
        plans.append(p)
    from axagent.study import ai

    snap = d.get("snapshot") or {}
    top = P.sort_plans([p for p in plans], "근거 강도")[:5]
    top3 = P.sort_plans([p for p in plans if p.get("origin") == "AI 안"], "근거 강도")[:3]
    try:
        got = ai.plan_reasons(study_llm(), top, sid)
    except Exception:  # noqa: BLE001  캐시에 없으면 저장해 둔 추천 이유(같은 실행안 서명)
        got = {p["pid"]: snap.get("reasons", {}).get(ai.signature(p)) for p in top if snap.get("reasons", {}).get(ai.signature(p))}
    for p in plans:
        if p["pid"] in got:
            p["reason"], p["reason_model"] = got[p["pid"]]["text"], got[p["pid"]]["model"]
    try:
        ins = ai.inspire_lines(study_llm(), top3, d["m"], sid)
    except Exception:  # noqa: BLE001
        ins = {p["pid"]: snap.get("inspire", {}).get(ai.signature(p)) for p in top3 if snap.get("inspire", {}).get(ai.signature(p))}
    for p in plans:
        if p["pid"] in ins:
            p["inspire"] = ins[p["pid"]]
    out = {"plans": plans, "over": over, "staff": staff}
    _CACHE[key] = out
    return out


# --------------------------------------------------------------------------- 근거 창
def ev_button(label: str, eid: str, key: str, where: Any = None) -> None:
    w = where or st
    if w.button(label, key=key, type="tertiary"):
        st.session_state["study_ev"] = eid
        st.rerun()                      # 근거 창(오른쪽 칸)이 버튼보다 먼저 그려져서 한 번 더 그림


def evidence_panel(s: StudyStore, sid: str, d: dict) -> None:
    eid = st.session_state.get("study_ev")
    with theme.card("study-ev", border=True):
        st.subheader("근거 창", anchor=False)
        if not eid:
            st.caption("숫자 옆 '근거'를 누르면 분자, 분모, 거르기 조건, 뺀 수, 응답 ID와 원문")
            return
        idx = Rp.evidence_index(d["m"])
        e = idx.get(eid)
        if e is None:
            st.caption("근거를 찾지 못함")
            return
        html(tag(e["kind"]) + theme.esc(e["label"]))
        c = d["m"]["counts"]
        if e["kind"] == "응답":
            if e.get("den") is not None:
                st.markdown(f"**분자** {e['num']}명  \n**분모** {e['den']}명")
            st.caption(f"거르기 조건 · {d['m']['map'].get('interest') or '없음'} · 브랜드 지표는 비노출 응답  \n"
                       f"뺀 응답 {c['excluded']}건(" + ", ".join(f"{k} {v}" for k, v in c["excluded_by"].items()) + f"), 14세 미만 종료 {c['under14']}건")
            ids = e.get("ids") or []
            resp = {r["resp_id"]: r for r in s.responses(sid)}
            st.caption(f"응답 ID {len(ids)}개")
            for i in ids[:12]:
                r = resp.get(i)
                if r:
                    a = r["answers"]
                    v = a.get(e.get("q")) if e.get("q") else None
                    txt = (", ".join(v) if isinstance(v, list) else v) or a.get("Q11") or a.get("Q1") or ""
                    html(f"<div style='font-size:0.8rem'><b>{theme.esc(i)}</b> {theme.esc(r['channel'])} · "
                               f"{theme.esc(theme.clip(txt, 60))}</div>")
            if len(ids) > 12:
                st.caption(f"외 {len(ids) - 12}개")
        elif e["kind"] == "참고 자료":
            st.caption(e["label"])
        else:
            st.caption("가정값 표의 값. 담당자가 바꿀 수 있음")
        if st.button("닫기", key="ev_close"):
            st.session_state.pop("study_ev", None)
            st.rerun()


# --------------------------------------------------------------------------- 그림
def _color(p: float | None, overall: float | None) -> str:
    if p is None:
        return "#E4E6EA"
    t = max(0.0, min(1.0, p / max(0.01, (overall or 0.14) * 3)))
    r = int(255 - (255 - 14) * t)
    g = int(245 - (245 - 124) * t)
    b = int(240 - (240 - 140) * t)
    return f"rgb({r},{g},{b})"


def map_html(mp: dict, targets: list[str] | None = None) -> str:
    """고객군 지도: 행(보유 상태) 아래 상자(연말 목적). 너비는 전체 응답 수, 색은 비노출 상기율. 비노출 30명 미만은 빗금."""
    targets = targets or mp["targets"]
    rows = []
    for s in G.STATES:
        bx = [b for b in mp["boxes"] if b["state"] == s]
        tot = sum(b["n_all"] for b in bx) or 1
        cells = []
        for b in bx:
            w = max(8, 100 * b["n_all"] / tot) if b["n_all"] else 6
            bg = _color(b["color_rate"], mp["overall"]["p"])
            hatch = ("background-image:repeating-linear-gradient(45deg,rgba(0,0,0,.10) 0 4px,transparent 4px 9px);"
                     if b["short"] else "")
            ring = "box-shadow:inset 0 0 0 3px #E5484D;" if b["key"] in targets else ""
            label = (f"<b>{theme.esc(b['purpose'])}</b><br>{b['n_all']}명 · 비노출 {b['n_u']}<br>상기율 {pct(b['recall']['p'], 0)}"
                     + ("<br><span style='font-size:.68rem'>응답 부족, " + theme.esc(b["color_from"]) + " 값으로 칠함</span>" if b["short"] else "")
                     + ("<br><span style='color:#C9333A;font-size:.7rem'>기회 타깃</span>" if b["key"] in targets else ""))
            cells.append(f"<div style='flex:0 0 {w:.1f}%;min-height:78px;background:{bg};{hatch}{ring}border:1px solid #fff;"
                         f"padding:4px 6px;font-size:.74rem;color:#1F2328;overflow:hidden'>{label}</div>")
        rows.append(f"<div style='margin-bottom:6px'><div style='font-size:.78rem;color:#5E646C;margin:2px 0'>{theme.esc(s)} · {tot if tot > 1 else 0}명</div>"
                    f"<div style='display:flex;width:100%'>{''.join(cells)}</div></div>")
    legend = ("<div style='font-size:.72rem;color:#5E646C'>너비 전체 응답 수, 색 비노출 상기율(진할수록 높음), 빗금 응답 부족, 빨간 테두리 기회 타깃</div>")
    return "<div>" + "".join(rows) + legend + "</div>"


def flow_html(f: dict, big: bool = True) -> str:
    """실행 흐름도: 날짜 축에 준비 기간, 단계 넷(알리기, 참여, 후기 확산, 사후 조사), 판정일. 넘는 구간은 빨간 빗금."""
    a0, a1 = date.fromisoformat(f["axis"]["start"]), date.fromisoformat(f["axis"]["end"])
    span = max(1, (a1 - a0).days + 1)

    def pos(d: str) -> float:
        return 100 * (date.fromisoformat(d) - a0).days / span

    def width(s: str, e: str) -> float:
        return max(1.5, 100 * ((date.fromisoformat(e) - date.fromisoformat(s)).days + 1) / span)

    h = 22 if big else 12
    colors = {"알리기": "#18A2B8", "참여": "#21A86B", "후기 확산": "#EE6B9E", "사후 조사": "#5E646C"}
    lines = []
    if f["prep"]["days"]:
        lines.append(("준비", f["prep"]["start"], f["prep"]["end"], "#C9CDD2", f"준비 {f['prep']['days']}일", ""))
    for p in f["phases"]:
        label = f"{p['phase']} {pct(p['share'], 0)}" + (f" · {', '.join(p['items'])}" if big and p["items"] else "")
        lines.append((p["phase"], p["start"], p["end"], colors[p["phase"]], label, f"볼 지표 {p['metric']}" if big else ""))
    out = []
    for name, s, e, c, label, sub in lines:
        out.append(f"<div style='position:relative;height:{h + (12 if big else 2)}px'>"
                   f"<div style='position:absolute;left:{pos(s):.1f}%;width:{width(s, e):.1f}%;height:{h}px;background:{c};"
                   f"border-radius:4px;color:#fff;font-size:{'.72' if big else '.6'}rem;padding:0 4px;white-space:nowrap;overflow:visible'>"
                   f"{theme.esc(label) if big else ''}</div>"
                   + (f"<div style='position:absolute;left:{pos(s):.1f}%;top:{h}px;font-size:.62rem;color:#5E646C'>{theme.esc(s[5:])}~{theme.esc(e[5:])} {theme.esc(sub)}</div>" if big else "")
                   + "</div>")
    marks = [("집행 시작", f["run"]["start"]), ("판정일", f["judge"])]
    mk = "".join(f"<div style='position:absolute;left:{pos(d):.1f}%;top:0;bottom:0;border-left:1px dashed #2E3238'>"
                 f"<span style='font-size:.6rem;background:#fff'>{theme.esc(n)} {theme.esc(d[5:])}</span></div>" for n, d in marks) if big else ""
    ov = ""
    if f.get("over"):
        o = f["over"]
        ov = (f"<div style='position:absolute;left:{pos(o['from']):.1f}%;width:{width(o['from'], o['to']):.1f}%;top:0;bottom:0;"
              "background-image:repeating-linear-gradient(45deg,rgba(229,72,77,.35) 0 4px,transparent 4px 8px)'></div>")
    note = (f"<div style='font-size:.7rem;color:#C9333A'>기간을 {f['over']['days']}일 넘음</div>" if f.get("over") else "")
    return (f"<div style='position:relative;padding-top:{14 if big else 0}px'>{mk}{ov}{''.join(out)}</div>{note}")


def trend_chart(m: dict, versions: list[dict]):
    import altair as alt
    import pandas as pd

    rows = []
    for t in m["trend"]:
        r = t["recall"]
        rows.append({"날짜": t["date"], "누적 상기율": r["p"], "하한": r["lo"], "상한": r["hi"], "응답 수": t["n_day"]})
    if not rows:
        return None
    df = pd.DataFrame(rows)
    df["날짜"] = pd.to_datetime(df["날짜"])
    base = alt.Chart(df).encode(x=alt.X("날짜:T", title=None, axis=alt.Axis(format="%m/%d")))
    band = base.mark_area(opacity=0.25, color="#18A2B8").encode(y=alt.Y("하한:Q", title="비노출 누적 상기율", axis=alt.Axis(format="%")),
                                                              y2="상한:Q")
    line = base.mark_line(point=True, color="#0E7C8C").encode(y="누적 상기율:Q",
                                                              tooltip=[alt.Tooltip("누적 상기율:Q", format=".1%"), "응답 수:Q"])
    vs = pd.DataFrame([{"날짜": pd.to_datetime(date.fromtimestamp(v["published_at"]).isoformat()), "표시": f"v{v['version']}"}
                       for v in versions if v.get("published_at")])
    layers = [band, line]
    if len(vs):
        layers.append(alt.Chart(vs).mark_rule(strokeDash=[4, 3], color="#E5484D").encode(x="날짜:T"))
        layers.append(alt.Chart(vs).mark_text(dy=-6, align="left", color="#E5484D").encode(x="날짜:T", y=alt.value(8), text="표시:N"))
    top = alt.layer(*layers).properties(height=200)
    bars = base.mark_bar(color="#C9CDD2").encode(y=alt.Y("응답 수:Q", title="날짜별 응답 수")).properties(height=90)
    return alt.vconcat(top, bars)


def rate_line(name: str, r: dict, eid: str | None = None, *, ref: str = "") -> str:
    lvl = Rp.strength(r)
    return (f"<div style='display:flex;justify-content:space-between;gap:8px;border-bottom:1px solid #F0F2F4;padding:3px 0'>"
            f"<span>{theme.esc(name)}</span><span><b>{pct(r.get('p'))}</b> "
            f"<span style='color:#6F757D;font-size:.75rem'>{r.get('num', 0)}/{r.get('den', 0)}, 구간 {pct(r.get('lo'), 0)}~{pct(r.get('hi'), 0)}</span> "
            f"{tag(lvl)}{tag('코드 계산')}</span></div>"
            + (f"<div style='color:#8A9099;font-size:.72rem;padding-left:6px'>{theme.esc(ref)}</div>" if ref else ""))


def money(v: float | None) -> str:
    return "—" if v is None else (f"{v / 1e4:,.0f}만 원" if abs(v) >= 1e4 else f"{v:,.0f}원")


__all__ = ["tag", "tags", "ss", "head", "state", "plan_state", "evidence_panel", "ev_button", "map_html", "flow_html",
           "trend_chart", "rate_line", "money", "pct", "pp"]
