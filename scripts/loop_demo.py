"""시연 순환 한 바퀴 (11/23 33부 E1). 고정본 복사본에서 화면과 같은 순서로 돌려 숫자를 확인한다(고정본은 바꾸지 않음).

    .venv/bin/python scripts/loop_demo.py                 # 키 없이 재생(응답 캐시). 캐시를 빗나간 호출 수를 센다
    .venv/bin/python scripts/loop_demo.py --next-rx       # 끝에 B-04 처방 다시 고르기를 한 번 더(우리 처방 결과가 든 입력이라
                                                          # 캐시가 없어 실제 호출, 키 필요. 비용 상한 --budget)

순서: '새 소식 확인'(갱신 실행, 승인 ② 전이라야 응답 캐시가 맞음) → 실행 I 승인 ② → 갱신 승인 ②(B-04 처방 다시) → 오늘 할 일에서 B-04 할 일 완료 →
실행 재생의 시간 앞당기기 → 기대와 실제(B-04 '갱신 · 실행함')와 우리 처방 결과(A12 성공 가능성 전후).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))


def _names(lst: Path) -> dict[str, str]:
    out = {}
    for line in lst.read_text(encoding="utf-8").splitlines():
        p = line.split()
        if len(p) >= 2:
            out[p[0]] = p[1].rstrip(":")
    return out


def run(db: Path, *, next_rx: bool = False, budget: float = 1.0, today: str = "2026-11-25", until: str | None = None) -> dict:
    from axagent.config import Settings
    from axagent.decide.prescribe import SuccessRule
    from axagent.llm.client import build_replay_llm
    from axagent.pipelines import registry
    from axagent.pipelines.update import start as update_start
    from axagent.refdata import load_refdata
    from axagent.state import Runner, Store
    from axagent.track import loop
    from axagent.ui import data

    st = Store(db)
    llm = build_replay_llm(dataclasses.replace(Settings(), db_path=db))
    llm.max_cost_per_run = budget
    rn = Runner(st, llm, registry())
    i_rid = _names(ROOT / "data" / "runs" / "demo_fixed_runs.txt")["I"]
    out: dict = {"I": i_rid}
    calls0 = st.db.execute("SELECT COALESCE(MAX(rowid), 0) FROM llm_calls").fetchone()[0]
    u = update_start(st, rn, i_rid, by="화면")                           # '새 소식 확인'(녹화 장면 5, 승인 ② 전)
    ur = st.get_run(u)
    if until == "update":                                                # 캡처용: 새 소식 확인 뒤에서 멈춤
        return out
    run_ = st.get_run(i_rid)
    if run_["status"] == "waiting_approval" and run_["current_step"] == "actionplan":
        r = rn.approve(i_rid, by="영업 팀장")                            # 승인 ②(회차, 녹화 장면 12)
        out["approve2"] = f"{r['status']} @ {r.get('current_step')}"
    out["update"] = {"run": u, "status": ur["status"], "step": ur["current_step"],
                     "handoffs": [(h["to"], h["target"], h.get("mode")) for h in st.get(u, "update_handoffs") or []],
                     "picks": st.get(u, "update_rx_picks")}
    if ur["status"] == "waiting_approval" and ur["current_step"] == "update_rx":
        rn.approve(u, by="영업 팀장")                                     # 갱신 승인 ②
    todos = loop.rx_todos(st, i_rid)
    t = next((x for x in todos if x["rx"]["source"] == loop.UPDATE_SRC and x["target"] == "B-04"), None)
    out["todos"] = {"회차": sum(x["rx"]["source"] == loop.ROUND for x in todos), "갱신": sum(x["rx"]["source"] == loop.UPDATE_SRC for x in todos)}
    if until == "approve":                                               # 캡처용: 승인 뒤, 할 일 완료 전에서 멈춤
        return out
    if t:
        out["todo"] = {k: t[k] for k in ("target", "role", "todo", "due", "kind")}
        out["record"] = loop.complete_todo(st, t, by="김영업", role="영업 담당자", note="사장님과 행사 템플릿 일정 잡음", day=today)
    tf = data.time_forward(st, i_rid, "영업 팀장")
    ex = loop.executed_keys(st, i_rid)
    rows = []
    for e in tf["effects"]:
        src = e.get("출처") or loop.ROUND
        ran = next((x.get("실행") for x in tf["executed"] if x["대상"] == e["대상"] and x["액션"] == e["액션"]
                    and (x.get("출처") or loop.ROUND) == src), None)
        key = loop.rx_key(e.get("_run") or i_rid, e["대상"], str(e["액션"]).split(" ")[0])
        rows.append({"대상": e["대상"], "액션": e["액션"], "출처": src, "실행": loop.exec_label(key, ran, ex),
                     "예상": e["예상 효과(월, 원)"], "결과": e["가상 결과(월, 원)"]})
    out["effects"] = rows
    cases = st.get(i_rid, "rx_outcome_cases") or []
    out["cases"] = [{k: c[k] for k in ("id", "target", "action_ids", "cause_codes", "result", "basis", "virtual", "rx_source")}
                    for c in cases]
    lib = (st.get(i_rid, "case_library") or {}).get("cases") or st.get(i_rid, "cases") or []
    rule = SuccessRule.from_ref(load_refdata(st.get_run(i_rid)["config"].get("assets_dir")))
    own = loop.own_cases(st, i_rid, virtual_ok=loop.showcase(st.get_run(i_rid)["config"]))
    b04 = next((c for c in cases if c["target"] == "B-04"), None)
    if b04:
        out["preview_b04"] = loop.success_preview(lib, own, b04["cause_codes"], b04["action_ids"][0], rule)
    if next_rx and b04:                                                  # 다음 처방: 우리 처방 결과가 든 처방 다시 고르기
        from axagent.track import update as up

        up.enqueue(st, i_rid, news=[{"customer_code": "B-04", "date": "2026-03-28", "kind": "방문 결과", "author": "김영업",
                                     "source": "화면", "content": "방문 뒤에도 필름 단가가 부담이라 계약을 끝낼지 다시 고민 중이라고 함"}])
        rid2 = rn.start(up.UPDATE, {"base_run": i_rid, "llm_provider": st.get_run(i_rid)["config"].get("llm_provider"),
                                    "assets_dir": st.get_run(i_rid)["config"].get("assets_dir"), "today": st.get_run(i_rid)["config"].get("today"),
                                    "real_generated": st.get_run(i_rid)["config"].get("real_generated"),
                                    "seed": st.get_run(i_rid)["config"].get("seed"), "synthetic": st.get_run(i_rid)["config"].get("synthetic"),
                                    "started_by": "순환 시연", "force_handoff": {"represcribe": ["B-04"]}})
        rn.run(rid2)
        res = st.get(rid2, "update_rx_result") or {}
        out["next_rx"] = {"run": rid2, "mode": (res.get("log") or {}).get("mode"), "own_cases": (res.get("log") or {}).get("own_cases"),
                          "picks": [{"action": p["action_id"], "status": p["status"], "success_p": p["numbers"]["success_p"],
                                     "basis": p["numbers"]["success_basis"]} for p in res.get("prescriptions") or []
                                    if p["target"] == "B-04"]}
    calls = st.db.execute("SELECT cached, COUNT(*), COALESCE(SUM(cost_usd), 0) FROM llm_calls WHERE rowid > ? GROUP BY cached",
                          (calls0,)).fetchall()
    out["calls"] = {("캐시" if c else "실제·대체"): {"n": n, "cost": round(cost, 4)} for c, n, cost in calls}
    out["fallback_demo"] = st.db.execute("SELECT COUNT(*) FROM llm_calls WHERE rowid > ? AND provider LIKE 'fake%'",
                                         (calls0,)).fetchone()[0]
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "data" / "loop_demo" / "loop.sqlite"))
    ap.add_argument("--next-rx", action="store_true")
    ap.add_argument("--budget", type=float, default=1.0)
    ap.add_argument("--until", choices=["update", "approve"], help="캡처용: 그 단계 뒤에서 멈춤")
    args = ap.parse_args()
    from demo_fixed import FIXED, _backup, _clear

    db = Path(args.db)
    db.parent.mkdir(parents=True, exist_ok=True)
    _clear(db)
    _backup(FIXED, db)
    sqlite3.connect(db).close()
    print(json.dumps(run(db, next_rx=args.next_rx, budget=args.budget, until=args.until), ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
