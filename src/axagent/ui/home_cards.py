"""홈 그래프 카드의 HTML과 SVG (11/21). 모두 순수 함수: 숫자를 받아 문자열을 돌려준다(Streamlit을 부르지 않음).

- 화면에 넣는 일은 theme.html() 한 곳이 한다(st.html은 SVG를 지우므로 st.markdown).
- 글(고객 문장, 상호, 원인 이름, 달 이름 등)은 모두 theme.esc()로 이스케이프한다. 고객 문장은 60자에서 자른다.
- 결과는 빈 줄과 줄 앞 들여쓰기 없는 한 줄이다(theme.one_line).
- 빈 상태는 가짜 숫자 대신 회색 '실행 뒤에 집계'와 이유, 고객의 말이 없으면 '인용할 응답 없음'.
- 색은 theme.COLORS. 좋음/나쁨은 색과 함께 ▲▼ 기호를 쓴다.
"""

from __future__ import annotations

import math
from typing import Any

from axagent.ui.theme import COLORS as C
from axagent.ui.theme import DOWN, UP, clip, esc, masked, one_line

QUOTE_MAX = 60
EMPTY = "실행 뒤에 집계"
NO_QUOTE = "인용할 응답 없음"
STATUS_COLORS = {"승인": C["teal"], "확인 필요": C["orange"], "반려": C["red"], "담당자 넘김": C["pink"],
                 "실행": C["green"], "승인 전 제안": "#9AA0A6", "한도 초과 보류": C["gray"]}
CAUSE_COLORS = (C["teal"], C["green"], C["orange"], C["gray"])
VIRTUAL_FILL = "#F3F4F6"


def _man(v: float | None) -> str:
    """만 원, 소수 첫째 자리(59 대신 58.8)."""
    return "—" if v is None else f"{v / 1e4:,.1f}"


def won(v: float | None, *, sign: bool = False) -> str:
    from axagent.decide.impact import won as _won

    return _won(v, sign=sign)


def _tone(good: bool) -> str:
    return C["good_text"] if good else C["bad_text"]


def _muted(text: str, size: str = "0.82rem") -> str:
    return f'<span style="color:{C["sub_card"]};font-size:{size}">{esc(text)}</span>'


def muted_line(text: str) -> str:
    """카드 아래 흐린 한 줄(16부: '어디를 어떻게: 지금 하락 중인 거래처 없음')."""
    return f'<div style="margin-top:4px;line-height:1.3">{_muted(text, "0.76rem")}</div>'


# --------------------------------------------------------------------------- 머리 줄 숫자 셋


def kpi_strip(items: list[dict[str, Any]]) -> str:
    """머리 줄 오른쪽 아래 숫자. items: label, value, (muted: 집계 전 회색), (hover)."""
    cells = []
    for it in items:
        muted = bool(it.get("muted"))
        cells.append(
            f'<div title="{esc(it.get("hover", ""))}" style="min-width:0">'
            f'<div style="font-size:0.76rem;color:{C["sub"]};white-space:nowrap">{esc(it["label"])}</div>'
            f'<div style="font-size:{"1rem" if muted else "1.5rem"};font-weight:300;line-height:1.3;white-space:nowrap;'
            f'color:{C["sub_card"] if muted else C["ink"]}">{esc(it["value"])}</div></div>')
    return one_line(f'<div style="display:flex;gap:26px;justify-content:flex-end;align-items:flex-end">{"".join(cells)}</div>')


# --------------------------------------------------------------------------- 목표 달성률 반원 게이지


def _gpt(v: float, upper: float, cx: float, cy: float, r: float) -> tuple[float, float]:
    t = math.pi * (1 - max(0.0, min(v, upper)) / upper)
    return cx + r * math.cos(t), cy - r * math.sin(t)


def _arc(a: float, b: float, upper: float, cx: float, cy: float, r: float) -> str:
    x1, y1 = _gpt(a, upper, cx, cy, r)
    x2, y2 = _gpt(b, upper, cx, cy, r)
    return f"M{x1:.1f},{y1:.1f} A{r},{r} 0 0 1 {x2:.1f},{y2:.1f}"


def gauge(value: float | None, *, upper: float = 1.2, low: float = 0.8, high: float = 0.95,
          vs_base: float | None = None, to_goal: float | None = None, empty: str = "", uid: str = "g",
          mono: bool = False, label: str = "목표 달성률", foot: list[str] | None = None, actual: str = "") -> str:
    """반원 게이지. 구간 0~low 빨강→분홍, low~high 회색, high~upper 청록→초록. 가운데 큰 숫자, 아래 두 줄
    (▲▼ n% 조치하지 않으면 대비, ▼ n 목표까지). value가 None이면 회색 '실행 뒤에 집계'와 이유(empty).
    mono=True면 구간 없이 청록 한 색으로 0부터 값까지 채운다(실행 전 처방 승인율). foot는 아래 줄 글(이스케이프함).
    actual(11/21 나)은 '조치하지 않으면 대비' 줄 앞에 붙는 글('실제(가상)')로, 곡선의 '처방하면 기대'와 구별한다."""
    cx, cy, r, sw = 130.0, 120.0, 96.0, 16.0
    u = esc(uid)
    gap = upper * 0.006
    defs = (f'<defs><linearGradient id="{u}-bad" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{C["red"]}"/>'
            f'<stop offset="1" stop-color="{C["pink"]}"/></linearGradient>'
            f'<linearGradient id="{u}-good" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{C["teal"]}"/>'
            f'<stop offset="1" stop-color="{C["green"]}"/></linearGradient></defs>')
    if value is None:
        bands = f'<path d="{_arc(0, upper, upper, cx, cy, r)}" stroke="{C["grid"]}" stroke-width="{sw}" fill="none"/>'
        center = (f'<text x="{cx}" y="{cy - 14}" text-anchor="middle" style="font-size:20px;font-weight:400;'
                  f'fill:{C["sub_card"]}">{esc(EMPTY)}</text>')
        svg = (f'<svg viewBox="0 0 260 136" width="100%" style="max-height:150px;display:block" role="img" '
               f'aria-label="{esc(EMPTY)}">{bands}{center}</svg>')
        return one_line(f'<div>{svg}<div style="text-align:center;margin-top:4px">{_muted(empty or "")}</div></div>')
    if mono:
        v = min(max(value, 0.0), upper)
        bands = f'<path d="{_arc(0, upper, upper, cx, cy, r)}" stroke="{C["grid"]}" stroke-width="{sw}" fill="none"/>' + (
            f'<path d="{_arc(0, v, upper, cx, cy, r)}" stroke="{C["teal"]}" stroke-width="{sw}" fill="none"/>' if v > 0 else "")
    else:
        bands = "".join([
            f'<path d="{_arc(0, low - gap, upper, cx, cy, r)}" stroke="url(#{u}-bad)" stroke-width="{sw}" fill="none"/>',
            f'<path d="{_arc(low + gap, high - gap, upper, cx, cy, r)}" stroke="{C["gray"]}" stroke-width="{sw}" fill="none"/>',
            f'<path d="{_arc(high + gap, upper, upper, cx, cy, r)}" stroke="url(#{u}-good)" stroke-width="{sw}" fill="none"/>',
        ])
    mx, my = _gpt(min(max(value, 0.0), upper), upper, cx, cy, r)
    marker = "" if mono else (f'<circle cx="{mx:.1f}" cy="{my:.1f}" r="9" fill="{C["card"]}" stroke="{C["ink"]}" '
                              f'stroke-width="2.5"/>')                 # 채우는 게이지(처방 승인율)는 표시 점 없이
    ends = (f'<text x="{cx - r}" y="{cy + 16}" text-anchor="middle" style="font-size:10px;fill:{C["sub_card"]}">0%</text>'
            f'<text x="{cx + r}" y="{cy + 16}" text-anchor="middle" style="font-size:10px;fill:{C["sub_card"]}">'
            f'{upper * 100:.0f}%</text>')
    center = (f'<text x="{cx}" y="{cy - 6}" text-anchor="middle" style="font-size:44px;font-weight:300;fill:{C["ink"]}">'
              f'{value * 100:.0f}%</text>')
    svg = (f'<svg viewBox="0 0 260 136" width="100%" style="max-height:150px;display:block" role="img" '
           f'aria-label="{esc(label)} {value * 100:.0f}%">{defs}{bands}{marker}{ends}{center}</svg>')
    lines = [_muted(x, "0.85rem") for x in foot or []]
    if vs_base is not None:
        good = vs_base >= 0
        lines.append((f'{_muted(actual)} ' if actual else "")
                     + f'<span style="color:{_tone(good)}">{UP if good else DOWN} {abs(vs_base) * 100:.1f}%</span> '
                     f'{_muted("조치하지 않으면 대비")}')
    if to_goal is not None:
        if to_goal > 0:
            lines.append(f'<span style="color:{_tone(False)}">{DOWN} {esc(won(to_goal))}</span> {_muted("목표까지")}')
        else:
            lines.append(f'<span style="color:{_tone(True)}">{UP} {esc(won(-to_goal))}</span> {_muted("목표 넘음")}')
    foot = "".join(f'<div style="font-size:0.88rem;line-height:1.5">{x}</div>' for x in lines)
    return one_line(f'<div>{svg}<div style="text-align:center;margin-top:2px">{foot}</div></div>')


# --------------------------------------------------------------------------- 월 매출 흐름 곡선


def monotone(pts: list[tuple[float, float]]) -> list[tuple[tuple[float, float], ...]]:
    """단조 3차 곡선(d3 monotoneX와 같은 식)의 조각들: (시작, 조절점1, 조절점2,끝). 점 사이 넘침이 없다."""
    n = len(pts)
    if n < 2:
        return []
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    h = [xs[i + 1] - xs[i] for i in range(n - 1)]
    m = [(ys[i + 1] - ys[i]) / h[i] if h[i] else 0.0 for i in range(n - 1)]
    t = [0.0] * n
    t[0], t[-1] = m[0], m[-1]
    for i in range(1, n - 1):
        s0, s1 = m[i - 1], m[i]
        if s0 * s1 <= 0:
            t[i] = 0.0
        else:
            p = (s0 * h[i] + s1 * h[i - 1]) / (h[i - 1] + h[i])
            t[i] = (1 if s0 > 0 else -1) * min(abs(s0), abs(s1), 0.5 * abs(p)) * 2
    out = []
    for i in range(n - 1):
        d = h[i] / 3
        out.append(((xs[i], ys[i]), (xs[i] + d, ys[i] + t[i] * d), (xs[i + 1] - d, ys[i + 1] - t[i + 1] * d),
                    (xs[i + 1], ys[i + 1])))
    return out


def _path(segs: list[tuple[tuple[float, float], ...]]) -> str:
    if not segs:
        return ""
    (x0, y0) = segs[0][0]
    return f"M{x0:.1f},{y0:.1f}" + "".join(
        f" C{a[0]:.1f},{a[1]:.1f} {b[0]:.1f},{b[1]:.1f} {c[0]:.1f},{c[1]:.1f}" for _, a, b, c in segs)


def _nice(lo: float, hi: float, n: int = 4) -> list[float]:
    span = hi - lo or abs(hi) or 1.0
    raw = span / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(s * mag for s in (1, 2, 2.5, 5, 10) if s * mag >= raw)
    start = math.floor(lo / step) * step
    ticks, v = [], start
    while v <= hi + step * 0.5:
        ticks.append(v)
        v += step
    return ticks


def _mlabel(m: str, first: bool) -> str:
    yy, mm = m[2:4], int(m[5:7]) if len(m) >= 7 and m[5:7].isdigit() else 0
    return (f"’{yy}.{mm}" if (first or mm == 1) else f"{mm}월") if mm else m


def flow(rows: list[dict[str, Any]], today: str | None, *, uid: str = "f", width: int = 880, height: int = 214) -> str:
    """월 매출 흐름. 실제(청록, 오늘 뒤 가상 결과 예시 구간은 옅은 회색 바탕), 처방하면 기대(회색 실선),
    조치하지 않으면(회색 점선), 범위 띠(청록 15%). 실제가 기대보다 낮아진 조각은 빨강.
    값 글자는 오늘 점, 가상 결과의 실제 점, 오른쪽 끝 값에만(같은 값이 이어지는 과거 점에는 붙이지 않음). 만 원 소수 첫째 자리.
    끝 글자: '65.5 처방하면 기대 · 조치하지 않으면 대비 +11.4%', '58.8 조치하지 않으면'.
    rows: month, actual, virtual, expected, baseline, low, high (원)."""
    if not rows or today is None:
        return one_line(f'<div style="padding:40px 0;text-align:center">{_muted("매출 자료가 없어 그릴 수 없습니다")}</div>')
    L, R, T, B = 50, 250, 24, 24
    pw, ph = width - L - R, height - T - B
    n = len(rows)
    vals = [r[f] for r in rows for f in ("actual", "expected", "baseline", "low", "high") if r.get(f) is not None]
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * 0.12 or abs(hi) * 0.1 or 1.0
    ticks = _nice(lo - pad, hi + pad)
    y0, y1 = ticks[0], ticks[-1]

    def X(i: int) -> float:
        return L + (pw * i / (n - 1) if n > 1 else pw / 2)

    def Y(v: float) -> float:
        return T + ph * (1 - (v - y0) / ((y1 - y0) or 1.0))

    months = [r["month"] for r in rows]
    ti = months.index(today) if today in months else None
    virtual = any(r.get("virtual") for r in rows)
    parts = []
    if virtual and ti is not None:
        parts.append(f'<rect x="{X(ti):.1f}" y="{T - 6}" width="{X(n - 1) - X(ti) + 14:.1f}" height="{ph + 6}" '
                     f'fill="{VIRTUAL_FILL}"/>')
        parts.append(f'<text x="{X(n - 1) + 10:.1f}" y="{T + 6}" text-anchor="end" style="font-size:10.5px;'
                     f'fill:{C["sub_card"]}">가상 결과 예시</text>')
    for v in ticks:
        parts.append(f'<line x1="{L}" x2="{L + pw}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" stroke="{C["grid"]}"/>')
        parts.append(f'<text x="{L - 8}" y="{Y(v) + 3.5:.1f}" text-anchor="end" style="font-size:10.5px;'
                     f'fill:{C["sub_card"]}">{v / 1e4:,.0f}</text>')
    for i, m in enumerate(months):
        parts.append(f'<text x="{X(i):.1f}" y="{T + ph + 17}" text-anchor="middle" style="font-size:10.5px;'
                     f'fill:{C["sub_card"]}">{esc(_mlabel(m, i == 0))}</text>')
    if ti is not None:
        parts.append(f'<line x1="{X(ti):.1f}" x2="{X(ti):.1f}" y1="{T - 6}" y2="{T + ph}" stroke="{C["gray"]}" '
                     f'stroke-dasharray="3 3"/>')
        parts.append(f'<text x="{X(ti) - 4:.1f}" y="{T - 10}" text-anchor="end" style="font-size:10.5px;'
                     f'fill:{C["sub_card"]}">오늘 {esc(today)}</text>')

    def series(f: str) -> list[tuple[int, float]]:
        return [(i, r[f]) for i, r in enumerate(rows) if r.get(f) is not None]

    band_hi, band_lo = series("high"), series("low")
    if len(band_hi) > 1 and len(band_lo) == len(band_hi):
        up = _path(monotone([(X(i), Y(v)) for i, v in band_hi]))
        down = [(X(i), Y(v)) for i, v in reversed(band_lo)]
        dpath = _path(monotone(down)).replace("M", "L", 1)
        parts.append(f'<path d="{up} {dpath} Z" fill="{C["teal"]}" fill-opacity="0.15" stroke="none"/>')
    for f, dash in (("baseline", ' stroke-dasharray="5 4"'), ("expected", "")):
        s = series(f)
        if len(s) > 1:
            parts.append(f'<path d="{_path(monotone([(X(i), Y(v)) for i, v in s]))}" fill="none" stroke="{C["gray"]}" '
                         f'stroke-width="2"{dash}/>')
    act = series("actual")
    below = {i for i, r in enumerate(rows) if r.get("virtual") and r.get("actual") is not None
             and r.get("expected") is not None and r["actual"] < r["expected"]}
    segs = monotone([(X(i), Y(v)) for i, v in act])
    for k, seg in enumerate(segs):
        red = act[k + 1][0] in below
        parts.append(f'<path d="{_path([seg])}" fill="none" stroke="{C["red"] if red else C["teal"]}" stroke-width="2.4"'
                     f' stroke-linecap="round"/>')
    for i, v in act:
        col = C["red"] if i in below else C["teal"]
        parts.append(f'<circle cx="{X(i):.1f}" cy="{Y(v):.1f}" r="3.6" fill="{C["card"]}" stroke="{col}" stroke-width="2"/>')
        if i == ti or rows[i].get("virtual"):              # 오늘 점과 가상 결과의 실제 점에만 값
            parts.append(f'<text x="{X(i):.1f}" y="{Y(v) - 9:.1f}" text-anchor="middle" '
                         f'style="font-size:10.5px;fill:{C["ink"] if i == ti else C["sub_card"]}">{_man(v)}</text>')
    last = rows[-1]
    exp, base = last.get("expected"), last.get("baseline")
    vs = f" · 조치하지 않으면 대비 {(exp / base - 1) * 100:+.1f}%" if exp is not None and base else ""
    ends = [(exp, f"처방하면 기대{vs}", C["ink"]), (base, "조치하지 않으면", C["sub_card"])]
    ends = [e for e in ends if e[0] is not None]
    ys = [Y(v) for v, _, _ in ends]
    if len(ys) == 2 and abs(ys[0] - ys[1]) < 13:             # 두 끝 글자가 겹치지 않게 벌린다
        mid = (ys[0] + ys[1]) / 2
        ys = [mid - 7, mid + 7] if ys[0] <= ys[1] else [mid + 7, mid - 7]
    for (v, name, col), y in zip(ends, ys):
        parts.append(f'<text x="{X(n - 1) + 8:.1f}" y="{y + 3.5:.1f}" style="font-size:10.5px;fill:{col}">'
                     f'{_man(v)} {esc(name)}</text>')
    svg = (f'<svg viewBox="0 0 {width} {height}" width="100%" style="display:block" role="img" '
           f'aria-label="월 매출 흐름">{"".join(parts)}</svg>')
    return one_line(f"<div>{legend(virtual)}{svg}</div>")


def legend(virtual: bool) -> str:
    def sw(kind: str) -> str:
        if kind == "band":
            return f'<span style="display:inline-block;width:16px;height:9px;background:{C["teal"]};opacity:.25;vertical-align:middle"></span>'
        if kind == "virtual":
            return f'<span style="display:inline-block;width:16px;height:9px;background:{VIRTUAL_FILL};border:1px solid {C["grid"]};vertical-align:middle"></span>'
        col, dash = {"actual": (C["teal"], ""), "exp": (C["gray"], ""), "base": (C["gray"], "dashed"),
                     "low": (C["red"], "")}[kind]
        return (f'<span style="display:inline-block;width:18px;border-top:2.5px {dash or "solid"} {col};'
                f'vertical-align:middle"></span>')

    items = [("actual", "실제"), ("low", "기대보다 낮음"), ("exp", "처방하면 기대"), ("base", "조치하지 않으면"),
             ("band", "범위")] + ([("virtual", "가상 결과 예시")] if virtual else [])
    cells = "".join(f'<span style="margin-right:14px;white-space:nowrap">{sw(k)} '
                    f'<span style="color:{C["sub_card"]}">{esc(t)}</span></span>' for k, t in items)
    return f'<div style="font-size:0.76rem;margin:-2px 0 2px">{cells}</div>'


# --------------------------------------------------------------------------- 고객 유형별 목표 달성


def type_goals(items: list[dict[str, Any]], empty: str = "") -> str:
    """items: name, goal(None이면 빈 상태), why. 목표 대비 금액(▲▼)과 달성률 큰 숫자."""
    rows = []
    for it in items:
        g = it.get("goal")
        if g:
            diff = g["actual"] - g["target"]
            sub = (_muted("목표와 같음") if abs(diff) < 1 else
                   f'<span style="color:{_tone(diff >= 0)}">{UP if diff >= 0 else DOWN} {esc(won(abs(diff)))}</span> '
                   f'{_muted("목표 대비")}')
            big = (f'<div style="font-size:1.6rem;font-weight:300;color:{C["ink"]};white-space:nowrap">'
                   f'{g["value"] * 100:.0f}%</div>')
        else:
            sub = _muted(it.get("why") or empty)
            big = (f'<div style="font-size:0.95rem;color:{C["sub_card"]};white-space:nowrap">'
                   f'{esc("해당 없음" if it.get("na") else EMPTY)}</div>')
        rows.append(
            f'<div style="display:flex;justify-content:space-between;align-items:center;padding:7px 0;'
            f'border-bottom:1px solid {C["grid"]}"><div style="min-width:0"><div style="font-size:0.92rem;font-weight:500;'
            f'color:{C["ink"]}">{esc(it["name"])}</div><div style="font-size:0.8rem">{sub}</div></div>{big}</div>')
    return one_line(f'<div>{"".join(rows)}</div>')


def type_opps(rows: list[dict[str, Any]]) -> str:
    """실행 전: 고객 유형별 남은 기회 금액(월) 가로 막대. rows: name, value(원). 0원인 유형도 줄은 보인다."""
    top = max((r["value"] for r in rows), default=0) or 1.0
    out = []
    for r in rows:
        w = max(0.0, r["value"]) / top * 100
        out.append(
            f'<div style="padding:6px 0;border-bottom:1px solid {C["grid"]}"><div style="display:flex;justify-content:'
            f'space-between;font-size:0.9rem"><span style="font-weight:500;color:{C["ink"]}">{esc(r["name"])}</span>'
            f'<span style="color:{C["ink"] if r["value"] > 0 else C["sub_card"]};white-space:nowrap">{esc(won(r["value"]))}'
            f'</span></div><div style="height:8px;background:{C["grid"]};border-radius:4px;margin-top:4px">'
            f'<div style="width:{w:.1f}%;height:8px;background:{C["teal"]};border-radius:4px"></div></div></div>')
    return one_line(f'<div>{"".join(out)}</div>')


# --------------------------------------------------------------------------- 도넛


def donut(slices: list[dict[str, Any]], *, center: str, uid: str = "d", empty: str = "") -> str:
    """slices: name, value, color, label(오른쪽 목록 숫자), (hover). 값이 모두 0이면 회색 고리와 empty."""
    total = sum(max(0.0, float(s["value"])) for s in slices)
    r, sw, cx = 40.0, 15.0, 56.0
    circ = 2 * math.pi * r
    rings = [f'<circle cx="{cx}" cy="{cx}" r="{r}" fill="none" stroke="{C["grid"]}" stroke-width="{sw}"/>']
    off = 0.0
    shown = [s for s in slices if s["value"] > 0]
    for s in shown if total else []:
        ln = circ * s["value"] / total
        gap = 1.5 if len(shown) > 1 else 0.0
        rings.append(f'<circle cx="{cx}" cy="{cx}" r="{r}" fill="none" stroke="{esc(s["color"])}" stroke-width="{sw}" '
                     f'stroke-dasharray="{max(0.0, ln - gap):.2f} {circ:.2f}" stroke-dashoffset="{-off:.2f}" '
                     f'transform="rotate(-90 {cx} {cx})"><title>{esc(s.get("hover") or s["name"])}</title></circle>')
        off += ln
    mid = (f'<text x="{cx}" y="{cx + 5}" text-anchor="middle" style="font-size:14px;font-weight:400;fill:{C["ink"]}">'
           f'{esc(center if total else "—")}</text>')
    svg = f'<svg viewBox="0 0 112 112" width="104" height="104" role="img" aria-label="{esc(center)}">{"".join(rings)}{mid}</svg>'
    if not total:
        side = _muted(empty or "없음")
    else:
        side = "".join(
            f'<div style="display:flex;align-items:center;gap:6px;font-size:0.8rem;line-height:1.55;white-space:nowrap">'
            f'<span style="width:9px;height:9px;border-radius:2px;background:{esc(s["color"])};flex:none"></span>'
            f'<span style="color:{C["ink"]};overflow:hidden;text-overflow:ellipsis">{esc(s["name"])}</span>'
            f'<span style="color:{C["sub_card"]};margin-left:auto;padding-left:6px">{esc(s["label"])}</span></div>'
            for s in slices if s["value"] > 0)
    return one_line(f'<div style="display:flex;align-items:center;gap:12px">{svg}<div style="min-width:0;flex:1">{side}'
                    f"</div></div>")


def single(label: str, name: str, value: str, color: str) -> str:
    """조각이 하나뿐일 때 도넛 대신 한 줄(예 '남은 기회 원인 · 공급 지연 3.1만 원')."""
    return one_line(
        f'<div style="display:flex;align-items:center;gap:8px;padding:10px 0;font-size:0.9rem">'
        f'<span style="width:10px;height:10px;border-radius:2px;background:{esc(color)};flex:none"></span>'
        f'<span style="color:{C["sub_card"]}">{esc(label)} ·</span><span style="color:{C["ink"]};font-weight:500">'
        f'{esc(name)}</span><span style="color:{C["ink"]};margin-left:auto">{esc(value)}</span></div>')


def cause_donut(causes: dict[str, Any], uid: str = "cause") -> str:
    """원인이 한 가지뿐이면 도넛 대신 한 줄."""
    rows = causes.get("rows") or []
    if len(rows) == 1:
        return single("남은 기회 원인", rows[0]["name"], won(rows[0]["value"]), CAUSE_COLORS[0])
    sl = [{"name": r["name"], "value": r["value"], "color": CAUSE_COLORS[min(i, 3)] if r["name"] != "기타" else C["gray"],
           "label": f"{r['share'] * 100:.0f}%", "hover": f"{r['name']} {r['code']} · 월 {won(r['value'])}".strip()}
          for i, r in enumerate(rows)]
    return donut(sl, center=f"{len(rows)}가지" if rows else "—", uid=uid, empty="남은 기회 없음")


def status_donut(status: dict[str, int], order: tuple[str, ...], extra: tuple[str, ...], uid: str = "status") -> str:
    """0건인 상태는 범례에서 뺀다. 상태가 한 가지뿐이면 도넛 대신 한 줄."""
    names = list(order) + [k for k in extra if status.get(k)]
    live = [k for k in names if status.get(k)]
    if len(live) == 1:
        return single("처방 상태", live[0], f"{status[live[0]]}건", STATUS_COLORS.get(live[0], C["gray"]))
    sl = [{"name": k, "value": status.get(k, 0), "color": STATUS_COLORS.get(k, C["gray"]), "label": f"{status.get(k, 0)}건"}
          for k in names]
    total = sum(status.get(k, 0) for k in names)
    return donut(sl, center=f"{total}건", uid=uid, empty="처방 없음")


# --------------------------------------------------------------------------- 고객의 말


def voices(items: list[dict[str, Any]]) -> str:
    """고객 유형마다 1건. 인용 확인을 통과한 문장만 받는다(고르는 일은 data.voices). 60자에서 자르고 말줄임표."""
    shown = [it for it in items if it.get("quote")]
    if not shown:
        return one_line(f'<div style="padding:30px 0;text-align:center">{_muted(NO_QUOTE)}</div>')
    rows = []
    for it in shown:
        tag = (f'<span style="background:#E6F4F6;color:{C["good_text"]};font-size:0.72rem;padding:1px 7px;'
               f'border-radius:10px;margin-left:6px;white-space:nowrap">{esc(it.get("tag") or "")}</span>'
               if it.get("tag") else "")
        who, kind = it.get("who") or "", it.get("type") or ""
        meta = who if who == kind or not kind else f"{who} · {kind}" if who else kind
        rows.append(
            f'<div style="padding:6px 0;border-bottom:1px solid {C["grid"]}">'
            f'<div style="font-size:0.88rem;color:{C["ink"]};line-height:1.45">“{masked(clip(it["quote"], QUOTE_MAX))}”</div>'
            f'<div style="font-size:0.75rem;color:{C["sub_card"]};margin-top:2px">{esc(meta)}{tag}</div></div>')
    return one_line(f'<div>{"".join(rows)}</div>')


# --------------------------------------------------------------------------- 어디를 어떻게 (11/22 밤 8부)


def where_how(rows: list[dict[str, Any]], *, virtual: bool = False) -> str:
    """홈 '어디를 어떻게': 상위 묶음 3개. rows: name, n, opp(원 또는 None), rx, market, market_n, internal.
    줄마다 한 줄로 자른다(1440×820 스크롤 없음)."""
    if not rows:
        return _muted("조사할 묶음이 없습니다")

    def line(label: str, text: str, muted: bool = False) -> str:
        return (f'<div style="font-size:0.78rem;line-height:1.45;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;'
                f'color:{C["sub_card"] if muted else C["ink"]}"><span style="color:{C["sub_card"]}">{esc(label)}</span> '
                f'{esc(text)}</div>')

    out = []
    for r in rows[:3]:
        # 19부: 금액이 없는 묶음은 이름이 잘리지 않게 오른쪽에는 위험 수만, 아래 줄에 '금액 없음(출력 매수 기준) · 출력 차이'
        opp = "" if r.get("opp_text") else ("기회 셀 수 없음" if r.get("opp") is None else f"기회 {won(r['opp'])}/월")
        mk_text = (f"{r['market']} (확인된 출처 {r['market_n']}건)" if r.get("market_n") else r.get("market") or "—")
        out.append(
            f'<div style="padding:5px 0;border-bottom:1px solid {C["grid"]};min-width:0">'
            f'<div style="display:flex;justify-content:space-between;gap:8px;font-size:0.86rem"><span style="font-weight:500;'
            f'color:{C["ink"]};white-space:nowrap;overflow:hidden;text-overflow:ellipsis">{esc(r["name"])}</span>'
            f'<span style="color:{C["sub_card"]};white-space:nowrap">위험 {r["n"]}곳' + (f' · {esc(opp)}' if opp else '')
            + '</span></div>'
            + (line("기회", r["opp_text"]) if r.get("opp_text") else "")
            + line("처방", (r.get("rx") or "아직 없음") + " · 회사 안 " + (r.get("internal") or "—"), not r.get("rx"))
            + line("시장", mk_text, not r.get("market_n")) + "</div>")
    return one_line(f'<div>{"".join(out)}</div>')
