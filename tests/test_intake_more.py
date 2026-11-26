"""회사 데이터 받아들이기 보완 (11/21 나). Olist 모양의 작은 가상 데이터(scripts/fake_olist_like.py)로 시험한다. 모델은 부르지 않는다.

1) 모델 제안의 일부 칸만 검사에 걸리면 그 칸만 버리고 나머지를 살린다(버린 칸과 이유를 카드에)
2) 가로형 문항 판정에서 날짜, 시각, 상태 코드, ID 열을 뺀다. 문항 열이 하나도 없으면 응답 표로 보지 않는다
3) 고객 코드가 붙지 않은 표가 있으면 거래처 코드 후보를 찾고, 고르면 표 잇기를 만든다(고객 코드가 없는 표끼리도)
4) 흔한 영어 열 이름
5) 홈 게이지 '실제(가상)'
6) 에이전트 출력물과 내부 파일은 읽지 않고 경고
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

from test_intake import _load, _rules, _t  # noqa: E402


def _olist(tmp_path, plain=False):
    from fake_olist_like import write_olist_like

    from axagent.ingest import mapping as mp

    sums, tables, _ = _load(write_olist_like(tmp_path / ("p" if plain else "e"), plain=plain))
    m, ex = mp.propose(sums, tables)
    return m, ex, sums, tables


def test_english_column_names_map_olist_like_tables(tmp_path):
    from axagent.ingest import mapping as mp

    m, ex, sums, tables = _olist(tmp_path)
    items, rev, sel = _t(m, "order_items"), _t(m, "order_reviews"), _t(m, "sellers")
    assert items.target_table == "orders"
    assert {a.column: a.target for a in items.columns}.items() >= {"seller_id": "customer_code", "price": "amount",
                                                                  "shipping_limit_date": "order_date"}.items()
    assert sel.target_table == "customers" and {a.target for a in sel.columns} >= {"customer_code", "region"}
    # 리뷰: 응답 표, 문항 열은 점수와 글만(리뷰 ID, 주문 ID, 날짜와 시각은 뺌), 고객 코드는 주문 품목의 판매자로 이음
    assert rev.target_table == "responses" and rev.round_by == "분기"
    assert rev.question_columns == ["review_score", "review_comment_title", "review_comment_message"]
    assert [(j.key_column, j.from_value) for j in rev.joins] == [("order_id", "seller_id")]
    assert _t(m, "order_items").source_id == rev.joins[0].from_table      # 주문마다 새 구매자 번호(orders.customer_id)로 잇지 않음
    assert not mp.check_mapping(m, sums) and ex["account_candidates"] == []
    st = ex["joins"][f"{rev.source_id}:customer_code"]
    assert st["rate"] == 1.0 and st["multi_rows"] > 0


def test_wide_questions_skip_dates_status_and_ids(tmp_path):
    from axagent.ingest import mapping as mp

    p = tmp_path / "설문.csv"
    p.write_text("응답번호,거래처코드,응답일시,처리상태,배송 만족도,가격 만족도,개선 의견\n" + "".join(
        f"R{i:04d},A-{i % 9:03d},2026-0{1 + i % 6}-0{1 + i % 8} 10:00,완료,{1 + i % 5},{1 + i % 4},의견 {i}\n" for i in range(40)),
        encoding="utf-8")
    sums, tables, _ = _load([p])
    t = mp.rule_propose(sums).tables[0]
    assert t.target_table == "responses"
    assert t.question_columns == ["배송 만족도", "가격 만족도", "개선 의견"]
    # 주문 표처럼 ID, 상태, 날짜만 있는 표는 응답 표가 아니다
    m, *_ = _olist(tmp_path)
    assert _t(m, "orders.csv").target_table != "responses"
    # 모델이 상태 열이나 ID 열을 문항으로 내면 그 칸이 검사에 걸린다
    bad = t.model_copy(update={"question_columns": [*t.question_columns, "처리상태"]}, deep=True)
    assert any("상태 코드 열이라 문항이 아닙니다" in e for e in mp.check_table(bad, sums, structural_only=True))
    hexid = mp.ColumnSummary(column="ref", inferred_type="글", blank_ratio=0.0, unique_count=40,
                             examples=["9f2c4e1a7b3d5f60a1b2c3d4e5f60718", "0a1b2c3d4e5f60718293a4b5c6d7e8f9"])
    assert mp.not_question(hexid, 40) == "ID나 코드 열"
    text = hexid.model_copy(update={"column": "의견", "examples": ["배송이 늦어요", "좋아요"]})
    assert mp.not_question(text, 40) is None


def test_model_proposal_keeps_good_items_and_drops_bad_ones(tmp_path):
    from axagent.ingest import mapping as mp
    from axagent.review.cards import mapping_card

    m, ex, sums, tables = _olist(tmp_path)
    rule = mp.rule_propose(sums)
    llm = mp.MappingProposal.model_validate(m.model_dump())
    rev = _t(llm, "order_reviews")
    rev.columns.append(mp.ColumnAssignment(column="order_id", target="order_id", confidence=0.9, reason="주문 번호"))
    rev.question_columns.append("review_answer_timestamp")
    dropped: list[dict] = []
    merged, notes = mp.merge_with_rule(llm, rule, sums, dropped)
    got = _t(merged, "order_reviews")
    assert got.joins and got.question_columns == ["review_score", "review_comment_title", "review_comment_message"]
    assert {a.target for a in got.columns} == {"responded_at"} and got.round_by == "분기"
    assert any("검사에 걸린 칸 2개만 버리고" in n for n in notes)
    by = {d["item"]: d["reason"] for d in dropped}
    assert "표준 표에 없는 칸이라 버리고 표 잇기 키로만 씀" in by["order_id → order_id"]
    assert "날짜나 시각 열" in by["review_answer_timestamp"]
    card = mapping_card(merged, sums, mp.check_mapping(merged, sums), notes, {}, _rules(), step="map", approver="데이터",
                        llm_used=True, extras={**ex, "dropped": dropped})
    j = next(x for x in card.judgments if x.key.endswith("::버린 칸"))
    assert "order_id → order_id" in j.proposal and len(j.evidence) == 2
    # 표 단위로 틀리면(없는 표준 표) 규칙 제안으로
    worse = mp.MappingProposal.model_validate(m.model_dump())
    _t(worse, "order_reviews").target_table = "reviews"
    merged, notes = mp.merge_with_rule(worse, rule, sums)
    assert any("order_reviews" in n and "규칙 제안을 씀" in n for n in notes)
    # 문항 열이 모두 날짜면 문항이 하나도 남지 않아 규칙 제안으로
    worst = mp.MappingProposal.model_validate(m.model_dump())
    _t(worst, "order_reviews").question_columns = ["review_answer_timestamp"]
    merged, notes = mp.merge_with_rule(worst, rule, sums)
    assert any("order_reviews" in n and "규칙 제안을 씀" in n for n in notes)


def test_account_code_candidates_and_choice_make_joins(tmp_path):
    from axagent.ingest import mapping as mp
    from axagent.review.cards import mapping_card

    m, ex, sums, tables = _olist(tmp_path, plain=True)
    c = ex["account_candidates"]
    assert c and c[0]["table"].startswith("order_items") and c[0]["column"] == "vend_no"
    assert c[0]["share"] < 0.5 and c[0]["repeat"] > 0 and c[0]["overlaps"][0]["table"].startswith("sellers")
    card = mapping_card(m, sums, mp.check_mapping(m, sums), [], {}, _rules(), step="map", approver="데이터",
                        llm_used=False, extras=ex)
    assert card.judgments[0].key == "거래처 코드 후보" and card.judgments[0].needs_check
    notes = mp.apply_account_code(m, sums, tables, c[0]["table"], "vend_no")
    items, rev = _t(m, "order_items"), _t(m, "order_reviews")
    assert items.target_table == "orders" and ("vend_no", "customer_code") in [(a.column, a.target) for a in items.columns]
    assert ("amt", "amount") in [(a.column, a.target) for a in items.columns]
    assert [(j.key_column, j.from_table, j.from_value) for j in rev.joins] == [("ord_ref", items.source_id, "vend_no")]
    assert len(notes) == 2 and not mp.check_mapping(m, sums)
    assert mp.enrich(m, sums, tables)["account_candidates"] == []


def test_choice_between_tables_without_codes(tmp_path):
    """맞는 표준 표가 없는 표의 열을 거래처 코드로 골라도 다른 표가 그 열을 이어 가져온다(고객 코드가 없는 표끼리)."""
    from axagent.ingest import mapping as mp

    d = tmp_path / "x"
    d.mkdir()
    (d / "reviews.csv").write_text("ord_ref,nota,comentario,criado\n" + "".join(
        f"o{i:04d},{1 + i % 5},글 {i},2026-0{1 + i % 6}-10\n" for i in range(60)), encoding="utf-8")
    (d / "links.csv").write_text("ord_ref,vend_no\n" + "".join(f"o{i:04d},V{i % 6:03d}\n" for i in range(60)), encoding="utf-8")
    sums, tables, _ = _load([d / "reviews.csv", d / "links.csv"])
    m, ex = mp.propose(sums, tables)
    assert ex["account_candidates"] and ex["account_candidates"][0]["column"] == "vend_no"
    mp.apply_account_code(m, sums, tables, _t(m, "links").source_id, "vend_no")
    rev = _t(m, "reviews")
    assert rev.joins and rev.joins[0].from_table.startswith("links") and rev.joins[0].from_value == "vend_no"


def test_home_gauge_says_actual_is_virtual():
    from axagent.ui import home_cards

    out = home_cards.gauge(0.97, vs_base=0.076, to_goal=-1000.0, uid="g", actual="실제(가상)")
    assert "실제(가상)" in out and out.index("실제(가상)") < out.index("조치하지 않으면 대비")
    assert "실제(가상)" not in home_cards.gauge(0.97, vs_base=0.076, to_goal=-1000.0, uid="g")


def test_agent_outputs_and_internal_files_are_not_read(tmp_path):
    from axagent.ingest.exclude import excluded, expand_inputs

    d = tmp_path / "company"
    (d / ".claude").mkdir(parents=True)
    (d / "sub").mkdir()
    for name in ("주문.csv", "1121-0001_다음회차_설문.csv", "다음회차_설문.xlsx", "다음회차_선택지코드.csv", "CLAUDE.md",
                 "작업지시.md", "thresholds.csv", "~$주문.xlsx", "eval_slide.md", "1121-0001_액션플랜.csv"):
        (d / name).write_text("a,b\n1,2\n", encoding="utf-8")
    (d / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
    (d / "sub" / "응답.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    import unicodedata

    nfd = unicodedata.normalize("NFD", "다음회차_설문.csv")              # 맥에서 온 이름
    assert excluded(Path(nfd)) and excluded(Path("x/.claude/a.csv"))
    files, skipped = expand_inputs([d])
    assert sorted(f.name for f in files) == ["다음회차_선택지코드.csv", "응답.csv", "주문.csv"]
    assert len(skipped) == 9 and all(w for _, w in skipped)


def test_ingest_skips_agent_outputs_with_warning(tmp_path):
    from axagent.llm import LLM
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    m_dir = tmp_path / "in"
    from fake_olist_like import write_olist_like

    files = write_olist_like(m_dir)
    (m_dir / "다음회차_설문.csv").write_text("문항번호,문항\nQ1,만족도\n", encoding="utf-8")
    (m_dir / "CLAUDE.md").write_text("지시", encoding="utf-8")
    db = tmp_path / "d.sqlite"
    store = Store(db)
    runner = Runner(store, LLM(demo_provider(), db_path=db, cache=False), registry())
    rid = runner.start("survey", {"inputs": [str(m_dir)], "llm_mapping": False, "llm_provider": DEMO,
                                  "raw_dir": str(tmp_path / "raw"), "synthetic": True})
    runner.run(rid)
    skipped = {x["file"] for x in store.get(rid, "ingest_skipped")}
    assert skipped == {"다음회차_설문.csv", "CLAUDE.md"}
    assert len(store.get(rid, "raw_tables")) == len(files)
    assert any("읽지 않은 파일: 다음회차_설문.csv" in n for n in store.get(rid, "mapping_notes"))
