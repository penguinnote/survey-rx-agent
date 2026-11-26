"""분야 (11/23 24부, 25부 A·B·D). 섹터와 세부 업종의 ETF식 지수로 어느 섹터·업종이 떨어지는지, 어느 업종이 섹터를 끌어내렸는지,
그 안에서 어느 거래처가 업종보다, 그리고 평소 흔들림보다 크게 나쁜지를 먼저 보인다. Finviz(시장 지도, 스크리너)와
TradingView(겹친 지수 선)의 정보 구성과 조작 방식만 참고했다(로고, 이름, 고유한 디자인 요소는 쓰지 않음). 색과 글꼴은 theme 토큰.

- 숫자: 변화율은 모두 sectors.measure(최근 N개월 합 ÷ 비교 기간 합 − 1). 자료가 13개월 이상이면 기본은 작년 같은 기간 대비.
- 색: 섹터·업종 단계는 변화율, 거래처 단계는 평소 흔들림 대비 업종 흐름 뺀 변화(범위 안 회색, 표본 적음 연회색).
- 개인 고객은 지도와 섹터 지수 비교에서 빼고 '개인 고객' 칸에 따로 보인다.
- 차트: Plotly(트리맵, 선, 막대). Streamlit이 plotly.js를 함께 실어 인터넷이 끊겨도 뜬다.
- 아래 단계 바꾸기: 트리맵 안에서 누르면 차트가 그 상자로 들어가고 위 경로 띠로 돌아간다. Streamlit 1.67은 트리맵 클릭을
  돌려주지 않아, 아래 비교 차트·기여도·목록은 '들어가기' 선택 상자(주소 ?sector=&industry=)로 함께 바꾼다.
- 섹터 정보가 없는 실행: "섹터 정보 없음(세부 업종이 정해지면 보임)"만.
"""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from typing import Any

import pandas as pd
import streamlit as st

from axagent.sectors import measure as ms
from axagent.ui import data, shell, theme

NO_SECTOR = "이 실행에는 섹터 정보 없음. 분야 화면은 분야 시연 DB(demo_sector)에서 보기(섹터를 켠 실행만 보임)"
PERIODS = {"1개월": 1, "3개월": 3, "6개월": 6, "1년": 12}
SIZES = ("매출 비중", "거래처 수")
RANGES = {"6개월": 6, "1년": 12, "전체": 0}
PROBLEM = "▼ "                              # 목록에서 '거래처 문제' 행 이름 앞 표시
C = theme.COLORS


def _pct(v: float | None, digits: int = 1) -> str:
    return "—" if v is None else f"{v * 100:+.{digits}f}%"


def shown_months(months: list[str], span: int) -> list[str]:
    return months[-(span + 1):] if span and len(months) > span else months


def ko_month(m: str) -> str:
    return f"{m[2:4]}년 {int(m[5:7])}월"


def spread_tags(ends: list[tuple[float, str]], gap_ratio: float = 0.06) -> list[tuple[float, float, str]]:
    """끝값 꼬리표가 겹치지 않게 세로 자리를 벌린다(값은 그대로, 자리만). 99와 100처럼 붙는 값도 한 칸 이상 떨어뜨림."""
    if not ends:
        return []
    ys = [y for y, _ in ends]
    gap = max(1.0, (max(ys) - min(ys)) * gap_ratio, 4.0)
    order = sorted(range(len(ends)), key=lambda i: ends[i][0])
    pos = {}
    last = None
    for i in order:
        y = ends[i][0]
        t = y if last is None or y - last >= gap else last + gap
        pos[i] = t
        last = t
    return [(ends[i][0], pos[i], ends[i][1]) for i in range(len(ends))]


def choose(label: str, options: list[str], *, key: str) -> str:
    """선택지가 하나면 버튼 대신 글자로."""
    if len(options) == 1:
        st.markdown(f"{label}  \n**{options[0]}**")
        return options[0]
    return st.segmented_control(label, options, default=options[0], key=key) or options[0]


def _type_flows(customers: list[dict], vals: dict[str, dict[str, float]], months: list[str]) -> tuple[dict, dict]:
    from axagent.sectors import index as ix

    types = {str(c.get("customer_code")): c.get("customer_type") for c in customers}
    flows = {}
    for t in sorted({v for v in types.values() if v and v != "개인 고객"}):
        mem = {c: vals[c] for c in vals if types.get(c) == t}
        if mem and months:
            flows[t] = ix.chain(mem, months)["index"]
    return flows, types


def risk_rank(scores: dict[str, float], th: Any) -> dict[str, tuple[int, str]]:
    """위험 점수 → (상위 N%, 등급). 등급 기준은 설정값 표(위험 등급 높음·중간 상위)."""
    from axagent.sectors import SK

    hi, mid = SK.get(th, SK.RISK_HIGH), SK.get(th, SK.RISK_MID)
    ranked = sorted((c for c, v in scores.items() if v is not None), key=lambda c: -scores[c])
    n = len(ranked) or 1
    out = {}
    for i, c in enumerate(ranked):
        top = max(1, round((i + 1) / n * 100))
        out[c] = (top, "높음" if top <= hi else ("중간" if top <= mid else "낮음"))
    return out


def model(store: Any, run_id: str, period: int, weight_by: str = "회사 매출", basis: str | None = None) -> dict[str, Any] | None:
    """화면에 쓰는 숫자를 한 곳에서(시험에서도 부름). 변화율은 모두 measure, 거래처 판정은 섹터 단계와 같은 함수."""
    from axagent.analysis.blindspot import BlindSpotRules
    from axagent.decide.prescribe import Assumptions
    from axagent.refdata import A, load_refdata
    from axagent.sectors import load_book
    from axagent.sectors import step as sst

    idx = store.get(run_id, "sector_index")
    if not idx or not idx.get("months"):
        return None
    run = store.get_run(run_id)
    ref = load_refdata(run["config"].get("assets_dir"))
    book = load_book(run["config"].get("assets_dir"))
    assign = store.get(run_id, "sector_assign") or {}
    vals = store.get(run_id, "sector_values") or {}
    months = idx["months"]
    basis = basis or ms.default_basis(months)
    unit = {i.name: i.unit for i in book.industries}
    price = Assumptions(ref, run["config"].get("assumption_overrides")).get(A.PRINT_PRICE).value
    drop = BlindSpotRules.from_ref(ref).metric_drop
    flows, types = _type_flows(store.get(run_id, "table:customers") or [], vals, months)
    adj = sst.adjusted_all(assign, vals, idx, flows, types, ref.th, price, drop, n=period, basis=basis)
    blind = {b["code"]: b for b in store.get(run_id, "blindspots") or []}
    ranks = risk_rank({c: b.get("score") for c, b in blind.items()}, ref.th)
    causes: dict[str, Counter] = defaultdict(Counter)
    for x in store.get(run_id, "cause_codes") or []:
        for h in x.get("codes") or []:
            if h.get("code") and h["code"] != "C99" and x.get("customer_code"):
                causes[str(x["customer_code"])][h["code"]] += 1
    names = {c.code_id: c.name for c in ref.cause_codes}
    rx_status = {p.get("target"): ("보류" if p.get("dropped") else "처방") for p in store.get(run_id, "prescriptions") or []}
    rv = data.revealer(store, run_id)
    last12 = months[-12:]
    accts = []
    for code, a in assign.items():
        ind = a.get("industry")
        if not ind or code not in vals or a.get("personal") or ind not in idx["industries"]:
            continue
        v = vals[code]
        k = price if unit.get(ind) == "매수" else 1.0
        j = adj.get(code) or {}
        accts.append({"code": code, "name": rv.customer(code, (blind.get(code) or {}).get("customer_type")),
                      "sector": a.get("sector", ""), "industry": ind, "revenue": sum(v.get(m, 0.0) for m in last12) * k,
                      "change": j.get("account"), "flow": j.get("flow"), "adjusted": j.get("adjusted"), "kind": j.get("kind", ""),
                      "state": j.get("state", "모름"), "s": j.get("s"), "swing": j.get("swing"),
                      "c1": ms.change(v, months, 1, basis), "c3": ms.change(v, months, 3, basis),
                      "c6": ms.change(v, months, 6, basis), "c12": ms.change(v, months, 12, basis),
                      "rank": ranks.get(code), "risky": j.get("state") == "벗어난 하락",
                      "causes": [names.get(c, c) for c, _ in causes[code].most_common(2)],
                      "rx": rx_status.get(code, ""), "needs_check": bool(a.get("needs_check")), "personal": False})
    inds = []
    for name, info in idx["industries"].items():
        mem = [x for x in accts if x["industry"] == name]
        cc = Counter(c for x in mem for c in x["causes"])
        inds.append({"name": name, "sector": info["sector"], "n": info["n"], "small": info["small"], "no_line": info["no_line"],
                     "unit": info["unit"], "change": ms.change(info["index"], months, period, basis),
                     "revenue": sum(x["revenue"] for x in mem), "risky": sum(1 for x in mem if x["risky"]),
                     "problems": sum(1 for x in mem if x["kind"] == "거래처 문제"),
                     "causes": [c for c, _ in cc.most_common(2)],
                     **{f"c{n}": ms.change(info["index"], months, n, basis) for n in (1, 3, 6, 12)}})
    secs = []
    total_rev = sum(x["revenue"] for x in inds) or 1.0
    for s_, info in idx["sectors"].items():
        mem = [x for x in inds if x["sector"] == s_]
        secs.append({"name": s_, "change": ms.change(info["index"], months, period, basis),
                     "revenue": sum(x["revenue"] for x in mem), "share": sum(x["revenue"] for x in mem) / total_rev,
                     "n": sum(x["n"] for x in mem), "risky": sum(x["risky"] for x in mem),
                     "contrib": ms.sum_contrib(info, months, period, basis)})
    total = idx.get("total_market") if weight_by == "외부 시장 크기" and idx.get("total_market") else idx["total"]
    return {"months": months, "period": period, "basis": basis, "label": ms.label(period, basis), "accounts": accts,
            "industries": inds, "sectors": secs, "idx": idx, "total": total,
            "total_change": ms.change(total["index"], months, period, basis),
            "total_contrib": ms.sum_contrib(total, months, period, basis), "book": book}


# --------------------------------------------------------------------------- 지도


def _mix(a: str, b: str, t: float) -> str:
    t = max(0.0, min(1.0, t))
    pa, pb = [int(a[i:i + 2], 16) for i in (1, 3, 5)], [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02X}" for x, y in zip(pa, pb))


def change_color(v: float | None, rng: float) -> str:
    """세 점 색: 진한 빨강 ← 회색 → 진한 초록, ±rng에서 가장 진함."""
    if v is None:
        return C["map_gray"]
    return _mix(C["map_gray"], C["map_red"] if v < 0 else C["map_green"], abs(v) / rng if rng else 0)


def verdict_color(state: str, s: float | None) -> str:
    """거래처: 평소 흔들림 범위 안이면 회색, 벗어난 하락은 빨강(벗어난 만큼 진하게), 표본 적음은 연회색."""
    if state == "표본 적음":
        return C["map_small"]
    if s is None or abs(s) <= 1:
        return C["map_gray"]
    return _mix(C["map_gray"], C["map_red"] if s < 0 else C["map_green"], 0.45 + 0.55 * min(1.0, abs(s) - 1))


def _ink(color: str) -> str:
    r, g, b = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    return "#FFFFFF" if 0.299 * r + 0.587 * g + 0.114 * b < 150 else C["map_ink"]


def treemap(m: dict[str, Any], size_by: str, color_range: float, level: str = "") -> Any:
    """뿌리(전체) → 섹터 → 업종 → 거래처. 이름 띠(전체, 섹터)는 회색 바탕 진한 글자. 거래처 상자에는 코드만, 이름과 숫자는
    마우스를 올리면. 작은 상자는 글자를 비운다. 표본 적은 업종은 색을 흐리게 하고 빗금."""
    import plotly.graph_objects as go

    ids, labels, parents, values, colors, text, hover, inks, shapes = [], [], [], [], [], [], [], [], []

    def add(i, lab, par, val, col, txt, hov, shape=""):
        ids.append(i); labels.append(lab); parents.append(par); values.append(val); colors.append(col)
        text.append(txt); hover.append(hov); inks.append(_ink(col)); shapes.append(shape)

    add("T", "전체", "", 0, C["map_band"], f"전체 {_pct(m['total_change'])}", f"전체 지수 {_pct(m['total_change'])} ({m['label']})")
    for s_ in m["sectors"]:
        add(f"S:{s_['name']}", s_["name"], "T", 0, C["map_band"], f"{s_['name']} {_pct(s_['change'])}",
            f"섹터 {s_['name']}<br>비중 {s_['share'] * 100:.0f}% · 변화 {_pct(s_['change'])}<br>거래처 {s_['n']}곳")
    acc_by_ind: dict[str, list] = defaultdict(list)
    for a in m["accounts"]:
        acc_by_ind[a["industry"]].append(a)
    total = sum(max(a["revenue"], 0.0) for a in m["accounts"]) or 1.0
    for i in m["industries"]:
        col = change_color(i["change"], color_range)
        if i["small"]:
            col = _mix(col, "#FFFFFF", 0.45)
        share = i["revenue"] / total
        add(f"I:{i['name']}", i["name"], f"S:{i['sector']}", 0, col,
            f"{i['name']}<br>{_pct(i['change'])}" + (" · 표본 적음" if i["small"] else ""),
            f"업종 {i['name']}<br>비중 {share * 100:.1f}% · 변화 {_pct(i['change'])}<br>거래처 {i['n']}곳 · 거래처 문제 "
            f"{i['problems']}곳<br>주요 원인 {', '.join(i['causes']) or '—'}", "/" if i["small"] else "")
    ind_size: dict[str, float] = defaultdict(float)
    for a in m["accounts"]:
        ind_size[a["industry"]] += 1.0 if size_by == "거래처 수" else max(a["revenue"], 0.0)
    for a in m["accounts"]:
        size = 1.0 if size_by == "거래처 수" else max(a["revenue"], 0.0)
        share = (size / len(m["accounts"])) if size_by == "거래처 수" else size / total
        stopped = a["change"] is not None and a["change"] <= -0.999
        num = "거래 멈춤" if stopped else _pct(a["change"])
        ind_share = size / (ind_size.get(a["industry"]) or 1.0)       # 그 업종 안 비중(업종 단계에서 상자 크기에 가까움)
        txt = (f"{a['code']}<br>{num}" if ind_share >= 0.025 else (a["code"] if share >= 0.004 else ""))
        add(f"A:{a['code']}", a["code"], f"I:{a['industry']}", size if size > 0 else 1e-6,
            verdict_color(a["state"], a["s"]), txt,
            f"{a['name']} · {a['industry']}<br>변화 {'거래 멈춤' if stopped else _pct(a['change'])} · 업종 {_pct(a['flow'])}<br>업종 흐름 뺀 변화 "
            f"{_pct(a['adjusted'])} · {a['state']}" + (f" · {a['kind']}" if a["kind"] else "")
            + f"<br>주요 원인 {', '.join(a['causes']) or '—'}")
    fig = go.Figure(go.Treemap(
        ids=ids, labels=labels, parents=parents, values=values, branchvalues="remainder", text=text, hovertext=hover,
        hoverinfo="text", texttemplate="%{text}", textposition="middle center", maxdepth=3, level=level or "T",
        marker=dict(colors=colors, line=dict(color="#FFFFFF", width=1.5), pattern=dict(shape=shapes, solidity=0.25)),
        pathbar=dict(visible=True, thickness=22, textfont=dict(color=C["map_ink"])),
        insidetextfont=dict(color=inks, family=theme.FONT, size=20), outsidetextfont=dict(color=C["map_ink"])))
    fig.update_layout(margin=dict(l=0, r=0, t=26, b=4), height=430, paper_bgcolor="rgba(0,0,0,0)", font=dict(family=theme.FONT))
    return fig


def legend_html(level_kind: str, color_range: float, m: dict[str, Any], k: float) -> str:
    """단계마다 범례 제목이 바뀐다(섹터·업종: 변화율, 거래처: 평소 흔들림 대비 업종 흐름 뺀 변화)."""
    sw = lambda col, txt: (f"<span style='display:inline-flex;align-items:center;gap:4px;margin-right:12px'>"  # noqa: E731
                           f"<span style='width:14px;height:14px;background:{col};display:inline-block'></span>{theme.esc(txt)}</span>")
    if level_kind == "거래처":
        title = f"색: 평소 흔들림 대비 업종 흐름 뺀 변화({m['label']}, 범위 = 평소 흔들림 × {k:g})"
        items = [sw(C["map_red"], "범위 밖 하락"), sw(C["map_gray"], "범위 안"), sw(C["map_green"], "범위 밖 상승"),
                 sw(C["map_small"], "표본 적음")]
    else:
        title = f"색: 변화율({m['label']}), ±{color_range * 100:.0f}%에서 가장 진함"
        items = [sw(C["map_red"], f"-{color_range * 100:.0f}%"), sw(C["map_gray"], "0%"), sw(C["map_green"], f"+{color_range * 100:.0f}%"),
                 sw(_mix(C["map_gray"], "#FFFFFF", 0.45), "표본 적은 업종(빗금)")]
    return (f"<div style='font-size:13px;color:{C['sub']}'><b style='color:{C['ink']}'>{theme.esc(title)}</b><br>"
            + "".join(items) + "</div>")


# --------------------------------------------------------------------------- 비교 차트, 기여도


def _ma3(series: list[float | None]) -> list[float | None]:
    out = []
    for i in range(len(series)):
        w = [x for x in series[max(0, i - 2):i + 1] if x is not None]
        out.append(sum(w) / len(w) if len(w) == min(3, i + 1) else None)
    return out


def compare_chart(m: dict[str, Any], sector: str, marks: list[str], *, span: int = 12, smooth: bool = True,
                  rebalance: bool = False) -> Any:
    """겹친 지수 선. 고른 기간 시작 = 100으로 다시 맞춘다. 3개월 이동평균(계절 흔들림 줄이기)은 켜고 끄기. 오른쪽 축에 선마다
    마지막 값 꼬리표, 세로 십자선과 모든 선 값 한 번에. 처방 실행은 차트 아래 작은 눈금, 리밸런싱은 켤 때만."""
    import plotly.graph_objects as go

    idx = m["idx"]
    months = m["months"]
    show = shown_months(months, span)
    palette = [C["teal"], C["orange"], C["pink"], C["green"], C["red"], "#7A6FF0", "#8C6D46"]
    if not sector:
        lines = [("전체", m["total"]["index"], C["ink"], 3, False)]
        lines += [(n, idx["sectors"][n]["index"], palette[k % len(palette)], 2, False) for k, n in enumerate(idx["sectors"])]
        reb = next((x.get("rebalances") for x in idx["sectors"].values()), [])
    else:
        s = idx["sectors"].get(sector) or {}
        lines = [(f"{sector}(섹터)", s.get("index") or {}, C["ink"], 3, False)]
        lines += [(n + (" · 표본 적음" if idx["industries"][n]["small"] else ""), idx["industries"][n]["index"],
                   palette[k % len(palette)], 2, idx["industries"][n]["small"])
                  for k, n in enumerate(s.get("industries") or []) if not idx["industries"][n]["no_line"]]
        reb = s.get("rebalances") or []
    fig = go.Figure()
    ends = []
    for name, ser, col, width, dot in lines:
        ys = [ser.get(x) for x in months]
        if smooth:
            ys = _ma3(ys)
        y_by = dict(zip(months, ys))
        base = y_by.get(show[0])
        if not base:
            continue
        yy = [(y_by[x] / base * 100 if y_by.get(x) is not None else None) for x in show]
        fig.add_trace(go.Scatter(x=show, y=yy, name=name, mode="lines", line=dict(color=col, width=width, dash="dot" if dot else "solid"),
                                 hovertemplate="%{y:.1f}"))
        if yy and yy[-1] is not None:
            ends.append((yy[-1], col))
    for y, ty, col in spread_tags(ends):
        fig.add_annotation(x=1.0, xref="paper", xanchor="left", y=ty, yref="y", text=f"{y:.0f}", showarrow=False,
                           font=dict(color="#FFFFFF", size=11), bgcolor=col, borderpad=2)
    if rebalance:
        r = [x for x in reb[1:] if x in show]
        if r:
            fig.add_trace(go.Scatter(x=r, y=[100] * len(r), mode="markers", name="리밸런싱",
                                     marker=dict(symbol="diamond", size=8, color="#9AA0A6"), hovertemplate="리밸런싱"))
    for x in (x for x in marks if x in show):
        fig.add_shape(type="line", x0=x, x1=x, xref="x", y0=0, y1=0.05, yref="paper", line=dict(color=C["primary"], width=3))
    fig.update_layout(
        height=360, margin=dict(l=8, r=44, t=40, b=8), hovermode="x unified", paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="#FFFFFF", font=dict(family=theme.FONT, size=12),
        legend=dict(orientation="h", y=1.12, x=0, bgcolor="rgba(0,0,0,0)"),
        xaxis=dict(showspikes=True, spikemode="across", spikethickness=1, spikedash="solid", spikecolor="#888",
                   gridcolor="#F5F6F7", tickformat=theme.KO_MONTH, hoverformat=theme.KO_MONTH),
        yaxis=dict(side="left", gridcolor="#F5F6F7", tickfont=dict(color=C["sub"]), title=None))
    return fig


def contrib_chart(m: dict[str, Any], sector: str) -> Any | None:
    import plotly.graph_objects as go

    if not sector:
        contrib = m["total_contrib"]
    else:
        s = next((x for x in m["sectors"] if x["name"] == sector), None)
        contrib = s["contrib"] if s else {}
    if not contrib:
        return None
    items = sorted(contrib.items(), key=lambda kv: kv[1])
    lim = max(0.01, max(abs(v) for _, v in items)) * 1.25
    fig = go.Figure(go.Bar(x=[v for _, v in items], y=[k for k, _ in items], orientation="h",
                           marker_color=[C["map_red"] if v < 0 else C["map_green"] for _, v in items],
                           text=[f"{v * 100:+.1f}%p" for _, v in items], textposition="outside", hoverinfo="skip",
                           cliponaxis=False))
    fig.add_vline(x=0, line_color="#888", line_width=1)
    fig.update_layout(height=max(160, 44 * len(items) + 40), margin=dict(l=8, r=64, t=10, b=8), paper_bgcolor="rgba(0,0,0,0)",
                      plot_bgcolor="#FFFFFF", xaxis=dict(range=[-lim, lim], tickformat="+.0%", gridcolor="#F5F6F7"),
                      font=dict(family=theme.FONT, size=12), showlegend=False)
    return fig


# --------------------------------------------------------------------------- 목록


def _style_change(v: Any) -> str:
    if not isinstance(v, (int, float)) or pd.isna(v):
        return ""
    return f"color: {C['bad_text'] if v < 0 else C['good_text']}"


def screener(m: dict[str, Any], level: str, run_id: str, sector: str, industry: str) -> pd.DataFrame:
    """업종 목록 또는 거래처 목록. 거래처는 업종 흐름 뺀 변화가 나쁜 순, '거래처 문제'는 이름 앞 표시."""
    tot = sum(x["revenue"] for x in m["industries"]) or 1.0
    if level == "업종":
        rows = [{"이름": i["name"], "섹터": i["sector"], "비중": i["revenue"] / tot, "1개월": i["c1"], "3개월": i["c3"],
                 "6개월": i["c6"], "1년": i["c12"], "거래처": i["n"], "거래처 문제": i["problems"],
                 "주요 원인": ", ".join(i["causes"]), "표본": "적음(점선)" if i["small"] else "",
                 "돌파구": f"/breakthrough?run={run_id}"} for i in m["industries"] if not sector or i["sector"] == sector]
        df = pd.DataFrame(rows)
        return df.sort_values("비중", ascending=False) if not df.empty else df
    rows = [{"이름": (PROBLEM if a["kind"] == "거래처 문제" else "") + str(a["name"]), "섹터": a["sector"], "업종": a["industry"],
             "비중": a["revenue"] / tot, "1개월": a["c1"], "3개월": a["c3"], "6개월": a["c6"], "업종 흐름 뺀 변화": a["adjusted"],
             "평소 범위": a["state"], "구분": a["kind"],
             "위험 순위": f"상위 {a['rank'][0]}%" if a["rank"] else "", "위험 등급": a["rank"][1] if a["rank"] else "",
             "주요 원인": ", ".join(a["causes"]), "처방 상태": a["rx"], "분류": "확인 필요" if a["needs_check"] else "",
             "상세": f"/customer?run={run_id}&code={a['code']}", "돌파구": f"/breakthrough?run={run_id}"}
            for a in m["accounts"] if (not sector or a["sector"] == sector) and (not industry or a["industry"] == industry)]
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    return df.sort_values("업종 흐름 뺀 변화", ascending=True, na_position="last").reset_index(drop=True)


def execution_marks(store: Any, run_id: str) -> list[str]:
    """처방 실행 표시 달: 승인 ②가 승인된 달."""
    out = []
    for a in store.approvals(run_id):
        if a["step"] == "actionplan" and a["status"] == "approved" and a.get("decided_at"):
            out.append(time.strftime("%Y-%m", time.localtime(a["decided_at"])))
    tf = store.get(run_id, "time_forward")
    if tf:
        out.append((store.get(run_id, "sector_index") or {}).get("months", [""])[-1])
    return sorted(set(x for x in out if x))


# --------------------------------------------------------------------------- 개인 고객 칸


def personal_view(store: Any, run_id: str) -> dict[str, Any]:
    """개인 고객: 사용 상황 × 구매 단계 인원, 응답 수, 상황별 월 구매 흐름(구매 기록이 있을 때)."""
    assign = store.get(run_id, "sector_assign") or {}
    stages = store.get(run_id, "purchase_stages") or {}
    people = {c: (a.get("industry") or "상황 모름") for c, a in assign.items() if a.get("personal")}
    if not people:
        return {}
    table: dict[str, Counter] = defaultdict(Counter)
    for c, occ in people.items():
        table[occ][stages.get(c, "모름")] += 1
    resp = Counter(str(r.get("customer_code")) for r in store.get(run_id, "table:responses") or []
                   if str(r.get("customer_code")) in people and r.get("answer") not in (None, ""))
    vals = store.get(run_id, "sector_values") or {}
    months = (store.get(run_id, "sector_index") or {}).get("months") or []
    flow: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for c, occ in people.items():
        for mth, x in (vals.get(c) or {}).items():
            flow[occ][mth] += 1 if x > 0 else 0
    return {"table": table, "responses": resp, "flow": flow, "months": months, "n": len(people)}


def render_personal(store: Any, run_id: str) -> None:
    pv = personal_view(store, run_id)
    if not pv:
        st.caption("이 실행에는 개인 고객이 없습니다.")
        return
    stage_cols = ["처음 구매", "꾸준히 구매", "가끔 구매", "재구매 끊김", "모름"]
    rows = []
    for occ, cnt in sorted(pv["table"].items()):
        rows.append({"사용 상황": occ, **{s_: cnt.get(s_, 0) for s_ in stage_cols}, "합": sum(cnt.values())})
    st.caption(f"개인 고객 {pv['n']}명. 지도와 섹터 지수 비교에서는 뺐다(구매가 드문드문해 지수가 크게 출렁임). 묶음 처방과 액션 연결은 그대로")
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    occ_resp = Counter()
    assign = store.get(run_id, "sector_assign") or {}
    for c, n in pv["responses"].items():
        occ_resp[(assign.get(c) or {}).get("industry") or "상황 모름"] += n
    if pv["flow"] and pv["months"]:
        import plotly.graph_objects as go

        fig = go.Figure()
        palette = [C["teal"], C["orange"], C["pink"], C["green"], "#7A6FF0", "#8C6D46"]
        for k, (occ, ser) in enumerate(sorted(pv["flow"].items())):
            fig.add_trace(go.Scatter(x=pv["months"], y=[ser.get(mm, 0) for mm in pv["months"]], name=occ, mode="lines",
                                     line=dict(color=palette[k % len(palette)], width=2)))
        fig.update_layout(height=240, margin=dict(l=8, r=8, t=30, b=8), hovermode="x unified", paper_bgcolor="rgba(0,0,0,0)",
                          plot_bgcolor="#FFFFFF", font=dict(family=theme.FONT, size=12),
                          legend=dict(orientation="h", y=1.18, x=0), yaxis=dict(title=dict(text="구매한 사람 수"), gridcolor="#F5F6F7"),
                          xaxis=dict(gridcolor="#F5F6F7", tickformat=theme.KO_MONTH, hoverformat=theme.KO_MONTH))
        st.plotly_chart(fig, width="stretch", config={"displaylogo": False, "displayModeBar": False}, key="personal_flow")
    if occ_resp:
        st.caption("설문 응답 수(문항 답 기준): " + " · ".join(f"{o} {n}" for o, n in sorted(occ_resp.items())))


# --------------------------------------------------------------------------- 화면


def render() -> None:
    from axagent.refdata import load_refdata
    from axagent.sectors import SK

    store = data.open_store()
    run_id = shell.header(store, "분야", "섹터와 세부 업종")
    if not run_id:
        st.info("아직 실행이 없습니다.")
        return
    if not store.get(run_id, "sector_index"):
        st.info(NO_SECTOR)
        return
    run = store.get_run(run_id)
    th = load_refdata(run["config"].get("assets_dir")).th
    idx = store.get(run_id, "sector_index")
    bases = [ms.YOY, ms.PREV] if len(idx["months"]) >= 13 else [ms.PREV]
    with st.container(horizontal=True, vertical_alignment="bottom", gap="small"):
        period = st.segmented_control("기간", list(PERIODS), default="3개월", key="sec_period") or "3개월"
        basis = choose("비교 기준", bases, key="sec_basis")
        size_by = st.segmented_control("상자 크기", list(SIZES), default="매출 비중", key="sec_size") or "매출 비중"
        weights = ["회사 매출"] + (["외부 시장 크기"] if idx.get("total_market") else [])
        weight_by = choose("비중 기준", weights, key="sec_weight")
    m = model(store, run_id, PERIODS[period], weight_by, basis)
    if not m:
        st.info(NO_SECTOR)
        return
    secs = [s_["name"] for s_ in m["sectors"]]
    qp = st.query_params
    sector = qp.get("sector") if qp.get("sector") in secs else ""
    inds = [i["name"] for i in m["industries"] if not sector or i["sector"] == sector]
    industry = qp.get("industry") if qp.get("industry") in inds else ""
    c1, c2, c3 = st.columns([2, 2, 3])
    sector = c1.selectbox("들어가기 · 섹터", [""] + secs, index=([""] + secs).index(sector), key="sec_pick",
                          format_func=lambda x: x or "전체(섹터 단계)")
    inds = [i["name"] for i in m["industries"] if not sector or i["sector"] == sector]
    industry = c2.selectbox("업종", [""] + inds, index=([""] + inds).index(industry) if industry in inds else 0, key="ind_pick",
                            format_func=lambda x: x or "섹터 안 업종 모두") if sector else ""
    level_kind = "거래처" if sector else "섹터·업종"
    k = SK.get(th, SK.SWING_K)
    head = (f"전체 지수 {_pct(m['total_change'])} · 기준 {m['label']}. "
            + ("상자 색은 평소 흔들림 대비 업종 흐름 뺀 변화(범위 안은 회색)." if level_kind == "거래처" else "상자 색은 변화율.")
            + " 상자를 누르면 그 안으로 들어가고 위 경로 띠로 돌아갑니다.")
    c3.caption(head)
    level = f"I:{industry}" if industry else (f"S:{sector}" if sector else "")
    rng = SK.get(th, SK.COLOR_RANGE) / 100
    with theme.card("sec-map"):
        st.plotly_chart(treemap(m, size_by, rng, level), width="stretch", config={"displaylogo": False, "displayModeBar": False},
                        key=f"map:{level}:{size_by}:{period}:{basis}")
        theme.html(legend_html(level_kind, rng, m, k))
    focus = sector
    left, right = st.columns([3, 2], gap="small")
    with left, theme.card("sec-compare"):
        theme.card_title("비교 차트", (f"{focus} 섹터와 업종 지수" if focus else "전체 지수와 섹터 지수") + " · 점선은 표본 적음")
        with st.container(horizontal=True, vertical_alignment="bottom", gap="small"):
            span = st.segmented_control("차트 기간", list(RANGES), default="1년", key="cmp_span") or "1년"
            smooth = st.toggle("계절 흔들림 줄이기(3개월 평균)", value=st.query_params.get("smooth") != "0", key="cmp_smooth")
            reb = st.toggle("리밸런싱 표시", value=False, key="cmp_reb")
        marks = execution_marks(store, run_id)
        st.plotly_chart(compare_chart(m, focus, marks, span=RANGES[span], smooth=smooth, rebalance=reb),
                        width="stretch", config={"displaylogo": False, "displayModeBar": False},
                        key=f"cmp:{focus}:{span}:{smooth}:{reb}")
        shown = shown_months(m["months"], RANGES[span])
        inside = [x for x in marks if x in shown]
        st.caption("세로축은 고른 기간의 첫 달 = 100. " + (f"차트 아래 눈금은 처방 실행 달({', '.join(ko_month(x) for x in inside)})"
                                                     if inside else "이 기간 처방 실행 없음"))
    with right, theme.card("sec-contrib"):
        theme.card_title("기여도", f"{focus or '전체'} · {m['label']} · " + ("업종 기여(합 = 섹터 변화)" if focus else "섹터 기여(합 = 전체 변화)"))
        fig = contrib_chart(m, focus)
        if fig is not None:
            st.plotly_chart(fig, width="stretch", config={"displaylogo": False, "displayModeBar": False}, key=f"ctb:{focus}:{period}:{basis}")
            if focus:
                s_ = next(x for x in m["sectors"] if x["name"] == focus)
                st.caption(f"섹터 변화 {_pct(s_['change'])} = 업종 기여 합 {sum(s_['contrib'].values()) * 100:+.1f}%p")
            else:
                st.caption(f"전체 변화 {_pct(m['total_change'])} = 섹터 기여 합 {sum(m['total_contrib'].values()) * 100:+.1f}%p")
        else:
            st.caption("기여를 셀 수 없음(비교 기간 자료가 없음)")
    with theme.card("sec-list"):
        lv = st.segmented_control("목록 단계", ["업종", "거래처"], default="거래처" if industry else "업종", key="sec_level") or "업종"
        theme.card_title("목록", f"{lv} · {m['label']}" + (" · 업종 흐름 뺀 변화가 나쁜 순, ▼ = 거래처 문제" if lv == "거래처" else ""))
        df = screener(m, lv, run_id, sector, industry)
        if df.empty:
            st.caption("보일 줄이 없습니다.")
        else:
            more = len(df) > 20 and st.toggle(f"더 보기(전체 {len(df)}줄)", value=False, key=f"more:{lv}")
            view = df if more or len(df) <= 20 else df.head(20)
            pct_cols = [c for c in ["비중", "1개월", "3개월", "6개월", "1년", "업종 흐름 뺀 변화"] if c in view]
            view = view.copy()
            for c in pct_cols:
                view[c] = pd.to_numeric(view[c], errors="coerce") * 100
            empty = [c for c in pct_cols if view[c].isna().all()]      # 자료가 모자라 셀 수 없는 기간 칸은 숨김
            view = view.drop(columns=empty)
            pct_cols = [c for c in pct_cols if c not in empty]
            sty = view.style.map(_style_change, subset=[c for c in pct_cols if c != "비중"])
            cfg = {c: st.column_config.NumberColumn(c, format="%+.1f%%") for c in pct_cols}
            if "비중" in view:
                cfg["비중"] = st.column_config.NumberColumn("비중", format="%.1f%%")
            if "상세" in view:
                cfg["상세"] = st.column_config.LinkColumn("거래처 상세", display_text="상세 보기")
            cfg["돌파구"] = st.column_config.LinkColumn("돌파구", display_text="돌파구")
            st.dataframe(sty, hide_index=True, width="stretch", column_config=cfg,
                         height=min(36 * (len(view) + 1) + 4, 760))
    extra_cards(store, run_id, m)
    with theme.card("sec-personal"):
        theme.card_title("개인 고객", "사용 상황 × 구매 단계 인원, 상황별 구매 흐름")
        render_personal(store, run_id)
    with st.expander("분류 고치기(사람 승인 없이 자동으로 정한 세부 업종)"):
        fix_classification(store, run_id, m)


def extra_cards(store: Any, run_id: str, m: dict[str, Any]) -> None:
    """25부 C의 계절 달력과 미리 챙길 곳(있으면)."""
    try:
        from axagent.ui import season_cards
    except ImportError:
        return
    season_cards.render(store, run_id, m)


def fix_classification(store: Any, run_id: str, m: dict[str, Any]) -> None:
    from axagent.sectors import classify as cl
    from axagent.sectors import step as sst

    assign = store.get(run_id, "sector_assign") or {}
    accts = sorted(c for c, a in assign.items() if not a.get("personal"))
    if not accts:
        st.caption("고칠 거래처가 없습니다.")
        return
    check = [c for c in accts if assign[c].get("needs_check")]
    st.caption(f"분류 확인 필요 {len(check)}곳: {', '.join(check[:12])}" if check else "분류 확인 필요 없음")
    c1, c2, c3 = st.columns([2, 2, 1])
    code = c1.selectbox("거래처", check + [c for c in accts if c not in check], key="fix_code")
    names = [i.name for i in m["book"].industries if not i.customer_type or i.customer_type != "개인 고객"]
    cur = assign.get(code, {}).get("industry")
    new = c2.selectbox("세부 업종", names, index=names.index(cur) if cur in names else 0, key="fix_ind")
    if c3.button("고치고 지수 다시 계산", key="fix_save") and new != cur:
        ov = dict(store.get(run_id, "sector_overrides") or {})
        entry = cl.override_entry(code, assign.get(code), new, shell.role())
        ov[code] = entry
        store.put(run_id, "sector_overrides", ov, step=f"ui:{shell.role()}")
        logs = list(store.get(run_id, "sector_override_log") or []) + [entry]
        store.put(run_id, "sector_override_log", logs, step=f"ui:{shell.role()}")
        sst.recompute(store, run_id, by=shell.role())
        st.success(f"{code}: {cur} → {new}. 지수를 다시 계산했습니다.")
        st.rerun()
    logs = store.get(run_id, "sector_override_log") or []
    if logs:
        st.dataframe(pd.DataFrame([{"거래처": x["code"], "전": x["before"], "후": x["industry"], "고친 사람": x["by"],
                                    "시각": x["at"]} for x in logs]), hide_index=True, width="stretch")
