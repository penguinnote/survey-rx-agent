import json

import pytest

from axagent.ingest.mapping import (
    MappingProposal,
    build_tables,
    check_mapping,
    infer_type,
    normalize_customer_type,
    parse_datetime,
    rule_propose,
    summarize_table,
)
from axagent.ingest.masking import Pseudonymizer
from axagent.ingest.readers import Table
from axagent.llm import LLM, FakeProvider
from axagent.pipelines import survey
from axagent.state import Runner, Store

STD_FIELDS = ("customer_code", "customer_type", "round", "question_id", "answer", "responded_at")


def _std(rows):
    return [{k: r[k] for k in STD_FIELDS} for r in rows]


def _map_and_build(tables: dict[str, Table]):
    pseudo = Pseudonymizer()
    summaries = [summarize_table(sid, sid.split("#")[0], t, pseudo) for sid, t in tables.items()]
    m = rule_propose(summaries)
    assert check_mapping(m, summaries) == {}
    out, rep = build_tables(m, tables, pseudo)
    return m, out, rep, pseudo


# --------------------------------------------------------------------------- 체크리스트 테스트


def test_two_samples_with_different_column_names_give_same_table():
    a = Table("csv", ["고객코드", "회차", "문항ID", "응답내용", "응답일시", "고객유형"],
              [["K-001", "1", "Q1", "공급이 늦어요", "2026-01-05 10:00", "개인 고객"],
               ["K-002", "1", "Q1", "만족", "2026.01.06", "개인 고객"]])
    b = Table("sheet:Sheet1", ["Customer ID", "Round", "Question", "Answer", "Submitted At", "Segment"],
              [["K-001", "1", "Q1", "공급이 늦어요", "2026/1/5 10:00", "개인"],
               ["K-002", "1", "Q1", "만족", "20260106", "B2C"]])
    _, out_a, _, _ = _map_and_build({"a.csv#csv": a})
    _, out_b, _, _ = _map_and_build({"b.xlsx#sheet:Sheet1": b})
    assert _std(out_a["responses"]) == _std(out_b["responses"])
    assert out_a["responses"][0]["responded_at"] == "2026-01-05T10:00:00"


def _write_inputs(tmp_path):
    (tmp_path / "응답.csv").write_text(
        "고객코드,고객유형,회차,문항ID,응답내용,담당자,연락처,이메일\n"
        "K-001,개인,1,Q1,김민수님 전화 010-1234-5678 주세요,홍길동,010-9999-8888,hong@example.com\n"
        "K-002,개인,1,Q1,주민번호 900101-1234567 적음,이영희,02-123-4567,lee@example.com\n",
        encoding="utf-8")
    (tmp_path / "주문.csv").write_text(
        "고객번호,주문일자,품목,수량\nK-001,2026-01-03,필름,3\nK-002,2026-01-04,인화,10\n", encoding="utf-8")
    return [str(tmp_path / "응답.csv"), str(tmp_path / "주문.csv")]


def _runner(tmp_path, fake=None):
    fake = fake or FakeProvider()
    store = Store(tmp_path / "d.sqlite")
    return Runner(store, LLM(fake, cache=False), {"survey": survey.build_pipeline()}), store, fake


def test_pipeline_waits_for_mapping_approval(tmp_path):
    runner, store, _ = _runner(tmp_path)
    rid = runner.start("survey", {"inputs": _write_inputs(tmp_path), "raw_dir": str(tmp_path / "raw")})
    run = runner.run(rid)
    assert run["status"] == "waiting_approval" and run["current_step"] == "map"
    assert store.get(rid, "table:responses") is None
    # 다시 run을 불러도 승인 전에는 넘어가지 않는다
    assert runner.run(rid)["current_step"] == "map"
    assert store.get(rid, "table:responses") is None
    run = runner.approve(rid)
    assert run["status"] == "waiting_approval" and run["current_step"] == "profile"
    assert len(store.get(rid, "table:responses")) == 2
    assert len(store.get(rid, "table:orders")) == 2


def test_llm_summary_has_no_pii(tmp_path):
    runner, store, fake = _runner(tmp_path)
    rid = runner.start("survey", {"inputs": _write_inputs(tmp_path), "raw_dir": str(tmp_path / "raw")})
    runner.run(rid)
    prompts = [c["user"] + c["system"] for c in fake.calls]
    assert prompts, "LLM 매핑 제안 호출이 있어야 함"
    for secret in ("010-1234-5678", "010-9999-8888", "02-123-4567", "hong@example.com", "lee@example.com",
                   "900101-1234567", "홍길동", "이영희", "김민수"):
        assert all(secret not in p for p in prompts), secret
    # 승인 화면 요약에도 남지 않는다
    assert "010-9999-8888" not in store.pending_approval(rid)["summary"]


# --------------------------------------------------------------------------- 가로형, 상호, 타입


def test_wide_survey_becomes_long_and_business_name_is_pseudonymized():
    t = Table("csv", ["거래처명", "차수", "공급 만족도", "재구매 의향", "고객구분"],
              [["행복사진관", "2", "4", "5", "사진관"],
               ["스마일포토", "2", "3", "", "키오스크"]])
    m, out, rep, pseudo = _map_and_build({"wide.csv#csv": t})
    tm = m.tables[0]
    assert tm.target_table == "responses"
    assert tm.question_columns == ["공급 만족도", "재구매 의향"]
    rows = out["responses"]
    assert [(r["customer_code"], r["question_id"], r["answer"]) for r in rows] == [
        ("ACC-0001", "공급 만족도", "4"), ("ACC-0001", "재구매 의향", "5"), ("ACC-0002", "공급 만족도", "3")]
    assert {r["customer_type"] for r in rows} == {"키오스크와 사진관"}
    assert "행복사진관" not in json.dumps(out, ensure_ascii=False)
    assert pseudo.restore("ACC-0001") == "행복사진관"


def test_name_and_address_columns_are_never_mapped():
    t = Table("csv", ["고객코드", "고객명", "주소", "주문일", "수량"],
              [["K-1", "홍길동", "서울시", "2026-01-01", "2"]])
    m, out, _, _ = _map_and_build({"o.csv#csv": t})
    assert {a.column for a in m.tables[0].columns} == {"고객코드", "주문일", "수량"}
    assert "홍길동" not in json.dumps(out, ensure_ascii=False)


def test_bad_values_are_counted_and_rows_missing_required_are_dropped():
    t = Table("csv", ["고객번호", "주문일자", "수량"],
              [["K-1", "2026-01-01", "3"], ["K-2", "어제", "1"], ["", "2026-01-02", "1"], ["K-3", "2026-01-03", "많이"]])
    _, out, rep, _ = _map_and_build({"o.csv#csv": t})
    assert [r["customer_code"] for r in out["orders"]] == ["K-1"]
    assert rep.dropped["o.csv#csv"] == 3
    assert rep.bad_values == {"o.csv#csv:order_date": 1, "o.csv#csv:quantity": 1}


def test_missing_required_field_is_reported():
    t = Table("csv", ["고객코드", "문항ID", "응답"], [["K-1", "Q1", "좋아요"]])
    pseudo = Pseudonymizer()
    s = [summarize_table("r.csv#csv", "r.csv", t, pseudo)]
    issues = check_mapping(rule_propose(s), s)
    assert any("round" in e for e in issues["r.csv#csv"])


def test_value_parsers():
    assert parse_datetime("2026년 1월 5일").isoformat() == "2026-01-05T00:00:00"
    assert parse_datetime("2026-03").day == 1
    assert parse_datetime("") is None
    with pytest.raises(ValueError):
        parse_datetime("어제")
    assert normalize_customer_type("개인") == "개인 고객"
    assert normalize_customer_type("제휴처") == "기업과 제휴처"
    assert normalize_customer_type("키오스크와 사진관") == "키오스크와 사진관"
    with pytest.raises(ValueError):
        normalize_customer_type("기타")
    assert infer_type(["2026-01-01", "2026-02-01"]) == "날짜"
    assert infer_type(["3", "4.5", "1,000"]) == "숫자"
    assert infer_type(["K-001", "K-002", "K-003"]) == "코드"


# --------------------------------------------------------------------------- LLM 제안, 반려, 수정


def test_llm_proposal_is_used_when_valid(tmp_path):
    def respond(system, user, schema):
        return {"tables": [
            {"source_id": "응답.csv#csv", "target_table": "responses", "question_columns": [], "note": "",
             "columns": [{"column": c, "target": f, "confidence": 0.9, "reason": "LLM"} for c, f in
                         [("고객코드", "customer_code"), ("회차", "round"), ("문항ID", "question_id"),
                          ("응답내용", "answer")]],
             "constants": [{"target": "customer_type", "value": "개인 고객"}]},
            {"source_id": "주문.csv#csv", "target_table": None, "columns": [], "question_columns": [],
             "constants": [], "note": "쓰지 않음"},
        ]}

    runner, store, _ = _runner(tmp_path, FakeProvider(responders={MappingProposal: respond}))
    rid = runner.start("survey", {"inputs": _write_inputs(tmp_path), "raw_dir": str(tmp_path / "raw")})
    runner.run(rid)
    m = store.get(rid, "mapping", MappingProposal)
    assert m.tables[0].constants[0].value == "개인 고객"
    assert m.tables[1].target_table is None
    runner.approve(rid)
    assert {r["customer_type"] for r in store.get(rid, "table:responses")} == {"개인 고객"}
    assert store.get(rid, "table:orders") == []


def test_invalid_llm_proposal_falls_back_to_rule(tmp_path):
    def respond(system, user, schema):
        return {"tables": [
            {"source_id": "응답.csv#csv", "target_table": "responses", "question_columns": [], "constants": [],
             "note": "", "columns": [{"column": "담당자", "target": "customer_code", "confidence": 0.9, "reason": "x"},
                                     {"column": "없는 열", "target": "answer", "confidence": 0.9, "reason": "x"}]},
        ]}

    runner, store, _ = _runner(tmp_path, FakeProvider(responders={MappingProposal: respond}))
    rid = runner.start("survey", {"inputs": _write_inputs(tmp_path), "raw_dir": str(tmp_path / "raw")})
    runner.run(rid)
    m = store.get(rid, "mapping", MappingProposal)
    assert ("고객코드", "customer_code") in {(a.column, a.target) for a in m.tables[0].columns}
    notes = " ".join(store.get(rid, "mapping_notes"))
    assert "규칙 제안" in notes and "주문.csv#csv" in notes


def test_reject_feedback_reaches_llm_and_edited_mapping_is_used(tmp_path):
    runner, store, fake = _runner(tmp_path)
    rid = runner.start("survey", {"inputs": _write_inputs(tmp_path), "raw_dir": str(tmp_path / "raw")})
    runner.run(rid)
    runner.reject(rid, "회차는 3으로")
    assert "회차는 3으로" in fake.calls[-1]["user"]

    # 사람이 매핑을 고쳐 넣고 승인 (CLI put과 같은 경로)
    m = store.get(rid, "mapping", MappingProposal)
    m.tables[0].columns = [a for a in m.tables[0].columns if a.target != "round"]
    m = MappingProposal.model_validate({**m.model_dump(), "tables": [
        {**m.tables[0].model_dump(), "constants": [{"target": "round", "value": "3"}]}, *m.model_dump()["tables"][1:]]})
    store.put(rid, "mapping", m, step="cli")
    runner.approve(rid)
    assert {r["round"] for r in store.get(rid, "table:responses")} == {"3"}


def test_broken_edited_mapping_stops_build(tmp_path):
    runner, store, _ = _runner(tmp_path)
    rid = runner.start("survey", {"inputs": _write_inputs(tmp_path), "raw_dir": str(tmp_path / "raw"),
                                  "llm_mapping": False})
    runner.run(rid)
    m = store.get(rid, "mapping", MappingProposal)
    m.tables[0].columns = [a for a in m.tables[0].columns if a.target != "round"]
    store.put(rid, "mapping", m, step="cli")
    run = runner.approve(rid)
    assert run["status"] == "failed" and "round" in run["error"]
    assert store.get(rid, "table:responses") is None


def test_cli_put_validates_mapping(tmp_path, monkeypatch):
    from axagent import cli

    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "c.sqlite"))
    monkeypatch.setenv("AX_LLM_PROVIDER", "fake")
    bad = tmp_path / "bad.json"
    bad.write_text('{"tables": [{"source_id": "x"}]}', encoding="utf-8")
    with pytest.raises(Exception):
        cli.main(["put", "run-x", "mapping", str(bad)])


# --------------------------------------------------------------------------- M3에서 더한 것


def test_anonymous_survey_maps_to_responses_without_customer_code():
    t = Table("csv", ["응답번호", "회차", "문항", "응답", "고객유형"], [["1", "1", "Q1", "좋아요", "개인"]])
    m, out, _, _ = _map_and_build({"anon.csv#csv": t})
    assert m.tables[0].target_table == "responses"
    r = out["responses"][0]
    assert r["customer_code"] is None and r["respondent_id"] == "1"


def test_device_link_table_is_recognized():
    t = Table("csv", ["기기ID", "거래처코드"], [["D-1", "K-1"], ["D-2", "K-2"]])
    m, out, _, _ = _map_and_build({"link.csv#csv": t})
    assert m.tables[0].target_table == "device_links"
    assert out["device_links"][0]["customer_code"] == "K-1"


def test_customer_type_is_required_unless_master_has_it():
    resp = Table("csv", ["고객코드", "회차", "문항ID", "응답"], [["K-1", "1", "Q1", "좋아요"]])
    master = Table("csv", ["고객코드", "고객유형", "지역", "규모"], [["K-1", "개인", "서울", "소"]])
    pseudo = Pseudonymizer()
    s = [summarize_table("r.csv#csv", "r.csv", resp, pseudo)]
    assert any("고객 유형" in e for e in check_mapping(rule_propose(s), s)["r.csv#csv"])
    s.append(summarize_table("m.csv#csv", "m.csv", master, pseudo))
    m = rule_propose(s)
    assert m.tables[1].target_table == "customers"
    assert check_mapping(m, s) == {}


# --------------------------------------------------------------------------- M4 상호를 고객 코드로


def _link_tables():
    survey = Table("csv", ["거래처명", "차수", "공급 만족도", "재구매 의향", "고객구분"], [
        ["(주)행복사진관", "1", "4", "5", "사진관"],
        ["스마일 포토", "1", "3", "2", "키오스크"],
        ["하늘스튜디오", "1", "5", "4", "사진관"],
        ["해피포토 강남점", "1", "2", "2", "사진관"],
        ["중복상호", "1", "3", "3", "사진관"],
    ])
    master = Table("csv", ["고객코드", "상호", "고객유형"], [
        ["S-101", "행복사진관", "사진관"],
        ["S-102", "주식회사 스마일포토", "키오스크"],
        ["S-104", "해피포토", "사진관"],          # 비슷하지만 다른 이름은 잇지 않음
        ["S-105", "중복상호", "사진관"],
        ["S-106", "중복 상호", "사진관"],          # 정리하면 같은 상호에 코드가 둘 → 잇지 않음
    ])
    return {"survey.csv#csv": survey, "master.csv#csv": master}


def test_business_names_link_to_customer_codes():
    from axagent.ingest.mapping import business_index, business_link_counts, build_vocabulary, describe_business_link

    tables = _link_tables()
    pseudo = Pseudonymizer()
    summaries = [summarize_table(sid, sid.split("#")[0], t, pseudo) for sid, t in tables.items()]
    m = rule_propose(summaries)
    assert [t.target_table for t in m.tables] == ["responses", "customers"]
    idx = business_index(m, tables)
    assert idx.ambiguous == {"중복상호"}
    counts = business_link_counts(m, tables, idx)
    assert counts == {"total": 5, "linked": 2, "pseudonymized": 3, "ambiguous": 1}
    assert "5개 중 2개" in describe_business_link(counts)

    out, rep = build_tables(m, tables, pseudo, idx)
    codes = {r["customer_code"] for r in out["responses"]}
    assert {"S-101", "S-102"} <= codes
    assert not codes & {"S-104", "S-105", "S-106"}
    assert sum(c.startswith("ACC-") for c in codes) == 3
    assert rep.business_link["linked"] == 2

    vocab = build_vocabulary(tables, pseudo, idx)
    assert vocab.businesses["(주)행복사진관"] == "S-101" and vocab.businesses["주식회사 스마일포토"] == "S-102"
    assert vocab.businesses["해피포토 강남점"].startswith("ACC-")


def test_link_counts_shown_on_approval_screens(tmp_path):
    (tmp_path / "설문.csv").write_text(
        "거래처명,차수,공급 만족도,재구매 의향,고객구분,발송일시\n"
        "(주)행복사진관,1,4,5,사진관,2026-01-02\n하늘스튜디오,1,5,4,사진관,2026-01-02\n", encoding="utf-8")
    (tmp_path / "고객.csv").write_text("고객코드,상호,고객유형\nS-101,행복사진관,사진관\n", encoding="utf-8")
    runner, store, _ = _runner(tmp_path)
    rid = runner.start("survey", {"inputs": [str(tmp_path / "설문.csv"), str(tmp_path / "고객.csv")],
                                  "raw_dir": str(tmp_path / "raw"), "llm_mapping": False})
    runner.run(rid)
    assert "상호 2개 중 1개를 고객 기본 정보의 고객 코드로 이음, 1개는 가명 ID로 둠" in store.pending_approval(rid)["summary"]
    runner.approve(rid)
    summary = store.pending_approval(rid)["summary"]
    assert "상호 2개 중 1개" in summary and "남은 단계 예상" in summary
    assert store.get(rid, "vocabulary")["businesses"]["(주)행복사진관"] == "S-101"


def test_rehearsal_synonyms_35():
    """35부 리허설: 키오스크 월별 출력의 '출력장수', 따로 받은 보기 코드표의 '설문명·질문번호·질문·형식·보기·연결 원인'을 규칙만으로 짝짓는다."""
    dev = Table("xlsx", ["기기번호", "설치처", "집계월", "출력장수"], [["DV-1", "KS-1", "2025년 1월", "300"]])
    bank = Table("csv", ["설문명", "질문번호", "질문", "형식", "보기", "연결 원인"], [["고객설문", "Q6", "불편한 점", "단일선택", "1. 비싸서", "C03"]])
    pseudo = Pseudonymizer()
    s = [summarize_table("d.xlsx#sheet:출력", "d.xlsx", dev, pseudo), summarize_table("b.csv#csv", "b.csv", bank, pseudo)]
    m = rule_propose(s)
    got = {t.source_id: (t.target_table, {a.column: a.target for a in t.columns}) for t in m.tables}
    assert got["d.xlsx#sheet:출력"][1].get("출력장수") == "prints"
    assert got["b.csv#csv"][0] == "question_bank"
    assert got["b.csv#csv"][1] == {"설문명": "survey", "질문번호": "question_id", "질문": "text", "형식": "qtype", "보기": "option",
                                   "연결 원인": "cause_codes"}
