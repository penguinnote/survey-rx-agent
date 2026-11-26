"""사업 효과 (U3). 고객 유형마다, 그리고 전체를 합쳐 처방을 실행했을 때의 기대 매출과 실제 매출, 목표, 더 영업할 곳.

숫자는 모두 decide/impact.py가 센다. 이 화면은 그리기만 한다(Streamlit에 들어 있는 Altair).
- 실제, 조치하지 않으면, 기대, 목표는 화면 전체에서 같은 색이고, 선 모양(실선, 점선, 짧은 점선)과 범례 이름이 함께 붙는다.
- 기대와 범위, 기본 목표는 가정이다. 그래프마다 '가정'과 가정값 설명을 붙인다.
- 오늘 뒤 실제가 시간 앞당기기(시연)로 만든 값이면 그래프마다 '가상 결과 예시'를 붙인다.
- 고객 범위는 처방 대상(기본)과 전체 고객. 전망은 설정값 표의 기본(6개월)과 12개월.
- 처방으로 지키는 매출(기대 − 조치하지 않으면)은 매출 축에 선을 겹치지 않고 차이만 따로 그린다(달별 막대와 누적 선).
"""

from __future__ import annotations

from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

from axagent.decide import impact as im
from axagent.ui import data, nav, shell, theme

ACTUAL, VACTUAL, BASE, EXP, TARGET, BAND = "실제", f"실제 ({im.VIRTUAL})", "조치하지 않으면", "처방 실행 시 기대", "목표", "범위"
SERIES = (ACTUAL, VACTUAL, BASE, EXP, TARGET)
DASH = {ACTUAL: [1, 0], VACTUAL: [5, 3], BASE: [6, 4], EXP: [1, 0], TARGET: [2, 3]}
WIDTH = {ACTUAL: 2.5, VACTUAL: 2.5, BASE: 2, EXP: 2.5, TARGET: 2}
SHAPES = {"개인 고객": "circle", "기업과 제휴처": "square", "키오스크와 사진관": "triangle-up"}
MAN = 1e4


def palette() -> dict[str, str]:
    """공통 테마 색(theme.COLORS). 실제는 청록, 처방 실행 시 기대는 회색 실선, 조치하지 않으면은 회색 점선(선 모양과 이름으로도
    구분), 범위 띠는 청록 15%, 기대보다 낮아진 실제는 빨강."""
    c = theme.COLORS
    return {ACTUAL: c["teal"], VACTUAL: c["teal"], BASE: c["gray"], EXP: c["gray"], TARGET: c["orange"],
            BAND: c["teal"], "plus": c["teal"], "minus": c["red"], "muted": c["sub_card"], "track": c["grid"],
            "surface": c["card"], "ink": c["ink"], "virtual": "#F3F4F6"}


def _man(v: float | None) -> float | None:
    return None if v is None else v / MAN


def _pct(v: float | None) -> str:
    return "—" if v is None else f"{v * 100:.0f}%"


# --------------------------------------------------------------------------- 그래프


def _x(months: list[str], angle: int = -45) -> alt.X:
    return alt.X("month:O", sort=months, title=None, axis=alt.Axis(labelAngle=angle, labelOverlap=True))


def scenario_chart(rows: list[dict], today: str, title: str, *, own_target: bool) -> alt.LayerChart:
    """실제, 조치하지 않으면, 처방 실행 시 기대(목표가 기대와 같으면 범례에 '목표 = 기대', 목표선은 따로 안 그림), 두 범위 띠.
    세로축이 0에서 시작하지 않아 선 끝에 마지막 달 값과 '조치하지 않으면 대비 +n%'를 숫자로 붙인다."""
    pal = palette()
    exp_name = EXP if own_target else f"{EXP} (목표 = 기대)"
    names = {ACTUAL: ACTUAL, VACTUAL: VACTUAL, BASE: BASE, EXP: exp_name, TARGET: TARGET}
    long, wide = [], []
    for r in rows:
        m = r["month"]
        vals = {ACTUAL: r["actual"] if not r["virtual"] else None, VACTUAL: r["actual"] if r["virtual"] else None,
                BASE: r["baseline"], EXP: r["expected"], TARGET: r["target"] if own_target else None}
        if m == today and any(x["virtual"] for x in rows):
            vals[VACTUAL] = r["actual"]                       # 가상 결과 선을 오늘 실제에 잇는다
        for k, v in vals.items():
            if v is not None:
                long.append({"month": m, "series": names[k], "value": v / MAN})
        wide.append({"month": m, **{names[k]: (round(v / MAN, 1) if v is not None else None) for k, v in vals.items()
                                    if own_target or k != TARGET},
                     "낮은 경우": _man(r["low"]), "높은 경우": _man(r["high"]),
                     "조치하지 않으면 하한": _man(r["base_lo"]), "조치하지 않으면 상한": _man(r["base_hi"])})
    df, wd = pd.DataFrame(long), pd.DataFrame(wide)
    order = [names[k] for k in SERIES if own_target or k != TARGET]
    shown = [s for s in order if s in set(df["series"])] if not df.empty else []
    key = {names[k]: k for k in SERIES}
    x = _x([r["month"] for r in rows])
    y_axis = alt.Axis(format=",.0f")
    color = alt.Color("series:N", title=None, scale=alt.Scale(domain=shown, range=[pal[key[s]] for s in shown]),
                      legend=alt.Legend(orient="top", symbolType="stroke", symbolStrokeWidth=2.5, labelLimit=320))
    dash = alt.StrokeDash("series:N", scale=alt.Scale(domain=shown, range=[DASH[key[s]] for s in shown]), legend=None)
    width = alt.StrokeWidth("series:N", scale=alt.Scale(domain=shown, range=[WIDTH[key[s]] for s in shown]), legend=None)
    base_band = alt.Chart(wd.dropna(subset=["조치하지 않으면 하한"])).mark_area(opacity=0.3, color=pal[BASE]).encode(
        x=x, y=alt.Y("조치하지 않으면 하한:Q", title=None, scale=alt.Scale(zero=False), axis=y_axis),
        y2="조치하지 않으면 상한:Q")
    band = alt.Chart(wd.dropna(subset=["낮은 경우"])).mark_area(opacity=0.15, color=pal[BAND]).encode(
        x=x, y=alt.Y("낮은 경우:Q", title=None, scale=alt.Scale(zero=False), axis=y_axis), y2="높은 경우:Q")
    lines = alt.Chart(df).mark_line(interpolate="monotone").encode(
        x=x, y=alt.Y("value:Q", title=None, scale=alt.Scale(zero=False), axis=y_axis), color=color, strokeDash=dash,
        strokeWidth=width, detail="series:N")
    # 홈의 월 매출 흐름과 같은 모양: 실제 점은 흰 속에 색 테두리와 값, 기대보다 낮아진 가상 실제는 빨강, 오늘 뒤 가상 구간은 회색 바탕
    below = {r["month"] for r in rows if r["virtual"] and r["actual"] is not None and r["expected"] is not None
             and r["actual"] < r["expected"]}
    act = pd.DataFrame([{"month": r["month"], "value": r["actual"] / MAN, "label": f"{r['actual'] / MAN:,.0f}",
                         "low": r["month"] in below} for r in rows if r["actual"] is not None])
    pts = alt.Chart(act).mark_point(filled=True, fill=pal["surface"], size=46, strokeWidth=2).encode(
        x=x, y="value:Q", color=alt.condition("datum.low", alt.value(pal["minus"]), alt.value(pal[ACTUAL])))
    pt_labels = alt.Chart(act).mark_text(dy=-11, fontSize=10.5, color=pal["muted"]).encode(x=x, y="value:Q", text="label:N")
    segs = []
    vrows = [r for r in rows if r["actual"] is not None]
    for a, b in zip(vrows, vrows[1:]):
        if b["month"] in below:
            segs += [{"month": a["month"], "value": a["actual"] / MAN, "seg": b["month"]},
                     {"month": b["month"], "value": b["actual"] / MAN, "seg": b["month"]}]
    red = alt.Chart(pd.DataFrame(segs)).mark_line(color=pal["minus"], strokeWidth=2.5, interpolate="monotone").encode(
        x=x, y="value:Q", detail="seg:N") if segs else None
    vmonths = [r["month"] for r in rows if r["virtual"]]
    shade = alt.Chart(pd.DataFrame({"a": [today], "b": [rows[-1]["month"]]})).mark_rect(color=pal["virtual"]).encode(
        x=alt.X("a:O", sort=[r["month"] for r in rows]), x2="b:O") if vmonths else None
    last = rows[-1]
    ends = []
    if last["baseline"] is not None and last["expected"] is not None:
        b = last["baseline"]
        ends.append({"month": last["month"], "value": b / MAN, "text": im.won(b), "dy": 14})
        pct = (last["expected"] / b - 1) * 100 if b else None
        ends.append({"month": last["month"], "value": last["expected"] / MAN, "dy": -10,
                     "text": im.won(last["expected"]) + (f" · 조치하지 않으면 대비 {pct:+.1f}%" if pct is not None else "")})
        if own_target and last["target"] is not None:
            tp = (last["target"] / b - 1) * 100 if b else None
            ends.append({"month": last["month"], "value": last["target"] / MAN, "dy": -24,
                         "text": f"목표 {im.won(last['target'])}" + (f" · {tp:+.1f}%" if tp is not None else "")})
    end_df = pd.DataFrame(ends)
    end_enc = dict(x=x, y="value:Q", text="text:N", yOffset="dy:Q")
    end_t = alt.layer(                                 # 선과 띠 위에서도 읽히게 바탕색 테두리를 먼저 깐다
        alt.Chart(end_df).mark_text(align="right", dx=-4, fontWeight="bold", color=pal["surface"], stroke=pal["surface"],
                                    strokeWidth=4).encode(**end_enc),
        alt.Chart(end_df).mark_text(align="right", dx=-4, fontWeight="bold", color=pal["muted"]).encode(**end_enc)
    ) if ends else None
    rule_df = pd.DataFrame({"month": [today], "label": [f"오늘 ({today})"]})
    rule = alt.Chart(rule_df).mark_rule(color=pal["muted"], strokeDash=[3, 3]).encode(x=x)
    rule_t = alt.Chart(rule_df).mark_text(align="left", dx=4, dy=-6, color=pal["muted"], baseline="top").encode(
        x=x, y=alt.value(0), text="label:N")
    hover = alt.selection_point(fields=["month"], nearest=True, on="pointerover", empty=False, clear="pointerout")
    tips = [alt.Tooltip("month:O", title="달")] + [alt.Tooltip(f"{s}:Q", title=f"{s} (만 원)", format=",.0f")
                                                  for s in order if s in wd] + \
           [alt.Tooltip(f"{k}:Q", title=f"{k} (만 원)", format=",.0f")
            for k in ("낮은 경우", "높은 경우", "조치하지 않으면 하한", "조치하지 않으면 상한")]
    cross = alt.Chart(wd).mark_rule(color=pal["muted"], strokeWidth=12, opacity=0).encode(
        x=x, tooltip=tips).add_params(hover)
    cross_line = alt.Chart(wd).mark_rule(color=pal["muted"], strokeWidth=1).encode(x=x).transform_filter(hover)
    layers = ([shade] if shade is not None else []) + [base_band, band, lines] + ([red] if red is not None else []) + \
        [pts, pt_labels, rule, rule_t, cross, cross_line] + ([end_t] if end_t is not None else [])
    return alt.layer(*layers).properties(title=title, height=320)


def protect_charts(rows: list[dict], today: str, title: str, tag: str) -> tuple[alt.LayerChart, alt.LayerChart]:
    """처방으로 지키는 매출: 달마다 (기대 − 조치하지 않으면) 막대와 범위, 누적 선과 범위. 오늘 뒤 실제가 있으면
    (실제 − 조치하지 않으면)을 점으로 겹친다. 두 선을 매출 축 위에 겹치는 대신 차이만 크게."""
    pal = palette()
    after = [r for r in rows if r["month"] > today and r["protect"] is not None]
    cum = {"mid": 0.0, "lo": 0.0, "hi": 0.0, "real": 0.0}
    recs = []
    for r in after:
        cum["mid"] += r["protect"]
        cum["lo"] += r["protect_lo"]
        cum["hi"] += r["protect_hi"]
        real = (r["actual"] - r["baseline"]) if r["actual"] is not None else None
        if real is not None:
            cum["real"] += real
        recs.append({"month": r["month"], "mid": r["protect"] / MAN, "lo": r["protect_lo"] / MAN, "hi": r["protect_hi"] / MAN,
                     "cmid": cum["mid"] / MAN, "clo": cum["lo"] / MAN, "chi": cum["hi"] / MAN,
                     "real": None if real is None else real / MAN, "creal": cum["real"] / MAN if real is not None else None,
                     "label": im.won(r["protect"], sign=True)})
    df = pd.DataFrame(recs)
    months = list(df["month"])
    x = _x(months, angle=0 if len(months) <= 6 else -45)
    real_name = f"실제 − 조치하지 않으면 ({im.VIRTUAL})" if tag else "실제 − 조치하지 않으면"
    has_real = "real" in df and df["real"].notna().any()
    dom = ["기대 − 조치하지 않으면", real_name] if has_real else ["기대 − 조치하지 않으면", real_name][:1]
    col = alt.Color("선:N", title=None, scale=alt.Scale(domain=dom, range=[pal[BAND], pal["ink"]][:len(dom)]),
                    legend=alt.Legend(orient="top", labelLimit=320))
    base = alt.Chart(df.assign(선=dom[0])).encode(x=x)
    bars = base.mark_bar(cornerRadiusEnd=4, opacity=0.85).encode(
        y=alt.Y("mid:Q", title=None, axis=alt.Axis(format=",.1f")), color=col,
        tooltip=[alt.Tooltip("month:O", title="달"), alt.Tooltip("mid:Q", title="기대 (만 원)", format=",.1f"),
                 alt.Tooltip("lo:Q", title="낮은 경우 (만 원)", format=",.1f"),
                 alt.Tooltip("hi:Q", title="높은 경우 (만 원)", format=",.1f")])
    err = base.mark_errorbar(color=pal["muted"], thickness=1.5, ticks=True).encode(y=alt.Y("lo:Q", title=None), y2="hi:Q")
    last = df.tail(1)
    label = alt.Chart(last).mark_text(dy=-10, color=pal["muted"], baseline="bottom").encode(
        x=x, y="hi:Q", text="label:N")
    layers = [bars, err, label]
    real = df.dropna(subset=["real"]) if has_real else df.iloc[0:0]
    if not real.empty:
        layers.append(alt.Chart(real.assign(선=dom[1])).mark_point(shape="diamond", size=90, filled=True).encode(
            x=x, y="real:Q", color=col, tooltip=[alt.Tooltip("month:O", title="달"),
                                                 alt.Tooltip("real:Q", title="실제 − 조치하지 않으면 (만 원)", format=",.1f")]))
    monthly = alt.layer(*layers).properties(title=alt.TitleParams([f"{title} (월, 만 원)", f"가는 선은 낮은~높은 경우 · 가정{tag}"]),
                                           height=230)
    cbase = alt.Chart(df.assign(선=dom[0])).encode(x=x)
    cband = cbase.mark_area(opacity=0.15, color=pal[BAND]).encode(y=alt.Y("clo:Q", title=None, axis=alt.Axis(format=",.0f")),
                                                                 y2="chi:Q")
    cline = cbase.mark_line(point=True, strokeWidth=2.5).encode(
        y="cmid:Q", color=col, tooltip=[alt.Tooltip("month:O", title="달"),
                                        alt.Tooltip("cmid:Q", title="누적 기대 (만 원)", format=",.0f"),
                                        alt.Tooltip("clo:Q", title="누적 낮은 경우", format=",.0f"),
                                        alt.Tooltip("chi:Q", title="누적 높은 경우", format=",.0f")])
    clabel = alt.Chart(last.assign(t=last["cmid"].map(lambda v: im.won(v * MAN, sign=True)))).mark_text(
        align="right", dx=-6, dy=-10, color=pal["muted"]).encode(x=x, y="cmid:Q", text="t:N")
    clayers = [cband, cline, clabel]
    if not real.empty:
        clayers.append(alt.Chart(real.assign(선=dom[1])).mark_line(point=alt.OverlayMarkDef(shape="diamond", size=80),
                                                                    strokeDash=[5, 3]).encode(x=x, y="creal:Q", color=col))
    cumulative = alt.layer(*clayers).properties(
        title=alt.TitleParams([f"{title} 누적 (만 원)", f"띠는 낮은~높은 경우 · 가정{tag}"]), height=230)
    return monthly, cumulative


def gap_chart(gap: list[dict], title: str) -> alt.LayerChart:
    pal = palette()
    df = pd.DataFrame([{"month": g["month"], "gap": g["gap"] / MAN,
                        "부호": "실제가 기대보다 많음 (+)" if g["gap"] >= 0 else "실제가 기대보다 적음 (−)",
                        "label": im.won(g["gap"], sign=True)} for g in gap])
    dom = ["실제가 기대보다 많음 (+)", "실제가 기대보다 적음 (−)"]
    base = alt.Chart(df).encode(x=_x(list(df["month"]), angle=0))
    bars = base.mark_bar(cornerRadiusEnd=4, size=28).encode(
        y=alt.Y("gap:Q", title=None, axis=alt.Axis(format=",.1f")),
        color=alt.Color("부호:N", title=None, scale=alt.Scale(domain=dom, range=[pal["plus"], pal["minus"]]),
                        legend=alt.Legend(orient="top")),
        tooltip=[alt.Tooltip("month:O", title="달"), alt.Tooltip("label:N", title="실제 − 기대")])
    text = base.mark_text(dy=alt.ExprRef("datum.gap >= 0 ? -8 : 12"), color=pal["muted"]).encode(
        y="gap:Q", text="label:N")
    zero = alt.Chart(pd.DataFrame({"z": [0]})).mark_rule(color=pal["muted"]).encode(y="z:Q")
    return alt.layer(bars, zero, text).properties(title=f"{title} · 만 원", height=220)


def summary_chart(s: dict[str, float], n: int) -> alt.LayerChart:
    pal = palette()
    worst = s["최악"]
    order = ["최악", "낮은 경우", "기대", "높은 경우"]
    colors = {"최악": pal[BASE], "낮은 경우": pal[BAND], "기대": pal[BAND], "높은 경우": pal[BAND]}
    df = pd.DataFrame([{"경우": k, "value": s[k] / MAN, "op": 0.45 if k in ("낮은 경우", "높은 경우") else 1.0,
                        "label": im.won(s[k]) + ("" if k == "최악" else f" ({im.won(s[k] - worst, sign=True)})")}
                       for k in order])
    base = alt.Chart(df).encode(y=alt.Y("경우:N", sort=order, title=None, scale=alt.Scale(paddingInner=0.3)))
    bars = base.mark_bar(cornerRadiusEnd=4).encode(
        x=alt.X("value:Q", title=None, axis=alt.Axis(labels=False, ticks=False, grid=False)),
        color=alt.Color("경우:N", scale=alt.Scale(domain=order, range=[colors[k] for k in order]), legend=None),
        opacity=alt.Opacity("op:Q", legend=None, scale=None),
        tooltip=[alt.Tooltip("경우:N"), alt.Tooltip("label:N", title="누적")])
    text = base.mark_text(align="left", dx=4, color=pal["muted"]).encode(x="value:Q", text="label:N")
    return alt.layer(bars, text).properties(title=f"앞으로 {n}개월 누적 (만 원) · 가정", height=alt.Step(30))


def target_bar(actual: float, target: float) -> alt.LayerChart:
    pal = palette()
    df = pd.DataFrame([{"k": "목표", "v": target / MAN}, {"k": "실제", "v": actual / MAN}])
    track = alt.Chart(df[df["k"] == "목표"]).mark_bar(color=pal["track"], cornerRadiusEnd=4, height=30).encode(
        x=alt.X("v:Q", title=None, scale=alt.Scale(domainMax=max(actual, target) / MAN * 1.05)),
        tooltip=[alt.Tooltip("v:Q", title="목표 (만 원)", format=",.0f")])
    bar = alt.Chart(df[df["k"] == "실제"]).mark_bar(color=pal[ACTUAL], cornerRadiusEnd=4, height=14).encode(
        x="v:Q", tooltip=[alt.Tooltip("v:Q", title="실제 (만 원)", format=",.0f")])
    tick = alt.Chart(df[df["k"] == "목표"]).mark_tick(color=pal[TARGET], thickness=3, size=40).encode(x="v:Q")
    return alt.layer(track, bar, tick).properties(height=90)


def index_chart(res: dict, view: str, scope: str, months: int, title: str = "") -> alt.LayerChart | None:
    """유형 셋을 한 그래프에. 금액 단위가 달라 오늘(기준 달) = 100인 지수로. 색은 실제와 기대, 유형은 점 모양과 이름표."""
    pal = palette()
    today = res["today"]
    if today is None:
        return None
    end = im.shift(today, months)
    recs = []
    for t in im.TYPES:
        v = im.view_of(res, t, view, scope)
        if not v:
            continue
        rows = {r["month"]: r for r in v["rows"]}
        base = (rows.get(today) or {}).get("actual")
        if not base:
            continue
        for r in v["rows"]:
            if r["month"] > end:
                continue
            if r["actual"] is not None:
                recs.append({"month": r["month"], "유형": t, "series": VACTUAL if r["virtual"] else ACTUAL,
                             "지수": r["actual"] / base * 100})
            if r["expected"] is not None:
                recs.append({"month": r["month"], "유형": t, "series": EXP, "지수": r["expected"] / base * 100})
    if not recs:
        return None
    df = pd.DataFrame(recs)
    shown = [s for s in (ACTUAL, VACTUAL, EXP) if s in set(df["series"])]
    types = [t for t in im.TYPES if t in set(df["유형"])]
    x = _x(sorted(set(df["month"])))
    enc = dict(x=x, y=alt.Y("지수:Q", title=None, scale=alt.Scale(zero=False)),
               color=alt.Color("series:N", title=None, scale=alt.Scale(domain=shown, range=[pal[s] for s in shown]),
                               legend=alt.Legend(orient="top", symbolType="stroke")),
               strokeDash=alt.StrokeDash("series:N", scale=alt.Scale(domain=shown, range=[DASH[s] for s in shown]),
                                         legend=None),
               detail="유형:N")
    lines = alt.Chart(df).mark_line(strokeWidth=2).encode(**enc)
    pts = alt.Chart(df).mark_point(size=70, filled=True).encode(
        x=x, y="지수:Q", color=alt.Color("series:N", scale=alt.Scale(domain=shown, range=[pal[s] for s in shown]),
                                       legend=None),
        shape=alt.Shape("유형:N", title="고객 유형", scale=alt.Scale(domain=types, range=[SHAPES[t] for t in types]),
                        legend=alt.Legend(orient="top")),
        tooltip=[alt.Tooltip("month:O", title="달"), "유형:N", alt.Tooltip("series:N", title="선"),
                 alt.Tooltip("지수:Q", format=",.1f")])
    last = df.sort_values("month").groupby(["유형", "series"]).tail(1)
    labels = alt.Chart(last[last["series"] == EXP]).mark_text(align="left", dx=6, color=pal["muted"]).encode(
        x=x, y="지수:Q", text="유형:N")
    rule = alt.Chart(pd.DataFrame({"month": [today]})).mark_rule(color=pal["muted"], strokeDash=[3, 3]).encode(x=x)
    return alt.layer(lines, pts, labels, rule).properties(title=title, height=320)


def effect_bars(res: dict, view: str, scope: str) -> alt.LayerChart | None:
    pal = palette()
    recs = []
    for t in im.TYPES:
        v = im.view_of(res, t, view, scope)
        if v:
            e = v["effect"]
            recs.append({"유형": t, "mid": e["mid"] / MAN, "lo": e["lo"] / MAN, "hi": e["hi"] / MAN,
                         "label": f"월 {im.won(e['mid'])} ({im.won(e['lo'])}~{im.won(e['hi'])})"})
    if not recs:
        return None
    df = pd.DataFrame(recs)
    base = alt.Chart(df).encode(y=alt.Y("유형:N", sort=list(im.TYPES), title=None, scale=alt.Scale(paddingInner=0.35)))
    bars = base.mark_bar(color=pal[BAND], cornerRadiusEnd=4).encode(
        x=alt.X("mid:Q", title=None),
        tooltip=[alt.Tooltip("유형:N"), alt.Tooltip("label:N", title="기대 (낮은~높은)")])
    err = base.mark_errorbar(color=pal["muted"], thickness=1.5, ticks=True).encode(
        x=alt.X("lo:Q", title=None), x2="hi:Q")
    text = base.mark_text(align="left", dx=6, color=pal["muted"]).encode(x="hi:Q", text="label:N")
    return alt.layer(bars, err, text).properties(title="유형별 처방 실행 시 기대 효과 (월, 만 원, 다 들어온 뒤) · 가정",
                                                 height=alt.Step(44))


def hbars(rows: list[dict], key: str, title: list[str]) -> alt.LayerChart:
    pal = palette()
    df = pd.DataFrame([{key: r[key], "value": r["value"] / MAN, "label": im.won(r["value"]), "code": r.get("code", "")}
                       for r in rows])
    order = list(df[key])
    base = alt.Chart(df).encode(y=alt.Y(f"{key}:N", sort=order, title=None, axis=alt.Axis(labelLimit=180),
                                       scale=alt.Scale(paddingInner=0.3)))
    tips = [alt.Tooltip(f"{key}:N", title="이름"), alt.Tooltip("label:N", title="금액")] + \
        ([alt.Tooltip("code:N", title="코드")] if df["code"].astype(bool).any() else [])
    bars = base.mark_bar(color=pal[BAND], cornerRadiusEnd=4).encode(x=alt.X("value:Q", title=None), tooltip=tips)
    text = base.mark_text(align="left", dx=4, color=pal["muted"]).encode(x="value:Q", text="label:N")
    return alt.layer(bars, text).properties(title=alt.TitleParams([title[0], *title[1:-1], f"{title[-1]} · 월 기대 효과 (만 원)"]
                                                                  if len(title) > 1 else title), height=alt.Step(30))


def backtest_chart(bt: dict, phi: float, title: str) -> alt.LayerChart:
    pal = palette()
    damped, linear = f"학습 기간만으로 그린 감쇠 추세 ({phi:g})", "학습 기간만으로 그린 직선 추세"
    recs = []
    for r in bt["rows"]:
        recs.append({"month": r["month"], "series": ACTUAL, "value": r["actual"] / MAN})
        if r["damped"] is not None:
            recs.append({"month": r["month"], "series": damped, "value": r["damped"] / MAN})
            recs.append({"month": r["month"], "series": linear, "value": r["linear"] / MAN})
    df = pd.DataFrame(recs)
    dom = [ACTUAL, damped, linear]
    months = [r["month"] for r in bt["rows"]]
    x = _x(months)
    ev = bt["eval_months"]
    shade = alt.Chart(pd.DataFrame({"a": [ev[0]], "b": [ev[-1]]})).mark_rect(opacity=0.12, color=pal["muted"]).encode(
        x=alt.X("a:O", sort=months), x2="b:O") if len(ev) > 1 else \
        alt.Chart(pd.DataFrame({"month": ev})).mark_rule(color=pal["muted"], strokeWidth=14, opacity=0.12).encode(x=x)
    lines = alt.Chart(df).mark_line(point=True).encode(
        x=x, y=alt.Y("value:Q", title=None, scale=alt.Scale(zero=False), axis=alt.Axis(format=",.0f")),
        color=alt.Color("series:N", title=None, scale=alt.Scale(domain=dom, range=[pal[ACTUAL], pal[BASE], pal["muted"]]),
                        legend=alt.Legend(orient="top", symbolType="stroke", labelLimit=320)),
        strokeDash=alt.StrokeDash("series:N", scale=alt.Scale(domain=dom, range=[DASH[ACTUAL], DASH[BASE], [2, 2]]),
                                  legend=None),
        tooltip=[alt.Tooltip("month:O", title="달"), alt.Tooltip("series:N", title="선"),
                 alt.Tooltip("value:Q", title="만 원", format=",.0f")])
    return alt.layer(shade, lines).properties(title=title, height=240)


def survey_charts(trend: list[dict]) -> alt.HConcatChart:
    pal = palette()
    df = pd.DataFrame(trend)
    out = []
    for col, fmt, scale in (("응답률", ".0%", alt.Scale(domain=[0, 1])), ("만족도", ".1f", alt.Scale(domain=[1, 5])),
                            ("원인 비율", ".0%", alt.Scale(domain=[0, 1]))):
        out.append(alt.Chart(df.dropna(subset=[col])).mark_line(point=alt.OverlayMarkDef(size=60), color=pal[ACTUAL]).encode(
            x=alt.X("회차:O", sort=None, title=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y(f"{col}:Q", title=None, scale=scale, axis=alt.Axis(format=fmt)),
            tooltip=["회차:O", alt.Tooltip(f"{col}:Q", format=fmt), "답한 고객:Q"]).properties(title=col, width=220,
                                                                                         height=180))
    return alt.hconcat(*out)


# --------------------------------------------------------------------------- 화면 조각


GRAY = f"color:{theme.COLORS['sub_card']}"


def _assumption_box(res: dict, key: str) -> None:
    with st.expander("가정값 보기 (기대, 범위, 기본 목표에 쓴 값)"):
        for line in res["assumptions"]:
            st.markdown(f"- {line}")
        st.caption("가정값은 docs/assets/assumptions.csv와 thresholds.csv에서 읽습니다. 회사 자료로 바꾸면 이 화면 숫자가 따라 바뀝니다.")


def _tag(res: dict) -> str:
    return f" · {im.VIRTUAL}" if res["virtual"] else ""


def _hover(name: str, code: str) -> str:
    """이름만 보이고 코드는 마우스를 올렸을 때만."""
    import html

    return f'<span title="{html.escape(code)}">{html.escape(name)}</span>'


def cause_name(res: dict, code: str) -> str:
    return res["names"]["cause"].get(code, code)


def action_name(res: dict, aid: str, fallback: str = "") -> str:
    return res["names"]["action"].get(aid, fallback or aid)


def who_counts(res: dict, codes: list[str]) -> str:
    """'거래처 2곳, 개인 고객 1명'처럼 단위를 나눠 쓴다."""
    acct = sum(1 for t in im.ACCOUNT_TYPES for c in res["groups"][t].get("target_codes", []) if c in codes)
    ppl = sum(1 for c in res["groups"][im.PERSONAL].get("target_codes", []) if c in codes)
    parts = ([f"거래처 {acct}곳"] if acct else []) + ([f"개인 고객 {ppl}명"] if ppl else [])
    return ", ".join(parts) or "없음"


def _grey(col, label: str, text: str, note: str = "") -> None:
    theme.html(f"<div style='font-size:0.875rem'>{theme.esc(label)}</div>"
               f"<div style='font-size:1.6rem;font-weight:300;{GRAY};padding:0.15rem 0'>{theme.esc(text)}</div>", col)
    if note:
        col.caption(note)


def kpi_block(res: dict, k: dict, months: int, ws: dict | None = None) -> None:
    tag = _tag(res)
    with theme.card("imp-plan"):
        theme.card_title("처방하면", "가정")
        c = st.columns(3)
        p = k["plan"]["지키는 매출"] or {}
        c[0].metric(f"앞으로 {months}개월 지키는 매출", im.won(p.get("mid")),
                    help="처방 실행 시 기대 − 조치하지 않으면을 위에서 고른 전망 기간만큼 더한 값")
        c[0].caption(f"범위 {im.won(p.get('lo'))}~{im.won(p.get('hi'))}")
        o = k["plan"]["남은 기회 금액"]
        c[1].metric("남은 기회 금액 (월)", im.won(o["value"]),
                    help="승인됐지만 실행 안 된 처방, 한도 초과 보류, 확인 필요, 승인 전 제안의 기대 효과. 고객마다 가장 큰 처방 하나")
        c[1].caption(f"처방 {o['n']}건")
        g = k["plan"]["목표까지 남은 금액"]
        gv = g.get("value")
        c[2].metric(f"목표까지 남은 금액 ({g.get('month') or '—'})" + (" (가상)" if g.get("virtual") else ""),
                    im.won(gv) if gv is None or gv > 0 else f"목표를 {im.won(-gv)} 넘음", help=g.get("basis") or "")
        c[2].caption(g.get("basis") or "")
    if ws is not None:
        work_row(ws)
    r = k["result"]
    with theme.card("imp-result"):
        theme.card_title("실행 결과", im.VIRTUAL if r["집계"] and res["virtual"] else "")
        c = st.columns(4)
        if not r["집계"]:
            for col, label in zip(c, ("지킨 매출 (월)", "처방 실행률", "목표 달성률", "회복된 거래처")):
                _grey(col, label, "실행 뒤에 집계", f"{r['why']}입니다" if r["why"] else "")
        else:
            sv = r["지킨 매출"]
            c[0].metric("지킨 매출 (월, 가상)", im.won(sv["value"]),
                        help=f"기대 효과 월 {im.won(sv['of'])} 중 실행된 처방의 몫. 가정")
            c[0].caption(f"기대 효과의 {_pct(sv['share'])}")
            e = r["처방 실행률"]
            c[1].metric("처방 실행률 (가상)", _pct(e["value"]), help="승인된 처방 중 실행된 것")
            c[1].caption(f"승인 {e['of']}건 중 {e['n']}건")
            a = r.get("목표 달성률")
            if a:
                theme.metric(c[2], f"목표 달성률 ({a['month']}, 가상)", _pct(a["value"]),
                             theme.pct_delta(a["value"], a.get("prev")),
                             help=f"실제 {im.won(a['actual'])} ÷ 목표 {im.won(a['target'])}. 아래 목표 달성 그래프와 같은 달")
                c[2].caption(a["compare"] or "비교할 앞 달 실적 없음")
            else:
                _grey(c[2], "목표 달성률", "실적이 들어오면 집계")
            rc = r["회복된 거래처"]
            rate = rc.get("rate")
            _grey(c[3], "회복된 거래처", "거래처별 실적 뒤 집계",
                  (f"처방 대상 하락 거래처 매출 회복률 {_pct(rate['value'])} ({rate['month']}, 가상)" if rate else rc["note"]))
    pre, resp = k.get("pre"), k.get("response")
    if pre or resp:
        with theme.card("imp-now"):
            theme.card_title("현황")
            c = st.columns(4)
            if pre:
                word = "더 떨어짐" if pre["change"] < 0 else "올라감"
                theme.html(f"<div style='font-size:0.875rem'>조치 전 현황 ({theme.esc(pre['from'])} → {theme.esc(pre['to'])})</div>"
                           f"<div style='font-size:1.15rem;{GRAY};padding:0.15rem 0'>조치하지 않은 동안 "
                           f"{abs(pre['change']) * 100:.0f}% {word}</div>", c[0],
                           help=f"처방 대상 중 진단 때 떨어진 거래처 {pre['n']}곳의 매출 {im.won(pre['before'])} → "
                                   f"{im.won(pre['after'])}. 떨어진 매출 대비로는 {_pct(pre['vs_lost'])}. 처방이 필요한 근거입니다")
                if pre.get("dropped"):
                    c[0].caption(f"진단 때 떨어진 거래처 {pre['dropped']}곳 중 {pre['recovered']}곳은 조치 없이 돌아옴")
            if resp:
                col = c[1] if pre else c[0]
                theme.metric(col, f"응답률 ({resp['round']}{', 가상' if resp['virtual'] else ''})", _pct(resp["value"]),
                             theme.pct_delta(resp["value"], resp.get("prev")),
                             help="그 회차에 답한 고객 ÷ 고객")
                if resp.get("prev") is not None:
                    col.caption(resp["compare"])


def work_row(ws: dict) -> None:
    """일하는 시간: 한 회차(이 실행)에 역할별로 사람이 쓴 시간, AI 처리 시간, 실행 비용. 지금 방식 시간이 있으면 줄어든 시간."""
    with theme.card("imp-work"):
        theme.card_title("일하는 시간", "이 회차")
        c = st.columns(5)
        for col, role in zip(c, im.ROLES):
            v, cur = ws["roles"][role], ws["current"][role]
            if v["cards"]:
                col.metric(f"{role} (사람)", im.duration(v["seconds"]),
                           help=f"승인 카드 {v['cards']}장. 카드를 처음 연 때부터 승인·반려를 저장한 때까지, 카드마다 "
                                f"{ws['cap_minutes']:g}분에서 자름")
                note = f"승인 카드 {v['cards']}장"
                if cur["saved_seconds"] is not None:
                    note += (f" · 지금 방식 {cur['hours']:g}시간 대비 {im.duration(abs(cur['saved_seconds']))} "
                             + ("줄어듦" if cur["saved_seconds"] >= 0 else "늘어남"))
                col.caption(note)
            else:
                _grey(col, f"{role} (사람)", "리허설 뒤에 집계")
            if cur["hours"] is None:
                col.caption("지금 방식 시간: 본선 당일 확인")
            elif not v["cards"]:
                col.caption(f"지금 방식 {cur['hours']:g}시간 (가정값 {cur['filled']}/{cur['of']}칸)")
        c[3].metric("AI 처리 시간", im.duration(ws["ai_seconds"]), help="단계마다 시작부터 끝(완료, 승인 대기)까지의 합. 사람 승인을 기다린 시간은 뺌")
        c[3].caption("모델 호출과 코드 처리")
        c[4].metric("실행 비용", f"${ws['cost_usd']:,.2f}", help=f"이 실행의 모델 호출 비용. 원화는 {ws['fx']}")
        c[4].caption(f"{ws['cost_krw']:,.0f}원 (환율 가정)")
        real = ws.get("real")
        if real:                                  # 시연용 가상 모델로 돈 실행: 실제 모델로 돌렸다면(참고)
            c[3].caption("실제 모델 기준 " + (f"약 {about_minutes(real['seconds'])}" if real["seconds"] is not None
                                            else "기록 없음"), help=real["about"])
            c[4].caption(f"실제 모델 기준 약 ${real['cost_usd']:,.2f}({real['cost_krw']:,.0f}원)"
                         if real["cost_usd"] is not None else "실제 모델 기준: 가격 모름", help=real["about"])
        st.caption(f"사람 시간은 승인 카드를 처음 연 때부터 승인이나 반려를 저장한 때까지입니다(카드마다 {ws['cap_minutes']:g}분에서 자름). "
                   "지금 방식 시간(설문 취합, 분석, 보고서 작성, 처방 회의)은 가정값 표의 '지금 방식 시간' 칸에서 읽습니다.")


def about_minutes(seconds: float) -> str:
    """'약 N분'에 넣을 말. 1분 아래는 '1분 미만', 1시간 넘으면 'N시간 M분'."""
    if seconds < 60:
        return "1분 미만"
    m = round(seconds / 60)
    return f"{m // 60}시간 {m % 60}분" if m >= 60 else f"{m}분"


def group_tab(res: dict, inp: Any, name: str, view: str, scope: str, months: int) -> None:
    g = res["groups"].get(name) or {}
    v = im.view_of(res, name, view, scope)
    if not v:
        rounds = list((inp.period_split or {}).get("rounds") or [])
        if name == im.TOTAL:
            st.info("매출 자료가 있는 유형이 없어 전체 그래프를 그릴 수 없습니다. 매출 자료를 연결하면 보입니다.")
            return
        st.info(f"{name}: 매출 자료가 없어 그래프 대신 설문 추이를 보입니다. 매출 자료를 연결하면 보입니다. "
                f"({g['series'].note if g.get('series') else ''})")
        trend = im.survey_trend(name, inp.responses, inp.customers, inp.cause_results, rounds)
        if trend:
            theme.chart(survey_charts(trend), width="content")
        return
    today = res["today"]
    tag = _tag(res)
    codes = g.get("target_codes") if name != im.TOTAL else [c for t in im.TYPES for c in res["groups"][t].get("target_codes", [])]
    if scope == im.TARGETS and not codes:
        st.info(f"{name}: 승인된 처방(승인 ② 전이면 제안)을 받는 고객이 없습니다. '전체 고객'으로 보면 유형 전체가 보입니다.")
        return
    end = im.shift(today, months)
    rows = [r for r in v["rows"] if r["month"] <= end]
    who = f"처방 대상({who_counts(res, codes)})" if scope == im.TARGETS else "전체 고객"
    own = bool(v["target_override"])
    theme.chart(scenario_chart(rows, today, f"{name} · {who} 월 {view} (만 원) · 기대와 범위는 가정{tag}", own_target=own))
    st.caption(f"조치하지 않으면: {g.get('baseline_note', '')}. 회색 띠는 조치하지 않으면의 범위, 파란 띠는 처방 실행 시 "
               f"낮은 경우~높은 경우. 처방 실행 시 기대 = 조치하지 않으면 + 승인된 처방의 기대 효과 × 성공 가능성(실행 다음 달부터 "
               f"{res['settings']['ramp_months']}개월에 걸쳐 들어옴). "
               + (("목표선은 영업 팀장이 고친 값" + (" − 나머지 고객의 조치하지 않으면(처방 대상이 채울 몫)." if scope == im.TARGETS
                                               else ".")) if own else "목표는 기대와 같아 따로 그리지 않았습니다."))
    if res.get("retention"):
        retention_box(res, name, view, rv=res.get("_rv"))
    if res.get("natural_ref") is not None and name == im.TOTAL:
        natural_box(res)
    if g.get("target_without_data"):
        st.caption(f"매출 자료가 없는 처방 대상 {len(g['target_without_data'])}곳·명은 처방 대상 선에 들어가지 않았습니다.")
    gap = [x for x in v["gap"] if x["month"] <= end]
    if res["virtual"] and gap:                      # 이상과 현실 차이는 앞당긴 뒤에만, 시나리오 바로 아래
        theme.chart(gap_chart(gap, f"이상과 현실 차이 (실제 − 기대){tag}"))
    _assumption_box(res, name)
    m1, m2 = protect_charts(rows, today, "처방으로 지키는 매출", tag)
    c1, c2 = st.columns(2)
    theme.chart(m1, c1)
    theme.chart(m2, c2)


def retention_box(res: dict, name: str, view: str, rv: Any = None) -> None:
    """36부: 유지 가치 스위치가 켜진 실행만. 해지 위험 거래처와 두 선에 들어간 같은 가정."""
    r = res["retention"]
    rows = [(c, a) for c, a in sorted(r["accounts"].items()) if name == im.TOTAL or a["ctype"] == name]
    if not rows:
        return
    n = r.get("months")
    st.caption(f"해지 위험 거래처 {len(rows)}곳은 같은 가정으로 두 선에 들어갑니다. 조치하지 않으면은 다음 달부터 월 {view} × "
               f"해지 위험 가중(가정)을 뺀 선. 처방 실행 시 기대는 승인된 유지형 처방이 있는 곳에서 그 값 × 성공 가능성을 되돌린 선. "
               f"처방 카드의 기대 효과는 거래 유지 가치(월 이익 × 해지 위험 가중(가정) × {n}개월)")
    show = (rv.text if rv is not None else (lambda x: x))
    tbl = []
    for c, a in rows:
        pk = r["picks"].get(c)
        tbl.append({"거래처": show(c), "해지 위험": a["kind"] + (f" {', '.join(a['evidence'])}" if a["kind"] != "위험 상태" else ""),
                    f"월 {view}(기대 수준)": im.won(a["loss"][view] / (a["w"] / 100) if a["w"] else 0),
                    "해지 위험 가중(가정)": f"{a['w']:g}% ({a['w_lo']:g}~{a['w_hi']:g}%)",
                    f"달마다 줄어드는 {view}": im.won(a["loss"][view]),
                    "유지형 처방": (f"{pk['action_id']} {res['names']['action'].get(pk['action_id'], '')} ({pk['source']}, {pk['status']})"
                                if pk else "없음"),
                    f"달마다 되돌리는 {view}": im.won(a["loss"][view] * pk["success_p"]) if pk else "0원",
                    "성공 가능성": f"{pk['success_p'] * 100:.0f}%" if pk else ""})
    st.dataframe(pd.DataFrame(tbl), hide_index=True)


def natural_box(res: dict) -> None:
    """36부: 원인별 자연 회복 비율(참고 줄). 보정은 '자연 회복 비율 보정' 스위치가 켜졌을 때만."""
    rates = res["natural_ref"]
    names = res["names"]["cause"]
    if not rates:
        st.caption("원인별 자연 회복 비율(참고): 처방 없이 하락한 거래처가 없어 셀 수 없음")
        return
    on = bool(res.get("natural"))
    st.caption("원인별 자연 회복 비율(참고). 그 원인으로 하락하고 처방이 없던 거래처 중 처방 없이 평가 기간에 회복한 비율"
               + (". '조치하지 않으면' 선에 이 비율을 넣음(자연 회복 비율 보정 켜짐)" if on else
                  ". '조치하지 않으면' 선에는 넣지 않음(자연 회복 비율 보정 꺼짐)"))
    st.dataframe(pd.DataFrame([{"원인": f"{c} {names.get(c, '')}".strip(), "처방 없던 하락 거래처": f"{v['dropped']}곳",
                                "스스로 회복": f"{v['recovered']}곳",
                                "자연 회복 비율": "" if v.get("rate") is None else f"{v['rate'] * 100:.0f}%",
                                "비고": "가상 포함" if v.get("virtual") else ""} for c, v in sorted(rates.items())]),
                 hide_index=True)


def compare_tab(res: dict, view: str, scope: str, months: int) -> None:
    ch = index_chart(res, view, scope, months, f"유형 셋의 흐름 · {scope} (오늘 = 100 지수) · 기대는 가정{_tag(res)}")
    if ch is None:
        st.info("이 범위에 매출 자료가 있는 유형이 없습니다.")
        return
    theme.chart(ch)
    st.caption("유형마다 금액 단위가 달라 오늘(기준 달)을 100으로 맞췄습니다. 색은 실제와 기대, 점 모양과 끝 이름표는 유형입니다.")
    st.caption("막대는 기대, 가는 선은 낮은 경우~높은 경우입니다.")
    eb = effect_bars(res, view, scope)
    if eb is not None:
        theme.chart(eb)
    _assumption_box(res, "compare")


def goal_and_fill(res: dict, k: dict, units: Any, view: str, run_id: str, rv: Any) -> list[dict]:
    """목표까지 남은 금액과 처방 목록. 목표 달성 막대는 숫자 칸의 목표 달성률과 같은 달, 같은 값(전체, 전체 고객)."""
    theme.card_title("목표까지 남은 금액과 처방 목록")
    opps = im.opportunities(res, units, view)
    a = k["result"].get("목표 달성률")
    if a:
        st.markdown(f"**목표 달성 {a['month']}{_tag(res)}** · 달성률 {_pct(a['value'])} · 남은 금액 "
                    f"{im.won(max(0.0, a['target'] - a['actual']))} (실제 {im.won(a['actual'])} / 목표 {im.won(a['target'])})")
        theme.chart(target_bar(a["actual"], a["target"]))
    f = im.fill_list(res, opps, view)
    if f.get("gap") is None:
        return opps
    vt = f" · {im.VIRTUAL}" if f.get("virtual") else ""
    gap = f["gap"]
    st.markdown(f"**목표까지 남은 금액 ({f['month']}, {f['basis']}){vt} · "
                + (f"{im.won(gap)}**" if gap > 0 else f"목표를 {im.won(-gap)} 넘음**"))
    if not f["rows"]:
        st.caption("채울 수 있는 처방(남은 기회)이 없습니다.")
        return opps
    st.caption("남은 금액을 채울 수 있는 처방을 기회 금액 큰 순으로(같으면 거래처 코드 순). '여기까지'는 누적이 남은 금액에 닿는 "
               "줄까지입니다. 줄마다 처방 카드로 갑니다. 원인과 액션은 마우스를 올리면 코드가 보입니다.")
    dev = device_types(res)                        # 19부: 주문 금액이 없는 유형(기기 출력 매수만)
    widths = [3, 3.4, 1.8, 1.8, 1.4, 1.6, 1.8]
    head = st.columns(widths)
    for c, h in zip(head, ("대상", "액션", "상태", "원인", "기회 (월)", "누적", "")):
        c.markdown(f"**{h}**")
    for r in f["rows"][:15]:
        c = st.columns(widths)
        who = r["target"] if r["kind"] == "세그먼트" else rv.customer(r["target"], r["type"])
        c[0].write(f"{who}" + (f" ({r['people']}명)" if r["kind"] == "세그먼트" else ""))
        theme.html(_hover(action_name(res, r["action_id"], r["action"]), r["action_id"]), c[1])
        c[2].write(r["status"])
        theme.html(_hover(cause_name(res, r["cause"]), r["cause"]), c[3])
        c[4].write(im.won(r["value"]) + (" ¹" if r.get("type") in dev else ""))
        c[5].write(im.won(r["cum"]) + (" ✓ 여기까지" if r["covers"] and r["cum"] >= gap > 0 else ""))
        with c[6]:
            if r["kind"] == "세그먼트":
                nav.link("progress", "회차 진행판의 카드")
            elif "customer" in nav.PAGES:
                st.page_link(nav.PAGES["customer"], label="처방 카드 보기",
                             query_params={"run": run_id, "code": r["target"], "card": "1"})
            else:
                st.caption("고객 상세에서 보기")
    if dev & {r.get("type") for r in f["rows"][:15]}:
        st.caption(DEVICE_NOTE)
    if not f["covered"]:
        st.warning(f"남은 기회를 모두 실행해도 목표까지 {im.won(gap - f['rows'][-1]['cum'])}이 모자랍니다(가정).")
    return opps


DEVICE_NOTE = ("¹ 주문 금액이 없는 거래처(기기 출력 매수만 있음)는 금액 없음(출력 매수 기준)이라, 출력 매수 × 출력 판매 단가(가정)로 "
               "바꿔 셌습니다. 돌파구와 홈 카드는 같은 거래처를 금액 대신 출력 매수 차이로 보입니다.")


def device_types(res: dict) -> set[str]:
    """매출을 주문 금액이 아니라 기기 출력 매수로 세는 고객 유형(19부: 금액 없음 표시를 같게)."""
    return {n for n, g in (res.get("groups") or {}).items() if getattr(g.get("series"), "table", None) == "devices"}


def _breakdown(col, rows: list[dict], key: str, title: str, sub: str, label=lambda x: x) -> None:
    """나눠 볼 값이 둘 이상이면 가로 막대, 하나뿐이면 한 줄."""
    if not rows:
        return
    if len(rows) == 1:
        col.markdown(f"**{title}**")
        col.caption(f"{label(rows[0][key])} 한 곳에 모두 · 월 {im.won(rows[0]['value'])} ({sub})")
        return
    shown = [{**r, key: label(r[key]), "code": r[key] if label(r[key]) != r[key] else ""} for r in rows]
    theme.chart(hbars(shown, key, [title, sub]), col)


def where_to_sell(res: dict, inp: Any, opps: list[dict], view: str, rv: Any) -> None:
    theme.card_title("어디를 더 영업해야 하나")
    st.caption("팀, 고객 유형, 지역 단위로만 봅니다. 영업 담당 개인 순위는 만들지 않습니다.")
    total = sum(o["value"] for o in opps)
    st.markdown(f"**남은 기회 금액 · 월 {im.won(total)}** (승인됐지만 실행 안 된 처방, 한도 초과 보류, 확인 필요, 승인 전 제안의 "
                f"기대 효과 × 성공 가능성. 고객마다 가장 큰 처방 하나만 셈 · 가정)")
    if opps:
        c1, c2, c3 = st.columns(3)
        sub = f"가정{_tag(res)}"
        _breakdown(c1, im.group_sum(opps, "type"), "type", "고객 유형별", sub)
        _breakdown(c2, im.group_sum(opps, "cause"), "cause", "원인별 (첫 번째 원인)", sub, lambda c: cause_name(res, c))
        regions = im.group_sum(opps, "region")
        if regions and not (len(regions) == 1 and regions[0]["region"] == "지역 모름"):
            _breakdown(c3, regions[:12], "region", "지역별", sub)
        else:
            c3.caption("지역 자료가 없어 지역별은 보이지 않습니다.")
        if device_types(res) & {o.get("type") for o in opps}:
            st.caption(DEVICE_NOTE.replace("¹ ", ""))
    else:
        st.caption("남은 기회가 없습니다.")
    prot = im.protect(res, inp, view)
    known = [p for p in prot if p["annual"] is not None]
    st.markdown(f"**지킬 매출 · 연 {im.won(sum(p['annual'] for p in known))}** (끊김 단계이거나 운영 중단을 고민하는 거래처)")
    if prot:
        e = theme.esc
        cells = "".join(
            f"<tr><td>{e(rv.customer(p['code'], p['type']))}</td><td>{e(p['type'])}</td><td>"
            + (_hover(p["why"], ", ".join(p["codes"])) if p.get("codes") else e(p["why"]))
            + f"</td><td style='text-align:right'>{e(im.won(p['annual']))}</td><td>{e(p['basis'])}</td></tr>" for p in prot)
        theme.html("<table style='width:100%;font-size:0.9rem'><tr><th>거래처</th><th>유형</th><th>이유</th>"
                   f"<th>연 {e(view)}</th><th>셈</th></tr>{cells}</table>")
    else:
        st.caption("끊김 단계이거나 운영 중단을 고민하는 거래처가 없습니다.")


def bottom_details(res: dict, inp: Any, ref: Any, view: str, scope: str, months: int) -> None:
    """맨 아래 접는 칸: 시나리오 요약, '조치하지 않으면' 선을 믿을 수 있나."""
    with st.expander("시나리오 요약 (최악 · 낮은 경우 · 기대 · 높은 경우 누적)"):
        names = [n for n in (im.TOTAL, *im.TYPES) if im.view_of(res, n, view, scope)]
        if names:
            pick = st.selectbox("고객 유형", names, key="imp_sum_group")
            v = im.view_of(res, pick, view, scope)
            st.caption(f"{scope} 기준. 괄호는 최악(조치하지 않으면) 대비 · 가정")
            cols = st.columns(3)
            for col, n in zip(cols, [n for n in im.HORIZONS if n <= months]):
                if n in v["summary"]:
                    theme.chart(summary_chart(v["summary"][n], n), col)
    bt = im.backtest(res, inp, ref, view)
    with st.expander("이 '조치하지 않으면' 선을 믿을 수 있나 (평가 회차)"):
        if not bt:
            st.caption("평가 회차가 없어 확인하지 못했습니다.")
            return
        phi = res["settings"]["phi"]
        tot = bt.get(im.TOTAL) or next(iter(bt.values()))
        st.markdown(f"학습 기간 자료만으로 그린 선(감쇠 {phi:g})의 평가 기간 오차는 전체 {_pct(tot['error'])}"
                    f"(직선 {_pct(tot['error_linear'])})입니다. 평가 기간은 그리는 데 쓰지 않았습니다. 감쇠 계수는 "
                    f"{res['settings']['phi_basis']}입니다.")
        recs = []
        for name, b in bt.items():
            for r in b["rows"]:
                if r["month"] in b["eval_months"]:
                    recs.append({"고객 유형": name, "평가 달": r["month"], "이 선의 예측": im.won(r["damped"]),
                                 "직선 예측": im.won(r["linear"]), "실제": im.won(r["actual"]),
                                 "오차": _pct(abs(r["actual"] - r["damped"]) / r["actual"]) if r["actual"] else "—"})
        st.dataframe(pd.DataFrame(recs), hide_index=True, width="stretch")
        if len(tot["eval_months"]) >= 2:               # 평가 달이 둘 이상일 때만 그래프
            theme.chart(backtest_chart(tot, phi, f"학습 기간만으로 그린 선과 평가 기간 실제 (만 원) · 전체"))


def target_editor(store: Any, run_id: str, res: dict) -> None:
    from axagent.review.roles import LEAD

    role = st.session_state.get("user_role")
    who = st.session_state.get("user_name") or "담당자"
    with st.expander("월 목표 고치기 (영업 팀장)", expanded=False):
        can = role == LEAD
        if not can:
            st.caption(f"월 목표는 '{LEAD}' 역할만 고칠 수 있습니다. 오른쪽 위에서 역할을 고르세요.")
        cur = store.get(run_id, "impact_targets") or {}
        for t in im.TYPES:
            v = im.view_of(res, t, im.REVENUE, im.ALL)
            if not v:
                continue
            full_m = im.shift(res["today"], im.LAG + max(1, res["settings"]["ramp_months"]) - 1)
            dflt = next((r["expected"] for r in v["rows"] if r["month"] == full_m), None) or 0.0
            c1, c2, c3, c4 = st.columns([2, 2, 1, 1])
            c1.markdown(f"**{t}**  \n지금: " + (f"{cur[t]['value']:,.0f}원 (영업 팀장이 고침)" if t in cur
                                                 else f"기본값 (처방 실행 시 기대, {full_m} {dflt:,.0f}원)"))
            val = c2.number_input("월 매출 목표 (원, 유형 전체)", min_value=0.0, step=10000.0, format="%.0f",
                                  key=f"imp_t_{t}", value=float(cur[t]["value"]) if t in cur else float(round(dflt, -4)),
                                  disabled=not can)
            if c3.button("저장", key=f"imp_s_{t}", disabled=not can):
                data.save_impact_target(store, run_id, t, val, who, role)
                st.rerun()
            if c4.button("기본값으로", key=f"imp_r_{t}", disabled=not can or t not in cur):
                data.save_impact_target(store, run_id, t, None, who, role)
                st.rerun()
        log = store.get(run_id, "impact_target_log") or []
        if log:
            import datetime as _dt

            st.markdown("**바꾼 기록**")
            st.dataframe(pd.DataFrame([{"유형": e["유형"], "전": "기본값" if e["전"] is None else f"{e['전']:,.0f}원",
                                        "후": "기본값" if e["후"] is None else f"{e['후']:,.0f}원", "누가": e["누가"],
                                        "언제": _dt.datetime.fromtimestamp(e["언제"]).strftime("%m-%d %H:%M")}
                                       for e in reversed(log)]), hide_index=True, width="stretch")


# --------------------------------------------------------------------------- 진입점


def render() -> None:
    store = data.open_store()
    scope_now = st.session_state.get("imp_scope", im.SCOPES[0])
    run_id = shell.header(store, "사업 효과", scope_now if scope_now in im.SCOPES else im.SCOPES[0], screen="impact")
    if not run_id or not store.get(run_id, "data_profiles"):
        st.info("데이터 판정까지 간 실행이 없습니다." if not run_id else
                "이 실행은 아직 데이터 판정까지 가지 않았습니다. 위에서 다른 실행을 고르세요.")
        return
    c2, c3, c4, _ = st.columns([1.2, 1.6, 1.4, 3])
    view = c2.radio("보기", im.VIEWS, horizontal=True, key="imp_view",
                    help="매출은 주문 금액(기기 기록은 출력 매수 × 출력 판매 단가). 이익은 수량 × 마진(가정)")
    scope = c3.radio("고객", im.SCOPES, horizontal=True, key="imp_scope",
                     help="처방 대상: 승인된 처방을 받는 고객만(효과가 크게 보임). 전체 고객: 처방 대상 + 나머지 고객")
    res, inp, (ref, asm, units) = data.impact(store, run_id)
    dflt = int(res["settings"]["outlook_months"])
    choices = sorted({dflt, im.HORIZON})
    months = c4.radio("전망", choices, index=choices.index(dflt), horizontal=True, key="imp_months",
                      format_func=lambda n: f"{n}개월", help=f"기본 {dflt}개월(설정값 표). 12개월은 고를 때만")
    rv = data.revealer(store, run_id)
    if res.get("retention"):
        res["_rv"] = rv
    if res["today"] is None:
        st.info("매출 자료(주문이나 기기 기록)가 고객 유형과 이어지지 않아 매출 그래프를 그릴 수 없습니다. "
                "아래는 설문 추이입니다. 매출 자료를 연결하면 보입니다.")
    if res["proposal"] and inp.prescriptions:
        st.info("승인 ② 전이라 처방 조합에서 고른 처방(승인 전 제안)으로 계산했습니다. 승인 ②가 끝나면 승인된 처방으로 바뀝니다.")
    if res["virtual"]:
        st.warning(f"오늘({res['today']}) 뒤의 실제와 처방 실행 여부는 모두 {im.VIRTUAL}입니다(시연 실행의 시간 앞당기기). "
                   "실제 효과가 아닙니다.")
    k = im.kpis(res, inp, ref, view, months)
    ws = im.work_summary(inp, ref, asm)
    ws["real"] = data.real_reference(store, run_id)
    kpi_block(res, k, months, ws)
    with theme.card("imp-tabs"):
        tabs = st.tabs([im.TOTAL, *im.TYPES, "한 번에 비교"])
        for tab, name in zip(tabs, [im.TOTAL, *im.TYPES]):
            with tab:
                group_tab(res, inp, name, view, scope, months)
        with tabs[-1]:
            compare_tab(res, view, scope, months)
    if res["today"]:
        with theme.card("imp-goal"):
            opps = goal_and_fill(res, k, units, view, run_id, rv)
        with theme.card("imp-sell"):
            where_to_sell(res, inp, opps, view, rv)
        with theme.card("imp-more"):
            target_editor(store, run_id, res)
            bottom_details(res, inp, ref, view, scope, months)
