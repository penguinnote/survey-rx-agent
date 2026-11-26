"""요청 시 실제 실행 (11/24 37부 2부분). 심사위원이 "지금 실제로 돌려 보라"고 할 때 1~2분 안에 보여 주는 길.

시연 고정본의 '복사본'(data/live_one/live.sqlite)에 미리 준비한 새 소식 한 건(고정본에 없는 새 글, 거래처 하나)을 넣고,
응답 캐시를 쓰지 않고 실제 모델로 갱신 에이전트가 판단한다. 결과는 그 복사본의 에이전트 기록과 오늘 할 일에 뜨고,
걸린 시간과 비용은 기준 실행의 산출물 live_one에 남아 오늘 할 일 화면 위쪽에 보인다.

- 한 번 상한 0.1달러(설정 AX_LIVE_ONE_BUDGET으로 바꿀 수 있음). 비용 상한, 네트워크, 키가 실패하면 갱신 에이전트가 규칙 대체로 끝나고
  화면에 '규칙 대체'로 표시한다.
- 원래 시연 경로(응답 캐시 재생, data/runs/demo.sqlite)는 건드리지 않는다. 고정본 원본은 읽기만 한다(복사).
- 복사본의 원래 대기열(고정본의 새 소식 4건, 메모, 주간 주문)은 '보류(실제 실행 시연)'로 돌려 이번 실행에서 뺀다(한 건만 판단).
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
FIXED = ROOT / "data" / "runs" / "demo_fixed.sqlite"
LIVE_DIR = ROOT / "data" / "live_one"
LIVE_DB = LIVE_DIR / "live.sqlite"
HELD = "보류(실제 실행 시연)"
KEY = "live_one"
BUDGET = 0.1
LIVE_MAX_OUTPUT = 4000
FALLBACK = "규칙 대체"
NEWS = {"customer_code": "K-07", "kind": "경쟁사 접촉",
        "content": "옆 상가에 무인 사진관이 새로 생겨 손님이 줄었다고 함. 다른 업체가 인화지 단가를 더 낮게 주겠다며 연락처를 남김",
        "author": "영업 담당자(가상)", "source": "실제 실행 시연"}


def fixed_run(name: str = "I") -> str:
    for line in (ROOT / "data" / "runs" / "demo_fixed_runs.txt").read_text(encoding="utf-8").splitlines():
        p = line.split()
        if len(p) >= 2 and p[0] == name:
            return p[1].rstrip(":")
    raise KeyError(f"고정본 실행 목록에 {name}가 없습니다")


def reset(db: Path = LIVE_DB) -> Path:
    """복사본을 처음 상태(고정본 그대로)로 되돌린다."""
    db.parent.mkdir(parents=True, exist_ok=True)
    for p in (db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
        p.unlink(missing_ok=True)
    shutil.copyfile(FIXED, db)
    os.chmod(db, 0o644)
    return db


def budget() -> float:
    try:
        return float(os.getenv("AX_LIVE_ONE_BUDGET") or BUDGET)
    except ValueError:
        return BUDGET


def _hold_queue(store: Any, base: str) -> int:
    from axagent.track import update as up

    q = up.queue(store, base)
    n = 0
    for k in ("news", "memos", "orders"):
        for x in q[k]:
            if x.get("status") == "대기":
                x["status"] = HELD
                n += 1
    if n:
        store.put(base, up.QUEUE, q, step="실제 실행:대기열 보류")
    return n


def _llm(db: Path, cap: float):
    """응답 캐시를 쓰지 않는 실제 모델(공급자는 .env의 키, AX_LLM_PROVIDER가 fake면 openai로)."""
    from axagent.config import Settings
    from axagent.llm import build_llm

    if (os.getenv("AX_LLM_PROVIDER") or "fake").strip().lower().startswith("fake"):
        os.environ["AX_LLM_PROVIDER"] = "openai"
    s = Settings()
    # 호출 전 비용 검사는 입력 + 최대 출력으로 센다. 기본 16000토큰이면 gpt-5 한 턴이 0.16달러로 셈해져 상한 0.1달러에서 막힘.
    # 갱신 에이전트 실제 출력은 수천 토큰 안쪽이라 이 길에서만 4000토큰으로 둔다(턴마다 최대 약 0.05달러).
    s = dataclasses.replace(s, db_path=db, cache_enabled=False, max_cost_per_run=cap,
                            step_max_output={**s.step_max_output, "update_agent": LIVE_MAX_OUTPUT})
    llm = build_llm(s)
    llm.cache_enabled = False
    llm.max_cost_per_run = cap
    return llm


def run_one(db: Path = LIVE_DB, *, news: dict | None = None, by: str = "실제 실행", llm: Any = None) -> dict:
    """새 소식 한 건을 넣고 실제 모델로 갱신 에이전트를 돌린다. 걸린 시간, 비용, 결정을 기준 실행의 live_one에 남긴다."""
    from axagent.pipelines import registry
    from axagent.state import Runner, Store
    from axagent.track import update as up

    if not db.exists():
        reset(db)
    store = Store(db)
    base = fixed_run("I")
    held = _hold_queue(store, base)
    bcfg = store.get_run(base)["config"]
    today = str(bcfg.get("today") or time.strftime("%Y-%m-%d"))[:10]
    item = {**(news or NEWS), "date": today}
    up.enqueue(store, base, news=[item], by=by)
    cap = budget()
    llm = llm or _llm(db, cap)
    cfg = {"base_run": base, "assets_dir": bcfg.get("assets_dir"), "today": bcfg.get("today"), "seed": bcfg.get("seed"),
           "synthetic": bcfg.get("synthetic"), "started_by": by, "live_one": True}
    cfg = {k: v for k, v in cfg.items() if v is not None}
    runner = Runner(store, llm, registry())
    t0 = time.time()
    rid = runner.start(up.UPDATE, cfg)
    r = runner.run(rid)
    sec = time.time() - t0
    log = store.get(rid, "update_log") or {}
    rows = store.get(rid, "update_decisions") or []
    try:
        calls, cost = store.db.execute("SELECT COUNT(*), COALESCE(SUM(cost_usd), 0) FROM llm_calls WHERE run_id = ?",
                                       (rid,)).fetchone()
    except Exception:  # noqa: BLE001
        calls, cost = 0, 0.0
    fell = str(log.get("mode", "")).startswith("규칙")
    out = {"run": rid, "base": base, "at": time.time(), "seconds": round(sec, 1), "status": r["status"],
           "step": r.get("current_step"), "cost_usd": round(float(cost), 6), "calls": int(calls),
           "agent_calls": int(log.get("model_calls") or 0), "model": log.get("model"), "mode": FALLBACK if fell else "AI",
           "fallback": log.get("fallback") or "", "cap": cap, "held": held, "news": item,
           "decisions": [{"target": x.get("target"), "actions": x.get("actions") or [], "status": x.get("status"),
                          "by": x.get("by") or x.get("source"), "reason": (x.get("reason") or "")[:300]} for x in rows]}
    hist = (store.get(base, KEY) or {}).get("history") or []
    store.put(base, KEY, {**out, "history": (hist + [{k: out[k] for k in ("run", "at", "seconds", "cost_usd", "mode")}])[-10:]},
              step=f"실제 실행:{by}")
    store.event(base, "update", "log", f"{by}: 실제 모델로 새 소식 한 건 판단, {out['seconds']}초, {out['cost_usd']:.4f}달러, {out['mode']}")
    return out


def summary_line(x: dict) -> str:
    dec = "; ".join(f"{d['target']} {', '.join(d['actions']) or '결정 없음'}" for d in x.get("decisions") or [])
    return (f"걸린 시간 {x['seconds']}초 · 비용 {x['cost_usd']:.4f}달러(상한 {x['cap']:.2f}) · 방식 {x['mode']}"
            + (f" · 모델 {x['model']}" if x.get("model") and x["mode"] == "AI" else "") + (f" · {dec}" if dec else ""))
