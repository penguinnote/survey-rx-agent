"""본선 리허설 실행 (11/23 35부 3부). scripts/rehearsal_data.py가 만든 낯선 자료로 survey 파이프라인을 처음부터 끝까지 돌린다.
사람 승인은 스크립트가 대신 누른다(매핑 제안은 고치지 않고 승인해 매핑 품질을 그대로 본다). 결과 표는 data/rehearsal/report_<tag>.md.

    .venv/bin/python scripts/rehearsal_run.py                 # 가상 모델로 먼저(비용 0, 막히는 곳 찾기)
    .venv/bin/python scripts/rehearsal_run.py --real --budget 2.8   # 실제 모델(OpenAI, 키는 .env). 비용 상한을 넘으면 그 단계는 규칙 대체

기록: 단계별 시간(시작~완료 또는 승인 대기), 호출 수, 비용, 실패, 캐시 적중, 매핑 정확도(truth.json 대비), 원인 코드 분포, 처방 수,
방문 브리핑 생성 여부(실제 모델이면 상위 거래처 하나를 만들어 봄).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def mapping_accuracy(proposal: dict, truth: dict) -> dict:
    """표 종류와 열 짝짓기 정답 대비. 원본 표 ID에 파일 이름과 시트 이름이 들어 있다."""
    tables = proposal.get("tables") or []
    rows, ok_t, n_t, ok_c, n_c, wrong = [], 0, 0, 0, 0, []
    for key, t in truth["files"].items():
        if t.get("kind") == "문서":
            continue
        fname, _, sheet = key.partition("#")
        cand = [x for x in tables if fname in x["source_id"] and (not sheet or sheet in x["source_id"])]
        got = cand[0] if cand else None
        n_t += 1
        t_ok = bool(got) and got.get("target_table") == t["table"]
        ok_t += t_ok
        assigned = {c["column"]: c["target"] for c in (got or {}).get("columns") or []}
        c_ok = 0
        for col, want in t["columns"].items():
            n_c += 1
            hit = assigned.get(col) == want
            c_ok += hit
            if not hit:
                wrong.append(f"{key} '{col}': 정답 {want}, 제안 {assigned.get(col) or '없음'}")
        ok_c += c_ok
        qcols = set((got or {}).get("question_columns") or [])
        q_note = ""
        if t.get("question_columns"):
            miss = set(t["question_columns"]) - qcols
            q_note = f"가로형 문항 열 {len(t['question_columns']) - len(miss)}/{len(t['question_columns'])}"
        rows.append({"표": key, "표 종류": f"{(got or {}).get('target_table')}({'맞음' if t_ok else '틀림'}, 정답 {t['table']})",
                     "열": f"{c_ok}/{len(t['columns'])}", "가로형": q_note})
    return {"tables": f"{ok_t}/{n_t}", "columns": f"{ok_c}/{n_c}", "rows": rows, "wrong": wrong}


def run(out_dir: Path, *, real: bool, budget: float, tag: str) -> dict:
    from axagent.config import Settings
    from axagent.llm import build_llm
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    db = out_dir / f"rehearsal_{tag}.sqlite"
    for p in (db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
        p.unlink(missing_ok=True)
    import dataclasses

    s = dataclasses.replace(Settings(), db_path=db)
    llm = build_llm(s, provider=None if real else demo_provider())
    llm.max_cost_per_run = budget
    llm.max_calls_per_run = 900
    store = Store(db)
    runner = Runner(store, llm, registry())
    files = sorted(str(p) for p in (out_dir / "files").iterdir() if p.is_file())
    cfg = {"inputs": files, "today": "2026-03-02", "synthetic": True, "seed": "본선리허설35"}
    if not real:
        cfg["llm_provider"] = DEMO
    t0 = time.time()
    rid = runner.start("survey", cfg)
    stops, errors = [], []
    run_ = runner.run(rid)
    for _ in range(30):
        if run_["status"] != "waiting_approval":
            break
        appr = store.pending_approval(rid)
        stops.append({"step": run_["current_step"], "approver": appr["approver"]})
        try:
            run_ = runner.approve(rid, by="리허설(그대로 승인)")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{run_['current_step']} 승인: {type(e).__name__}: {str(e)[:200]}")
            break
    total = time.time() - t0
    ev = store.events(rid)
    started, steps = {}, []
    for e in ev:
        if e["kind"] == "started":
            started[e["step"]] = e["created_at"]
        elif e["kind"] in ("completed", "waiting_approval", "failed", "skipped") and e["step"] in started:
            steps.append({"단계": e["step"], "시간(초)": round(e["created_at"] - started.pop(e["step"]), 1), "끝": e["kind"],
                          "메모": (e.get("message") or "")[:120]})
    calls = store.db.execute("SELECT task, COUNT(*), SUM(cached), SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END), COALESCE(SUM(cost_usd),0) "
                             "FROM llm_calls WHERE run_id=? GROUP BY task", (rid,)).fetchall()
    by_task = {r[0]: {"호출": r[1], "캐시": r[2] or 0, "실패": r[3] or 0, "비용": round(r[4], 4)} for r in calls}
    truth = json.loads((out_dir / "truth.json").read_text(encoding="utf-8"))
    mp = store.get(rid, "mapping")
    acc = mapping_accuracy(mp if isinstance(mp, dict) else (mp.model_dump() if mp else {}), truth) if mp else {"tables": "매핑 없음"}
    causes = Counter(h["code"] for x in store.get(rid, "cause_codes") or [] for h in x.get("codes") or [])
    rx = [p for p in store.get(rid, "prescriptions") or [] if p.get("status") == "선택"]
    plan = store.get(rid, "action_plan") or {}
    brief = None
    if real and rx:
        try:
            from axagent.brief import visit as bv

            code = next(p["target"] for p in rx if p.get("kind") == "거래처")
            b = bv.make_brief(store, rid, code, llm=llm) if hasattr(bv, "make_brief") else None
            brief = {"거래처": code, "만듦": bool(b)}
        except Exception as e:  # noqa: BLE001
            brief = {"오류": f"{type(e).__name__}: {str(e)[:160]}"}
    fails = [e["message"][:200] for e in ev if e["kind"] == "failed"]
    fb = [e["message"][:160] for e in ev if e["kind"] == "log" and ("규칙 기반" in (e["message"] or "") or "확인 필요" in (e["message"] or ""))]
    return {"run": rid, "db": str(db), "real": real, "status": run_["status"], "step": run_.get("current_step"),
            "error": store.get_run(rid).get("error"), "seconds": round(total, 1), "stops": stops, "approve_errors": errors,
            "steps": steps, "calls": by_task, "cost": round(sum(v["비용"] for v in by_task.values()), 4),
            "n_calls": sum(v["호출"] for v in by_task.values()), "cache_hits": sum(v["캐시"] for v in by_task.values()),
            "mapping": acc, "causes": dict(causes.most_common()), "prescriptions": len(rx),
            "plan_rows": len(plan.get("rows") or []), "brief": brief, "failed_events": fails, "fallback_logs": fb[:20],
            "customers": len(store.get(rid, "table:customers") or []), "orders": len(store.get(rid, "table:orders") or []),
            "devices": len(store.get(rid, "table:devices") or []), "responses": len(store.get(rid, "table:responses") or []),
            "memos": len(store.get(rid, "table:sales_memos") or []), "bank": len(store.get(rid, "table:question_bank") or []),
            "profiles": [(p["customer_type"], p["mode"]) for p in store.get(rid, "data_profiles") or []]}


def report(r: dict) -> str:
    L = [f"# 본선 리허설 결과 ({'실제 모델' if r['real'] else '가상 모델'}, {time.strftime('%Y-%m-%d %H:%M')})", "",
         f"- 실행 {r['run']}: {r['status']} @ {r['step']}" + (f", 오류 {r['error']}" if r.get("error") else ""),
         f"- 전체 {r['seconds']}초, 호출 {r['n_calls']}번(캐시 {r['cache_hits']}), 비용 {r['cost']}달러",
         f"- 표준 표: 고객 {r['customers']}, 주문 {r['orders']}, 기기 {r['devices']}, 응답 {r['responses']}, 영업 메모 {r['memos']}, 보기 코드표 {r['bank']}",
         f"- 데이터 모드: {r['profiles']}", f"- 매핑 정확도: 표 종류 {r['mapping'].get('tables')}, 열 {r['mapping'].get('columns')}",
         f"- 원인 코드 분포: {r['causes']}", f"- 처방(선택) {r['prescriptions']}건, 액션플랜 {r['plan_rows']}줄, 방문 브리핑 {r['brief']}", "",
         "| 단계 | 시간(초) | 끝 | 호출 | 캐시 | 실패 | 비용 |", "|---|---|---|---|---|---|---|"]
    for s in r["steps"]:
        c = r["calls"].get(s["단계"]) or {}
        L.append(f"| {s['단계']} | {s['시간(초)']} | {s['끝']} | {c.get('호출', 0)} | {c.get('캐시', 0)} | {c.get('실패', 0)} | {c.get('비용', 0)} |")
    other = {k: v for k, v in r["calls"].items() if k not in {s['단계'] for s in r["steps"]}}
    if other:
        L += ["", "단계 이름과 다른 호출 작업: " + ", ".join(f"{k} {v['호출']}번 {v['비용']}달러" for k, v in other.items())]
    L += ["", "## 매핑", ""] + [f"- {x['표']}: {x['표 종류']}, 열 {x['열']} {x['가로형']}" for x in r["mapping"].get("rows") or []]
    if r["mapping"].get("wrong"):
        L += ["", "틀린 열:"] + [f"- {w}" for w in r["mapping"]["wrong"]]
    if r["failed_events"] or r["approve_errors"]:
        L += ["", "## 실패", ""] + [f"- {x}" for x in r["failed_events"] + r["approve_errors"]]
    if r["fallback_logs"]:
        L += ["", "## 규칙 대체·확인 필요 기록", ""] + [f"- {x}" for x in r["fallback_logs"]]
    return "\n".join(L) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--budget", type=float, default=2.8)
    ap.add_argument("--out", default=str(ROOT / "data" / "rehearsal"))
    args = ap.parse_args()
    os.environ["AX_COMPANY_DIR"] = tempfile.mkdtemp(prefix="reh_")
    if args.real:
        os.environ["AX_LLM_PROVIDER"] = "openai"
    out = Path(args.out)
    tag = "real" if args.real else "fake"
    r = run(out, real=args.real, budget=args.budget, tag=tag)
    (out / f"report_{tag}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out / f"report_{tag}.md").write_text(report(r), encoding="utf-8")
    print(report(r))
    return 0 if r["status"] in ("done", "waiting_approval") and not r.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
