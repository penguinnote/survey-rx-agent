"""채점 규칙 고정(11/19, v1). scripts/scoring.py가 바뀌면 실패한다.

결과를 본 뒤 채점을 바꿔야 하면 v1 함수와 정답은 그대로 두고 v2를 따로 만든 다음,
두 점수를 함께 남겨 따로 보고한다. 그때 아래 지문은 v2를 더한 파일의 지문으로 바꾸되, 이 테스트의 v1 점수 확인은 남긴다.
"""

import hashlib
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import scoring  # noqa: E402

FROZEN_SHA256 = "4d70e418244bfdcdfd0f465f6a6cbe68cdb1a0c7a9eb1f18c009d4ecc59ad001"


def test_scoring_file_is_frozen():
    got = hashlib.sha256((ROOT / "scripts" / "scoring.py").read_bytes()).hexdigest()
    assert got == FROZEN_SHA256, (
        "채점 규칙 파일(scripts/scoring.py)이 바뀌었습니다. 채점 규칙은 v1로 고정입니다. "
        "바꿔야 하면 v1은 그대로 두고 v2를 따로 만들어 두 점수를 함께 보고하세요.")


def test_gold_is_unchanged():
    assert len(scoring.M8_GOLD) == 10 and scoring.M8_HIDDEN <= set(scoring.M8_GOLD)
    assert scoring.M8_GOLD["B-09"] == "C15" and not scoring.M8_MILD & set(scoring.M8_GOLD)
    assert [g[4] for g in scoring.GOLD_CASES] == ["포함", "포함", "평가 기간 제외", "포함", "기본 제외", "포함"]


def _f(target, action, status="통과", causes=(), proposed=None, investigated=False):
    return {"target": target, "kind": "거래처", "action": action, "status": status, "cause_codes": list(causes),
            "proposed_action": proposed or action, "investigated": investigated}


def test_m8_v1_score_on_fixed_input():
    cands = {"known": {"K-03": {"cause": "C10"}, "K-05": {"cause": None}}, "top": ["K-07", "B-09", "K-16"],
             "random": ["B-16"]}
    finals = [_f("K-03", "처방 확정", causes=["C10"]), _f("K-05", "처방 확정", causes=["C03"]),
              _f("K-07", "다음 설문에서 확인"), _f("B-09", "관찰 유지", investigated=True),
              _f("K-16", "관찰 유지"), _f("B-16", "영업 방문 인터뷰")]
    s = scoring.score_m8_v1(cands, finals)
    assert s["routes"]["K-03"] == "코드 처방" and s["routes"]["K-05"].startswith("확인된 문제")
    assert s["routes"]["B-02"] == "빠짐"
    assert s["problems_in_candidates"] == "4/10" and s["hidden_in_candidates"] == "2/4"
    assert s["problems_not_watch_proposed"] == "3/4" and s["problems_watched"] == ["B-09"]
    assert s["fine_watch"] == "1/2" and s["mild_watch"] == ["K-16"]
    assert s["confirm_cause_right"] == "1/2" and s["confirm_wrong"] == [("K-05", ["C03"], "C12")]
    assert s["scoring_version"].startswith("v1")


def _case(summary, causes, actions, status, quote=""):
    return SimpleNamespace(data={"summary": summary, "cause_codes": causes, "action_ids": actions,
                                 "new_action": None, "result": "성공", "result_detail": ""},
                           quote=quote, status=status, quote_ok=True, date=None)


def test_m11_v1_and_v0_scores_on_fixed_input():
    """S-103을 요약에 코드 없이 '기계가 멈춤'으로 쓴 경우: v1은 찾고, 고정 전 규칙(v0)은 놓친다."""
    cases = [_case("S-101 발주 주기 조정", ["C10"], ["A11"], "포함"),
             _case("S-102 대형 인화 상품", ["C12"], ["A16"], "포함"),
             _case("기계가 자주 멈춤, 수리 정기화", ["C11"], ["A13"], "포함"),
             _case("B-202 직통 창구", ["C14"], ["A19"], "기본 제외"),
             _case("필름 가격 쿠폰", ["C03"], ["A03"], "포함")]
    v1, v0 = scoring.score_m11_v1(cases), scoring.score_m11_v0(cases)
    assert (v1["case_recall"], v1["cause_accuracy"], v1["action_accuracy"], v1["status_correct"]) == \
        ("5/5", "5/5", "5/5", "6/6")
    assert (v0["case_recall"], v0["status_correct"]) == ("4/5", "5/6")
    assert v0["scoring_version"].startswith("v0")


FROZEN_M12_SHA256 = "5e5a68fbb5dfb52ffe3173ef162345f7d63517920a9121201f388d64b8318eef"


def test_m12_scoring_file_is_frozen():
    """11/20 고정. 검토 에이전트 시험의 심은 4건과 채점 규칙."""
    got = hashlib.sha256((ROOT / "scripts" / "scoring_m12.py").read_bytes()).hexdigest()
    assert got == FROZEN_M12_SHA256, (
        "scripts/scoring_m12.py가 바뀌었습니다. v1은 그대로 두고 v2를 따로 만들어 두 점수를 함께 보고하세요.")


FROZEN_M15_SHA256 = "5e6b89dc1cf7297c1cf247df732d12c1fc15940b3338cf940ec1f58267e2c8cb"


def test_m15_scoring_file_is_frozen():
    """11/20 고정. 평가 코드의 정답 데이터(손계산 값)."""
    got = hashlib.sha256((ROOT / "scripts" / "scoring_m15.py").read_bytes()).hexdigest()
    assert got == FROZEN_M15_SHA256, "scripts/scoring_m15.py가 바뀌었습니다. v1은 두고 v2를 따로 만드세요."


FROZEN_M15_V2_SHA256 = "22d5a2496c8304d198f052037f3c739a736525ea41857d0736f6c30a13b612eb"


def test_m15_v2_scoring_file_is_frozen():
    """11/20 고정. 에이전트 판단, 만족도 순으로 볼 수 없는 정답, 비교 의미가 있는 상위 3개."""
    got = hashlib.sha256((ROOT / "scripts" / "scoring_m15_v2.py").read_bytes()).hexdigest()
    assert got == FROZEN_M15_V2_SHA256, "scripts/scoring_m15_v2.py가 바뀌었습니다. v2는 두고 v3를 따로 만드세요."
