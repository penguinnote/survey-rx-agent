"""분야 시연 DB (11/23 24부). 섹터·세부 업종 화면을 보이는 시연 DB를 시연 고정본(demo_fixed.sqlite)과 따로 만든다.

    .venv/bin/python scripts/demo_sector.py data            # 가상 자료를 저장소 밖(~/dev/ax-sector-demo)에 만든다
    .venv/bin/python scripts/demo_sector.py build --real    # 업종 열 없는 판으로 실행을 만든다(작업 파일 data/runs/demo_sector_build.sqlite)
    .venv/bin/python scripts/demo_sector.py freeze          # 만든 실행을 data/runs/demo_sector.sqlite(읽기 전용)로 굳힌다
    .venv/bin/python scripts/demo_sector.py restore         # 고정본에서 작업본(data/runs/demo_sector_work.sqlite)을 만든다
    .venv/bin/python scripts/demo_sector.py accuracy        # 분류 일치율(정답 answers.json과 비교)

- build --real: 세부 업종 AI 분류(sector_classify)와 개인 고객 사용 상황 분류(occasion_coding)만 실제 모델(OpenAI)로 부르고,
  나머지 단계는 시연용 가상 모델과 규칙으로 간다(실제 비용 상한 --budget, 기본 0.4달러). 크레딧 부족이면 재시도 없이 멈춘다.
  --real 없이 돌리면 분류도 가상(다른 이름 낱말)으로 한다(비용 없음, 미리 돌려 보기용).
- 만든 실행은 승인 ②(액션플랜)에서 멈춘다. 굳히기 전에 실행 설정의 llm_provider를 시연용 가상 모델로 바꿔, 화면에서 승인해도
  실제 API를 부르지 않는다(분류 결과는 이미 저장돼 있음).
- 고정본 보호는 demo_fixed와 같다: 앱의 Store가 demo_sector.sqlite를 열면 거부하고, 이 스크립트는 읽기 전용으로만 열어 복사한다.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
RUNS = ROOT / "data" / "runs"
BUILD, FIXED, WORK = RUNS / "demo_sector_build.sqlite", RUNS / "demo_sector.sqlite", RUNS / "demo_sector_work.sqlite"
BUILD_LIST, FIXED_LIST, WORK_LIST = (RUNS / "demo_sector_build_runs.txt", RUNS / "demo_sector_runs.txt",
                                     RUNS / "demo_sector_work_runs.txt")
DATA = Path.home() / "dev" / "ax-sector-demo"
REAL_TASKS = ("sector_classify", "occasion_coding")
TODAY = "2026-11-24"


class RoutingLLM:
    """작업 이름에 따라 실제 모델과 시연용 가상 모델로 나눠 부르는 LLM. 나머지 속성은 가상 모델 LLM을 그대로 쓴다.
    real_tasks가 있으면 섹터 단계가 그 작업만 실제 경로(AI 분류)로 간다(sectors.step.real_for)."""

    def __init__(self, real: Any, demo: Any, tasks: tuple[str, ...]):
        self._real, self._demo = real, demo
        self.real_tasks = set(tasks) if real is not None else set()

    def structured(self, schema: Any, *, task: str = "", **kw: Any) -> Any:
        llm = self._real if task in self.real_tasks else self._demo
        return llm.structured(schema, task=task, **kw)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._demo, name)


def spent_usd(db: Path) -> float:
    with sqlite3.connect(db) as c:
        try:
            return float(c.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_calls WHERE cached = 0 "
                                   "AND provider NOT LIKE 'fake%'").fetchone()[0])
        except sqlite3.OperationalError:
            return 0.0


def files_of(variant: str, data: Path = DATA) -> list[str]:
    d = data / variant
    if not d.exists():
        raise SystemExit(f"자료가 없습니다: {d} (먼저 `scripts/demo_sector.py data`)")
    return [str(p) for p in sorted(d.glob("*.csv"))]


def build(db: Path, *, real: bool, budget: float, variant: str = "without_industry", names: bool = False,
          label: str = "분야 시연", tasks: tuple[str, ...] = REAL_TASKS, data: Path = DATA,
          sectors: bool = True) -> tuple[str, dict]:
    import dataclasses

    from demo_seed import DEMO_ASSUMPTIONS, DEMO_NOTICE_VALUES, DEMO_SEED

    from axagent.config import Settings
    from axagent.llm import LLM, build_llm
    from axagent.llm.client import build_provider
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    store = Store(db)
    demo = LLM(demo_provider(), db_path=db, cache=False)
    rl = None
    if real:
        st = dataclasses.replace(Settings(), provider="openai", db_path=db)
        rl = build_llm(st, provider=build_provider(st))
        rl.max_cost_per_run = max(0.0, budget - spent_usd(db))
        if rl.max_cost_per_run < 0.02:
            raise SystemExit(f"비용 상한 {budget}달러에 거의 닿음(쓴 돈 {spent_usd(db):.4f})")
    llm = RoutingLLM(rl, demo, tasks)
    runner = Runner(store, llm, registry())
    config = {"inputs": files_of(variant, data), "llm_mapping": False, "llm_provider": DEMO,
              "assumption_overrides": DEMO_ASSUMPTIONS, "notice_values": DEMO_NOTICE_VALUES, "seed": DEMO_SEED,
              "synthetic": True, "no_template": True, "today": TODAY, "cases_market": False,
              "sectors": sectors, "sector_names_to_model": names,
              "sector_demo": {"variant": variant, "real_tasks": sorted(llm.real_tasks), "label": label}}
    if not sectors:                     # 섹터를 켜지 않은 예전 실행과 같은 설정(시험용)
        for k in ("sectors", "sector_names_to_model", "sector_demo"):
            config.pop(k)
    rid = runner.start("survey", config)
    run = runner.run(rid)
    for _ in range(14):                 # 승인 ②까지 승인. 인터뷰 단계는 대화 없이 마감(분야 화면과 상관없음)
        if run["status"] != "waiting_approval" or run["current_step"] == "actionplan":
            break
        run = runner.approve(rid, by="demo_sector")
    return rid, run


def accuracy(db: Path, rid: str, *, ro: bool = False, data: Path = DATA) -> dict[str, Any]:
    """세부 업종 분류와 사용 상황 분류를 정답과 비교. 분류 확인 필요로 남긴 것은 따로 센다."""
    ans = json.loads((data / "answers.json").read_text(encoding="utf-8"))
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True) if ro else sqlite3.connect(db)
    try:
        def get(key: str) -> Any:
            row = con.execute("SELECT data_json FROM artifacts WHERE run_id = ? AND key = ? ORDER BY version DESC LIMIT 1",
                              (rid, key)).fetchone()
            return json.loads(row[0]) if row else None
        assign = get("sector_assign") or {}
        occ = get("occasion_codes") or []
    finally:
        con.close()
    out: dict[str, Any] = {}
    truth = ans["industry_of"]
    got = {c: a for c, a in assign.items() if c in truth}
    ok = sum(1 for c, a in got.items() if a.get("industry") == truth[c])
    check = [c for c, a in got.items() if a.get("needs_check")]
    ok_sure = sum(1 for c, a in got.items() if not a.get("needs_check") and a.get("industry") == truth[c])
    sure = len(got) - len(check)
    wrong = sorted(f"{c}: {truth[c]} → {a.get('industry') or '(없음)'}" for c, a in got.items() if a.get("industry") != truth[c])
    vague = set(ans.get("vague_memo") or [])
    ok_clear = sum(1 for c, a in got.items() if c not in vague and a.get("industry") == truth[c])
    n_clear = sum(1 for c in got if c not in vague)
    by_ind: dict[str, list[int]] = {}
    for c, a in got.items():
        r = by_ind.setdefault(truth[c], [0, 0])
        r[1] += 1
        r[0] += int(a.get("industry") == truth[c])
    out["industry"] = {"n": len(got), "correct": ok, "rate": round(ok / len(got), 3) if got else None,
                       "needs_check": len(check), "sure_correct": ok_sure, "sure_n": sure,
                       "sure_rate": round(ok_sure / sure, 3) if sure else None,
                       "clear_memo_rate": round(ok_clear / n_clear, 3) if n_clear else None,
                       "vague_memo_n": len(got) - n_clear, "by_industry": by_ind, "wrong": wrong[:40]}
    otruth = ans["occasion_of"]
    from axagent.sectors import load_book

    book = load_book()
    name = {o.code: o.name for o in book.occasions}
    per_person: dict[str, str] = {}
    for c in occ:
        code = c.get("customer_code")
        if code and c.get("code"):
            per_person.setdefault(code, name.get(c["code"], c["code"]))
    seen = [(p, per_person[p]) for p in otruth if per_person.get(p)]
    ok_o = sum(1 for p, g in seen if g == otruth[p])
    out["occasion"] = {"truth_n": len(otruth), "coded_n": len(seen), "correct": ok_o,
                       "rate_of_coded": round(ok_o / len(seen), 3) if seen else None,
                       "rate_of_truth": round(ok_o / len(otruth), 3) if otruth else None,
                       "items": len(occ), "dropped": sum(1 for c in occ if c.get("dropped"))}
    # 업종 흐름 뺀 변화로 심은 정답을 찾는가
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True) if ro else sqlite3.connect(db)
    try:
        row = con.execute("SELECT data_json FROM artifacts WHERE run_id = ? AND key = 'sector_adjusted' ORDER BY version DESC LIMIT 1",
                          (rid,)).fetchone()
        adj = json.loads(row[0]) if row else {}
    finally:
        con.close()
    plant = ans["planted"]
    one = plant["업종은 오르는데 그 거래처만 하락"]
    dealers = [c for c, i in truth.items() if i == plant["업종 전체 하락"]]
    out["planted"] = {"거래처 문제(그 거래처만 하락)": {one: (adj.get(one) or {}).get("kind")},
                      "시장 문제(업종 전체 하락) 표시": sum(1 for c in dealers if (adj.get(c) or {}).get("kind") == "시장 문제"),
                      "업종 전체 하락 업종 거래처 수": len(dealers),
                      "거래처 문제 표시 전체": sorted(c for c, a in adj.items() if a.get("kind") == "거래처 문제")}
    return out


def freeze() -> int:
    from demo_fixed import _backup, _digest

    if not BUILD.exists() or not BUILD_LIST.exists():
        print(f"만든 실행이 없습니다: {BUILD} (먼저 build)")
        return 2
    if FIXED.exists():
        print(f"고정본이 이미 있습니다: {FIXED} ({_digest(FIXED)}). 다시 굳히려면 직접 지운 뒤 돌린다")
        return 2
    _backup(BUILD, FIXED, read_only=True)
    FIXED_LIST.write_text(BUILD_LIST.read_text(encoding="utf-8"), encoding="utf-8")
    print(f"고정본 {FIXED} ({_digest(FIXED)})")
    return 0


def restore() -> int:
    from demo_fixed import _backup, _clear, _digest

    if not FIXED.exists():
        print(f"고정본이 없습니다: {FIXED}")
        return 2
    _clear(WORK)
    _backup(FIXED, WORK)
    WORK_LIST.write_text(FIXED_LIST.read_text(encoding="utf-8"), encoding="utf-8")
    print(f"작업본 {WORK} ← 고정본 {_digest(FIXED)}")
    print(WORK_LIST.read_text(encoding="utf-8"), end="")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["data", "build", "freeze", "restore", "accuracy", "variant"])
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--budget", type=float, default=0.4)
    ap.add_argument("--db", type=Path, default=None)
    ap.add_argument("--variant", default="without_industry")
    ap.add_argument("--names", action="store_true", help="상호까지 모델에 보냄(회사 동의 가정, 일치율 비교용)")
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--tasks", default=",".join(REAL_TASKS), help="실제 모델로 부를 작업(쉼표)")
    a = ap.parse_args()
    if a.cmd == "data":
        from make_sector_demo import build as make

        print(make(DATA)["counts"])
        return 0
    if a.cmd == "freeze":
        return freeze()
    if a.cmd == "restore":
        return restore()
    if a.cmd == "accuracy":
        db = a.db or FIXED
        lst = (FIXED_LIST if db == FIXED else db.with_name(db.stem + "_runs.txt"))
        rid = lst.read_text(encoding="utf-8").split()[1].rstrip(":")
        print(json.dumps(accuracy(db, rid, ro=True), ensure_ascii=False, indent=1))
        return 0
    db = a.db or BUILD
    if a.cmd == "build" and db.resolve() in (FIXED.resolve(), WORK.resolve()):
        raise SystemExit("고정본·작업본에는 만들지 않는다")
    if a.fresh:
        for f in (db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
            f.unlink(missing_ok=True)
    from axagent.llm.providers import QuotaExhausted

    try:
        rid, run = build(db, real=a.real, budget=a.budget, variant=a.variant, names=a.names, tasks=tuple(t for t in a.tasks.split(",") if t),
                         label="분야 시연" if a.cmd == "build" else f"분야 일치율({a.variant}{', 상호' if a.names else ''})")
    except QuotaExhausted as e:
        print(f"크레딧 부족으로 멈춤(재시도 안 함): {e}")
        return 3
    print(f"{rid} {run['status']} {run['current_step']} 실제 비용 {spent_usd(db):.4f}달러")
    if a.cmd == "build":
        _mark_demo(db, rid)
        (db.with_name(db.stem + "_runs.txt")).write_text(f"S {rid}: {run['status']} @ {run['current_step']}\n", encoding="utf-8")
    print(json.dumps(accuracy(db, rid), ensure_ascii=False, indent=1))
    return 0


def _mark_demo(db: Path, rid: str) -> None:
    """굳히기 전: 화면에서 승인해도 실제 API를 부르지 않게 실행 설정을 시연용 가상 모델로(이미 그렇게 시작했지만 한 번 더 확인)."""
    from axagent.llm.demo import DEMO

    with sqlite3.connect(db) as c:
        cfg = json.loads(c.execute("SELECT config_json FROM runs WHERE run_id = ?", (rid,)).fetchone()[0])
        cfg["llm_provider"] = DEMO
        c.execute("UPDATE runs SET config_json = ? WHERE run_id = ?", (json.dumps(cfg, ensure_ascii=False), rid))


if __name__ == "__main__":
    raise SystemExit(main())
