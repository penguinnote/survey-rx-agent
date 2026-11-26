"""거래 유지 가치 켜짐 확인 (11/23 36부 부분 1). 고정본 '복사본'에서 키 없이, 모델 호출 없이 코드 계산만으로 확인한다.

    .venv/bin/python scripts/retention_check.py [--out DIR]

순서
1. 고정본을 복사하고(원본은 읽기만) 시연과 같은 순서로 '새 소식 확인'(실행 I 갱신, 응답 캐시 재생, 실제 공급자는 '쓸 수 없음'으로
   막음) → 실행 I 승인 ② → 갱신 승인 ②(B-04 A12). 여기까지는 스위치 꺼짐(시연과 같음).
2. 같은 복사본에서 B-04 A12의 처방 숫자를 꺼짐과 켜짐으로 다시 센다(fill. 같은 대상, 같은 가정값).
   후보 액션 순위와 실행 I의 처방 순위(효과 × 성공 가능성 ÷ 비용)도 꺼짐과 켜짐으로.
3. 사업 효과(실행 I)를 꺼짐과 켜짐으로 센다. 켜짐은 설정값 표 복사본의 스위치를 '켜짐'으로 바꾼 자산 폴더(AX_ASSETS_DIR).
결과는 DIR/retention_check.json과 화면용 복사본 DIR/retention_on.sqlite(캡처에 씀). 고정본 지문은 건드리지 않는다.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
FIXED = ROOT / "data" / "runs" / "demo_fixed.sqlite"


def assets_on(dst: Path) -> Path:
    """docs/assets 복사본에서 '유지 가치 계산'만 켜짐으로."""
    src = ROOT / "docs" / "assets"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    p = dst / "thresholds.csv"
    lines = p.read_text(encoding="utf-8-sig").splitlines()
    out = [("유지 가치 계산,켜짐," + ln.split(",", 2)[2]) if ln.startswith("유지 가치 계산,") else ln for ln in lines]
    p.write_text("﻿" + "\n".join(out) + "\n", encoding="utf-8")
    return dst


def _names() -> dict[str, str]:
    out = {}
    for line in (ROOT / "data" / "runs" / "demo_fixed_runs.txt").read_text(encoding="utf-8").splitlines():
        p = line.split()
        if len(p) >= 2:
            out[p[0]] = p[1].rstrip(":")
    return out


def replay_llm(db: Path):
    from axagent.config import Settings
    from axagent.llm.client import REPLAY_PROVIDER, UnavailableProvider, build_replay_llm

    s = dataclasses.replace(Settings(), db_path=db, provider=REPLAY_PROVIDER)
    return build_replay_llm(s, real=UnavailableProvider(s.provider, s.resolved_model, "확인 스크립트: 실제 호출 막음"))


def flow(db: Path) -> dict:
    """시연과 같은 순서(꺼짐). 갱신 B-04 A12 승인까지."""
    from axagent.pipelines import registry
    from axagent.pipelines.update import start as update_start
    from axagent.state import Runner, Store

    st = Store(db)
    llm = replay_llm(db)
    rn = Runner(st, llm, registry())
    i_rid = _names()["I"]
    calls0 = st.db.execute("SELECT COALESCE(MAX(rowid), 0) FROM llm_calls").fetchone()[0]
    u = update_start(st, rn, i_rid, by="확인")
    if st.get_run(i_rid)["status"] == "waiting_approval":
        rn.approve(i_rid, by="영업 팀장")
    if st.get_run(u)["status"] == "waiting_approval" and st.get_run(u)["current_step"] == "update_rx":
        rn.approve(u, by="영업 팀장")
    rows = st.db.execute("SELECT provider, COUNT(*), COALESCE(SUM(cost_usd),0), COALESCE(SUM(cached),0) FROM llm_calls "
                         "WHERE rowid > ? GROUP BY provider", (calls0,)).fetchall()
    return {"I": i_rid, "update": u, "calls": {r[0]: {"n": r[1], "cost": r[2], "cached": r[3]} for r in rows}}


def numbers(db: Path, i_rid: str, u: str, *, on: bool, assets: Path | None) -> dict:
    """B-04 A12 숫자, B-04 후보 순위, 실행 I 처방 순위(B-04 A12를 넣고)."""
    import datetime as dt

    from axagent.decide import retention
    from axagent.decide.orchestrator import DecisionRules
    from axagent.decide.prescribe import (SELECTED, Assumptions, SuccessRule, build_targets, candidate_set, case_stats,
                                          fill)
    from axagent.refdata import load_refdata
    from axagent.state import Store

    st = Store(db)
    ref = load_refdata(assets if on else None)
    res = st.get(u, "update_rx_result") or {}
    p0 = next(p for p in res["prescriptions"] if p["target"] == "B-04" and p["action_id"] == "A12")
    bget = lambda k: st.get(i_rid, k)  # noqa: E731
    rules = DecisionRules.from_ref(ref, 0)
    spec = [{"target": "B-04", "kind": "거래처", "action": "처방 확정", "cause_codes": p0["cause_codes"], "route": "갱신 넘기기"}]
    t = build_targets(spec, bget("blindspots") or [], metric_drop=rules.metric_drop, consent=bget("table:consent") or [],
                      customers=bget("table:customers") or [], orders=bget("train:orders") or [])[0]
    asm = Assumptions(ref, st.get_run(i_rid)["config"].get("assumption_overrides"))
    asm.retention = retention.for_run(st, i_rid, ref)
    day = dt.date.fromisoformat(p0["numbers"]["due"]) - dt.timedelta(days=int(ref.actions_by_id["A12"].default_due_days or 0))
    lib = bget("case_library") or {}
    cases = lib.get("cases") or bget("cases") or []
    from axagent.track import loop

    own = loop.own_cases(st, i_rid, virtual_ok=loop.showcase(st.get_run(i_rid)["config"]))
    rule = SuccessRule.from_ref(ref)
    cands, _, _ = candidate_set(t, ref, cases, own)

    def row(a):
        n = fill(t, a, asm, day)
        stt = case_stats(list(cases) + list(own), t.cause_codes, a.action_id)
        n.success_p = rule.p(stt)
        return {"action": a.action_id, "lo": n.effect_lo, "mid": n.effect_mid, "hi": n.effect_hi, "basis": n.effect_basis,
                "success_p": n.success_p, "cost": n.cost, "score": None if n.effect_mid is None else n.ratio,
                "assumptions": n.assumptions}

    a12 = row(ref.actions_by_id["A12"])
    cand = sorted((row(a) for a in cands), key=lambda r: -(r["score"] if r["score"] is not None else -1))
    for i, r in enumerate(cand, 1):
        r["rank"] = i
    # 실행 I 처방(선택, AI)과 B-04 A12를 한 목록에 두고 점수 순위(카드 이익 공식과 같은 식)
    pool = [{"key": f"{p['target']} {p['action_id']}", "score": (p["numbers"]["effect_mid"] or 0) * p["numbers"]["success_p"]
             / p["numbers"]["cost"] if p["numbers"]["cost"] else float("inf")}
            for p in bget("prescriptions") or [] if p.get("plan") == "AI" and p.get("status") == SELECTED
            and p["numbers"].get("effect_mid") is not None and p.get("kind") == "거래처"]
    pool.append({"key": "B-04 A12", "score": a12["score"]})
    pool.sort(key=lambda r: -r["score"])
    rank = next(i for i, r in enumerate(pool, 1) if r["key"] == "B-04 A12")
    return {"switch": "켜짐" if on else "꺼짐", "risk": (asm.retention.risk if asm.retention else None), "B-04 A12": a12,
            "candidates": cand, "rank_in_I": f"{rank}/{len(pool)}", "pool_top": pool[:6],
            "update_run_value": {k: p0["numbers"].get(k) for k in ("effect_lo", "effect_mid", "effect_hi", "effect_basis", "success_p")}}


def impact(db: Path, i_rid: str, *, on: bool, assets: Path) -> dict:
    from axagent.decide import impact as im
    from axagent.state import Store
    from axagent.ui import data

    if on:
        os.environ["AX_ASSETS_DIR"] = str(assets)
    else:
        os.environ.pop("AX_ASSETS_DIR", None)
    st = Store(db)
    res, inp, (ref, asm, units) = data.impact(st, i_rid)
    out = {"switch": "켜짐" if on else "꺼짐", "retention": None}
    if res.get("retention"):
        r = res["retention"]
        out["retention"] = {"accounts": {c: {k: v for k, v in a.items() if k in ("kind", "q", "w", "w_lo", "w_hi", "loss", "ctype",
                                                                                "evidence")} for c, a in r["accounts"].items()},
                            "picks": r["picks"]}
    for g in ("기업과 제휴처", im.TOTAL):
        for scope in (im.ALL, im.TARGETS):
            for view in (im.REVENUE, im.PROFIT):
                v = im.view_of(res, g, view, scope)
                if not v:
                    continue
                rows = [x for x in v["rows"] if x["month"] > res["today"]][:6]
                out.setdefault(g, {}).setdefault(scope, {})[view] = {
                    "month1": {k: round(rows[0][k] or 0) for k in ("baseline", "low", "expected", "high")} if rows else None,
                    "six_sum": {k: round(sum((x[k] or 0) for x in rows)) for k in ("baseline", "expected", "protect")}}
    out["assumption_notes"] = res["assumptions"]
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "data" / "retention_check"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    db = out / "retention_on.sqlite"
    for p in (db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
        p.unlink(missing_ok=True)
    shutil.copyfile(FIXED, db)
    os.chmod(db, 0o644)
    for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        os.environ.pop(k, None)
    os.environ["AX_COMPANY_DIR"] = tempfile.mkdtemp(prefix="ret_")
    assets = assets_on(out / "assets_on")
    f = flow(db)
    r = {"flow": f,
         "off": numbers(db, f["I"], f["update"], on=False, assets=None),
         "on": numbers(db, f["I"], f["update"], on=True, assets=assets),
         "impact_off": impact(db, f["I"], on=False, assets=assets),
         "impact_on": impact(db, f["I"], on=True, assets=assets)}
    (out / "retention_check.json").write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    a, b = r["off"]["B-04 A12"], r["on"]["B-04 A12"]
    print(f"호출: {f['calls']}")
    print(f"꺼짐 B-04 A12: {a['lo']:,.0f}~{a['hi']:,.0f}원 (가운데 {a['mid']:,.0f}), 점수 {a['score']:.3f}, 순위 {r['off']['rank_in_I']}")
    print(f"  {a['basis']}")
    print(f"켜짐 B-04 A12: {b['lo']:,.0f}~{b['hi']:,.0f}원 (가운데 {b['mid']:,.0f}), 점수 {b['score']:.3f}, 순위 {r['on']['rank_in_I']}")
    print(f"  {b['basis']}")
    print("후보 순위(꺼짐):", [(c["action"], c["rank"], round(c["score"] or 0, 3)) for c in r["off"]["candidates"]])
    print("후보 순위(켜짐):", [(c["action"], c["rank"], round(c["score"] or 0, 3)) for c in r["on"]["candidates"]])
    for k in ("impact_off", "impact_on"):
        g = r[k]["기업과 제휴처"][im_all()]
        print(k, "기업과 제휴처 전체 고객 이익 첫 달", g["이익"]["month1"], "6개월 합", g["이익"]["six_sum"])
    print("결과:", out / "retention_check.json")
    return 0


def im_all() -> str:
    from axagent.decide import impact as im

    return im.ALL


if __name__ == "__main__":
    raise SystemExit(main())
