"""역할별 PDF와 캠페인 브리프 (설계 A-8 PDF, C-추가 A-13 흐름도 PDF판, A-15 캠페인 브리프).

- reportlab(선택 의존성 `pip install -e .[pdf]`)으로 직접 그린다. 무거운 의존성(브라우저, kaleido)은 쓰지 않는다.
- 한글 글꼴은 설정값 표 '한글 글꼴'(macOS 기본 AppleGothic 경로). 없으면 reportlab 내장 한글 CID 글꼴.
- 화면과 같은 내용을 읽기만으로 알 수 있게: 지도는 그림과 상자 표, 근거 창은 부록 근거 목록(응답 ID), 거르기 상태는 글로.
- 고정본 기준. 진행 중에 내려받으면 '중간 점검'. 실행안은 내려받는 시점 상태(결정 전이면 비교표와 '결정 전').
"""

from __future__ import annotations

import io
import time
from datetime import date
from typing import Any

from axagent.study import assets as A

FONT = "StudyKo"
_READY: list[str] = []


def available() -> bool:
    try:
        import reportlab  # noqa: F401
    except ImportError:
        return False
    return True


def _font() -> str:
    if _READY:
        return _READY[0]
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    path = A.settings().get("한글 글꼴") or ""
    try:
        pdfmetrics.registerFont(TTFont(FONT, path))
        _READY.append(FONT)
    except Exception:  # noqa: BLE001  글꼴 파일이 없으면 내장 CID 글꼴
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont

        pdfmetrics.registerFont(UnicodeCIDFont("HYSMyeongJo-Medium"))
        _READY.append("HYSMyeongJo-Medium")
    return _READY[0]


def _styles():
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle

    f = _font()
    base = ParagraphStyle("b", fontName=f, fontSize=9, leading=13, textColor=colors.HexColor("#2E3238"))
    return {"b": base, "s": ParagraphStyle("s", parent=base, fontSize=7.5, leading=10, textColor=colors.HexColor("#5E646C")),
            "h1": ParagraphStyle("h1", parent=base, fontSize=18, leading=24, spaceAfter=8),
            "h2": ParagraphStyle("h2", parent=base, fontSize=12, leading=16, spaceBefore=10, spaceAfter=4),
            "tag": ParagraphStyle("t", parent=base, fontSize=7, leading=9)}


def _p(text: Any, st: str = "b"):
    from reportlab.platypus import Paragraph
    from xml.sax.saxutils import escape

    return Paragraph(escape(str(text)).replace("\n", "<br/>"), _styles()[st])


def _table(rows: list[list[Any]], widths: list[float] | None = None):
    from reportlab.lib import colors
    from reportlab.platypus import Table, TableStyle

    data = [[_p(c, "s") if not hasattr(c, "wrap") else c for c in r] for r in rows]
    t = Table(data, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), _font()), ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#D9DCE0")),
                           ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F0F2F4")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return t


def pct(v: float | None, d: int = 1) -> str:
    return "—" if v is None else f"{v * 100:.{d}f}%"


def money(v: float | None) -> str:
    return "—" if v is None else (f"{v / 1e4:,.0f}만 원" if abs(v) >= 1e4 else f"{v:,.0f}원")


# --------------------------------------------------------------------------- 그림(reportlab 도형)
def flow_drawing(f: dict, width: float = 460, big: bool = True):
    """실행 흐름도 PDF판: 날짜 축에 준비, 단계 넷, 사후 조사, 판정일. 넘는 구간은 빨간 빗금 대신 빨간 띠."""
    from reportlab.graphics.shapes import Drawing, Line, Rect, String
    from reportlab.lib import colors

    a0, a1 = date.fromisoformat(f["axis"]["start"]), date.fromisoformat(f["axis"]["end"])
    span = max(1, (a1 - a0).days + 1)
    rowh = 18 if big else 10
    rows = ([("준비", f["prep"]["start"], f["prep"]["end"], "#C9CDD2", f"준비 {f['prep']['days']}일")] if f["prep"]["days"] else []) + \
        [(p["phase"], p["start"], p["end"], {"알리기": "#18A2B8", "참여": "#21A86B", "후기 확산": "#EE6B9E", "사후 조사": "#5E646C"}[p["phase"]],
          f"{p['phase']} {pct(p['share'], 0)}" + (f" · {', '.join(p['items'])}" if p["items"] else "") + f" · 볼 지표 {p['metric']}")
         for p in f["phases"]]
    h = rowh * len(rows) + 30
    d = Drawing(width, h)
    font = _font()

    def x(day: str) -> float:
        return width * (date.fromisoformat(day) - a0).days / span

    for i, (name, s, e, c, label) in enumerate(rows):
        y = h - 20 - (i + 1) * rowh
        w = max(3.0, x(e) - x(s) + width / span)
        d.add(Rect(x(s), y, w, rowh - 4, fillColor=colors.HexColor(c), strokeColor=None))
        if big:
            from reportlab.pdfbase.pdfmetrics import stringWidth

            text = label[:80]
            tw = stringWidth(text, font, 6.5)
            if tw + 4 <= w:                                   # 막대 안에 들어가면 막대 안(흰 글)
                d.add(String(x(s) + 2, y + 4, text, fontName=font, fontSize=6.5, fillColor=colors.white if name != "준비" else colors.black))
            elif x(s) + w + 3 + tw <= width:                  # 아니면 막대 오른쪽(진한 글)
                d.add(String(x(s) + w + 3, y + 4, text, fontName=font, fontSize=6.5, fillColor=colors.HexColor("#2E3238")))
            else:                                             # 오른쪽에 자리가 없으면 막대 왼쪽
                d.add(String(max(0, x(s) - 3 - tw), y + 4, text, fontName=font, fontSize=6.5, fillColor=colors.HexColor("#2E3238")))
    for name, day in (("집행 시작", f["run"]["start"]), ("판정일", f["judge"])):
        d.add(Line(x(day), 8, x(day), h - 10, strokeColor=colors.HexColor("#2E3238"), strokeDashArray=[2, 2]))
        d.add(String(x(day) + 2, h - 10, f"{name} {day[5:]}", fontName=font, fontSize=6))
    if f.get("over"):
        o = f["over"]
        d.add(Rect(x(o["from"]), 4, max(3, x(o["to"]) - x(o["from"]) + width / span), h - 16,
                   fillColor=colors.Color(0.9, 0.28, 0.3, alpha=0.25), strokeColor=colors.HexColor("#E5484D")))
        d.add(String(x(o["from"]) + 2, 6, f"기간을 {o['days']}일 넘음", fontName=font, fontSize=6.5, fillColor=colors.HexColor("#C9333A")))
    d.add(String(0, 0, f["axis"]["start"], fontName=font, fontSize=6))
    d.add(String(width - 40, 0, f["axis"]["end"], fontName=font, fontSize=6))
    return d


def map_drawing(mp: dict, width: float = 460):
    """고객군 지도 그림: 행(보유 상태) 아래 상자. 너비 전체 응답 수, 진하기 비노출 상기율, 응답 부족은 회색 테두리 점선."""
    from reportlab.graphics.shapes import Drawing, Rect, String
    from reportlab.lib import colors

    from axagent.study.aggregate import STATES

    rowh = 34
    d = Drawing(width, rowh * len(STATES) + 12)
    font = _font()
    top = rowh * len(STATES)
    ov = mp["overall"]["p"] or 0.14
    for i, s in enumerate(STATES):
        bx = [b for b in mp["boxes"] if b["state"] == s]
        tot = sum(b["n_all"] for b in bx) or 1
        x = 0.0
        y = top - (i + 1) * rowh
        d.add(String(0, y + rowh - 9, f"{s} {tot}명", fontName=font, fontSize=6.5))
        for b in bx:
            w = max(18.0, width * b["n_all"] / tot) if b["n_all"] else 14.0
            t = max(0.0, min(1.0, (b["color_rate"] or 0) / (ov * 3)))
            col = colors.Color(1 - 0.94 * t, 0.96 - 0.47 * t, 0.94 - 0.4 * t)
            d.add(Rect(x, y, w - 1, rowh - 11, fillColor=col, strokeColor=colors.HexColor("#E5484D") if b["key"] in mp["targets"]
                       else (colors.HexColor("#8A9099") if b["short"] else colors.white), strokeDashArray=[2, 2] if b["short"] else None,
                       strokeWidth=1.5 if b["key"] in mp["targets"] else 0.6))
            d.add(String(x + 2, y + 12, f"{b['purpose']} {b['n_all']}명", fontName=font, fontSize=6))
            d.add(String(x + 2, y + 3, f"상기율 {pct(b['recall']['p'], 0)}" + (" 부족" if b["short"] else ""), fontName=font, fontSize=5.5))
            x += w
    return d


# --------------------------------------------------------------------------- 보고서
LEGEND = "꼬리표 · 응답(진한 근거) · 참고 자료(회색, 출처와 연도) · 가정(점선) · 코드 계산 · AI 작성(모델 이름, 검사 통과 여부)"


def _cover(story: list, *, title: str, rep: dict, mode: str, virtual: bool, role: str, filters: str) -> None:
    from reportlab.platypus import Spacer

    story += [_p(title, "h1"), _p(f"{rep.get('week', 1)}주차 · {mode} · 역할 {role}"),
              _p(f"생성 {time.strftime('%Y-%m-%d %H:%M', time.localtime(rep.get('generated_at') or time.time()))} · "
                 + ("가상 응답(시연용)" if virtual else "실제 응답")),
              _p(f"거르기 상태 · {filters}"), Spacer(1, 6), _p(LEGEND, "s"), Spacer(1, 10)]


def _brand_sections(story: list, m: dict, rep: dict) -> None:
    from axagent.study import reference as R

    sm = rep["summary"]
    story.append(_p("0. 이번 주 요약", "h2"))
    story.append(_table([["카드", "숫자", "문장", "강도", "그래서 정할 것"]] +
                        [[c["title"], c["number"], c["sentence"], c["strength"] + " · 코드 계산", c["decide"]] for c in sm["cards"]],
                        [70, 45, 170, 60, 125]))
    if sm["limit"]:
        story.append(_p(f"한계 · {sm['limit']['title']} · {sm['limit']['sentence']}"))
    st_ = sm["status"]
    story.append(_p(f"총 응답 {st_['total']} · 남긴 응답 {st_['kept']} · 뺀 응답 {st_['excluded']} · 경고 {st_['warnings']} · 새 단서 {st_['clues']} · 응답자 기준", "s"))
    story.append(_p("1. 지금 무엇을 떠올리나 (대표 숫자는 비노출 응답)", "h2"))
    names = {"recall": "인스탁스 최초 상기율", "recall_total": "인스탁스 총상기율", "recall_fuji": "후지 총상기율", "recall_company": "최초 상기(인스탁스 또는 후지)", "substitute": "대체재 언급", "generic": "통칭 비율",
             "distinction": "제품 구분", "message": "메시지 인식", "gift": "연말 선물 고려율"}
    refs = {r.get("metric"): r for r in R.items() if r.get("metric")}
    rows = [["지표", "비율", "분자/분모", "95% 구간", "참고 자료(회색)"]]
    for k, n in names.items():
        r = m["metrics"][k]
        ref = refs.get(k)
        rows.append([n, pct(r["p"]), f"{r['num']}/{r['den']}", f"{pct(r['lo'], 0)}~{pct(r['hi'], 0)}",
                     f"{R.label(ref)} · {ref.get('note', '')}" if ref else ""])
    story.append(_table(rows, [80, 45, 55, 70, 220]))
    story.append(_p("2. 누가 새로 쓸까 · 고객군 지도", "h2"))
    story.append(map_drawing(m["map"]))
    story.append(_table([["상자", "전체", "비노출", "응답 비율", "상기율", "선물 고려", "연상 브랜드", "대표 답변"]] +
                        [[b["key"].replace("|", " × "), b["n_all"], b["n_u"], pct(b["share"]), pct(b["recall"]["p"]) + (" 부족" if b["short"] else ""),
                          pct(b["gift"]["p"]), ", ".join(b["top_brands"]), (b["reps"] or [{}])[0].get("text", "")[:40]] for b in m["map"]["boxes"]],
                        [75, 30, 35, 40, 45, 40, 70, 135]))
    story.append(_p("기회 타깃 · " + ", ".join(t.replace("|", " × ") for t in m["map"]["targets"])))
    for slot in ("target",):
        for x in rep["sentences"].get(slot, []):
            story.append(_p(f"{x['text']} [{x.get('author', '')} {x.get('model', '')}]", "s"))
    story.append(_p("3. 어떤 순간에 쓸까", "h2"))
    for asp, a in m["clusters"]["aspects"].items():
        story.append(_p(f"{a['name']} · " + ", ".join(f"{r['name']} {r['n']}" for r in a["rows"] if r["n"]), "s"))
    for x in rep["sentences"].get("moments", []):
        story.append(_p(f"{x['text']} [{x.get('kind')} · {x.get('strength')} · {x.get('author', '')} {x.get('model', '')}]", "s"))
    story.append(_p("4. 무엇에 공감할까", "h2"))
    story.append(_p("가치 · " + ", ".join(f"{r['option']} {pct(r['p'], 0)}" for r in m["values"] if r["option"] not in ("기타", "해당 없음")), "s"))
    for x in rep["messages"]:
        story.append(_p(f"메시지 후보 · {x['text']} [{x.get('author', '')} {x.get('model', '')}]", "s"))
    story.append(_p("5. 어디서 만날까", "h2"))
    story.append(_p("정보 접점 · " + ", ".join(f"{r['option']} {pct(r['p'], 0)}" for r in m["touchpoints"]), "s"))
    story.append(_p("참여 방식 반응 · " + ", ".join(f"{r['option']} {pct(r['p'], 0)}" for r in m["branch"].get("N2", [])), "s"))
    story.append(_p("6. 주간 흐름(날짜별 누적 비노출 상기율)", "h2"))
    story.append(_table([["날짜", "누적 상기율", "구간", "그날 응답"]] +
                        [[t["date"], pct(t["recall"]["p"]), f"{pct(t['recall']['lo'], 0)}~{pct(t['recall']['hi'], 0)}", t["n_day"]] for t in m["trend"]],
                        [80, 70, 90, 60]))
    story.append(_p("질문 버전 · " + ", ".join(f"v{v['version']} {v.get('note') or ''}" for v in m["versions"]), "s"))
    story.append(_p("7. 새 단서와 경고", "h2"))
    for n in m["clues"]:
        story.append(_p(f"새 단서 · {n['title']} · {n.get('detail', '')}", "s"))
    for w in m["warnings"]:
        story.append(_p(f"경고 · {w['kind']} · {w['title']}", "s"))


def _role_sections(story: list, m: dict, role: str) -> None:
    def opt_rows(qid: str) -> list[list]:
        return [[r["option"], pct(r["p"]), f"{r['num']}/{r['den']}"] for r in m["branch"].get(qid, [])]
    if role == "영업":
        sc = m.get("sales_causes") or {}
        story.append(_p("영업 · 원인별 응답 비율(원인 코드)", "h2"))
        story.append(_table([["원인", "비율", "응답", "95% 구간"]] +
                            [[f"{c['code']} {c['name']}", pct(c["p"]), f"{c['num']}/{c['den']}", f"{pct(c['lo'], 0)}~{pct(c['hi'], 0)}"]
                             for c in sc.get("causes", [])], [180, 60, 70, 90]))
        story.append(_p("영업 · 개선안 후보(액션 목록)", "h2"))
        story.append(_table([["액션", "원인", "비율", "단위 비용", "근거 응답 ID"]] +
                            [[f"{c['action']} {c['name']}", c["code"], pct(c["rate"]["p"]), f"{c['unit_cost']:,.0f}원", ", ".join(c["ids"][:8])]
                             for c in sc.get("candidates", [])], [150, 40, 45, 60, 180]))
        story.append(_p(f"순위 · {sc.get('basis', '')}", "s"))
        story.append(_p("영업 · 구매 장벽(사지 않은 이유)", "h2"))
        story.append(_table([["보기", "비율", "응답"]] + opt_rows("N1"), [200, 60, 80]))
        story.append(_p("영업 · 조건별 반응(사 볼 조건)", "h2"))
        story.append(_table([["보기", "비율", "응답"]] + opt_rows("N2"), [200, 60, 80]))
        fun = m["funnel"]
        story.append(_p(f"깔때기 전환(비노출) · 인지 {pct(fun.get('aware', {}).get('p'))}, 써 봄 {pct(fun.get('tried', {}).get('p'))}, "
                        f"보유 {pct(fun.get('own', {}).get('p'))}"))
        story.append(_p("필름 재구매 주기 · " + ", ".join(f"{a} {b}" for a, b, _ in opt_rows("A1")), "s"))
        story.append(_p("안 쓰게 된 이유 · " + ", ".join(f"{a} {b}" for a, b, _ in opt_rows("I1")), "s"))
    else:
        story.append(_p("MD · 원하는 구성", "h2"))
        story.append(_table([["구성", "비율", "응답"]] + opt_rows("P1"), [200, 60, 80]))
        story.append(_p("MD · 선물 금액 구간", "h2"))
        story.append(_table([["금액", "비율", "응답"]] + opt_rows("P2"), [200, 60, 80]))
    sd = m.get("sales_data")
    if sd:
        story.append(_p(f"판매 자료(가상) · 구매율 {pct(sd['purchase_rate'], 2)}, 재구매율 {pct(sd['repeat_rate'])}, 객단가 {sd['aov']:,.0f}원, 품목별 "
                        + ", ".join(f"{k} {v['qty']:,.0f}개" for k, v in sd["by_item"].items()), "s"))
    else:
        story.append(_p("구매율, 재구매율, 객단가, 판매율, 재고 소진율, 초도 수량 · 판매 자료 연결 시", "s"))


def _plans_section(story: list, ss, sid: str, plans: list[dict] | None) -> list[dict]:
    from axagent.study import kpi as K
    from axagent.study import plans as P

    dec = P.decisions(ss, sid)
    adopted = [d for d in dec.values() if d["decision"] in ("채택", "수정 후 채택")]
    held = [d for d in dec.values() if d["decision"] == "보류"]
    story.append(_p("실행안", "h2"))
    if not adopted:
        story.append(_p("결정 전 · 상위 셋 비교"))
        top = (plans or [])[:3]
        story.append(_table([["안", "대상", "채널·참여", "예산(측정 포함)", "근거 강도", "측정"]] +
                            [[p["pid"], p["target"].replace("|", " × "), ", ".join(p["channels"]) + " · " + str(p.get("participation")),
                              money(p["cost"]), " ".join(f"{k}{v[0]}" for k, v in p["evidence"].items()),
                              f"사후 {p['measure']['post_n']}명"] for p in top], [30, 80, 140, 70, 90, 60]))
    for d in adopted:
        p = d["plan"]
        story.append(_p(f"채택 {d['pid']} · {d['decision']} · {d['by']} · 이유 {d['reason'] or '없음'}"))
        story.append(flow_drawing(p["flow"]))
    for d in held:
        story.append(_p(f"보류 {d['pid']} · 이유 {d['reason']} · 다시 볼 조건 {d['recheck']}", "s"))
    cards = K.plans(ss, sid)
    post = K.post_wave(ss, sid)
    if post:
        res = K.official(cards[0] if cards else None, post, None if cards else _baseline(ss, sid))
        story.append(_p("사후 조사 회차 판정" + (" (가상)" if post["virtual"] else ""), "h2"))
        story.append(_p(f"{res['phrase']} · 기준선 {pct(res['baseline']['p'])} · 사후 {pct(post['p'])}({post['num']}/{post['den']}) · "
                        f"차이 {res['diff'] * 100:+.1f}%p, 95% 구간 {res['lo'] * 100:+.1f}%p ~ {res['hi'] * 100:+.1f}%p"))
    if cards:
        story.append(_p("실행 후 지표(KPI 계획, 잠금)", "h2"))
        for c in cards:
            s = K.summary(c)
            story.append(_p(f"{c['pid']} · {c['metric']} · 기준선 {s['baseline']} · 사후 조사 {c['post_day']}, 회당 {c['post_n']}명 · "
                            f"{c['rule']} · {s['mde']} · 지문 {c['fingerprint']}", "s"))
    return adopted


def _baseline(ss, sid: str) -> dict:
    from axagent.study import aggregate as G

    return G.run(ss, sid, store_result=False)["metrics"]["recall"]


def _appendix(story: list, m: dict) -> None:
    from axagent.study import report as Rp

    story.append(_p("부록 · 근거 목록(응답 ID)", "h2"))
    idx = Rp.evidence_index(m)
    for k in ["M-recall", "M-generic", "M-message"] + [f"B-{t}" for t in m["map"]["targets"]]:
        e = idx.get(k)
        if e:
            story.append(_p(f"{k} · {e['label']} · {e.get('num')}/{e.get('den')} · " + ", ".join(e["ids"][:40]) + (" …" if len(e["ids"]) > 40 else ""), "s"))
    c = m["counts"]
    story.append(_p(f"뺀 응답 · " + ", ".join(f"{k} {len(v)}건 {', '.join(v[:10])}" for k, v in c["excluded_ids"].items()), "s"))


def report_pdf(ss, sid: str, *, role: str = "브랜딩", mode: str = "진행 중", llm=None, filters: str = "없음") -> bytes:
    """역할별 보고서 PDF. 브랜딩 PDF에는 결정한 안마다 캠페인 브리프 한 쪽이 들어간다."""
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import PageBreak, SimpleDocTemplate

    from axagent.study import aggregate as G
    from axagent.study import plans as P
    from axagent.study import report as Rp

    st_ = ss.get(sid)
    cfg = st_["config"]
    m = G.run(ss, sid, store_result=False, llm=llm)
    m["business"] = cfg["business"]
    frozen = ss.history(sid, "report")
    if mode != "진행 중" and frozen:
        rep = next((h["data"] for h in frozen if f"고정본 v{h['version']}" == mode), frozen[-1]["data"])
        label = mode
    else:
        rep = Rp.build(m, cfg, llm=llm)
        label = "중간 점검(진행 중)"
    plans = P.sort_plans(P.filter_plans(P.combine(m, rep, cfg), budget=cfg.get("budget")), "근거 강도")
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=40, rightMargin=40, topMargin=40, bottomMargin=40,
                            title=f"주간 보고서 {role}", author="axagent")
    story: list = []
    _cover(story, title=f"주간 보고서 · {role}", rep=rep, mode=label, virtual=m["virtual"], role=role, filters=filters)
    if role == "브랜딩":
        _brand_sections(story, m, rep)
    else:
        _role_sections(story, m, role)
    adopted = _plans_section(story, ss, sid, plans)
    _appendix(story, m)
    if role == "브랜딩":
        for d in adopted:
            story.append(PageBreak())
            _brief(story, ss, sid, d, m, rep)
    doc.build(story)
    return buf.getvalue()


# --------------------------------------------------------------------------- 캠페인 브리프
DONT = ["금지 표현(설정값 표 금지 표현 목록)", "할인이나 보상 약속", "근거 없는 효과 숫자(상기율이 몇 %p 오른다 등)"]


def brief_data(ss, sid: str, d: dict, m: dict, rep: dict) -> dict:
    """캠페인 브리프 칸(A-15). 판단 보류 근거만으로 된 칸은 '판단 보류'."""
    from axagent.study import kpi as K

    p = d["plan"]
    ev = p["evidence"]
    box = next((b for b in m["map"]["boxes"] if b["key"] == p["target"]), None)
    from axagent.study import kpi_req as KR

    ch = KR.chain(ss, sid, m, {**p, "pid": d["pid"]})               # C-추가31 1-4: 메시지 인용과 같은 묶음의 타깃 인용
    quote = {"text": ch["target_quote"], "id": ch["target_quote_id"]} if ch["target_quote"] else ((box["reps"] or [{}])[0] if box else {})
    card = next((c for c in K.plans(ss, sid) if c["pid"] == d["pid"]), None)
    hold = lambda k: "판단 보류" if ev.get(k) == "판단 보류" else ""    # noqa: E731
    return {
        "pid": d["pid"], "background": [f"{c['title']} {c['number']} · {c['sentence']}" for c in rep["summary"]["cards"]],
        "target": {"text": p["target"].replace("|", " × "), "quote": quote.get("text", ""), "quote_id": quote.get("id", ""), "hold": hold("타깃")},
        "message": {"text": (p.get("message") or {}).get("text", ""), "hold": hold("메시지"), "quote": ch["message_quote"], "quote_id": ch["message_quote_id"]},
        "chain": ch["line"],
        "channels": {"text": ", ".join(p["channels"]) + f" · 참여 방식 {p.get('participation') or '없음'}",
                     "hold": "판단 보류" if ev.get("채널") == "판단 보류" and ev.get("참여 방식") in ("판단 보류", "없음") else ""},
        "flow": p["flow"], "budget": f"{money(p['cost'])}(측정 {money(p['measure_cost'])} 포함, 가정)",
        "kpi": ({"metric": card["metric"], "baseline": card["locked"]["baseline"], "rule": card["locked"]["rule"],
                 "post_day": card["locked"]["post_day"], "post_n": card["locked"]["post_n"], "fingerprint": card["fingerprint"]}
                if card else ({"metric": "인스탁스 최초 상기율(즉석카메라를 아는 비노출 응답)", "baseline": p["measure"]["baseline"], "rule": K.RULE,
                               "post_day": p["measure"].get("post_day", ""), "post_n": p["measure"].get("post_n", 0), "fingerprint": "잠금 전(안건)"}
                              if p.get("measure") else None)),
        "evidence": {"상자": (box or {}).get("ids", [])[:30], "상기율 기준선": m["metrics"]["recall"]["ids"][:30]},
        "dont": DONT,
    }


def _brief(story: list, ss, sid: str, d: dict, m: dict, rep: dict) -> None:
    b = brief_data(ss, sid, d, m, rep)
    story.append(_p(f"캠페인 브리프 · {b['pid']}", "h1"))
    story.append(_p("배경(이번 주 발견 카드)", "h2"))
    for x in b["background"]:
        story.append(_p(x, "s"))
    story.append(_p("타깃" + (f" · {b['target']['hold']}" if b["target"]["hold"] else ""), "h2"))
    story.append(_p(f"{b['target']['text']} · 고객 말 “{b['target']['quote']}” ({b['target']['quote_id']})"))
    story.append(_p("메시지" + (f" · {b['message']['hold']}" if b["message"]["hold"] else ""), "h2"))
    story.append(_p(b["message"]["text"] or "정해지지 않음"))
    if b["message"].get("quote"):                       # C-추가31 1-4: 메시지 바로 아래에 그 메시지를 만든 고객 답
        story.append(_p(f"이 메시지를 만든 고객 답 “{b['message']['quote']}” ({b['message']['quote_id']})", "s"))
    story.append(_p(f"연결 · {b['chain']}", "s"))
    story.append(_p("채널과 참여 방식" + (f" · {b['channels']['hold']}" if b["channels"]["hold"] else ""), "h2"))
    story.append(_p(b["channels"]["text"]))
    story.append(_p("실행 흐름도", "h2"))
    story.append(flow_drawing(b["flow"]))
    story.append(_p("예산", "h2"))
    story.append(_p(b["budget"]))
    story.append(_p("KPI와 판정 기준(잠긴 값)", "h2"))
    if b["kpi"]:
        k = b["kpi"]
        story.append(_p(f"{k['metric']} · 기준선 {pct(k['baseline']['p'])}({k['baseline']['num']}/{k['baseline']['den']}) · 사후 조사 {k['post_day']}, "
                        f"회당 {k['post_n']:,}명 · {k['rule']} · 지문 {k['fingerprint']}"))
    story.append(_p("근거 목록(응답 ID)", "h2"))
    for k, ids in b["evidence"].items():
        story.append(_p(f"{k} · {', '.join(ids)}", "s"))
    story.append(_p("하지 말 것", "h2"))
    for x in b["dont"]:
        story.append(_p(f"- {x}"))


def brief_pdf_plan(ss, sid: str, plan: dict, llm=None) -> bytes:
    """C-추가31 1-4: 안건에 오른(채택 전) 실행안의 브리프. 홈 1순위이자 안건 1인 안으로 견본을 만듦."""
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate

    from axagent.study import aggregate as G
    from axagent.study import report as Rp

    cfg = ss.get(sid)["config"]
    m = G.run(ss, sid, store_result=False, llm=llm)
    rep = Rp.build(m, cfg, llm=llm)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=40, rightMargin=40, topMargin=40, bottomMargin=40, title=f"캠페인 브리프 {plan['pid']}")
    story: list = []
    _brief(story, ss, sid, {"pid": plan["pid"], "plan": plan}, m, rep)
    doc.build(story)
    return buf.getvalue()


def brief_pdf(ss, sid: str, pid: str, llm=None) -> bytes:
    """캠페인 브리프 한 장 따로 내려받기."""
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate

    from axagent.study import aggregate as G
    from axagent.study import plans as P
    from axagent.study import report as Rp

    cfg = ss.get(sid)["config"]
    m = G.run(ss, sid, store_result=False, llm=llm)
    rep = Rp.build(m, cfg, llm=llm)
    d = P.decisions(ss, sid).get(pid)
    if not d or d["decision"] not in ("채택", "수정 후 채택"):
        raise ValueError("결정한(채택한) 안만 브리프를 만듦")
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=40, rightMargin=40, topMargin=40, bottomMargin=40, title=f"캠페인 브리프 {pid}")
    story: list = []
    _brief(story, ss, sid, d, m, rep)
    doc.build(story)
    return buf.getvalue()


# --------------------------------------------------------------------------- 가로 한 장 대시보드 PDF (C-추가21 2회차, 시안 report_mock)
def _hex(c: str):
    from reportlab.lib import colors

    return colors.HexColor(c)


def dash_pdf(ss, sid: str, *, role: str = "브랜딩", now: float | None = None) -> bytes:
    """화면과 같은 배치의 가로 한 장: 머리, 지표 카드 여섯(미니 추이선), 추이와 95% 구간 띠, 일별 막대, 트리맵, 고객의 말, 알림.
    근거 응답 ID와 부록은 넣지 않고 아래에 '근거 응답은 에이전트 화면에서 열람' 한 줄."""
    from reportlab.graphics import renderPDF
    from reportlab.graphics.shapes import Drawing, Line, PolyLine, Polygon, Rect, String
    from reportlab.pdfgen import canvas

    from axagent.study import aggregate as G
    from axagent.study import dash

    f = _font()
    m = G.run(ss, sid, store_result=False)
    d = dash.build(ss, sid, m, role, now=now)
    W, H = 1920 * 0.5, 1080 * 0.5             # 960 × 540pt(가로 16:9 한 장)
    k = 0.5
    BG, PANEL, LINE_, TXT, SUB = "#0D0B0C", "#171415", "#262122", "#F4F3F1", "#A9A6A8"
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(W, H))
    dr = Drawing(W, H)

    def Y(y: float) -> float:            # 시안 좌표(위에서 아래, px) → PDF(아래에서 위, pt)
        return H - y * k

    def text(x, y, s, size=17, color=TXT, bold=False, anchor="start"):
        dr.add(String(x * k, Y(y), str(s), fontName=f, fontSize=size * k, fillColor=_hex(color), textAnchor=anchor))

    def panel(x, y, w, h):
        dr.add(Rect(x * k, Y(y + h), w * k, h * k, rx=6, ry=6, fillColor=_hex(PANEL), strokeColor=_hex(LINE_), strokeWidth=0.5))

    dr.add(Rect(0, 0, W, H, fillColor=_hex(BG), strokeColor=None))
    h = d["head"]
    text(40, 70, h["title"], 28, bold=True)
    text(40, 98, f"{role} · {d['summary']}", 17, SUB)
    text(1880, 70, f"비노출 {h['u']} · 전체 {h['total']} · 오늘 +{h['today']} · {h['updated']} 갱신" + (" · 가상 응답" if h.get("virtual") else ""),
         17, SUB, anchor="end")
    # 지표 카드 여섯
    tw = (1840 - 16 * 5) / 6
    for i, t in enumerate(d["tiles"]):
        x = 40 + i * (tw + 16)
        panel(x, 112, tw, 130)
        text(x + 18, 140, t["name"], 17, SUB)
        from axagent.ui.study_dash import _fmt   # 같은 숫자 꼴

        text(x + 18, 186, _fmt(t), 34, TXT)
        sp = [v for v in (t.get("spark") or []) if v is not None]
        if len(sp) >= 2:
            lo_, hi_ = min(sp), max(sp)
            pts = []
            for j, v in enumerate(sp):
                sw = 70 if t.get("unit") == "money" else 100
                px = x + tw - 20 - sw + sw * j / (len(sp) - 1)
                py = 150 + 36 * (1 - ((v - lo_) / (hi_ - lo_) if hi_ > lo_ else 0.5))
                pts += [px * k, Y(py)]
            dr.add(PolyLine(pts, strokeColor=_hex("#E9E6E7"), strokeWidth=1.2))
        chip_c = {"red": "#F0443A", "blue": "#4C8DFF"}.get(t.get("chip_kind"), "#6E6769")
        dr.add(Rect((x + 18) * k, Y(232), (tw - 36) * k, 26 * k, rx=6, ry=6, fillColor=_hex(chip_c + "33") if False else _hex(PANEL),
                    strokeColor=_hex(chip_c), strokeWidth=0.6))
        text(x + 28, 225, t.get("chip") or "", 16, TXT)
    # 큰 차트
    panel(40, 258, 1160, 450)
    text(60, 292, "인스탁스 최초 상기율 · 비노출 누적(캠페인 전, 캠페인 후)", 20)
    if d["big"].get("verdict"):
        text(1180, 292, d["big"]["verdict"], 16, SUB, anchor="end")
    s = [x for x in d["big"]["series"] if x["p"] is not None]
    post = d["big"].get("post")
    pts_all = s + ([{"date": "사후", "p": post["p"], "lo": post["lo"], "hi": post["hi"], "n_day": 0}] if post else [])
    x0, x1, y0, y1 = 100, 1060, 320, 580
    ymax = max(0.3, max(p["hi"] for p in pts_all) + 0.03) if pts_all else 0.3
    n = max(1, len(pts_all) - 1)
    X = lambda i: x0 + (x1 - x0) * i / n          # noqa: E731
    YY = lambda v: y1 - (y1 - y0) * v / ymax       # noqa: E731
    for gv in (0, 0.1, 0.2, 0.3):
        if gv <= ymax:
            dr.add(Line(x0 * k, Y(YY(gv)), x1 * k, Y(YY(gv)), strokeColor=_hex(LINE_), strokeWidth=0.5))
            text(x1 + 12, YY(gv) + 5, f"{int(gv * 100)}%", 16, SUB)
    if pts_all:
        poly = [v for i, p in enumerate(pts_all) for v in (X(i) * k, Y(YY(p["hi"])))]
        poly += [v for i, p in reversed(list(enumerate(pts_all))) for v in (X(i) * k, Y(YY(p["lo"])))]
        dr.add(Polygon(poly, fillColor=_hex("#3A3536"), strokeColor=None))
        dr.add(PolyLine([v for i, p in enumerate(pts_all) for v in (X(i) * k, Y(YY(p["p"])))], strokeColor=_hex("#E9E6E7"), strokeWidth=1.5))
        if post:
            xc = (X(len(pts_all) - 2) + X(len(pts_all) - 1)) / 2
            dr.add(Line(xc * k, Y(y0), xc * k, Y(y1), strokeColor=_hex(SUB), strokeWidth=0.6, strokeDashArray=[2, 2]))
            text(xc + 6, y0 + 16, "캠페인", 16, SUB)
        text(X(len(pts_all) - 1) + 14, YY(pts_all[-1]["p"]) + 6, f"{pts_all[-1]['p'] * 100:.1f}%", 18, TXT)
        for i, p in enumerate(pts_all):
            text(X(i), 604, p["date"][5:].replace("-", "/") if p["date"] != "사후" else "캠페인 후", 16, SUB, anchor="middle")
    if d["big"].get("ref") is not None:
        ry = YY(d["big"]["ref"])
        dr.add(Line(x0 * k, Y(ry), x1 * k, Y(ry), strokeColor=_hex(SUB), strokeWidth=0.8, strokeDashArray=[4, 3]))
        text(x0 + 8, ry - 8, f"참고값 {d['big']['ref'] * 100:.1f}%", 16, SUB)
    mx = max([p["n_day"] for p in s] or [1]) or 1
    for i, p in enumerate(s):
        bh = 60 * p["n_day"] / mx
        dr.add(Rect((X(i) - 20) * k, Y(690), 40 * k, bh * k, fillColor=_hex("#3A3234"), strokeColor=None))
        text(X(i), 690 - bh - 6, p["n_day"], 16, SUB, anchor="middle")
    text(1180, 700, "일별 비노출 응답", 16, SUB, anchor="end")
    # 고객층 지도(같은 크기 12칸 표, 화면과 같은 색 규칙)
    panel(1216, 258, 664, 450)
    og = d.get("overall_gift")
    text(1236, 292, "고객층 지도 · 누가 연말 선물로 고려하나", 20)
    text(1860, 292, f"전체 {round(100 * og) if og is not None else '-'}%", 16, SUB, anchor="end")
    cw, ch_, gx, gy = 150, 74, 1360, 330
    for j, pur in enumerate(dash.PURPOSES):
        text(gx + j * (cw + 6) + cw / 2, gy - 8, pur, 16, SUB, anchor="middle")
    fills = {"r1": "#B3261E", "r2": "#5E2522", "b1": "#2457B8", "b2": "#223558", "g": "#2A2526", "x": PANEL}
    for i, stt in enumerate(dash.STATES):
        yy = gy + i * (ch_ + 6)
        text(1236, yy + ch_ / 2 + 6, stt, 16)
        for j, pur in enumerate(dash.PURPOSES):
            bx = gx + j * (cw + 6)
            b_ = next((x for x in d["boxes"] if x["state"] == stt and x["purpose"] == pur), {"den": 0, "p": None, "color": dash.GRAY})
            den, p_ = b_.get("den") or 0, b_.get("p")
            if den < 30 or p_ is None:
                cls, sub = "x", f"{den}명 · 판단 불가"
            else:
                diff = (p_ - og) * 100 if og is not None else 0
                if b_["color"] == dash.RED:
                    cls, sub = ("r1" if diff >= 15 else "r2"), f"{den:,}명 · {diff:+.0f}%p"
                elif b_["color"] == dash.BLUE:
                    cls, sub = ("b1" if diff <= -15 else "b2"), f"{den:,}명 · {diff:+.0f}%p"
                else:
                    cls, sub = "g", f"{den:,}명"
            dr.add(Rect(bx * k, Y(yy + ch_), cw * k, ch_ * k, rx=4, ry=4, fillColor=_hex(fills[cls]),
                        strokeColor=_hex("#5A5254") if cls == "x" else None, strokeWidth=0.8, strokeDashArray=[3, 2] if cls == "x" else None))
            text(bx + 10, yy + 32, f"{round(100 * p_)}%" if p_ is not None else "-", 24, SUB if cls == "x" else TXT)
            text(bx + 10, yy + 58, sub, 16, SUB if cls == "x" else TXT)
    text(1236, 680, "가로 연말 계획 · 세로 사용 경험 · 칸 숫자는 선물 고려 비율", 16, SUB)
    text(1236, 702, "빨강 전체보다 높음 · 파랑 낮음 · 회색 판단 불가 · 점선 응답 30명 미만", 16, SUB)
    # 고객의 말
    panel(40, 724, 1160, 300)
    text(60, 758, "고객의 말 · 연말에 남기고 싶은 순간", 20)
    vmax = max([v["hi"] for v in d["voices"]] or [0.5]) + 0.08
    for i, v in enumerate(d["voices"]):
        yy = 790 + i * 44
        text(60, yy + 18, v["name"], 17)
        bw = 380 * v["p"] / vmax
        dr.add(Rect(220 * k, Y(yy + 24), bw * k, 24 * k, fillColor=_hex("#5A5254"), strokeColor=None))
        dr.add(Line((220 + 380 * v["lo"] / vmax) * k, Y(yy + 12), (220 + 380 * v["hi"] / vmax) * k, Y(yy + 12), strokeColor=_hex("#E9E6E7"), strokeWidth=1))
        text(220 + 380 * v["hi"] / vmax + 10, yy + 18, f"{round(100 * v['p'])}%", 17)
    for i, q in enumerate(d["quotes"]):
        text(700, 806 + i * 70, f"“{q['text']}”", 18)
        text(700, 832 + i * 70, f"{q['cluster']} · 응답 {q['id']}", 16, SUB)
    text(700, 960, f"주관식 {d['voice_n']}건 · 고정 코드북 분류 · 막대는 95% 구간", 16, SUB)
    # 알림
    panel(1216, 724, 664, 300)
    text(1236, 758, "알림", 20)
    dotc = {"red": "#B3261E", "blue": "#2457B8", "gray": "#6E6769", "yellow": "#C9A227", "white": TXT}
    for i, a in enumerate(d["alerts"]):
        yy = 800 + i * 44
        dr.add(Rect(1236 * k, Y(yy), 12 * k, 12 * k, rx=3, ry=3, fillColor=_hex(dotc.get(a["kind"], SUB)), strokeColor=None))
        text(1260, yy, a["title"], 17)
        text(1540, yy, a["value"][:28], 17, SUB)
    from axagent.study import decisions as R

    recent = R.decisions(sid, limit=3)
    for i, r in enumerate(recent):                 # C-추가25 1-5: 맨 끝에 최근 결정 3줄
        text(40 + i * 620, 1040, f"{time.strftime('%m/%d %H:%M', time.localtime(r['at'] or 0))} · {r['screen']} · {r['decision']} · {r['target'][:24]}", 16, SUB)
    text(40, 1066, "근거 응답은 에이전트 화면에서 열람", 16, SUB)
    renderPDF.draw(dr, c, 0, 0)
    c.showPage()
    c.save()
    return buf.getvalue()


def report_a4(ss, sid: str, *, role: str = "브랜딩") -> bytes:
    """C-추가25 M-2: 흰 바탕 세로 A4 주간 보고서(역할별 2~3쪽)."""
    from axagent.study import pdf_a4

    return pdf_a4.report_a4(ss, sid, role=role)


def meeting_pdf(ss, sid: str, *, role: str = "브랜딩", llm=None) -> bytes:
    """C-추가25 M-3: 회의안(1쪽 회의 정보·안건 목록, 가운데 보고서 본문, 뒤 안건 상세)."""
    from axagent.study import pdf_a4

    return pdf_a4.meeting_pdf(ss, sid, role=role, llm=llm)
