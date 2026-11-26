"""가림 시험 (11/23 32부). 모델로 나가기 직전 요청에 가림 사전 값(상호, 이름, 주소)이 남지 않는다.
회차 실행, 갱신 실행, 넘기기(오케스트레이터, 처방, 카드, 검토), 기획 연결 모두. 31부 갱신 실행처럼 가림 사전을 놓치면 잡히는지도 확인."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def audit(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fake-maskaudit-not-a-real-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")
    spec = importlib.util.spec_from_file_location("mask_audit", ROOT / "scripts" / "mask_audit.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_no_unmasked_values_on_any_path(audit, tmp_path):
    r = audit.run(tmp_path / "m")
    assert r["leaks"] == [], audit.report(r)
    w = r["by_where"]
    assert set(w) == {"회차 실행", "갱신 실행·넘기기", "기획 연결", "다음 회차(순환)", "우리 처방 결과 넘기기",
                      "고객 노하우 자유응답 읽기"}
    assert w["고객 노하우 자유응답 읽기"]["kinds"].get("KnowhowBatch")             # 36부: 자유응답 읽기 호출도 가로챔
    import re as _re

    assert r["knowhow"]["quotes"] and not any(_re.search(r"[A-Z]-\d", q) for q in r["knowhow"]["quotes"])   # 보이는 인용에 거래처 코드 없음
    assert r["loop_memos"] >= 3 and r["next_status"] == "done"                 # 33부: 새 소식이 다음 회차 영업 메모로
    assert w["다음 회차(순환)"]["agent"] > 0 and w["우리 처방 결과 넘기기"]["kinds"].get("RxBatch")
    assert r["own_cases_used"] and r["own_cases_used"]["n"] == 1
    kinds = w["갱신 실행·넘기기"]["kinds"]
    for k in ("갱신 에이전트", "오케스트레이터 에이전트", "RxBatch", "CardBatch", "ReviewBatch", "CodedBatch"):
        assert kinds.get(k), (k, kinds)                 # 넘기기의 모든 단계가 실제로 요청을 보냄(가로챈 것)
    assert w["기획 연결"]["kinds"].get("기획 연결 에이전트") and w["회차 실행"]["agent"] > 0


def test_audit_catches_missing_vocabulary(audit, tmp_path, monkeypatch):
    """31부 버그 재현: 갱신·기획 실행이 빈 가림 사전을 쓰면 새 소식과 기획안의 상호가 남아 잡힌다."""
    from axagent.boundary.masker import Masker
    from axagent.track import handoff

    monkeypatch.setattr(handoff, "base_masker", lambda store, base: Masker())
    r = audit.run(tmp_path / "m")
    where = {x["where"] for x in r["leaks"]}
    assert {"갱신 실행·넘기기", "기획 연결"} <= where
