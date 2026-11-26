"""U2 근거 따라가기 (11/20). 근거 ID → 원문 위치와 가린 원문, 도구와 인자, 돌려받은 근거. 가린 값만 보인다."""

from __future__ import annotations

import importlib.util
import inspect

import pytest

RAW_NAME, RAW_PHONE = "김가상", "010-0000-1111"


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("ev")
    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = {m[0]: m[1] for m in mod.seed(tmp / "d.sqlite", tmp / "demo")}
    return tmp, made


def _text(at) -> str:
    parts = []
    for kind in ("markdown", "caption", "info", "warning", "error", "title", "text", "json"):
        parts += [str(e.value) for e in getattr(at, kind)]
    parts += [df.value.to_string() for df in at.dataframe]
    return " ".join(parts)


def test_lookup_only_has_masked_text(seeded):
    from axagent.state import Store
    from axagent.ui import evidence_page as ep

    tmp, made = seeded
    store = Store(tmp / "d.sqlite")
    idx, _ = ep.lookup(store, made["G"])
    texts = " ".join(it.text for it in idx.items.values())
    assert RAW_NAME not in texts and RAW_PHONE not in texts and "[전화번호]" in texts
    assert any(i.startswith("I:") for i in idx.items)                      # 인터뷰 인용도 근거 색인에


def test_page_shows_location_masked_text_and_masked_tool_args(seeded, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from axagent.state import Store

    tmp, made = seeded
    store = Store(tmp / "d.sqlite")
    g = made["G"]
    dec = next(d for d in store.get(g, "orchestrator_decisions") if d["target"] == "S-101")
    log = store.get(g, "orchestrator_log") or {}
    # 도구 인자에 원문 이름과 번호가 섞여 들어온 경우(모델이 검색어로 씀)도 화면에는 가린 값만
    log["batches"] = [{"batch": 1, "tool_calls": [{"batch": 1, "tool": "search_texts",
                                                  "args": {"query": f"{RAW_NAME} {RAW_PHONE} 인화지", "customer_code": "S-101"},
                                                  "ids": dec["evidence_ids"][:1]}]}]
    store.put(g, "orchestrator_log", log, step="test")
    monkeypatch.setenv("AX_DB_PATH", str(tmp / "d.sqlite"))

    def page():
        from axagent.ui import evidence_page

        evidence_page.render()

    at = AppTest.from_function(page, default_timeout=30)
    at.query_params["run"], at.query_params["k"] = g, "결정:S-101"
    at.run()
    assert not at.exception
    text = _text(at)
    assert RAW_NAME not in text and RAW_PHONE not in text
    assert "응답.csv" in text and "가린 원문" in text and "search_texts" in [e.label.split(" · ")[0] for e in at.expander]
    assert "[이름]" in text and "[전화번호]" in text


def test_no_path_to_raw_tables_in_page_code():
    """화면 코드는 원본 표(table:responses 등)를 직접 읽지 않고, 가림기를 거친 근거 색인(lookup)으로만 원문을 읽는다."""
    from axagent.ui import evidence_page as ep

    src = inspect.getsource(ep)
    assert "table:responses" not in src and "table:sales_memos" not in src and '"answer"' not in src
    body = inspect.getsource(ep.lookup)
    assert "masker=masker" in body and "mask_text" in body
