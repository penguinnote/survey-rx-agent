"""과제 '세 사용자 그룹' 표의 KPI 칸 전부를 채우는 요구 KPI 표 (C-추가31 1-3). 새 AI 호출 없음, 숫자는 코드가 계산.

출처 넷: 조사(가상 응답), 후기 자료(연결 시), 가상 판매(sales_virtual.csv), 가상 재고·가정 원가(inventory_virtual.csv, 이 모듈이 만듦).
판매·재고 KPI의 판정은 판매 KPI와 같은 방식: 캠페인 접점과 비교 접점의 전후 변화율 이중 차이, 주별 값의 95% 구간(델타 방법).
"""

from __future__ import annotations

import csv
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
SALES = ROOT / "docs" / "assets" / "study" / "sales_virtual.csv"
INV = ROOT / "docs" / "assets" / "study" / "inventory_virtual.csv"
COST_RATE = {"카메라": 0.60, "필름": 0.50, "앨범·꾸미기": 0.45}            # 가정 원가율
EXTRA_RATE = {("캠페인 접점", "캠페인 전"): 0.27, ("캠페인 접점", "캠페인 중"): 0.33,   # 가정 추가 구매율(카메라 구매 고객의 필름·앨범 추가 구매)
              ("비교 접점", "캠페인 전"): 0.26, ("비교 접점", "캠페인 중"): 0.27}
Z95 = 1.959964
SRC = {"조사": "조사", "후기": "후기 자료(연결 시)", "판매": "가상 판매", "재고": "가상 재고·가정 원가"}


def _sales() -> list[dict]:
    return list(csv.DictReader(open(SALES, encoding="utf-8-sig")))


def build_inventory(path: Path = INV) -> list[dict]:
    """품목·주차별 기초 재고, 입고 수량, 계획 판매량, 실제 판매량, 기말 재고, 가정 원가율, 추가 구매 주문 수(가상)."""
    agg: dict[tuple, dict] = defaultdict(lambda: {"qty": 0.0, "orders": 0.0})
    period = {}
    for r in _sales():
        k = (int(r["주차"]), r["구분"], r["품목"])
        agg[k]["qty"] += float(r["판매 수량"])
        agg[k]["orders"] += float(r["주문 수"])
        period[int(r["주차"])] = r["기간"]
    weeks = sorted(period)
    out = []
    for arm in ("캠페인 접점", "비교 접점"):
        for item in COST_RATE:
            pre = [agg[(w, arm, item)]["qty"] for w in weeks if period[w] == "캠페인 전"]
            base = sum(pre) / len(pre) if pre else 0
            stock = round(base * 4)
            for w in weeks:
                plan = round(base * (1.03 if period[w] == "캠페인 중" else 1.0))
                sold = round(agg[(w, arm, item)]["qty"])
                receipt = plan
                close = max(0, stock + receipt - sold)
                cam_orders = agg[(w, arm, "카메라")]["orders"]
                extra = round(cam_orders * EXTRA_RATE[(arm, period[w])]) if item == "카메라" else 0
                out.append({"주차": w, "기간": period[w], "구분": arm, "품목": item, "기초 재고": stock, "입고 수량": receipt, "계획 판매량": plan,
                            "판매 수량": sold, "기말 재고": close, "원가율(가정)": COST_RATE[item], "추가 구매 주문 수": extra,
                            "출처": "가상 재고·가정 원가(시연용, 실제 값 아님)"})
                stock = close
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w_ = csv.DictWriter(f, fieldnames=list(out[0]))
        w_.writeheader()
        w_.writerows(out)
    return out


def inventory() -> list[dict]:
    if not INV.exists():
        return build_inventory()
    return [{**r, "주차": int(r["주차"]), **{k: float(r[k]) for k in ("기초 재고", "입고 수량", "계획 판매량", "판매 수량", "기말 재고",
                                                                    "원가율(가정)", "추가 구매 주문 수")}}
            for r in csv.DictReader(open(INV, encoding="utf-8-sig"))]


def _weekly() -> dict[str, dict[tuple, list[float]]]:
    """KPI별 (구분, 기간) 주별 값."""
    sales = _sales()
    inv = inventory()
    amt: dict[tuple, float] = defaultdict(float)
    cam_orders: dict[tuple, float] = defaultdict(float)
    period = {}
    for r in sales:
        amt[(int(r["주차"]), r["구분"], r["품목"])] += float(r["판매 금액"])
        if r["품목"] == "카메라":
            cam_orders[(int(r["주차"]), r["구분"])] += float(r["주문 수"])
        period[int(r["주차"])] = r["기간"]
    by: dict[tuple, list[dict]] = defaultdict(list)
    for r in inv:
        by[(r["주차"], r["구분"])].append(r)
    series: dict[str, dict[tuple, list[float]]] = defaultdict(lambda: defaultdict(list))
    for (w, arm), rows in sorted(by.items()):
        key = (arm, period[w])
        sold = sum(r["판매 수량"] for r in rows)
        series["판매율"][key].append(sold / max(1, sum(r["기초 재고"] + r["입고 수량"] for r in rows)))
        series["재고 소진율"][key].append(sold / max(1, sum(r["기초 재고"] for r in rows)))
        series["잔여 재고"][key].append(sum(r["기말 재고"] for r in rows))
        series["예상 대비 실제 판매량"][key].append(sold / max(1, sum(r["계획 판매량"] for r in rows)))
        series["매출총이익"][key].append(sum(amt[(w, arm, r["품목"])] * (1 - r["원가율(가정)"]) for r in rows))
        series["추가 구매율"][key].append(sum(r["추가 구매 주문 수"] for r in rows) / max(1, cam_orders[(w, arm)]))
        series["관련 품목 매출"][key].append(amt[(w, arm, "필름")] + amt[(w, arm, "앨범·꾸미기")])
    return series


def _did(cell: dict[tuple, list[float]], rate: bool) -> dict[str, Any]:
    def ms(xs):
        m = sum(xs) / len(xs)
        return m, (math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) if len(xs) > 1 else 0.0), len(xs)

    c0, c1 = ms(cell[("캠페인 접점", "캠페인 전")]), ms(cell[("캠페인 접점", "캠페인 중")])
    k0, k1 = ms(cell[("비교 접점", "캠페인 전")]), ms(cell[("비교 접점", "캠페인 중")])
    did = (c1[0] / c0[0] - 1) - (k1[0] / k0[0] - 1)
    se = math.sqrt(sum((b[0] / a[0]) ** 2 * ((a[1] / a[0]) ** 2 / a[2] + (b[1] / b[0]) ** 2 / b[2]) for a, b in ((c0, c1), (k0, k1))))
    lo, hi = did - Z95 * se, did + Z95 * se
    verdict = (f"최소 {lo * 100:+.1f}% 상승" if lo > 0 else (f"최소 {abs(hi) * 100:.1f}% 하락" if hi < 0 else "판단 불가 · 효과 없음 아님"))
    pp = (c1[0] - c0[0]) - (k1[0] - k0[0]) if rate else None
    return {"before": c0[0], "after": c1[0], "did": did, "did_pp": pp, "lo": lo, "hi": hi, "verdict": verdict}


def _fmt(v: float | None, unit: str) -> str:
    if v is None:
        return "—"
    if unit == "won":
        return f"{v / 1e4:,.0f}만 원"
    if unit == "pct":
        return f"{v * 100:.1f}%"
    return f"{v:,.0f}개"


def _change(d: dict, unit: str) -> str:
    if d.get("did_pp") is not None:
        return f"{d['did_pp'] * 100:+.1f}%p ({d['did'] * 100:+.1f}%)"
    return f"{d['did'] * 100:+.1f}%"


def positive_reviews() -> dict[str, Any]:
    """긍정 후기 비율. 후기 자료(주관식 묶기 결과)를 연결하면 계산. 공개 시연판에는 후기 자료가 없어 n=0."""
    return {"n": 0}


def table(ss, sid: str, m: dict, mp: dict | None, role: str) -> list[dict[str, str]]:
    """역할별 요구 KPI 표: KPI, 값, 전후 변화, 판정, 출처."""
    from axagent.study import home as H
    from axagent.study import sales as SL
    from axagent.study.stats import verdict_phrase

    rows: list[dict[str, str]] = []
    sw = _weekly()

    def add_did(name: str, unit: str, rate: bool = False, src: str = "재고"):
        d = _did(sw[name], rate)
        rows.append({"KPI": name, "값": _fmt(d["after"], unit), "전후 변화": _change(d, unit), "판정": d["verdict"], "출처": SRC[src]})

    def add_kpi(k: dict):
        if k["kind"] == "판매":
            val = f"{k['post'] / 1e4:,.1f}만 원" if k.get("money") else f"{k['post'] * 100:.1f}%"
            ch = f"{k['delta_pp'] * 100:+.1f}%p ({k['delta'] * 100:+.1f}%)" if k.get("delta_pp") is not None else f"{k['delta'] * 100:+.1f}%"
            rows.append({"KPI": k["name"], "값": val, "전후 변화": ch, "판정": k["verdict"], "출처": SRC["판매"]})
        else:
            rows.append({"KPI": k["name"], "값": f"{(k.get('post') if k.get('post') is not None else k['pre']) * 100:.1f}%",
                         "전후 변화": f"{k['delta'] * 100:+.1f}%p" if k.get("delta") is not None else "—", "판정": k["verdict"], "출처": SRC["조사"]})

    if role == "영업":
        for k in H.kpis(ss, sid, m, mp, "영업"):
            add_kpi(k)
        t = SL.kpi_table(SL.DEMO_MULT)
        aov = next(r for r in t["rows"] if r["kpi"] == "객단가")
        rows.append({"KPI": "객단가", "값": f"{aov['campaign_after'] / 1e4:,.1f}만 원", "전후 변화": f"{aov['did'] * 100:+.1f}%",
                     "판정": f"최소 {aov['lo'] * 100:+.1f}% 상승" if aov["verdict"] == "상승" else aov["verdict"], "출처": SRC["판매"]})
        add_did("추가 구매율", "pct", rate=True)
        add_did("매출총이익", "won")
    elif role == "MD":
        for name, unit, rate in (("판매율", "pct", True), ("매출총이익", "won", False), ("재고 소진율", "pct", True), ("잔여 재고", "ea", False),
                                 ("예상 대비 실제 판매량", "pct", True)):
            add_did(name, unit, rate)
        for k in H.kpis(ss, sid, m, mp, "MD"):
            add_kpi(k)
    else:
        for k in H.kpis(ss, sid, m, mp, "브랜딩"):
            add_kpi(k)
        exp = _exposure(ss, sid)
        if exp:                                    # 캠페인을 봤는지 묻는 문항이 없어 접점(자사몰 QR·행사장) 기준, 캠페인 전 회차만
            rows.append({"KPI": "캠페인 노출(캠페인 접점으로 들어온 응답)", "값": f"{exp['pre'] * 100:.1f}% ({exp['pre_n'][0]:,}/{exp['pre_n'][1]:,}명)",
                         "전후 변화": "—", "판정": "노출 문항 없음 · 캠페인 후 회차는 외부 모집이라 비교하지 않음", "출처": SRC["조사"]})
        pr = positive_reviews()
        for name in ("긍정 후기 비율(좋았던 점 묶음 1개 이상)", "브랜드명이 들어간 긍정 후기 수"):
            rows.append({"KPI": name, "값": "후기 자료 없음" if not pr.get("n") else "—", "전후 변화": "—",
                         "판정": "후기 자료를 연결하면 계산", "출처": SRC["후기"]})
        add_did("관련 품목 매출", "won", src="판매")
    return rows


def _exposure(ss, sid: str) -> dict | None:
    """캠페인을 본 사람 비율(응답의 노출 표시, 걸러 낸 응답 제외). 캠페인 전과 캠페인 후 회차."""
    from axagent.study import aggregate as G

    out = {}
    rs = ss.responses(sid)
    for tag, stage in (("pre", False), ("post", True)):
        part = [r for r in rs if ((r.get("stage") or "기준선") == "종료 후") == stage]
        if not part:
            continue
        vers = {v: (ss.version(sid, v) or {}).get("questions", []) for v in {int(r.get("version", 1)) for r in part}}
        kept, _, _ = G.screen(part, vers)
        n = len(kept)
        k = sum(1 for r in kept if r.get("exposed"))
        out[tag] = k / n if n else None
        out[f"{tag}_n"] = (k, n)
    return out if "pre" in out else None


# --------------------------------------------------------------------------- C-추가31 1-4 MVP 예시 연결 고리
def chain(ss, sid: str, m: dict, plan: dict) -> dict[str, Any]:
    """고객 답 인용 → 메시지 후보 → 실행안(참여 방식) → 볼 지표 → 판정 기준.
    메시지 인용은 그 메시지를 만든 답(quote_id), 타깃 인용은 타깃 상자 응답 중 메시지 묶음 코드(순간·나눔)와 같은 답."""
    from axagent.study import kpi as K

    msg = plan.get("message") or {}
    by_id = {r["resp_id"]: r for r in ss.responses(sid)}
    qid = msg.get("quote_id")
    mq = ((by_id.get(qid) or {}).get("answers") or {}).get("Q11", "") if qid else ""
    basis = [b.replace("C-", "", 1) for b in (msg.get("basis") or [])]
    box = next((b for b in m["map"]["boxes"] if b["key"] == plan.get("target")), {}) or {}
    ids_box = set(box.get("ids") or [])
    sets = {}
    for asp in ("순간", "나눔"):
        for row in (m["clusters"]["aspects"].get(asp) or {}).get("rows", []):
            if row["cid"] in basis:
                sets[asp] = set(row.get("ids") or [])
    cand = sorted(ids_box & sets.get("순간", ids_box) & sets.get("나눔", ids_box)) or sorted(ids_box & sets.get("순간", set())) or sorted(ids_box)
    tq_id = next((i for i in cand if ((by_id.get(i) or {}).get("answers") or {}).get("Q11")), None)
    tq = ((by_id.get(tq_id) or {}).get("answers") or {}).get("Q11", "") if tq_id else ""
    card = next((c for c in K.plans(ss, sid) if c["pid"] == plan.get("pid")), None)
    rule = "차이 95% 구간 하한 > 0이면 상승"
    line = (f"“{mq}”({qid}) → 메시지 {msg.get('mid', '')} → {plan.get('participation') or '참여 방식 없음'} → 노출 뒤 최초 상기 → {rule}"
            if mq else f"메시지 {msg.get('mid', '')} → {plan.get('participation') or ''} → 노출 뒤 최초 상기 → {rule}")
    return {"message_quote": mq, "message_quote_id": qid, "target_quote": tq, "target_quote_id": tq_id, "line": line,
            "kpi": (card or {}).get("metric", "인스탁스 최초 상기율")}


# --------------------------------------------------------------------------- C-추가31 2장 역할별 결과물 절(코드 템플릿)
SCENARIO = {"보수": 50_000, "기준": 80_000, "낙관": 120_000}            # 가정: 연말 캠페인 대상 규모(접점 방문)
PLANNER_COEF = 10                                                     # 가정: 구매 계획이 있는 사람의 전환 계수(평균 구매 전환율 대비)
BENEFIT = {"C03": ("필름 묶음 할인과 정기 구매", "필름 10장 묶음을 카메라와 함께 사면 묶음가"),
           "C02": ("시즌 촬영 미션", "연말 모임에서 찍을 장면을 미션으로 보내 드려요"),
           "C04": ("가까운 구매처와 자사몰 안내", "가까운 판매처와 자사몰 바로가기를 함께 안내"),
           "C01": ("사진 둘 곳 제안", "앨범·꾸미기 세트로 바로 붙여 두기"),
           "C05": ("인화 방법 안내", "찍은 사진을 바로 뽑아 나누는 방법 안내")}


def _p(x: float | None) -> str:
    return "—" if x is None else f"{x * 100:.0f}%"


def sections(ss, sid: str, m: dict, role: str) -> list[tuple[str, list[str]]]:
    from axagent.study import aggregate as G
    from axagent.study import sales as SL
    from axagent.study.stats import diff_ci

    out: list[tuple[str, list[str]]] = []
    if role == "영업":
        # 구매 결정 요인: 연말 구매 계획이 있는 사람과 없는 사람의 속성 차이 상위 3개(구간)
        rs = [r for r in ss.responses(sid) if (r.get("stage") or "기준선") != "종료 후"]
        vers = {v: (ss.version(sid, v) or {}).get("questions", []) for v in {int(r.get("version", 1)) for r in rs}}
        kept, _, _ = G.screen(rs, vers)
        plan = [r for r in kept if r["answers"].get("Q10") and "계획 없음" not in (r["answers"]["Q10"] if isinstance(r["answers"]["Q10"], list) else [r["answers"]["Q10"]])]
        none = [r for r in kept if r["answers"].get("Q10") and r not in plan]
        feats: list[tuple[str, callable]] = [("관심 있다(관심도 위 두 칸)", lambda a: a.get("QI") in ("조금 있음", "아주 많음")),
                                             ("인스탁스를 가장 먼저 떠올림", lambda a: "인스탁스" in str(a.get("Q1", "")) or "instax" in str(a.get("Q1", "")).lower())]
        opts = sorted({o for r in kept for o in (r["answers"].get("Q8") or []) if isinstance(r["answers"].get("Q8"), list)})
        feats += [(f"요즘 {o}", (lambda o_: (lambda a: o_ in (a.get("Q8") or [])))(o)) for o in opts if o not in ("해당 없음",)]
        diffs = []
        for name, f in feats:
            k1, n1 = sum(1 for r in plan if f(r["answers"])), len(plan)
            k0, n0 = sum(1 for r in none if f(r["answers"])), len(none)
            d = diff_ci(k0, n0, k1, n1)
            if d:
                diffs.append((d[0], name, k1 / n1 if n1 else None, k0 / n0 if n0 else None, d))
        diffs.sort(key=lambda x: -x[0])
        out.append(("구매 결정 요인 · 계획 있는 사람과 없는 사람의 차이 상위 3개(가상 응답)",
                    [f"{n} · 계획 있음 {_p(a)} vs 없음 {_p(b)} · 차이 {d[0] * 100:+.1f}%p(95% 구간 {d[1] * 100:+.1f}~{d[2] * 100:+.1f}%p)" for _, n, a, b, d in diffs[:3]]))
        sc = m.get("sales_causes") or {}
        out.append(("장벽 개선안 · 원인별 후보(기대 효과 × 성공 가능성 ÷ 비용 순)",
                    [f"{c['cause']} {_p(c['rate']['p'])}({c['rate']['num']}/{c['rate']['den']}) → {c['name']} · 볼 지표 {c['kpi'].replace(';', ', ')}" for c in sc.get("candidates", [])[:3]]))
        top2 = (sc.get("causes") or [])[:2]
        out.append(("상품 안내·전환 혜택안 · 장벽 1·2위에 맞춤",
                    [f"{c['name']} {_p(c['p'])} → 혜택 {BENEFIT.get(c['code'], ('맞춤 안내', ''))[0]} · 안내 문구 후보 · {BENEFIT.get(c['code'], ('', '맞춤 안내'))[1]}" for c in top2]))
        b = SL.basis()
        row = {r["kpi"]: r for r in SL.kpi_table(SL.DEMO_MULT)["rows"]}
        ex = _did(_weekly()["추가 구매율"], True)
        out.append(("재구매·추가 구매 제안",
                    [f"필름 재구매율 캠페인 접점 {row['필름 재구매율']['campaign_after'] * 100:.1f}%(가상) · 재구매 주기 가정 {b.get('film_cycle_weeks', 6):.0f}주 → 마지막 구매 뒤 {max(1, int(b.get('film_cycle_weeks', 6)) - 1)}주차에 필름 묶음 안내",
                     f"카메라 구매 뒤 추가 구매율 {ex['after'] * 100:.1f}%(가상·가정) → 카메라 결제 화면에 필름·앨범 묶음 제안, 목표는 비교 접점보다 {ex['did'] * 100:+.0f}% 유지"]))
    elif role == "MD":
        p1 = sorted(m.get("branch", {}).get("P1") or [], key=lambda r: -(r.get("p") or 0))
        p2 = sorted(m.get("branch", {}).get("P2") or [], key=lambda r: -(r.get("p") or 0))
        out.append(("구성과 가격 반응, 시험 판매안",
                    [" · ".join(f"{r['option']} {_p(r.get('p'))}" for r in p1[:4]), " · ".join(f"{r['option']} {_p(r.get('p'))}" for r in p2[:4]),
                     f"시험판매안 · A {p1[0]['option']}({p2[0]['option']}) vs B {p1[1]['option'] if len(p1) > 1 else ''}({p2[1]['option'] if len(p2) > 1 else ''}), 두 접점 2주, 판매율과 매출총이익으로 판정" if p1 and p2 else ""]))
        from axagent.study.home import _rates

        rates = _rates(ss, sid, "기준선")
        pn, pd = rates["plan"]
        plan_rate = pn / pd if pd else 0
        conv = next(r for r in SL.kpi_table(SL.DEMO_MULT)["rows"] if r["kpi"] == "구매 전환율")["campaign_after"]
        lines = []
        for name, size in SCENARIO.items():
            units = plan_rate * size * conv * PLANNER_COEF
            split = " · ".join(f"{r['option']} {round(units * (r.get('p') or 0)):,}개" for r in p1[:3])
            lines.append(f"{name} · 대상 {size:,}명 × 구매 계획 {plan_rate * 100:.1f}% × 전환 계수 · 약 {round(units):,}개 · {split}")
        lines.append(f"가정 · 대상 규모(보수 5만·기준 8만·낙관 12만), 구매 계획 비율은 조사 10번, 전환율은 가상 판매 구매 전환율 {conv * 100:.1f}%에 계획자 전환 계수 10배(가정)")
        out.append(("수요 시나리오별 초도 수량(가상·가정)", lines))
        out.append(("차별화·소싱 방향",
                    [f"1순위 구성 {p1[0]['option']} 중심으로 {p2[0]['option']} 가격대 세트" if p1 and p2 else "",
                     f"2순위 · {p1[1]['option']} · 추가 구매용 낱개와 묶음 함께" if len(p1) > 1 else "",
                     f"선물 수요가 큰 미경험 × 선물용(선물 고려 59%)을 위한 포장·카드 동봉 소싱"]))
    else:
        bc = m.get("by_channel") or {}
        rows = sorted(((ch, v["recall"]["p"], v["recall"]["den"], (v.get("message") or {}).get("p")) for ch, v in bc.items() if (v.get("recall") or {}).get("p") is not None),
                      key=lambda x: -x[1])
        lines = [f"{ch} · 최초 상기 {_p(p)}({n:,}명) · 메시지 동의 {_p(msg)}" for ch, p, n, msg in rows]
        lines.append("채널 우선순위 · 캠페인 접점(자사몰 QR·행사장)이 외부 모집보다 상기율이 높아 노출 접점을 우선, 외부 모집은 판정용 비노출 표본으로")
        lines.append("참여 프로그램 · 1순위 실행안 체험단(미경험 × 선물용)과 연결, 후기 확산 단계는 브랜드명이 들어간 긍정 후기 수로 봄")
        out.append(("매체·채널 전략과 참여 프로그램", lines))
    return [(t, [x for x in ls if x]) for t, ls in out]
