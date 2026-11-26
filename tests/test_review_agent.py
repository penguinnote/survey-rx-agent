"""검토 에이전트 (M12). 반려 검사, M9와 M10으로 되돌리기, 한 번 수정 뒤 '확인 필요', 캐시 끄기, 화면."""

from datetime import date

from axagent.decide.card import CardBatch, CardText, build_cards, write_cards
from axagent.decide.prescribe import AI, Assumptions, Pick, Target, make_prescriptions
from axagent.decide.review import (
    ACTION_MISMATCH, FIXED, METAPHOR, NEEDS_CHECK, PARALLEL, PASSED, REASON_MISMATCH, TO_M9, TO_M10, Issue,
    Review, ReviewBatch, review_block, run_review, validate,
)
from axagent.refdata import K, load_refdata

REF = load_refdata()
TODAY = date(2026, 11, 20)


def acc(code="K-03", causes=("C10",)):
    return Target(target=code, kind="거래처", customer_type="키오스크와 사진관", decision="처방 확정",
                  cause_codes=list(causes), current=350.0, expected=855.0, dropped=True, table="devices",
                  sources=["설문 응답", "영업 메모"], evidence_ids=["R:1", "M:1"],
                  evidence=[{"id": "R:1", "source": "설문 응답", "text": "인화지 주문하면 열흘 넘게 걸려요"},
                            {"id": "M:1", "source": "영업 메모", "text": "인화지 재고 바닥"}])


def card_for(t, actions, situation="인화지 공급 지연 응답", reason="인화지 지연 응답 근거"):
    rx = make_prescriptions(AI, [Pick(target=t.target, action_ids=actions)], {t.target: t}, REF, [], Assumptions(REF),
                            TODAY, {})
    c = build_cards([p.model_dump() for p in rx], [t], REF, segment_info={})[0]
    c.situation, c.reason = situation, reason
    for a in c.actions:
        a.line = f"{a.name} 제안"
    return c


def issue(kind, sentence, action_id="", ev=("R:1",)):
    return Issue(kind=kind, action_id=action_id, sentence=sentence, evidence_ids=list(ev), note="")


def test_threshold_is_one_revision():
    assert REF.th.int(K.MAX_REVISIONS) == 1


def test_review_input_has_card_actions_and_evidence_but_not_who_proposed():
    t = acc()
    c = card_for(t, ["A11"])
    block = review_block(c, t, REF)
    assert "카드 글" in block and 'id="card-K-03"' in block and 'id="R:1"' in block
    assert "A11 발주 주기 조정 (적용 원인 C10" in block and "C10 소모품 공급 지연" in block
    assert "AI" not in block.split("카드 글")[0] and "제안 ·" not in block


def test_validate_drops_issues_not_grounded_in_card_or_evidence():
    t = acc()
    c = card_for(t, ["A11"])
    r = Review(target="K-03", verdict="반려", issues=[
        issue(REASON_MISMATCH, "카드에 없는 문장"),
        issue(ACTION_MISMATCH, "발주 주기 조정 제안", action_id="A14"),
        issue(PARALLEL, "인화지 공급 지연 응답", ev=("R:99",)),
        issue("말투", "인화지 공급 지연 응답"),
        issue(REASON_MISMATCH, "인화지 지연 응답 근거")])
    ok, dropped = validate(r, c, t)
    assert [i.sentence for i in ok] == ["인화지 지연 응답 근거"]
    assert any("문제 문장이 카드 글에 없음" in d for d in dropped)
    assert any("카드에 없는 액션 'A14'" in d for d in dropped)
    assert any("근거가 아닌 글 ID R:99" in d for d in dropped) and any("정해진 사유가 아님" in d for d in dropped)


def _asker(*answers):
    calls = []

    def ask(text):
        calls.append(text)
        return answers[min(len(calls), len(answers)) - 1]

    return ask, calls


def _rev(target, verdict, *issues):
    return ReviewBatch(reviews=[Review(target=target, verdict=verdict, issues=list(issues))], note="")


def test_action_mismatch_goes_to_m9_then_passes():
    """원인과 맞지 않는 액션(인화지 지연에 기기 추가 설치)은 M9로 되돌려 다시 고르고, 다시 검토에서 통과."""
    t = acc()
    c = card_for(t, ["A14"])
    ask, calls = _asker(_rev("K-03", "반려", issue(ACTION_MISMATCH, "기기 추가 설치 제안", action_id="A14")),
                        _rev("K-03", "통과"))
    seen = {}

    def revise(rejected):
        seen.update(rejected)
        return [card_for(t, ["A11"])]                 # M9가 A14를 빼고 A11을 고른 결과

    out, log = run_review([c], {"K-03": t}, REF, ask=ask, revise=revise, max_revisions=1)
    r = out[0].review
    assert r["status"] == FIXED and r["route"] == TO_M9 and r["before_actions"] == ["A14"]
    assert r["after_actions"] == ["A11"] and "A14" in r["before"] and "A11" in r["after"]
    assert seen["K-03"][0]["action_id"] == "A14" and calls[1].startswith("다시 검토")
    assert log["status"] == {PASSED: 0, FIXED: 1, NEEDS_CHECK: 0}


def test_second_rejection_goes_to_person():
    """한 번 되돌린 뒤에도 반려면 더 고치지 않고 '확인 필요'."""
    t = acc()
    c = card_for(t, ["A11"], reason="손님은 줄고 경쟁은 늘고")
    bad = _rev("K-03", "반려", issue(PARALLEL, "손님은 줄고 경쟁은 늘고"))
    ask, calls = _asker(bad, bad, bad)
    revised = []

    def revise(rejected):
        revised.append(dict(rejected))
        return [c]

    out, _ = run_review([c], {"K-03": t}, REF, ask=ask, revise=revise, max_revisions=1)
    assert len(calls) == 2 and len(revised) == 1                                # 한 번만 되돌림
    assert out[0].review["status"] == NEEDS_CHECK and out[0].review["route"] == TO_M10
    assert out[0].checks[-1].startswith(NEEDS_CHECK) and "대구" in out[0].checks[-1]


def test_rejection_without_valid_issue_counts_as_pass():
    t = acc()
    c = card_for(t, ["A11"])
    ask, calls = _asker(_rev("K-03", "반려", issue(METAPHOR, "카드에 없는 비유")))
    out, _ = run_review([c], {"K-03": t}, REF, ask=ask, revise=lambda r: [], max_revisions=1)
    h = out[0].review["rounds"][0]
    assert out[0].review["status"] == PASSED and len(calls) == 1
    assert any("받아 줄 지적이 없어 통과" in d for d in h["dropped"])


def test_m10_rewrite_gets_review_reason():
    """M10으로 되돌릴 때 카드 글 쓰기 입력에 반려 사유가 붙는다."""
    t = acc()
    c = card_for(t, ["A11"])
    calls = []

    def ask(text):
        calls.append(text)
        return CardBatch(cards=[CardText(target="K-03", situation="인화지 공급 지연 응답",
                                         action_lines=[{"action_id": "A11", "text": "발주 주기 조정"}],
                                         reason='근거 "인화지 주문하면 열흘 넘게 걸려요" 기준')], note="")

    write_cards([c], {"K-03": t}, ref=REF, ask=ask, feedback={"K-03": "- 이유와 근거 불일치: '인화지 지연 응답 근거'"})
    assert "검토 반려 사유" in calls[0] and "이유와 근거 불일치" in calls[0] and c.reason.startswith("근거")


def test_m9_repick_excludes_rejected_action():
    from axagent.decide.prescribe import RxBatch, RxPick, run_batch

    t = acc()
    calls = []

    def ask(text):
        calls.append(text)
        return RxBatch(picks=[RxPick(target="K-03", action_ids=["A11"], reason="공급 지연에 발주 주기", case_ids=[],
                                     evidence_ids=["R:1"], second_evidence_ids=[])], note=""), {"model_calls": 1}

    r = run_batch(0, [t], ref=REF, cases=[], asm=Assumptions(REF), today=TODAY, type_avg={}, ask=ask,
                  exclude={"K-03": {"A12"}}, feedback={"K-03": "- 근거와 액션 불일치: '방문 점검' (액션 A12)"})
    assert "- A12 " not in calls[0] and "검토 반려 사유" in calls[0] and r.picks["K-03"].action_ids == ["A11"]


def test_review_step_turns_cache_off(tmp_path, monkeypatch):
    """판정 단계는 캐시를 쓰지 않는다. 캐시를 켠 LLM에서도 검토 단계는 같은 입력마다 모델을 부른다."""
    import axagent.pipelines.survey as sv
    from axagent.llm import LLM, FakeProvider

    p = FakeProvider(responders={"ReviewBatch": {"reviews": [], "note": ""}})
    llm = LLM(p, db_path=tmp_path / "c.sqlite", cache=True)
    for _ in range(2):
        llm.structured(ReviewBatch, system="s", user="u", task="x")
    assert len(p.calls) == 1                                     # 캐시가 켜져 있으면 두 번째는 캐시
    for _ in range(2):
        llm.structured(ReviewBatch, system="s", user="u", task="review", use_cache=False)
    assert len(p.calls) == 3
    import inspect
    assert "use_cache=False" in inspect.getsource(sv._review_asker)   # 검토와 설문 검수의 호출이 캐시를 끔
    assert "_review_asker(" in inspect.getsource(sv.review)


def test_demo_has_revised_card_and_board_shows_before_after(tmp_path, monkeypatch):
    import importlib.util

    from streamlit.testing.v1 import AppTest

    from axagent.state import Store

    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rid = next(m[1] for m in mod.seed(tmp_path / "d.sqlite", tmp_path / "demo") if m[0] == "G")
    store = Store(tmp_path / "d.sqlite")
    cards = store.get(rid, "rx_cards")
    fixed = [c for c in cards if c["review"]["status"] == FIXED]
    assert len(fixed) == 1 and fixed[0]["review"]["before"] != fixed[0]["review"]["after"]
    assert any(p["status"] == "이번 달 한도 초과(보류)" for p in store.get(rid, "prescriptions"))   # 한도 장면도 남음
    assert store.get(rid, "prescriptions_before_review")
    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "d.sqlite"))

    def board():
        from axagent.ui import progress

        progress.render()

    at = AppTest.from_function(board, default_timeout=30)
    at.session_state["run_id"] = rid
    at.run()
    assert not at.exception
    md = [m.value for m in at.markdown]
    assert "수정 전 카드" in md and "수정 후 카드" in md
    assert any(e.value.startswith("반려 사유:") and "문제 문장" in e.value for e in at.error)


def test_target_names_in_model_forms_are_matched():
    """실제 시험에서 모델이 대상 이름을 'card-K-05', 카드 머리줄, 띄어쓰기 없는 꼴로 써서 반려 6건이 버려진 일 때문."""
    from axagent.decide.review import match_targets

    known = ["K-05", "개인 고객"]
    got = match_targets(["card-K-05", "개인 고객 · 개인 고객 · B2C 목록 (개인 발송 한도) 1위", "card-개인고객",
                         "대상 개인 고객 (세그먼트, 개인 고객)", "Z-99"], known)
    assert got == {"card-K-05": "K-05", "개인 고객 · 개인 고객 · B2C 목록 (개인 발송 한도) 1위": "개인 고객",
                   "card-개인고객": "개인 고객", "대상 개인 고객 (세그먼트, 개인 고객)": "개인 고객"}
    t = acc()
    c = card_for(t, ["A14"])
    ask, _ = _asker(_rev("card-K-03", "반려", issue(ACTION_MISMATCH, "기기 추가 설치 제안", action_id="A14")),
                    _rev("K-03", "통과"))
    out, _ = run_review([c], {"K-03": t}, REF, ask=ask, revise=lambda r: [card_for(t, ["A11"])], max_revisions=1)
    assert out[0].review["status"] == FIXED



# --------------------------------------------------------------------------- 검토 답이 없을 때 (11/20)


def test_missing_answer_is_asked_again_for_that_target_only():
    from axagent.decide.review import NOT_REVIEWED  # noqa: F401

    a, b = acc("K-03"), acc("K-05", causes=("C12",))
    ca, cb = card_for(a, ["A11"]), card_for(b, ["A16"])
    ask, calls = _asker(_rev("K-03", "통과"), _rev("K-05", "통과"))
    out, _ = run_review([ca, cb], {"K-03": a, "K-05": b}, REF, ask=ask, revise=lambda r: [], max_revisions=1)
    assert len(calls) == 2 and "대상 K-05" in calls[1] and "대상 K-03" not in calls[1]
    assert {c.target: c.review["status"] for c in out} == {"K-03": PASSED, "K-05": PASSED}
    assert out[1].review["rounds"][0]["retried"]


def test_still_missing_is_not_reviewed_and_goes_to_person():
    from axagent.decide.review import NOT_REVIEWED

    t = acc()
    c = card_for(t, ["A11"])
    ask, calls = _asker(ReviewBatch(reviews=[], note=""))
    out, log = run_review([c], {"K-03": t}, REF, ask=ask, revise=lambda r: [], max_revisions=1)
    assert len(calls) == 2
    assert out[0].review["status"] == NEEDS_CHECK and out[0].review["not_reviewed"]
    assert out[0].review["rounds"][0]["verdict"] == NOT_REVIEWED and log["not_reviewed"] == ["K-03"]
    assert out[0].checks[-1].startswith(f"{NEEDS_CHECK}: {NOT_REVIEWED}")


def test_unreadable_answer_or_odd_verdict_is_retried_then_not_reviewed():
    t = acc()
    c = card_for(t, ["A11"])
    calls = []

    def ask(text):
        calls.append(text)
        if len(calls) == 1:
            raise ValueError("JSON을 읽을 수 없음")
        return _rev("K-03", "보류")                       # 정해진 판정이 아님

    out, _ = run_review([c], {"K-03": t}, REF, ask=ask, revise=lambda r: [], max_revisions=1)
    assert len(calls) == 2 and out[0].review["status"] == NEEDS_CHECK and out[0].review["not_reviewed"]


def test_budget_stop_during_review_is_not_reviewed():
    from axagent.llm.budget import BudgetExceeded

    t = acc()
    c = card_for(t, ["A11"])
    calls = []

    def ask(text):
        calls.append(text)
        raise BudgetExceeded("비용 상한 (AX_MAX_COST_USD)")

    out, _ = run_review([c], {"K-03": t}, REF, ask=ask, revise=lambda r: [], max_revisions=1)
    assert len(calls) == 1 and out[0].review["not_reviewed"] and "비용 상한" in out[0].checks[-1]


def test_not_reviewed_card_shows_on_board_and_inbox(tmp_path, monkeypatch):
    import importlib.util

    from streamlit.testing.v1 import AppTest

    from axagent.state import Store

    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rid = next(m[1] for m in mod.seed(tmp_path / "d.sqlite", tmp_path / "demo") if m[0] == "G")
    store = Store(tmp_path / "d.sqlite")
    cards = store.get(rid, "rx_cards")
    cards[0]["review"] = {"status": NEEDS_CHECK, "not_reviewed": True, "rounds": []}
    cards[0]["checks"] = [f"{NEEDS_CHECK}: 검토 안 됨 (검토 답이 없음)"]
    store.put(rid, "rx_cards", cards)
    log = store.get(rid, "review_log")
    log["not_reviewed"] = [cards[0]["target"]]
    store.put(rid, "review_log", log)
    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "d.sqlite"))

    def board():
        from axagent.ui import progress

        progress.render()

    at = AppTest.from_function(board, default_timeout=30)
    at.session_state["run_id"] = rid
    at.run()
    assert any(e.value.startswith("검토 안 됨 1장") for e in at.error)

    def inbox():
        from axagent.ui import inbox as ib

        ib.render()

    at = AppTest.from_function(inbox, default_timeout=30)
    at.run()
    assert any("검토 안 됨" in w.value for w in at.warning)


# --------------------------------------------------------------------------- 검토 모델과 입력 (11/20)


def test_review_input_lists_model_written_sentences_separately():
    t = acc()
    c = card_for(t, ["A11"], situation="인화지 공급 지연 응답", reason="인화지 지연 응답 근거")
    block = review_block(c, t, REF)
    head, card = block.split("카드 글 (")
    assert "검토할 문장 (글 쓰는 모델이 쓴 문장)" in head
    assert "- 상황: 인화지 공급 지연 응답" in head and "- 제안 A11: 발주 주기 조정 제안" in head
    assert "- 판단 이유: 인화지 지연 응답 근거" in head and "물류 담당" not in head      # 코드가 쓴 줄은 따로


def test_review_falls_back_to_default_model_once_and_marks_it(tmp_path):
    """검토 모델(gpt-5)이 실패하면 기본 모델로 한 번 넘어가고, 넘어간 검토는 기록과 카드에 표시한다."""
    import importlib.util

    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    class Flaky:
        """review 단계의 gpt-5 호출만 시간 초과로 실패하는 시연용 가상 LLM."""

        def __init__(self):
            self.p, self.model, self.name, self.seen = demo_provider(), "fake-demo", "fake-demo", []

        def structured(self, *, system, user, schema, model=None, effort=None, max_output_tokens=None):
            self.seen.append((schema.__name__, model))
            if schema.__name__ == "ReviewBatch" and model == "gpt-5":
                raise TimeoutError("검토 모델 응답 시간 초과")
            return self.p.structured(system=system, user=user, schema=schema, model=model, effort=effort)

    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    files = mod.write_files(tmp_path / "f", docs=True)
    prov = Flaky()
    store = Store(tmp_path / "d.sqlite")
    llm = LLM(prov, db_path=tmp_path / "d.sqlite", cache=False, retries=0, step_models={"review": "gpt-5"})
    runner = Runner(store, llm, registry())
    rid = runner.start("survey", {"inputs": files, "llm_mapping": False, "llm_provider": "fake-demo",
                                  "raw_dir": str(tmp_path / "raw"), "review_fallback_model": "gpt-5-mini"})
    runner.run(rid)
    for _ in range(4):                                  # 매핑, 데이터 판정, 지식 추출, 원인 코딩
        run = runner.approve(rid, by="t")
    assert run["current_step"] == "actionplan", run.get("error")
    log = store.get(rid, "review_log")
    assert log["reviewer"] == "gpt-5" and log["fallbacks"] and log["fallbacks"][0]["to"] == "gpt-5-mini"
    assert ("ReviewBatch", "gpt-5-mini") in prov.seen
    cards = store.get(rid, "rx_cards")
    assert all(c["review"]["reviewer"] == "gpt-5-mini" and "실패" in c["review"]["fallback"] for c in cards)


def test_repick_and_rewrite_during_review_use_their_own_step_models(tmp_path):
    """검토 단계 모델(gpt-5)은 검토에만. 반려 뒤 M9 다시 고르기와 M10 다시 쓰기는 처방 조합과 카드 단계의 모델로."""
    import importlib.util

    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    class Spy:
        def __init__(self):
            self.p, self.model, self.name, self.seen = demo_provider(), "fake-demo", "fake-demo", []

        def structured(self, *, system, user, schema, model=None, effort=None, max_output_tokens=None):
            self.seen.append((schema.__name__, model))
            return self.p.structured(system=system, user=user, schema=schema, model=model, effort=effort)

    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    prov = Spy()
    store = Store(tmp_path / "d.sqlite")
    llm = LLM(prov, db_path=tmp_path / "d.sqlite", cache=False,
              step_models={"review": "gpt-5", "prescribe": "gpt-5-mini", "card": "gpt-5-mini"})
    runner = Runner(store, llm, registry())
    rid = runner.start("survey", {"inputs": mod.write_files(tmp_path / "f", docs=True), "llm_mapping": False,
                                  "llm_provider": "fake-demo", "raw_dir": str(tmp_path / "raw"),
                                  "assumption_overrides": mod.DEMO_ASSUMPTIONS})
    runner.run(rid)
    for _ in range(4):
        if runner.approve(rid, by="t")["status"] != "waiting_approval":
            break
    assert store.get(rid, "review_log")["repicked"]                         # 시연 검토가 하나를 반려해 다시 고름
    used = set(prov.seen)
    assert ("ReviewBatch", "gpt-5") in used
    assert {m for s, m in used if s in ("RxBatch", "CardBatch")} == {"gpt-5-mini"}


def test_sentence_copied_with_list_label_is_accepted():
    """gpt-5가 '검토할 문장' 줄을 꼬리표째 옮겨도 받아 준다('- 판단 이유: ', '- 제안 A14: ', '- 상황: ')."""
    from axagent.decide.review import clean_sentence

    assert clean_sentence("- 판단 이유: 손님은 감소, 경쟁 매장은 증가") == "손님은 감소, 경쟁 매장은 증가"
    assert clean_sentence("- 제안 A14: 기기 추가 설치 제안") == "기기 추가 설치 제안"
    assert clean_sentence("- 상황: 멈춘 기계") == "멈춘 기계" and clean_sentence("- 기기 추가 설치 제안") == "기기 추가 설치 제안"
    t = acc()
    c = card_for(t, ["A14"], reason="손님은 감소, 경쟁 매장은 증가")
    r = Review(target="K-03", verdict="반려", issues=[
        issue(ACTION_MISMATCH, "- 제안 A14: 기기 추가 설치 제안", action_id="A14"),
        issue(PARALLEL, "- 판단 이유: 손님은 감소, 경쟁 매장은 증가")])
    ok, dropped = validate(r, c, t)
    assert [i.sentence for i in ok] == ["기기 추가 설치 제안", "손님은 감소, 경쟁 매장은 증가"] and not dropped


def test_review_input_tells_code_given_numbers():
    """실제 시험에서 gpt-5가 카드의 '수신 동의 4명'을 근거 원문에 없다고 반려한 일 때문. 코드가 센 숫자를 따로 알린다."""
    seg = Target(target="개인 고객", kind="세그먼트", customer_type="개인 고객", decision="바로 처방",
                 cause_codes=["C03"], recipients=4, per_person=2.0, sources=["설문 응답"], evidence_ids=["R:1"],
                 evidence=[{"id": "R:1", "source": "설문 응답", "text": "필름 값이 너무 올라서 부담돼요"}])
    c = card_for(seg, ["A03", "A04"])
    block = review_block(c, seg, REF)
    assert "코드가 준 숫자" in block and "- 수신 동의 인원 4명" in block and "- 근거 글 1건" in block
    t = acc()
    assert "매출 지표 최근 달 350매, 계절 보정한 기대 수준 855매" in review_block(card_for(t, ["A11"]), t, REF)


def test_rejected_text_says_how_many_times_and_why():
    """11/22 16부 결정 4: 검토가 두 번 반려해 사람에게 넘긴 카드(F 개인 고객)는 '검토가 두 번 반려해 사람이 확인해야 함'과
    회차마다 반려 사유를 보인다(회차 진행판 처방 카드, 승인함 알림)."""
    from axagent.decide.review import rejected_text

    r = {"status": "확인 필요", "rounds": [
        {"round": 1, "verdict": "반려", "issues": [{"kind": "근거와 액션 불일치", "sentence": "보관 유형별 출력 템플릿 발송",
                                                   "note": "근거는 보관 용기 자체의 부재"}]},
        {"round": 2, "verdict": "반려", "issues": [{"kind": "대구", "sentence": "쿠폰 필요성 확인", "note": ""}]}]}
    text = rejected_text(r)
    assert text.startswith("검토가 두 번 반려해 사람이 확인해야 함")
    assert "1차 반려: 근거와 액션 불일치 '보관 유형별 출력 템플릿 발송' (근거는 보관 용기 자체의 부재)" in text
    assert "2차 반려: 대구 '쿠폰 필요성 확인'" in text
