import pytest

from axagent.ingest.responses import (
    BOX_QR,
    EMPTY,
    FAST,
    KIOSK_QR,
    LINK,
    SIGNAL_FORMAL,
    SIGNAL_SILENT,
    STRAIGHT,
    VISIT,
    QualityRules,
    ResponseBook,
    describe_book,
    normalize_channel,
    normalize_region,
    prepare_responses,
    question_types,
)
from axagent.refdata import load_refdata


def resp(code, rnd, q, a, **kw):
    return {"customer_code": code, "customer_type": kw.pop("ctype", "개인 고객"), "round": rnd, "question_id": q,
            "answer": a, "_source": "s", "_row": kw.pop("row", 1), **kw}


def survey(code, rnd, answers, **kw):
    """한 사람의 한 회차 제출. answers는 {문항: 답}."""
    row = kw.pop("row", hash(code) % 1000)
    return [resp(code, rnd, q, a, row=row, **kw) for q, a in answers.items()]


SCALES = {f"Q{i}": str(v) for i, v in enumerate([4, 3, 5, 2, 4, 3], start=1)}
SAME = {f"Q{i}": "3" for i in range(1, 7)}       # 가운데 값만 반복 → 같은 답 반복으로 거름
TOP = {f"Q{i}": "5" for i in range(1, 7)}        # 모두 가장 높은 값 → 높은 점수 일관 응답으로 표시만


# --------------------------------------------------------------------------- 같은 형식


@pytest.mark.parametrize("raw,want", [
    ("키오스크 QR", KIOSK_QR), ("kiosk", KIOSK_QR), ("필름박스QR", BOX_QR), ("박스", BOX_QR),
    ("문자 링크", LINK), ("URL", LINK), ("카카오 알림톡", LINK), ("영업 방문(태블릿)", VISIT),
    ("대화형 설문", "대화형"), ("챗봇", "대화형"), ("QR", None), ("", None),
])
def test_normalize_channel(raw, want):
    assert normalize_channel(raw) == want


@pytest.mark.parametrize("raw,want", [
    ("서울특별시 강남구 테헤란로 1 2층", "서울 강남구"),
    ("경기도 성남시 분당구 정자동", "경기 성남시 분당구"),
    ("부산 해운대구", "부산 해운대구"),
    ("강남구", "강남구"),
    ("제주특별자치도 제주시", "제주 제주시"),
    ("강남역점", None),
    ("", None),
])
def test_normalize_region(raw, want):
    assert normalize_region(raw) == want


def test_region_rules_by_channel():
    devices = [{"device_id": "D-1", "location": "부산광역시 해운대구 센텀로 1", "period": "2026-01-01"},
               {"device_id": "D-1", "location": "서울특별시 마포구 양화로 1", "period": "2026-02-01"}]
    customers = [{"customer_code": "P-3", "customer_type": "개인", "region": "대전 유성구"}]
    rows = (survey("P-1", "1", {"Q1": "4", "Q2": "좋아요"}, channel="키오스크 QR", device_id="D-1", region="경기 수원시")
            + survey("P-2", "1", {"Q1": "3", "거주 시군구": "인천 연수구"}, channel="필름 박스 QR")
            + survey("P-3", "1", {"Q1": "2"}, channel="링크", customer_type=None))
    for r in rows:
        if r["customer_code"] == "P-3":
            r["customer_type"] = None
    res = prepare_responses(rows, devices=devices, customers=customers)
    by = {r["customer_code"]: r for r in res.rounds[0].rows}
    assert (by["P-1"]["region"], by["P-1"]["region_source"]) == ("서울 마포구", "기기 위치")   # 가장 최근 위치
    assert (by["P-2"]["region"], by["P-2"]["region_source"]) == ("인천 연수구", "시군구 문항")
    assert (by["P-3"]["region"], by["P-3"]["region_source"]) == ("대전 유성구", "고객 정보")
    assert by["P-3"]["customer_type"] == "개인 고객"          # 고객 기본 정보에서 채움
    assert by["P-1"]["channel"] == KIOSK_QR and by["P-1"]["channel_raw"] == "키오스크 QR"
    assert by["P-1"]["question_version"] == "기본"
    assert any("지역을 정한 출처" in n for n in res.notes)


def test_kiosk_without_device_falls_back_and_is_reported():
    rows = survey("P-1", "1", {"Q1": "4"}, channel="키오스크QR", region="광주 북구")
    res = prepare_responses(rows)
    r = res.rounds[0].rows[0]
    assert (r["region"], r["region_source"]) == ("광주 북구", "응답")
    rows = survey("P-2", "1", {"Q1": "4"}, channel="키오스크QR")
    assert any("키오스크 QR 지역을 정하지 못함" in n for n in prepare_responses(rows).notes)


def test_unknown_channel_kept_and_reported():
    res = prepare_responses(survey("P-1", "1", {"Q1": "4"}, channel="QR"))
    assert res.rounds[0].rows[0]["channel"] == "QR"
    assert any("채널 값을 읽지 못함: QR" in n for n in res.notes)


def test_visit_channel_stays_separate():
    rows = survey("S-1", "1", SCALES, channel="방문", ctype="키오스크와 사진관") + survey("S-2", "1", SCALES, channel="링크")
    stats = prepare_responses(rows).rounds[0].stats
    assert stats["channels"] == {VISIT: 6, LINK: 6}


# --------------------------------------------------------------------------- 품질 필터


def test_question_types():
    rows = (survey("A", "1", {"Q1": "4", "Q2": "예", "Q3": "인화지가 늦게 와서 불편해요"})
            + survey("B", "1", {"Q1": "2", "Q2": "아니오", "Q3": "기계가 자주 멈춰요 수리 늦음"}))
    t = question_types(rows)
    assert t[("1", "Q1")] == "척도" and t[("1", "Q2")] == "객관식" and t[("1", "Q3")] == "주관식"


def test_flagged_responses_leave_analysis_but_stay_as_signals():
    """품질 필터에 걸린 응답이 분석 집계에서 빠지고 신호로는 남는다."""
    rows = (survey("P-1", "1", SCALES, row=1)
            + survey("P-2", "1", SAME, row=2)                                  # 같은 답 반복
            + survey("P-3", "1", SCALES, row=3, duration_sec=5)                # 6문항 예상 48초 → 5초는 너무 빠름
            + survey("P-4", "1", SCALES, row=4, duration_sec=60))
    empty = [{"customer_code": "P-5", "customer_type": "개인 고객", "round": "1", "_source": "s", "_row": 5}]
    rd = prepare_responses(rows, empty_rows=empty, rules=QualityRules.from_ref(load_refdata())).rounds[0]

    # 분석 집계: 통과한 행만 본다
    q1 = [float(r["answer"]) for r in rd.rows if r["question_id"] == "Q1"]
    assert sorted({r["customer_code"] for r in rd.rows}) == ["P-1", "P-4"]
    assert sum(q1) / len(q1) == 4.0                       # P-2의 3이 섞이면 3.67이 된다

    # 신호로는 남는다
    flags = {f["customer_code"]: f for f in rd.flags}
    assert flags["P-2"]["reasons"] == [STRAIGHT] and flags["P-2"]["signal"] == SIGNAL_FORMAL
    assert flags["P-3"]["reasons"] == [FAST] and flags["P-3"]["expected_sec"] == 48
    assert flags["P-5"]["reasons"] == [EMPTY] and flags["P-5"]["signal"] == SIGNAL_SILENT
    assert {r["customer_code"] for r in rd.flagged_rows} == {"P-2", "P-3"}
    assert rd.stats["submissions"] == 5 and rd.stats["passed"] == 2
    assert rd.stats["reasons"] == {STRAIGHT: 1, FAST: 1, EMPTY: 1}


def test_straight_lining_needs_enough_scale_questions():
    rows = survey("P-1", "1", {"Q1": "5", "Q2": "5", "Q3": "5"})
    assert prepare_responses(rows).rounds[0].flags == []


def test_blank_placeholder_answers_count_as_empty():
    rows = survey("P-1", "1", {"Q1": "-", "Q2": " . "})
    rd = prepare_responses(rows).rounds[0]
    assert rd.rows == [] and rd.flags[0]["reasons"] == [EMPTY]


def test_duplicate_answers_keep_the_last():
    rows = [resp("P-1", "1", "Q1", "2", responded_at="2026-01-05T10:00:00", row=1),
            resp("P-1", "1", "Q1", "4", responded_at="2026-01-05T10:05:00", row=2),
            resp("P-1", "1", "Q2", "3", responded_at="2026-01-05T10:00:00", row=3)]
    res = prepare_responses(rows)
    assert [(r["question_id"], r["answer"]) for r in res.rounds[0].rows] == [("Q1", "4"), ("Q2", "3")]
    # 답이 다르면(숫자만 달라도) 합치지 않고 '값이 다른 재제출'로 따로 센다. 분석은 가장 늦은 답(11/21 다)
    assert res.rounds[0].stats["duplicates"] == 0 and res.rounds[0].stats["conflicts"] == 1
    assert any("다른 답을 낸 행 1개" in n for n in res.notes)


def test_no_duration_column_skips_speed_check():
    res = prepare_responses(survey("P-1", "1", SCALES))
    assert any("너무 빠름' 검사를 하지 않음" in n for n in res.notes)
    assert "검사 안 함" in describe_book(_book(res))


def test_quality_thresholds_come_from_table(tmp_path):
    rules = QualityRules.from_ref(load_refdata())
    assert (rules.sec_choice, rules.sec_scale, rules.sec_text) == (10, 8, 30)
    assert rules.speed_ratio == pytest.approx(1 / 3) and rules.straight_min == 5
    # 표 값을 바꾸면 코드가 따라간다
    import shutil

    from axagent.refdata import DEFAULT_ASSETS_DIR

    assets = tmp_path / "assets"
    shutil.copytree(DEFAULT_ASSETS_DIR, assets)
    p = assets / "thresholds.csv"
    text = p.read_text(encoding="utf-8-sig")
    text = text.replace("같은 답 반복 최소 문항 수,5,", "같은 답 반복 최소 문항 수,3,")
    text = text.replace("너무 빠른 응답 비율,1/3,", "너무 빠른 응답 비율,1/2,")
    p.write_text(text, encoding="utf-8")
    rules = QualityRules.from_ref(load_refdata(assets))
    assert rules.straight_min == 3 and rules.speed_ratio == 0.5
    rows = survey("P-1", "1", {"Q1": "3", "Q2": "3", "Q3": "3"}, row=1) + survey("P-2", "1", {"Q1": "5", "Q2": "4", "Q3": "5"}, row=2)
    rd = prepare_responses(rows, rules=rules).rounds[0]
    assert [(f["customer_code"], f["reasons"]) for f in rd.flags] == [("P-1", [STRAIGHT])]


# --------------------------------------------------------------------------- 회차별 누적 (S15)


def _book(res):
    b = ResponseBook()
    for rd in res.rounds:
        b.add(rd)
    return b


def test_two_rounds_are_stored_separately():
    """두 회차를 넣으면 회차별로 구분되어 쌓인다. (S15)"""
    rows = (survey("P-1", "1", SCALES, sent_at="2026-01-02") + survey("P-2", "1", SAME, sent_at="2026-01-02")
            + survey("P-1", "2", SCALES, sent_at="2026-03-02") + survey("P-2", "2", SCALES, sent_at="2026-03-02"))
    book = _book(prepare_responses(rows))
    assert book.order == ["1", "2"]
    assert {r["round"] for r in book.rounds["1"].rows} == {"1"}
    assert {r["round"] for r in book.rounds["2"].rows} == {"2"}
    assert book.rounds["1"].stats["flagged"] == 1 and book.rounds["2"].stats["flagged"] == 0
    assert len(book.rows(["2"])) == 12 and len(book.rows()) == 18
    art = book.artifacts()
    assert set(art) == {"responses:round:1", "responses:round:2", "response_book"}
    again = ResponseBook.load(art.get)
    assert again.order == ["1", "2"] and len(again.rows()) == 18


def test_adding_a_round_again_replaces_only_that_round():
    book = _book(prepare_responses(survey("P-1", "1", SCALES) + survey("P-1", "2", SCALES)))
    newer = prepare_responses(survey("P-1", "2", {"Q1": "1"}) + survey("P-2", "2", {"Q1": "2"})).rounds[0]
    assert book.add(newer) is True
    assert len(book.rounds["1"].rows) == 6
    assert [r["answer"] for r in book.rounds["2"].rows] == ["1", "2"]


def test_round_order_uses_dates_then_names():
    rows = survey("P-1", "가을", {"Q1": "3"}, sent_at="2026-09-01") + survey("P-1", "봄", {"Q1": "3"}, sent_at="2026-04-01")
    assert _book(prepare_responses(rows)).order == ["봄", "가을"]
    rows = survey("P-1", "10", {"Q1": "3"}) + survey("P-1", "9", {"Q1": "3"})
    assert _book(prepare_responses(rows)).order == ["9", "10"]


# --------------------------------------------------------------------------- 파이프라인


def _pipeline(tmp_path, csv, config=None):
    from axagent.llm import LLM, FakeProvider
    from axagent.pipelines import survey as sv
    from axagent.state import Runner, Store

    (tmp_path / "응답.csv").write_text(csv, encoding="utf-8")
    store = Store(tmp_path / "d.sqlite")
    runner = Runner(store, LLM(FakeProvider(), cache=False), {"survey": sv.build_pipeline()})
    rid = runner.start("survey", {"inputs": [str(tmp_path / "응답.csv")], "raw_dir": str(tmp_path / "raw"),
                                  "llm_mapping": False, **(config or {})})
    runner.run(rid)
    runner.approve(rid)       # 매핑
    runner.approve(rid)       # 데이터 모드와 기간
    return runner, store, rid


WIDE = ("고객코드,고객유형,회차,채널,발송일시,소요시간,Q1,Q2,Q3,Q4,Q5,Q6,기타 의견\n"
        "P-1,개인,1,문자 링크,2026-01-02,90,4,3,5,2,4,3,필름 파는 데를 모르겠어요\n"
        "P-2,개인,1,문자 링크,2026-01-02,80,3,3,3,3,3,3,좋아요 계속 쓸게요\n"
        "P-3,개인,1,문자 링크,2026-01-02,,,,,,,,\n"
        "P-1,개인,2,필름 박스 QR,2026-03-02,70,3,3,4,2,4,3,필름이 너무 비싸요\n"
        "P-2,개인,2,문자 링크,2026-03-02,10,4,3,4,2,4,3,인화 맡기기가 귀찮아요\n")


def test_pipeline_builds_response_book_and_clean_train(tmp_path):
    runner, store, rid = _pipeline(tmp_path, WIDE)
    keys = set(store.artifact_keys(rid))
    assert {"response_book", "responses:round:1", "responses:round:2", "train:responses_clean",
            "eval:responses_clean", "response_flags"} <= keys
    book = store.get(rid, "response_book")
    assert book["rounds"] == ["1", "2"]
    train = store.get(rid, "train:responses_clean")
    assert {r["round"] for r in train} == {"1"}
    assert {r["customer_code"] for r in train} == {"P-1"}       # P-2 같은 답 반복, P-3 빈 응답
    flags = {(f["customer_code"], f["round"]): f["reasons"] for f in store.get(rid, "response_flags")}
    assert flags[("P-2", "1")] == [STRAIGHT] and flags[("P-3", "1")] == [EMPTY]
    assert flags[("P-2", "2")] == [FAST]                        # 7문항 예상 78초의 1/3 미만
    assert {r["channel"] for r in store.get(rid, "eval:responses_clean")} == {BOX_QR}
    assert "| 1 | 학습 | 3 | 1 |" in store.get(rid, "response_summary")


def test_history_run_accumulates_rounds(tmp_path):
    lines = WIDE.split("\n")
    runner, store, rid1 = _pipeline(tmp_path, "\n".join(lines[:4]) + "\n")
    assert store.get(rid1, "response_book")["rounds"] == ["1"]
    # 둘째 실행: 2회차 자료만 받아도 이전 실행의 1회차 위에 쌓인다
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "응답.csv").write_text(lines[0] + "\n" + "\n".join(lines[4:6]) + "\n", encoding="utf-8")
    rid2 = runner.start("survey", {"inputs": [str(tmp_path / "b" / "응답.csv")], "raw_dir": str(tmp_path / "b" / "raw"),
                                   "llm_mapping": False, "history_run": rid1})
    runner.run(rid2)
    runner.approve(rid2)
    runner.approve(rid2)
    assert store.get(rid2, "response_book")["rounds"] == ["1", "2"]
    assert store.get(rid2, "responses:round:1") == store.get(rid1, "responses:round:1")


def test_long_form_blank_answers_become_empty_submission(tmp_path):
    csv = "고객코드,고객유형,회차,문항ID,응답\nP-1,개인,1,Q1,4\nP-2,개인,1,Q1,\nP-2,개인,1,Q2,\n"
    runner, store, rid = _pipeline(tmp_path, csv)
    assert len(store.get(rid, "empty_responses")) == 2
    assert "empty_responses" not in store.get(rid, "build_report")
    flags = store.get(rid, "response_flags")
    assert [(f["customer_code"], f["reasons"]) for f in flags] == [("P-2", [EMPTY])]



# --------------------------------------------------------------------------- 높은 점수 일관 응답 (M7에서 더함)


def test_top_score_straight_answers_are_marked_not_filtered():
    rows = survey("P-1", "1", SCALES, row=1) + survey("P-2", "1", TOP, row=2) + survey("P-3", "1", SAME, row=3)
    rd = prepare_responses(rows).rounds[0]
    assert {r["customer_code"] for r in rd.rows} == {"P-1", "P-2"}         # 만족 고객은 분석에 남는다
    assert [f["customer_code"] for f in rd.flags] == ["P-3"]
    assert [(m["customer_code"], m["kind"], m["value"]) for m in rd.marks] == [("P-2", "높은 점수 일관 응답", 5.0)]
    assert rd.stats["consistent_high"] == 1


def test_straight_at_unobserved_top_is_not_high():
    # 모두가 3만 준 문항들이라도 다른 척도 문항에서 5가 나왔다면 3은 가장 높은 값이 아니다
    rows = survey("P-1", "1", SAME, row=1) + survey("P-2", "1", {**SAME, "Q7": "5"}, row=2)
    rd = prepare_responses(rows).rounds[0]
    assert [f["customer_code"] for f in rd.flags] == ["P-1"] and rd.marks == []
