"""사람 확인 일치율 (11/21, 성과판 카드). AI와 규칙이 낸 제안을 사람이 그대로 받은 비율을 단계별로.

- 매핑: 제안한 열 짝짓기(첫 매핑) 중 사람이 고치지 않고 승인한 열
- 원인 코딩: 사람이 본 무작위 표본 중 코드를 그대로 둔 글
- 지식 추출: 항목 중 포함·제외를 그대로 둔 것
- 설문 문항: AI가 쓴 문항(회사 고정 문항 제외) 중 고치지 않고 승인한 것
- 승인 ②: 결정한 처방 단위 중 안내문을 고치지 않고 승인한 단위(반려나 고친 단위는 일치하지 않음, 11/21 3부 F)
함께: 검토 에이전트가 반려한 카드 수, 사람이 AI 결정을 뒤집은 수(반려한 승인 카드, 승인 ②에서 반려한 처방 단위).
화면에서 결정한 승인만 센다(승인함에서 카드를 연 기록이 있는 것). 화면 없이 자동으로 승인된 실행(시연 DB를 만들 때,
터미널 승인)은 빼고 뺀 실행 수를 적는다. 칸마다 'n건 중 m건', 10건 미만이면 '표본 적음'.
"""

from __future__ import annotations

from typing import Any

SMALL = 10
STAGES = (("map", "매핑을 고치지 않고 승인"), ("cause_coding", "원인 코딩 표본에서 사람이 유지"),
          ("knowledge", "지식 항목 유지"), ("questionnaire", "설문 문항을 고치지 않고 승인"),
          ("actionplan", "처방 단위를 고치지 않고 승인(승인 ②)"))
EMPTY = "화면에서 승인한 기록이 아직 없습니다. 승인함에서 카드를 열어 승인하면 여기에 쌓입니다."


def cell(m: int, n: int) -> dict[str, Any]:
    return {"m": m, "n": n, "rate": (m / n) if n else None, "small": n < SMALL,
            "text": (f"{m / n * 100:.0f}% ({n}건 중 {m}건)" if n else "집계할 건 없음") + (" · 표본 적음" if 0 < n < SMALL else "")}


def screen_decided(store: Any, run_id: str) -> dict[str, dict]:
    """화면(승인함)에서 결정한 승인: 단계 → 승인 기록. 카드를 연 기록(work_times)에 결정 시각이 있는 것."""
    try:
        times = {w["approval_id"]: w for w in store.work_times(run_id) if w.get("decided_at")}
    except Exception:
        times = {}
    out = {}
    for a in store.approvals(run_id):
        if a["status"] in ("approved", "rejected") and a["id"] in times:
            out.setdefault(a["step"], a)
    return out


def _mapping(store: Any, run_id: str) -> tuple[int, int]:
    hist = store.history(run_id, "mapping")
    if not hist:
        return 0, 0
    first = store.get(run_id, "mapping", version=min(h["version"] for h in hist)) or {}
    last = store.get(run_id, "mapping") or {}

    def cols(m: dict) -> dict[tuple[str, str], tuple[str | None, str]]:
        return {(t["source_id"], c["column"]): (t.get("target_table"), c["target"])
                for t in m.get("tables") or [] for c in t.get("columns") or []}

    a, b = cols(first), cols(last)
    return sum(1 for k, v in a.items() if b.get(k) == v), len(a)


def _cause(store: Any, run_id: str) -> tuple[int, int]:
    r = store.get(run_id, "cause_review") or {}
    n = int(r.get("sample") or 0)
    return n - int(r.get("changed_in_sample") or 0), n


def _knowledge(store: Any, run_id: str) -> tuple[int, int]:
    items = store.get(run_id, "knowledge_items") or []
    over = store.get(run_id, "knowledge_overrides") or {}
    changed = sum(1 for it in items if it["id"] in over and over[it["id"]] != it.get("status"))
    return len(items) - changed, len(items)


def _questionnaire(store: Any, run_id: str) -> tuple[int, int]:
    qs = [q for q in store.get(run_id, "questionnaire") or [] if not q.get("fixed")]
    edited = {e.get("qid") for e in store.get(run_id, "questionnaire_edits") or []}
    return sum(1 for q in qs if q["qid"] not in edited), len(qs)


def _actionplan(store: Any, run_id: str) -> tuple[int, int]:
    from axagent.decide.actionplan import APPROVED

    dec = store.get(run_id, "action_decisions") or {}
    edited = {e.get("unit") for e in store.get(run_id, "action_notice_edits") or []}
    return sum(1 for uid, d in dec.items() if d.get("decision") == APPROVED and uid not in edited), len(dec)


COUNTERS = {"map": _mapping, "cause_coding": _cause, "knowledge": _knowledge, "questionnaire": _questionnaire,
            "actionplan": _actionplan}


def agreement(store: Any, run_ids: list[str]) -> dict[str, Any]:
    from axagent.decide.actionplan import REJECTED

    tot = {k: [0, 0] for k, _ in STAGES}
    review_rejected = flipped_cards = flipped_units = 0
    used, skipped = [], []
    for rid in run_ids:
        decided = [a for a in store.approvals(rid) if a["status"] in ("approved", "rejected")]
        screen = screen_decided(store, rid)
        if not screen:
            if decided:
                skipped.append(rid)
            continue
        used.append(rid)
        for step, _ in STAGES:
            a = screen.get(step)
            if a and a["status"] == "approved":
                m, n = COUNTERS[step](store, rid)
                tot[step][0] += m
                tot[step][1] += n
        flipped_cards += sum(1 for a in screen.values() if a["status"] == "rejected")
        if "actionplan" in screen:
            flipped_units += sum(1 for d in (store.get(rid, "action_decisions") or {}).values()
                                 if d.get("decision") == REJECTED)
        st = (store.get(rid, "review_log") or {}).get("status") or {}
        review_rejected += int(st.get("반려 후 수정해 통과", 0)) + int(st.get("확인 필요", 0))
    return {"stages": [{"step": k, "label": label, **cell(*tot[k])} for k, label in STAGES],
            "review_rejected": review_rejected, "flipped": flipped_cards + flipped_units,
            "flipped_cards": flipped_cards, "flipped_units": flipped_units,
            "runs": used, "skipped": skipped}
