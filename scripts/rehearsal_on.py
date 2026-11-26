"""켜짐 통합 리허설 (11/24 37부 4부분). 35부 리허설 자료(낯선 형식)로 36부 스위치(유지 가치, 고객 노하우, 자연 회복 보정)를 켜고
회차 실행과 갱신 실행을 끝까지 돌린다. 멈춤, 숫자 어긋남, 화면 오류(AppTest)를 센다.

    .venv/bin/python scripts/rehearsal_on.py                          # 가상 모델, 자연 회복 보정 끔과 켬 두 경우(비용 0)
    .venv/bin/python scripts/rehearsal_on.py --real --budget 0.45     # 실제 모델 한 번(아래 줄인 범위)

실제 모델 범위(상한 0.5달러에 맞춤): 35부 실제 리허설이 1.94달러(시장 사례 1.15, 오케스트레이터 0.35, 검토 0.31)라 자료를 절반 크기로,
시장 사례는 끄고(cases_market false), 오케스트레이터는 규칙으로 둔다. 나머지 단계(매핑, 지식, 원인 코딩, 처방, 카드, 검토, 설문, 안내문)와
갱신 실행의 새 글 원인 코딩은 실제 모델. 비용 상한을 넘으면 그 단계는 규칙 대체.

숫자 검사
- 처방 카드의 효과 범위와 처방 조합 결과(action_rx)의 효과 범위가 같다(유지 가치 처방은 거래 유지 가치 범위)
- 사업 효과: 지키는 이익 하한 ≤ 중간 ≤ 상한, 유지 가치 켜짐이면 해지 위험 거래처의 두 선(조치하지 않으면, 처방 실행 시)이 같은 가정
- 자연 회복 보정 끔과 켬: 끔이면 '조치하지 않으면' 선이 스위치 모두 끈 실행과 같고, 켬이면 보정 몫만큼 다름
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

ALL_ON = ("유지 가치 계산", "고객 노하우")
NATURAL = "자연 회복 비율 보정"
PAGES = (("home", None), ("impact_page", None), ("breakthrough_page", None), ("inbox", None), ("today_page", None),
         ("progress", None), ("board", None))
NEWS = [("GP-1010", "해지 예고", "다음 분기 계약이 끝나면 연장하지 않겠다고 함. 필름 단가 부담"),
        ("KS-2014", "방문 결과", "인화지 재고가 자주 바닥나 손님을 돌려보낸다고 함"),
        ("GP-1023", "경쟁사 접촉", "다른 업체가 하객 필름 단가 제안서를 두고 감")]


def _page(db: Path, module: str, run: str, query: dict | None = None) -> list[str]:
    from streamlit.testing.v1 import AppTest

    os.environ["AX_DB_PATH"] = str(db)
    at = AppTest.from_string(f"from axagent.ui import {module} as m\nm.render()\n", default_timeout=90)
    at.session_state["run_id"] = run
    for k, v in (query or {}).items():
        at.query_params[k] = v
    at.run()
    return [str(e.value)[:200] for e in at.exception]


def _make_data(out: Path, half: bool) -> Path:
    import rehearsal_data as rd

    if half:
        rd.N_PARTNER, rd.N_KIOSK = rd.N_PARTNER // 2, rd.N_KIOSK // 2      # 개인 고객 수는 그대로(동의 표본 70명)
    rd.make(out)
    return out / "files"


def run_case(out: Path, *, switches: tuple[str, ...], real: bool, budget: float, tag: str, files: Path) -> dict:
    from e2e_defects import drive
    from knowhow_demo import assets_on

    from axagent.config import Settings
    from axagent.decide import impact as im
    from axagent.llm import build_llm
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.pipelines.update import start as update_start
    from axagent.state import Runner, Store
    from axagent.track import update as up
    from axagent.ui import data as ud

    db = out / f"on_{tag}.sqlite"
    for p in (db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
        p.unlink(missing_ok=True)
    assets = assets_on(out / f"assets_{tag}", switches=switches) if switches else None
    if assets:
        os.environ["AX_ASSETS_DIR"] = str(assets)
    else:
        os.environ.pop("AX_ASSETS_DIR", None)
    s = dataclasses.replace(Settings(), db_path=db)
    llm = build_llm(s, provider=None if real else demo_provider())
    llm.max_cost_per_run = budget
    llm.max_calls_per_run = 900
    store = Store(db)
    runner = Runner(store, llm, registry())
    cfg = {"inputs": sorted(str(p) for p in files.iterdir() if p.is_file()), "today": "2026-03-02", "synthetic": True,
           "seed": "본선리허설35", "cases_market": False}
    if assets:
        cfg["assets_dir"] = str(assets)
    if real:
        cfg["orchestrator"] = "rules"
    else:
        cfg["llm_provider"] = DEMO
    t0 = time.time()
    rid = runner.start("survey", cfg)
    run_, stops = drive(store, runner, rid, by="켜짐 리허설")
    t_survey = time.time() - t0
    up.enqueue(store, rid, news=[{"customer_code": c, "date": "2026-03-10", "kind": k, "content": t, "author": "리허설",
                                  "source": "화면"} for c, k, t in NEWS], by="켜짐 리허설")
    t1 = time.time()
    urid = update_start(store, runner, rid, by="켜짐 리허설")
    if store.get_run(urid)["status"] == "waiting_approval":
        runner.approve(urid, by="영업 팀장")
    t_update = time.time() - t1
    fails = [e["message"][:200] for r in (rid, urid) for e in store.events(r) if e["kind"] == "failed"]
    # 숫자 검사 1: 카드와 처방 조합 결과의 효과 범위
    rx = {(p.get("target"), p.get("action_id")): p for p in store.get(rid, "action_rx") or store.get(rid, "prescriptions") or []}
    mism = []
    for c in store.get(rid, "rx_cards") or []:
        for a in c.get("actions") or []:
            p = rx.get((c.get("target"), a.get("action_id")))
            if p is None:
                continue
            for k in ("effect_lo", "effect_mid", "effect_hi"):
                pv = p.get(k)
                if pv is not None and a.get(k) is not None and abs(float(pv) - float(a[k])) > 0.5:
                    mism.append(f"{c['target']} {a['action_id']} {k} 카드 {a[k]} 처방 {pv}")
    # 숫자 검사 2: 사업 효과
    os.environ["AX_DB_PATH"] = str(db)
    res, inp, _ = ud.impact(store, rid)
    v = im.view_of(res, im.TOTAL, im.PROFIT, im.ALL)
    prot = im.protected(v, res["future"], 6) if v else {}
    if prot and not (prot["lo"] <= prot["mid"] <= prot["hi"]):
        mism.append(f"지키는 이익 순서 어긋남 {prot}")
    base_rows = {r["month"]: r["baseline"] for r in (v or {}).get("rows") or []}
    ret = res.get("retention") or {}
    nat = res.get("natural") or {}
    # 화면
    errs = {}
    for mod, q in PAGES:
        e = _page(db, mod, rid, q)
        if e:
            errs[mod] = e
    acc = next((t.get("target") for t in store.get(rid, "rx_targets") or [] if t.get("kind") == "거래처"), None)
    if acc:
        e = _page(db, "customer", rid, {"run": rid, "code": acc})
        if e:
            errs["customer"] = e
    q = store.get(rid, "questionnaire") or []
    calls = store.db.execute("SELECT COUNT(*), COALESCE(SUM(cost_usd),0), SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) FROM llm_calls").fetchone()
    return {"tag": tag, "switches": list(switches), "db": str(db), "survey": rid, "survey_status": f"{run_['status']} @ {run_.get('current_step')}",
            "stops": [x["step"] for x in stops], "update": urid, "update_status": store.get_run(urid)["status"],
            "update_mode": (store.get(urid, "update_log") or {}).get("mode"), "failed": fails, "mismatch": mism,
            "page_errors": errs, "protect6": {k: round(prot.get(k, 0)) for k in ("lo", "mid", "hi")} if prot else None,
            "baseline": base_rows, "retention_accounts": len(ret.get("accounts") or {}),
            "natural_accounts": len(nat.get("accounts") or {}), "knowhow_found": len((store.get(rid, "knowhow_found") or {}).get("accounts") or []),
            "knowhow_questions": sum(1 for x in q if x.get("survey") == "회복 방법 확인 설문"),
            "rx_selected": sum(1 for p in store.get(rid, "prescriptions") or [] if p.get("status") == "선택"),
            "retention_cards": sum(1 for c in store.get(rid, "rx_cards") or [] for a in c.get("actions") or []
                                   if "거래 유지 가치" in str(a.get("effect_basis") or "")),
            "seconds": {"회차": round(t_survey, 1), "갱신": round(t_update, 1)}, "calls": calls[0], "cost": round(float(calls[1]), 4),
            "failed_calls": calls[2] or 0}


def report(rs: list[dict], real: bool) -> str:
    L = [f"# 켜짐 통합 리허설 ({'실제 모델' if real else '가상 모델'}, {time.strftime('%Y-%m-%d %H:%M')})", "",
         "| 경우 | 스위치 | 회차 | 갱신 | 멈춤 | 숫자 어긋남 | 화면 오류 | 유지 가치 거래처 | 자연 회복 보정 거래처 | 스스로 회복 | 노하우 문항 | 지키는 이익 6개월(이익) | 시간 | 비용 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rs:
        p = r["protect6"] or {}
        L.append(f"| {r['tag']} | {', '.join(r['switches']) or '모두 끔'} | {r['survey_status']}(승인 {len(r['stops'])}곳) | "
                 f"{r['update_status']}({r['update_mode']}) | {len(r['failed'])} | {len(r['mismatch'])} | "
                 f"{sum(len(v) for v in r['page_errors'].values())} | {r['retention_accounts']}(카드 {r['retention_cards']}) | "
                 f"{r['natural_accounts']} | {r['knowhow_found']} | {r['knowhow_questions']} | "
                 f"{p.get('lo', 0):,}~{p.get('hi', 0):,}(중간 {p.get('mid', 0):,}) | 회차 {r['seconds']['회차']}초, 갱신 {r['seconds']['갱신']}초 | {r['cost']}달러 |")
    for r in rs:
        for k in ("failed", "mismatch"):
            L += [f"- {r['tag']} {k}: {x}" for x in r[k][:5]]
        for mod, es in r["page_errors"].items():
            L += [f"- {r['tag']} 화면 {mod}: {e}" for e in es[:2]]
    return "\n".join(L) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--budget", type=float, default=0.45)
    ap.add_argument("--out", default=str(ROOT / "data" / "rehearsal_on"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    os.environ["AX_COMPANY_DIR"] = tempfile.mkdtemp(prefix="on_")
    if args.real:
        os.environ["AX_LLM_PROVIDER"] = "openai"
    else:
        os.environ["OPENAI_API_KEY"] = "fake-rehearsal-on-not-a-real-key"
        os.environ["OPENAI_BASE_URL"] = "http://127.0.0.1:9/v1"
    files = _make_data(out / ("data_half" if args.real else "data"), half=args.real)
    if args.real:
        rs = [run_case(out, switches=ALL_ON, real=True, budget=args.budget, tag="실제·켬", files=files)]
    else:
        rs = [run_case(out, switches=(), real=False, budget=3.0, tag="모두 끔", files=files),
              run_case(out, switches=ALL_ON, real=False, budget=3.0, tag="켬·보정 끔", files=files),
              run_case(out, switches=ALL_ON + (NATURAL,), real=False, budget=3.0, tag="켬·보정 켬", files=files)]
        off, on1, on2 = rs
        if off["baseline"] != on1["baseline"] and not on1["retention_accounts"]:
            on1["mismatch"].append("보정 끔인데 조치하지 않으면 선이 스위치 모두 끈 실행과 다름(유지 가치 거래처 없음)")
        if on2["natural_accounts"] and on2["baseline"] == on1["baseline"]:
            on2["mismatch"].append("보정 켬인데 조치하지 않으면 선이 보정 끔과 같음")
    tag = "real" if args.real else "fake"
    (out / f"report_{tag}.json").write_text(json.dumps(rs, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out / f"report_{tag}.md").write_text(report(rs, args.real), encoding="utf-8")
    print(report(rs, args.real))
    bad = sum(len(r["failed"]) + len(r["mismatch"]) + sum(len(v) for v in r["page_errors"].values()) for r in rs)
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
