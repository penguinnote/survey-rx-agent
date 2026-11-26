"""순환의 끝 (C-추가9 5장). ⑥ 판정 결과를 다음 바퀴로.

- 판정이 나오면 그 결과(채택안, 판정, 구간, 매출 증분이 있으면 그것)를 '우리 캠페인 결과'로 기록(campaign_results).
- ⑤ 실행안의 참고 사례 칸에 우리 캠페인 결과가 과거 캠페인 사례와 함께 보이고, 비슷한 참여 방식의 안에 '지난 결과'(점수에는 넣지 않음).
- 문항 품질(건너뜀, 해당 없음, 기타 비율)을 문항 기록(question_bank)에 남기고, 다음 조사 초안에서 기타가 많았던 문항에 보기 추가 제안.
- ⑥ '다음 조사 초안 만들기': 같은 고정 문항, 지난 결과가 반영된 AI 제안 자리(12번)로 새 조사 초안.
"""

from __future__ import annotations

import copy
import time
from typing import Any

from axagent.study import survey as S

OTHER_LIMIT = 0.20


def record(ss, sid: str, cards: list[dict], res: dict, m: dict, now: float | None = None) -> dict | None:  # noqa: D401
    """우리 캠페인 결과 기록. 마지막 기록과 같으면 다시 쓰지 않는다."""
    card = cards[0] if cards else None
    plan = (card or {}).get("plan") or {}
    sd = m.get("sales_data")
    rec = {"pid": (card or {}).get("pid"), "target": plan.get("target"), "channels": plan.get("channels") or [],
           "participation": plan.get("participation"), "verdict": res["verdict"], "diff": res["diff"], "lo": res["lo"], "hi": res["hi"],
           "baseline": res["baseline"], "post": res.get("post"), "virtual": res.get("virtual", False),
           "revenue_increment": (sd or {}).get("increment", {}).get("total") if sd else None}
    last = ss.get_art(sid, "campaign_results")
    same = last and {k: last.get(k) for k in rec} == rec
    if same:
        return last
    ss.put(sid, "campaign_results", {**rec, "at": now or time.time()}, by="코드", now=now)
    save_bank(ss, sid, m, now=now)
    return rec


def results(ss, sid: str) -> list[dict]:
    seen, out = set(), []
    for h in reversed(ss.history(sid, "campaign_results")):
        k = h["data"].get("pid") or "-"
        if k not in seen:
            seen.add(k)
            out.append(h["data"])
    return out


def past_note(plan: dict, res_list: list[dict]) -> str:
    """비슷한 참여 방식의 지난 결과(점수에는 넣지 않음)."""
    for r in res_list:
        if r.get("participation") and r["participation"] == plan.get("participation"):
            return f"지난 결과 · {r['participation']} {r['verdict']} {r['diff'] * 100:+.1f}%p" + (" (가상)" if r.get("virtual") else "")
    return ""


def save_bank(ss, sid: str, m: dict, now: float | None = None) -> None:
    v = ss.latest_version(sid, published=True)
    ss.put(sid, "question_bank", {"version": v["version"] if v else None, "quality": m.get("quality", [])}, by="코드", now=now)


def suggestions(ss, sid: str) -> dict[str, str]:
    """기타가 많았던 문항(20% 초과)에 보기 추가 제안."""
    bank = ss.get_art(sid, "question_bank") or {}
    out = {}
    for q in bank.get("quality", []):
        if (q.get("other") or 0) > OTHER_LIMIT:
            out[q["qid"]] = f"지난 조사에서 기타 {q['other'] * 100:.0f}% · 기타에 적힌 글로 보기 추가 제안"
    return out


def next_context(ss, sid: str, m: dict, post: dict | None) -> str:
    """다음 조사 12번 AI 제안 자리의 맥락(실행안 선택과 무관한 값만: 기준선과 사후 조사, 가장 큰 묶음). 시연 고정본 캐시 키가 같게."""
    rc = m["metrics"]["recall"]
    top = None
    for a in m["clusters"]["aspects"].values():
        for r in a["rows"]:
            if r["n"] and (top is None or r["n"] > top["n"]):
                top = r
    post_txt = f"사후 조사 {post['p'] * 100:.1f}%" if post else "사후 조사 전"
    return (f"자리: 가치. 지난 조사 결과: 인스탁스 최초 상기율 기준선 {rc['p'] * 100:.1f}%, {post_txt}. "
            f"가장 큰 묶음 '{top['name'] if top else '없음'}'. 다음 조사에서 이 장면의 가치를 더 확인할 12번 문항을 다시 제안.")


def next_draft(ss, sid: str, m: dict, *, llm=None, post: dict | None = None, now: float | None = None) -> dict:
    """다음 조사 초안: 같은 설정과 같은 고정 문항, 12번은 지난 결과가 반영된 AI 제안(실패하면 규칙), 기타 많았던 문항엔 보기 추가 제안."""
    from axagent.study import ai

    st = ss.get(sid)
    cfg = copy.deepcopy(st["config"])
    cfg["stage"] = "기준선"
    new_id = f"{sid}-next"
    qs = S.build_draft(cfg)
    sug = suggestions(ss, sid)
    for q in qs:
        if q["qid"] in sug:
            q["suggest"] = sug[q["qid"]]
    ctx = next_context(ss, sid, m, post)
    q12 = next((q for q in qs if q.get("slot") == "가치"), None)
    method = "규칙 문항(12번 그대로)"
    if q12 is not None and llm is not None:
        try:
            aq = ai.propose_question(llm, ctx, qid=q12["qid"], cfg=cfg, base=qs, study_id=sid, slot="가치")
            if aq:
                aq.update({k: q12[k] for k in ("no", "max_pick", "exclusive", "audience", "condition") if k in q12})
                aq["why"] = f"지난 결과 반영 · {aq.get('why', '')}"
                qs = [aq if q["qid"] == q12["qid"] else q for q in qs]
                method = f"AI 제안 · {aq.get('model', '')}"
        except Exception:  # noqa: BLE001  캐시에 없거나 모델 실패면 규칙
            method = "규칙 문항(AI 제안 실패, 12번 그대로)"
    if ss.get(new_id):
        ss.delete(new_id)
    ss.create(new_id, {**cfg, "product": f"{cfg['product']} 다음 조사"}, now=now)
    ss.save_version(new_id, qs, note=f"지난 조사 {sid}에서 · {method}", now=now)
    ss.log(new_id, "초안", f"다음 조사 초안({method})", now=now)
    return {"study_id": new_id, "method": method, "suggestions": sug, "context": ctx}
