"""다음 회차 설문 생성 (M14). 코드 검사, 고르기와 다시 쓰기, 응답 시간, 가설 문항, 검수(M12 틀), 받는 사람, 승인 ①."""

import pytest

from axagent.decide import questionnaire as qn
from axagent.decide.questionnaire import (
    B2B_SURVEY, B2C_SURVEY, CUT_TIME, DORMANT_SURVEY, INCLUDED, Material, QCandidate, QDraft, QDraftBatch, Question,
    check_question, fails,
)
from axagent.refdata import K, load_refdata

REF = load_refdata()


def c(text, qtype="객관식", options=("있음", "없음", "모르겠음"), form=None, option_codes=None):
    form = form if form is not None else (qn.PLAIN_FORM if qtype == "객관식" else qn.MULTI_FORM if qtype == qn.MULTI else "")
    return QCandidate(text=text, qtype=qtype, form=form, options=list(options),
                      option_codes=option_codes if option_codes is not None else [[] for _ in options], cause_codes=[])


def kinds(res):
    return [h.kind for h in res.hits]


# --------------------------------------------------------------------------- 코드 검사


def test_two_question_marks_rewrite_but_and_is_only_warning():
    r = check_question(c("필름은 어디서 사나요? 얼마나 자주 사나요?"), B2C_SURVEY, REF, [])
    assert "한 문항에 둘(물음표 둘)" in kinds(r) and fails(r)
    r = check_question(c("필름 가격 및 구매처는 어떻게 느끼시나요?"), B2C_SURVEY, REF, [])
    assert "한 문항에 둘일 수 있음" in kinds(r) and not fails(r)          # '및'은 경고 하나라 통과


def test_forty_chars_counts_question_only_not_options():
    long_opts = ["한 달에 한 번보다 적게 필름을 샀어요", "한 달에 두세 번 정도 필름을 샀어요", "모르겠어요"]
    assert not fails(check_question(c("최근 한 달 동안 필름을 몇 번 사셨나요?", options=long_opts), B2C_SURVEY, REF, []))
    r = check_question(c("최근 한 달 동안 매장 근처에서 인스탁스 필름을 사려다가 못 산 적이 몇 번이나 있었나요?"),
                       B2C_SURVEY, REF, [])
    assert "질문 40자 넘음" in kinds(r) and fails(r)


def test_tone_by_customer_type():
    assert "개인 고객 설문 말투(해요체)" in kinds(check_question(c("최근 한 달 동안 필름을 사셨습니까?"), B2C_SURVEY, REF, []))
    assert "거래처 설문 말투(합쇼체)" in kinds(check_question(c("최근 한 달 동안 인화지가 늦었나요?"), B2B_SURVEY, REF, []))
    assert not fails(check_question(c("최근 한 달 동안 인화지가 늦게 온 적이 있습니까?"), B2B_SURVEY, REF, []))
    r = check_question(c("불편했던 점을 적어 주세요.", "짧은 주관식", ()), B2C_SURVEY, REF, [])
    assert "새 문항 주관식" in kinds(r) and fails(r)          # 11/20: 새 문항은 객관식, 자유 의견은 코드가 끝에 하나만


def test_banned_leading_and_style_checker_apply():
    r = check_question(c("본사 응대에 불편하지 않으셨나요?"), B2C_SURVEY, REF, [])
    assert any(k.startswith("금지 표현") for k in kinds(r)) and fails(r)
    r = check_question(c("귀하는 필름을 얼마나 사시나요?"), B2C_SURVEY, REF, [])
    assert "딱딱한 호칭" in kinds(r)


def test_overlap_with_existing_questions():
    exist = ["최근 3개월 동안 인스탁스로 몇 번 정도 찍으셨나요?"]
    r = check_question(c("최근 3개월 동안 인스탁스로 몇 번 찍으셨나요?"), B2C_SURVEY, REF, exist)
    assert "기존 문항과 겹침" in kinds(r) and fails(r)
    assert not fails(check_question(c("최근 한 달 동안 필름을 몇 팩 사셨나요?"), B2C_SURVEY, REF, exist))


def test_option_shapes():
    assert "척도 선택지 모양" in kinds(check_question(c("필름 가격은 어떻게 느끼시나요?", "척도", ("싸다", "비싸다")),
                                                    B2C_SURVEY, REF, []))
    assert not fails(check_question(c("필름 가격은 어떻게 느끼시나요?", "척도", ("1 매우 부담", "2", "3", "4", "5 부담 없음")),
                                    B2C_SURVEY, REF, []))
    assert "객관식 선택지" in kinds(check_question(c("필름은 어디서 사나요?", options=("마트", "마트")), B2C_SURVEY, REF, []))


# --------------------------------------------------------------------------- 고르기, 다시 쓰기, 시간, 가설


def mat(mid, kind=qn.HYPOTHESIS, survey=B2B_SURVEY, codes=("C07",)):
    return Material(mid=mid, kind=kind, survey=survey, target_type="기업과 제휴처", text="하객이 많으면 필름이 모자람",
                    cause_codes=list(codes))


def test_first_passing_candidate_then_one_rewrite_then_needs_check():
    calls = []

    def ask(text):
        calls.append(text)
        if len(calls) == 1:
            return QDraftBatch(drafts=[
                QDraft(material_id="H1", candidates=[c("하객이 많을 때 필름이 모자랐나요?"),                 # 말투 틀림
                                                     c("최근 행사에서 필름이 모자란 적이 있습니까?")]),
                QDraft(material_id="H2", candidates=[c("행사 템플릿이 필요하나요?"), c("템플릿이 있나요?")])], note="")
        return QDraftBatch(drafts=[QDraft(material_id="H2", candidates=[c("행사용 템플릿이 필요합니까?")])], note="")

    qs, meta = qn.build_questions([mat("H1"), mat("H2", codes=("C09",))], ref=REF, ask=ask,
                                  existing={B2B_SURVEY: [], B2C_SURVEY: [], DORMANT_SURVEY: [], qn.SEGMENT_SURVEY: []})
    by = {q.material: q for q in qs}
    assert by["H1"].text == "최근 행사에서 필름이 모자란 적이 있습니까?" and not by["H1"].rewritten
    assert by["H2"].rewritten and "말투" in " ".join(by["H2"].hits_first) and len(calls) == 2
    assert "지난 후보에서 걸린 것" in calls[1] and "재료 H1" not in calls[1]

    def bad(text):
        return QDraftBatch(drafts=[QDraft(material_id="H1", candidates=[c("행사에서 필름이 모자랐나요?")])], note="")

    qs, meta = qn.build_questions([mat("H1")], ref=REF, ask=bad, existing={B2B_SURVEY: [], B2C_SURVEY: [],
                                                                          DORMANT_SURVEY: [], qn.SEGMENT_SURVEY: []})
    assert qs == [] and meta["needs_check"] == ["H1"]


def q(qid, survey, seconds, priority, fixed=False, material=""):
    return Question(qid=qid, survey=survey, text=qid, qtype="객관식", source="x", seconds=seconds, priority=priority,
                    fixed=fixed, material=material)


def test_time_cap_from_thresholds_drops_low_priority_first():
    cap = qn.time_cap(B2B_SURVEY, REF)
    assert cap == REF.th.int(K.SURVEY_MAX_MIN_FIELD) * 60 == 300                # 거래처 설문은 현장 5분
    qs = [q("Q1", B2B_SURVEY, 230, 0, fixed=True), q("N1", B2B_SURVEY, 30, 1, material="H1"),
          q("N2", B2B_SURVEY, 30, 2), q("N3", B2B_SURVEY, 30, 2), q("N4", B2B_SURVEY, 30, 1, material="H2")]
    notes = qn.fit_time(qs, REF)
    assert {x.qid for x in qs if x.status == CUT_TIME} == {"N2", "N3"}     # 반복된 원인 문항부터
    assert "N3" in notes[0] and "N2" in notes[1]                           # 같은 우선순위면 뒤에 붙은 것부터
    assert all(x.status == INCLUDED for x in qs if x.qid in ("Q1", "N1", "N4")) and len(notes) == 2


def test_hypothesis_without_question_is_reported():
    m = [mat("H1"), mat("H2")]
    qs = [q("N1", B2B_SURVEY, 10, 1, material="H1")]
    assert qn.coverage(m, qs) == ["H2"]
    qs[0].status = CUT_TIME
    assert qn.coverage(m, qs) == ["H1", "H2"]


# --------------------------------------------------------------------------- 받는 것


def test_m8_hypotheses_are_used_as_is_and_capped():
    cands = [{"id": f"H{i}", "target": "B-04", "kind": "거래처", "text": f"가설 {i}", "cause_codes": ["C09"],
              "evidence_ids": ["R:1"]} for i in range(1, 8)]
    got = qn.hypotheses_from_m8(cands, REF, customers={"B-04": "기업과 제휴처"}, evidence_text={"R:1": "템플릿이 없어요"})
    assert [m.mid for m in got] == ["H1", "H2", "H3", "H4", "H5"] and got[0].examples == ["템플릿이 없어요"]
    seg = qn.hypotheses_from_m8([{"id": "H1", "target": "개인 고객", "kind": "세그먼트", "text": "가격 부담 확인",
                                  "cause_codes": ["C03"]}], REF, customers={}, evidence_text={})
    assert seg[0].survey == qn.SEGMENT_SURVEY and seg[0].target_type == "개인 고객"


def test_llm_picks_hypotheses_only_when_m8_has_none():
    pool = [mat(f"R-C0{i}-B2B", kind=qn.REPEATED, codes=(f"C0{i}",)) for i in range(1, 8)]

    class Out:
        picks = [type("P", (), {"candidate_id": "R-C03-B2B"})(), type("P", (), {"candidate_id": "R-C05-B2B"})(),
                 type("P", (), {"candidate_id": "R-C01-B2B"})()]

    got = qn.choose_hypotheses(pool, REF, lambda text: Out())
    assert [m.cause_codes[0] for m in got] == ["C01", "C03", "C05"] and [m.mid for m in got] == ["H1", "H2", "H3"]
    assert all(m.kind == qn.HYPOTHESIS for m in got)
    assert len(qn.choose_hypotheses(pool, REF, None)) == REF.th.int(K.HYPOTHESES_MIN)    # LLM 없으면 앞에서부터


def test_repeated_pain_becomes_material_for_b2b_survey():
    """S05. 하객 사진용 필름이 모자라다는 애로가 두 회차에 반복되면 거래처 설문의 새 문항 재료가 된다."""
    res = [{"customer_code": "B-05", "customer_type": "기업과 제휴처", "round": "1", "text": "하객이 많으면 필름이 모자라요",
            "codes": [{"code": "C07"}]},
           {"customer_code": "B-05", "customer_type": "기업과 제휴처", "round": "2", "text": "또 필름이 모자랐어요",
            "codes": [{"code": "C07"}]},
           {"customer_code": "P-1", "customer_type": "개인 고객", "round": "1", "text": "기타", "codes": [{"code": "C99"}]},
           {"customer_code": "P-2", "customer_type": "개인 고객", "round": "1", "text": "기타", "codes": [{"code": "C99"}]}]
    got = qn.repeated_causes(res, REF, covered=set())
    assert [(m.mid, m.survey) for m in got] == [("R-C07-B2B", B2B_SURVEY)] and "필름이 모자라" in got[0].examples[0]
    assert qn.repeated_causes(res, REF, covered={("C07", B2B_SURVEY)}) == []         # 가설로 다루면 뺌


def test_core_questions_kept_unchanged_and_storage_question_always_in_b2c():
    rows = {"1": [{"question_id": "Q1", "customer_type": "개인 고객"}, {"question_id": "Q7", "customer_type": "개인 고객"}],
            "2": [{"question_id": "Q1", "customer_type": "개인 고객"}]}
    core = qn.core_questions(rows, ["1", "2"], {("2", "Q1"): "척도"}, REF)
    assert [(x.qid, x.fixed, x.text) for x in core[B2C_SURVEY]] == [("Q1", True, "회사 문항 Q1 (문구 그대로)")]
    s = qn.storage_question(REF)
    assert s.qid == "DS03" and s.survey == B2C_SURVEY and s.fixed and "어디에 두시나요" in s.text


def test_recipients_only_with_consent():
    customers = {"S-1": "키오스크와 사진관", "P-1": "개인 고객", "P-2": "개인 고객", "P-3": "개인 고객"}
    rec = qn.recipients(customers=customers, consent={"P-1", "P-3"}, dormant=["P-2", "P-3"], segment_targets=[],
                        surveys={B2B_SURVEY, B2C_SURVEY, DORMANT_SURVEY})
    assert rec[B2C_SURVEY]["count"] == 2 and rec[B2C_SURVEY]["excluded_no_consent"] == 1
    assert rec[DORMANT_SURVEY]["codes"] == ["P-3"] and rec[B2B_SURVEY]["consent_needed"] is False


def test_dormant_rule_uses_threshold_days():
    orders = [{"customer_code": "P-1", "order_date": "2026-03-01"}, {"customer_code": "P-2", "order_date": "2025-10-01"}]
    got = qn.dormant_customers(orders, {"P-1": "개인 고객", "P-2": "개인 고객", "P-3": "개인 고객"}, REF)
    assert got == ["P-2", "P-3"]                                                        # 90일보다 앞섰거나 주문 없음


def test_draft_prompt_puts_company_questions_first():
    sp = qn.system_prompt(REF, [{"text": "1. 최근 한 달 인화지 주문 후 받기까지 며칠 걸렸나요?"}])
    assert sp.startswith("[공통 원칙]") and "[개인 고객 설문]" in sp and "[거래처 설문]" in sp
    assert sp.index("회사 문항: 최근 한 달 인화지") < sp.index("나쁜 예")


# --------------------------------------------------------------------------- 검수 (M12 틀을 다시 씀)


def _rev(target, verdict, *issues):
    from axagent.decide.review import Review, ReviewBatch

    return ReviewBatch(reviews=[Review(target=target, verdict=verdict, issues=list(issues))], note="")


def _issue(kind, sentence):
    from axagent.decide.review import Issue

    return Issue(kind=kind, action_id="", sentence=sentence, evidence_ids=[], note="")


def test_review_reuses_m12_frame_with_survey_kinds():
    from axagent.decide.review import FIXED, NEEDS_CHECK, run_review_items

    q1 = Question(qid="N1", survey=B2C_SURVEY, text="필름 가격과 구매처는 괜찮으신가요?", qtype="객관식",
                  options=["네", "아니요"], source=qn.HYPOTHESIS, material="H1")
    answers = iter([_rev("N1", "반려", _issue(qn.DOUBLE, "- 문항: 필름 가격과 구매처는 괜찮으신가요?")),
                    _rev("N1", "통과")])

    def revise(rejected):
        assert rejected["N1"][0]["sentence"] == "필름 가격과 구매처는 괜찮으신가요?"      # 꼬리표를 떼고 대조
        q1.text = "필름 가격은 어떻게 느끼시나요?"
        return [q1]

    out, log = run_review_items([q1], qn.review_spec(), ask=lambda t: next(answers), revise=revise, max_revisions=1)
    assert out[0].review["status"] == FIXED and out[0].review["before"].startswith("필름 가격과 구매처")

    q2 = Question(qid="N2", survey=B2C_SURVEY, text="필름을 어디서 사나요?", qtype="객관식", options=["마트", "온라인"],
                  source=qn.HYPOTHESIS)
    out, log = run_review_items([q2], qn.review_spec(), ask=lambda t: _rev("Z9", "통과"), revise=lambda r: [],
                                max_revisions=1)
    assert out[0].review["status"] == NEEDS_CHECK and log["not_reviewed"] == ["N2"]      # 답이 없으면 검토 안 됨


def test_survey_review_rejects_only_with_survey_kinds():
    from axagent.decide.review import Review, validate_issues

    q1 = Question(qid="N1", survey=B2C_SURVEY, text="필름을 어디서 사나요?", qtype="객관식", options=["마트"], source="x")
    ok, dropped = validate_issues(Review(target="N1", verdict="반려", issues=[_issue("대구", "필름을 어디서 사나요?")]),
                                  q1, qn.review_spec())
    assert not ok and "정해진 사유가 아님" in dropped[0]


# --------------------------------------------------------------------------- 파이프라인과 승인 ①


def test_demo_waits_for_lead_approval_with_questionnaire(tmp_path, monkeypatch):
    import importlib.util

    from streamlit.testing.v1 import AppTest

    from axagent.review import roles
    from axagent.review.cards import ApprovalCard, card_key
    from axagent.state import Store

    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rid = next(m[1] for m in mod.seed(tmp_path / "d.sqlite", tmp_path / "demo") if m[0] == "F")   # 승인 ① 대기
    store = Store(tmp_path / "d.sqlite")
    assert store.pending_approval(rid)["approver"] == roles.LEAD
    card = ApprovalCard.model_validate(store.get(rid, card_key("questionnaire")))
    assert card.kind == "questionnaire" and card.approver == roles.LEAD
    log = store.get(rid, "questionnaire_log")
    assert log["hypothesis_source"] == "M8 D1 가설" and log["recipients"][B2C_SURVEY]["consent_needed"]
    # 시연 F의 가설 H1(B-202, 제휴처, C08+C16): 가장 위 가설이라 C08의 사실·정도 문항(AI가 씀)이 승인 ① 화면에 보인다.
    # C08은 원인 문항 선택지에도 있다('왜'는 원인 문항, 정도는 가설 문항). C16은 묻지 않음
    plan = {r["hypothesis"]: r for r in card.extra["hypothesis_plan"]}
    assert plan["H1"]["covered"] == ["C08"] and plan["H1"]["status"] == qn.BY_QUESTION and plan["H1"]["question"]
    qs = store.get(rid, "questionnaire")
    assert any(x["qid"] == "DS03" for x in qs) and all(x["fixed"] for x in qs if x["source"] == qn.CORE)
    cq = next(x for x in qs if x["qid"] == "CQ-B2B-P")
    assert cq["option_reasons"][0] == "가설 H1" and cq["options"][0] == "행사가 줄어서" and cq["shuffle"]
    fact = next(x for x in qs if x["qid"] == plan["H1"]["question"])
    assert fact["fact_code"] == "C08" and fact["target_types"] == ["기업과 제휴처"] and not fact["fixed"]
    assert [j.key for j in card.judgments] == [fact["qid"]]                      # AI가 쓴 문항이 판단 목록에
    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "d.sqlite"))

    def inbox():
        from axagent.ui import inbox as ib

        ib.render()

    at = AppTest.from_function(inbox, default_timeout=30)
    at.session_state["user_role"] = roles.LEAD
    at.session_state["inbox_choice"] = store.pending_approval(rid)["id"]   # 영업 팀장 몫에 승인 ② 실행(E)도 있음
    at.run()
    assert not at.exception
    assert any(h.value == "다음 회차 설문 배포 (승인 ①)" for h in at.subheader)
    assert any("개인 고객 설문" in m.value and "받는 사람" in m.value for m in at.markdown)
    text = " ".join(m.value for m in at.markdown)
    assert "원인 문항 선택지" in text and "가설 처리" in text                     # 선택지 이유와 가설 처리 표
    reasons = [df.value for df in at.dataframe if "고른 이유" in df.value.columns]
    assert reasons and "가설 H1" in set(reasons[0]["고른 이유"])


def test_lead_approval_finishes_run(tmp_path):
    import importlib.util

    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rid = next(m[1] for m in mod.seed(tmp_path / "d.sqlite", tmp_path / "demo") if m[0] == "F")   # 승인 ① 대기
    runner = Runner(Store(tmp_path / "d.sqlite"), LLM(demo_provider(), db_path=tmp_path / "d.sqlite", cache=False),
                    registry())
    assert runner.approve(rid, by="팀장")["status"] == "done"


@pytest.mark.parametrize("survey", [B2C_SURVEY, B2B_SURVEY])
def test_demo_draft_responder_passes_checks(survey):
    from axagent.llm.demo import _qdraft

    m = Material(mid="H1", kind=qn.HYPOTHESIS, survey=survey, target_type="x", text="(원인 후보: C07 행사 중 필름 부족)",
                 cause_codes=["C07"])
    out = QDraftBatch.model_validate(_qdraft(qn.system_prompt(REF, []), qn.material_block(m, []), QDraftBatch))
    first, second = out.drafts[0].candidates
    assert first.form == qn.COUNT_FORM and "필름이 떨어진 적이 몇 번" in first.text   # 11/20 셋째: C07의 정도 문항
    for cand in (first, second):
        assert not fails(check_question(cand, survey, REF, [])), check_question(cand, survey, REF, []).summary()
        assert qn.material_hits(cand, m) == []


def test_scale_options_in_one_cell_are_split():
    """실제 시험에서 gpt-5-mini가 척도 선택지를 한 칸에 '1 전혀 없음;2;3;4;5 매우 높음'으로 몰아 써 걸린 일 때문."""
    from axagent.decide.questionnaire import norm_options

    assert norm_options(["1 전혀 없음;2;3;4;5 매우 높음"]) == ["1 전혀 없음", "2", "3", "4", "5 매우 높음"]
    r = check_question(c("다음 달 기기 반납 가능성은 어느 정도입니까?", "척도", ("1 전혀 없음;2;3;4;5 매우 높음",)),
                       B2B_SURVEY, REF, [])
    assert not fails(r)


# --------------------------------------------------------------------------- 선택지 검사 (11/20)


def test_wrong_noun_forms_in_options():
    r = check_question(c("최근 3개월 방문 수는 그 전 3개월과 비교해 어떻습니까?", options=("줄음", "비슷함", "늘음")),
                       B2B_SURVEY, REF, [])
    assert "선택지 틀린 명사형" in kinds(r) and fails(r)
    assert "'줄음' 대신 '줄었음'" in r.summary()
    r = check_question(c("최근 3개월 동안 찍을 일이 어땠나요?", options=("약간 줄음", "보통")), B2C_SURVEY, REF, [])
    assert "선택지 틀린 명사형" in kinds(r)


def test_mixed_option_endings():
    r = check_question(c("최근 3개월 동안 손님 수는 어떻습니까?", options=("줄었다", "비슷하다", "모르겠음")), B2B_SURVEY, REF, [])
    assert "선택지 끝맺음 섞임" in kinds(r) and fails(r)
    r = check_question(c("최근 3개월 동안 필름을 샀나요?", options=("샀어요", "안 샀어요", "모르겠음")), B2C_SURVEY, REF, [])
    assert "선택지 끝맺음 섞임" in kinds(r)
    ok = check_question(c("최근 3개월 동안 필름을 몇 번 샀나요?", options=("없음", "1번", "2~3번", "4번 이상", "모르겠음")),
                        B2C_SURVEY, REF, [])
    assert "선택지 끝맺음 섞임" not in kinds(ok) and not fails(ok)          # 숫자는 어느 꼴과도 섞여도 됨


def test_overlapping_existence_and_frequency_options():
    r = check_question(c("최근 3개월 동안 사진을 인화한 적이 있나요?", options=("있음", "가끔", "없음", "모르겠음")),
                       B2C_SURVEY, REF, [])
    assert "겹치는 선택지" in kinds(r) and fails(r)
    assert not fails(check_question(c("최근 3개월 동안 사진을 몇 번 인화했나요?", options=("없음", "1번", "2~3번", "4번 이상")),
                                    B2C_SURVEY, REF, []))


def test_survey_review_has_sensitive_and_awkward_kinds():
    from axagent.decide.review import Review, validate_issues

    assert qn.SENSITIVE in qn.REVIEW_KINDS and qn.AWKWARD in qn.REVIEW_KINDS
    q1 = Question(qid="N1", survey=B2B_SURVEY, text="지난달 필름 한 팩 평균 마진은 얼마였습니까?", qtype="객관식",
                  options=["0원 이하", "1~499원"], source="x")
    ok, _ = validate_issues(Review(target="N1", verdict="반려", issues=[_issue(qn.SENSITIVE, "지난달 필름 한 팩 평균 마진은 얼마였습니까?")]),
                            q1, qn.review_spec())
    assert ok and "답하기 곤란한 질문" in qn.REVIEW_SYSTEM and "최근 3개월 전보다 방문 수가 줄었습니까?" in qn.REVIEW_SYSTEM


def test_writer_defaults_to_gpt5_on_openai_and_falls_back(tmp_path, monkeypatch):
    """설문 쓰는 모델 기본값은 gpt-5. 실패하면 기본 모델로 한 번 넘어가고 기록한다."""
    import importlib.util

    from axagent.config import Settings
    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    monkeypatch.setenv("AX_LLM_PROVIDER", "openai")
    monkeypatch.delenv("AX_STEP_MODEL", raising=False)
    assert Settings().step_models["questionnaire"] == "gpt-5"

    class Flaky:
        def __init__(self):
            self.p, self.model, self.name, self.seen = demo_provider(), "fake-demo", "fake-demo", []

        def structured(self, *, system, user, schema, model=None, effort=None, max_output_tokens=None):
            self.seen.append((schema.__name__, model))
            if schema.__name__ == "QDraftBatch" and model == "gpt-5":
                raise TimeoutError("쓰는 모델 응답 시간 초과")
            return self.p.structured(system=system, user=user, schema=schema, model=model, effort=effort)

    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    prov = Flaky()
    store = Store(tmp_path / "d.sqlite")
    llm = LLM(prov, db_path=tmp_path / "d.sqlite", cache=False, retries=0, step_models={"questionnaire": "gpt-5"})
    runner = Runner(store, llm, registry())
    rid = runner.start("survey", {"inputs": mod.write_files(tmp_path / "f"), "llm_mapping": False,
                                  "llm_provider": "fake-demo", "raw_dir": str(tmp_path / "raw"),
                                  "questionnaire_fallback_model": "gpt-5-mini"})
    runner.run(rid)
    for _ in range(4):                                  # 매핑, 데이터 판정, 원인 코딩, 처방 실행(승인 ②)
        run = runner.approve(rid, by="t")
    assert run["current_step"] == "questionnaire", run.get("error")
    log = store.get(rid, "questionnaire_log")["draft"]
    assert log["writer"] == "gpt-5" and log["fallbacks"][0]["to"] == "gpt-5-mini"
    assert ("QDraftBatch", "gpt-5-mini") in prov.seen and store.get(rid, "questionnaire")


# --------------------------------------------------------------------------- 승인 ①에서 사람이 고치기 (11/20)


def _demo_run(tmp_path):
    import importlib.util

    from axagent.state import Store

    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rid = next(m[1] for m in mod.seed(tmp_path / "d.sqlite", tmp_path / "demo") if m[0] == "F")   # 승인 ① 대기
    return Store(tmp_path / "d.sqlite"), rid          # 시연 F에는 AI가 쓴 사실·정도 문항이 하나 있다


def test_lead_edit_reruns_code_checks_only_and_is_logged(tmp_path):
    from axagent.ui import data

    store, rid = _demo_run(tmp_path)
    calls_before = len(store.events(rid))
    new = next(q for q in store.get(rid, "questionnaire") if not q["fixed"])
    assert new["survey"] == B2B_SURVEY                                            # 합쇼체 설문
    e = data.save_questionnaire_edit(store, rid, new["qid"], "최근 3개월 동안 행사 수가 줄었습니까?",
                                     "줄음 / 비슷함 / 모르겠음", "김팀장", form=qn.PLAIN_FORM)
    assert e["fails"] and any("선택지 틀린 명사형" in c for c in e["check"])
    assert any("유도형 변화 질문" in c for c in e["check"])                         # 문체 패턴도 다시 봄
    q = next(x for x in store.get(rid, "questionnaire") if x["qid"] == new["qid"])
    assert q["edited_by"] == "김팀장" and q["text"].startswith("최근 3개월 동안 행사 수가") and q["human_check"]
    e2 = data.save_questionnaire_edit(store, rid, new["qid"], "최근 3개월 행사 수는 그 전 3개월과 비교해 어떻습니까?",
                                      "줄었음 / 비슷함 / 늘었음 / 모르겠음", "김팀장", form=qn.PLAIN_FORM)
    assert not e2["fails"]
    log = store.get(rid, "questionnaire_edits")
    assert [x["by"] for x in log] == ["김팀장", "김팀장"] and log[0]["before"]["text"] == new["text"]
    assert any(ev["kind"] == "edited" and ev["step"] == "questionnaire" for ev in store.events(rid)[calls_before:])


def test_fixed_questions_cannot_be_edited_and_no_llm_review(tmp_path, monkeypatch):
    import axagent.decide.review as rv
    from axagent.ui import data

    store, rid = _demo_run(tmp_path)
    monkeypatch.setattr(rv, "review_items", lambda *a, **k: (_ for _ in ()).throw(AssertionError("LLM 검수 호출")))
    fixed = next(q for q in store.get(rid, "questionnaire") if q["fixed"])
    with pytest.raises(ValueError, match="바꾸지 않는 문항"):
        data.save_questionnaire_edit(store, rid, fixed["qid"], "아무 문항인가요?", "", "김팀장")
    new = next(q for q in store.get(rid, "questionnaire") if not q["fixed"])
    data.save_questionnaire_edit(store, rid, new["qid"], new["text"], " / ".join(new["options"]), "김팀장")


def test_inbox_lets_lead_edit_question(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from axagent.review import roles

    store, rid = _demo_run(tmp_path)
    aid = store.pending_approval(rid)["id"]
    new = next(q for q in store.get(rid, "questionnaire") if not q["fixed"])
    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "d.sqlite"))

    def inbox():
        from axagent.ui import inbox as ib

        ib.render()

    at = AppTest.from_function(inbox, default_timeout=30)
    at.session_state["user_role"] = roles.LEAD
    at.session_state["user_name"] = "김팀장"
    at.session_state["inbox_choice"] = aid
    at.run()
    at.text_input(key=f"qe_text:{aid}:{new['qid']}").input("최근 3개월 행사 수는 그 전 3개월과 비교해 어떻습니까?")
    at.text_input(key=f"qe_opt:{aid}:{new['qid']}").input("줄었음 / 비슷함 / 늘었음 / 모르겠음")
    at.button(key=f"qe_save:{aid}:{new['qid']}").click().run()
    assert not at.exception
    q = next(x for x in store.get(rid, "questionnaire") if x["qid"] == new["qid"])
    assert q["edited_by"] == "김팀장" and q["options"] == ["줄었음", "비슷함", "늘었음", "모르겠음"]
