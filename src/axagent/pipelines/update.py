"""갱신 파이프라인 (11/23 31부 B). 회차 실행과 따로 도는 가벼운 길. 설정 base_run(기준 실행)이 필수.

update_collect → update_decide → update_handoff(32부: 다시 조사는 오케스트레이터, 처방 다시는 처방 경로로 넘김)
→ update_rx(처방을 새로 고른 거래처가 있을 때만 승인 ②의 작은 카드, 영업 팀장) → update_finish.
기준 실행이 승인 대기 중이어도 기다리지 않는다. 매핑 틀이 같은 파일(감시 폴더)은 승인 없이 읽는다.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from axagent.review import roles
from axagent.state import Context, Pipeline, Step, StepResult
from axagent.track import update as up


def _base(ctx: Context) -> str:
    b = ctx.config.get("base_run")
    if not b:
        raise ValueError("갱신 실행에는 base_run(기준 실행)이 필요합니다")
    return b


def _bget(ctx: Context, key: str, default: Any = None) -> Any:
    return ctx.store.get(_base(ctx), key, default=default)


def _bind_masker(ctx: Context) -> Any:
    """갱신 실행은 기준 실행의 가림 사전을 쓴다(32부. ctx.structured와 에이전트 경계가 같은 가림기를 쓰게)."""
    from axagent.track.handoff import base_masker

    if getattr(ctx, "_masker", None) is None:
        ctx._masker = base_masker(ctx.store, _base(ctx))
    return ctx._masker


def _today(ctx: Context) -> str:
    return str(ctx.config.get("today") or _bget(ctx, "run_today") or dt.date.today().isoformat())[:10]


def update_collect(ctx: Context) -> StepResult:
    from axagent.analysis.blindspot import BlindSpotRules
    from axagent.coding.cause import CodingItem, code_items
    from axagent.config import Settings
    from axagent.refdata import load_refdata

    base = _base(ctx)
    _bind_masker(ctx)
    ref = load_refdata(ctx.config.get("assets_dir"))
    q = up.queue(ctx.store, base)
    news = [x for x in q["news"] if x.get("status") == "대기"]
    memos = [x for x in q["memos"] if x.get("status") == "대기"]
    orders = [x for x in q["orders"] if x.get("status") == "대기"]
    problems = list(q.get("problems") or [])
    files: list[str] = []
    watch = ctx.config.get("watch_dir")
    if watch:
        n2, m2, o2, p2, files = up.read_watch(Path(watch))
        if n2 or m2 or o2 or p2:
            q = up.enqueue(ctx.store, base, news=n2, memos=m2, orders=o2, problems=p2, by="감시 폴더")
            news = [x for x in q["news"] if x.get("status") == "대기"]
            memos = [x for x in q["memos"] if x.get("status") == "대기"]
            orders = [x for x in q["orders"] if x.get("status") == "대기"]
            problems = list(q.get("problems") or [])
    custs = {str(c.get("customer_code")): c for c in _bget(ctx, "table:customers", []) or []}
    blind = {b["code"]: b for b in _bget(ctx, "blindspots", []) or []}
    drop = BlindSpotRules.from_ref(ref).metric_drop
    # 숫자(코드): 주간 주문으로 주당 매출 변화와 위험 상태
    numbers = up.weekly_change(_bget(ctx, "table:orders", []) or [], orders)
    for code, n in numbers.items():
        before = blind.get(code, {}).get("metric_change")
        n["state_before"] = "위험" if isinstance(before, (int, float)) and before <= -drop else "정상"
        n["state_now"] = "위험" if n.get("change") is not None and n["change"] <= -drop else "정상"
    # 새 글만 원인 코딩(새 소식 내용, 영업 메모)
    masker = ctx.masker()
    items = [CodingItem(item_id=x["id"], kind="새 소식" if x in news else "영업 메모", text=masker.mask_text(x["content"]),
                        customer_code=x["customer_code"], customer_type=(custs.get(x["customer_code"]) or {}).get("customer_type"))
             for x in news + memos if x.get("content")]
    new_causes: dict[str, list[dict]] = {}
    coded = []
    if items:
        s = Settings()
        run = code_items(items, call=lambda schema, system, user: ctx.structured(schema, system=system, user=user),
                         codebook=ref.cause_codes, batch_size=s.cause_batch_size, max_workers=1)
        for r in run.results:
            coded.append(r.model_dump())
            for h in r.codes:
                if h.code and h.code != "C99" and h.quote_ok:
                    new_causes.setdefault(r.customer_code or "", []).append({"code": h.code, "quote": h.quote, "item_id": r.item_id})
    # 대상(코드): 새 소식, 새 원인 코드, 위험 상태 바뀜. 상한을 넘으면 급한 소식 먼저, 그다음 점수 순
    why: dict[str, list[str]] = {}
    for x in news:
        why.setdefault(x["customer_code"], []).append(f"새 소식 {x['id']}({x['kind']})")
    for code, cs in new_causes.items():
        why.setdefault(code, []).append("새 원인 코드 " + ", ".join(sorted({c["code"] for c in cs})))
    for code, n in numbers.items():
        if n.get("state_now") != n.get("state_before"):
            why.setdefault(code, []).append(f"위험 상태 {n['state_before']} → {n['state_now']}(주간 주문)")
    cap = int(up.th_num(ref.th, up.CAP))

    def prio(c: str) -> tuple:
        urgent = any(x["customer_code"] == c and x["kind"] in up.URGENT_KINDS for x in news) or \
            any(cc["code"] == up.URGENT_CODE for cc in new_causes.get(c, []))
        return (not urgent, -(blind.get(c, {}).get("score") or 0.0), c)

    ordered = sorted(why, key=prio)
    targets, held = ordered[:cap], ordered[cap:]
    return StepResult.next(
        f"새 소식 {len(news)}건, 영업 메모 {len(memos)}건, 주간 주문 {len(orders)}행" + (f", 감시 폴더 파일 {len(files)}개" if files else "")
        + f" → 대상 {len(targets)}곳" + (f", 상한 {cap}곳을 넘어 보류 {len(held)}곳" if held else "")
        + (f", 읽지 못한 것 {len(problems)}건" if problems else ""),
        update_inputs={"news": news, "memos": memos, "orders": orders, "files": files, "problems": problems},
        update_numbers=numbers, update_coded=coded, update_new_causes=new_causes, update_targets=targets,
        update_why=why, update_held=[{"target": c, "why": why[c]} for c in held])


def _prior(ctx: Context) -> dict:
    out: dict[str, dict] = {}
    for d in _bget(ctx, "orchestrator_decisions", []) or []:
        out.setdefault(d["target"], {})["decision"] = d.get("action") or d.get("status")
        out[d["target"]]["reason"] = d.get("reason")
    for p in _bget(ctx, "prescriptions", []) or []:
        out.setdefault(p["target"], {}).setdefault("rx", []).append(f"{p.get('action_id')} {p.get('status', '')}".strip())
    for a in ctx.store.approvals(_base(ctx)):
        if a["step"] == "actionplan":
            for t in out:
                out[t]["approval"] = a["status"]
    return out


def _texts(ctx: Context) -> list[dict]:
    return [{"id": x["item_id"], "customer_code": x.get("customer_code"), "text": x.get("text", "")}
            for x in _bget(ctx, "cause_codes", []) or [] if x.get("item_id") and x.get("text")]


def _mode(ctx: Context) -> str:
    from axagent.config import Settings
    from axagent.llm.client import REPLAY
    from axagent.llm.demo import DEMO

    forced = ctx.config.get("update_agent")
    if forced in ("rules", "agent"):                 # 장애 시험·확인용으로 강제(에이전트를 만들 수 없으면 실패 → 규칙 대체)
        return forced
    if ctx.config.get("llm_provider") == REPLAY:
        return "agent"
    if ctx.config.get("llm_provider") == DEMO or not getattr(ctx.llm, "can_run_agents", False):
        return "rules"
    return "agent" if Settings().provider == "openai" or forced == "agent" else "rules"


def update_decide(ctx: Context) -> StepResult:
    from axagent.boundary.guard import Guard
    from axagent.config import Settings
    from axagent.refdata import load_refdata

    ref = load_refdata(ctx.config.get("assets_dir"))
    inp = ctx.get("update_inputs") or {}
    targets = ctx.get("update_targets") or []
    masker = _bind_masker(ctx)
    d = up.UpdateData(targets=targets, news=inp.get("news") or [], memos=inp.get("memos") or [],
                      numbers=ctx.get("update_numbers") or {}, new_causes=ctx.get("update_new_causes") or {},
                      prior=_prior(ctx), blind={b["code"]: b for b in _bget(ctx, "blindspots", []) or []},
                      texts=_texts(ctx), cases=_bget(ctx, "cases", []) or [], masker=masker,
                      codebook={c.code_id: c.name or "" for c in ref.cause_codes})
    log: list = []
    ask = None
    mode = _mode(ctx)
    s = Settings()
    # 32부: 갱신 에이전트는 대상이 적어 큰 모델(OpenAI 기본 gpt-5, 단계 이름 update_agent)
    model_name, effort = ctx.llm.resolve("update_agent") if hasattr(ctx.llm, "resolve") else (s.resolved_model, None)
    model_name = ctx.config.get("update_model") or model_name
    if mode == "agent" and targets:
        ask = up.make_ask(d, masker=masker, guard=Guard(ref.banned), llm=ctx.llm, run_id=ctx.run_id,
                          model=lambda: ctx.llm.agent_model(model_name), model_name=model_name, effort=effort,
                          max_turns=s.max_agent_turns, log=log)
    rows, meta = up.decide(targets, d, ask=ask, log=log)
    why = ctx.get("update_why") or {}
    now = dt.datetime.now().strftime("%m/%d %H:%M")
    for r in rows:
        r["start"] = why.get(r["target"], [])
        r["at"] = now
    out = up.outcomes(rows, d, _today(ctx), ref.th)
    meta.update({"targets": len(targets), "tool_calls": log, "model": model_name if ask else "규칙"})
    c = {k: len(v) for k, v in out.items()}
    return StepResult.next(
        f"갱신 에이전트({meta['mode']}): 대상 {len(rows)}곳, 할 일 {c['todos']}, 팀장 알림 {c['alerts']}, 다시 조사 {c['reinvestigate']}, "
        f"처방 다시 {c['rx_requests']}, 계약 해지 {c['terminated']}, 계약 체결 {c['contracts']}"
        + (f", 코드가 바꾼 결정 {sum(1 for r in rows if r['status'] == '바뀜')}" if rows else ""),
        update_decisions=up.json_safe(rows), update_log=up.json_safe(meta), update_outcomes=up.json_safe(out))


def update_handoff(ctx: Context) -> StepResult:
    """에이전트끼리 넘기기(32부 A). 다시 조사 → 오케스트레이터(그 거래처 하나), 처방 다시 고르기(와 다시 조사에서 처방 확정) → 처방 경로."""
    from axagent.track import handoff as ho

    _bind_masker(ctx)
    base = _base(ctx)
    out = ctx.get("update_outcomes") or {}
    inp = ctx.get("update_inputs") or {}
    decs = {d["target"]: d for d in ctx.get("update_decisions") or []}
    terminated = set(out.get("terminated") or [])
    mode = "rules" if ctx.config.get("handoff") == "rules" else _mode(ctx)
    handoffs = []
    forced = ctx.config.get("force_handoff") or {}          # 장애 시험 전용: 넘기기 대상을 직접 줌(실제 실행에서는 쓰지 않음)
    reinv = list(dict.fromkeys(list(out.get("reinvestigate") or []) + list(forced.get("reinvestigate") or [])))
    rx_req = list(dict.fromkeys(list(out.get("rx_requests") or []) + list(forced.get("represcribe") or [])))
    for code in reinv:
        if code in terminated:
            continue
        note = ho.news_note(code, decs.get(code) or {}, inp.get("news") or [], inp.get("memos") or [],
                            ctx.get("update_numbers") or {}, ctx._masker)
        try:
            r = ho.reinvestigate(ctx, base, code, note, mode=mode)
        except Exception as e:  # noqa: BLE001 — 넘겨받은 오케스트레이터가 통째로 실패하면 규칙 묶음으로
            r = ho.reinvestigate(ctx, base, code, note, mode="rules")
            r["meta"]["fallback"] = f"{type(e).__name__}: {str(e)[:160]}. 규칙 기반 결정으로 대신함"
            r["mode"] = r["meta"]["mode"] = "규칙(에이전트 실패)"
        handoffs.append({"from": "갱신 에이전트", "to": ho.ORCH, "target": code, "why": (decs.get(code) or {}).get("reason", ""),
                         **r})
    newc = ctx.get("update_new_causes") or {}
    base_causes: dict[str, set] = {}
    for x in _bget(ctx, "cause_codes", []) or []:
        for h in x.get("codes") or []:
            if x.get("customer_code") and h.get("code") and h["code"] != "C99":
                base_causes.setdefault(x["customer_code"], set()).add(h["code"])
    specs: dict[str, dict] = {}
    for code in rx_req:
        if code in terminated:
            continue
        d = decs.get(code) or {}
        specs[code] = {"target": code, "cause_codes": sorted({c["code"] for c in newc.get(code, [])} | base_causes.get(code, set())),
                       "evidence_ids": [c["item_id"] for c in newc.get(code, [])], "reason": d.get("reason", ""),
                       "route": "갱신 에이전트 → 처방 다시 고르기", "from": "갱신 에이전트"}
    for h in handoffs:
        f = h.get("final") or {}
        if f.get("action") == "처방 확정" and h["target"] not in terminated:
            specs[h["target"]] = {"target": h["target"], "cause_codes": f.get("cause_codes") or [],
                                  "evidence_ids": f.get("evidence_ids") or [], "evidence": f.get("evidence") or [],
                                  "reason": f.get("reason", ""), "route": "다시 조사 → 처방 확정", "from": ho.ORCH}
    rx = None
    if specs:
        rx = ho.represcribe(ctx, base, list(specs.values()), mode=mode, today=_today(ctx))
        for code, sp in specs.items():
            handoffs.append({"from": sp["from"], "to": ho.RX_PATH, "target": code, "why": sp["reason"],
                             "mode": rx["log"].get("mode"),
                             "picks": [p for p in rx["prescriptions"] if p.get("target") == code],
                             "card": next((c for c in rx["cards"] if c.get("target") == code), None)})
    n_o = sum(1 for h in handoffs if h["to"] == ho.ORCH)
    n_r = len(specs)
    msg = f"넘기기: 오케스트레이터 {n_o}곳, 처방 경로 {n_r}곳" if (n_o or n_r) else "넘길 거래처 없음"
    if n_o:
        msg += " (" + ", ".join(f"{h['target']} {((h.get('final') or {}).get('action') or h.get('skipped') or '결정 없음')}"
                                for h in handoffs if h["to"] == ho.ORCH) + ")"
    return StepResult.next(msg, update_handoffs=up.json_safe(handoffs), update_rx_result=up.json_safe(rx or {}))


def update_rx(ctx: Context) -> StepResult:
    """처방 경로가 고른 처방(선택된 것)을 승인 ②의 작은 카드로 올린다. 숫자는 코드, 카드 글과 검토 결과를 함께 보인다."""
    from axagent.decide import retention as rt
    from axagent.review.cards import ApprovalCard, Evidence, Judgment, Metric, card_key

    res = ctx.get("update_rx_result") or {}
    from axagent.decide.prescribe import SELECTED

    rx = [p for p in res.get("prescriptions") or [] if p.get("status") == SELECTED]
    if not rx:
        return StepResult.go("update_finish", "처방을 다시 고를 거래처 없음" if not res else "처방 경로에서 선택된 처방 없음")
    cards = {c["target"]: c for c in res.get("cards") or []}
    judgments, picks = [], []
    for p in rx:
        n = p.get("numbers") or {}
        c = cards.get(p["target"]) or {}
        rv = (c.get("review") or {}).get("status") or ("검토 안 함(규칙)" if (res.get("log") or {}).get("mode", "").startswith("규칙") else "")
        cost = n.get("cost") or 0
        due = n.get("due") or ""
        picks.append({"target": p["target"], "action_id": p.get("action_id"), "action_name": p.get("action_name"),
                      "cause_codes": p.get("cause_codes") or [], "cost": cost, "due": due,
                      "channel": p.get("channel")})
        judgments.append(Judgment(
            key=f"{p['target']}:{p.get('action_id')}", subject=f"{p['target']} · {p.get('action_id')} {p.get('action_name') or ''}",
            proposal=(rt.effect_text(n.get("effect_lo") or 0, n.get("effect_hi") or 0, n.get("effect_basis")) + "(코드)"
                      if rt.is_retention_basis(n.get("effect_basis")) else
                      f"기대 효과 월 {n.get('effect_lo') or 0:,.0f}~{n.get('effect_hi') or 0:,.0f}원(코드)" if n.get("effect_hi")
                      else "기대 효과는 셀 수 없음(매출 기준이 없음)")
            + (f" · 비용 {cost:,.0f}원" if cost else " · 비용 없음") + (f" · 기한 {due}" if due else ""),
            proposed_by="AI" if (res.get("log") or {}).get("mode") == "AI" else "규칙",
            reason=(p.get("reason") or "") + (f" · 검토 {rv}" if rv else "")
            + "".join(f" · {x}" for x in p.get("notes") or [] if x.startswith("우리 처방 결과로 들어온 후보")),
            evidence=[Evidence(label=(c.get("situation") or "카드")[:20], value=c.get("text") or "")] if c.get("text") else [],
            confidence="중간", confidence_basis="처방 경로(코드 후보 → AI 고르기 → 코드 숫자 → 카드 → 다른 모델 검토)"))
    total = sum(x["cost"] for x in picks)
    card = ApprovalCard(kind="update_rx", step=ctx.step, title="처방 다시 고르기 (승인 ②, 갱신)", approver=roles.LEAD,
                        headline=f"회차 사이 새 소식으로 처방을 다시 고른 거래처 {len({x['target'] for x in picks})}곳입니다. "
                                 "승인하면 실행 목록에 들어갑니다.",
                        metrics=[Metric(label="거래처", value=f"{len({x['target'] for x in picks})}곳"),
                                 Metric(label="처방", value=f"{len(picks)}건"),
                                 Metric(label="비용 합계", value=f"{total:,.0f}원")],
                        judgments=judgments, reject_to="처방 다시 고르기를 하지 않고 갱신을 마침")
    return StepResult.next(f"처방 다시 고르기 {len(picks)}건 승인 대기", update_rx_picks=picks,
                           **{card_key(ctx.step): card.model_dump()})


def update_finish(ctx: Context) -> StepResult:
    base = _base(ctx)
    q = up.queue(ctx.store, base)
    used = {x["id"] for x in (ctx.get("update_inputs") or {}).get("news") or []} | \
        {x["id"] for x in (ctx.get("update_inputs") or {}).get("memos") or []}
    for k in ("news", "memos"):
        for x in q[k]:
            if x["id"] in used:
                x["status"], x["update_run"] = "처리됨", ctx.run_id
    for x in q["orders"]:
        if x.get("status") == "대기":
            x["status"], x["update_run"] = "처리됨", ctx.run_id
    q["problems"] = []
    ctx.store.put(base, up.QUEUE, q, step="update_finish")
    approved = [a for a in ctx.store.approvals(ctx.run_id) if a["step"] == "update_rx" and a["status"] == "approved"]
    return StepResult.finish("갱신을 마침" + (f", 처방 다시 고르기 {len(ctx.get('update_rx_picks') or [])}곳 승인" if approved else ""),
                             update_rx_approved=bool(approved))


def build_pipeline() -> Pipeline:
    return Pipeline(up.UPDATE, [
        Step("update_collect", update_collect, description="새 소식 모으기와 숫자 다시 세기", stage="갱신"),
        Step("update_decide", update_decide, description="갱신 에이전트 판단과 코드 검사", stage="갱신", llm_cache=True),
        Step("update_handoff", update_handoff, description="다른 에이전트에게 넘기기(오케스트레이터, 처방 경로)", stage="갱신",
             llm_cache=True),
        Step("update_rx", update_rx, requires_approval=True, approver=roles.LEAD, description="처방 다시 고르기 승인(승인 ②)",
             stage="갱신", on_reject="update_finish"),
        Step("update_finish", update_finish, description="대기열 정리", stage="갱신"),
    ])


def start(store: Any, runner: Any, base: str, *, by: str = "화면", watch_dir: str | None = None) -> str:
    """'새 소식 확인': 기준 실행 설정을 이어받아 갱신 실행을 만들고 돌린다(기준 실행이 승인 대기여도 기다리지 않음)."""
    bcfg = store.get_run(base)["config"]
    cfg = {"base_run": base, "assets_dir": bcfg.get("assets_dir"), "today": bcfg.get("today"),
           "llm_provider": bcfg.get("llm_provider"), "real_generated": bcfg.get("real_generated"),
           "seed": bcfg.get("seed"), "synthetic": bcfg.get("synthetic"), "started_by": by}
    if watch_dir:
        cfg["watch_dir"] = watch_dir
    cfg = {k: v for k, v in cfg.items() if v is not None}
    rid = runner.start(up.UPDATE, cfg)
    runner.run(rid)
    return rid
