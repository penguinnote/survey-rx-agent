"""갱신 에이전트와 기획안 연결 (11/23 31부 B·C). 시연 씨앗(가상 모델)으로 갱신 실행과 기획 연결 실행을 돌리고, 코드 검사를 가짜 에이전트로 잠근다."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from axagent.state import Runner, Store
from axagent.track import news as nw
from axagent.track import update as up

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def seed(tmp_path_factory):
    d = tmp_path_factory.mktemp("upd")
    spec = importlib.util.spec_from_file_location("demo_seed", ROOT / "scripts" / "demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = {m[0]: m[1] for m in mod.seed(d / "d.sqlite", d / "demo")}
    return {"db": d / "d.sqlite", "made": made, "dir": d}


def _runner(db):
    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider
    from axagent.pipelines import registry

    return Runner(Store(db), LLM(demo_provider(), db_path=db, cache=False), registry())


def test_news_reader_synonyms_and_bad_rows(tmp_path):
    f = tmp_path / "news.csv"
    f.write_text("거래처코드,일자,구분,소식,작성자\nB-01,2026-11-20,해지예정,다음 달 해지,영업\nB-02,2026/11/20,방문,재고 부족,영업\n"
                 "B-03,2026-11-21,모르는종류,무엇,영업\n,2026-11-21,방문,내용,영업\n", encoding="utf-8")
    rows, problems = nw.read_file(f)
    assert [r["kind"] for r in rows] == ["해지 예고"]
    assert len(problems) == 3 and any("날짜" in p for p in problems) and any("종류" in p for p in problems)
    bad = tmp_path / "bad.csv"
    bad.write_bytes(b"\xff\xfe\x00broken")
    assert nw.read_file(bad)[1]                                  # 깨진 파일은 문제로(멈추지 않음)


def _enqueue_demo(st, base, codes):
    up.enqueue(st, base, news=[
        {"customer_code": codes[0], "date": "2026-11-20", "kind": "해지 예고", "content": "다음 달부터 거래를 끊겠다고 함", "author": "영업", "source": "화면"},
        {"customer_code": codes[1], "date": "2026-11-21", "kind": "계약 해지", "content": "계약을 해지함", "author": "영업", "source": "화면"},
        {"customer_code": codes[2], "date": "2026-11-21", "kind": "경쟁사 접촉", "content": "경쟁사가 단가 제안을 했다고 함", "author": "영업", "source": "화면"},
        {"customer_code": "B-99", "date": "2026-11-22", "kind": "계약 체결", "content": "새 제휴 계약 체결", "author": "영업", "source": "화면"},
    ])


def test_update_run_rules_and_code_checks(seed):
    from axagent.pipelines.update import start

    st = Store(seed["db"])
    base = seed["made"]["I"]
    codes = [b["code"] for b in st.get(base, "blindspots")][:4]
    n0 = up.pending_count(st, base)                       # 시연 씨앗이 넣어 둔 새 소식(31부 D)
    _enqueue_demo(st, base, codes)
    assert up.pending_count(st, base) == n0 + 4
    rid = start(st, _runner(seed["db"]), base)
    run = st.get_run(rid)
    assert run["pipeline"] == up.UPDATE and run["status"] in ("done", "waiting_approval")
    dec = {d["target"]: d for d in st.get(rid, "update_decisions")}
    assert up.ALERT in dec[codes[0]]["actions"] and up.REFLECT not in dec[codes[0]]["actions"]   # 해지 예고
    assert up.ALERT in dec[codes[2]]["actions"]                                                  # 경쟁사 접촉
    assert up.REPRESCRIBE not in dec[codes[1]]["actions"]                                        # 계약 해지
    out = st.get(rid, "update_outcomes")
    assert codes[1] in out["terminated"] and "B-99" in out["contracts"]
    due = {t["target"]: t["due"] for t in out["todos"]}
    assert due[codes[0]] == "2026-11-26" and due["B-99"] == "2026-12-01"                          # 기한은 코드(종류별 기본)
    assert up.pending_count(st, base) == 0 or run["status"] == "waiting_approval"
    assert up.week_summary(st, base)["새 소식 판단"] >= 4
    assert up.update_runs_for(st, base) == [rid]
    from axagent.ui.shell import run_ids

    assert rid not in run_ids(st)                                                                 # 실행 고르기에는 없음


def _data(codes):
    news = [{"id": "N-001", "customer_code": codes[0], "kind": "방문 결과", "content": "재고 부족 3번", "date": "2026-11-20"},
            {"id": "N-002", "customer_code": codes[1], "kind": "해지 예고", "content": "해지 예고", "date": "2026-11-20"}]
    return up.UpdateData(targets=list(codes), news=news, memos=[], numbers={}, new_causes={}, prior={}, blind={},
                         texts=[{"id": "R:x", "customer_code": codes[1], "text": "다른 거래처 글"}], cases=[])


def test_update_check_retry_then_rule_fallback():
    codes = ["A-1", "A-2"]
    d = _data(codes)
    bad = up.UpdateBatch(decisions=[
        up.UpdateDecision(target="A-1", actions=[up.TODO], todo="7일 안에 방문", role="영업 담당자", question="", reason="재고 부족",
                          evidence_ids=["R:x"]),                     # 다른 거래처 자료 + 입력에 없는 수치
        up.UpdateDecision(target="A-2", actions=[up.REFLECT], todo="", role="", question="", reason="",
                          evidence_ids=["N-404"])], note="")        # 이유 없음 + 없는 근거 ID
    calls = []

    def ask(text):
        calls.append(text)
        return bad, {"model_calls": 1, "cost": 0.0}

    rows, meta = up.decide(codes, d, ask=ask, log=[])
    assert len(calls) == 2 and meta["retried"]                       # 한 번 다시 묻고
    assert all(r["by"] == "규칙" for r in rows)                       # 그래도 안 되면 규칙 대체
    probs = " ".join(meta["problems_first"])
    assert "다른 거래처" in probs and "입력에 없는 수치" in probs and "없는 근거 ID" in probs and "이유가 없음" in probs
    a2 = next(r for r in rows if r["target"] == "A-2")
    assert up.ALERT in a2["actions"] and up.REFLECT not in a2["actions"]   # 해지 예고 규칙은 대체에도 적용


def test_update_agent_failure_and_budget_fall_back_to_rules():
    from axagent.llm.budget import BudgetExceeded

    codes = ["A-1", "A-2"]
    for exc in (RuntimeError("에이전트 실패"), BudgetExceeded("비용 상한")):
        def ask(text, e=exc):
            raise e
        rows, meta = up.decide(codes, _data(codes), ask=ask, log=[])
        assert meta["mode"] == "규칙(에이전트 실패)" and all(r["by"] == "규칙" for r in rows)


def test_update_good_answer_passes_and_enforce_adds_alert():
    codes = ["A-1", "A-2"]
    good = up.UpdateBatch(decisions=[
        up.UpdateDecision(target="A-1", actions=[up.REFLECT], todo="", role="", question="", reason="재고 부족 3번 소식 반영",
                          evidence_ids=["N-001"]),
        up.UpdateDecision(target="A-2", actions=[up.REFLECT], todo="", role="", question="", reason="해지 예고 반영",
                          evidence_ids=["N-002"])], note="")
    log: list = []

    def ask(text):                       # 지난 판단 보기는 둘 다, 해지 예고(A-2)는 원문 검색도 부름
        log.extend([{"tool": up.PAST_TOOL, "args": {"customer_code": c}, "ids": []} for c in codes]
                   + [{"tool": "원문 검색", "args": {"query": "해지", "customer_code": "A-2"}, "ids": []}])
        return good, {}

    rows, meta = up.decide(codes, _data(codes), ask=ask, log=log)
    r1, r2 = rows
    assert r1["by"] == "AI" and r1["status"] == "통과" and r1["actions"] == [up.REFLECT]
    assert r2["status"] == "바뀜" and up.ALERT in r2["actions"] and up.REFLECT not in r2["actions"]


def test_plan_link_rules_approval_and_new_runs_only(seed, tmp_path, monkeypatch):
    from axagent.decide import planlink as pl
    from axagent.pipelines.plan import start
    from axagent.refdata import load_refdata

    monkeypatch.setenv("AX_COMPANY_DIR", str(tmp_path / "company"))
    st = Store(seed["db"])
    base = seed["made"]["I"]
    runner = _runner(seed["db"])
    rid = start(st, runner, base, plan={"title": "웨딩홀 포토존 필름 키트 대여",
                                        "content": "하객이 많은 날 필름이 중간에 떨어지는 웨딩홀에 포토존과 필름 키트를 빌려준다.",
                                        "target": "기업과 제휴처", "cost": "키트당 30000원", "period": "3개월"})
    assert st.get_run(rid)["status"] == "waiting_approval"
    rec = st.get(rid, "plan_links")[0]
    assert rec["draft"]["cause_codes"] and rec["groups"]
    assert st.get(rid, "approval_card:plan_approve")["kind"] == "plan_action"
    before = {a.action_id for a in load_refdata().all_actions}
    runner.approve(rid, by="test")
    assert st.get(rid, "plan_saved")["action_id"] == "P01"
    assert {a.action_id for a in load_refdata().all_actions} == before            # 기본 자산(이미 만든 실행)은 그대로
    extra = pl.assets_for_new_run()
    assert extra and "P01" in {a.action_id for a in load_refdata(extra).actions}  # 새 실행 자산에만 들어감


def test_plan_check_discount_cap_and_numbers():
    from axagent.decide import planlink as pl
    from axagent.refdata import load_refdata

    ref = load_refdata()
    d = pl.PlanData(text="키트 대여 비용 30000원, 3개월", ref=ref, causes=[], blind={}, sector_assign=None, cases=[])
    draft = pl.PlanDraft(name="키트", lever=ref.levers[0].lever_id, segments=["기업과 제휴처"], cause_codes=["C07"], channel="영업",
                         has_cost=True, is_discount=True, discount_pct=70, owner="영업 팀장", cost_text="50000원", period_text="3개월",
                         matches=[pl.PlanMatch(cause_code="C07", reason="x", quote="없는 문장")], similar_actions=["A99"],
                         mismatches=[], note="")
    fixed, changes, problems = pl.check(draft, d)
    assert fixed.discount_pct == 50 and any("상한" in c for c in changes) and any("할인만" in c for c in changes)
    assert any("비용 숫자 '50000'" in p for p in problems) and any("인용" in p for p in problems)
    assert fixed.similar_actions == []


def test_cli_update_once_and_empty(seed, monkeypatch, capsys):
    """상시 감시용 명령(axagent update): 대기열이 있으면 갱신 실행 하나, 비면 실행을 만들지 않음."""
    from axagent import cli

    st = Store(seed["db"])
    base = seed["made"]["I"]
    monkeypatch.setenv("AX_DB_PATH", str(seed["db"]))
    up.enqueue(st, base, news=[{"customer_code": "B-01", "date": "2026-11-22", "kind": "방문 결과", "content": "재고가 남음",
                                "author": "영업", "source": "화면"}])
    watch = seed["dir"] / "watch_cli"
    before = len(up.update_runs_for(st, base))
    assert cli.main(["update", base, "--watch", str(watch)]) in (0, None)
    assert len(up.update_runs_for(st, base)) == before + 1
    assert cli.main(["update", base, "--watch", str(watch)]) in (0, None) or up.pending_count(st, base)
    if up.pending_count(st, base) == 0:
        assert len(up.update_runs_for(st, base)) == before + 1 and "새 소식 없음" in capsys.readouterr().out


def test_update_tool_rules_retry_then_rules():
    """32부 A3: 지난 판단 보기는 필수, 해지 예고는 거래처 보기·원문 검색·사례 검색 중 하나 이상. 다시 물어도 안 되면 그 거래처만 규칙."""
    codes = ["A-1", "A-2"]
    good = up.UpdateBatch(decisions=[
        up.UpdateDecision(target="A-1", actions=[up.TODO], todo="재고를 확인한다", role="영업 담당자", question="",
                          reason="재고 부족 소식", evidence_ids=["N-001"]),
        up.UpdateDecision(target="A-2", actions=[up.ALERT], todo="", role="", question="", reason="해지 예고",
                          evidence_ids=["N-002"])], note="")
    log: list = []
    calls = []

    def ask(text):                       # 두 번 모두 지난 판단만 부름: A-1은 통과, A-2(해지 예고)는 막힘
        calls.append(text)
        log.extend([{"tool": up.PAST_TOOL, "args": {"customer_code": c}, "ids": []} for c in codes])
        return good, {"model_calls": 1}

    rows, meta = up.decide(codes, _data(codes), ask=ask, log=log)
    by = {r["target"]: r for r in rows}
    assert len(calls) == 2 and "어느 것도 부르지 않음" in " ".join(meta["problems_first"])
    assert by["A-1"]["by"] == "AI" and by["A-2"]["by"] == "규칙" and by["A-2"]["status"] == "막힘"
    assert up.needs_deep("A-2", _data(codes)) == ["해지 예고"] and up.needs_deep("A-1", _data(codes)) == []
    log2: list = []
    rows2, meta2 = up.decide(["A-1"], _data(codes), ask=lambda t: (good, {}), log=log2)     # 도구 없음 → 지난 판단 필수에 걸림
    assert "지난 판단 보기를 부르지 않음" in " ".join(meta2["problems_first"]) and rows2[0]["by"] == "규칙"


def test_handoffs_to_orchestrator_and_rx_path(tmp_path):
    """32부 A1·A2: 다시 조사 → 오케스트레이터(그 거래처 하나), 처방 다시 → 처방 경로. 기준 실행 결정은 덮어쓰지 않는다."""
    import importlib.util as iu

    from axagent.pipelines.update import start
    from axagent.track import handoff as ho
    from axagent.ui import news_ui

    spec = iu.spec_from_file_location("demo_seed", ROOT / "scripts" / "demo_seed.py")
    mod = iu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = {m[0]: m[1] for m in mod.seed(tmp_path / "d.sqlite", tmp_path / "demo")}
    st = Store(tmp_path / "d.sqlite")
    base = made["I"]
    before = st.get(base, "orchestrator_decisions")
    rid = start(st, _runner(tmp_path / "d.sqlite"), base)
    hs = st.get(rid, "update_handoffs")
    orch = [h for h in hs if h["to"] == ho.ORCH]
    rx = [h for h in hs if h["to"] == ho.RX_PATH]
    assert [h["target"] for h in orch] == ["B-14"] and orch[0]["final"]["target"] == "B-14"
    assert orch[0]["meta"]["targets"] == ["B-14"] and "넘긴 이유" in orch[0]["meta"]["note"]
    assert rx and all(h["picks"] for h in rx)
    assert st.get(base, "orchestrator_decisions") == before                      # 기준 실행 결정은 그대로
    card = st.get(rid, "approval_card:update_rx")
    assert card["kind"] == "update_rx" and card["judgments"]
    out = st.get(rid, "update_outcomes")
    b31 = next(t for t in out["todos"] if t["target"] == "B-31")
    assert b31.get("name") == "가상웨딩홀31" and not b31["todo"].endswith("한다")
    assert all("(C" not in a["text"] for a in out["alerts"])
    html = news_ui.recent_html(st, base)
    assert html.count("tab=agent") == 3
