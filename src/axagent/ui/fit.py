"""화면마다 맞는 실행 (11/21 3부 B). 고른 실행에 그 화면 자료가 없거나 모자라면 맨 위에 안내와 바꾸기 버튼을 띄운다.
몰래 자동으로 바꾸지 않는다. 더 맞는 실행이 DB에 없으면 안내하지 않는다.

수준: 0 자료 없음, 1 자료는 있으나 모자람, 2 맞음. 더 높은 수준의 실행이 있을 때만 안내한다.
- 홈: 처방(처방 카드나 액션플랜)이 있는 실행
- 사업 효과, 기대와 실제: 시간을 앞당긴 실행(가상 결과가 있는). 액션플랜만 있으면 모자람
- 성과판: 평가가 있고 숨은 문제 정답 3곳 이상, 평가 대상 10곳 이상인 실행
- 인터뷰, 근거 따라가기: 오케스트레이터 결정이 있는 실행 · 현장 응답: 승인 ①이 끝난 실행 · 고객 상세: 표준 테이블
- 돌파구(11/22 16부): 사례 조사 결과에 조사한 원인 묶음이 있는 실행. 한 줄이 보이는 원인이 있으면 더 맞음. 하락 거래처가 없거나
  조사 전이면 모자람
"""

from __future__ import annotations

from typing import Any, Callable

MIN_POS, MIN_POOL = 3, 10


def _board(store: Any, rid: str) -> tuple[int, str, float]:
    rep = store.get(rid, "eval_report") or {}
    sel = rep.get("selection") or {}
    if not sel:
        return 0, "평가 전", 0
    pos, pool = int(sel.get("positives_n") or 0), int(sel.get("pool") or 0)
    why = f"숨은 문제 정답 {pos}곳 · 평가 대상 {pool}곳"
    return (2 if pos >= MIN_POS and pool >= MIN_POOL else 1), why, pos * 1000 + pool


def _impact(store: Any, rid: str) -> tuple[int, str, float]:
    if not store.get(rid, "data_profiles"):
        return 0, "데이터 판정 전", 0
    if store.get(rid, "time_forward"):
        return 2, "시간을 앞당긴 실행(가상 결과 있음)", 0
    return (1, "시간을 앞당기기 전(실행 뒤 숫자 없음)", 0) if store.get(rid, "action_plan") else \
        (1, "액션플랜 확정 전", 0)


def _results(store: Any, rid: str) -> tuple[int, str, float]:
    if not store.get(rid, "action_plan"):
        return 0, "액션플랜 확정 전", 0
    return (2, "시간을 앞당긴 실행(가상 결과 있음)", 0) if store.get(rid, "time_forward") else \
        (1, "시간을 앞당기기 전(다음 회차 결과 없음)", 0)


def _home(store: Any, rid: str) -> tuple[int, str, float]:
    if not store.get(rid, "data_profiles"):
        return 0, "데이터 판정 전", 0
    return (2, "처방이 있음", 0) if (store.get(rid, "rx_cards") or store.get(rid, "action_plan")) else \
        (1, "처방 전", 0)


def _breakthrough(store: Any, rid: str) -> tuple[int, str, float]:
    bt = store.get(rid, "breakthrough") or {}
    if not bt or "groups" not in bt:
        return 0, "사례 조사 전", 0
    inv = [g for g in bt.get("groups") or [] if g.get("investigate")]
    if not inv:
        return 1, "지금 하락 중인 거래처 없음" if not bt.get("declining") else "조사할 원인 묶음 없음", 0
    shown = sum(1 for m in (bt.get("market") or {}).values() if m.get("status") == "있음" and not (m.get("line") or {}).get("hidden"))
    return 2, f"조사한 원인 {len(inv)}개, 한 줄이 보이는 원인 {shown}개", shown * 100 + len(inv)


def _key(key: str, why_no: str, why_ok: str) -> Callable[[Any, str], tuple[int, str, float]]:
    return lambda store, rid: (2, why_ok, 0) if store.get(rid, key) else (0, why_no, 0)


SCREENS: dict[str, Callable[[Any, str], tuple[int, str, float]]] = {
    "home": _home, "impact": _impact, "results": _results, "board": _board, "breakthrough": _breakthrough,
    "interview": _key("orchestrator_decisions", "오케스트레이터 결정 전", "오케스트레이터 결정이 있음"),
    "evidence": _key("orchestrator_decisions", "오케스트레이터 결정 전", "오케스트레이터 결정이 있음"),
    "field": _key("field_access", "승인 ① 전", "승인 ①이 끝남"),
    "customer": _key("table:customers", "표준 테이블 전", "표준 테이블이 있음"),
}
NEED = {"home": "처방이 있는 실행", "impact": "시간을 앞당긴 실행", "results": "시간을 앞당긴 실행",
        "board": f"평가가 있고 숨은 문제 정답 {MIN_POS}곳 이상인 실행",
        "breakthrough": "조사한 원인 묶음이 있는 실행", "interview": "오케스트레이터 결정까지 간 실행",
        "evidence": "오케스트레이터 결정까지 간 실행", "field": "승인 ①이 끝난 실행", "customer": "표준 테이블까지 간 실행"}


def check(store: Any, run_id: str | None, screen: str, runs: list[str]) -> dict[str, Any] | None:
    """고른 실행이 이 화면에 모자라고 더 맞는 실행이 있으면 {best, why_now, why_best}. 아니면 None."""
    fn = SCREENS.get(screen)
    if fn is None or not runs:
        return None
    now = fn(store, run_id) if run_id else (0, "실행 없음", 0)
    if now[0] >= 2:
        return None
    scored = [(fn(store, r), i, r) for i, r in enumerate(runs) if r != run_id]
    better = [(lv, i, r) for lv, i, r in scored if lv[0] > now[0]]
    if not better:
        return None
    top = max(lv[0] for lv, _, _ in better)
    lv, _, best = max((x for x in better if x[0][0] == top), key=lambda x: (x[0][2], -x[1]))   # 같으면 점수, 그다음 최근
    return {"best": best, "why_now": now[1], "why_best": lv[1], "need": NEED.get(screen, "")}


def suggest(store: Any, run_id: str | None, screen: str, runs: list[str]) -> bool:
    """안내와 바꾸기 버튼을 그린다. 그렸으면 True."""
    import streamlit as st

    from axagent.ui import shell

    s = check(store, run_id, screen, runs)
    if not s:
        return False
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        from axagent.ui.data import run_label

        best, now = run_label(s["best"]), run_label(run_id) if run_id else "실행 -"
        st.warning(f"이 화면은 {best}에서 보는 것이 맞습니다({s['need']}). 지금 {now}: {s['why_now']} · "
                   f"{best}: {s['why_best']}", width="stretch")
        st.button(f"{best}로 바꾸기", key=f"fit_{screen}", on_click=shell.set_run, args=(s["best"],),
                  type="primary", width="content")
    return True
