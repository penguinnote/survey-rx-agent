"""명령줄 진입점.

    axagent new [--pipeline demo] [--run]   새 실행 만들기 (--run이면 바로 진행)
    axagent run <run_id>                    이어서 진행 (실패/중단 지점부터 재개)
    axagent status <run_id>                 상태, 대기 중 승인, 산출물 목록
    axagent approve <run_id> [-m 메모]      승인 후 이어서 진행
    axagent reject <run_id> -m 사유         반려 (사유는 다음 실행에 전달)
    axagent show <run_id> <key> [--all]     산출물 보기 (--all이면 버전 이력)
    axagent put <run_id> <key> <file.json>  산출물 고쳐 넣기 (예: 승인 전에 매핑 수정)
    axagent put <run_id> <key> --value JSON 짧은 값 넣기 (예: eval_start --value '"2026-03-01"')
    axagent list                            최근 실행 목록
    axagent usage [run_id]                  LLM 호출 수, 캐시 적중, 토큰
    axagent retry-fallbacks <run_id>        규칙 대체로 끝난 처방 카드만 다시 쓰기(잠금, 승인 ② 전, 비용 검사)
    axagent backtest <run_id> --cutoff 날짜 [--sensitivity 0.3]  실데이터 백테스트(표준 표만, 모델 안 부름). 결과는 실행과 --out 보고서에
    axagent ui [--port 8501] [--db 경로] [--run 실행ID]  담당자 화면. 이 컴퓨터에서만 열림. --run은 처음 고를 실행
    axagent respond [--port 8502] [--lan]   현장 응답 화면 (설문만). 기본은 이 컴퓨터에서만, --lan이면 내부망 기기에서도

실행 config에 llm_provider="fake-demo"가 있으면(demo_seed.py가 만든 실행) API를 부르지 않는 시연용 LLM을 쓴다.
"""

from __future__ import annotations

from typing import Any

import argparse
import json
import os
import time
import sys
from pathlib import Path

from axagent.config import Settings
from axagent.ingest.mapping import MappingProposal
from axagent.llm import build_llm
from axagent.llm.client import REPLAY, build_replay_llm
from axagent.llm.demo import DEMO, demo_provider
from axagent.pipelines import registry
from axagent.state import RunLocked, Runner, Store


# put으로 고쳐 넣을 때 형식을 검사하는 산출물
EDITABLE = {"mapping": MappingProposal}


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _brief(run: dict) -> dict:
    keys = ("run_id", "pipeline", "status", "current_step", "error", "pending_approval", "artifacts")
    return {k: run[k] for k in keys if k in run}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="axagent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("new"); p.add_argument("--pipeline", default="demo"); p.add_argument("--run", action="store_true")
    p.add_argument("--config", default="{}", help="JSON 문자열 (예: '{\"round_id\": \"R3\"}')")
    p = sub.add_parser("run"); p.add_argument("run_id")
    p = sub.add_parser("status"); p.add_argument("run_id")
    p = sub.add_parser("approve"); p.add_argument("run_id"); p.add_argument("-m", "--comment")
    p = sub.add_parser("reject"); p.add_argument("run_id"); p.add_argument("-m", "--comment", required=True)
    p = sub.add_parser("show"); p.add_argument("run_id"); p.add_argument("key"); p.add_argument("--all", action="store_true")
    p = sub.add_parser("put"); p.add_argument("run_id"); p.add_argument("key"); p.add_argument("file", nargs="?")
    p.add_argument("--value", help="파일 대신 JSON 값")
    sub.add_parser("list")
    p = sub.add_parser("usage"); p.add_argument("run_id", nargs="?")
    p = sub.add_parser("retry-fallbacks"); p.add_argument("run_id")
    p = sub.add_parser("backtest"); p.add_argument("run_id")
    p.add_argument("--cutoff", required=True, help="기준일(YYYY-MM-DD). 이 날 앞이 학습 기간, 뒤가 평가 기간")
    p.add_argument("--eval-months", type=int, help="평가 기간 개월(기본: 설정값 '백테스트 평가 기간')")
    p.add_argument("--min-orders", type=int, help="학습 기간 최소 주문(행) 수(기본: 설정값 '백테스트 최소 주문 수')")
    p.add_argument("--drop", type=float, help="하락 기준 비율, 예 0.1(기본: 설정값 '매출 지표 하락 기준')")
    p.add_argument("--k", type=int, help="상위 k곳(기본: D3 상한)")
    p.add_argument("--boot", type=int, help="부트스트랩 반복(기본: 설정값)")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--sensitivity", type=float, action="append", default=[],
                   help="사후 민감도로 따로 볼 하락 기준(예 0.3, 여러 번 가능). 본 결과의 기준은 바꾸지 않음")
    p.add_argument("--out", help="마크다운 보고서를 쓸 파일")
    p = sub.add_parser("cases", help="사례 조사(8부)만 다시 돌림: 묶음, 시장 사례, 회사 안 회복 사례")
    p.add_argument("run_id")
    p.add_argument("--refresh", action="store_true", help="응답 캐시를 건너뛰고 다시 찾기")
    p.add_argument("--limit", type=int, help="조사할 묶음 수 상한(실제 검색 시험에서 비용을 줄일 때)")
    p.add_argument("--group", action="append", default=[], help="이 묶음 ID만(여러 번 가능)")
    p.add_argument("--real", action="store_true",
                   help="시연 실행(config가 시연용 가상 LLM)이어도 설정의 실제 모델로 조사(비용 발생, AX_MAX_COST_USD 안에서)")
    p.add_argument("--keep", action="store_true", help="이미 조사한 묶음 결과는 두고 새 묶음 결과만 더함")
    p.add_argument("--min-group", type=int, help="묶음 최소 거래처를 이 실행에서만 바꿈(시험용, 기본은 설정값)")
    p = sub.add_parser("append", help="이어 붙이기(9부): 기준 실행의 원본 + 새 파일로 새 실행을 만들어 승인 단계까지 돌림")
    p.add_argument("base_run"); p.add_argument("files", nargs="+")
    p = sub.add_parser("watch", help="폴더 감시(9부): 새 파일이 생기면 이어 붙이기. 승인 단계에서 멈춤")
    p.add_argument("folder"); p.add_argument("--base", required=True, help="기준 실행 ID")
    p.add_argument("--interval", type=float, default=30.0, help="몇 초마다 볼지")
    p.add_argument("--once", action="store_true", help="한 번만 보고 끝냄(시험, cron용)")
    p = sub.add_parser("update", help="새 소식 확인(31부): 기준 실행의 대기열과 감시 폴더를 한 번 처리(상시 감시는 cron, launchd로 이것을 부름)")
    p.add_argument("base"); p.add_argument("--watch", help="감시 폴더(기본 data/watch/<기준 실행>)")
    p = sub.add_parser("coding-sheet", help="본선 측정(37부): 사람 코딩 시트 내보내기(--export)와 읽어 들이기(--import)")
    p.add_argument("run_id")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--export", nargs="?", const="", metavar="파일.xlsx", help="기본 ~/dev/ax-reports/본선_코딩시트_<실행>.xlsx")
    g.add_argument("--import", dest="import_", metavar="파일.xlsx")
    p.add_argument("--n", type=int, help="원인 표본 수(기본: 설정값 '본선 코딩 표본 수')")
    p.add_argument("--n-rx", type=int, help="처방 확정 판정 표본 수(기본: 설정값, 0이면 시트를 만들지 않음)")
    p = sub.add_parser("finals-metrics", help="본선 측정(37부): 발표 슬라이드 두 장의 칸을 측정 표(.md, .json)로")
    p.add_argument("run_id")
    p.add_argument("--out", help="기본 ~/dev/ax-reports/본선_측정.md (같은 이름의 .json도 씀)")
    p = sub.add_parser("study-demo", help="조사 모드 시연 조사(본선 지시문 C): 가상 응답 600건과 같은 DB를 다시 만듦")
    p.add_argument("--reset", action="store_true", help="시연 조사 DB를 지우고 처음부터 다시 만듦")
    p.add_argument("--restore", action="store_true", help="조사 모드 시연 고정본(study_fixed.sqlite, 실제 모델 응답 캐시)에서 작업본을 다시 만듦")
    p.add_argument("--db", help=f"조사 모드 시연 DB (기본 {STUDY_DB})")
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--external-n", type=int, default=2000, help="외부 모집(비노출) 회당 응답 수(C-추가22 선택지: 2000이면 사후 효과 +4%%p, 미리보기 +2%%p)")
    p.add_argument("--llm", default="demo", choices=["demo", "real", "rules"],
                   help="AI 부분: demo 시연용 가상 모델(기본), real 실제 모델(캐시 먼저, 비용 발생, 이 DB에 응답 캐시), rules 규칙 대체만")
    p = sub.add_parser("feedback-eval", help="주관식 묶기 시험: 가상 시험 세트(개발 120, 확인 120)를 규칙과 모델로 채점(모델은 캐시, --real이면 실제 호출)")
    p.add_argument("--real", action="store_true")
    p.add_argument("--set", default=None, help="시험 세트 CSV. 주면 확인 세트로 채점해 check_eval.json에")
    p = sub.add_parser("study-sim", help="C-추가25 3-2: 판정 규칙 시뮬레이션(효과 0·+3%p·+8.8%p × 회당 280·2,000명, 조합마다 500번, 시드 고정)")
    p.add_argument("--runs", type=int, default=500)
    p = sub.add_parser("brand-test", help="C-추가25 3-3: 최초 상기 브랜드 읽기 시험(변형 117개, 정답과 규칙 읽기 비교)")
    p.add_argument("--file", default=None, help="시험 CSV(C-추가29 확인 세트: 원문, 정답, 갈래)")
    p = sub.add_parser("demo-start", help="조사 모드 시연 시작(본선 지시문 C-추가): 담당자 화면과 응답 화면을 함께 켜고 탭 두 개를 엶")
    p.add_argument("--port", type=int, default=8501, help="담당자 화면 포트")
    p.add_argument("--respond-port", type=int, default=8502, help="응답 화면 포트")
    p.add_argument("--db", help=f"조사 모드 시연 DB (기본 {STUDY_DB}, 없으면 만듦)")
    p.add_argument("--lan", action="store_true", help="응답 화면만 같은 와이파이의 휴대폰에서 열리게")
    p.add_argument("--no-browser", action="store_true", help="브라우저 탭을 열지 않음(시험용)")
    p.add_argument("--no-restart", action="store_true", help="지킴이 끔: 한 화면이 꺼지면 둘 다 끔(시험용)")
    p.add_argument("--tunnel", action="store_true", help="응답 화면만 Cloudflare 빠른 터널로 공개(폰 LTE에서 열림). 실패하면 --lan")
    p = sub.add_parser("ui"); p.add_argument("--port", type=int, default=8501)
    p.add_argument("--db", help="실행 기록 DB (기본 AX_DB_PATH 또는 data/runs/axagent.sqlite)")
    p.add_argument("--run", help="처음 열 때 고를 실행 ID (기본은 가장 최근에 끝난 실행)")
    p = sub.add_parser("respond"); p.add_argument("--port", type=int, default=8502)
    p.add_argument("--db", help="실행 기록 DB (기본 AX_DB_PATH 또는 data/runs/axagent.sqlite)")
    p.add_argument("--lan", action="store_true", help="같은 내부망의 태블릿, 휴대폰에서도 열기 (기본은 이 컴퓨터에서만)")
    args = ap.parse_args(argv)

    settings = Settings()
    if args.cmd == "study-demo":
        if args.restore:
            return _study_restore(Path(args.db) if args.db else STUDY_DB)
        return _study_demo(Path(args.db) if args.db else STUDY_DB, reset=args.reset, seed=args.seed, llm_mode=args.llm,
                           external_n=args.external_n)
    if args.cmd == "brand-test":
        from axagent.study import brand_test as BT

        r = BT.run(BT.load_csv(args.file) if args.file else None)
        print(f"정확 {r['ok']}/{r['n']} ({r['rate']:.1%}) · 사전 밖 표기 {r['unknown_n']}개 중 확인 필요 {r['unknown_to_check']}개")
        for g, v in r["by_group"].items():
            print(f"{g} {v['ok']}/{v['n']}" + (f" · 확인 필요로 {v['to_check']}" if v["to_check"] else ""))
        for w in r["wrong"]:
            print(f"틀림 · {w['text']} · 정답 {w['truth']} · 읽기 {w['got']}")
        return 0
    if args.cmd == "study-sim":
        from axagent.study import sim

        rows = sim.run(args.runs)
        print(sim.table_md(rows))
        for k, v in sim.headline(rows).items():
            print(f"{k} {v:.1%}")
        return 0
    if args.cmd == "feedback-eval":
        from axagent.study import ai as _ai
        from axagent.study import feedback as FB

        llm = _ai.study_llm(FB.DB, "real" if args.real else "cache")
        if args.set:
            r = FB.run(llm, Path(args.set), run_id="feedback:check")
            r["label"] = FB.CHECK_LABEL
            FB.save(r, FB.CHECK_OUT)
        else:
            r = FB.run(llm)
            FB.save(r)
        for k in ("rule", "model"):
            if k in r:
                print(f"{k} 정확 일치 {r[k]['exact']}/{r[k]['n']} ({r[k]['exact_rate']:.1%}) · 묶음별 평균 κ {r[k]['kappa_mean']:.2f} · "
                      f"함정 {r[k]['by_type'].get('함정', {}).get('exact', 0)}/{r[k]['by_type'].get('함정', {}).get('n', 0)}")
        if r.get("model_note"):
            print(r["model_note"])
        print(r["label"])
        return 0
    if args.cmd == "demo-start":
        return demo_start(Path(args.db) if args.db else STUDY_DB, args.port, args.respond_port, lan=args.lan,
                          browser=not args.no_browser, restart=not args.no_restart, tunnel=args.tunnel)
    if args.cmd == "ui":
        return _ui(Path(args.db) if args.db else settings.db_path, args.port, run=args.run)
    if args.cmd == "respond":
        return _ui(Path(args.db) if args.db else settings.db_path, args.port, app_name="respond.py",
                   address="0.0.0.0" if args.lan else "127.0.0.1")
    store = Store(settings.db_path)
    run_cfg = {}
    if getattr(args, "run_id", None) or args.cmd == "update":
        try:
            run_cfg = store.get_run(args.run_id if args.cmd != "update" else args.base)["config"]
        except KeyError:
            pass
    demo = run_cfg.get("llm_provider") == DEMO and not (args.cmd == "cases" and getattr(args, "real", False))
    if run_cfg.get("llm_provider") == REPLAY and not (args.cmd == "cases" and getattr(args, "real", False)):
        llm = build_replay_llm(settings, provider=(run_cfg.get("real_generated") or {}).get("provider"))
        # 응답 캐시 재생(17부 결정 2): 캐시 → 실제 모델 → 키·네트워크가 없으면 가상 모델. 캐시를 채운 공급자 이름으로(18부)
    else:
        llm = build_llm(settings, provider=demo_provider() if demo else None)
    runner = Runner(store, llm, registry())
    print(f"[LLM] {llm.label}  [DB] {settings.db_path}", file=sys.stderr)
    try:
        return _dispatch(args, ap, store, llm, runner)
    except RunLocked as e:
        print(str(e), file=sys.stderr)
        return 3


def _backtest(args, store: Store) -> int:
    """정답 기준을 실행 기록(backtest_criteria)과 이벤트에 먼저 남기고 돌린다. 결과는 backtest로 저장(성과판에 보임)."""
    from datetime import date

    from axagent.analysis import backtest as bt
    from axagent.analysis.blindspot import BlindSpotRules
    from axagent.ingest.standard import TABLES
    from axagent.refdata import K, load_refdata

    run = store.get_run(args.run_id)
    ref = load_refdata(run["config"].get("assets_dir"))
    th = ref.th
    crit = {"cutoff": args.cutoff, "eval_months": args.eval_months or th.int(K.BT_EVAL_MONTHS),
            "drop": args.drop if args.drop is not None else th.ratio(K.METRIC_DROP),
            "min_orders": args.min_orders if args.min_orders is not None else th.int(K.BT_MIN_ORDERS),
            "k": args.k, "boot": args.boot or th.int(K.BT_BOOTSTRAP), "seed": args.seed,
            "candidates": ("지금 규칙 점수, 매출 추세(시장 흐름 뺌), 규칙과 그 추세의 순위 평균, 새 위험 점수(로지스틱) 중 학습 기간 안 "
                           "확인 구간(평가와 같은 대상 조건)의 숨은 문제만 AUC로 고름(11/22 7부)"),
            "sensitivity_post_hoc": list(args.sensitivity)}
    store.put(args.run_id, "backtest_criteria", {**crit, "recorded_at": time.time()}, step="backtest")
    store.event(args.run_id, "backtest", "log", f"백테스트 기준(돌리기 전에 남김): {json.dumps(crit, ensure_ascii=False)}")
    tables = {n: store.get(args.run_id, f"table:{n}") or [] for n in TABLES}
    if not tables.get("orders") and not tables.get("devices"):
        print("표준 표에 주문이나 기기 기록이 없습니다. 매핑 승인으로 표준 표를 먼저 만드세요", file=sys.stderr)
        return 2
    r = bt.run_backtest(tables, cutoff=date.fromisoformat(args.cutoff), eval_months=crit["eval_months"], drop=crit["drop"],
                        min_orders=crit["min_orders"], k=args.k, boot=crit["boot"], seed=args.seed,
                        rules=BlindSpotRules.from_ref(ref), l2=th.num(K.RISK_L2),
                        min_accounts=th.int(K.RISK_MIN_ACCOUNTS), min_positives=th.int(K.RISK_MIN_POSITIVES),
                        sensitivity=tuple(args.sensitivity))
    from axagent.ui.data import synthetic_data

    r["synthetic"] = synthetic_data(run)
    store.put(args.run_id, "backtest", r, step="backtest")
    text = bt.report_md(r)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


def _watch(args, store: Store, runner) -> int:
    """폴더 감시. 상태(본 파일의 지문)는 data/watch/ 아래에 둔다(감시 폴더에는 아무것도 쓰지 않음)."""
    import hashlib as _h

    from axagent.track.append import seed_state, watch_once

    folder = Path(args.folder).resolve()
    state = Path("data/watch") / (_h.sha1(str(folder).encode()).hexdigest()[:10] + ".json")
    if not state.exists():
        seed_state(folder, state)
        print(f"감시 시작: {folder} (이미 있는 파일은 기준 실행에 든 것으로 봄) 상태 {state}")
    while True:
        r = watch_once(store, runner, folder, args.base, state)
        if r["run"]:
            print(f"새 파일 {len(r['new_files'])}개 → {r['run']}: {r['status']} @ {r['step']}")
        elif r["note"] != "새 파일 없음":
            print(r["note"])
        if args.once:
            return 0
        time.sleep(args.interval)


def _cases(args, store: Store, llm) -> int:
    """사례 조사 단계만 다시 돌려 산출물 'breakthrough'를 새 판으로 저장한다(실행 단계는 그대로)."""
    from axagent.analysis.blindspot import BlindSpotRules
    from axagent.boundary.masker import Masker, Vocabulary
    from axagent.cases.step import run_cases, summarize
    from axagent.refdata import load_refdata

    run = store.get_run(args.run_id)
    ref = load_refdata(run["config"].get("assets_dir"))
    out = run_cases(store=store, run_id=args.run_id, get=lambda k: store.get(args.run_id, k), llm=llm, ref=ref,
                    rules=BlindSpotRules.from_ref(ref), masker=Masker(Vocabulary.from_json(store.get(args.run_id, "vocabulary"))),
                    refresh=args.refresh, limit=args.limit, only=args.group or None, min_group=args.min_group)
    if args.keep and (old := store.get(args.run_id, "breakthrough")):
        for k in ("market", "internal"):
            out[k] = {**(old.get(k) or {}), **out[k]}
    store.put(args.run_id, "breakthrough", out, step="breakthrough")
    store.event(args.run_id, "breakthrough", "log", f"사례 조사 다시 돌림(명령): {summarize(out)}")
    print(summarize(out))
    for gid, m in (out.get("market") or {}).items():
        line = (m.get("line") or {}).get("text") or ""
        print(f"- {gid} {m.get('status')}: {line}")
    return 0


STUDY_DB = Path(__file__).resolve().parents[2] / "data" / "runs" / "study_demo.sqlite"
STUDY_FIXED = STUDY_DB.with_name("study_fixed.sqlite")


def _study_restore(db: Path) -> int:
    """조사 모드 시연 고정본에서 작업본. 고정본은 읽기 전용이고 앱이 직접 열지 않는다."""
    import shutil

    if not STUDY_FIXED.exists():
        print(f"조사 모드 시연 고정본이 없음({STUDY_FIXED}). `axagent study-demo --reset`으로 가상 모델 판을 만드세요.", file=sys.stderr)
        return 2
    for suffix in ("", "-wal", "-shm"):
        f = Path(str(db) + suffix)
        if f.exists():
            f.unlink()
    shutil.copyfile(STUDY_FIXED, db)
    Path(db).chmod(0o644)
    from axagent.study import demo as D
    from axagent.study import inbox as IB
    from axagent.study.store import StudyStore

    ss = StudyStore(Store(db))
    if ss.get(D.STUDY_ID):
        IB.mark_all(ss, D.STUDY_ID)                # C-추가25 R-3: 시연 시작 상태는 배지 0
        __import__("axagent.study.home", fromlist=["reset"]).reset(ss, D.STUDY_ID)   # M-5: 안건 0개
        for k in ("home_edits", "home_hold"):
            if ss.get_art(D.STUDY_ID, k):
                ss.put(D.STUDY_ID, k, {}, by="복원")
        from axagent.study import decisions as R            # 결정 기록도 시작 상태(1순위 채택 1건)로

        seed = [x for x in R.decisions(D.STUDY_ID) if x["screen"] == "⑤ 실행안" and x["decision"] == "채택"]
        R.reset_decisions(D.STUDY_ID)
        if seed:
            first = min(seed, key=lambda x: x["at"] or 0)
            R.log_decision(D.STUDY_ID, first["screen"], first["target"], first["decision"], reason=first.get("reason") or "", at=first["at"])
        else:                                      # 결정 기록 파일이 없으면 고정본의 첫 채택 기록에서 다시 만듦
            adopted = [h["data"] for h in ss.history(D.STUDY_ID, "plan_decision") if h["data"].get("decision") == "채택"]
            if adopted:
                f = min(adopted, key=lambda x: x.get("at") or 0)
                pl = f.get("plan") or {}
                R.log_decision(D.STUDY_ID, "⑤ 실행안", f"{f.get('pid')} · {str(pl.get('target', '')).replace('|', ' × ')} · {pl.get('participation') or ''}",
                               "채택", reason=f.get("reason") or "", at=f.get("at"))
    print(f"작업본 {db} ← 고정본 {STUDY_FIXED}")
    return 0


def _study_demo(db: Path, reset: bool = False, seed: int | None = None, llm_mode: str = "demo", external_n: int = 2000) -> int:
    """조사 모드 시연 DB. --reset이면 파일을 지우고 다시 만든다(같은 씨앗이면 같은 조사, 같은 응답, 같은 지문)."""
    from axagent.study import demo as D
    from axagent.study import survey as S
    from axagent.study.store import StudyStore

    if reset:
        for suffix in ("", "-wal", "-shm"):
            f = Path(str(db) + suffix)
            if f.exists():
                f.unlink()
    ss = StudyStore(Store(db))
    if ss.get(D.STUDY_ID) and not reset:
        print(f"이미 있음 · {db} · 지문 {ss.fingerprint(D.STUDY_ID)[:16]} (다시 만들려면 --reset)")
        return 0
    from axagent.study import ai

    llm = None if llm_mode == "rules" else ai.study_llm(db, llm_mode)
    out = D.build_demo(ss, seed or S.DEFAULT_SEED, llm=llm, external_n=external_n)
    m = out["aggregate"]
    print(f"조사 {out['study_id']} · v{out['v1']}, v{out['v2']} · 응답 {out['responses']}건(가상) · 남긴 응답 {m['counts']['kept']} · "
          f"지문 {out['fingerprint'][:16]} · {db}")
    return 0


def port_busy(port: int, host: str = "127.0.0.1") -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
        except OSError:
            return True
    return False


def lan_host() -> str:
    import socket

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))          # 패킷을 보내지 않고 내부망 주소만 알아낸다
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _streamlit(db: Path, port: int, app_name: str, address: str, extra_env: dict | None = None) -> tuple[list[str], dict]:
    app = Path(__file__).resolve().parent / "ui" / app_name
    sector = Path(__file__).resolve().parents[2] / "data" / "runs" / "demo.sqlite"      # C-추가31 1-2: 거래처 화면은 거래처 시연 작업본
    env = {**os.environ, "AX_DB_PATH": str(Path(db).resolve()), "STREAMLIT_BROWSER_GATHER_USAGE_STATS": "false",
           **({"AX_SECTOR_DB": str(sector)} if sector.exists() and Path(db).resolve() != sector.resolve() and "AX_SECTOR_DB" not in os.environ else {}),
           **(extra_env or {})}
    cmd = [sys.executable, "-m", "streamlit", "run", str(app), "--server.address", address, "--server.port", str(port),
           "--server.headless", "true", "--browser.gatherUsageStats", "false", "--global.developmentMode", "false",
           "--client.toolbarMode", "minimal", "--server.fileWatcherType", "none", "--server.runOnSave", "false"]
    if app_name == "app.py":           # C-추가23: 담당자 화면 전체를 대시보드와 같은 어두운 바탕으로(표, 입력칸, 탭까지)
        cmd += ["--theme.base", "dark", "--theme.backgroundColor", "#0D0B0C", "--theme.secondaryBackgroundColor", "#171415",
                "--theme.textColor", "#F4F3F1", "--theme.primaryColor", "#F0443A", "--theme.dataframeHeaderBackgroundColor", "#262122",
                "--theme.dataframeHeaderTextColor", "#F4F3F1", "--theme.dataframeBorderColor", "#3A3234"]
    return cmd, env


def _wait_http(url: str, timeout: float = 40.0) -> bool:
    import urllib.request

    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:  # noqa: BLE001  아직 안 뜸
            time.sleep(0.5)
    return False


REPORTS = Path.home() / "dev" / "ax-reports"
ADDR_FILE = REPORTS / "시연_주소.txt"           # 응답 화면 주소(터널이면 trycloudflare). 담당자 화면이 매번 읽음
GUARD_LOG = REPORTS / "시연_지킴이.log"


def _guard_log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(f"[지킴이] {line}", file=sys.stderr, flush=True)
    try:
        GUARD_LOG.parent.mkdir(parents=True, exist_ok=True)
        with GUARD_LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _write_addr(url: str) -> None:
    try:
        ADDR_FILE.parent.mkdir(parents=True, exist_ok=True)
        ADDR_FILE.write_text(url.strip() + "\n", encoding="utf-8")
    except OSError:
        pass


def _open_tunnel(port: int, timeout: float = 30.0):
    """cloudflared 빠른 터널(응답 화면만). (프로세스, 주소) 또는 (None, 이유)."""
    import re as _re
    import shutil
    import subprocess
    import threading

    exe = shutil.which("cloudflared")
    if not exe:
        return None, "cloudflared 없음 · 설치 명령 brew install cloudflared"
    pr = subprocess.Popen([exe, "tunnel", "--url", f"http://localhost:{port}"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, start_new_session=True)
    found: list[str] = []

    def read() -> None:
        for line in pr.stdout:              # type: ignore[union-attr]
            m = _re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
            if m and not found:
                found.append(m.group(0))
    threading.Thread(target=read, daemon=True).start()
    end = time.time() + timeout
    while time.time() < end and not found and pr.poll() is None:
        time.sleep(0.3)
    if not found:
        try:
            pr.terminate()
        except OSError:
            pass
        return None, "터널 주소를 받지 못함(인터넷 연결 확인)"
    return pr, found[0]


def _warm(port: int, roles=("브랜드 마케팅", "영업", "MD")) -> None:
    """캐시 데우기: 헤드리스 브라우저로 담당자 화면 모든 페이지와 역할·회차 조합을 한 번씩 연다."""
    t0 = time.time()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("캐시 데우기 건너뜀(playwright 없음)", file=sys.stderr)
        return
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(channel="chrome")
            pg = b.new_page(viewport={"width": 1600, "height": 1000})
            for path in ("", "study-draft", "study-responses", "study-plans", "study-kpi", "study-report", "study-home"):
                pg.goto(f"http://127.0.0.1:{port}/{path}")
                pg.wait_for_timeout(5000)
            for stage in ("캠페인 전", "캠페인 후"):
                for role in roles:
                    try:
                        pg.get_by_text(stage, exact=True).first.click()
                        pg.get_by_text(role, exact=True).first.click()
                        pg.wait_for_timeout(2500)
                    except Exception:  # noqa: BLE001
                        pass
            b.close()
        print(f"준비 완료 · 걸린 시간 {time.time() - t0:.0f}초", file=sys.stderr, flush=True)
    except Exception as e:  # noqa: BLE001  데우기 실패는 시연을 막지 않음
        print(f"캐시 데우기 실패({type(e).__name__}) · 화면은 그대로 씀", file=sys.stderr)


def demo_start(db: Path, port: int = 8501, respond_port: int = 8502, *, lan: bool = False, browser: bool = True,
               timeout: float = 40.0, restart: bool = True, tunnel: bool = False) -> int:
    """조사 모드 시연 시작(A-12, C-추가25 0-11·0-12). 담당자 화면(이 컴퓨터만)과 응답 화면을 함께 켜고 지킴이가 지켜 본다.
    지킴이: 5초마다 /_stcore/health. 두 번 연속 실패하거나 프로세스가 끝나면 그 화면만 같은 포트로 다시 켬(1분에 3번 넘으면 멈추고 알림).
    --tunnel이면 응답 화면만 Cloudflare 빠른 터널로 공개(실패하면 --lan). Ctrl+C 한 번에 지킴이, 두 화면, 터널, 잠자기 방지 모두 끔."""
    import shutil
    import signal
    import subprocess
    import threading
    import urllib.request
    import webbrowser

    def _interrupt(*_: object) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGINT, _interrupt)
    signal.signal(signal.SIGTERM, _interrupt)
    busy = [(p_, name) for p_, name in ((port, "담당자 화면"), (respond_port, "응답 화면"))
            if port_busy(p_, "0.0.0.0" if lan and p_ == respond_port else "127.0.0.1")]
    if busy:                                   # 화면 하나만 띄운 채 두지 않고, 막힌 포트와 푸는 명령을 보여 주고 멈춘다
        for p_, name in busy:
            print(f"{name} 포트 {p_}이 이미 쓰이고 있습니다. 앞서 켠 화면을 끄거나 "
                  f"{'--port' if p_ == port else '--respond-port'}로 다른 포트를 주세요. 푸는 명령: lsof -ti tcp:{p_} | xargs kill",
                  file=sys.stderr)
        return 2
    if not Path(db).exists():
        if Path(db).resolve() == STUDY_DB.resolve() and STUDY_FIXED.exists():
            _study_restore(db)                     # 실제 모델 응답 캐시로 굳힌 고정본이 있으면 그것으로
        else:
            _study_demo(db)
    extra_procs: dict[str, Any] = {}
    tunnel_url = None
    if tunnel:
        tpr, got = _open_tunnel(respond_port)
        if tpr is None:
            print("=" * 60 + f"\n터널을 열지 못함 · {got}\n같은 와이파이 방식(--lan)으로 엽니다\n" + "=" * 60, file=sys.stderr, flush=True)
            lan = True
        else:
            extra_procs["tunnel"] = tpr
            tunnel_url = got
    host = lan_host() if lan else "127.0.0.1"
    rbase = tunnel_url or f"http://{host}:{respond_port}"
    _write_addr(rbase)
    from axagent.study import demo as D
    from axagent.study.store import StudyStore
    from axagent.study.survey import respond_url

    ss = StudyStore(Store(db))
    v = ss.latest_version(D.STUDY_ID, published=True)
    ui_url = f"http://127.0.0.1:{port}/"          # C-추가25 0-13: 루트(① 조사 설정이 기본 페이지). ④ 보고서는 /study-report
    resp_url = rbase if not v else respond_url(D.STUDY_ID, v["version"], "자사몰", v["access"]["keys"]["자사몰"], rbase)
    specs = {"담당자 화면": (port, "app.py", "127.0.0.1", {"AX_RESPOND_BASE": rbase, "AX_STUDY_LLM": os.getenv("AX_STUDY_LLM") or "demo"}),
             "응답 화면": (respond_port, "respond.py", "0.0.0.0" if lan else "127.0.0.1", {"AX_STUDY_LLM": os.getenv("AX_STUDY_LLM") or "demo"})}
    procs: dict[str, Any] = {}

    def spawn(name: str):
        p_, app, addr, extra = specs[name]
        cmd, env = _streamlit(db, p_, app, addr, extra)
        procs[name] = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    for name in specs:
        spawn(name)
    if shutil.which("caffeinate"):                # 맥 잠자기 방지(끝날 때 같이 끔)
        extra_procs["caffeinate"] = subprocess.Popen(["caffeinate", "-dims"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                                     start_new_session=True)

    def kill_group(pr, sig) -> None:
        if pr is not None and pr.poll() is None:
            try:
                os.killpg(pr.pid, sig)
            except OSError:
                try:
                    pr.kill() if sig == signal.SIGKILL else pr.terminate()
                except OSError:
                    pass

    def stop(*_: object) -> None:
        """종료 신호를 동시에 보내고 합쳐서 최대 5초 기다린 뒤 남은 프로세스는 강제 종료. 끝나면 포트가 비었는지 확인."""
        allp = list(procs.values()) + list(extra_procs.values())
        for pr in allp:
            kill_group(pr, signal.SIGTERM)
        end = time.time() + 5
        while time.time() < end and any(pr.poll() is None for pr in allp):
            time.sleep(0.1)
        for pr in allp:
            if pr.poll() is None:
                kill_group(pr, signal.SIGKILL)
                try:
                    pr.wait(timeout=5)
                except Exception:  # noqa: BLE001
                    pass
        left = [p_ for p_ in (port, respond_port) if port_busy(p_, "0.0.0.0" if lan and p_ == respond_port else "127.0.0.1")]
        if left:
            time.sleep(1)
            left = [p_ for p_ in left if port_busy(p_, "0.0.0.0" if lan and p_ == respond_port else "127.0.0.1")]
        if left:
            print("포트가 아직 쓰이고 있습니다: " + ", ".join(str(x) for x in left) + " · 푸는 명령: "
                  + " ; ".join(f"lsof -ti tcp:{x} | xargs kill" for x in left), file=sys.stderr)

    def healthy(p_: int) -> bool:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{p_}/_stcore/health", timeout=3) as r:
                return r.status == 200
        except Exception:  # noqa: BLE001
            return False

    try:
        ok_ui = _wait_http(f"http://127.0.0.1:{port}/_stcore/health", timeout)
        ok_rs = _wait_http(f"http://127.0.0.1:{respond_port}/_stcore/health", timeout)
        if not (ok_ui and ok_rs):
            print("화면이 뜨지 않았습니다(" + ", ".join(n for n, ok in (("담당자 화면", ok_ui), ("응답 화면", ok_rs)) if not ok)
                  + "). 다시 실행하거나 포트를 바꿔 주세요.", file=sys.stderr)
            stop()
            return 1
        print(f"담당자 화면 {ui_url}\n응답 화면 {resp_url}" + (" (같은 와이파이의 휴대폰에서 열림)" if lan and not tunnel_url else "")
              + f"\nDB {db}\n끄려면 Ctrl+C", file=sys.stderr, flush=True)
        if tunnel_url:
            print("=" * 60 + f"\n공개 응답 주소(폰 LTE에서도 열림)\n{tunnel_url}\n" + "=" * 60, file=sys.stderr, flush=True)
        if browser:
            webbrowser.open_new_tab(ui_url)
            webbrowser.open_new_tab(resp_url)
            threading.Thread(target=_warm, args=(port,), daemon=True).start()
        fails = {n: 0 for n in specs}
        restarts: dict[str, list[float]] = {n: [] for n in specs}
        stopped: set[str] = set()
        last_lan, last_lan_check = (lan_host() if lan else None), time.time()
        while True:
            if not restart:
                if any(pr.poll() is not None for pr in procs.values()):
                    print("한 화면이 꺼져 다른 화면도 끕니다.", file=sys.stderr)
                    stop()
                    return 1
                time.sleep(0.5)
                continue
            time.sleep(5)
            for name, (p_, *_rest) in specs.items():
                if name in stopped:
                    continue
                dead = procs[name].poll() is not None
                fails[name] = 0 if (not dead and healthy(p_)) else fails[name] + 1
                if dead or fails[name] >= 2:
                    now_t = time.time()
                    restarts[name] = [t for t in restarts[name] if now_t - t < 60] + [now_t]
                    if len(restarts[name]) > 3:
                        stopped.add(name)
                        print("!" * 60 + f"\n{name}이 1분 안에 3번 넘게 꺼져 다시 켜기를 멈춥니다. Ctrl+C 뒤 demo-start를 다시 켜 주세요\n"
                              + "!" * 60, file=sys.stderr, flush=True)
                        _guard_log(f"{name} 다시 켜기 멈춤(1분 안에 3번 넘게 꺼짐)")
                        continue
                    kill_group(procs[name], signal.SIGKILL)
                    spawn(name)
                    _guard_log(f"{name} 다시 켬 · 이유 {'프로세스 끝남' if dead else '응답 확인 두 번 실패'} · 포트 {p_}")
                    fails[name] = 0
            tpr = extra_procs.get("tunnel")
            if tunnel_url and tpr is not None and tpr.poll() is not None:
                npr, got = _open_tunnel(respond_port)
                if npr is not None:
                    extra_procs["tunnel"], tunnel_url = npr, got
                    _write_addr(got)
                    _guard_log(f"터널 다시 엶 · 새 주소 {got}")
                    print("=" * 60 + f"\n새 공개 응답 주소\n{got}\n" + "=" * 60, file=sys.stderr, flush=True)
                else:
                    _guard_log(f"터널 다시 열기 실패 · {got}")
            if lan and not tunnel_url and time.time() - last_lan_check >= 30:
                last_lan_check = time.time()
                cur = lan_host()
                if cur != last_lan:
                    print("!" * 60 + "\n와이파이가 바뀌어 QR 주소가 달라짐 · demo-start 다시 켜기\n" + "!" * 60, file=sys.stderr, flush=True)
                    _guard_log(f"내부망 주소 바뀜 {last_lan} → {cur}")
                    last_lan = cur
    except KeyboardInterrupt:
        stop()
        print("두 화면을 껐습니다.", file=sys.stderr)
        return 0


def _ui(db: Path, port: int, app_name: str = "app.py", address: str = "127.0.0.1", run: str | None = None) -> int:
    """Streamlit 화면을 연다. 담당자 화면은 이 컴퓨터(127.0.0.1)에서만. 현장 응답 화면(respond.py)만 --lan일 때
    내부망에 연다(설문만 보이고 열쇠가 맞아야 열림). 사용 통계 전송은 끈다."""
    import os
    import socket
    import subprocess

    if app_name != "respond.py":
        address = "127.0.0.1"
    app = Path(__file__).resolve().parent / "ui" / app_name
    env = {**os.environ, "AX_DB_PATH": str(Path(db).resolve()),
           "STREAMLIT_BROWSER_GATHER_USAGE_STATS": "false"}
    if run:
        env["AX_UI_RUN"] = run                     # 처음 열 때 고를 실행(shell.default_run)
    cmd = [sys.executable, "-m", "streamlit", "run", str(app), "--server.address", address,
           "--server.port", str(port), "--server.headless", "true", "--browser.gatherUsageStats", "false",
           "--global.developmentMode", "false", "--client.toolbarMode", "minimal"]
    if app_name == "respond.py":
        host = "127.0.0.1"
        if address == "0.0.0.0":
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.connect(("10.255.255.255", 1))          # 패킷을 보내지 않고 내부망 주소만 알아낸다
                    host = s.getsockname()[0]
            except OSError:
                pass
        print(f"현장 응답 화면: http://{host}:{port}  (담당자 화면의 '현장 응답'에서 이 주소로 QR을 만듭니다) [DB] {db}",
              file=sys.stderr)
    else:
        print(f"담당자 화면: http://127.0.0.1:{port}  [DB] {db}", file=sys.stderr)
    return subprocess.call(cmd, env=env)


REPORTS = Path(os.environ.get("AX_REPORTS_DIR") or Path.home() / "dev" / "ax-reports")


def _finals(args, store: Store) -> int:
    """37부 1부분: 본선 측정 도구. 모델을 부르지 않는다."""
    from axagent.review import finals

    if args.cmd == "coding-sheet":
        if args.import_:
            r = finals.import_sheet(store, args.run_id, Path(args.import_))
            ca = r["cause"]
            print(f"읽음: 원인 {r['filled']}/{r['exported']}건(빈칸 {r['empty']}, 읽지 못한 줄 {len(r['bad'])}), "
                  f"처방 확정 {r['rx']['filled']}/{r['rx']['exported']}건")
            if ca.get("value") is not None:
                print(f"원인 코드 일치율 {ca['value'] * 100:.0f}% · 부분 일치 {ca['partial'] * 100:.0f}% · 카파 "
                      + ("—" if ca["kappa"] is None else f"{ca['kappa']:.2f}"))
            for x in r["bad"] + r["rx"]["bad"]:
                print(f"- {x}", file=sys.stderr)
            return 0
        path = Path(args.export) if args.export else REPORTS / f"본선_코딩시트_{args.run_id}.xlsx"
        k = finals.export_sheet(store, args.run_id, path, n=args.n, n_rx=args.n_rx)
        print(f"{path}: 원인 {k['n']}건(전체 {k['pool']}건에서 층화), 처방 확정 {len(k['rx_rows'])}건")
        return 0
    out = Path(args.out) if args.out else REPORTS / "본선_측정.md"
    finals.write(store, args.run_id, out)
    print(f"{out} (+ {out.with_suffix('.json').name})")
    return 0


def _watch_has_files(args) -> bool:
    d = Path(args.watch or Path("data") / "watch" / args.base)
    return any(f.is_file() for sub in ("news", "memos", "orders") for f in (d / sub).glob("*"))


def _dispatch(args, ap, store: Store, llm, runner: Runner) -> int:

    if args.cmd == "new":
        cfg = json.loads(args.config)
        if args.pipeline == "survey" and "assets_dir" not in cfg:   # 31부: 승인된 기획안 액션은 새 실행부터
            from axagent.decide.planlink import assets_for_new_run

            if (extra := assets_for_new_run()):
                cfg["assets_dir"] = extra
        run_id = runner.start(args.pipeline, cfg)
        print(run_id)
        if args.run:
            runner.run(run_id)
            _print(_brief(runner.status(run_id)))
    elif args.cmd == "run":
        runner.run(args.run_id)
        _print(_brief(runner.status(args.run_id)))
    elif args.cmd == "status":
        _print(_brief(runner.status(args.run_id)))
    elif args.cmd == "approve":
        runner.approve(args.run_id, args.comment, by="cli")
        _print(_brief(runner.status(args.run_id)))
    elif args.cmd == "reject":
        runner.reject(args.run_id, args.comment, by="cli")
        _print(_brief(runner.status(args.run_id)))
    elif args.cmd == "show":
        _print(store.history(args.run_id, args.key) if args.all else store.get(args.run_id, args.key))
    elif args.cmd == "put":
        if (args.file is None) == (args.value is None):
            ap.error("put에는 파일이나 --value 중 하나만 주세요")
        value = json.loads(args.value if args.value is not None else Path(args.file).read_text(encoding="utf-8"))
        if args.key in EDITABLE:
            value = EDITABLE[args.key].model_validate(value)
        print(f"{args.key} v{store.put(args.run_id, args.key, value, step='cli')}")
    elif args.cmd == "list":
        _print(store.list_runs())
    elif args.cmd == "usage":
        _print(llm.usage_summary(args.run_id))
    elif args.cmd == "backtest":
        return _backtest(args, store)
    elif args.cmd == "cases":
        return _cases(args, store, llm)
    elif args.cmd == "append":
        from axagent.track.append import start_append

        rid = start_append(store, runner, args.base_run, args.files, by="cli")
        r = runner.run(rid)
        print(f"{rid}: {r['status']} @ {r['current_step']} (기준 실행 {args.base_run})")
    elif args.cmd == "watch":
        return _watch(args, store, runner)
    elif args.cmd == "update":
        from axagent.pipelines.update import start as start_update
        from axagent.track import update as up

        if not up.pending_count(store, args.base) and not _watch_has_files(args):
            print(f"새 소식 없음 (기준 실행 {args.base})")
            return 0
        rid = start_update(store, runner, args.base, by="cli",
                           watch_dir=args.watch or str(Path("data") / "watch" / args.base))
        r = store.get_run(rid)
        print(f"{rid}: {r['status']} @ {r['current_step']} (기준 실행 {args.base})")
    elif args.cmd in ("coding-sheet", "finals-metrics"):
        return _finals(args, store)
    elif args.cmd == "retry-fallbacks":
        from axagent.pipelines.retry import RetryRefused, retry_fallbacks

        try:
            r = retry_fallbacks(store, llm, args.run_id, by="cli")
        except RetryRefused as e:
            print(str(e), file=sys.stderr)
            return 4
        print(r["message"])
        if r["other"]:
            print("이 방법으로 다시 돌리지 않는 규칙 대체: " + ", ".join(r["other"])
                  + " (그 단계 승인 카드를 반려하면 그 단계부터 다시 돕니다)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
