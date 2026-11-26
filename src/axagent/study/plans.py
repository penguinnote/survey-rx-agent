"""⑤ 다음 질문과 실행안 비교, 결정 (설계 A-9, 실행 흐름도 A-13).

후속 질문 카드는 ④의 경고와 새 단서에서 온다(문항은 규칙 문항, P2에서 AI 제안).
실행안은 코드가 조합하고 값을 붙인다(비용, 일정, 예상 노출과 참여, 근거 강도 넷, 측정 방법, 위험). AI는 추천 이유만.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from datetime import date, timedelta
from typing import Any

from axagent.study import assets as A
from axagent.study import survey as S
from axagent.study.report import CONFIRM, HOLD, NONE, strength
from axagent.study.stats import Rate, mde, pct

SCALES = ("소", "중", "대")
SORTS = ("근거 강도", "도달 효율", "비용 낮은 순", "기대 매출")
LEVEL = {CONFIRM: 2, HOLD: 1, NONE: 0}
PHASES = ("알리기", "참여", "후기 확산", "사후 조사")
PHASE_METRIC = {"알리기": "노출 수", "참여": "참여 수", "후기 확산": "브랜드명(인스탁스)이 들어간 긍정 후기 수", "사후 조사": "인스탁스 최초 상기율"}
DECISIONS = ("채택", "수정 후 채택", "보류", "제외")


# --------------------------------------------------------------------------- 후속 질문
def need_n(p: float = 0.5) -> int:
    """판단 보류를 풀 응답 수: 30명 이상이고 Wilson 반폭 15%p 이하가 되는 가장 작은 수(최악 p=0.5)."""
    n = 30
    while Rate(round(p * n), n).short:
        n += 1
    return n


def followups(m: dict, questions: list[dict], *, llm=None, cfg: dict | None = None, extra: list[dict] | None = None,
              snapshot: dict | None = None) -> list[dict]:
    """경고와 새 단서에서 후속 질문 카드. llm이 있으면 문항 카드는 AI 제안(study_question)을 먼저 쓰고, ② 검사에 막히면 규칙 문항."""
    cards = []
    for src in m["warnings"] + m["clues"]:
        f = src.get("follow")
        if not f:
            continue
        sid = src.get("wid") or src.get("nid")
        card = {"fid": f"FU-{sid}", "source": sid, "source_kind": src["kind"], "title": src["title"], "detail": src.get("detail", ""),
                "n": len(src.get("ids") or []), "quotes": src.get("quotes") or [], "type": f["type"], "status": "제안",
                "author": "규칙 문항"}
        if f["type"] == "문항":
            q = {**f["question"], "source": A.AI, "added": True}
            if llm is not None and cfg is not None:
                try:
                    from axagent.study import ai

                    ctx = (f"경고 '{src['kind']}': {src['title']}. {src.get('detail', '')}. 대상: {f['question'].get('audience', '전원')}. "
                           f"이 판단 보류를 다음 주 설문으로 확인할 문항 하나.")
                    aq = ai.propose_question(llm, ctx, qid=f["question"]["qid"], cfg=cfg, base=questions, study_id=m.get("study_id", ""))
                    if aq:
                        aq.update({"condition": f["question"].get("condition", []), "audience": f["question"].get("audience", "전원")})
                        q, card["author"] = aq, f"AI 작성 · {aq.get('model', '')}"
                except Exception:  # noqa: BLE001  캐시에 없으면 저장해 둔 AI 문항, 없으면 규칙 문항
                    sq = ((snapshot or {}).get("followups") or {}).get(card["fid"])
                    if sq:
                        q, card["author"] = sq, f"AI 작성 · {sq.get('model', '')} · 저장한 문항({(snapshot or {}).get('n')}건 기준)"
            q.setdefault("why", f"{src['kind']} 확인")
            q.setdefault("uses", {"metric": "후속 질문", "roles": ["브랜딩"]})
            ps = S.paths(questions + [q])
            card.update({"question": q, "resolves": f"{src['kind']} 판단 보류", "need": need_n(),
                         "length": {"max_n": max(p["n"] for p in ps), "max_seconds": max(p["seconds"] for p in ps)},
                         "why": f"{src['kind']}에서 나온 질문. 다음 버전 설문에 넣어 확인"})
        elif f["type"] == "추가 모집":
            card.update({"segment": f.get("segment"), "need": f.get("need") or need_n(), "touchpoint": f.get("touchpoint"),
                         "why": f"부족한 고객층 응답을 {f.get('need') or need_n()}명 더 받으면 판단 보류가 풀림"})
        elif f["type"] == "사전":
            g = src.get("guess") or {}
            card.update({"term": f["term"], "brand": f.get("brand") or f["term"], "kind": f.get("kind") or "브랜드",
                         "why": (f"AI 후보 {g.get('brand')}({g.get('kind')}) · {g.get('why', '')}. " if g else "")
                         + "사람이 확인하면 브랜드 사전 다음 버전에 들어감",
                         "author": f"AI 작성 · {g.get('model', '')}" if g else card["author"]})
        cards.append(card)
    return cards + list(extra or [])


def decide_followup(ss, study_id: str, card: dict, decision: str, *, by: str, reason: str = "", edited: dict | None = None,
                    now: float | None = None) -> dict:
    """채택, 수정, 보류(이유 필수). 채택한 문항은 다음 버전 초안에 들어가고 ② 검사를 다시 통과해야 공개."""
    if decision == "보류" and not reason.strip():
        raise ValueError("보류는 이유가 필요함")
    rec = {"fid": card["fid"], "source": card["source"], "decision": decision, "by": by, "reason": reason,
           "question": edited or card.get("question"), "type": card["type"], "card": card}
    ss.put(study_id, "followup_decision", rec, by=by, now=now)
    from axagent.study import decisions as R

    if card.get("source") != "근거 서랍":           # 근거 서랍 채택은 근거 서랍이 한 번 기록함(두 번 남기지 않음)
        R.log_decision(study_id, "⑤ 후속 질문", card.get("title") or card["fid"], decision, reason=reason,
                       before=(card.get("question") or {}).get("text", ""), after=(edited or {}).get("text", "") if edited else "", at=now)
    if decision in ("채택", "수정") and card["type"] == "문항":
        st = ss.get(study_id)
        last = ss.latest_version(study_id)
        qs = [q for q in (last["questions"] if last else S.build_draft(st["config"]))]
        q = {**(edited or card["question"]), "added": True, "source": A.AI if decision == "채택" else A.STAFF,
             "from_warning": card["source"]}
        if q["qid"] not in {x["qid"] for x in qs}:
            qs.append(q)
        if last and last["published_at"] is not None:
            q["added_version"] = last["version"] + 1
        ss.save_version(study_id, qs, note=f"후속 질문 {q['qid']} 채택({card['source']})", now=now)
    if decision in ("채택", "수정") and card["type"] == "사전":
        cur = ss.get_art(study_id, "brand_dict") or {"rows": []}
        ed = edited or {}
        cur["rows"].append({"term": card["term"], "brand": ed.get("brand") or card.get("brand") or card["term"],
                            "kind": ed.get("kind") or card.get("kind") or "브랜드", "version": len(cur["rows"]) + 2})
        ss.put(study_id, "brand_dict", cur, by=by, now=now)
    ss.log(study_id, "후속 질문", f"{card['fid']} {decision}" + (f" · {reason}" if reason else ""), by=by, now=now)
    return rec


# --------------------------------------------------------------------------- 실행안
def _assume(over: dict | None) -> dict:
    a = {k: v["value"] for k, v in A.assumptions().items()}
    a.update({k: v for k, v in (over or {}).items() if not k.startswith("단가:") and not k.startswith("참여율:")})
    return a


def _comp(c: dict, over: dict | None) -> dict:
    c = dict(c)
    o = over or {}
    if f"단가:{c['name']}" in o and o[f"단가:{c['name']}"] is not None:
        c["unit_cost"] = float(o[f"단가:{c['name']}"])
    if f"참여율:{c['name']}" in o and o[f"참여율:{c['name']}"] is not None:
        c["rate"] = float(o[f"참여율:{c['name']}"])
    return c


def materials(m: dict, rep: dict, role: str = "브랜딩 마케터") -> dict:
    return {"targets": m["map"]["targets"][:2], "messages": [x for x in rep["messages"] if x.get("status") == "채택"] or rep["messages"][:1],
            "touchpoints": m["segment_touchpoints"], "participation": m["branch"].get("N2", []), "exposure": m["exposure"]}


# C-추가20: 정보 접점 보기 이름을 구성 요소의 짧은 접점 이름으로 맞춘다
TP_ALIAS = {"포털 검색": "포털 검색", "SNS": "인스타그램",
            "온라인 카페·커뮤니티": "온라인 커뮤니티", "영상 플랫폼": "유튜브와 숏폼",
            "지인 추천": "지인", "매장 방문": "매장"}


def tp_name(option: str) -> str:
    return TP_ALIAS.get(option, option)


def combine(m: dict, rep: dict, cfg: dict, *, role: str = "브랜딩 마케터", staff_targets: list[str] | None = None,
            staff_channels: list[str] | None = None, messages: list[dict] | None = None, over: dict | None = None,
            decided_at: str | None = None, limit: int | None = None) -> list[dict]:
    """조합 규칙: 타깃(기회 타깃 최대 둘 + 담당자 상자) × 채택 메시지 × 채널과 맞는 참여 방식 × 예산 규모 셋. 최대 50개."""
    comps = [_comp(c, over) for c in A.components(cfg["business"], role)]
    chans = [c for c in comps if c["kind"] == "채널"]
    parts = [c for c in comps if c["kind"] == "참여 방식"]
    targets = list(dict.fromkeys(m["map"]["targets"][:2] + list(staff_targets or [])))
    msgs = messages if messages is not None else ([x for x in rep["messages"] if x.get("status") == "채택"] or rep["messages"][:1])
    limit = limit or int(A.setting_num("실행안 후보 상한", 50))
    out = []
    for t in targets:
        tp = sorted(m["segment_touchpoints"].get(t) or _tp_for(m, t), key=lambda r: -(r["p"] or 0))
        top = [tp_name(r["option"]) for r in tp[:3]]
        t_ch = [c for c in chans if set(c["touchpoints"]) & set(top)] + [c for c in chans if c["name"] in (staff_channels or [])]
        t_ch = list({c["name"]: c for c in t_ch}.values())
        state = t.split("|")[0]
        for msg in msgs:
            for p in parts:
                fit = [c for c in t_ch if c["name"] in p["fit_channels"]]
                if not fit or (p["segments"] and not any(s in state for s in p["segments"])):
                    continue
                for sc in SCALES:
                    out.append(compute({"target": t, "message": msg, "channels": [c["name"] for c in fit], "participation": p["name"],
                                        "scale": sc, "role": role, "origin": "AI 안"}, m, cfg, over=over, decided_at=decided_at))
    out = sort_plans(out, "근거 강도")[:limit]
    for i, p in enumerate(out, 1):
        p["pid"] = f"P{i:02d}"
    return out


def _tp_for(m: dict, target: str) -> list[dict]:
    return m["touchpoints"]


def _comp_by_name(cfg: dict, role: str, over: dict | None) -> dict[str, dict]:
    return {c["name"]: _comp(c, over) for c in A.components(cfg["business"])}


def compute(plan: dict, m: dict, cfg: dict, *, over: dict | None = None, decided_at: str | None = None) -> dict:
    """안마다 붙는 값(코드). 비용(측정 비용 포함), 일정, 예상 노출과 참여(가정), 기대 매출(가정값이 있을 때),
    근거 강도 넷, 측정 방법, 위험, 실행 흐름도."""
    a = _assume(over)
    revenue_source = "담당자 입력"
    from axagent.study import sales as SL

    for k, v in SL.assumption_values(cfg).items():          # 판매 자료(가상)를 켜면 객단가와 구매 전환율을 판매 자료에서(직접 넣은 값이 먼저)
        if a.get(k) is None and (over or {}).get(k) is None:
            a[k] = v
            revenue_source = SL.SOURCE
    comps = _comp_by_name(cfg, plan.get("role", "브랜딩 마케터"), over)
    sc = plan["scale"]
    lines, reach = [], 0.0
    unknown = []
    for name in plan["channels"] + ([plan["participation"]] if plan.get("participation") else []):
        c = comps.get(name)
        if c is None:
            unknown.append(name)
            continue
        qty = c["qty"][sc]
        cost = max(c["min_spend"], c["unit_cost"] * qty)
        if c["kind"] == "채널":
            r = qty * (c["reach_per_unit"] or 0)
            reach += r
        lines.append({"name": name, "kind": c["kind"], "stage": c["stage"], "qty": qty, "qty_unit": c["qty_unit"],
                      "unit_cost": c["unit_cost"], "cost": cost, "source": c["source"], "prep": c["prep_days"]})
    part = comps.get(plan.get("participation") or "")
    cap = part["qty"][sc] if part else 0
    rate_p = part["rate"] if part and part["rate"] is not None else 0
    joined = min(cap, reach * rate_p / 100) if part else 0
    wid = (a.get("노출 범위 폭") or 30) / 100
    post_n = int(a.get("사후 조사 응답 수") or 300)
    meas = post_n * (a.get("외부 조사 응답 단가") or 0)
    spend = sum(x["cost"] for x in lines)
    total = spend + meas
    # 일정
    d0 = date.fromisoformat(decided_at or _decision_day(cfg))
    prep = max([x["prep"] for x in lines] or [0])
    start = d0 + timedelta(days=prep)
    run = int(a.get("집행 기간") or 14)
    end = start + timedelta(days=run - 1)
    post = end + timedelta(days=int(a.get("사후 조사 시점") or 10))
    judge_day = post + timedelta(days=6)
    deadline = cfg.get("campaign_end")
    over_days = (end - date.fromisoformat(deadline)).days if deadline and end > date.fromisoformat(deadline) else 0
    # 기대 매출(객단가와 전환율이 있을 때만)
    aov, conv = a.get("객단가"), a.get("구매 전환율")
    revenue = None
    if aov and conv:
        revenue = {"lo": joined * (1 - wid) * conv / 100 * aov, "mid": joined * conv / 100 * aov, "hi": joined * (1 + wid) * conv / 100 * aov}
    # 근거 강도 넷
    box = next((b for b in m["map"]["boxes"] if b["key"] == plan["target"]), None)
    ev_t = strength(box["recall"]) if box else NONE
    msg = plan.get("message") or {}
    ev_m = (CONFIRM if msg.get("n_basis", 0) >= 30 else HOLD) if msg.get("quote_id") or msg.get("basis") else NONE
    tp_rows = m["segment_touchpoints"].get(plan["target"]) or []
    ch_levels = []
    for name in plan["channels"]:
        c = comps.get(name)
        rs = [r for r in tp_rows if c and tp_name(r["option"]) in c["touchpoints"]]
        ch_levels.append(max([LEVEL[strength(r)] for r in rs] or [0]))
    ev_c = {2: CONFIRM, 1: HOLD, 0: NONE}[max(ch_levels or [0])]
    ev_p = NONE
    if part and part.get("evidence_option"):
        qid, opt = part["evidence_option"].split(":", 1)
        rows = [r for r in m.get("box_branch", {}).get(plan["target"], {}).get(qid, [])] or m["branch"].get(qid, [])
        r = next((x for x in rows if x["option"] == opt), None)
        if r and r["den"]:
            ev_p = CONFIRM if strength(r) == CONFIRM and r["num"] >= 10 else HOLD
    ev = {"타깃": ev_t, "메시지": ev_m, "채널": ev_c, "참여 방식": ev_p}
    base = m["metrics"]["recall"]
    # C-추가20 4장: 분모는 즉석카메라를 아는 비노출 응답이라 회당 모집 수 × 아는 비율로 감지 한계를 다시 잰다
    aware = (m.get("aware_share") or 1.0)
    eff_n = max(1, round(post_n * aware))
    md = mde(base["p"] or cfg.get("base_rate", 0.14), eff_n)
    measure = {"baseline": {k: base[k] for k in ("num", "den", "p", "lo", "hi")}, "post_n": post_n, "eff_n": eff_n, "aware_share": aware,
               "cost": meas,
               "rule": "차이의 95% 구간 하한이 0보다 크면 상승, 상한이 0보다 작으면 하락, 0을 포함하면 판단 불가",
               "mde": md, "target_delta": cfg.get("target_delta", 0.08), "post_day": post.isoformat(), "judge_day": judge_day.isoformat()}
    risks = []
    for k, v in ev.items():
        if v != CONFIRM:
            risks.append(f"{k} 근거 {v}")
    if total and meas / total > 0.1:
        risks.append(f"측정 비용 비중 {pct(meas / total, 0)}")
    if over_days > 0:
        risks.append(f"일정이 캠페인 종료일을 {over_days}일 넘음")
    if cfg.get("campaign_start") and start > date.fromisoformat(cfg["campaign_start"]):
        risks.append("준비 기간 때문에 캠페인 시작일보다 늦게 시작")
    if any(w["kind"] == "접점 쏠림" for w in m["warnings"]):
        risks.append("노출 접점 쏠림")
    if unknown:
        risks.append(f"목록 밖 요소 {', '.join(unknown)}(단가 없음)")
    plan = dict(plan)
    plan.update({"lines": lines, "unknown": unknown, "spend": spend, "measure_cost": meas, "cost": total,
                 "reach": {"lo": reach * (1 - wid), "mid": reach, "hi": reach * (1 + wid)},
                 "joined": {"lo": joined * (1 - wid), "mid": joined, "hi": joined * (1 + wid)},
                 "efficiency": reach / total if total else 0, "revenue": revenue, "revenue_source": revenue_source if revenue else "",
                 "schedule": {"decided": d0.isoformat(), "prep_days": prep, "start": start.isoformat(), "end": end.isoformat(),
                              "post": post.isoformat(), "judge": judge_day.isoformat(), "over_days": over_days, "deadline": deadline},
                 "evidence": ev, "evidence_score": sum(LEVEL[v] for v in ev.values()), "measure": measure, "risks": risks,
                 "has_measure": bool(post_n and meas >= 0), "assumed": True})
    plan["flow"] = flow(plan)
    return plan


def _decision_day(cfg: dict) -> str:
    d = S.dates(cfg)
    return (date.fromisoformat(d[-1]) + timedelta(days=1)).isoformat()


def flow(plan: dict) -> dict:
    """실행 흐름도(A-13): 단계 넷(알리기, 참여, 후기 확산, 사후 조사), 날짜 축, 단계별 요소·비용 비중·볼 지표. AI 관여 없음."""
    s = plan["schedule"]
    start, end = date.fromisoformat(s["start"]), date.fromisoformat(s["end"])
    run = (end - start).days + 1
    spans = {"알리기": (start, start + timedelta(days=max(1, int(run * 0.6)) - 1)),
             "참여": (start + timedelta(days=int(run * 0.25)), end),
             "후기 확산": (start + timedelta(days=int(run * 0.5)), end + timedelta(days=7)),
             "사후 조사": (date.fromisoformat(s["post"]), date.fromisoformat(s["judge"]))}
    total = plan["cost"] or 1
    phases = []
    for ph in PHASES:
        items = [x for x in plan["lines"] if x["stage"] == ph]
        cost = sum(x["cost"] for x in items) if ph != "사후 조사" else plan["measure_cost"]
        a, b = spans[ph]
        phases.append({"phase": ph, "start": a.isoformat(), "end": b.isoformat(), "items": [x["name"] for x in items] or
                       (["사후 외부 조사"] if ph == "사후 조사" else []), "cost": cost, "share": cost / total,
                       "metric": PHASE_METRIC[ph]})
    deadline = s.get("deadline")
    over = None
    if deadline and date.fromisoformat(s["end"]) > date.fromisoformat(deadline):
        over = {"from": (date.fromisoformat(deadline) + timedelta(days=1)).isoformat(), "to": s["end"], "days": s["over_days"]}
    return {"prep": {"start": s["decided"], "end": (start - timedelta(days=1)).isoformat(), "days": s["prep_days"]},
            "run": {"start": s["start"], "end": s["end"]}, "post": s["post"], "judge": s["judge"], "phases": phases,
            "over": over, "axis": {"start": s["decided"], "end": s["judge"]}}


def flow_text(f: dict) -> str:
    return " · ".join(f"{p['phase']} {p['start'][5:]}~{p['end'][5:]}" for p in f["phases"])


def filter_plans(plans: list[dict], *, budget: float | None = None, finish_by: str | None = None, targets: list[str] | None = None,
                 channels: list[str] | None = None, participation: list[str] | None = None, goal: str | None = None) -> list[dict]:
    out = []
    for p in plans:
        if budget is not None and p["cost"] > budget:
            continue
        if finish_by and p["schedule"]["end"] > finish_by:
            continue
        if targets and p["target"] not in targets:
            continue
        if channels and not set(p["channels"]) <= set(channels):
            continue
        if participation and p.get("participation") not in participation:
            continue
        if goal == "매출" and not p.get("revenue"):
            continue
        out.append(p)
    return out


def sort_key(p: dict, how: str) -> tuple:
    if how == "도달 효율":
        return (-p["efficiency"], p["cost"], p.get("pid", ""))
    if how == "비용 낮은 순":
        return (p["cost"], -p["evidence_score"], p.get("pid", ""))
    if how == "기대 매출":
        return (-(p["revenue"]["mid"] if p.get("revenue") else -1), p["cost"], p.get("pid", ""))
    return (-p["evidence_score"], -p["efficiency"], p["cost"], p.get("pid", ""))


def sort_plans(plans: list[dict], how: str = "근거 강도") -> list[dict]:
    out = sorted(plans, key=lambda p: sort_key(p, how))
    for i, p in enumerate(out, 1):
        p["rank"] = i
    return out


def sensitivity(plans: list[dict], m: dict, cfg: dict, how: str, over: dict | None = None, top: int = 3) -> list[dict]:
    """순위를 바꾸는 가정과 경계값. 상위 안의 요소 단가와 참여율, 외부 조사 단가를 배수로 바꿔 1위와 2위가 바뀌는 첫 값을 찾는다."""
    if len(plans) < 2:
        return []
    cur = sort_plans([dict(p) for p in plans], how)
    a, b = cur[0], cur[1]
    names = sorted({x["name"] for p in (a, b) for x in p["lines"]})
    cands = [(f"참여율:{n}", n) for n in names if any(x["name"] == n and x["kind"] == "참여 방식" for p in (a, b) for x in p["lines"])]
    cands += [(f"단가:{n}", n) for n in names]
    comps = {c["name"]: c for c in A.components(cfg["business"])}
    out = []
    for key, n in cands:
        base = (comps[n]["rate"] if key.startswith("참여율") else comps[n]["unit_cost"]) if n in comps else None
        if base is None:
            continue
        for f in (0.5, 0.25, 0.1, 2, 4):
            o = {**(over or {}), key: base * f}
            pa = compute({k: a[k] for k in ("target", "message", "channels", "participation", "scale", "role", "origin")}, m, cfg,
                         over=o, decided_at=a["schedule"]["decided"])
            pb = compute({k: b[k] for k in ("target", "message", "channels", "participation", "scale", "role", "origin")}, m, cfg,
                         over=o, decided_at=b["schedule"]["decided"])
            pa["pid"], pb["pid"] = a.get("pid", ""), b.get("pid", "")
            if sort_key(pb, how) < sort_key(pa, how):
                word = "아래" if f < 1 else "위"
                unit = "%" if key.startswith("참여율") else "원"
                val = f"{base * f:g}{unit}" if unit == "%" else f"{base * f:,.0f}{unit}"
                out.append({"key": key, "name": n, "factor": f, "value": base * f,
                            "text": f"{n} {'참여율' if unit == '%' else '단가'}가 {val} {word}면 1위와 2위가 바뀜"})
                break
        if len(out) >= top:
            break
    return out


# --------------------------------------------------------------------------- 결정
def plan_fingerprint(p: dict) -> str:
    keep = {k: p.get(k) for k in ("target", "channels", "participation", "scale", "cost", "measure", "schedule")}
    keep["message"] = (p.get("message") or {}).get("text")
    return hashlib.sha256(json.dumps(keep, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:16]


def modify(plan: dict, m: dict, cfg: dict, *, message_text: str | None = None, add: list[str] | None = None,
           remove: list[str] | None = None, scale: str | None = None, over: dict | None = None) -> dict:
    """수정 후 채택용: 메시지 문구, 채널 빼기와 더하기, 예산 규모. 코드가 값 다시 계산, 검사 다시 실행."""
    from axagent.study.report import checks_message

    p = {k: copy.deepcopy(plan[k]) for k in ("target", "message", "channels", "participation", "scale", "role", "origin")}
    if message_text:
        p["message"] = {**(p["message"] or {}), "text": message_text, "author": "담당자 수정"}
    p["channels"] = [c for c in p["channels"] if c not in (remove or [])] + [c for c in (add or []) if c not in p["channels"]]
    if scale:
        p["scale"] = scale
    out = compute(p, m, cfg, over=over, decided_at=plan["schedule"]["decided"])
    out["pid"] = plan.get("pid")
    out["message_problems"] = checks_message(out["message"]["text"]) if out.get("message") else []
    return out


def decide(ss, study_id: str, plan: dict, decision: str, *, by: str, reason: str = "", recheck: str = "",
           ai_plan: dict | None = None, now: float | None = None, budget: float | None = None) -> dict:
    """채택, 수정 후 채택, 보류(이유와 다시 볼 조건 필수), 제외. 채택하면 KPI 계획을 만들고 잠근다."""
    if decision not in DECISIONS:
        raise ValueError(decision)
    if decision == "보류" and (not reason.strip() or not recheck.strip()):
        raise ValueError("보류는 이유와 다시 볼 조건이 필요함")
    probs = adopt_problems(ss, study_id, plan, budget) if decision in ("채택", "수정 후 채택") else []
    if probs:
        return {"ok": False, "problems": probs}
    diff = []
    if ai_plan:
        for k in ("message", "channels", "scale", "cost"):
            va, vb = ai_plan.get(k), plan.get(k)
            if k == "message":
                va, vb = (va or {}).get("text"), (vb or {}).get("text")
            if va != vb:
                diff.append({"field": k, "ai": va, "human": vb})
    import time

    now = now or time.time()
    rec = {"pid": plan.get("pid"), "decision": decision, "by": by, "reason": reason, "recheck": recheck, "diff": diff,
           "plan": plan, "fingerprint": plan_fingerprint(plan), "at": now}
    ss.put(study_id, "plan_decision", rec, by=by, now=now)
    from axagent.study import decisions as R

    try:                                           # C-추가26 M-1: 안건에 오른 실행안을 회의 뒤 ⑤에서 정하면 '회의 결정'
        from axagent.study import home as H

        on_agenda = any(a["target"].endswith(f":{plan.get('pid')}") and a["kind"] == "실행안" for a in H.agenda(ss, study_id))
    except Exception:  # noqa: BLE001
        on_agenda = False
    R.log_decision(study_id, "회의 결정" if on_agenda else "⑤ 실행안",
                   f"{plan.get('pid')} · {str(plan.get('target', '')).replace('|', ' × ')} · {plan.get('participation') or ''}",
                   decision, reason=reason, at=now)
    ss.log(study_id, "실행안 결정", f"{plan.get('pid')} {decision}" + (f" · {reason}" if reason else ""), by=by, now=now)
    if decision in ("채택", "수정 후 채택"):
        from axagent.study import kpi

        rec["kpi"] = kpi.lock(ss, study_id, plan, by=by, now=now)
    return {"ok": True, "record": rec}


def decisions(ss, study_id: str) -> dict[str, dict]:
    """안마다 마지막 결정."""
    out = {}
    for h in ss.history(study_id, "plan_decision"):
        out[h["data"]["pid"]] = h["data"]
    return out


def adopt_problems(ss, study_id: str, plan: dict, budget: float | None = None) -> list[str]:
    """채택 검사: 측정 방법 없는 안 불가, 채택안 합계 예산 안, 일정 기간 안(넘으면 경고), 근거 없는 요소 경고."""
    st = ss.get(study_id)
    cfg = st["config"]
    budget = budget if budget is not None else cfg.get("budget")
    probs = []
    if not plan.get("has_measure"):
        probs.append("측정 방법이 없는 안은 채택 불가")
    adopted = [d["plan"] for d in decisions(ss, study_id).values() if d["decision"] in ("채택", "수정 후 채택") and d["pid"] != plan.get("pid")]
    tot = sum(p["cost"] for p in adopted) + plan["cost"]
    if budget and tot > budget:
        probs.append(f"채택안 합계 {tot:,.0f}원이 예산 {budget:,.0f}원을 넘음")
    if plan["schedule"].get("over_days", 0) > 0:
        probs.append(f"일정이 기간을 {plan['schedule']['over_days']}일 넘음")
    return probs


def warnings_of(plan: dict) -> list[str]:
    out = [f"근거 없는 요소({k})" for k, v in plan["evidence"].items() if v == NONE]
    if plan["schedule"].get("over_days", 0) > 0:
        out.append(f"일정이 기간을 {plan['schedule']['over_days']}일 넘음")
    return out


def recommend_reason(plan: dict) -> str:
    """AI 추천 이유 자리(P1 규칙 문장)."""
    ev = plan["evidence"]
    good = [k for k, v in ev.items() if v == CONFIRM]
    return (f"{', '.join(good)} 근거가 확인 강도" if good else "확인 강도 근거 없음") + f". 비용 {plan['cost'] / 1e4:,.0f}만 원(가정)"
