"""액션플랜 연결 (11/23 24부). 섹터·업종·상황에 맞춘 후보 거르기, 실행 권장 시기, 업종 흐름 뺀 변화.

- 액션 표의 대상 섹터·대상 세부 업종·대상 사용 상황·대상 구매 단계 칸이 비어 있으면 모두에 적용한다(예전 결과 그대로).
  칸이 차 있는 액션은 그 값에 맞는 대상에만 쓴다. 섹터 정보가 없는 대상에는 쓰지 않는다(섹터를 켜지 않은 실행은 후보가 같다).
- 실행 권장 시기: 업종 지수의 달별 계절 수준이 가장 높은 달(성수기) 한 달 전을 기한으로 제안하고 이유를 한 줄로 남긴다.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from axagent.sectors import norm

TARGET_FIELDS = ("target_sectors", "target_industries", "target_occasions", "target_stages")


def targeted(action: Any) -> bool:
    return any(getattr(action, f, None) for f in TARGET_FIELDS)


def fits(action: Any, ctx: dict[str, Any] | None) -> bool:
    """액션의 대상 칸이 이 대상(섹터 문맥)에 맞는가. 대상 칸이 비면 늘 맞음, 문맥이 없으면 대상 칸이 찬 액션은 맞지 않음."""
    if not targeted(action):
        return True
    if not ctx:
        return False
    for f, key in (("target_sectors", "sector"), ("target_industries", "industry"), ("target_occasions", "occasion"),
                   ("target_stages", "stage")):
        want = [norm(x) for x in getattr(action, f, None) or []]
        if want and norm(ctx.get(key)) not in want:
            return False
    return True


def seasonal_levels(index: dict[str, float]) -> dict[int, float]:
    """달(1~12)별 계절 수준. 꾸준히 오르거나 내리는 흐름(로그 직선)을 먼저 빼고, 남은 비율을 같은 달끼리 평균한 뒤 평균이 1이
    되게 맞춘다. 흐름을 빼지 않으면 성장 업종은 늘 연말이, 하락 업종은 늘 연초가 성수기로 보인다."""
    import math

    ms = sorted(m for m, v in index.items() if v and v > 0)
    if len(ms) < 2:
        return {}
    xs = list(range(len(ms)))
    ys = [math.log(index[m]) for m in ms]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx if sxx else 0.0
    ratios: dict[int, list[float]] = defaultdict(list)
    for x, m, y in zip(xs, ms, ys):
        ratios[int(m[5:7])].append(math.exp(y - (my + b * (x - mx))))
    lv = {mm: sum(r) / len(r) for mm, r in ratios.items()}
    avg = sum(lv.values()) / len(lv)
    return {mm: v / avg for mm, v in lv.items()}


def timing(index: dict[str, float], today: str, *, industry: str, min_months: int = 24) -> dict[str, Any] | None:
    """업종 성수기 한 달 전까지를 실행 권장 기한으로(데이터). 자료가 min_months(기본 2년)보다 짧거나 성수기가 뚜렷하지 않으면
    (1.1배 미만) 없음. 없을 때는 계절 달력 가정을 쓴다(season.timing_from_calendar)."""
    if len(index) < min_months:
        return None
    lv = seasonal_levels(index)
    if not lv:
        return None
    peak = max(lv, key=lambda mm: (lv[mm], -mm))
    if lv[peak] < 1.1:
        return None
    y, m = int(today[:4]), int(today[5:7])
    py = y if peak > m else y + 1                   # 다음에 오는 성수기
    dm = peak - 1 or 12
    dy = py if peak > 1 else py - 1
    due = f"{dy:04d}-{dm:02d}-28"
    top2 = sorted(lv, key=lambda mm: -lv[mm])[:2]
    years = round(len(index) / 12, 1)
    return {"due": due, "peak_month": peak, "level": round(lv[peak], 2), "basis": "데이터", "years": years,
            "reason": f"{years:g}년 자료로 정함. {industry} 업종 지수가 {'·'.join(f'{x}월' for x in sorted(top2))}에 가장 높아(평균의 {lv[peak]:.1f}배) "
                      f"{peak}월 성수기 한 달 전까지 실행"}


def adjusted(account_change: float | None, flow_change: float | None, drop: float) -> tuple[float | None, str]:
    """업종 흐름 뺀 변화와 문제 구분. 업종이 함께 떨어지면 '시장 문제', 그 거래처만 떨어지면 '거래처 문제'."""
    if account_change is None or flow_change is None:
        return None, ""
    adj = account_change - flow_change
    if account_change <= -drop and flow_change <= -drop and adj > -drop:
        return adj, "시장 문제"
    if adj <= -drop:
        return adj, "거래처 문제"
    return adj, ""


def adj_signal(adj: float | None, full: float) -> float:
    """숨은 문제 신호 값(0~1): 업종 흐름 뺀 하락이 full이면 1."""
    if adj is None or adj >= 0 or full <= 0:
        return 0.0
    return round(min(1.0, -adj / full), 4)


def unit_sector_rows(units: list[Any], assign: dict[str, dict[str, Any]], sector_of_type: dict[str, str]) -> list[dict[str, Any]]:
    """승인 ② 단위를 섹터·세부 업종으로 나눈 줄(실행 한도는 회사 전체 하나, 여기서는 섹터별 사용량만)."""
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for u in units:
        for it in getattr(u, "items", []) or []:
            a = assign.get(it.target) or {}
            sec = a.get("sector") or sector_of_type.get(it.customer_type or "", "") or "섹터 없음"
            ind = a.get("industry") or ("세그먼트" if it.kind == "세그먼트" else "분류 없음")
            r = rows.setdefault((sec, ind), {"섹터": sec, "세부 업종": ind, "단위": set(), "대상": 0, "영업 방문": 0,
                                             "발송": 0, "비용(원)": 0.0})
            r["단위"].add(u.unit_id)
            r["대상"] += 1
            r["영업 방문"] += int(getattr(it, "visits", 0) or 0)
            r["발송"] += int(getattr(it, "sends", 0) or 0)
            r["비용(원)"] += float(getattr(it, "cost", 0.0) or 0.0)
    out = []
    for (sec, ind), r in sorted(rows.items()):
        out.append({**r, "단위": len(r["단위"]), "비용(원)": round(r["비용(원)"])})
    return out


def personal_groups(units: list[Any], causes: dict[str, list[str]], occasion: dict[str, str], stage: dict[str, str],
                    occasion_name: dict[str, str], actions: list[Any], min_n: int) -> list[dict[str, Any]]:
    """개인 고객 발송 받는 사람을 원인 × 사용 상황 × 구매 단계로 나누고, 작은 묶음은 합친다(people.merge_groups).
    묶음의 상황에 맞춘 액션(대상 사용 상황 칸)이 있고 원인이 맞으면 그 액션을 권하고, 없으면 단위의 액션."""
    from axagent.sectors.people import merge_groups

    out = []
    for u in units:
        if getattr(u, "list_key", "") != "B2C" or not getattr(u, "recipients", None):
            continue
        unit_causes = {c for a in actions if a.action_id == u.action_id for c in a.cause_codes}
        groups: dict[tuple[str, str, str], list[str]] = defaultdict(list)
        ctl = set(u.control or [])
        for p in u.recipients:
            if p in ctl:
                continue
            pc = [c for c in causes.get(p, []) if c in unit_causes] or sorted(unit_causes)[:1] or [""]
            occ = occasion_name.get(occasion.get(p, ""), "")
            groups[(pc[0], occ, stage.get(p, ""))].append(p)
        for g in merge_groups(groups, min_n):
            rec = next((a for a in actions if a.target_occasions and g["occasion"]
                        and norm(g["occasion"]) in {norm(x) for x in a.target_occasions} and g["cause"] in a.cause_codes), None)
            out.append({"단위": u.unit_id, "원인": g["cause"], "사용 상황": g["occasion"] or "-", "구매 단계": g["stage"] or "-",
                        "사람": len(g["people"]), "묶음 기준": g["level"] + (" (최소 인원 미만)" if g.get("small") else ""),
                        "권하는 액션": f"{rec.action_id} {rec.name}" if rec else f"{u.action_id} {u.action_name}",
                        "people": g["people"]})
    return out
