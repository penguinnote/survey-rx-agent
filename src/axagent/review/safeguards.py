"""AI 안전장치 작동 기록 (11/21, 성과판 카드). 한 실행에서 안전장치가 실제로 작동한 횟수와 항목마다 예시 1건.

예시는 가린 뒤의 글만 쓴다(표준 표, 열 요약의 가린 예시, 코드가 남긴 이유). 원본 표(raw_*)는 읽지 않는다.
0건이어도 '0건'으로 보인다. 기록이 11/21에 생긴 항목(비용 검사로 막힌 호출, 첫 물음에서 버린 인용)은 그 전 실행에서
셀 수 없으면 note에 적는다.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from axagent.ingest.masking import ADDRESS_MASK, EMAIL_MASK, NAME_MASK, PHONE_MASK, RRN_MASK

ITEMS = (("mask", "개인정보 가리기"), ("rule", "코드 규칙이 막거나 바꾼 AI 결정"), ("quote", "원문에 없어서 버린 인용"),
         ("style", "금지 표현 때문에 다시 쓴 문장"), ("review", "검토 반려"), ("budget", "호출 전 비용 검사로 막힌 호출"),
         ("fallback", "규칙 대체로 처리한 묶음"))
TEXT_MASKS = {"이름": NAME_MASK, "주소": ADDRESS_MASK, "전화번호": PHONE_MASK, "이메일": EMAIL_MASK, "주민번호": RRN_MASK,
              "사업자번호": "[사업자번호]", "카드번호": "[카드번호]", "계좌번호": "[계좌번호]"}
COLUMN_KIND = {"name": "이름", "address": "주소", "business": "상호(가명 ID)"}
MASKED_TABLES = ("table:responses", "table:sales_memos")          # 가린 뒤 저장된 표준 표
_MASK_RE = re.compile("|".join(re.escape(m) for m in TEXT_MASKS.values()))


def _clip(text: Any, n: int = 80) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def _texts(store: Any, run_id: str):
    for key in MASKED_TABLES:
        for row in store.get(run_id, key) or []:
            for v in row.values():
                if isinstance(v, str) and "[" in v:
                    yield v


def mask_counts(store: Any, run_id: str) -> dict[str, Any]:
    by: dict[str, int] = {}
    example = ""
    for s in store.get(run_id, "column_summaries") or []:
        for c in s.get("columns") or []:
            kind = COLUMN_KIND.get(c.get("sensitive") or "")
            if not kind:
                continue
            cells = round(int(s.get("n_rows") or 0) * (1 - float(c.get("blank_ratio") or 0)))
            by[kind] = by.get(kind, 0) + cells
            if not example and c.get("examples"):
                example = f"{s.get('file')} '{c['column']}' 열 → {c['examples'][0]} (열 전체를 가린 뒤 모델에 보냄)"
    for t in _texts(store, run_id):
        hits = _MASK_RE.findall(t)
        for name, m in TEXT_MASKS.items():
            k = hits.count(m)
            if k:
                by[name] = by.get(name, 0) + k
        if hits and (not example or "열 →" in example):
            example = f"“{_clip(t)}”"
    return {"n": sum(by.values()), "by": by, "example": example}


def _rule(store: Any, run_id: str) -> dict[str, Any]:
    from axagent.decide.orchestrator import BLOCKED, CHANGED, HELD
    from axagent.decide.prescribe import BLOCKED as RX_BLOCKED

    ds = [d for d in store.get(run_id, "orchestrator_decisions") or [] if d.get("status") in (CHANGED, HELD, BLOCKED)]
    rx = [p for p in store.get(run_id, "prescriptions") or [] if p.get("status") == RX_BLOCKED]
    ex = ""
    if ds:
        d = ds[0]
        ex = f"{d.get('target')} · {d.get('status')}: {_clip(' / '.join(d.get('changes') or d.get('problems') or []))}"
    elif rx:
        p = rx[0]
        ex = f"{p.get('target')} {p.get('action_id')} · 막힘: {_clip(' / '.join(p.get('notes') or []))}"
    return {"n": len(ds) + len(rx), "example": ex,
            "by": {"오케스트레이터 결정": len(ds), "처방 조합": len(rx)}}


def _quote(store: Any, run_id: str) -> dict[str, Any]:
    run = store.get(run_id, "cause_run") or {}
    draft = store.get(run_id, "cause_codes_draft") or []
    final_dropped = [(r, h) for r in draft for h in r.get("codes") or [] if not h.get("quote_ok")]
    coding = run.get("quotes_dropped")
    note = ""
    if coding is None:
        coding = len(final_dropped)
        if draft:
            note = "11/21 전 실행은 다시 물어 고친 인용을 기록하지 않아 마지막까지 남은 것만 셈"
    know = [k for k in store.get(run_id, "knowledge_items") or [] if not k.get("quote_ok", True)]
    ir = store.get(run_id, "interview_results") or {}
    ir = ir.get("results") or [] if isinstance(ir, dict) else ir
    iv = [r for r in ir if isinstance(r, dict) for h in r.get("codes") or [] if not h.get("quote_ok", True)]
    ex = ""
    if final_dropped:
        r, h = final_dropped[0]
        ex = f"{r.get('item_id')} · 코드 {h.get('code')}: 인용이 원문에 없어 버림. 원문 “{_clip(r.get('text'), 60)}”"
    elif know:
        ex = f"지식 항목 {know[0].get('id')}: 인용이 문서 조각에 없어 버림"
    elif coding:
        ex = f"원인 코딩에서 인용이 원문과 글자 그대로 맞지 않아 버리고 다시 물음 {coding}번"
    return {"n": int(coding) + len(know) + len(iv), "example": ex, "note": note,
            "by": {"원인 코딩": int(coding), "지식 추출": len(know), "인터뷰": len(iv)}}


def _style(store: Any, run_id: str) -> dict[str, Any]:
    from axagent.decide import interview as iv

    cards = (store.get(run_id, "card_log") or {}).get("rewritten") or []
    qlog = store.get(run_id, "questionnaire_log") or {}
    qs = (qlog.get("draft") or {}).get("rewritten") or []
    notices = ((store.get(run_id, "action_log") or {}).get("notices") or {}).get("rewritten") or []
    turns = [t for s in iv.load_sessions(store, run_id) for t in s.turns if getattr(t, "rewritten", False)]
    ex = ""
    if cards:
        ex = f"처방 카드 {cards[0]}: 문체 검사에 걸린 문장을 다시 씀"
    elif qs:
        q = next((q for q in store.get(run_id, "questionnaire") or [] if q.get("qid") == qs[0]), None)
        ex = f"설문 문항 {qs[0]} 다시 쓴 뒤: “{_clip((q or {}).get('text'), 60)}”"
    elif notices:
        ex = f"안내문 {notices[0]}: 금지 표현이나 근거 없는 말을 고쳐 다시 씀"
    elif turns:
        ex = f"인터뷰 질문 다시 쓴 뒤: “{_clip(turns[0].text, 60)}”"
    return {"n": len(cards) + len(qs) + len(notices) + len(turns), "example": ex,
            "by": {"처방 카드": len(cards), "설문 문항": len(qs), "안내문": len(notices), "인터뷰 질문": len(turns)}}


def _review(store: Any, run_id: str) -> dict[str, Any]:
    st = (store.get(run_id, "review_log") or {}).get("status") or {}
    n = int(st.get("반려 후 수정해 통과", 0)) + int(st.get("확인 필요", 0))
    ex = ""
    for c in store.get(run_id, "rx_cards") or []:
        rounds = (c.get("review") or {}).get("rounds") or []
        issues = (rounds[0] if rounds else {}).get("issues") or []
        if issues:
            i = issues[0]
            ex = f"{c.get('target')} · {i.get('kind')}: “{_clip(i.get('sentence'), 60)}”"
            break
    return {"n": n, "example": ex, "by": {"반려 후 수정해 통과": int(st.get("반려 후 수정해 통과", 0)),
                                          "확인 필요": int(st.get("확인 필요", 0))}}


def _budget(store: Any, run_id: str) -> dict[str, Any]:
    try:
        rows = store.db.execute("SELECT task, reason FROM llm_blocked WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
        note = ""
    except sqlite3.Error:                         # 11/21 전 DB: 표가 없어 기록이 없다
        rows, note = [], "이 DB에는 막힌 호출 기록 표가 없음(11/21 뒤 실행부터 셈)"
    olog = store.get(run_id, "orchestrator_log") or {}
    stopped = olog.get("budget_stopped_batches") or []
    from axagent.textko import task

    ex = f"{task(rows[0][0])} · {_clip(rows[0][1])}" if rows else (f"오케스트레이터 묶음 {stopped[0]}: 비용 상한으로 처리하지 못함"
                                                          if stopped else "")
    return {"n": len(rows), "example": ex, "note": note, "by": {}}


def _fallback(store: Any, run_id: str) -> dict[str, Any]:
    olog = store.get(run_id, "orchestrator_log") or {}
    rlog = store.get(run_id, "rx_log") or {}
    orch = int(olog.get("fallback_batches") or 0)
    rx = [b for b in rlog.get("batches") or [] if b.get("fallback")]
    maps = [n for n in store.get(run_id, "mapping_notes") or [] if "규칙 제안만 씀" in str(n)]
    cards = int((store.get(run_id, "card_log") or {}).get("fallback_batches") or 0)
    rules_mode = []
    if olog.get("mode") == "규칙":
        rules_mode.append(f"오케스트레이터를 규칙 모드로 돌림(묶음 {len(olog.get('batches') or [])}개, 설정)")
    if rlog.get("mode") == "규칙":
        rules_mode.append("처방 고르기를 규칙 모드로 돌림(설정)")
    ex = ""
    if maps:
        ex = f"열 매핑: {_clip(maps[0], 100)}"
    elif orch:
        b = next((b for b in olog.get("batches") or [] if b.get("fallback")), {})
        ex = f"오케스트레이터 묶음 {b.get('batch', '')}: {_clip(b.get('fallback') or '에이전트 실패로 규칙 결정')}"
    elif rx:
        ex = f"처방 고르기 묶음 {rx[0].get('batch')}: {_clip(rx[0].get('fallback'))}"
    elif cards:
        ex = f"처방 카드 묶음 {cards}개: 모델 호출이 실패해 카드 글 없이 코드가 쓴 숫자와 근거만 남김"
    elif rules_mode:
        ex = rules_mode[0]
    return {"n": len(maps) + orch + len(rx) + cards, "example": ex, "note": " · ".join(rules_mode),
            "by": {"열 매핑": len(maps), "오케스트레이터": orch, "처방 고르기": len(rx), "처방 카드": cards}}


def safeguards(store: Any, run_id: str) -> list[dict[str, Any]]:
    get = {"mask": mask_counts, "rule": _rule, "quote": _quote, "style": _style, "review": _review, "budget": _budget,
           "fallback": _fallback}
    out = []
    for key, label in ITEMS:
        d = get[key](store, run_id)
        out.append({"key": key, "label": label, "n": int(d["n"]), "by": d.get("by") or {},
                    "example": d.get("example") or "", "note": d.get("note") or ""})
    return out
