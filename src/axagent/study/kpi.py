"""⑥ 실행 후 지표 (설계 A-10). 채택안마다 KPI 계획 카드, 결정 때 잠금(시각과 지문), 사후 조사 판정.

판정 기준: 차이(사후 - 기준선)의 95% 구간 하한이 0보다 크면 상승, 상한이 0보다 작으면 하락, 0을 포함하면 판단 불가.
잠금 뒤 고치면 새 계획 버전과 이유를 남기고 이전 버전은 보존.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from axagent.study.stats import diff_ci, judge, mde, pct, pp, verdict_phrase

RULE = "차이의 95% 구간 하한이 0보다 크면 상승, 상한이 0보다 작으면 하락, 0을 포함하면 판단 불가"
SECONDARY = ("메시지 인식", "연말 선물 고려율", "통칭 비율", "노출군 차이(상관)")
OUTPUTS = ("노출 수", "참여 수", "브랜드명(인스탁스)이 들어간 긍정 후기 수")


def _fp(d: dict) -> str:
    return hashlib.sha256(json.dumps(d, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:16]


def plan_card(plan: dict) -> dict:
    ms = plan["measure"]
    b = ms["baseline"]
    return {"pid": plan.get("pid"), "metric": "인스탁스 최초 상기율(즉석카메라를 아는 비노출 응답)", "baseline": b, "post_day": ms["post_day"],
            "judge_day": ms["judge_day"], "post_n": ms["post_n"], "rule": RULE, "measure_cost": ms["cost"],
            "target_delta": ms["target_delta"], "mde": ms["mde"], "aware_share": ms.get("aware_share"), "secondary": list(SECONDARY),
            "outputs": {k: {"target": None, "actual": None, "source": ""} for k in OUTPUTS},
            "sales": "판매 자료 연결 시. 캠페인 접점과 비교 접점의 증분으로만 봄", "flow": plan.get("flow"),
            "plan": {k: plan.get(k) for k in ("target", "channels", "participation", "scale", "cost")},
            "message": (plan.get("message") or {}).get("text")}


def lock(ss, study_id: str, plan: dict, *, by: str, now: float | None = None, reason: str = "결정 때 잠금") -> dict:
    import time

    now = now or time.time()
    card = plan_card(plan)
    locked = {"metric": card["metric"], "baseline": card["baseline"], "post_day": card["post_day"], "post_n": card["post_n"],
              "rule": RULE, "target_delta": card["target_delta"], "mde": card["mde"], "core_questions": core_fp(ss, study_id)}
    try:                                       # C-추가20 7장: 판매 KPI와 판정 규칙도 잠금(캠페인 후 자료가 들어오기 전)
        from axagent.study import sales as SL

        sk = SL.kpi_lock(ss.get(study_id)["config"])
        if sk:
            locked["sales_kpi"] = sk
    except Exception:  # noqa: BLE001  판매 자료 연결이 꺼져 있으면 없음
        pass
    card.update({"locked": locked, "locked_at": now, "locked_by": by, "fingerprint": _fp(locked), "reason": reason})
    v = ss.put(study_id, f"kpi:{plan.get('pid')}", card, by=by, now=now)
    card["version"] = v
    return card


def core_fp(ss, study_id: str) -> str | None:
    """핵심 문항(회차마다 같음) 지문. 바꾸면 '이전 회차와 비교 끊김'."""
    v = ss.latest_version(study_id, published=True)
    if not v:
        return None
    core = [(q["qid"], q["text"], q.get("options") or []) for q in v["questions"] if q.get("part") == "핵심"]
    return _fp({"core": core}) if core else None


def revise(ss, study_id: str, pid: str, changes: dict, *, by: str, reason: str, now: float | None = None) -> dict:
    """잠금 뒤 고치기: 새 계획 버전과 이유. 이전 버전은 그대로 남는다."""
    if not reason.strip():
        raise ValueError("잠금 뒤 고칠 때는 이유가 필요함")
    import time

    now = now or time.time()
    cur = ss.get_art(study_id, f"kpi:{pid}")
    ch = {k: v for k, v in changes.items() if k in ("post_day", "post_n", "target_delta")}
    if "post_n" in ch:                         # C-추가26 H-10: 회당 응답 수가 바뀌면 최소 감지 변화도 그 규모로 다시 계산
        aware = changes.get("aware_share") or cur.get("aware_share") or 1.0
        b = cur["locked"]["baseline"]
        ch["mde"] = mde(b.get("p") or 0.14, max(1, round(ch["post_n"] * aware)))
    new = {**cur, **ch}
    locked = {**cur["locked"], **ch}
    new.update({"locked": locked, "fingerprint": _fp(locked), "reason": reason, "locked_at": now, "locked_by": by,
                "previous": cur.get("fingerprint")})
    new["version"] = ss.put(study_id, f"kpi:{pid}", new, by=by, now=now)
    return new


def plans(ss, study_id: str) -> list[dict]:
    keys = [r["key"] for r in ss.db.execute("SELECT DISTINCT key FROM study_artifact WHERE study_id=? AND key LIKE 'kpi:%' ORDER BY key",
                                            (study_id,)).fetchall()]
    out = []
    for k in keys:
        h = ss.history(study_id, k)
        out.append({**h[-1]["data"], "version": h[-1]["version"], "versions": len(h)})
    return out


def result(card: dict, post_num: int, post_den: int) -> dict:
    b = card["locked"]["baseline"]
    d = diff_ci(b["num"], b["den"], post_num, post_den)
    verdict = judge(b["num"], b["den"], post_num, post_den)
    return {"verdict": verdict, "diff": d[0] if d else None, "lo": d[1] if d else None, "hi": d[2] if d else None,
            "post": {"num": post_num, "den": post_den, "p": post_num / post_den if post_den else None},
            "phrase": verdict_phrase(b["num"], b["den"], post_num, post_den),
            "text": f"{verdict_phrase(b['num'], b['den'], post_num, post_den)} · 사후 {pct(post_num / post_den if post_den else None)}, "
                    f"차이 {pp(d[0] if d else None)} (구간 {pp(d[1] if d else None)}~{pp(d[2] if d else None)})"}


def preview(card: dict, n: int | None = None) -> list[dict]:
    """가상 사후 응답 미리보기 둘(A-10): 기준 14%에서 +10%p(상승), +4%p(판단 불가). 회당 2,000명 선택지면 +4%p, +2%p. 목표 비율과 정확히 같게."""
    n = n or card.get("post_n") or 300
    base = {"num": round(0.14 * n), "den": n}
    out = []
    for delta in ((0.04, 0.02) if n >= 1000 else (0.10, 0.04)):
        c = {**card, "locked": {**card["locked"], "baseline": {**base, "p": base["num"] / n}}}
        r = result(c, round((0.14 + delta) * n), n)
        r.update({"delta": delta, "virtual": True, "label": f"가상 사후 응답 {n}명 · 기준 14% {pp(delta, 0)}"})
        out.append(r)
    return out


def post_link(ss, study_id: str, base: str = "http://localhost:8502") -> dict:
    """사후 조사 준비: 같은 고정 문항과 같은 버전, 같은 접점 구성, 조사 단계 '종료 후' 링크."""
    from axagent.study import survey as S

    st = ss.get(study_id)
    v = ss.latest_version(study_id, published=True)
    acc = v["access"] or S.access_keys(study_id, v["version"], st["config"])
    links = {ch: S.respond_url(study_id, v["version"], ch, k, base, tablet=ch == "행사장 태블릿") + "&stage=종료 후"
             for ch, k in acc["keys"].items()}
    ss.log(study_id, "사후 조사", f"종료 후 링크 생성(v{v['version']})")
    return {"version": v["version"], "links": links, "stage": "종료 후"}


def mde_text(card: dict) -> str:
    return f"목표 변화 {pp(card['target_delta'], 0)} · 감지 가능한 최소 변화 {pp(card['mde'])} (회당 {card['post_n']:,}명)"


def summary(card: dict) -> dict[str, Any]:
    b = card["locked"]["baseline"]
    return {"baseline": f"{pct(b['p'])} ({b['num']}/{b['den']}, 구간 {pct(b['lo'])}~{pct(b['hi'])})", "mde": mde_text(card),
            "fingerprint": card["fingerprint"]}


def post_wave(ss, study_id: str) -> dict | None:
    """사후 조사 회차(조사 단계 '종료 후')의 비노출 인스탁스 최초 상기율(가상이면 가상 표시). 없으면 None."""
    from axagent.study import aggregate as G

    if not any((r.get("stage") or "") == "종료 후" for r in ss.responses(study_id)):
        return None
    m = G.run(ss, study_id, store_result=False, stage="종료 후")
    rc = m["metrics"]["recall"]
    return {"num": rc["num"], "den": rc["den"], "p": rc["p"], "lo": rc["lo"], "hi": rc["hi"], "virtual": m["virtual"],
            "dates": [m["trend"][0]["date"], m["trend"][-1]["date"]] if m["trend"] else [], "kept": m["counts"]["kept"]}


def official(card: dict | None, post: dict, baseline: dict | None = None) -> dict:
    """정식 판정: 잠긴 기준선(KPI 계획이 없으면 이번 기준선)과 사후 조사 회차 비교."""
    b = (card or {}).get("locked", {}).get("baseline") or baseline
    c = {"locked": {"baseline": b}}
    r = result(c, post["num"], post["den"])
    r.update({"baseline": b, "virtual": post.get("virtual", False)})
    return r
