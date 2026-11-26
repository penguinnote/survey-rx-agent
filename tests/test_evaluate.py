"""평가 (M15). 정답 데이터(scripts/scoring_m15.py, 손계산)로 평가 코드가 숫자를 그대로 내는지 본다."""

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import scoring_m15 as G  # noqa: E402

from axagent.decide import evaluate as ev  # noqa: E402
from axagent.decide.evaluate import EvalInput, evaluate_all, frac, slide_table  # noqa: E402


@pytest.fixture(scope="module")
def rep():
    return evaluate_all(EvalInput.model_validate(G.GOLD_INPUT))


def pair(f):
    return (f["hit"], f["n"])


def test_hidden_problem_selection_matches_hand_count(rep):
    sel, exp = rep["selection"], G.EXPECTED["selection"]
    assert sel["pool"] == exp["pool"] and sel["positives"] == exp["positives"]
    for m in ("사각지대 점수 상위", "설문 만족도 낮은 순", "오케스트레이터 선택"):
        got = sel["methods"][m]
        assert got["picked"] == exp[m]["picked"], m
        assert pair(got["precision"]) == exp[m]["precision"] and pair(got["recall"]) == exp[m]["recall"], m
    r = sel["methods"]["무작위"]
    assert pair(r["precision"]) == exp["무작위"]["precision"] and pair(r["recall"]) == exp["무작위"]["recall"]
    assert pair(sel["m7_random"]["precision"]) == exp["m7_random"]["precision"]
    assert sel["satisfaction_unranked"] == exp["satisfaction_unranked"]


def test_known_problems_are_counted_apart(rep):
    """K1은 사각지대 목록 맨 위이고 평가에도 하락했지만 숨은 문제 평가에는 들어가지 않는다."""
    sel, exp = rep["selection"], G.EXPECTED["selection"]["known"]
    assert "K1" not in sel["methods"]["사각지대 점수 상위"]["picked"]
    assert sel["known"]["n"] == exp["n"] and sel["known"]["continued"] == exp["continued"]
    assert sel["known"]["no_eval_metric"] == exp["no_eval_metric"]


def test_prescription_hits_top1_top3_and_pools(rep):
    rx, exp = rep["rx"], G.EXPECTED["rx"]
    assert rx["cases"] == exp["cases"] and rx["pools"] == exp["pools"]
    for m in ("AI", "규칙 기반", "무작위"):
        assert pair(rx["methods"][m]["top1"]) == exp[m]["top1"], m
        assert pair(rx["methods"][m]["top3"]) == exp[m]["top3"], m


def test_cause_hits(rep):
    c, exp = rep["cause"], G.EXPECTED["cause"]
    assert c["evaluable"] == exp["evaluable"] and c["targets"] == exp["targets"]
    for m in ("AI", "규칙 기반", "무작위"):
        assert pair(c["methods"][m]["hit"]) == exp[m], m


def test_watch_and_interviews(rep):
    o, exp = rep["others"], G.EXPECTED["others"]
    assert pair(o["watch_top"]) == exp["watch_top"] and pair(o["watch_random"]) == exp["watch_random"]
    assert o["interviews"] == exp["interviews"]


def test_counts_always_shown_and_small_sample_flag():
    f = frac(2, 3)
    assert f["text"] == "2/3곳 (67%)" and f["small"]
    assert frac(0, 0)["text"] == "해당 없음" and not frac(8, 12)["small"]


def test_slide_table_rows_name_their_comparison(rep):
    """행마다 비교 기준 이름을 적는다(고객 선별은 설문 만족도 낮은 순, 처방은 규칙 기반). 칸마다 건수."""
    rows = slide_table(rep)
    assert len(rows) == 6
    assert rows[0]["항목"].startswith("숨은 문제 찾기 · 사각지대 점수 상위 3곳") and rows[0]["비교 기준"] == "설문 만족도 낮은 순"
    assert rows[1]["항목"].startswith("숨은 문제 찾기 · 에이전트 판단") and rows[2]["항목"].startswith("설문 만족도 순으로는 볼 수 없는")
    assert [r["비교 기준"] for r in rows[3:]] == ["규칙 기반"] * 3
    assert rows[0]["우리 방식"] == "정밀도 2/3곳 (67%) · 재현율 2/3곳 (67%)"
    assert rows[3]["우리 방식"] == "2/4건 (50%)" and rows[3]["비교 기준 값"] == "1/4건 (25%)"
    assert rows[4]["우리 방식"] == "0/1건 (0%) · 후보 3개 이하 3건 뺌"            # C12만 후보 4개


# --------------------------------------------------------------------------- 평가 전용 자료와 파이프라인


def test_eval_only_artifacts_cannot_be_read_by_earlier_steps():
    """평가 기간 사례, 평가 회차 원인 코드, 평가 입력과 결과는 평가 단계만 읽는다."""
    from axagent.state.machine import EVAL_ONLY_KEYS, Context

    class S:
        def get(self, *a, **k):
            return None

    for step in ("knowledge", "cause_coding", "orchestrate", "prescribe", "card", "review", "actionplan",
                 "action_finalize", "questionnaire"):
        ctx = Context.__new__(Context)
        ctx.step, ctx.pending, ctx.store, ctx.run_id = step, {}, S(), "r"
        for key in EVAL_ONLY_KEYS:
            with pytest.raises(PermissionError):
                ctx.get(key)
    ctx = Context.__new__(Context)
    ctx.step, ctx.pending, ctx.store, ctx.run_id = "evaluate", {}, S(), "r"
    assert ctx.get("eval_cases") is None
    import inspect

    import axagent.pipelines.survey as sv
    for name in ("knowledge", "knowledge_finalize", "cause_coding", "analyze", "orchestrate", "prescribe", "card",
                 "review", "actionplan", "action_finalize", "questionnaire"):
        src = inspect.getsource(getattr(sv, name))
        assert not any(f'"{k}"' in src for k in EVAL_ONLY_KEYS), name


def test_eval_period_metric_change_peer_method():
    from axagent.decide.evaluate import eval_changes

    train = {"A": {"2026-01": 100, "2026-02": 100}, "B": {"2026-01": 100, "2026-02": 100}}
    ev = {"A": {"2026-03": 40}, "B": {"2026-03": 100}}
    got = eval_changes(train, ev, ["A", "B"], "같은 시기 같은 유형 평균 대비")
    assert round(got["A"], 3) == round(0.4 / 0.7 - 1, 3) and round(got["B"], 3) == round(1 / 0.7 - 1, 3)


def test_demo_run_evaluates_and_writes_slide_files(tmp_path, monkeypatch):
    import importlib.util

    from streamlit.testing.v1 import AppTest

    from axagent.state import Store

    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rid = next(m[1] for m in mod.seed(tmp_path / "d.sqlite", tmp_path / "demo") if m[0] == "G")
    store = Store(tmp_path / "d.sqlite")
    rep = store.get(rid, "eval_report")
    assert rep and len(rep["slide"]) == 6 and store.get(rid, "eval_cases") is not None
    assert all(Path(f).exists() for f in rep["slide_files"])
    assert Path(rep["slide_files"][0]).read_text(encoding="utf-8").startswith("| 항목 | 우리 방식 | 비교 기준 |")
    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "d.sqlite"))

    def board():
        from axagent.ui import board as b

        b.render()

    # 시연 실행은 설정으로 오케스트레이터를 규칙 모드로 돌려 그 판단에 기대는 행에 '규칙 모드로 낸 결과(설정)'가 붙는다.
    # 실패해서 대신한 것이 아니라 빨간 '규칙 대체로 낸 결과'는 붙지 않는다(11/21 3부 B)
    assert any(f["step"] == "orchestrate" and ev.is_setting(f) for f in rep["fallbacks"])
    marked = [r["항목"] for r in rep["slide"] if ev.SETTING in r["항목"]]
    assert any("에이전트 판단" in m for m in marked) and any("원인 적중" in m for m in marked)
    assert not any(ev.FALLBACK in r["항목"] for r in rep["slide"])
    assert ev.SETTING not in rep["slide"][0]["항목"]                                    # 점수 순위는 코드라 해당 없음
    assert "※ 규칙 모드로 낸 결과(설정): 오케스트레이터를 규칙 모드로" in Path(rep["slide_files"][0]).read_text(encoding="utf-8")
    at = AppTest.from_function(board, default_timeout=30)
    at.session_state["run_id"] = rid
    at.run()
    assert not at.exception and at.title[0].value == "성과판"
    assert [s.value for s in at.subheader][:2] == ["발표용 표", "숨은 문제 찾기"]
    assert not at.error or not any(ev.FALLBACK in e.value for e in at.error)
    assert any(ev.SETTING in i.value for i in at.info)
    from axagent.ui.board import SYNTHETIC

    assert any(SYNTHETIC in m.value for m in at.markdown)                           # 가상 데이터 표시(정답을 심은 데이터)


def test_account_tied_case_uses_that_accounts_prescription():
    """거래처가 적힌 평가 사례는 AI가 그 거래처에 실제로 낸 처방으로 잰다(근거를 본 고르기). 실제 시험에서 원인 코드만 준
    가상 대상으로 재면 AI가 규칙 기반과 같은 답을 내 차이를 보지 못한 일 때문."""
    from axagent.decide.evaluate import EvalCase, EvalInput, case_key, rx_hits

    c = EvalCase(cause_code="C14", customer_type="기업과 제휴처", action_id="A19", result="성공", account="B-11")
    assert case_key(c) == "C14|기업과 제휴처|B-11"
    inp = EvalInput(accounts=[], cap=1, cases=[c],
                    rankings={"AI": {"C14|기업과 제휴처|B-11": ["A19", "A12"]}, "규칙 기반": {"C14|기업과 제휴처|B-11": ["A12", "A19"]}},
                    pools={"C14|기업과 제휴처|B-11": 2}, random_pools={"C14|기업과 제휴처|B-11": ["A12", "A19", "A20"]})
    r = rx_hits(inp)
    assert r["methods"]["AI"]["top1"]["hit"] == 1 and r["methods"]["규칙 기반"]["top1"]["hit"] == 0


# --------------------------------------------------------------------------- 정답 데이터 v2 (11/20 더한 항목)


def test_v2_agent_judgment_unranked_positives_and_meaningful_top3():
    import scoring_m15_v2 as G2

    rep2 = evaluate_all(EvalInput.model_validate(G2.GOLD_INPUT))
    sel, exp = rep2["selection"], G2.EXPECTED
    ag = sel["agent"]
    assert ag["k"] == exp["agent"]["k"] and ag["agent"]["picked"] == exp["agent"]["picked"]
    assert pair(ag["agent"]["precision"]) == exp["agent"]["precision"] and pair(ag["agent"]["recall"]) == exp["agent"]["recall"]
    assert ag["설문 만족도 낮은 순"]["picked"] == exp["agent"]["설문 만족도 낮은 순"]["picked"]
    assert pair(ag["설문 만족도 낮은 순"]["precision"]) == exp["agent"]["설문 만족도 낮은 순"]["precision"]
    assert pair(ag["무작위"]["precision"]) == exp["agent"]["무작위"]["precision"]
    un = sel["unranked_positives"]
    assert un["codes"] == exp["unranked_positives"]["codes"] and pair(un["rate"]) == exp["unranked_positives"]["rate"]
    assert un["blind_caught"] == exp["unranked_positives"]["blind_caught"]
    assert un["agent_caught"] == exp["unranked_positives"]["agent_caught"]
    for m in ("AI", "규칙 기반", "무작위"):
        assert pair(rep2["rx"]["methods"][m]["top3_meaningful"]) == exp["top3_meaningful"][m], m
        assert rep2["rx"]["methods"][m]["top3_excluded"] == exp["top3_meaningful"]["excluded"]



def test_mark_fallbacks_only_rows_that_depend_on_the_step():
    rows = [{"항목": f"행{i}"} for i in range(6)]
    ev.mark_fallbacks(rows, [{"step": "prescribe", "rows": ["rx"], "text": "x"}])
    assert [ev.FALLBACK in r["항목"] for r in rows] == [False, False, False, True, True, False]
    ev.mark_fallbacks(rows, [{"step": "prescribe", "rows": ["rx"], "text": "x"}])     # 두 번 붙지 않음
    assert rows[3]["항목"].count(ev.FALLBACK) == 1
    assert ev.slide_markdown([], ["규칙 대체로 낸 결과: x"]).endswith("※ 규칙 대체로 낸 결과: x")


def test_account_of_uses_code_just_before_the_quote_not_the_chunk_heading():
    """조각 하나에 사례 다섯 개가 든 평가 문서에서 제목(K-03)이 모든 사례에 붙던 일 (11/20 실제 모델 시험)."""
    text = ("4. 키오스크 K-03 인화지 지연 (평가 기간)\n2026년 3월 12일 방문. 인화지 주문 지연이 이어짐.\n"
            "5. 키오스크 K-08 기기 고장 (평가 기간)\n2026년 3월 14일 방문. 기계가 자주 멈춰 수리를 요청함.\n"
            "8. 사진관 K-05 상권 변화 (평가 기간)\n2026년 3월 25일 방문. 근처 셀프 사진관 개업으로 손님이 줄었음.")
    known = {"K-03", "K-08", "K-05"}
    head = "4. 키오스크 K-03 인화지 지연 (평가 기간)"
    assert ev.account_of("기계가 멈춤", "기계가 자주 멈춰 수리를 요청함.", text, head, known) == "K-08"
    assert ev.account_of("손님 감소", "근처 셀프 사진관 개업으로 손님이 줄었음.", text, head, known) == "K-05"
    assert ev.account_of("K-05 사례", "없는 인용", text, head, known) == "K-05"          # 요약에 적힌 코드가 먼저
    assert ev.account_of("요약", "없는 인용", text, head, known) == "K-03"               # 못 찾으면 제목
    assert ev.account_of("요약", "", "", "", known) is None


def test_synth_evidence_uses_training_rounds_same_type_and_cause_only():
    """가상 대상 근거는 학습 기간에서 같은 고객 유형, 같은 원인 코드가 붙은 응답 3~5개. 평가 기간 회차는 안 씀 (11/20)."""
    def row(i, code, ctype, rnd, cust):
        return {"item_id": f"R{i}", "text": f"글{i}", "customer_code": cust, "customer_type": ctype, "round": rnd,
                "codes": [{"code": code, "quote": f"글{i}"}]}

    K = "키오스크와 사진관"
    rows = [row(1, "C10", K, "1", "S-1"), row(2, "C10", K, "1", "S-1"), row(3, "C10", K, "2", "S-2"),
            row(4, "C10", K, "3", "S-3"),                        # 평가 회차
            row(5, "C11", K, "1", "S-4"), row(6, "C10", "기업과 제휴처", "1", "B-1"),
            row(7, "C10", K, "2", "S-5"), row(8, "C10", K, "1", "S-6"), row(9, "C10", K, "1", "S-7")]
    got = ev.synth_evidence(rows, "C10", K, {"3"})
    ids = [e["id"] for e in got]
    assert len(ids) == 5 and "R4" not in ids and "R5" not in ids and "R6" not in ids
    assert ids[:5] == ["R1", "R3", "R7", "R8", "R9"]                       # 고객이 겹치지 않게 먼저
    assert all(e["source"] == "설문 응답" for e in got)
    assert ev.synth_evidence(rows, "C99", K, {"3"}) == []


def test_demo_synth_targets_get_evidence_and_ai_is_not_forced_to_template(tmp_path):
    """거래처를 쓰지 않는 시험 설정이면 모든 평가 사례가 가상 대상으로 가고, 가상 대상은 학습 기간 근거를 받아
    AI 처방 고르기가 검사를 통과한다(기본 템플릿 대체 표시가 붙지 않음)."""
    import importlib.util

    from axagent.llm import LLM
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    store = Store(tmp_path / "d.sqlite")
    prov = demo_provider()
    runner = Runner(store, LLM(prov, db_path=tmp_path / "d.sqlite", cache=False), registry())
    rid = runner.start("survey", {"inputs": mod.write_files(tmp_path / "f", docs=True), "llm_mapping": False,
                                  "llm_provider": DEMO, "raw_dir": str(tmp_path / "raw"), "eval_ignore_accounts": True})
    runner.run(rid)
    for _ in range(4):
        runner.approve(rid, by="t")
    rep = store.get(rid, "eval_report")
    assert any("거래처를 쓰지 않음" in n for n in rep["notes"])
    rx_calls = [c for c in prov.calls if c["schema"] == "RxBatch" and re.search(r"^대상 C\d+ ", c["user"], re.M)]
    assert rx_calls and "<data" in rx_calls[0]["user"]                            # 가상 대상(B-201 사례)에 근거 글이 들어감
    assert not any(f["step"] == "evaluate" for f in rep["fallbacks"])


def test_synth_target_name_matches_model_echo():
    """11/22 16부 결정 4: 고정본 재생성(E·F·G)에서 평가용 가상 대상 이름이 '평가 C07 기업과 제휴처'였고, 실제 모델이
    머리줄의 '평가'를 빼고 'C07 기업과 제휴처 (거래처, 기업과 제휴처)'로 답해 두 번 다 이름 검사에 걸려 기본 템플릿이 됐다.
    이름은 원인과 유형만 두어, 모델이 머리줄을 그대로 옮겨도 맞는 대상으로 읽힌다."""
    from axagent.decide.names import match_target

    known = ["C07 기업과 제휴처"]
    assert match_target("C07 기업과 제휴처 (거래처, 기업과 제휴처)", known) == "C07 기업과 제휴처"
    assert match_target("대상 C07 기업과 제휴처 (거래처, 기업과 제휴처)", known) == "C07 기업과 제휴처"
    assert match_target("C07 기업과 제휴처", ["평가 C07 기업과 제휴처"]) is None      # 예전 이름이면 못 맞췄다
