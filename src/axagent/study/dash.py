"""루틴 화면과 ④ 주간 보고서를 합친 한 화면(대시보드)의 숫자 (C-추가21 2회차, 시안 report_mock).

화면(ui/study_dash.py)과 가로 한 장 PDF(pdf.dash_pdf)가 같은 숫자를 쓴다. 글은 줄이고 숫자와 그림 위주.
비교 문장 규칙: 우리 값의 Wilson 구간과 비교 값의 구간(그 표본 수로 계산)이 겹치면 '차이 없음', 안 겹칠 때만 높음·낮음.
"""

from __future__ import annotations

import time
from collections import Counter
from typing import Any

from axagent.study.stats import Rate

RED, BLUE, GRAY = "#B3261E", "#2457B8", "#3B3537"
STATES = ["미경험", "미보유", "보유·최근 사용", "보유·거의 안 씀"]
PURPOSES = ["선물용", "본인용", "계획 없음"]
MIN_BOX = 30


def wilson(num: int, den: int) -> tuple[float | None, float | None, float | None]:
    if not den:
        return None, None, None
    r = Rate(num, den).as_dict()
    return r["p"], r["lo"], r["hi"]


def compare_ref(p: float | None, lo: float | None, hi: float | None, ref: float | None, ref_n: int | None) -> str:
    """비교 문장 규칙(구간 겹침). ref는 비율(0~1)."""
    if p is None or ref is None or not ref_n:
        return ""
    _, rlo, rhi = wilson(round(ref * ref_n), ref_n)
    if lo is not None and rhi is not None and lo > rhi:
        return "높음"
    if hi is not None and rlo is not None and hi < rlo:
        return "낮음"
    return "차이 없음"


def _flags(a: dict, bd) -> dict[str, bool | None]:
    from axagent.study.aggregate import brands_of

    aware = "Q1" in a
    first = brands_of(a.get("Q1", ""), bd) if aware else set()
    other = brands_of(a.get("Q1B", ""), bd) if aware else set()
    q14 = a.get("Q14")
    return {"recall": ("인스탁스" in first) if aware else None, "recall_total": ("인스탁스" in first | other) if aware else None,
            "aided": ("인스탁스" in (a.get("Q4") or [])) if aware else None,
            "interest_top2": (a.get("QI") in ("조금 있음", "아주 많음")) if a.get("QI") else None,
            "gift": (str(q14) in ("4", "5")) if q14 not in (None, "") else None}


def _series(rows: list[dict], key: str, bd, days: list[str]) -> list[dict]:
    """일별 누적(값, 95% 구간, 그날 응답 수)."""
    out, num, den = [], 0, 0
    for d in days:
        day_rows = [r for r in rows if r.get("date") == d]
        for r in day_rows:
            f = _flags(r["answers"], bd)[key]
            if f is not None:
                den += 1
                num += int(bool(f))
        p, lo, hi = wilson(num, den)
        out.append({"date": d, "p": p, "lo": lo, "hi": hi, "num": num, "den": den, "n_day": len(day_rows)})
    return out


TILES = {
    "브랜딩": [("recall", "인스탁스 최초 상기", "first"), ("recall_total", "인스탁스 총상기", "total"), ("aided", "보조 인지", "aided"),
             ("interest_top2", "관심도 상위 두 칸", "top2"), ("gift", "연말 선물 고려", None), ("sales:객단가", "객단가 · 가상", None)],
    "영업": [("sales:매출", "매출 · 가상", None), ("sales:객단가", "객단가 · 가상", None), ("sales:구매 전환율", "구매 전환율 · 가상", None),
           ("sales:필름 재구매율", "필름 재구매율 · 가상", None), ("ch:자사몰", "최초 상기 · 자사몰", None), ("ch:행사장 태블릿", "최초 상기 · 행사장", None)],
    "MD": [("opt:P1:0", "원하는 구성 1위", None), ("opt:P1:1", "원하는 구성 2위", None), ("opt:P2:0", "금액 구간 1위", None),
           ("plan", "연말 계획 있음", None), ("gift", "연말 선물 고려", None), ("sales:객단가", "객단가 · 가상", None)],
}


def judge_text(b_num: int, b_den: int, p_num: int, p_den: int) -> tuple[str, str]:
    """기준선 대비 사후 판정 문구(구간 아래 끝으로 '최소', 위 끝으로 '최대')와 색."""
    from axagent.study.stats import diff_ci

    d = diff_ci(b_num, b_den, p_num, p_den)
    if not d:
        return "판단 불가", "gray"
    _, lo, hi = d
    if lo > 0:
        return f"최소 {lo * 100:+.1f}%p 상승", "red"
    if hi < 0:
        return f"최소 {abs(hi) * 100:.1f}%p 하락", "blue"
    return "판단 불가 · 효과 없음 아님", "gray"


def build(ss, sid: str, m: dict, role: str = "브랜딩", now: float | None = None, stage: str = "기준선") -> dict[str, Any]:
    from axagent.study import assets as A
    from axagent.study import demo as D
    from axagent.study.aggregate import BrandDict

    now = now or time.time()
    bd = BrandDict(A.brand_rows())
    cfg = ss.get(sid)["config"]
    resps = ss.responses(sid)
    base_rows = [r for r in resps if (r.get("stage") or "기준선") != "종료 후"]
    u_ids = set(m.get("u_ids") or [])
    U = [r for r in base_rows if r["resp_id"] in u_ids]
    days = sorted({r["date"] for r in U if r.get("date")})
    post_rows = [r for r in resps if (r.get("stage") or "") == "종료 후" and not r.get("exposed")
                 and r["answers"].get("Q3") not in (None, "14세 미만")]
    stage = stage if (stage == "사후" and post_rows) else "기준선"
    T = post_rows if stage == "사후" else U
    last_day = days[-1] if days else None
    ref = None                                     # 공개 시연판은 참고 조사 값이 없음(있으면 같은 모양의 사전과 표본 수)
    ref_n = None
    # 판매(가상)
    sales_t = None
    if cfg.get("sales_link"):
        from axagent.study import sales as SL

        sales_t = SL.kpi_table(SL.DEMO_MULT)
    tiles = []
    for key, name, refkey in TILES.get(role, TILES["브랜딩"]):
        t: dict[str, Any] = {"key": key, "name": name, "virtual": False, "spark": [], "chip": "", "chip_kind": "gray"}
        if key.startswith("sales:"):
            k = key.split(":", 1)[1]
            row = next((r for r in (sales_t or {}).get("rows", []) if r["kpi"] == k), None)
            t["virtual"] = True
            if row:
                t["value"] = row["campaign_before"]
                t["unit"] = "money" if k in ("매출", "객단가") else "pct"
                after = stage == "사후"
                t["chip"] = (f"가상 · 전후 {row['verdict']}" if after else "가상 · 캠페인 전 값") if role == "영업" else "가상 · 판매 자료 연결 시"
                t["chip_kind"] = {"상승": "red", "하락": "blue"}.get(row["verdict"], "gray") if (role == "영업" and after) else "gray"
                if not after:
                    t["value"] = row["campaign_before"]
                from axagent.study import sales as SL

                rs = [r for r in SL.simulate(SL.DEMO_MULT) if r["구분"] == "캠페인 접점" and r["기간"] == "캠페인 전"]
                t["spark"] = [r[k] for r in rs]
                t["spark_x"] = [rs[0]["주 시작"][5:].replace("-", "/"), rs[-1]["주 시작"][5:].replace("-", "/")] if rs else []
            else:
                t.update({"value": None, "unit": "money", "chip": "판매 자료 연결 꺼짐"})
        elif key.startswith("ch:"):
            ch = key.split(":", 1)[1]
            r = (m["by_channel"].get(ch) or {}).get("recall") or {}
            t.update({"value": r.get("p"), "unit": "pct", "chip": f"{r.get('num', 0)}/{r.get('den', 0)} · 노출 접점"})
            rows_ch = [x for x in base_rows if x.get("channel") == ch]
            t["spark"] = [s["p"] for s in _series(rows_ch, "recall", bd, days) if s["p"] is not None]
            t["spark_x"] = [days[0][5:].replace("-", "/"), days[-1][5:].replace("-", "/")] if days else []
        elif key.startswith("opt:"):
            _, qid, i = key.split(":")
            opts = m["branch"].get(qid) or []
            opts = sorted(opts, key=lambda x: -(x.get("p") or 0))
            o = opts[int(i)] if len(opts) > int(i) else None
            t.update({"value": o["p"] if o else None, "unit": "pct", "label": o["option"] if o else "", "chip": o["option"] if o else "응답 없음"})
        elif key == "plan":
            den = [r for r in U if r["answers"].get("Q10")]
            num = sum(1 for r in den if r["answers"]["Q10"] != ["계획 없음"])
            p, lo, hi = wilson(num, len(den))
            t.update({"value": p, "unit": "pct", "chip": f"{num}/{len(den)} · 비노출"})
        else:
            s = _series(U, key, bd, days)
            cur = s[-1] if s else {}
            t.update({"value": cur.get("p"), "unit": "pct", "num": cur.get("num"), "den": cur.get("den"),
                      "spark": [x["p"] for x in s if x["p"] is not None],
                      "spark_x": [days[0][5:].replace("-", "/"), days[-1][5:].replace("-", "/")] if days else []})
            if stage == "사후":                         # 사후 회차: 값은 사후 응답, 칩은 기준선 대비 전후 판정
                fl = [_flags(r["answers"], bd)[key] for r in T]
                fl = [x for x in fl if x is not None]
                pn, pd_ = sum(1 for x in fl if x), len(fl)
                t["value"] = pn / pd_ if pd_ else None
                word, kind = judge_text(cur.get("num") or 0, cur.get("den") or 0, pn, pd_)
                t["chip"] = f"캠페인 전 {(cur.get('p') or 0) * 100:.1f}% · {word.replace('기준선 대비 ', '')}"
                t["chip_kind"] = kind
                t["spark"] = (t["spark"] or []) + ([t["value"]] if t["value"] is not None else [])
                t["spark_x"] = [t["spark_x"][0], "캠페인 후"] if t.get("spark_x") else []
            elif refkey and ref and ref.get(refkey, {}).get("value") is not None:
                rv = ref[refkey]["value"] / 100
                word = compare_ref(cur.get("p"), cur.get("lo"), cur.get("hi"), rv, ref_n)
                t["chip"] = f"참고값 {ref[refkey]['value']:.1f}% · {word}"
                t["chip_kind"] = {"높음": "red", "낮음": "blue"}.get(word, "gray")
                t["ref"] = rv
            else:
                t["chip"] = "캠페인 전 회차"
        tiles.append(t)
    # 큰 차트: 대표 KPI 일별 누적, 95% 구간 띠, 참고값 점선(있을 때), 일별 비노출 응답 수
    trend = _series(U, "recall", bd, days)
    big = {"series": trend, "ref": (ref["first"]["value"] / 100) if ref and ref.get("first", {}).get("value") is not None else None,
           "ref_label": "참고값", "post": None, "campaign_start": cfg.get("campaign_start")}
    if big["ref"] is not None and trend:
        c = trend[-1]
        w22 = compare_ref(c["p"], c["lo"], c["hi"], big["ref"], ref_n)
        big["verdict"] = f"캠페인 전과 참고값 · {w22}" + (" · 조사 일관성 확인" if w22 == "차이 없음" else "")
    else:
        big["verdict"] = ""
    from axagent.study import kpi as K

    post = K.post_wave(ss, sid)
    if post:
        big["post"] = post
        c = trend[-1] if trend else {}
        big["post_word"], big["post_kind"] = judge_text(c.get("num") or 0, c.get("den") or 0, post["num"], post["den"])
    # 고객층 지도(12상자 트리맵): 크기 응답 수(비노출), 색 연말 선물 고려 전체 대비
    g_all = m["metrics"].get("gift") or {}
    overall = g_all.get("p")
    boxes = []
    for b in m["map"]["boxes"]:
        g = b.get("gift") or {}
        n = b.get("n_u") or 0
        color = GRAY
        if g.get("den", 0) >= MIN_BOX and overall is not None and g.get("lo") is not None:
            if g["lo"] > overall:
                color = RED
            elif g["hi"] < overall:
                color = BLUE
        rep = _box_quote(base_rows, u_ids, b["state"], b["purpose"])
        boxes.append({"state": b["state"], "purpose": b["purpose"], "n": n, "p": g.get("p"), "den": g.get("den", 0), "label_n": g.get("den", 0), "color": color,
                      "quote": rep})
    # 고객의 말: 연말 순간 상위 다섯(비율과 95% 구간), 대표 인용 둘(원문 그대로인지 코드 확인)
    asp = m["clusters"]["aspects"].get("순간") or {"rows": [], "n": 0}
    n_txt = asp.get("n") or 0
    top = sorted([r for r in asp["rows"] if r.get("n")], key=lambda r: -r["n"])[:5]
    by_id = {r["resp_id"]: r for r in resps}
    voices = []
    for r in top:
        p, lo, hi = wilson(r["n"], n_txt)
        voices.append({"cid": r["cid"], "name": r["name"], "n": r["n"], "p": p, "lo": lo, "hi": hi, "ids": r.get("ids", [])})
    quotes = []
    for v in voices[:2]:
        for rid in v["ids"]:
            t_ = (by_id.get(rid) or {}).get("answers", {}).get("Q11", "")
            if t_ and 8 <= len(t_) <= 40:
                quotes.append({"text": t_, "cluster": v["name"], "id": rid, "verbatim": t_ == by_id[rid]["answers"]["Q11"]})
                break
    # 알림 다섯 줄까지
    alerts = []
    t0 = tiles[0] if role == "브랜딩" else None
    if big.get("verdict"):
        alerts.append({"kind": "gray" if "차이 없음" in big["verdict"] else ("red" if "높음" in big["verdict"] else "blue"),
                       "title": "캠페인 전과 참고값", "value": big["verdict"].replace("캠페인 전과 참고값 · ", "") + " · 참고"})
    hi_b = sorted([b for b in boxes if b["color"] == RED], key=lambda b: -(b["p"] or 0))
    lo_b = sorted([b for b in boxes if b["color"] == BLUE], key=lambda b: (b["p"] or 0))
    for b, word, kind in ((hi_b[0] if hi_b else None, "전체보다 높음", "red"), (lo_b[0] if lo_b else None, "전체보다 낮음", "blue")):
        if b:
            alerts.append({"kind": kind, "title": f"{b['state']} × {b['purpose']}", "value": f"선물 고려 {round(100 * (b['p'] or 0))}% · {word}"})
    from axagent.study import evidence as E

    alerts += E.weak_alerts(ss, sid, m, limit=1)
    clue = next((c for c in m["clues"] if c.get("kind") in ("대체재 언급", "사전에 없는 브랜드 반복")), None)
    if clue:
        alerts.append({"kind": "yellow", "title": "새 단서", "value": clue.get("title", "")})
    skew = next((w for w in m["warnings"] if w["kind"] == "접점 쏠림"), None)
    if skew:
        alerts.append({"kind": "yellow", "title": "쏠림 경고", "value": skew.get("title", "")})
    try:
        from axagent.study import plans as P

        qs = (ss.latest_version(sid) or {}).get("questions", [])
        decided = {h["data"].get("fid") for h in ss.history(sid, "followup_decision")}
        fu = [c for c in P.followups(m, qs) if c.get("fid") not in decided and c.get("type") == "문항"]
        if fu:
            alerts.append({"kind": "white", "title": f"후속 질문 {len(fu)}개", "value": "안건 대기"})
    except Exception:  # noqa: BLE001
        pass
    alerts = alerts[:5]
    # 맨 위 한 줄 요약(코드 문장, 40자 이내)
    first = next((t for t in tiles if t["key"] == "recall"), None)
    if first and first.get("value") is not None:
        summary = f"최초 상기 {first['value'] * 100:.1f}%, {first['chip'].split(' · ')[-1] if first['chip'] else ''}".strip(", ")
        if hi_b:
            summary += f" · {hi_b[0]['state']} 선물 높음"
    else:
        summary = f"응답 {len(base_rows):,}건 · 걸러 낸 불량 응답 {m['counts'].get('excluded', 0)}건"
    summary = summary[:40]
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    real = [r for r in resps if not r.get("virtual")]
    today_n = sum(1 for r in real if time.strftime("%Y-%m-%d", time.localtime(r.get("submitted_at") or 0)) == today)
    just_n = sum(1 for r in real if now - (r.get("submitted_at") or 0) <= 600)
    fresh = _fresh(ss, sid, real, now) if stage != "사후" else None
    if fresh:                                    # C-추가25 3-4: 방금 들어온 실제 응답을 알림 맨 위와 고객의 말에 강조
        alerts = ([{"kind": "red", "title": "방금 들어온 응답", "value": fresh["line"], "fresh": True}] + alerts)[:5]
        if fresh.get("q11") and not fresh.get("excluded"):
            quotes = [{"text": fresh["q11"], "cluster": "방금 응답", "id": fresh["resp_id"], "verbatim": True, "fresh": True}] + quotes[:1]
    head = {"title": f"{cfg.get('business', '인스탁스')} 연말 조사 · {'캠페인 후' if stage == '사후' else '캠페인 전'}",
            "u": (post or {}).get("den", 0) if stage == "사후" else (m["metrics"]["recall"] or {}).get("den", 0), "u_all": len(u_ids),
            "total": len(post_rows) if stage == "사후" else len(base_rows), "today": 0 if stage == "사후" else today_n,
            "updated": time.strftime("%H:%M", time.localtime(now)), "virtual": m.get("virtual"), "just": just_n,
            "versions": dict(sorted(Counter(f"v{int(r.get('version', 1))}" for r in base_rows).items()))}
    if stage == "사후" and post:
        summary = f"최초 상기 캠페인 전 대비 {big.get('post_word', '')}"[:40]
    sales_weeks = None
    if role == "영업" and cfg.get("sales_link"):
        from axagent.study import sales as SL

        sales_weeks = SL.simulate(SL.DEMO_MULT)
    md = {"P1": m["branch"].get("P1") or [], "P2": m["branch"].get("P2") or []} if role == "MD" else None
    return {"stage": stage, "has_post": bool(post_rows), "sales_weeks": sales_weeks, "md": md, "head": head, "role": role, "tiles": tiles, "big": big, "boxes": boxes, "overall_gift": overall, "voices": voices,
            "voice_n": n_txt, "quotes": quotes, "alerts": alerts, "summary": summary, "_d": D.STUDY_ID, "fresh": fresh}


def _fresh(ss, sid: str, real: list[dict], now: float) -> dict | None:
    """10분 안에 들어온 실제 응답 중 가장 최근 한 건(고객층, 첫 상기 브랜드, 주관식, 걸러 냄 이유). 이름과 연락처는 받지 않음."""
    rs = [r for r in real if now - (r.get("submitted_at") or 0) <= 600]
    if not rs:
        return None
    r = max(rs, key=lambda x: x.get("submitted_at") or 0)
    from axagent.study import aggregate as G
    from axagent.study import assets as A
    from axagent.study import inbox as IB

    a = r.get("answers") or {}
    v = int(r.get("version", 1))
    _, out, under = G.screen([r], {v: (ss.version(sid, v) or {}).get("questions", [])})
    why = out[0]["excluded"] if out else ("14세 미만 종료" if under else None)
    state, purpose = G.owner_state(a), G.purpose(a)
    first = sorted(G.brands_of(a.get("Q1", ""), G.BrandDict(A.brand_rows()))) if a.get("Q1") else []
    bits = [f"#{r['resp_id']}", IB.ago(r.get("submitted_at") or 0, now)]
    if state:
        bits.append(f"{state} × {purpose}" if purpose else state)
    if first:
        bits.append(f"첫 상기 {first[0]}")
    if why:
        bits.append(f"걸러 냄 · {why}")
    return {"resp_id": r["resp_id"], "line": " · ".join(bits), "q11": (a.get("Q11") or "").strip()[:60], "excluded": why,
            "state": state, "purpose": purpose}


def _box_quote(rows: list[dict], u_ids: set, state: str, purpose: str) -> dict | None:
    from axagent.study.aggregate import box_of

    for r in rows:
        if r["resp_id"] in u_ids and box_of(r["answers"]) == f"{state}|{purpose}":
            t = r["answers"].get("Q11", "")
            if t and len(t) >= 8:
                return {"text": t, "id": r["resp_id"]}
    return None


def counts_by_state(boxes: list[dict]) -> dict[str, int]:
    c: Counter = Counter()
    for b in boxes:
        c[b["state"]] += b["n"]
    return dict(c)


def treemap(boxes: list[dict], w: float, h: float) -> list[dict]:
    """줄(보유 상태)마다 높이는 응답 수 비례, 줄 안에서 너비는 상자 응답 수 비례. 빈 줄은 뺀다."""
    rows = [(s, [b for b in boxes if b["state"] == s and b["n"] > 0]) for s in STATES]
    rows = [(s, bs) for s, bs in rows if bs]
    tot = sum(b["n"] for _, bs in rows for b in bs) or 1
    out, y = [], 0.0
    min_h = h * 0.12
    hs = [max(min_h, h * sum(b["n"] for b in bs) / tot) for _, bs in rows]
    k = h / sum(hs) if hs else 1
    for (s, bs), hh in zip(rows, hs):
        hh *= k
        rt = sum(b["n"] for b in bs) or 1
        x = 0.0
        for b in sorted(bs, key=lambda b: PURPOSES.index(b["purpose"])):
            ww = w * b["n"] / rt
            out.append({**b, "x": x, "y": y, "w": ww, "h": hh})
            x += ww
        y += hh
    return out
