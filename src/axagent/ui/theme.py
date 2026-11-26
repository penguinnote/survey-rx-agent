"""화면 공통 테마 (11/21). 색, 카드, 숫자 증감 표시, Altair 공통 테마, HTML 조각 넣기.

- 색은 COLORS 한 곳에 둔다. .streamlit/config.toml의 Streamlit 테마 색도 같은 값이다.
- 카드는 key가 card- 로 시작하는 컨테이너(card())에만 theme.css 스타일이 입혀진다.
- unsafe_allow_html은 이 모듈의 html() 한 곳에서만 쓴다(카드 CSS는 inject_css()가 st.html로 넣어 필요 없음).
  넣는 HTML은 빈 줄과 줄 앞 들여쓰기 없이 한 덩어리로 만든다(마크다운이 문단이나 코드 블록으로 바꾸지 못하게).
  글(고객 문장, 상호, 원인 이름 등)은 넣기 전에 esc()로 모두 이스케이프한다.
- 그래프는 chart()로 그린다. 등록한 Altair 테마(axagent)를 Streamlit 기본 테마가 덮지 않게 theme=None으로 넣는다.
"""

from __future__ import annotations

import html as _html
from pathlib import Path
from typing import Any

import altair as alt

CSS = Path(__file__).with_name("theme.css")

COLORS = {
    "bg": "#EDEFF2", "card": "#FFFFFF",
    "ink": "#2E3238", "sub": "#5E646C", "sub_card": "#6F757D",
    "teal": "#18A2B8", "green": "#21A86B", "red": "#E5484D", "orange": "#F2A33A", "pink": "#EE6B9E",
    "gray": "#C9CDD2", "grid": "#F0F2F4",
    "good_text": "#0E7C8C", "bad_text": "#C9333A", "primary": "#0E7C8C",
    "virtual_bg": "#FFF1CC", "virtual_text": "#6B4400",
    # 25부 분야 지도: 선명한 세 점 색과 이름 띠
    "map_red": "#C62828", "map_gray": "#8A9099", "map_green": "#1B8A3A", "map_band": "#D9DCE0", "map_small": "#D3D6DA",
    "map_ink": "#1F2328",
}
FONT = "AppSans, sans-serif"
KO_MONTH = "%y년 %-m월"                     # 29부: 차트 가로축 날짜(예 25년 11월)
UP, DOWN = "▲", "▼"


# --------------------------------------------------------------------------- 글과 HTML


def esc(text: Any) -> str:
    """HTML에 넣는 글은 모두 이것을 거친다(따옴표까지)."""
    return _html.escape("" if text is None else str(text), quote=True)


def clip(text: str, n: int = 60) -> str:
    """n자를 넘으면 자르고 말줄임표."""
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def one_line(markup: str) -> str:
    """빈 줄과 줄 앞 들여쓰기를 없애 한 덩어리로. 마크다운이 문단이나 코드 블록으로 바꾸지 못하게 한다."""
    return "".join(line.strip() for line in str(markup).splitlines() if line.strip())


PILL_TONES = {"자사": ("#E6F4F6", "#0E7C8C"), "같은 업종": ("#EAF1FB", "#2F5E9E"), "다른 업종": ("#F0F2F4", "#5E646C"),
              "가림": ("#E4E6EA", "#5E646C")}


def pill(text: str, tone: str | None = None) -> str:
    """작은 둥근 꼬리표(19부: 시장 사례의 자사·같은 업종·다른 업종, 고객의 말의 '가림'). 글은 이스케이프한다."""
    bg, fg = PILL_TONES.get(tone or text, ("#F0F2F4", "#5E646C"))
    return (f'<span style="background:{bg};color:{fg};font-size:0.72rem;padding:1px 7px;border-radius:10px;'
            f'white-space:nowrap">{esc(text)}</span>')


MASKS = ("이름", "주소", "전화번호", "이메일", "주민번호", "상호")


def masked(text: str) -> str:
    """19부: 가린 값([이름], [전화번호] 등)을 회색 '가림' 꼬리표로. 나머지 글은 이스케이프한다."""
    out = esc(text)
    for k in MASKS:
        out = out.replace(esc(f"[{k}]"), pill(f"{k} 가림", "가림"))
    return out


def html(markup: str, where: Any = None, *, help: str | None = None) -> None:
    """HTML 조각(홈 그래프 카드, 이름 위에 코드를 띄우는 칸 등)을 넣는 유일한 함수. st.html은 SVG를 지우므로 st.markdown."""
    import streamlit as st

    (where or st).markdown(one_line(markup), unsafe_allow_html=True, help=help)


def inject_css() -> None:
    """카드 CSS(theme.css)를 넣는다. 스타일만 든 st.html은 화면 자리를 차지하지 않는다."""
    import streamlit as st

    st.html(CSS)


# --------------------------------------------------------------------------- 카드와 숫자


def card(key: str, **kw: Any):
    """카드 컨테이너. key는 화면 안에서 겹치지 않게."""
    import streamlit as st

    return st.container(key=f"card-{key}", **kw)


def card_title(title: str, sub: str = "", *, link: tuple[str, str] | None = None,
               query: dict[str, str] | None = None, note: str = "") -> None:
    """카드 제목 한 줄: 제목 + 옅은 보조 설명, 오른쪽에 화면 링크(page_link, nav 키와 이름).
    note는 제목 아래 작은 글 한 줄(긴 기준 설명을 제목 줄에 넣으면 좁은 카드에서 줄이 넘쳐서)."""
    import streamlit as st

    from axagent.ui import nav

    text = _md(title) + (f" :gray[{_md(sub)}]" if sub else "")
    if not link:
        st.subheader(text, anchor=False)
    else:
        c1, c2 = st.columns([5, 2], vertical_alignment="center")
        c1.subheader(text, anchor=False)
        page = nav.PAGES.get(link[0])
        right = c2.container(horizontal=True, horizontal_alignment="right")   # 링크는 카드 오른쪽 끝에 맞춘다
        if page is not None:
            right.page_link(page, label=f"{link[1]} 보기", query_params=query)
        else:
            right.caption(f"{link[1]} 보기")
    if note:
        st.caption(note)


def _md(text: str) -> str:
    """마크다운 제목 안에서 특수문자가 서식으로 읽히지 않게."""
    out = str(text)
    for ch in "\\[]*_~`#:":
        out = out.replace(ch, "\\" + ch)
    return out


def arrow(delta: float | None, unit: str = "", *, digits: int = 1, good_up: bool = True) -> tuple[str, str] | None:
    """증감 글과 색 이름. '▲ 3.2%p'(좋음) / '▼ 1.0%p'(나쁨). 색만으로 뜻을 전하지 않게 기호를 함께 쓴다."""
    if delta is None:
        return None
    up = delta >= 0
    text = f"{UP if up else DOWN} {abs(delta):,.{digits}f}{unit}"
    good = up if good_up else not up
    return text, ("good" if good else "bad")


def metric(where: Any, label: str, value: str, delta: tuple[str, str] | str | None = None, **kw: Any) -> None:
    """st.metric + ▲▼ 증감. delta는 arrow()의 (글, 좋음/나쁨). 색은 좋음 #0E7C8C, 나쁨 #C9333A(테마의 green/red 글자색)."""
    if isinstance(delta, tuple):
        text, tone = delta
        where.metric(label, value, delta=text, delta_color="normal" if tone == "good" else "inverse",
                     delta_arrow="off", **kw)
    else:
        where.metric(label, value, delta=delta, **kw)


def pct_delta(v: float | None, prev: float | None) -> tuple[str, str] | None:
    """비율의 %p 증감."""
    if v is None or prev is None:
        return None
    return arrow((v - prev) * 100, "%p")


# --------------------------------------------------------------------------- 그래프


def altair_config() -> dict[str, Any]:
    c = COLORS
    label = {"labelColor": c["sub_card"], "labelFontSize": 11, "labelFont": FONT, "titleColor": c["sub_card"],
             "titleFontSize": 11, "titleFontWeight": 400, "titleFont": FONT}
    return {"config": {
        "background": "transparent",
        "font": FONT,
        "view": {"stroke": None},
        "padding": {"left": 4, "right": 8, "top": 6, "bottom": 4},
        "axis": {**label, "domain": False, "ticks": False, "grid": False, "labelPadding": 6},
        "axisY": {"grid": True, "gridColor": c["grid"], "gridWidth": 1},
        "axisX": {"grid": False},
        "legend": {**label, "labelColor": c["sub_card"], "orient": "top", "symbolSize": 80, "padding": 2},
        "title": {"anchor": "start", "font": FONT, "fontSize": 13, "fontWeight": 500, "color": c["ink"],
                  "subtitleColor": c["sub_card"], "subtitleFont": FONT, "subtitleFontSize": 11, "offset": 8},
        "text": {"font": FONT, "fontSize": 11, "color": c["sub_card"]},
        "line": {"interpolate": "monotone", "strokeWidth": 2.2, "color": c["teal"]},
        "point": {"filled": True, "fill": c["card"], "strokeWidth": 2, "size": 42, "color": c["teal"]},
        "bar": {"cornerRadiusEnd": 3, "color": c["teal"]},
        "area": {"color": c["teal"], "opacity": 0.15},
        "rule": {"color": c["gray"]},
        "range": {"category": [c["teal"], c["green"], c["orange"], c["pink"], "#9AA0A6", c["red"]]},
    }}


alt.theme.register("axagent", enable=True)(altair_config)


def chart(ch: Any, where: Any = None, **kw: Any) -> None:
    """모든 그래프는 이것으로. 등록한 테마가 Streamlit 기본 테마에 덮이지 않게 theme=None."""
    import streamlit as st

    kw.setdefault("width", "stretch")
    (where or st).altair_chart(ch, theme=None, **kw)
