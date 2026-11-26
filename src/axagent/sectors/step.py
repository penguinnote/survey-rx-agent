"""섹터 파이프라인 연결 (11/23 24부). 실행 설정 sectors가 켜진 실행에서만 부른다.

- occasions(ctx, items): 원인 코딩 단계 안에서 개인 고객 자유응답의 사용 상황을 붙인다(사람 확인은 원인 코딩 승인에 함께).
- run(ctx): 'sectors' 단계. 세부 업종 분류, 구매 단계, 업종·섹터·전체 지수, 기여, 거래처의 업종 흐름 뺀 변화를 만든다.
  업종 흐름 뺀 신호는 화면 정보로만 쓴다(26부 Olist 검증 '효과 없음'). 실행 설정 sector_signal_in_score가 참일 때만 위험 점수에 더한다.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from axagent.sectors import NEEDS_CHECK, SK, VIRTUAL_TAG, enabled, load_book
from axagent.sectors import classify as cl
from axagent.sectors import index as ix
from axagent.sectors import people as pp

PERSONAL = "개인 고객"
REAL_TASKS_ATTR = "real_tasks"                     # 일부 작업만 실제 모델로 부르는 LLM(분야 시연 DB 만들 때)


def real_for(llm: Any, task: str) -> bool:
    """이 작업을 실제 모델로 부르는가. 실제 공급자(웹 검색 가능)거나, 작업별로 실제 모델을 쓰는 LLM이면 그 작업만."""
    tasks = getattr(llm, REAL_TASKS_ATTR, None)
    if tasks is not None:
        return task in tasks
    return bool(getattr(llm, "can_web_search", False))


def occasions(ctx: Any, items: list[Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """원인 코딩 글 중 개인 고객 글의 사용 상황. (결과, 승인 카드에 붙일 메모)."""
    book = load_book(ctx.config.get("assets_dir"))
    if not book.occasions:
        return [], []
    rows = []
    for it in items:
        if (it.customer_type or "") != PERSONAL:
            continue
        rows.append({"item_id": it.item_id, "customer_code": it.customer_code or "", "text": it.text})
        for k, meta in enumerate(it.same_meta or []):          # 같은 글을 쓴 다른 사람도 같은 상황
            sid = (it.same_text or [None] * (k + 1))[k] if k < len(it.same_text or []) else None
            rows.append({"item_id": sid or f"{it.item_id}#{k}", "customer_code": meta.get("customer_code") or "",
                         "text": it.text, "same_as": it.item_id})
    if not rows:
        return [], []
    uniq = [r for r in rows if not r.get("same_as")]
    if real_for(ctx.llm, "occasion_coding"):
        coded, notes = pp.ai_occasions(uniq, book, lambda s, u: ctx.structured(pp.OccasionBatch, system=s, user=u,
                                                                                task="occasion_coding"))
    else:
        coded, notes = pp.virtual_occasions(uniq, book), []
    by = {c["item_id"]: c for c in coded}
    out = []
    for r in rows:
        base = by.get(r.get("same_as") or r["item_id"]) or {}
        out.append({**base, "item_id": r["item_id"], "customer_code": r["customer_code"]})
    n_ok = sum(1 for c in coded if c.get("code"))
    drop = sum(1 for c in coded if c.get("dropped"))
    src = VIRTUAL_TAG if not real_for(ctx.llm, "occasion_coding") else "AI"
    cnt: dict[str, int] = defaultdict(int)
    for c in coded:
        if c.get("code"):
            cnt[c.get("name") or c["code"]] += 1
    note = (f"사용 상황({src}): 개인 고객 글 {len(coded)}개 중 {n_ok}개에 붙임 · "
            + ", ".join(f"{k} {v}" for k, v in sorted(cnt.items(), key=lambda kv: -kv[1]))
            + (f" · 인용이 원문에 없어 버린 {drop}개" if drop else "") + ". 고칠 곳은 이 카드의 원인과 함께 확인")
    return out, [note] + notes


def _accounts(ctx: Any, masker: Any, names: bool) -> list[dict[str, Any]]:
    from axagent.review.reveal import Revealer

    rv = Revealer.from_artifacts(ctx.get) if names else None
    memos: dict[str, list[str]] = defaultdict(list)
    for m in ctx.get("table:sales_memos") or []:
        if m.get("customer_code") and m.get("content"):
            memos[str(m["customer_code"])].append(masker.mask_text(str(m["content"])) if masker else str(m["content"]))
    items: dict[str, set] = defaultdict(set)
    for o in ctx.get("table:orders") or []:
        if o.get("customer_code") and o.get("item"):
            items[str(o["customer_code"])].add(str(o["item"]))
    out = []
    for c in ctx.get("table:customers") or []:
        code = str(c.get("customer_code") or "")
        if not code or c.get("customer_type") == PERSONAL:
            continue
        out.append({"code": code, "customer_type": c.get("customer_type") or "",
                    "name": (rv.names.get(code) if rv else "") or "", "memos": " / ".join(memos.get(code, []))[:400],
                    "items": ", ".join(sorted(items.get(code, set())))})
    return out


def _column(ctx: Any, book: Any) -> tuple[dict[str, dict[str, Any]], str]:
    """매핑된 고객 표에 업종(섹터) 열이 있으면 그 값으로."""
    m = ctx.get("mapping") or {}
    raw = ctx.get("raw_tables") or {}
    for t in m.get("tables") or []:
        if t.get("target_table") != "customers":
            continue
        code_col = next((a["column"] for a in t.get("columns") or [] if a.get("target") == "customer_code"), None)
        src = raw.get(t.get("source_id")) or {}
        cols = list(src.get("columns") or [])
        hits = cl.header_hits(cols)
        if code_col and hits:
            idx = {c: i for i, c in enumerate(cols)}
            rows = [{c: (r[idx[c]] if idx[c] < len(r) else "") for c in cols} for r in src.get("rows") or []]
            return cl.from_column(rows, code_col, hits[0], book), hits[0]
    return {}, ""


def monthly_values(ctx: Any, unit_of_account: dict[str, str]) -> dict[str, dict[str, float]]:
    """거래처(개인 고객 포함)별 월 값. 기기 업종 거래처는 출력 매수, 나머지는 주문 금액(없으면 수량)."""
    vals: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for o in ctx.get("table:orders") or []:
        code, d = str(o.get("customer_code") or ""), str(o.get("order_date") or "")[:7]
        if not code or len(d) < 7 or unit_of_account.get(code) == "매수":
            continue
        try:
            v = float(o.get("amount")) if o.get("amount") not in (None, "") else float(o.get("quantity") or 0)
        except (TypeError, ValueError):
            continue
        vals[code][d] += v
    link = {str(r["device_id"]): str(r["customer_code"]) for r in ctx.get("table:device_links") or []
            if r.get("device_id") and r.get("customer_code")}
    for r in ctx.get("table:devices") or []:
        code = str(r.get("customer_code") or link.get(str(r.get("device_id"))) or "")
        d = str(r.get("period") or "")[:7]
        if not code or len(d) < 7 or unit_of_account.get(code) != "매수":
            continue
        try:
            vals[code][d] += float(r.get("prints") or 0)
        except (TypeError, ValueError):
            continue
    return {k: dict(v) for k, v in vals.items()}


def run(ctx: Any) -> dict[str, Any]:
    """'sectors' 단계 본문. 산출물 사전을 돌려준다(sector_assign, purchase_stages, sector_index, sector_adjusted, sector_log)."""
    from axagent.decide.prescribe import Assumptions
    from axagent.refdata import A, load_refdata

    ref = load_refdata(ctx.config.get("assets_dir"))
    book = load_book(ctx.config.get("assets_dir"))
    th = ref.th
    low = SK.get(th, SK.LOW_CONF) / 100
    log: list[str] = list(book.warnings)
    masker = ctx.masker()
    assign, col = _column(ctx, book)
    if col:
        log.append(f"고객 표의 '{col}' 열로 세부 업종을 정함(다른 이름으로 맞춤)")
    accts = [a for a in _accounts(ctx, masker, bool(ctx.config.get("sector_names_to_model"))) if a["code"] not in assign]
    if accts:
        if real_for(ctx.llm, "sector_classify"):
            names = bool(ctx.config.get("sector_names_to_model"))
            if names:                              # 회사가 동의한 경우만: 상호를 가리지 않고 보냄(메모는 이미 가린 글)
                ask = lambda s, u: ctx.llm.structured(cl.IndustryBatch, system=s, user=u, task="sector_classify", run_id=ctx.run_id)  # noqa: E731
            else:
                ask = lambda s, u: ctx.structured(cl.IndustryBatch, system=s, user=u, task="sector_classify")  # noqa: E731
            got, notes = cl.ai(accts, book, ask, low, names=names)
            log += notes
            log.append(f"거래처 {len(accts)}곳을 AI가 분류(영업 메모와 주문 품목" +
                       (", 상호" if ctx.config.get("sector_names_to_model") else ", 상호는 보내지 않음") + ")")
        else:
            got = cl.virtual(accts, book, low)
            log.append(f"거래처 {len(accts)}곳을 다른 이름 낱말로 정함({VIRTUAL_TAG})")
        assign.update(got)
    occ = pp.main_occasion(ctx.get("occasion_codes") or [])
    for c in ctx.get("table:customers") or []:            # 개인 고객: 세부 업종 = 주된 사용 상황
        code = str(c.get("customer_code") or "")
        if c.get("customer_type") != PERSONAL or not code:
            continue
        o = book.occasion(occ.get(code))
        ind = book.industry(o.name) if o else None
        assign[code] = {"industry": ind.name if ind else "", "sector": ind.sector if ind else (book.sectors_for_type(PERSONAL) or [""])[0],
                        "confidence": 0.8 if ind else 0.0, "basis": f"주된 사용 상황 {o.name}" if o else "사용 상황 글 없음",
                        "source": "사용 상황", "needs_check": ind is None, "personal": True}
    assign = cl.apply_overrides(assign, ctx.get("sector_overrides") or {}, book)
    unit_of_ind = {i.name: i.unit for i in book.industries}
    unit_of_acc = {c: unit_of_ind.get(a.get("industry"), "원") for c, a in assign.items()}
    vals = monthly_values(ctx, unit_of_acc)
    asm = Assumptions(ref, ctx.config.get("assumption_overrides"))
    price = asm.get(A.PRINT_PRICE).value
    mw = {}
    for r in book.market:
        if r["sector"] and not r["industry"]:
            mw[r["sector"]] = r["size"]
    idx = ix.build(values=vals, industry_of=index_members(assign),
                   sector_of={i.name: i.sector for i in book.industries}, unit_of=unit_of_ind, print_price=price,
                   min_industry=int(SK.get(th, SK.MIN_INDUSTRY)), min_line=int(SK.get(th, SK.MIN_LINE)),
                   market_weights=mw or None)
    months = idx["months"]
    # 구매 단계(개인 고객)
    stages = {}
    last = months[-1] if months else None
    if last:
        bought: dict[str, set] = defaultdict(set)
        for o in ctx.get("table:orders") or []:
            if o.get("customer_code") and str(o.get("order_date") or "")[:7]:
                bought[str(o["customer_code"])].add(str(o["order_date"])[:7])
        for c in ctx.get("table:customers") or []:
            code = str(c.get("customer_code") or "")
            if c.get("customer_type") == PERSONAL and code:
                stages[code] = pp.purchase_stage(sorted(bought.get(code, set())), last,
                                                 first_months=int(SK.get(th, SK.FIRST_MONTHS)),
                                                 steady_months=int(SK.get(th, SK.STEADY_MONTHS)),
                                                 lapse_months=int(SK.get(th, SK.LAPSE_MONTHS)))
    # 업종 흐름 뺀 변화(거래처만). 업종 표본이 적으면 고객 유형 흐름
    from axagent.analysis.blindspot import BlindSpotRules

    drop = BlindSpotRules.from_ref(ref).metric_drop
    types = {str(c.get("customer_code")): c.get("customer_type") for c in ctx.get("table:customers") or []}
    type_flow = {}
    for t in sorted({v for v in types.values() if v and v != PERSONAL}):
        mem = {c: vals[c] for c in vals if types.get(c) == t}
        if mem and months:
            type_flow[t] = ix.chain(mem, months)["index"]
    adjusted = adjusted_all(assign, vals, idx, type_flow, types, th, price, drop)
    n_check = sum(1 for a in assign.values() if a.get("needs_check"))
    log.append(f"분류 {len(assign)}곳 · {NEEDS_CHECK} {n_check}곳 · 업종 {len(idx['industries'])}개 · 섹터 {len(idx['sectors'])}개"
               + (f" · {len(months)}개월({months[0]}~{months[-1]})" if months else ""))
    return {"sector_assign": assign, "purchase_stages": stages, "sector_index": idx, "sector_adjusted": adjusted,
            "sector_log": log, "sector_values": vals}


def index_members(assign: dict[str, dict[str, Any]]) -> dict[str, str]:
    """지수에 넣는 거래처(25부 B: 개인 고객은 지도와 섹터 지수 비교에서 뺀다)."""
    return {c: a["industry"] for c, a in assign.items() if a.get("industry") and not a.get("personal")}


def adjusted_all(assign: dict[str, dict[str, Any]], vals: dict[str, dict[str, float]], idx: dict[str, Any],
                 type_flow: dict[str, dict[str, float]], types: dict[str, Any], th: Any, price: float, drop: float,
                 *, n: int = 3, basis: str | None = None) -> dict[str, dict[str, Any]]:
    """거래처마다 업종 흐름 뺀 변화와 평소 흔들림 판정(25부 A, measure의 같은 정의). 업종 표본이 적으면 고객 유형 흐름."""
    from axagent.sectors import measure as ms

    months = idx.get("months") or []
    basis = basis or ms.default_basis(months)
    k, full = SK.get(th, SK.SWING_K), SK.get(th, SK.ADJ_FULL) / 100
    out = {}
    for code, a in assign.items():
        if a.get("personal") or code not in vals or not months:
            continue
        ind = idx["industries"].get(a.get("industry")) or {}
        if ind and not ind.get("small"):
            flow, fbasis = ind["index"], f"업종 {a['industry']}"
        else:
            flow, fbasis = type_flow.get(types.get(code)), f"고객 유형 {types.get(code)}(업종 표본 적음)"
        acc = ms.change(vals[code], months, n, basis)
        fl = ms.change(flow, months, n, basis) if flow else None
        adj = ms.adjusted(acc, fl)
        swing, used = ms.usual_swing(vals[code], flow, months, n)
        small = ms.is_small(vals[code], months, unit_price=price if ind.get("unit") == "매수" else 1.0,
                            min_months=int(SK.get(th, SK.SMALL_MONTHS)), min_revenue=SK.get(th, SK.SMALL_REVENUE))
        v = ms.judge(adj, swing, k=k, small=small)
        out[code] = {"account": acc, "flow": fl, "adjusted": adj, "kind": ms.problem_kind(acc, fl, v, drop),
                     "basis": fbasis, "signal": ms.signal(adj, v, full), "swing": swing, "swing_months": used,
                     "state": v["state"], "s": v["s"], "small": small, "period": ms.label(n, basis)}
    return out


def recompute(store: Any, run_id: str, *, by: str) -> dict[str, Any]:
    """사람이 분류를 고친 뒤 지수를 다시 계산한다(모델 없음). 저장된 분류에 고친 값을 덮고 같은 월 값으로 다시 만든다."""
    from types import SimpleNamespace

    from axagent.decide.prescribe import Assumptions
    from axagent.refdata import A, load_refdata

    run = store.get_run(run_id)
    cfg = run["config"]
    ref = load_refdata(cfg.get("assets_dir"))
    book = load_book(cfg.get("assets_dir"))
    th = ref.th
    assign = cl.apply_overrides(store.get(run_id, "sector_assign") or {}, store.get(run_id, "sector_overrides") or {}, book)
    unit_of_ind = {i.name: i.unit for i in book.industries}
    get = lambda k: store.get(run_id, k)  # noqa: E731
    vals = monthly_values(SimpleNamespace(get=get), {c: unit_of_ind.get(a.get("industry"), "원") for c, a in assign.items()})
    price = Assumptions(ref, cfg.get("assumption_overrides")).get(A.PRINT_PRICE).value
    mw = {r["sector"]: r["size"] for r in book.market if r["sector"] and not r["industry"]}   # run()과 같게
    idx = ix.build(values=vals, industry_of=index_members(assign),
                   sector_of={i.name: i.sector for i in book.industries}, unit_of=unit_of_ind, print_price=price,
                   min_industry=int(SK.get(th, SK.MIN_INDUSTRY)), min_line=int(SK.get(th, SK.MIN_LINE)),
                   market_weights=mw or None)
    step = f"ui:{by}"
    store.put(run_id, "sector_assign", assign, step=step)
    store.put(run_id, "sector_index", idx, step=step)
    store.put(run_id, "sector_values", vals, step=step)
    store.event(run_id, "sectors", "edited", f"{by}가 세부 업종 분류를 고쳐 지수를 다시 계산함")
    return idx


__all__ = ["enabled", "occasions", "run", "real_for", "monthly_values"]
