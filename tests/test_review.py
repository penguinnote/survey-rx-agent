import importlib.util
import os
from pathlib import Path

import pytest

from axagent.llm import LLM
from axagent.llm.demo import DEMO, demo_provider
from axagent.pipelines import registry
from axagent.refdata import load_refdata
from axagent.review import roles
from axagent.review.cards import HIGH, LOW, MID, ApprovalCard, ConfidenceRules, card_key, cause_confidence, cause_reason
from axagent.review.reveal import Revealer
from axagent.state import RunLocked, Runner, Store

ROOT = Path(__file__).resolve().parents[1]


def _demo_seed():
    spec = importlib.util.spec_from_file_location("demo_seed", ROOT / "scripts" / "demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def seeded(tmp_path):
    """demo_seed.py와 같은 가상 실행 3개: 매핑 확인, 데이터 판정 확인, 원인 코딩 확인 대기."""
    files = _demo_seed().write_files(tmp_path / "files")
    store = Store(tmp_path / "d.sqlite")
    runner = Runner(store, LLM(demo_provider(), db_path=tmp_path / "d.sqlite", cache=False), registry())
    cfg = {"inputs": files, "llm_mapping": False, "llm_provider": DEMO, "raw_dir": str(tmp_path / "raw")}
    ids = []
    for n in range(3):
        rid = runner.start("survey", cfg)
        runner.run(rid)
        for _ in range(n):
            runner.approve(rid, by="test")
        ids.append(rid)
    return store, runner, ids


# --------------------------------------------------------------------------- 확신 기준과 카드


def test_confidence_rules_come_from_thresholds():
    r = ConfidenceRules.from_ref(load_refdata())
    assert (r.high, r.low, r.near) == (0.8, 0.5, pytest.approx(0.05))
    assert [r.of_score(x) for x in (0.95, 0.8, 0.79, 0.5, 0.49)] == [HIGH, HIGH, MID, MID, LOW]


def test_every_approval_step_saves_a_card_with_reason_evidence_confidence(seeded):
    store, _, (a, b, c) = seeded
    for rid, step, kind, role in ((a, "map", "mapping", roles.DATA), (b, "profile", "profile", roles.DATA),
                                  (c, "cause_coding", "cause_coding", roles.SALES)):
        card = ApprovalCard.model_validate(store.get(rid, card_key(step)))
        assert card.kind == kind and card.approver == role
        assert store.pending_approval(rid)["approver"] == role
        assert card.judgments
        for j in card.judgments:
            assert j.reason and j.confidence in (HIGH, MID, LOW) and j.confidence_basis
            assert j.proposed_by in ("AI", "규칙")


def test_profile_card_shows_assumed_cost_with_range(seeded):
    store, _, (_, b, _) = seeded
    card = ApprovalCard.model_validate(store.get(b, card_key("profile")))
    assert card.assumptions and "~" in card.assumptions[0].range and card.assumptions[0].assumption
    modes = [j for j in card.judgments if j.subject.endswith("데이터 모드")]
    assert all(j.proposed_by == "규칙" for j in modes)
    assert any("기준 70% 이상" in j.reason for j in modes)


def test_profile_near_threshold_is_low_confidence():
    from axagent.ingest.profile import build_profiles
    from axagent.review.cards import profile_card

    # 응답 고객 10명 중 7명이 주문과 이어짐 → 연결률 70%, 기준 70%와 5%p 안
    responses = [{"customer_code": f"P-{i}", "customer_type": "개인 고객", "round": "1", "question_id": "Q1",
                  "answer": "3", "_source": "s", "_row": i} for i in range(10)]
    orders = [{"customer_code": f"P-{i}", "order_date": "2026-01-10", "quantity": 1} for i in range(7)]
    res = build_profiles({"responses": responses, "orders": orders}, link_threshold=0.7, holdout_share=0.2)
    card = profile_card(res, None, ConfidenceRules.from_ref(load_refdata()), step="profile", approver=roles.DATA)
    j = next(j for j in card.judgments if j.key == "개인 고객")
    assert j.confidence == LOW and "경계 근처" in j.confidence_basis and j.needs_check


def test_cause_reason_is_built_from_codebook_not_model(seeded):
    store, _, (_, _, c) = seeded
    card = ApprovalCard.model_validate(store.get(c, card_key("cause_coding")))
    names = {x.code_id: x.name for x in load_refdata().cause_codes}
    for j in card.judgments:
        if j.proposal != "원인 없음" and "C99" not in j.proposal:
            code = j.proposal.split()[0]
            assert f"{code} {names[code]}" in j.reason
    low = [j for j in card.judgments if j.needs_check]
    assert low and all(j.confidence == LOW for j in low) and all(j.group == "확인 필요" for j in low)


def test_cause_confidence_rules():
    from axagent.coding.cause import CauseResult, CodeHit

    base = dict(item_id="x", kind="자유응답", text="t")
    ok = CauseResult(**base, codes=[CodeHit(code="C10", quote="t", quote_ok=True)])
    assert cause_confidence(ok)[0] == HIGH
    assert cause_confidence(ok.model_copy(update={"retried": True}))[0] == MID
    two = ok.model_copy(update={"codes": ok.codes * 2})
    assert cause_confidence(two)[0] == MID
    assert cause_confidence(ok.model_copy(update={"status": "확인 필요", "reasons": ["유형 불일치"]}))[0] == LOW
    assert cause_reason(CauseResult(**base), {}) == "애로나 원인이 드러나지 않아 원인 없음"


# --------------------------------------------------------------------------- 표시 규칙


def test_reveal_rules():
    rv = Revealer(names={"S-101": "행복사진관", "ACC-0001": "스마일포토", "P-1": "가상상호", "P-2": "가상상호2"},
                  consent={"P-2"}, types={"S-101": "키오스크와 사진관", "P-1": "개인 고객", "P-2": "개인 고객"},
                  business_ids={"ACC-0001"})
    assert rv.customer("S-101") == "행복사진관 (S-101)"            # 거래처는 상호
    assert rv.customer("P-1") == "P-1"                            # 동의 없는 개인 고객은 코드만
    assert rv.customer("P-2") == "가상상호2 (P-2)"                 # 동의한 개인 고객만 되돌림
    assert rv.customer("X-9") == "X-9"
    text = "S-101과 ACC-0001, P-1 그리고 [이름] 사장님 [전화번호]"
    assert rv.text(text) == "행복사진관과 스마일포토, P-1 그리고 [이름] 사장님 [전화번호]"


def test_reveal_from_seeded_run(seeded):
    store, _, (_, _, c) = seeded
    rv = Revealer.from_artifacts(lambda k: store.get(c, k))
    assert rv.customer("B-202") == "가상컨벤션 (B-202)"
    assert rv.customer("P-001") == "P-001"
    assert "김가상" not in rv.text("[이름] 사장님")


# --------------------------------------------------------------------------- 실행 잠금


def test_run_lock_blocks_second_runner(seeded, tmp_path):
    store, runner, (a, _, _) = seeded
    other_pid = os.getppid()                         # 살아 있는 다른 프로세스 흉내
    assert store.acquire_lock(a, "ui-worker", pid=other_pid)
    with pytest.raises(RunLocked, match="다른 곳"):
        runner.run(a)
    store.release_lock(a, pid=other_pid)
    assert runner.run(a)["status"] == "waiting_approval"
    assert store.lock_holder(a) is None               # 끝나면 잠금을 푼다


def test_dead_process_lock_is_taken_over(seeded):
    store, runner, (a, _, _) = seeded
    assert store.acquire_lock(a, "죽은 작업자", pid=999_999)   # 없는 프로세스
    assert runner.run(a)["status"] == "waiting_approval"


def test_profile_card_and_summary_show_signals_per_type(seeded):
    store, _, (_, b, _) = seeded
    card = ApprovalCard.model_validate(store.get(b, card_key("profile")))
    sig = {j.key: j for j in card.judgments if j.group == "사각지대 신호"}
    assert set(sig) == {"키오스크와 사진관::신호", "기업과 제휴처::신호"}
    assert "구조적 공백" in sig["키오스크와 사진관::신호"].proposal
    assert "사각지대 신호" in store.pending_approval(b)["summary"]
    assert store.get(b, "signal_availability")["기업과 제휴처"]["used"]
