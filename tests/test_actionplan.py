"""M16 액션플랜과 승인 ② (11/20). 묶음과 건별 확인, 안내문 초안, 반려 뒤 다시 고르기와 보류, 수신 동의, 실명 복원."""

from __future__ import annotations

import importlib.util

import pytest

from axagent.decide import actionplan as ap
from axagent.refdata import load_refdata

REF = load_refdata()
K, B, P = "키오스크와 사진관", "기업과 제휴처", "개인 고객"


def _rx(target, action, ctype, kind="거래처", status="선택", cost=0, sends=0, reason="이유"):
    return {"target": target, "action_id": action, "customer_type": ctype, "kind": kind, "status": status,
            "reason": reason, "confidence": "", "cause_codes": ["C10"], "evidence_ids": ["e1"], "notes": [],
            "numbers": {"cost": cost, "visits": 0, "sends": sends, "effect_mid": 1000, "success_p": 0.5,
                        "due": "2026-12-01"}}


def test_bundles_by_type_and_action_and_costly_items_one_by_one():
    """비용이 들지 않는 처방은 고객 유형 × 액션으로 묶고, 비용이나 할인이 드는 처방(쿠폰 포함)은 한 건씩. (S03)"""
    rx = [_rx("S-1", "A11", K), _rx("S-2", "A11", K), _rx("S-3", "A13", K, cost=100000),
          _rx("B-1", "A08", B, cost=50000), _rx("개인 고객", "A03", P, kind="세그먼트", cost=6000, sends=3),
          _rx("S-4", "A12", K, status="이번 달 한도 초과(보류)")]
    units = ap.build_units(rx, REF)
    by = {u.unit_id: u for u in units}
    assert set(by) == {f"묶음:{K}:A11", f"건별:S-3:A13", f"묶음:{B}:A08", f"건별:{P}:A03"}
    assert by[f"묶음:{K}:A11"].targets == ["S-1", "S-2"] and by[f"묶음:{K}:A11"].mode == ap.BUNDLE
    assert by[f"건별:{P}:A03"].mode == ap.SINGLE and by[f"건별:{P}:A03"].list_key == "B2C"   # 쿠폰은 건별 확인
    assert "수신 동의 3명" in by[f"건별:{P}:A03"].title()
    assert [h["target"] for h in ap.held_items(rx)] == ["S-4"]                       # 한도 초과는 승인 대상이 아님


def test_notice_code_slots_llm_slots_and_checks():
    """코드가 이름, 기한, 원인을 채우고 LLM은 자유 문장 칸만. 숫자를 쓴 칸은 한 번 다시 묻고, 그래도 걸리면 확인 필요."""
    from axagent.decide.prescribe import Target

    rx = [_rx("S-1", "A20", K), _rx("S-2", "A16", K), _rx("S-3", "A13", K, cost=100000)]
    units = ap.build_units(rx, REF)
    tg = {t: Target(target=t, kind="거래처", customer_type=K, decision="처방 확정", cause_codes=["C16"],
                    evidence=[{"id": "r1", "source": "응답", "text": "계약 끝나면 그만할까 해요"}]) for t in ("S-1", "S-2", "S-3")}
    calls = []

    def ask(text):
        calls.append(text)
        if len(calls) == 1:
            return ap.NoticeBatch(items=[
                ap.NoticeFill(unit_id="U1", slots=[ap.SlotText(name="대화 요약", text="계약 뒤 그만둘 생각")]),
                ap.NoticeFill(unit_id="A16", slots=[ap.SlotText(name="주요 보관 유형", text="앨범"),   # 액션 ID만 줘도 받음
                                                            ap.SlotText(name="추천 상품", text="4x6 사진 2장 묶음")])],
                note="")
        return ap.NoticeBatch(items=[ap.NoticeFill(unit_id="U2", slots=[
            ap.SlotText(name="추천 상품", text="업계 최고 사진 출력")])], note="")

    log = ap.draft_notices(units, tg, REF, ask=ask)
    by = {u.unit_id: u for u in units}
    a20 = by[f"묶음:{K}:A20"].notice
    assert a20.slots["상담 기한"] == "3" and a20.slots["대화 요약"] == "계약 뒤 그만둘 생각" and a20.status == ap.NOTICE_OK
    assert "S-1에서 운영 중단을 고민한다는 응답" in a20.body                         # 거래처명은 첫 대상(화면이 상호로)
    a16 = by[f"묶음:{K}:A16"].notice
    assert "## 단위 U1" in calls[0] and "## 단위 U2" in calls[0]
    assert len(calls) == 2 and "U2 추천 상품: 숫자를 씀" in calls[1] and f"묶음:{K}:A16" in log["rewritten"]
    assert a16.slots["추천 상품"] == "[확인 필요: 추천 상품]" and a16.status.startswith(ap.NOTICE_CHECK)   # 금지 표현(업계 최고)도 걸림
    assert by[f"건별:S-3:A13"].notice.status == ap.NO_NOTICE                       # 템플릿 없는 본사 실행
    assert "<data" in calls[0] and "그만할까" in calls[0]                           # 근거는 데이터 태그로


def test_notice_without_model_leaves_free_text_slots_for_check():
    rx = [_rx("개인 고객", "A01", P, kind="세그먼트", sends=3)]
    units = ap.build_units(rx, REF)
    log = ap.draft_notices(units, {}, REF, ask=None)
    n = units[0].notice
    assert n.slots["미션 기간"] == "7" and n.slots["고객명"] == "[고객명]" and n.slots["미션 주제"].startswith("[확인 필요")
    assert log["model_calls"] == 0 and n.status.startswith(ap.NOTICE_CHECK)
    assert n.hits == []                                    # [확인 필요: 칸] 자리표시의 콜론은 문체 검사에 걸리지 않음


def test_rejections_from_screen_or_terminal_and_rework_plan():
    units = ap.build_units([_rx("S-1", "A11", K), _rx("S-2", "A11", K), _rx("B-1", "A08", B)], REF)
    rej = ap.rejections_of(units, {f"묶음:{K}:A11": {"decision": ap.REJECTED, "reason": "이미 바꿈"},
                                   f"묶음:{B}:A08": {"decision": ap.APPROVED}}, None)
    assert rej == {f"묶음:{K}:A11": "이미 바꿈"}
    # 터미널에서 단위 결정 없이 반려하면 승인하지 않은 모든 단위에 사유를 붙인다
    assert set(ap.rejections_of(units, {f"묶음:{B}:A08": {"decision": ap.APPROVED}}, "전부 다시")) == {f"묶음:{K}:A11"}
    units[0].items[1].rework = 1                                                   # S-2는 이미 한 번 다시 고름
    exclude, reasons, hold = ap.rework_plan(units, rej, max_rework=1)
    assert exclude == {"S-1": {"A11"}} and hold == ["S-2|A11"] and "이미 바꿈" in reasons["S-1"]


def test_recipients_only_consenting_personal_customers():
    """동의 안 함과 동의 정보 없음은 빼고, 세그먼트 수와 발송 수의 차이가 뺀 수와 같다. 거래처는 세지 않는다. (S13)"""
    customers = [{"customer_code": c, "customer_type": P} for c in ("P-1", "P-2", "P-3", "P-4")] + [
        {"customer_code": "S-1", "customer_type": K}]
    consent = [{"customer_code": "P-1", "consent": True}, {"customer_code": "P-2", "consent": False},
               {"customer_code": "P-3", "consent": None}, {"customer_code": "S-1", "consent": False}]
    r = ap.recipients(customers, consent)
    assert r["agreed"] == ["P-1"] and r["refused"] == ["P-2", "P-3"] and r["unknown"] == ["P-4"]
    assert r["segment_total"] - len(r["agreed"]) == r["excluded"] == 3


# --------------------------------------------------------------------------- 파이프라인 (시연 데이터)


def _seed():
    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def at_plan(tmp_path):
    from axagent.llm import LLM
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    mod = _seed()
    files = mod.write_files(tmp_path / "f", docs=True)
    store = Store(tmp_path / "d.sqlite")
    prov = demo_provider()
    runner = Runner(store, LLM(prov, db_path=tmp_path / "d.sqlite", cache=False), registry())
    rid = runner.start("survey", {"inputs": files, "llm_mapping": False, "llm_provider": DEMO,
                                  "raw_dir": str(tmp_path / "raw"), "assumption_overrides": mod.DEMO_ASSUMPTIONS})
    runner.run(rid)
    for _ in range(4):
        run = runner.approve(rid, by="t")
    assert run["current_step"] == "actionplan", run.get("error")
    return store, runner, rid, prov


def test_pipeline_waits_for_lead_with_bundles_singles_and_notices(at_plan):
    from axagent.review import roles
    from axagent.review.cards import ApprovalCard, card_key

    store, _, rid, _ = at_plan
    assert store.pending_approval(rid)["approver"] == roles.LEAD
    card = ApprovalCard.model_validate(store.get(rid, card_key("actionplan")))
    assert card.kind == "actionplan" and card.edit == "action_decisions"
    units = [ap.Unit.model_validate(u) for u in card.extra["units"]]
    modes = {u.mode for u in units}
    assert modes == {ap.BUNDLE, ap.SINGLE}
    coupon = next(u for u in units if u.action_id == "A03")
    assert coupon.mode == ap.SINGLE and "2,000원 쿠폰" in coupon.notice.body                # 쿠폰 금액은 가정값에서
    assert any(h["status"] == ap.OVER_LIMIT for h in card.extra["held"])                     # 시연용 한도로 보류
    assert {a.name for a in card.assumptions} >= {"영업 담당 인원", "처방에 쓸 수 있는 방문 비율"}
    assert all(j.reason and j.evidence for j in card.judgments)


def test_reject_reworks_once_then_holds_and_logs_reason(at_plan):
    """반려 사유가 다시 고르기에 붙고, 다시 올라온 처방에 반영된다. 또 반려하면 보류. 기록이 남는다. (S14)"""
    from axagent.ui import data

    store, runner, rid, prov = at_plan
    uid = next(u["unit_id"] for u in store.get(rid, "action_units") if u["action_id"] == "A08")
    data.save_action_decisions(store, rid, {uid: {"decision": ap.REJECTED, "reason": "행사 수량은 이미 협의함"}},
                               "김팀장")
    with pytest.raises(ValueError):
        data.save_action_decisions(store, rid, {uid: {"decision": ap.REJECTED, "reason": " "}}, "김팀장")
    before = len(prov.calls)
    run = runner.reject(rid, "행사 수량은 이미 협의함", by="김팀장")
    assert run["current_step"] == "actionplan" and run["status"] == "waiting_approval", run.get("error")
    rx_calls = [c for c in prov.calls[before:] if c["schema"] == "RxBatch"]
    assert rx_calls and "승인 ② 반려 사유: " in rx_calls[0]["user"] and "행사 수량은 이미 협의함" in rx_calls[0]["user"]
    units = [ap.Unit.model_validate(u) for u in store.get(rid, "action_units")]
    redo = [i for u in units for i in u.items if i.target == "B-201" and i.rejections]
    assert redo and redo[0].action_id != "A08" and redo[0].rework == 1
    assert redo[0].rejections[-1]["reason"] == "행사 수량은 이미 협의함" and redo[0].rejections[-1]["by"] == "김팀장"
    assert not any(u.action_id == "A08" and "B-201" in u.targets for u in units)
    log = store.get(rid, "action_rework_log")
    assert log[-1]["target"] == "B-201" and log[-1]["action"] == "A08"

    # 다시 고른 처방을 또 반려하면 보류(반려)
    uid2 = next(u.unit_id for u in units if any(i.target == "B-201" and i.rejections for i in u.items))
    data.save_action_decisions(store, rid, {uid2: {"decision": ap.REJECTED, "reason": "이번 달은 제외"}}, "김팀장")
    run = runner.reject(rid, "이번 달은 제외", by="김팀장")
    rx = store.get(rid, "action_rx")
    held = [p for p in rx if p["target"] == "B-201" and p["status"] == ap.HELD_REJECTED]
    assert held and "이번 달은 제외" in held[0]["notes"][-1]
    assert store.get(rid, "action_rework_log")[-1]["result"] == ap.HELD_REJECTED


def test_approve_builds_action_plan_with_consent_and_reveal(at_plan):
    """승인 뒤 액션플랜. 발송은 수신 동의 개인 고객에게만, 내려받기에서 거래처는 상호로, 대표자 이름은 나오지 않는다. (S13)"""
    from axagent.ui import data

    store, runner, rid, _ = at_plan
    run = runner.approve(rid, by="김팀장")
    assert run["current_step"] == "questionnaire", run.get("error")
    plan = store.get(rid, "action_plan")
    rec = plan["recipients"]
    assert rec["agreed"] == ["P-001", "P-003", "P-005"] and rec["refused"] == ["P-002", "P-004", "P-006"]
    assert plan["approved_by"] == "김팀장" and plan["rows"]
    # 터미널에서 승인해도 빈칸이 남은 안내문(A11 발주 주기, A08 하객 수)은 액션플랜에서 빠지고 보류로 남는다
    stuck = {h["action_id"] for h in plan["held"] if h["status"] == "보류(안내문 빈칸)"}
    assert {"A11", "A08"} <= stuck and not any(r["액션"].startswith(("A11", "A08")) for r in plan["rows"])
    rows, text = data.action_plan_export(store, rid)
    assert any("가상웨딩홀" in r["대상"] for r in rows) and "김가상" not in text and "최가상" not in text
    sends = [r for r in rows if r["고객 유형"] == P and r["실행 방식"] == "발송"]
    assert sends and all(r["받는 사람"] == 3 for r in sends)                         # 3명이라 대조군 없음
    assert [x["회사 고객 ID"] for x in plan["send_list"]][:3] == ["P-001", "P-003", "P-005"] and not plan["control_list"]
    assert set(plan["send_list"][0]) == {"회사 고객 ID", "묶음", "액션", "안내문 템플릿", "발송 시스템이 채울 칸"}  # 전화번호 없음
    assert {r["발송 시스템이 채울 칸"] for r in plan["send_list"]} >= {"고객명, 고유 링크"}


def test_inbox_requires_every_unit_decided_before_approval(at_plan, monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest

    from axagent.review import roles

    store, _, rid, _ = at_plan
    aid = store.pending_approval(rid)["id"]
    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "d.sqlite"))

    def inbox():
        from axagent.ui import inbox as ib

        ib.render()

    at = AppTest.from_function(inbox, default_timeout=30)
    at.session_state["user_role"] = roles.LEAD
    at.session_state["user_name"] = "김팀장"
    at.run()
    assert not at.exception
    assert any(h.value == "처방 실행 승인 (승인 ②)" for h in at.subheader)
    assert at.button(key=f"approve:{aid}").disabled                                   # 결정 전 단위가 있음
    units = store.get(rid, "action_units")
    for u in units:
        at.radio(key=f"ap:{aid}:{u['unit_id']}").set_value(ap.APPROVED)
    at.button(key=f"ap_save:{aid}").click().run()
    assert any("승인할 수 없습니다" in e.value for e in at.error)                       # 빈칸 안내문은 승인 안 됨
    assert not store.get(rid, "action_decisions")
    a11 = f"묶음:{K}:A11"
    at.text_input(key=f"apn:{aid}:{a11}:발주 주기").input("14")
    at.text_input(key=f"apn:{aid}:{a11}:기본 발주량").input("3")
    at.text_input(key=f"apn:{aid}:{a11}:담당자 연락처").input("영업지원팀 내선 123")       # 회사 고정값은 우리가 채움
    at.button(key=f"apn_save:{aid}:{a11}").click().run()
    u11 = next(ap.Unit.model_validate(u) for u in store.get(rid, "action_units") if u["unit_id"] == a11)
    assert u11.notice.status == ap.EDIT_OK and u11.notice.edited_by == "김팀장" and "14일" in u11.notice.body
    assert store.get(rid, "action_notice_edits")[-1]["unit"] == a11
    a08 = next(u["unit_id"] for u in units if u["action_id"] == "A08")
    at.text_input(key=f"apn:{aid}:{a08}:하객 수").input("200")
    at.text_input(key=f"apn:{aid}:{a08}:필름 수량").input("40")
    at.text_input(key=f"apn:{aid}:{a08}:주문 링크").input("자사몰 주문 페이지")
    at.button(key=f"apn_save:{aid}:{a08}").click().run()
    for u in units:
        at.radio(key=f"ap:{aid}:{u['unit_id']}").set_value(ap.APPROVED)
    at.button(key=f"ap_save:{aid}").click().run()
    assert not at.exception
    assert all(d["decision"] == ap.APPROVED and d["by"] == "김팀장" for d in store.get(rid, "action_decisions").values())
    at.checkbox(key=f"confirm:{aid}").check().run()
    assert not at.button(key=f"approve:{aid}").disabled


def test_without_sales_memo_table_sales_actions_need_route_check(at_plan):
    """본선 데이터에 영업 메모 표가 없으면 실행 방식이 '영업'인 단위에 '실행 경로 확인 필요'와 이유가 붙는다(11/20).
    (영업 메모가 없는 시연 데이터는 D4 근거 출처 기준에 걸려 처방 확정 거래처가 없으므로, 처방이 있는 실행에서 표만 비운다)"""
    from axagent.pipelines.survey import actionplan
    from axagent.review.cards import ApprovalCard, card_key
    from axagent.state.machine import Context

    store, runner, rid, _ = at_plan
    store.put(rid, "table:sales_memos", [], step="test")
    ctx = Context(rid, "actionplan", store, runner.llm, store.get_run(rid)["config"])
    res = actionplan(ctx)
    units = res.artifacts["action_units"]
    sales = [u for u in units if u["channel"] == "영업"]
    assert sales and all(any(f.startswith(ap.ROUTE_CHECK) and "영업 메모 표가 없어" in f for f in u["flags"])
                         for u in sales)
    assert all(not u["flags"] for u in units if u["channel"] != "영업")
    card = ApprovalCard.model_validate(res.artifacts[card_key("actionplan")])
    flagged = [j for j in card.judgments if j.key in {u["unit_id"] for u in sales}]
    assert flagged and all(j.confidence == "낮음" and ap.ROUTE_CHECK in j.confidence_basis for j in flagged)
    assert any(ap.ROUTE_CHECK in w for w in card.warnings) and "실행 경로 확인 필요" in res.message
    assert sorted(res.artifacts["action_log"]["route_check"]) == sorted(u["unit_id"] for u in sales)


def test_flag_routes_only_sales_channel_and_clears_when_memos_arrive():
    units = ap.build_units([_rx("S-1", "A12", K), _rx("S-2", "A11", K), _rx("개인 고객", "A01", P, kind="세그먼트")], REF)
    assert ap.flag_routes(units, has_memos=False) == [f"묶음:{K}:A12"]                 # A11은 본사, A01은 발송
    assert ap.flag_routes(units, has_memos=True) == [] and not any(u.flags for u in units)


def test_with_sales_memo_table_no_route_check(at_plan):
    store, _, rid, _ = at_plan
    assert store.get(rid, "table:sales_memos")
    assert not any(u["flags"] for u in store.get(rid, "action_units"))



def test_control_group_is_per_person_per_segment_and_changes_by_round():
    """대조군은 세그먼트마다 한 명단(사람 단위). 대조군은 그 달 어떤 처방 안내문도 받지 않는다. 씨앗에 회차를 넣어
    같은 사람이 매달 대조군이 되지 않게 하고, 같은 회차면 같은 사람. 거래처와 20명 미만에는 없음."""
    rx = [_rx("개인 고객", "A01", P, kind="세그먼트", sends=25), _rx("개인 고객", "A03", P, kind="세그먼트", cost=1, sends=25),
          _rx("S-1", "A11", K)]
    units = ap.build_units(rx, REF)
    agreed = [f"P-{i:03d}" for i in range(25)]
    got = ap.assign_controls(units, agreed, share=REF.th.ratio("대조군 비율"), min_n=REF.th.int("대조군 최소 대상 수"),
                             round_="2")
    by = {u.unit_id: u for u in units}
    a01, a03 = by[f"묶음:{P}:A01"], by[f"건별:{P}:A03"]
    assert got == {P: 3} and a01.control == a03.control and len(a01.control) == 3      # 묶음이 달라도 같은 사람
    assert not by[f"묶음:{K}:A11"].control and not by[f"묶음:{K}:A11"].recipients
    assert ap.control_text(a01) == "대조군 3명은 이번 달 보내지 않음 (발송 22명)"
    same = ap.pick_control(agreed, share=0.1, min_n=20, segment=P, round_="2")
    other = [ap.pick_control(agreed, share=0.1, min_n=20, segment=P, round_=str(r)) for r in range(3, 8)]
    assert same == a01.control and any(o != same for o in other)                      # 회차가 바뀌면 다시 뽑음
    assert ap.pick_control(agreed[:19], share=0.1, min_n=20, segment=P, round_="2") == []
    sends, controls, notes = ap.send_lists([a01, a03], REF)
    assert len(controls) == 3 and {c["회사 고객 ID"] for c in controls} == set(a01.control)   # 세그먼트마다 한 번
    assert len(sends) == 44 and not {r["회사 고객 ID"] for r in sends} & set(a01.control)       # 어떤 안내문도 안 감
    assert {r["발송 시스템이 채울 칸"] for r in sends} == {"고객명, 고유 링크"}
    a01.recipients = a01.recipients + ["010-1234-5678"]
    _, _, notes = ap.send_lists([a01], REF)
    assert notes and "전화번호" in notes[0]


def test_company_slots_block_until_filled_and_send_system_slots_do_not():
    from axagent.decide.prescribe import Assumptions

    units = ap.build_units([_rx("S-1", "A11", K), _rx("개인 고객", "A03", P, kind="세그먼트", cost=1, sends=3)], REF)
    ap.draft_notices(units, {}, REF, ask=None, asm=Assumptions(REF))
    a11, a03 = units
    assert a11.notice.slots["담당자 연락처"] == "[확인 필요: 담당자 연락처]" and "담당자 연락처" in ap.notice_blocked(a11)
    assert a03.notice.slots["고객명"] == "[고객명]" and ap.notice_blocked(a03) is None       # 발송 시스템이 채움
    again = ap.build_units([_rx("S-1", "A11", K)], REF)
    ap.draft_notices(again, {}, REF, ask=None, values=ap.notice_values(REF, {"담당자 연락처": "영업지원팀 내선 123"}))
    assert again[0].notice.slots["담당자 연락처"] == "영업지원팀 내선 123"
    t = ap.template_for("A20", REF)
    assert "대화 내용은 '계약 뒤 그만둘 생각'입니다." in ap.compose(t, {"거래처명": "B-1", "상담 기한": "3",
                                                                   "대화 요약": "계약 뒤 그만둘 생각"})


def test_edit_notice_rechecks_banned_expressions_and_send_slots_are_locked():
    from axagent.decide.prescribe import Target

    units = ap.build_units([_rx("S-1", "A16", K)], REF)
    tg = {"S-1": Target(target="S-1", kind="거래처", customer_type=K, decision="처방 확정", cause_codes=["C12"])}
    ap.draft_notices(units, tg, REF, ask=None)
    u = units[0]
    assert ap.notice_blocked(u) and "추천 상품" in ap.notice_blocked(u)
    e = ap.edit_notice(u, {"주요 보관 유형": "앨범", "추천 상품": "업계 최고 사진"}, REF, by="김팀장")
    assert ap.notice_blocked(u) and "금지 표현" in ap.notice_blocked(u) and e["status"].startswith(ap.NOTICE_CHECK)
    ap.edit_notice(u, {"추천 상품": "큰 사이즈 사진 출력"}, REF, by="김팀장")
    assert ap.notice_blocked(u) is None and u.notice.status == ap.EDIT_OK
    with pytest.raises(ValueError):
        ap.edit_notice(u, {"고객명": "홍길동"}, REF, by="김팀장")


def test_particles_follow_the_filled_word():
    """실제 시험에서 gpt-5가 채운 '다이어리용 소형 인화' 뒤에 템플릿의 '을'이 붙던 일 (11/20)."""
    assert ap.josa("다이어리용 소형 인화", "을") == "를" and ap.josa("큰 사이즈 사진 출력", "을") == "을"
    assert ap.josa("앨범", "가") == "이" and ap.josa("다이어리", "이") == "가" and ap.josa("앨범", "로") == "으로"
    assert ap.josa("다이어리", "으로") == "로" and ap.josa("필름", "로") == "으로" and ap.josa("서울", "으로") == "로" and ap.josa("[확인 필요: x]", "을") == "을"
    t = ap.template_for("A16", REF)
    body = ap.compose(t, {"거래처명": "S-1", "주요 보관 유형": "다이어리", "추천 상품": "다이어리용 소형 인화"})
    assert "다이어리용 소형 인화를 매장 화면" in body and "다이어리 비중이" in body


def test_notice_writer_defaults_to_gpt5_and_falls_back_to_mini_once(tmp_path, monkeypatch):
    """안내문은 gpt-5(11/20 결정: mini가 근거와 반대 사실을 씀). 실패하면 mini로 한 번 넘어가고 기록한다."""
    from axagent.config import Settings
    from axagent.llm import LLM
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    monkeypatch.setenv("AX_LLM_PROVIDER", "openai")
    monkeypatch.delenv("AX_STEP_MODEL", raising=False)
    assert Settings().step_models["actionplan"] == "gpt-5"

    class Flaky:
        def __init__(self):
            self.p, self.model, self.name, self.seen = demo_provider(), "fake-demo", "fake-demo", []

        def structured(self, *, system, user, schema, model=None, effort=None, max_output_tokens=None):
            self.seen.append((schema.__name__, model))
            if schema.__name__ == "NoticeBatch" and model == "gpt-5":
                raise TimeoutError("안내문 모델 응답 시간 초과")
            return self.p.structured(system=system, user=user, schema=schema, model=model, effort=effort)

    mod = _seed()
    prov = Flaky()
    store = Store(tmp_path / "d.sqlite")
    llm = LLM(prov, db_path=tmp_path / "d.sqlite", cache=False, retries=0, step_models={"actionplan": "gpt-5"})
    runner = Runner(store, llm, registry())
    rid = runner.start("survey", {"inputs": mod.write_files(tmp_path / "f", docs=True), "llm_mapping": False,
                                  "llm_provider": DEMO, "raw_dir": str(tmp_path / "raw"),
                                  "actionplan_fallback_model": "gpt-5-mini"})
    runner.run(rid)
    for _ in range(4):
        run = runner.approve(rid, by="t")
    assert run["current_step"] == "actionplan", run.get("error")
    nlog = store.get(rid, "action_log")["notices"]
    assert nlog["model"] == "gpt-5" and nlog["fallbacks"] and nlog["fallbacks"][0]["to"] == "gpt-5-mini"
    assert ("NoticeBatch", "gpt-5") in prov.seen and ("NoticeBatch", "gpt-5-mini") in prov.seen


def test_notice_slots_drop_evidence_ids():
    """16부: 안내문 칸에 모델이 근거 ID(R:응답.csv#csv:6:Q9 등)를 쓰면 코드가 뺀다."""
    from axagent.decide.prescribe import Target

    rx = [_rx("S-1", "A20", K)]
    units = ap.build_units(rx, REF)
    tg = {"S-1": Target(target="S-1", kind="거래처", customer_type=K, decision="처방 확정", cause_codes=["C16"],
                        evidence=[{"id": "r1", "source": "응답", "text": "계약 끝나면 그만할까 해요"}])}

    def ask(text):
        return ap.NoticeBatch(items=[ap.NoticeFill(unit_id="U1", slots=[
            ap.SlotText(name="대화 요약", text="계약 뒤 그만둘 생각(R:응답.csv#csv:6:Q9)")])], note="")

    ap.draft_notices(units, tg, REF, ask=ask)
    n = units[0].notice
    assert n.slots["대화 요약"] == "계약 뒤 그만둘 생각" and "R:응답" not in n.body
