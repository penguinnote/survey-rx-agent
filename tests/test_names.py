"""대상 이름 맞추기 (모든 단계가 decide/names.py 하나를 쓴다). 실제 시험에서 나온 꼴을 모두 넣는다."""

import pytest

from axagent.decide.names import match_target, match_targets, normalize_target

KNOWN = ["K-03", "K-05", "B-02", "개인 고객"]


@pytest.mark.parametrize("raw,want", [
    ("거래처 K-03", "K-03"),                                            # M8 오케스트레이터
    ("세그먼트 개인 고객", "개인 고객"),                                   # M8
    ("K-03 (키오스크와 사진관)", "K-03"),                                 # M8
    ("B-02 (거래처, 기업과 제휴처)", "B-02"),                              # M9 처방 조합
    ("대상 개인 고객 (세그먼트, 개인 고객)", "개인 고객"),                   # M12 검토 (입력 머리줄)
    ("card-K-05", "K-05"),                                              # M12 검토 (카드 글 data ID)
    ("card-개인고객", "개인 고객"),                                       # M12 검토 (띄어쓰기 빠짐)
    ("K-03 · 키오스크와 사진관 · B2B 목록 (영업 방문 한도) 1위", "K-03"),   # M12 검토 (카드 머리줄)
    ("개인 고객 · 개인 고객 · B2C 목록 (개인 발송 한도) 1위", "개인 고객"),
    ("  K-05  ", "K-05"),
])
def test_all_seen_forms_match(raw, want):
    assert match_target(raw, KNOWN) == want


def test_unknown_names_do_not_match():
    assert match_target("Z-99", KNOWN) is None and match_target("", KNOWN) is None
    assert match_targets(["card-K-05", "Z-99"], KNOWN) == {"card-K-05": "K-05"}


def test_normalize_keeps_plain_names():
    assert normalize_target("개인 고객") == "개인 고객" and normalize_target("K-03") == "K-03"


def test_every_step_uses_the_shared_function():
    """M8, M9, M10, M12가 각자 이름을 정리하지 않는다."""
    import inspect

    import axagent.decide.card as card
    import axagent.decide.orchestrator as orch
    import axagent.decide.prescribe as rx
    import axagent.decide.review as rv

    for mod in (orch, rx, card, rv):
        src = inspect.getsource(mod)
        assert "def normalize_target" not in src and "def match_target" not in src, mod.__name__
    assert orch.normalize_target is normalize_target
