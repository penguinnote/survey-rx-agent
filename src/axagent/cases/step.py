"""사례 조사 단계 (8부). 원인 확정과 분석 뒤, 오케스트레이터 앞. 실패해도 파이프라인을 멈추지 않고 '사례 조사 실패'로 둔다.

파이프라인 단계(breakthrough)와 명령(axagent cases RUN)이 같은 함수(run_cases)를 쓴다. 결과는 산출물 'breakthrough'에 둔다(사례집 'cases'와 다른 이름).
"""

from __future__ import annotations

import time
from datetime import date
from typing import Any

from pydantic import BaseModel

from axagent.analysis import risk as rk
from axagent.cases import groups as gp
from axagent.cases import internal as ic
from axagent.cases import market as mk

STEP_FAILED = "사례 조사 실패"


class InternalLine(BaseModel):
    line: str


INTERNAL_SYS = ("아래 사실 목록만 보고 영업 팀장이 읽을 한 줄(60자 안팎)을 쓴다. 회복한 거래처에서 함께 나타난 변화를 적는다. "
                "사실 목록에 없는 숫자, 원인 단정('때문에', '덕분에'), 약속은 쓰지 않는다.")


def field_records(store: Any) -> list[dict]:
    """모든 실행의 '우리가 실제로 한 일' 기록(현장 기록). 다음 실행의 회사 안 사례에 출처로 쓴다."""
    out = []
    for r in store.list_runs(200):
        for x in store.get(r["run_id"], "field_actions") or []:
            out.append({**x, "run_id": r["run_id"]})
    return out


def _types(rows: list[dict], customers: list[dict]) -> dict[str, str]:
    t = {str(c.get("customer_code")): c.get("customer_type") or "" for c in customers or []}
    for r in rows:
        t.setdefault(r["code"], r.get("customer_type") or "")
    return t


def run_cases(*, store: Any, run_id: str, get: Any, llm: Any, ref: Any, rules: Any, masker: Any = None,
              refresh: bool = False, limit: int | None = None, only: list[str] | None = None,
              check_link: Any = None, openalex_fn: Any = None, min_group: int | None = None,
              base: dict | None = None, today: Any = None, market: bool = True) -> dict[str, Any]:
    """묶음, 시장 사례, 회사 안 사례. get(key)는 실행 산출물 읽기."""
    from axagent.boundary.guard import Guard
    from axagent.llm.budget import BudgetExceeded
    from axagent.refdata import K

    t0 = time.time()
    th = ref.th
    rows = get("blindspots") or []
    causes = get("cause_codes") or []
    customers = get("table:customers") or []
    orders = get("train:orders") or []
    codebook = {c.code_id: c.name for c in ref.cause_codes}
    g = gp.build_groups(rows, causes, customers, orders, drop=rules.metric_drop, codebook=codebook,
                        min_size=min_group or th.int(K.CASE_MIN_GROUP), cap=th.int(K.CASE_MAX_GROUPS),
                        group_drop=th.ratio(K.CASE_GROUP_DROP))
    todo = [x for x in g["groups"] if x["investigate"] and (not only or x["gid"] in only)]
    if limit is not None:
        todo = todo[:limit]
    # 방안 1. 시장 사례
    vocab = getattr(masker, "vocab", None)
    banned = mk.banned_terms(codes=[r["code"] for r in rows] + [str(c.get("customer_code")) for c in customers],
                             names=sorted(getattr(vocab, "names", set()) | set((getattr(vocab, "businesses", {}) or {}).keys())
                                          | getattr(vocab, "addresses", set())),
                             pseudonyms=list((getattr(vocab, "businesses", {}) or {}).values()))
    answers = [str(r.get("answer") or "") for r in get("train:responses") or get("table:responses") or []
               if r.get("answer") and not str(r.get("answer")).strip().isdigit()]
    guard = Guard(ref.banned)
    market_on = market
    market: dict[str, dict] = {}
    reuse = _fresh_base_market(base, todo, th.int(K.CASE_STALE_DAYS), today)    # 9부: 기준 실행 결과가 새것이면 다시 찾지 않음
    for x in todo:
        if not market_on:                          # 실행 설정으로 시장 사례를 찾지 않음(18부 고정본: 실행 I만 실제 검색)
            market[x["gid"]] = {"gid": x["gid"], "key": x.get("key"), "status": mk.OFF, "notes": [mk.OFF],
                                "sources": [], "cases": [], "links": {}}
            continue
        if x["gid"] in reuse:
            market[x["gid"]] = reuse[x["gid"]]
            continue
        try:
            kw = {}
            if check_link:
                kw["check_link"] = check_link
            if openalex_fn:
                kw["openalex_fn"] = openalex_fn
            market[x["gid"]] = mk.investigate(x, llm=llm, run_id=run_id, guard=guard, banned=banned, responses=answers,
                                              refresh=refresh, review_model=llm.resolve("review")[0]
                                              if hasattr(llm, "resolve") else None,
                                              max_queries=th.int(K.CASE_MAX_QUERIES),
                                              old_years=th.int(K.CASE_OLD_YEARS),
                                              max_search_calls=th.int(K.CASE_MAX_SEARCH_CALLS),
                                              cost_cap=th.num(K.CASE_COST_CAP), **kw)
        except BudgetExceeded as e:
            market[x["gid"]] = {"gid": x["gid"], "status": mk.FAILED, "notes": [f"비용 상한: {str(e)[:160]}"]}
        except Exception as e:  # 네트워크, 모델 실패: 그 묶음만 조사 실패
            market[x["gid"]] = {"gid": x["gid"], "status": mk.FAILED, "notes": [f"{type(e).__name__}: {str(e)[:160]}"]}
    # 방안 2. 회사 안의 회복 사례
    sales = rk.sales_data(orders, get("train:devices") or [], get("table:device_links") or [])
    types = _types(rows, customers)
    events, ev_stats = ic.drop_events(sales, sorted(sales.monthly), types, drop=rules.metric_drop,
                                      quarters=th.int(K.RECOVERY_QUARTERS), ratio=th.ratio(K.RECOVERY_RATIO))
    mc = gp.main_causes(causes)
    acc_cause = {code: mc.get(code, gp.NO_CAUSE) for code in sales.monthly}
    recs = field_records(store) if store is not None else []
    field_codes = {str(r["unit"]) for r in recs if r.get("unit_kind") == "거래처"}
    t = None
    if sales.last_month:
        nxt = rk.shift(sales.last_month, 1)
        t = date(int(nxt[:4]), int(nxt[5:7]), 1)
    internal: dict[str, dict] = {}
    for x in todo:
        try:
            r = ic.for_group(x, events, orders, get("train:responses") or [], sales=sales, t=t, causes=acc_cause,
                             field_codes=field_codes, quarters=th.int(K.RECOVERY_QUARTERS))
            r["field_records"] = [f for f in recs if f.get("unit") in (x["gid"], x["key"])
                                  or (f.get("unit_kind") == "묶음" and f.get("group_key") == x["key"])]
            r["line"] = _internal_line(r, llm, run_id)
            internal[x["gid"]] = r
        except Exception as e:
            internal[x["gid"]] = {"gid": x["gid"], "status": STEP_FAILED, "facts": [], "notes": [f"{type(e).__name__}: {e}"],
                                  "caveat": ic.CAVEAT}
    # 같은 입력이면 같은 산출물(결정성 시험): 시각은 넣지 않는다. 출처마다 가져온 날짜(fetched_at)는 시장 사례 안에 있다
    del t0
    return {**g, "market": market, "internal": internal, "events": ev_stats,
            "virtual": not getattr(llm, "can_web_search", False)}


def _fresh_base_market(base: dict | None, todo: list[dict], stale_days: int, today: Any = None) -> dict[str, dict]:
    """기준 실행의 같은 묶음 시장 사례가 '시장 사례 다시 찾기 일수'보다 새것이면 그대로 쓴다(새 사례 표시는 달라진 점에서).
    오래됐으면 다시 찾는다. 조사 실패나 가상 모드였던 결과는 다시 찾는다."""
    if not base:
        return {}
    today = today or date.today()
    old = {m.get("key"): m for m in (base.get("market") or {}).values() if m.get("status") in (mk.FOUND, mk.WEAK)}
    out = {}
    for x in todo:
        m = old.get(x["key"])
        if not m:
            continue
        dates = [s.get("fetched_at") for s in m.get("sources") or [] if s.get("fetched_at")]
        if not dates:
            continue
        age = (today - date.fromisoformat(min(dates))).days
        if age <= stale_days:
            out[x["gid"]] = {**m, "gid": x["gid"], "reused_from_base": True, "age_days": age}
    return out


def _internal_line(r: dict, llm: Any, run_id: str | None) -> dict | None:
    """AI는 사실 목록만 받는다. 한 줄 속 숫자가 사실 목록에 없으면 막는다. 가상 모델이면 코드 한 줄."""
    facts = r.get("facts") or []
    if not facts:
        return None
    if not getattr(llm, "can_web_search", False):
        return {"text": ic.template_line(facts), "by": "코드(가상 모드)", "blocked": False}
    out = llm.structured(InternalLine, system=INTERNAL_SYS, user="사실 목록\n" + ic.facts_text(facts), task="cases_internal",
                         run_id=run_id)
    ok, bad = ic.numbers_ok(out.line, facts)
    if not ok:
        return {"text": "", "by": "AI", "blocked": True, "why": f"사실 목록 밖 숫자 {bad}"}
    return {"text": out.line.strip(), "by": "AI", "blocked": False}


def summarize(cases: dict | None) -> str:
    if not cases:
        return "사례 조사 없음"
    m = cases.get("market") or {}
    st: dict[str, int] = {}
    for v in m.values():
        st[v.get("status", "")] = st.get(v.get("status", ""), 0) + 1
    return (f"묶음 {len(cases.get('groups') or [])}개, 조사 {len(cases.get('investigate') or [])}개"
            + (f" (시장 사례: {', '.join(f'{k} {n}' for k, n in st.items())})" if st else ""))
