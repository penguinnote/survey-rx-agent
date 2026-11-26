"""새 위험 점수 (11/21 6부). 매출 흐름과 설문 신호를 더해 로지스틱 회귀로 가중치를 정한다. 모델은 부르지 않는다.

신호 (자료에 없는 신호는 빼고 계산)
- 매출: 최근 3개월 대 이전 3개월 변화율, 마지막 주문 뒤 지난 기간(개월), 주문 간격 변화(최근 90일 평균 간격 ÷ 그 전, 로그),
  주문 빈도 추세(최근 6개월 월별 주문 수의 기울기 ÷ 평균), 금액 변동성(최근 12개월 월 매출의 변동 계수)
- 설문: 만족도 수준(마지막 회차 척도 답 평균, 0~1), 만족도 변화(마지막 회차 - 그 앞 회차), 부정 응답 비율(척도 최고값의 40% 이하),
  무응답(앞 회차에는 답했는데 마지막 회차에 답이 없음)
- 지금 사각지대 점수의 네 신호(응답 지연, 형식적 응답, 내용 어긋남, 구조적 공백)

가중치: 기준 시점 T 앞의 학습 기간 안에서 다시 나눈다. T1 = T - 평가 기간. T1 앞 자료로 신호를 만들고(앞부분), [T1, T)의 매출
하락으로 정답을 만들어(뒷부분) 맞춘다. 평가 기간(T 뒤) 자료는 쓰지 않는다. 표준화한 신호에 L2 규제를 건 로지스틱 회귀(뉴턴 방법,
numpy). 학습용 거래처와 하락 사례가 설정값보다 적으면 쓰지 않고 규칙 점수를 쓴다.
기여도: 거래처마다 신호별 (가중치 × 표준화 값). 양수면 위험을 올린 신호다.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

import numpy as np

SALES = ("매출 3개월 변화", "마지막 주문 뒤 개월", "주문 간격 변화", "주문 빈도 추세", "금액 변동성")
SURVEY = ("만족도 수준", "만족도 변화", "부정 응답 비율", "무응답")
RULE = ("응답 지연", "형식적 응답", "내용 어긋남", "구조적 공백")
RULE_KIND, MODEL_KIND = "규칙 점수(사각지대 점수)", "새 위험 점수(로지스틱 회귀)"


# --------------------------------------------------------------------------- 날짜와 달


def to_day(v: Any) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    try:
        return datetime.fromisoformat(s[:19]).date() if len(s) >= 10 else datetime.strptime(s[:7], "%Y-%m").date()
    except ValueError:
        from axagent.ingest.mapping import parse_datetime

        d = parse_datetime(s)
        return d.date() if d else None


def month(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def shift(m: str, k: int) -> str:
    y, mo = int(m[:4]), int(m[5:7]) - 1 + k
    return f"{y + mo // 12:04d}-{mo % 12 + 1:02d}"


def months_range(start: str, n: int) -> list[str]:
    return [shift(start, i) for i in range(n)]


# --------------------------------------------------------------------------- 매출 자료


@dataclass
class Sales:
    """거래처마다 월 매출과 주문 날짜(행마다). 주문 금액이 있으면 금액, 없으면 수량, 기기 기록은 출력 매수."""

    monthly: dict[str, dict[str, float]] = field(default_factory=dict)
    days: dict[str, list[date]] = field(default_factory=dict)
    last_month: str | None = None

    def value_in(self, code: str, months: list[str]) -> float:
        m = self.monthly.get(code) or {}
        return sum(m.get(x, 0.0) for x in months)


def sales_data(orders: list[dict], devices: list[dict] = (), device_links: list[dict] = ()) -> Sales:
    s = Sales()
    link = {str(r["device_id"]): str(r["customer_code"]) for r in device_links or []
            if r.get("device_id") and r.get("customer_code")}
    rows = [(r.get("customer_code"), r.get("order_date"), r.get("amount") if r.get("amount") not in (None, "")
             else r.get("quantity")) for r in orders or []]
    with_orders = {str(r[0]) for r in rows if r[0]}
    rows += [(c, d.get("period"), d.get("prints")) for d in devices or []        # 주문이 없는 거래처는 기기 출력 매수
             if (c := d.get("customer_code") or link.get(str(d.get("device_id")))) and str(c) not in with_orders]
    for code, when, val in rows:
        d = to_day(when)
        if not code or d is None:
            continue
        try:
            v = float(val) if val not in (None, "") else 0.0
        except (TypeError, ValueError):
            v = 0.0
        code = str(code)
        m = month(d)
        s.monthly.setdefault(code, {})
        s.monthly[code][m] = s.monthly[code].get(m, 0.0) + v
        s.days.setdefault(code, []).append(d)
        s.last_month = max(s.last_month or m, m)
    for code in s.days:
        s.days[code].sort()
    return s


def sales_features(s: Sales, code: str, t: date) -> dict[str, float]:
    """기준 시점 t 앞 자료만으로 매출 신호. 계산할 수 없는 신호는 넣지 않는다."""
    out: dict[str, float] = {}
    tm = month(t)
    m = s.monthly.get(code) or {}
    last3, prev3 = s.value_in(code, months_range(shift(tm, -3), 3)), s.value_in(code, months_range(shift(tm, -6), 3))
    if prev3 > 0:
        out["매출 3개월 변화"] = max(-1.0, min(2.0, last3 / prev3 - 1))
    days = [d for d in s.days.get(code) or [] if d < t]
    if days:
        out["마지막 주문 뒤 개월"] = (t - days[-1]).days / 30.0
    by_month: dict[str, int] = defaultdict(int)                 # 12부: 달마다 주문 수를 한 번에 셈
    for d in days:
        by_month[f"{d.year:04d}-{d.month:02d}"] += 1
    uniq = sorted(set(days))
    recent = [d for d in uniq if (t - d).days <= 90]
    before = [d for d in uniq if (t - d).days > 90]

    def gap(ds: list[date]) -> float | None:
        return statistics.mean((b - a).days for a, b in zip(ds, ds[1:])) if len(ds) >= 3 else None

    g1, g0 = gap(recent), gap(before)
    if g1 and g0:
        out["주문 간격 변화"] = math.log(g1 / g0)
    cnt = [by_month.get(x, 0) for x in months_range(shift(tm, -6), 6)]
    if sum(cnt) > 0:
        xs = np.arange(6, dtype=float)
        slope = float(np.polyfit(xs, np.array(cnt, dtype=float), 1)[0])
        out["주문 빈도 추세"] = slope / (statistics.mean(cnt) + 1.0)
    vals = [m.get(x, 0.0) for x in months_range(shift(tm, -12), 12)]
    if sum(vals) > 0:
        mu = statistics.mean(vals)
        out["금액 변동성"] = statistics.pstdev(vals) / mu if mu else 0.0
    return out


ADJ_KEYS = ("매출 3개월 변화", "주문 빈도 추세", "주문 간격 변화")    # 시장 흐름을 빼는 매출 신호 (11/22 7부)
SHORT_HISTORY = "자료 부족"


def market_adjust(s: Sales, feats: dict[str, dict[str, float]], codes: list[str], types: dict[str, str],
                  t: date) -> tuple[dict[str, dict[str, float]], dict[str, list[str]]]:
    """같은 시기 같은 유형 전체 흐름을 뺀 매출 신호(정답 정의와 같은 기준, 11/22 7부). 후보 비교에 쓴다.
    - 매출 3개월 변화: (최근 3개월 ÷ 이전 3개월) ÷ (같은 유형 대상 전체의 같은 비율) - 1
    - 주문 빈도 추세: 거래처 추세 - 같은 유형 대상 전체 월별 주문 수의 추세
    - 주문 간격 변화: 거래처 값 - 같은 유형 대상의 중앙값
    기록이 짧아 매출 신호가 없는 거래처는 0으로 두지 않고 missing에 적은 뒤(화면에는 '자료 부족') 대상 중앙값으로 채운다."""
    tm = month(t)
    l3, p3, m6 = months_range(shift(tm, -3), 3), months_range(shift(tm, -6), 3), months_range(shift(tm, -6), 6)
    by_type: dict[str, list[str]] = defaultdict(list)
    for c in codes:
        by_type[types.get(c, "")].append(c)
    xs = np.arange(6, dtype=float)
    out = {c: dict(feats.get(c) or {}) for c in codes}
    for cs in by_type.values():
        with_prev = [c for c in cs if s.value_in(c, p3) > 0]
        a, b = sum(s.value_in(c, l3) for c in with_prev), sum(s.value_in(c, p3) for c in with_prev)
        idx = a / b if a > 0 and b > 0 else 1.0
        for c in with_prev:
            out[c]["매출 3개월 변화"] = max(-1.0, min(2.0, (s.value_in(c, l3) / s.value_in(c, p3)) / idx - 1))
        agg = [0.0] * 6
        for c in cs:
            for d in s.days.get(c) or []:
                if d < t and (mm := month(d)) in m6:
                    agg[m6.index(mm)] += 1
        agg_tr = float(np.polyfit(xs, np.array(agg), 1)[0]) / (statistics.mean(agg) + 1.0) if sum(agg) > 0 else 0.0
        for c in cs:
            if "주문 빈도 추세" in out[c]:
                out[c]["주문 빈도 추세"] = out[c]["주문 빈도 추세"] - agg_tr
        gaps = [out[c]["주문 간격 변화"] for c in cs if "주문 간격 변화" in out[c]]
        if gaps:
            med = statistics.median(gaps)
            for c in cs:
                if "주문 간격 변화" in out[c]:
                    out[c]["주문 간격 변화"] -= med
    missing: dict[str, list[str]] = {c: [k for k in SALES if k not in out[c]] for c in codes}
    for k in SALES:
        have = [out[c][k] for c in codes if k in out[c]]
        if not have:
            continue
        med = statistics.median(have)
        for c in codes:
            if k not in out[c]:
                out[c][k] = med
    return out, missing


def short_history(missing: dict[str, list[str]]) -> list[str]:
    """매출 3개월 변화를 셀 수 없는(기록이 짧은) 거래처."""
    return sorted(c for c, ks in missing.items() if "매출 3개월 변화" in ks)


# --------------------------------------------------------------------------- 설문 자료


def survey_features(rows: list[dict], codes: list[str], t: date | None) -> dict[str, dict[str, float]]:
    """t 앞 응답(응답 시각이 있으면 그것으로, 없으면 모든 행)으로 설문 신호. 회차는 응답 시각이 빠른 순."""
    from axagent.ingest.responses import question_types

    use = []
    for r in rows or []:
        if not r.get("customer_code") or r.get("round") in (None, ""):
            continue
        d = to_day(r.get("responded_at"))
        if t is not None and d is not None and d >= t:
            continue
        use.append(r)
    if not use:
        return {}
    qtypes = question_types(use)
    tops: dict[tuple[str, str], float] = defaultdict(float)
    starts: dict[str, date] = {}
    for r in use:
        k = (str(r["round"]), str(r["question_id"]))
        d = to_day(r.get("responded_at"))
        if d is not None:
            starts[str(r["round"])] = min(starts.get(str(r["round"]), d), d)
        if qtypes.get(k) == "척도":
            try:
                tops[k] = max(tops[k], float(str(r["answer"])))
            except ValueError:
                pass
    rounds = sorted({str(r["round"]) for r in use}, key=lambda x: (starts.get(x) or date.max, x))
    by: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    answered: dict[str, set[str]] = defaultdict(set)
    for r in use:
        c, rd = str(r["customer_code"]), str(r["round"])
        answered[c].add(rd)
        k = (rd, str(r["question_id"]))
        if qtypes.get(k) == "척도" and tops.get(k):
            try:
                by[c][rd].append(float(str(r["answer"])) / tops[k])
            except ValueError:
                pass
    last = rounds[-1]
    out: dict[str, dict[str, float]] = {}
    for c in codes:
        f: dict[str, float] = {}
        mine = [rd for rd in rounds if by[c].get(rd)]
        if mine:
            vals = by[c][mine[-1]]
            f["만족도 수준"] = statistics.mean(vals)
            f["부정 응답 비율"] = sum(1 for v in vals if v <= 0.4) / len(vals)
            if len(mine) >= 2:
                f["만족도 변화"] = statistics.mean(vals) - statistics.mean(by[c][mine[-2]])
        if answered.get(c) and len(rounds) >= 2:
            f["무응답"] = 0.0 if last in answered[c] else 1.0
        out[c] = f
    return out


# --------------------------------------------------------------------------- 정답(매출 하락)


def drop_labels(s: Sales, codes: list[str], types: dict[str, str], t: date, months: int, drop: float,
                end_month: str | None = None) -> dict[str, Any]:
    """[t, t+months)의 월평균 매출을 [t-months, t)와 비교. 같은 시기 같은 유형 전체의 비율로 나눠 계절과 시장 흐름을 뺀다.
    변화가 -drop 이하면 하락(정답). 기준 기간 매출이 0인 거래처는 이미 멈춘 곳이라 뺀다. end_month 뒤 달은 쓰지 않는다."""
    tm = month(t)
    base_m = months_range(shift(tm, -months), months)
    eval_m = [x for x in months_range(tm, months) if end_month is None or x <= end_month]
    if not eval_m:
        return {"labels": {}, "changes": {}, "eval_months": [], "base_months": base_m, "stopped": []}
    base = {c: s.value_in(c, base_m) / len(base_m) for c in codes}
    ev = {c: s.value_in(c, eval_m) / len(eval_m) for c in codes}
    stopped = sorted(c for c in codes if base[c] <= 0)
    keep = [c for c in codes if base[c] > 0]
    idx: dict[str, float] = {}
    for ty in {types.get(c, "") for c in keep}:
        b = sum(base[c] for c in keep if types.get(c, "") == ty)
        e = sum(ev[c] for c in keep if types.get(c, "") == ty)
        idx[ty] = (e / b) if b > 0 and e > 0 else 1.0
    changes = {c: (ev[c] / base[c]) / idx[types.get(c, "")] - 1 for c in keep}
    return {"labels": {c: changes[c] <= -drop for c in keep}, "changes": changes, "eval_months": eval_m,
            "base_months": base_m, "stopped": stopped, "index": idx}


# --------------------------------------------------------------------------- 로지스틱 회귀


def fit_logistic(X: np.ndarray, y: np.ndarray, l2: float = 1.0, iters: int = 60) -> np.ndarray:
    """절편 + 가중치. 뉴턴 방법. 절편에는 규제를 걸지 않는다."""
    n, d = X.shape
    Xb = np.hstack([np.ones((n, 1)), X])
    w = np.zeros(d + 1)
    reg = np.r_[0.0, np.full(d, l2)]
    for _ in range(iters):
        p = 1.0 / (1.0 + np.exp(-np.clip(Xb @ w, -30, 30)))
        g = Xb.T @ (p - y) + reg * w
        H = (Xb.T * (p * (1 - p))) @ Xb + np.diag(reg + 1e-9)
        step = np.linalg.solve(H, g)
        w -= step
        if np.max(np.abs(step)) < 1e-8:
            break
    return w


@dataclass
class RiskModel:
    features: list[str]
    mean: dict[str, float]
    std: dict[str, float]
    weights: dict[str, float]
    intercept: float
    n_train: int
    positives: int
    used: bool
    reason: str
    fit_cut: str = ""          # 신호를 만든 시점(T1)
    label_window: str = ""     # 정답을 만든 기간 [T1, T)
    train_auc: float | None = None

    def to_json(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> RiskModel:
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})

    def z(self, f: dict[str, float]) -> dict[str, float]:
        return {k: ((f[k] if k in f else self.mean[k]) - self.mean[k]) / (self.std[k] or 1.0) for k in self.features}

    def score(self, f: dict[str, float]) -> tuple[float, dict[str, float]]:
        z = self.z(f)
        contrib = {k: self.weights[k] * z[k] for k in self.features}
        lin = self.intercept + sum(contrib.values())
        return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, lin)))), contrib


def auc(scores: list[float] | np.ndarray, labels: list[bool] | np.ndarray) -> float | None:
    """맨-휘트니 U로 셈(동점은 평균 순위). 정답이나 오답이 하나도 없으면 None."""
    s = np.asarray(scores, dtype=float)
    y = np.asarray(labels, dtype=bool)
    npos, nneg = int(y.sum()), int((~y).sum())
    if npos == 0 or nneg == 0:
        return None
    _, inv, counts = np.unique(s, return_inverse=True, return_counts=True)
    avg = np.cumsum(counts) - (counts - 1) / 2.0
    ranks = avg[inv]
    return float((ranks[y].sum() - npos * (npos + 1) / 2) / (npos * nneg))


def train(feats: dict[str, dict[str, float]], labels: dict[str, bool], *, l2: float, min_accounts: int,
          min_positives: int, fit_cut: str = "", label_window: str = "") -> RiskModel:
    """feats는 T1 앞 자료로 만든 신호, labels는 [T1, T)의 하락. 학습용 거래처가 모자라면 used=False."""
    codes = sorted(c for c in labels if c in feats)
    pos = sum(1 for c in codes if labels[c])
    names = [k for k in (*SALES, *SURVEY, *RULE)
             if sum(1 for c in codes if k in feats[c]) >= max(10, len(codes) // 5)]   # 자료에 거의 없는 신호는 뺌
    mean = {k: float(np.mean([feats[c][k] for c in codes if k in feats[c]])) for k in names}
    std = {k: float(np.std([feats[c].get(k, mean[k]) for c in codes])) for k in names}
    names = [k for k in names if std[k] > 1e-9]                                    # 값이 모두 같은 신호는 뺌
    base = RiskModel(names, mean, std, {}, 0.0, len(codes), pos, False, "", fit_cut, label_window)
    if len(codes) < min_accounts or pos < min_positives or not names:
        base.reason = (f"학습용 거래처 {len(codes)}곳, 하락 사례 {pos}건으로 기준(거래처 {min_accounts}곳, 하락 사례 "
                       f"{min_positives}건)보다 적어 규칙 점수를 씀" if names else "쓸 신호가 없어 규칙 점수를 씀")
        return base
    X = np.array([[((feats[c].get(k, mean[k])) - mean[k]) / std[k] for k in names] for c in codes])
    y = np.array([1.0 if labels[c] else 0.0 for c in codes])
    w = fit_logistic(X, y, l2=l2)
    base.intercept, base.weights = float(w[0]), {k: float(v) for k, v in zip(names, w[1:])}
    base.used, base.reason = True, f"학습용 거래처 {len(codes)}곳, 하락 사례 {pos}건으로 기준을 넘어 새 위험 점수를 씀"
    base.train_auc = auc(X @ w[1:] + w[0], y.astype(bool))
    return base
