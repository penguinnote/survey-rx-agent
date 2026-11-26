"""기획안 연결 파이프라인 (11/23 31부 C). 설정: base_run(원인·거래처를 볼 기준 실행), plan(제목·내용·대상·비용·기간) 또는 plan_file.

plan_read → plan_link(기획 연결 에이전트, 없으면 규칙) → plan_approve('액션 목록에 추가', 영업 팀장) → plan_save.
반려하면 plan_closed(사유 기록, 저장 안 함). 저장한 액션은 그 뒤 새로 만드는 실행부터 후보가 된다.
"""

from __future__ import annotations

from typing import Any

from axagent.decide import planlink as pl
from axagent.review import roles
from axagent.state import Context, Pipeline, Step, StepResult


def plan_read(ctx: Context) -> StepResult:
    form = ctx.config.get("plan") or {}
    text = ""
    if ctx.config.get("plan_file"):
        from axagent.ingest.readers import read_any

        lf = read_any(ctx.config["plan_file"])
        text = lf.text or "\n".join(" ".join(map(str, r)) for t in lf.tables for r in getattr(t, "rows", []))
    parts = [f"제목: {form['title']}" if form.get("title") else "", form.get("content") or "",
             f"대상: {form['target']}" if form.get("target") else "", f"비용: {form['cost']}" if form.get("cost") else "",
             f"기간: {form['period']}" if form.get("period") else ""]
    text = "\n".join(x for x in [*parts, text] if x).strip()
    if not text:
        raise ValueError("기획안 내용이 비어 있습니다")
    return StepResult.next(f"기획안 {len(text)}자", plan_text=text, plan_form=form)


def _mode(ctx: Context) -> str:
    from axagent.pipelines.update import _mode as m

    return m(ctx)


def plan_link(ctx: Context) -> StepResult:
    import datetime as dt

    from axagent.boundary.guard import Guard
    from axagent.config import Settings
    from axagent.decide.prescribe import Assumptions, SuccessRule, case_stats
    from axagent.refdata import load_refdata

    ref = load_refdata(ctx.config.get("assets_dir"))
    base = ctx.config.get("base_run")
    bget = (lambda k: ctx.store.get(base, k)) if base else (lambda k: None)
    # 32부: 기획 실행에는 가림 사전이 없어 제목과 본문이 가려지지 않고 나갔다(가림 시험이 잡음). 기준 실행의 가림 사전으로 가린 글을
    # 에이전트 입력과 인용 검사에 함께 쓴다(인용은 가린 글에서 찾음)
    if base:
        from axagent.track.handoff import base_masker

        ctx._masker = base_masker(ctx.store, base)
    masker = ctx.masker()
    d = pl.PlanData(text=masker.mask_text(ctx.get("plan_text") or ""), ref=ref, causes=bget("cause_codes") or [],
                    blind={b["code"]: b for b in bget("blindspots") or []}, sector_assign=bget("sector_assign"),
                    cases=bget("cases") or [])
    log: list = []
    meta = {"mode": "규칙", "model_calls": 0, "cost": 0.0}
    draft = None
    problems: list[str] = []
    kh = ctx.config.get("knowhow")
    if kh:                                         # 36부: 고객 노하우 액션 후보. 초안은 코드(모델 호출 없음)
        from axagent.cases import knowhow as khm

        draft, changes, problems = pl.check(khm.draft(kh, d, Assumptions(ref, (ctx.store.get_run(base)["config"].get(
            "assumption_overrides") if base else None))), d)
        meta.update(mode="규칙", note="고객 노하우 초안(코드)")
    elif _mode(ctx) == "agent":
        s = Settings()
        model_name, effort = ctx.llm.resolve("orchestrate") if hasattr(ctx.llm, "resolve") else (s.resolved_model, None)
        ask = pl.make_ask(d, masker=masker, guard=Guard(ref.banned), llm=ctx.llm, run_id=ctx.run_id,
                          model=lambda: ctx.llm.agent_model(model_name), model_name=model_name, effort=effort,
                          max_turns=s.max_agent_turns, log=log)
        try:
            out, m = ask(d.input_text())
            meta.update(mode="AI", model_calls=m.get("model_calls", 0), cost=m.get("cost", 0.0))
            draft, changes, problems = pl.check(out, d)
            if problems:
                out2, m2 = ask(d.input_text() + "\n\n지난 답에 아래 문제가 있었다. 고쳐서 다시 낸다.\n"
                               + "\n".join(f"- {p}" for p in problems) + "\n\n지난 답\n" + out.model_dump_json())
                meta["model_calls"] += m2.get("model_calls", 0)
                meta["cost"] += m2.get("cost", 0.0)
                draft, changes, problems = pl.check(out2, d)
                meta["retried"] = True
        except Exception as e:  # noqa: BLE001 — 키 없음, 실패, 비용 상한: 규칙 대체
            meta["fallback"] = f"{type(e).__name__}: {str(e)[:160]}. 규칙으로 대신함"
            draft = None
    if draft is None or problems:
        if problems:
            meta["problems_final"] = problems
        draft, changes, problems2 = pl.check(pl.rule_draft(d, ctx.get("plan_form") or {}), d)
        meta["mode"] = meta["mode"] if meta["mode"] == "규칙" else "규칙(에이전트 답이 검사 통과 못 함)"
        changes = changes + [f"규칙 초안 검사: {p}" for p in problems2]
    today = str(ctx.config.get("today") or (ctx.store.get_run(base)["config"].get("today") if base else "") or dt.date.today())[:10]
    asm = Assumptions(ref, (ctx.store.get_run(base)["config"].get("assumption_overrides") if base else None))
    grp = pl.groups(draft, d, bget("rx_targets") or [], asm, today)
    succ = SuccessRule.from_ref(ref)
    st = case_stats(d.cases, draft.cause_codes, "NEW")
    rec = {"title": (ctx.get("plan_form") or {}).get("title") or draft.name, "draft": draft.model_dump(), "groups": grp,
           "changes": changes, "tools": log, "by": meta["mode"], "success_p": round(succ.p(st), 3), "success_basis":
           f"사례 없음, 기본값 {succ.prior * 100:.0f}%" if st.with_result == 0 else succ.basis(st),
           "cost_unit": pl._cost_number(draft.cost_text), "meta": meta}
    return StepResult.next(f"기획 연결({meta['mode']}): 원인 {len(draft.cause_codes)}개, 거래처 {sum(g['n'] for g in grp)}곳"
                           + (f", 코드가 바꾼 것 {len(changes)}개" if changes else ""), plan_links=[rec])


def plan_approve(ctx: Context) -> StepResult:
    from axagent.review.cards import ApprovalCard, Evidence, Judgment, Metric, card_key

    rec = (ctx.get("plan_links") or [{}])[0]
    dr = rec.get("draft") or {}
    grp = rec.get("groups") or []
    from axagent.refdata import load_refdata

    names = {c.code_id: c.name or "" for c in load_refdata(ctx.config.get("assets_dir")).cause_codes}   # 32부: 코드 옆 이름
    lo, mid, hi = (sum(g["effect"][k] for g in grp) for k in range(3))
    js = [Judgment(key="action", subject="액션 초안", proposal=f"{dr.get('name')} · 레버 {dr.get('lever')} · {', '.join(dr.get('segments') or [])}"
                   f" · 원인 {', '.join(f'{c} {names.get(c, chr(32)).strip()}' for c in dr.get('cause_codes') or [])}"
                   f" · {dr.get('channel')} · 할인 {dr.get('discount_pct', 0)}%",
                   proposed_by="AI" if rec.get("by") == "AI" else "규칙", reason=dr.get("note") or "기획안에서 뽑음",
                   evidence=[Evidence(label=m["cause_code"], value=m["quote"]) for m in dr.get("matches") or []],
                   confidence="중간", confidence_basis="기획안 인용과 원인 코드북")]
    for g in grp:
        js.append(Judgment(key=g["cause_code"], subject=f"{g['cause_code']} {names.get(g['cause_code'], '')} · 거래처 {g['n']}곳",
                           proposal=(f"기대 효과 월 {g['effect'][0]:,}~{g['effect'][2]:,}원(코드, 셀 수 있는 {g['effect_counted']}곳)"
                                     if g.get("effect_counted") else "기대 효과를 셀 수 없음(매출 기준이 없는 거래처, 코드)"),
                           proposed_by="규칙", reason="원인 코딩에서 이 원인이 나오고 대상 고객 유형이 맞는 거래처",
                           confidence="중간", confidence_basis="기존 공식(prescribe.fill)"))
    for mm in dr.get("mismatches") or []:
        js.append(Judgment(key=f"miss:{mm['who']}", subject=f"맞지 않는 곳 · {mm['who']}", proposal="대상에서 뺌",
                           proposed_by="AI" if rec.get("by") == "AI" else "규칙", reason=mm["why"], confidence="중간",
                           confidence_basis="기획안"))
    kh = ctx.config.get("knowhow")
    if kh:                                         # 36부: 고객 노하우 근거(거래처 이름, 상호, 코드는 넣지 않음)
        js.insert(1, Judgment(key="knowhow", subject=f"고객 노하우 · {kh['method_name']}",
                              proposal=f"같은 원인을 겪고 스스로 회복한 거래처 {kh['n']}곳이 고른 회복 방법"
                                       + (" (가상)" if kh.get("virtual") else ""),
                              proposed_by="규칙", reason="같은 원인에서 같은 회복 방법이 기준 건수 이상이고 액션 목록에 맞는 액션이 없음",
                              evidence=[Evidence(label="고객 답(가린 글)", value=q) for q in kh.get("quotes") or []],
                              confidence="중간", confidence_basis="설문 답(회복 방법 코드와 인용 검사)"))
    title = (f"액션 목록에 추가(고객 노하우) · {rec.get('title')}" if kh else f"액션 목록에 추가 · {rec.get('title')}")
    head = ("같은 원인을 겪고 처방 없이 스스로 회복한 거래처들이 고른 회복 방법입니다. 지금 액션 목록에 이 원인에 쓰는 같은 방법이 없습니다. "
            "승인하면 회사 액션 목록에 저장되고 다음에 새로 만드는 실행부터 처방 후보가 됩니다(이미 만든 실행은 그대로)." if kh else
            "사람이 만든 기획안에 맞는 원인과 거래처 묶음을 붙였습니다. 승인하면 회사 액션 목록에 저장되고 "
            "다음에 새로 만드는 실행부터 처방 후보가 됩니다(이미 만든 실행은 그대로).")
    card = ApprovalCard(kind="plan_action", step=ctx.step, title=title, approver=roles.LEAD,
                        headline=head,
                        metrics=[Metric(label="맞는 원인", value=f"{len(dr.get('cause_codes') or [])}개"),
                                 Metric(label="거래처", value=f"{sum(g['n'] for g in grp)}곳"),
                                 Metric(label="기대 효과(월)", value=f"{lo / 10000:,.1f}만~{hi / 10000:,.1f}만 원" if hi >= 10000 else f"{lo:,}~{hi:,}원"),
                                 Metric(label="성공 가능성", value=f"{rec.get('success_p', 0) * 100:.0f}%"),
                                 Metric(label="단위 비용", value=f"{rec.get('cost_unit', 0):,.0f}원")],
                        judgments=js, warnings=list(rec.get("changes") or []),
                        reject_to="저장하지 않고 닫음(반려 사유 기록)")
    return StepResult.next("기획안 액션 승인 대기", **{card_key(ctx.step): card.model_dump()})


def plan_save(ctx: Context) -> StepResult:
    rec = (ctx.get("plan_links") or [{}])[0]
    draft = pl.PlanDraft.model_validate(rec["draft"])
    row = pl.action_row(draft, rec.get("title") or draft.name)
    if ctx.config.get("knowhow"):                  # 36부: 출처 '고객 노하우'
        row["출처"] = f"고객 노하우 '{rec.get('title') or draft.name}'(승인)"
    aid = pl.save_extra(row)
    return StepResult.finish(f"회사 액션 목록에 {aid}로 저장. 새로 만드는 실행부터 후보", plan_saved={"action_id": aid})


def plan_closed(ctx: Context) -> StepResult:
    return StepResult.finish("반려: 저장하지 않음", plan_rejected={"reason": ctx.get("feedback:plan_closed") or ""})


def build_pipeline() -> Pipeline:
    return Pipeline("plan", [
        Step("plan_read", plan_read, description="기획안 읽기", stage="기획 연결"),
        Step("plan_link", plan_link, description="기획 연결 에이전트", stage="기획 연결"),
        Step("plan_approve", plan_approve, requires_approval=True, approver=roles.LEAD, on_reject="plan_closed",
             description="액션 목록에 추가(승인)", stage="기획 연결"),
        Step("plan_save", plan_save, description="회사 액션 목록에 저장", stage="기획 연결"),
        Step("plan_closed", plan_closed, description="반려로 닫음", stage="기획 연결"),
    ])


def start(store: Any, runner: Any, base: str | None, *, plan: dict | None = None, plan_file: str | None = None,
          knowhow: dict | None = None) -> str:
    bcfg = store.get_run(base)["config"] if base else {}
    cfg = {"base_run": base, "plan": plan or {}, "plan_file": plan_file, "knowhow": knowhow, "llm_provider": bcfg.get("llm_provider"),
           "real_generated": bcfg.get("real_generated"), "today": bcfg.get("today"), "assets_dir": bcfg.get("assets_dir")}
    rid = runner.start("plan", {k: v for k, v in cfg.items() if v not in (None, {}, "")})
    runner.run(rid)
    return rid
