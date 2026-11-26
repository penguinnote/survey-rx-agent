"""에이전트끼리 넘기기 (11/23 32부 A). 갱신 에이전트가 고른 '다시 조사'와 '처방 다시 고르기'를 다른 에이전트에게 실제로 넘긴다.

- 다시 조사 → 오케스트레이터: 기준 실행의 자료로 그 거래처 하나만 한 묶음으로 돌린다. 시스템 지시, 도구, 코드 검사(D3 몫 1, D4 출처)는
  회차 실행과 같고, 입력만 그 거래처로 좁히고 넘긴 이유(새 소식)를 덧붙인다. 결과는 기준 실행 결정을 덮어쓰지 않고 갱신 실행에 저장.
- 처방 다시 고르기 → 처방 경로: 코드가 후보를 거르고(기존 candidates), AI가 1~2개 고르고(기존 처방 지시), 코드가 숫자를 계산하고,
  카드 글을 쓰고(기존 카드 지시), 다른 모델(검토, gpt-5)이 검토한다. 결과는 승인 ②의 작은 카드로.
- 에이전트를 쓸 수 없으면(가상 모델, 키 없음, 실패, 비용 상한) 같은 검사를 거치는 규칙 대체.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

ORCH = "오케스트레이터"
RX_PATH = "처방(고르기·카드·검토)"


def base_masker(store: Any, base: str) -> Any:
    """기준 실행의 가림 사전으로 만든 가림기(갱신 실행에는 vocabulary가 없다. 31부에는 빈 사전이라 이름이 안 가려질 수 있었음)."""
    from axagent.boundary.masker import Masker, Vocabulary

    return Masker(Vocabulary.from_json(store.get(base, "vocabulary")))


def news_note(code: str, update_decision: dict, news: list[dict], memos: list[dict], numbers: dict, masker: Any) -> str:
    """오케스트레이터 입력 끝에 붙이는 '넘긴 이유'. 새 소식은 근거 ID로 쓰지 않게 적는다(오케스트레이터 근거 색인에 없음)."""
    lines = [f"\n\n갱신 에이전트가 넘긴 이유: {update_decision.get('reason') or '다시 조사'}",
             "회차 사이에 들어온 새 소식(참고만. 아래 줄의 N-, M-, W- ID는 근거 ID로 쓰지 않는다)"]
    for x in news + memos:
        if x["customer_code"] == code:
            lines.append(f"- {x.get('kind', '영업 메모')} {x.get('date', '')}: {masker.mask_text(x['content'])}")
    n = numbers.get(code) or {}
    if n.get("change") is not None:
        lines.append(f"- 주간 주문 주당 {n['now_week']:,.0f}, 기준 실행 주당 평균 {n['base_week']:,.0f} ({n['change'] * 100:+.0f}%)")
    return "\n".join(lines)


def reinvestigate(ctx: Any, base: str, code: str, note: str, *, mode: str) -> dict:
    """오케스트레이터에 그 거래처 하나를 넘긴다. 돌려주는 값: {target, final(FinalDecision), meta(묶음 기록과 도구 호출), mode}."""
    from axagent.boundary.guard import Guard
    from axagent.config import Settings
    from axagent.decide.orchestrator import Batch, ToolLog, make_ask, run_batch
    from axagent.pipelines.survey import orchestrator_inputs
    from axagent.refdata import load_refdata

    ref = load_refdata(ctx.config.get("assets_dir"))
    masker = base_masker(ctx.store, base)
    data = orchestrator_inputs(lambda k: ctx.store.get(base, k), masker, ref)
    from axagent.cases import knowhow as khm

    if khm.is_on(ref.th):                           # 36부: 고객 노하우(스위치가 켜졌을 때만)
        data.knowhow = khm.by_cause(khm.cases_for(ctx.store, base), ref.th)
    if code not in data.rows:
        return {"target": code, "skipped": "기준 실행에 이 거래처의 사각지대 자료가 없어 넘기지 않음", "mode": "건너뜀"}
    data.candidates, data.segments = [code], []
    data.random_codes = set()
    data.known_ties = data.known_ties & {code}
    s = Settings()
    bcfg = ctx.store.get_run(base)["config"]
    model_name, effort = ctx.llm.resolve("orchestrate") if hasattr(ctx.llm, "resolve") else (s.resolved_model, None)
    model_name = bcfg.get("orchestrator_model") or model_name
    log = ToolLog()
    ask = None
    if mode == "agent":
        inner = make_ask(data, masker=masker, guard=Guard(ref.banned), llm=ctx.llm, run_id=ctx.run_id,
                         model=lambda: ctx.llm.agent_model(model_name), model_name=model_name, effort=effort,
                         max_turns=s.max_agent_turns, log=log, batch=1, price_override=s.price_override)

        def ask(text: str):
            return inner(text + note)
    b = Batch(1, [code], [], 1)                 # D3 몫 1(인터뷰·다음 설문 하나까지)
    res = run_batch(b, data, ask=ask, log=log)
    if res.log.get("budget_stopped"):           # 넘기기에서는 비용 상한이면 '확인 필요'로 두지 않고 같은 검사를 거치는 규칙 결정
        stopped = res.log["budget_stopped"]
        res = run_batch(b, data, ask=None, log=ToolLog())
        res.log.update(mode="규칙(비용 상한)", fallback=f"{stopped}. 규칙 기반 결정으로 대신함")
        ask = None
    final = next((f for f in res.finals if f.target == code), None)
    meta = dict(res.log)
    meta.update(model=model_name if ask else "규칙", note=note.strip())
    return {"target": code, "final": final.model_dump() if final else None, "meta": meta,
            "mode": meta.get("mode", "규칙")}


def represcribe(ctx: Any, base: str, specs: list[dict], *, mode: str, today: str) -> dict:
    """처방 경로에 넘긴다. specs = [{target, cause_codes, evidence_ids, reason, route}]. 돌려주는 값: 처방, 카드, 기록."""
    from axagent.decide.card import Card, CardBatch, build_cards, system_prompt as card_system, write_cards
    from axagent.decide.orchestrator import DecisionRules
    from axagent.decide.prescribe import (
        AI, OVER_LIMIT, SELECTED, SYSTEM as RX_SYSTEM, Assumptions, RxBatch, apply_limits, build_targets,
        discount_rules, limits_of, make_prescriptions, run_batch, type_averages,
    )
    from axagent.decide.review import ACTION_MISMATCH, SYSTEM as REVIEW_SYSTEM, Issue, ReviewBatch, issue_note, run_review
    from axagent.pipelines.survey import _review_asker
    from axagent.refdata import K, load_refdata

    ref = load_refdata(ctx.config.get("assets_dir"))
    bget = lambda k: ctx.store.get(base, k)  # noqa: E731
    bcfg = ctx.store.get_run(base)["config"]
    rules = DecisionRules.from_ref(ref, 0)
    decisions = [{"target": x["target"], "kind": "거래처", "action": "처방 확정", "cause_codes": x.get("cause_codes") or [],
                  "evidence_ids": x.get("evidence_ids") or [], "evidence": x.get("evidence") or [],
                  "reason": x.get("reason") or "", "route": x.get("route") or "갱신 넘기기"} for x in specs]
    targets = build_targets(decisions, bget("blindspots") or [], metric_drop=rules.metric_drop,
                            consent=bget("table:consent") or [], customers=bget("table:customers") or [],
                            orders=bget("train:orders") or [])
    log: dict[str, Any] = {"targets": [t.target for t in targets], "mode": "AI" if mode == "agent" else "규칙"}
    if not targets:
        return {"prescriptions": [], "cards": [], "log": log | {"note": "처방할 대상 없음"}}
    lib = bget("case_library") or {}
    cases = lib.get("cases") or bget("cases") or []
    from axagent.track import loop

    own = loop.own_cases(ctx.store, base, virtual_ok=loop.showcase(bcfg))   # 33부: 우리 처방 결과(성공 가능성에만)
    if own:
        log["own_cases"] = {"n": len(own), "virtual": sum(1 for c in own if c.get("virtual")), "ids": [c["id"] for c in own][:20]}
    asm = Assumptions(ref, bcfg.get("assumption_overrides"))
    from axagent.decide import retention

    asm.retention = retention.for_run(ctx.store, base, ref, extra_news=(ctx.get("update_inputs") or {}).get("news") or [],
                                      extra_numbers=ctx.get("update_numbers"))     # 36부: 꺼져 있으면 None
    limits = limits_of(asm)
    share, banned = discount_rules(ref)
    day = dt.date.fromisoformat(today[:10])
    type_avg = type_averages(targets)
    by_t = {t.target: t for t in targets}
    card_sys = card_system(ref, lib.get("style_candidates") or [])
    segs = {x["segment"]: x for x in (bget("summary_list") or {}).get("segments") or []}
    cost0 = (ctx.llm.usage_summary(ctx.run_id) or {}).get("cost_usd") or 0.0

    def ask_rx(text):
        return ctx.structured(RxBatch, system=RX_SYSTEM, user=text, task="prescribe"), {"model_calls": 1}

    def ask_card(text):
        return ctx.structured(CardBatch, system=card_sys, user=text, task="card")

    def path(use_ai: bool) -> dict:
        res = run_batch(1, targets, ref=ref, cases=cases, asm=asm, today=day, type_avg=type_avg,
                        ask=ask_rx if use_ai else None, own=own)
        rx = make_prescriptions(AI, list(res.picks.values()), by_t, ref, cases, asm, day, type_avg, own=own)
        apply_limits(rx, limits, discount_share=share, discount_only_banned=banned)
        cards = build_cards([p.model_dump() for p in rx], targets, ref, segment_info=segs)
        wmeta = write_cards(cards, by_t, ref=ref, ask=ask_card if use_ai else None)
        out = {"rx": rx, "cards": cards, "rx_meta": res.meta, "card_meta": wmeta, "review": None}
        if not use_ai or not cards:
            return out
        rev_ask, fallbacks, primary, fb_model = _review_asker(ctx, REVIEW_SYSTEM, ReviewBatch)
        state = {"rx": rx, "cards": {c.target: c for c in cards}, "repicked": []}

        def revise(rejected: dict[str, list[dict]]) -> list[Card]:
            notes = {t: issue_note([Issue.model_validate(i) for i in iss]) for t, iss in rejected.items()}
            act = {t: {i["action_id"] for i in iss if i["kind"] == ACTION_MISMATCH} for t, iss in rejected.items()}
            act = {t: a for t, a in act.items() if a}
            if act:                  # 고르기로 되돌림: 반려된 액션을 빼고 그 거래처만 다시
                r2 = run_batch(0, [by_t[t] for t in act], ref=ref, cases=cases, asm=asm, today=day, type_avg=type_avg,
                               ask=ask_rx, exclude=act, feedback={t: notes[t] for t in act}, own=own)
                new = make_prescriptions(AI, list(r2.picks.values()), by_t, ref, cases, asm, day, type_avg, own=own)
                rx2 = [p for p in state["rx"] if p.target not in act] + new
                for p in rx2:
                    if p.status == OVER_LIMIT:
                        p.status = SELECTED
                apply_limits(rx2, limits, discount_share=share, discount_only_banned=banned)
                state["rx"], state["repicked"] = rx2, state["repicked"] + list(act)
                fresh = {c.target: c for c in build_cards([p.model_dump() for p in rx2], targets, ref, segment_info=segs)}
                state["cards"].update({t: fresh[t] for t in act if t in fresh})
            todo = [state["cards"][t] for t in rejected if t in state["cards"]]
            write_cards(todo, by_t, ref=ref, ask=ask_card, feedback=notes)
            return todo

        reviewed, rlog = run_review(list(state["cards"].values()), by_t, ref, ask=rev_ask, revise=revise,
                                    max_revisions=ref.th.int(K.MAX_REVISIONS))
        for c in reviewed:
            c.review["reviewer"] = primary or ""
        rlog.update(reviewer=primary, fallbacks=fallbacks, repicked=state["repicked"])
        out.update(rx=state["rx"], cards=reviewed, review=rlog)
        return out

    from axagent.llm.budget import BudgetExceeded

    try:
        out = path(mode == "agent")
        rm, cm = out["rx_meta"], out["card_meta"]
        if mode == "agent" and rm.get("budget_stopped"):
            raise BudgetExceeded(rm["budget_stopped"])
        if mode == "agent" and (rm.get("fallback") or cm.get("fallback")):   # 고르기나 카드 글이 모델 실패로 규칙이 됨
            log["fallback"] = rm.get("fallback") or cm.get("fallback")
            log["mode"] = "규칙(비용 상한)" if "BudgetExceeded" in log["fallback"] else "규칙(처방 경로 실패)"
    except Exception as e:  # noqa: BLE001 — 처방 경로 실패나 비용 상한: 같은 검사(후보 거르기, 한도)를 거치는 규칙 대체
        log["fallback"] = f"{type(e).__name__}: {str(e)[:160]}. 규칙으로 대신함"
        log["mode"] = "규칙(비용 상한)" if isinstance(e, BudgetExceeded) else "규칙(처방 경로 실패)"
        out = path(False)
    log.update(model_calls=(out["rx_meta"].get("model_calls") or 0) + (out["card_meta"].get("model_calls") or 0)
               + ((out["review"] or {}).get("model_calls") or 0),
               cost=round(((ctx.llm.usage_summary(ctx.run_id) or {}).get("cost_usd") or 0.0) - cost0, 4),
               rx_problems=out["rx_meta"].get("problems_final") or [], review=out["review"])
    return {"prescriptions": [p.model_dump() for p in out["rx"]],
            "cards": [c.model_dump() | {"text": c.text()} for c in out["cards"]], "log": log}
