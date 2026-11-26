"""같은 내용 파일 (11/22 규모 시험). 지금까지는 바이트까지 같은 파일만 한 번 읽었다.
- 표: 같은 데이터를 CSV와 엑셀로 한 번씩 넣으면 매핑한 행이 거의 모두 겹쳐 표준 표에는 한 번만 들어간다(원본은 보관)
- 한 파일 안의 같은 행은 그대로(실제로 같은 주문일 수 있음), 월별 파일끼리나 일부만 겹치는 표는 같은 내용이 아님
- 문서: 다시 저장하거나 다시 스캔해 글이 같거나 거의 같으면 지식 추출에 한 번만
- 데이터 담당자가 되돌리면(use_duplicates) 둘 다 쓴다. 파일 읽기 요약에 '같은 내용'과 어느 파일과 같은지
"""

from __future__ import annotations

from pathlib import Path

ORD_HEAD = ["고객번호", "주문일자", "품목", "수량", "금액"]


def _write_csv(p: Path, head, rows):
    p.write_text("\n".join([",".join(head)] + [",".join(str(x) for x in r) for r in rows]) + "\n", encoding="utf-8")


def _write_xlsx(p: Path, head, rows):
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(head)
    for r in rows:
        ws.append(r)
    wb.save(p)


def _orders(month: str, n: int = 40):
    return [[f"K-{i:03d}", f"{month}-{(i % 27) + 1:02d}", "인화지", i % 9 + 1, (i % 9 + 1) * 12000] for i in range(n)]


def test_table_duplicates_by_mapped_rows():
    from axagent.ingest import dedup
    from axagent.ingest.mapping import ColumnAssignment, MappingProposal, TableMapping
    from axagent.ingest.readers import Table

    def tm(sid):
        return TableMapping(source_id=sid, target_table="orders", question_columns=[], constants=[], note="",
                            columns=[ColumnAssignment(column=c, target=t, confidence=1.0, reason="") for c, t in
                                     (("고객번호", "customer_code"), ("주문일자", "order_date"), ("수량", "quantity"),
                                      ("금액", "amount"))])
    jan = _orders("2026-01")
    tables = {"a.csv#csv": Table("csv", ORD_HEAD, [[str(x) for x in r] for r in jan]),        # CSV는 글
              "a_사본.xlsx#시트1": Table("sheet", ORD_HEAD, jan),                               # 엑셀은 숫자
              "b.csv#csv": Table("csv", ORD_HEAD, [[str(x) for x in r] for r in _orders("2026-02")]),
              "c.csv#csv": Table("csv", ORD_HEAD, [[str(x) for x in r] for r in jan[:30] + _orders("2026-03", 10)])}
    files = {k: k.split("#")[0] for k in tables}
    m = MappingProposal(tables=[tm(k) for k in tables])
    dups = dedup.table_duplicates(m, tables, files, 0.98)
    assert [(d["file"], d["same_as"]) for d in dups] == [("a_사본.xlsx", "a.csv")] and dups[0]["overlap"] == 1.0
    assert dedup.skipped(dedup.table_duplicates(m, tables, files, 0.98, keep={"a_사본.xlsx"})) == set()   # 되돌림


def test_doc_duplicates_exact_and_near():
    from axagent.ingest import dedup

    base = " ".join(f"{i}번째 문단입니다. K-{i:03d} 거래처는 인화지 공급이 늦어 발주 주기를 조정했고 결품이 줄었다." for i in range(300))
    near = base.replace("줄었다.", "줄었디.", 2).replace("  ", " ")
    other = base.replace("인화지", "필름")
    dups = dedup.doc_duplicates({"a.pdf": base, "a_다시저장.pdf": "\n".join(base.split(". ")), "a_스캔.pdf": near,
                                 "b.docx": other}, 0.95)
    got = {(d["file"], d["same_as"]) for d in dups}
    assert got == {("a_다시저장.pdf", "a.pdf"), ("a_스캔.pdf", "a.pdf")}
    assert next(d for d in dups if d["file"] == "a_다시저장.pdf")["similarity"] == 1.0


def test_pipeline_uses_same_table_once_keeps_raw_and_can_revert(tmp_path):
    """CSV와 엑셀로 같은 주문을 넣으면 표준 주문 표에는 한 번만. 원본 표는 둘 다 있고, 읽기 요약에 '같은 내용'. 되돌리면 두 번."""
    from axagent.llm import LLM
    from axagent.llm.demo import DEMO, demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store
    from axagent.ui import data

    d = tmp_path / "f"
    d.mkdir()
    _write_csv(d / "고객정보.csv", ["고객코드", "고객유형", "지역"], [[f"K-{i:03d}", "키오스크와 사진관", "서울"] for i in range(40)])
    rows = _orders("2026-01") + _orders("2026-02")
    _write_csv(d / "주문.csv", ORD_HEAD, rows)
    _write_xlsx(d / "주문_사본.xlsx", ORD_HEAD, rows)
    _write_csv(d / "응답.csv", ["고객코드", "고객유형", "회차", "문항ID", "응답", "응답일시"],
               [[f"K-{i:03d}", "키오스크와 사진관", "1", "Q1", 3, "2026-01-05 10:00"] for i in range(40)])
    store = Store(tmp_path / "d.sqlite")
    runner = Runner(store, LLM(demo_provider(), db_path=tmp_path / "d.sqlite", cache=False), registry())
    rid = runner.start("survey", {"inputs": [str(p) for p in sorted(d.iterdir())], "llm_mapping": False, "llm_provider": DEMO,
                                  "raw_dir": str(tmp_path / "raw")})
    run = runner.run(rid)
    assert run["current_step"] == "map"
    ex = store.get(rid, "mapping_extras")
    dups = [x for x in ex["duplicates"] if x["kind"] == "표"]
    assert [(x["file"], x["same_as"]) for x in dups] == [("주문_사본.xlsx", "주문.csv")]
    rs = {r["file"]: r for r in ex["read_summary"]}
    assert rs["주문_사본.xlsx"]["status"] == "같은 내용" and "주문.csv와 같음" in rs["주문_사본.xlsx"]["notes"][0]
    runner.approve(rid, by="t")
    assert len(store.get(rid, "table:orders")) == len(rows)                     # 한 번만
    assert len(store.get(rid, "raw_tables")) >= 4                               # 원본 표는 모두 보관
    rid2 = runner.start("survey", {**store.get_run(rid)["config"]})
    runner.run(rid2)
    data.save_use_duplicates(store, rid2, ["주문_사본.xlsx"], "데이터 담당자")
    runner.approve(rid2, by="t")
    assert len(store.get(rid2, "table:orders")) == 2 * len(rows)                # 되돌리면 둘 다


def test_demo_seed_inputs_have_no_same_content_files(tmp_path):
    """같은 내용 처리가 시연 고정본 결과를 바꾸지 않는다: 시연 씨앗의 파일에는 같은 내용 파일이 없다(표준 표가 그대로)."""
    import importlib.util

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("demo_seed", root / "scripts" / "demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    from axagent.state import Store

    made = {m[0]: m[1] for m in mod.seed(tmp_path / "d.sqlite", tmp_path / "demo")}
    store = Store(tmp_path / "d.sqlite")
    for label, rid in made.items():
        ex = store.get(rid, "mapping_extras") or {}
        assert not ex.get("duplicates"), (label, ex.get("duplicates"))


def test_demo_seed_finds_no_duplicates_so_fixed_results_do_not_change(tmp_path):
    """규모 시험 8): 시연 데이터(고정본을 만드는 시드)에는 같은 내용 파일이 없어 표준 표와 지식 추출이 예전과 같다. 선 없는 표는
    실제 모델 경로에서만 정리하므로 가상 시드에는 정리한 표가 없다(11/22: 규모 시험 코드 있고 없고 시드 결과가 같음을 확인)."""
    import importlib.util

    from axagent.state import Store

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("demo_seed", root / "scripts" / "demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = {m[0]: m[1] for m in mod.seed(tmp_path / "d.sqlite", tmp_path / "demo")}
    store = Store(tmp_path / "d.sqlite")
    for label, rid in made.items():
        ex = store.get(rid, "mapping_extras") or {}
        assert ex.get("duplicates") == [], (label, ex.get("duplicates"))
        assert not store.get(rid, "lineless_tables"), label
