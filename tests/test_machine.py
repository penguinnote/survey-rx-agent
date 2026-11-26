import pytest

from axagent.llm import LLM, FakeProvider
from axagent.state import Pipeline, Runner, Step, StepResult, Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "t.sqlite")


def make_runner(store, steps):
    return Runner(store, LLM(FakeProvider()), {"p": Pipeline("p", steps)})


def test_linear_run_reaches_done(store):
    r = make_runner(store, [
        Step("a", lambda c: StepResult.next(x=1)),
        Step("b", lambda c: StepResult.next(y=c.get("x") + 1)),
    ])
    rid = r.start("p")
    run = r.run(rid)
    assert run["status"] == "done"
    assert store.get(rid, "y") == 2


def test_approval_pauses_and_resumes(store):
    r = make_runner(store, [
        Step("a", lambda c: StepResult.next(x=1), requires_approval=True),
        Step("b", lambda c: StepResult.next(y=2)),
    ])
    rid = r.start("p")
    assert r.run(rid)["status"] == "waiting_approval"
    assert store.get(rid, "y") is None
    # 대기 중에 run을 다시 불러도 진행하지 않음
    assert r.run(rid)["status"] == "waiting_approval"
    assert r.approve(rid, "ok")["status"] == "done"
    assert store.get(rid, "y") == 2


def test_reject_goes_back_with_feedback(store):
    seen = []

    def draft(c):
        seen.append(c.feedback())
        return StepResult.next(v=len(seen))

    r = make_runner(store, [
        Step("draft", draft),
        Step("approve", lambda c: StepResult.next(), requires_approval=True, on_reject="draft"),
    ])
    rid = r.start("p")
    r.run(rid)
    r.reject(rid, "근거 부족")
    assert seen == [None, "근거 부족"]
    assert [h["data"] for h in store.history(rid, "v")] == [1, 2]
    assert r.status(rid)["status"] == "waiting_approval"


def test_failure_does_not_commit_and_resume_retries_same_step(store):
    calls = {"n": 0}

    def flaky(c):
        calls["n"] += 1
        if calls["n"] == 1:
            c.put("partial", "should-not-survive")
            assert c.get("partial") == "should-not-survive"  # 같은 handler 안에서는 읽힘
            raise RuntimeError("network down")
        return StepResult.next(ok=True)

    r = make_runner(store, [Step("a", lambda c: StepResult.next(first=1)), Step("b", flaky)])
    rid = r.start("p")
    run = r.run(rid)
    assert run["status"] == "failed" and run["current_step"] == "b"
    assert store.get(rid, "ok") is None
    assert store.get(rid, "partial") is None  # 실패한 handler의 put은 저장되지 않음
    run = r.run(rid)  # 재개
    assert run["status"] == "done"
    assert store.get(rid, "ok") is True
    assert len(store.history(rid, "first")) == 1  # 완료된 단계는 다시 돌지 않음


def test_resume_from_new_runner_instance(tmp_path):
    db = tmp_path / "t.sqlite"
    steps = [Step("a", lambda c: StepResult.next(), requires_approval=True), Step("b", lambda c: StepResult.next(z=3))]
    r1 = make_runner(Store(db), steps)
    rid = r1.start("p")
    r1.run(rid)
    # 프로세스가 끝났다고 가정하고 새로 연결
    r2 = make_runner(Store(db), steps)
    assert r2.approve(rid)["status"] == "done"


def test_goto_loop_is_bounded(store):
    r = make_runner(store, [Step("a", lambda c: StepResult.go("a"), max_visits=3)])
    rid = r.start("p")
    run = r.run(rid)
    assert run["status"] == "failed"
    assert "최대 방문" in run["error"]


def test_disabled_step_is_skipped(store):
    r = make_runner(store, [
        Step("orders", lambda c: StepResult.next(o=1), enabled=lambda cfg: cfg.get("mode") == "orders"),
        Step("end", lambda c: StepResult.next(e=1)),
    ])
    rid = r.start("p", {"mode": "survey_only"})
    assert r.run(rid)["status"] == "done"
    assert store.get(rid, "o") is None and store.get(rid, "e") == 1


def test_handler_can_request_approval(store):
    r = make_runner(store, [
        Step("map", lambda c: StepResult.wait("신뢰도 낮음", mapping={"a": "b"})),
        Step("end", lambda c: StepResult.next()),
    ])
    rid = r.start("p")
    run = r.status(rid) | r.run(rid)
    assert run["status"] == "waiting_approval"
    assert store.pending_approval(rid)["summary"] == "신뢰도 낮음"


def test_failures_do_not_count_toward_max_visits(store):
    calls = {"n": 0}

    def flaky(c):
        calls["n"] += 1
        if calls["n"] <= 4:
            raise RuntimeError("일시 오류")
        return StepResult.next(ok=True)

    r = make_runner(store, [Step("a", flaky, max_visits=1)])
    rid = r.start("p")
    for _ in range(4):
        assert r.run(rid)["status"] == "failed"
    assert r.run(rid)["status"] == "done"


def test_feedback_is_cleared_after_step_succeeds(store):
    seen = []

    def draft(c):
        seen.append(c.feedback())
        return StepResult.next()

    r = make_runner(store, [
        Step("draft", draft),
        Step("gate", lambda c: StepResult.next(), requires_approval=True, on_reject="draft"),
        Step("again", lambda c: StepResult.go("draft") if len(seen) < 3 else StepResult.next()),
    ])
    rid = r.start("p")
    r.run(rid)
    r.reject(rid, "근거 부족")      # draft 재실행, 사유를 받음
    r.approve(rid)                  # again → draft로 다시 감
    assert seen[0] is None and seen[1] == "근거 부족"
    assert seen[2] is None          # 이미 반영한 사유가 다시 들어가지 않음


def test_step_llm_cache_flag_is_passed(store):
    from axagent.schemas import ReviewVerdict

    fake = FakeProvider()
    llm = LLM(fake, db_path=":memory:")

    def review(c):
        c.structured(ReviewVerdict, system="s", user="같은 입력")
        return StepResult.next()

    r = Runner(store, llm, {"p": Pipeline("p", [
        Step("r1", review, llm_cache=False), Step("r2", review, llm_cache=False)])})
    r.run(r.start("p"))
    assert len(fake.calls) == 2  # 캐시를 끈 단계는 같은 입력도 다시 부름


def test_store_is_safe_across_threads(tmp_path):
    """11/22 16부: 단계 안에서 동시에 도는 묶음이 같은 저장소 연결을 읽으면 결과가 섞여 'tuple index out of range'가 났다
    (시연 씨앗이 CPU가 바쁠 때 30번 중 1번 꼴로 카드 단계에서 실패해 실행 I의 처방 순서가 달라 보였다)."""
    from concurrent.futures import ThreadPoolExecutor

    from axagent.state import Store

    store = Store(tmp_path / "s.sqlite")
    rid = store.create_run("p", {})
    for i in range(20):
        store.put(rid, f"k{i}", {"i": i, "rows": list(range(200))}, step="s")

    def read(n):
        out = []
        for j in range(60):
            k = (n + j) % 20
            v = store.get(rid, f"k{k}")
            out.append(v["i"] == k and len(v["rows"]) == 200)
            store.history(rid, f"k{k}")
        return all(out)

    with ThreadPoolExecutor(8) as ex:
        assert all(ex.map(read, range(16)))


def test_context_masker_is_built_once_across_threads(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from axagent.boundary import masker as mk
    from axagent.state import Store
    from axagent.state.machine import Context

    store = Store(tmp_path / "s.sqlite")
    rid = store.create_run("p", {})
    built = []
    real = mk.Vocabulary.from_json

    def slow(data):
        import time

        built.append(1)
        time.sleep(0.05)
        return real(data)

    monkeypatch.setattr(mk.Vocabulary, "from_json", staticmethod(slow))
    ctx = Context(rid, "card", store, None, {})
    with ThreadPoolExecutor(4) as ex:
        ms = list(ex.map(lambda _: ctx.masker(), range(8)))
    assert len(built) == 1 and all(m is ms[0] for m in ms)
