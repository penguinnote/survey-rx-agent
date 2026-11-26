"""처방 카드 (M10). 문체 기준 표, 문체 검사기, 다시 쓰기, 우선순위 목록과 공식, 화면."""

import shutil

import pytest

from axagent.boundary.style import NEEDS_CHECK, check_text, examples_for, style_prefix, strip_quotes
from axagent.decide.card import (
    B2B, B2C, PROFIT, SEVERITY, CardBatch, CardText, build_cards, system_prompt, write_cards,
)
from axagent.decide.prescribe import AI, Assumptions, Pick, Target, make_prescriptions
from axagent.refdata import STYLE_CATEGORY, RefDataError, load_refdata

REF = load_refdata()
P = REF.style_patterns


# --------------------------------------------------------------------------- 문체 기준 표


def test_style_tables_load_and_good_examples_pass():
    assert len(REF.style_examples) == 47 and len(P) == 36          # 11/20 E41~E45, 설문 패턴 셋 추가('주세요?' 포함)
    assert {x.kind for x in REF.style_examples} <= set(STYLE_CATEGORY)
    for x in REF.style_examples:
        r = check_text(x.good, x.kind, P)
        assert not r.rewrites and len(r.warnings) < 3, (x.example_id, r.summary())


@pytest.fixture
def assets(tmp_path):
    d = tmp_path / "assets"
    shutil.copytree(REF.assets_dir, d)
    return d


def _replace(path, old, new):
    raw = path.read_bytes().decode("utf-8")
    assert old in raw
    path.write_bytes(raw.replace(old, new, 1).encode("utf-8"))


def test_style_pattern_values_are_checked(assets):
    _replace(assets / "ai_style_patterns.csv", "(→|⇒|->|=>),화살표,정규식,전체,다시 쓰기",
             "(→|⇒|->|=>,화살표,정규식,모두,고쳐 쓰기")
    with pytest.raises(RefDataError) as e:
        load_refdata(assets)
    msg = str(e.value)
    assert "적용 대상 '모두'" in msg and "심각도 '고쳐 쓰기'" in msg and "정규식 '(→|⇒|->|=>'" in msg


def test_good_example_that_fails_the_checker_is_an_error(assets):
    good = REF.style_examples[0].good
    _replace(assets / "style_examples.csv", good, good.rstrip("?") + "! 또한 다양한 질문")
    with pytest.raises(RefDataError) as e:
        load_refdata(assets)
    assert "E01의 좋은 예가 문체 검사에 걸립니다" in str(e.value)


# --------------------------------------------------------------------------- 문체 검사기


def test_report_line_endings_and_exclusions():
    """처방 카드 '출력량이 줄었다.'는 걸림. '출력량 21% 감소'는 안 걸림. 따옴표 안 고객 말은 검사 안 함."""
    assert check_text("출력량이 줄었다.", "처방 카드", P).rewrite
    assert not check_text("출력량 21% 감소", "처방 카드", P).hits
    assert not check_text('고객 응답 "비싸지만 계속 써요"', "처방 카드", P).hits
    assert not check_text("고객 응답 「비싸지만 계속 써요」", "처방 카드", P).hits
    assert strip_quotes("'지만' 인용") == "  인용"


def test_line_end_pattern_only_for_reports_and_by_line():
    """'서술형 어미'는 보고서에만, 줄마다 끝을 본다."""
    text = "출력량 21% 감소\n출력량이 줄었다\n발주 주기 조정 제안"
    hits = check_text(text, "진단 요약", P).hits
    assert [h.kind for h in hits] == ["서술형 어미"] and hits[0].match.startswith("었다")
    assert not [h for h in check_text("출력량이 줄었다", "거래처 설문", P).hits if h.kind == "서술형 어미"]



def test_line_end_pattern_catches_any_da_ending():
    """11/20 표 수정. '[가-힣]다' 끝이면 모두 걸린다. 보고서 유형의 좋은 예는 하나도 안 걸린다."""
    for t in ("주문이 멈춘다", "입고가 늦어졌다.", "확인 필요합니다"):
        assert "서술형 어미" in [h.kind for h in check_text(t, "처방 카드", P).hits], t
    assert not check_text("주문 지연 확인 필요\n발주 주기 조정 제안", "영업 메모", P).hits
    for x in REF.style_examples:
        if STYLE_CATEGORY[x.kind] == "보고서":
            assert not check_text(x.good, x.kind, P).hits, x.example_id


def test_warnings_need_three_to_rewrite():
    r = check_text("다양한 상품과 효과적인 진열", "처방 카드", P)
    assert r.warnings and not r.rewrites and not r.rewrite or len(r.warnings) >= 3


def test_style_prefix_is_fixed_and_puts_company_sentences_first():
    a = style_prefix("처방 카드", REF)
    assert a == style_prefix("처방 카드", REF)                    # 캐시가 잘 맞게 늘 같은 글
    assert a.startswith("[공통 원칙]") and "[처방 카드]" in a and "[숫자와 표기]" in a and "[예시]" in a
    ex = examples_for("처방 카드", REF.style_examples)
    assert 3 <= len(ex) <= 5
    company = [{"kind": "처방 카드", "text": "발주 주기 1주 단축 제안"}]
    assert examples_for("처방 카드", REF.style_examples, company)[0] == ("", "발주 주기 1주 단축 제안")
    assert system_prompt(REF).startswith("[공통 원칙]")


# --------------------------------------------------------------------------- 카드와 목록


def acc(code, *, current=1000.0, causes=("C10",), score=0.5):
    return Target(target=code, kind="거래처", customer_type="키오스크와 사진관", decision="처방 확정",
                  cause_codes=list(causes), current=current, table="devices" if current is not None else None,
                  sources=["설문 응답", "영업 메모"], evidence_ids=["R:1"],
                  evidence=[{"id": "R:1", "source": "설문 응답", "text": "인화지가 늦지만 계속 써요"}],
                  reason="원인 코드 글 2개")


def seg():
    return Target(target="개인 고객", kind="세그먼트", customer_type="개인 고객", decision="바로 처방",
                  cause_codes=["C03"], recipients=100, per_person=2.0, sources=["설문 응답"])


def cards_of(targets, picks, *, segs=None):
    from datetime import date

    rx = make_prescriptions(AI, picks, {t.target: t for t in targets}, REF, [], Assumptions(REF),
                            date(2026, 11, 20), {})
    return build_cards([p.model_dump() for p in rx], targets, REF, segment_info=segs or {})


def test_lists_split_and_one_formula_each():
    ts = [acc("S-1"), acc("S-2", current=2000.0), seg()]
    cs = cards_of(ts, [Pick(target="S-1", action_ids=["A12"]), Pick(target="S-2", action_ids=["A12"]),
                       Pick(target="개인 고객", action_ids=["A03", "A04"])])
    by = {c.target: c for c in cs}
    assert {c.list_key for c in cs} == {B2B, B2C} and by["개인 고객"].list_key == B2C
    for key in (B2B, B2C):
        assert len({c.formula for c in cs if c.list_key == key}) == 1
    assert by["S-2"].rank == 1 and by["S-1"].rank == 2 and by["S-2"].formula == PROFIT       # 효과가 큰 쪽이 먼저
    assert "성공 가능성 50%" in by["S-2"].score_text


def test_list_below_link_rate_uses_severity_for_all():
    """주문이나 출력 자료가 있는 대상이 70% 미만이면 목록 전체가 심각도×규모. 심각도는 원인 코드북에서."""
    ts = [acc("S-1", causes=("C12",)), acc("S-2", current=None, causes=("C16",)),
          acc("S-3", current=None, causes=("C14",))]
    picks = [Pick(target="S-1", action_ids=["A16"]), Pick(target="S-2", action_ids=["A12"]),
             Pick(target="S-3", action_ids=["A12"])]
    cs = {c.target: c for c in cards_of(ts, picks)}
    assert {c.formula for c in cs.values()} == {SEVERITY}
    assert cs["S-1"].rank == 1                                                      # 2 × 1000 > 3 × 1
    assert cs["S-2"].rank == 2 and cs["S-3"].rank == 3                              # C16 심각도 3 > C14 심각도 2
    assert "C16 원인 코드 심각도, 가정" in cs["S-2"].score_text and "규모 정보 없음" in cs["S-2"].score_text


def test_severity_is_not_the_blind_spot_score():
    """사각지대 점수가 낮아도 심각한 원인 코드(C10 공급 지연, 심각도 3)가 가벼운 원인(C02, 1)보다 앞선다."""
    from axagent.decide.card import severity

    assert severity(acc("S-1", causes=("C10",), score=0.1), REF)[0] == 3
    assert severity(acc("S-2", causes=("C02", "C05"), score=0.9), REF)[0] == 1
    assert severity(acc("S-3", causes=("C02", "C11")), REF)[0] == 3              # 여럿이면 가장 높은 것
    rows = {c.code_id: c for c in REF.cause_codes}
    assert {k for k, c in rows.items() if c.severity == 3} == {"C10", "C11", "C15", "C16"}
    assert all(c.severity_basis == "가정, 본선 당일 회사 의견으로 바꿀 값" for c in rows.values())


def test_segment_scale_is_share_of_respondents_with_cause():
    from axagent.decide.card import scale

    info = {"개인 고객": {"respondents_by_round": {"1": 8, "2": 6}, "top_causes": [{"code": "C03", "count": 2},
                                                                                {"code": "C01", "count": 1}]}}
    assert scale(seg(), info) == (0.25, "응답자 중 원인 코드 비율")


def test_survey_only_mode_makes_cards_without_opportunity_size():
    """S06. 설문만 모드(주문, 출력 자료 없음)에서도 카드가 나오고, 효과 칸은 '효과 계산 불가'와 이유."""
    ts = [acc("S-1", current=None, causes=("C11",)), acc("S-2", current=None, causes=("C14",))]
    cs = cards_of(ts, [Pick(target=t.target, action_ids=["A12"]) for t in ts])
    assert {c.formula for c in cs} == {SEVERITY} and [c.rank for c in cs] == [1, 2]
    text = cs[0].text()
    assert "효과 계산 불가 (기준 수량 없음(주문이나 출력 자료 없음))" in text and "성공 가능성 50%" in text


def test_zero_cases_gives_prior_and_low_confidence():
    cs = cards_of([acc("S-1")], [Pick(target="S-1", action_ids=["A11"])])
    a = cs[0].actions[0]
    assert a.success_p == 0.5 and cs[0].confidence.startswith("낮은 확신") and "0건(3건 미만)" in cs[0].confidence


def test_uncomputable_action_listed_after_computable():
    cs = cards_of([seg()], [Pick(target="개인 고객", action_ids=["A02", "A04"])])
    assert [a.action_id for a in cs[0].actions] == ["A04", "A02"]
    assert "효과 계산 불가 (기준 수량 없음(인화 주문 자료 없음))" in cs[0].text()


# --------------------------------------------------------------------------- 글 쓰기와 다시 쓰기


def _ask(*answers):
    calls = []

    def ask(text):
        calls.append(text)
        return answers[min(len(calls), len(answers)) - 1]

    return ask, calls


def _txt(situation, line, reason, target="S-1", aid="A11"):
    return CardBatch(cards=[CardText(target=target, situation=situation,
                                     action_lines=[{"action_id": aid, "text": line}], reason=reason)], note="")


def test_rewrite_once_then_pass():
    cs = cards_of([acc("S-1")], [Pick(target="S-1", action_ids=["A11"])])
    ask, calls = _ask(_txt("인화지 재고가 줄었다.", "발주 주기 조정 제안", "공급 지연 응답"),
                      _txt("인화지 공급 지연 응답", "발주 주기 조정 제안", "공급 지연 응답"))
    meta = write_cards(cs, {"S-1": acc("S-1")}, ref=REF, ask=ask)
    assert len(calls) == 2 and "줄었다." in calls[1] and "서술형 어미" in calls[1]
    assert cs[0].style["status"] == "다시 써서 통과" and meta["rewritten"] == ["S-1"] and not meta["needs_check"]


def test_still_bad_after_one_rewrite_needs_check():
    cs = cards_of([acc("S-1")], [Pick(target="S-1", action_ids=["A11"])])
    bad = _txt("인화지 재고가 줄었다.", "발주 주기 조정 제안!", "또한 다양한 효과적 조치")
    ask, calls = _ask(bad, bad)
    meta = write_cards(cs, {"S-1": acc("S-1")}, ref=REF, ask=ask)
    assert len(calls) == 2                                            # 다시 쓰기는 한 번까지만
    assert cs[0].style["status"] == NEEDS_CHECK and meta["needs_check"] == ["S-1"]
    assert cs[0].checks[0].startswith(NEEDS_CHECK)


def test_numbers_not_in_input_send_back_and_evidence_not_checked():
    """입력에 없는 수치는 다시 쓰게 한다. 근거 원문('늦지만')과 코드가 쓴 줄은 검사하지 않는다."""
    cs = cards_of([acc("S-1")], [Pick(target="S-1", action_ids=["A11"])])
    ask, calls = _ask(_txt("주문 30% 감소", "발주 주기 조정 제안", "공급 지연 응답"),
                      _txt("인화지 공급 지연 응답", "발주 주기 조정 제안", "공급 지연 응답"))
    write_cards(cs, {"S-1": acc("S-1")}, ref=REF, ask=ask)
    assert "입력에 없는 수치 '30%'" in calls[1] and cs[0].style["status"] == "다시 써서 통과"
    assert "늦지만" in cs[0].evidence[0]["text"] and not check_text(cs[0].written(), "처방 카드", P).hits


def test_target_names_with_header_are_matched():
    cs = cards_of([seg()], [Pick(target="개인 고객", action_ids=["A03", "A04"])])
    ok = CardBatch(cards=[CardText(target="개인 고객 (세그먼트, 개인 고객)", situation="필름 가격 부담 응답",
                                   action_lines=[{"action_id": "A03", "text": "기한 있는 필름 쿠폰 발송"},
                                                 {"action_id": "A04", "text": "가까운 구매처 안내"}],
                                   reason="가격 부담 응답 중심")], note="")
    ask, calls = _ask(ok)
    write_cards(cs, {"개인 고객": seg()}, ref=REF, ask=ask)
    assert len(calls) == 1 and cs[0].style["status"] == "통과" and cs[0].actions[0].line


# --------------------------------------------------------------------------- 파이프라인과 화면


def test_demo_run_has_cards_on_board_and_style_check_not_in_inbox(tmp_path, monkeypatch):
    import importlib.util

    from streamlit.testing.v1 import AppTest

    from axagent.state import Store

    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = mod.seed(tmp_path / "d.sqlite", tmp_path / "demo")
    rid = next(m[1] for m in made if m[0] == "G")
    store = Store(tmp_path / "d.sqlite")
    cards = store.get(rid, "rx_cards")
    assert cards and all(c["text"] and c["rank"] >= 1 for c in cards)
    assert {c["list_key"] for c in cards} == {B2B, B2C}
    assert "[이번 달 한도 초과(보류)]" in " ".join(c["text"] for c in cards)
    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "d.sqlite"))

    def board():
        from axagent.ui import progress

        progress.render()

    at = AppTest.from_function(board, default_timeout=30)
    at.session_state["run_id"] = rid
    at.run()
    assert not at.exception and any(m.value == "**처방 카드**" for m in at.markdown)

    cards[0]["style"] = {"status": NEEDS_CHECK}
    cards[0]["checks"] = [f"{NEEDS_CHECK}: '줄었다.' (서술형 어미, 다시 쓰기)"]
    store.put(rid, "rx_cards", cards)

    def inbox():
        from axagent.ui import inbox as ib

        ib.render()

    at = AppTest.from_function(inbox, default_timeout=30)
    at.run()
    # 34부 A5: 문체 지적은 승인함 노란 경고에 올리지 않고 회차 진행판 처방 카드 쪽에만 남긴다
    assert not at.exception and not any("문체 확인 필요" in w.value for w in at.warning)
    assert store.get(rid, "rx_cards")[0]["style"]["status"] == NEEDS_CHECK


def test_number_check_matches_whole_numbers_and_counts_are_given():
    """'2건'은 입력 어딘가에 숫자 2가 있다고 통과하지 않는다. 근거 수는 코드가 입력에 넣어 준다."""
    from axagent.decide.card import card_block, numbers_in, problems_of

    t = acc("S-1")
    c = cards_of([t], [Pick(target="S-1", action_ids=["A11"])])[0]
    block = card_block(c, t)
    assert "근거 설문 응답 1건" in block and "1" in numbers_in(block) and "12" not in numbers_in("2026-11-20")
    c.situation, c.reason, c.actions[0].line = "설문 응답 1건", "공급 지연 응답", "발주 주기 조정"
    assert not problems_of(c, block, REF)[0]
    c.situation = "설문 응답 7건"
    assert problems_of(c, block, REF)[0] == ["입력에 없는 수치 '7건'"]


def test_evidence_ids_in_card_text_are_sent_back():
    """실제 시험에서 다시 쓴 카드 글에 근거 글 ID가 들어가 읽기 어려웠던 일 때문. ID가 있으면 다시 쓰게 한다."""
    from axagent.decide.card import card_block, problems_of

    t = acc("S-1")
    c = cards_of([t], [Pick(target="S-1", action_ids=["A11"])])[0]
    block = card_block(c, t)
    c.situation, c.reason, c.actions[0].line = "인화지 공급 지연 응답(R:응답.csv#csv:28:Q9)", "공급 지연 응답", "발주 주기 조정"
    probs = problems_of(c, block, REF)[0]
    assert any(p.startswith("근거 글 ID를 카드 글에 씀(R:응답.csv#csv:28:Q9)") for p in probs)
    c.situation = "인화지 공급 지연 응답"
    assert not problems_of(c, block, REF)[0]
