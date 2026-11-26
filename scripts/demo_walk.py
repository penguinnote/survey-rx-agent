"""녹화대본 전체 순서 점검 (11/23 34부 B3). 고정본 복사본에서 키 없이 장면 순서대로 화면을 그리고 누를 곳(승인, 새 소식 확인,
할 일 완료, 시간 앞당기기)을 눌러 본다. 응답 캐시 빗나감 0, 시연용 가상 모델 대체 0, 화면 오류 0을 확인한다(고정본은 바꾸지 않음).

    .venv/bin/python scripts/demo_walk.py                       # 녹화 순서(새 소식 확인 → … → 승인 ②)
    .venv/bin/python scripts/demo_walk.py --order approve-first # 승인 ② 먼저, 새 소식 확인 나중

키가 없으므로 캐시에 없는 호출은 실패하거나 가상 모델로 내려간다. 둘 다 숫자로 센다. 장면 8의 '액션 목록에 추가'가 쓰는 회사 추가 액션
파일은 임시 폴더(AX_COMPANY_DIR)에 쓴다.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))


def _names() -> dict[str, str]:
    out = {}
    for line in (ROOT / "data" / "runs" / "demo_fixed_runs.txt").read_text(encoding="utf-8").splitlines():
        p = line.split()
        if len(p) >= 2:
            out[p[0]] = p[1].rstrip(":")
    return out


def _page(db: Path, module: str, run: str | None, query: dict | None = None) -> list[str]:
    """화면 하나를 그려 예외를 모은다(streamlit AppTest)."""
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_string(f"from axagent.ui import {module} as m\nm.render()\n", default_timeout=60)
    if run:
        at.session_state["run_id"] = run
    for k, v in (query or {}).items():
        at.query_params[k] = v
    at.run()
    return [str(e.value)[:200] for e in at.exception]


def walk(db: Path, order: str) -> dict:
    import dataclasses

    from axagent.config import Settings
    from axagent.llm.client import build_replay_llm
    from axagent.pipelines import registry
    from axagent.pipelines.update import start as update_start
    from axagent.state import Runner, Store
    from axagent.track import loop
    from axagent.ui import data

    n = _names()
    I, P = n["I"], n.get("P")
    st = Store(db)
    llm = build_replay_llm(dataclasses.replace(Settings(), db_path=db))
    rn = Runner(st, llm, registry())
    r0 = st.db.execute("SELECT COALESCE(MAX(rowid), 0) FROM llm_calls").fetchone()[0]
    scenes: list[dict] = []

    def scene(name: str, module: str, run: str | None, query: dict | None = None, act=None) -> None:
        note = act() if act else ""
        scenes.append({"장면": name, "화면": module, "실행": run, "조작": note or "", "오류": _page(db, module, run, query)})

    def news():
        u = update_start(st, rn, I, by="녹화 점검")
        out["update"] = u
        return f"새 소식 확인 → 갱신 {st.get_run(u)['status']} @ {st.get_run(u)['current_step']}"

    def approve2():
        r = rn.approve(I, by="영업 팀장")
        return f"승인 ② → {r['status']} @ {r.get('current_step')}"

    out: dict = {}
    scene("1 홈", "home", I)
    scene("2 데이터 받기", "inbox", None)
    scene("3 돌파구", "breakthrough_page", I)
    scene("4 방문 브리핑", "customer", I, {"run": I, "code": "K-03", "brief": "1"})
    if order == "approve-first":
        scene("11 승인 ②(먼저)", "inbox", None, act=approve2)
    scene("5 새 소식 확인", "today_page", I, act=news)
    scene("6 에이전트 기록과 넘기기", "customer", I, {"run": I, "code": "B-04", "tab": "agent"})
    scene("7 오늘 할 일", "today_page", I)
    if P:
        scene("8 기획안 연결", "inbox", None, act=lambda: f"기획 승인 → {rn.approve(P, by='영업 팀장')['status']}")
    scene("9 인터뷰", "interview_page", n.get("H"))
    scene("10 처방 카드와 승인 ②", "progress", n.get("E"))
    if order != "approve-first":
        scene("11 승인 한 건과 성과판", "board", I, act=approve2)

    def loop_once():
        u = out.get("update")
        if u and st.get_run(u)["status"] == "waiting_approval" and st.get_run(u)["current_step"] == "update_rx":
            rn.approve(u, by="영업 팀장")
        t = next((x for x in loop.rx_todos(st, I) if x["rx"]["source"] == loop.UPDATE_SRC), None)
        if t:
            loop.complete_todo(st, t, by="녹화 점검", role="영업 담당자", note="점검")
        tf = data.time_forward(st, I, "영업 팀장")
        out["loop"] = {"갱신 할 일": f"{t['target']} {t['rx']['action']}" if t else None,
                       "우리 처방 결과": len(st.get(I, "rx_outcome_cases") or []), "효과 줄": len(tf["effects"])}
        return f"갱신 승인, 할 일 완료, 시간 앞당기기 ({out['loop']})"

    scene("12 순환 한 바퀴", "results_page", I, act=loop_once)
    scene("13 지난번과 달라진 점", "changes_page", n.get("K"))
    rows = st.db.execute("SELECT cached, provider, task, ok FROM llm_calls WHERE rowid > ?", (r0,)).fetchall()
    out.update(order=order, scenes=scenes, calls=len(rows), cached=sum(1 for r in rows if r[0]),
               misses=sum(1 for r in rows if not r[0] and not str(r[1]).startswith("fake")),
               fake=sum(1 for r in rows if str(r[1]).startswith("fake")), errors=sum(len(s["오류"]) for s in scenes),
               miss_tasks=sorted({r[2] for r in rows if not r[0]}))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--order", choices=["news-first", "approve-first"], default="news-first")
    ap.add_argument("--db", default=None)
    args = ap.parse_args()
    from demo_fixed import FIXED, _backup, _clear

    os.environ["OPENAI_API_KEY"] = "fake-walk-not-a-real-key"           # 키 없이: 캐시에 없는 호출은 나가지 못함
    os.environ["OPENAI_BASE_URL"] = "http://127.0.0.1:9/v1"
    tmp = Path(tempfile.mkdtemp(prefix="walk_"))
    os.environ["AX_COMPANY_DIR"] = str(tmp)
    db = Path(args.db) if args.db else tmp / "walk.sqlite"
    _clear(db)
    _backup(FIXED, db)
    sqlite3.connect(db).close()
    os.environ["AX_DB_PATH"] = str(db)
    rep = walk(db, args.order)
    print(json.dumps(rep, ensure_ascii=False, indent=1, default=str))
    return 0 if rep["misses"] == 0 and rep["fake"] == 0 and rep["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
