"""주간 보고서(흰 바탕 세로 A4, 역할별 2~3쪽)와 회의안 (C-추가25 M-2, M-3). 시안 report_mock2.

숫자와 글은 코드가 채움(홈 헤드라인과 같은 규칙과 같은 문장). 회의안의 '논의할 점'만 AI 문장(검사 통과, 캐시에 없으면 규칙 문장).
그래프는 reportlab 벡터 도형. 본문 10.5pt, 표 9.5pt, 가장 작은 글 9pt. 쪽마다 맨 아래 한 줄.
"""

from __future__ import annotations

import io
import re
import time
from typing import Any

from axagent.study.pdf import _font, money, pct

INK, SUB, LINE, RED, BLUE, GRAYC = "#1F2328", "#5E646C", "#D9DCE0", "#C8312A", "#2457B8", "#8A8F96"
FOOT = "숫자는 코드가 계산 · 점선 꼬리표는 가상 자료 · 출처 이번 조사 응답, 가상 판매 자료"
ROLE_NAME = {"브랜딩": "브랜드 마케팅", "영업": "영업", "MD": "MD", "브랜딩 마케터": "브랜드 마케팅", "영업 담당자": "영업"}


def _c(h: str):
    from reportlab.lib import colors

    return colors.HexColor(h)


def _st():
    from reportlab.lib.styles import ParagraphStyle

    f = _font()
    b = ParagraphStyle("b", fontName=f, fontSize=10.5, leading=15, textColor=_c(INK), wordWrap=None, splitLongWords=False)   # 낱말 단위 줄바꿈
    return {"b": b, "t": ParagraphStyle("t", parent=b, fontSize=9.5, leading=13), "s": ParagraphStyle("s", parent=b, fontSize=9, leading=12,
                                                                                                            textColor=_c(SUB)),
            "h1": ParagraphStyle("h1", parent=b, fontSize=20, leading=26), "brand": ParagraphStyle("brand", parent=b, fontSize=9, leading=12,
                                                                                                  textColor=_c(RED)), "h2": ParagraphStyle("h2", parent=b, fontSize=13, leading=18,
                                                                                                 spaceBefore=8, spaceAfter=4),
            "big": ParagraphStyle("big", parent=b, fontSize=12, leading=17)}


def P(text: Any, st: str = "b"):
    from xml.sax.saxutils import escape

    from reportlab.platypus import Paragraph

    t = escape(str(text)).replace("\n", "<br/>")
    t = re.sub(r"\[\[(r|b)\|(.+?)\]\]", lambda m_: f"<font color='{RED if m_.group(1) == 'r' else BLUE}'>{m_.group(2)}</font>", t)
    return Paragraph(t, _st()[st])


def T(rows: list[list[Any]], widths: list[float] | None = None, head: bool = True):
    from reportlab.platypus import Table, TableStyle

    data = [[P(c, "t") if not hasattr(c, "wrap") else c for c in r] for r in rows]
    t = Table(data, colWidths=widths, repeatRows=1 if head else 0)
    sty = [("LINEBELOW", (0, 0), (-1, -1), 0.4, _c(LINE)), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 3),
           ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
    if head:
        sty += [("BACKGROUND", (0, 0), (-1, 0), _c("#F3F4F6"))]
    t.setStyle(TableStyle(sty))
    return t


def chip(level: str) -> str:
    return {"강함": "근거 강함", "보통": "근거 보통", "부족": "근거 부족", "가상": "가상"}.get(level, level or "")


# --------------------------------------------------------------------------- 그래프(벡터)
def trend_drawing(d: dict, w: float = 480, h: float = 170):
    from reportlab.graphics.shapes import Drawing, Line, PolyLine, Rect, String

    f = _font()
    dr = Drawing(w, h)
    s = [x for x in d["big"]["series"] if x.get("p") is not None]
    post = d["big"].get("post")
    L, B, R, Tp = 44, 26, 14, 10
    vals = [x["hi"] or x["p"] for x in s] + ([post["hi"]] if post else [])
    top = max(0.3, (max(vals) if vals else 0.2) * 1.15)
    n = len(s) + (2 if post else 0)

    def X(i):
        return L + (w - L - R) * i / max(1, n - 1)

    def Y(v):
        return B + (h - B - Tp) * v / top

    for g in (0, 0.1, 0.2, 0.3):
        if g <= top:
            dr.add(Line(L, Y(g), w - R, Y(g), strokeColor=_c("#EEF0F2"), strokeWidth=0.5))
            dr.add(String(L - 6, Y(g) - 3, f"{int(g * 100)}%", fontName=f, fontSize=9, fillColor=_c(SUB), textAnchor="end"))
    dr.add(Line(L, B, L, h - Tp, strokeColor=_c(GRAYC), strokeWidth=0.6))
    dr.add(Line(L, B, w - R, B, strokeColor=_c(GRAYC), strokeWidth=0.6))
    for i, x in enumerate(s):
        if x.get("lo") is not None:
            dr.add(Rect(X(i) - 2, Y(x["lo"]), 4, Y(x["hi"]) - Y(x["lo"]), fillColor=_c("#E4E6E9"), strokeColor=None))
    dr.add(PolyLine([v for i, x in enumerate(s) for v in (X(i), Y(x["p"]))], strokeColor=_c(INK), strokeWidth=1.6))
    ref = d["big"].get("ref")
    if ref:
        dr.add(Line(L, Y(ref), w - R, Y(ref), strokeColor=_c(GRAYC), strokeWidth=0.6, strokeDashArray=[3, 2]))
    for i in (0, len(s) - 1):
        if 0 <= i < len(s):
            dr.add(String(X(i), B - 13, s[i]["date"][5:].replace("-", "/"), fontName=f, fontSize=9, fillColor=_c(SUB), textAnchor="middle"))
    if post:
        xc = X(len(s))
        dr.add(Line(xc, B, xc, h - Tp, strokeColor=_c(GRAYC), strokeWidth=0.5, strokeDashArray=[2, 2]))
        xp = X(len(s) + 1)
        dr.add(Line(xp, Y(post["lo"]), xp, Y(post["hi"]), strokeColor=_c(RED), strokeWidth=1.4))
        dr.add(Rect(xp - 2.5, Y(post["p"]) - 2.5, 5, 5, fillColor=_c(RED), strokeColor=None))
        dr.add(String(xc, B - 13, "캠페인", fontName=f, fontSize=9, fillColor=_c(SUB), textAnchor="middle"))
        dr.add(String(xp, B - 13, "후", fontName=f, fontSize=9, fillColor=_c(SUB), textAnchor="middle"))
    return dr


def map_drawing(d: dict, w: float = 480, h: float = 150):
    from reportlab.graphics.shapes import Drawing, Rect, String

    from axagent.study import dash

    f = _font()
    dr = Drawing(w, h)
    og = d.get("overall_gift")
    lw, cw, ch = 78, (w - 78) / 3, (h - 18) / 4
    for j, pur in enumerate(dash.PURPOSES):
        dr.add(String(lw + cw * j + cw / 2, h - 11, pur, fontName=f, fontSize=9.5, fillColor=_c(SUB), textAnchor="middle"))
    for i, stt in enumerate(dash.STATES):
        y = h - 18 - ch * (i + 1)
        dr.add(String(lw - 10, y + ch / 2 - 3, stt, fontName=f, fontSize=9.5, fillColor=_c(INK), textAnchor="end"))
        for j, pur in enumerate(dash.PURPOSES):
            b = next((x for x in d["boxes"] if x["state"] == stt and x["purpose"] == pur), {"den": 0, "p": None, "color": dash.GRAY})
            red, blue = b["color"] == dash.RED, b["color"] == dash.BLUE
            weak = (b.get("den") or 0) < 30
            fill = "#F6D5D2" if red else ("#D5E0F3" if blue else "#F3F4F6")
            dr.add(Rect(lw + cw * j + 2, y + 2, cw - 4, ch - 4, fillColor=_c(fill), strokeColor=_c("#9AA0A6") if weak else None,
                        strokeWidth=0.6, strokeDashArray=[2, 2] if weak else None))
            col = RED if red else (BLUE if blue else INK)
            dr.add(String(lw + cw * j + 10, y + ch / 2 - 3, f"{round(100 * b['p'])}%" if b.get("p") is not None else "—", fontName=f,
                          fontSize=11, fillColor=_c(col)))
            sub = f"{b.get('den', 0)}명" + (f" · {round(100 * (b['p'] - og)):+d}%p" if (red or blue) and og is not None else "")
            dr.add(String(lw + cw * j + cw - 8, y + ch / 2 - 3, sub, fontName=f, fontSize=9, fillColor=_c(SUB), textAnchor="end"))
    return dr


def bars_drawing(rows: list[dict], w: float = 480, label_w: float = 120, title: str = ""):
    """가로 막대(비율과 95% 구간)."""
    from reportlab.graphics.shapes import Drawing, Line, Rect, String

    f = _font()
    bh = 16
    h = bh * len(rows) + (16 if title else 4)
    dr = Drawing(w, h)
    top = max([r.get("hi") or r.get("p") or 0 for r in rows] + [0.01]) * 1.1
    if title:
        dr.add(String(0, h - 11, title, fontName=f, fontSize=10, fillColor=_c(INK)))
    for i, r in enumerate(rows):
        y = h - (16 if title else 4) - bh * (i + 1) + 3
        dr.add(String(label_w - 6, y + 2, str(r["name"])[:14], fontName=f, fontSize=9.5, fillColor=_c(INK), textAnchor="end"))
        bw = (w - label_w - 50) * (r.get("p") or 0) / top
        dr.add(Rect(label_w, y, bw, bh - 6, fillColor=_c("#B9BEC4"), strokeColor=None))
        if r.get("lo") is not None:
            dr.add(Line(label_w + (w - label_w - 50) * r["lo"] / top, y + 5, label_w + (w - label_w - 50) * r["hi"] / top, y + 5,
                        strokeColor=_c(INK), strokeWidth=1))
        dr.add(String(label_w + bw + 6, y + 2, pct(r.get("p"), 0), fontName=f, fontSize=9.5, fillColor=_c(INK)))
    return dr


def sales_drawing(weeks: list[dict], w: float = 480, h: float = 150):
    from reportlab.graphics.shapes import Drawing, Line, PolyLine, String

    f = _font()
    dr = Drawing(w, h)
    camp = [x for x in weeks if x["구분"] == "캠페인 접점"]
    comp = [x for x in weeks if x["구분"] == "비교 접점"]
    allv = [x["매출"] for x in weeks]
    lo, hi = 0, max(allv) * 1.15
    L, B, R, Tp = 50, 24, 10, 10
    n = len(camp)

    def X(i):
        return L + (w - L - R) * i / max(1, n - 1)

    def Y(v):
        return B + (h - B - Tp) * (v - lo) / (hi - lo)

    dr.add(Line(L, B, L, h - Tp, strokeColor=_c(GRAYC), strokeWidth=0.6))
    dr.add(Line(L, B, w - R, B, strokeColor=_c(GRAYC), strokeWidth=0.6))
    for g in (hi * 0.5 / 1.15, hi / 1.15):
        dr.add(String(L - 5, Y(g) - 3, f"{g / 1e6:.0f}M", fontName=f, fontSize=9, fillColor=_c(SUB), textAnchor="end"))
    for rows, col in ((comp, GRAYC), (camp, RED)):
        dr.add(PolyLine([v for i, x in enumerate(rows) for v in (X(i), Y(x["매출"]))], strokeColor=_c(col), strokeWidth=1.5))
    start = next((i for i, x in enumerate(camp) if x.get("캠페인")), None)
    if start is not None:
        dr.add(Line(X(start), B, X(start), h - Tp, strokeColor=_c(GRAYC), strokeWidth=0.5, strokeDashArray=[2, 2]))
    for i in (0, n - 1):
        dr.add(String(X(i), B - 12, camp[i]["주 시작"][5:].replace("-", "/"), fontName=f, fontSize=9, fillColor=_c(SUB), textAnchor="middle"))
    return dr


# --------------------------------------------------------------------------- 재료
def material(ss, sid: str, role: str) -> dict[str, Any]:
    from axagent.study import aggregate as G
    from axagent.study import dash
    from axagent.study import evidence as E
    from axagent.study import home as H
    from axagent.study import plans as P
    from axagent.study import decisions as R
    from axagent.study import report as Rp

    m = G.run(ss, sid, store_result=False)
    cfg = ss.get(sid)["config"]
    m["business"] = cfg["business"]
    rep = Rp.build(m, cfg)
    d = dash.build(ss, sid, m, role)
    prole = {"브랜딩": "브랜딩 마케터", "영업": "영업 담당자", "MD": "영업 담당자"}.get(role, "브랜딩 마케터")
    plans = P.combine(m, rep, cfg, role=prole)
    mp = G.run(ss, sid, store_result=False, stage="종료 후") if any((r.get("stage") or "") == "종료 후" for r in ss.responses(sid)) else None
    rates = H._rates(ss, sid, "기준선")
    heads = H.role_headlines(ss, sid, d, m, role, rates)
    cards = H.decide_cards(ss, sid, d, m, plans, role)
    ag = {a["target"]: a for a in H.agenda(ss, sid, role)}
    kp = H.kpis(ss, sid, m, mp, role)
    from axagent.study import kpi_req as KR

    req = KR.table(ss, sid, m, mp, role)
    top_plan = next((c.get("plan") for c in cards if c["kind"] == "실행안" and c.get("plan")), None)
    chain = KR.chain(ss, sid, m, top_plan)["line"] if top_plan else ""
    sts = H.status_tiles(ss, sid, d, m, role, rates)
    reds = sorted([b for b in d["boxes"] if b["color"] == dash.RED and (b.get("den") or 0) >= 30], key=lambda b: -(b["p"] or 0))
    weak = sorted([b for b in d["boxes"] if 0 < (b.get("den") or 0) < 30], key=lambda b: -b["den"])
    strong_c = E.box_card(ss, sid, m, reds[0]["state"], reds[0]["purpose"]) if reds else None
    weak_c = E.box_card(ss, sid, m, weak[0]["state"], weak[0]["purpose"]) if weak else None
    top3 = P.sort_plans([p for p in plans if p.get("origin") == "AI 안"], "근거 강도")[:3]
    qs = (ss.latest_version(sid) or {}).get("questions", [])
    decided = {h_["data"].get("fid") for h_ in ss.history(sid, "followup_decision")}
    fus = [c for c in P.followups(m, qs) if c.get("type") == "문항" and c.get("fid") not in decided][:3]
    last = [f"{time.strftime('%m/%d', time.localtime(x['at'] or 0))} · {x['screen']} · {x['target']} · {x['decision']}"
            for x in R.decisions(sid, limit=3)]
    return {"m": m, "d": d, "rep": rep, "cfg": cfg, "plans": plans, "heads": heads, "cards": cards, "agenda": ag, "strong": strong_c,
            "weak": weak_c, "top3": top3, "fus": fus, "last": last, "last_meeting": H.last_decisions(ss, sid), "role": role, "kpis": kp, "status": sts, "req": req, "chain": chain, "sections": KR.sections(ss, sid, m, role)}


def _kv(k: dict, v: float | None) -> str:
    if v is None:
        return "—"
    if k.get("money"):
        return money(v)
    return pct(v)


def kpi_rows(mt: dict) -> list[list[str]]:
    rows = [["KPI", "목표", "캠페인 전", "캠페인 후", "목표 대비", "판정", "근거 강도"]]
    for k in mt["kpis"]:
        t = k.get("target")
        tg = (f"+{t * 100:.0f}%" if k["kind"] == "판매" else f"+{t * 100:.1f}%p") if t else "—"
        pr = k.get("progress")
        rows.append([k["name"] + (" · 대표" if k.get("rep") else "") + (" · 가상" if k.get("virtual") else ""), tg, _kv(k, k.get("pre")),
                     _kv(k, k.get("post")) if k.get("post") is not None else "캠페인 후 값 없음",
                     ("목표 달성" if (pr or 0) >= 1 else f"{max(0, pr or 0) * 100:.0f}%") if pr is not None else "—", k["verdict"], chip(k.get("level", ""))])
    return rows


def head(title: str, sub: str = "") -> list:
    """머리(시안 report_mock2): 빨간 작은 브랜드 줄, 굵은 제목, 아래 검은 선."""
    from reportlab.platypus import HRFlowable, Spacer

    out = [P("INSTAX · FUJIFILM KOREA", "brand"), P(title, "h1")]
    out.append(HRFlowable(width="100%", thickness=1.4, color=_c(INK), spaceBefore=2, spaceAfter=6))
    if sub:
        out.append(P(sub, "s"))
    out.append(Spacer(1, 4))
    return out


def _summary_line(mt: dict) -> str:
    h = mt["heads"]
    return " · ".join(re.sub(r"\s+", " ", (x["hl"] + x["text"]).strip(" ·")) for x in h[:2])


def _evidence_card(c: dict, story: list) -> None:
    from reportlab.platypus import KeepTogether

    if not c:
        return
    rows = [P(f"{c.get('title', '')} · {c.get('value_text') or pct(c.get('p'), 0)}", "big"),
            P(f"{chip(c.get('level', ''))} · {c.get('reason', '')}", "t")]
    if c.get("lo") is not None:
        rows.append(P(f"95% 구간 {pct(c['lo'], 0)}~{pct(c['hi'], 0)} · 응답 {c.get('n', 0)}명 · 점선 전체 {pct(c.get('overall'), 0)}", "s"))
    for q in (c.get("quotes") or [])[:2]:
        rows.append(P(f"“{q.get('text', '')}” · 응답 {q.get('id', '')}" + (" · 가상 응답" if q.get("virtual", True) else ""), "t"))
    if c.get("opposite"):
        rows.append(P(c["opposite"].get("text", ""), "s"))
    for r in (c.get("refs") or [])[:2]:
        rows.append(P(f"참고 자료 · {r.get('label', '')} {r.get('value', '')} · 판정에는 쓰지 않음", "s"))
    a = c.get("ask") or {}
    if a.get("question"):
        rows.append(P(f"확인 질문 · {a['question'].get('text', '')} · 판정에 필요한 응답 약 {a.get('need', '')}명", "t"))
    story.append(KeepTogether(rows))


def _report_body(mt: dict, story: list, *, page_label: str = "") -> None:
    from reportlab.platypus import PageBreak, Spacer

    d, m, role = mt["d"], mt["m"], mt["role"]
    h = d["head"]
    story += head(f"{ROLE_NAME.get(role, role)}용 주간 보고서",
                  f"{h['title']} · 비노출 응답 {h['u']:,}명 · 전체 {h['total']:,}건 · {h['updated']} 갱신" + (" · 가상 응답(시연용)" if h.get("virtual") else ""))
    story += [P("KPI", "h2"), T(kpi_rows(mt), [100, 50, 56, 60, 44, 112, 60]),
              P("이번 주 한 줄", "h2"), P(_summary_line(mt), "big"), P("헤드라인", "h2")]
    story.append(T([["분류", "문장", "근거 강도"]] + [[x["tag"], (f"[[{'r' if x['color'] == 'red' else 'b'}|{x['hl']}]]" if x["hl"] and x["color"] in ("red", "blue")
                                                             else x["hl"]) + x["text"], chip(x["level"])] for x in mt["heads"]], [70, 330, 80]))
    story.append(P("요구 KPI 표 · 과제 표의 KPI 칸", "h2"))
    story.append(T([["KPI", "값", "전후 변화", "판정", "출처"]] + [[r["KPI"], r["값"], r["전후 변화"], r["판정"], r["출처"]] for r in mt.get("req", [])],
                   [120, 78, 78, 120, 82]))
    story.append(P("상태 지표", "h2"))
    rows = [["지표", "이번 주", "비교·출처"]]
    for t in mt["status"]:
        from axagent.ui.study_dash import _fmt

        rows.append([t["name"], t.get("text") or _fmt(t["value"]), t["sub"]])
    story.append(T(rows, [150, 100, 230]))
    story.append(P("이번 주 결정할 것", "h2"))
    story.append(T([["종류", "안건 후보", "근거"]] + [[c["kind"] + (f" · 안건 {mt['agenda'][c['target']]['no']}" if c["target"] in mt["agenda"] else ""),
                                                   c["title"], c["line1"]] for c in mt["cards"]], [90, 220, 170]))
    story.append(PageBreak())
    story += [P("최초 상기율 추이 · 비노출 누적", "h2"), trend_drawing(d),
              P("흰 띠는 95% 구간 · 빨간 점과 막대 캠페인 후 값과 구간 · 띠가 겹치지 않아야 차이로 읽음", "s"),
              P(f"고객층 지도 · 연말 선물 고려 · 전체 {pct(d.get('overall_gift'), 0)}", "h2"), map_drawing(d),
              P("빨강 전체보다 높음 · 파랑 낮음 · 회색 판단 불가 · 점선 응답 30명 미만", "s"), P("근거 카드", "h2")]
    _evidence_card(mt["strong"], story)
    story.append(Spacer(1, 6))
    _evidence_card(mt["weak"], story)
    if role == "영업":
        from axagent.study import sales as SL

        t = SL.kpi_table(SL.DEMO_MULT)
        story += [P("판매 KPI · 가상", "h2"),
                  T([["KPI", "순변화", "95% 신뢰구간", "판정"]] + [[r["kpi"], (f"{r['did_pp'] * 100:+.1f}%p ({r['did'] * 100:+.1f}%)" if r.get("did_pp") is not None
                                                                         else f"{r['did'] * 100:+.1f}%"), f"{r['lo'] * 100:+.1f}% ~ {r['hi'] * 100:+.1f}%",
                                                                        r["verdict"]] for r in t["rows"]], [100, 130, 150, 80]),
                  P("주별 매출 · 빨강 캠페인 접점, 회색 비교 접점 · 가상", "s"), sales_drawing(SL.simulate(SL.DEMO_MULT))]
    if role == "MD":
        for key, name in (("P1", "원하는 구성"), ("P2", "선물 하나 금액 구간")):
            rows_ = [{"name": r["option"], "p": r.get("p"), "lo": r.get("lo"), "hi": r.get("hi")} for r in (m["branch"].get(key) or [])]
            if rows_:
                story += [P(name, "h2"), bars_drawing(rows_)]
    story.append(PageBreak())
    story += [P("고객의 말 · 연말에 남기고 싶은 순간", "h2"),
              bars_drawing([{"name": v["name"], "p": v["p"], "lo": v["lo"], "hi": v["hi"]} for v in d["voices"]])]
    for q in d["quotes"][:2]:
        story.append(P(f"“{q['text']}” · {q['cluster']} · 응답 {q['id']} · 가상 응답", "t"))
    if mt.get("chain"):                                   # C-추가31 1-4: 고객 답 → 메시지 → 참여 방식 → 볼 지표 → 판정 기준
        story.append(P(f"연결 · {mt['chain']}", "t"))
    story.append(P("추천 실행안 세 개 비교", "h2"))
    tp = mt["top3"]
    if tp:
        def cell(p, k):
            st_, pur = (p["target"].split("|") + [""])[:2]
            return {"대상": f"{st_} × {pur}", "참여 방식": p.get("participation") or "", "채널": ", ".join(p.get("channels") or []),
                    "예산": money(p["cost"]), "근거": " · ".join(f"{a} {b}" for a, b in (p.get("evidence") or {}).items())}[k]
        story.append(T([["줄"] + [p["pid"] for p in tp]] + [[k] + [cell(p, k) for p in tp] for k in ("대상", "참여 방식", "채널", "예산", "근거")],
                       [70] + [410 / len(tp)] * len(tp)))
    story.append(P("대기 중인 후속 질문과 확인 질문", "h2"))
    rows = [["종류", "질문", "근거"]] + [["후속 질문", (c.get("question") or {}).get("text") or c["title"], c["title"]] for c in mt["fus"]]
    if mt["weak"] and (mt["weak"].get("ask") or {}).get("question"):
        rows.append(["확인 질문", mt["weak"]["ask"]["question"]["text"], mt["weak"].get("title", "")])
    story.append(T(rows, [70, 260, 150]))
    for t, ls in mt.get("sections", []):                    # C-추가31 2장: 역할별 결과물 절
        story.append(P(t, "h2"))
        for x in ls:
            story.append(P(f"· {x}", "t"))
    story.append(P("지난 결정", "h2"))
    for line in (mt["last_meeting"] + mt["last"])[:3]:
        story.append(P(line, "t"))


def _doc(story: list, title: str) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate

    buf = io.BytesIO()
    f = _font()

    def foot(c, doc):
        c.saveState()
        c.setFont(f, 9)
        c.setFillColor(_c(SUB))
        c.drawString(40, 24, FOOT)
        c.drawRightString(A4[0] - 40, 24, f"{doc.page}쪽")
        c.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=48, rightMargin=48, topMargin=42, bottomMargin=48, title=title)
    doc.build(story, onFirstPage=foot, onLaterPages=foot)
    return buf.getvalue()


def report_a4(ss, sid: str, *, role: str = "브랜딩") -> bytes:
    mt = material(ss, sid, role)
    story: list = []
    _report_body(mt, story)
    return _doc(story, f"주간보고서_{role}")


# --------------------------------------------------------------------------- 회의안
def _next_workday(now: float | None = None) -> str:
    t = time.localtime(now or time.time())
    day = time.mktime((t.tm_year, t.tm_mon, t.tm_mday + 1, 9, 0, 0, 0, 0, -1))
    while time.localtime(day).tm_wday >= 5:
        day += 86400
    lt = time.localtime(day)
    return f"{lt.tm_year}년 {lt.tm_mon}월 {lt.tm_mday}일({'월화수목금토일'[lt.tm_wday]}) __:__"


def discuss(a: dict, llm=None) -> tuple[list[str], str]:
    """논의할 점 두 줄. AI 문장(캐시)이 검사를 통과하면 'AI 제안 · 검사 통과', 아니면 규칙 문장."""
    rule = ["근거 강도와 반대 신호를 놓고 채택 여부 결정",
            "예산과 일정, 필요한 응답 수를 확인하고 담당 정하기" if a["kind"] == "실행안" else "설문 길이 +1문항을 감수할지 정하기"]
    if llm is None:
        return rule, "규칙 문장"
    try:
        from pydantic import BaseModel

        from axagent.study.ai import with_data_rule

        class Two(BaseModel):
            lines: list[str]

        facts = f"종류 {a['kind']} · 안건 {a['title']} · {a['numbers'].get('line1', '')} · {a['numbers'].get('line2', '')}"
        out = llm.structured(Two, system=with_data_rule("너는 회의안의 '논의할 점'을 쓴다. 안건마다 회의에서 정할 것 두 줄, 각 30자 안쪽 명사형. "
                                                         "사실에 있는 숫자만 쓰고 새 숫자를 만들지 않는다. 결론을 내리지 않는다."),
                             user=facts, task="study_report", run_id=f"meeting:{a['target']}")
        lines = [x.strip() for x in out.lines][:2]
        nums = set(re.findall(r"\d+", facts))
        if len(lines) == 2 and all(len(x) <= 40 and set(re.findall(r"\d+", x)) <= nums for x in lines):
            return lines, "AI 제안 · 검사 통과"
    except Exception as e:  # noqa: BLE001  캐시에 없으면 규칙 문장
        import os

        if os.getenv("AX_DEBUG_MEETING"):
            print("discuss", type(e).__name__, str(e)[:200])
    return rule, "규칙 문장"


def meeting_pdf(ss, sid: str, *, role: str = "브랜딩", llm=None) -> bytes:
    from reportlab.platypus import KeepTogether, PageBreak, Spacer

    from axagent.study import home as H

    if llm is None:
        try:
            from axagent.study import ai
            from axagent.ui.data import db_path

            llm = ai.study_llm(db_path(), "cache")
        except Exception:  # noqa: BLE001
            llm = None
    mt = material(ss, sid, role)
    ags = H.agenda(ss, sid, role)
    cfg = mt["cfg"]
    roles = ", ".join(ROLE_NAME.get(r, r) for r in ["브랜딩"] + list(cfg.get("co_roles") or ["영업", "MD"]))
    story: list = head(f"주간 회의안 · {ROLE_NAME.get(role, role)}", "인스탁스 연말 조사 · 설문 처방 에이전트") + [
                   T([["일시", _next_workday()], ["장소", ""], ["참석", roles], ["작성", "설문 처방 에이전트 · 안건 선정은 담당자"]], [70, 410], head=False),
                   P("안건 목록", "h2")]
    body_pages = 3 if role == "브랜딩" else 4
    story.append(T([["번호", "안건", "결정 요청", "근거 강도", "쪽"]] +
                   [[f"안건 {a['no']}", a["edited"] or a["title"], "채택 · 수정 후 채택 · 보류" if a["kind"] == "실행안" else "다음 회차 반영 · 보류",
                     chip(a["level"]), f"{2 + body_pages}쪽~"] for i, a in enumerate(ags)], [50, 190, 130, 60, 40]))
    story += [P("KPI 요약", "h2"), T([r[:6] for r in kpi_rows(mt)], [128, 52, 62, 70, 52, 116])]
    story += [P("진행 순서", "h2"), P("1. 이번 주 요약과 헤드라인 확인(2~4쪽)", "t"), P("2. 안건마다 근거와 반대 신호 검토, 결정", "t"),
              P("3. 담당과 기한 정하고 다음 보고서에 결정 반영", "t"), P("지난 회의 결정", "h2")]
    for line in mt["last_meeting"] or ["없음"]:
        story.append(P(line, "t"))
    story += [Spacer(1, 6), P("안내 · 가운데 쪽은 이번 주 보고서와 같은 내용. 뒤쪽 안건 상세의 숫자와 글은 코드가 채우고, 논의할 점만 AI 문장(검사 통과 표시). "
                            "결정은 회의 뒤 ⑤ 실행안 화면이나 결정 기록에 넣음.", "s"), PageBreak()]
    _report_body(mt, story)
    story += [PageBreak()] + head("안건 상세")
    for a in ags:
        c = (a["numbers"] or {}).get("card") or {}
        lines, by = discuss(a, llm)
        rows = [P(f"안건 {a['no']} · {a['kind']} · {a['edited'] or a['title']}", "h2"),
                P(f"배경 · {a['numbers'].get('line1', '')} · {chip(a['level'])}", "t")]
        box = c.get("box") or {}
        for q in (box.get("quotes") or [])[:2]:
            rows.append(P(f"고객의 말 · “{q.get('text', '')}” · 응답 {q.get('id', '')} · 가상 응답", "t"))
        if box.get("opposite"):
            rows.append(P(f"반대 신호 · {box['opposite'].get('text', '')}", "t"))
        if c.get("plan"):
            p = c["plan"]
            try:
                rows.append(P("연결 · " + __import__("axagent.study.kpi_req", fromlist=["chain"]).chain(ss, sid, mt["m"], p)["line"], "t"))
            except Exception:  # noqa: BLE001
                pass
            rows.append(P(f"제안 · {p.get('participation', '')} · 채널 {', '.join(p.get('channels') or [])} · 기간 "
                          f"{(p.get('schedule') or {}).get('start', '')}~{(p.get('schedule') or {}).get('end', '')}", "t"))
            rows.append(P(f"숫자 · 예산 {money(p.get('cost'))} · {a['numbers'].get('line2', '')}", "t"))
            rows.append(P("위험 · " + (" / ".join(p.get("risks") or []) or "실행안 계산의 위험 없음"), "t"))
        else:
            q = c.get("question") or {}
            rows.append(P(f"제안 문항 · {q.get('text', '')}" + (f" · 보기 {' / '.join(q.get('options') or [])}" if q.get("options") else ""), "t"))
            rows.append(P(f"숫자 · {a['numbers'].get('line2', '')}", "t"))
            rows.append(P("위험 · 설문 길이가 늘면 끝까지 답하는 비율이 줄 수 있음", "t"))
        rows.append(P(f"논의할 점 ({by}) · " + " / ".join(lines), "t"))
        rows.append(T([["결정", "채택 □  수정 후 채택 □  보류 □" if a["kind"] == "실행안" else "다음 회차 반영 □  수정 후 반영 □  보류 □"],
                       ["담당", ""], ["기한", ""], ["메모", ""]], [60, 420], head=False))
        story += [KeepTogether(rows), Spacer(1, 10)]
    if not ags:
        story.append(P("안건 없음 · 홈 '오늘 결정할 것' 카드에서 [안건화]", "b"))
    return _doc(story, "회의안")
