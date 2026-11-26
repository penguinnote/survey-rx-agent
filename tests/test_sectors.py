"""섹터와 ETF식 지수 (11/23 24부). 손으로 셀 수 있는 작은 예로 지수, 이어 붙이기, 리밸런싱, 기여도 합을 본다."""

from __future__ import annotations

import pytest

from axagent.sectors import index as ix


def test_chain_link_uses_accounts_present_in_both_months():
    # A는 100 → 110 → 121(매달 +10%), B는 둘째 달에 새로 들어옴(첫 달 없음). B가 들어와도 선이 튀지 않아야 한다.
    v = {"A": {"2025-01": 100, "2025-02": 110, "2025-03": 121}, "B": {"2025-02": 50, "2025-03": 55}}
    ch = ix.chain(v, ["2025-01", "2025-02", "2025-03"])
    assert ch["returns"]["2025-02"] == pytest.approx(0.10)                     # A만(B는 첫 달 없음)
    assert ch["returns"]["2025-03"] == pytest.approx((121 + 55) / (110 + 50) - 1)  # 둘 다
    assert ch["index"]["2025-03"] == pytest.approx(100 * 1.1 * 1.1)


def test_rebalance_uses_previous_quarter_share():
    rev = {"X": {"2025-01": 30, "2025-02": 30, "2025-03": 40, "2025-04": 10}, "Y": {"2025-01": 70, "2025-02": 70, "2025-03": 60, "2025-04": 90}}
    w = ix.rebalance_weights(rev, ["2025-01", "2025-02", "2025-03", "2025-04"])
    assert w["2025-01"]["X"] == pytest.approx(100 / 300)                      # 첫 분기는 그 분기(30+30+40) ÷ 300
    assert w["2025-04"]["X"] == pytest.approx(100 / 300)                      # 2분기는 1분기 비중(앞 분기)


def test_sector_contributions_sum_to_sector_change():
    months = ["2025-01", "2025-02", "2025-03", "2025-04"]
    children = {"X": {"2025-02": 0.10, "2025-03": -0.20, "2025-04": 0.05}, "Y": {"2025-02": -0.05, "2025-03": 0.02, "2025-04": None}}
    w = {m: {"X": 0.4, "Y": 0.6} for m in months}
    comb = ix.combine(children, w, months)
    assert comb["returns"]["2025-02"] == pytest.approx(0.4 * 0.10 + 0.6 * -0.05)
    assert comb["returns"]["2025-04"] == pytest.approx(0.05)                   # Y 없음: X 비중을 1로 다시 나눔
    c = ix.period_contrib(comb, months)
    assert sum(c.values()) == pytest.approx(ix.change(comb["index"], months))  # 기여 합 = 섹터 변화


def test_build_marks_small_industries_and_print_units():
    months = [f"2025-{m:02d}" for m in range(1, 7)]
    vals = {f"K{i}": {m: 100.0 + i for m in months} for i in range(6)}       # 기기 업종 6곳(매수)
    vals["W1"] = {m: 1000.0 for m in months}                                   # 작은 업종(1곳)
    ind = {**{f"K{i}": "셀프 사진관" for i in range(6)}, "W1": "웨딩·예식"}
    out = ix.build(values=vals, industry_of=ind, sector_of={"셀프 사진관": "사진 서비스 매장", "웨딩·예식": "행사·제휴"},
                   unit_of={"셀프 사진관": "매수", "웨딩·예식": "원"}, print_price=500.0, min_industry=5, min_line=2)
    assert not out["industries"]["셀프 사진관"]["small"] and out["industries"]["웨딩·예식"]["no_line"]
    tw = out["total"]["weights"]["2025-01"]                                    # 비중: 매수 × 단가(가정)로 금액을 만든 뒤 나눔
    assert tw["사진 서비스 매장"] == pytest.approx(6 * 102.5 * 500 / (6 * 102.5 * 500 + 1000))


def test_yoy_needs_thirteen_months():
    idx = {f"2025-{m:02d}": 100.0 + m for m in range(1, 13)}
    assert ix.yoy(idx) == {}
    idx["2026-01"] = 120.0
    assert ix.yoy(idx)["2026-01"] == pytest.approx(120 / 101 - 1)
