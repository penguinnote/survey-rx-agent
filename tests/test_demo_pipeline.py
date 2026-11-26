from axagent.llm import LLM, FakeProvider
from axagent.pipelines import demo
from axagent.schemas import ReviewVerdict
from axagent.state import Runner, Store

GOOD_DRAFTS = {
    "items": [{
        "target": "P-001", "cause_codes": ["C01"], "action_id": "A02", "title": "휴면 쿠폰",
        "rationale": "재구매 의향 낮음",
        "evidence": {"response_ids": ["R002"], "metric_refs": [], "quote": "2"},
    }]
}


def test_demo_end_to_end_with_review_rejection(tmp_path):
    verdicts = iter([
        {"approved": False, "issues": [], "feedback_for_revision": "근거 응답을 더 붙일 것"},
        {"approved": True, "issues": [], "feedback_for_revision": ""},
    ])
    fake = FakeProvider(responders={
        "PrescriptionDraftList": GOOD_DRAFTS,
        ReviewVerdict: lambda s, u, schema: next(verdicts),
    })
    store = Store(tmp_path / "d.sqlite")
    runner = Runner(store, LLM(fake, cache=False), {"demo": demo.build()})
    rid = runner.start("demo")

    assert runner.run(rid)["current_step"] == "map"          # 매핑 확인 대기
    run = runner.approve(rid)
    assert run["status"] == "waiting_approval" and run["current_step"] == "plan"

    # 검토 반려 → 처방 다시 → 통과
    assert len(store.history(rid, "cards")) == 2
    second_prompt = [c for c in fake.calls if c["schema"] == "PrescriptionDraftList"][1]["user"]
    assert "근거 응답을 더 붙일 것" in second_prompt
    # 숫자는 LLM에 보내지 않음
    assert "3000000" not in second_prompt and "3_000_000" not in second_prompt

    card = store.get(rid, "cards")[0]
    assert card["priority_score"] == 2_000_000 * 0.25 / 300_000
    assert runner.approve(rid)["status"] == "done"
