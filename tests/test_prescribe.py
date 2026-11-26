"""처방 조합 (M9). 후보, 수치, 실행 한도, 근거 대조, 할인 검사, 비교용 추천."""

from datetime import date

import pytest

from axagent.decide.prescribe import (
    AI, BLOCKED, LOW, OVER_LIMIT, RANDOM, RULE, SELECTED, Assumptions, Pick, RxBatch, RxPick, Target, apply_limits,
    build_targets, candidates, check_picks, fill, limits_of, make_prescriptions, plan_totals, random_pick, rule_pick,
    run_batch,
)
from axagent.refdata import load_refdata

REF = load_refdata()
TODAY = date(2026, 11, 20)


def acc(code, ctype="키오스크와 사진관", causes=("C10",), *, dropped=False, current=1000.0, expected=None,
        table="devices", sources=("설문 응답", "영업 메모"), evidence_ids=("R:1",)):
    return Target(target=code, kind="거래처", customer_type=ctype, decision="처방 확정", cause_codes=list(causes),
                  dropped=dropped, current=current, expected=expected, table=table, sources=list(sources),
                  evidence_ids=list(evidence_ids),
                  evidence=[{"id": e, "source": "설문 응답", "text": "인화지가 늦어요"} for e in evidence_ids])


def seg(recipients=100, per_person=2.0, causes=("C03",)):
    return Target(target="개인 고객", kind="세그먼트", customer_type="개인 고객", decision="바로 처방",
                  cause_codes=list(causes), recipients=recipients, per_person=per_person, sources=["설문 응답"])


CASES = [{"id": "K-001", "cause_codes": ["C10"], "action_ids": ["A11"], "result": "성공"},
         {"id": "K-002", "cause_codes": ["C10"], "action_ids": ["A11"], "result": "실패"},
         {"id": "K-003", "cause_codes": ["C12"], "action_ids": ["A16"], "result": "성공"},
         {"id": "K-004", "cause_codes": ["C03"], "action_ids": ["A03"], "result": "모름"},
         {"id": "K-005", "cause_codes": ["C07"], "action_ids": ["A08"], "result": "성공"},
         {"id": "K-006", "cause_codes": ["C10"], "action_ids": ["A11"], "result": "성공"}]


def asm(**over):
    return Assumptions(REF, over or None)


# --------------------------------------------------------------------------- 가정값 표


def test_new_assumption_rows_are_marked():
    rows = REF.assumptions_by_item
    assert (rows["영업 담당 인원"].value, rows["영업 담당 인원"].low, rows["영업 담당 인원"].high) == (5, 3, 8)
    assert (rows["처방에 쓸 수 있는 방문 비율"].value, rows["처방에 쓸 수 있는 방문 비율"].low) == (20, 10)
    assert rows["영업 담당 인원"].source == rows["처방에 쓸 수 있는 방문 비율"].source
    assert rows["영업 담당 인원"].source.startswith("본선 당일 확인")
    r = rows["매출 회복률"]
    assert (r.value, r.low, r.high) == (30, 15, 45) and r.source.startswith("가정")
    assert not REF.warnings


def test_visit_limit_is_headcount_times_visits_times_share():
    lim = limits_of(asm())
    assert lim.visits_cap == 40 and lim.sends_cap == 5000 and not lim.demo        # 5명 × 40회 × 20%
    assert lim.basis[0].count("본선 당일 확인") == 3            # 인원, 1인 월 방문 횟수, 방문 비율
    demo = limits_of(asm(**{"영업 담당 인원": 1, "처방에 쓸 수 있는 방문 비율": 5}))
    assert demo.visits_cap == 2 and all("시연용 가정" in x for x in demo.demo) and len(demo.demo) == 2


def test_unknown_override_is_refused():
    with pytest.raises(ValueError):
        asm(**{"없는 항목": 1})


# --------------------------------------------------------------------------- 기대 효과


def test_growth_effect_range_uses_rate_bounds_only():
    """레버 증가율의 하한과 상한만 쓰고 마진은 기본값. 출력 1,000매 × 5%(2.5~7.5%) × 200원."""
    a = REF.actions_by_id["A16"]                       # L4 매장 출력량
    n = fill(acc("S-1", causes=("C12",)), a, asm(), TODAY)
    assert (n.effect_lo, n.effect_mid, n.effect_hi) == (5000, 10000, 15000)
    assert n.cost == 50000 and n.visits == 1 and n.due == "2026-12-04"            # 기본 기한 14일
    assert "증가율 5%" in n.effect_basis and any("가정" in x for x in n.assumptions)


def test_recovery_effect_for_dropped_account():
    """확인된 문제(매출 하락): 줄어든 수량(기대 수준 - 최근 달) × 회복률 30%(15~45%) × 마진."""
    t = acc("K-3", dropped=True, current=400.0, expected=1000.0)
    n = fill(t, REF.actions_by_id["A11"], asm(), TODAY)
    assert (n.effect_lo, n.effect_mid, n.effect_hi) == (18000, 36000, 54000)      # 600매 × 200원 × 15/30/45%
    assert n.effect_basis.startswith("매출 회복") and any(x.startswith("매출 회복률 30%") and "가정" in x
                                                          for x in n.assumptions)


def test_dropped_account_is_not_pushed_behind_healthy_growth():
    """60% 떨어진 거래처의 처방이 멀쩡한 거래처의 성장 처방보다 앞선다 (현재 수량 × 증가율로만 세면 뒤로 밀림)."""
    fallen = acc("K-3", causes=("C12",), dropped=True, current=400.0, expected=1000.0)
    healthy = acc("K-9", causes=("C12",), current=1100.0)
    picks = [Pick(target="K-3", action_ids=["A16"]), Pick(target="K-9", action_ids=["A16"])]
    rx = make_prescriptions(AI, picks, {"K-3": fallen, "K-9": healthy}, REF, CASES, asm(), TODAY, {})
    by = {p.target: p for p in rx}
    assert by["K-3"].numbers.effect_mid > by["K-9"].numbers.effect_mid
    lim = limits_of(asm(**{"영업 담당 인원": 1, "처방에 쓸 수 있는 방문 비율": 2.5}))      # 방문 1회
    apply_limits(rx, lim)
    assert by["K-3"].status == SELECTED and by["K-9"].status == OVER_LIMIT


def test_segment_effect_and_missing_base():
    t = seg()
    n = fill(t, REF.actions_by_id["A03"], asm(), TODAY)                          # 100명 × 2팩 × 10% × 3,000원
    assert n.effect_mid == 60000 and n.cost == 200000 and n.sends == 100
    n2 = fill(t, REF.actions_by_id["A05"], asm(), TODAY)                         # L2: 인화 주문 자료 없음
    assert n2.effect_mid is None and "기준 수량 없음" in n2.effect_basis


def test_missing_volume_uses_type_average_marked_estimated():
    t = acc("S-1", current=None, table=None)
    n = fill(t, REF.actions_by_id["A16"], asm(), TODAY, type_avg={"키오스크와 사진관": 2000.0})
    assert n.estimated and n.effect_mid == 20000 and "추정" in n.effect_basis


# --------------------------------------------------------------------------- 후보와 사례


def test_no_case_gives_default_templates_and_low_confidence():
    """S09. 원인 코드의 사례가 없으면 기본 템플릿만 후보, '낮은 확신'."""
    t = acc("S-1", causes=("C11",))
    cands, note = candidates(t, REF, CASES)
    assert cands and all(a.is_default_template for a in cands) and note.startswith(LOW)
    rx = make_prescriptions(AI, [Pick(target="S-1", action_ids=[cands[0].action_id])], {"S-1": t}, REF, CASES, asm(),
                            TODAY, {})
    assert rx[0].confidence.startswith(LOW)


def test_one_channel_counts_as_one_source_low_confidence():
    """같은 채널의 원문 여러 개는 출처 1개 → '낮은 확신'. 설문과 영업 메모는 출처 2개 → 확신 표시 없음."""
    one = acc("S-1", sources=("설문 응답",), evidence_ids=("R:1", "R:2", "R:3"))
    two = acc("S-2", sources=("설문 응답", "영업 메모"))
    rx = make_prescriptions(AI, [Pick(target="S-1", action_ids=["A11"]), Pick(target="S-2", action_ids=["A11"])],
                            {"S-1": one, "S-2": two}, REF, CASES, asm(), TODAY, {})
    by = {p.target: p for p in rx}
    assert "출처가 1곳" in by["S-1"].confidence and by["S-2"].confidence == ""
    assert by["S-2"].cases == {"n": 3, "with_result": 3, "success": 2, "ids": ["K-001", "K-002", "K-006"]}
    assert by["S-2"].numbers.success_p == 0.6                                   # (2 + 1) ÷ (3 + 2)


def test_discount_only_candidates_get_non_discount_companion():
    t = seg(causes=("C03",))
    cands, _ = candidates(t, REF, CASES)
    ids = [a.action_id for a in cands]
    assert "A03" in ids and any(not a.is_discount for a in cands)


# --------------------------------------------------------------------------- 근거 대조


def _check(picks, targets, cands=None):
    blocks = {t.target: f"대상 {t.target}\n- A11 발주 주기 조정 | 본사 | 비용 0원 | 기대 효과 월 5,000원~15,000원"
              for t in targets}
    cand_ids = cands or {t.target: {a.action_id for a in candidates(t, REF, CASES)[0]} for t in targets}
    return check_picks(RxBatch(picks=picks, note=""), blocks, cand_ids, {t.target: t for t in targets},
                       {c["id"] for c in CASES}, REF)


def test_action_not_in_list_is_caught():
    ok, problems = _check([RxPick(target="S-1", action_ids=["A99"], reason="이유", case_ids=[], evidence_ids=[], second_evidence_ids=[])],
                          [acc("S-1")])
    assert not ok and any("A99: 액션 목록에 없음" in p for p in problems)


def test_action_outside_candidates_is_caught():
    ok, problems = _check([RxPick(target="S-1", action_ids=["A14"], reason="이유", case_ids=[], evidence_ids=[], second_evidence_ids=[])],
                          [acc("S-1")])
    assert not ok and any("이 대상의 후보가 아님" in p for p in problems)


def test_unknown_evidence_and_case_ids_are_caught():
    ok, problems = _check([RxPick(target="S-1", action_ids=["A11"], reason="이유", case_ids=["K-999"],
                                  evidence_ids=["R:없음"], second_evidence_ids=[])], [acc("S-1")])
    assert not ok
    assert any("사례집에 없는 사례 ID: K-999" in p for p in problems)
    assert any("근거가 아닌 글 ID: R:없음" in p for p in problems)


def test_numbers_not_in_input_are_caught():
    ok, problems = _check([RxPick(target="S-1", action_ids=["A11"], reason="효과 월 99,000원 예상", case_ids=[],
                                  evidence_ids=[], second_evidence_ids=[])], [acc("S-1")])
    assert not ok and any("입력에 없는 수치 '99,000원'" in p for p in problems)
    ok, _ = _check([RxPick(target="S-1", action_ids=["A11"], reason="비용 0원이라 먼저", case_ids=["K-001"],
                           evidence_ids=["R:1"], second_evidence_ids=[])], [acc("S-1")])
    assert "S-1" in ok


def test_discount_only_and_discount_share_per_customer():
    """S10. 할인 단독 처방은 걸리고, 한 고객 처방 안의 할인 액션이 비율 상한(설정값 표 50%)을 넘으면 보류."""
    from axagent.decide.prescribe import discount_rules

    assert discount_rules(REF) == (0.5, True)
    t = seg()
    ok, problems = _check([RxPick(target="개인 고객", action_ids=["A03"], reason="쿠폰", case_ids=[],
                                  evidence_ids=[], second_evidence_ids=[])], [t])
    assert not ok and any("할인 단독 처방" in p for p in problems)
    rx = make_prescriptions(RULE, [Pick(target="개인 고객", action_ids=["A03"])], {"개인 고객": t}, REF, CASES,
                            asm(), TODAY, {})
    assert rx[0].status == BLOCKED and "할인 단독 처방은 쓸 수 없음" in rx[0].notes

    k = acc("K-1", causes=("C15",))                      # A18 소모품 단가 할인(할인) + A17 이벤트 키트
    rx = make_prescriptions(AI, [Pick(target="K-1", action_ids=["A18", "A17"])], {"K-1": k}, REF, CASES, asm(),
                            TODAY, {})
    apply_limits(rx, limits_of(asm()))                   # 둘 중 하나가 할인 = 50%, 통과
    assert [p.status for p in rx] == [SELECTED, SELECTED]
    rx = make_prescriptions(AI, [Pick(target="K-1", action_ids=["A18", "A17"])], {"K-1": k}, REF, CASES, asm(),
                            TODAY, {})
    apply_limits(rx, limits_of(asm()), discount_share=0.0)
    held = [p for p in rx if p.status == OVER_LIMIT]
    assert [p.action_id for p in held] == ["A18"] and "할인 액션이 0%를 넘어" in held[0].notes[0]


def test_discount_left_alone_after_limit_is_held():
    """함께 쓸 할인 아닌 액션이 한도로 보류돼 할인 액션만 남으면 그것도 보류한다."""
    t = seg()
    rx = make_prescriptions(AI, [Pick(target="개인 고객", action_ids=["A03", "A04"])], {"개인 고객": t}, REF, CASES,
                            asm(), TODAY, {})
    rx[1].status = OVER_LIMIT                            # A04가 한도로 보류된 상황
    lim = apply_limits(rx, limits_of(asm()))
    assert rx[0].status == OVER_LIMIT and "할인 단독 처방" in rx[0].notes[0] and lim.sends_used == 0


# --------------------------------------------------------------------------- 실행 한도


def test_limits_pick_by_effect_per_cost_and_skip_hq():
    """한도 안에서 비용 대비 기대 효과가 큰 순서. 본사 실행(A11)은 방문 한도에 세지 않는다."""
    ts = {f"S-{i}": acc(f"S-{i}", causes=("C12",), current=1000.0 * i) for i in range(1, 4)}
    ts["S-9"] = acc("S-9")
    picks = [Pick(target=k, action_ids=["A16"]) for k in ("S-1", "S-2", "S-3")] + [Pick(target="S-9",
                                                                                        action_ids=["A11"])]
    rx = make_prescriptions(AI, picks, ts, REF, CASES, asm(), TODAY, {})
    lim = apply_limits(rx, limits_of(asm(**{"영업 담당 인원": 1, "처방에 쓸 수 있는 방문 비율": 5})))     # 2회
    st = {p.target: p.status for p in rx}
    assert st == {"S-3": SELECTED, "S-2": SELECTED, "S-1": OVER_LIMIT, "S-9": SELECTED}
    assert lim.visits_used == 2


def test_send_limit():
    t = seg(recipients=4000)
    picks = [Pick(target="개인 고객", action_ids=["A03", "A04"])]
    rx = make_prescriptions(AI, picks, {"개인 고객": t}, REF, CASES, asm(), TODAY, {})
    lim = apply_limits(rx, limits_of(asm()))                                    # 5,000건 한도에 4,000명 둘
    assert [p.status for p in rx].count(OVER_LIMIT) == 1 and lim.sends_used == 4000


# --------------------------------------------------------------------------- 비교용 추천


def test_rule_and_random_use_same_format_and_recovery():
    fallen = acc("K-3", causes=("C10",), dropped=True, current=400.0, expected=1000.0)
    r, x = rule_pick(fallen, REF, CASES), random_pick(fallen, REF, "seed")
    assert r.proposed_by == RULE and x.proposed_by == RANDOM
    assert random_pick(fallen, REF, "seed").action_ids == x.action_ids                 # 씨앗이 같으면 같은 추천
    for plan, p in ((RULE, r), (RANDOM, x)):
        rx = make_prescriptions(plan, [p], {"K-3": fallen}, REF, CASES, asm(), TODAY, {})
        assert all(q.numbers.effect_basis.startswith("매출 회복") for q in rx)
        assert set(rx[0].model_dump()) == set(make_prescriptions(AI, [r], {"K-3": fallen}, REF, CASES, asm(),
                                                                 TODAY, {})[0].model_dump())
    assert r.action_ids[0] in {a.action_id for a in REF.actions if a.is_default_template and "C10" in a.cause_codes}


def test_plan_totals_count_one_action_per_target():
    t = acc("S-1", causes=("C12",))
    rx = make_prescriptions(AI, [Pick(target="S-1", action_ids=["A16", "A17"])], {"S-1": t}, REF, CASES, asm(),
                            TODAY, {})
    tot = plan_totals(rx)
    assert tot["selected"] == 2 and tot["effect_mid"] == max(p.numbers.effect_mid for p in rx)


# --------------------------------------------------------------------------- 묶음 실행


def test_run_batch_retries_then_falls_back_to_rule():
    t = acc("S-1")
    calls = []

    def ask(text):
        calls.append(text)
        return RxBatch(picks=[RxPick(target="S-1", action_ids=["A99"], reason="이유", case_ids=[], evidence_ids=[], second_evidence_ids=[])],
                       note=""), {"model_calls": 1}

    r = run_batch(1, [t], ref=REF, cases=CASES, asm=asm(), today=TODAY, type_avg={}, ask=ask)
    assert len(calls) == 2 and r.meta["retried"] and r.picks["S-1"].proposed_by == RULE
    assert "대상 S-1" in calls[0] and "A11 발주 주기 조정" in calls[0] and "사례 3건" in calls[0]
    assert "성공 가능성 60%" in calls[0]


def test_run_batch_budget_stop_keeps_nothing_unfinished():
    from axagent.llm.budget import BudgetExceeded

    def ask(text):
        raise BudgetExceeded("비용 상한 (AX_MAX_COST_USD)")

    r = run_batch(1, [acc("S-1"), acc("S-2")], ref=REF, cases=CASES, asm=asm(), today=TODAY, type_avg={}, ask=ask)
    assert r.picks == {} and r.meta["unfinished"] == ["S-1", "S-2"]


def test_build_targets_reads_decisions_and_metric_levels():
    decisions = [{"target": "K-3", "kind": "거래처", "action": "처방 확정", "cause_codes": ["C10"],
                  "route": "확인된 문제(코드 판단)", "customer_type": "키오스크와 사진관", "sources": ["설문 응답", "주문"]},
                 {"target": "K-4", "kind": "거래처", "action": "다음 설문에서 확인", "cause_codes": ["C11"]},
                 {"target": "개인 고객", "kind": "세그먼트", "action": "바로 처방", "cause_codes": ["C03"]}]
    blind = [{"code": "K-3", "customer_type": "키오스크와 사진관", "metric_change": -0.6, "metric_current": 400,
              "metric_expected": 1000, "metric_table": "devices"}]
    customers = [{"customer_code": f"P-{i}", "customer_type": "개인 고객"} for i in range(3)]
    consent = [{"customer_code": "P-0", "consent": True}, {"customer_code": "P-1", "consent": True},
               {"customer_code": "P-2", "consent": False}]
    orders = [{"customer_code": "P-0", "order_date": "2026-01-15", "quantity": 4},
              {"customer_code": "P-1", "order_date": "2026-02-15", "quantity": 2}]
    ts = build_targets(decisions, blind, metric_drop=0.1, consent=consent, customers=customers, orders=orders)
    assert [t.target for t in ts] == ["K-3", "개인 고객"]
    assert ts[0].dropped and ts[0].expected == 1000 and ts[1].recipients == 2 and ts[1].per_person == 1.5


# --------------------------------------------------------------------------- 파이프라인과 화면


def test_demo_run_shows_prescriptions_with_limit_hold(tmp_path, monkeypatch):
    import importlib.util

    from streamlit.testing.v1 import AppTest

    from axagent.state import Store

    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = mod.seed(tmp_path / "d.sqlite", tmp_path / "demo")
    label, rid, status = next(m for m in made if m[0] == "E")[:3]
    assert (label, status) == ("E", "waiting_approval")     # 처방 실행 승인 ②에서 기다림
    store = Store(tmp_path / "d.sqlite")
    rx = store.get(rid, "prescriptions")
    assert sum(p["status"] == OVER_LIMIT for p in rx) >= 1
    assert {p["plan"] for p in store.get(rid, "rx_rule")} == {RULE} and store.get(rid, "rx_random")
    log = store.get(rid, "rx_log")
    assert log["demo_assumptions"] and log["limits"][AI]["visits_cap"] == 2

    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "d.sqlite"))

    def app():
        from axagent.ui import progress

        progress.render()

    at = AppTest.from_function(app, default_timeout=30)
    at.session_state["run_id"] = rid
    at.run()
    assert not at.exception
    assert any(w.value.startswith("시연용 가정") for w in at.warning)
    assert any("처방 조합" in m.value for m in at.markdown)


def test_target_names_copied_with_header_are_accepted():
    """실제 모델 시험에서 모델이 머리줄 '대상 B-02 (거래처, 기업과 제휴처)'를 그대로 옮겨 모두 걸린 일 때문."""
    from axagent.decide.names import normalize_target

    assert normalize_target("B-02 (거래처, 기업과 제휴처)") == "B-02"
    assert normalize_target("대상 개인 고객 (세그먼트, 개인 고객)") == "개인 고객"
    ok, problems = _check([RxPick(target="S-1 (거래처, 키오스크와 사진관)", action_ids=["A11"], reason="이유",
                                  case_ids=[], evidence_ids=[], second_evidence_ids=[])], [acc("S-1")])
    assert "S-1" in ok and not problems


def test_uncomputable_effect_goes_after_computable_and_says_why():
    """효과를 계산할 수 없는 액션(A02, 인화 주문 자료 없음)은 계산 가능한 액션(A04) 뒤에 선다."""
    t = seg(recipients=3000)
    rx = make_prescriptions(AI, [Pick(target="개인 고객", action_ids=["A02", "A04"])], {"개인 고객": t}, REF, CASES,
                            asm(), TODAY, {})
    by = {p.action_id: p for p in rx}
    assert by["A02"].numbers.effect_mid is None and by["A02"].numbers.cost == by["A04"].numbers.cost
    assert by["A02"].numbers.effect_basis == "기준 수량 없음(인화 주문 자료 없음)"
    apply_limits(rx, limits_of(asm(**{"월 개인 발송 한도": 4000})))           # 둘 중 하나만 들어감
    assert by["A04"].status == SELECTED and by["A02"].status == OVER_LIMIT


# --------------------------------------------------------------------------- 성공 가능성 (M10)


def test_success_probability_and_low_confidence():
    """(성공 수 + 1) ÷ (결과가 적힌 사례 수 + 2). 결과가 적힌 사례가 3건 미만이면 '낮은 확신'. 0건이면 50%."""
    from axagent.decide.prescribe import CaseStats, SuccessRule

    rule = SuccessRule.from_ref(REF)
    assert (rule.prior, rule.strength, rule.low_n) == (0.5, 2, 3)
    assert rule.p(CaseStats()) == 0.5
    assert rule.p(CaseStats(ids=["a", "b", "c", "d"], with_result=3, success=3)) == 0.8
    t = acc("S-1", causes=("C12",))                     # C12/A16 사례 1건(성공)
    rx = make_prescriptions(AI, [Pick(target="S-1", action_ids=["A16"])], {"S-1": t}, REF, CASES, asm(), TODAY, {})
    assert rx[0].numbers.success_p == pytest.approx(2 / 3) and "결과가 적힌 사례 1건(3건 미만)" in rx[0].confidence


def test_ranking_uses_success_probability_within_recovery_target():
    """매출 회복 대상 안에서는 액션끼리 효과가 같아 비용만 보던 순위. 성공 가능성을 넣으면, 더 싼 A17(실패 사례 3건)보다
    성공 사례 3건인 A16이 앞선다. 성공 가능성 없이 보면 A17이 앞섰을 순서."""
    fallen = acc("K-3", causes=("C12",), dropped=True, current=400.0, expected=1000.0)
    cases = [{"id": f"K-1{i}", "cause_codes": ["C12"], "action_ids": ["A16"], "result": "성공"} for i in range(3)] + [
        {"id": f"K-2{i}", "cause_codes": ["C12"], "action_ids": ["A17"], "result": "실패"} for i in range(3)]
    rx = make_prescriptions(AI, [Pick(target="K-3", action_ids=["A17", "A16"])], {"K-3": fallen}, REF, cases, asm(),
                            TODAY, {})
    by = {p.action_id: p for p in rx}
    assert by["A17"].numbers.effect_mid == by["A16"].numbers.effect_mid and by["A17"].numbers.cost < by["A16"].numbers.cost
    assert by["A16"].numbers.success_p == 0.8 and by["A17"].numbers.success_p == 0.2
    assert by["A17"].numbers.effect_mid / by["A17"].numbers.cost > by["A16"].numbers.effect_mid / by["A16"].numbers.cost
    lim = limits_of(asm(**{"영업 담당 인원": 1, "처방에 쓸 수 있는 방문 비율": 2.5}))      # 방문 1회
    apply_limits(rx, lim)
    assert by["A16"].status == SELECTED and by["A17"].status == OVER_LIMIT



# --------------------------------------------------------------------------- 두 번째 액션 (11/20)


def test_second_action_needs_other_evidence():
    """두 번째 액션은 첫 액션이 풀지 못하는 다른 근거가 있을 때만. 그 근거 ID를 따로 적어야 한다."""
    t = acc("S-1", evidence_ids=("R:1", "R:2"))
    two = dict(target="S-1", action_ids=["A11", "A12"], reason="이유", case_ids=[], evidence_ids=["R:1"])
    ok, problems = _check([RxPick(**two, second_evidence_ids=[])], [t])
    assert not ok and any("두 번째 액션의 근거(second_evidence_ids)가 없음" in p for p in problems)
    ok, problems = _check([RxPick(**two, second_evidence_ids=["R:1"])], [t])
    assert not ok and any("첫 액션의 근거와 겹침" in p for p in problems)
    ok, problems = _check([RxPick(**two, second_evidence_ids=["R:9"])], [t])
    assert not ok and any("근거가 아닌 글 ID: R:9" in p for p in problems)
    ok, problems = _check([RxPick(**two, second_evidence_ids=["R:2"])], [t])
    assert ok["S-1"].second_evidence_ids == ["R:2"] and not problems
    rx = make_prescriptions(AI, [ok["S-1"]], {"S-1": t}, REF, CASES, asm(), TODAY, {})
    assert [p.evidence_ids for p in rx] == [["R:1"], ["R:2"]]               # 액션마다 제 근거


def test_single_action_ignores_second_evidence():
    ok, problems = _check([RxPick(target="S-1", action_ids=["A11"], reason="이유", case_ids=[], evidence_ids=["R:1"],
                                  second_evidence_ids=["R:1"])], [acc("S-1")])
    assert ok["S-1"].second_evidence_ids == [] and not problems


# --------------------------------------------------------------------------- 규칙 기반 추천 D5 (11/20)


def test_rule_ranking_follows_d5_case_frequency_then_default_templates():
    """D5: 원인 코드마다 학습 기간 사례집에서 가장 많이 쓰인 액션 순서, 모자라면 기본 템플릿."""
    from axagent.decide.prescribe import rule_ranking

    t = acc("K-5", causes=("C12",))
    cases = [{"id": "a", "cause_codes": ["C12"], "action_ids": ["A17"], "result": "성공"},
             {"id": "b", "cause_codes": ["C12"], "action_ids": ["A17"], "result": "실패"},
             {"id": "c", "cause_codes": ["C12"], "action_ids": ["A15"], "result": "성공"}]
    ids = [a.action_id for a in rule_ranking(t, REF, cases)]
    assert ids[:2] == ["A17", "A15"] and set(ids[2:]) <= {"A14", "A16"}           # 많이 쓰인 순서, 그다음 기본 템플릿
    assert rule_pick(t, REF, cases).action_ids == ["A17"]
    assert [a.action_id for a in rule_ranking(t, REF, [])][0] == "A14"           # 사례가 없으면 기본 템플릿 순서
