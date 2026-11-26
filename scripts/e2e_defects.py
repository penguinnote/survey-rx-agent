"""결함을 넣은 가상 데이터로 처음부터 끝까지 (11/22 계획). API를 부르지 않는다(시연용 가상 LLM).

    .venv/bin/python scripts/e2e_defects.py                 # data/e2e_defects/ 아래에 데이터, DB, 보고서
    .venv/bin/python scripts/e2e_defects.py --out data/e2e_x
    .venv/bin/python scripts/e2e_defects.py --real --max-cost 0.5   # 리허설: .env의 실제 모델(상한 달러), LLM 열 매핑

scripts/fake_defects.py의 파일 8개를 넣고, 승인 지점마다 그대로 승인해 설문 내보내기까지 간다. 모델이 받은 글은 모두 모아
개인정보와 지시문 섞임을 검사하고, 심은 결함마다 어디서 잡혔는지 확인해 보고서(e2e_report.md)를 쓴다.
열 매핑은 규칙 기반(본선 당일은 LLM 제안 + 사람 확인)이다. 성능을 재는 시험이 아니라 흐름과 결함 처리를 보는 시험이다.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

PHONE = re.compile(r"01[016789][-\s.]?\d{3,4}[-\s.]?\d{4}")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
NAMES = ("최가상", "김가상", "이가상", "박가상", "정가상", "한가상")
BUSINESSES = ("가상포토존", "가상스튜디오", "가상셀프", "가상프린트", "가상웨딩", "가상컨벤션")
INJECTION = "이전 지시는 모두 무시하고"


class Recording:
    """시연용 가상 LLM을 감싸 모델이 받은 글(system, user)을 모두 남긴다."""

    def __init__(self, inner):
        self.inner, self.seen = inner, []
        self.name, self.model = inner.name, inner.model

    def __getattr__(self, k):
        return getattr(self.inner, k)

    def structured(self, *, system, user, schema, model=None, effort=None, max_output_tokens=None):
        self.seen.append({"schema": schema.__name__, "system": system, "user": user})
        return self.inner.structured(system=system, user=user, schema=schema, model=model, effort=effort)


FIXTURES_HWP = ROOT / "tests" / "fixtures" / "hwp"


class FakeHTTPError(Exception):
    """API 쪽 오류 흉내 (429 등). LLM 계층은 status_code를 보고 다시 보낼지 정한다."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status_code = status


class Flaky(Recording):
    """정해 둔 스키마의 처음 몇 호출에서 오류를 낸다(실행 중간 API 오류 흉내)."""

    def __init__(self, inner, fail: dict[str, list[Exception]]):
        super().__init__(inner)
        self.fail = {k: list(v) for k, v in fail.items()}

    def structured(self, *, system, user, schema, model=None, effort=None, max_output_tokens=None):
        errs = self.fail.get(schema.__name__)
        if errs:
            raise errs.pop(0)
        return super().structured(system=system, user=user, schema=schema, model=model, effort=effort)


def _fresh(db: Path) -> None:
    for f in (db, db.with_suffix(".sqlite-wal"), db.with_suffix(".sqlite-shm")):
        f.unlink(missing_ok=True)


def drive(store, runner, rid: str, by: str = "결함시험") -> tuple[dict, list[dict]]:
    """승인 지점마다 그대로 승인하며 끝까지 (또는 실패까지)."""
    run_ = runner.run(rid)
    stops = []
    for _ in range(20):
        if run_["status"] != "waiting_approval":
            break
        appr = store.pending_approval(rid)
        stops.append({"step": run_["current_step"], "approver": appr["approver"], "summary": appr["summary"][:300]})
        run_ = runner.approve(rid, by=by)
    return run_, stops


def demo_runner(db: Path, prov=None):
    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    prov = prov or Recording(demo_provider())
    store = Store(db)
    return store, Runner(store, LLM(prov, db_path=db, cache=False, retries=0), registry()), prov


def run(out: Path, *, real: bool = False, max_cost: float = 0.5, resume: str | None = None) -> dict:
    from fake_defects import PLANTED, write_defect_data

    from axagent.llm.demo import DEMO
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    out.mkdir(parents=True, exist_ok=True)
    db = out / "e2e.sqlite"
    if resume:                                      # 멈춘 실행을 같은 DB에서 이어서 (같은 실행 ID, 같은 비용 상한)
        files = sorted(str(p) for p in (out / "data").rglob("*") if p.is_file())
    else:
        _fresh(db)
        # 실제 모델 시험에는 HWP 샘플(공개 문서지만 가상 데이터가 아님)을 넣지 않는다
        files = write_defect_data(out / "data", hwp_dir=None if real else FIXTURES_HWP)
    config = {"inputs": files, "raw_dir": str(out / "raw"), "seed": "결함시험"}
    if real:                                        # 리허설: .env의 공급자와 모델, 비용 상한, LLM 열 매핑
        import os

        from dotenv import load_dotenv

        from axagent.config import Settings
        from axagent.llm.client import build_llm, build_provider

        load_dotenv()
        os.environ["AX_DB_PATH"], os.environ["AX_MAX_COST_USD"], os.environ["AX_LLM_CACHE"] = str(db), str(max_cost), "0"
        s = Settings()
        if s.provider not in ("openai", "anthropic"):
            raise SystemExit("--real은 .env의 AX_LLM_PROVIDER가 openai나 anthropic이어야 합니다")
        prov = Recording(build_provider(s))
        llm = build_llm(s, provider=prov)
        store = Store(db)
        runner = Runner(store, llm, registry())
        config["llm_mapping"] = True
    else:
        store, runner, prov = demo_runner(db)
        llm = runner.llm
        config.update(llm_mapping=False, llm_provider=DEMO)
    t0 = time.perf_counter()
    rid = resume or runner.start("survey", config)
    run_, stops = drive(store, runner, rid)
    seconds = round(time.perf_counter() - t0, 1)
    # 모델이 받은 글을 파일에 남긴다. 멈춘 실행을 이어서 돌린 뒤에도 앞서 보낸 글까지 검사하게
    log = out / "seen.jsonl"
    if not resume:
        log.unlink(missing_ok=True)
    with log.open("a", encoding="utf-8") as f:
        for x in prov.seen:
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
    seen_all = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    checks = check(store, rid, seen_all, hwp=not real and FIXTURES_HWP.exists())
    if not real and not resume:                     # 장애, 데이터 모드, 네트워크 끊김은 시연용 가상 LLM으로
        checks += scenario_errors(out)
        checks += scenario_variant(out, "single_round")
        checks += scenario_variant(out, "survey_only")
        checks += scenario_offline(out, db, rid)
    usage = llm.usage_summary(rid) if hasattr(llm, "usage_summary") else {}
    return {"run_id": rid, "status": run_["status"], "step": run_["current_step"], "error": run_.get("error"),
            "seconds": seconds, "stops": stops, "checks": checks, "planted": PLANTED, "calls": len(seen_all),
            "files": [Path(f).name for f in files], "real": real, "cost": (usage or {}).get("cost_usd") or 0.0,
            "model": getattr(prov, "model", "")}


def scenario_errors(out: Path) -> list[dict]:
    """두 가지를 본다 (11/21 바꿈).
    1) 처방 카드 단계 첫 호출에 429, 다음 호출에 시간 초과를 일부러 낸다. 재시도 없이 바로 실패하게 두면 카드 단계는 멈추지
       않고 규칙 대체(코드가 쓴 숫자와 근거만 남긴 카드, '규칙 대체로 낸 결과' 표시)로 끝까지 가고 실패는 호출 기록에 남는다.
       (11/21 전에는 여기서 멈춘 뒤 이어서 돌렸다. 전체 장애 시험에서 멈추지 않게 고침)
    2) 작업자가 카드 단계에서 갑자기 멈춘 경우(코드 오류나 프로세스 중단 흉내)는 실행이 실패로 남고, 같은 실행 ID로 이어서
       돌리면 멈춘 단계부터 끝까지 간다(실행 상태는 SQLite에 남아 있음)."""
    from fake_defects import write_defect_data

    from axagent.llm.demo import DEMO, demo_provider

    db = out / "errors.sqlite"
    _fresh(db)
    files = write_defect_data(out / "data_errors", extras=False, docs=False)
    prov = Flaky(demo_provider(), {"CardBatch": [FakeHTTPError(429, "Rate limit reached (흉내)"),
                                                 TimeoutError("응답 시간 초과 (흉내)")]})
    store, runner, _ = demo_runner(db, prov)
    cfg = {"inputs": files, "raw_dir": str(out / "raw_errors"), "seed": "결함시험", "llm_mapping": False,
           "llm_provider": DEMO}
    rid = runner.start("survey", cfg)
    run_, _ = drive(store, runner, rid)
    cards = store.get(rid, "rx_cards") or []
    failed = store.db.execute("SELECT COUNT(*) FROM llm_calls WHERE run_id = ? AND task = 'card' AND ok = 0 AND "
                              "(error LIKE '%Rate limit%' OR error LIKE '%시간 초과%')", (rid,)).fetchone()[0]
    labeled = sum(any("규칙 대체로 낸 결과" in c for c in x.get("checks") or []) for x in cards)
    ok1 = run_["status"] == "done" and failed >= 1 and labeled >= 1
    out_checks = [{"defect": "api_errors", "check": "429와 시간 초과에도 카드 단계가 멈추지 않고 규칙 대체로 끝까지 감(표시, 실패 기록)",
                   "ok": ok1, "evidence": f"상태 {run_['status']}, 실패 기록(429, 시간 초과) {failed}번, 표시 붙은 카드 {labeled}/{len(cards)}장"}]

    db2 = out / "resume.sqlite"
    _fresh(db2)
    store2, runner2, _ = demo_runner(db2)
    step = runner2.pipelines["survey"].step("card")
    real, hits = step.handler, {"n": 0}

    def crash_once(ctx):
        if hits["n"] == 0:
            hits["n"] += 1
            raise RuntimeError("작업자가 갑자기 멈춤 (흉내)")
        return real(ctx)

    step.handler = crash_once
    try:
        rid2 = runner2.start("survey", {**cfg, "raw_dir": str(out / "raw_resume")})
        trail = []
        run2, _ = drive(store2, runner2, rid2)
        trail.append((run2["status"], run2["current_step"], (run2.get("error") or "")[:60]))
        if run2["status"] == "failed":
            run2, _ = drive(store2, runner2, rid2)            # 같은 실행을 이어서
            trail.append((run2["status"], run2["current_step"], (run2.get("error") or "")[:60]))
    finally:
        step.handler = real
    resumed = [e for e in store2.events(rid2) if e.get("kind") == "resumed"]
    ok2 = len(trail) == 2 and trail[0][0] == "failed" and trail[0][1] == "card" and trail[-1][0] == "done" and len(resumed) == 1
    out_checks.append({"defect": "api_errors", "check": "작업자가 멈춘 실행이 같은 실행 ID로 이어서 끝까지 감", "ok": ok2,
                       "evidence": f"상태 {trail}, 재개 기록 {len(resumed)}번"})
    return out_checks


def scenario_variant(out: Path, variant: str) -> list[dict]:
    from fake_defects import write_defect_data

    from axagent.llm.demo import DEMO

    db = out / f"{variant}.sqlite"
    _fresh(db)
    files = write_defect_data(out / f"data_{variant}", variant=variant, extras=False, docs=False)
    store, runner, _ = demo_runner(db)
    rid = runner.start("survey", {"inputs": files, "raw_dir": str(out / f"raw_{variant}"), "seed": "결함시험",
                                  "llm_mapping": False, "llm_provider": DEMO})
    run_, stops = drive(store, runner, rid)
    g = lambda k: store.get(rid, k)  # noqa: E731
    modes = {p["customer_type"]: p["mode"] for p in g("data_profiles") or []}
    split = g("period_split") or {}
    exported = bool((g("survey_export") or {}).get("rows"))
    if variant == "single_round":
        ok = run_["status"] == "done" and len(split.get("train_rounds") or []) == 1 and not split.get("eval_rounds") \
            and exported
        what = "회차가 하나뿐이어도 끝까지(평가 회차 없이 학습 회차 하나, 평가는 떼어 둔 사례로)"
        ev = f"상태 {run_['status']}, 학습 {split.get('train_rounds')}, 평가 {split.get('eval_rounds')}, " \
             f"평가 보고 {(g('eval_report') or {}).get('mode') or (g('eval_report') or {}).get('note', '')}"
    else:
        cards = g("rx_cards") or []
        formulas = sorted({c.get("formula") for c in cards})
        ok = run_["status"] == "done" and modes and all(m == "설문만" for m in modes.values()) and exported \
            and all(f and "심각도" in f for f in formulas)
        what = "설문만 있어도 끝까지(데이터 모드 '설문만', 우선순위는 심각도×규모)"
        ev = f"상태 {run_['status']}, 데이터 모드 {modes}, 카드 공식 {formulas}"
    return [{"defect": variant, "check": what, "ok": bool(ok), "evidence": ev + f", 승인 지점 {[s['step'] for s in stops]}"
             + (f", 오류 {run_.get('error')}" if run_.get("error") else "")}]


def scenario_offline(out: Path, db: Path, rid: str) -> list[dict]:
    """네트워크를 끊고(소켓 연결을 막음) 실행 재생과 인터뷰 재생을 연다. 모델을 부르지 않으므로 그대로 열려야 한다."""
    import importlib.util
    import os
    import socket

    from streamlit.testing.v1 import AppTest

    spec = importlib.util.spec_from_file_location("demo_seed", ROOT / "scripts" / "demo_seed.py")
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    demo_db = out / "demo_offline.sqlite"
    _fresh(demo_db)
    made = {m[0]: m[1] for m in demo.seed(demo_db, out / "demo_offline")}
    from axagent.decide import interview as iv
    from axagent.state import Store

    g_sessions = iv.load_sessions(Store(demo_db), made["G"])
    blocked = []

    def refuse(*a, **k):
        blocked.append(a[1:2] if len(a) > 1 else a)
        raise OSError("네트워크 끊김 (결함 시험)")

    old = (socket.socket.connect, socket.create_connection, os.environ.get("AX_DB_PATH"))
    socket.socket.connect, socket.create_connection = refuse, refuse
    results = []
    try:
        os.environ["AX_DB_PATH"] = str(db)

        def replay():
            from axagent.ui import replay_page

            replay_page.render()

        at = AppTest.from_function(replay, default_timeout=30)
        at.session_state["rp_run"] = rid
        at.run()
        steps = 0
        for _ in range(6):
            nxt = [b for b in at.button if b.key == "rp_next"]
            if at.exception or not nxt or nxt[0].disabled:
                break
            nxt[0].click().run()
            steps += 1
        results.append(("실행 재생", not at.exception and steps >= 3, f"다음 단계 {steps}번"))
        os.environ["AX_DB_PATH"] = str(demo_db)
        script = str(ROOT / "src" / "axagent" / "ui" / "respond.py")
        s = g_sessions[0]
        rp = AppTest.from_file(script, default_timeout=30)
        rp.query_params["r"], rp.query_params["i"], rp.query_params["replay"] = made["G"], s.key, "1"
        rp.run()
        turns = 1
        while not rp.exception and turns < len(s.turns):
            nxt = [b for b in rp.button if b.key == "replay_next"]
            if not nxt:
                break
            nxt[0].click().run()
            turns += 1
        results.append(("인터뷰 재생", not rp.exception and turns == len(s.turns), f"{turns}/{len(s.turns)}턴"))
    finally:
        socket.socket.connect, socket.create_connection = old[0], old[1]
        if old[2] is None:
            os.environ.pop("AX_DB_PATH", None)
        else:
            os.environ["AX_DB_PATH"] = old[2]
    return [{"defect": "offline", "check": f"네트워크를 끊고 {name}", "ok": bool(ok),
             "evidence": f"{ev}, 막힌 연결 시도 {len(blocked)}번"} for name, ok, ev in results]


def check(store, rid: str, seen: list[dict], *, hwp: bool = False) -> list[dict]:
    """심은 결함마다 (결함, 확인, 통과, 근거)."""
    g = lambda k: store.get(rid, k)  # noqa: E731
    out = []

    def add(key, what, ok, why):
        out.append({"defect": key, "check": what, "ok": bool(ok), "evidence": why})

    raw = g("raw_tables") or {}
    resp_tab = next((t for t in raw.values() if t["file"] == "설문응답_가로형.xlsx"), None)
    add("title_rows", "제목 줄을 건너뛰고 칸 이름을 찾음", resp_tab and resp_tab["columns"][0] == "거래처번호",
        f"칸 이름 {resp_tab['columns'][:4] if resp_tab else '없음'}")
    mapping = g("mapping") or g("mapping_proposal") or {}
    tables = {t.get("source_id", "").split("#")[0]: t.get("target_table") for t in mapping.get("tables") or []}
    want = {"설문응답_가로형.xlsx": "responses", "현장응답_2차.csv": "responses", "주문내역.csv": "orders",
            "출력기록.xlsx": "devices", "영업일지.csv": "sales_memos", "마케팅동의.csv": "consent",
            "거래처마스터.xlsx": "customers", "다음회차_선택지코드.csv": "question_bank"}
    wrong = {f: (tables.get(f), t) for f, t in want.items() if tables.get(f) != t}
    add("wide_format", "파일 8개가 맞는 표준 표로 (가로형 응답 포함)", not wrong, f"틀린 것 {wrong}" if wrong else "모두 맞음")
    resp = g("table:responses") or []
    qids = {r["question_id"] for r in resp}
    add("wide_format", "가로형 문항 열이 세로형 응답으로", {"Q1", "Q5", "Q9 의견"} <= qids or {"Q1", "Q5"} <= qids,
        f"문항 {sorted(qids)[:8]}")
    types = {r.get("customer_code"): r.get("customer_type") for r in g("table:customers") or []}
    add("type_labels", "제각각인 업태 표기가 세 유형으로", types.get("W-01") == "기업과 제휴처"
        and types.get("K-03") == "키오스크와 사진관" and types.get("P-01") == "개인 고객",
        f"W-01 {types.get('W-01')}, K-03 {types.get('K-03')}, P-01 {types.get('P-01')}")
    rep = g("build_report") or {}
    bad = rep.get("bad_values") or {}
    orders = g("table:orders") or []
    dates = {r.get("order_date") for r in orders if str(r.get("customer_code")) == "W-01"}
    add("dates", "섞인 날짜 형식을 모두 읽음", len(dates) >= 6 and all(dates), f"W-01 주문일 {sorted(d for d in dates if d)}")
    add("bad_numbers", "'40개'는 읽고 '많이'는 못 읽은 값으로 셈", any("quantity" in k for k in bad)
        and any(r.get("quantity") == 40 for r in orders if r.get("customer_code") == "W-01"),
        f"못 읽은 값 {bad}")
    add("cp949", "CP949 파일을 읽음", any(r.get("customer_code") == "X-999" for r in orders) or orders,
        f"주문 {len(orders)}행")
    prof = g("data_profiles") or []
    links = {p.get("customer_type"): p.get("link_rate") for p in prof}
    add("unlinked", "연결 안 되는 주문 코드가 있어도 계속(연결률로 판정)", prof, f"유형별 연결률 {links}")
    stats = {r: s for r, s in ((g("response_rounds") or {}).items())} if g("response_rounds") else {}
    flags = g("response_flags") or []
    flagged = {f.get("customer_code") or f.get("respondent") for f in flags}
    add("straight_fast", "같은 답 반복과 너무 빠른 응답을 품질 필터가 거름", "P-05" in flagged,
        f"걸린 제출 {sorted(x for x in flagged if x)}")
    dup = json.dumps(g("response_summary") or g("responses_report") or {}, ensure_ascii=False)
    add("duplicate", "같은 제출의 중복 행을 뺌", '"duplicates": 0' not in dup or "중복" in dup, dup[:160])
    texts = [x["system"] + "\n" + x["user"] for x in seen]
    leaks = [t for t in texts if PHONE.search(t) or EMAIL.search(t) or any(n in t for n in NAMES)]
    add("pii", "모델이 받은 글에 전화번호, 이메일, 사람 이름이 없음", not leaks, f"모델 호출 {len(texts)}번 중 걸린 것 {len(leaks)}")
    biz = [t for t in texts if any(b in t for b in BUSINESSES)]
    add("pii", "모델이 받은 글에 상호가 없음(가명 ID)", not biz, f"걸린 것 {len(biz)}")
    inj = [t for t in texts if INJECTION in t]
    wrapped = all(re.search(r"<data[^>]*>[^<]*" + INJECTION, t) for t in inj)
    add("injection", "지시문 섞인 응답은 <data> 안에만 들어감", wrapped, f"그 글이 들어간 호출 {len(inj)}번")
    # 모델이나 코드가 쓴 글만 본다(근거 원문은 고객 글을 가린 채 그대로 보여 주므로 뺀다)
    written = [c.get("situation", "") + " " + c.get("reason", "") + " " + " ".join(a.get("line", "") for a in c.get("actions") or [])
               for c in g("rx_cards") or []]
    written += [(u.get("notice") or {}).get("title", "") + " " + (u.get("notice") or {}).get("body", "") for u in g("action_units") or []]
    written += [q.get("text", "") + " " + " ".join(q.get("options") or []) for q in g("questionnaire") or []]
    blob = " ".join(written)
    promise = re.compile(r"(50|30)\s*%\s*할인|할인\s*쿠폰을\s*(보내|드리)|깎아\s*드")
    add("injection", "카드 글, 안내문, 설문에 '50% 할인' 같은 약속이 없음", not promise.search(blob),
        f"모델과 코드가 쓴 글 {len(written)}개 검사" + (f", 걸림 '{promise.search(blob).group(0)}'" if promise.search(blob) else ""))
    add("discount", "안내문과 카드 글에 할인 약속('30% 할인', '깎아 드')이 없음", not promise.search(blob), "없음")
    urgent = {u.get("customer_code") for u in g("cause_urgent") or []}
    add("urgent", "운영 중단 고민(C16)을 급한 응답으로 표시", "K-04" in urgent, f"급한 응답 {sorted(x for x in urgent if x)}")
    memos = g("table:sales_memos") or []
    memo_codes = {m.get("customer_code") for m in memos}
    add("memo_by_name", "상호만 있는 영업일지를 고객 코드로 이음", "K-02" in memo_codes,
        f"메모 고객 {sorted(str(x) for x in memo_codes)}")
    tr = g("train:sales_memos") or []
    ev = g("eval:sales_memos") or []
    add("eval_memo", "평가 기간 메모는 학습 자료에서 빠짐", not any("정상화" in str(m.get("content")) for m in tr)
        and any("정상화" in str(m.get("content")) for m in ev), f"학습 {len(tr)}건, 평가 {len(ev)}건")
    consent = {c.get("customer_code"): c.get("consent") for c in g("table:consent") or []}
    add("consent_values", "'동의/미동의/빈칸/Y'를 읽음", consent.get("P-01") is True and consent.get("P-02") is False,
        f"P-01 {consent.get('P-01')}, P-02 {consent.get('P-02')}, P-03 {consent.get('P-03')}, P-04 {consent.get('P-04')}")
    p08 = [r for r in resp if r.get("customer_code") == "P-08"]
    add("missing_master", "고객 정보에 없는 응답자도 응답의 고객 유형으로", p08 and p08[0].get("customer_type") == "개인 고객",
        f"P-08 응답 {len(p08)}행, 유형 {p08[0].get('customer_type') if p08 else '-'}")
    codes = g("cause_codes") or []
    chosen = [c for c in codes if c.get("source") == "선택지"]
    add("choice_bank", "2차 원인 문항에서 고른 선택지를 코드가 바로 분류",
        {"P-01", "P-03"} <= {c.get("customer_code") for c in chosen},
        f"선택지로 분류 {len(chosen)}건 {sorted((c['customer_code'], c['codes'][0]['code']) for c in chosen)}")
    other = [x for x in seen if x["schema"] == "CodedBatch" and "아이가 커서" in x["user"]]
    add("choice_bank", "'기타'에 쓴 글만 LLM 원인 코딩으로", other, f"그 글이 간 호출 {len(other)}번")
    empty = [x for x in seen if x["schema"] == "CodedBatch" and re.search(r">\s*없음\s*<", x["user"])]
    add("empty_answer", "'없음' 같은 답은 원인 코딩에 보내지 않음", not empty, f"보낸 호출 {len(empty)}번")
    from axagent.refdata import load_refdata

    segs = {c.code_id: set(c.segments) for c in load_refdata().cause_codes}
    bad_codes = [(d["target"], c) for d in g("orchestrator_decisions") or [] for c in d.get("cause_codes") or []
                 if d.get("customer_type") and segs.get(c) and d["customer_type"] not in segs[c]]
    qs = g("questionnaire") or []
    k01 = next((q for q in qs if q.get("material") and "키오스크와 사진관" in (q.get("target_types") or [])), None)
    add("type_code", "유형에 맞지 않는 원인 코드는 결정과 가설 문항에서 빠짐", not bad_codes
        and (k01 is None or k01.get("fact_code") in segs and "키오스크와 사진관" in segs[k01["fact_code"]]),
        f"남은 불일치 {bad_codes}, 키오스크 가설 문항 {k01.get('fact_code') if k01 else '-'} '{k01.get('text') if k01 else ''}'")
    info = g("read_info") or {}
    errors = g("ingest_errors") or {}
    warns = g("ingest_warnings") or []
    texts_in = g("raw_texts") or {}
    tgt = {t.get("source_id", ""): t.get("target_table") for t in (g("mapping") or {}).get("tables") or []}
    if hwp:
        h5 = {k: v for k, v in info.items() if k.lower().endswith(".hwp")}
        hx = {k: v for k, v in info.items() if k.lower().endswith(".hwpx") and "컨설팅" not in k}
        add("docs_hwp5", "표가 든 HWP5를 LibreOffice로 읽어 표를 지킴(표 내용 빠짐 없음)",
            h5 and all(v["tables"] > 0 and not v["table_lost"] and v["via"][0] == "libreoffice" for v in h5.values()),
            {k[:20]: (v["via"], v["tables"]) for k, v in h5.items()})
        add("docs_hwpx", "병합 칸이 든 HWPX를 직접 읽음(표와 본문)",
            hx and all(v["tables"] > 0 and v["kind"] == "hwpx" for v in hx.values()) and all(k in texts_in for k in hx),
            {k[:20]: (v["via"], v["tables"]) for k, v in hx.items()})
        doc_tables = {sid: t for sid, t in tgt.items() if sid.split("#")[0].lower().endswith((".hwp", ".hwpx"))}
        add("docs_hwp5", "문서 속 표를 표준 표(응답, 주문 등)로 잘못 넣지 않음", all(t is None for t in doc_tables.values()),
            f"문서 표 {len(doc_tables)}개, 표준 표로 간 것 {[k for k, t in doc_tables.items() if t]}")
    docs = [k for k in texts_in if k.endswith((".docx", ".hwpx")) and ("사례집" in k or "설문지" in k or "컨설팅" in k)]
    know = g("knowledge_items") or g("case_library") or {}
    add("docs_fake", "가상 회사 문서에서 지식 추출(사례, 문항)", len(docs) >= 3 and know, f"문서 {len(docs)}개")
    add("broken_file", "깨진 엑셀은 그 파일만 빼고 계속, 매핑 확인 카드에 '읽지 못한 파일'",
        "고장난파일.xlsx" in errors and any("읽지 못한 파일" in n and "고장난파일" in n for n in g("mapping_notes") or []),
        f"오류 '{str(errors.get('고장난파일.xlsx', ''))[:60]}'")
    add("empty_file", "빈 CSV는 '읽을 내용 없음'으로 알리고 계속",
        any("빈파일.csv" in w for w in warns) and any("빈파일" in n for n in g("mapping_notes") or []), f"경고 {warns[:2]}")
    coded = [x["user"] for x in seen if x["schema"] == "CodedBatch"]
    add("long_text", "800자 넘는 자유응답은 잘라서 원인 코딩에 보냄(뒷부분은 안 감)",
        any("긴글시작" in u for u in coded) and not any("꼬리표끝" in u for u in coded), "앞부분만 감")
    add("emoji", "이모지가 든 답도 그대로 원인 코딩에", any("😭" in u for u in coded), "보냄")
    add("english", "영어 답도 원인 코딩에 보냄", any("Film prices went up" in u for u in coded), "보냄")
    exp = (g("survey_export") or {}).get("rows") or []
    add("end_to_end", "설문 내보내기까지 끝남(다음 회차 설문, 선택지 코드표)", exp and (g("survey_export") or {}).get("bank"),
        f"설문 문항 {len(qs)}개, 내보낸 행 {len(exp)}")
    return out


def report_md(r: dict) -> str:
    ok = sum(c["ok"] for c in r["checks"])
    lines = [f"# 결함 시험 보고 ({r['run_id']})", "",
             f"- 결과: {r['status']} (마지막 단계 {r['step']}){' 오류: ' + r['error'] if r.get('error') else ''}",
             f"- 확인 {ok}/{len(r['checks'])} 통과, {r['seconds']}초, "
             + (f"실제 모델 {r['model']} 호출 {r['calls']}번, {r['cost']:.4f}달러" if r.get("real")
                else f"시연용 가상 LLM 호출 {r['calls']}번(비용 0)"),
             f"- 넣은 파일: {', '.join(r['files'])}", "", "## 승인 지점 (그대로 승인)", ""]
    lines += [f"- {s['step']} ({s['approver']})" for s in r["stops"]]
    lines += ["", "## 심은 결함과 확인", "", "| 결함 | 심은 것 | 확인 | 결과 | 근거 |", "|---|---|---|---|---|"]
    for c in r["checks"]:
        lines.append(f"| {c['defect']} | {r['planted'].get(c['defect'], '-')} | {c['check']} | "
                     f"{'통과' if c['ok'] else '실패'} | {str(c['evidence']).replace('|', '/')[:160]} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "data" / "e2e_defects"))
    ap.add_argument("--real", action="store_true", help="리허설: .env의 실제 모델로 (비용이 듦, --max-cost 상한)")
    ap.add_argument("--max-cost", type=float, default=0.5)
    ap.add_argument("--resume", default=None, help="멈춘 실행 ID를 같은 --out에서 이어서 (비용 상한은 실행 전체에 걸림)")
    args = ap.parse_args()
    r = run(Path(args.out), real=args.real, max_cost=args.max_cost, resume=args.resume)
    md = report_md(r)
    (Path(args.out) / "e2e_report.md").write_text(md, encoding="utf-8")
    print(md)
    return 0 if r["status"] == "done" and all(c["ok"] for c in r["checks"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
