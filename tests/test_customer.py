"""U2 고객 상세 (11/20). 거래처 하나의 응답, 매출, 신호, 결정과 처방, 인터뷰를 한 화면에. 원문 이름과 번호는 보이지 않는다."""

from __future__ import annotations

import importlib.util

import pytest


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("cust")
    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = {m[0]: m[1] for m in mod.seed(tmp / "d.sqlite", tmp / "demo")}
    return tmp, made


def _all_text(at) -> str:
    parts = []
    for kind in ("markdown", "caption", "info", "warning", "error", "subheader", "title", "text"):
        parts += [str(e.value) for e in getattr(at, kind)]
    for df in at.dataframe:
        parts.append(df.value.to_string())
    for m in at.metric:
        parts.append(f"{m.label} {m.value}")
    return " ".join(parts)


def test_customer_detail_shows_everything_masked(seeded, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from axagent.state import Store
    from axagent.ui import customer as cu

    tmp, made = seeded
    g = made["G"]
    store = Store(tmp / "d.sqlite")
    n = cu.index_of(store, g)["S-101"]
    monkeypatch.setenv("AX_DB_PATH", str(tmp / "d.sqlite"))

    def page():
        from axagent.ui import customer

        customer.render()

    at = AppTest.from_function(page, default_timeout=30)
    at.query_params["run"], at.query_params["n"] = g, str(n)
    at.run()
    assert not at.exception
    text = _all_text(at)
    assert "행복사진관가상 (S-101)" in text                                     # 상호는 표시 규칙대로 되돌림
    assert "김가상" not in text and "010-0000-1111" not in text                 # 응답 원문의 이름, 번호는 가림
    assert "[전화번호]" in text and "[이름]" in text
    assert [t.label for t in at.tabs] == ["설문 응답", "매출 추이", "신호", "결정과 처방", "인터뷰", "에이전트 기록"]
    assert "평가 회차, 결정에 쓰지 않음" in text                                  # 2회차는 평가 회차
    assert "처방 확정" in text and "A11" in text                                 # 결정과 처방
    assert "시연 대화(근거와 평가에서 뺌)" in text                              # 재생용 시연 대화가 붙은 거래처


def test_customer_detail_interview_flow_account(seeded, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from axagent.state import Store
    from axagent.ui import customer as cu

    tmp, made = seeded
    i = made["I"]
    store = Store(tmp / "d.sqlite")
    n = cu.index_of(store, i)["B-04"]
    monkeypatch.setenv("AX_DB_PATH", str(tmp / "d.sqlite"))

    def page():
        from axagent.ui import customer

        customer.render()

    at = AppTest.from_function(page, default_timeout=30)
    at.query_params["run"], at.query_params["n"] = i, str(n)
    at.run()
    text = _all_text(at)
    assert not at.exception and "인터뷰로 원인 확인" in text and "확인된 원인: C09" in text
    assert cu.url(i, n) == f"/customer?run={i}&n={n}" and "B-04" not in cu.url(i, n)   # 주소에 코드가 없음
