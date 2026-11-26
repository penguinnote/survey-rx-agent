"""홈 화면 (C-추가25 H장, M-1). 시안 home_mock. 담당자가 아침에 1분 안에 오늘 흐름과 결정할 일을 봄.

새 계산 없음: 보고서와 같은 dash.build, 근거 서랍, 실행안 계산을 모아 규칙으로 고름. AI 없음. 시연 데이터 그대로 '가상' 표시.
"""

from __future__ import annotations

import time

import streamlit as st

from axagent.study import dash
from axagent.study import home as H
from axagent.ui import study_common as U
from axagent.ui import study_dash as SD
from axagent.ui import theme

ROLES = {"브랜드 마케팅": "브랜딩", "영업": "영업", "MD": "MD"}
WEEK = ("월", "화", "수", "목", "금", "토", "일")
LV = {"강함": ("#F0443A", "solid"), "보통": ("#F4F3F1", "solid"), "부족": ("#A9A6A8", "dashed"), "가상": ("#A9A6A8", "dashed")}
KPI_H, BOX2, CH, CARD_H, MAP_H = 176, 334, 236, 214, 271     # C-추가28 값(C-추가33에서 되돌림. 지도는 띠 안 소제목만큼 줄여 아래 끝 맞춤): 헤드라인·그래프 상자, 그래프, 결정 카드, 지도 상자 높이
CHARTS = [("big", "최초 상기율 추이 · 브랜딩"), ("sales", "주별 매출 · 두 접점 · 영업"), ("md", "구성과 금액 구간 · MD")]
CSS = """
<style>
.hm-h {font-size:23px;font-weight:800;color:#F4F3F1;margin:6px 0 8px}
.hm-tag {display:inline-block;min-width:96px;text-align:center;font-size:16px;color:#C9C4C6;border:1px solid #5A5254;border-radius:8px;padding:2px 10px}
.hm-line {display:flex;align-items:center;gap:14px;font-size:19px;font-weight:700;padding:8px 0;border-bottom:1px solid #262122}
.hm-lv {font-size:16px;border-radius:12px;padding:2px 10px;white-space:nowrap}
div[class*="st-key-hmtile_b_"] button {padding:0;min-height:0;justify-content:flex-start;border:0}
div[class*="st-key-hmtile_b_"] button p, div[class*="st-key-hmtile_b_"] button div p {font-size:30px !important;font-weight:800 !important;line-height:1.2}
[class*="st-key-hmhl_"] button {padding:2px 12px;min-height:0}
div[class*="st-key-hmk_ev_"] button {padding:0 4px;min-height:0;height:26px}
div[class*="st-key-hmt_"] {justify-content:center}
div[class*="st-key-hmk_"]:not([class*="st-key-hmk_ev"]) {gap:2px !important}
div[class*="st-key-hmk_"] [data-testid="stVerticalBlock"] {gap:2px !important}
div[class*="st-key-hmrow_"] {height:46px;min-height:46px;overflow:hidden;justify-content:center}
div[class*="st-key-hm_week"] {padding:4px 12px !important;min-height:48px;justify-content:center}
.hm-sp {height:28px}
div[class*="st-key-hm_weekrow"] {flex-wrap:nowrap !important}
div[class*="st-key-hm_weekrow"] > div {flex-shrink:0}
div[class*="st-key-hm_weekrow"] > div:last-child {flex-shrink:1;min-width:0;overflow:hidden}
div[class*="st-key-hm_weekrow"] > div:last-child .hm-one {text-overflow:clip}
div[class*="st-key-hm_week"]:not([class*="st-key-hm_weekrow"]) {height:48px !important;min-height:48px !important;max-height:48px;overflow:hidden}
.hm-gap {height:28px}
.hm-one {white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
div[class*="st-key-hm_mapbox"] [class*="st-key-cell_"] button {height:48px;padding:2px 12px}
div[class*="st-key-hm_mapbox"] [class*="st-key-cell_"] button p {line-height:1.15 !important;margin:0}
div[class*="st-key-hm_mapbox"] [class*="st-key-cell_"] button p strong {font-size:22px !important}
</style>
"""


def _lv(level: str) -> str:
    if not level:
        return ""
    c, b = LV.get(level, ("#A9A6A8", "solid"))
    txt = level if level == "가상" else f"근거 {level}"
    return f"<span class='hm-lv' style='color:{c};border:1px {b} {c}'>{txt}</span>"


def _spark_svg(vals: list[float], w: int = 90, h: int = 30) -> str:
    if len(vals) < 2:
        return ""
    lo, hi = min(vals), max(vals)
    rng = (hi - lo) or 1
    pts = " ".join(f"{i * w / (len(vals) - 1):.1f},{h - 3 - (v - lo) / rng * (h - 6):.1f}" for i, v in enumerate(vals))
    return f"<svg width='{w}' height='{h}'><polyline points='{pts}' fill='none' stroke='#F4F3F1' stroke-width='2'/></svg>"


def _state(s, sid: str):
    d = U.state(s, sid)
    key = ("home", U._stamp(s, sid))
    if key not in U._CACHE:
        dd = dash.build(s, sid, d["m"], "브랜딩")
        from axagent.study import sales as SL

        dd["sales_weeks"] = SL.simulate(SL.DEMO_MULT)
        dd["md"] = {"P1": d["m"]["branch"].get("P1") or [], "P2": d["m"]["branch"].get("P2") or []}
        dd["sid"], dd["m"] = sid, d["m"]
        from axagent.study import aggregate as G

        dd["mp"] = G.run(s, sid, store_result=False, stage="종료 후") if any((r.get("stage") or "") == "종료 후" for r in s.responses(sid)) else None
        dd["rates"] = H._rates(s, sid, "기준선")
        U._CACHE[key] = dd
    return d, U._CACHE[key]


def _open(kind: str, arg, s, sid: str, m: dict) -> None:
    from axagent.study import evidence as E

    if kind == "box":
        st.session_state["_ev_card"] = E.box_card(s, sid, m, *arg)
    elif kind == "cluster":
        st.session_state["_ev_card"] = E.cluster_card(s, sid, m, arg)
    elif kind == "metric":
        t = next((x for x in m["metrics"].items() if x[0] == arg), None)
        v = (t[1] if t else None) or {}
        if v.get("den"):
            st.session_state["_ev_card"] = E.metric_card(s, sid, m, arg, {"substitute": "대체재 언급"}.get(arg, arg), v)
    elif kind == "post":
        from axagent.study import kpi as K

        post = K.post_wave(s, sid)
        if post:
            st.session_state["_ev_card"] = E.metric_card(s, sid, m, "recall", "인스탁스 최초 상기 · 캠페인 후",
                                                         {k: post[k] for k in ("p", "lo", "hi", "num", "den")})


@st.fragment(run_every=4)
def _carousel(dd: dict, start: int) -> None:
    """그래프 자리: 세 그래프를 4초마다 넘김. 점을 누르면 그 그래프로 가고 15초 멈춤. 이 자리만 다시 그림."""
    now = time.time()
    ss_ = st.session_state
    if "hm_idx" not in ss_ or ss_.get("hm_start") != start:
        ss_.update({"hm_idx": start, "hm_start": start, "hm_t": now, "hm_pause": 0.0})
    elif now >= ss_["hm_pause"] and now - ss_["hm_t"] >= 3.5:
        ss_["hm_idx"], ss_["hm_t"] = (ss_["hm_idx"] + 1) % 3, now
    i = ss_["hm_idx"]
    kind, title = CHARTS[i]
    with st.container(key="hmrow_r2"), st.container(horizontal=True, vertical_alignment="center"):
        with st.container(width="stretch"):
            SD.title_how(f"hm_{kind}", title, kind)
        with st.container(horizontal=True, gap="small", horizontal_alignment="right", vertical_alignment="center", width="content"):
            st.markdown(f"<span class='dsh-sub' style='white-space:nowrap'>{i + 1} / 3 · 4초마다</span>", unsafe_allow_html=True)
            for j in range(3):
                if st.button("●" if j == i else "○", key=f"hm_dot_{j}", type="tertiary"):
                    ss_.update({"hm_idx": j, "hm_t": time.time(), "hm_pause": time.time() + 15})
                    st.rerun(scope="fragment")
    with st.container(border=True, key="hm_chart", height=BOX2):   # C-추가28 H2-3: 세 그래프 같은 높이, 응답 수 막대 줄 없음
        if kind == "big":
            a, _ = SD.big_chart(dd)
            st.altair_chart(a.properties(height=CH), use_container_width=True)
            st.markdown(_legend_one(dd), unsafe_allow_html=True)         # H3-4: 범례 한 줄
        elif kind == "sales":
            a, _ = SD.sales_chart(dd)
            st.altair_chart(a.properties(height=CH), use_container_width=True)
            st.markdown("<div class='dsh-sub hm-one'><span style='color:#F0443A'>━ 캠페인 접점</span> &nbsp; ━ 비교 접점 &nbsp; ┆ 캠페인 시작 &nbsp; "
                        + SD.src_tag("가상") + "</div>", unsafe_allow_html=True)
        else:
            c1, c2 = st.columns(2)
            a, b = SD.md_chart(dd)
            c1.altair_chart(a.properties(height=CH - 10), use_container_width=True)
            c2.altair_chart(b.properties(height=CH - 10), use_container_width=True)


def _legend_one(dd: dict) -> str:
    """홈 그래프 범례 한 줄(캠페인 전 누적, 참고값, 캠페인 후)."""
    s_ = [x for x in dd["big"]["series"] if x.get("p") is not None]
    post, ref = dd["big"].get("post"), dd["big"].get("ref")
    parts = [f"━ 캠페인 전 {s_[-1]['p'] * 100:.1f}%" if s_ else ""]
    if ref:
        parts.append(f"┄ 참고값 {ref * 100:.1f}%")
    if post:
        parts.append(f"<span style='color:#F0443A'>● 캠페인 후 {post['p'] * 100:.1f}%</span>")
    return "<div class='dsh-sub' style='white-space:nowrap'>" + " &nbsp; ".join(x for x in parts if x) + "</div>"


def _cards(s, sid: str, d: dict, dd: dict, role: str) -> None:
    with st.container(key="hmrow_l3"):
        st.markdown("<div class='hm-h' style='margin:0'>오늘 결정할 것 · 추천 실행안과 근거 · 안건 후보</div>", unsafe_allow_html=True)
    prole = {"브랜딩": "브랜딩 마케터", "영업": "영업 담당자", "MD": "영업 담당자"}[role]     # MD 역할 실행안 조합이 없어 영업 실행안으로(보고)
    plans = U.plan_state(s, sid, d, prole)["plans"]
    cards = H.decide_cards(s, sid, dd, d["m"], plans, role)
    on = {a["target"]: a for a in H.agenda(s, sid, role)}
    edits = s.get_art(sid, "home_edits") or {}
    cols = st.columns(3)
    for ci, (col, c) in enumerate(zip(cols, cards)):
        ag = on.get(c["target"])
        with col, st.container(border=True, key=f"hmcard_{ci}", height=CARD_H):    # H2-4: 세 카드 같은 높이, 버튼 줄 같은 자리
            badge = f" <span style='color:#F0443A;font-weight:700'>안건 {ag['no']}</span>" if ag else ""
            title = edits.get(c["target"]) or c.get("short") or c["title"]
            shown = title if len(title) <= 16 else title.split(" · ")[0]          # C-추가30: 홈 카드에는 한 줄에 드는 이름(안건 제목은 그대로)
            st.markdown(f"<div class='dsh-sub hm-one'>{theme.esc(c['head'])}{badge}</div>"
                        f"<div class='hm-one' style='font-size:20px;font-weight:800;margin:4px 0'>{theme.esc(shown)}"
                        + (" <span style='font-size:16px;color:#C9A227'>수정됨</span>" if c["target"] in edits else "") + "</div>"
                        f"<div class='hm-one' style='font-size:16px;color:#C9C4C6'>{theme.esc(c.get('disp1') or c['line1'])}</div>"
                        f"<div class='hm-one' style='font-size:16px;color:#C9C4C6'>{theme.esc(c.get('disp2') or c['line2'])}</div>", unsafe_allow_html=True)
            act, val = U.decision_buttons(f"hm{role}{ci}", "안건에서 빼기" if ag else "안건화", edit_text=title)
            if act == "안건화":
                H.add(s, sid, {**c, "title": title}, edited=edits.get(c["target"], ""))
                st.rerun()
            elif act == "안건에서 빼기":
                H.remove(s, sid, c["target"], role)
                st.rerun()
            elif act == "수정" and val:
                s.put(sid, "home_edits", {**edits, c["target"]: val}, by="담당자")
                from axagent.study import decisions as R

                R.log_decision(sid, "홈", c["title"], "수정", before=c["title"], after=val)
                st.rerun()
            elif act == "보류":
                hold = s.get_art(sid, "home_hold") or {}
                s.put(sid, "home_hold", {"targets": list(hold.get("targets", [])) + [c["target"]]}, by="담당자")
                from axagent.study import decisions as R

                R.log_decision(sid, "홈", c["title"], "보류", reason=val)
                st.rerun()


def _week(s, sid: str, role: str) -> None:
    """H2-5: '이번 주 받을 것' 띠. 보고서·회의안 내려받기, 결정 기록, 주간 보고서 열기, 오른쪽 작은 글씨로 지난 회의 결정."""
    from axagent.study import decisions as R

    today = time.strftime("%Y-%m-%d")
    n_dec = sum(1 for x in R.decisions(sid) if time.strftime("%Y-%m-%d", time.localtime(x["at"] or 0)) == today)
    last = H.last_decisions(s, sid)
    with st.container(border=True, key="hm_week"), st.container(horizontal=True, gap="small", vertical_alignment="center", key="hm_weekrow"):
        st.markdown("<span class='hm-h' style='margin:0 8px 0 0;font-size:20px;white-space:nowrap'>이번 주 받을 것</span>", unsafe_allow_html=True,
                    width="content")      # H3-5: 소제목을 띠 안 왼쪽 글자로
        downloads(s, sid, role, key="hm")
        if st.button(f"결정 기록 {n_dec}건", key="hm_dec"):
            st.switch_page(__import__("axagent.ui.nav", fromlist=["x"]).PAGES["decisions"])
        if st.button("주간 보고서 열기", key="hm_open_report"):
            st.switch_page(__import__("axagent.ui.nav", fromlist=["x"]).PAGES["study_report"])
        short = last[0] if last else "매주 월요일 아침 갱신"
        import re as _re

        m_ = _re.match(r"(지난 회의 결정\([^)]*\)) · (\S+) .* (\S+)$", short)
        if m_:                                     # 띠가 한 줄로 남게 짧게(지난 회의 결정 · P01 채택)
            short = f"지난 회의 결정 · {m_.group(2)}"
        st.markdown(f"<div class='dsh-sub hm-one' style='text-align:right;line-height:40px'>{theme.esc(short)}</div>", unsafe_allow_html=True, width="stretch")


def downloads(s, sid: str, role: str, *, key: str) -> None:
    """[보고서 내려받기] [회의안 내려받기 · 안건 n](M-3). 누르면 만들고 바로 내려받기 버튼."""
    from axagent.study import pdf as PDF

    if not PDF.available():
        return
    day = time.strftime("%Y%m%d")
    n_ag = len(H.agenda(s, sid, role))
    lab = H.ROLE_LABEL.get(role, role).replace(" ", "")
    sk = f"_{key}_pdf"
    if st.button("보고서 내려받기", key=f"{key}_rep"):
        make = getattr(PDF, "report_a4", None) or (lambda s_, sid_, role: PDF.dash_pdf(s_, sid_, role=role))
        st.session_state[sk] = ("rep", make(s, sid, role=role), f"주간보고서_{lab}_{day}.pdf")
    if st.button(f"회의안 내려받기 · 안건 {n_ag}개" if n_ag else "안건 없음", key=f"{key}_meet", disabled=not n_ag):
        st.session_state[sk] = ("meet", getattr(PDF, "meeting_pdf")(s, sid, role=role), f"회의안_인스탁스연말_{day}.pdf")
    got = st.session_state.get(sk)
    if got:
        st.download_button(f"{got[2]} 저장", got[1], file_name=got[2], mime="application/pdf", key=f"{key}_dl", type="primary")


def _num(k: dict, v: float | None) -> str:
    if v is None:
        return "—"
    if k.get("money"):
        return f"{v / 1e4:,.1f}만 원" if v < 1e6 else f"{v / 1e4:,.0f}만 원"
    return f"{v * 100:.1f}%"


def kpi_html(k: dict) -> str:
    """KPI 카드: 이름(대표 KPI), 목표 칩, 지금 값과 변화, 캠페인 전·후, 목표 대비 막대, 판정 칩. 캠페인 후가 없으면 빈 막대."""
    tgt = k.get("target")
    tgt_txt = (f"목표 +{tgt * 100:.0f}%" if k["kind"] == "판매" else f"목표 +{tgt * 100:.1f}%p".replace(".0%p", "%p")) if tgt else "목표 없음"
    name = k["name"] + (" · 대표 KPI" if k.get("rep") else "") + (" · 이중 차이" if k["kind"] == "판매" else "")
    col = {"red": "#F0443A", "blue": "#4C8DFF"}.get(k.get("color"), "#A9A6A8")
    if k.get("post") is None:
        big = f"<span style='font-size:30px;font-weight:800'>{_num(k, k.get('pre'))}</span>"
        line = f"캠페인 후 조사 전 · {tgt_txt}"
        prog, prog_txt, verdict = 0, "목표 대비 —", "캠페인 후 조사 전"
    else:
        if k["kind"] == "판매":
            dl = f"{k['delta_pp'] * 100:+.1f}%p ({k['delta'] * 100:+.1f}%)" if k.get("rate") and k.get("delta_pp") is not None else f"{k['delta'] * 100:+.1f}%"
        else:
            dl = f"{k['delta'] * 100:+.1f}%p"
        big = f"<span style='font-size:30px;font-weight:800'>{_num(k, k['post'])}</span> <span style='font-size:18px;font-weight:700;color:{col}'>{dl}</span>"
        line = (f"전 {_num(k, k['pre'])} · 후 {_num(k, k['post'])}" if k.get("money") else f"캠페인 전 {_num(k, k['pre'])} · 캠페인 후 {_num(k, k['post'])}")
        pr = k.get("progress")
        prog = max(0.0, min(1.0, pr or 0))
        prog_txt = "목표 달성" if (pr or 0) >= 1 else f"목표 대비 {max(0, pr or 0) * 100:.0f}%"
        verdict = k["verdict"]
    tag = " <span style='font-size:16px;color:#A9A6A8;border:1px dashed #5A5254;border-radius:10px;padding:0 7px'>가상</span>" if k.get("virtual") else ""
    return (f"<div style='display:flex;justify-content:space-between;align-items:center'><span class='dsh-sub'>{theme.esc(name)}</span>"
            f"<span style='font-size:16px;border:1px solid #F4F3F1;border-radius:10px;padding:1px 8px;white-space:nowrap'>{tgt_txt}</span></div>"
            f"<div style='margin:2px 0;white-space:nowrap'>{big}</div><div class='dsh-sub hm-one'>{theme.esc(line)}{tag}</div>"
            f"<div style='height:6px;background:#2A2526;border-radius:3px;margin:6px 0 12px'><div style='width:{prog * 100:.0f}%;height:6px;"
            f"background:#F0443A;border-radius:3px'></div></div>"
            )


def kpi_foot(k: dict) -> tuple[str, str]:
    """KPI 카드 맨 아래 줄: 목표 대비 글과 판정 칩(오른쪽에 작은 '근거' 버튼이 붙음)."""
    col = {"red": "#F0443A", "blue": "#4C8DFF"}.get(k.get("color"), "#A9A6A8")
    pr = k.get("progress")
    if k.get("post") is None:
        txt, verdict = "목표 대비 —", "캠페인 후 조사 전"
    else:
        txt, verdict = ("목표 달성" if (pr or 0) >= 1 else f"목표 대비 {max(0, pr or 0) * 100:.0f}%"), k["verdict"]
    return (f"<span class='dsh-sub' style='white-space:nowrap'>{txt}</span>",
            f"<span style='font-size:16px;color:{col};border:1px solid {col};border-radius:10px;padding:1px 8px;white-space:nowrap'>{theme.esc(verdict)}</span>")


def page() -> None:
    s = U.ss()
    st.markdown(SD.CSS + CSS, unsafe_allow_html=True)
    from axagent.study import demo as D

    sid = D.STUDY_ID                                 # C-추가31 2-4: 홈은 인스탁스 시연 조사(다른 사업으로 바꿔도 홈은 그대로)
    if not s.get(sid):
        st.info("조사가 없음 · ① 조사 설정에서 만듦")
        return
    from axagent.ui import study_pages as SP

    SP._watch_new(s, sid)
    d, dd = _state(s, sid)
    h = dd["head"]
    left, right = st.columns([3, 2], vertical_alignment="center")
    left.markdown("<div style='font-size:32px;font-weight:800'>한국후지필름 <span style='color:#F0443A'>AX</span> Agent</div>"
                  f"<div class='dsh-sub'>{theme.esc(h['title'])} · 비노출 응답 {h['u']:,}명 · {h['updated']} 갱신"
                  + (f" · <b style='color:#F0443A'>방금 +{h['just']}</b>" if h.get("just") else "") + " " + SD.src_tag("가상") + "</div>",
                  unsafe_allow_html=True)
    with right, st.container(horizontal=True, horizontal_alignment="right", key="hm_pills"):   # H3-2: 알약 오른쪽 끝을 본문 오른쪽 끝에
        rk = st.radio("역할", list(ROLES), horizontal=True, key="hm_role", label_visibility="collapsed", width="content")
    role = ROLES[rk]
    st.markdown("<div class='hm-gap'></div>", unsafe_allow_html=True)              # H2-7: 설명 줄 아래 약 28px(C-추가33 되돌림)
    # 1 KPI와 핵심 지표(H2-2): 카드 여섯 같은 높이, KPI 카드 대 상태 카드 폭 1.8:1
    st.markdown(f"<div style='display:flex;align-items:baseline;gap:14px;margin-bottom:12px'><span class='hm-h' style='margin:0'>KPI와 핵심 지표</span>"
                f"<span class='dsh-sub'>{H.ROLE_LABEL[role]} KPI 3 · 상태 지표 3</span></div>", unsafe_allow_html=True)
    ks = H.kpis(s, sid, d["m"], dd.get("mp"), role)
    sts = H.status_tiles(s, sid, dd, d["m"], role, dd.get("rates"))
    cols = st.columns([1.8, 1.8, 1.8, 1, 1, 1])
    for i, (c, k) in enumerate(zip(cols[:3], ks)):
        with c, st.container(border=True, key=f"hmk_{i}", height=KPI_H):
            st.markdown(kpi_html(k), unsafe_allow_html=True)
            a_, b_ = kpi_foot(k)
            with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                st.markdown(a_, unsafe_allow_html=True, width="stretch")
                st.markdown(b_, unsafe_allow_html=True, width="content")
                if k.get("key") and st.button("근거", key=f"hmk_ev_{i}", type="tertiary"):
                    _open("metric", k["key"], s, sid, d["m"]) if not k.get("rep") else _open("post", None, s, sid, d["m"])
    for i, (c, t) in enumerate(zip(cols[3:], sts)):
        with c, st.container(border=True, key=f"hmt_{i}", height=KPI_H):
            val = t.get("text") or SD._fmt(t["value"])
            st.markdown(f"<div class='dsh-sub hm-one'>{theme.esc(t['name'])}</div><div style='font-size:28px;font-weight:800'>{val}</div>"
                        "<div class='dsh-sub' style='line-height:1.25'>" + "<br>".join(f"<span style='white-space:nowrap'>{theme.esc(x)}</span>" for x in t["sub"].split(" · "))
                        + "</div>", unsafe_allow_html=True)   # H3-3: '·'에서 줄을 나눠 잘리지 않게
    st.markdown("<div class='hm-sp'></div>", unsafe_allow_html=True)
    # 2 헤드라인 + 3 그래프(H2-1·H2-3): 61:39, 두 상자 같은 높이
    l2, r2 = st.columns([61, 39], gap="large")
    with l2:
        with st.container(key="hmrow_l2"), st.container(horizontal=True, vertical_alignment="center", gap="small"):
            st.markdown("<div class='hm-h' style='margin:0'>오늘의 헤드라인</div>", unsafe_allow_html=True, width="content")
            if st.button("▼", key="how_hm_head"):
                st.session_state["_how_hm"] = not st.session_state.get("_how_hm")
        if st.session_state.get("_how_hm"):
            st.markdown("<div class='dsh-how'><h4>전하는 내용</h4><p>오늘 가장 먼저 볼 변화 다섯 가지</p><h4>그래프 종류</h4><p>규칙으로 고른 한 줄 문장</p>"
                        "<h4>읽는 법</h4><p>오른쪽 칩은 근거 강도, 줄을 누르면 근거 서랍</p></div>", unsafe_allow_html=True)
        with st.container(border=True, key="hm_heads", height=BOX2):
            for i, x in enumerate(H.role_headlines(s, sid, dd, d["m"], role, dd.get("rates"))):
                a, b, c = st.columns([5, 1.1, 0.7], vertical_alignment="center")
                col = {"red": "#F0443A", "blue": "#4C8DFF"}.get(x["color"], "#F4F3F1")
                hl = f"<span style='color:{col}'>{theme.esc(x['hl'])}</span>" if x["hl"] else ""
                body = theme.esc(x["text"]) if x["hl"] or x["tag"] != "전후 판정" else f"<span style='color:{col}'>{theme.esc(x['text'])}</span>"
                a.markdown(f"<div style='display:flex;align-items:center;gap:12px;font-size:19px;font-weight:700;height:56px'><span class='hm-tag'>{x['tag']}</span>"
                           f"<span class='hm-one'>{hl}{body}</span></div>", unsafe_allow_html=True)
                b.markdown(f"<div style='text-align:right'>{_lv(x['level'])}</div>", unsafe_allow_html=True)
                with c, st.container(key=f"hmhl_{i}"):
                    if not x["card"]:
                        st.markdown("<div style='height:40px'></div>", unsafe_allow_html=True)   # 줄 높이를 같게
                    elif st.button("근거", key=f"hm_ev_{i}"):
                        _open(*x["card"], s, sid, d["m"])
    with r2:
        _carousel(dd, {"브랜딩": 0, "영업": 1, "MD": 2}[role])
    st.markdown("<div class='hm-sp'></div>", unsafe_allow_html=True)
    # 4 결정 카드와 이번 주 받을 것 + 5 고객층 지도(H2-4~6)
    l3, r3 = st.columns([61, 39], gap="large")
    with l3:
        _cards(s, sid, d, dd, role)
        _week(s, sid, role)
    with r3:
        og = dd.get("overall_gift")
        with st.container(key="hmrow_r3"), st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"<div class='hm-h' style='margin:0;white-space:nowrap'>고객층 지도 · 연말 선물 고려 · 전체 {round(100 * og) if og is not None else '—'}%</div>",
                        unsafe_allow_html=True, width="content")
            st.markdown("<div class='dsh-sub' style='text-align:right;white-space:nowrap'><span style='color:#B3261E'>■</span> 높음 "
                        "<span style='color:#2457B8'>■</span> 낮음 ⬚ 30명 미만</div>", unsafe_allow_html=True, width="stretch")
        with st.container(border=True, key="hm_mapbox", height=MAP_H):
            SD.grid(dd, s, sid, d["m"], title=False, legend=False)
    card = st.session_state.pop("_ev_card", None)
    if card:
        card["sid"] = sid
        SD.open_card(card)
