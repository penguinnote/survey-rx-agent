"""순환 잇기 (11/23 33부). 갱신 결과 → 다음 회차, 승인 처방 → 할 일 → 실행 기록 → 효과 측정과 우리 처방 결과 사례.
시연 씨앗(가상 모델)으로 돌린다. 실제 API는 부르지 않는다."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from axagent.state import Runner, Store
from axagent.track import loop
from axagent.track import update as up

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def _seed(d: Path) -> dict:
    spec = importlib.util.spec_from_file_location("demo_seed", ROOT / "scripts" / "demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return {m[0]: m[1] for m in mod.seed(d / "d.sqlite", d / "demo")}


def _runner(db):
    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider
    from axagent.pipelines import registry

    return Runner(Store(db), LLM(demo_provider(), db_path=db, cache=False), registry())


def _next_round(st, rn, base):
    from e2e_defects import drive

    from axagent.track.append import start_append

    rid = start_append(st, rn, base, [], by="시험")
    run_, _ = drive(st, rn, rid, by="시험")
    assert run_["status"] == "done", run_.get("error")
    return rid


# --------------------------------------------------------------------------- 단위: 판정, 계산 근거, 가설 합치기


def test_judge_rules():
    assert loop.judge(1000, 1000)[0] == loop.SUCCESS                       # 하한 이상이면 성공
    assert loop.judge(1000, 999.9)[0] == loop.FAIL
    assert loop.judge(None, 500)[0] == loop.UNKNOWN and loop.judge(1000, None)[0] == loop.UNKNOWN
    ctl = {"차이": 0.4, "보낸 쪽": 40, "대조군": 40, "표본 적음": False}
    assert loop.judge(1000, 0, ctl)[0] == loop.SUCCESS                     # 대조군 비교가 있으면 그 차이로
    assert loop.judge(1000, 99999, {**ctl, "차이": -0.1})[0] == loop.FAIL
    assert loop.judge(1000, 99999, {**ctl, "표본 적음": True})[0] == loop.UNKNOWN


def test_success_basis_splits_company_and_own_cases():
    from axagent.decide.prescribe import SuccessRule, case_stats

    lib = [{"id": "CASE-1", "cause_codes": ["C09"], "action_ids": ["A12"], "result": "성공"}]
    own = [{"id": "OUR-1", "cause_codes": ["C09"], "action_ids": ["A12"], "result": "성공", "source": loop.OUR_SOURCE},
           {"id": "OUR-2", "cause_codes": ["C09"], "action_ids": ["A12"], "result": "실패", "source": loop.OUR_SOURCE},
           {"id": "OUR-3", "cause_codes": ["C09"], "action_ids": ["A12"], "result": "모름", "source": loop.OUR_SOURCE}]
    rule = SuccessRule()
    a, b = case_stats(lib, ["C09"], "A12"), case_stats(lib + own, ["C09"], "A12")
    assert (a.with_result, b.with_result, b.own_with_result, b.own_success) == (1, 3, 2, 1)   # 모름은 세지 않음
    assert "우리 처방 결과" not in rule.basis(a)                                # 우리 사례가 없으면 예전 글 그대로
    assert "결과가 적힌 사례 3건 중 회사 문서 사례 1건, 우리 처방 결과 2건" in rule.basis(b)
    pv = loop.success_preview(lib, own, ["C09"], "A12", rule)
    assert round(pv["before"], 3) == round(2 / 3, 3) and pv["after"] == 0.6


def test_merge_hypotheses_keeps_room_for_update_questions():
    m8 = [{"id": f"H{i}", "target": "B-01", "kind": "거래처", "text": "t", "cause_codes": [], "evidence_ids": []}
          for i in range(1, 6)]
    li = {"questions": [{"target": "B-04", "question": "단가 부담이 거래를 줄인 이유인가요?", "evidence_ids": ["N-001"],
                         "cause_codes": ["C09"]}]}
    out = loop.merge_hypotheses(m8, li, 5)
    assert len(out) == 5 and out[-1]["text"].startswith("단가 부담") and out[-1]["evidence_ids"] == ["N-001"]
    assert loop.merge_hypotheses(m8, None, 5) == m8 and loop.merge_hypotheses(m8, {"questions": []}, 5) == m8


def test_no_update_results_means_no_loop(tmp_path):
    made = _seed(tmp_path)
    st = Store(tmp_path / "d.sqlite")
    assert loop.collect(st, made["K"]) is None                              # 갱신 실행이 없으면 다음 회차는 예전과 똑같이
    assert loop.collect(st, made["I"]) is None                              # 대기열만 있고 갱신 실행 전


# --------------------------------------------------------------------------- D1. 넘기기 전체(가짜 모델)


def test_reinvestigate_confirm_rx_path_small_card(tmp_path):
    """다시 조사(오케스트레이터) → 처방 확정 → 처방 경로(가짜 모델이 고르기·카드·검토) → 승인 ② 작은 카드 → 승인하면 할 일."""
    from axagent.track import handoff as ho

    made = _seed(tmp_path)
    db = tmp_path / "d.sqlite"
    st, rn = Store(db), _runner(db)
    base = made["I"]
    rid = rn.start(up.UPDATE, {"base_run": base, "update_agent": "agent", "seed": "시험",
                               "force_handoff": {"reinvestigate": ["B-02"]}})
    run_ = rn.run(rid)
    hs = st.get(rid, "update_handoffs")
    orch = next(h for h in hs if h["to"] == ho.ORCH and h["target"] == "B-02")
    assert orch["final"]["action"] == "처방 확정"
    rx = next(h for h in hs if h["to"] == ho.RX_PATH and h["target"] == "B-02")
    assert rx["from"] == ho.ORCH and rx["picks"]
    res = st.get(rid, "update_rx_result")
    assert res["log"]["mode"] == "AI"                                        # 가짜 모델이 고르기·카드·검토를 지남
    assert any(c.get("review") for c in res["cards"] if c["target"] == "B-02")
    assert run_["status"] == "waiting_approval" and run_["current_step"] == "update_rx"
    card = st.get(rid, "approval_card:update_rx")
    assert any(j["subject"].startswith("B-02") for j in card["judgments"])
    rn.approve(rid, by="영업 팀장")
    todos = [t for t in loop.rx_todos(st, base) if t["rx"]["source"] == loop.UPDATE_SRC]
    b02 = next(t for t in todos if t["target"] == "B-02")
    assert b02["due"] and b02["role"] in ("영업 담당자", "영업 팀장") and b02["kind"] == "승인 처방(갱신)"


# --------------------------------------------------------------------------- D2. 갱신 결과 → 다음 회차


def test_update_results_flow_into_next_round(tmp_path):
    from axagent.pipelines.update import start

    made = _seed(tmp_path)
    db = tmp_path / "d.sqlite"
    st, rn = Store(db), _runner(db)
    base = made["I"]
    up.enqueue(st, base, news=[{"customer_code": "K-05", "date": "2026-03-22", "kind": "계약 해지",
                                "content": "계약을 해지한다고 통보함", "author": "영업", "source": "화면"}])
    u = start(st, rn, base)
    st.put(u, "update_outcomes", {**st.get(u, "update_outcomes"),           # 갱신 에이전트의 '다음 설문 문항 후보'(규칙은 안 만듦)
                                  "questions": [{"target": "B-17", "question": "다른 회사 제안을 받으신 적이 있나요?"}]})
    coded = {c["item_id"]: c["codes"] for c in st.get(u, "update_coded")}
    n = _next_round(st, rn, base)
    li = st.get(n, "loop_inputs")
    assert li["update_runs"] == [u] and li["terminated"] == {"K-05": "N-006"} and "B-04" in li["warned"]
    memos = [m for m in st.get(n, "train:sales_memos") if m.get("source") == loop.NEWS_SOURCE]
    assert {m["evidence_id"] for m in memos} == {"N-001", "N-002", "N-003", "N-004", "N-006", "M-005"}
    got = {x["item_id"]: x["codes"] for x in st.get(n, "cause_codes") if x["item_id"] in coded}
    assert got == coded                                                      # 갱신 때 붙인 원인 코드를 그대로(다시 부르지 않음)
    b = {r["code"]: r for r in st.get(n, "blindspots")}
    assert b["K-05"]["metric_change"] == -1.0 and "거래 멈춤" in b["K-05"]["metric_basis"]
    assert "K-05" not in {p["target"] for p in st.get(n, "prescriptions")}   # 해지는 처방 대상에서 뺌
    assert st.get(n, "deep_candidates")["terminated"] == ["K-05"]
    assert any("해지 예고(N-001)" in r for r in b["B-04"]["reasons"])
    assert b["B-04"]["score"] > next(r for r in st.get(base, "blindspots") if r["code"] == "B-04")["score"]
    dec = {d["target"]: d for d in st.get(n, "orchestrator_decisions")}
    assert "N-001" in dec["B-04"]["evidence_ids"]                           # 근거 ID 유지(오케스트레이터 근거)
    assert any(c["customer_code"] == "B-31" for c in st.get(n, "table:customers"))
    assert any(v["code"] == "B-31" for v in st.get(n, "field_access")["keys"].values())   # 설문 대상
    assert st.get(n, "vocabulary") and "가상웨딩홀31" in st.get(n, "vocabulary")["businesses"]
    mats = st.get(n, "questionnaire_log")["materials"]
    assert any("다른 회사 제안" in m["text"] for m in mats)                   # 설문 문항 고르기의 가설 후보로


# --------------------------------------------------------------------------- D3. 승인 처방 → 할 일 → 실행 기록 → 측정과 사례


def test_approved_rx_todo_exec_record_and_cases(tmp_path):
    from axagent.cases.step import field_records
    from axagent.decide.prescribe import SuccessRule
    from axagent.ui import data

    made = _seed(tmp_path)
    db = tmp_path / "d.sqlite"
    st, rn = Store(db), _runner(db)
    base = made["I"]
    assert not loop.rx_todos(st, base)                                       # 승인 ② 전에는 할 일 없음
    rn.approve(base, by="영업 팀장")                                          # 승인 ②
    plan = st.get(base, "action_plan")["rows"]
    todos = loop.rx_todos(st, base)
    assert len(todos) == len(plan)
    t = next(x for x in todos if "-" in x["target"])
    row = next(r for r in plan if r["대상"] == t["target"] and r["액션"] == t["rx"]["action"])
    assert t["due"] == row["기한"] and t["kind"] == "승인 처방(회차)" and t["status"] == "할 일"
    rec = loop.complete_todo(st, t, by="김영업", role="영업 담당자", note="사장님과 통화함", day="2026-11-25")
    assert rec["kind"] == loop.EXEC_KIND and rec["rx"]["key"] == t["rx"]["key"] and rec["date"] == "2026-11-25"
    assert next(x for x in loop.rx_todos(st, base) if x["key"] == t["key"])["status"] == "완료"
    assert any(r.get("todo_key") == t["key"] for r in field_records(st))     # 현장 기록과 같은 곳(회사 안 사례가 읽음)
    stt = loop.rx_status(st, base)
    assert stt[t["rx"]["key"]]["executed"] == loop.DONE
    assert sum(x["executed"] == loop.APPROVED_ONLY for x in stt.values()) == len(plan) - 1

    # 시간 앞당기기(시연): 실행 기록이 있는 처방은 실행함, 결과는 '가상' 사례로
    tf = data.time_forward(st, base, "시험")
    ex = next(e for e in tf["executed"] if e["대상"] == t["target"] and e["액션"] == t["rx"]["action"])
    assert ex["실행"] is True and ex.get("실행 기록")
    cases = st.get(base, "rx_outcome_cases")
    mine = next(c for c in cases if c["target"] == t["target"] and c["action_ids"] == [t["rx"]["action_id"]])
    assert mine["virtual"] and mine["source"] == loop.OUR_SOURCE and mine["result"] in (loop.SUCCESS, loop.FAIL)
    assert all(c["virtual"] for c in cases)
    assert loop.own_cases(st, base, virtual_ok=False) == []                  # 가상 사례는 실제 실행에 섞이지 않음
    assert loop.own_cases(st, base, virtual_ok=True)

    # 다음 회차(실제 측정): 처방 반응에 출처와 실행 여부, 실행함만 사례(가상 아님)
    n = _next_round(st, rn, base)
    rr = {r["code"]: r for r in st.get(n, "changes")["items"]["rx_response"]}
    assert rr[t["target"]]["executed"] == loop.DONE and rr[t["target"]]["source"] == loop.ROUND
    real = st.get(n, "rx_outcome_cases")
    assert real and all(not c["virtual"] for c in real) and {c["target"] for c in real} == {t["target"]}
    own = loop.own_cases(st, n, virtual_ok=False)
    assert {c["id"] for c in own} == {c["id"] for c in real}                 # 실제 실행이면 가상 사례(기준 실행) 빠짐
    # 다음 처방부터 성공 가능성: 같은 원인·액션이면 계산 근거에 우리 처방 결과가 나뉘어 보임
    counted = [c for c in real if c["result"] in (loop.SUCCESS, loop.FAIL)]
    if counted:
        c = counted[0]
        lib = st.get(n, "case_library")["cases"]
        pv = loop.success_preview(lib, own, c["cause_codes"], c["action_ids"][0], SuccessRule())
        assert "우리 처방 결과 1건" in pv["after_basis"]


def test_virtual_cases_counted_only_in_showcase_runs():
    from axagent.llm.client import REPLAY
    from axagent.llm.demo import DEMO

    assert loop.showcase({"llm_provider": DEMO}) and loop.showcase({"llm_provider": REPLAY}) and loop.showcase({"real_generated": True})
    assert not loop.showcase({"llm_provider": "openai"}) and not loop.showcase({})


def test_update_rx_represcribe_uses_own_cases(tmp_path):
    """우리 처방 결과(B-02 A?)가 있으면 다음 처방 다시 고르기의 성공 가능성 근거에 '우리 처방 결과'가 나뉘어 보인다."""
    from axagent.pipelines.update import start

    made = _seed(tmp_path)
    db = tmp_path / "d.sqlite"
    st, rn = Store(db), _runner(db)
    base = made["I"]
    u1 = rn.start(up.UPDATE, {"base_run": base, "seed": "시험", "force_handoff": {"represcribe": ["K-03"]}})
    rn.run(u1)
    p = next(x for x in st.get(u1, "update_rx_result")["prescriptions"] if x["status"] == "선택")
    assert "우리 처방 결과" not in p["numbers"]["success_basis"]
    st.put(base, "rx_outcome_cases", [{"id": "OUR-x-K-03", "source": loop.OUR_SOURCE, "cause_codes": p["cause_codes"],
                                       "action_ids": [p["action_id"]], "target": "K-03", "result": "성공", "virtual": True}])
    u2 = rn.start(up.UPDATE, {"base_run": base, "seed": "시험2", "force_handoff": {"represcribe": ["K-03"]}})
    rn.run(u2)
    p2 = next(x for x in st.get(u2, "update_rx_result")["prescriptions"] if x["action_id"] == p["action_id"])
    assert "우리 처방 결과 1건" in p2["numbers"]["success_basis"]                  # 시연 실행이라 가상 사례를 셈
    assert p2["numbers"]["success_p"] > p["numbers"]["success_p"]
    assert start  # noqa: B018 — 갱신 시작 함수가 남아 있는지(화면 '새 소식 확인')


# --------------------------------------------------------------------------- 34부: 우리 처방 결과로 후보 넓히기


def _own(n: int, *, virtual: bool = False, result: str = "성공") -> list[dict]:
    return [{"id": f"OUR-x-B-0{k}-A12", "source": loop.OUR_SOURCE, "cause_codes": ["C09", "C15", "C16"], "action_ids": ["A12"],
             "target": f"B-0{k}", "result": result, "virtual": virtual} for k in range(n)]


def _c09_target():
    from axagent.decide.prescribe import ACCOUNT, Target

    return Target(target="B-04", kind=ACCOUNT, customer_type="기업과 제휴처", decision="처방 확정", cause_codes=["C09"])


def test_own_success_threshold_widens_candidates():
    """A12는 액션 목록상 C09 원인 액션이 아니다. 우리 처방 결과 성공 1건이면 그대로, 2건(설정값 표 기본)이면 C09 후보에 들어온다."""
    from axagent.decide.prescribe import Assumptions, Pick, SuccessRule, candidate_set, candidates, case_stats, fill, \
        make_prescriptions, own_promote_min, target_block
    from axagent.refdata import load_refdata

    ref = load_refdata()
    t = _c09_target()
    base, note = candidates(t, ref, [])
    assert "A12" not in {a.action_id for a in base} and own_promote_min(ref) == 2
    fit0, _, added0 = candidate_set(t, ref, [], [])
    assert [a.action_id for a in fit0] == [a.action_id for a in base] and added0 == {}    # 우리 사례가 없으면 지금과 같음
    _, _, one = candidate_set(t, ref, [], _own(1))
    assert one == {}                                                                       # 성공 1건이면 안 들어옴
    _, _, fails = candidate_set(t, ref, [], _own(1) + _own(3, result="실패")[1:])
    assert fails == {}                                                                     # 실패는 세지 않음
    fit2, _, two = candidate_set(t, ref, [], _own(2))
    assert two == {"A12": 2} and "A12" in {a.action_id for a in fit2}                     # 2건이면 들어옴
    asm = Assumptions(ref)
    import datetime as dt

    today = dt.date(2026, 11, 25)
    nums = {a.action_id: fill(t, a, asm, today) for a in fit2}
    stats = {a.action_id: case_stats(_own(2), t.cause_codes, a.action_id) for a in fit2}
    block = target_block(t, fit2, nums, stats, {}, SuccessRule(), added=two)
    a12 = next(line for line in block.splitlines() if line.startswith("- A12"))
    assert "우리 처방 결과로 들어온 후보 (성공 2건)" in a12 and "원인 코드 밖" not in a12
    rx = make_prescriptions("AI", [Pick(target="B-04", action_ids=["A12"], reason="시험")], {"B-04": t}, ref, [], asm,
                            today, {}, own=_own(2))
    assert "우리 처방 결과로 들어온 후보 (성공 2건)" in rx[0].notes and "우리 처방 결과로 들어온 후보" in rx[0].confidence
    from axagent.decide.card import build_cards

    card = build_cards([rx[0].model_dump()], [t], ref, segment_info={})[0]
    assert "우리 처방 결과로 들어온 후보 (성공 2건)" in card.text()


def test_virtual_own_cases_do_not_widen_candidates_in_real_runs(tmp_path):
    from axagent.decide.prescribe import candidate_set
    from axagent.refdata import load_refdata

    made = _seed(tmp_path)
    st = Store(tmp_path / "d.sqlite")
    base = made["I"]
    st.put(base, "rx_outcome_cases", _own(2, virtual=True))
    real = loop.own_cases(st, base, virtual_ok=False)
    demo = loop.own_cases(st, base, virtual_ok=True)
    ref = load_refdata()
    assert candidate_set(_c09_target(), ref, [], real)[2] == {}                 # 실제 실행: 가상 사례는 세지 않음
    assert candidate_set(_c09_target(), ref, [], demo)[2] == {"A12": 2}         # 시연 실행에서만


def test_represcribe_picks_promoted_action_by_rule(tmp_path):
    """갱신 처방 다시 고르기(규칙 경로)도 우리 처방 결과로 들어온 후보를 쓴다. B-04 원인 C09는 회사 문서 사례가 없어 원래는 기본 템플릿(A09)만.
    시연 실행이라 가상 성공 2건을 세어 A12가 후보에 들어오고, 규칙 순서(사례집 액션 → 우리 결과 후보 → 기본 템플릿)로 A12를 고른다."""
    made = _seed(tmp_path)
    db = tmp_path / "d.sqlite"
    st, rn = Store(db), _runner(db)
    base = made["I"]

    def run_once(seed: str) -> list[dict]:
        u = rn.start(up.UPDATE, {"base_run": base, "seed": seed, "handoff": "rules", "force_handoff": {"represcribe": ["B-04"]}})
        rn.run(u)
        return u, [p for p in st.get(u, "update_rx_result")["prescriptions"] if p["target"] == "B-04"]

    _, before = run_once("시험0")
    assert before and "A12" not in {p["action_id"] for p in before} and "C09" in before[0]["cause_codes"]
    st.put(base, "rx_outcome_cases", _own(2, virtual=True))
    u, after = run_once("시험1")
    a12 = next(p for p in after if p["action_id"] == "A12")
    assert "우리 처방 결과로 들어온 후보 (성공 2건)" in a12["notes"]
    card = st.get(u, "approval_card:update_rx")
    assert any("우리 처방 결과로 들어온 후보 (성공 2건)" in j["reason"] for j in card["judgments"])


def test_rrn_rule_skips_urls_and_order_numbers():
    """34부 B2: 주민번호 꼴 규칙이 URL 속 13자리(OpenAlex, DOI)와 주문번호를 가리지 않는다. 날짜가 맞는 주민번호는 그대로 가린다."""
    from axagent.boundary.masker import Masker

    m = Masker()
    for t in ("https://openalex.org/W4385012345678", "https://doi.org/10.1016/j.2021.1234567890123", "주문번호 2026031512345"):
        assert m.mask_text(t) == t, t
    assert "[주민번호]" in m.mask_text("주민번호 900101-1234567") and "[주민번호]" in m.mask_text("900101 1234567")
