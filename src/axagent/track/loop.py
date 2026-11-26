"""순환 잇기 (11/23 33부). 회차 사이 갱신 결과를 다음 회차 실행과 효과 측정으로 잇는다. 숫자와 판정은 모두 코드다.

A. 다음 회차 입력: 다음 회차 실행(이어 붙이기, 폴더 감시, 기준 실행을 지정한 새 실행. 모두 config base_run)이 기준 실행 사슬
   (track.append.chain)의 실행마다 붙은 갱신 실행을 읽는다(collect).
   - 새 소식과 갱신 때 들어온 영업 메모 → 다음 회차 영업 메모 표준 표(출처 '새 소식'). 근거 ID(N-001, M-005)를 글 ID로 그대로 쓴다.
     갱신 때 붙인 원인 코드는 다시 부르지 않고 그대로 쓴다.
   - 계약 해지 → 처방 대상에서 빼고 매출 지표를 '거래 멈춤'(-100%)으로. 해지 예고 → 조사 후보 점수에 가중치(설정값 표)를 더함.
   - 계약 체결 → 고객 표와 설문 대상에 넣음. 갱신 에이전트의 '다음 설문 문항 후보' → 설문 문항 고르기의 가설 후보.
   갱신 결과가 없으면 None을 돌려주고 회차 실행은 예전과 똑같이 돈다.
B. 승인된 처방(승인 ②, 회차와 갱신) → 담당 역할의 오늘 할 일(approved_rx, rx_todos). 할 일 '완료'는 실행 기록이 되어
   현장 기록과 같은 곳(기준 회차 실행의 field_actions)에 쌓인다(complete_todo). 다음 회차 회사 안 사례가 '현장 기록'으로 읽는다.
C. 효과 측정: 처방마다 출처(회차, 갱신)와 실행 여부(실행 기록이 있으면 '실행함', 없으면 '승인만').
D. 우리 처방 결과(33부 추가): 실행함 표시가 있고 다음 회차 측정이 있는 처방을 사례로 저장한다(rx_outcome_cases). 판정은 기대와
   실제 규칙: 대조군 비교가 있으면 그 차이(작은 표본이면 모름), 아니면 실제가 기대 범위 하한 이상이면 성공, 미만이면 실패,
   측정을 못 하면 모름(세지 않음). 시간 앞당기기의 가상 결과로 만든 사례는 '가상'을 붙이고 시연 실행에서만 센다.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

NEWS_SOURCE = "새 소식"
ROUND, UPDATE_SRC = "회차", "갱신"
DONE, APPROVED_ONLY, DONE_VIRTUAL = "실행함", "승인만", "실행함(가상)"
OUR_SOURCE = "우리 처방 결과"
EXEC_KIND = "실행 기록"
SUCCESS, FAIL, UNKNOWN = "성공", "실패", "모름"
WARN_WEIGHT = ("해지 예고 조사 후보 가중치", 0.3)
LOOP_QUESTIONS_MIN = 2            # 갱신 문항 후보가 M8 가설에 밀려 빠지지 않게 남겨 두는 자리
ROLE_OF_OWNER = {"영업 담당": "영업 담당자", "영업 담당자": "영업 담당자", "영업 팀장": "영업 팀장",
                 "데이터 담당": "데이터 담당자", "데이터 담당자": "데이터 담당자"}
DEFAULT_ROLE = "영업 팀장"        # 본사, 마케팅, 발송처럼 영업 역할이 아닌 담당은 영업 팀장이 챙긴다


# --------------------------------------------------------------------------- 공통


def _runs(store: Any) -> list[dict]:
    return store.list_runs(500)


def update_runs(store: Any, base: str) -> list[str]:
    from axagent.track.update import update_runs_for

    return [r for r in update_runs_for(store, base) if store.get_run(r).get("status") != "failed"
            and store.get(r, "update_outcomes") is not None]


def showcase(cfg: dict) -> bool:
    """시연 실행인가(가상 결과 사례를 셀 수 있는가). 화면의 시간 앞당기기 조건(ui.data.is_showcase_run)과 같다."""
    from axagent.llm.client import REPLAY
    from axagent.llm.demo import DEMO

    return cfg.get("llm_provider") in (DEMO, REPLAY) or bool(cfg.get("real_generated")) or bool(cfg.get("demo"))


def role_of(owner: str | None) -> str:
    return ROLE_OF_OWNER.get(str(owner or "").strip(), DEFAULT_ROLE)


def rx_key(run: str, target: str, action_id: str) -> str:
    return f"{run}|{target}|{action_id}"


# --------------------------------------------------------------------------- A. 다음 회차 입력


def collect(store: Any, base_run: str) -> dict | None:
    """기준 실행 사슬에 붙은 갱신 실행들의 결과. 없으면 None(다음 회차는 예전과 똑같이)."""
    from axagent.track.append import chain

    runs = [u for s in chain(store, base_run) for u in update_runs(store, s)]
    if not runs:
        return None
    memos, coded, seen = [], [], {}
    terminated, warned, contracts, questions = {}, {}, [], []
    for u in runs:
        inp = store.get(u, "update_inputs") or {}
        out = store.get(u, "update_outcomes") or {}
        cmap = {c["item_id"]: c for c in store.get(u, "update_coded") or [] if c.get("item_id")}
        for x in list(inp.get("news") or []) + list(inp.get("memos") or []):
            if not x.get("content") or not x.get("customer_code"):
                continue
            eid = x["id"] if x["id"] not in seen else f"{x['id']}@{u[-4:]}"     # 기준 실행이 다르면 같은 ID가 나올 수 있음
            seen[eid] = u
            kind = x.get("kind") or "영업 메모"
            memos.append({"customer_code": x["customer_code"], "memo_date": x.get("date"), "content": x["content"],
                          "_source": NEWS_SOURCE, "_row": eid, "evidence_id": eid, "source": NEWS_SOURCE,
                          "news_kind": kind, "update_run": u})
            if x["id"] in cmap:
                coded.append({**cmap[x["id"]], "item_id": eid, "kind": "영업 메모", "update_run": u})
            if kind == "계약 해지":
                terminated[x["customer_code"]] = eid
            elif kind == "해지 예고":
                warned.setdefault(x["customer_code"], []).append(eid)
            elif kind == "계약 체결":
                contracts.append({"code": x["customer_code"], "name": x.get("customer_name") or "",
                                  "customer_type": x.get("customer_type") or "", "evidence_id": eid, "date": x.get("date")})
        for t in out.get("terminated") or []:                  # 갱신 결정이 정리한 해지(새 소식 종류와 같음)
            terminated.setdefault(t, next((m["evidence_id"] for m in memos if m["customer_code"] == t
                                           and m["update_run"] == u), u))
        decs = {d["target"]: d for d in store.get(u, "update_decisions") or []}
        for q in out.get("questions") or []:
            d = decs.get(q["target"]) or {}
            questions.append({"target": q["target"], "question": q["question"], "update_run": u,
                              "evidence_ids": list(d.get("evidence_ids") or []),
                              "cause_codes": sorted({c["code"] for c in (store.get(u, "update_new_causes") or {}).get(q["target"], [])})})
    for c in terminated:
        warned.pop(c, None)
    return {"update_runs": runs, "memos": memos, "coded": coded, "terminated": terminated, "warned": warned,
            "contracts": contracts, "questions": questions}


def type_for(code: str, given: str, customers: list[dict]) -> tuple[str, str]:
    """새 계약 거래처의 고객 유형: 새 소식에 적힌 유형, 없으면 같은 코드 머리(B-, K-)를 가진 고객의 가장 많은 유형."""
    from collections import Counter

    if given:
        return given, "새 소식에 적힌 유형"
    head = code.split("-")[0] + "-" if "-" in code else code[:1]
    cnt = Counter(c.get("customer_type") for c in customers if str(c.get("customer_code") or "").startswith(head)
                  and c.get("customer_type"))
    if cnt:
        t = sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        return t, f"코드 머리 '{head}' 고객 {sum(cnt.values())}곳 중 가장 많은 유형"
    return "", "유형을 정할 수 없음"


def apply_to_tables(li: dict, out: dict[str, list[dict]], vocab: Any) -> dict:
    """build 단계: 새 소식 메모를 영업 메모 표에, 새 계약 거래처를 고객 표에. 상호는 가림 사전에 더한다(다음 회차 가림)."""
    memos = out.setdefault("sales_memos", [])
    have = {(m.get("customer_code"), m.get("content")) for m in memos}
    added_m = [m for m in li["memos"] if (m["customer_code"], m["content"]) not in have]
    memos.extend({k: v for k, v in m.items() if k not in ("update_run", "news_kind")} for m in added_m)
    custs = out.setdefault("customers", [])
    known = {str(c.get("customer_code")) for c in custs}
    added_c = []
    for c in li["contracts"]:
        if c["code"] in known:
            continue
        t, why = type_for(c["code"], c.get("customer_type") or "", custs)
        custs.append({"customer_code": c["code"], "customer_type": t, "_source": NEWS_SOURCE, "_row": c["evidence_id"]})
        known.add(c["code"])
        added_c.append({**c, "customer_type": t, "type_basis": why})
        if c.get("name") and vocab is not None:
            vocab.businesses[c["name"]] = c["code"]
    return {"memos": len(added_m), "contracts": added_c}


def prefilled_codes(li: dict | None) -> dict[str, dict]:
    """갱신 때 붙인 원인 코드(글 ID → 결과). 다음 회차 원인 코딩은 이 글을 다시 부르지 않는다."""
    return {c["item_id"]: c for c in (li or {}).get("coded") or []}


def warn_weight(th: Any) -> float:
    from axagent.track.update import th_num

    return th_num(th, WARN_WEIGHT)


def apply_to_rows(li: dict, rows: list[Any], th: Any) -> list[dict]:
    """analyze 단계: 계약 해지는 매출 지표 '거래 멈춤'(-100%), 해지 예고는 점수 가중치. 바꾼 것의 기록을 돌려준다."""
    w = warn_weight(th)
    log = []
    for r in rows:
        if r.code in li["terminated"]:
            eid = li["terminated"][r.code]
            r.metric_change, r.metric_basis = -1.0, f"계약 해지({eid})로 거래 멈춤"
            r.reasons = list(r.reasons) + [f"계약 해지({eid}): 거래 멈춤, 처방 대상에서 뺌"]
            log.append({"code": r.code, "what": "거래 멈춤", "evidence_ids": [eid]})
        elif r.code in li["warned"]:
            before = r.score
            r.score = round(r.score + w, 6)
            r.reasons = list(r.reasons) + [f"해지 예고({', '.join(li['warned'][r.code])}): 조사 후보 점수 +{w:g}(설정값 표)"]
            log.append({"code": r.code, "what": f"점수 {before:.3f} → {r.score:.3f}", "evidence_ids": li["warned"][r.code]})
    return log


def question_candidates(li: dict | None, start: int) -> list[dict]:
    out = []
    for k, q in enumerate((li or {}).get("questions") or [], start=start):
        out.append({"id": f"H{k}", "target": q["target"], "kind": "거래처", "text": q["question"],
                    "cause_codes": q.get("cause_codes") or [], "evidence_ids": q.get("evidence_ids") or [],
                    "source": "갱신 에이전트(다음 설문 문항 후보)"})
    return out


def merge_hypotheses(cands: list[dict], li: dict | None, cap: int) -> list[dict]:
    """M8 가설 뒤에 갱신 문항 후보를 붙인다. 상한 안에서 갱신 후보 자리(최대 LOOP_QUESTIONS_MIN)를 남긴다."""
    loop = question_candidates(li, len(cands) + 1)
    if not loop:
        return cands
    keep = min(len(loop), LOOP_QUESTIONS_MIN)
    head = cands[:max(0, cap - keep)]
    return head + loop[:max(keep, cap - len(head))]


# --------------------------------------------------------------------------- B. 승인된 처방 → 할 일 → 실행 기록


def approved_rx(store: Any, run: str) -> list[dict]:
    """회차 실행 하나의 승인된 처방(승인 ② 회차의 액션플랜 줄 + 이 실행을 기준으로 한 갱신 실행에서 승인된 처방)."""
    out = []
    plan = store.get(run, "action_plan") or {}
    rx = {(p["target"], p["action_id"]): p for p in store.get(run, "action_rx") or store.get(run, "prescriptions") or []}
    for i, r in enumerate(plan.get("rows") or []):
        aid = str(r.get("액션") or "").split(" ")[0]
        p = rx.get((r.get("대상"), aid)) or {}
        out.append({"source": ROUND, "run": run, "base_run": run, "target": r.get("대상"), "action_id": aid,
                    "action": r.get("액션"), "due": r.get("기한") or (p.get("numbers") or {}).get("due", ""),
                    "owner": r.get("담당"), "role": role_of(r.get("담당")), "customer_type": r.get("고객 유형"),
                    "cause_codes": p.get("cause_codes") or [], "numbers": p.get("numbers") or {}, "row": i,
                    "key": rx_key(run, r.get("대상"), aid)})
    for u in update_runs(store, run):
        if not any(a["step"] == "update_rx" and a["status"] == "approved" for a in store.approvals(u)):
            continue
        sel = {(p["target"], p.get("action_id")): p for p in (store.get(u, "update_rx_result") or {}).get("prescriptions") or []}
        for i, k in enumerate(store.get(u, "update_rx_picks") or []):
            p = sel.get((k["target"], k.get("action_id"))) or {}
            out.append({"source": UPDATE_SRC, "run": u, "base_run": run, "target": k["target"], "action_id": k.get("action_id"),
                        "action": f"{k.get('action_id')} {k.get('action_name') or ''}".strip(), "due": k.get("due") or "",
                        "owner": p.get("owner"), "role": role_of(p.get("owner")), "customer_type": p.get("customer_type"),
                        "cause_codes": k.get("cause_codes") or p.get("cause_codes") or [], "numbers": p.get("numbers") or {},
                        "row": i, "key": rx_key(u, k["target"], k.get("action_id"))})
    return out


def rx_todos(store: Any, base: str | None = None) -> list[dict]:
    """승인된 처방에서 만든 할 일(담당 역할, 거래처, 액션, 기한은 액션 기본 기한으로 코드가 센 값)."""
    out = []
    for r in _runs(store):
        if r.get("pipeline") != "survey" or (base and r["run_id"] != base):
            continue
        for x in approved_rx(store, r["run_id"]):
            done = set(store.get(x["run"], "todo_done") or [])
            key = f"{x['run']}#rx{x['row']}"
            out.append({"target": x["target"], "role": x["role"], "todo": f"{x['action']} 실행",
                        "due": x["due"] or "", "kind": f"승인 처방({x['source']})", "status": "완료" if key in done else "할 일",
                        "evidence_ids": [], "key": key, "run_id": x["run"], "base_run": x["base_run"],
                        "rx": {k: x[k] for k in ("source", "run", "target", "action_id", "action", "key")}})
    return out


def exec_records(store: Any, base: str) -> list[dict]:
    return [r for r in store.get(base, "field_actions") or [] if r.get("kind") == EXEC_KIND]


def executed_keys(store: Any, base: str) -> dict[str, dict]:
    """처방 키 → 실행 기록(완료 날짜, 완료한 사람)."""
    return {r["rx"]["key"]: r for r in exec_records(store, base) if r.get("rx")}


def complete_todo(store: Any, todo: dict, *, by: str, role: str, note: str = "", day: str | None = None) -> dict:
    """오늘 할 일 '완료' → 완료 표시와 실행 기록(거래처, 한 일, 완료 날짜, 완료한 사람, 연결된 처방). 메모 한 줄은 선택."""
    run = todo["run_id"]
    done = set(store.get(run, "todo_done") or []) | {todo["key"]}
    store.put(run, "todo_done", sorted(done), step="ui")
    base = todo.get("base_run") or run
    seg = todo.get("rx") and "-" not in str(todo["target"])
    rec = {"unit_kind": "세그먼트" if seg else "거래처", "unit": todo["target"], "group_key": "",
           "text": todo["todo"] + (f" · {note.strip()}" if note.strip() else ""), "role": role, "by": by,
           "date": day or dt.date.today().isoformat(), "result": None, "kind": EXEC_KIND, "todo_key": todo["key"],
           "note": note.strip(), "rx": todo.get("rx")}
    cur = store.get(base, "field_actions") or []
    store.put(base, "field_actions", cur + [rec], step="field_actions")
    store.event(base, None, "log", f"{by}({role})가 할 일을 완료함: {todo['target']} {todo['todo']}"
                + (f" (처방 {todo['rx']['action_id']}, {todo['rx']['source']})" if todo.get("rx") else ""))
    return rec


def rx_status(store: Any, base: str) -> dict[str, dict]:
    """처방 키 → 출처와 실행 여부(고객 상세 결정과 처방 탭, 효과 측정)."""
    ex = executed_keys(store, base)
    return {x["key"]: {**x, "executed": DONE if x["key"] in ex else APPROVED_ONLY, "record": ex.get(x["key"])}
            for x in approved_rx(store, base)}


# --------------------------------------------------------------------------- D. 우리 처방 결과 사례


def judge(lo: float | None, actual: float | None, control: dict | None = None) -> tuple[str, str]:
    """(판정, 근거). 대조군 비교가 있으면 차이로(작은 표본은 모름), 아니면 실제가 기대 범위 하한 이상이면 성공."""
    if control is not None:
        if control.get("표본 적음"):
            return UNKNOWN, f"대조군 비교 표본 적음(보낸 쪽 {control.get('보낸 쪽')}명, 대조군 {control.get('대조군')}명)"
        d = control.get("차이")
        if d is None:
            return UNKNOWN, "대조군 차이 없음"
        return (SUCCESS if d > 0 else FAIL), f"대조군 비교 차이 {d:+}"
    if lo is None or actual is None:
        return UNKNOWN, "측정 못 함"
    return (SUCCESS if actual >= lo else FAIL), f"실제 {actual:,.0f}원 {'≥' if actual >= lo else '<'} 기대 하한 {lo:,.0f}원"


def make_case(x: dict, *, run: str, round_: str | None, lo, hi, actual, verdict: tuple[str, str], virtual: bool) -> dict:
    return {"id": f"OUR-{run[-4:]}-{x['target']}-{x['action_id']}", "source": OUR_SOURCE, "cause_codes": list(x.get("cause_codes") or []),
            "action_ids": [x["action_id"]], "target": x["target"], "round": round_, "rx_source": x["source"],
            "rx_run": x["run"], "expected": {"lo": lo, "hi": hi}, "actual": actual, "result": verdict[0],
            "basis": verdict[1], "virtual": virtual}


def own_cases(store: Any, base: str | None, *, virtual_ok: bool) -> list[dict]:
    """기준 실행 사슬에 쌓인 우리 처방 결과. 가상 사례는 시연 실행(virtual_ok)에서만."""
    from axagent.track.append import chain

    if not base:
        return []
    out: dict[str, dict] = {}
    for r in chain(store, base):
        for c in store.get(r, "rx_outcome_cases") or []:
            if c.get("virtual") and not virtual_ok:
                continue
            out[c["id"]] = c
    return list(out.values())


def success_preview(cases: list[dict], own: list[dict], cause_codes: list[str], action_id: str, rule: Any) -> dict:
    """우리 처방 결과를 넣기 전과 뒤의 성공 가능성(화면 '다음 처방 때 성공 가능성')."""
    from axagent.decide.prescribe import case_stats

    a, b = case_stats(cases, cause_codes, action_id), case_stats(list(cases) + list(own), cause_codes, action_id)
    return {"before": rule.p(a), "after": rule.p(b), "before_basis": rule.basis(a), "after_basis": rule.basis(b)}


# --------------------------------------------------------------------------- C. 효과 측정(다음 회차 실제)


def actual_won(x: dict, b_row: dict | None, n_row: dict | None, ref: Any, asm: Any) -> float | None:
    """다음 회차 실제(월, 원) = (다음 회차 최근 달 수량 - 기준 실행 최근 달 수량) × 마진. 처방 기대 효과와 같은 마진 규칙."""
    from axagent.decide.prescribe import margin_item

    if not b_row or not n_row or b_row.get("metric_current") is None or n_row.get("metric_current") is None:
        return None
    a = ref.actions_by_id.get(x["action_id"])
    m = asm.get(margin_item(n_row.get("metric_table") or b_row.get("metric_table"), (a.lever if a else "") or ""))
    return round((float(n_row["metric_current"]) - float(b_row["metric_current"])) * m.value, 2)


def measure_round(store: Any, base: str, new_get: Any, ch: dict, ref: Any, asm: Any, *, run: str, round_: str | None
                  ) -> list[dict] | None:
    """changes 단계: 처방 반응에 갱신에서 승인한 처방을 더하고 출처·실행 여부를 붙인다. 실행함이고 측정이 있으면 사례로.
    갱신 처방과 실행 기록이 모두 없으면 None(예전과 똑같이)."""
    st = rx_status(store, base)
    if not any(x["source"] == UPDATE_SRC for x in st.values()) and not exec_records(store, base):
        return None
    b_by = {r["code"]: r for r in store.get(base, "blindspots") or []}
    n_by = {r["code"]: r for r in new_get("blindspots") or []}
    rows = ch["items"]["rx_response"]
    by_code = {r["code"]: r for r in rows}
    for x in st.values():
        r = by_code.get(x["target"])
        if r is None and x["source"] == UPDATE_SRC and x["target"] in n_by:
            r = {"code": x["target"], "action": x["action"], "expected_won": round((x["numbers"] or {}).get("effect_mid") or 0),
                 "actual_change": n_by[x["target"]].get("metric_change"),
                 "before_change": (b_by.get(x["target"]) or {}).get("metric_change")}
            rows.append(r)
            by_code[x["target"]] = r
        if r is None:
            continue
        srcs = set(filter(None, str(r.get("source") or "").split("·"))) | {x["source"]}
        r["source"] = "·".join(s for s in (ROUND, UPDATE_SRC) if s in srcs)
        ex = set(filter(None, str(r.get("executed") or "").split("·"))) | {x["executed"]}
        r["executed"] = DONE if DONE in ex else APPROVED_ONLY
    ch["counts"]["rx_response"] = len(rows)
    ch["total"] = sum(ch["counts"].values())
    cases = []
    for x in st.values():
        if x["executed"] != DONE:
            continue
        n = x["numbers"] or {}
        act = actual_won(x, b_by.get(x["target"]), n_by.get(x["target"]), ref, asm)
        v = judge(n.get("effect_lo"), act)
        cases.append(make_case(x, run=run, round_=round_, lo=n.get("effect_lo"), hi=n.get("effect_hi"), actual=act,
                               verdict=v, virtual=False))
    return cases


# --------------------------------------------------------------------------- 시간 앞당기기(시연)


def forward_update_rows(store: Any, run: str) -> list[dict]:
    """시간 앞당기기에 더할 갱신 승인 처방(액션플랜 줄 모양)."""
    return [{"대상": x["target"], "액션": x["action"], "출처": UPDATE_SRC, "_key": x["key"], "_x": x}
            for x in approved_rx(store, run) if x["source"] == UPDATE_SRC]


def exec_label(key: str, virtual_ran: bool | None, ex: dict) -> str:
    if key in ex:
        return DONE
    return DONE_VIRTUAL if virtual_ran else APPROVED_ONLY


def forward_cases(store: Any, run: str, tf: dict) -> list[dict]:
    """시간 앞당기기 결과로 만든 우리 처방 결과(모두 '가상'). 실행함(실행 기록 또는 가상 실행)이고 결과가 있는 처방만."""
    from axagent.decide.followup import PERSONAL

    ex = executed_keys(store, run)
    xs = {x["key"]: x for x in approved_rx(store, run)}
    ran = {(e["대상"], e["액션"], e.get("출처") or ROUND): e.get("실행") for e in tf.get("executed") or []}
    plan_rows = {(r.get("대상"), r.get("액션")): r for r in (store.get(run, "action_plan") or {}).get("rows") or []}
    ctl = tf.get("control")
    round_ = (store.get(run, "summary_list") or {}).get("diagnosis_round")
    out = []
    for e in tf.get("effects") or []:
        src = e.get("출처") or ROUND
        aid = str(e["액션"]).split(" ")[0]
        key = rx_key(run if src == ROUND else (e.get("_run") or run), e["대상"], aid)
        x = xs.get(key) or next((v for v in xs.values() if v["target"] == e["대상"] and v["action_id"] == aid
                                 and v["source"] == src), None)
        if x is None or exec_label(x["key"], ran.get((e["대상"], e["액션"], src)), ex) == APPROVED_ONLY:
            continue
        pr = plan_rows.get((e["대상"], e["액션"])) or {}
        control = ctl if (src == ROUND and ctl and pr.get("고객 유형") == PERSONAL and pr.get("실행 방식") == "발송") else None
        v = judge(e.get("_lo"), e.get("_v"), control)
        out.append(make_case(x, run=run, round_=round_, lo=e.get("_lo"), hi=e.get("_hi"), actual=e.get("_v"),
                             verdict=v, virtual=True))
    return out
