import pytest

pytest.importorskip("streamlit")

from streamlit.testing.v1 import AppTest  # noqa: E402

from axagent.ingest.mapping import MappingProposal  # noqa: E402
from axagent.review import roles  # noqa: E402
from axagent.ui import data  # noqa: E402

from test_review import seeded  # noqa: E402,F401  (같은 가상 실행 3개를 쓴다)


@pytest.fixture
def started(monkeypatch):
    """작업자를 띄우는 대신 부른 실행 ID만 모은다."""
    calls = []
    monkeypatch.setattr(data, "start_worker", lambda rid: calls.append(rid) or 0)
    return calls


# --------------------------------------------------------------------------- 승인함 데이터


def test_inbox_items_and_role_filter(seeded):
    store, _, (a, b, c) = seeded
    items = data.inbox_items(store)
    assert [it["run_id"] for it in items] == [a, b, c]
    assert [it["approver"] for it in items] == [roles.DATA, roles.DATA, roles.SALES]
    assert [it["run_id"] for it in data.inbox_items(store, roles.SALES)] == [c]
    assert data.inbox_items(store, roles.LEAD) == []
    assert items[2]["needs_check"] >= 1


def test_decide_approve_and_reject(seeded, started):
    store, _, (a, b, _) = seeded
    assert "승인" in data.decide(store, a, True, by="김담당")
    assert store.get_run(a)["current_step"] == "build" and started == [a]
    with pytest.raises(ValueError, match="반려 사유"):
        data.decide(store, b, False, by="김담당", comment=" ")
    data.decide(store, b, False, by="김담당", comment="고객 유형 열을 다시 봐 주세요")
    assert store.get(b, "feedback:map") == "고객 유형 열을 다시 봐 주세요"     # 다음 LLM 호출에 붙는 자리
    assert store.get_run(b)["current_step"] == "map"
    decided = [x for x in store.approvals(b) if x["status"] == "rejected"][0]
    assert decided["decided_by"] == "김담당"


def test_mapping_edit_is_checked_and_saved(seeded):
    store, _, (a, _, _) = seeded
    m, summaries, issues = data.mapping_state(store, a)
    assert issues == {}
    sid = next(t.source_id for t in m.tables if t.target_table == "responses")
    t = next(t for t in m.tables if t.source_id == sid)
    assign = {x.column: x.target for x in t.columns}
    assign["회차"] = ""                                       # 회차 칸을 빼면 필수 칸이 빠진다
    broken = data.apply_table_edit(m, sid, target_table="responses", assignments=assign,
                                   question_columns=[], constants={})
    found = data.save_mapping(store, a, broken, "김담당")
    assert sid in found and any("round" in e for e in found[sid])
    fixed = data.apply_table_edit(broken, sid, target_table="responses", assignments=assign,
                                  question_columns=[], constants={"round": "1"})
    assert data.save_mapping(store, a, fixed, "김담당") == {}
    saved = store.get(a, "mapping", MappingProposal)
    assert [c.value for c in next(t for t in saved.tables if t.source_id == sid).constants] == ["1"]


def test_human_assigned_column_is_marked(seeded):
    store, _, (a, _, _) = seeded
    m, _, _ = data.mapping_state(store, a)
    t = next(t for t in m.tables if t.target_table == "responses")
    assign = {x.column: x.target for x in t.columns}
    assign["소요시간"] = ""
    new = data.apply_table_edit(m, t.source_id, target_table="responses", assignments=assign,
                                question_columns=[], constants={})
    nt = next(x for x in new.tables if x.source_id == t.source_id)
    assert "소요시간" not in {c.column for c in nt.columns}
    assign["소요시간"] = "duration_sec"
    new = data.apply_table_edit(new, t.source_id, target_table="responses", assignments=assign,
                                question_columns=[], constants={})
    c = next(c for c in next(x for x in new.tables if x.source_id == t.source_id).columns if c.column == "소요시간")
    assert c.reason == "담당자가 지정" and c.confidence == 1.0


def test_save_overrides_validates(seeded):
    store, _, (_, _, c) = seeded
    assert data.save_overrides(store, c, {"1": ["C14"], "2": ["C10", "C11"]}, "김영업") == {"1": "C14",
                                                                                           "2": ["C10", "C11"]}
    with pytest.raises(ValueError):
        data.save_overrides(store, c, {"1": ["C42"]}, "김영업")
    assert store.get(c, "cause_overrides") == {"1": "C14", "2": ["C10", "C11"]}


# --------------------------------------------------------------------------- 진행판 데이터


def test_step_states_usage_and_status(seeded):
    store, _, (a, _, c) = seeded
    run = store.get_run(c)
    states = data.step_states(store, run, data.pipeline_of(run))
    assert [s["상태"] for s in states] == ["완료"] * 7 + ["승인 대기"] + ["대기"] * 15   # 8부 사례 조사, 9부 달라진 점 단계가 더해짐
    assert states[7]["승인"] == roles.SALES and states[0]["단계"] == "0단계 데이터 준비"
    usage = data.usage_by_step(store, c)
    assert [u["task"] for u in usage] == ["cause_coding"] and data.totals(usage)["calls"] == 1
    assert data.totals(data.usage_by_step(store, a)) == {"calls": 0, "cost": 0}
    assert "영업 담당자가 확인하기를 기다리는 중" in data.status_sentence(store, run, data.pipeline_of(run))
    assert data.caps() == {"calls": 150, "cost": 3.0}


def test_start_run_saves_upload_under_data(seeded, started, tmp_path):
    store, _, _ = seeded
    rid = data.start_run(store, [("응답.csv", "고객코드,회차,문항ID,응답\nK-1,1,Q1,3\n".encode())],
                         llm_mapping=False, demo_llm=True)
    cfg = store.get_run(rid)["config"]
    assert cfg["llm_provider"] == "fake-demo" and "/data/uploads/" in cfg["inputs"][0] and started == [rid]


# --------------------------------------------------------------------------- 화면 (브라우저 없이)


def _inbox_app():
    from axagent.ui import inbox

    inbox.render()


def _progress_app():
    from axagent.ui import progress

    progress.render()


def test_inbox_screen_renders_cards_and_approves(seeded, started, monkeypatch):
    store, _, (a, b, c) = seeded
    monkeypatch.setenv("AX_DB_PATH", str(store.db.execute("PRAGMA database_list").fetchone()[2]))
    at = AppTest.from_function(_inbox_app, default_timeout=30)
    at.session_state["user_name"] = "김담당"
    at.run()
    assert not at.exception
    text = " ".join(m.value for m in at.markdown) + " ".join(x.value for x in at.info)
    assert "기다리는 일 3건" in text and "결정은 담당자가 합니다" in text
    assert at.subheader[0].value == "열 매핑 확인"
    assert at.button(key=f"approve:{store.pending_approval(a)['id']}").disabled      # 확인 표시 전에는 못 누름
    aid = store.pending_approval(a)["id"]
    at.checkbox(key=f"confirm:{aid}").check().run()
    at.button(key=f"approve:{aid}").click().run()
    assert not at.exception
    assert started == [a] and store.get_run(a)["current_step"] == "build"
    assert [x for x in store.approvals(a) if x["status"] == "approved"][0]["decided_by"] == "김담당"


def test_inbox_screen_reject_needs_reason(seeded, started, monkeypatch):
    store, _, (a, b, c) = seeded
    monkeypatch.setenv("AX_DB_PATH", str(store.db.execute("PRAGMA database_list").fetchone()[2]))
    at = AppTest.from_function(_inbox_app, default_timeout=30)
    at.session_state["user_role"] = roles.SALES
    at.run()
    assert at.subheader[0].value == "원인 코딩 일부 확인"
    aid = store.pending_approval(c)["id"]
    assert at.button(key=f"reject:{aid}").disabled
    at.text_area(key=f"reason:{aid}").input("C10과 C11 구분을 다시").run()
    at.button(key=f"reject:{aid}").click().run()
    assert store.get(c, "feedback:cause_coding") == "C10과 C11 구분을 다시" and started == [c]


def test_progress_screen_renders(seeded, monkeypatch):
    store, _, _ = seeded
    monkeypatch.setenv("AX_DB_PATH", str(store.db.execute("PRAGMA database_list").fetchone()[2]))
    at = AppTest.from_function(_progress_app, default_timeout=30)
    at.run()
    assert not at.exception
    assert at.title[0].value == "회차 진행판"
    assert any("확인하기를 기다리는 중" in m.value for m in at.markdown)


# --------------------------------------------------------------------------- 사람이 쓴 시간 (11/21)


def test_card_time_is_recorded_from_first_open_and_capped(seeded, started):
    import time as _time

    store, _, (a, b, c) = seeded
    it = next(x for x in data.inbox_items(store) if x["run_id"] == a)
    t0 = _time.time()
    store.open_card(it["approval_id"], a, it["step"], it["approver"], at=t0 - 50 * 60)   # 50분 전에 열어 둠
    store.open_card(it["approval_id"], a, it["step"], it["approver"], at=t0 - 5)         # 다시 열어도 처음 연 때가 남음
    data.decide(store, a, True, by="김담당")
    w = store.work_times(a)
    assert len(w) == 1 and w[0]["decision"] == "승인" and w[0]["decided_by"] == "김담당" and w[0]["role"] == roles.DATA
    assert w[0]["seconds"] == pytest.approx(30 * 60)                                     # 30분에서 자름
    it2 = next(x for x in data.inbox_items(store) if x["run_id"] == b)
    store.open_card(it2["approval_id"], b, it2["step"], it2["approver"], at=_time.time() - 90)
    data.decide(store, b, False, by="김담당", comment="기간을 다시 보세요")
    assert store.work_times(b)[0]["decision"] == "반려" and 85 <= store.work_times(b)[0]["seconds"] <= 120
    assert store.work_times(c) == []                                                     # 열지 않은 카드는 기록 없음


def test_inbox_records_the_first_open(seeded, started, monkeypatch):
    store, _, (a, b, c) = seeded
    monkeypatch.setenv("AX_DB_PATH", str(store.db.execute("PRAGMA database_list").fetchone()[2]))
    at = AppTest.from_function(_inbox_app, default_timeout=30)
    at.run()
    assert not at.exception
    opened = [w for r in (a, b, c) for w in store.work_times(r)]
    assert len(opened) == 1 and opened[0]["decided_at"] is None and opened[0]["opened_at"] > 0
