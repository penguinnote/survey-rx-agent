"""성과판 보강 (11/21): 사람 확인 일치율, AI 안전장치 작동 기록, 사업 효과의 실제 모델 기준 참고값."""

from __future__ import annotations

import importlib.util
import sqlite3
import time

import pytest

from axagent.state import Store


def _run(store: Store) -> str:
    return store.create_run("survey", {"demo": True})


def _approve_on_screen(store: Store, rid: str, step: str, status: str = "approved") -> int:
    aid = store.request_approval(rid, step, f"{step} 승인", approver="데이터 담당자")
    store.open_card(aid, rid, step, "데이터 담당자", at=time.time() - 30)
    store.decide_approval(aid, status, None, "김담당")
    store.close_card(aid, "승인" if status == "approved" else "반려", "김담당", 1800)
    return aid


def _mapping(cols: dict[str, str]) -> dict:
    return {"tables": [{"source_id": "응답.csv#csv", "target_table": "responses", "question_columns": [], "constants": [],
                        "note": "", "columns": [{"column": c, "target": t, "confidence": 0.9, "reason": "규칙"}
                                                 for c, t in cols.items()]}]}


# --------------------------------------------------------------------------- 사람 확인 일치율


def test_agreement_counts_only_screen_decisions_and_marks_small_samples(tmp_path):
    from axagent.review import agreement as ag

    store = Store(tmp_path / "a.sqlite")
    rid = _run(store)
    store.put(rid, "mapping", _mapping({f"c{i}": f"f{i}" for i in range(12)}), step="map")
    store.put(rid, "mapping", _mapping({**{f"c{i}": f"f{i}" for i in range(12)}, "c3": "다른 칸"}), step="ui:김담당")
    store.put(rid, "cause_review", {"sample": 12, "changed_in_sample": 2}, step="cause_finalize")
    store.put(rid, "knowledge_items", [{"id": f"k{i}", "status": "포함"} for i in range(5)], step="knowledge")
    store.put(rid, "knowledge_overrides", {"k1": "제외", "k2": "포함"}, step="ui:김담당")     # k2는 그대로라 유지로 셈
    store.put(rid, "questionnaire", [{"qid": "Q1", "fixed": True}, {"qid": "N1"}, {"qid": "N2"}, {"qid": "N3"}], step="q")
    store.put(rid, "questionnaire_edits", [{"qid": "N2"}], step="ui:김담당")
    store.put(rid, "action_decisions", {"u1": {"decision": "반려"}, "u2": {"decision": "승인"}}, step="ui:김담당")
    store.put(rid, "review_log", {"status": {"통과": 3, "반려 후 수정해 통과": 2, "확인 필요": 1}}, step="review")
    for step in ("map", "cause_coding", "knowledge", "questionnaire", "actionplan"):
        _approve_on_screen(store, rid, step)
    _approve_on_screen(store, rid, "profile", "rejected")
    auto = _run(store)                                       # 화면 없이 자동 승인(시연 DB를 만들 때처럼)
    aid = store.request_approval(auto, "map", "매핑", approver="데이터 담당자")
    store.decide_approval(aid, "approved", None, "demo_seed")
    store.put(auto, "mapping", _mapping({"x": "y"}), step="map")
    a = ag.agreement(store, [rid, auto])
    s = {x["step"]: x for x in a["stages"]}
    assert (s["map"]["m"], s["map"]["n"], s["map"]["small"]) == (11, 12, False)
    assert s["map"]["text"] == "92% (12건 중 11건)"
    assert (s["cause_coding"]["m"], s["cause_coding"]["n"]) == (10, 12)
    assert (s["knowledge"]["m"], s["knowledge"]["n"]) == (4, 5) and s["knowledge"]["text"].endswith("표본 적음")
    assert (s["questionnaire"]["m"], s["questionnaire"]["n"]) == (2, 3)
    assert a["review_rejected"] == 3 and a["flipped_cards"] == 1 and a["flipped_units"] == 1 and a["flipped"] == 2
    assert a["runs"] == [rid] and a["skipped"] == [auto]


def test_agreement_empty_when_everything_was_auto_approved(tmp_path):
    from axagent.review import agreement as ag

    store = Store(tmp_path / "b.sqlite")
    rid = _run(store)
    aid = store.request_approval(rid, "map", "매핑")
    store.decide_approval(aid, "approved", None, "demo_seed")
    a = ag.agreement(store, [rid])
    assert a["runs"] == [] and a["skipped"] == [rid]
    assert all(x["n"] == 0 and x["text"] == "집계할 건 없음" for x in a["stages"])


# --------------------------------------------------------------------------- AI 안전장치 작동 기록


def test_safeguards_count_every_item_with_masked_examples(tmp_path):
    from axagent.review import safeguards as sg

    store = Store(tmp_path / "c.sqlite")
    rid = _run(store)
    store.put(rid, "column_summaries", [{"source_id": "고객.csv#csv", "file": "고객.csv", "source": "csv", "n_rows": 10,
                                         "columns": [{"column": "대표자", "inferred_type": "범주", "blank_ratio": 0.5,
                                                      "unique_count": 5, "examples": ["[이름]"], "sensitive": "name"}]}])
    store.put(rid, "table:responses", [{"answer": "연락은 [전화번호]로 주세요. [이름] 사장입니다"}, {"answer": "좋아요"}])
    store.put(rid, "orchestrator_decisions", [{"target": "K-01", "status": "바뀜", "changes": ["근거가 하나라 처방 확정을 막음"]},
                                              {"target": "K-02", "status": "통과"}])
    store.put(rid, "cause_codes_draft", [{"item_id": "R1", "text": "필름이 비싸요", "codes": [
        {"code": "C03", "quote": "", "quote_ok": False}]}])
    store.put(rid, "cause_run", {"quotes_dropped": 3})
    store.put(rid, "card_log", {"rewritten": ["K-01"], "fallback_batches": 1})
    store.put(rid, "review_log", {"status": {"반려 후 수정해 통과": 1, "확인 필요": 1}})
    store.put(rid, "mapping_notes", ["규칙 대체로 낸 결과: LLM 제안 실패로 규칙 제안만 씀: 장애"])
    store.put(rid, "orchestrator_log", {"mode": "AI", "fallback_batches": 2, "batches": [{"batch": 1, "fallback": "장애"}]})
    store.db.execute("CREATE TABLE llm_blocked (id INTEGER PRIMARY KEY, run_id TEXT, task TEXT, model TEXT, reason TEXT, "
                     "created_at REAL)")
    store.db.execute("INSERT INTO llm_blocked (run_id, task, model, reason, created_at) VALUES (?,?,?,?,?)",
                     (rid, "review", "gpt-5", "상한 $3.00을 넘어 부르지 않습니다 (AX_MAX_COST_USD)", time.time()))
    items = {x["key"]: x for x in sg.safeguards(store, rid)}
    assert [x[1] for x in sg.ITEMS] == [items[k]["label"] for k, _ in sg.ITEMS]
    assert items["mask"]["n"] == 7 and items["mask"]["by"] == {"이름": 6, "전화번호": 1}       # 열 5칸 + 글 속 이름 1, 전화 1
    assert "[전화번호]" in items["mask"]["example"] and not any(ch.isdigit() for ch in items["mask"]["example"])
    assert items["rule"]["n"] == 1 and "K-01" in items["rule"]["example"]
    assert items["quote"]["n"] == 3 and "C03" in items["quote"]["example"]
    assert items["style"]["n"] == 1 and items["review"]["n"] == 2
    assert items["budget"]["n"] == 1 and "AX_MAX_COST_USD" in items["budget"]["example"]
    assert items["fallback"]["n"] == 4 and items["fallback"]["by"]["열 매핑"] == 1        # 매핑 1 + 오케스트레이터 2 + 카드 1


def test_safeguards_show_zero_and_note_missing_records(tmp_path):
    from axagent.review import safeguards as sg

    store = Store(tmp_path / "d.sqlite")
    items = sg.safeguards(store, _run(store))
    assert len(items) == 7 and all(x["n"] == 0 for x in items)
    assert "11/21" in {x["key"]: x for x in items}["budget"]["note"]


# --------------------------------------------------------------------------- 실제 모델 기준 참고값


def _calls_db(path, rows):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE llm_calls (id INTEGER PRIMARY KEY, run_id TEXT, task TEXT, provider TEXT, model TEXT, "
                "schema_name TEXT, cached INTEGER, ok INTEGER, input_tokens INTEGER, output_tokens INTEGER, latency_ms INTEGER, "
                "error TEXT, created_at REAL)")
    con.executemany("INSERT INTO llm_calls (run_id, task, provider, model, schema_name, cached, ok, latency_ms, created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()


def test_real_reference_uses_latest_real_record_per_step(tmp_path):
    from axagent.config import Settings
    from axagent.llm import reference as rf

    old, new, fake = tmp_path / "old.sqlite", tmp_path / "new.sqlite", tmp_path / "fake.sqlite"
    _calls_db(old, [("x", "review", "openai", "gpt-5", "S", 0, 1, 60000, 100.0)])
    _calls_db(new, [("x", "card", "openai", "gpt-5-mini", "S", 0, 1, 8000, 200.0),
                    ("x", "card", "openai", "gpt-5-mini", "S", 0, 1, 12000, 200.0)])
    _calls_db(fake, [("x", "review", "fake-demo", "fake-demo", "S", 0, 1, 1, 999.0)])      # 가상 모델은 빼고 셈
    rec = rf.latest_record([old, new, fake])
    assert rec["by_task_model"][("card", "gpt-5-mini")]["s"] == pytest.approx(10.0)
    assert rec["by_task_model"][("review", "gpt-5")]["path"].endswith("old.sqlite")
    s = Settings()
    s.provider, s.model = "openai", None
    s.__post_init__()
    s.max_concurrency = 2
    est = rf.estimate({"card": 2, "review": 3, "actionplan": 2}, s, rec, fx=1400.0)
    # 같은 단계 안의 호출은 동시 처리 수로 묶어 센다(11/21 3부 E): 카드 2번 ÷ 동시 2 = 1차례, 검토 3번 ÷ 2 = 2차례,
    # 안내문은 차례로(동시 1). 안내문 기록이 없어 gpt-5 모델 기록(검토 60초)을 쓴다
    assert est["calls"] == 7 and est["seconds"] == pytest.approx(1 * 10 + 2 * 60 + 2 * 60)
    card = next(x for x in est["lines"] if x["step"] == "card")
    assert card["model"] == "gpt-5-mini" and card["input_tokens"] == 2 * 2300
    assert est["cost_krw"] == pytest.approx(est["cost_usd"] * 1400)
    text = rf.about(est, tmp_path)
    assert "new.sqlite" in text and "old.sqlite" in text and "환율 1,400원" in text and "$1.25" in text
    assert "동시 2개 기준" in text and "동시 1개 기준" in text
    none = rf.estimate({"card": 1}, s, None)
    assert none["seconds"] is None and rf.NO_RECORD in rf.about(none)


def test_reference_reads_fixed_record_file_not_data_folder(tmp_path, monkeypatch):
    """참고값은 정해 둔 기록 파일만 읽는다. data 아래에 새 시험 DB가 생겨도 값이 바뀌지 않는다(11/21 3부 E)."""
    import json

    from axagent.llm import reference as rf

    rec = rf.load_record()
    assert rec and rec["file"].endswith("real_reference.json") and ("card", "gpt-5-mini") in rec["by_task_model"]
    p = tmp_path / "ref.json"
    p.write_text(json.dumps({"by_task_model": [{"task": "card", "model": "gpt-5-mini", "s": 3.0, "n": 1, "path": "x", "at": 0}],
                             "by_model": [], "all": {"s": 3.0, "n": 1, "path": "x", "at": 0}}), encoding="utf-8")
    monkeypatch.setenv("AX_REF_RECORD", str(p))
    assert rf.load_record()["by_task_model"][("card", "gpt-5-mini")]["s"] == 3.0


# --------------------------------------------------------------------------- 화면 (시연 DB)


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("board_cards")
    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = {m[0]: m[1] for m in mod.seed(tmp / "d.sqlite", tmp / "demo")}
    return tmp, made


def test_board_shows_agreement_and_safeguard_cards(seeded, monkeypatch):
    from streamlit.testing.v1 import AppTest

    tmp, made = seeded
    monkeypatch.setenv("AX_DB_PATH", str(tmp / "d.sqlite"))

    def page():
        from axagent.ui import board

        board.render()

    at = AppTest.from_function(page, default_timeout=60)
    at.session_state["run_id"] = made["J"]
    at.run()
    assert not at.exception
    subs = " ".join(s.value for s in at.subheader)
    assert "사람 확인 일치율" in subs and "AI 안전장치 작동 기록" in subs
    caps = " ".join(c.value for c in at.caption)
    assert "화면 없이 자동으로 승인된 실행" in caps and "집계할 건 없음" in caps
    labels = [m.label for m in at.metric]
    for label in ("개인정보 가리기", "검토 반려", "규칙 대체로 처리한 묶음", "호출 전 비용 검사로 막힌 호출"):
        assert label in labels
    assert sum(1 for e in at.expander if e.label.startswith("예시 · ")) == 7


def test_impact_work_row_shows_real_model_reference_for_demo_runs(seeded, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from axagent.ui import data

    tmp, made = seeded
    monkeypatch.setenv("AX_DB_PATH", str(tmp / "d.sqlite"))
    est = data.real_reference(Store(tmp / "d.sqlite"), made["J"])
    assert est and est["calls"] > 0 and est["cost_usd"] > 0 and "환율" in est["about"]

    def page():
        from axagent.ui import impact_page

        impact_page.render()

    at = AppTest.from_function(page, default_timeout=60)
    at.session_state["run_id"] = made["J"]
    at.run()
    assert not at.exception
    caps = [c.value for c in at.caption]
    assert any(c.startswith("실제 모델 기준") and "$" in c and "원)" in c for c in caps)
    assert any(c.startswith("실제 모델 기준 ") for c in caps)
