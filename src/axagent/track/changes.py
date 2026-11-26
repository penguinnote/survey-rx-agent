"""달라진 점 (9부 4~6). 기준 실행과 새 실행의 산출물만 비교한다. 숫자는 모두 코드가 센다.

항목
- 새로 위험해진 거래처: 새 실행에서 위험(사각지대 단계가 '끊김'이나 '사각지대', 또는 매출 지표가 하락 기준 이상 하락)인데 기준 실행에서는 아님
- 위험이 줄어든 곳: 기준 실행에서 위험이었는데 새 실행에서는 아님
- 회복 중인 곳: (가) 기준 실행에서 하락 기준 이상 떨어졌던 곳이 매출 지표 변화가 '회복 중 개선 폭'(기본 10%p) 이상 좋아지고 지금은
  하락 기준보다 나쁘지 않음, 또는 (나, 11/22 18부) 새 자료 안에서 떨어졌다가 돌아온 곳: 새 실행 학습 기간의 마지막 두 달 중 앞 달이
  그 앞 석 달 평균보다 하락 기준 이상 낮고, 마지막 달은 하락 기준 안으로 돌아와 개선 폭 이상 오름(기준 실행에 하락 거래처가 없어도
  보인다. 실행 J처럼 모두 정상인 실행을 기준으로 다음 분기를 이어 붙이면 (가)는 늘 0이라서)
- 처방을 실행한 거래처의 반응: 기준 실행 액션플랜의 대상마다 기대(처방 기대 효과 중간값)와 실제(새 실행의 매출 지표 변화).
  세그먼트 처방(개인 고객 등, 18부)은 그 유형 고객의 학습 기간 마지막 석 달 주문 월평균을 기준 실행과 비교한 변화
- 새로 나타난 원인: 새 실행 원인 코딩에 있고 기준 실행에는 없던 원인 코드(글 수)
- 순위가 크게 바뀐 거래처(11/22 16부 결정 8, 거래처 수에 비례): 처방 대상 목록에 새로 들어오거나 빠진 거래처, 또는 위험 백분위
  (점수 순위 ÷ 거래처 수)가 '순위 크게 바뀜 기준'(기본 20%p) 이상 움직인 거래처. 처방 대상 목록은 이 단계(분석 뒤, 오케스트레이터 앞)에
  있는 처방 대상 후보: 심층 조사 점수 상위 후보와 확인된 문제 거래처(무작위 후보는 뺌). 8부까지는 5계단이라 거래처 수천 곳에서 너무 많이
  잡혔다(Olist 3,091건)
- 새로 위험해진 묶음, 줄어든 묶음(돌파구 조사 대상), 새 시장 사례(기준 실행에 없던 출처 주소)
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

RISKY_STAGES = ("끊김", "사각지대")


def _risky(rows: list[dict], drop: float) -> set[str]:
    return {r["code"] for r in rows if str(r.get("stage")) in RISKY_STAGES
            or (r.get("metric_change") is not None and r["metric_change"] <= -drop)}


def _segment_change(base: Any, new: Any, ctype: str) -> float | None:
    """세그먼트(고객 유형) 처방의 반응: 그 유형 고객의 학습 기간 마지막 석 달 주문 월평균, 기준 실행 대비 새 실행 변화율."""
    from axagent.analysis import risk as rk

    def avg(get: Any) -> float | None:
        codes = {str(c.get("customer_code")) for c in get("table:customers") or [] if c.get("customer_type") == ctype}
        s = rk.sales_data([o for o in get("train:orders") or [] if str(o.get("customer_code")) in codes])
        if not s.last_month:
            return None
        months = rk.months_range(rk.shift(s.last_month, -2), 3)
        return sum(s.value_in(c, months) for c in s.monthly) / 3

    a, b = avg(base), avg(new)
    return None if not a or b is None else round(b / a - 1, 4)


def _dip_and_back(new: Any, drop: float, gap: float) -> list[dict]:
    """새 자료 안에서 떨어졌다가 돌아온 곳(18부). 학습 기간 월별 매출(주문 금액, 없으면 기기 출력)로 센다."""
    from axagent.analysis import risk as rk

    s = rk.sales_data(new("train:orders") or [], new("train:devices") or [], new("table:device_links") or [])
    out = []
    for code, mon in sorted(s.monthly.items()):
        ms = sorted(mon)
        if len(ms) < 5:
            continue
        prev = [mon[m] for m in ms[-5:-2]]
        base = sum(prev) / len(prev)
        if base <= 0:
            continue
        dip, last = mon[ms[-2]] / base - 1, mon[ms[-1]] / base - 1
        if dip <= -drop and last > -drop and last - dip >= gap:
            out.append({"code": code, "before": round(dip, 3), "after": round(last, 3),
                        "basis": f"새 자료 안({ms[-2]} {dip * 100:+.0f}% → {ms[-1]} {last * 100:+.0f}%, 그 앞 석 달 평균 대비)"})
    return out


def _rank(rows: list[dict]) -> dict[str, int]:
    order = sorted(rows, key=lambda r: (-(r.get("score") or 0.0), r["code"]))
    return {r["code"]: i + 1 for i, r in enumerate(order)}


def _pct(rows: list[dict]) -> dict[str, float]:
    """위험 백분위(0이 가장 위험): 점수가 더 높은 거래처 수 ÷ 거래처 수 × 100. 거래처 수가 달라도 비교할 수 있고, 점수가 같은
    거래처는 같은 백분위다(순위로 하면 점수 0인 거래처 수천 곳이 코드 순서로 줄을 서서 백분위가 크게 움직인 것처럼 보였다)."""
    import bisect

    n = max(1, len(rows))
    scores = sorted(float(r.get("score") or 0.0) for r in rows)
    return {r["code"]: (n - bisect.bisect_right(scores, float(r.get("score") or 0.0))) / n * 100 for r in rows}


def rx_targets(get: Any) -> set[str]:
    """처방 대상 목록(분석 단계): 심층 조사 점수 상위 후보와 확인된 문제 거래처. 무작위 후보는 뺀다(기준선용이라)."""
    c = get("deep_candidates") or {}
    return set(c.get("top") or []) | set(c.get("excluded_known") or []) | set((c.get("known") or {}).keys())


def compute(base: Any, new: Any, *, drop: float, recover_gap: float = 0.10, rank_jump: float = 20.0) -> dict[str, Any]:
    """base(key), new(key)는 두 실행의 산출물 읽기."""
    b_rows, n_rows = base("blindspots") or [], new("blindspots") or []
    b_by, n_by = {r["code"]: r for r in b_rows}, {r["code"]: r for r in n_rows}
    br, nr = _risky(b_rows, drop), _risky(n_rows, drop)
    items: dict[str, list[dict]] = {k: [] for k in ("new_risky", "less_risky", "recovering", "rx_response", "new_causes",
                                                    "rank_moves", "new_groups", "gone_groups", "new_market_cases")}
    for c in sorted(nr - br):
        items["new_risky"].append({"code": c, "type": n_by[c].get("customer_type"), "stage": n_by[c].get("stage"),
                                   "change": n_by[c].get("metric_change")})
    for c in sorted(br - nr):
        if c in n_by:
            items["less_risky"].append({"code": c, "type": n_by[c].get("customer_type"), "stage": n_by[c].get("stage"),
                                        "change": n_by[c].get("metric_change")})
    for c in sorted(set(b_by) & set(n_by)):
        a, b = b_by[c].get("metric_change"), n_by[c].get("metric_change")
        if a is not None and b is not None and b - a >= recover_gap and b > -drop and a <= -drop:
            items["recovering"].append({"code": c, "before": a, "after": b, "basis": "기준 실행 대비"})
    seen = {x["code"] for x in items["recovering"]}
    for r in _dip_and_back(new, drop, recover_gap):
        if r["code"] in n_by and r["code"] not in seen and r["code"] not in nr:
            items["recovering"].append(r)
    expect = {}
    for p in base("prescriptions") or []:
        if not p.get("dropped") and p.get("target"):
            expect.setdefault(p["target"], []).append(((p.get("numbers") or {}).get("effect_mid") or 0.0, p.get("action_name")))
    seg_types = {str(c.get("customer_type") or "") for c in new("table:customers") or []}
    for r in (base("action_plan") or {}).get("rows") or []:
        t = r.get("대상")
        if t not in n_by and t in seg_types and t not in {x["code"] for x in items["rx_response"]}:
            ch = _segment_change(base, new, t)
            if ch is not None:
                e = expect.get(t) or []
                acts = sorted({x.get("액션") for x in (base("action_plan") or {}).get("rows") or [] if x.get("대상") == t})
                items["rx_response"].append({"code": t, "action": ", ".join(a for a in acts if a), "segment": True,
                                             "expected_won": round(sum(x[0] for x in e)), "actual_change": ch,
                                             "before_change": None})
            continue
        if t in n_by and t not in {x["code"] for x in items["rx_response"]}:
            e = expect.get(t) or []
            items["rx_response"].append({"code": t, "action": r.get("액션"), "expected_won": round(sum(x[0] for x in e)),
                                         "actual_change": n_by[t].get("metric_change"),
                                         "before_change": (b_by.get(t) or {}).get("metric_change")})
    bc = Counter(h["code"] for x in base("cause_codes") or [] for h in x.get("codes") or [] if h.get("code") != "C99")
    nc = Counter(h["code"] for x in new("cause_codes") or [] for h in x.get("codes") or [] if h.get("code") != "C99")
    for code, n in sorted(nc.items()):
        if code not in bc:
            items["new_causes"].append({"cause": code, "texts": n})
    b_rank, n_rank = _rank(b_rows), _rank(n_rows)
    b_pct, n_pct = _pct(b_rows), _pct(n_rows)
    bt, nt = rx_targets(base), rx_targets(new)
    for c in sorted(set(b_rank) & set(n_rank)):
        move = b_pct[c] - n_pct[c]                      # +면 더 위험해짐(백분위가 0 쪽으로)
        why = []
        if c in nt and c not in bt:
            why.append("처방 대상 목록에 새로 들어옴")
        elif c in bt and c not in nt:
            why.append("처방 대상 목록에서 빠짐")
        if abs(move) >= rank_jump:
            why.append(f"위험 백분위 {'+' if move > 0 else '-'}{abs(move):.0f}%p")
        if why:
            items["rank_moves"].append({"code": c, "before": b_rank[c], "after": n_rank[c], "up": b_rank[c] - n_rank[c],
                                        "before_pct": round(b_pct[c], 1), "after_pct": round(n_pct[c], 1),
                                        "why": " · ".join(why)})
    bg = {g["key"] for g in (base("breakthrough") or {}).get("groups") or [] if g.get("investigate")}
    ng = {g["key"] for g in (new("breakthrough") or {}).get("groups") or [] if g.get("investigate")}
    items["new_groups"] = [{"group": k} for k in sorted(ng - bg)]
    items["gone_groups"] = [{"group": k} for k in sorted(bg - ng)]
    bu = {s["url"] for m in ((base("breakthrough") or {}).get("market") or {}).values() for s in m.get("sources") or []}
    for gid, m in ((new("breakthrough") or {}).get("market") or {}).items():
        for s in m.get("sources") or []:
            if s["url"] not in bu:
                items["new_market_cases"].append({"group": gid, "source": s["id"], "url": s["url"], "title": s.get("title", "")})
    counts = {k: len(v) for k, v in items.items()}
    return {"items": items, "counts": counts, "total": sum(counts.values()), "drop": drop, "recover_gap": recover_gap,
            "rank_jump": rank_jump, "rank_rule": f"처방 대상 목록에 들고 남, 또는 위험 백분위 {rank_jump:.0f}%p 이상"}


LABELS = {"new_risky": "새로 위험해진 거래처", "less_risky": "위험이 줄어든 곳", "recovering": "회복 중인 곳",
          "rx_response": "처방을 실행한 거래처의 반응", "new_causes": "새로 나타난 원인", "rank_moves": "순위가 크게 바뀐 거래처",
          "new_groups": "새로 위험해진 묶음", "gone_groups": "위험이 줄어든 묶음", "new_market_cases": "새 시장 사례"}


def one_line(ch: dict) -> str:
    """홈 맨 위 '지난번과 달라진 점' 한 줄."""
    c = ch["counts"]
    parts = [f"{LABELS[k]} {c[k]}" for k in ("new_risky", "less_risky", "recovering", "new_causes", "new_groups") if c.get(k)]
    return " · ".join(parts) if parts else "크게 달라진 점 없음"


def fact_lines(ch: dict, names: dict[str, str] | None = None) -> list[str]:
    """AI 세 줄 요약에 넘기는 사실 목록(숫자 검사의 기준). 19부: 원인 이름, 거래처와 유형, 처방 반응을 함께 넣는다."""
    names = names or {}
    out = []
    for k, rows in ch["items"].items():
        if rows:
            out.append(f"{LABELS[k]} {len(rows)}건")
    for r in ch["items"]["new_risky"][:3]:
        out.append(f"새로 위험해진 거래처 {r['code']}({r.get('type') or ''}): 매출 지표 "
                   + ("—" if r.get("change") is None else f"{r['change'] * 100:+.0f}%"))
    for r in ch["items"]["recovering"][:3]:
        out.append(f"회복 중 {r['code']}: 매출 지표 {r['before'] * 100:+.0f}% → {r['after'] * 100:+.0f}%")
    for r in ch["items"]["rx_response"][:3]:
        if r.get("actual_change") is not None:
            out.append(f"처방 반응 {r['code']}({r.get('action') or ''}): "
                       + ("유형 주문 월평균 " if r.get("segment") else "매출 지표 ") + f"{r['actual_change'] * 100:+.0f}%")
    for r in ch["items"]["new_causes"][:3]:
        out.append(f"새 원인 {r['cause']}" + (f" {names[r['cause']]}" if names.get(r["cause"]) else "") + f": 글 {r['texts']}개")
    return out


def numbers_ok(text: str, facts: list[str]) -> tuple[bool, list[str]]:
    """요약 속 숫자가 모두 사실 목록에 있는가."""
    allowed = set(re.findall(r"\d+", "\n".join(facts)))
    bad = [n for n in re.findall(r"\d+", text or "") if n not in allowed]
    return not bad, bad
