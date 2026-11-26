"""거래 유지 가치 (11/23 36부 부분 1). 스위치 꺼짐은 예전과 같고, 켜짐은 해지 위험 거래처의 유지형 처방만 바뀌는지.
모두 코드 계산(가상 모델이나 모델 호출 없음)."""

from __future__ import annotations

import datetime as dt
import importlib.util
import sys
from pathlib import Path

import pytest

from axagent.decide import retention as rt
from axagent.decide.prescribe import ACCOUNT, Assumptions, Target, fill
from axagent.refdata import load_refdata

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
DAY = dt.date(2026, 11, 25)


def _assets_on(tmp: Path) -> Path:
    spec = importlib.util.spec_from_file_location("retention_check", ROOT / "scripts" / "retention_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.assets_on(tmp / "assets_on")


@pytest.fixture(scope="module")
def refs(tmp_path_factory):
    return load_refdata(), load_refdata(_assets_on(tmp_path_factory.mktemp("a")))


def _t(code="B-04", **kw) -> Target:
    base = dict(target=code, kind=ACCOUNT, customer_type="기업과 제휴처", decision="처방 확정", cause_codes=["C16"],
                current=41.0, expected=35.66, table="orders")
    return Target(**(base | kw))


def _ret(ref, risk):
    return rt.Retention(risk=risk, metrics=rt.metrics(ref.th), months=ref.th.int("사업 효과 전망 개월 수"))


def test_switch_default_off_and_rows_present(refs):
    off, on = refs
    assert not rt.is_on(off.th) and rt.is_on(on.th)
    assert rt.metrics(off.th) == ("거래 지속 여부",) and rt.kinds(off.th) == ("해지 예고",) and rt.use_state(off.th)
    for k in ("해지 예고", "위험 상태"):
        a = off.assumptions_by_item[rt.weight_item(k)]
        assert a.low < a.value < a.high and "가정" in a.source


def test_for_run_none_when_off(refs, tmp_path):
    from axagent.state import Store

    st = Store(tmp_path / "x.sqlite")
    assert rt.for_run(st, "없는 실행", refs[0]) is None


def test_retention_action_judgment(refs):
    acts = refs[0].actions_by_id
    mets = rt.metrics(refs[0].th)
    assert {a for a, x in acts.items() if rt.is_retention_action(x, mets)} >= {"A10", "A12", "A18", "A19", "A20"}
    assert not rt.is_retention_action(acts["A09"], mets) and not rt.is_retention_action(acts["A01"], mets)


def test_risk_sources_kinds_state_and_termination(refs):
    on = refs[1]
    news = [{"id": "N-001", "customer_code": "B-04", "kind": "해지 예고"},
            {"id": "N-002", "customer_code": "B-17", "kind": "경쟁사 접촉"},
            {"id": "N-003", "customer_code": "K-05", "kind": "해지 예고"},
            {"id": "N-004", "customer_code": "K-05", "kind": "계약 해지"}]
    nums = [{"B-14": {"state_now": "위험"}, "B-04": {"state_now": "위험"}, "K-01": {"state_now": "위험"}},
            {"K-01": {"state_now": "정상"}}]
    r = rt.from_sources(on.th, 6, news=news, numbers=nums)
    assert r.risk == {"B-14": {"kind": "위험 상태", "evidence": ["주간 주문"]},
                      "B-04": {"kind": "해지 예고", "evidence": ["N-001"]}}     # 경쟁사 접촉은 대상 종류 밖, K-05는 계약 해지, K-01은 마지막이 정상


def test_fill_on_uses_retention_value_and_range(refs):
    off, on = refs
    asm = Assumptions(on)
    asm.retention = _ret(on, {"B-04": {"kind": "해지 예고", "evidence": ["N-001"]}})
    a12 = on.actions_by_id["A12"]
    n = fill(_t(), a12, asm, DAY)
    profit = 35.66 * 3000
    assert n.effect_mid == pytest.approx(profit * 0.50 * 6)
    assert (n.effect_lo, n.effect_hi) == (pytest.approx(profit * 0.30 * 6), pytest.approx(profit * 0.70 * 6))
    assert n.effect_basis == ("거래 유지 가치 = 월 이익 106,980원(기대 수준 35.66 × 마진 3,000원) × 해지 위험 가중 50%"
                              "(가정, 해지 예고 N-001) × 6개월")
    assert n.assumptions[0].startswith("해지 위험 가중: 해지 예고 50%(30~70%, 가정)")
    # 순위 공식과 비용은 그대로: 효과만 바뀜
    old = fill(_t(), off.actions_by_id["A12"], Assumptions(off), DAY)
    assert n.cost == old.cost == 50000 and old.effect_mid == pytest.approx(41 * 3000 / 100 * 5)
    n.success_p = old.success_p = 0.5
    assert n.ratio == pytest.approx(n.effect_mid * 0.5 / 50000) and n.ratio > old.ratio


def test_dropped_target_retention_replaces_recovery_not_added(refs):
    on = refs[1]
    asm = Assumptions(on)
    asm.retention = _ret(on, {"B-04": {"kind": "위험 상태", "evidence": ["주간 주문"]}})
    t = _t(dropped=True, current=20.0, expected=40.0)
    n = fill(t, on.actions_by_id["A12"], asm, DAY)
    assert n.effect_mid == pytest.approx(40 * 3000 * 0.20 * 6) and "매출 회복" not in n.effect_basis
    plain = fill(t, on.actions_by_id["A12"], Assumptions(on), DAY)
    assert plain.effect_basis.startswith("매출 회복")                    # 스위치 재료가 없으면 예전 그대로


def test_unchanged_for_non_retention_action_and_non_risk_account(refs):
    on = refs[1]
    asm = Assumptions(on)
    asm.retention = _ret(on, {"B-04": {"kind": "해지 예고", "evidence": ["N-001"]}})
    base = Assumptions(on)
    for t, aid in ((_t(), "A09"), (_t("B-02"), "A12"), (_t(dropped=True, current=20.0, expected=40.0), "A09")):
        a = on.actions_by_id[aid]
        assert fill(t, a, asm, DAY).model_dump() == fill(t, a, base, DAY).model_dump()
    seg = Target(target="개인", kind="세그먼트", customer_type="개인 고객", decision="바로 처방", cause_codes=["C01"],
                 recipients=10, per_person=1.0)
    assert fill(seg, on.actions_by_id["A01"], asm, DAY).model_dump() == fill(seg, on.actions_by_id["A01"], base, DAY).model_dump()


def test_card_text_shows_formula_and_numbers_pass_check(refs):
    from axagent.decide.card import CardAction, numbers_in

    on = refs[1]
    asm = Assumptions(on)
    asm.retention = _ret(on, {"B-04": {"kind": "해지 예고", "evidence": ["N-001"]}})
    n = fill(_t(), on.actions_by_id["A12"], asm, DAY)
    ca = CardAction(action_id="A12", name="영업 담당 방문 점검", channel="영업", owner="영업 담당", due=n.due, status="선택",
                    cost=n.cost, effect_lo=n.effect_lo, effect_mid=n.effect_mid, effect_hi=n.effect_hi,
                    effect_basis=n.effect_basis, success_p=0.5, success_basis="")
    txt = ca.effect_text()
    assert txt == "거래 유지 가치 192,564~449,316원(6개월 합, 추정) · 월 이익 106,980원 × 해지 위험 가중 50%(가정) × 6개월"
    have = numbers_in(txt)
    assert {"192,564", "449,316", "106,980", "50", "6"} <= have
    assert ":" not in txt and "→" not in txt


def test_off_card_text_unchanged(refs):
    from axagent.decide.card import CardAction

    n = fill(_t(), refs[0].actions_by_id["A12"], Assumptions(refs[0]), DAY)
    ca = CardAction(action_id="A12", name="x", channel="영업", owner="o", due=n.due, status="선택", cost=n.cost,
                    effect_lo=n.effect_lo, effect_mid=n.effect_mid, effect_hi=n.effect_hi, effect_basis=n.effect_basis,
                    success_p=0.5, success_basis="")
    assert ca.effect_text() == "예상 효과 월 3,075~9,225원(추정)"


# --------------------------------------------------------------------------- 사업 효과: 두 선이 같은 가정


def _seed(d: Path) -> dict:
    spec = importlib.util.spec_from_file_location("demo_seed", ROOT / "scripts" / "demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return {m[0]: m[1] for m in mod.seed(d / "d.sqlite", d / "demo")}


def test_impact_both_lines_use_same_assumption(tmp_path, monkeypatch):
    """시연 씨앗 실행 I + 갱신(B-04 해지 예고). 우리 처방 결과 가상 성공 2건으로 규칙 경로가 B-04에 A12를 고르게 하고 승인.
    켜짐 사업 효과: 조치하지 않으면은 해지 위험 거래처 월 이익 × 가중만큼 줄고, 처방 실행 시 기대는 B-04에서 그 값 × 성공 가능성을
    되돌린다(B-04의 다른 처방 효과는 세지 않음). 해지 위험 거래처가 없는 유형은 그대로."""
    from axagent.decide import impact as im
    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store
    from axagent.track import update as up
    from axagent.ui import data
    from test_loop_close import _own

    made = _seed(tmp_path)
    db = tmp_path / "d.sqlite"
    st = Store(db)
    rn = Runner(st, LLM(demo_provider(), db_path=db, cache=False), registry())
    base = made["I"]
    st.put(base, "rx_outcome_cases", _own(2, virtual=True))
    u = rn.start(up.UPDATE, {"base_run": base, "seed": "시험", "handoff": "rules", "force_handoff": {"represcribe": ["B-04"]}})
    rn.run(u)
    assert any(p["target"] == "B-04" and p["action_id"] == "A12" for p in st.get(u, "update_rx_picks") or [])
    rn.approve(u, by="영업 팀장")
    if st.get_run(base)["status"] == "waiting_approval":
        rn.approve(base, by="영업 팀장")
    monkeypatch.delenv("AX_ASSETS_DIR", raising=False)
    off, _, (_, _, units0) = data.impact(st, base)
    assert "retention" not in off
    monkeypatch.setenv("AX_ASSETS_DIR", str(_assets_on(tmp_path)))
    on, _, (ref, asm, units) = data.impact(st, base)
    r = on["retention"]
    b04, pk = r["accounts"]["B-04"], r["picks"]["B-04"]
    assert b04["kind"] == "해지 예고" and pk["action_id"] == "A12"
    ctype = b04["ctype"]
    margin = asm.get(b04["item"]).value
    assert b04["loss"][im.PROFIT] == pytest.approx(b04["q"] * margin * b04["w"] / 100)   # 처방 카드의 월 이익 × 가중과 같은 값
    loss = sum(a["loss"][im.PROFIT] for a in r["accounts"].values() if a["ctype"] == ctype)
    v0, v1 = im.view_of(off, ctype, im.PROFIT), im.view_of(on, ctype, im.PROFIT)
    m0 = next(x for x in v0["rows"] if x["month"] > off["today"])
    m1 = next(x for x in v1["rows"] if x["month"] > on["today"])
    assert m1["baseline"] == pytest.approx(m0["baseline"] - loss)
    k0 = im.per_customer(off["effects"], units0, im.PROFIT, statuses=(im.APPROVED,)).get("B-04")
    old_b04 = (k0.mid if k0 else 0.0) * im.ramp(1, on["settings"]["ramp_months"])
    back = (m1["expected"] - m1["baseline"]) - (m0["expected"] - m0["baseline"])
    assert back == pytest.approx(b04["loss"][im.PROFIT] * pk["success_p"] - old_b04)
    assert m1["baseline"] <= m1["low"] <= m1["expected"] <= m1["high"]
    for t in im.TYPES:
        if not any(a["ctype"] == t for a in r["accounts"].values()) and im.view_of(off, t, im.PROFIT):
            assert im.view_of(on, t, im.PROFIT)["rows"] == im.view_of(off, t, im.PROFIT)["rows"]


def test_impact_restore_full_success_returns_to_no_risk_line(refs):
    """성공 가능성 1이면 되돌리는 값이 줄어든 값과 같다(같은 가정, 이중 계산 없음)."""
    from axagent.decide import impact as im

    w = Assumptions(refs[1]).get(rt.weight_item("해지 예고"))
    lo, mid, hi = im._restore((35.66, w), 1.0)
    assert mid == pytest.approx(35.66 * 0.5) and hi == pytest.approx(35.66 * 0.5) and lo == pytest.approx(35.66 * 0.3)
    lo, mid, hi = im._restore((35.66, w), 0.5)
    assert mid == pytest.approx(35.66 * 0.5 * 0.5) and lo <= mid <= hi <= 35.66 * 0.5
