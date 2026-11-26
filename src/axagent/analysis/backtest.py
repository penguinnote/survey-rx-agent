"""실데이터 백테스트 (11/21 6부). 표준 표만 읽어 기준일로 나누고, 평가 기간 매출이 떨어진 거래처를 정답으로 방법별 성능을 낸다.

    axagent backtest <run_id> --cutoff 2018-03-01 [--eval-months 6] [--min-orders 30] [--drop 0.1] [--k 15]

- 모델은 부르지 않는다. 거래처 수천 곳도 몇 분 안에 끝난다(본선 당일 도구).
- 대상: 기준일 앞 주문(행)이 '백테스트 최소 주문 수' 이상이고 기준일 앞 평가 기간 길이만큼의 매출이 있는 거래처.
- 정답: 기준일 뒤 평가 기간의 월평균 매출이 기준일 앞 같은 길이 기간보다, 같은 시기 같은 유형 전체 흐름을 뺀 뒤
  '매출 지표 하락 기준'(기본 10%) 이상 떨어진 거래처. 평가(M15)의 정답과 같은 정의다.
- 방법: 지금 사각지대 점수(규칙), 설문 만족도 낮은 순, 매출 추세만(최근 3개월 대 이전 3개월), 무작위(기대값), 새 위험 점수.
  모든 점수는 기준일 앞 자료로만 만든다. 새 위험 점수의 가중치는 기준일 앞 학습 기간 안에서 다시 나눠 정한다(risk.py).
- 지표: 상위 k곳 정밀도와 재현율(k 기본 D3 상한), AUC, 건수, 부트스트랩 95% 신뢰구간(거래처를 다시 뽑음), 짝지은 차이와
  신뢰구간(같은 표본으로: 규칙 - 설문 만족도, 고른 후보 - 매출 추세만, 새 점수 - 규칙, 고른 후보 - 규칙). 숨은 문제(기준일에 매출
  3개월 변화가 하락 기준보다 나쁘지 않던 거래처)만 따로도 센다.
- 후보 고르기(11/21 가, 11/22 7부 보완): 지금 규칙 점수, 매출 추세(시장 흐름 뺌), 규칙과 그 추세의 순위 평균, 새 위험 점수(로지스틱,
  신호 전체, L2) 넷을 학습 기간 안에서만 비교한다. 확인 구간은 T1(= T - 평가 기간) 앞 신호와 [T1, T) 하락, 새 위험 점수는 그보다 한
  구간 앞(T2 = T1 - 평가 기간 앞 신호, [T2, T1) 하락)으로 맞춘 가중치로 확인 구간을 맞힌다. 고른 후보가 새 위험 점수면 확인 구간으로
  다시 맞춘 가중치를 T에 쓴다. 평가 기간(T 뒤) 자료는 고를 때 쓰지 않는다. 확인 구간이 학습 조건(거래처, 하락 사례)에 못 미치면 규칙 점수.
  7부 보완: (1) 확인 구간도 평가와 같은 대상 조건(그 구간 기준일 앞 주문 수가 최소 주문 수 이상)을 쓴다. (2) 숨은 문제만
  (확인 구간 기준일에 매출 3개월 변화가 하락 기준보다 나쁘지 않던 거래처) AUC로 고르고 전체 AUC는 참고로 보인다. (3) 후보의 매출 신호는
  같은 시기 같은 유형 전체 흐름을 뺀 값(risk.market_adjust). (4) 기록이 짧아 매출 신호가 없는 거래처는 '자료 부족'으로 세고 대상 중앙값으로
  채운다. 표의 '매출 추세만'은 비교 기준이라 예전 그대로(시장 흐름을 빼지 않고 없는 값은 0).
- 사후 민감도(--sensitivity 0.3): 같은 기준일과 대상으로 하락 기준만 바꿔 따로 낸다. 본 결과의 기준은 바꾸지 않는다.
- 정답 기준은 돌리기 전에 실행 기록(backtest_criteria)과 이벤트에 먼저 남긴다.
"""

from __future__ import annotations

import time
from datetime import date
from typing import Any

import numpy as np

from axagent.analysis import risk as rk

METHODS = ("사각지대 점수(지금 규칙)", "설문 만족도 낮은 순", "매출 추세만", "무작위(기대값)", "새 위험 점수")
RULE, SAT, TREND, RANDOM, NEW = METHODS
TREND_ADJ, RANKAVG, CHOSEN = "매출 추세(시장 흐름 뺌)", "규칙과 매출 추세 순위 평균", "고른 후보(자동)"
CANDIDATES = (RULE, TREND_ADJ, RANKAVG, NEW)         # 학습 기간 안에서 비교하는 후보 (11/21 가, 11/22 7부). 같으면 앞 순서
ROWS = (*METHODS, TREND_ADJ, RANKAVG, CHOSEN)        # 표에 싣는 순서
PAIRS = ((RULE, SAT), (CHOSEN, TREND), (NEW, RULE), (CHOSEN, RULE))   # 짝지은 부트스트랩 차이
METHOD_VERSION = "11/22 7부 보완"     # 후보 고르기 방법의 판
REVISED_NOTE = ("후보 고르기 방법(확인 구간 대상, 숨은 문제 기준, 시장 흐름 빼기, 자료 부족 처리)은 Olist 평가 결과를 본 뒤 고쳤으므로 "
                "이 결과는 낙관적일 수 있음")
SHORT = {RULE: "지금 규칙 점수", TREND: "매출 추세만", TREND_ADJ: "매출 추세(시장 흐름 뺌)",
         RANKAVG: "규칙과 매출 추세 순위 평균", NEW: "새 위험 점수(로지스틱)", SAT: "설문 만족도 낮은 순", CHOSEN: "고른 후보"}


def _types(customers: list[dict], responses: list[dict]) -> dict[str, str]:
    from axagent.ingest.mapping import normalize_customer_type

    out: dict[str, str] = {}
    for r in list(customers or []) + list(responses or []):
        c, t = r.get("customer_code"), r.get("customer_type")
        if c and t and str(c) not in out:
            try:
                out[str(c)] = normalize_customer_type(t) or ""
            except ValueError:
                out[str(c)] = ""
    return out


def rule_signals(tables: dict[str, list[dict]], t: date, rules: Any) -> dict[str, tuple[float, dict[str, float]]]:
    """기준 시점 t 앞 응답과 매출로 지금 사각지대 점수와 네 신호. 응답 시각이 없는 행은 회차로만 본다(시각이 하나라도 있으면 뺌)."""
    from axagent.analysis.blindspot import compute_blindspots
    from axagent.ingest.responses import ResponseBook, prepare_responses

    resp = tables.get("responses") or []
    dated = any(rk.to_day(r.get("responded_at")) for r in resp)
    rows = [r for r in resp if (rk.to_day(r.get("responded_at")) or (date.min if not dated else date.max)) < t]
    if not rows:
        return {}
    res = prepare_responses(rows, customers=tables.get("customers") or [], devices=tables.get("devices") or [])
    book = ResponseBook()
    for rd in res.rounds:
        book.add(rd)
    before = lambda xs, f: [x for x in xs or [] if (rk.to_day(x.get(f)) or date.max) < t]   # noqa: E731
    out = compute_blindspots(book, book.order, rules, customers=tables.get("customers") or [],
                             orders=before(tables.get("orders"), "order_date"),
                             devices=before(tables.get("devices"), "period"),
                             device_links=tables.get("device_links") or [], memos=before(tables.get("sales_memos"), "memo_date"))
    return {r.code: (r.score, dict(r.signals)) for r in out.rows}


def features_at(tables: dict[str, list[dict]], sales: rk.Sales, codes: list[str], t: date, rules: Any,
                with_rule: bool = True) -> tuple[dict[str, dict[str, float]], dict[str, float]]:
    """t 앞 자료로 거래처마다 신호(매출, 설문, 규칙 네 신호). 규칙 점수도 함께 돌려준다."""
    survey = rk.survey_features(tables.get("responses") or [], codes, t)
    rules_out = rule_signals(tables, t, rules) if with_rule else {}
    feats, rule_score = {}, {}
    for c in codes:
        f = rk.sales_features(sales, c, t)
        f.update(survey.get(c) or {})
        if c in rules_out:
            f.update(rules_out[c][1])
        feats[c] = f
        rule_score[c] = rules_out[c][0] if c in rules_out else 0.0
    return feats, rule_score


def _first(d: date) -> date:
    return date(d.year, d.month, 1)


def _back(d: date, months: int) -> date:
    m = rk.shift(rk.month(d), -months)
    return date(int(m[:4]), int(m[5:7]), 1)


def metrics(scores: np.ndarray, y: np.ndarray, k: int) -> tuple[float, float, float | None, int]:
    """상위 k곳(점수 높은 순, 같으면 앞 순서) 정밀도, 재현율, AUC, 맞힌 수."""
    order = np.argsort(-scores, kind="mergesort")[:k]
    hits = int(y[order].sum())
    pos = int(y.sum())
    return hits / k if k else 0.0, (hits / pos) if pos else 0.0, rk.auc(scores, y), hits


def _ci(vals: list[float]) -> list[float] | None:
    v = [x for x in vals if x is not None]
    return [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))] if len(v) >= 10 else None


def evaluate(scores: dict[str, np.ndarray], y: np.ndarray, k: int, boot: int, seed: int,
             pairs: tuple[tuple[str, str], ...] = PAIRS) -> dict[str, Any]:
    """방법마다 지표와 부트스트랩 신뢰구간. pairs의 (a, b)마다 a - b 차이를 같은 표본으로 셈(짝지은 부트스트랩)."""
    n, pos = len(y), int(y.sum())
    out: dict[str, Any] = {"n": n, "positives": pos, "k": k, "methods": {}}
    for name, s in scores.items():
        p, r, a, h = metrics(s, y, k)
        out["methods"][name] = {"precision": p, "recall": r, "auc": a, "hits": h}
    out["methods"][RANDOM] = {"precision": pos / n if n else 0.0, "recall": k / n if n else 0.0, "auc": 0.5,
                              "hits": round(pos / n * k, 2) if n else 0.0, "expected": True}
    pairs = tuple((a, b) for a, b in pairs if a in scores and b in scores)
    rng = np.random.default_rng(seed)
    samples: dict[str, dict[str, list]] = {m: {"precision": [], "recall": [], "auc": []} for m in scores}
    diffs: dict[tuple[str, str], dict[str, list]] = {pr: {"precision": [], "auc": []} for pr in pairs}
    for _ in range(boot):
        idx = rng.integers(0, n, n)
        yb = y[idx]
        if yb.sum() == 0:
            continue
        got = {}
        for name, s in scores.items():
            p, r, a, _ = metrics(s[idx], yb, k)
            got[name] = (p, r, a)
            samples[name]["precision"].append(p)
            samples[name]["recall"].append(r)
            samples[name]["auc"].append(a)
        for a, b in pairs:
            diffs[(a, b)]["precision"].append(got[a][0] - got[b][0])
            if got[a][2] is not None and got[b][2] is not None:
                diffs[(a, b)]["auc"].append(got[a][2] - got[b][2])
    for name in scores:
        out["methods"][name]["ci"] = {m: _ci(v) for m, v in samples[name].items()}
    out["diffs"] = []
    for a, b in pairs:
        ma, mb = out["methods"][a], out["methods"][b]
        out["diffs"].append({"of": [a, b], "precision": ma["precision"] - mb["precision"],
                             "auc": (ma["auc"] - mb["auc"]) if ma["auc"] is not None and mb["auc"] is not None else None,
                             "ci": {m: _ci(v) for m, v in diffs[(a, b)].items()}})
    return out


def rank_pct(x: list[float] | np.ndarray) -> np.ndarray:
    """평균 순위 ÷ 개수, (0, 1]. 클수록 위험. 동점은 평균 순위."""
    v = np.asarray(x, dtype=float)
    if not len(v):
        return v
    _, inv, counts = np.unique(v, return_inverse=True, return_counts=True)
    return (np.cumsum(counts) - (counts - 1) / 2.0)[inv] / len(v)


def candidate_scores(codes: list[str], adj: dict[str, dict[str, float]], rule_score: dict[str, float],
                     model: rk.RiskModel | None) -> dict[str, np.ndarray]:
    """후보 넷의 점수(클수록 위험). adj는 시장 흐름을 빼고 없는 값을 채운 신호(rk.market_adjust). 새 위험 점수는 학습했을 때만."""
    rule = np.array([rule_score.get(c, 0.0) for c in codes], dtype=float)
    trend = np.array([-adj[c].get("매출 3개월 변화", 0.0) for c in codes], dtype=float)
    out = {RULE: rule, TREND_ADJ: trend, RANKAVG: (rank_pct(rule) + rank_pct(trend)) / 2}
    if model is not None and model.used:
        out[NEW] = np.array([model.score(adj[c])[0] for c in codes], dtype=float)
    return out


def raw_trend(codes: list[str], feats: dict[str, dict[str, float]]) -> np.ndarray:
    """표의 '매출 추세만'(비교 기준, 예전 그대로): 시장 흐름을 빼지 않고 없는 값은 0."""
    return np.array([-feats[c].get("매출 3개월 변화", 0.0) for c in codes], dtype=float)


def hidden_of(codes: list[str], feats: dict[str, dict[str, float]], drop: float) -> list[int]:
    """숨은 문제: 기준 시점에 매출 3개월 변화(시장 흐름을 빼지 않은 값, 없으면 0)가 하락 기준보다 나쁘지 않던 거래처의 자리."""
    return [i for i, c in enumerate(codes) if feats[c].get("매출 3개월 변화", 0.0) > -drop]


class _Feats:
    """기준 시점마다 신호를 한 번만 만든다(하락 기준만 바꾸는 사후 민감도에서 다시 쓰려고)."""

    def __init__(self, tables: dict[str, list[dict]], sales: rk.Sales, codes: list[str], rules: Any):
        self.tables, self.sales, self.codes, self.rules = tables, sales, codes, rules
        self._cache: dict[date, tuple[dict, dict]] = {}
        self._adj: dict[tuple, tuple[dict, dict]] = {}

    def at(self, t: date) -> tuple[dict[str, dict[str, float]], dict[str, float]]:
        if t not in self._cache:
            self._cache[t] = features_at(self.tables, self.sales, self.codes, t, self.rules)
        return self._cache[t]

    def adj(self, t: date, codes: list[str], types: dict[str, str]) -> tuple[dict[str, dict[str, float]], dict[str, list[str]]]:
        """그 대상(codes)의 같은 유형 흐름을 뺀 신호와 없는 신호 목록."""
        key = (t, tuple(codes))
        if key not in self._adj:
            self._adj[key] = rk.market_adjust(self.sales, self.at(t)[0], codes, types, t)
        return self._adj[key]


def eligible_at(sales: rk.Sales, codes: list[str], t: date, min_orders: int) -> list[str]:
    """평가와 같은 대상 조건: t 앞 주문(행)이 min_orders 이상."""
    return sorted(c for c in codes if sum(1 for d in sales.days.get(c) or [] if d < t) >= min_orders)


def select_candidate(F: _Feats, codes: list[str], types: dict[str, str], T: date, *, eval_months: int, drop: float,
                     l2: float, min_accounts: int, min_positives: int, min_orders: int = 0) -> tuple[dict[str, Any], rk.RiskModel]:
    """학습 기간(T 앞) 안에서만 후보를 비교해 고른다. 돌려주는 모델은 확인 구간(T1 앞 신호, [T1, T) 하락)으로 맞춘 새 위험 점수다.
    확인 구간의 대상은 그 구간 기준일(T1) 앞 주문이 min_orders 이상인 거래처(평가와 같은 조건, 11/22 7부).
    고르는 기준은 숨은 문제만 AUC, 전체 AUC는 참고(auc_all). 후보의 매출 신호는 같은 유형 흐름을 뺀 값."""
    sales = F.sales
    T1 = _back(T, eval_months)
    T2 = _back(T1, eval_months)
    u1 = eligible_at(sales, codes, T1, min_orders)
    lab1 = rk.drop_labels(sales, u1, types, T1, eval_months, drop, end_month=rk.shift(rk.month(T), -1))
    c1 = sorted(lab1["labels"])
    f1_raw, r1_all = F.at(T1)
    a1, miss1 = F.adj(T1, c1, types)
    model = rk.train(a1, lab1["labels"], l2=l2, min_accounts=min_accounts, min_positives=min_positives,
                     fit_cut=str(T1), label_window=f"{T1} ~ {rk.shift(rk.month(T), -1)}")
    # 한 구간 앞(새 위험 점수를 확인 구간에서 맞혀 보려고 맞추는 곳)은 codes 전체. 대상 조건은 성능을 재는 곳(확인 구간, 평가)에만 건다.
    # 여기는 가중치를 맞추는 학습 자료라 넓게 둔다. 걸면 학습용 거래처가 Olist 13곳, 규모 시험 0곳이 되어 새 위험 점수를 비교할 수
    # 없다(11/22 16부 결정 1로 확정, docs/archive/백테스트_Olist.md '확정')
    lab2 = rk.drop_labels(sales, codes, types, T2, eval_months, drop, end_month=rk.shift(rk.month(T1), -1))
    c2 = sorted(lab2["labels"])
    a2, _ = F.adj(T2, c2, types)
    early = rk.train(a2, lab2["labels"], l2=l2, min_accounts=min_accounts, min_positives=min_positives,
                     fit_cut=str(T2), label_window=f"{T2} ~ {rk.shift(rk.month(T1), -1)}")
    y1 = np.array([lab1["labels"][c] for c in c1], dtype=bool)
    pos1 = int(y1.sum())
    hid = hidden_of(c1, f1_raw, drop)
    short = rk.short_history(miss1)
    sel: dict[str, Any] = {
        "check": {"features_at": str(T1), "labels": f"{T1} ~ {rk.shift(rk.month(T), -1)}", "n": len(c1), "positives": pos1,
                  "min_orders": min_orders, "hidden_n": len(hid), "hidden_positives": int(y1[hid].sum()) if hid else 0,
                  "short_history": len(short), "short_share": (len(short) / len(c1)) if c1 else 0.0},
        "fit": {"features_at": str(T2), "labels": f"{T2} ~ {rk.shift(rk.month(T1), -1)}", "n": len(c2),
                "positives": early.positives},
        "basis": "숨은 문제만 AUC", "auc": {}, "auc_all": {}, "excluded": {}, "chosen": RULE, "ok": False, "reason": ""}
    sel["ok"] = len(c1) >= min_accounts and pos1 >= min_positives
    sc = candidate_scores(c1, a1, r1_all, early if early.used else None) if c1 else {}
    for cand in CANDIDATES:
        if cand in sc:
            sel["auc_all"][cand] = rk.auc(sc[cand], y1)
            sel["auc"][cand] = rk.auc(sc[cand][hid], y1[hid]) if hid else None
    if not sel["ok"]:
        sel["reference_only"] = True     # 학습 조건 미달: AUC는 참고로만 보이고 고르지 않음
        sel["reason"] = (f"학습 기간 안 확인 구간 거래처 {len(c1)}곳, 하락 사례 {pos1}건으로 기준(거래처 {min_accounts}곳, "
                         f"하락 사례 {min_positives}건)보다 적어 지금 규칙 점수를 씀")
        return sel, model
    if not early.used:
        sel["excluded"][NEW] = (f"한 구간 앞({T2} 앞 신호, {sel['fit']['labels']} 하락) 학습용 거래처 {len(c2)}곳, 하락 사례 "
                                f"{early.positives}건으로 학습 조건이 안 돼 확인 구간에서 맞혀 볼 수 없음")
    ranked = [c for c in CANDIDATES if sel["auc"].get(c) is not None]
    if not ranked:
        sel["reason"] = (f"학습 기간 안 확인 구간의 숨은 문제 {len(hid)}곳에 하락 사례나 하락하지 않은 곳이 없어 숨은 문제만 AUC를 "
                         f"셀 수 없음. 지금 규칙 점수를 씀")
        return sel, model
    best = max(ranked, key=lambda c: (sel["auc"][c], -CANDIDATES.index(c)))
    sel["chosen"] = best
    parts = ", ".join(f"{SHORT[c]} {sel['auc'][c]:.3f}" for c in ranked)
    sel["reason"] = (f"학습 기간 안 확인 구간({T1} 앞 신호로 {sel['check']['labels']} 하락을 맞힘, 대상 {len(c1)}곳 중 하락 {pos1}곳)의 "
                     f"숨은 문제 {len(hid)}곳(하락 {sel['check']['hidden_positives']}곳) AUC: {parts}. 가장 높은 {SHORT[best]}을 고름"
                     f"(전체 AUC는 참고). 매출 신호는 같은 유형 흐름을 뺀 값, 자료 부족 {len(short)}곳"
                     f"({sel['check']['short_share'] * 100:.0f}%)은 중앙값으로 채움")
    return sel, model


def _one(F: _Feats, eligible: list[str], types: dict[str, str], T: date, *, eval_months: int, drop: float, k: int | None,
         boot: int, seed: int, rules: Any, l2: float, min_accounts: int, min_positives: int,
         min_orders: int = 0) -> dict[str, Any]:
    from axagent.analysis.blindspot import deep_cap

    sales = F.sales
    lab = rk.drop_labels(sales, eligible, types, T, eval_months, drop, end_month=sales.last_month)
    pop = sorted(lab["labels"])
    y = np.array([lab["labels"][c] for c in pop], dtype=bool)
    k = k or deep_cap(len(pop), rules)
    f_all, r_all = F.at(T)
    feats = {c: f_all[c] for c in pop}
    adj, miss = F.adj(T, pop, types)
    sel, model = select_candidate(F, eligible, types, T, eval_months=eval_months, drop=drop, l2=l2,
                                  min_accounts=min_accounts, min_positives=min_positives, min_orders=min_orders)
    sat = {c: feats[c].get("만족도 수준") for c in pop}
    scores = candidate_scores(pop, adj, r_all, model)
    scores[TREND] = raw_trend(pop, feats)
    scores[SAT] = np.array([(1 - sat[c]) if sat[c] is not None else -1.0 for c in pop])
    chosen = sel["chosen"] if sel["ok"] and sel["chosen"] in scores else RULE
    scores[CHOSEN] = scores[chosen]
    scores = {m: scores[m] for m in ROWS if m in scores}
    res = evaluate(scores, y, k, boot, seed)
    hidden = hidden_of(pop, feats, drop)
    res_h = evaluate({m: s[hidden] for m, s in scores.items()}, y[hidden], min(k, max(1, len(hidden))), boot,
                     seed + 1) if hidden else None
    for r in (res, res_h):
        if r:
            r["methods"][CHOSEN]["of"] = chosen
    return {"lab": lab, "pop": pop, "y": y, "k": k, "result": res, "hidden": res_h, "hidden_n": len(hidden),
            "selection": sel, "model": model, "chosen": chosen, "unseen": sum(1 for c in pop if sat[c] is None),
            "short_history": len(rk.short_history(miss))}


def run_backtest(tables: dict[str, list[dict]], *, cutoff: date, eval_months: int, drop: float, min_orders: int,
                 k: int | None, boot: int, seed: int, rules: Any, l2: float, min_accounts: int,
                 min_positives: int, sensitivity: tuple[float, ...] = ()) -> dict[str, Any]:
    from axagent.refdata import ACCOUNT_TYPES, FALLBACK_TYPE

    t0 = time.perf_counter()
    notes: list[str] = []
    T = _first(cutoff)
    if T != cutoff:
        notes.append(f"기준일 {cutoff}을 그 달 1일({T})로 맞춤(월 매출로 비교)")
    sales = rk.sales_data(tables.get("orders") or [], tables.get("devices") or [], tables.get("device_links") or [])
    types = _types(tables.get("customers") or [], tables.get("responses") or [])
    for c in sales.monthly:
        types.setdefault(c, FALLBACK_TYPE)
    accounts = [c for c in sales.monthly if types.get(c) in ACCOUNT_TYPES]
    n_rows = {c: sum(1 for d in sales.days.get(c) or [] if d < T) for c in accounts}
    eligible = sorted(c for c in accounts if n_rows[c] >= min_orders)
    F = _Feats(tables, sales, eligible, rules)
    kw = dict(eval_months=eval_months, k=k, boot=boot, seed=seed, rules=rules, l2=l2, min_accounts=min_accounts,
              min_positives=min_positives, min_orders=min_orders)
    main = _one(F, eligible, types, T, drop=drop, **kw)
    lab, model = main["lab"], main["model"]
    if len(lab["eval_months"]) < eval_months:
        notes.append(f"자료가 {sales.last_month}까지라 평가 기간을 {len(lab['eval_months'])}개월로 셈")
    if main["short_history"]:
        notes.append(f"기록이 짧아 매출 3개월 변화를 셀 수 없는(자료 부족) 거래처 {main['short_history']}곳"
                     f"({main['short_history'] / max(1, len(main['pop'])) * 100:.0f}%): 후보 비교와 후보 점수에서는 대상 중앙값으로 채움. "
                     f"표의 '매출 추세만'은 예전처럼 0")
    if main["unseen"]:
        notes.append(f"설문 답이 없는 거래처 {main['unseen']}곳은 '설문 만족도 낮은 순'으로 볼 수 없어 맨 뒤에 둠")
    sens = []
    for d in sensitivity:
        o = _one(F, eligible, types, T, drop=d, **kw)
        sens.append({"drop": d, "post_hoc": True, "n": len(o["pop"]), "positives": int(o["y"].sum()),
                     "result": o["result"], "hidden": o["hidden"], "hidden_n": o["hidden_n"], "selection": o["selection"]})
    return {"criteria": {"cutoff": str(T), "eval_months": eval_months, "drop": drop, "min_orders": min_orders, "k": main["k"],
                         "bootstrap": boot, "seed": seed,
                         "label": "기준일 뒤 평가 기간 월평균 매출 ÷ 기준일 앞 같은 길이 기간, 같은 시기 같은 유형 전체 흐름으로 나눔",
                         "method": METHOD_VERSION, "revised_after_eval": REVISED_NOTE},
            "population": {"accounts": len(accounts), "eligible": len(eligible), "n": len(main["pop"]),
                           "positives": int(main["y"].sum()), "stopped_before": len(lab["stopped"]),
                           "short_history": main["short_history"],
                           "eval_months": lab["eval_months"], "base_months": lab["base_months"]},
            "result": main["result"], "hidden": main["hidden"], "hidden_n": main["hidden_n"],
            "selection": main["selection"], "chosen": main["chosen"],
            "risk_model": model.to_json(), "train_population": {"n": main["selection"]["check"]["n"],
                                                                "positives": model.positives},
            "sensitivity": sens, "notes": notes, "seconds": round(time.perf_counter() - t0, 1)}


def _label(name: str, m: dict[str, Any]) -> str:
    return f"{CHOSEN} = {SHORT.get(m.get('of'), m.get('of'))}" if name == CHOSEN and m.get("of") else name


def table_rows(res: dict[str, Any]) -> list[dict[str, str]]:
    """성과판과 보고서 표: 방법, 상위 k 정밀도, 재현율, AUC, 건수(신뢰구간)."""
    def pct(v):
        return "—" if v is None else f"{v * 100:.0f}%"

    def ci(c):
        return "" if not c else f" ({c[0] * 100:.0f}~{c[1] * 100:.0f}%)"

    def ci_auc(c):
        return "" if not c else f" ({c[0]:.2f}~{c[1]:.2f})"

    out = []
    k, n, pos = res["k"], res["n"], res["positives"]
    for name in ROWS:
        m = res["methods"].get(name)
        if m is None:
            if name == NEW:
                out.append({"방법": name, f"상위 {k}곳 정밀도": "학습 조건 미달(규칙 점수를 씀)", "재현율": "", "AUC": "",
                            "건수": ""})
            continue
        c = m.get("ci") or {}
        hits = f"{m['hits']:.2f}" if m.get("expected") else str(m["hits"])
        out.append({"방법": _label(name, m), f"상위 {k}곳 정밀도": pct(m["precision"]) + ci(c.get("precision")),
                    "재현율": pct(m["recall"]) + ci(c.get("recall")),
                    "AUC": ("—" if m["auc"] is None else f"{m['auc']:.2f}") + ci_auc(c.get("auc")),
                    "건수": f"맞힘 {hits}/{k} · 정답 {pos}/{n}곳" + (" · 기대값" if m.get("expected") else "")})
    return out


def diff_rows(res: dict[str, Any]) -> list[dict[str, str]]:
    """짝지은 부트스트랩 차이 표. 신뢰구간에 0이 들면 '차이 있다고 말할 수 없음'."""
    out = []
    for d in res.get("diffs") or []:
        a, b = d["of"]
        ci = d["ci"]
        cp, ca = ci.get("precision"), ci.get("auc")
        sig = ca is not None and (ca[0] > 0 or ca[1] < 0)
        of = res["methods"].get(CHOSEN, {}).get("of")
        name = lambda x: f"{SHORT[CHOSEN]}({SHORT.get(of, of)})" if x == CHOSEN else SHORT.get(x, x)   # noqa: E731
        out.append({"비교": f"{name(a)} - {name(b)}",
                    "정밀도 차이": f"{d['precision'] * 100:+.0f}%p" + (f" ({cp[0] * 100:+.0f}~{cp[1] * 100:+.0f}%p)" if cp else ""),
                    "AUC 차이": ("—" if d["auc"] is None else f"{d['auc']:+.3f}") + (f" ({ca[0]:+.3f}~{ca[1]:+.3f})" if ca else ""),
                    "판단": ("AUC 차이 있음" if sig else "신뢰구간에 0이 들어 차이 있다고 말할 수 없음")
                    if a != b and not (a == CHOSEN and of == b) else "같은 점수(고른 후보가 이것)"})
    return out


def selection_rows(sel: dict[str, Any]) -> list[dict[str, str]]:
    """학습 기간 안 후보 비교 표. 7부 뒤에는 숨은 문제만 AUC로 고르고 전체 AUC는 참고(예전 기록은 전체 AUC 하나)."""
    out = []
    newer = "auc_all" in sel
    for c in CANDIDATES:
        if c not in SHORT:
            continue
        a = sel["auc"].get(c)
        row = {"후보": SHORT[c]}
        if newer:
            b = sel["auc_all"].get(c)
            row["확인 구간 숨은 문제만 AUC(고르는 기준)"] = "—" if a is None else f"{a:.3f}"
            row["확인 구간 전체 AUC(참고)"] = "—" if b is None else f"{b:.3f}"
        else:
            row["학습 기간 안 확인 구간 AUC"] = "—" if a is None else f"{a:.3f}"
        row[""] = ("고름" if sel.get("ok") and sel["chosen"] == c else (sel["excluded"].get(c) or "")
                   or ("참고(학습 조건 미달이라 고르지 않음)" if sel.get("reference_only") and a is not None else ""))
        out.append(row)
    if not newer and TREND in sel.get("auc", {}):      # 7부 앞 기록: 후보가 '매출 추세만'이었음
        a = sel["auc"][TREND]
        out.insert(1, {"후보": SHORT[TREND], "학습 기간 안 확인 구간 AUC": "—" if a is None else f"{a:.3f}",
                       "": "고름" if sel.get("ok") and sel["chosen"] == TREND else ""})
        out = [r for r in out if r["후보"] != SHORT[TREND_ADJ]]
    return out


def _md_table(rows: list[dict[str, str]]) -> list[str]:
    if not rows:
        return []
    cols = list(rows[0])
    return (["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
            + ["| " + " | ".join(str(x[k]) for k in cols) + " |" for x in rows])


def report_md(r: dict[str, Any], *, title: str = "실데이터 백테스트") -> str:
    c, p = r["criteria"], r["population"]
    lines = [f"# {title}", "", "## 돌리기 전에 정한 기준", "",
             f"- 기준일 {c['cutoff']}, 평가 기간 {c['eval_months']}개월({', '.join(p['eval_months'][:1])} ~ "
             f"{p['eval_months'][-1] if p['eval_months'] else '-'}), 하락 기준 {c['drop'] * 100:.0f}%, 학습 기간 주문 "
             f"{c['min_orders']}건 이상, 상위 k = {c['k']}, 부트스트랩 {c['bootstrap']}번(씨앗 {c['seed']})",
             f"- 정답: {c['label']}"] + ([f"- 주의: {c['revised_after_eval']}"] if c.get("revised_after_eval") else []) + [
             "", "## 대상", "",
             f"- 거래처 {p['accounts']}곳 중 주문 기준을 넘은 {p['eligible']}곳, 그중 기준일 앞 {c['eval_months']}개월 매출이 "
             f"있는 {p['n']}곳(이미 멈춘 {p['stopped_before']}곳 뺌). 정답(하락) {p['positives']}곳"
             + (f". 자료 부족(매출 3개월 변화 없음) {p['short_history']}곳({p['short_history'] / max(1, p['n']) * 100:.0f}%)"
                if p.get("short_history") is not None else ""), ""]
    sel = r.get("selection")
    if sel:
        lines += ["## 학습 기간 안에서 고른 후보", "", f"- {sel['reason']}",
                  f"- 새 위험 점수는 한 구간 앞({sel['fit']['features_at']} 앞 신호, {sel['fit']['labels']} 하락, "
                  f"{sel['fit']['n']}곳 중 {sel['fit']['positives']}곳)으로 맞춘 가중치로 확인 구간을 맞힘. 평가 기간 자료는 쓰지 않음"]
        ck = sel["check"]
        if "hidden_n" in ck:
            lines.append(f"- 확인 구간 대상: {ck['features_at']} 앞 주문 {ck.get('min_orders', 0)}건 이상(평가와 같은 조건) {ck['n']}곳, "
                         f"그중 숨은 문제 {ck['hidden_n']}곳(하락 {ck['hidden_positives']}곳). 자료 부족 {ck['short_history']}곳"
                         f"({ck['short_share'] * 100:.0f}%)")
        lines.append("")
        lines += _md_table(selection_rows(sel)) + [""]

    def block(head: str, res: dict[str, Any] | None) -> None:
        if not res:
            return
        lines.extend([f"### {head}", ""] + _md_table(table_rows(res)) + [""])
        if res.get("diffs"):
            lines.extend(["짝지은 부트스트랩 차이(같은 표본으로 셈, 95% 신뢰구간)", ""] + _md_table(diff_rows(res)) + [""])

    lines += ["## 결과", ""]
    block("전체 대상", r["result"])
    block(f"숨은 문제만(기준일에 매출 3개월 변화가 하락 기준보다 나쁘지 않던 {r.get('hidden_n', 0)}곳)", r.get("hidden"))
    for s in r.get("sensitivity") or []:
        lines += [f"## 사후 민감도: 하락 기준 {s['drop'] * 100:.0f}% (본 결과의 기준이 아님)", "",
                  f"- 결과를 본 뒤 정답 비율을 보려고 따로 돌림. 같은 기준일과 대상, 하락 기준만 바꿈. 정답 {s['positives']}/{s['n']}곳",
                  f"- 학습 기간 안에서 고른 후보(같은 하락 기준으로): {s['selection']['reason']}", ""]
        block("전체 대상(사후 민감도)", s["result"])
        block(f"숨은 문제만(사후 민감도, {s.get('hidden_n', 0)}곳)", s.get("hidden"))
    m = r["risk_model"]
    lines += ["## 새 위험 점수(로지스틱)", "", f"- {m['reason']}. 신호를 만든 시점 {m['fit_cut']}, 정답 기간 {m['label_window']}"]
    if m["weights"]:
        lines.append("- 가중치(표준화한 신호 기준, 양수면 위험을 올림): " + ", ".join(
            f"{k} {v:+.2f}" for k, v in sorted(m["weights"].items(), key=lambda kv: -abs(kv[1]))))
    lines += [""] + [f"- {n}" for n in r["notes"]] + [f"- 걸린 시간 {r['seconds']}초"]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- 파이프라인에서 (사각지대 단계)


def pipeline_risk(train: dict[str, list[dict]], rows: list[Any], rules: Any, *, eval_months: int, drop: float, l2: float,
                  min_accounts: int, min_positives: int, mode: str = "자동", min_orders: int = 0) -> dict[str, Any]:
    """학습 기간 표(train:*)로 후보를 고르고 새 위험 점수를 맞춘다. 기준 시점 T는 학습 자료 마지막 달의 다음 달 1일.
    mode(설정 '새 위험 점수 쓰기'): '0'이면 늘 규칙 점수, '1'이면 학습 조건이 될 때 새 위험 점수, '자동'이면 학습 조건이 될 때
    학습 기간 안 비교로 고른 후보. 새 위험 점수를 학습했으면 거래처마다 확률과 기여도를 rows[i].risk에 붙인다(참고).
    순위를 바꾸는 후보가 아니면 rows의 점수와 단계를 건드리지 않는다(시연 데이터와 고정본은 학습 조건이 안 돼 그대로)."""
    from axagent.analysis import blindspot as bs
    from axagent.refdata import FALLBACK_TYPE

    mode = {True: "1", False: "0"}.get(mode, mode) if isinstance(mode, bool) else str(mode)
    sales = rk.sales_data(train.get("orders") or [], train.get("devices") or [], train.get("device_links") or [])
    codes = [r.code for r in rows]
    if not sales.last_month or not codes:
        return {"kind": rk.RULE_KIND, "reason": "매출 자료가 없어 규칙 점수를 씀", "model": None, "used_for_rank": False,
                "mode": mode, "rank_by": RULE, "selection": None}
    nxt = rk.shift(sales.last_month, 1)
    T = date(int(nxt[:4]), int(nxt[5:7]), 1)
    types = {r.code: r.customer_type for r in rows}
    for c in codes:
        types.setdefault(c, FALLBACK_TYPE)
    F = _Feats(train, sales, codes, rules)
    sel, model = select_candidate(F, codes, types, T, eval_months=eval_months, drop=drop, l2=l2,
                                  min_accounts=min_accounts, min_positives=min_positives, min_orders=min_orders)
    rank_by = RULE
    if mode == "1" and model.used:
        rank_by = NEW
    elif mode == "자동" and sel["ok"]:
        rank_by = sel["chosen"]
    if rank_by == NEW and not model.used:
        rank_by = RULE
    info = {"model": model.to_json(), "used_for_rank": rank_by != RULE, "kind": rk.RULE_KIND, "reason": model.reason,
            "setting_on": mode != "0", "mode": mode, "rank_by": rank_by, "selection": sel}
    info["reason"] = _pipeline_reason(mode, sel, model, rank_by)
    if not model.used and rank_by == RULE:
        return info
    feats_T = {}
    survey = rk.survey_features(train.get("responses") or [], codes, T)
    for r in rows:
        f = rk.sales_features(sales, r.code, T)
        f.update(survey.get(r.code) or {})
        f.update(r.signals or {})
        feats_T[r.code] = f
    adj_T, miss_T = rk.market_adjust(sales, feats_T, codes, types, T)
    short = set(rk.short_history(miss_T))
    info["short_history"] = len(short)
    if model.used:
        for r in rows:
            p, ct = model.score(adj_T[r.code])
            r.risk = {"prob": round(p, 4), "contrib": {k: round(v, 3) for k, v in sorted(ct.items(), key=lambda kv: -abs(kv[1]))},
                      "used_for_rank": rank_by == NEW, "rank_by": rank_by}
    if rank_by == RULE:
        return info
    sc = candidate_scores(codes, adj_T, {r.code: r.score for r in rows}, model)
    vals = sc[rank_by] if rank_by == NEW else rank_pct(sc[rank_by])
    for r, v, tr in zip(rows, vals, sc[TREND_ADJ]):
        if r.risk is None:
            r.risk = {"rank_by": rank_by, "used_for_rank": True}
        r.risk.update(used_for_rank=True, rank_by=rank_by, rank_score=round(float(v), 4),
                      parts={"규칙 점수": round(float(r.score), 4), "매출 3개월 변화(시장 흐름 뺌)": round(float(-tr), 4),
                             rk.SHORT_HISTORY: r.code in short})
        r.score = round(float(v), 4)
    import bisect
    from collections import defaultdict

    by_group: dict[str, list[float]] = defaultdict(list)          # 12부: 묶음마다 점수를 한 번 정렬(전에는 행마다 전체를 훑음)
    for x in rows:
        by_group[x.group].append(x.score)
    for v in by_group.values():
        v.sort()
    for r in rows:
        members = by_group[r.group]
        r.top_share = (len(members) - bisect.bisect_left(members, r.score)) / len(members) if r.score > 0 else None
        st = bs.BlindSpotStage.NORMAL
        if r.top_share is not None:
            st = (bs.BlindSpotStage.CUT if r.top_share <= rules.cut_top else bs.BlindSpotStage.BLIND
                  if r.top_share <= rules.blind_top else bs.BlindSpotStage.WATCH if r.top_share <= rules.watch_top else st)
        if r.consecutive_missing >= rules.cut_consecutive:
            st = bs.BlindSpotStage.CUT
        r.stage = st
    rows.sort(key=bs.rank_key)
    info["kind"] = rk.MODEL_KIND if rank_by == NEW else SHORT[rank_by]
    return info


def _pipeline_reason(mode: str, sel: dict[str, Any], model: rk.RiskModel, rank_by: str) -> str:
    if mode == "0":
        return ("설정('새 위험 점수 쓰기' 0)에 따라 순위는 지금 규칙 점수로 매김"
                + (". 새 위험 점수는 참고로 계산함" if model.used else f". {model.reason}"))
    if mode == "1":
        return model.reason if not model.used else "설정('새 위험 점수 쓰기' 1)에 따라 새 위험 점수로 순위를 매김. " + model.reason
    if not sel["ok"]:
        return f"설정 자동: {sel['reason']}"
    return f"설정 자동: {sel['reason']}" + ("" if rank_by != RULE else ". 순위는 그대로 지금 규칙 점수")
