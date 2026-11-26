"""변화 따라가기 (11/22 밤 9부). 실제 API는 부르지 않는다(시연용 가상 LLM).

통과 기준
- 같은 열 구성 파일은 승인 없이 적용되고 바뀐 열만 승인을 받음
- 이어 붙이기로 만든 표준 표가 처음부터 한 번에 돌린 결과와 같음
- 달라진 점이 직접 계산과 일치
- 장애: 열이 바뀐 새 파일, 같은 파일 다시 넣기, 승인 대기 중 새 파일 도착, 감시 폴더에 산출물 파일 생김
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from axagent.track import changes as tc
from axagent.track.templates import AUTO_BY


def _runner(db: Path):
    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    store = Store(db)
    return store, Runner(store, LLM(demo_provider(), db_path=db, cache=False), registry())


def _files(folder: Path, rounds=("1",)) -> list[str]:
    folder.mkdir(parents=True, exist_ok=True)
    rows = ["고객코드,고객유형,회차,문항ID,응답,응답일시"]
    for rnd in rounds:
        for i, code in enumerate(["S-101", "S-102", "B-201", "P-001", "P-002"]):
            ctype = {"S": "키오스크", "B": "제휴처", "P": "개인"}[code[0]]
            for q in range(1, 4):
                rows.append(f"{code},{ctype},{rnd},Q{q},{(i + q + int(rnd)) % 5 + 1},2026-0{int(rnd) * 2}-05 10:00")
    name = "응답.csv" if rounds == ("1",) else f"응답_{'_'.join(rounds)}회차.csv"
    (folder / name).write_text("\n".join(rows) + "\n", encoding="utf-8")
    orders = ["고객번호,주문일자,품목,수량,금액"] + [f"{c},2026-0{m}-15,필름,3,36000" for c in ("S-101", "B-201", "P-001")
                                                for m in range(1, 5)]
    (folder / "주문.csv").write_text("\n".join(orders) + "\n", encoding="utf-8")
    return [str(folder / name), str(folder / "주문.csv")]


def _cfg(files, raw):
    from axagent.llm.demo import DEMO

    return {"inputs": files, "llm_mapping": False, "llm_provider": DEMO, "raw_dir": str(raw), "seed": "시험"}


def _to_build(store, runner, rid):
    run = runner.run(rid)
    if run["current_step"] == "map":
        run = runner.approve(rid, by="데이터 담당자")
    return run


def test_same_columns_auto_apply_and_append_equals_one_shot(tmp_path):
    from axagent.track.append import start_append

    store, runner = _runner(tmp_path / "d.sqlite")
    base_files = _files(tmp_path / "a")
    base = runner.start("survey", _cfg(base_files, tmp_path / "raw"))
    run = _to_build(store, runner, base)
    assert run["current_step"] == "profile" and store.get(base, "mapping_templates")
    new = _files(tmp_path / "b", rounds=("2",))[:1]                          # 같은 열 구성의 2회차 응답 파일
    rid = start_append(store, runner, base, new)
    run = runner.run(rid)
    appr = [a for a in store.approvals(rid) if a["step"] == "map"]
    assert appr and appr[0]["decided_by"] == AUTO_BY and run["current_step"] == "profile"   # 승인 없이 지나감
    one = runner.start("survey", _cfg(base_files + new, tmp_path / "raw2") | {"no_template": True})
    _to_build(store, runner, one)

    def rows(r, t):
        return sorted(json.dumps({k: v for k, v in x.items() if k not in ("source", "row_id")}, ensure_ascii=False,
                                 sort_keys=True) for x in store.get(r, f"table:{t}") or [])
    for t in ("responses", "orders"):
        assert rows(rid, t) == rows(one, t), t
    assert store.get_run(rid)["config"]["base_run"] == base


def test_changed_columns_need_approval_only_for_those(tmp_path):
    from axagent.track.append import start_append

    store, runner = _runner(tmp_path / "d.sqlite")
    base_files = _files(tmp_path / "a")
    base = runner.start("survey", _cfg(base_files, tmp_path / "raw"))
    _to_build(store, runner, base)
    p = Path(base_files[1])
    lines = p.read_text(encoding="utf-8").splitlines()
    (tmp_path / "c").mkdir()
    q = tmp_path / "c" / "주문.csv"                                        # 같은 이름, 열 하나 더(채널)
    q.write_text("\n".join([lines[0] + ",채널"] + [x + ",방문" for x in lines[1:]]) + "\n", encoding="utf-8")
    rid = start_append(store, runner, base, [str(q)])
    run = runner.run(rid)
    assert run["status"] == "waiting_approval" and run["current_step"] == "map"      # 바뀐 표가 있어 승인을 기다림
    ex = store.get(rid, "mapping_extras")["template"]
    assert any(cols == ["채널"] for cols in ex["changed"].values())                  # 바뀐 열만 올라감
    assert ex["same"]                                                                # 나머지 표는 틀 그대로


def test_changes_match_direct_count():
    base = {"blindspots": [{"code": "A", "stage": "정상", "metric_change": -0.25, "score": 0.9},
                           {"code": "B", "stage": "사각지대", "metric_change": 0.0, "score": 0.8},
                           {"code": "C", "stage": "정상", "metric_change": 0.0, "score": 0.1}],
            "cause_codes": [{"codes": [{"code": "C10"}]}],
            "action_plan": {"rows": [{"대상": "A", "액션": "발주 주기 조정"}]},
            "prescriptions": [{"target": "A", "numbers": {"effect_mid": 1000}, "action_name": "발주 주기 조정"}]}
    new = {"blindspots": [{"code": "A", "stage": "정상", "metric_change": -0.05, "score": 0.2},
                          {"code": "B", "stage": "정상", "metric_change": 0.02, "score": 0.3},
                          {"code": "C", "stage": "사각지대", "metric_change": -0.3, "score": 0.95}],
           "cause_codes": [{"codes": [{"code": "C10"}, {"code": "C16"}]}]}
    ch = tc.compute(base.get, new.get, drop=0.1, recover_gap=0.1, rank_jump=20)
    risky = lambda rows: {r["code"] for r in rows if r["stage"] in ("끊김", "사각지대") or r["metric_change"] <= -0.1}  # noqa: E731
    assert [x["code"] for x in ch["items"]["new_risky"]] == sorted(risky(new["blindspots"]) - risky(base["blindspots"]))
    assert [x["code"] for x in ch["items"]["less_risky"]] == sorted(risky(base["blindspots"]) - risky(new["blindspots"]))
    assert [x["code"] for x in ch["items"]["recovering"]] == ["A"]
    assert ch["items"]["new_causes"] == [{"cause": "C16", "texts": 1}]
    assert ch["items"]["rx_response"][0]["expected_won"] == 1000
    assert {x["code"] for x in ch["items"]["rank_moves"]} == {"A", "C"}
    ok, bad = tc.numbers_ok("새로 위험해진 거래처 1건, 회복 중 A -25% → -5%", tc.fact_lines(ch))
    assert ok, bad
    assert not tc.numbers_ok("위험 거래처가 7곳 늘어남", tc.fact_lines(ch))[0]


def test_rank_moves_scale_with_account_count():
    """11/22 16부 결정 8: 순위가 크게 바뀐 거래처 = 처방 대상 목록에 들고 난 거래처 + 위험 백분위 20%p 이상 움직인 거래처.
    거래처 1,000곳에서 순위가 몇 계단 움직인 것은 잡지 않는다(9부 5계단 기준은 Olist에서 3,091건)."""
    n = 1000
    b_rows = [{"code": f"S{i:04d}", "stage": "정상", "metric_change": 0.0, "score": 1 - i / n} for i in range(n)]
    n_rows = [dict(r) for r in b_rows]
    for r in n_rows[:200]:                                         # 상위 200곳은 순서를 조금씩(10계단 안에서) 섞음
        r["score"] = 1 - ((int(r["code"][1:]) * 7) % 10 + int(r["code"][1:]) // 10 * 10) / n
    n_rows[900]["score"] = 0.999                                   # 하위에서 맨 위로: 백분위 90 → 0
    base = {"blindspots": b_rows, "deep_candidates": {"top": [f"S{i:04d}" for i in range(10)]}}
    new = {"blindspots": n_rows, "deep_candidates": {"top": [f"S{i:04d}" for i in range(9)] + ["S0900"]}}
    ch = tc.compute(base.get, new.get, drop=0.1, rank_jump=20)
    moves = {x["code"]: x["why"] for x in ch["items"]["rank_moves"]}
    assert set(moves) == {"S0900", "S0009"}
    assert moves["S0900"].startswith("처방 대상 목록에 새로 들어옴") and "위험 백분위 +90%p" in moves["S0900"]
    assert moves["S0009"] == "처방 대상 목록에서 빠짐"


def test_watch_folder_new_file_same_file_pending_and_outputs(tmp_path):
    from axagent.track.append import seed_state, watch_once

    store, runner = _runner(tmp_path / "d.sqlite")
    folder = tmp_path / "in"
    base_files = _files(folder)
    base = runner.start("survey", _cfg(base_files, tmp_path / "raw"))
    _to_build(store, runner, base)
    state = tmp_path / "state.json"
    seed_state(folder, state)
    assert watch_once(store, runner, folder, base, state)["note"] == "새 파일 없음"
    (folder / "다음회차_설문.csv").write_text("문항ID,문항\nQ1,만족하세요?\n", encoding="utf-8")   # 에이전트 산출물은 무시
    r = watch_once(store, runner, folder, base, state)
    assert r["run"] is None and any("다음회차_설문" in str(x[0] if isinstance(x, (list, tuple)) else x) for x in r["skipped"])
    _files(tmp_path / "b", rounds=("2",))
    (folder / "응답_2회차.csv").write_bytes((tmp_path / "b" / "응답_2회차.csv").read_bytes())
    r = watch_once(store, runner, folder, base, state)
    assert r["run"] and r["status"] == "waiting_approval"
    assert watch_once(store, runner, folder, base, state)["note"] == "새 파일 없음"        # 같은 파일 다시: 새 실행 없음
    (folder / "응답_2회차_사본.csv").write_bytes((folder / "응답_2회차.csv").read_bytes())
    assert watch_once(store, runner, folder, base, state)["note"] == "새 파일 없음"        # 내용이 같은 파일
    # 승인 대기 중 새 파일: 앞 실행(2회차)이 데이터 판정 승인을 기다리면 새 실행을 만들지 않고 기다린다
    prev = r["run"]
    lines = (folder / "주문.csv").read_text(encoding="utf-8").splitlines()
    (folder / "주문_추가.csv").write_text("\n".join([lines[0] + ",채널"] + [x + ",방문" for x in lines[1:2]]) + "\n",
                                       encoding="utf-8")
    r = watch_once(store, runner, folder, base, state)
    assert r["run"] is None and "승인 대기" in r["note"]
    runner.approve(prev, by="데이터 담당자")                                    # 앞 실행 승인 뒤에는 이어서 만든다
    r = watch_once(store, runner, folder, base, state)
    assert r["run"] and r["step"] == "map"                                         # 열이 바뀐 표라 열 매핑 승인을 기다림
    assert store.get_run(r["run"])["config"]["base_run"] == prev
