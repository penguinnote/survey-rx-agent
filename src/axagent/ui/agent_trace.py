"""에이전트 작업 기록 (11/23 31부 A). 에이전트가 무엇을 보고 어떤 도구를 써서 무엇을 정했는지 한 순서로 보인다.

순서: 시작 신호(왜 이 대상을 봤나) → 도구 호출(도구 이름, 찾은 것 요약) → 결정과 이유 → 코드 검사 결과(통과, 바뀜, 막힘과 이유).
도구 호출 기록은 이미 저장된 것(오케스트레이터 orchestrator_log, 갱신 에이전트 update_log, 시장 사례 breakthrough)을 쓴다.
근거 ID는 짧은 원문 조각으로 풀어 보이고, 누르면 원문(가린 글)을 연다. 모델을 부르지 않는다.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

import streamlit as st

from axagent.ui import theme

C = theme.COLORS
STATUS_STYLE = {"통과": C["good_text"], "바뀜": C["orange"], "막힘": C["bad_text"], "보류": C["sub"], "결정 없음": C["sub"]}


def snippet(text: str, n: int = 38) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def _index(store: Any, run_id: str) -> Any:
    from axagent.ui.evidence_page import lookup

    key = f"_trace_idx:{run_id}"
    if key not in st.session_state:
        try:
            st.session_state[key] = lookup(store, run_id)[0]
        except Exception:  # noqa: BLE001 — 근거 표가 없는 실행
            st.session_state[key] = None
    return st.session_state[key]


def update_evidence(store: Any, update_run: str) -> dict[str, dict]:
    """갱신 실행의 근거 ID(새 소식 N-, 영업 메모 M-, 주간 주문 W-거래처) → {source, text}."""
    inp = store.get(update_run, "update_inputs") or {}
    out = {x["id"]: {"source": f"새 소식 · {x.get('kind', '')} · {x.get('date', '')}", "text": x.get("content", "")}
           for x in inp.get("news") or [] if x.get("id")}
    out.update({x["id"]: {"source": f"영업 메모 · {x.get('date', '')}", "text": x.get("content", "")}
                for x in inp.get("memos") or [] if x.get("id")})
    for code, n in (store.get(update_run, "update_numbers") or {}).items():
        if n.get("change") is not None:
            out[f"W-{code}"] = {"source": "주간 주문(코드가 셈)",
                                "text": f"주당 {n['now_week']:,.0f} · 기준 실행 주당 평균 {n['base_week']:,.0f} · {n['change'] * 100:+.0f}%"
                                        + (f" · 위험 상태 {n.get('state_before')} → {n.get('state_now')}" if n.get("state_now") else "")}
    return out


def evidence_items(store: Any, run_id: str, ids: list[str], extra: dict | None = None) -> list[dict]:
    """근거 ID → {id, source, text}. 색인(또는 갱신 실행 자료 extra)에 없으면 글 없이 ID만."""
    idx = _index(store, run_id)
    out = []
    for i in ids:
        if extra and i in extra:
            out.append({"id": i, **extra[i]})
            continue
        it = idx.get(i) if idx is not None else None
        out.append({"id": i, "source": getattr(it, "source", "") if it else "", "text": getattr(it, "text", "") if it else ""})
    return out


ARG_KO = {"customer_code": "거래처", "query": "검색어", "cause_code": "원인", "customer_type": "고객 유형", "group": "묶음",
          "segment": "세그먼트"}
# 회차 진행판 '호출과 비용' 표의 단계 이름(32부 B3)
TASK_KO = {"map": "열 매핑", "knowledge": "지식 추출", "cause_coding": "원인 코딩", "orchestrate": "오케스트레이터",
           "interview": "인터뷰", "prescribe": "처방 고르기", "card": "처방 카드", "review": "검토", "evaluate": "평가",
           "actionplan": "액션플랜", "questionnaire": "다음 설문", "cases_plan": "사례 조사 계획", "cases_search": "사례 웹 검색",
           "cases_extract": "사례 뽑기", "cases_relevance": "사례 관련도", "cases_line": "사례 한 줄", "cases_review": "사례 검토",
           "brief": "방문 브리핑", "brief_review": "방문 브리핑 검토", "changes": "변화 요약", "plan_link": "기획 연결",
           "update_agent": "갱신 에이전트", "cases_internal": "회사 안 사례", "lineless_table": "표 읽기",
           "occasion_coding": "행사 분류", "sector_classify": "업종 분류"}


def task_ko(task: str) -> str:
    return TASK_KO.get(task, task)


def tool_summary(call: dict, store: Any = None, run_id: str = "") -> str:
    """도구 호출 한 줄: 무엇을 넣어 무엇을 찾았나."""
    args = ", ".join(f"{ARG_KO.get(k, k)} {v}" for k, v in (call.get("args") or {}).items() if v not in (None, ""))
    ids = call.get("ids") or []
    found = call.get("found") or (f"근거 {len(ids)}개" if ids else "근거 ID 없음(집계나 목록)")
    return f"{call.get('tool', '')}" + (f"({args})" if args else "") + f" → {found}"


def render(steps: dict, store: Any, run_id: str, *, key: str) -> None:
    """steps = {start: [str], tools: [call], decision: {action, reason, evidence_ids, by}, checks: {status, changes, problems}}."""
    st.markdown("**1. 시작 신호**")
    for s in steps.get("start") or ["(기록 없음)"]:
        st.markdown(f"- {theme.esc(s)}")
    tools = steps.get("tools") or []
    st.markdown(f"**2. 도구 호출** {len(tools)}번")
    if tools:
        for k, c in enumerate(tools, 1):
            st.markdown(f"{k}. {theme.esc(tool_summary(c))}")
    else:
        st.caption("이 대상으로 부른 도구 없음(입력 자료만으로 판단했거나 규칙으로 정함)")
    d = steps.get("decision") or {}
    st.markdown("**3. 결정과 이유**")
    st.markdown(f"- 결정 **{theme.esc(d.get('action') or '없음')}** · 정한 쪽 {theme.esc(d.get('by') or '')}")
    if d.get("reason"):
        st.markdown(f"- 이유 {theme.esc(d['reason'])}")
    ev = evidence_items(store, run_id, list(dict.fromkeys(d.get("evidence_ids") or [])), steps.get("evidence_extra"))
    if ev:
        cols = st.columns(min(3, len(ev)))
        for k, e in enumerate(ev):
            with cols[k % len(cols)].popover(f"{e['id'].split('#')[0][:14]} · {snippet(e['text'], 22) or e['id']}",
                                             use_container_width=True):
                st.caption(f"{e['source']} · {e['id']}")
                st.write(e["text"] or "(원문을 찾지 못함)")
    ch = steps.get("checks") or {}
    stt = ch.get("status") or ""
    theme.html(f"<b>4. 코드 검사</b> <span style='color:{STATUS_STYLE.get(stt, C['ink'])}'>{theme.esc(stt)}</span>")
    for x in ch.get("changes") or []:
        st.markdown(f"- 바꾼 이유: {theme.esc(x)}")
    for x in ch.get("problems") or []:
        st.markdown(f"- 막힌 이유: {theme.esc(x)}")
    if not ch.get("changes") and not ch.get("problems") and stt:
        st.caption("코드 검사에서 바뀐 것 없음")


# --------------------------------------------------------------------------- 오케스트레이터


def orchestrator_steps(store: Any, run_id: str, code: str) -> dict | None:
    from axagent.ui.evidence_page import tool_calls

    dec = next((d for d in store.get(run_id, "orchestrator_decisions") or [] if d.get("target") == code), None)
    if not dec:
        return None
    blind = next((b for b in store.get(run_id, "blindspots") or [] if b.get("code") == code), {}) or {}
    start = [f"경로: {dec.get('route') or '사각지대 후보'}" + (f" · 설문 신호 {dec['stage'] if dec['stage'] != '정상' else '신호 없음'}" if dec.get("stage") else "")
             + (f" · 점수 {dec['score']:.2f}" if isinstance(dec.get("score"), (int, float)) else "")]
    start += [str(r) for r in (blind.get("reasons") or [])[:3]]
    if dec.get("random_pick"):
        start.append("무작위 비교로 뽑힌 거래처")
    return {"start": start, "tools": tool_calls(store, run_id, code),
            "decision": {"action": dec.get("proposed_action") or dec.get("action"), "reason": dec.get("reason"),
                         "evidence_ids": dec.get("evidence_ids") or [], "by": dec.get("proposed_by") or ""},
            "checks": {"status": dec.get("status"), "changes": dec.get("changes") or [], "problems": dec.get("problems") or []},
            "final": dec.get("action")}


def update_steps(store: Any, run_id: str, code: str) -> list[dict]:
    """갱신 에이전트 기록(31부 B). 이 실행과 이 실행을 기준으로 한 갱신 실행들의 이 거래처 결정."""
    out = []
    extra = update_evidence(store, run_id)
    for u in store.get(run_id, "update_decisions") or []:
        if u.get("target") != code:
            continue
        out.append({"start": u.get("start") or [], "tools": u.get("tools") or [],
                    "decision": {"action": " + ".join(u.get("proposed") or []) or "없음", "reason": u.get("reason"),
                                 "evidence_ids": u.get("evidence_ids") or [], "by": u.get("by") or ""},
                    "checks": {"status": u.get("status"), "changes": u.get("changes") or [], "problems": u.get("problems") or []},
                    "final": " + ".join(u.get("actions") or []), "at": u.get("at", ""), "evidence_extra": extra})
    return out


def handoff_steps(store: Any, update_run: str, code: str) -> list[dict]:
    """갱신 실행에서 이 거래처를 다른 에이전트에게 넘긴 기록(32부 A)."""
    return [h for h in store.get(update_run, "update_handoffs") or [] if h.get("target") == code]


def render_handoff(h: dict, store: Any, base: str, *, key: str) -> None:
    """넘긴 쪽 → 받은 쪽, 받은 에이전트의 도구 호출과 결정(오케스트레이터) 또는 고른 처방·카드·검토(처방 경로)."""
    theme.html(f"<div style='margin:6px 0 2px;padding:6px 10px;border-left:3px solid {C['teal']};background:{C['bg']}'>"
               f"<b>넘김</b> {theme.esc(h.get('from', ''))} → <b>{theme.esc(h.get('to', ''))}</b>"
               + (f" · 이유 {theme.esc(snippet(h.get('why') or '', 70))}" if h.get("why") else "")
               + f" · 방식 {theme.esc(h.get('mode') or '')}</div>")
    if h.get("skipped"):
        st.caption(h["skipped"])
        return
    if h.get("to") == "오케스트레이터":
        f = h.get("final") or {}
        meta = h.get("meta") or {}
        steps = {"start": ["갱신 에이전트가 '다시 조사'를 골라 이 거래처 하나만 넘김(입력에 새 소식을 덧붙임)"],
                 "tools": meta.get("tool_calls") or [],
                 "decision": {"action": f.get("proposed_action") or f.get("action"), "reason": f.get("reason"),
                              "evidence_ids": f.get("evidence_ids") or [], "by": f.get("proposed_by") or ""},
                 "checks": {"status": f.get("status"), "changes": f.get("changes") or [], "problems": f.get("problems") or []}}
        render(steps, store, base, key=key)
        st.markdown(f"- 최종 **{theme.esc(f.get('action') or '없음')}**"
                    + (" → 처방 경로로 이어짐" if f.get("action") == "처방 확정" else "") + " (기준 실행 결정은 그대로 둠)")
        return
    for p in h.get("picks") or []:
        n = p.get("numbers") or {}
        st.markdown(f"- 고른 처방 **{theme.esc(p.get('action_id'))} {theme.esc(p.get('action_name') or '')}** · "
                    f"{theme.esc(p.get('status') or '')} · 정한 쪽 {theme.esc(p.get('proposed_by') or '')}"
                    + (f" · 비용 {n.get('cost'):,.0f}원" if n.get("cost") else "")
                    + (f" · 이유 {theme.esc(snippet(p.get('reason') or '', 80))}" if p.get("reason") else ""))
    c = h.get("card") or {}
    if c:
        rv = c.get("review") or {}
        lines = [c.get("situation") or "", c.get("reason") or ""] + [a.get("line") or "" for a in c.get("actions") or []]
        body = " ".join(x for x in lines if x) or c.get("text") or ""
        st.markdown(f"- 카드 글: {theme.esc(snippet(body, 200))}")
        st.markdown(f"- 검토 {theme.esc(rv.get('status') or '안 함')}" + (f" · 검토 모델 {theme.esc(rv.get('reviewer'))}" if rv.get("reviewer") else ""))
    if not h.get("picks"):
        st.caption("처방 경로가 고른 처방 없음(후보가 없거나 한도에 걸림)")


def customer_tab(store: Any, run_id: str, code: str) -> None:
    """고객 상세 '에이전트 기록' 탭."""
    from axagent.track import update as upd

    shown = False
    o = orchestrator_steps(store, run_id, code)
    if o:
        shown = True
        with st.container(border=True):
            st.markdown(f"#### 오케스트레이터 · 최종 {theme.esc(o['final'] or '없음')}")
            render(o, store, run_id, key=f"orch:{code}")
    for urid in upd.update_runs_for(store, run_id):
        for k, u in enumerate(update_steps(store, urid, code)):
            shown = True
            with st.container(border=True):
                st.markdown(f"#### 갱신 에이전트 · {theme.esc(u.get('at') or urid)} · 최종 {theme.esc(u['final'] or '반영만 함')}")
                render(u, store, urid, key=f"upd:{urid}:{code}:{k}")
                for j, h in enumerate(handoff_steps(store, urid, code)):
                    render_handoff(h, store, run_id, key=f"ho:{urid}:{code}:{j}")
    if not shown:
        st.caption("이 거래처를 판단한 에이전트 기록이 없습니다(후보가 아니었거나 코드 판단).")


# --------------------------------------------------------------------------- 시장 사례 조사 기록


def _domain(url: str | None) -> str:
    from urllib.parse import urlparse

    return urlparse(url or "").netloc.removeprefix("www.") if url else ""


def market_trace(case: dict) -> None:
    """돌파구 시장 사례: 검색어, 찾은 출처(등급), 채택한 사례와 이유, 버린 사례와 이유."""
    qs = list(case.get("queries") or []) + list(case.get("academic_queries") or [])
    st.markdown(f"**검색어** {len(qs)}개" + (f" · 보내지 않은 검색어 {len(case.get('dropped_queries') or [])}개"
                                          if case.get("dropped_queries") else ""))
    for q in qs:
        st.markdown(f"- {theme.esc(q)}")
    srcs = sorted(case.get("sources") or [], key=lambda x: (x.get("grade") or 9))   # 등급 높은(1) 출처 먼저
    if srcs:
        import pandas as pd

        st.markdown(f"**찾은 출처** {len(srcs)}건")
        st.dataframe(pd.DataFrame([{"출처": s.get("id"), "제목": snippet(s.get("title") or s.get("publisher") or _domain(s.get("url")), 50),
                                    "등급": s.get("grade"), "종류": s.get("label") or s.get("kind") or "",
                                    "연도": str(s["year"]) if s.get("year") else ""}
                                   for s in srcs]), hide_index=True, width="stretch", height=min(36 * (len(srcs) + 1) + 4, 300))
    for c in case.get("cases") or []:
        st.markdown(f"- 채택 · {theme.esc(c.get('company'))}({theme.esc(c.get('industry'))}) · 관련도 {c.get('relevance')} · "
                    f"{theme.esc(snippet(c.get('relevance_reason') or '', 80))}")
    for c in case.get("dropped_cases") or []:
        st.markdown(f"- 버림 · {theme.esc(c.get('company'))} · {theme.esc(snippet(c.get('why') or '', 80))}")
    for n in case.get("notes") or []:
        st.caption(n)


# --------------------------------------------------------------------------- 회차 진행판 요약


def agent_summary(store: Any, run_id: str) -> list[dict]:
    """에이전트별 대상 수, 도구 호출 수, 결정 분포, 코드가 바꾼 결정 수."""
    rows = []
    decs = store.get(run_id, "orchestrator_decisions") or []
    log = store.get(run_id, "orchestrator_log") or {}
    if decs:
        ai = [d for d in decs if d.get("proposed_by") != "코드"]
        calls = sum(len(b.get("tool_calls") or []) for b in log.get("batches") or [])
        dist = Counter(d.get("action") or d.get("status") for d in ai)
        rows.append({"에이전트": "오케스트레이터", "대상": len(ai), "도구 호출": calls,
                     "결정 분포": ", ".join(f"{k} {v}" for k, v in dist.most_common()),
                     "코드가 바꾼 결정": sum(1 for d in ai if d.get("status") in ("바뀜", "막힘")),
                     "방식": log.get("mode", "")})
    cases = (store.get(run_id, "breakthrough") or {}).get("market") or {}
    if cases:
        st_ = Counter(c.get("status") for c in cases.values())
        rows.append({"에이전트": "시장 사례 조사", "대상": len(cases),
                     "도구 호출": sum(int(c.get("search_calls") or 0) for c in cases.values()),
                     "결정 분포": ", ".join(f"{k} {v}" for k, v in st_.most_common()),
                     "코드가 바꾼 결정": sum(len(c.get("dropped_cases") or []) for c in cases.values()), "방식": "웹 검색"})
    ud = store.get(run_id, "update_decisions") or []
    if ud:
        acts = Counter(a for u in ud for a in (u.get("actions") or []))
        rows.append({"에이전트": "갱신 에이전트", "대상": len(ud), "도구 호출": sum(len(u.get("tools") or []) for u in ud),
                     "결정 분포": ", ".join(f"{k} {v}" for k, v in acts.most_common()),
                     "코드가 바꾼 결정": sum(1 for u in ud if u.get("status") in ("바뀜", "막힘")),
                     "방式": _mode_label((store.get(run_id, "update_log") or {}).get("mode", ""))})
        hs = store.get(run_id, "update_handoffs") or []
        for to in ("오케스트레이터", "처방(고르기·카드·검토)"):
            mine = [h for h in hs if h.get("to") == to]
            if mine:
                calls = sum(len((h.get("meta") or {}).get("tool_calls") or []) for h in mine)
                dist = Counter(((h.get("final") or {}).get("action") or "결정 없음") if to == "오케스트레이터"
                               else (", ".join(p.get("action_id") for p in h.get("picks") or []) or "처방 없음") for h in mine)
                rows.append({"에이전트": f"{to}(갱신에서 넘겨받음)", "대상": len(mine), "도구 호출": calls,
                             "결정 분포": ", ".join(f"{k} {v}" for k, v in dist.most_common()),
                             "코드가 바꾼 결정": sum(1 for h in mine if (h.get("final") or {}).get("status") in ("바뀜", "막힘")),
                             "방식": mine[0].get("mode", "")})
    pl = store.get(run_id, "plan_links") or []
    if pl:
        rows.append({"에이전트": "기획 연결", "대상": len(pl), "도구 호출": sum(len(p.get("tools") or []) for p in pl),
                     "결정 분포": ", ".join(f"{p.get('title', '')[:12]} 묶음 {len(p.get('groups') or [])}" for p in pl),
                     "코드가 바꾼 결정": sum(len(p.get("changes") or []) for p in pl), "방식": pl[0].get("by", "")})
    return rows


def _mode_label(mode: str) -> str:
    """37부: 에이전트가 실패해 규칙으로 끝난 갱신은 '규칙 대체'로 보인다(요청 시 실제 실행에서 키, 네트워크, 비용 상한 실패)."""
    return "규칙 대체" + mode[2:] if str(mode).startswith("규칙(") else mode
