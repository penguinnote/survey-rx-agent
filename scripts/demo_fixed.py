"""시연 DB 고정본 (11/21). 시연 DB는 한 번 만들어 고정본으로 두고, 리허설·녹화·본선에서는 고정본을 복사한 작업본을 쓴다.

    .venv/bin/python scripts/demo_fixed.py make       # 작업본(data/runs/demo.sqlite)을 고정본으로 굳힌다. 11/21에 한 번
    .venv/bin/python scripts/demo_fixed.py restore    # 고정본에서 작업본을 새로 만든다. 시연 전마다, 승인을 잘못 눌렀을 때
    .venv/bin/python scripts/demo_fixed.py keep-prev  # 고정본 재생성 때만: 지금 고정본을 demo_fixed_prev.sqlite로 옮긴다
    .venv/bin/python scripts/demo_fixed.py add-order  # 34부: '승인 ② 뒤 새 소식 확인' 순서의 응답 캐시를 채운 다음 판(_next)을 만든다
    .venv/bin/python scripts/demo_fixed.py fill-cache # 고정본 재생성 때만: 승인 뒤 이어지는 단계를 복사본에서 실제 모델로 한 번
                                                      # 돌려 응답 캐시를 채우고, 캐시 행만 고정본에 옮긴다(실제 API 비용이 듦)

- 고정본: data/runs/demo_fixed.sqlite, 실행 이름과 ID: data/runs/demo_fixed_runs.txt (data/는 git에 올라가지 않는다)
- 시연 DB를 당일에 다시 만들지 않는다(demo_seed.py를 돌리지 않는다). 화면에서 승인이나 시간 앞당기기를 누르면 작업본만 바뀐다.
- 응답 캐시(11/22 17부 결정 2): 캐시는 고정본 파일 안의 llm_cache 표라 고정본을 복사하면(USB 포함) 함께 옮겨진다. 시연 때 화면에서
  같은 승인을 누르면 캐시에서 같은 결과가 바로 나오고 비용이 들지 않는다. 캐시에 없고 키나 네트워크도 없을 때만 시연용 가상 모델로
  내려가고 회차 진행판에 알린다. 캐시 채우기는 고정본 재생성 때 fill-cache로 한다(지금 고정본에는 아직 채우지 않음).
- 고정본 보호(11/22 16부): demo_fixed.sqlite와 demo_fixed_prev.sqlite는 읽기 전용 파일로 두고, 앱의 Store와 LLM 계층은 이 이름을
  열면 거부한다. 이 스크립트도 고정본은 읽기 전용(sqlite URI mode=ro)으로만 열어 복사하고, 새 고정본은 복사본에서 만든 뒤 파일을 바꿔
  넣는다(밤사이 이전 고정본을 앱의 Store로 열어 파일 머리가 바뀐 일 뒤).
- SQLite 백업 API로 복사해 WAL 파일이 남지 않는 한 파일로 만든다. 복원은 작업본과 그 -wal, -shm을 지운 뒤 복사한다
  (예전 -wal이 남으면 새 파일에 잘못 적용될 수 있다). 복원 전에는 담당자 화면과 응답 화면을 끈다.
"""

from __future__ import annotations

import argparse
import json
import hashlib
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data" / "runs"
WORK, FIXED = RUNS / "demo.sqlite", RUNS / "demo_fixed.sqlite"
WORK_LIST, FIXED_LIST = RUNS / "demo_runs.txt", RUNS / "demo_fixed_runs.txt"
PREV, PREV_LIST = RUNS / "demo_fixed_prev.sqlite", RUNS / "demo_fixed_prev_runs.txt"
READ_ONLY = 0o444


def _digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:12]


def _ro(p: Path) -> sqlite3.Connection:
    """읽기 전용으로 연다(파일을 바꾸지 않음). 고정본은 이렇게만 연다."""
    return sqlite3.connect(f"file:{p}?mode=ro", uri=True)


def _backup(src: Path, dst: Path, *, read_only: bool = False) -> None:
    """src를 한 파일로 복사한다(src는 읽기 전용으로 엶). read_only면 만든 파일을 읽기 전용으로 바꾼다."""
    tmp = dst.with_name(dst.name + ".tmp")
    tmp.unlink(missing_ok=True)
    a = _ro(src)
    try:
        with sqlite3.connect(tmp) as b:
            a.backup(b)
            b.execute("PRAGMA journal_mode=DELETE")
        b.close()
    finally:
        a.close()
    if read_only:
        tmp.chmod(READ_ONLY)
    tmp.replace(dst)


def _clear(db: Path) -> None:
    for f in (db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
        f.unlink(missing_ok=True)


def make() -> int:
    if not WORK.exists() or not WORK_LIST.exists():
        print(f"작업본이 없습니다: {WORK} (먼저 demo_seed.py --db data/runs/demo.sqlite --fresh)")
        return 2
    if FIXED.exists():
        print(f"고정본이 이미 있습니다: {FIXED} ({_digest(FIXED)}). 다시 굳히려면 고정본을 직접 지운 뒤 돌린다")
        return 2
    _backup(WORK, FIXED, read_only=True)
    shutil.copyfile(WORK_LIST, FIXED_LIST)
    print(f"고정본 {FIXED} ({_digest(FIXED)})")
    print(FIXED_LIST.read_text(encoding="utf-8"), end="")
    return 0


def restore() -> int:
    if not FIXED.exists():
        print(f"고정본이 없습니다: {FIXED}")
        return 2
    _clear(WORK)
    _backup(FIXED, WORK)
    shutil.copyfile(FIXED_LIST, WORK_LIST)
    print(f"작업본 {WORK}를 고정본({_digest(FIXED)})에서 새로 만듦")
    print(WORK_LIST.read_text(encoding="utf-8"), end="")
    return 0


def fill_cache(fixed: Path = FIXED, work: Path | None = None, *, today: str | None = None, llm_factory=None,
               by: str = "캐시 채우기", budget: float | None = None) -> dict:
    """승인 뒤 이어지는 단계를 고정본 복사본(work)에서 한 번 돌려 응답 캐시를 채우고, 캐시 행만 고정본에 옮긴다.
    고정본의 실행 상태는 그대로다. 승인을 기다리는 실행마다 시연에서 누를 승인 한 번을 누르고 다음 승인 대기나 끝까지 돌린다.
    config에 llm_provider=응답 캐시 재생과 today(채운 날)를 고정본에도 넣는다: 처방 날짜가 시연 날에도 같은 프롬프트가 되게.
    llm_factory(work)는 시험용(기본은 실제 공급자로 만든 재생 LLM: 실제 API 비용이 든다)."""
    import dataclasses
    import json
    import time

    sys.path.insert(0, str(ROOT / "src"))
    from axagent.config import Settings
    from axagent.llm.client import REPLAY, build_replay_llm
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    work = work or fixed.with_name("demo_fill_work.sqlite")
    _clear(work)
    _backup(fixed, work)
    today = today or time.strftime("%Y-%m-%d")
    llm = llm_factory(work) if llm_factory else build_replay_llm(dataclasses.replace(Settings(), db_path=work))
    store = Store(work)
    runner = Runner(store, llm, registry())
    touched, ran = {}, []

    def spent() -> float:
        row = store.db.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_calls WHERE cached = 0").fetchone()
        return float(row[0] or 0.0)

    start = spent()
    for r in store.list_runs(200):
        if budget is not None:                      # 전체 상한: 남은 금액을 이 실행의 상한으로, 거의 다 썼으면 멈춘다
            left = budget - (spent() - start)
            if left < 0.05:
                ran.append({"run": r["run_id"], "skipped": f"비용 상한 {budget}달러에 닿음"})
                continue
            llm.max_cost_per_run = left
        rid = r["run_id"]
        run = store.get_run(rid)
        if run["status"] != "waiting_approval":
            continue
        cfg = run["config"]
        cfg.update(llm_provider=REPLAY, today=cfg.get("today") or today)
        store.db.execute("UPDATE runs SET config_json = ? WHERE run_id = ?", (json.dumps(cfg, ensure_ascii=False), rid))
        touched[rid] = cfg["today"]
        after = runner.approve(rid, comment="응답 캐시 채우기(복사본)", by=by)
        ran.append({"run": rid, "from": run["current_step"], "to": after["current_step"], "status": after["status"]})
    # 고정본에는 쓰지 않는다: 고정본 복사본(next)에 캐시 행과 config를 넣고, 다 되면 파일을 바꿔 넣는다(16부 고정본 보호)
    nxt = fixed.with_name(fixed.stem + "_next.sqlite")
    _clear(nxt)
    _backup(fixed, nxt)
    with _ro(fixed) as db0:
        before = db0.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0]
    db0.close()
    with sqlite3.connect(nxt) as db:
        db.execute("ATTACH DATABASE ? AS w", (str(work),))
        db.execute("INSERT OR IGNORE INTO llm_cache SELECT * FROM w.llm_cache")
        for rid, td in touched.items():
            row = db.execute("SELECT config_json FROM runs WHERE run_id = ?", (rid,)).fetchone()
            cfg = json.loads(row[0] or "{}")
            cfg.update(llm_provider=REPLAY, today=td)
            db.execute("UPDATE runs SET config_json = ? WHERE run_id = ?", (json.dumps(cfg, ensure_ascii=False), rid))
        db.commit()
        db.execute("DETACH DATABASE w")
        # 파일 하나만 복사해도(USB) 캐시가 옮겨지게 본 파일에 합치고 한 파일 모드로(시험에서 -wal에만 남아 빠진 일, 17부)
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.execute("PRAGMA journal_mode=DELETE")
        after_n = db.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0]
    db.close()
    nxt.chmod(READ_ONLY)
    nxt.replace(fixed)
    return {"runs": ran, "cache_rows_added": after_n - before, "today": today, "work": str(work),
            "spent": round(spent() - start, 4)}


def add_update(fixed: Path = FIXED, *, budget: float = 2.5, llm_factory=None) -> dict:
    """31부: 고정본에 새 소식 대기열과 기획안 연결(승인 대기)을 더하고, '새 소식 확인'의 응답 캐시를 채운다.
    기존 실행 A~K는 그대로(복사, 프롬프트를 바꾸지 않아 캐시가 맞음). 새 단계(기획 연결, 갱신 에이전트, 새 글 원인 코딩)만 실제 모델.
    1) 고정본 복사본(stage)에 실행 I 대기열과 기획 연결 실행을 만든다(기획 연결 에이전트 실제 호출, 결과와 캐시 저장).
    2) stage를 복사한 work에서 갱신 실행을 한 번 돌려(갱신 에이전트·원인 코딩 실제 호출) 캐시를 채운다.
    3) work의 캐시 행만 stage에 옮긴 것이 새 고정본 후보(demo_fixed_next.sqlite). 바꿔 넣기는 keep-prev 뒤 make-from-next로.
    llm_factory(db)는 시험용(기본은 실제 공급자 재생 LLM: 실제 API 비용)."""
    import dataclasses
    import json

    sys.path.insert(0, str(ROOT / "src"))
    sys.path.insert(0, str(ROOT / "scripts"))
    from demo_seed import stage_update_demo

    from axagent.config import Settings
    from axagent.llm.client import REPLAY, build_replay_llm
    from axagent.pipelines import registry
    from axagent.pipelines.update import start as update_start
    from axagent.state import Runner, Store

    names = {}
    for line in (FIXED_LIST.read_text(encoding="utf-8").splitlines() if FIXED_LIST.exists() else []):
        parts = line.split()
        if len(parts) >= 2:
            names[parts[0]] = parts[1].rstrip(":")
    i_rid = names["I"]
    stage = fixed.with_name("demo_fixed_stage.sqlite")
    _clear(stage)
    _backup(fixed, stage)
    mk = llm_factory or (lambda db: build_replay_llm(dataclasses.replace(Settings(), db_path=db)))

    def spent(st) -> float:
        row = st.db.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_calls WHERE cached = 0 AND provider NOT LIKE 'fake%'").fetchone()
        return float(row[0] or 0.0)

    st = Store(stage)
    llm = mk(stage)
    llm.max_cost_per_run = budget
    s0 = spent(st)                                  # 복사한 고정본의 예전 호출 비용(빼고 셈)
    plan_rid = stage_update_demo(st, Runner(st, llm, registry()), i_rid, None)
    s1 = spent(st) - s0
    plan = st.get_run(plan_rid)
    if plan["status"] != "waiting_approval":
        raise RuntimeError(f"기획 연결 실행이 승인 대기에서 멈추지 않음: {plan['status']} {plan.get('error')}")
    cfg = plan["config"]
    cfg["llm_provider"] = REPLAY
    st.db.execute("UPDATE runs SET config_json = ? WHERE run_id = ?", (json.dumps(cfg, ensure_ascii=False), plan_rid))
    st.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    st.close() if hasattr(st, "close") else None
    work = fixed.with_name("demo_update_work.sqlite")
    _clear(work)
    sqlite3.connect(stage).execute("PRAGMA wal_checkpoint(TRUNCATE)").close()
    _backup(stage, work)
    wst = Store(work)
    wl = mk(work)
    wl.max_cost_per_run = max(0.05, budget - s1)
    urid = update_start(wst, Runner(wst, wl, registry()), i_rid, by="캐시 채우기")
    s2 = spent(wst) - s0 - s1
    urun = wst.get_run(urid)
    if urun["status"] == "failed":
        raise RuntimeError(f"갱신 실행 실패: {urun.get('error')}")
    nxt = fixed.with_name(fixed.stem + "_next.sqlite")
    _clear(nxt)
    _backup(stage, nxt)
    with sqlite3.connect(nxt) as db:
        db.execute("ATTACH DATABASE ? AS w", (str(work),))
        db.execute("INSERT OR IGNORE INTO llm_cache SELECT * FROM w.llm_cache")
        db.commit()
        db.execute("DETACH DATABASE w")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.execute("PRAGMA journal_mode=DELETE")
    db.close()
    return {"plan_run": plan_rid, "update_run_in_work": urid, "update_status": urun["status"], "update_step": urun["current_step"],
            "spent_plan": round(s1, 4), "spent_update": round(s2, 4), "next": str(nxt), "stage": str(stage), "work": str(work),
            "decisions": [(d["target"], d["actions"], d["by"], d["status"]) for d in wst.get(urid, "update_decisions") or []],
            "update_log_mode": (wst.get(urid, "update_log") or {}).get("mode")}


def add_order(fixed: Path = FIXED, *, budget: float = 0.3, llm_factory=None) -> dict:
    """34부 B1: '새 소식 확인'을 실행 I 승인 ② 뒤에 하는 순서의 응답 캐시를 채운다. 승인 상태가 갱신 에이전트 입력(지난 판단)에 들어가
    순서마다 입력이 다르다. 고정본 복사본(work)에서 승인 ② → 새 소식 확인을 한 번 돌리고(새 입력만 실제 호출), work의 캐시 행만
    고정본 복사본(next)에 옮긴다. 실행 A~K, P와 대기열은 그대로(work의 실행은 옮기지 않음). 바꿔 넣기는 keep-prev 뒤 make-from-next."""
    import dataclasses

    sys.path.insert(0, str(ROOT / "src"))
    from axagent.config import Settings
    from axagent.llm.client import build_replay_llm
    from axagent.pipelines import registry
    from axagent.pipelines.update import start as update_start
    from axagent.state import Runner, Store

    names = {}
    for line in (FIXED_LIST.read_text(encoding="utf-8").splitlines() if FIXED_LIST.exists() else []):
        parts = line.split()
        if len(parts) >= 2:
            names[parts[0]] = parts[1].rstrip(":")
    i_rid = names["I"]
    work = fixed.with_name("demo_order_work.sqlite")
    _clear(work)
    _backup(fixed, work)
    mk = llm_factory or (lambda db: build_replay_llm(dataclasses.replace(Settings(), db_path=db)))
    wst = Store(work)
    wl = mk(work)
    wl.max_cost_per_run = budget
    q = "SELECT COALESCE(SUM(cost_usd), 0), COUNT(*) FROM llm_calls WHERE cached = 0 AND provider NOT LIKE 'fake%'"
    c0, n0 = wst.db.execute(q).fetchone()
    rn = Runner(wst, wl, registry())
    r = rn.approve(i_rid, by="영업 팀장")
    urid = update_start(wst, rn, i_rid, by="캐시 채우기(승인 ② 뒤)")
    c1, n1 = wst.db.execute(q).fetchone()
    urun = wst.get_run(urid)
    if urun["status"] == "failed":
        raise RuntimeError(f"갱신 실행 실패: {urun.get('error')}")
    fake = wst.db.execute("SELECT COUNT(*) FROM llm_calls WHERE provider LIKE 'fake%'").fetchone()[0]
    wst.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    nxt = fixed.with_name(fixed.stem + "_next.sqlite")
    _clear(nxt)
    _backup(fixed, nxt)
    with sqlite3.connect(nxt) as db:
        before = db.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0]
        db.execute("ATTACH DATABASE ? AS w", (str(work),))
        db.execute("INSERT OR IGNORE INTO llm_cache SELECT * FROM w.llm_cache")
        db.commit()
        after = db.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0]
        db.execute("DETACH DATABASE w")
        db.execute("PRAGMA journal_mode=DELETE")
    db.close()
    return {"approve2": f"{r['status']} @ {r.get('current_step')}", "update_run_in_work": urid, "update_status": urun["status"],
            "update_step": urun["current_step"], "spent": round(c1 - c0, 4), "real_calls": n1 - n0, "fake_rows": fake,
            "cache_rows": [before, after], "next": str(nxt),
            "decisions": [(d["target"], d["actions"], d["by"], d["status"]) for d in wst.get(urid, "update_decisions") or []],
            "handoffs": [(h["to"], h["target"], h.get("mode")) for h in wst.get(urid, "update_handoffs") or []],
            "picks": [(p["target"], p.get("action_id")) for p in wst.get(urid, "update_rx_picks") or []]}


def make_from_next() -> int:
    """add-update가 만든 demo_fixed_next.sqlite를 새 고정본으로(읽기 전용). 먼저 keep-prev로 지금 고정본을 prev로 옮긴다."""
    nxt = FIXED.with_name(FIXED.stem + "_next.sqlite")
    if FIXED.exists():
        print("지금 고정본이 아직 있습니다. 먼저 keep-prev")
        return 2
    if not nxt.exists():
        print(f"{nxt.name}가 없습니다. 먼저 add-update")
        return 2
    _backup(nxt, FIXED, read_only=True)
    if PREV_LIST.exists() and not FIXED_LIST.exists():
        shutil.copyfile(PREV_LIST, FIXED_LIST)
    print(f"새 고정본 {FIXED} ({_digest(FIXED)})")
    return 0


def keep_prev() -> int:
    """고정본 재생성 때: 지금 고정본을 demo_fixed_prev.sqlite로 옮긴다(읽기 전용 그대로). 이미 prev가 있으면 날짜를 붙여 남긴다."""
    import time

    if not FIXED.exists():
        print(f"고정본이 없습니다: {FIXED}")
        return 2
    if PREV.exists():
        old = PREV.with_name(f"demo_fixed_prev_{time.strftime('%m%d-%H%M%S')}.sqlite")
        PREV.replace(old)
        print(f"예전 prev는 {old.name}로 남김")
    FIXED.replace(PREV)
    PREV.chmod(READ_ONLY)
    if FIXED_LIST.exists():
        shutil.copyfile(FIXED_LIST, PREV_LIST)
    print(f"고정본을 {PREV.name}({_digest(PREV)})로 옮김. 이제 make로 새 고정본을 만든다")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["make", "restore", "fill-cache", "keep-prev", "add-update", "add-order", "make-from-next"])
    ap.add_argument("--today", help="fill-cache: 처방 기한 계산에 쓸 오늘(시연 날짜와 같게)")
    ap.add_argument("--budget", type=float, help="fill-cache: 실제 호출 비용 상한(달러, 전체)")
    args = ap.parse_args()
    if args.action == "keep-prev":
        return keep_prev()
    if args.action == "add-update":
        rep = add_update(budget=args.budget or 2.5)
        print(json.dumps(rep, ensure_ascii=False, indent=1))
        return 0
    if args.action == "add-order":
        rep = add_order(budget=args.budget or 0.3)
        print(json.dumps(rep, ensure_ascii=False, indent=1))
        return 0
    if args.action == "make-from-next":
        return make_from_next()
    if args.action == "fill-cache":
        if not FIXED.exists():
            print(f"고정본이 없습니다: {FIXED}")
            return 2
        rep = fill_cache(today=args.today, budget=args.budget)
        print(rep)
        print(f"고정본 {FIXED} ({_digest(FIXED)}). 지문이 바뀌었으니 당일운영의 지문을 새로 적는다")
        return 0
    return make() if args.action == "make" else restore()


if __name__ == "__main__":
    sys.exit(main())
