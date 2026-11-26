import shutil
from datetime import date

import pytest

from axagent.ingest.profile import (
    EVAL_HOLDOUT,
    EVAL_TIME_SPLIT,
    SEASONAL_PEER,
    SEASONAL_YOY,
    SURVEY_ONLY,
    UNLINKED,
    WITH_DEVICES,
    WITH_ORDERS,
    build_profiles,
    describe_profiles,
    months_between,
    order_rounds,
)
from axagent.refdata import DEFAULT_ASSETS_DIR, K, load_refdata

IND, PAR, KIO = "개인 고객", "기업과 제휴처", "키오스크와 사진관"


def resp(code, ctype, rnd="1", sent=None, responded=None, row=1, rid=None):
    return {"customer_code": code, "respondent_id": rid, "customer_type": ctype, "round": rnd,
            "question_id": "Q1", "answer": "3", "sent_at": sent, "responded_at": responded,
            "_source": "s.csv#csv", "_row": row}


def order(code, d, q=1):
    return {"customer_code": code, "order_date": d, "item": "필름", "quantity": q, "amount": None}


def device(dev, d, prints=100, code=None):
    return {"device_id": dev, "customer_code": code, "location": None, "period": d, "prints": prints}


def run(tables, threshold=0.7, **kw):
    return build_profiles(tables, link_threshold=threshold, holdout_share=0.2, **kw)


def by_type(res):
    return {p.customer_type: p for p in res.profiles}


# --------------------------------------------------------------------------- 시나리오


def test_s06_survey_only():
    res = run({"responses": [resp("P-1", IND), resp("B-1", PAR), resp("K-1", KIO)]})
    for p in res.profiles:
        assert p.mode == SURVEY_ONLY
        assert p.metric is None and p.link_rate is None and p.customer_level_customers == []
        assert p.seasonal_method is None and p.data_months is None


def test_s07_anonymous_survey_is_unlinked():
    responses = [resp(None, IND, row=i) for i in range(1, 11)]
    orders = [order("P-1", "2026-01-05"), order("P-2", "2026-01-06")]
    p = by_type(run({"responses": responses, "orders": orders}))[IND]
    assert p.mode == UNLINKED
    assert p.respondents == 10 and p.linked == 0 and p.link_rate == 0
    assert p.customer_level_customers == []
    assert any("익명" in w for w in p.warnings)


@pytest.mark.parametrize("n_linked,mode", [(69, UNLINKED), (70, WITH_ORDERS)])
def test_link_rate_boundary_69_70(n_linked, mode):
    responses = [resp(f"P-{i:03d}", IND) for i in range(100)]
    orders = [order(f"P-{i:03d}", "2026-01-10") for i in range(n_linked)]
    p = by_type(run({"responses": responses, "orders": orders}))[IND]
    assert p.mode == mode
    assert p.link_rate == pytest.approx(n_linked / 100)
    if mode == WITH_ORDERS:
        # 연결 안 된 고객은 고객 단위 분석에서 빠지고 집계로만 쓴다
        assert len(p.customer_level_customers) == 70 and "P-099" not in p.customer_level_customers
    else:
        assert p.customer_level_customers == []


def test_modes_are_decided_per_customer_type():
    responses = ([resp(f"P-{i}", IND) for i in range(10)] + [resp(f"B-{i}", PAR) for i in range(10)]
                 + [resp(f"K-{i}", KIO) for i in range(4)])
    orders = [order(f"P-{i}", "2026-01-10") for i in range(8)] + [order(f"B-{i}", "2026-01-10") for i in range(5)]
    devices = [device(f"D-{i}", "2026-01-01", code=f"K-{i}") for i in range(3)]
    res = by_type(run({"responses": responses, "orders": orders, "devices": devices}))
    assert res[IND].mode == WITH_ORDERS and res[IND].metric == "주문"
    assert res[PAR].mode == UNLINKED
    assert res[KIO].mode == WITH_DEVICES and res[KIO].metric == "출력량" and res[KIO].profit_formula
    assert res[KIO].link_rate == pytest.approx(0.75)


def test_devices_without_orders():
    """주문 없이 기기 기록만 있으면 키오스크와 사진관은 기기 기록까지, 개인 고객과 제휴처는 설문만."""
    responses = [resp("P-1", IND), resp("B-1", PAR), resp("K-1", KIO)]
    res = by_type(run({"responses": responses, "devices": [device("D-1", "2026-01-01", code="K-1")]}))
    assert res[KIO].mode == WITH_DEVICES
    assert res[IND].mode == SURVEY_ONLY and res[PAR].mode == SURVEY_ONLY


def test_devices_need_a_link_to_accounts():
    responses = [resp("K-1", KIO), resp("K-2", KIO)]
    devices = [device("D-1", "2026-01-01"), device("D-2", "2026-01-01")]
    p = by_type(run({"responses": responses, "devices": devices}))[KIO]
    assert p.mode == UNLINKED and any("잇는 정보" in w for w in p.warnings)
    links = [{"device_id": "D-1", "customer_code": "K-1"}, {"device_id": "D-2", "customer_code": "K-2"}]
    p = by_type(run({"responses": responses, "devices": devices, "device_links": links}))[KIO]
    assert p.mode == WITH_DEVICES and p.linked_customers == ["K-1", "K-2"]


def test_kiosk_without_devices_uses_orders():
    p = by_type(run({"responses": [resp("K-1", KIO)], "orders": [order("K-1", "2026-01-02")]}))[KIO]
    assert p.mode == WITH_ORDERS and p.metric == "주문" and not p.profit_formula


def test_profit_formula_warns_when_print_margin_missing():
    tables = {"responses": [resp("K-1", KIO)], "devices": [device("D-1", "2026-01-01", code="K-1")]}
    assert any("출력 1매당 마진" in w for w in by_type(run(tables))[KIO].warnings)
    assert by_type(run(tables, print_margin=200))[KIO].warnings == []


def test_customer_type_from_customer_master():
    responses = [dict(resp("K-1", None)), dict(resp("X-9", None))]
    customers = [{"customer_code": "K-1", "customer_type": "사진관", "region": None, "size": None}]
    res = run({"responses": responses, "customers": customers})
    assert [p.customer_type for p in res.profiles] == [KIO]
    assert any("1명" in w for w in res.warnings)


# --------------------------------------------------------------------------- 기간


def two_rounds():
    return [
        resp("P-1", IND, "1", sent="2026-01-02T09:00:00"), resp("P-2", IND, "1", sent="2026-01-02T09:00:00"),
        resp("P-1", IND, "2", sent="2026-03-01T09:00:00"), resp("P-2", IND, "2", responded="2026-03-04T10:00:00"),
    ]


def test_train_and_eval_do_not_mix():
    orders = [order("P-1", "2026-02-28"), order("P-1", "2026-03-01"), order("P-2", "2026-03-20"), order("P-2", "2026-01-15")]
    memos = [{"customer_code": "P-1", "memo_date": "2026-03-02", "content": "x"},
             {"customer_code": "P-1", "memo_date": "2026-02-02", "content": "y"},
             {"customer_code": "P-2", "memo_date": None, "content": "z"}]
    res = run({"responses": two_rounds(), "orders": orders, "sales_memos": memos})
    s = res.split
    assert s.evaluation_method == EVAL_TIME_SPLIT
    assert s.train_rounds == ["1"] and s.eval_rounds == ["2"]
    assert s.eval_start == date(2026, 3, 1) and s.eval_start_source == "발송 시각"
    assert {r["round"] for r in res.train["responses"]} == {"1"}
    assert {r["round"] for r in res.eval["responses"]} == {"2"}
    # 평가 회차 시작일 이후의 주문은 학습 쪽에 없다
    assert all(r["order_date"] < "2026-03-01" for r in res.train["orders"])
    assert sorted(r["order_date"] for r in res.eval["orders"]) == ["2026-03-01", "2026-03-20"]
    assert [m["content"] for m in res.eval["sales_memos"]] == ["x"]
    assert any("날짜가 없는 1건" in w for w in res.warnings)
    p = by_type(res)[IND]
    assert p.train_rounds == ["1"] and p.eval_rounds == ["2"] and p.eval_start == date(2026, 3, 1)


def test_monthly_records_in_boundary_month_go_to_eval():
    responses = two_rounds()
    devices = [device("D-1", "2026-02-01", code="P-1"), device("D-1", "2026-03-01", code="P-1")]
    res = run({"responses": responses, "devices": devices}, eval_start="2026-03-15")
    assert res.split.eval_start_source == "설정값"
    assert [d["period"] for d in res.train["devices"]] == ["2026-02-01"]
    assert [d["period"] for d in res.eval["devices"]] == ["2026-03-01"]
    assert res.split.monthly_tables == ["devices"]


def test_one_round_is_holdout_and_all_training():
    orders = [order("P-1", "2026-01-10")]
    res = run({"responses": [resp("P-1", IND)], "orders": orders})
    assert res.split.evaluation_method == EVAL_HOLDOUT and res.split.holdout_share == 0.2
    assert res.split.eval_start is None and res.eval["responses"] == [] and res.eval["orders"] == []
    assert len(res.train["orders"]) == 1
    assert by_type(res)[IND].evaluation_method == EVAL_HOLDOUT


def test_eval_start_required_when_rounds_have_no_dates():
    responses = [resp("P-1", IND, "1"), resp("P-1", IND, "2")]
    with pytest.raises(ValueError, match="eval_start"):
        run({"responses": responses})
    assert run({"responses": responses}, eval_start="2026-05-01").split.eval_start == date(2026, 5, 1)


def test_round_order():
    assert order_rounds([resp("a", IND, r) for r in ("10차", "2차", "1차")]) == ["1차", "2차", "10차"]
    # 날짜가 모두 있으면 날짜순
    rows = [resp("a", IND, "B", sent="2026-01-01"), resp("a", IND, "A", sent="2026-02-01")]
    assert order_rounds(rows) == ["B", "A"]


@pytest.mark.parametrize("end,months,method", [("2026-12-31", 12, SEASONAL_PEER), ("2027-01-03", 13, SEASONAL_YOY)])
def test_seasonal_method_12_13_month_boundary(end, months, method):
    orders = [order("P-1", "2026-01-05"), order("P-1", end)]
    p = by_type(run({"responses": [resp("P-1", IND)], "orders": orders}))[IND]
    assert p.data_months == months and p.seasonal_method == method


def test_months_between():
    assert months_between(date(2026, 1, 31), date(2026, 1, 1)) == 1
    assert months_between(date(2025, 11, 1), date(2026, 2, 1)) == 4


# --------------------------------------------------------------------------- 설정값 표


def test_changing_link_threshold_in_thresholds_csv_changes_mode(tmp_path):
    """M0에서 넘어온 항목."""
    d = tmp_path / "assets"
    shutil.copytree(DEFAULT_ASSETS_DIR, d)
    responses = [resp(f"P-{i}", IND) for i in range(20)]
    orders = [order(f"P-{i}", "2026-01-10") for i in range(13)]      # 65%
    tables = {"responses": responses, "orders": orders}

    th = load_refdata(d).th.ratio(K.LINK_RATE)
    assert by_type(run(tables, threshold=th))[IND].mode == UNLINKED
    p = d / "thresholds.csv"
    p.write_text(p.read_text(encoding="utf-8").replace("연결률 기준,70,", "연결률 기준,60,"), encoding="utf-8")
    th = load_refdata(d).th.ratio(K.LINK_RATE)
    assert by_type(run(tables, threshold=th))[IND].mode == WITH_ORDERS


def test_approval_table_has_all_columns():
    res = run({"responses": two_rounds(), "orders": [order("P-1", "2026-01-10"), order("P-2", "2026-01-11")]})
    text = describe_profiles(res)
    for col in ("유형", "모드", "매출 지표", "연결률", "학습 회차", "평가 회차", "데이터 기간", "계절 보정 방식", "평가 방식"):
        assert col in text
    assert "| 개인 고객 | 설문과 주문 | 주문 | 100% (2/2) | 1 | 2 | 1개월 | 같은 시기 같은 유형 평균 대비 | 시간 분할 |" in text
    assert "2026-03-01부터 평가 기간" in text
    assert "응답이 없는 고객 유형: 기업과 제휴처, 키오스크와 사진관" in text


# --------------------------------------------------------------------------- 파이프라인


def test_pipeline_waits_at_profile_with_table_and_saves_split(tmp_path):
    from axagent.llm import LLM, FakeProvider
    from axagent.pipelines import survey
    from axagent.state import Runner, Store

    (tmp_path / "응답.csv").write_text(
        "고객코드,고객유형,회차,문항ID,응답,발송일시\n"
        "P-1,개인,1,Q1,3,2026-01-02\nP-2,개인,1,Q1,4,2026-01-02\n"
        "P-1,개인,2,Q1,2,2026-03-01\nP-2,개인,2,Q1,5,2026-03-01\n", encoding="utf-8")
    (tmp_path / "주문.csv").write_text(
        "고객번호,주문일자,수량\nP-1,2026-01-10,3\nP-2,2026-02-10,1\nP-1,2026-03-05,2\n", encoding="utf-8")
    store = Store(tmp_path / "d.sqlite")
    runner = Runner(store, LLM(FakeProvider(), cache=False), {"survey": survey.build_pipeline()})
    rid = runner.start("survey", {"inputs": [str(tmp_path / "응답.csv"), str(tmp_path / "주문.csv")],
                                  "raw_dir": str(tmp_path / "raw"), "llm_mapping": False})
    runner.run(rid)
    run = runner.approve(rid)                      # 매핑 승인
    assert run["status"] == "waiting_approval" and run["current_step"] == "profile"
    summary = store.pending_approval(rid)["summary"]
    assert "| 개인 고객 | 설문과 주문 |" in summary
    assert [r["order_date"] for r in store.get(rid, "train:orders")] == ["2026-01-10", "2026-02-10"]
    assert [r["order_date"] for r in store.get(rid, "eval:orders")] == ["2026-03-05"]
    assert store.get(rid, "data_profiles")[0]["mode"] == WITH_ORDERS
    run = runner.approve(rid)
    assert run["status"] == "waiting_approval" and run["current_step"] == "questionnaire"
