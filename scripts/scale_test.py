"""크기 시험 (11/20). 큰 가상 데이터(scripts/fake_large.py)로 처음부터 끝까지 돌리고 단계마다 걸린 시간과 화면마다 처음 뜨는
시간을 잰다. 시연용 가상 LLM이라 비용 0. 모델 호출 시간은 들어 있지 않다(실제 모델 시간은 docs/당일운영.md 예상표).

    .venv/bin/python scripts/scale_test.py                  # data/scale_test/ 아래에 데이터, DB, 보고서(scale_report.md)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
LIMIT_SEC = 10.0


def step_times(store, rid: str) -> list[tuple[str, float]]:
    """단계마다 시작에서 끝(완료, 승인 대기, 실패)까지. 사람이 승인하기까지 기다린 시간은 빼고, 같은 단계가 다시 돌면 더한다."""
    ev = sorted(store.events(rid), key=lambda e: e["id"])
    out: dict[str, float] = {}
    start: dict[str, float] = {}
    for e in ev:
        if e["kind"] == "started":
            start[e["step"]] = e["created_at"]
        elif e["kind"] in ("completed", "waiting_approval", "failed") and e["step"] in start:
            out[e["step"]] = out.get(e["step"], 0.0) + e["created_at"] - start.pop(e["step"])
    return list(out.items())


def page_times(db: Path, rid: str) -> list[tuple[str, float, str]]:
    """화면마다 처음 그리는 시간(Streamlit AppTest, 이 컴퓨터에서)."""
    from streamlit.testing.v1 import AppTest

    from axagent.state import Store

    os.environ["AX_DB_PATH"] = str(db)
    store = Store(db)
    customers = store.get(rid, "table:customers") or []
    acct = next((c["customer_code"] for c in customers if c.get("customer_type") == "키오스크와 사진관"), None)
    pages = []

    def inbox():
        from axagent.ui import inbox as ib

        ib.render()

    def progress():
        from axagent.ui import progress as pg

        pg.render()

    def customer():
        from axagent.ui import customer as cu

        cu.render()

    def board():
        from axagent.ui import board as bd

        bd.render()

    def home():
        from axagent.ui import home as hm

        hm.render()

    def impact():
        from axagent.ui import impact_page as ip

        ip.render()

    def breakthrough():
        from axagent.ui import breakthrough_page as bp

        bp.render()

    for name, fn, state in (("승인함", inbox, {}), ("회차 진행판", progress, {"progress_run": rid}),
                            ("고객 상세", customer, {"cust_run": rid}), ("성과판", board, {}),
                            ("홈", home, {}), ("사업 효과", impact, {}), ("돌파구", breakthrough, {})):
        at = AppTest.from_function(fn, default_timeout=300)
        for k, v in state.items():
            at.session_state[k] = v
        t0 = time.perf_counter()
        at.run()
        sec = time.perf_counter() - t0
        err = str(at.exception[0].value)[:120] if at.exception else ""
        pages.append((name, round(sec, 2), err))
    return pages


def inbox_time(db: Path, aid: int) -> tuple[float, str]:
    """승인함에서 이 승인 카드를 열어 처음 그리는 시간."""
    from streamlit.testing.v1 import AppTest

    from axagent.review import roles

    os.environ["AX_DB_PATH"] = str(db)

    def inbox():
        from axagent.ui import inbox as ib

        ib.render()

    at = AppTest.from_function(inbox, default_timeout=300)
    at.session_state["user_role"] = "전체 보기"
    at.session_state["inbox_choice"] = aid
    t0 = time.perf_counter()
    at.run()
    assert roles.LEAD
    return round(time.perf_counter() - t0, 2), (str(at.exception[0].value)[:120] if at.exception else "")


def run(out: Path, size: str | None = None, files_dir: Path | None = None) -> dict:
    """size(소·중·대, 11/22 밤 12부)를 주면 scripts/fake_sized.py 데이터로, 아니면 11/20 크기 시험 데이터로."""
    import resource

    from e2e_defects import Recording, _fresh, drive
    from fake_large import write_large_data

    if size:
        from fake_sized import write as write_sized

        write_large_data = lambda folder: write_sized(folder, size)   # noqa: E731
    if files_dir is not None:                        # 규모 시험(11/22): 미리 만든 형식 섞인 파일(scripts/make_scale_mixed.py)
        def write_large_data(folder, d=files_dir):    # noqa: F811
            import json as _json

            lst = _json.loads((d / "목록.json").read_text(encoding="utf-8"))
            return [m["file"] for m in lst]

    from axagent.llm import LLM
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    out.mkdir(parents=True, exist_ok=True)
    db = out / "scale.sqlite"
    _fresh(db)
    t0 = time.perf_counter()
    files = write_large_data(out / "data")
    gen = time.perf_counter() - t0
    prov = Recording(demo_provider())
    store = Store(db)
    runner = Runner(store, LLM(prov, db_path=db, cache=False, retries=0), registry())
    t0 = time.perf_counter()
    rid = runner.start("survey", {"inputs": files, "raw_dir": str(out / "raw"), "seed": "크기시험",
                                  "llm_mapping": False, "llm_provider": DEMO})
    run_ = runner.run(rid)
    stops, inbox_pages = [], []
    for _ in range(20):                              # 승인 지점마다 승인함 카드를 열어 시간을 잰 뒤 승인
        if run_["status"] != "waiting_approval":
            break
        appr = store.pending_approval(rid)
        stops.append({"step": run_["current_step"]})
        sec, err = inbox_time(db, appr["id"])
        inbox_pages.append((f"승인함 · {appr['summary'].splitlines()[0][:24]} ({run_['current_step']})", sec, err))
        run_ = runner.approve(rid, by="크기시험")
    total = time.perf_counter() - t0 - sum(sec for _, sec, _ in inbox_pages)
    steps = step_times(store, rid)
    resp = store.get(rid, "table:responses") or []
    calls: dict[str, int] = {}
    chars: dict[str, int] = {}
    raw_t = store.get(rid, "raw_tables") or {}
    n_tables = sum(1 for d in raw_t.values()                 # 매핑 모델에 보내는 표(문서 속 표는 빼고 보냄)
                   if not str(d.get("file", "")).lower().endswith((".hwp", ".hwpx", ".docx", ".pdf", ".pptx")))
    for x in prov.seen:
        calls[x["schema"]] = calls.get(x["schema"], 0) + 1
        chars[x["schema"]] = chars.get(x["schema"], 0) + len(x["system"]) + len(x["user"])
    pages = inbox_pages + [p for p in page_times(db, rid) if p[0] != "승인함"]
    return {"run_id": rid, "status": run_["status"], "error": run_.get("error"), "total": round(total, 1),
            "gen": round(gen, 1), "steps": steps, "pages": pages, "stops": [s["step"] for s in stops],
            "rows": {"responses": len(resp), "orders": len(store.get(rid, "table:orders") or []),
                     "devices": len(store.get(rid, "table:devices") or []),
                     "customers": len(store.get(rid, "table:customers") or []),
                     "texts": sum(1 for r in resp if r.get("question_id") == "Q9")},
            "demo_calls": calls, "demo_chars": chars, "db_mb": round(db.stat().st_size / 1e6, 1),
            "cause_run": store.get(rid, "cause_run") or {},
            "peak_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1e6 if sys.platform == "darwin" else 1e3), 0),
            "groups": len((store.get(rid, "breakthrough") or {}).get("investigate") or []), "size": size,
            "tables": n_tables, "files": len(files), "dup": (store.get(rid, "mapping_extras") or {}).get("duplicates") or [],
            "doc_chars": sum(len(t) for t in (store.get(rid, "raw_texts") or {}).values()),
            "lineless_pages": sum(1 for w in store.get(rid, "ingest_warnings") or [] if "표를 찾지 못함" in w),
            "knowledge_stats": store.get(rid, "knowledge_stats") or {}}


TOKENS_PER_CHAR = 0.68        # 11/20 실제 요청 12개의 입력 토큰 ÷ 글자 수 중앙값(지시, 데이터, 출력 형식 포함)
CONCURRENCY = 4               # AX_MAX_CONCURRENCY 기본
# 단계별 한 호출의 출력 토큰과 출력 속도(토큰/초). 11/20 실제 모델 결함 시험(data/e2e_real), 설문 시험, 안내문 시험에서 잼.
# 출력이 묶음 크기에 따라 커지는 단계는 묶음 하나 기준으로 늘려 잡음(아래 note)
MEASURED = {
    "map": ("gpt-5-mini", 2800, 74, "매핑 1번(파일 6개) 실측 입력 6,600"),
    "knowledge": ("gpt-5-mini", 700, 76, "문서 3개 5번 실측. 문서 6,000자마다 1번"),
    "cause_coding": ("gpt-5-mini", 2600, 87, "25건 묶음. 출력은 기본 600 + 1건당 90"),
    "cause_retry": ("gpt-5-mini", 800, 87, "인용이 틀린 글만 다시 묻기(시연용 모델 기준 최대치, 실제는 더 적음)"),
    "orchestrator": ("gpt-5-mini", 1700, 50, "후보 50곳을 8곳씩 묶음 7개 + 세그먼트 1, 묶음마다 3번(도구 호출 포함) 실측 평균"),
    "prescribe": ("gpt-5-mini", 4000, 77, "대상 72곳을 10번에. 실측 출력 1,500(대상 1~2곳)에서 묶음 7곳으로 늘려 잡음"),
    "card": ("gpt-5-mini", 3300, 68, "카드 6장 묶음. 실측 카드 한 장 출력 550"),
    "review": ("gpt-5", 2700, 33, "카드 검토(6장 묶음, 반려 뒤 다시 검토 포함)와 설문 검수"),
    "evaluate": ("gpt-5-mini", 1000, 66, "실측"),
    "notice": ("gpt-5", 900, 72, "실측"),
    "questionnaire": ("gpt-5", 1700, 47, "가설 문항 쓰기 실측"),
}
SCHEMA_STEP = {"CodedBatch": "cause_coding", "RxBatch": "prescribe", "CardBatch": "card", "ReviewBatch": "review",
               "NoticeBatch": "notice", "QDraftBatch": "questionnaire"}


def real_estimate(r: dict) -> list[dict]:
    """같은 크기에서 실제 모델을 썼을 때의 호출 수, 토큰, 비용, 시간 (모델은 부르지 않고 계산만).
    호출 수는 시연용 가상 LLM으로 돈 같은 크기 실행에서 센 수, 입력 토큰은 그때 보낸 글자 수 × 0.68,
    출력 토큰과 속도는 실측. 시연에서 규칙으로 돈 단계(오케스트레이터)와 넣지 않은 단계(매핑, 지식 추출)는 실측 호출로 잡는다."""
    import math

    from axagent.llm.budget import call_cost

    cause_first = (r.get("cause_run") or {}).get("calls") or 0
    rows = []

    def add(step, calls, in_per_call):
        model, out, rate, note = MEASURED[step]
        lat = out / rate + 2.0
        waves = math.ceil(calls / CONCURRENCY) if step not in ("map", "evaluate", "questionnaire", "notice") else calls
        rows.append({"step": step, "model": model, "calls": calls, "input": int(in_per_call * calls), "output": out * calls,
                     "cost": (call_cost(model, int(in_per_call), 0, out) or 0) * calls,
                     "seconds": waves * lat * (3 if step == "orchestrator" else 1) / (3 if step == "orchestrator" else 1),
                     "note": note})

    calls, chars = r["demo_calls"], r["demo_chars"]
    add("map", 1, max(6600, 1100 * int(r.get("tables") or 6)))         # 표 요약 하나에 약 1,100토큰(11/19 실측 6,600 ÷ 6)
    if calls.get("ExtractChunk"):                    # 규모 시험: 문서 조각마다 1번(같은 내용 문서는 한 번만)
        add("knowledge", calls["ExtractChunk"], chars["ExtractChunk"] / calls["ExtractChunk"] * TOKENS_PER_CHAR)
    else:
        add("knowledge", 5, 1500)
    if (lp := r.get("lineless_pages")):            # 선 없는 표로 보이는 쪽(파일 단위 경고 수, 쪽마다 1번으로 잡음)
        rows.append({"step": "lineless_table", "model": "gpt-5-mini", "calls": lp, "input": lp * 1200, "output": lp * 700,
                     "cost": (call_cost("gpt-5-mini", 1200, 0, 700) or 0) * lp, "seconds": math.ceil(lp / CONCURRENCY) * 12,
                     "note": "선 없는 표로 보이는 쪽(실행 하나 상한 30쪽)마다 1번"})
    per = {k: chars[k] / calls[k] * TOKENS_PER_CHAR for k in calls}
    add("cause_coding", cause_first, per.get("CodedBatch", 3200))
    if calls.get("CodedBatch", 0) > cause_first:
        add("cause_retry", calls["CodedBatch"] - cause_first, 1500)
    add("orchestrator", 24, 4000)
    for schema, step in SCHEMA_STEP.items():
        if schema in calls and step != "cause_coding":
            add(step, calls[schema], max(per[schema], 1291 if step == "notice" else 0))     # 안내문 실측 입력 1,291
    add("evaluate", 2, 1700)
    # 8부 시장 사례: 조사 묶음마다 계획·추출·한 줄(mini) + 검색 4요청(web_search 약 7호출) + 관련도·검토(gpt-5). 11/22 밤 실제 시험
    # 묶음당 0.134~0.187달러, 약 100초(검색이 차례로)
    if (g := r.get("groups") or 0):
        rows.append({"step": "cases(시장 사례)", "model": "gpt-5-mini + web_search + gpt-5", "calls": g * 9, "input": g * 60000,
                     "output": g * 9000, "cost": g * 0.16, "seconds": math.ceil(g / CONCURRENCY) * 100,
                     "note": f"조사 묶음 {g}개 × 실측 묶음당 약 0.16달러(검색 호출 단가 0.01달러 포함)"})
    # 오케스트레이터는 묶음 안에서 차례로 3번, 묶음 8개를 4개씩 동시에: 2번 × 3호출 × 한 호출 시간
    for x in rows:
        if x["step"] == "orchestrator":
            x["seconds"] = math.ceil(8 / CONCURRENCY) * 3 * (MEASURED["orchestrator"][1] / MEASURED["orchestrator"][2] + 2.0)
    return rows


def report_md(r: dict) -> str:
    lines = [f"# 크기 시험 ({r['run_id']}{' · ' + r['size'] if r.get('size') else ''})", "",
             f"- 결과 {r['status']}{' 오류: ' + r['error'] if r.get('error') else ''}, 처음부터 끝까지 {r['total']}초"
             f"(사람 승인 대기 빼고, 시연용 가상 LLM), 데이터 만들기 {r['gen']}초, DB {r['db_mb']}MB, 최대 메모리 {r.get('peak_mb')}MB",
             f"- 표준 표: 응답 {r['rows']['responses']:,}행(자유 의견 {r['rows']['texts']:,}개), 주문 {r['rows']['orders']:,}행, "
             f"기기 기록 {r['rows']['devices']:,}행, 고객 {r['rows']['customers']:,}명",
             f"- 승인 지점: {', '.join(r['stops'])}", "", "## 단계마다 걸린 시간", "", "| 단계 | 초 | 10초 넘음 |", "|---|---|---|"]
    lines += [f"| {s} | {sec:.1f} | {'예' if sec > LIMIT_SEC else ''} |" for s, sec in r["steps"]]
    lines += ["", "## 화면마다 처음 뜨는 시간", "", "| 화면 | 초 | 10초 넘음 | 오류 |", "|---|---|---|---|"]
    lines += [f"| {n} | {sec:.2f} | {'예' if sec > LIMIT_SEC else ''} | {err} |" for n, sec, err in r["pages"]]
    lines += ["", "## 시연용 가상 LLM 호출 수 (실제 모델 예상에 씀)", "", "| 스키마 | 호출 | 보낸 글자 |", "|---|---|---|"]
    lines += [f"| {k} | {v} | {r['demo_chars'][k]:,} |" for k, v in r["demo_calls"].items()]
    est = real_estimate(r)
    lines += ["", "## 같은 크기에서 실제 모델을 쓸 때 예상 (계산만, 호출 안 함)", "",
              "| 단계 | 모델 | 호출 | 입력 토큰 | 출력 토큰 | 비용(달러) | 시간(초) | 근거 |", "|---|---|---|---|---|---|---|---|"]
    lines += [f"| {x['step']} | {x['model']} | {x['calls']} | {x['input']:,} | {x['output']:,} | {x['cost']:.3f} | "
              f"{x['seconds']:.0f} | {x['note']} |" for x in est]
    tc, tt = sum(x["cost"] for x in est), sum(x["seconds"] for x in est)
    lines.append(f"| 합계 | | {sum(x['calls'] for x in est)} | {sum(x['input'] for x in est):,} | "
                 f"{sum(x['output'] for x in est):,} | {tc:.2f} | {tt:.0f} | 모델 호출 시간만. 사람 승인 대기 빼고 |")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "data" / "scale_test"))
    ap.add_argument("--size", choices=["소", "중", "대"], default=None, help="11/22 밤 12부 규모(scripts/fake_sized.py)")
    ap.add_argument("--files", default=None, help="규모 시험: scripts/make_scale_mixed.py로 만든 폴더(목록.json)")
    args = ap.parse_args()
    r = run(Path(args.out), size=args.size, files_dir=Path(args.files).expanduser() if args.files else None)
    md = report_md(r)
    (Path(args.out) / "scale_report.md").write_text(md, encoding="utf-8")
    (Path(args.out) / "scale_report.json").write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
    print(md)
    slow = [s for s, sec in r["steps"] if sec > LIMIT_SEC] + [n for n, sec, _ in r["pages"] if sec > LIMIT_SEC]
    return 0 if r["status"] == "done" and not slow else 1


if __name__ == "__main__":
    raise SystemExit(main())
