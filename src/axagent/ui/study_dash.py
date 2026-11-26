"""④ 주간 보고서 = 루틴 화면 (C-추가21 2회차, 시안 report_mock). 어두운 바탕, 글은 한 줄 요약만, 그림은 Altair.

근거 응답 ID와 부록은 화면에 두지 않는다. 숫자나 막대를 누르면 서랍(근거 패널)이 열린다.
"""

from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from axagent.study import dash
from axagent.ui import study_common as U
from axagent.ui import theme

BG, PANEL, LINE, TXT, SUB = "#0D0B0C", "#171415", "#262122", "#F4F3F1", "#A9A6A8"
CHIP = {"red": ("#B3261E33", "#F0443A"), "blue": ("#2457B833", "#4C8DFF"), "gray": ("#6E676933", "#6E6769")}
DOT = {"red": "#B3261E", "blue": "#2457B8", "gray": "#6E6769", "yellow": "#C9A227", "white": TXT}

CSS = f"""<style>
.stApp {{background-color:#09080A !important; color:{TXT};}} [data-testid="stAppViewContainer"], [data-testid="stHeader"] {{background:transparent !important}}
[data-testid="stAppViewContainer"] .block-container {{padding-top:1.2rem; max-width:1880px;}}
.stApp p, .stApp span, .stApp label, .stApp div {{color:{TXT};}}
.dsh-h1 {{font-size:28px;font-weight:800}} .dsh-meta {{font-size:17px;color:{SUB}}} .dsh-meta b {{color:{TXT}}}
.dsh-tile {{background:{PANEL};border:1px solid {LINE};border-radius:12px;padding:14px 18px;min-height:150px}}
.dsh-tl {{font-size:17px;color:{SUB}}} .dsh-big {{font-size:34px;font-weight:800;letter-spacing:-1px;line-height:1.15}}
.dsh-chip {{display:inline-block;margin-top:6px;font-size:16px;padding:3px 10px;border-radius:12px;border:1px solid;white-space:nowrap;max-width:100%;overflow:hidden;text-overflow:ellipsis}}
.dsh-pt {{font-size:23px;font-weight:800;color:#F4F3F1}} .dsh-sub {{font-size:16px;color:{SUB}}}
.dsh-verdict {{font-size:16px;padding:4px 12px;border-radius:12px;background:#6E676944;border:1px solid #6E6769;float:right}}
.dsh-al {{display:flex;gap:12px;align-items:center;padding:10px 0;border-top:1px solid {LINE};font-size:17px}}
.dsh-dot {{width:12px;height:12px;border-radius:6px;flex:none}} .dsh-q {{font-size:18px}} .dsh-qs {{font-size:16px;color:{SUB}}}
.dsh-sum {{font-size:18px;margin:2px 0 6px 0}}
[data-testid="stVerticalBlockBorderWrapper"], .stApp [class*="st-key-card-"] {{background:{PANEL} !important;border-color:{LINE} !important;border-radius:12px;color:{TXT}}}
.stApp [class*="st-key-card-"] * {{color:{TXT}}}
.stApp [data-testid="stAlert"] p, .stApp [data-testid="stAlert"] div, .stApp [data-testid="stAlertContainer"] * {{color:{TXT} !important}}
.stApp [data-testid="stAlertContainer"] {{background:#241E1F !important;border:1px solid #5A5254 !important}}
[data-testid="stElementToolbar"] {{display:none !important}}
.stApp button p {{font-size:16px}}
.stApp [data-testid="stCaptionContainer"], .stApp [data-testid="stCaptionContainer"] p, .stApp summary p, .stApp summary span,
.stApp [data-testid="stExpander"] p, .stApp [data-testid="stMarkdownContainer"] p {{font-size:16px !important}}
.stApp [data-testid="stRadio"] label p, .stApp [data-testid="stRadio"] div p {{font-size:17px !important}}
.stApp [data-testid="stSelectbox"] div, .stApp [data-testid="stSelectbox"] input {{font-size:16px !important}}
[data-testid="stAppViewContainer"] .block-container, [data-testid="stMainBlockContainer"] {{padding-top:4.6rem !important}}
.stApp h3 {{font-size:20px !important}}
.stApp [style*="font-size: .6"], .stApp [style*="font-size:.6"], .stApp [style*="font-size: .7"], .stApp [style*="font-size:.7"], .stApp [style*="font-size: .8"], .stApp [style*="font-size:.8"], .stApp [style*="font-size: .9"], .stApp [style*="font-size:.9"], .stApp [style*="font-size: 0.6"], .stApp [style*="font-size:0.6"], .stApp [style*="font-size: 0.7"], .stApp [style*="font-size:0.7"], .stApp [style*="font-size: 0.8"], .stApp [style*="font-size:0.8"], .stApp [style*="font-size: 0.9"], .stApp [style*="font-size:0.9"], .stApp [style*="font-size: 10px"], .stApp [style*="font-size:10px"], .stApp [style*="font-size: 11px"], .stApp [style*="font-size:11px"], .stApp [style*="font-size: 12px"], .stApp [style*="font-size:12px"], .stApp [style*="font-size: 13px"], .stApp [style*="font-size:13px"], .stApp [style*="font-size: 14px"], .stApp [style*="font-size:14px"], .stApp [style*="font-size: 15px"], .stApp [style*="font-size:15px"] {{font-size:16px !important}}
.stApp input, .stApp textarea, .stApp [data-baseweb="input"] *, .stApp [data-baseweb="select"] * {{font-size:16px !important}}
.stApp [data-testid="stTab"] p {{font-size:18px !important}}
[role="dialog"] button p, [role="dialog"] input, [role="dialog"] [data-testid="stMarkdownContainer"] p {{font-size:17px !important}}
[role="dialog"] {{background:{PANEL} !important}}
[class*="st-key-how_"] button {{width:30px;height:30px;min-height:30px;padding:0;border:2px solid #8A8385 !important;border-radius:5px;background:transparent}}
[class*="st-key-how_"][class*="_on"] button {{background:{TXT} !important;border-color:{TXT} !important}}
[class*="st-key-how_"][class*="_on"] button p {{color:{BG} !important}}
[class*="st-key-how_"] button p {{font-size:14px !important;line-height:1}}
.dsh-how {{border:1.5px solid #4A4345;border-radius:10px;padding:12px 16px;margin:6px 0 12px;background:#191617}}
.dsh-how h4 {{font-size:16px;color:{SUB};font-weight:700;margin:8px 0 2px}} .dsh-how h4:first-child {{margin-top:0}}
.dsh-how p {{font-size:16px;line-height:1.5;margin:0}}
[class*="st-key-cell_"] button {{width:100%;height:84px;border-radius:8px;justify-content:flex-start;text-align:left;padding:8px 12px;border:0}}
[class*="st-key-cell_"] button p {{font-size:16px !important;text-align:left;margin:0}}
[class*="st-key-cell_"] button strong {{font-size:26px;font-weight:800}}
[class*="st-key-cell_r1"] button {{background:#B3261E !important}} [class*="st-key-cell_r2"] button {{background:#5E2522 !important}}
[class*="st-key-cell_b1"] button {{background:#2457B8 !important}} [class*="st-key-cell_b2"] button {{background:#223558 !important}}
[class*="st-key-cell_g"] button {{background:#2A2526 !important}}
[class*="st-key-cell_x"] button {{background:transparent !important;border:2px dashed #5A5254 !important}}
[class*="st-key-cell_x"] button strong {{color:{SUB}}}
[class*="st-key-tile_"] {{min-height:330px}}
.dsh-gap {{height:12px}}
[class*="st-key-tilebig_"] button {{padding:0;min-height:0;justify-content:flex-start}}
.stApp [class*="st-key-tilebig_"] button [data-testid="stMarkdownContainer"] p {{font-size:34px !important;font-weight:800 !important;
letter-spacing:-1px;color:{TXT} !important;line-height:1.15}}
.stApp [data-testid="stSlider"] {{margin-bottom:14px}}
.stApp [data-testid="stExpander"] {{margin-top:12px}}
.stApp [data-testid="stDateInput"] *, .stApp [data-testid="stNumberInput"] *, .stApp [data-baseweb="tag"] * {{font-size:16px !important}}
.stApp [data-testid="stRadio"] [role="radiogroup"] {{gap:8px}}
.stApp [data-testid="stRadio"] [role="radiogroup"] label {{border:1px solid #3A3234;border-radius:20px;padding:6px 16px;margin:0}}
.stApp [data-testid="stRadioOption"] > div > div:not([data-testid="stMarkdownContainer"]) {{display:none !important}}
.stApp [data-testid="stRadioOption"][data-selected="true"] {{background:{TXT}}}
.stApp [data-testid="stRadioOption"][data-selected="true"] p {{color:{BG} !important;font-weight:700}}
.stApp [data-testid="stVerticalBlock"] {{gap:0.6rem}}
</style>"""


HOW = {
    "tile": ("이 지표의 지금 값과 조사 기간 동안의 움직임", "날짜별 누적 값 선 그래프. 가로축 날짜, 세로축 비율",
             "선이 평평해지면 값이 자리 잡은 상태. 아래 칩은 비교 대상(캠페인 전 회차)과의 판정. 두 값의 95% 구간이 겹치면 '차이 없음'"),
    "big": ("캠페인을 보지 않은 사람 중 인스탁스를 가장 먼저 떠올린 비율과 캠페인 전후 변화",
            "날짜별 누적 비율 선. 회색 띠는 95% 구간, 점선은 참고값(있을 때), 아래 막대는 날짜별 응답 수, 세로 점선 오른쪽 빨간 점은 캠페인 후 값",
            "띠가 좁을수록 값이 확실함. 빨간 점의 구간이 캠페인 전 띠와 떨어져 있으면 상승이나 하락. '최소 +1.6%p'는 차이의 95% 구간 아래 끝"),
    "grid": ("어떤 고객층이 인스탁스를 연말 선물로 더 고려하는지", "사용 경험과 연말 계획으로 나눈 12칸 표. 칸마다 그 고객층의 선물 고려 비율과 응답 수",
             "빨강은 전체 {overall}보다 확실히 높은 고객층, 파랑은 확실히 낮은 고객층, 회색은 차이를 판단할 수 없는 고객층. 색이 진할수록 차이가 큼. "
             "점선 칸은 응답 30명 미만. 칸을 누르면 근거 서랍이 열림"),
    "voice": ("주관식 답을 묶었을 때 어떤 순간이 가장 많이 나왔는지", "묶음별 비율 가로 막대. 막대 끝 가로선은 95% 구간. 오른쪽은 대표 원문",
              "막대가 길수록 많이 나온 순간. 구간이 겹치는 두 묶음은 순위를 단정하지 않음. 따옴표 안 글은 고객이 쓴 그대로"),
    "sales": ("캠페인 접점 매출이 비교 접점보다 더 올랐는지",
              "주별 매출 선 두 개. 빨강은 캠페인 접점, 회색은 비교 접점. 세로선은 캠페인 시작, 아래 막대는 주별 주문 수. 가상 판매 자료",
              "캠페인 전에는 두 선이 같이 움직임. 캠페인 뒤 빨간 선이 회색 선보다 더 오른 만큼이 캠페인 효과. 계절 흐름은 두 선에 같이 들어 있어 효과에서 빠짐"),
    "md": ("선물을 고려하는 사람이 원하는 구성과 금액대", "항목별 비율 가로 막대",
           "가장 긴 막대가 첫 기획 구성 후보. 금액 구간은 세트 가격대를 정할 때 씀. 구간이 겹치는 항목끼리는 순위를 단정하지 않음"),
    "evbar": ("이 고객층 값이 전체와 확실히 다른지", "가로 구간 막대. 흰 점은 이 고객층 값, 색 막대는 95% 구간, 점선은 전체 값",
              "색 막대가 점선에 닿지 않으면 전체와 확실히 다름. 닿으면 판단 불가"),
    "alerts": ("지금 확인할 만한 고객층, 새 단서, 근거 부족 칸과 안건 대기 질문", "점과 한 줄 목록. 빨강 높음, 파랑 낮음, 회색 판단 불가나 참고",
               "빨강과 파랑 줄은 근거 서랍에서 근거를 확인한 뒤 기획안 타깃으로 넣음. 근거 부족 줄은 확인 질문을 다음 회차에 붙임"),
}


def title_how(key: str, title: str, kind: str, right: str = "", **fill) -> None:
    """그래프 제목 오른쪽 읽는 법 버튼(정사각형 테두리 안 아래 삼각형). 누르면 제목 아래 읽는 법 상자가 펼쳐지고 다시 누르면 접힘."""
    sk = f"_how_{key}"
    on = bool(st.session_state.get(sk))
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):   # C-추가27 U-4: 버튼은 제목 바로 오른쪽(약 8px)
        st.markdown(f"<div class='dsh-pt' style='white-space:nowrap'>{theme.esc(title)}</div>", unsafe_allow_html=True, width="content")
        if st.button("▼", key=f"how_{key}_{'on' if on else 'off'}"):
            st.session_state[sk] = not on
            st.rerun()
        if right:
            st.markdown(f"<div class='dsh-sub' style='text-align:right;white-space:nowrap'>{right}</div>", unsafe_allow_html=True,
                        width="stretch")
    if on:
        a, b, c = HOW[kind]
        c = c.format(**fill) if fill else c
        st.markdown(f"<div class='dsh-how'><h4>전하는 내용</h4><p>{theme.esc(a)}</p><h4>그래프 종류</h4><p>{theme.esc(b)}</p>"
                    f"<h4>읽는 법</h4><p>{theme.esc(c)}</p></div>", unsafe_allow_html=True)


def _fmt(t: dict) -> str:
    v = t.get("value")
    if v is None:
        return "—"
    if t.get("unit") == "money":
        if v >= 1e8:
            return f"{v / 1e8:.2f}억 원"
        return f"{v / 1e4:,.0f}만 원" if v >= 1e6 else f"{v / 1e4:.1f}만 원"
    return f"{v * 100:.1f}%" if v < 0.995 or t.get("unit") == "pct" else f"{v:,.0f}"


def _cfg(ch: alt.Chart) -> alt.Chart:
    return (ch.configure(background="transparent").configure_view(strokeWidth=0)
            .configure_axis(labelColor=SUB, titleColor=SUB, gridColor=LINE, domainColor=LINE, tickColor=LINE, labelFontSize=16, titleFontSize=16)
            .configure_text(color=TXT, fontSize=16))


def _spark(vals: list[float], xs: list[str] | None = None, money: bool = False) -> alt.Chart | None:
    """지표 카드 작은 선 그래프: 가로축 첫날과 마지막 날, 세로축 최소와 최대(눈금 글자 16px)."""
    if len(vals) < 2:
        return None
    n = len(vals)
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * 0.15 or (abs(hi) * 0.05 or 0.01)
    df = pd.DataFrame({"i": range(n), "v": vals})
    xs = xs or ["", ""]
    fmt = "~s" if money else ".0%"
    x = alt.X("i:Q", title=None, scale=alt.Scale(domain=[0, n - 1], nice=False),
              axis=alt.Axis(values=[0, n - 1], labelExpr=f"datum.value == 0 ? '{xs[0]}' : '{xs[-1]}'", grid=False, ticks=False,
                            labelFontSize=16, labelColor=SUB, domain=True, domainColor="#8A8385", domainWidth=1.2, labelOverlap=False, labelPadding=6,
                            labelAlign="center", labelBound=True))
    y = alt.Y("v:Q", title=None, scale=alt.Scale(domain=[lo - pad, hi + pad], nice=False, zero=False),
              axis=alt.Axis(values=[lo, hi], format=fmt, grid=False, ticks=False, labelFontSize=16, labelColor=SUB, domain=True,
                            domainColor="#8A8385", domainWidth=1.2, labelPadding=6, minExtent=44, labelOverlap=False))
    line = alt.Chart(df).mark_line(color="#F4F3F1", strokeWidth=2.5, interpolate="linear").encode(x=x, y=y)
    end = alt.Chart(df.iloc[[-1]]).mark_point(color="#F4F3F1", filled=True, size=40).encode(x=x, y=y)
    return _cfg(alt.layer(line, end).properties(width="container", height=90, padding={"left": 4, "right": 22, "top": 6, "bottom": 2}))


def tiles(d: dict) -> None:
    """지표 카드: 제목 줄(읽는 법 버튼), 큰 숫자, 작은 선 그래프(축), 칩, 응답 수. 카드 높이 모두 같게. 카드 어디를 눌러도 근거 서랍."""
    cols = st.columns(len(d["tiles"]))
    for i, (c, t) in enumerate(zip(cols, d["tiles"])):
        with c, st.container(border=True, key=f"tile_{i}"):
            bg, fg = CHIP.get(t.get("chip_kind", "gray"), CHIP["gray"])
            title_how(f"tile{i}", t["name"].replace("인스탁스 ", ""), "tile")
            big_clicked = st.button(_fmt(t), key=f"tilebig_{i}", type="tertiary")          # 큰 숫자를 눌러도 근거 서랍
            sp = _spark(t.get("spark") or [], t.get("spark_x"), money=t.get("unit") == "money")
            if sp is not None:
                st.altair_chart(sp, use_container_width=True)
            else:
                st.markdown("<div style='height:98px'></div>", unsafe_allow_html=True)
            st.markdown(f"<span class='dsh-chip' style='background:{bg};border-color:{fg};color:{TXT}'>{theme.esc(t.get('chip') or '')}</span>",
                        unsafe_allow_html=True)
            label = f"응답 {t['den']:,}명" if t.get("den") else ("가상 판매 자료" if t.get("virtual") else (t.get("label") or "근거"))
            if (st.button(label, key=f"ev_tile_{t['key']}", type="tertiary") or big_clicked) and t.get("den"):
                from axagent.study import evidence as E

                st.session_state["_ev_card"] = E.metric_card(U.ss(), d["sid"], d["m"], t["key"], t["name"],
                                                             {"num": t.get("num"), "den": t["den"],
                                                              **dict(zip(("p", "lo", "hi"), dash.wilson(t.get("num") or 0, t["den"])))})


def big_chart(d: dict) -> alt.Chart:
    """대표 KPI 일별 누적(직선)과 95% 구간 띠, 참고값 점선(있을 때), 일별 비노출 응답 막대. 사후 값은 선과 잇지 않고 캠페인 세로선 뒤 떨어진 점과 구간 막대."""
    s = pd.DataFrame([x for x in d["big"]["series"] if x["p"] is not None])
    s["day"] = s["date"].str[5:].str.replace("-", "/")
    order = list(s["day"])
    post = d["big"].get("post")
    if post:
        order += ["캠페인", "캠페인 후"]
    x = alt.X("day:N", sort=order, title=None, axis=alt.Axis(labelAngle=0, domainColor="#6B6466", labelFontSize=16))
    hi_all = [float(s["hi"].max())] + ([post["hi"]] if post else [])
    ymax = max(0.3, max(hi_all) + 0.03)
    ysc = alt.Scale(domain=[0, ymax])
    y = alt.Y("p:Q", title="비율(%)", scale=ysc, axis=alt.Axis(format="%", orient="left", tickCount=4, domainColor="#6B6466", labelFontSize=16,
                                                             minExtent=72, titleFontSize=16))
    base = alt.Chart(s)
    band = base.mark_area(color="#E9E6E7", opacity=0.13, interpolate="linear").encode(x=x, y=alt.Y("lo:Q", scale=ysc), y2="hi:Q")
    line = base.mark_line(color="#E9E6E7", strokeWidth=3, interpolate="linear", point=alt.OverlayMarkDef(color="#E9E6E7", size=60)).encode(
        x=x, y=y, tooltip=[alt.Tooltip("p:Q", format=".1%", title="누적"), alt.Tooltip("lo:Q", format=".1%"), alt.Tooltip("hi:Q", format=".1%")])
    layers = [band, line]
    if d["big"].get("ref") is not None:
        ref = pd.DataFrame({"r": [d["big"]["ref"]]})
        layers.append(alt.Chart(ref).mark_rule(color=SUB, strokeDash=[8, 6], strokeWidth=2).encode(y=alt.Y("r:Q", scale=ysc)))
    if post:
        col = {"red": "#F0443A", "blue": "#4C8DFF"}.get(d["big"].get("post_kind"), SUB)
        pdf_ = pd.DataFrame([{"day": "캠페인 후", "p": post["p"], "lo": post["lo"], "hi": post["hi"], "w": d["big"].get("post_word", ""),
                              "v": f"캠페인 후 {post['p'] * 100:.1f}%"}])
        cs = pd.DataFrame({"day": ["캠페인"], "t": ["캠페인"]})
        layers.append(alt.Chart(cs).mark_rule(color=SUB, strokeDash=[4, 4], strokeWidth=1.5).encode(x=alt.X("day:N", sort=order)))
        layers.append(alt.Chart(pdf_).mark_rule(color=col, strokeWidth=3).encode(x=alt.X("day:N", sort=order), y=alt.Y("lo:Q", scale=ysc), y2="hi:Q"))
        layers.append(alt.Chart(pdf_).mark_point(color=col, filled=True, size=120).encode(x=alt.X("day:N", sort=order), y=alt.Y("p:Q", scale=ysc)))

    top = alt.layer(*layers).properties(height=230, width="container")
    bars_df = s
    xb = alt.X("day:N", sort=order, title=None, scale=alt.Scale(domain=order), axis=alt.Axis(labels=False, ticks=False, domain=False))
    bars = alt.Chart(bars_df).mark_bar(color="#3A3234", size=44).encode(x=xb, y=alt.Y("n_day:Q", title="응답 수", axis=alt.Axis(
        labels=False, ticks=False, domain=False, grid=False, minExtent=72, titleFontSize=16)))
    btxt = alt.Chart(bars_df).mark_text(dy=-10, fontSize=16, color=SUB).encode(x=xb, y="n_day:Q", text="n_day:Q")
    bottom = alt.layer(bars, btxt).properties(height=70, width="container")
    return _cfg(top), _cfg(bottom)


def big_legend(d: dict) -> str:
    """큰 차트 글자는 선과 겹치지 않게 그래프 밖 범례 줄로."""
    s_ = [x for x in d["big"]["series"] if x["p"] is not None]
    parts = []
    if s_:
        parts.append(f"<span style='color:{TXT}'>━ 캠페인 전 누적 {s_[-1]['p'] * 100:.1f}%</span>")
    if d["big"].get("ref") is not None:
        parts.append(f"<span>┄ 참고값 {d['big']['ref'] * 100:.1f}%</span>")
    post = d["big"].get("post")
    if post:
        col = {"red": "#F0443A", "blue": "#4C8DFF"}.get(d["big"].get("post_kind"), SUB)
        parts.append(f"<span style='color:{col}'>● 캠페인 후 {post['p'] * 100:.1f}% · {theme.esc(d['big'].get('post_word', ''))}</span>")
    return f"<div class='dsh-sub' style='display:flex;gap:22px;flex-wrap:wrap'>{''.join(parts)}</div>"


def sales_chart(d: dict) -> alt.Chart:
    """영업 탭: 주별 매출 두 선(캠페인 접점, 비교 접점, 가상), 캠페인 세로선, 아래 주문 수 막대."""
    rs = pd.DataFrame(d["sales_weeks"] or [])
    rs["주"] = rs["주 시작"].str[5:].str.replace("-", "/")
    order = list(dict.fromkeys(rs["주"]))
    x = alt.X("주:N", sort=order, title=None, axis=alt.Axis(labelAngle=0, labelFontSize=16, domainColor="#6B6466"))
    color = alt.Color("구분:N", scale=alt.Scale(domain=["캠페인 접점", "비교 접점"], range=["#F0443A", SUB]),
                      legend=None)
    line = alt.Chart(rs).mark_line(strokeWidth=3, interpolate="linear", point=True).encode(
        x=x, y=alt.Y("매출:Q", title="주 매출(원)", axis=alt.Axis(format="~s", orient="left", tickCount=4, labelFontSize=16, domainColor="#6B6466",
                                                              minExtent=72, titleFontSize=16)),
        color=color)
    first_during = rs[rs["기간"] == "캠페인 중"]["주"].iloc[0] if (rs["기간"] == "캠페인 중").any() else None
    layers = [line]
    if first_during:
        layers.append(alt.Chart(pd.DataFrame({"주": [first_during]})).mark_rule(color=SUB, strokeDash=[4, 4], xOffset=-40).encode(
            x=alt.X("주:N", sort=order)))
    top = alt.layer(*layers).properties(height=230, width="container")
    bars = alt.Chart(rs).mark_bar(size=20).encode(x=alt.X("주:N", sort=order, axis=None), xOffset="구분:N",
                                                 y=alt.Y("주문 수:Q", title="주문 수", axis=alt.Axis(labels=False, ticks=False, domain=False, grid=False,
                                                                                               minExtent=72, titleFontSize=16)),
                                                 color=alt.Color("구분:N", scale=alt.Scale(domain=["캠페인 접점", "비교 접점"],
                                                                                         range=["#B3261E", "#3A3234"]), legend=None))
    return _cfg(top), _cfg(bars.properties(height=70, width="container"))


def md_chart(d: dict):
    """MD 탭: 원하는 구성과 금액 구간 막대(연말 계획 있는 비노출 응답)."""
    def bars(rows: list[dict], title: str) -> alt.Chart:
        df = pd.DataFrame([{"보기": r["option"], "p": r.get("p") or 0, "n": r.get("num", 0)} for r in rows])
        if df.empty:
            df = pd.DataFrame({"보기": ["응답 없음"], "p": [0.0], "n": [0]})
        df["lab"] = (df["p"] * 100).round().astype(int).astype(str) + "%"
        y = alt.Y("보기:N", sort="-x", title=None, axis=alt.Axis(labelFontSize=17, labelColor=TXT, labelLimit=160))
        b = alt.Chart(df).mark_bar(color="#5A5254", cornerRadius=3, size=24).encode(x=alt.X("p:Q", axis=None), y=y)
        t = alt.Chart(df).mark_text(align="left", dx=8, fontSize=17, fontWeight="bold", color=TXT).encode(x="p:Q", y=y, text="lab:N")
        return _cfg(alt.layer(b, t).properties(width="container", height=230, padding={"right": 50},
                                               title=alt.TitleParams(title, fontSize=18, color=TXT, anchor="start", offset=14)))
    return bars(d["md"]["P1"], "원하는 구성"), bars(d["md"]["P2"], "선물 하나 금액 구간")


def treemap_chart(d: dict) -> alt.Chart:
    W, H = 600, 300
    lay = dash.treemap(d["boxes"], W - 140, H)
    df = pd.DataFrame([{**b, "x0": 140 + b["x"] + 2, "x1": 140 + b["x"] + b["w"] - 2, "y0": b["y"] + 2, "y1": b["y"] + b["h"] - 2,
                        "lab": f"{b['purpose'].replace('선물용', '선물').replace('본인용', '본인')} · {b['label_n']}명",
                        "val": f"{round(100 * b['p'])}%" if b["p"] is not None else "—", "key": f"{b['state']}|{b['purpose']}"} for b in lay])
    sel = alt.selection_point(fields=["key"], name="box")
    xs = alt.Scale(domain=[0, W], range=[0, W])
    ys = alt.Scale(domain=[0, H], range=[0, H], reverse=False)
    rect = alt.Chart(df).mark_rect(cornerRadius=3).encode(
        x=alt.X("x0:Q", scale=xs, axis=None), x2="x1:Q", y=alt.Y("y0:Q", scale=ys, axis=None), y2="y1:Q",
        color=alt.Color("color:N", scale=None), tooltip=["state:N", "purpose:N", "n:Q", "val:N"]).add_params(sel)
    df["lab"] = df.apply(lambda r: (f"{r['purpose'].replace('선물용', '선물').replace('본인용', '본인')} · {r['label_n']}명" if r["w"] > 120
                                    else f"{r['label_n']}명"), axis=1)
    big = df[(df["w"] > 56) & (df["h"] > 48)]
    t1 = alt.Chart(big).mark_text(align="left", baseline="top", dx=8, dy=6, fontSize=16, color=TXT).encode(
        x=alt.X("x0:Q", scale=xs), y=alt.Y("y0:Q", scale=ys), text="lab:N")
    t2 = alt.Chart(big).mark_text(align="left", baseline="top", dx=8, dy=28, fontSize=21, fontWeight="bold", color=TXT).encode(
        x=alt.X("x0:Q", scale=xs), y=alt.Y("y0:Q", scale=ys), text="val:N")
    rows = df.groupby("state").agg(y0=("y0", "min"), y1=("y1", "max")).reset_index()
    rows["ym"] = (rows["y0"] + rows["y1"]) / 2
    rl = alt.Chart(rows).mark_text(align="left", fontSize=16, color=SUB).encode(x=alt.value(0), y=alt.Y("ym:Q", scale=ys), text="state:N")
    return _cfg(alt.layer(rect, t1, t2, rl).properties(width=W, height=H))


def cell_class(b: dict, overall: float | None) -> tuple[str, str]:
    """칸 색(빨강·파랑 두 단계, 회색, 30명 미만 점선)과 아래 줄."""
    den, p = b.get("den") or 0, b.get("p")
    if den < 30 or p is None:
        return "x", f"{den}명 · 판단 불가"
    diff = (p - overall) * 100 if overall is not None else 0
    if b["color"] == dash.RED:
        return ("r1" if diff >= 15 else "r2"), f"{den:,}명 · {diff:+.0f}%p"
    if b["color"] == dash.BLUE:
        return ("b1" if diff <= -15 else "b2"), f"{den:,}명 · {diff:+.0f}%p"
    return "g", f"{den:,}명"


GRID_LEGEND = ("<span style='color:#B3261E'>■</span> 전체보다 높음 &nbsp; <span style='color:#2457B8'>■</span> 전체보다 낮음 &nbsp; "
               "<span style='color:#3B3537'>■</span> 판단 불가 &nbsp; ⬚ 30명 미만")


def grid(d: dict, s, sid: str, m: dict, title: bool = True, legend: bool = True) -> None:
    """고객층 지도: 같은 크기 12칸 표(세로 사용 경험 넷, 가로 연말 계획 셋). 칸 어디를 눌러도 근거 서랍. 홈은 제목을 상자 밖에(title=False)."""
    og = d.get("overall_gift")
    if title:
        title_how("grid", "고객층 지도 · 누가 연말 선물로 고려하나", "grid", right=f"전체 {round(100 * og) if og is not None else '—'}%",
                  overall=f"{round(100 * og)}%" if og is not None else "")
    reds = sorted([b for b in d["boxes"] if b["color"] == dash.RED and (b.get("den") or 0) >= 30], key=lambda b: -(b["p"] or 0))
    if reds and og is not None and title:
        b0 = reds[0]
        st.markdown(f"<div style='font-size:18px;font-weight:700;margin:4px 0 8px'><span style='color:#F0443A'>{theme.esc(b0['state'])} × "
                    f"{theme.esc(b0['purpose'])} {round(100 * b0['p'])}%</span> · 전체보다 {round(100 * (b0['p'] - og))}%p 높음</div>",
                    unsafe_allow_html=True)
    hc = st.columns([0.78, 1, 1, 1], gap="small")
    hc[0].markdown("<div class='dsh-sub' style='text-align:right;padding-right:12px'>사용 경험</div>", unsafe_allow_html=True)
    for j, pur in enumerate(dash.PURPOSES):
        hc[j + 1].markdown(f"<div class='dsh-sub' style='text-align:center'>{pur}</div>", unsafe_allow_html=True)
    for i, stt in enumerate(dash.STATES):
        rc = st.columns([0.78, 1, 1, 1], vertical_alignment="center", gap="small")
        rc[0].markdown(f"<div style='font-size:16px;text-align:right;padding-right:12px;white-space:nowrap'>{stt}</div>", unsafe_allow_html=True)
        for j, pur in enumerate(dash.PURPOSES):
            b = next((x for x in d["boxes"] if x["state"] == stt and x["purpose"] == pur), {"den": 0, "p": None, "color": dash.GRAY})
            cls, sub = cell_class(b, og)
            big = f"{round(100 * b['p'])}%" if b.get("p") is not None else "—"
            if rc[j + 1].button(f"**{big}**  \n{sub}", key=f"cell_{cls}_{i}_{j}", use_container_width=True):
                from axagent.study import evidence as E

                st.session_state["_ev_card"] = E.box_card(s, sid, m, stt, pur)
    if legend or title:
        st.markdown(("<div class='dsh-sub' style='margin-top:8px;text-align:center'>가로 연말 계획 · 세로 사용 경험 · 칸 숫자는 선물 고려 비율</div>" if title else "")
                    + "<div class='dsh-sub' style='margin-top:6px;white-space:nowrap'><span style='color:#B3261E'>■</span> 전체보다 높음 &nbsp; <span style='color:#2457B8'>■</span>"
                    " 전체보다 낮음 &nbsp; <span style='color:#3B3537'>■</span> 차이 판단 불가 &nbsp; ⬚ 응답 30명 미만</div>", unsafe_allow_html=True)


def voices_chart(d: dict) -> alt.Chart:
    df = pd.DataFrame(d["voices"])
    if df.empty:
        return _cfg(alt.Chart(pd.DataFrame({"a": []})).mark_point())
    df["lab"] = (df["p"] * 100).round().astype(int).astype(str) + "%"
    y = alt.Y("name:N", sort=list(df["name"]), title=None, axis=alt.Axis(labelFontSize=17, labelColor=TXT, labelLimit=140))
    xs = alt.Scale(domain=[0, max(0.6, float(df["hi"].max()) + 0.08)])
    sel = alt.selection_point(fields=["cid"], name="voice")
    bar = alt.Chart(df).mark_bar(color="#5A5254", cornerRadius=3, size=24).encode(x=alt.X("p:Q", scale=xs, axis=None), y=y).add_params(sel)
    ci = alt.Chart(df).mark_rule(color="#E9E6E7", strokeWidth=2).encode(x=alt.X("lo:Q", scale=xs), x2="hi:Q", y=y)
    txt = alt.Chart(df).mark_text(align="left", dx=8, fontSize=17, fontWeight="bold", color=TXT).encode(x=alt.X("hi:Q", scale=xs), y=y, text="lab:N")
    return _cfg(alt.layer(bar, ci, txt).properties(width="container", height=200, padding={"right": 40}))


def render(s, sid: str, data: dict, role: str, stage: str = "기준선") -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    m = data["m"]
    d = dash.build(s, sid, m, role, stage=stage)
    d["sid"], d["m"] = sid, m
    h = d["head"]
    c1, c2, c3 = st.columns([3.2, 1.6, 3.2])
    c1.markdown(f"<div class='dsh-h1'>{theme.esc(h['title'])}</div><div class='dsh-sum'>{theme.esc(d['summary'])}</div>", unsafe_allow_html=True)
    c3.markdown(f"<div class='dsh-meta' style='text-align:right;padding-top:10px'>비노출 <b>{h['u']}</b> · 전체 <b>{h['total']}</b> · "
                f"오늘 <b>+{h['today']}</b>" + (f" · <b style='color:#F0443A'>방금 +{h['just']}</b>" if h.get("just") else "")
                + f" · {h['updated']} 갱신" + (" · 가상 응답" if h.get("virtual") else "")
                + ("<br>" + " · ".join(f"{k} {v:,}" for k, v in (h.get("versions") or {}).items()) if h.get("versions") else "") + "</div>",
                unsafe_allow_html=True)
    tiles(d)
    left, right = st.columns([1.55, 1])
    with left:
        with st.container(border=True, key="panel_big"):
            if d["big"].get("post") and stage == "사후":
                d["big"]["verdict"] = f"캠페인 전 대비 {d['big'].get('post_word', '')}"
            if role == "영업" and d.get("sales_weeks"):
                title_how("sales", "주별 매출 · 캠페인 접점과 비교 접점", "sales", right=src_tag("가상"))
                top, bottom = sales_chart(d)
                st.altair_chart(top, use_container_width=True)
                st.altair_chart(bottom, use_container_width=True)
                st.markdown(f"<div class='dsh-sub'><span style='color:#F0443A'>━ 캠페인 접점</span> &nbsp; <span>━ 비교 접점</span> &nbsp; ┆ 캠페인 시작 "
                            f"&nbsp; 막대 주별 주문 수</div>", unsafe_allow_html=True)
            elif role == "MD" and d.get("md"):
                title_how("md", "연말에 산다면 · 구성과 금액", "md")
                ca, cb = st.columns(2)
                c1_, c2_ = md_chart(d)
                ca.altair_chart(c1_, use_container_width=True)
                cb.altair_chart(c2_, use_container_width=True)
            else:
                v = d["big"].get("verdict")
                title_how("big", "인스탁스 최초 상기율 · 비노출 누적", "big")
                if v:
                    st.markdown(f"<span class='dsh-chip' style='border-color:#6E6769'>{theme.esc(v)}</span> "
                                + (src_tag("참고 자료") if "참고값" in v else ""), unsafe_allow_html=True)
                top, bottom = big_chart(d)
                st.altair_chart(top, use_container_width=True)
                st.altair_chart(bottom, use_container_width=True)
                st.markdown(big_legend(d), unsafe_allow_html=True)
    with right:
        with st.container(border=True, key="panel_grid"):
            grid(d, s, sid, m)
    left, right = st.columns([1.55, 1])
    with left:
        with st.container(border=True, key="panel_voice"):
            title_how("voice", "고객의 말 · 연말에 남기고 싶은 순간", "voice")
            a, b = st.columns([1.1, 1])
            with a:
                evv = st.altair_chart(voices_chart(d), use_container_width=True, on_select="rerun", key="dsh_voice")
            with b:
                for q in d["quotes"]:
                    hl = "border-left:4px solid #F0443A;padding-left:10px;" if q.get("fresh") else ""
                    st.markdown(f"<div class='dsh-q' style='margin-top:14px;{hl}'>“{theme.esc(q['text'])}”</div>"
                                f"<div class='dsh-qs'>{theme.esc(q['cluster'])} · 응답 {q['id']}" + ("" if q["verbatim"] else " · 원문 불일치") + "</div>",
                                unsafe_allow_html=True)
                st.markdown(f"<div class='dsh-qs' style='margin-top:14px'>주관식 {d['voice_n']:,}건 · 고정 코드북 분류 · 막대는 95% 구간</div>",
                            unsafe_allow_html=True)
            pv = ((evv or {}).get("selection") or {}).get("voice") if hasattr(evv, "get") else None
            if pv and pv[0].get("cid") != st.session_state.get("_ev_last_voice"):
                from axagent.study import evidence as E

                st.session_state["_ev_last_voice"] = pv[0].get("cid")
                st.session_state["_ev_card"] = E.cluster_card(s, sid, m, pv[0].get("cid"))
            elif not pv:
                st.session_state.pop("_ev_last_voice", None)
    with right:
        with st.container(border=True, key="panel_alerts"):
            title_how("alerts", "알림", "alerts", right=f"오늘 {h['updated']}")
            for a_ in d["alerts"]:
                hl = "background:#F0443A22;border:1px solid #F0443A;border-radius:8px;padding:4px 8px;" if a_.get("fresh") else ""
                st.markdown(f"<div class='dsh-al' style='{hl}'><span class='dsh-dot' style='background:{DOT.get(a_['kind'], SUB)}'></span>"
                            f"<span style='width:300px'>{theme.esc(a_['title'])}</span><span style='color:{TXT if a_.get('fresh') else SUB}'>"
                            f"{theme.esc(a_['value'])}</span></div>", unsafe_allow_html=True)
    card = st.session_state.pop("_ev_card", None)
    if card:
        card["sid"] = sid
        open_card(card)


# --------------------------------------------------------------------------- 근거 서랍(C-추가24, 시안 evidence_mock)
SRC = {"이번 조사 응답": f"color:{TXT};border:1px solid {TXT}", "참고 자료": "color:#C9A227;border:1px solid #C9A227",
       "가상": f"color:{SUB};border:1px dashed #5A5254", "근거 부족": f"color:{SUB};border:1px dashed #5A5254"}


def src_tag(text: str) -> str:
    """출처 표시 셋(화면 전체 같게): 이번 조사 응답(흰 테두리), 참고 자료(노랑 테두리), 가상(점선)."""
    return (f"<span style='font-size:16px;padding:2px 10px;border-radius:10px;{SRC.get(text, SRC['가상'])}'>"
            f"{theme.esc(text)}</span>")


def _bar_svg(c: dict) -> str:
    W = 760
    X = lambda v: 0 if v is None else max(0, min(W, W * v))     # noqa: E731
    col = {"red": "#B3261E", "blue": "#2457B8"}.get(c["color"], "#3B3537")
    parts = [f"<rect x='0' y='22' width='{W}' height='10' rx='5' fill='#2A2526'/>"]
    if c["lo"] is not None:
        parts.append(f"<rect x='{X(c['lo'])}' y='18' width='{max(4, X(c['hi']) - X(c['lo']))}' height='18' rx='4' fill='{col}'/>")
        parts.append(f"<circle cx='{X(c['p'])}' cy='27' r='8' fill='{TXT}'/>")
        parts.append(f"<text x='{X(c['p'])}' y='12' fill='{TXT}' font-size='16' text-anchor='middle'>"
                     f"{c['p'] * 100:.0f}% ({c['lo'] * 100:.0f}~{c['hi'] * 100:.0f})</text>")
    if c.get("overall") is not None:
        ox = X(c["overall"])
        parts.append(f"<line x1='{ox}' x2='{ox}' y1='10' y2='44' stroke='{SUB}' stroke-width='2' stroke-dasharray='4 3'/>")
        parts.append(f"<text x='{ox}' y='58' fill='{SUB}' font-size='16' text-anchor='middle'>전체 {c['overall'] * 100:.0f}%</text>")
    return f"<svg width='100%' viewBox='0 0 {W} 62' height='62'>{''.join(parts)}</svg>"


def card_html(c: dict) -> str:
    on = {"강함": 3, "보통": 2, "부족": 1}[c["level"]]
    bars = "".join(f"<i style='width:26px;height:10px;border-radius:3px;display:inline-block;margin-left:4px;background:"
                   f"{TXT if i < on else '#3A3234'}'></i>" for i in range(3))
    big = f"{c['p'] * 100:.0f}%" if c["p"] is not None else "—"
    h = [f"<div style='display:flex;justify-content:space-between;align-items:flex-start'>"
         f"<div><div style='font-size:17px;color:{SUB}'>{theme.esc(c['title'])}</div>"
         f"<div style='font-size:44px;font-weight:800;letter-spacing:-1px'>{big}<span style='font-size:20px;color:{SUB};font-weight:500;"
         f"margin-left:10px'>{theme.esc(c['compare'])}</span></div></div>"
         f"<div style='text-align:right'><div>{bars}</div><div style='font-size:17px;font-weight:700;margin-top:6px'>근거 {c['level']}</div>"
         f"<div style='font-size:16px;color:{SUB}'>" + ("" if str(c["why"]).startswith("응답 ") else
         f"응답 {c['n']:,}명" + (f" · 구간 {c['lo'] * 100:.0f}~{c['hi'] * 100:.0f}%" if c["lo"] is not None else "") + "<br>")
         + f"{theme.esc(c['why'])}</div></div></div>", _bar_svg(c)]
    if c["quotes"] or c.get("opposite") or c.get("no_quote"):
        h.append(f"<div style='border-top:1px solid #2A2526;padding-top:14px;margin-top:6px'>"
                 f"<div style='font-size:16px;color:{SUB};margin-bottom:10px'>{src_tag('이번 조사 응답')} 대표 답변</div>")
        for q in c["quotes"]:
            h.append(f"<div style='margin-bottom:12px'><div style='font-size:19px'>“{theme.esc(q['text'])}”</div>"
                     f"<div style='font-size:16px;color:{SUB}'>응답 {q['id']} · {theme.esc(q.get('cluster', ''))}"
                     + ("" if q.get("verbatim", True) else " · 원문 불일치") + "</div></div>")
        if c.get("no_quote"):
            h.append(f"<div style='font-size:17px;color:{SUB};margin-bottom:12px'>{theme.esc(c['no_quote'])}</div>")
        o = c.get("opposite")
        if o:
            h.append(f"<div style='margin-bottom:12px;font-size:17px;color:#C9C4C6'>{theme.esc(o['text'])}</div>")
        h.append("</div>")
    if c["refs"]:
        h.append(f"<div style='border-top:1px solid #2A2526;padding-top:14px'><div style='font-size:16px;color:{SUB};margin-bottom:10px'>"
                 f"{src_tag('참고 자료')} 판정에는 쓰지 않음</div>")
        for r in c["refs"]:
            h.append(f"<div style='display:flex;justify-content:space-between;font-size:18px;padding:6px 0'><span>{theme.esc(r['label'])}</span>"
                     f"<b>{r['value']:.1f}%</b></div>")
        h.append(f"<div style='font-size:16px;color:{SUB}'>{theme.esc(c['ref_note'])}</div></div>")
    a = c.get("ask")
    if a:
        q = a["question"]
        h.append(f"<div style='border-top:1px solid #2A2526;padding-top:14px'><div style='font-size:16px;color:{SUB};margin-bottom:10px'>"
                 f"{src_tag('근거 부족')} 판단 전에 확인할 질문</div><div style='background:#241E1F;border:1px solid #5A5254;border-radius:12px;"
                 f"padding:14px 16px'><div style='font-size:20px;font-weight:700'>{theme.esc(q['text'])}</div>"
                 f"<div style='font-size:16px;color:{SUB};margin-top:8px'>대상 · {theme.esc(q['audience'])} &nbsp; 보기 · {' / '.join(q['options'])}</div>"
                 f"<div style='margin-top:10px'><span style='font-size:16px;padding:3px 10px;border-radius:10px;background:#3B3537'>판정에 필요한 응답 약 "
                 f"{a['need']}명</span> <span style='font-size:16px;padding:3px 10px;border-radius:10px;background:#3B3537'>설문 길이 +{a['added_questions']}문항, "
                 f"+{a['added_seconds']}초</span></div>" + (f"<div style='font-size:16px;color:{SUB};margin-top:8px'>{theme.esc(a['cap'])}</div>" if a.get("cap") else "")
                 + "</div></div>")
    return "".join(h)


@st.dialog("근거 서랍", width="large")
def open_card(c: dict) -> None:
    from axagent.study import evidence as E

    st.markdown(CSS, unsafe_allow_html=True)
    st.markdown(card_html(c), unsafe_allow_html=True)
    replace = None
    a = c.get("ask") or {}
    if a.get("cap"):
        allq = (U.ss().latest_version(c.get("sid", "")) or {}).get("questions", [])
        used = {cc["qid"] for q in allq for cc in (q.get("condition") or []) + (q.get("extra_condition") or [])}
        mods = [q for q in allq if q.get("part") == "모듈" and q["qid"] not in used]   # 다른 문항의 조건에 쓰이는 문항은 뺄 수 없음
        replace = st.selectbox("17문항 상한 · 바꿀 모듈 문항", [None] + [q["qid"] for q in mods], key=f"ev_rep_{c['key']}",
                               format_func=lambda x: "바꾸지 않음(다음 회차에서 정함)" if x is None else
                               next((f"{q.get('no', '')}번 · {q['text'][:30]}" for q in mods if q["qid"] == x), x))
    primary = c["buttons"][0] if c["buttons"][0] not in ("수정", "보류") else "확인"
    act, val = U.decision_buttons(f"ev_{c['kind']}_{c['key']}", primary, edit_text=(a.get("question") or {}).get("text", ""))
    if act:
        s_ = U.ss()
        sid = c.get("sid", "")
        E.decide(s_, sid, c, act, by="담당자", reason=val)
        if act == "다음 회차 질문으로 넣기":
            E.adopt_question(s_, sid, c, by="담당자", replace_qid=replace)
            st.success("② 다음 버전 초안에 넣음 · 근거 서랍에서 온 문항")
        elif act == "기획안 타깃으로 넣기":
            cur = s_.get_art(sid, "plan_inputs") or {}
            tg = list(cur.get("targets") or [])
            if c["key"] not in tg:
                tg.append(c["key"])
            s_.put(sid, "plan_inputs", {**cur, "targets": tg}, by="담당자")
            st.success("기획안 타깃으로 넣음 · ⑤ 실행안 후보에 반영")
        else:
            st.success(f"{act} · 결정 기록에 남김")

# C-추가26 D장: 담당자 화면 바탕(#09080A), 위쪽 가운데 은은한 빨간 빛, 오른쪽 위 회로선(응답함 버튼과 역할 알약 자리는 비켜 둠). 배경이라 누를 수 없음
BACKDROP = """<style>
.stApp {background-color:#09080A !important;
  background-image:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='520' height='330' viewBox='0 0 520 330' fill='none' stroke='%23E8302A' stroke-width='1.4' opacity='0.5'><path d='M120 0V40H260V70'/><path d='M300 0V24H380'/><path d='M520 90H470V120H330V190'/><path d='M520 220H440V300'/><path d='M200 0V110H150V160'/><g fill='%23E8302A' stroke='none'><rect x='256' y='66' width='7' height='7'/><rect x='326' y='186' width='7' height='7'/><rect x='436' y='296' width='7' height='7'/><rect x='146' y='156' width='7' height='7'/><rect x='376' y='20' width='7' height='7'/></g></svg>"),
    radial-gradient(ellipse 980px 760px at 50% 0, rgba(232,48,42,0.20), rgba(232,48,42,0) 72%) !important;
  background-repeat:no-repeat,no-repeat !important; background-position:right 0 top 0, center top !important;
  background-attachment:scroll,scroll !important}
.stApp header, [data-testid="stHeader"], [data-testid="stMain"], [data-testid="stAppViewContainer"] {background:transparent !important}
[data-testid="stLogo"] {height:32px !important;width:auto}
</style>"""
