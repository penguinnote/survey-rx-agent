"""가상 판매 자료와 판매 KPI 비포·애프터 (C-추가9 4장, C-추가20 7장).

① 설정의 '판매 자료 연결(가상)' 스위치를 켜면 판매 칸이 채워진다(demo-start 기본 켬).
- ⑥: 판매 KPI 비포·애프터 표(매출, 객단가, 구매 전환율, 필름 재구매율). 캠페인 접점 전과 후, 비교 접점 전과 후,
  순변화(이중 차이, 변화율), 95% 신뢰구간(주별 값으로 계산), 판정(설문 KPI와 같은 규칙).
- 효과는 가정(합리적 범위, C-추가22): 전환율 +12%, 객단가 +6%, 필름 재구매율 +8%p. 매출은 따라옴(약 +19%). 미리보기는 효과 절반.
- 값마다 근거는 docs/assets/study/sales_basis.json(모두 시연용 가정 값, build_basis가 씀).
"""

from __future__ import annotations

import json
import math
import random
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from axagent.study import assets as A

SOURCE = "가상 판매 자료"
BASIS = A.ROOT / "docs" / "assets" / "study" / "sales_basis.json"
UCI_WEEKLY = A.ROOT / "data" / "public" / "uci" / "weekly_2010_09_11.json"
RULE = "순변화 95% 신뢰구간 아래 끝이 0보다 크면 상승, 위 끝이 0보다 작으면 하락, 나머지는 판단 불가"
PRE_W, DUR_W = 5, 4
START = date(2026, 11, 3)
Z95, Z80 = 1.959964, 0.841621
KPIS = ("매출", "객단가", "구매 전환율", "필름 재구매율")
DEMO_MULT, PREVIEW_MULT = 1.0, 0.5
# C-추가22: 효과와 주별 흔들림은 가정(합리적 범위). 효과는 구성 요소에만, 매출은 방문 수 × 전환율 × 객단가로 따라옴(약 +19%)
EFFECT = {"구매 전환율": 0.12, "객단가": 0.06, "필름 재구매율": 0.08}      # 전환율 +12%, 객단가 +6%(묶음 구매), 재구매율 +8%p
WEEKLY_CV = {"매출": 0.072, "객단가": 0.023, "구매 전환율": 0.046, "필름 재구매율": 0.056}  # 기본은 상승, 효과 절반은 판단 불가가 되는 크기
COMMON_SHIFT = {"구매 전환율": 0.02, "객단가": -0.01, "필름 재구매율": 0.015}   # 두 접점 공통 흐름(가정, 이중 차이에 영향 없음)
COMPARE_BASE = {"매출": 0.85, "객단가": 0.97, "구매 전환율": 1.04, "필름 재구매율": 0.96}   # 비교 접점 자기 기준값(가정, 합리적 범위)
SEASON_COMMON = 0.03          # 두 접점에 같이 들어가는 연말 흐름(가정). 비교 접점 전후도 달라 보이고 이중 차이에는 영향 없음


# --------------------------------------------------------------------------- 근거 값
def build_basis() -> dict:
    """판매 근거 값. 모두 시연용으로 지어낸 가정 값(어떤 조사 결과에서도 가져오지 않음)."""
    K = "가정"
    items = [
        ("camera_price", 120000, K, "카메라 한 대 값(시연용 가정)", "", "객단가, 매출"),
        ("film_price", 15000, K, "필름 한 팩 값(시연용 가정)", "", "객단가, 매출"),
        ("album_price", 15000, K, "앨범·꾸미기 단가는 필름 한 팩 값과 같게 둠", "필름 단가", "객단가"),
        ("event_visits_weekly", 30000, K, "행사장 주간 방문 수(시연용 가정)", "", "행사장 방문 수, 매출"),
        ("mall_visits_weekly", 8000, K, "자사몰 주간 방문 수(시연용 가정)", "", "자사몰 방문 수, 매출"),
        ("conversion", 2.0, K, "구매 전환율(시연용 가정)", "", "구매 전환율, 매출"),
        ("mix_camera", 50.0, K, "구성 비중 카메라(시연용 가정)", "카메라 : 필름 : 앨범 = 50 : 35 : 15", "객단가"),
        ("mix_film", 35.0, K, "같은 가정", "", "객단가, 필름 재구매율"),
        ("mix_album", 15.0, K, "같은 가정", "", "객단가"),
        ("film_repeat", 50.0, K, "보유자 필름 재구매율(시연용 가정)", "", "필름 재구매율"),
        ("effect_conversion", EFFECT["구매 전환율"], K, "캠페인 효과 · 구매 전환율 +12%", "", "구매 전환율, 매출"),
        ("effect_aov", EFFECT["객단가"], K, "캠페인 효과 · 객단가 +6%(필름과 앨범·꾸미기 묶음 구매)", "", "객단가, 매출"),
        ("effect_repeat", EFFECT["필름 재구매율"], K, "캠페인 효과 · 필름 재구매율 +8%p", "", "필름 재구매율"),
        ("effect_revenue", round((1 + EFFECT["구매 전환율"]) * (1 + EFFECT["객단가"]) - 1, 4), "계산", "매출은 방문 수 × 전환율 × 객단가로 따라옴",
         "1.12 × 1.06 − 1", "매출"),
        ("weekly_cv_revenue", WEEKLY_CV["매출"], K, "주별 흔들림(변동계수). 기본 효과면 상승, 효과 절반이면 판단 불가가 되는 크기", "", "매출 판정"),
        ("weekly_cv_aov", WEEKLY_CV["객단가"], K, "같은 기준", "", "객단가 판정"),
        ("weekly_cv_conversion", WEEKLY_CV["구매 전환율"], K, "같은 기준", "", "구매 전환율 판정"),
        ("weekly_cv_repeat", WEEKLY_CV["필름 재구매율"], K, "같은 기준", "", "필름 재구매율 판정"),
        ("season", SEASON_COMMON, K, "두 접점 공통 연말 흐름. 0%, 8%, 16%로 바꿔도 판정이 같음(시험)", "", "없음(이중 차이)"),
        ("compare_base", "매출 0.85배, 객단가 0.97배, 전환율 1.04배, 재구매율 0.96배", K,
         "비교 접점 자기 기준값(캠페인 접점과 규모와 구성이 조금 다른 판매처·오프라인 점포)", "", "비교 접점 전후 값(이중 차이에는 영향 없음)"),
        ("compare_scale", 1.0, "계산", "비교 접점 규모는 캠페인 접점과 같게, 순변화는 변화율. 0.5배와 2배에서 판정이 같은지 시험", "", "없음"),
    ]
    return {"items": [{"key": k, "value": v, "kind": kind, "source": src, "formula": f, "affects": aff} for k, v, kind, src, f, aff in items]}


def write_basis() -> dict:
    b = build_basis()
    if b and all(i["value"] is not None for i in b["items"]):
        BASIS.write_text(json.dumps(b, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return b


def basis() -> dict[str, float]:
    try:
        return {i["key"]: i["value"] for i in json.loads(BASIS.read_text(encoding="utf-8"))["items"]}
    except (OSError, ValueError, KeyError):
        return {}


def basis_items() -> list[dict]:
    try:
        return json.loads(BASIS.read_text(encoding="utf-8"))["items"]
    except (OSError, ValueError, KeyError):
        return []


# --------------------------------------------------------------------------- 감지 한계와 효과 크기
def _did_factor() -> float:
    return math.sqrt(1 / PRE_W + 1 / DUR_W + 1 / PRE_W + 1 / DUR_W)


def weekly_cvs(b: dict | None = None) -> dict[str, float]:
    """KPI별 주별 흔들림(변동계수, 가정). 기본 효과면 상승, 효과 절반이면 판단 불가가 되게 정한 합리적 크기."""
    return dict(WEEKLY_CV)


def detection_limits(b: dict) -> dict[str, float]:
    """감지 한계(변화율): (1.96 + 0.84) × 주별 변동계수 × √(1/5 + 1/4 + 1/5 + 1/4). 설문 감지 한계와 같은 방식(유의 5%, 검정력 80%)."""
    return {k: (Z95 + Z80) * cv * _did_factor() for k, cv in weekly_cvs(b).items()}


# --------------------------------------------------------------------------- 주별 가상 자료
def simulate(mult: float = DEMO_MULT, *, season: float | None = None, compare_scale: float | None = None, seed: int = 20261124,
             b: dict | None = None) -> list[dict]:
    """주별(캠페인 전 5주, 중 4주) × 접점 묶음(캠페인, 비교) 값. 효과는 캠페인 접점의 캠페인 중에만(감지 한계 × mult).
    객단가(묶음 구매), 구매 전환율, 필름 재구매율이 오르고 방문 수 증가는 매출 효과가 감지 한계 × mult가 되게 계산."""
    b = b or basis()
    if not b:
        return []
    scale = b["compare_scale"] if compare_scale is None else compare_scale
    cv = weekly_cvs(b)
    rp0 = b["film_repeat"] / 100
    lift = {"구매 전환율": mult * EFFECT["구매 전환율"], "객단가": mult * EFFECT["객단가"],
            "필름 재구매율": mult * EFFECT["필름 재구매율"] / rp0}
    lift["매출"] = (1 + lift["구매 전환율"]) * (1 + lift["객단가"]) - 1        # 매출은 따라옴(따로 효과를 넣지 않음)
    season = SEASON_COMMON if season is None else season
    rng = random.Random(f"{seed}|sales")
    visits0 = b["event_visits_weekly"] + b["mall_visits_weekly"]
    mix = [(b["camera_price"], b["mix_camera"]), (b["film_price"], b["mix_film"]), (b["album_price"], b["mix_album"])]
    aov0 = sum(p * w for p, w in mix) / 100

    def pattern(n: int) -> list[float]:
        """주별 흔들림의 정확한 몫: 평균 0, 표준편차 1(설문 쪽 '목표 비율과 정확히 같게'와 같은 방식). 순서만 씨앗으로 섞음."""
        raw = [i - (n - 1) / 2 for i in range(n)]
        sd = math.sqrt(sum(x * x for x in raw) / (n - 1))
        z = [x / sd for x in raw]
        rng.shuffle(z)
        return z

    noise = {(arm, per, k): pattern(PRE_W if per == 0 else DUR_W) for arm in ("캠페인 접점", "비교 접점") for per in (0, 1) for k in KPIS}
    out = []
    for w in range(PRE_W + DUR_W):
        during = w >= PRE_W
        per, j = (1, w - PRE_W) if during else (0, w)
        for arm, sc in (("캠페인 접점", 1.0), ("비교 접점", scale)):
            on = during and arm == "캠페인 접점"
            cb = COMPARE_BASE if arm == "비교 접점" else {k: 1.0 for k in KPIS}
            z = {k: noise[(arm, per, k)][j] for k in KPIS}
            cs = COMMON_SHIFT if during else {k: 0.0 for k in COMMON_SHIFT}
            cvr = b["conversion"] / 100 * cb["구매 전환율"] * (1 + cs["구매 전환율"]) * (1 + (lift["구매 전환율"] if on else 0)) * (1 + cv["구매 전환율"] / math.sqrt(sc) * z["구매 전환율"])
            aov = aov0 * cb["객단가"] * (1 + cs["객단가"]) * (1 + (lift["객단가"] if on else 0)) * (1 + cv["객단가"] / math.sqrt(sc) * z["객단가"])
            rev = (visits0 * sc * cb["매출"] * b["conversion"] / 100 * aov0 * (1 + (season if during else 0)) * (1 + (lift["매출"] if on else 0))
                   * (1 + cv["매출"] * z["매출"]))
            orders = rev / aov
            v = orders / cvr
            rp = b["film_repeat"] / 100 * cb["필름 재구매율"] * (1 + cs["필름 재구매율"]) * (1 + (lift["필름 재구매율"] if on else 0)) * (1 + cv["필름 재구매율"] / math.sqrt(sc) * z["필름 재구매율"])
            film = orders * b["mix_film"] / 100
            out.append({"주차": w + 1, "주 시작": (START + timedelta(days=7 * w)).isoformat(), "기간": "캠페인 중" if during else "캠페인 전",
                        "구분": arm, "방문 수": round(v), "주문 수": round(orders), "매출": round(rev), "객단가": aov,
                        "구매 전환율": cvr, "필름 주문 수": round(film), "필름 재구매율": min(1.0, rp), "virtual": True})
    return out


def _mean_sd(xs: list[float]) -> tuple[float, float]:
    m = sum(xs) / len(xs)
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) if len(xs) > 1 else 0.0
    return m, sd


def kpi_table(mult: float = DEMO_MULT, **kw) -> dict:
    """판매 KPI 비포·애프터: 행 넷, 순변화(변화율의 이중 차이)와 주별 값으로 계산한 95% 신뢰구간(델타 방법), 판정."""
    rs = simulate(mult, **kw)
    if not rs:
        return {"rows": [], "available": False}
    rows = []
    for k in KPIS:
        cell = {}
        for arm in ("캠페인 접점", "비교 접점"):
            for per in ("캠페인 전", "캠페인 중"):
                cell[(arm, per)] = _mean_sd([r[k] for r in rs if r["구분"] == arm and r["기간"] == per])
        rc = cell[("캠페인 접점", "캠페인 중")][0] / cell[("캠페인 접점", "캠페인 전")][0] - 1
        rk = cell[("비교 접점", "캠페인 중")][0] / cell[("비교 접점", "캠페인 전")][0] - 1
        did = rc - rk
        se = 0.0
        for arm in ("캠페인 접점", "비교 접점"):
            (m0, s0), (m1, s1) = cell[(arm, "캠페인 전")], cell[(arm, "캠페인 중")]
            ratio = m1 / m0
            se += ratio ** 2 * ((s0 / m0) ** 2 / PRE_W + (s1 / m1) ** 2 / DUR_W)
        se = math.sqrt(se)
        lo, hi = did - Z95 * se, did + Z95 * se
        verdict = "상승" if lo > 0 else ("하락" if hi < 0 else "판단 불가")
        pp = ((cell[("캠페인 접점", "캠페인 중")][0] - cell[("캠페인 접점", "캠페인 전")][0])
              - (cell[("비교 접점", "캠페인 중")][0] - cell[("비교 접점", "캠페인 전")][0]))      # 비율 KPI는 %p 이중 차이도
        rows.append({"kpi": k, "campaign_before": cell[("캠페인 접점", "캠페인 전")][0], "campaign_after": cell[("캠페인 접점", "캠페인 중")][0],
                     "compare_before": cell[("비교 접점", "캠페인 전")][0], "compare_after": cell[("비교 접점", "캠페인 중")][0],
                     "did": did, "lo": lo, "hi": hi, "verdict": verdict, "did_pp": pp if k in ("구매 전환율", "필름 재구매율") else None})
    b = basis()
    return {"rows": rows, "available": True, "mult": mult, "rule": RULE, "virtual": True,
            "detection_limits": detection_limits(b), "weeks": {"before": PRE_W, "during": DUR_W},
            "label": ("시연 기본(효과 그대로)" if mult == DEMO_MULT else "미리보기(효과 절반)" if mult == PREVIEW_MULT else f"효과 × {mult:g}")}


def kpi_lock(cfg: dict) -> dict | None:
    """KPI 잠금에 넣는 판매 KPI와 판정 규칙(캠페인 후 자료가 들어오기 전에 잠김)."""
    if not cfg.get("sales_link") or not basis():
        return None
    return {"kpis": list(KPIS), "rule": RULE, "weeks": {"before": PRE_W, "during": DUR_W}, "design": "캠페인 접점과 비교 접점의 이중 차이(변화율)",
            "detection_limits": {k: round(v, 4) for k, v in detection_limits(basis()).items()}}


# --------------------------------------------------------------------------- 예전 판매 칸(⑤ 기대 매출, 영업·MD 탭, PDF)
def rows() -> list[dict]:
    return simulate(DEMO_MULT)


def summary(cfg: dict | None = None) -> dict | None:
    rs = rows()
    b = basis()
    if not rs or not b:
        return None
    base = [r for r in rs if r["기간"] == "캠페인 전"]
    v = sum(r["방문 수"] for r in base)
    orders = sum(r["주문 수"] for r in base)
    amount = sum(r["매출"] for r in base)
    film = sum(r["필름 주문 수"] for r in base)
    repeat = sum(r["필름 주문 수"] * r["필름 재구매율"] for r in base)
    by_item = {}
    for name, key, price in (("카메라", "mix_camera", "camera_price"), ("필름", "mix_film", "film_price"), ("앨범·꾸미기", "mix_album", "album_price")):
        o = sum(r["주문 수"] for r in rs) * b[key] / 100
        by_item[name] = {"qty": o, "amount": o * b[price], "orders": o}
    weeks = defaultdict(lambda: defaultdict(float))
    for r in rs:
        weeks[(r["주차"], r["주 시작"], r["기간"])][r["구분"]] += r["매출"]
    t = kpi_table(DEMO_MULT)
    rev = next(x for x in t["rows"] if x["kpi"] == "매출")
    inc_w = (rev["campaign_after"] - rev["campaign_before"]) - (rev["compare_after"] - rev["compare_before"])
    return {"source": SOURCE, "aov": amount / orders if orders else None, "conv": orders / v if v else None,
            "repeat_rate": repeat / film if film else None, "purchase_rate": orders / v if v else None, "by_item": by_item,
            "weeks": [{"week": w, "start": s, "period": p, **dict(x)} for (w, s, p), x in sorted(weeks.items())],
            "increment": {"campaign_before": rev["campaign_before"], "campaign_during": rev["campaign_after"],
                          "compare_before": rev["compare_before"], "compare_during": rev["compare_after"], "weekly": inc_w,
                          "total": inc_w * DUR_W, "weeks": DUR_W, "virtual": True,
                          "note": "캠페인 접점(자사몰, 행사장)과 비교 접점(판매처, 오프라인 점포)의 주평균 매출 변화 차이(가상)"},
            "kpi": t, "virtual": True}


def increment(rs: list[dict]) -> dict:
    s = summary()
    return s["increment"] if s else {}


def assumption_values(cfg: dict) -> dict:
    """켜져 있으면 객단가와 구매 전환율(%)을 판매 자료에서. 담당자가 가정값 표에 직접 넣은 값이 있으면 그 값이 먼저."""
    if not cfg.get("sales_link"):
        return {}
    s = summary(cfg)
    if not s or not s["aov"]:
        return {}
    return {"객단가": round(s["aov"]), "구매 전환율": round(s["conv"] * 100, 2)}
