"""낯선 파일 시험 평가 (11/22 밤 11부). 파일마다 따로 실행을 만들어 읽기와 열 매핑(가상 모델 경로, 규칙 매핑)을 돌리고 정답과 비교한다.
표 파일은 매핑을 승인해 표준 표까지 만들어, 행 수와 날짜·금액·코드 값이 제대로 읽혔는지도 본다. 실제 API는 부르지 않는다
(--llm-mapping과 --real을 함께 주면 실제 모델 열 매핑, 비용 발생).

    .venv/bin/python scripts/strange_eval.py --dir ~/dev/ax-strange-files --out 표.md
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _base_responses(tmp: Path) -> Path:
    """표준 표를 만들려면 응답 표가 있어야 해서, 응답이 아닌 파일은 이 작은 응답 파일과 같이 넣는다(평가에서는 뺌)."""
    p = tmp / "기본응답.csv"
    if not p.exists():
        rows = ["거래처코드,회차,문항,응답,응답일"] + [f"{c},{r},Q1,{3 + i % 2},2026-0{int(r)}-10"
                                                for i, c in enumerate(["D-0012", "D-0037", "S-2001"]) for r in ("1", "2")]
        p.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return p


def evaluate(folder: Path, *, llm=None, llm_mapping: bool = False, only: list[str] | None = None) -> list[dict]:
    from axagent.llm import LLM
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    truth = json.loads((folder / "truth.json").read_text(encoding="utf-8"))
    tmp = Path(tempfile.mkdtemp())
    db = Path(llm._db_path) if llm is not None and getattr(llm, "_db_path", None) else tmp / "s.sqlite"
    store = Store(db)
    runner = Runner(store, llm or LLM(demo_provider(), db_path=db, cache=False), registry())
    out = []
    for name, t in truth.items():
        if only and name not in only:
            continue
        base = [] if t.get("table") == "responses" else [str(_base_responses(tmp))]
        cfg = {"inputs": [str(folder / name)] + base, "llm_mapping": llm_mapping, "raw_dir": str(tmp / "raw"), "seed": "낯선"}
        if llm is None:
            cfg["llm_provider"] = DEMO
        rid = runner.start("survey", cfg)
        run = runner.run(rid)
        info = (store.get(rid, "read_info") or {})
        errs = store.get(rid, "ingest_errors") or {}
        r = {"file": name, "note": t.get("note", ""), "kind": t["kind"], "read": not errs, "problems": []}
        if errs:
            r["problems"].append("읽기 오류: " + "; ".join(str(e)[:80] for e in errs.values()))
        if t["kind"] == "문서":
            st = next((i.get("status") for f, i in info.items() if Path(f).name == name or name in f), None)
            r["status"] = st
            r["ok"] = st == t["status"]
            if not r["ok"]:
                r["problems"].append(f"상태 {st} (정답 {t['status']})")
            out.append(r)
            continue
        mp = store.get(rid, "mapping") or {"tables": []}
        tabs = [x for x in mp["tables"] if x.get("target_table") and "기본응답" not in x["source_id"]]
        if not tabs:
            r.update(table_ok=False, col_acc=0.0, ok=False)
            r["problems"].append("표준 표로 매핑되지 않음(쓰지 않음)")
            out.append(r)
            continue
        tm = tabs[0]
        r["table"] = tm["target_table"]
        r["table_ok"] = tm["target_table"] == t["table"]
        if not r["table_ok"]:
            r["problems"].append(f"표 종류 {tm['target_table']} (정답 {t['table']})")
        got = {c["column"]: c["target"] for c in tm.get("columns") or []}
        want = t.get("columns") or {}
        hit = sum(1 for k, v in want.items() if got.get(k) == v)
        wq = set(t.get("question_columns") or [])
        gq = set(tm.get("question_columns") or [])
        total = len(want) + len(wq)
        hit += len(wq & gq)
        r["col_acc"] = hit / total if total else 1.0
        for k, v in want.items():
            if got.get(k) != v:
                r["problems"].append(f"열 {k}: {got.get(k)} (정답 {v})")
        if wq - gq:
            r["problems"].append(f"문항 열 빠짐 {sorted(wq - gq)}")
        # 표준 표까지: 매핑 승인 → 표준 표
        if run["status"] == "waiting_approval" and run["current_step"] == "map":
            try:
                run = runner.approve(rid, by="시험")
            except Exception as e:  # noqa: BLE001
                r["problems"].append(f"표준 표 만들기 실패: {type(e).__name__}: {str(e)[:80]}")
        rows = store.get(rid, f"table:{t['table']}") or []
        r["rows"] = len(rows)
        if run.get("status") == "failed":
            r["problems"].append("표준 표 실패: " + (run.get("error") or "")[:120])
        if r["table_ok"] and len(rows) != t["rows"]:
            r["problems"].append(f"행 {len(rows)} (정답 {t['rows']})")
        if rows and t["table"] == "orders":
            bad_d = sum(1 for x in rows if not re.match(r"\d{4}-\d{2}", str(x.get("order_date") or "")))
            if bad_d:
                r["problems"].append(f"날짜를 못 읽은 행 {bad_d}")
            if "amount" in want.values():
                bad_a = sum(1 for x in rows if not isinstance(x.get("amount"), (int, float)))
                if bad_a:
                    r["problems"].append(f"금액을 못 읽은 행 {bad_a}")
            codes = {str(x.get("customer_code")) for x in rows}
            if any(re.fullmatch(r"\d{1,4}", c) for c in codes) and "코드앞0" in name:
                r["problems"].append("코드 앞자리 0이 사라짐")
        r["ok"] = r["read"] and r["table_ok"] and r["col_acc"] == 1.0 and not r["problems"]
        out.append(r)
    return out


def table(rows: list[dict]) -> str:
    lines = ["| 파일 | 형식 | 읽기 | 표 종류 | 열 정답률 | 결과 | 잘못 읽은 곳 |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['file']} | {r['note']} | {'성공' if r['read'] else '실패'} | "
                     f"{r.get('table') or r.get('status') or '—'} | "
                     f"{'' if r['kind'] == '문서' else f'{r.get(chr(99) + "ol_acc", 0) * 100:.0f}%'} | "
                     f"{'맞음' if r['ok'] else '틀림'} | {'; '.join(r['problems'])[:200] or '—'} |")
    ok = sum(r["ok"] for r in rows)
    read = sum(r["read"] for r in rows)
    tabs = [r for r in rows if r["kind"] == "표"]
    acc = sum(r.get("col_acc", 0) for r in tabs) / max(1, len(tabs))
    lines += ["", f"- 파일 {len(rows)}개: 읽기 성공 {read}개, 모두 맞음 {ok}개, 표 파일 열 정답률 평균 {acc * 100:.0f}%"]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(Path.home() / "dev" / "ax-strange-files"))
    ap.add_argument("--out")
    ap.add_argument("--json")
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument("--real", action="store_true", help="실제 모델 열 매핑(비용 발생)")
    a = ap.parse_args()
    llm = None
    if a.real:
        import os

        os.environ["AX_LLM_PROVIDER"] = "openai"
        os.environ["AX_STOP_ON_QUOTA"] = "1"
        from axagent.config import Settings
        from axagent.llm import build_llm

        llm = build_llm(Settings())
    rows = evaluate(Path(a.dir).expanduser(), llm=llm, llm_mapping=a.real, only=a.only or None)
    if a.real:
        import sqlite3

        for r in rows:
            r["note"] += " · 실제 모델 매핑"
        print("실제 비용", llm.usage_summary())
    text = table(rows)
    print(text)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    if a.json:
        Path(a.json).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
