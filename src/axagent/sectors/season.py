"""계절 달력 (11/23 25부 C). 업종별 월 계절 지수와 '미리 챙길 곳'.

- 업종 월 계절 지수: 업종 지수가 2년(설정값 '실행 시기 데이터 최소 개월') 이상이면 데이터(로그 직선 흐름을 뺀 뒤 달별 평균,
  plan.seasonal_levels). 모자라면 그 섹터 지수가 2년 이상일 때 섹터 계절, 그것도 없으면 행사 달력 가정(season_calendar.csv).
  칸마다 근거(데이터, 섹터, 가정)를 남긴다.
- 성수기: 평소의 1.1배 이상인 달. 앞으로 8주(설정 가능) 안에 성수기가 오는 업종에서 공급 관련 원인(C07, C10)이 있거나
  작년 대비 하락 중인 거래처를 '미리 챙길 곳'으로.
- 행사 달력은 가정이다(출처 칸 '가정, 본선 데이터로 교체').
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from axagent.sectors import DEFAULT_ASSETS_DIR, _read, _split, norm
from axagent.sectors import plan as pl

CALENDAR_FILE = "season_calendar.csv"
PEAK = 1.1
SUPPLY_CAUSES = ("C07", "C10")
DATA, SECTOR, ASSUMED = "데이터", "섹터", "가정"


def load_calendar(assets_dir: Path | str | None = None) -> list[dict[str, Any]]:
    import os

    d = Path(assets_dir or os.getenv("AX_ASSETS_DIR") or DEFAULT_ASSETS_DIR)
    out = []
    for r in _read(d / CALENDAR_FILE):
        try:
            a, b, k = int(r["시작 월"]), int(r["끝 월"]), float(r.get("세기") or 1.2)
        except (KeyError, ValueError):
            continue
        months = list(range(a, b + 1)) if a <= b else list(range(a, 13)) + list(range(1, b + 1))
        out.append({"name": r.get("행사", ""), "months": months, "industries": _split(r.get("관련 업종", "")), "strength": k,
                    "source": r.get("출처", "")})
    return out


def assumed_levels(industry: str, sector: str, cal: list[dict[str, Any]]) -> dict[int, float]:
    """행사 달력 가정: 관련 업종(또는 섹터)에 걸린 달은 세기를 곱하고 평균이 1이 되게 맞춘다."""
    lv = {m: 1.0 for m in range(1, 13)}
    keys = {norm(industry), norm(sector)}
    for e in cal:
        if keys & {norm(x) for x in e["industries"]}:
            for m in e["months"]:
                lv[m] = max(lv[m], e["strength"])
    avg = sum(lv.values()) / 12
    return {m: v / avg for m, v in lv.items()}


def levels_for(industry: str, idx: dict[str, Any], cal: list[dict[str, Any]], *, min_months: int = 24) -> dict[str, Any]:
    """업종 월 계절 지수 {levels: {1..12: 배수}, basis, years}."""
    info = (idx.get("industries") or {}).get(industry) or {}
    sector = info.get("sector", "")
    ind_index = info.get("index") or {}
    if len(ind_index) >= min_months and not info.get("small"):
        return {"levels": pl.seasonal_levels(ind_index), "basis": DATA, "years": round(len(ind_index) / 12, 1)}
    sec_index = ((idx.get("sectors") or {}).get(sector) or {}).get("index") or {}
    if len(sec_index) >= min_months:
        return {"levels": pl.seasonal_levels(sec_index), "basis": SECTOR, "years": round(len(sec_index) / 12, 1)}
    return {"levels": assumed_levels(industry, sector, cal), "basis": ASSUMED, "years": 0}


def upcoming_months(today: str, weeks: int = 8) -> list[int]:
    """오늘부터 weeks주 안에 걸치는 달(이번 달 포함)."""
    d0 = dt.date.fromisoformat(today[:10] if len(today) >= 10 else today[:7] + "-01")
    out = []
    for k in range(0, weeks * 7 + 1, 7):
        m = (d0 + dt.timedelta(days=k)).month
        if m not in out:
            out.append(m)
    return out


def events_by_month(cal: list[dict[str, Any]]) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {m: [] for m in range(1, 13)}
    for e in cal:
        for m in e["months"]:
            out[m].append(e["name"])
    return out


def timing_from_levels(lv: dict[int, float], today: str, *, industry: str, basis: str, years: float) -> dict[str, Any] | None:
    """성수기 한 달 전까지를 권장 기한으로(plan.timing과 같은 규칙, 근거 표시)."""
    if not lv:
        return None
    peak = max(lv, key=lambda mm: (lv[mm], -mm))
    if lv[peak] < PEAK:
        return None
    y, m = int(today[:4]), int(today[5:7])
    py = y if peak > m else y + 1
    dm = peak - 1 or 12
    dy = py if peak > 1 else py - 1
    src = f"{years:g}년 자료로 정함" if basis == DATA else (f"섹터 지수 {years:g}년 자료로 정함" if basis == SECTOR
                                                    else "가정(계절 달력, 업종 자료가 2년 미만)")
    return {"due": f"{dy:04d}-{dm:02d}-28", "peak_month": peak, "level": round(lv[peak], 2), "basis": basis, "years": years,
            "reason": f"{src}. {industry} 성수기 {peak}월(평소의 {lv[peak]:.1f}배) 한 달 전까지 실행"}


def watch_list(m: dict[str, Any], store: Any, run_id: str, today: str, cal: list[dict[str, Any]], *, weeks: int = 8,
               min_months: int = 24, th: Any = None) -> list[dict[str, Any]]:
    """미리 챙길 곳(29부 기준, 30부에 지도 빨간색 더함). 앞으로 weeks주 안에 성수기가 오는 업종의 거래처 중 지도에서 빨간 곳(업종 흐름 뺀
    변화가 평소 흔들림 범위 밖 하락, m의 판정 그대로), 공급 관련 원인(C07, C10)이 있는 곳, 작년 대비 변화(업종 흐름을 빼지 않은 원래 값,
    최근 3개월)가 평소 흔들림 범위 밖으로 떨어진 곳. 범위는 지도와 같은 함수(measure.usual_swing,
    judge, is_small). 정렬은 성수기에 걸린 돈(작년 같은 성수기 달 매출 × 하락폭) 큰 순, 금액이 없는 기기 업종은 출력 매수로 같은
    계산을 해서 금액 있는 곳 뒤에. 이미 거래가 멈춘 곳(-100%)은 stopped로 표시(화면에서 따로 한 줄)."""
    from axagent.sectors import SK
    from axagent.sectors import measure as ms

    soon = upcoming_months(today, weeks)
    y0, m0 = int(today[:4]), int(today[5:7])
    causes: dict[str, set] = {}
    for x in store.get(run_id, "cause_codes") or []:
        if x.get("customer_code"):
            causes.setdefault(str(x["customer_code"]), set()).update(h.get("code") for h in x.get("codes") or [])
    vals = store.get(run_id, "sector_values") or {}
    months = m["months"]
    unit = {i["name"]: i["unit"] for i in m["industries"]}
    k = SK.get(th, SK.SWING_K)
    peaks = {}
    for i in m["industries"]:
        lv = levels_for(i["name"], m["idx"], cal, min_months=min_months)
        hit = [mm for mm in soon if lv["levels"].get(mm, 0) >= PEAK]
        if hit:
            peaks[i["name"]] = (hit[0], lv)
    out = []
    for a in m["accounts"]:
        if a["industry"] not in peaks:
            continue
        v = vals.get(a["code"]) or {}
        mm, lv = peaks[a["industry"]]
        prints = unit.get(a["industry"]) == "매수"
        sup = sorted(c for c in causes.get(a["code"], set()) if c in SUPPLY_CAUSES)
        raw = ms.change(v, months, 3, ms.YOY)
        swing, _ = ms.usual_swing(v, None, months, 3)
        small = ms.is_small(v, months, unit_price=1.0 if not prints else 0.0, min_months=int(SK.get(th, SK.SMALL_MONTHS)),
                            min_revenue=0.0 if prints else SK.get(th, SK.SMALL_REVENUE))
        verdict = ms.judge(raw, swing, k=k, small=small)
        out_of_range = verdict["state"] == "벗어난 하락"
        red = a.get("state") == "벗어난 하락"               # 30부: 지도에서 빨간 거래처(평소 흔들림 대비 업종 흐름 뺀 하락)
        if not sup and not out_of_range and not red:
            continue
        py = y0 if mm >= m0 else y0 + 1
        last_year = f"{py - 1:04d}-{mm:02d}"
        base = v.get(last_year, 0.0)
        drop = max(0.0, -(raw or 0.0))
        why = ((["지도 빨간색"] if red else []) + ([f"공급 원인 {', '.join(sup)}"] if sup else [])
               + ([f"평소 범위 밖(작년 대비 {raw * 100:+.0f}%)"] if out_of_range else []))
        out.append({"code": a["code"], "name": a["name"], "industry": a["industry"], "peak_month": mm,
                    "level": round(lv["levels"][mm], 2), "basis": lv["basis"], "why": " · ".join(why), "yoy": raw,
                    "stake": base * drop, "stake_unit": "매" if prints else "원", "last_year_month": last_year,
                    "stopped": raw is not None and raw <= -0.999})
    return sorted(out, key=lambda r: (r["stopped"], r["stake_unit"] == "매", -r["stake"]))


def watch_count_old(m: dict[str, Any], store: Any, run_id: str, today: str, cal: list[dict[str, Any]], *, weeks: int = 8,
                    min_months: int = 24) -> int:
    """25부 C의 예전 기준(공급 원인이거나 작년 대비 하락이면 모두) 대상 수. 바뀐 대상 수를 보고하려고만 남김."""
    from axagent.sectors import measure as ms

    soon = upcoming_months(today, weeks)
    causes: dict[str, set] = {}
    for x in store.get(run_id, "cause_codes") or []:
        if x.get("customer_code"):
            causes.setdefault(str(x["customer_code"]), set()).update(h.get("code") for h in x.get("codes") or [])
    vals = store.get(run_id, "sector_values") or {}
    peaks = {i["name"] for i in m["industries"]
             if any(levels_for(i["name"], m["idx"], cal, min_months=min_months)["levels"].get(mm, 0) >= PEAK for mm in soon)}
    n = 0
    for a in m["accounts"]:
        if a["industry"] in peaks:
            yoy = ms.change(vals.get(a["code"]), m["months"], 3, ms.YOY)
            if causes.get(a["code"], set()) & set(SUPPLY_CAUSES) or (yoy is not None and yoy < 0):
                n += 1
    return n


def brief_line(store: Any, run_id: str, code: str) -> str | None:
    """방문 브리핑의 '다가오는 성수기' 한 줄(섹터를 켠 실행에서 그 거래처 업종에 8주 안 성수기가 있을 때만)."""
    from axagent.refdata import load_refdata
    from axagent.sectors import SK

    run = store.get_run(run_id)
    idx = store.get(run_id, "sector_index") or {}
    a = (store.get(run_id, "sector_assign") or {}).get(code) or {}
    ind = a.get("industry")
    if not idx or not ind or a.get("personal") or ind not in (idx.get("industries") or {}):
        return None
    today = run["config"].get("today") or dt.date.today().isoformat()
    th = load_refdata(run["config"].get("assets_dir")).th
    lv = levels_for(ind, idx, load_calendar(run["config"].get("assets_dir")), min_months=int(SK.get(th, SK.TIMING_MONTHS)))
    hit = [mm for mm in upcoming_months(today) if lv["levels"].get(mm, 0) >= PEAK]
    if not hit:
        return None
    return f"다가오는 성수기: {ind} {hit[0]}월(평소의 {lv['levels'][hit[0]]:.1f}배, 근거 {lv['basis']})"
