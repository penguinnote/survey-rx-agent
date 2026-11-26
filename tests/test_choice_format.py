"""객관식 중심 설문 (11/20). 문항 형식 검사, 자유 의견 하나, 시간 상한 분리, 선택지 원인 코드, 고른 선택지 바로 분류,
근거 종류 표시, 내보내기와 현장 응답의 기타 칸과 모두 고르기."""

import re

import pytest

from axagent.coding.cause import CHOICE_KIND, CHOICE_SOURCE, TYPED_KIND, ChoiceBank, collect_items
from axagent.decide import questionnaire as qn
from axagent.decide.evidence import CHOSEN, TYPED, EvidenceIndex
from axagent.decide.questionnaire import (
    B2B_SURVEY, B2C_SURVEY, DORMANT_SURVEY, OTHER, QCandidate, Question, check_question, fails,
)
from axagent.refdata import K, load_refdata

REF = load_refdata()
B2C_CAUSE = ["사진을 둘 곳이 없어서", "찍을 일이 없어서", "필름 값이 부담돼서", "필름 파는 곳을 몰라서", OTHER]
B2C_CODES = [["C01"], ["C02"], ["C03"], ["C04"], []]


def cand(text, options, codes=None, form=qn.CAUSE_FORM, qtype="객관식"):
    return QCandidate(text=text, qtype=qtype, form=form, options=options,
                      option_codes=codes if codes is not None else [[] for _ in options], cause_codes=[])


def kinds(res):
    return [h.kind for h in res.hits]


# --------------------------------------------------------------------------- 형식 검사


def test_cause_question_passes_with_four_causes_other_and_codes():
    r = check_question(cand("요즘 필름을 덜 사게 된 가장 큰 이유는 무엇인가요?", B2C_CAUSE, B2C_CODES), B2C_SURVEY, REF, [])
    assert not fails(r), r.summary()


@pytest.mark.parametrize("options,codes,kind", [
    (B2C_CAUSE[:3] + [OTHER], [["C01"], ["C02"], ["C03"], []], "원인 선택지 수"),            # 원인 3개
    (B2C_CAUSE[:4], B2C_CODES[:4], "원인 문항에 기타 없음"),
    (B2C_CAUSE, [["C01"], ["C02"], ["C03"], [], []], "선택지 원인 코드 없음"),
    (B2C_CAUSE, [["C01"], ["C02"], ["C03"], ["C77"], []], "코드북에 없는 원인 코드"),
    (B2C_CAUSE, [["C01"], ["C02"], ["C03"], ["C10"], []], "이 설문 대상에 쓰지 않는 원인 코드"),  # 키오스크 코드
    (B2C_CAUSE, [["C01"], ["C02"], ["C03"], ["C03"], []], "선택지끼리 같은 원인"),
    (B2C_CAUSE, [["C01"], ["C02"], ["C03"], ["C99"], []], "원인 선택지에 기타 코드"),
    (B2C_CAUSE, [["C01"], ["C02"], ["C03"], ["C04"], ["C05"]], "기타에 원인 코드"),
])
def test_cause_question_option_rules(options, codes, kind):
    r = check_question(cand("요즘 필름을 덜 사게 된 가장 큰 이유는 무엇인가요?", options, codes), B2C_SURVEY, REF, [])
    assert kind in kinds(r) and fails(r)


def test_count_question_ranges_without_other():
    ok = cand("최근 한 달 동안 필름을 몇 번 사셨나요?", ["없음", "1번", "2~3번", "4번 이상"], form=qn.COUNT_FORM)
    assert not fails(check_question(ok, B2C_SURVEY, REF, []))
    other = cand("최근 한 달 동안 필름을 몇 번 사셨나요?", ["없음", "1번", "2~3번", "4번 이상", OTHER], form=qn.COUNT_FORM)
    assert "횟수 문항에 기타" in kinds(check_question(other, B2C_SURVEY, REF, []))
    overlap = cand("최근 한 달 동안 필름을 몇 번 사셨나요?", ["없음", "1~2번", "2~3번", "4번 이상"], form=qn.COUNT_FORM)
    assert "겹치는 범위" in kinds(check_question(overlap, B2C_SURVEY, REF, []))
    vague = cand("최근 한 달 동안 필름을 몇 번 사셨나요?", ["거의 안 삼", "가끔 삼", "자주 삼"], form=qn.COUNT_FORM)
    assert "횟수 선택지 모양" in kinds(check_question(vague, B2C_SURVEY, REF, []))


def test_count_options_need_how_many_question():
    """실제 시험(11/20 gpt-5): '사지 않은 적이 있나요?'에 횟수 선택지를 붙임."""
    bad = cand("최근 3개월 동안 가격 때문에 필름을 사지 않은 적이 있나요?", ["없음", "1번", "2~3번", "4번 이상"],
               form=qn.COUNT_FORM)
    assert "횟수 선택지에 있다·없다 질문" in kinds(check_question(bad, B2C_SURVEY, REF, []))
    ok = cand("최근 3개월 동안 가격 때문에 필름을 사지 않은 적이 몇 번 있었나요?", ["없음", "1번", "2~3번", "4번 이상"],
              form=qn.COUNT_FORM)
    assert not fails(check_question(ok, B2C_SURVEY, REF, []))


def test_form_name_in_qtype_is_moved_to_form():
    """실제 시험(11/20 gpt-5): qtype에 '그 밖 객관식'을 씀. 코드가 바로잡아 다시 쓰기 호출을 아낀다."""
    c = QCandidate(text="최근 3개월 찍을 일은 그 전 3개월과 비교해 어떤가요?", qtype="그 밖 객관식", form="",
                   options=["줄었음", "비슷함", "늘었음", "모르겠음"], option_codes=[[], [], [], []], cause_codes=[])
    n = qn.normalize_candidate(c)
    assert (n.qtype, n.form) == ("객관식", qn.PLAIN_FORM) and not fails(check_question(n, B2C_SURVEY, REF, []))
    m = qn.normalize_candidate(c.model_copy(update={"qtype": qn.MULTI, "form": ""}))
    assert (m.qtype, m.form) == (qn.MULTI, qn.MULTI_FORM)


def test_count_ranges_reader():
    assert qn.count_ranges(["없음", "1번", "2~3번", "4번 이상"]) == [(0, 0), (1, 1), (2, 3), (4, float("inf"))]
    assert qn.count_ranges(["찍지 않음", "1~2번", "3~5번", "6번 이상", "모르겠음"])[-1] == (6, float("inf"))
    assert qn.count_ranges(["1개월 안", "1~3개월 전"]) is None


def test_multi_select_needs_exclusive_none_and_qtype():
    opts = ["다이어리", "앨범", "벽이나 냉장고", OTHER, "해당 없음"]
    ok = cand("찍은 사진은 어디에 두시나요?", opts, form=qn.MULTI_FORM, qtype=qn.MULTI)
    assert not fails(check_question(ok, B2C_SURVEY, REF, []))
    no_none = cand("찍은 사진은 어디에 두시나요?", opts[:-1], form=qn.MULTI_FORM, qtype=qn.MULTI)
    assert "모두 고르기에 해당 없음 없음" in kinds(check_question(no_none, B2C_SURVEY, REF, []))
    wrong_type = cand("찍은 사진은 어디에 두시나요?", opts, form=qn.MULTI_FORM, qtype="객관식")
    assert "모두 고르기 유형" in kinds(check_question(wrong_type, B2C_SURVEY, REF, []))
    assert qn.multi_violation(["앨범", "해당 없음(따로 두는 곳 없음)"]) and not qn.multi_violation(["해당 없음"])


def test_new_free_text_and_missing_form_are_rewritten():
    free = cand("불편했던 점을 적어 주세요.", [], form="", qtype="짧은 주관식")
    assert "새 문항 주관식" in kinds(check_question(free, B2C_SURVEY, REF, []))
    no_form = cand("요즘 필름을 덜 사게 된 가장 큰 이유는 무엇인가요?", B2C_CAUSE, B2C_CODES, form="")
    assert "문항 형식" in kinds(check_question(no_form, B2C_SURVEY, REF, []))


def test_hypothesis_question_rules():
    """가설 문항은 원인을 고르게 하거나 '왜'를 다시 묻지 않는다. 같은 원인의 사실·정도는 된다(11/20 셋째). C16은 묻지 않는다."""
    m = qn.Material(mid="H1", kind=qn.HYPOTHESIS, survey=B2B_SURVEY, target_type="키오스크와 사진관", text="x",
                    cause_codes=["C10"], covered=["C10", "C11"])
    cause_q = cand("최근 3개월 주문이 줄어든 가장 큰 이유는 무엇입니까?", B2C_CAUSE, B2C_CODES)
    assert "가설 문항이 원인을 고르게 함" in kinds_of(qn.material_hits(cause_q, m))
    days = ["3일 이하", "4~7일", "8~14일", "15일 이상"]
    fact = cand("최근 3개월 인화지를 주문하고 받기까지 보통 며칠 걸렸습니까?", days, form=qn.COUNT_FORM)
    fact.cause_codes = ["C10"]
    assert qn.material_hits(fact, m) == [] and not fails(check_question(fact, B2B_SURVEY, REF, []))
    for why in ("인화지 배송이 늦은 이유는 무엇입니까?", "왜 주문을 줄이셨습니까?", "주문이 줄어든 것은 무엇 때문입니까?"):
        w = cand(why, ["예", "아니오", "모르겠음"], form=qn.PLAIN_FORM)
        assert "'왜'를 다시 묻는 문항" in kinds_of(qn.material_hits(w, m)), why
    c16 = fact.model_copy(update={"cause_codes": ["C16"]})
    assert "설문으로 묻지 않는 원인" in kinds_of(qn.material_hits(c16, m))


def kinds_of(hits):
    return [h.kind for h in hits]


@pytest.mark.parametrize("text", ["최근 3개월 가격 때문에 필름을 안 산 횟수 몇 번인가요?",     # 실제 시험 11/20 gpt-5
                                  "최근 3개월 가격 때문에 필름을 안 산 적 몇 번인가요?",       # 그다음 시험
                                  "최근 3개월 보관할 곳 없어 찍는 걸 미룬 적 있나요?"])
def test_dropped_particles_are_rewritten(text):
    r = check_question(cand(text, ["없음", "1번", "2~3번", "4번 이상"], form=qn.COUNT_FORM), B2C_SURVEY, REF, [])
    assert "조사 빠짐" in kinds(r) and fails(r)
    ok = cand("최근 3개월 가격 때문에 필름을 사지 않은 횟수는 몇 번인가요?", ["없음", "1번", "2~3번", "4번 이상"],
              form=qn.COUNT_FORM)
    assert not fails(check_question(ok, B2C_SURVEY, REF, []))


def test_writer_prompt_has_no_codebook_and_asks_how_many():
    p = qn.system_prompt(REF, [])
    assert "[원인 코드북]" not in p and "사실이나 정도" in p and "며칠 걸렸습니까" in p
    assert "'…적 있나요?'에 횟수 선택지를 붙이지 않는다" in p and "조사를 빼고 줄여 쓰지 않는다" in p
    assert "보관할 곳 없어 찍는 걸 미룬 적 있나요?" in p                       # E46 나쁜 예
    assert "하객용 템플릿을 제공했습니까?" in p and "정도(횟수, 일수, 건수)를 먼저 묻는다" in p   # E47, 정도 먼저


# --------------------------------------------------------------------------- 자유 의견 하나, 시간 상한


def q(qid, survey, qtype="객관식", seconds=10, priority=1, fixed=False, source="x"):
    return Question(qid=qid, survey=survey, text=qid, qtype=qtype, source=source, seconds=seconds, priority=priority,
                    fixed=fixed)


def test_layout_keeps_one_free_text_last_and_optional():
    qs = [q("Q1", B2C_SURVEY, "척도", fixed=True, source=qn.CORE), q("Q9", B2C_SURVEY, "짧은 주관식", fixed=True,
                                                                     source=qn.CORE),
          q("N1", B2C_SURVEY), q("Q1", B2B_SURVEY, "척도", fixed=True, source=qn.CORE), q("N2", B2B_SURVEY)]
    notes = qn.layout(qs, REF)
    b2c = [x for x in qs if x.survey == B2C_SURVEY]
    assert [x.qid for x in b2c] == ["Q1", "N1", "Q9"] and b2c[-1].optional and b2c[-1].qtype == "짧은 주관식"
    b2b = [x for x in qs if x.survey == B2B_SURVEY]
    assert b2b[-1].qid == "F-B2B" and b2b[-1].optional and b2b[-1].source == qn.FREE_SOURCE   # 없으면 하나 붙임
    assert "주십시오" in b2b[-1].text and notes == []


def test_layout_warns_when_two_free_texts():
    qs = [q("Q8", B2C_SURVEY, "짧은 주관식", fixed=True), q("Q9", B2C_SURVEY, "짧은 주관식", fixed=True)]
    assert "주관식이 2개" in qn.layout(qs, REF)[0]


def test_time_caps_split_text_two_minutes_field_five():
    assert REF.th.int(K.SURVEY_MAX_MIN_TEXT) == 2 and REF.th.int(K.SURVEY_MAX_MIN_FIELD) == 5
    assert qn.time_cap(B2C_SURVEY, REF) == 120 and qn.time_cap(DORMANT_SURVEY, REF) == 120
    assert qn.time_cap(B2B_SURVEY, REF) == 300
    qs = [q("Q1", B2C_SURVEY, seconds=110, priority=0, fixed=True), q("N1", B2C_SURVEY, seconds=10),
          q("N2", B2C_SURVEY, seconds=10, priority=2)]
    notes = qn.fit_time(qs, REF)
    assert [x.qid for x in qs if x.status == qn.CUT_TIME] == ["N2"] and "문자 설문 상한 2분" in notes[0]


# --------------------------------------------------------------------------- 템플릿 문항


def test_dormant_template_forms_and_option_codes():
    by = {x.qid: x for x in qn.template_questions(REF, "휴면 확인", DORMANT_SURVEY)}
    assert by["DS02"].form == qn.CAUSE_FORM and by["DS02"].options[-1] == OTHER
    assert by["DS02"].option_codes == [["C02"], ["C01"], ["C03"], ["C04"], ["C06"], []]
    assert by["DS03"].qtype == qn.MULTI and by["DS03"].option_codes[-1] == ["C01"]       # 따로 두는 곳 없음 → C01
    assert by["DS04"].qtype == "객관식" and by["DS04"].form == qn.CAUSE_FORM            # 주관식이던 계기 문항
    assert not any(x.qtype == "짧은 주관식" for x in by.values())
    assert qn.storage_question(REF).qtype == qn.MULTI


# --------------------------------------------------------------------------- 승인 ① 고치기


def test_edit_keeps_codes_for_same_options_and_reads_bracket_codes():
    x = Question(qid="N1", survey=B2C_SURVEY, text="요즘 필름을 덜 사게 된 가장 큰 이유는 무엇인가요?", qtype="객관식",
                 options=B2C_CAUSE, option_codes=B2C_CODES, form=qn.CAUSE_FORM, source=qn.HYPOTHESIS)
    assert qn.option_label("필름 값이 부담돼서", ["C03"]) == "필름 값이 부담돼서 [C03]"
    opts = ["사진을 둘 곳이 없어서", "찍을 일이 없어서", "필름이 비싸서 [C03]", "카메라가 고장 나서 [C06]", OTHER]
    _, res, entry = qn.apply_edit([x], "N1", x.text, opts, REF, by="김팀장")
    assert not fails(res), res.summary()
    assert x.options[2] == "필름이 비싸서" and x.option_codes == [["C01"], ["C02"], ["C03"], ["C06"], []]
    assert entry["before"]["option_codes"] == B2C_CODES and x.cause_codes == ["C01", "C02", "C03", "C06"]
    _, res, _ = qn.apply_edit([x], "N1", x.text, ["둘 곳 없음", "계기 없음", "비쌈", "모름", OTHER], REF, by="김팀장")
    assert "선택지 원인 코드 없음" in kinds(res)                          # 문구를 다 바꾸면 코드가 끊긴 것을 알린다


# --------------------------------------------------------------------------- 고른 선택지 → 원인 코드


BANK_ROWS = [{"question_id": "N1", "option": o, "cause_codes": "+".join(c), "qtype": "객관식"}
             for o, c in zip(B2C_CAUSE + ["모르겠음"], B2C_CODES + [[]])] + [
    {"question_id": "N2", "option": o, "cause_codes": c, "qtype": qn.MULTI}
    for o, c in (("다이어리", ""), ("앨범", ""), (OTHER, ""), ("해당 없음(따로 두는 곳 없음)", "C01"))]


def test_choice_bank_reads_chosen_other_text_and_multi():
    bank = ChoiceBank(BANK_ROWS)
    assert "N1" in bank and "Q9" not in bank
    assert bank.read("N1", "필름 값이 부담돼서") == (["필름 값이 부담돼서"], "")
    assert bank.read("N1", "기타(직접 작성): 아이가 커서 안 찍어요") == ([OTHER], "아이가 커서 안 찍어요")
    assert bank.read("N1", "기타 (아이가 커서)") == ([OTHER], "아이가 커서")
    assert bank.read("N2", "다이어리; 기타(직접 작성): 지갑") == (["다이어리", OTHER], "지갑")
    assert bank.codes("N2", ["해당 없음(따로 두는 곳 없음)"]) == [("C01", "해당 없음(따로 두는 곳 없음)")]
    assert bank.read("N1", "그냥 바빠요") == ([], "그냥 바빠요")                      # 선택지에 없는 답은 고객이 쓴 글


def resp(i, qid, answer, code="P-1"):
    return {"_source": "r", "_row": i, "question_id": qid, "answer": answer, "customer_code": code,
            "customer_type": "개인 고객", "round": "3"}


def test_collect_items_codes_choices_directly_and_sends_only_typed_text():
    rows = [resp(1, "N1", "필름 값이 부담돼서", "P-1"), resp(2, "N1", "기타(직접 작성): 아이가 커서 사진 찍을 일이 줄었어요", "P-2"),
            resp(3, "N1", "모르겠음", "P-3"), resp(4, "N2", "해당 없음(따로 두는 곳 없음)", "P-4"),
            resp(5, "Q9", "필름 파는 데를 모르겠어요", "P-5")]
    col = collect_items(rows, bank=ChoiceBank(BANK_ROWS))
    assert col.choice_rows == 4
    ch = {r.customer_code: r for r in col.choices}
    assert set(ch) == {"P-1", "P-4"}
    assert ch["P-1"].source == CHOICE_SOURCE and ch["P-1"].kind == CHOICE_KIND and ch["P-1"].code_ids == ["C03"]
    assert ch["P-1"].text == "고른 선택지 '필름 값이 부담돼서'" and ch["P-1"].item_id == "R:r:1:N1"
    assert ch["P-4"].code_ids == ["C01"]
    llm = {it.customer_code: it for it in col.items}
    assert set(llm) == {"P-2", "P-5"}                                          # 기타 글과 자유 의견만 LLM
    assert llm["P-2"].kind == TYPED_KIND and llm["P-2"].text == "아이가 커서 사진 찍을 일이 줄었어요"
    old = collect_items(rows)                                                  # 코드표가 없으면 예전대로
    assert not old.choices and old.choice_rows == 0


def test_evidence_marks_chosen_options_apart_from_typed_text():
    rows = [resp(1, "N1", "필름 값이 부담돼서"), resp(2, "N1", "기타(직접 작성): 010-1234-5678로 연락 주세요"),
            resp(3, "Q9", "필름 파는 데를 모르겠어요"), resp(4, "Q1", "4")]
    from axagent.boundary import Masker, Vocabulary

    idx = EvidenceIndex.build(train={"responses": rows}, eval={}, masker=Masker(Vocabulary()), bank=ChoiceBank(BANK_ROWS))
    a, b, c, d = (idx.get(f"R:r:{i}:{x}") for i, x in ((1, "N1"), (2, "N1"), (3, "Q9"), (4, "Q1")))
    assert a.text == f"3회차 N1: [{CHOSEN}] 필름 값이 부담돼서" and a.kind == CHOSEN and a.source == "설문 응답"
    assert f"[{CHOSEN}] {OTHER} · [{TYPED}]" in b.text and "010-1234-5678" not in b.text
    assert c.kind == TYPED and d.kind == ""


def test_choice_results_count_as_survey_source_in_d4():
    from axagent.decide.orchestrator import _item_codes

    codes = _item_codes([{"item_id": "R:r:1:N2", "codes": [{"code": "C01"}]},
                         {"item_id": "R:r:1:N2", "codes": [{"code": "C05"}]}, {"item_id": "M:m:1", "codes": []}])
    assert codes == {"R:r:1:N2": {"C01", "C05"}}                             # 같은 응답의 선택지와 기타 글을 합침


# --------------------------------------------------------------------------- 내보내기와 현장 응답


def _qs():
    return [
        {"qid": "N1", "survey": B2C_SURVEY, "text": "요즘 필름을 덜 사게 된 가장 큰 이유는 무엇인가요?", "qtype": "객관식",
         "options": B2C_CAUSE, "option_codes": B2C_CODES, "status": "포함", "source": "가설", "material": "H1"},
        {"qid": "DS03", "survey": B2C_SURVEY, "text": "찍은 사진은 주로 어디에 두시나요?", "qtype": qn.MULTI,
         "options": ["다이어리", "앨범", OTHER, "해당 없음(따로 두는 곳 없음)"], "option_codes": [[], [], [], ["C01"]],
         "status": "포함", "source": "사진 보관 위치"},
        {"qid": "F-B2C", "survey": B2C_SURVEY, "text": "더 하실 말씀이 있으면 자유롭게 적어 주세요.", "qtype": "짧은 주관식",
         "options": [], "status": "포함", "source": "자유 의견", "optional": True},
    ]


def test_export_marks_multi_and_other_columns_and_writes_bank():
    from axagent.decide import survey_export as sx

    rows, _ = sx.export_rows(_qs(), "R1")
    assert list(rows[0]) == list(sx.EXPORT_COLS) and len(sx.EXPORT_COLS) == 11
    by = {r["문항 번호"]: r for r in rows}
    assert by["N1"]["기타 입력칸"] == "예" and by["N1"]["복수 선택"] == "아니오"
    assert by["DS03"]["복수 선택"].startswith("예 (") and "해당 없음" in by["DS03"]["복수 선택"]
    assert by["F-B2C"]["필수 여부"] == "아니오" and by["F-B2C"]["기타 입력칸"] == "아니오"
    bank = sx.bank_rows(_qs(), "R1")
    assert [b["원인 코드"] for b in bank if b["문항 번호"] == "N1"] == ["C01", "C02", "C03", "C04", ""]
    assert not any(b["문항 번호"] == "F-B2C" for b in bank)
    text = sx.to_csv(bank, sx.BANK_COLS)
    assert text.splitlines()[0] == "설문 ID,문항 번호,문구,응답 유형,선택지,원인 코드,사실 원인 코드"
    assert sx.to_xlsx(rows)[:2] == b"PK"


def test_bank_csv_maps_to_question_bank_table(tmp_path):
    from axagent.ingest.masking import Pseudonymizer
    from axagent.decide import survey_export as sx
    from axagent.ingest.mapping import propose_table, summarize_table
    from axagent.ingest.readers import read_any

    p = tmp_path / "다음회차_선택지코드.csv"
    p.write_text(sx.to_csv(sx.bank_rows(_qs(), "R1"), sx.BANK_COLS), encoding="utf-8-sig")
    t = read_any(p).tables[0]
    m = propose_table(summarize_table("b.csv#csv", p.name, t, Pseudonymizer()))
    assert m.target_table == "question_bank"
    assert {a.target for a in m.columns} >= {"question_id", "option", "cause_codes"}


def test_field_compose_other_text_and_exclusive_none():
    from axagent.ingest import field

    n1, ds03, free = _qs()
    assert field.compose(n1, ["필름 값이 부담돼서"], "") == ("필름 값이 부담돼서", "")
    assert field.compose(n1, [OTHER], "")[1].startswith("'기타'를 고르셨다면")
    assert field.compose(n1, [], "아이가 커서") == (f"{OTHER}: 아이가 커서", "")             # 글만 써도 기타로
    assert "고르지 않았는데" in field.compose(n1, ["필름 값이 부담돼서"], "아이가 커서")[1]
    assert field.compose(ds03, ["앨범", "다이어리"], "") == ("다이어리; 앨범", "")              # 선택지 순서로 잇는다
    assert field.compose(ds03, ["앨범"], "지갑; 폰케이스") == (f"앨범; {OTHER}: 지갑, 폰케이스", "")
    assert "함께 고를 수 없습니다" in field.compose(ds03, ["앨범", "해당 없음(따로 두는 곳 없음)"], "")[1]
    assert not field.required(free) and field.required(n1)


# --------------------------------------------------------------------------- 파이프라인: 코드표와 응답을 함께 올림


RESP_CSV = ("고객코드,고객유형,회차,채널,문항ID,응답,발송일시\n"
            "S-1,키오스크,1,링크,N1,소모품이 늦게 옴,2026-01-02\n"
            "S-2,키오스크,1,링크,N1,기타(직접 작성): 기계가 자주 멈춰요,2026-01-02\n"
            "S-3,사진관,1,링크,N1,모르겠음,2026-01-02\n"
            "S-4,사진관,1,링크,Q9,다음 달에 기기 반납할까 해요,2026-01-02\n"
            "S-1,키오스크,2,링크,N1,소모품이 늦게 옴,2026-03-02\n")
BANK_CSV = ("설문 ID,문항 번호,응답 유형,선택지,원인 코드\n"
            + "".join(f"SV-x-B2B,N1,객관식,{o},{c}\n" for o, c in (
                ("소모품이 늦게 옴", "C10"), ("기기가 자주 고장 남", "C11"), ("손님이 줄었음", "C12"),
                ("수익이 남지 않음", "C15"), (OTHER, ""), ("모르겠음", ""))))


def test_pipeline_codes_chosen_options_without_llm(tmp_path):
    from axagent.coding.cause import CodedBatch
    from axagent.llm import LLM, FakeProvider
    from axagent.pipelines import survey
    from axagent.state import Runner, Store
    from tests.test_cause import keyword_model

    (tmp_path / "응답.csv").write_text(RESP_CSV, encoding="utf-8")
    (tmp_path / "다음회차_선택지코드.csv").write_text(BANK_CSV, encoding="utf-8")
    respond, _ = keyword_model()
    fake = FakeProvider(responders={CodedBatch: respond})
    store = Store(tmp_path / "d.sqlite")
    runner = Runner(store, LLM(fake, cache=False, retries=0), {"survey": survey.build_pipeline()})
    rid = runner.start("survey", {"inputs": [str(tmp_path / "응답.csv"), str(tmp_path / "다음회차_선택지코드.csv")],
                                  "raw_dir": str(tmp_path / "raw"), "llm_mapping": False})
    runner.run(rid)
    runner.approve(rid)
    run = runner.approve(rid)
    assert run["current_step"] == "cause_coding", run
    assert len(store.get(rid, "table:question_bank")) == 6
    sent = " ".join(c["user"] for c in fake.calls if c["schema"] == "CodedBatch")
    assert "기계가 자주 멈춰요" in sent and "반납" in sent
    assert "소모품이 늦게 옴" not in sent and "모르겠음" not in sent
    draft = store.get(rid, "cause_codes_draft")
    chosen = [r for r in draft if r["source"] == CHOICE_SOURCE]
    assert [(r["customer_code"], r["codes"][0]["code"]) for r in chosen] == [("S-1", "C10")]
    assert not any(v == chosen[0]["item_id"] for v in store.get(rid, "cause_review_index").values())
    assert "선택지 코드표 문항의 답 3개" in store.pending_approval(rid)["summary"]


# --------------------------------------------------------------------------- 설문 구성 (11/20 둘째): 원인 문항은 코드가


def hyp(mid, survey, ttype, codes):
    return qn.Material(mid=mid, kind=qn.HYPOTHESIS, survey=survey, target_type=ttype, text=f"{mid} 가설", cause_codes=codes)


def test_codebook_option_texts_fixed_and_none_for_c16_c99():
    book = REF.cause_codes_by_id
    assert book["C04"].option_text == "파는 곳을 찾기 어려워서" and book["C11"].option_text == "기계가 자주 멈추거나 수리가 늦어서"
    assert not book["C16"].option_text and not book["C99"].option_text
    ds02 = next(x for x in qn.template_questions(REF, "휴면 확인", DORMANT_SURVEY) if x.qid == "DS02")
    for o, cs in zip(ds02.options, ds02.option_codes):                     # 같은 코드는 같은 문구
        if cs:
            assert o == book[cs[0]].option_text


def test_cause_options_order_hypothesis_then_frequency_then_codebook():
    freq = ({"C11": 3, "C10": 5, "C16": 9, "C03": 7}, "지난 회차(3회차)")       # C16은 선택지로 안 묻고 C03은 다른 유형
    got = qn.cause_options("키오스크와 사진관", [("C12", "H1"), ("C16", "H1"), ("C07", "H2")], freq, REF)
    assert got == [("C12", "가설 H1"), ("C10", "지난 회차(3회차) 5건"), ("C11", "지난 회차(3회차) 3건"),
                   ("C13", "코드북 순서로 채움(가설과 빈도 자료 부족)")]                 # C07은 제휴처 코드라 뺌
    many = qn.cause_options("개인 고객", [], ({f"C0{i}": 10 - i for i in range(1, 7)}, "지난 회차(3회차)"), REF)
    assert len(many) == 5 and [c for c, _ in many] == ["C01", "C02", "C03", "C04", "C05"]   # 최대 5개


def test_cause_questions_fixed_text_per_type_and_none_option():
    cqs = {q.qid: q for q in qn.cause_questions([hyp("H1", B2B_SURVEY, "기업과 제휴처", ["C09"])], {}, REF)}
    assert set(cqs) == {"CQ-B2B-P", "CQ-B2B-K", "CQ-B2C"}
    p, k, c = cqs["CQ-B2B-P"], cqs["CQ-B2B-K"], cqs["CQ-B2C"]
    assert p.text == "최근 3개월 주문이나 출력이 줄었다면 가장 큰 이유는 무엇입니까?" and p.target_types == ["기업과 제휴처"]
    assert c.text == "최근 3개월 필름을 덜 사셨다면 가장 큰 이유는 무엇인가요?" and c.target_types == []
    assert p.options[0] == "쓸 만한 템플릿이 없어서" and p.option_reasons[0] == "가설 H1"
    assert p.options[-2:] == [OTHER, "줄지 않았음"] and c.options[-1] == "덜 사지 않았음"
    assert k.option_codes[-2:] == [[], []] and all(cs for cs in k.option_codes[:-2])
    assert p.fixed and p.source == qn.CAUSE_SOURCE and k.options[0] != p.options[0]
    for q in cqs.values():                                                  # 문체와 선택지 검사도 똑같이 통과
        assert not fails(check_question(q, q.survey, REF, [])), check_question(q, q.survey, REF, []).summary()
    again = qn.cause_questions([], {"개인 고객": ({"C03": 2}, "x")}, REF)[-1]
    assert again.options[0] == "필름 값이 부담돼서" == c.options[c.option_codes.index(["C03"])]  # 회차가 바뀌어도 같은 문구


def test_cause_frequency_prefers_last_round():
    rows = [{"customer_type": "개인 고객", "round": "2", "codes": [{"code": "C01"}]},
            {"customer_type": "개인 고객", "round": "3", "codes": [{"code": "C03"}, {"code": "C03"}]},
            {"customer_type": "키오스크와 사진관", "round": "2", "codes": [{"code": "C10"}]}]
    f = qn.cause_frequency(rows, ["2", "3"])
    assert f["개인 고객"] == ({"C03": 1}, "지난 회차(3회차)")                      # 같은 글의 같은 코드는 한 번
    assert f["키오스크와 사진관"] == ({"C10": 1}, "학습 회차")                     # 지난 회차에 없으면 학습 회차 전체


def test_plan_top_hypothesis_per_group_gets_fact_question():
    hyps = [hyp("H1", B2B_SURVEY, "키오스크와 사진관", ["C12"]), hyp("H2", B2B_SURVEY, "기업과 제휴처", ["C08", "C16"]),
            hyp("H3", B2B_SURVEY, "기업과 제휴처", ["C09"]), hyp("H4", B2B_SURVEY, "키오스크와 사진관", ["C16"]),
            hyp("H5", qn.SEGMENT_SURVEY, "개인 고객", ["C02"]), hyp("H6", qn.SEGMENT_SURVEY, "개인 고객", ["C03"]),
            hyp("H7", qn.SEGMENT_SURVEY, "개인 고객", ["C01"])]
    cqs = qn.cause_questions(hyps, {}, REF)
    tmpl = qn.template_questions(REF, "세그먼트 확인", qn.SEGMENT_SURVEY)
    mats, plan = qn.plan_hypotheses(hyps, cqs, REF, tmpl)
    st = {r["hypothesis"]: r["status"] for r in plan}
    # 거래처: 유형마다 가장 위 가설 하나(현장 상한 2). 원인 문항에 있는 원인(C12, C08)이어도 사실·정도는 묻는다.
    # 세그먼트 확인(문자 상한 1): H5의 C02는 SS01이 이미 횟수로 물어 건너뛰고 H6이 가장 위
    assert st == {"H1": qn.BY_QUESTION, "H2": qn.BY_QUESTION, "H3": qn.BY_CAUSE_Q, "H4": qn.BY_INTERVIEW,
                  "H5": qn.BY_TEMPLATE, "H6": qn.BY_QUESTION, "H7": qn.BY_CAP}
    assert [m.mid for m in mats] == ["H1", "H2", "H6"] and mats[1].cause_codes == ["C08"]          # C16은 뺌
    assert mats[0].covered == [c for c in mats[0].covered] and "C12" in mats[0].covered
    assert qn.fact_cap(qn.SEGMENT_SURVEY, REF) == 1 and qn.fact_cap(B2B_SURVEY, REF) == 2
    assert REF.th.int(K.HYP_QUESTIONS_MAX_TEXT) == 1 and REF.th.int(K.HYP_QUESTIONS_MAX_FIELD) == 2


def test_material_block_tells_writer_why_is_already_asked():
    h = hyp("H1", B2B_SURVEY, "키오스크와 사진관", ["C10"])
    mats, _ = qn.plan_hypotheses([h], qn.cause_questions([h], {}, REF), REF)
    block = qn.material_block(mats[0], [])
    assert "원인 문항이 '왜'를 묻는 원인(이유는 다시 묻지 않고 사실이나 정도만): C10" in block
    assert "이 문항이 확인할 원인: C10" in block


def _core():
    return {sv: [Question(qid=f"Q{i}", survey=sv, text=f"회사 문항 Q{i}", qtype="척도", source=qn.CORE, seconds=8,
                          priority=0, fixed=True) for i in range(1, 6)]
            + [Question(qid="Q9", survey=sv, text="회사 문항 Q9", qtype="짧은 주관식", source=qn.CORE, seconds=30,
                        priority=0, fixed=True)] for sv in (B2B_SURVEY, B2C_SURVEY)}


DAYS = ["3일 이하", "4~7일", "8~14일", "15일 이상"]


def fact_ask(seen):
    def ask(text):
        seen.append(text)
        drafts = []
        for mid, code in re.findall(r"재료 (\S+) \(.*?\n(?:.*\n)*?이 문항이 확인할 원인: (C\d\d)", text):
            if code <= "C06":                                                     # 개인 고객: 해요체
                c = qn.QCandidate(text="최근 3개월 가격 때문에 필름을 사지 않은 적이 몇 번 있었나요?", qtype="객관식",
                                  form=qn.COUNT_FORM, options=["없음", "1번", "2~3번", "4번 이상"],
                                  option_codes=[[]] * 4, cause_codes=[code])
            else:
                c = qn.QCandidate(text="최근 3개월 인화지를 주문하고 받기까지 보통 며칠 걸렸습니까?", qtype="객관식",
                                  form=qn.COUNT_FORM, options=DAYS, option_codes=[[]] * 4, cause_codes=[code])
            drafts.append(qn.QDraft(material_id=mid, candidates=[c, c]))
        return qn.QDraftBatch(drafts=drafts, note="")
    return ask


def test_compose_orders_survey_and_skips_llm_without_askable_hypothesis():
    def no_llm(text):
        raise AssertionError("LLM을 부르면 안 됨")

    hyps = [hyp("H1", B2B_SURVEY, "키오스크와 사진관", ["C16"])]                 # C16뿐: 설문으로 묻지 않음
    qs, new, comp = qn.compose_surveys(core=_core(), hyps=hyps, freq={}, ref=REF, ask=no_llm,
                                       existing={sv: [] for sv in (B2B_SURVEY, B2C_SURVEY)}, types_present=None)
    assert new == [] and comp["draft"]["model_calls"] == 0
    b2c = [q.qid for q in qs if q.survey == B2C_SURVEY]
    assert b2c == ["Q1", "Q2", "Q3", "Q4", "Q5", "CQ-B2C", "DS03", "Q9"]       # 핵심 → 원인 → DS03 → 자유 의견
    b2b = [q.qid for q in qs if q.survey == B2B_SURVEY]
    assert b2b == ["Q1", "Q2", "Q3", "Q4", "Q5", "CQ-B2B-P", "CQ-B2B-K", "Q9"]
    assert qn.survey_seconds(qs, B2C_SURVEY) == {"": 40 + 10 + 12 + 30}
    assert qn.survey_seconds(qs, B2B_SURVEY) == {"기업과 제휴처": 80, "키오스크와 사진관": 80}   # 자기 유형 원인 문항만
    assert comp["hypothesis_plan"][0]["status"] == qn.BY_INTERVIEW


def test_compose_writes_fact_question_for_its_type_and_links_code():
    import re as _re  # noqa: F401

    h = hyp("H1", B2B_SURVEY, "키오스크와 사진관", ["C10"])
    seen = []
    qs, new, comp = qn.compose_surveys(core=_core(), hyps=[h], freq={}, ref=REF, ask=fact_ask(seen),
                                       existing={sv: [] for sv in (B2B_SURVEY, B2C_SURVEY)}, types_present=None)
    assert len(seen) == 1 and "이 문항이 확인할 원인: C10" in seen[0]
    assert [q.qid for q in new] == ["N1"] and new[0].target_types == ["키오스크와 사진관"] and new[0].fact_code == "C10"
    assert [q.qid for q in qs if q.survey == B2B_SURVEY][5:] == ["CQ-B2B-P", "CQ-B2B-K", "N1", "Q9"]
    assert qn.survey_seconds(qs, B2B_SURVEY) == {"기업과 제휴처": 80, "키오스크와 사진관": 90}
    assert comp["hypothesis_plan"][0]["question"] == "N1"


def test_over_cap_cuts_free_opinion_then_hypothesis_never_core_or_cause():
    core = {B2C_SURVEY: [Question(qid=f"Q{i}", survey=B2C_SURVEY, text=f"Q{i}", qtype="척도", source=qn.CORE, seconds=8,
                                  priority=0, fixed=True) for i in range(1, 9)]}       # 핵심 문항이 예상보다 많음(64초)
    h = hyp("H1", B2C_SURVEY, "개인 고객", ["C03"])
    qs, new, _ = qn.compose_surveys(core=core, hyps=[h], freq={}, ref=REF, ask=fact_ask([]),
                                    existing={sv: [] for sv in (B2B_SURVEY, B2C_SURVEY)}, types_present={"개인 고객"})
    b2c = {q.qid: q for q in qs if q.survey == B2C_SURVEY}
    assert set(b2c) == {*(f"Q{i}" for i in range(1, 9)), "CQ-B2C", "N1", "DS03", "F-B2C"}
    assert qn.survey_seconds(qs, B2C_SURVEY)[""] == 64 + 10 + 10 + 12 + 30         # 126초 > 120초
    notes = qn.fit_time(qs, REF)
    assert b2c["F-B2C"].status == qn.CUT_TIME and b2c["N1"].status == qn.INCLUDED   # 자유 의견부터 빼서 96초
    assert "자유 의견부터" in notes[0] and len(notes) == 1
    more = [Question(qid=f"Q{i}", survey=B2C_SURVEY, text=f"Q{i}", qtype="척도", source=qn.CORE, seconds=8, priority=0,
                     fixed=True) for i in range(9, 15)]
    qs2 = qs + more                                                               # 144초: 가설 문항을 빼도 넘음
    notes2 = qn.fit_time(qs2, REF)
    assert b2c["N1"].status == qn.CUT_TIME and b2c["CQ-B2C"].status == qn.INCLUDED
    assert all(q.status == qn.INCLUDED for q in qs2 if q.source in (qn.CORE, qn.CAUSE_SOURCE, qn.STORAGE))
    assert any(n.startswith("확인 필요") and "사람이" in n for n in notes2)       # 그래도 넘으면 사람이 정함


def test_field_and_export_follow_target_types():
    from axagent.decide import survey_export as sx
    from axagent.ingest import field

    qs = [q.model_dump() for q in qn.cause_questions([], {}, REF)]
    mine = field.questions_for("키오스크와 사진관", qs)
    assert [q["qid"] for q in mine] == ["CQ-B2B-K"]
    rows, _ = sx.export_rows(qs, "R1")
    by = {r["문항 번호"]: r for r in rows}
    assert by["CQ-B2B-P"]["대상 고객 유형"] == "기업과 제휴처" and by["CQ-B2C"]["대상 고객 유형"] == "개인 고객"
    assert by["CQ-B2B-K"]["기타 입력칸"] == "예"
    bank = sx.bank_rows(qs, "R1")
    assert ("CQ-B2B-K", "줄지 않았음", "") in [(b["문항 번호"], b["선택지"], b["원인 코드"]) for b in bank]


# --------------------------------------------------------------------------- 선택지 순서 섞기 (11/20 셋째)


def test_shuffle_keeps_other_and_none_last_and_is_stable_per_respondent():
    opts = ["필름 값이 부담돼서", "찍을 일이 없어서", "사진을 둘 곳이 없어서", "파는 곳을 찾기 어려워서", OTHER, "덜 사지 않았음"]
    a = qn.shuffled(opts, "R1|P-1|CQ-B2C")
    assert a[-2:] == [OTHER, "덜 사지 않았음"] and sorted(a[:4]) == sorted(opts[:4])
    assert a == qn.shuffled(opts, "R1|P-1|CQ-B2C")                              # 같은 응답자는 같은 순서
    firsts = {qn.shuffled(opts, f"R1|P-{i}|CQ-B2C")[0] for i in range(40)}
    assert len(firsts) >= 3                                                       # 응답자마다 첫 선택지가 다름


def test_cause_questions_shuffle_and_field_saves_order():
    from axagent.decide import survey_export as sx
    from axagent.ingest import field

    cq = next(q for q in qn.cause_questions([], {}, REF) if q.qid == "CQ-B2C").model_dump()
    assert cq["shuffle"]
    order = field.option_order("R1", "P-7", cq)
    assert order[-2:] == [OTHER, "덜 사지 않았음"] and sorted(order) == sorted(cq["options"])
    rows = field.build_rows("P-7", "개인 고객", "4", [cq], {"CQ-B2C": order[0]}, "링크", started=0.0, finished=10.0,
                            orders={"CQ-B2C": order})
    assert rows[0]["option_order"] == " / ".join(order) and rows[0]["answer"] == order[0]
    assert field.to_csv(rows).splitlines()[0].endswith("선택지 순서")
    exp, _ = sx.export_rows([cq], "R1")
    assert exp[0]["선택지 순서 섞기"].startswith("예")
    ds03 = qn.storage_question(REF).model_dump()                                 # 모두 고르기 보관 위치는 섞지 않음
    assert not ds03["shuffle"] and field.option_order("R1", "P-7", ds03) == ds03["options"]


# --------------------------------------------------------------------------- 사실·정도 답 → 처방 카드 근거 숫자


def test_fact_answers_become_card_numbers():
    bank = ChoiceBank([{"question_id": "N1", "option": o, "cause_codes": "", "qtype": "객관식", "fact_code": "C10",
                        "text": "최근 3개월 인화지를 주문하고 받기까지 보통 며칠 걸렸습니까?"} for o in DAYS])
    assert bank.facts == {"N1": ("C10", "최근 3개월 인화지를 주문하고 받기까지 보통 며칠 걸렸습니까?")}
    rows = [{"question_id": "N1", "answer": "8~14일", "customer_code": "K-1", "round": "4"},
            {"question_id": "N1", "answer": "4~7일", "customer_code": "K-2", "round": "4"},
            {"question_id": "N1", "answer": "8~14일", "customer_code": "K-3", "round": "4"}]
    one = bank.fact_lines(rows, ["C10"], {"K-1"})
    assert one == ["4회차 N1 '최근 3개월 인화지를 주문하고 받기까지 보통 며칠 걸렸습니까?' 답: 8~14일"]
    seg = bank.fact_lines(rows, ["C10"], {"K-1", "K-2", "K-3"})
    assert seg[0].endswith("답 3명: 4~7일 1명, 8~14일 2명")                    # 선택지 순서로
    assert bank.fact_lines(rows, ["C11"], {"K-1"}) == []                          # 다른 원인 카드에는 안 붙음
    from axagent.decide.card import B2B, Card

    c = Card(target="K-1", kind="거래처", customer_type="키오스크와 사진관", list_key=B2B, cause_codes=["C10"],
             cause_names=["소모품 공급 지연"], facts=one)
    assert "근거 숫자(설문 답) 4회차 N1" in c.text()



def test_generic_account_hypothesis_is_narrowed_to_its_code_type():
    """결함 시험(11/20 실제 모델): 반복된 원인에서 고른 가설은 대상이 '거래처'라, C07(제휴처 코드) 사실·정도 문항이 키오스크와
    사진관에게도 갔다. 원인 코드를 쓰는 유형으로 좁혀 그 유형에게만 묻는다."""
    h = hyp("H3", B2B_SURVEY, "거래처", ["C07"])
    mats, plan = qn.plan_hypotheses([h], qn.cause_questions([h], {}, REF), REF)
    assert plan[0]["status"] == qn.BY_QUESTION and mats[0].target_type == "기업과 제휴처"
    c = qn.QCandidate(text="최근 3개월 행사 중 필름이 모자란 횟수는 몇 번입니까?", qtype="객관식", form=qn.COUNT_FORM,
                      options=["없음", "1번", "2~3번", "4번 이상"], option_codes=[[]] * 4, cause_codes=["C07"])
    qs, new, _ = qn.compose_surveys(core=_core(), hyps=[h], freq={}, ref=REF,
                                    ask=lambda t: qn.QDraftBatch(drafts=[qn.QDraft(material_id="H3", candidates=[c, c])],
                                                                 note=""),
                                    existing={sv: [] for sv in (B2B_SURVEY, B2C_SURVEY)}, types_present=None)
    assert new[0].target_types == ["기업과 제휴처"]
    assert qn.survey_seconds(qs, B2B_SURVEY) == {"기업과 제휴처": 90, "키오스크와 사진관": 80}
