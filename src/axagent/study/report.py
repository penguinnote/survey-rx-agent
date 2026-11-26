"""④ 주간 보고서 (설계 A-8). 숫자, 표, 비교 문장, 요약 카드 선정은 모두 코드. AI는 해석 문장만(P1은 규칙 문장).

보고서는 집계 결과(aggregate.run) 위에 요약 카드, 메시지 후보, 문장 자리, 실행안 재료를 얹는다.
'진행 중'은 매일 다시 만들고, 주가 끝나면 버전을 매긴 고정본으로 저장한다.
"""

from __future__ import annotations

import time
from typing import Any

from axagent.study import assets as A
from axagent.study import reference as R
from axagent.study.stats import MAX_HALF, MIN_N, mde, pct, sample_size

CONFIRM, HOLD, NONE = "확인", "판단 보류", "없음"
CODE, RULE, AI = "코드 계산", "규칙 문장", "AI 작성"
EV_RESP, EV_REF, EV_ASSUME = "응답", "참고 자료", "가정"
WARN_ORDER = ("접점 쏠림", "주관식과 객관식 불일치", "표본 부족", "한 응답자 안 모순", "고객층 차이 판단 불가",
              "응답과 참고 자료 엇갈림", "주차별 큰 변동", "질문 버전 변경")


def strength(r: dict | None, compare_overlap: bool | None = None) -> str:
    """응답 근거 강도: 확인(30명 이상, 구간 반폭 15%p 이하, 비교면 구간 안 겹침), 판단 보류(그 밖)."""
    if not r or not r.get("den"):
        return NONE
    if r["den"] < MIN_N or r.get("lo") is None or (r["hi"] - r["lo"]) / 2 > MAX_HALF:
        return HOLD
    if compare_overlap:
        return HOLD
    return CONFIRM


def weakest(levels: list[str]) -> str:
    order = {NONE: 0, HOLD: 1, CONFIRM: 2}
    return min(levels, key=lambda x: order[x]) if levels else NONE


def _ev(eid: str, kind: str, label: str, ids: list[str] | None = None, num: int | None = None, den: int | None = None,
        **kw: Any) -> dict:
    return {"id": eid, "kind": kind, "label": label, "ids": list(ids or []), "num": num, "den": den, **kw}


def evidence_index(m: dict) -> dict[str, dict]:
    """근거 ID → 근거(분자, 분모, 응답 ID). AI 문장의 근거 ID 존재와 주인 확인에 쓴다."""
    out = {}
    from axagent.study.aggregate import METRIC_NAMES, METRIC_Q

    for k, v in m["metrics"].items():
        out[f"M-{k}"] = _ev(f"M-{k}", EV_RESP, f"비노출 {METRIC_NAMES.get(k, k)}", v["ids"], v["num"], v["den"], den_ids=v.get("den_ids", []),
                            q=METRIC_Q.get(k))
    for b in m["map"]["boxes"]:
        out[f"B-{b['key']}"] = _ev(f"B-{b['key']}", EV_RESP, f"{b['state']} × {b['purpose']}", b["ids"], b["recall"]["num"],
                                    b["recall"]["den"])
    for asp, a in m["clusters"]["aspects"].items():
        for r in a["rows"]:
            out[f"C-{r['cid']}"] = _ev(f"C-{r['cid']}", EV_RESP, r["name"], r["ids"], r["n"], a["n"])
    for r in m.get("values", []):
        out[f"V-{r['option']}"] = _ev(f"V-{r['option']}", EV_RESP, f"끌리는 이유 {r['option']}", r.get("ids"), r["num"], r["den"])
    for r in m.get("touchpoints", []):
        out[f"T-{r['option']}"] = _ev(f"T-{r['option']}", EV_RESP, f"정보 접점 {r['option']}", r.get("ids"), r["num"], r["den"])
    for w in m["warnings"]:
        out[w["wid"]] = _ev(w["wid"], EV_RESP, w["title"], w.get("ids"))
    for n in m["clues"]:
        out[n["nid"]] = _ev(n["nid"], EV_RESP, n["title"], n.get("ids"))
    for r in R.items():
        out[r["id"]] = _ev(r["id"], EV_REF, R.label(r))
    for name in A.assumptions():
        out[f"A-{name}"] = _ev(f"A-{name}", EV_ASSUME, name)
    return out


def summary_cards(m: dict, cfg: dict) -> dict:
    """발견 카드 셋(확인 강도만, 순서 KPI 관련 발견, 기회 타깃, 가장 큰 묶음)과 한계 카드 하나."""
    cards = []
    rc = m["metrics"]["recall"]
    if strength(rc) == CONFIRM:
        n_need = sample_size(rc["p"] or 0.14, cfg.get("target_delta", 0.08)) if rc["p"] and rc["p"] + cfg.get("target_delta", .08) < 1 else None
        cmp_ = next((c for c in m["comparisons"] if c["a"] == "노출 접점"), None)
        cards.append({"cid": "card-kpi", "title": "인스탁스 최초 상기율(비노출)", "sentence": f"즉석카메라를 아는 외부 모집 응답 {rc['den']}명 중 {rc['num']}명이 가장 먼저 인스탁스를 적음",
                      "number": pct(rc["p"]), "strength": CONFIRM, "evidence": "M-recall",
                      "compare": cmp_["text"] if cmp_ else "",
                      "decide": f"캠페인 뒤 같은 문항으로 다시 잼. 목표 변화 {cfg.get('target_delta', .08) * 100:.0f}%p면 회당 {n_need}명"
                      if n_need else "캠페인 뒤 같은 문항으로 다시 잼"})
    for key in m["map"]["targets"]:
        b = next(x for x in m["map"]["boxes"] if x["key"] == key)
        if strength(b["recall"]) != CONFIRM:
            continue
        quote = (b["reps"] or [{}])[0]
        cards.append({"cid": "card-target", "title": "기회 타깃", "sentence": f"{b['state']} × {b['purpose']} 응답 비율 {pct(b['share'])}, "
                      f"비노출 상기율 {pct(b['recall']['p'])}로 전체({pct(m['map']['overall']['p'])})보다 낮음",
                      "number": pct(b["share"]), "strength": CONFIRM, "evidence": f"B-{key}", "quote": quote,
                      "decide": "이 상자를 실행안 타깃 후보로 둘지"})
        break
    best = None
    for asp, a in m["clusters"]["aspects"].items():
        for r in a["rows"]:
            if r["n"] and (best is None or r["n"] > best[1]["n"]):
                best = (asp, r, a["n"])
    if best:
        asp, r, n = best
        from axagent.study.stats import Rate

        rr = Rate(r["n"], n).as_dict()
        if strength(rr) == CONFIRM:
            cards.append({"cid": "card-cluster", "title": f"가장 큰 묶음({A.ASPECTS[asp]})", "number": pct(rr["p"]),
                          "sentence": f"11번 답 {n}개 중 {r['n']}개가 '{r['name']}'", "strength": CONFIRM, "evidence": f"C-{r['cid']}",
                          "decide": "메시지와 참여 방식에 이 장면을 쓸지"})
    limit = None
    for kind in WARN_ORDER:
        w = next((x for x in m["warnings"] if x["kind"] == kind), None)
        if w:
            limit = {"title": w["kind"], "sentence": w["title"], "evidence": w["wid"]}
            break
    c = m["counts"]
    return {"cards": cards[:3], "limit": limit,
            "status": {"total": c["total"], "kept": c["kept"], "excluded": c["excluded"] + c["under14"], "by_channel": c["by_channel"],
                       "virtual": m["virtual"], "warnings": len(m["warnings"]), "clues": len(m["clues"])}}


def message_candidates(m: dict, cfg: dict) -> list[dict]:
    """메시지 후보 3~4개(규칙 문장, P2에서 AI). 묶음 상위 순간과 나눔으로 쓰고, 바탕이 된 고객 답을 인용.
    인스탁스 이름과 사용 장면 포함 검사, 금지 표현 검사는 checks_message."""
    asp = m["clusters"]["aspects"]
    moments = [r for r in asp.get("순간", {}).get("rows", []) if r["n"]][:3]
    shares = [r for r in asp.get("나눔", {}).get("rows", []) if r["n"]][:2]
    scene = {"M-PARTY": "연말 파티", "M-XMAS": "크리스마스", "M-FAMILY": "가족 모임", "M-TRIP": "연말 여행", "M-FAN": "공연 날"}
    act = {"S-HAND": "그 자리에서 한 장씩 나눠요", "S-GIFT": "선물에 바로 붙여요", "S-DIARY": "다이어리에 붙여 간직해요",
           "S-SNS": "찍고 바로 자랑해요", "S-WALL": "벽에 걸어 오래 봐요"}
    out = []
    for i, mo in enumerate(moments):
        sh = shares[i % len(shares)] if shares else None
        text = f"인스탁스로 {scene.get(mo['cid'], mo['name'])} 순간을 찍고, {act.get(sh['cid'], '바로 나눠요') if sh else '바로 나눠요'}"
        base = sorted(set(mo["ids"]) & set(sh["ids"] if sh else mo["ids"]))
        quote = None
        if base:
            quote = base[0]
        out.append({"mid": f"MSG{i + 1}", "text": text, "author": RULE, "basis": [f"C-{mo['cid']}"] + ([f"C-{sh['cid']}"] if sh else []),
                    "quote_id": quote, "n_basis": len(base), "status": "후보"})
    if cfg.get("purpose") == "검증":
        for j, c in enumerate([c for c in cfg.get("candidates") or [] if c.strip()]):
            out.append({"mid": f"MSG-S{j + 1}", "text": c, "author": "담당자 입력", "basis": [], "quote_id": None, "n_basis": 0,
                        "status": "후보"})
    return out[:4] if cfg.get("purpose") != "검증" else out


def checks_message(text: str) -> list[str]:
    from axagent.boundary.guard import Guard
    from axagent.refdata import load_refdata

    probs = []
    if "인스탁스" not in text:
        probs.append("인스탁스 이름 없음")
    if not any(w in text for w in ("파티", "크리스마스", "모임", "여행", "공연", "순간", "연말", "선물", "찍")):
        probs.append("사용 장면 없음")
    g = Guard(load_refdata().banned)
    probs += [f"금지 표현 '{v.matched}'" for v in g.check(text) if v.blocks]
    return probs


def rule_sentences(m: dict) -> dict[str, list[dict]]:
    """AI 문장 자리의 규칙 문장(P1). 문장마다 근거 종류와 근거 ID, 작성 꼬리표."""
    out: dict[str, list[dict]] = {}
    asp = m["clusters"]["aspects"]
    lines = []
    for k in ("순간", "함께", "나눔"):
        rows = [r for r in asp.get(k, {}).get("rows", []) if r["n"]]
        if rows:
            r = rows[0]
            lines.append({"text": f"{A.ASPECTS[k]}은 '{r['name']}'이 가장 많음({r['n']}건)", "kind": EV_RESP,
                          "evidence": [f"C-{r['cid']}"], "author": RULE, "strength": CONFIRM if r["n"] >= MIN_N else HOLD})
    out["moments"] = lines
    out["target"] = []
    for key in m["map"]["targets"][:2]:
        b = next(x for x in m["map"]["boxes"] if x["key"] == key)
        out["target"].append({"text": f"{b['state']} × {b['purpose']} 상자는 응답 비율 {pct(b['share'])}, 비노출 상기율 {pct(b['recall']['p'])}",
                              "kind": EV_RESP, "evidence": [f"B-{key}"], "author": RULE,
                              "strength": CONFIRM if not b["short"] else HOLD})
    return out


def materials(m: dict, msgs: list[dict]) -> dict:
    """8칸 실행안 재료: 타깃 후보, 메시지 후보, 채널 근거, 참여 방식 근거."""
    return {"targets": m["map"]["targets"], "messages": [x["mid"] for x in msgs],
            "touchpoints": {k: [(r["option"], r["p"]) for r in sorted(v, key=lambda x: -(x["p"] or 0))[:3]]
                            for k, v in m["segment_touchpoints"].items()},
            "participation": [(r["option"], r["p"], r["den"]) for r in m["branch"].get("N2", [])]}


def build(m: dict, cfg: dict, *, status: str = "진행 중", now: float | None = None, llm: Any = None, snapshot: dict | None = None) -> dict:
    """보고서 한 판. llm이 있으면 AI 해석 문장(P2), 없으면 규칙 문장.
    C-추가9: 캐시 재생에서 응답이 늘어 캐시에 없으면 저장해 둔 AI 결과(snapshot, '몇 건 기준')를 그대로 쓴다(가상 모델 대체 없음)."""
    msgs = message_candidates(m, cfg)
    for x in msgs:
        x["problems"] = checks_message(x["text"])
    rule = rule_sentences(m)
    sentences = rule
    ai_meta = {"used": False, "method": "규칙 문장"}
    # C-추가25 3-4: 캐시 재생인데 응답 수가 저장한 문장과 달라졌으면(시연 중 새 응답) 모델을 부르지 않고 저장한 문장을 바로 씀(캐시 빠짐 0)
    stale = (llm is not None and getattr(llm, "strict_cache", False) and snapshot and snapshot.get("sentences")
             and snapshot.get("n") != m["counts"]["kept"])
    if stale:
        sentences = snapshot["sentences"]
        ai_meta = {**(snapshot.get("ai") or {}), "method": f"{(snapshot.get('ai') or {}).get('method', 'AI 작성')} · 저장한 문장({snapshot.get('n')}건 기준)"}
        msgs = snapshot.get("messages") or msgs
    elif llm is not None:
        from axagent.study import ai

        try:
            sentences, ai_meta = ai.report_sentences(llm, m, rule)
        except Exception as e:  # noqa: BLE001
            if snapshot and snapshot.get("sentences"):
                sentences = snapshot["sentences"]
                ai_meta = {**(snapshot.get("ai") or {}), "method": f"{(snapshot.get('ai') or {}).get('method', 'AI 작성')} · 저장한 문장({snapshot.get('n')}건 기준)"}
            else:
                ai_meta = {"used": False, "method": f"규칙 문장(AI 실패 {type(e).__name__})"}
        try:
            msgs = ai.message_candidates(llm, m, msgs) or msgs
        except Exception:  # noqa: BLE001
            if snapshot and snapshot.get("messages"):
                msgs = snapshot["messages"]
    return {"week": m.get("week", 1), "status": status, "virtual": m["virtual"], "generated_at": now or time.time(),
            "summary": summary_cards(m, cfg), "messages": msgs, "sentences": sentences, "ai": ai_meta,
            "materials": materials(m, msgs), "reference": {"available": R.available(), "n": R.summary()["n"]}, "basis": m["basis"],
            "mde_300": mde(m["metrics"]["recall"]["p"] or cfg.get("base_rate", .12), 300)}


def freeze(ss, study_id: str, rep: dict, now: float | None = None) -> int:
    """주 마감 고정본(버전 매김)."""
    rep = {**rep, "status": "고정본"}
    v = ss.put(study_id, "report", rep, by="코드", now=now)
    ss.log(study_id, "고정본", f"{rep['week']}주차 보고서 고정본 v{v}", now=now)
    return v
