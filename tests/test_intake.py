"""회사 데이터 받아들이기 보강 (11/21 4부). 여러 표로 나뉜 가상 데이터(scripts/fake_multitable.py)로 시험한다.
실제 API는 부르지 않는다(규칙 제안과 시연용 가상 모델).

1) 고객 코드가 없어 못 붙인 표는 '쓰지 않음' 대신 [확인 필요]와 이을 수 있는 열
2) 한 단계 표 잇기: 공통 키로 다른 표의 값을 가져온다(가장 많이 나온 값, 동점이면 첫 값, 키 일치율 90% 미만 [확인 필요])
3) 고객 코드 점검: 값이 거의 다 다르면 확신을 낮춘다(모델 확신보다 우선)
4) 회차 열이 없으면 응답 시각으로 나눈다(기본 분기)
5) 고객 유형 열이 없으면 설정 파일의 기본 유형으로 두고 [확인 필요]
그리고 기존 시연 데이터와 결함 데이터의 매핑이 바뀌지 않는다(tests/fixtures/mapping_golden.json, 4부 전 코드로 만든 것).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def _load(files):
    from axagent.ingest import mapping as mp
    from axagent.ingest.masking import Pseudonymizer
    from axagent.ingest.readers import read_any

    loaded = [(Path(f).name, t) for f in files for t in read_any(Path(f)).tables]
    ids = mp.source_ids(loaded)
    ps = Pseudonymizer({})
    sums = [mp.summarize_table(sid, n, t, ps) for sid, (n, t) in zip(ids, loaded)]
    return sums, {sid: t for sid, (_, t) in zip(ids, loaded)}, ps


@pytest.fixture()
def multi(tmp_path):
    from fake_multitable import write_multitable

    from axagent.ingest import mapping as mp

    sums, tables, ps = _load(write_multitable(tmp_path / "mt"))
    m, ex = mp.propose(sums, tables)
    return m, ex, sums, tables, ps


def _t(m, name):
    return next(t for t in m.tables if t.source_id.startswith(name))


def test_existing_demo_and_defect_mappings_do_not_change():
    import mapping_snapshot as ms

    golden = json.loads((ROOT / "tests" / "fixtures" / "mapping_golden.json").read_text(encoding="utf-8"))
    assert ms.snapshot() == golden


def test_unattached_table_is_asked_not_dropped(multi):
    m, ex, *_ = multi
    tags = _t(m, "리뷰태그")
    assert tags.target_table is None
    p = next(x for x in ex["pending"] if x["source_id"] == tags.source_id)
    assert ("점수", "숫자") in [tuple(u) for u in p["useful"]] and ("메모", "글") in [tuple(u) for u in p["useful"]]
    assert p["links"] == []                                   # 다른 표와 겹치는 열이 없음


def test_link_candidates_for_olist_like_tables(tmp_path):
    """리뷰(주문 참조, 점수, 글)와 주문 품목(주문 참조, 판매처, 값) 둘 다 고객 코드가 없으면 묻고, 주문 참조로 이을 수 있다고 보인다.
    열 이름은 규칙에 없는 이름(11/21 나에서 흔한 영어 이름을 더해, 그 이름으로는 이제 바로 붙는다)."""
    from axagent.ingest import mapping as mp

    d = tmp_path / "ol"
    d.mkdir()
    (d / "reviews.csv").write_text("ord_ref,nota,comentario\n" + "".join(
        f"o{i:04d},{1 + i % 5},배송이 늦었어요 {i}\n" for i in range(40)), encoding="utf-8")
    (d / "order_items.csv").write_text("ord_ref,vend_no,valor\n" + "".join(
        f"o{i:04d},s{i % 7:02d},{1000 + i}\n" for i in range(40)), encoding="utf-8")
    sums, tables, _ = _load([d / "reviews.csv", d / "order_items.csv"])
    m, ex = mp.propose(sums, tables)
    pend = {x["source_id"].split("#")[0]: x for x in ex["pending"]}
    assert set(pend) == {"reviews.csv", "order_items.csv"}
    link = pend["reviews.csv"]["links"][0]
    assert link["column"] == "ord_ref" and link["table"].startswith("order_items") and link["overlap"] == 1.0
    card = __import__("axagent.review.cards", fromlist=["mapping_card"]).mapping_card(
        m, sums, mp.check_mapping(m, sums), [], {}, _rules(), step="map", approver="데이터", llm_used=False, extras=ex)
    j = next(x for x in card.judgments if x.key.startswith("reviews.csv"))
    assert j.needs_check and j.proposal.startswith("확인 필요") and "ord_ref ↔ order_items" in j.evidence[2].value
    assert ex["account_candidates"][0]["column"] == "vend_no"          # 거래처 코드 후보(나 3)


def _rules():
    from axagent.refdata import load_refdata
    from axagent.review.cards import ConfidenceRules

    return ConfidenceRules.from_ref(load_refdata())


def test_one_step_join_fills_customer_code_and_counts(multi):
    from axagent.ingest import mapping as mp

    m, ex, sums, tables, ps = multi
    resp = _t(m, "설문응답")
    assert resp.target_table == "responses" and resp.round_by == "분기"
    j = resp.joins[0]
    assert (j.target, j.key_column, j.from_key, j.from_value) == ("customer_code", "주문번호", "주문번호", "거래처코드")
    assert "주문번호" not in resp.question_columns
    st = ex["joins"][f"{resp.source_id}:customer_code"]
    assert st["rate"] == pytest.approx(57 / 60) and st["multi_keys"] == 2 and st["multi_rows"] == 2
    assert mp.check_mapping(m, sums) == {}
    out, rep = mp.build_tables(m, tables, ps)
    by_order = {}
    raw = tables[resp.source_id]
    for r in out["responses"]:
        by_order[raw.rows[r["_row"] - 1][0]] = r
    assert by_order["ORD00001"]["customer_code"] == "A-001"           # 가장 많이 나온 값
    assert by_order["ORD00002"]["customer_code"] == "A-002"           # 동점이면 먼저 나온 값
    assert by_order["ORD90060"]["customer_code"] is None              # 주문 표에 없는 주문번호
    assert {r["round"] for r in out["responses"]} == {"2026년 1분기", "2026년 2분기"}   # 응답 시각을 분기로
    assert rep.joins[f"{resp.source_id}:customer_code"]["multi_rows"] == 2


def test_low_join_rate_needs_check(tmp_path):
    from fake_multitable import write_multitable

    from axagent.ingest import mapping as mp
    from axagent.review.cards import mapping_card

    sums, tables, _ = _load(write_multitable(tmp_path / "low", unknown=12))
    m, ex = mp.propose(sums, tables)
    resp = _t(m, "설문응답")
    assert ex["joins"][f"{resp.source_id}:customer_code"]["rate"] == pytest.approx(48 / 60)
    card = mapping_card(m, sums, {}, [], {}, _rules(), step="map", approver="데이터", llm_used=False, extras=ex)
    j = next(x for x in card.judgments if x.key == f"{resp.source_id}::잇기::customer_code")
    assert j.needs_check and "90% 미만" in j.confidence_basis and "80%" in j.evidence[0].value
    assert "[확인 필요] 이어진 비율이 90% 미만" in mp.describe_mapping(m, {}, [], {}, ex)


def test_customer_code_check_overrides_confidence(multi):
    from axagent.review.cards import mapping_card

    m, ex, sums, *_ = multi
    pay = _t(m, "결제기록")
    a = next(x for x in pay.columns if x.target == "customer_code")
    assert a.confidence <= 0.3 and "같은 고객이 다시 나오지 않음" in a.reason
    card = mapping_card(m, sums, {}, [], {}, _rules(), step="map", approver="데이터", llm_used=True, extras=ex)
    j = next(x for x in card.judgments if x.key == f"{pay.source_id}::고객번호")
    assert j.needs_check and j.confidence == "낮음" and j.confidence_basis.startswith("코드 점검")
    order = next(x for x in _t(m, "주문내역").columns if x.target == "customer_code")
    assert order.confidence == 1.0                                      # 같은 거래처가 여러 번 나오는 표는 그대로


def test_code_check_wins_over_model_confidence(multi):
    """모델이 확신 1.00으로 낸 고객 코드도 코드 점검이 낮춘다(Olist의 주문마다 새 구매자 번호)."""
    from axagent.ingest import mapping as mp

    m, ex, sums, tables, _ = multi
    llm = mp.MappingProposal.model_validate(m.model_dump())
    for t in llm.tables:
        for a in t.columns:
            a.confidence, a.reason = 1.0, "모델 제안"
    merged, notes = mp.merge_with_rule(llm, mp.rule_propose(sums), sums)
    mp.enrich(merged, sums, tables)
    a = next(x for x in _t(merged, "결제기록").columns if x.target == "customer_code")
    assert a.confidence <= 0.3


def test_model_can_propose_join_and_bad_join_falls_back(multi):
    from axagent.ingest import mapping as mp

    m, ex, sums, tables, _ = multi
    rule = mp.rule_propose(sums)
    good = mp.MappingProposal.model_validate(m.model_dump())
    merged, notes = mp.merge_with_rule(good, rule, sums)
    assert _t(merged, "설문응답").joins and not [n for n in notes if "설문응답" in n]
    bad = mp.MappingProposal.model_validate(m.model_dump())
    _t(bad, "설문응답").joins[0].from_value = "없는열"
    merged, notes = mp.merge_with_rule(bad, rule, sums)
    assert any("설문응답" in n and "없는열" in n for n in notes)            # 검사에 걸려 규칙 제안으로


def test_missing_customer_type_uses_config_default_and_asks(multi):
    from axagent.refdata import FALLBACK_TYPE
    from axagent.review.cards import mapping_card

    m, ex, sums, *_ = multi
    resp = _t(m, "설문응답")
    assert [(c.target, c.value) for c in resp.constants] == [("customer_type", FALLBACK_TYPE)]
    card = mapping_card(m, sums, {}, [], {}, _rules(), step="map", approver="데이터", llm_used=False, extras=ex)
    j = next(x for x in card.judgments if x.key == f"{resp.source_id}::상수::customer_type")
    assert j.needs_check and "기본 유형" in j.reason
    r = next(x for x in card.judgments if x.key == f"{resp.source_id}::회차")
    assert "분기" in r.proposal and "월" in r.evidence[0].value


def test_customer_types_come_from_config_file(tmp_path):
    from axagent.ingest.mapping import normalize_customer_type
    from axagent.refdata import CUSTOMER_TYPES, load_customer_types

    assert CUSTOMER_TYPES == ("개인 고객", "기업과 제휴처", "키오스크와 사진관")
    assert normalize_customer_type("웨딩홀") == "기업과 제휴처" and normalize_customer_type("개인사진관") == "키오스크와 사진관"
    p = tmp_path / "t.csv"
    p.write_text("고객 유형,종류,다른 이름,유형 열이 없을 때\n일반 소비자,개인,소비자,\n판매자,거래처,seller;판매,예\n",
                 encoding="utf-8")
    rows = load_customer_types(p)
    assert [r["name"] for r in rows] == ["일반 소비자", "판매자"] and rows[1]["fallback"] and rows[1]["aliases"] == ["seller", "판매"]


def test_inbox_edit_keeps_joins_and_round(multi):
    from axagent.ui import data

    m, ex, sums, *_ = multi
    resp = _t(m, "설문응답")
    new = data.apply_table_edit(m, resp.source_id, target_table="responses",
                                assignments={a.column: a.target for a in resp.columns}, question_columns=resp.question_columns,
                                constants={c.target: c.value for c in resp.constants},
                                joins=[{"target": "customer_code", "key_column": "주문번호", "from_table": resp.joins[0].from_table,
                                        "from_key": "주문번호", "from_value": "거래처코드"},
                                       {"target": None, "key_column": float("nan"), "from_table": None, "from_key": None,
                                        "from_value": None}],
                                round_by="월")
    t = _t(new, "설문응답")
    assert len(t.joins) == 1 and t.joins[0].reason == resp.joins[0].reason and t.round_by == "월"


def test_map_step_card_and_build_through_pipeline(tmp_path):
    """파이프라인 매핑 단계: 승인 카드에 [확인 필요] 표, 표 잇기(이어진 비율), 회차 나누기, 코드 점검, 기본 유형이 보이고,
    승인하면 표준 응답 표에 고객 코드가 이어진다."""
    from fake_multitable import write_multitable

    from axagent.llm import LLM
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.review.cards import ApprovalCard, card_key
    from axagent.state import Runner, Store

    files = write_multitable(tmp_path / "mt")
    db = tmp_path / "d.sqlite"
    store = Store(db)
    runner = Runner(store, LLM(demo_provider(), db_path=db, cache=False), registry())
    rid = runner.start("survey", {"inputs": files, "llm_mapping": False, "llm_provider": DEMO, "raw_dir": str(tmp_path / "raw"),
                                  "synthetic": True})
    run = runner.run(rid)
    assert run["current_step"] == "map" and run["status"] == "waiting_approval"
    card = ApprovalCard.model_validate(store.get(rid, card_key("map")))
    subj = {j.key: j for j in card.judgments}
    assert any(k.startswith("리뷰태그") and j.proposal.startswith("확인 필요") for k, j in subj.items())
    assert any("::잇기::customer_code" in k and "95%" in j.evidence[0].value for k, j in subj.items())
    assert any(k.endswith("::회차") for k in subj) and any(k.endswith("::고객번호") and j.needs_check for k, j in subj.items())
    assert "[확인 필요] 고객 코드가 없어 붙이지 못함" in store.pending_approval(rid)["summary"]
    runner.approve(rid, by="t", resume=False)
    runner.run(rid)
    resp = store.get(rid, "table:responses")
    assert resp and sum(1 for r in resp if r["customer_code"]) == 2 * 57 and {r["round"] for r in resp} >= {"2026년 1분기"}
    assert (store.get(rid, "build_report") or {}).get("joins")


def test_question_number_is_not_a_join_key(tmp_path):
    """폴더에 남은 다음 회차 설문 파일(문항 번호 Q1~)이 응답의 문항 ID로 이어지지 않는다. 문항 번호는 여러 고객에 걸쳐
    키 하나가 값 하나로 정해지지 않는다(11/21 결함 시험 시연 실행이 build에서 멈춘 일)."""
    from demo_seed import write_files

    from axagent.ingest import mapping as mp

    d = tmp_path / "demo"
    files = write_files(d, docs=True)
    left = d / "다음회차_설문.csv"
    left.write_text("설문 ID,문항 번호,문구,응답 유형\n" + "".join(f"SV-1,Q{i},문항 {i},척도\n" for i in range(1, 16)),
                    encoding="utf-8")
    sums, tables, _ = _load(files + [str(left)])
    m, ex = mp.propose(sums, tables)
    t = _t(m, "다음회차_설문")
    assert not t.joins and mp.check_mapping(m, sums) == {}
