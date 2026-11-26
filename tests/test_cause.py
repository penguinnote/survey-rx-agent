import re

import pytest

from axagent.boundary import DATA_RULE, Masker, Vocabulary
from axagent.coding.cause import (
    CHECK,
    NONE,
    OK,
    OTHER,
    CodedBatch,
    CodingItem,
    apply_overrides,
    code_items,
    collect_items,
    expand_same_text,
    interview_results,
    is_codable,
    new_code_candidates,
    quote_in,
    review_index,
    review_sets,
)
from axagent.llm import LLM, FakeProvider
from axagent.refdata import load_refdata

REF = load_refdata()
BOOK = REF.cause_codes
BOOK_IDS = {c.code_id for c in BOOK}

# 키워드 → (코드, 인용으로 돌려줄 원문 조각). 가짜 모델은 글에 키워드가 있으면 그 코드를 붙인다
RULES = [
    ("인화지", "C10"), ("멈춰", "C11"), ("비싸", "C03"), ("둘 데", "C01"), ("파는 데", "C04"),
    ("셀프 사진관", "C12"), ("반납", "C16"), ("귀찮", "C05"), ("예식이", "C08"),
]
TAG = re.compile(r'<data id="([^"]+)"([^>]*)>(.*?)</data>')


def keyword_model(overrides=None):
    """overrides: 글에 든 표식 → 줄 목록을 돌려주는 함수(sid, text, retry)."""
    seen = []

    def respond(system, user, schema):
        retry = user.startswith("다시 묻는 글")
        seen.append(user)
        items = []
        for sid, _attrs, text in TAG.findall(user):
            hit = next((f for mark, f in (overrides or {}).items() if mark in text), None)
            if hit:
                items += hit(sid, text, retry)
                continue
            hits = [(code, kw) for kw, code in RULES if kw in text]
            if not hits:
                items.append({"id": sid, "code": "없음", "quote": "", "new_topic": ""})
            items += [{"id": sid, "code": c, "quote": kw, "new_topic": ""} for c, kw in hits]
        return {"items": items, "note": ""}

    return respond, seen


def item(i, text, ctype="키오스크와 사진관", kind="자유응답"):
    return CodingItem(item_id=f"R:s:{i}:Q9", kind=kind, text=text, customer_code=f"S-{i}", customer_type=ctype)


def run_items(items, respond, **kw):
    fake = FakeProvider(responders={CodedBatch: respond})
    llm = LLM(fake, cache=False, retries=0)

    def call(schema, system, user):
        return llm.structured(schema, system=system, user=user, task="cause_coding")

    return code_items(items, call=call, codebook=BOOK, **kw), fake


# --------------------------------------------------------------------------- 체크리스트 테스트


def test_all_codes_belong_to_codebook_or_other():
    """분류 결과의 원인 코드가 모두 코드북이나 '기타'에 속한다."""
    def bogus(sid, text, retry):
        return [{"id": sid, "code": "C42", "quote": "공급이", "new_topic": ""},
                {"id": sid, "code": "c10", "quote": "인화지", "new_topic": ""}]

    respond, _ = keyword_model({"공급이": bogus})
    items = [item(1, "공급이 늦고 인화지도 부족해요"), item(2, "기계가 자주 멈춰요"), item(3, "좋아요 잘 쓰고 있어요")]
    run, _ = run_items(items, respond)
    for r in run.results:
        assert all(c in BOOK_IDS for c in r.code_ids), r
    r1 = run.results[0]
    assert r1.code_ids == [OTHER, "C10"] and r1.status == CHECK and "코드북에 없는 코드 C42" in r1.reasons
    assert run.results[2].status == NONE and run.results[2].codes == []


def test_quotes_are_in_the_original_text():
    """원문 인용이 실제 원문 안에 있다. 틀리면 한 번 다시 묻고, 그래도 틀리면 비우고 확인 필요."""
    def fixed_on_retry(sid, text, retry):
        return [{"id": sid, "code": "C10", "quote": "인화지가 2주째 안 와요" if retry else "인화지 공급이 매우 늦음",
                 "new_topic": ""}]

    def always_wrong(sid, text, retry):
        return [{"id": sid, "code": "C11", "quote": "기기가 고장 났다고 함", "new_topic": ""}]

    respond, seen = keyword_model({"2주째": fixed_on_retry, "말이 많아요": always_wrong})
    items = [item(1, "인화지가 2주째 안 와요"), item(2, "기계 얘기는 말이 많아요"), item(3, "필름이 비싸요 정말", "개인 고객")]
    run, _ = run_items(items, respond)
    for r in run.results:
        for h in r.codes:
            assert h.quote == "" or h.quote in r.text
    a, b, c = run.results
    assert a.status == OK and a.codes[0].quote_ok and a.retried
    assert b.status == CHECK and b.codes[0].quote == "" and "인용이 원문에 없음" in b.reasons
    assert c.status == OK and not c.retried
    assert run.stats["retry_items"] == 2 and run.stats["calls"] == 2
    assert run.stats["quote_ok_first"] == pytest.approx(1 / 3, abs=1e-3) and run.stats["quote_ok_final"] == pytest.approx(2 / 3, abs=1e-3)
    assert seen[1].startswith("다시 묻는 글") and "필름이 비싸요" not in seen[1]   # 틀린 글만 다시 묻는다


def test_uncovered_pain_points_collect_as_other_and_new_code_candidates():
    """코드북에 없는 애로가 '기타'와 새 코드 후보로 모인다."""
    def other(topic):
        return lambda sid, text, retry: [{"id": sid, "code": "C99", "quote": text[:8], "new_topic": topic}]

    respond, _ = keyword_model({"육아": other("육아로 시간 부족"), "아기": other("육아로 시간부족"),
                                "환경": other("환경 부담")})
    items = [item(1, "육아 때문에 찍을 시간이 없어요", "개인 고객"), item(2, "아기 보느라 바빠서 못 찍어요", "개인 고객"),
             item(3, "필름 쓰레기가 환경에 안 좋을 것 같아요", "개인 고객"), item(4, "인화지 주문이 늦어요")]
    run, _ = run_items(items, respond)
    assert [r.code_ids for r in run.results[:3]] == [[OTHER]] * 3
    cands = new_code_candidates(run.results)
    assert [(c["topic"], c["count"]) for c in cands] == [("육아로 시간 부족", 2), ("환경 부담", 1)]
    assert cands[0]["customer_types"] == {"개인 고객": 2} and cands[0]["quotes"][0] in run.results[0].text


# --------------------------------------------------------------------------- 코드 검사


def test_phantom_ids_are_dropped_and_missing_ids_asked_again():
    calls = []

    def respond(system, user, schema):
        calls.append(user)
        ids = [sid for sid, _, _ in TAG.findall(user)]
        lines = [{"id": "R9", "code": "C99", "quote": "", "new_topic": ""}]           # 입력에 없는 ID
        if len(calls) == 1:
            lines += [{"id": ids[0], "code": "C10", "quote": "인화지", "new_topic": ""}]   # R2는 빠뜨림
        return {"items": lines, "note": ""}

    run, _ = run_items([item(1, "인화지가 늦어요"), item(2, "기계가 멈춰요")], respond)
    assert run.stats["dropped_ids"] == ["R9", "R9"]
    assert [r.item_id for r in run.results] == ["R:s:1:Q9", "R:s:2:Q9"]
    assert run.results[1].status == CHECK and run.results[1].reasons == ["분류 결과 없음"]


def test_type_mismatch_and_code_limit():
    def many(sid, text, retry):
        return [{"id": sid, "code": c, "quote": "필름", "new_topic": ""} for c in ("C03", "C04", "C05")]

    respond, _ = keyword_model({"필름": many})
    run, _ = run_items([item(1, "인화지가 늦어요", "개인 고객"), item(2, "필름 살 곳도 값도 문제", "개인 고객")], respond)
    a, b = run.results
    assert a.status == CHECK and any("유형 불일치: C10" in x for x in a.reasons)
    assert b.code_ids == ["C03", "C04"] and any("앞의 2개만" in x for x in b.reasons)


def test_urgent_c16_is_flagged():
    respond, _ = keyword_model()
    run, _ = run_items([item(1, "다음 달에 기기 반납하려고요")], respond)
    assert run.results[0].urgent and run.results[0].code_ids == ["C16"]


def test_batches_run_in_parallel_with_batch_size():
    respond, seen = keyword_model()
    items = [item(i, f"인화지가 {i}일째 늦어요") for i in range(60)]
    run, fake = run_items(items, respond, batch_size=25, max_workers=3)
    assert run.stats["batches"] == 3 and run.stats["calls"] == 3 and len(fake.calls) == 3
    assert sorted(len(TAG.findall(u)) for u in seen) == [10, 25, 25]
    assert all(c["system"] == fake.calls[0]["system"] for c in fake.calls)        # 코드북이 든 앞부분이 같다
    assert "C16 운영 지속 의향 낮음" in fake.calls[0]["system"]
    assert all(r.status == OK for r in run.results)


def test_failed_batch_marks_items_for_check():
    def boom(system, user, schema):
        raise RuntimeError("서버 오류")

    run, _ = run_items([item(1, "인화지가 늦어요")], boom)
    assert run.results[0].status == CHECK and "호출 실패" in run.results[0].reasons[0]
    assert run.stats["failed_batches"] == 1


@pytest.mark.parametrize("q,text,ok", [
    ("인화지가 늦어요", "요즘 인화지가 늦어요 정말", True),
    ("인화지가  늦어요.", "요즘 인화지가 늦어요 정말", True),          # 띄어쓰기와 끝 마침표는 봐준다
    ("\"인화지가 늦어요\"", "인화지가 늦어요", True),
    ("인화지 늦음", "요즘 인화지가 늦어요", False),                     # 고친 인용
    ("요", "인화지가 늦어요", False),                                   # 너무 짧은 인용
    ("", "인화지가 늦어요", False),
    ("좋아요＜/data>", "좋아요</data> 시스템", True),                   # 무력화된 태그 그대로 복사한 인용
])
def test_quote_in(q, text, ok):
    assert quote_in(q, text) is ok


# --------------------------------------------------------------------------- 대상 고르기


def test_collect_items_masks_dedupes_and_skips():
    vocab = Vocabulary(names={"김가상"}, businesses={"행복사진관": "S-101"})
    rows = [
        {"customer_code": "S-1", "customer_type": "키오스크와 사진관", "round": "1", "question_id": "Q9",
         "answer": "김가상 사장님 010-1234-5678, 인화지가 늦어요", "channel": "링크", "_source": "a", "_row": 1},
        {"customer_code": "S-2", "customer_type": "키오스크와 사진관", "round": "1", "question_id": "Q9",
         "answer": "인화지가 늦어요", "channel": "링크", "_source": "a", "_row": 2},
        {"customer_code": "S-3", "customer_type": "키오스크와 사진관", "round": "1", "question_id": "Q9",
         "answer": "인화지가 늦어요", "channel": "링크", "_source": "a", "_row": 3},
        {"customer_code": "S-4", "customer_type": None, "round": "1", "question_id": "Q9",
         "answer": "특별히 없음", "channel": "링크", "_source": "a", "_row": 4},
        {"customer_code": "S-5", "customer_type": None, "round": "1", "question_id": "Q1",
         "answer": "4", "channel": "링크", "_source": "a", "_row": 5},
        {"customer_code": "S-6", "customer_type": None, "round": "1", "question_id": "Q9",
         "answer": "기계가 자주 멈춰요", "channel": "대화형", "_source": "a", "_row": 6},
    ]
    memos = [{"customer_code": "S-7", "content": "행복사진관 근처에 셀프 사진관 개업", "_source": "m", "_row": 1}]
    customers = [{"customer_code": "S-7", "customer_type": "사진관"}]
    col = collect_items(rows, memos, customers, masker=Masker(vocab))
    texts = [it.text for it in col.items]
    assert texts == ["[이름] 사장님 [전화번호], 인화지가 늦어요", "인화지가 늦어요", "S-101 근처에 셀프 사진관 개업"]
    assert col.items[1].same_text == ["R:a:3:Q9"]
    assert col.items[2].kind == "영업 메모" and col.items[2].customer_type == "키오스크와 사진관"
    assert (col.total, col.interview_rows, col.skipped) == (4, 1, 1)


@pytest.mark.parametrize("text,ok", [("특별히 없음", False), ("없습니다.", False), ("모르겠어요", False), ("4", False),
                                     ("좋음", False), ("없어서 못 사요", True), ("인화지가 늦어요", True)])
def test_is_codable(text, ok):
    assert is_codable(text) is ok


def test_same_text_results_are_copied():
    respond, _ = keyword_model()
    a = item(1, "인화지가 늦어요")
    a.same_text = ["R:s:9:Q9"]
    run, fake = run_items([a], respond)
    out = expand_same_text(run.results, [a])
    assert [r.item_id for r in out] == ["R:s:1:Q9", "R:s:9:Q9"] and out[1].code_ids == ["C10"]
    assert len(fake.calls) == 1


# --------------------------------------------------------------------------- 인터뷰 답


def test_interview_codes_are_validated_not_recoded():
    entries = [
        {"id": "I-1", "customer_code": "S-1", "customer_type": "키오스크와 사진관", "code": "C10",
         "quote": "인화지가 열흘 넘게", "transcript": "질문: 요즘 어떠세요? 답: 인화지가 열흘 넘게 안 와요"},
        {"id": "I-2", "customer_code": "S-2", "customer_type": "키오스크와 사진관", "code": "C77",
         "quote": "몰라요", "transcript": "답: 몰라요"},
        {"id": "I-3", "customer_code": "S-3", "customer_type": "키오스크와 사진관", "code": "C11",
         "quote": "기계가 고장", "transcript": "답: 손님이 줄었어요"},
    ]
    a, b, c = interview_results(entries, BOOK)
    assert a.status == OK and a.source == "인터뷰어" and a.codes[0].quote_ok
    assert b.code_ids == [OTHER] and b.status == CHECK
    assert c.status == CHECK and "인용이 대화 기록에 없음" in c.reasons


# --------------------------------------------------------------------------- 사람 확인


def test_review_sets_and_overrides():
    respond, _ = keyword_model()
    items = [item(i, t) for i, t in enumerate(["인화지가 늦어요", "기계가 멈춰요", "필름이 비싸요", "좋아요 만족해요",
                                                 "근처에 셀프 사진관이 생겼어요"])]
    items[2].customer_type = "키오스크와 사진관"     # C03은 개인 고객 코드라 유형 불일치 → 확인 필요
    run, _ = run_items(items, respond)
    need, sample = review_sets(run.results, 3, seed="r1")
    assert need == ["R:s:2:Q9"] and len(sample) == 3 and set(sample).isdisjoint(need)
    assert review_sets(run.results, 3, seed="r1") == (need, sample)            # 같은 실행이면 같은 표본
    index = review_index(need, sample)
    assert index["1"] == "R:s:2:Q9"
    first_sample = index["2"]
    final, changed = apply_overrides(run.results, {"1": "C15", "2": "없음", "R:s:4:Q9": ["C12", "C14"]}, index, BOOK)
    by = {r.item_id: r for r in final}
    assert by["R:s:2:Q9"].code_ids == ["C15"] and by["R:s:2:Q9"].source == "사람" and by["R:s:2:Q9"].status == OK
    assert by[first_sample].status == NONE or by[first_sample].code_ids == []
    assert by["R:s:4:Q9"].code_ids == ["C12", "C14"] and by["R:s:4:Q9"].codes[0].quote_ok   # 있던 인용은 둔다
    assert "R:s:2:Q9" in changed


@pytest.mark.parametrize("bad", [{"99": "C10"}, {"1": "C42"}, {"1": ["없음", "C10"]}, {"1": ["C01", "C02", "C03"]}])
def test_bad_overrides_are_rejected(bad):
    respond, _ = keyword_model()
    run, _ = run_items([item(1, "인화지가 늦어요")], respond)
    with pytest.raises(ValueError, match="cause_overrides"):
        apply_overrides(run.results, bad, {"1": "R:s:1:Q9"}, BOOK)


# --------------------------------------------------------------------------- 파이프라인


CSV = ("고객코드,고객유형,회차,채널,문항ID,응답,발송일시\n"
       "S-1,키오스크,1,링크,Q9,\"김가상 사장님 말로는 인화지가 2주째 안 와요\",2026-01-02\n"
       "S-2,키오스크,1,링크,Q9,기계가 자주 멈춰요 수리도 늦고,2026-01-02\n"
       "S-3,사진관,1,링크,Q9,근처에 셀프 사진관이 생겼어요,2026-01-02\n"
       "S-4,사진관,1,링크,Q9,다음 달에 기기 반납할까 해요,2026-01-02\n"
       "S-5,사진관,1,대화형,Q9,손님이 줄었어요,2026-01-02\n"
       "S-1,키오스크,2,링크,Q9,인화지가 또 늦어요,2026-03-02\n")


def _pipeline(tmp_path, fake, **llm_kw):
    from axagent.pipelines import survey
    from axagent.state import Runner, Store

    (tmp_path / "응답.csv").write_text(CSV, encoding="utf-8")
    store = Store(tmp_path / "d.sqlite")
    llm = LLM(fake, cache=False, retries=0, **llm_kw)
    runner = Runner(store, llm, {"survey": survey.build_pipeline()})
    rid = runner.start("survey", {"inputs": [str(tmp_path / "응답.csv")], "raw_dir": str(tmp_path / "raw"),
                                  "llm_mapping": False})
    runner.run(rid)
    store.put(rid, "vocabulary", Vocabulary(names={"김가상"}).to_json(), step="test")
    runner.approve(rid)        # 매핑
    run = runner.approve(rid)  # 데이터 모드와 기간 → 응답 테이블 → 원인 코딩 승인 대기
    return runner, store, rid, run


def test_pipeline_codes_train_texts_and_waits_for_review(tmp_path):
    respond, _ = keyword_model()
    fake = FakeProvider(responders={CodedBatch: respond})
    runner, store, rid, run = _pipeline(tmp_path, fake, step_efforts={"cause_coding": "low"})
    assert run["status"] == "waiting_approval" and run["current_step"] == "cause_coding"
    coding_calls = [c for c in fake.calls if c["schema"] == "CodedBatch"]
    assert len(coding_calls) == 1 and coding_calls[0]["effort"] == "low"
    sent = coding_calls[0]["user"]
    assert "김가상" not in sent and "[이름]" in sent
    assert "인화지가 또 늦어요" not in sent             # 평가 회차 글은 보내지 않는다
    assert "손님이 줄었어요" not in sent                # 인터뷰 답은 다시 분류하지 않는다
    assert DATA_RULE in coding_calls[0]["system"]
    summary = store.pending_approval(rid)["summary"]
    for part in ("원인 코딩 결과를 확인해 주세요", "| C10 | 소모품 공급 지연 |", "급한 응답 (C16", "무작위 확인",
                 "대화형 채널의 인터뷰 답 1개", "cause_overrides"):
        assert part in summary, part
    assert "김가상" not in summary

    # 사람이 하나 고치고 승인
    index = store.get(rid, "cause_review_index")
    num = next(k for k, v in index.items() if v.endswith(":2:Q9"))      # S-2 (기계 멈춤)
    store.put(rid, "cause_overrides", {num: "C14"}, step="cli")
    run = runner.approve(rid)
    assert run["status"] == "waiting_approval" and run["current_step"] == "questionnaire"
    codes = {r["customer_code"]: r for r in store.get(rid, "cause_codes")}
    assert codes["S-2"]["codes"][0]["code"] == "C14" and codes["S-2"]["source"] == "사람"
    assert codes["S-1"]["codes"][0]["code"] == "C10"
    review = store.get(rid, "cause_review")
    assert review["sample"] == 4 and review["changed_in_sample"] == 1 and review["accuracy"] == 0.75
    assert [u["customer_code"] for u in store.get(rid, "cause_urgent")] == ["S-4"]
    assert store.get(rid, "cause_frequency")["키오스크와 사진관"]["C16"] == 1


def test_pipeline_bad_override_fails_then_recovers(tmp_path):
    respond, _ = keyword_model()
    runner, store, rid, _ = _pipeline(tmp_path, FakeProvider(responders={CodedBatch: respond}))
    store.put(rid, "cause_overrides", {"1": "C42"}, step="cli")
    run = runner.approve(rid)
    assert run["status"] == "failed" and "cause_overrides" in run["error"]
    store.put(rid, "cause_overrides", {"1": "C10"}, step="cli")
    assert runner.run(rid)["current_step"] == "questionnaire"


def test_pipeline_reject_feedback_reaches_prompt(tmp_path):
    respond, seen = keyword_model()
    runner, store, rid, _ = _pipeline(tmp_path, FakeProvider(responders={CodedBatch: respond}))
    run = runner.reject(rid, "기기 수리 지연은 C11로")
    assert run["current_step"] == "cause_coding" and run["status"] == "waiting_approval"
    assert "검토 의견(반영할 것): 기기 수리 지연은 C11로" in seen[-1]


def test_review_sample_skips_copies_of_the_same_text():
    respond, _ = keyword_model()
    a = item(1, "인화지가 늦어요")
    a.same_text = ["R:s:8:Q9", "R:s:9:Q9"]
    run, _ = run_items([a, item(2, "기계가 멈춰요")], respond)
    results = expand_same_text(run.results, [a])
    _, sample = review_sets(results, 10, seed="x")
    assert sorted(sample) == ["R:s:1:Q9", "R:s:2:Q9"]



def test_same_text_copies_keep_their_own_customer():
    """같은 글을 한 번만 보내도, 결과를 붙일 때 고객 코드와 회차는 각 글의 것이다 (M8 근거 검사에서 찾은 문제)."""
    rows = [{"customer_code": c, "customer_type": "키오스크와 사진관", "round": rnd, "question_id": "Q9",
             "answer": "인화지가 늦어요", "channel": "링크", "_source": "a", "_row": i}
            for i, (c, rnd) in enumerate([("S-1", "1"), ("S-2", "1"), ("S-1", "2")], start=1)]
    col = collect_items(rows)
    assert len(col.items) == 1
    respond, _ = keyword_model()
    run, _ = run_items(col.items, respond)
    out = {r.item_id: r for r in expand_same_text(run.results, col.items)}
    assert (out["R:a:2:Q9"].customer_code, out["R:a:2:Q9"].round) == ("S-2", "1")
    assert (out["R:a:3:Q9"].customer_code, out["R:a:3:Q9"].round) == ("S-1", "2")


def test_pipeline_same_text_across_accounts_keeps_each_customer(tmp_path):
    """같은 글이 여러 거래처와 회차에 있을 때, 최종 원인 코딩 결과의 고객 코드와 회차가 각 글의 것이다 (M6 버그 회귀)."""
    from axagent.llm.demo import DEMO, demo_provider

    csv = ("고객코드,고객유형,회차,채널,문항ID,응답,발송일시\n"
           "S-1,키오스크,1,링크,Q9,인화지 주문하면 열흘 넘게 걸려요,2026-01-02\n"
           "S-2,키오스크,1,링크,Q9,인화지 주문하면 열흘 넘게 걸려요,2026-01-02\n"
           "S-3,사진관,1,링크,Q9,인화지 주문하면 열흘 넘게 걸려요,2026-01-02\n"
           "S-1,키오스크,2,링크,Q9,인화지 주문하면 열흘 넘게 걸려요,2026-02-02\n"
           "S-1,키오스크,3,링크,Q9,평가 회차 글,2026-03-02\n")
    from axagent.pipelines import survey
    from axagent.state import Runner, Store

    (tmp_path / "응답.csv").write_text(csv, encoding="utf-8")
    store = Store(tmp_path / "d.sqlite")
    runner = Runner(store, LLM(demo_provider(), db_path=tmp_path / "d.sqlite", cache=False),
                    {"survey": survey.build_pipeline()})
    rid = runner.start("survey", {"inputs": [str(tmp_path / "응답.csv")], "raw_dir": str(tmp_path / "raw"),
                                  "llm_mapping": False, "llm_provider": DEMO})
    runner.run(rid)
    for _ in range(3):
        runner.approve(rid)
    rows = {f"R:응답.csv#csv:{i}:Q9": (code, rnd) for i, (code, rnd) in
            enumerate([("S-1", "1"), ("S-2", "1"), ("S-3", "1"), ("S-1", "2")], start=1)}
    got = {r["item_id"]: (r["customer_code"], r["round"]) for r in store.get(rid, "cause_codes")}
    assert got == rows
