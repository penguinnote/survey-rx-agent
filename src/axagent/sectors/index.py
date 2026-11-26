"""ETF식 지수 (11/23 24부). 코드만 계산한다(모델 없음).

- 업종 지수: 업종 거래처 월 값(주문 금액, 기기 업종은 출력 매수)의 합을 기준 달(첫 달) 100으로 둔다. 달마다 변화율은 앞 달에
  값이 있던 거래처로 계산해 이어 붙인다(체인 연결). 거래가 끊긴 거래처는 -100%, 새 거래처는 둘째 달부터(25부 A).
- 섹터 지수: 업종 월 변화율을 비중으로 가중해 합친 뒤 이어 붙인다. 비중은 분기마다 다시 정한다(리밸런싱): 그 분기 앞 분기의
  업종 매출 비중(첫 분기는 그 분기). 기기 업종은 비중을 정할 때만 매수 × 출력 단가(가정)로 금액을 만든다.
- 전체 지수: 섹터를 같은 방식으로 합친다.
- 기여도: 한 달 업종 기여 = 비중 × 업종 변화율(합 = 섹터 변화율). 여러 달은 달마다 기여에 그 달 앞 섹터 지수 수준(시작 = 1)을
  곱해 더한다. 그러면 기여 합이 기간의 섹터 변화율과 정확히 같다.
- 작은 업종: 거래처가 '업종 표본 최소 거래처'보다 적으면 표본 적음(점선), '업종 선 최소 거래처'보다 적으면 선을 그리지 않고
  섹터 계산에만 넣는다.
- 13개월 이상이면 작년 같은 달 대비.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any


def months_between(first: str, last: str) -> list[str]:
    y, m = int(first[:4]), int(first[5:7])
    out = []
    while f"{y:04d}-{m:02d}" <= last:
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def quarter(m: str) -> str:
    return f"{m[:4]}Q{(int(m[5:7]) - 1) // 3 + 1}"


def chain(values: dict[str, dict[str, float]], months: list[str]) -> dict[str, Any]:
    """거래처별 월 값 {거래처: {달: 값}} → 체인 연결 지수(25부 A). 그 달 변화율은 앞 달에 값(> 0)이 있던 거래처로 센다.
    앞 달까지 있다가 이번 달 0(또는 없음)이면 그 거래처는 -100%로 들어간다(거래 중단). 새 거래처는 두 달 자료가 생기는
    둘째 달부터 들어간다."""
    idx, rets, counts = {}, {}, {}
    level = 100.0
    for k, m in enumerate(months):
        if k == 0:
            idx[m] = level
            counts[m] = sum(1 for v in values.values() if v.get(m, 0) > 0)
            continue
        p = months[k - 1]
        base = [a for a, v in values.items() if v.get(p, 0) > 0]
        counts[m] = sum(1 for v in values.values() if v.get(m, 0) > 0)
        if base:
            prev, cur = sum(values[a][p] for a in base), sum(values[a].get(m, 0.0) or 0.0 for a in base)
            r = cur / prev - 1 if prev else 0.0
        else:
            r = None
        rets[m] = r
        level = level * (1 + (r or 0.0))
        idx[m] = level                     # 반올림하지 않음(기여 합 = 지수 변화가 부동소수 정밀도로 맞게)
    return {"index": idx, "returns": rets, "counts": counts}


def rebalance_weights(revenue: dict[str, dict[str, float]], months: list[str]) -> dict[str, dict[str, float]]:
    """분기마다 비중: 그 분기 앞 분기의 매출 비중(첫 분기는 그 분기). {달: {구성: 비중}}."""
    by_q: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for name, v in revenue.items():
        for m, x in v.items():
            by_q[quarter(m)][name] += x
    qs = sorted({quarter(m) for m in months})
    out = {}
    for m in months:
        q = quarter(m)
        i = qs.index(q)
        base = by_q[qs[i - 1]] if i > 0 and sum(by_q[qs[i - 1]].values()) > 0 else by_q[q]
        tot = sum(base.values())
        out[m] = {n: (x / tot if tot else 0.0) for n, x in base.items()}
    return out


def combine(children: dict[str, dict[str, float | None]], weights: dict[str, dict[str, float]],
            months: list[str]) -> dict[str, Any]:
    """구성(업종이나 섹터)의 월 변화율을 비중으로 합쳐 체인 연결. 그 달 변화율이 없는 구성은 빼고 비중을 다시 나눈다.
    기여(달마다): 비중 × 변화율."""
    idx, rets, contrib = {}, {}, {}
    level = 100.0
    for k, m in enumerate(months):
        if k == 0:
            idx[m] = level
            continue
        w = weights.get(m) or {}
        avail = {c: children[c].get(m) for c in children if children[c].get(m) is not None and w.get(c, 0) > 0}
        tot = sum(w[c] for c in avail)
        cm = {c: (w[c] / tot) * r for c, r in avail.items()} if tot else {}
        r = sum(cm.values()) if cm else None
        rets[m], contrib[m] = r, cm
        level = level * (1 + (r or 0.0))
        idx[m] = level                     # 반올림하지 않음(기여 합 = 지수 변화가 부동소수 정밀도로 맞게)
    return {"index": idx, "returns": rets, "contrib": contrib}


def period_contrib(combined: dict[str, Any], months: list[str]) -> dict[str, float]:
    """기간(months의 둘째 달부터 끝까지)의 구성별 기여. 합 = 기간 지수 변화율(정확히)."""
    out: dict[str, float] = defaultdict(float)
    lvl = 1.0
    for m in months[1:]:
        for c, x in (combined["contrib"].get(m) or {}).items():
            out[c] += x * lvl
        lvl *= 1 + (combined["returns"].get(m) or 0.0)
    return dict(out)


def change(index: dict[str, float], months: list[str]) -> float | None:
    if len(months) < 2 or months[0] not in index or months[-1] not in index or not index[months[0]]:
        return None
    return index[months[-1]] / index[months[0]] - 1


def yoy(index: dict[str, float]) -> dict[str, float]:
    ms = sorted(index)
    out = {}
    for m in ms:
        prev = f"{int(m[:4]) - 1:04d}-{m[5:7]}"
        if prev in index and index[prev]:
            out[m] = index[m] / index[prev] - 1
    return out


def build(*, values: dict[str, dict[str, float]], industry_of: dict[str, str], sector_of: dict[str, str],
          unit_of: dict[str, str], print_price: float, min_industry: int, min_line: int,
          market_weights: dict[str, float] | None = None) -> dict[str, Any]:
    """거래처 월 값과 소속으로 업종·섹터·전체 지수, 비중, 기여, 작은 업종 표시를 만든다.
    values: {거래처: {달: 값}}(기기 업종은 매수). industry_of: {거래처: 업종}. sector_of: {업종: 섹터}. unit_of: {업종: 원|매수}."""
    allm = sorted({m for v in values.values() for m in v})
    if not allm:
        return {"months": [], "industries": {}, "sectors": {}, "total": None}
    months = months_between(allm[0], allm[-1])
    members: dict[str, list[str]] = defaultdict(list)
    for a, ind in industry_of.items():
        if ind and a in values:
            members[ind].append(a)
    industries = {}
    revenue_ind: dict[str, dict[str, float]] = {}
    for ind, accts in sorted(members.items()):
        ch = chain({a: values[a] for a in accts}, months)
        k = 1.0 if unit_of.get(ind) != "매수" else print_price            # 비중용 금액(기기 업종은 매수 × 단가 가정)
        revenue_ind[ind] = {m: sum(values[a].get(m, 0.0) for a in accts) * k for m in months}
        n = len(accts)
        industries[ind] = {**ch, "sector": sector_of.get(ind, ""), "n": n, "unit": unit_of.get(ind, "원"),
                           "small": n < min_industry, "no_line": n < min_line, "yoy": yoy(ch["index"]),
                           "members": sorted(accts)}
    sectors = {}
    revenue_sec: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for sec in sorted({industries[i]["sector"] for i in industries}):
        inds = [i for i in industries if industries[i]["sector"] == sec]
        w = rebalance_weights({i: revenue_ind[i] for i in inds}, months)
        comb = combine({i: industries[i]["returns"] for i in inds}, w, months)
        for i in inds:
            for m, x in revenue_ind[i].items():
                revenue_sec[sec][m] += x
        sectors[sec] = {**comb, "weights": w, "industries": inds, "yoy": yoy(comb["index"]),
                        "rebalances": [m for k, m in enumerate(months) if k == 0 or quarter(m) != quarter(months[k - 1])]}
    wt = rebalance_weights({s: dict(v) for s, v in revenue_sec.items()}, months)
    total = combine({s: sectors[s]["returns"] for s in sectors}, wt, months)
    total.update(weights=wt, yoy=yoy(total["index"]))
    out = {"months": months, "industries": industries, "sectors": sectors, "total": total}
    if market_weights:                             # 외부 시장 크기 비중(파일이 있을 때만): 비교용 전체 지수
        mw = {s: market_weights.get(s, 0.0) for s in sectors}
        tot = sum(mw.values())
        if tot > 0:
            fixed = {m: {s: x / tot for s, x in mw.items()} for m in months}
            out["total_market"] = combine({s: sectors[s]["returns"] for s in sectors}, fixed, months)
    return out


def window(months: list[str], n: int) -> list[str]:
    """끝에서 n개월 기간(시작 달 포함 n+1개 달)."""
    return months[-(n + 1):] if len(months) > n else months


def account_change(v: dict[str, float], months: list[str], k: int = 3) -> float | None:
    """거래처 최근 k개월 합 ÷ 그 앞 k개월 합 − 1."""
    if len(months) < 2 * k:
        return None
    last, prev = months[-k:], months[-2 * k:-k]
    a, b = sum(v.get(m, 0.0) for m in last), sum(v.get(m, 0.0) for m in prev)
    return None if b <= 0 else a / b - 1


def index_change(index: dict[str, float], months: list[str], k: int = 3) -> float | None:
    """지수의 최근 k개월 평균 ÷ 그 앞 k개월 평균 − 1(거래처 변화와 같은 창)."""
    if len(months) < 2 * k:
        return None
    last, prev = months[-k:], months[-2 * k:-k]
    a = sum(index.get(m, 0.0) for m in last) / k
    b = sum(index.get(m, 0.0) for m in prev) / k
    return None if b <= 0 else a / b - 1
