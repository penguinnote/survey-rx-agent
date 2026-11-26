"""Olist 날짜 나누기 이어 붙이기 시험 (11/22 밤 9부 8). 모델을 부르지 않는다(시연용 가상 LLM). 원본은 읽기만 한다.

    .venv/bin/python scripts/olist_append_test.py --csv data/olist --out ~/dev/olist-test/split

- 판매자, 주문 품목, 주문, 리뷰 CSV를 날짜로 나눈다: 2018-01까지(기준), 2018-02, 2018-03(한 달씩 두 번). 판매자 표는 기준에만.
- 기준 실행: 2018-01까지 파일로 분석 단계까지(승인은 시험 쪽이 함). 이어 붙이기 두 번: 같은 열 구성이라 열 매핑은 자동 적용.
- 기준 실행의 열 매핑은 11/21에 사람이 고친 매핑을 넣고 승인한다(그것이 틀이 된다).
- 확인: (1) 이어 붙이기 실행의 열 매핑이 자동 적용됐는지 (2) 표준 표가 처음부터 한 번에 넣은 실행과 같은지 (3) 달라진 점 항목 수가
  직접 계산(사각지대 표를 따로 읽어 집합으로 셈)과 같은지.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

PARTS = (("기준", None, "2018-01-31"), ("2018-02", "2018-02-01", "2018-02-28"), ("2018-03", "2018-03-01", "2018-03-31"))
DATE_COL = {"olist_order_items_dataset.csv": "shipping_limit_date", "olist_orders_dataset.csv": "order_purchase_timestamp",
            "olist_order_reviews_dataset.csv": "review_creation_date"}


def split(src: Path, out: Path) -> dict[str, list[str]]:
    files: dict[str, list[str]] = {p[0]: [] for p in PARTS}
    for name, col in DATE_COL.items():
        with open(src / name, encoding="utf-8") as f:
            r = csv.DictReader(f)
            rows = list(r)
            head = r.fieldnames
        for label, lo, hi in PARTS:
            sub = [x for x in rows if (lo is None or x[col][:10] >= lo) and x[col][:10] <= hi]
            d = out / label
            d.mkdir(parents=True, exist_ok=True)
            p = d / name
            with open(p, "w", encoding="utf-8", newline="") as g:
                w = csv.DictWriter(g, fieldnames=head)
                w.writeheader()
                w.writerows(sub)
            files[label].append(str(p))
    d = out / "기준"
    (d / "olist_sellers_dataset.csv").write_bytes((src / "olist_sellers_dataset.csv").read_bytes())
    files["기준"].append(str(d / "olist_sellers_dataset.csv"))
    return files


def drive(store, runner, rid, until=("orchestrate",), limit=12):
    """분석 뒤(오케스트레이터 앞)까지 승인하며 돈다."""
    run = runner.run(rid)
    for _ in range(limit):
        if run["status"] != "waiting_approval" or run["current_step"] in until:
            break
        run = runner.approve(rid, by="olist_append_test")
    return run


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=str(ROOT / "data" / "olist"))
    ap.add_argument("--out", default=str(Path.home() / "dev" / "olist-test" / "split"))
    ap.add_argument("--db", default=None)
    ap.add_argument("--mapping", required=True, help="기준 실행에 넣을 사람이 고친 매핑(JSON). 11/21 Olist 실행에서 고친 것")
    a = ap.parse_args()
    out = Path(a.out).expanduser()
    db = Path(a.db) if a.db else out / "append.sqlite"
    for f in (db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
        f.unlink(missing_ok=True)
    files = split(Path(a.csv), out)
    from axagent.llm import LLM
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store
    from axagent.track import changes as tc
    from axagent.track.append import start_append
    from axagent.track.templates import AUTO_BY

    store = Store(db)
    runner = Runner(store, LLM(demo_provider(), db_path=db, cache=False), registry())
    cfg = {"llm_mapping": False, "llm_provider": DEMO, "raw_dir": str(out / "raw"), "seed": "olist", "synthetic": False,
           "orchestrator": "rules"}
    t0 = time.perf_counter()
    base = runner.start("survey", {**cfg, "inputs": files["기준"]})
    r0 = runner.run(base)
    assert r0["current_step"] == "map", r0
    store.put(base, "mapping", json.loads(Path(a.mapping).read_text(encoding="utf-8")), step="map")   # 사람이 고친 매핑
    r0 = drive(store, runner, base)
    chain = [base]
    for label in ("2018-02", "2018-03"):
        rid = start_append(store, runner, chain[-1], files[label], by="시험")
        drive(store, runner, rid, until=("orchestrate", "changes"))
        chain.append(rid)
    # 한 번에: 같은 파일을 한 실행에 다 넣는다(매핑은 같은 틀을 씀). 9부 마지막에 매핑 틀 자동 적용을 이어 붙이기·감시 실행과
    # use_templates 실행으로 좁혔으므로 여기서 use_templates를 켠다(11/22 16부: 켜지 않으면 기본 매핑이 되어 표가 다르게 나옴)
    one = runner.start("survey", {**cfg, "use_templates": True,
                                  "inputs": files["기준"] + files["2018-02"] + files["2018-03"]})
    drive(store, runner, one)
    rep = {"runs": chain, "one_shot": one, "base_stop": r0["current_step"], "seconds": round(time.perf_counter() - t0, 1),
           "checks": []}

    def rows(r, t):
        return sorted(json.dumps({k: v for k, v in x.items() if k not in ("source", "row_id")}, ensure_ascii=False,
                                 sort_keys=True) for x in store.get(r, f"table:{t}") or [])
    last = chain[-1]
    for t in ("orders", "responses", "customers"):
        rep["checks"].append((f"표준 표 {t}: 이어 붙이기 = 한 번에", rows(last, t) == rows(one, t), f"{len(rows(last, t))}행"))
    for rid in chain[1:]:
        auto = [x for x in store.approvals(rid) if x["step"] == "map" and x.get("decided_by") == AUTO_BY]
        rep["checks"].append((f"{rid} 열 매핑 자동 적용", bool(auto), "승인함 기록"))
    drop = 0.1
    for prev, rid in zip(chain, chain[1:]):
        ch = store.get(rid, "changes") or tc.compute(lambda k: store.get(prev, k), lambda k: store.get(rid, k), drop=drop)
        b, n = store.get(prev, "blindspots") or [], store.get(rid, "blindspots") or []
        risky = lambda rows_: {x["code"] for x in rows_ if x["stage"] in ("끊김", "사각지대")  # noqa: E731
                               or (x.get("metric_change") is not None and x["metric_change"] <= -drop)}
        direct_new = len(risky(n) - risky(b))
        direct_less = len((risky(b) - risky(n)) & {x["code"] for x in n})
        rep["checks"].append((f"{rid} 달라진 점 = 직접 계산", ch["counts"]["new_risky"] == direct_new
                              and ch["counts"]["less_risky"] == direct_less,
                              f"새로 위험 {ch['counts']['new_risky']}/{direct_new}, 줄어듦 {ch['counts']['less_risky']}/{direct_less}"))
        rep.setdefault("changes", {})[rid] = ch["counts"]
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    (out / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if all(c[1] for c in rep["checks"]) else 1


if __name__ == "__main__":
    sys.exit(main())
