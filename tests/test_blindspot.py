import json

import pytest

from axagent.analysis.blindspot import (
    ALL_ACCOUNTS,
    BlindSpotRules,
    compute_blindspots,
    deep_cap,
    metric_changes,
    pick_candidates,
    signal_availability,
    summary_list,
)
from axagent.ingest.responses import ResponseBook, prepare_responses
from axagent.refdata import load_refdata
from axagent.schemas import BlindSpotStage

RULES = BlindSpotRules.from_ref(load_refdata())
KIOSK, PARTNER = "키오스크와 사진관", "기업과 제휴처"
VARIED = [4, 3, 5, 2, 4, 3]
ROUND_DATE = {"1": "2026-01-05", "2": "2026-02-02", "3": "2026-03-02"}


def sub(code, rnd, scale=VARIED, *, ctype=KIOSK, hours=1, text=None, row=None):
    """한 거래처의 한 회차 제출. 발송 후 hours시간 뒤 응답."""
    day = ROUND_DATE[rnd]
    resp = f"{day}T{9 + hours:02d}:00:00" if hours < 15 else f"{day[:8]}{int(day[8:]) + hours // 24:02d}T09:00:00"
    rows = [{"customer_code": code, "customer_type": ctype, "round": rnd, "question_id": f"Q{i}", "answer": str(v),
             "sent_at": f"{day}T09:00:00", "responded_at": resp, "_source": "s", "_row": row or hash(code) % 9999}
            for i, v in enumerate(scale, start=1)]
    if text:
        rows.append({**rows[0], "question_id": "Q9", "answer": text})
    return rows


def book_of(rows, empty=()):
    b = ResponseBook()
    for rd in prepare_responses(rows, empty_rows=list(empty)).rounds:
        b.add(rd)
    return b


def run(rows, rounds=("1", "2"), **kw):
    res = compute_blindspots(book_of(rows), list(rounds), RULES, **kw)
    return res, {r.code: r for r in res.rows}


def answers(i, rnd):
    """고객과 회차마다 다른 척도 답 (같은 답 반복도, 회차마다 같은 응답도 아님)."""
    return [(v + i + int(rnd)) % 5 + 1 for v in VARIED]


def panel(n, rounds=("1", "2"), ctype=KIOSK, prefix="K"):
    return [x for i in range(n) for r in rounds for x in sub(f"{prefix}-{i:02d}", r, answers(i, r), ctype=ctype)]


# --------------------------------------------------------------------------- 체크리스트 테스트


def test_panel_itself_has_no_signals():
    _, by = run(panel(10))
    assert all(r.score == 0 and r.stage == BlindSpotStage.NORMAL for r in by.values())


def test_late_responder_gets_late_signal():
    """S01. 응답이 평소보다 늦은 고객이 응답 지연 신호를 받는다."""
    rows = panel(9) + sub("K-99", "1", answers(99, "1")) + sub("K-99", "2", answers(99, "2"), hours=72)
    res, by = run(rows)
    k = by["K-99"]
    assert k.signals["응답 지연"] > 0 and any("시간 늦음" in x for x in k.reasons)
    assert all(by[f"K-{i:02d}"].signals["응답 지연"] == 0 for i in range(9))
    assert k.stage == BlindSpotStage.BLIND and k.top_share == 0.1          # 10곳 중 1등 → 상위 10%


def test_same_answers_every_round_and_memo_mismatch_are_both_signals():
    """S02. 매번 같은 응답과 메모 어긋남이 각각 신호로 잡힌다."""
    top = [5] * 6
    rows = panel(8, ctype=KIOSK) + sub("S-02", "1", top) + sub("S-02", "2", top)
    rows += sub("S-03", "1", [3, 3, 4, 3, 3, 4]) + sub("S-03", "2", [3, 3, 4, 3, 3, 4])
    memo = [{"item_id": "M:memo:1", "customer_code": "S-02", "customer_type": KIOSK, "kind": "영업 메모",
             "codes": [{"code": "C12", "quote": "셀프 사진관 개업", "quote_ok": True}]}]
    memos = [{"customer_code": "S-02", "content": "셀프 사진관 개업 뒤 손님이 줄었다고 함"}]
    _, by = run(rows, cause_results=memo, memos=memos)
    s2 = by["S-02"]
    assert s2.signals["형식적 응답"] == 1 and s2.signals["내용 어긋남"] == 1.0
    assert s2.consistent_high and "M:memo:1" in s2.evidence_ids
    assert any("영업 메모에 원인 코드 C12" in x for x in s2.reasons)
    s3 = by["S-03"]                                                       # 최고값이 아닌 같은 응답 반복
    assert s3.signals["형식적 응답"] == 1 and any("응답이 똑같음" in x for x in s3.reasons)


def test_two_consecutive_non_responses_is_cut_regardless_of_score():
    rows = panel(20, rounds=("1", "2", "3")) + sub("K-50", "1", answers(50, "1"))
    _, by = run(rows, rounds=("1", "2", "3"))
    k = by["K-50"]
    assert k.consecutive_missing == 2 and k.stage == BlindSpotStage.CUT
    assert k.reasons[0].startswith("2회차 연속 무응답")


def test_single_interview_non_response_is_not_cut():
    """S11. 인터뷰 무응답 한 번은 끊김이 아니고 그 회차의 무응답 신호로 센다."""
    rows = panel(20, rounds=("1", "2"))
    _, by = run(rows, interview_missing=[{"customer_code": "K-03", "round": "2"}])
    k = by["K-03"]
    assert k.signals["구조적 공백"] == 1 and k.consecutive_missing == 1
    assert k.top_share == 0.05                                              # 점수로는 상위 5%지만
    assert k.stage == BlindSpotStage.BLIND and any("인터뷰 무응답" in x for x in k.reasons)
    assert any("무응답 한 번만으로는 끊김으로 보지 않음" in x for x in k.reasons)
    # 다음 회차에도 무응답이면 두 회차 연속 → 끊김 (경계 확인용 변형)
    rows = panel(20, rounds=("1", "2", "3"))
    rows = [r for r in rows if not (r["customer_code"] == "K-03" and r["round"] == "3")]
    _, by = run(rows, rounds=("1", "2", "3"), interview_missing=[{"customer_code": "K-03", "round": "2"}])
    assert by["K-03"].consecutive_missing == 2 and by["K-03"].stage == BlindSpotStage.CUT


def test_small_type_uses_all_accounts_percentile():
    """고객 수가 50곳 미만인 유형은 거래처 전체 기준 백분위를 받는다."""
    rows = panel(60, prefix="K") + panel(10, ctype=PARTNER, prefix="B")
    res, by = run(rows)
    assert by["K-00"].group == KIOSK
    assert by["B-00"].group == ALL_ACCOUNTS
    assert any("50곳 미만" in n for n in res.notes)


def test_deep_cap_switches_to_ten_percent_under_150():
    """거래처 150곳 미만이면 상한이 10%로 바뀐다."""
    assert deep_cap(149, RULES) == 15 and deep_cap(80, RULES) == 8 and deep_cap(150, RULES) == 15
    assert deep_cap(200, RULES) == 15 and deep_cap(5, RULES) == 1


def test_cap_15_hands_over_45_top_and_5_random():
    """상한 15곳이면 후보 45곳과 무작위 5곳이 넘어간다."""
    rows = panel(140, rounds=("1", "2"))
    rows += [x for i in range(60)
             for x in sub(f"L-{i:02d}", "1", answers(i, "1")) + sub(f"L-{i:02d}", "2", answers(i, "2"), hours=2 + i)]
    res, _ = run(rows)
    cands = pick_candidates(res.rows, RULES, seed="r1")
    assert cands["cap"] == 15 and len(cands["top"]) == 45 and len(cands["random"]) == 5
    assert set(cands["top"]).isdisjoint(cands["random"])
    assert all(c.startswith("L-") for c in cands["top"])                  # 늦은 순서대로
    assert pick_candidates(res.rows, RULES, seed="r1") == cands             # 같은 실행이면 같은 무작위


def test_summary_list_has_no_raw_text_or_names():
    """요약 목록에 원문이나 실명이 없다."""
    rows = panel(5) + sub("K-77", "1", answers(7, "1"), text="김가상 사장님 말로는 인화지가 늦어요")
    rows += sub("K-77", "2", answers(7, "2"))
    causes = [{"item_id": "R:s:1:Q9", "customer_code": "K-77", "customer_type": KIOSK, "kind": "자유응답",
               "text": "[이름] 사장님 말로는 인화지가 늦어요",
               "codes": [{"code": "C10", "quote": "인화지가 늦어요", "quote_ok": True}]}]
    book = book_of(rows)
    res = compute_blindspots(book, ["1", "2"], RULES, cause_results=causes)
    out = json.dumps(summary_list(res, book, cause_results=causes), ensure_ascii=False)
    for raw in ("김가상", "인화지가 늦어요", "사장님", "[이름]"):
        assert raw not in out
    k = next(a for a in json.loads(out)["accounts"] if a["code"] == "K-77")
    assert k["cause_codes"] == ["C10"] and set(k) == {"code", "customer_type", "stage", "score", "top_share",
                                                       "signals", "consistent_high", "consecutive_missing",
                                                       "cause_codes", "data_mode"}


# --------------------------------------------------------------------------- 높은 점수 일관 응답


def test_satisfied_customer_with_consistent_top_scores_is_not_formal():
    top = [5] * 6
    rows = panel(8) + sub("S-05", "1", top) + sub("S-05", "2", top)
    _, by = run(rows)
    s = by["S-05"]
    assert s.consistent_high and s.signals["형식적 응답"] == 0 and s.stage == BlindSpotStage.NORMAL
    assert any("높은 점수 일관 응답 (다른 신호가 없어" in x for x in s.reasons)


def test_sudden_top_scores_after_spread_answers_is_formal():
    rows = panel(8) + sub("S-06", "1", answers(6, "1")) + sub("S-06", "2", [5] * 6)
    _, by = run(rows)
    s = by["S-06"]
    assert s.consistent_high and s.signals["형식적 응답"] == 1
    assert any("지난 회차에는 고르게 답했는데" in x for x in s.reasons)


def _orders(code, values, start=1):
    return [{"customer_code": code, "order_date": f"2026-{m:02d}-10", "quantity": q}
            for m, q in enumerate(values, start=start)]


def test_top_scores_with_order_drop_is_formal():
    top = [5] * 6
    rows = panel(8) + sub("S-07", "1", top) + sub("S-07", "2", top)
    orders = _orders("S-07", [50, 40, 10]) + [o for i in range(8) for o in _orders(f"K-{i:02d}", [50, 50, 50])]
    _, by = run(rows, orders=orders)
    s = by["S-07"]
    assert s.signals["형식적 응답"] == 1 and s.signals["내용 어긋남"] == 1.0
    assert any("같은 시기 같은 유형 평균 대비" in x and "하락" in x for x in s.reasons)


def test_metric_change_peer_method_removes_season():
    """13개월 미만: 같은 시기 같은 유형 평균 대비. 유형 전체가 같이 줄면 하락이 아니다."""
    peer = "같은 시기 같은 유형 평균 대비"
    series = {"A": {"2026-01": 100, "2026-02": 100, "2026-03": 50},     # 모두 절반으로 (계절)
              "B": {"2026-01": 100, "2026-02": 100, "2026-03": 50},
              "C": {"2026-01": 100, "2026-02": 100, "2026-03": 20}}     # 혼자 더 줄었다
    ch = metric_changes(series, ["A", "B", "C"], peer)
    assert ch["A"][0] == pytest.approx(ch["B"][0]) and ch["A"][0] > 0      # 유형 평균보다 덜 줄었다
    assert ch["C"][0] < -0.10 and peer in ch["C"][1]


def test_metric_change_yoy_method():
    """13개월 이상: 전년 같은 달 대비."""
    months = [f"{2025 + (m - 1) // 12}-{(m - 1) % 12 + 1:02d}" for m in range(1, 14)]   # 2025-01 ~ 2026-01
    series = {"A": {m: 100.0 for m in months}, "B": {m: 100.0 for m in months}}
    series["A"]["2026-01"] = 95                                           # 5% 감소
    series["B"]["2026-01"] = 80                                           # 20% 감소
    ch = metric_changes(series, ["A", "B"], "전년 같은 달 대비")
    assert ch["A"][0] == pytest.approx(-0.05) and ch["B"][0] == pytest.approx(-0.20)
    assert "2025-01" in ch["B"][1]
    # 기준 10%: A는 하락 아님, B는 하락
    assert RULES.metric_drop == pytest.approx(0.10)


def test_metric_drop_threshold_comes_from_table():
    top = [5] * 6
    rows = panel(8) + sub("S-08", "1", top) + sub("S-08", "2", top)
    # 유형 평균 대비 5% 정도만 낮음 → 기준 10% 미만이라 하락이 아님
    orders = _orders("S-08", [100, 100, 95]) + [o for i in range(8) for o in _orders(f"K-{i:02d}", [100, 100, 100])]
    _, by = run(rows, orders=orders)
    assert by["S-08"].signals["형식적 응답"] == 0 and by["S-08"].signals["내용 어긋남"] == 0


# --------------------------------------------------------------------------- 쓸 수 없는 신호


def test_unavailable_signal_is_left_out_of_average():
    """영업 메모, 자유응답, 매출 지표가 없으면 내용 어긋남은 0이 아니라 평균에서 빠진다."""
    rows = panel(9) + sub("K-99", "1", answers(99, "1")) + sub("K-99", "2", answers(99, "2"), hours=72)
    res, by = run(rows)
    k = by["K-99"]
    assert "내용 어긋남" not in k.signals and k.unavailable_signals == ["내용 어긋남"]
    assert k.score == pytest.approx(round(k.signals["응답 지연"] / 3, 4))   # 세 신호로 나눈다
    av = res.availability[KIOSK]
    assert av["used"] == ["응답 지연", "형식적 응답", "구조적 공백"]
    assert "모두 없음" in av["unavailable"]["내용 어긋남"]
    book = book_of(rows)
    summ = summary_list(compute_blindspots(book, ["1", "2"], RULES), book)
    assert summ["signals_by_type"][KIOSK]["unavailable"] == {"내용 어긋남": "영업 메모, 자유응답, 매출 지표가 모두 없음"}


def test_no_timestamps_leaves_out_late_signal():
    rows = [{k: v for k, v in r.items() if k not in ("responded_at", "sent_at")} for r in panel(5)]
    av = signal_availability(rows, [{"customer_code": "K-00", "content": "메모"}],
                             customers=[{"customer_code": f"K-{i:02d}", "customer_type": KIOSK} for i in range(5)])
    assert av[KIOSK]["unavailable"] == {"응답 지연": "응답 시각 칸이 없음"}
    assert av[KIOSK]["mismatch_sources"] == ["영업 메모"]


# --------------------------------------------------------------------------- 축소 진단과 무응답


def test_single_round_is_reduced_diagnosis():
    rows = panel(10, rounds=("1",)) + sub("K-80", "1", answers(80, "1"), hours=10)
    res, by = run(rows, rounds=("1",))
    assert res.reduced and all(r.reduced for r in res.rows)
    assert any("축소 진단" in n for n in res.notes)
    assert by["K-80"].signals["응답 지연"] > 0                            # 같은 유형 중앙값과만 비교


def test_empty_submission_counts_as_non_response():
    rows = panel(10)
    empty = [{"customer_code": "K-01", "customer_type": KIOSK, "round": "2", "_source": "s", "_row": 9000}]
    rows = [r for r in rows if not (r["customer_code"] == "K-01" and r["round"] == "2")]
    res = compute_blindspots(book_of(rows, empty), ["1", "2"], RULES)
    k = next(r for r in res.rows if r.code == "K-01")
    assert k.signals["구조적 공백"] == 1 and k.missing_rounds == ["2"]


def test_personal_customers_are_summarized_by_segment_not_scored():
    rows = panel(5) + sub("P-1", "1", answers(1, "1"), ctype="개인 고객") + sub("P-1", "2", [5] * 6, ctype="개인 고객")
    book = book_of(rows)
    res = compute_blindspots(book, ["1", "2"], RULES)
    assert all(r.customer_type != "개인 고객" for r in res.rows)
    seg = summary_list(res, book)["segments"][0]
    assert seg["segment"] == "개인 고객" and seg["respondents_by_round"] == {"1": 1, "2": 1}


# --------------------------------------------------------------------------- 파이프라인


def test_pipeline_runs_analysis_after_cause_coding(tmp_path):
    from test_review import _demo_seed

    from axagent.llm import LLM
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    files = _demo_seed().write_files(tmp_path / "files")
    store = Store(tmp_path / "d.sqlite")
    runner = Runner(store, LLM(demo_provider(), db_path=tmp_path / "d.sqlite", cache=False), registry())
    rid = runner.start("survey", {"inputs": files, "llm_mapping": False, "llm_provider": DEMO,
                                  "raw_dir": str(tmp_path / "raw")})
    runner.run(rid)
    for _ in range(3):
        run = runner.approve(rid, by="test")
    assert run["status"] == "waiting_approval" and run["current_step"] == "actionplan", run.get("error")
    rows = store.get(rid, "blindspots")
    assert {r["code"] for r in rows} == {"S-101", "S-102", "S-103", "B-201", "B-202"}
    assert store.get(rid, "deep_candidates")["cap"] == 1                  # 거래처 5곳의 10%를 반올림, 최소 1
    summary = store.get(rid, "summary_list")
    assert summary["diagnosis_round"] == "1" and summary["reduced"] is True   # 학습 회차 1개 (2회차는 평가)
    text = json.dumps(summary, ensure_ascii=False)
    assert "김가상" not in text and "인화지" not in text
    assert summary["segments"][0]["consistent_high"] == 1                 # P-004 모두 5점
    assert set(summary["signals_by_type"]) == {"키오스크와 사진관", "기업과 제휴처"}
    assert "내용 어긋남" in summary["signals_by_type"]["키오스크와 사진관"]["used"]   # 영업 메모와 매출 지표가 있음



# --------------------------------------------------------------------------- 드러난 문제와 동점 처리


def test_known_problems_are_split_out_of_candidates():
    from axagent.analysis.blindspot import known_problems

    rows = panel(20)
    orders = [o for i in range(20) for o in _orders(f"K-{i:02d}", [50, 50, 50])]
    orders = [o for o in orders if not o["customer_code"] == "K-05"] + _orders("K-05", [50, 50, 10])
    causes = [{"item_id": "M:m:1", "customer_code": "K-05", "kind": "영업 메모", "codes": [{"code": "C12"}]},
              {"item_id": "R:s:5:Q9", "customer_code": "K-05", "kind": "자유응답", "codes": [{"code": "C12"}]},
              {"item_id": "R:s:6:Q9", "customer_code": "K-05", "kind": "자유응답", "codes": [{"code": "C99"}]},
              {"item_id": "R:s:7:Q9", "customer_code": "K-06", "kind": "자유응답", "codes": [{"code": "C10"}]}]
    res, _ = run(rows, orders=orders, cause_results=causes)
    known = known_problems(res.rows, causes, RULES.metric_drop)
    assert set(known) == {"K-05"}                                     # K-06은 매출이 그대로
    assert known["K-05"]["cause"] == "C12" and known["K-05"]["counts"] == {"C12": 2}      # C99는 세지 않음
    cands = pick_candidates(res.rows, RULES, seed="r1", exclude=set(known))
    assert "K-05" not in cands["top"] + cands["random"] and cands["excluded_known"] == ["K-05"]


def test_known_problem_ties_have_no_single_cause():
    from axagent.analysis.blindspot import known_problems

    rows = panel(10)
    orders = [o for i in range(10) for o in _orders(f"K-{i:02d}", [50, 50, 50]) if i != 3] + _orders("K-03", [50, 50, 5])
    causes = [{"item_id": "a", "customer_code": "K-03", "kind": "자유응답", "codes": [{"code": "C10"}]},
              {"item_id": "b", "customer_code": "K-03", "kind": "영업 메모", "codes": [{"code": "C11"}]}]
    res, _ = run(rows, orders=orders, cause_results=causes)
    k = known_problems(res.rows, causes, RULES.metric_drop)["K-03"]
    assert k["cause"] is None and k["tied"] == ["C10", "C11"]


def test_ties_break_by_drop_then_signal_count_then_name():
    """점수가 같으면 매출 하락이 큰 순서, 그다음 신호 수, 이름순은 마지막."""
    from axagent.analysis.blindspot import BlindSpotRow

    def r(code, change, n_sig):
        sig = {f"s{i}": (0.5 if i < n_sig else 0.0) for i in range(3)}
        return BlindSpotRow(code=code, customer_type=KIOSK, stage="주의", score=0.2, top_share=0.2, group=KIOSK,
                            signals=sig, reasons=[], metric_change=change)

    from axagent.analysis.blindspot import rank_key

    rows = [r("A-1", None, 1), r("B-1", -0.6, 1), r("C-1", -0.6, 2), r("D-1", -0.1, 1)]
    rows.sort(key=rank_key)
    assert [x.code for x in rows] == ["C-1", "B-1", "D-1", "A-1"]


def test_metric_levels_match_metric_changes():
    """처방(M9)이 쓸 기대 수준과 최근 달 수량. 변화율과 같은 비교에서 나온다."""
    from axagent.analysis.blindspot import metric_changes, metric_levels

    series = {"A": {"2026-01": 100, "2026-02": 100, "2026-03": 40}, "B": {"2026-01": 100, "2026-02": 100, "2026-03": 90}}
    ch = metric_changes(series, ["A", "B"], "같은 시기 같은 유형 평균 대비")
    lv = metric_levels(series, ["A", "B"], "같은 시기 같은 유형 평균 대비")
    for c in ("A", "B"):
        cur, exp = lv[c]
        assert abs(cur / exp - 1 - ch[c][0]) < 1e-9
    assert lv["A"][0] == 40 and round(lv["A"][1], 2) == 65.0       # 유형 계절 지수 0.65 × 앞선 평균 100
