"""실제 모델 기준 참고값 (11/21). 시연용 가상 모델로 돈 실행에 '실제 모델 기준 약 N분, 약 $N(N원)'을 붙인다.

- 비용: 호출 전 비용 추정(budget.call_cost)에 그 실행의 단계별 호출 수, 단계별 토큰 가정(budget.TOKENS), 지금의 모델 배정
  (Settings.step_llm, 공급자가 가상 모델이면 OpenAI 기본 배정)을 넣어 센다. 원인 코딩은 그 실행의 글 길이로 셈한다.
- 시간: 정해 둔 기록 파일(docs/assets/real_reference.json, AX_REF_RECORD로 바꿈)의 단계·모델별 호출당 평균 시간에,
  단계마다 동시 처리 수로 묶은 차례 수(호출 수 ÷ 동시 n개, 올림)를 곱한다(11/21 3부 E). data 아래 DB를 뒤지지 않아
  다른 시험 DB가 생겨도 시연 화면의 참고값이 바뀌지 않는다. 기록 파일은 scripts/make_reference.py가 만든다.
  기록이 없으면 '실제 모델 기록 없음'.
- 읽기만 한다(sqlite를 읽기 전용으로 열고, 시연 고정본은 건너뜀).
"""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from axagent.llm.budget import TOKENS, call_cost, estimate_tokens, price_for

NO_RECORD = "실제 모델 기록 없음"
RECORD = Path(__file__).resolve().parents[3] / "docs" / "assets" / "real_reference.json"
PARALLEL = ("knowledge", "cause_coding", "orchestrate", "prescribe", "card", "review")   # 단계 안에서 동시에 부르는 단계
STEP_TOKENS = {"map": "map", "knowledge": "knowledge", "orchestrate": "orchestrator_turn", "prescribe": "prescribe",
               "review": "review", "card": "card", "questionnaire": "questionnaire", "actionplan": "actionplan",
               "evaluate": "evaluate", "interview": "interview_turn"}
_CACHE: dict[tuple, dict | None] = {}


def is_fake(provider: Any, model: Any) -> bool:
    return str(provider or "").startswith("fake") or str(model or "").startswith("fake")


def step_calls(db: sqlite3.Connection, run_id: str) -> dict[str, int]:
    """그 실행의 단계별 호출 수. 시연 실행은 같은 질문을 다시 쓰면 캐시로 남지만, 실제 모델로 새로 돌리면 모두 호출이라 다 센다."""
    try:
        rows = db.execute("SELECT task, COUNT(*) FROM llm_calls WHERE run_id = ? GROUP BY task", (run_id,)).fetchall()
    except sqlite3.Error:
        return {}
    return {str(t or "기타"): int(n) for t, n in rows}


def candidates(data_dir: Path, extra: Iterable[Path] = ()) -> list[Path]:
    out = [p for p in data_dir.rglob("*.sqlite") if not p.name.startswith("demo_fixed")] if data_dir.exists() else []
    return sorted({*out, *[Path(x) for x in extra if x and Path(x).exists()]})


def latest_record(paths: Iterable[Path]) -> dict | None:
    """실제 모델 호출 시간 기록. 단계와 모델마다 그 조합이 든 가장 최근 기록의 호출당 평균 시간(초)을 둔다.
    단계 기록이 없으면 그 모델의 가장 최근 기록, 그것도 없으면 가장 최근 기록 전체의 평균."""
    paths = list(paths)
    key = tuple((str(p), p.stat().st_mtime) for p in paths if p.exists())
    if key in _CACHE:
        return _CACHE[key]
    groups: list[tuple[str, str, int, float, float, str]] = []
    for p in paths:
        try:
            con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        except sqlite3.Error:
            continue
        try:
            rows = con.execute("SELECT provider, model, task, COUNT(*), SUM(latency_ms), MAX(created_at) FROM llm_calls "
                               "WHERE ok = 1 AND cached = 0 AND latency_ms > 0 GROUP BY provider, model, task").fetchall()
        except sqlite3.Error:
            rows = []
        finally:
            con.close()
        groups += [(str(task or "기타"), model, n, ms, at, str(p)) for prov, model, task, n, ms, at in rows
                   if not is_fake(prov, model)]
    if not groups:
        _CACHE[key] = None
        return None

    def latest(items):                            # 가장 최근 기록 한 파일의 묶음만 합친다
        path = max(items, key=lambda g: g[4])[5]
        mine = [g for g in items if g[5] == path]
        n = sum(g[2] for g in mine)
        return {"s": sum(g[3] for g in mine) / n / 1000, "n": n, "path": path, "at": max(g[4] for g in mine)}

    by_tm: dict[tuple[str, str], list] = {}
    by_m: dict[str, list] = {}
    for g in groups:
        by_tm.setdefault((g[0], g[1]), []).append(g)
        by_m.setdefault(g[1], []).append(g)
    out = {"by_task_model": {k: latest(v) for k, v in by_tm.items()}, "by_model": {k: latest(v) for k, v in by_m.items()},
           "all": latest(groups)}
    _CACHE[key] = out
    return out


def load_record(path: Path | str | None = None) -> dict | None:
    """정해 둔 기록. path가 없으면 AX_REF_RECORD, 그것도 없으면 docs/assets/real_reference.json.
    .json(make_reference.py가 만든 것)이나 .sqlite(그 DB 하나의 llm_calls)를 받는다."""
    import json
    import os

    p = Path(path or os.getenv("AX_REF_RECORD") or RECORD)
    if not p.exists():
        return None
    if p.suffix == ".sqlite":
        return latest_record([p])
    key = ("json", str(p), p.stat().st_mtime)
    if key not in _CACHE:
        d = json.loads(p.read_text(encoding="utf-8"))
        _CACHE[key] = {"by_task_model": {(x["task"], x["model"]): x for x in d.get("by_task_model") or []},
                       "by_model": {x["model"]: x for x in d.get("by_model") or []}, "all": d.get("all"),
                       "file": str(p)}
    return _CACHE[key]


def concurrency(settings: Any) -> dict[str, int]:
    """단계별 동시 처리 수. 원인 코딩은 계정 한도로 줄일 수 있다(budget.suggest_concurrency, 파이프라인과 같은 식)."""
    from axagent.llm.budget import suggest_concurrency

    c = max(1, int(getattr(settings, "max_concurrency", 4) or 4))
    out = {s: c for s in PARALLEL}
    b_in, b_out = TOKENS["cause_coding_base"]
    out["cause_coding"] = suggest_concurrency(c, getattr(settings, "rpm_limit", None), getattr(settings, "tpm_limit", None),
                                              b_in + b_out + TOKENS["cause_coding_item"][1]
                                              * int(getattr(settings, "cause_batch_size", 25) or 25), 20)[0]
    return out


def per_call(rec: dict, step: str, model: str) -> dict:
    return rec["by_task_model"].get((step, model)) or rec["by_model"].get(model) or rec["all"]


def step_tokens(step: str, calls: int, texts: list[str] | None = None, batch: int = 25) -> tuple[int, int, str]:
    """단계 호출 하나의 (입력, 출력) 토큰 가정과 근거."""
    if step == "cause_coding":
        base_in, base_out = TOKENS["cause_coding_base"]
        texts = texts or []
        per = min(batch, math.ceil(len(texts) / calls)) if texts and calls else batch
        avg = (sum(estimate_tokens(t) for t in texts) / len(texts)) if texts else 0
        return (base_in + int(avg * per), base_out + TOKENS["cause_coding_item"][1] * per,
                f"코드북과 지시 + 응답 {per}건씩(이 실행의 글 길이)")
    key = STEP_TOKENS.get(step)
    if key:
        tin, tout = TOKENS[key]
        return tin, tout, f"단계 가정 {key}"
    tin, tout = TOKENS["prescribe"]
    return tin, tout, "가정 없는 단계라 처방 조합 가정으로 셈"


def estimate(calls: dict[str, int], settings: Any, record: dict | None, *, texts: list[str] | None = None,
             fx: float = 1400.0) -> dict[str, Any]:
    """단계별 호출 수로 실제 모델 기준 비용과 시간. settings는 axagent.config.Settings."""
    note = ""
    if is_fake(settings.provider, settings.resolved_model):
        from axagent.config import Settings

        base = Settings()
        base.provider, base.model = "openai", None
        base.__post_init__()
        settings, note = base, "지금 공급자가 가상 모델이라 OpenAI 기본 모델 배정으로 셈"
    lines = []
    conc = concurrency(settings)
    for step, n in sorted(calls.items()):
        model = settings.step_llm(step)[0] or settings.resolved_model
        tin, tout, basis = step_tokens(step, n, texts, getattr(settings, "cause_batch_size", 25))
        cost = call_cost(model, n * tin, 0, n * tout, settings.price_override)
        t = None if record is None else per_call(record, step, model)
        c = conc.get(step, 1)
        waves = math.ceil(n / c)                       # 같은 단계 안의 호출은 동시 처리 수로 묶어서 센다
        lines.append({"step": step, "calls": n, "model": model, "input_tokens": n * tin, "output_tokens": n * tout,
                      "cost": cost, "seconds": None if t is None else waves * t["s"], "per_call": t, "basis": basis,
                      "price": price_for(model, settings.price_override), "concurrency": c, "waves": waves})
    cost = None if any(x["cost"] is None for x in lines) else sum(x["cost"] for x in lines)
    seconds = None if record is None else sum(x["seconds"] for x in lines)
    return {"lines": lines, "calls": sum(calls.values()), "cost_usd": cost,
            "cost_krw": None if cost is None else cost * fx, "fx": fx, "seconds": seconds, "record": record,
            "provider": settings.provider, "note": note}


def about(est: dict[str, Any], root: Path | None = None) -> str:
    """마우스를 올리면 보이는 근거 글: 어느 기록, 호출 수, 단가, 환율."""
    import datetime as _dt

    rec = est.get("record")
    parts = []
    if rec:
        used: dict[str, list[str]] = {}
        for x in est["lines"]:
            t = x["per_call"]
            used.setdefault(t["path"], []).append(f"{x['step']}({x['model']}) 호출당 {t['s']:.1f}초 · 동시 {x['concurrency']}개 기준")
        srcs = []
        for path, items in used.items():
            at = max(x["per_call"]["at"] for x in est["lines"] if x["per_call"]["path"] == path)
            p = Path(path)
            try:
                p = p.relative_to(root) if root else p
            except ValueError:
                pass
            srcs.append(f"{p} ({_dt.datetime.fromtimestamp(at).strftime('%m-%d %H:%M')}): " + ", ".join(items))
        f = rec.get("file")
        src = f"기록 파일 {Path(f).name if f else '(지정한 DB)'}"
        parts.append(f"시간은 단계마다 정해 둔 실제 모델 기록({src})의 호출당 평균 × 차례 수(호출 수를 동시 처리 수로 묶어 올림). "
                     + " / ".join(srcs) + ".")
    else:
        parts.append(f"시간: {NO_RECORD}.")
    steps = ", ".join(f"{x['step']} {x['calls']}번({x['model']})" for x in est["lines"])
    parts.append(f"이 실행의 호출 {est['calls']}번: {steps}.")
    prices = {x["model"]: x["price"] for x in est["lines"] if x["price"]}
    if prices:
        parts.append("단가(100만 토큰당 입력·출력): " + ", ".join(f"{m} ${p[0]:g}·${p[2]:g}" for m, p in sorted(prices.items()))
                     + ". 토큰은 호출 전 비용 추정의 단계별 가정.")
    parts.append(f"환율 {est['fx']:,.0f}원(가정값).")
    if est.get("note"):
        parts.append(est["note"] + ".")
    return " ".join(parts)
