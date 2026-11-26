"""방문 브리핑 (11/22 밤 10부). 영업 담당이 거래처에 가기 전에 A4 한 쪽으로 왜 이 거래처인지, 어떻게 챙길지 본다.

- 왜 지금 이 거래처인가: 위험 신호 상위 3개(코드: 새 위험 점수 기여도가 있으면 그것, 없으면 사각지대 신호 값)
- 최근 변화: 매출 지표, 주문 수(최근 3개월 대 그 앞 3개월), 설문 만족도(코드). 9부 '달라진 점'에 이 거래처가 있으면 함께
- 고객의 말: 원인 코딩에서 인용 검사를 통과한 문장 최대 2개
- 물어볼 질문 3개: 원인 확인용, 실제 모델이 쓴다(가상 모델이면 '가상 모드')
- 제안 1~2개: 사람이 고친 '우리 방식'이 있으면 먼저, 그다음 우리 처방, 시장 사례, 회사 안 사례 중 근거가 있는 것만. 출처 표시
- 피할 표현: 금지 표현 목록에서 이 원인과 관련된 것(가격·수익 원인은 할인 약속, 모두 과장·유도)
질문과 제안은 검토 모델이 금지 표현과 근거를 본다. 숫자는 코드 값만 쓴다.
19부: 한 장(화면 본문과 PDF)은 영업 담당이 읽는 말로만 쓴다. 신호는 쉬운 말(점수는 화면 펼친 곳에만), 처방은 이름만(코드 숨김),
검토가 뺀 질문과 제안은 화면에 '검토에서 뺀 항목 N개'와 사유로 접어 두고 PDF에는 넣지 않는다.
PDF는 새 패키지 없이 Pillow로 A4 한 쪽(150dpi 그림)으로 그린다. 한글 글꼴은 시스템 글꼴을 찾고, 없으면 인쇄 화면(HTML)을 쓴다.
"""

from __future__ import annotations

import html
import re
import statistics
import time
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from axagent.decide.evidence import drop_evidence_ids

VIRTUAL = "가상 모드"
REJECTED = "검토 반려"
NO_EVIDENCE = "근거 있는 제안 없음"
PRICE_CAUSES = {"C03", "C15"}


class BriefQuestions(BaseModel):
    questions: list[str]


class BriefCheck(BaseModel):
    question_ok: list[bool]
    proposal_ok: list[bool]
    reasons: list[str]


Q_SYS = ("너는 영업 담당의 방문 준비를 돕는다. 아래 사실만 보고 거래처 사장님께 원인을 확인할 질문 3개를 쓴다. 짧은 해요체, 한 질문에 "
         "물음표 하나, 60자 안쪽. 사장님이 겪는 일(주문, 배송, 행사, 기계, 손님)을 열린 질문으로 묻는다. 우리 쪽 내부 점수나 지표(위험 신호, "
         "설문 점수, 매출 지표 퍼센트, 원인 코드)는 말하지 않는다. 원인을 단정하거나 동의를 유도하거나 할인·보상을 약속하지 않는다. "
         "건수나 기간을 물을 때는 '몇 번', '며칠'처럼 묻고 숫자를 먼저 말하지 않는다.")
CHECK_SYS = ("검토자다. 방문 브리핑의 질문과 제안을 본다. 금지 표현(할인·보상 약속, 과장, 유도, 개인정보 요구)이 있거나, 제안이 붙은 근거로 "
             "뒷받침되지 않으면 그 칸을 false로 한다. question_ok와 proposal_ok는 입력 순서대로, reasons는 false인 칸의 이유.")


# 19부: 위험 신호 이름 → 영업 담당이 읽는 말(점수는 화면의 펼친 곳에만)
PLAIN_SIGNAL = {
    "응답 지연": "설문 답을 늦게 보냄", "형식적 응답": "설문 모든 문항에 같은 점수를 줌",
    "내용 어긋남": "설문 점수와 자유응답 내용이 맞지 않음", "구조적 공백": "설문이나 인터뷰에 답하지 않음",
    "매출 3개월 변화": "최근 3개월 매출이 줄어듦", "마지막 주문 뒤 개월": "마지막 주문 뒤 오래 지남",
    "주문 간격 변화": "주문 간격이 길어짐", "주문 빈도 추세": "주문 횟수가 줄어드는 추세",
    "금액 변동성": "주문 금액이 들쭉날쭉함", "만족도 수준": "설문 만족도가 낮음", "만족도 변화": "설문 만족도가 떨어짐",
    "부정 응답 비율": "불만 응답이 많음", "무응답": "설문에 답하지 않은 회차가 있음",
}
_CODES = re.compile(r"\b[AC]\d{2}\b\s?")
_SOURCES = re.compile(r"\(출처 S\d+(?:,\s*S\d+)*\)")


def plain(text: str) -> str:
    """처방 코드(A19), 원인 코드(C14), 출처 ID(출처 S63, S64)와 근거 ID를 뺀 글(영업 담당용)."""
    s = _SOURCES.sub("", drop_evidence_ids(str(text or "")))
    return re.sub(r"\s{2,}", " ", _CODES.sub("", s)).strip()


def _pct(v: float | None) -> str:
    return "—" if v is None else f"{v * 100:+.0f}%"


def top_signals(row: dict | None) -> list[tuple[str, str]]:
    if not row:
        return []
    rk = row.get("risk") or {}
    if rk.get("contrib"):
        items = sorted(((k, v) for k, v in rk["contrib"].items() if v > 0), key=lambda kv: -kv[1])[:3]
        return [(k, f"기여도 {v:+.2f}") for k, v in items]
    items = sorted((row.get("signals") or {}).items(), key=lambda kv: -kv[1])[:3]
    return [(k, f"{v:.2f}(0~1)") for k, v in items if v > 0]


def _orders(rows: list[dict], code: str) -> tuple[int, int] | None:
    from axagent.analysis import risk as rk

    days = sorted(d for r in rows if str(r.get("customer_code")) == code and (d := rk.to_day(r.get("order_date"))))
    if not days:
        return None
    last = rk.month(days[-1])
    l3 = set(rk.months_range(rk.shift(last, -2), 3))
    p3 = set(rk.months_range(rk.shift(last, -5), 3))
    return sum(1 for d in days if rk.month(d) in l3), sum(1 for d in days if rk.month(d) in p3)


def facts(store: Any, run_id: str, code: str, ref: Any) -> dict[str, Any]:
    from axagent.analysis import risk as rk
    from axagent.cases.tool import find_group

    row = next((r for r in store.get(run_id, "blindspots") or [] if r["code"] == code), None)
    ctype = (row or {}).get("customer_type") or next((c.get("customer_type") for c in store.get(run_id, "table:customers") or []
                                                      if str(c.get("customer_code")) == code), "")
    orders = _orders(store.get(run_id, "train:orders") or store.get(run_id, "table:orders") or [], code)
    sv = rk.survey_features(store.get(run_id, "train:responses") or [], [code], None).get(code) or {}
    voices = []
    for x in store.get(run_id, "cause_codes") or []:
        if str(x.get("customer_code")) != code or x.get("status") != "확인됨":
            continue
        for h in x.get("codes") or []:
            if h.get("quote_ok") and h.get("quote") and h["quote"] not in voices:
                voices.append(h["quote"])
    causes = sorted({h["code"] for x in store.get(run_id, "cause_codes") or [] if str(x.get("customer_code")) == code
                     for h in x.get("codes") or [] if h.get("code") and h["code"] != "C99"})
    changes = []
    for k, rows in ((store.get(run_id, "changes") or {}).get("items") or {}).items():
        for r in rows:
            if r.get("code") == code:
                changes.append(k)
    proposals = []
    cases = store.get(run_id, "breakthrough") or {}
    g = find_group(cases, customer_code=code)
    edits = store.get(run_id, "case_edits") or {}
    if g and edits.get(g["gid"]):
        proposals.append({"text": edits[g["gid"]]["edited"], "source": f"우리 방식(고친 추천, {edits[g['gid']]['by']})"})
    for c in store.get(run_id, "rx_cards") or []:
        if c.get("target") == code:
            for a in c.get("actions") or []:
                if a.get("status") == "선택" and a.get("line"):
                    proposals.append({"text": a["line"], "source": f"우리 처방 {a.get('action_id', '')} {a.get('name', '')}",
                                      "basis": drop_evidence_ids(str(c.get("reason") or ""))})
    if g:
        m = (cases.get("market") or {}).get(g["gid"]) or {}
        if m.get("status") == "있음" and not (m.get("line") or {}).get("hidden"):
            ev = [e for e in m.get("evidence") or [] if e.get("source_id") in (m["line"].get("source_ids") or [])] \
                or list(m.get("evidence") or [])
            # 20부: 출처 ID 대신 근거 건수. 검토 모델에는 근거 줄(회사 · 한 일 · 결과)을 함께 넘겨 뒷받침되는지 보게 한다
            proposals.append({"text": m["line"]["text"], "source": f"돌파구 시장 사례(근거 {len(ev)}건)",
                              "basis": " / ".join(e.get("text", "") for e in ev)})
        i = (cases.get("internal") or {}).get(g["gid"]) or {}
        if (i.get("line") or {}).get("text"):
            proposals.append({"text": i["line"]["text"], "source": "회사 안 사례(함께 나타난 변화)"})
    avoid = []
    for b in ref.banned:
        if b.kind == "과장" or b.kind == "유도" or (b.kind == "할인 약속" and set(causes) & PRICE_CAUSES):
            if b.alternative and '삭제' not in b.alternative and b.alternative not in [a["instead"] for a in avoid]:
                avoid.append({"kind": b.kind, "instead": b.alternative, "avoid": b.example or ""})
    extra = {}
    from axagent.cases import knowhow as khm

    if khm.is_on(ref.th):                          # 36부: 같은 원인을 겪고 스스로 회복한 고객의 방법(코드가 쓴 줄, 이름과 코드 없음)
        evs = khm.by_cause(khm.cases_for(store, run_id), ref.th)
        extra["knowhow"] = [khm.line(e) for c in causes for e in evs.get(c, [])
                            if e["group_kind"] == "업종" or e["group"] == ctype][:2]
    return {**extra, "code": code, "customer_type": ctype, "row": row, "signals": top_signals(row),
            "metric_change": (row or {}).get("metric_change"), "orders": orders, "survey": sv, "voices": voices[:2],
            "causes": causes, "cause_names": [next((c.name for c in ref.cause_codes if c.code_id == x), x) for x in causes],
            "changes": changes, "proposals": proposals[:2], "avoid": avoid[:4], "group": g["key"] if g else ""}


def fact_lines(f: dict) -> list[str]:
    out = [f"고객 유형: {f['customer_type']}"]
    if f["cause_names"]:
        out.append("원인 코드: " + ", ".join(f["cause_names"]))
    if f["metric_change"] is not None:
        out.append(f"매출 지표 변화: {_pct(f['metric_change'])}")
    if f["orders"]:
        out.append(f"주문 수: 최근 3개월 {f['orders'][0]}건, 그 앞 3개월 {f['orders'][1]}건")
    if f["survey"].get("만족도 수준") is not None:
        out.append(f"설문 만족도: {f['survey']['만족도 수준'] * 100:.0f}점(100점 기준)")
    for name, v in f["signals"]:
        out.append(f"위험 신호: {name} {v}")
    return out


def build(store: Any, run_id: str, code: str, *, llm: Any, ref: Any, masker: Any = None) -> dict[str, Any]:
    """브리핑 한 장의 내용. 가상 모델이면 질문은 '가상 모드', 제안 검토도 '가상 모드'."""
    from axagent.boundary.guard import Guard

    f = facts(store, run_id, code, ref)
    guard = Guard(ref.banned)
    real = bool(getattr(llm, "can_web_search", False))
    out = {**{k: v for k, v in f.items() if k != "row"}, "made_at": time.strftime("%Y-%m-%d %H:%M"), "real": real,
           "questions": [], "question_state": [], "proposal_state": [], "review_reasons": []}
    if not real:
        out["questions"] = [VIRTUAL] * 3
        out["question_state"] = [VIRTUAL] * 3
        out["proposal_state"] = [VIRTUAL if f["proposals"] else NO_EVIDENCE] * max(1, len(f["proposals"]))
        return out
    facts_text = "\n".join(f"- {x}" for x in fact_lines(f))
    q_facts = [f"고객 유형: {f['customer_type']}", "원인 후보: " + (", ".join(f["cause_names"]) or "미확인")]
    if f["metric_change"] is not None:
        q_facts.append("매출 흐름: " + ("줄어듦" if f["metric_change"] < -0.05 else "비슷함" if f["metric_change"] < 0.05 else "늘어남"))
    q_facts += [f"고객이 한 말: {v}" for v in f["voices"]]
    q_text = "\n".join(f"- {x}" for x in q_facts)
    if masker is not None:
        facts_text, q_text = masker.mask_text(facts_text), masker.mask_text(q_text)
    q = llm.structured(BriefQuestions, system=Q_SYS, user="사실\n" + q_text, task="brief", run_id=run_id)
    qs = [drop_evidence_ids(x.strip()) for x in q.questions[:3]]
    props = [p["text"] for p in f["proposals"]]
    review_model = llm.resolve("review")[0] if hasattr(llm, "resolve") else None
    chk = llm.structured(BriefCheck, system=CHECK_SYS, task="brief_review", run_id=run_id, use_cache=False, model=review_model,
                         user="질문\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(qs, 1)) + "\n\n제안과 근거\n"
                              + "\n".join(f"{i}. {p['text']} (근거: {p['source']}" + (f" · {p['basis']}" if p.get("basis") else "")
                                          + ")" for i, p in enumerate(f["proposals"], 1))
                              + "\n\n사실 목록\n" + facts_text)
    allowed = set(re.findall(r"\d+", "\n".join(fact_lines(f))))
    for i, x in enumerate(qs):
        ok = (chk.question_ok[i] if i < len(chk.question_ok) else False) and not guard.check(x)
        ok = ok and all(n in allowed for n in re.findall(r"\d+", x))          # 숫자는 코드 값만
        out["questions"].append(x if ok else "")
        out["question_state"].append("통과" if ok else REJECTED)
        if not ok:
            out.setdefault("rejected", []).append({"kind": "질문", "no": i + 1, "text": x})
    for i, p in enumerate(props):
        ok = (chk.proposal_ok[i] if i < len(chk.proposal_ok) else False) and not guard.check(p)
        out["proposal_state"].append("통과" if ok else REJECTED)
        if not ok:
            out.setdefault("rejected", []).append({"kind": "제안", "no": i + 1, "text": p})
            out["proposals"][i] = {**out["proposals"][i], "text": ""}
    if not props:
        out["proposal_state"] = [NO_EVIDENCE]
    out["review_reasons"] = chk.reasons
    return out


# --------------------------------------------------------------------------- 그리기


def sections(b: dict, name: str) -> list[tuple[str, list[str]]]:
    """한 장의 본문(화면과 PDF가 같음). 내부 점수, 코드, 검토에서 뺀 항목은 넣지 않는다(19부)."""
    sig = [PLAIN_SIGNAL.get(k, k) for k, _ in b["signals"]] or ["눈에 띄는 위험 신호 없음"]
    recent = [f"매출 지표 변화 {_pct(b['metric_change'])}"]
    if b["orders"]:
        recent.append(f"주문 수 최근 3개월 {b['orders'][0]}건 · 그 앞 3개월 {b['orders'][1]}건")
    if b["survey"].get("만족도 수준") is not None:
        recent.append(f"설문 만족도 {b['survey']['만족도 수준'] * 100:.0f}점"
                      + (f"(지난 회차보다 {b['survey']['만족도 변화'] * 100:+.0f}점)" if b["survey"].get("만족도 변화") is not None else ""))
    if b.get("season"):                          # 25부 C: 섹터를 켠 실행에서 8주 안 성수기가 있을 때만(코드가 넣음)
        recent.append(b["season"])
    if b["changes"]:
        from axagent.track.changes import LABELS

        recent.append("지난번과 달라진 점: " + ", ".join(LABELS.get(k, k) for k in b["changes"]))
    if b["questions"] and b["questions"][0] == VIRTUAL:
        qs = ["(가상 모드: 질문은 실제 모델일 때만 씀)"]
    else:
        qs = [plain(x) for x, st in zip(b["questions"], b["question_state"]) if x and st != REJECTED] \
            or ["(검토를 통과한 질문 없음)" if b["questions"] else "(없음)"]
    props = [f"{plain(p['text'])} — {plain(p['source'])}" for p, st in zip(b["proposals"], b["proposal_state"])
             if p.get("text") and st != REJECTED]
    if not props:
        props = [f"({NO_EVIDENCE})" if (not b["proposal_state"] or REJECTED in b["proposal_state"]
                                        or b["proposal_state"][0] == NO_EVIDENCE) else f"({b['proposal_state'][0]})"]
    if not b["real"] and b["proposals"]:
        props = [x + " [가상 모드: 검토하지 않음]" for x in props]
    kh = [("같은 원인을 겪고 스스로 회복한 고객", b["knowhow"])] if b.get("knowhow") else []   # 36부: 스위치가 켜졌을 때만
    return [("왜 지금 이 거래처인가", sig), ("최근 변화", recent), ("고객의 말", [f"“{v}”" for v in b["voices"]] or ["확인된 인용 없음"]),
            ("물어볼 질문", qs), ("제안", props), *kh,
            (AVOID_TITLE, [f"피할 말 '{x}' · 대신 쓸 말 '{y}'" for x, y in avoid_rows(b)] or ["—"])]


AVOID_TITLE = "피할 표현"


def avoid_rows(b: dict) -> list[tuple[str, str]]:
    """21부: (피할 말, 대신 쓸 말). 예전에 만든 브리핑은 피할 말이 없어 금지 표현 표의 '피할 말 예시'로 찾는다."""
    rows = []
    ref = None
    for a in b.get("avoid") or []:
        bad = a.get("avoid") or ""
        if not bad:
            if ref is None:
                from axagent.refdata import load_refdata

                ref = load_refdata()
            bad = next((x.example for x in ref.banned if x.kind == a.get("kind") and x.alternative == a.get("instead")
                        and x.example), "")
        rows.append((bad or a.get("kind") or "", a.get("instead") or ""))
    return rows


def signal_detail(b: dict) -> list[str]:
    """화면 펼친 곳: 신호 이름과 점수(내부 지표)."""
    return [f"{PLAIN_SIGNAL.get(k, k)} — {k} {v}" for k, v in b["signals"]]


def review_dropped(b: dict) -> list[str]:
    """화면 펼친 곳: 검토에서 뺀 질문과 제안(글이 남아 있으면 글, 없으면 칸 이름)과 사유. PDF에는 넣지 않는다."""
    if not b.get("real"):
        return []
    out = []
    for i, st in enumerate(b.get("question_state") or [], start=1):
        if st == REJECTED:
            txt = next((r["text"] for r in b.get("rejected") or [] if r.get("kind") == "질문" and r.get("no") == i), "")
            out.append(f"질문 {i}" + (f": {plain(txt)}" if txt else ""))
    for i, (p, st) in enumerate(zip(b.get("proposals") or [], b.get("proposal_state") or []), start=1):
        if st == REJECTED:
            txt = next((r["text"] for r in b.get("rejected") or [] if r.get("kind") == "제안" and r.get("no") == i), "")
            out.append(f"제안 {i}: " + plain(txt or p.get("source") or ""))
    return out


def review_reasons(b: dict) -> list[str]:
    return [plain(r) for r in b.get("review_reasons") or [] if str(r).strip()]


def header_line(b: dict) -> str:
    group = plain(b.get("group") or "") or "—"
    return f"{b['customer_type']} · 원인 {', '.join(b['cause_names']) or '미확인'} · 묶음 {group} · {b['made_at']}"


def _avoid_table(b: dict) -> str:
    rows = avoid_rows(b)
    if not rows:
        return "<ul style='margin:0 0 4px 18px'><li>—</li></ul>"
    cell = "style='border:1px solid #ddd;padding:3px 8px;text-align:left'"
    return (f"<table style='border-collapse:collapse;margin:2px 0 6px'><tr><th {cell}>피할 말</th><th {cell}>대신 쓸 말</th></tr>"
            + "".join(f"<tr><td {cell}>{html.escape(x)}</td><td {cell}>{html.escape(y)}</td></tr>" for x, y in rows)
            + "</table>")


def to_html(b: dict, name: str) -> str:
    body = "".join(f"<h3 style='margin:10px 0 4px;font-size:13pt'>{html.escape(t)}</h3>"
                   + (_avoid_table(b) if t == AVOID_TITLE else "<ul style='margin:0 0 4px 18px'>"
                      + "".join(f"<li>{html.escape(x)}</li>" for x in xs) + "</ul>") for t, xs in sections(b, name))
    return (f"<div class='brief' style='width:180mm;font-size:10.5pt;line-height:1.45'>"
            f"<h2 style='margin:0;font-size:16pt'>방문 브리핑 · {html.escape(name)}</h2>"
            f"<div style='color:#666'>{html.escape(header_line(b))}</div>{body}"
            "<div style='color:#888;font-size:8.5pt;margin-top:6px'>숫자는 코드가 계산한 값. 질문과 제안은 검토 모델과 금지 표현 검사를 거침."
            "</div></div>")


FONT_CANDIDATES = ("/System/Library/Fonts/AppleSDGothicNeo.ttc", "/Library/Fonts/NanumGothic.ttf",
                   "/usr/share/fonts/truetype/nanum/NanumGothic.ttf", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                   "C:/Windows/Fonts/malgun.ttf")


def korean_font(size: int):
    from PIL import ImageFont

    for p in FONT_CANDIDATES:
        if Path(p).exists():
            try:
                f = ImageFont.truetype(p, size)
                if f.getbbox("한")[2] > 0:
                    return f
            except OSError:
                continue
    return None


def _wrap(draw, text: str, font, width: int) -> list[str]:
    lines, cur = [], ""
    for ch in text:
        if draw.textlength(cur + ch, font=font) > width and cur:
            lines.append(cur)
            cur = ch.lstrip()
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def to_pdf(b: dict, name: str, path: Path) -> Path:
    """A4 한 쪽(150dpi). 넘치면 글자를 줄여 다시 그린다(한 쪽을 넘기지 않음). 한글 글꼴이 없으면 RuntimeError."""
    from PIL import Image, ImageDraw

    W, H, M = 1240, 1754, 90
    for size in (26, 24, 22, 20, 18, 16):
        font, big, small = korean_font(size), korean_font(size + 12), korean_font(size - 6)
        if font is None:
            raise RuntimeError("한글 글꼴을 찾지 못함: 인쇄 화면(HTML)을 쓰세요")
        img = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(img)
        y = M
        d.text((M, y), f"방문 브리핑 · {name}", font=big, fill="black")
        y += size + 22
        sub = header_line(b)
        for line in _wrap(d, sub, small, W - 2 * M):
            d.text((M, y), line, font=small, fill="#555555")
            y += size
        y += 10
        for title, xs in sections(b, name):
            d.text((M, y), title, font=font, fill="#0f766e")
            y += int(size * 1.5)
            if title == AVOID_TITLE and avoid_rows(b):          # 21부: 피할 말과 대신 쓸 말 두 칸
                half = (W - 2 * M) // 2
                d.text((M + 10, y), "피할 말", font=small, fill="#555555")
                d.text((M + 10 + half, y), "대신 쓸 말", font=small, fill="#555555")
                y += int(size * 1.2)
                for bad, good in avoid_rows(b):
                    la, lb = _wrap(d, bad, font, half - 30), _wrap(d, good, font, half - 30)
                    for i in range(max(len(la), len(lb))):
                        if i < len(la):
                            d.text((M + 10, y), la[i], font=font, fill="black")
                        if i < len(lb):
                            d.text((M + 10 + half, y), lb[i], font=font, fill="black")
                        y += int(size * 1.35)
                y += 8
                continue
            for x in xs:
                for i, line in enumerate(_wrap(d, x, font, W - 2 * M - 30)):
                    d.text((M + (10 if i == 0 else 30), y), ("· " if i == 0 else "") + line, font=font, fill="black")
                    y += int(size * 1.35)
            y += 8
        d.text((M, H - M), "숫자는 코드가 계산한 값. 질문과 제안은 검토 모델과 금지 표현 검사를 거침.", font=small, fill="#888888")
        if y < H - M - size:
            path.parent.mkdir(parents=True, exist_ok=True)
            img.save(path, "PDF", resolution=150.0)
            return path
    raise RuntimeError("A4 한 쪽에 들어가지 않음")


# --------------------------------------------------------------------------- 저장과 내려받기


def get_or_build(store: Any, run_id: str, code: str, *, llm: Any, ref: Any, masker: Any = None, refresh: bool = False) -> dict:
    """만든 브리핑은 산출물 'briefs'에 둔다(같은 실행에서 다시 열면 다시 부르지 않음, '다시 만들기'만 새로)."""
    cur = store.get(run_id, "briefs") or {}
    if code in cur and not refresh:
        return cur[code]
    b = build(store, run_id, code, llm=llm, ref=ref, masker=masker)
    from axagent.sectors import enabled

    if enabled(store.get_run(run_id)["config"]):
        from axagent.sectors.season import brief_line

        line = brief_line(store, run_id, code)
        if line:
            b["season"] = line
    cur[code] = b
    store.put(run_id, "briefs", cur, step="brief")
    return b


def pdf_bytes(b: dict, name: str) -> bytes:
    import tempfile

    p = Path(tempfile.mkdtemp()) / "brief.pdf"
    to_pdf(b, name, p)
    return p.read_bytes()


def owners(store: Any, run_id: str) -> dict[str, list[str]]:
    """승인 ② 처방의 담당자별 거래처(개인 고객 묶음은 뺌)."""
    out: dict[str, list[str]] = {}
    for p in store.get(run_id, "prescriptions") or []:
        if p.get("kind") == "거래처" and p.get("target") and not p.get("dropped"):
            out.setdefault(p.get("owner") or "담당 미정", [])
            if p["target"] not in out[p.get("owner") or "담당 미정"]:
                out[p.get("owner") or "담당 미정"].append(p["target"])
    return out


def owner_zip(store: Any, run_id: str, owner: str, *, llm: Any, ref: Any, name_of: Any, masker: Any = None) -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for code in owners(store, run_id).get(owner, []):
            b = get_or_build(store, run_id, code, llm=llm, ref=ref, masker=masker)
            z.writestr(f"방문브리핑_{code}.pdf", pdf_bytes(b, name_of(code)))
    return buf.getvalue()
