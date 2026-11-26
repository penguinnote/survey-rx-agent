"""규칙 대체로 끝난 단위만 다시 돌리기 (11/21 3부 D).

    axagent retry-fallbacks <run_id>          # 명령
    회차 진행판 맨 위 '규칙 대체 단위 다시 돌리기' 버튼

지금 다시 돌리는 단위는 처방 카드다(모델 호출이 실패해 카드 글 없이 코드가 쓴 숫자와 근거만 남긴 카드). 같은 규칙을 지킨다.
- 잠금: 실행 잠금을 잡고 돈다. 작업자나 다른 화면이 진행 중이면 RunLocked.
- 승인 기록: 카드를 읽고 결정하는 승인 ②(액션플랜)가 이미 결정됐으면 다시 쓰지 않는다(승인한 내용이 바뀌므로).
  승인 기록은 건드리지 않는다.
- 비용 검사: 같은 LLM 계층(Context.structured)으로 부른다. 가림, 호출 전 비용 검사, 호출·비용 상한, 호출 기록이 그대로 걸린다.
- 검토: 다시 쓴 카드는 검토 에이전트를 다시 거치지 않으므로 검토 상태를 '확인 필요(다시 쓴 카드, 검토 전)'로 둔다.
오케스트레이터, 처방 고르기, 열 매핑의 규칙 대체는 뒤 단계 결과가 모두 바뀌어 이 방법으로 다시 돌리지 않는다.
그 단계 승인 카드를 반려하면 그 단계부터 다시 돈다(다른 단위 결과도 함께 바뀜).
"""

from __future__ import annotations

import time
from typing import Any

RECHECK = "확인 필요(규칙 대체 뒤 다시 쓴 카드, 검토 전)"


class RetryRefused(RuntimeError):
    """다시 돌릴 수 없는 상태(승인 ② 뒤, 진행 중 등)."""


def fallback_units(store: Any, run_id: str) -> dict[str, Any]:
    """다시 돌릴 수 있는 단위와 이 방법으로 다시 돌리지 않는 규칙 대체."""
    from axagent.decide.card import FALLBACK_STATUS

    cards = [c["target"] for c in store.get(run_id, "rx_cards") or []
             if (c.get("style") or {}).get("status") == FALLBACK_STATUS]
    other = []
    olog = store.get(run_id, "orchestrator_log") or {}
    if olog.get("fallback_batches"):
        other.append(f"오케스트레이터 묶음 {olog['fallback_batches']}개")
    rx = [b for b in (store.get(run_id, "rx_log") or {}).get("batches") or [] if b.get("fallback")]
    if rx:
        other.append(f"처방 고르기 묶음 {len(rx)}개")
    if any("규칙 대체" in str(n) for n in store.get(run_id, "mapping_notes") or []):
        other.append("열 매핑")
    return {"cards": cards, "other": other}


def _decided(store: Any, run_id: str, step: str) -> bool:
    return any(a["step"] == step and a["status"] in ("approved", "rejected") for a in store.approvals(run_id))


def retry_fallbacks(store: Any, llm: Any, run_id: str, *, by: str) -> dict[str, Any]:
    """규칙 대체로 끝난 처방 카드만 다시 쓴다. 돌려준 값: retried, written, still, other, message."""
    from axagent.decide.card import FALLBACK_NOTE, FALLBACK_STATUS, Card, CardBatch, system_prompt, write_cards
    from axagent.decide.prescribe import Target
    from axagent.llm.budget import BudgetExceeded
    from axagent.refdata import load_refdata
    from axagent.state.machine import Context, RunLocked

    if not store.acquire_lock(run_id, "retry-fallbacks"):
        holder = store.lock_holder(run_id) or {}
        raise RunLocked(f"{run_id}는 다른 곳({holder.get('owner', '?')})에서 진행 중입니다. 끝난 뒤 다시 누르세요")
    try:
        run = store.get_run(run_id)
        units = fallback_units(store, run_id)
        if not units["cards"]:
            return {"retried": 0, "written": [], "still": [], "other": units["other"],
                    "message": "다시 돌릴 규칙 대체 카드가 없습니다"}
        if _decided(store, run_id, "actionplan"):
            raise RetryRefused("승인 ②(액션플랜)가 이미 결정돼 카드 글을 다시 쓰지 않습니다. 승인한 내용이 바뀌기 때문입니다")
        if run["status"] == "running":
            raise RetryRefused(f"{run_id}는 진행 중입니다")
        ref = load_refdata(run["config"].get("assets_dir"))
        stored = store.get(run_id, "rx_cards") or []
        cards = [Card.model_validate({k: v for k, v in c.items() if k != "text"}) for c in stored]
        todo = [c for c in cards if c.target in units["cards"]]
        for c in todo:                              # 규칙 대체 표시와 상태를 지우고 새로 쓴다
            c.checks = [x for x in c.checks if not x.startswith(FALLBACK_NOTE)]
            c.style = {}
        by_t = {t["target"]: Target.model_validate(t) for t in store.get(run_id, "rx_targets") or []}
        ctx = Context(run_id, "card", store, llm, run["config"], use_cache=False)
        system = system_prompt(ref, (store.get(run_id, "case_library") or {}).get("style_candidates") or [])
        size = max(1, int(run["config"].get("card_batch_size") or 6))
        stopped = None
        for i in range(0, len(todo), size):
            try:
                write_cards(todo[i:i + size], by_t, ref=ref,
                            ask=lambda text: ctx.structured(CardBatch, system=system, user=text))
            except BudgetExceeded as e:             # 비용 상한: 남은 카드는 규칙 대체 그대로 둔다
                stopped = str(e)
                for c in todo[i:]:
                    if not c.style:
                        c.style = {"status": FALLBACK_STATUS}
                        c.checks.append(f"{FALLBACK_NOTE}: 다시 돌렸지만 비용 상한으로 쓰지 못함")
                break
        written = [c.target for c in todo if (c.style or {}).get("status") != FALLBACK_STATUS]
        still = [c.target for c in todo if c.target not in written]
        reviewed = store.get(run_id, "review_log") is not None
        for c in todo:
            if c.target in written and reviewed:
                c.review = {**(c.review or {}), "status": RECHECK}
        new = {c.target: c.model_dump() | {"text": c.text()} for c in todo}
        log = dict(store.get(run_id, "card_log") or {})
        log.setdefault("retries", []).append({"at": time.time(), "by": by, "targets": [c.target for c in todo],
                                              "written": written, "still": still, "stopped": stopped})
        log["fallback_batches"] = -(-len(still) // size) if still else 0       # 남은 규칙 대체 카드의 묶음 수
        with store.tx():
            store.put(run_id, "rx_cards", [new.get(c["target"], c) for c in stored], step=f"retry:{by}")
            store.put(run_id, "card_log", log, step=f"retry:{by}")
            msg = (f"{by}가 규칙 대체로 끝난 처방 카드 {len(todo)}장을 다시 돌림: 글을 쓴 카드 {len(written)}장, "
                   f"그대로 남은 카드 {len(still)}장" + (f" (비용 상한: {stopped[:80]})" if stopped else ""))
            store.event(run_id, "card", "retried", msg)
        return {"retried": len(todo), "written": written, "still": still, "other": units["other"], "message": msg}
    finally:
        store.release_lock(run_id)
