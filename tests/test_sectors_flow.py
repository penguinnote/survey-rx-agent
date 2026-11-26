"""섹터 흐름 시험 (11/23 24부). 분야 시연 가상 자료로 실행을 만들어 지수·기여 합·심은 정답·분류 일치율을 보고,
섹터를 켜지 않은 실행은 예전과 같은지(섹터 산출물 없음, 대상 칸이 찬 액션은 후보에 없음) 잠근다. 실제 API는 부르지 않는다."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from axagent.sectors import index as ix
from axagent.sectors import people as pp
from axagent.sectors import plan as spl
from axagent.state import Store

ROOT = Path(__file__).resolve().parents[1]
SECTOR_ACTIONS = {"A21", "A22", "A23", "A24", "A25"}


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    d = tmp_path_factory.mktemp("sector")
    _load("make_sector_demo").build(d / "data")
    ds = _load("demo_sector")
    out = {"data": d / "data", "ds": ds}
    for key, variant, on in (("plain", "without_industry", True), ("column", "with_industry", True),
                             ("off", "without_industry", False)):
        db = d / f"{key}.sqlite"
        rid, run = ds.build(db, real=False, budget=0.0, variant=variant, data=d / "data", sectors=on)
        out[key] = (db, rid, run)
    return out


def test_sector_run_stops_at_approval_2_with_index(demo):
    db, rid, run = demo["plain"]
    assert run["status"] == "waiting_approval" and run["current_step"] == "actionplan"
    idx = Store(db).get(rid, "sector_index")
    assert len(idx["industries"]) == 9 and len(idx["sectors"]) == 3          # 25부: 개인 고객은 지수에서 뺌
    assert idx["months"][0] == "2025-01" and idx["months"][-1] == "2026-10"


def test_contributions_sum_to_change_on_real_run(demo):
    db, rid, _ = demo["plain"]
    idx = Store(db).get(rid, "sector_index")
    for win in (idx["months"], idx["months"][-4:], idx["months"][-7:]):
        for s in list(idx["sectors"].values()) + [idx["total"]]:
            assert sum(ix.period_contrib(s, win).values()) == pytest.approx(ix.change(s["index"], win), abs=1e-9)


def test_planted_truths_found(demo):
    db, rid, _ = demo["plain"]
    st = Store(db)
    adj, assign = st.get(rid, "sector_adjusted"), st.get(rid, "sector_assign")
    import json

    ans = json.loads((demo["data"] / "answers.json").read_text(encoding="utf-8"))
    one = ans["planted"]["업종은 오르는데 그 거래처만 하락"]
    assert adj[one]["kind"] == "거래처 문제"                     # 업종은 오르는데 그 거래처만
    dealers = [c for c, i in ans["industry_of"].items() if i == "대리점·카메라 매장" and assign[c]["industry"] == i]
    market = [c for c in dealers if adj[c]["kind"] == "시장 문제"]
    assert len(market) >= 0.7 * len(dealers)                    # 업종 전체 하락은 시장 문제로


def test_classification_accuracy_against_answers(demo):
    ds = demo["ds"]
    db, rid, _ = demo["plain"]
    acc = ds.accuracy(db, rid, data=demo["data"])
    assert acc["industry"]["rate"] >= 0.8                       # 가상 분류(다른 이름 낱말). 실제 모델 일치율은 보고서에
    assert acc["occasion"]["rate_of_coded"] >= 0.95
    db, rid, _ = demo["column"]
    acc = ds.accuracy(db, rid, data=demo["data"])
    assert acc["industry"]["rate"] == 1.0 and acc["industry"]["needs_check"] == 0   # 업종 열이 있으면 그대로


def test_run_without_sectors_is_unchanged(demo):
    db, rid, run = demo["off"]
    st = Store(db)
    assert "sectors" not in st.get_run(rid)["config"]
    for key in ("sector_index", "sector_assign", "sector_adjusted", "occasion_codes", "purchase_stages"):
        assert st.get(rid, key) is None
    assert not any(e["step"] == "sectors" for e in st.events(rid))    # 건너뜀 기록도 남기지 않음
    from axagent.pipelines import registry
    from axagent.ui import data as ui_data

    names = [x["코드 이름"] for x in ui_data.step_states(st, st.get_run(rid), registry()["survey"])]
    assert "sectors" not in names                                     # 회차 진행판에도 보이지 않음
    used = {p.get("action_id") for p in st.get(rid, "prescriptions") or []}
    assert not used & SECTOR_ACTIONS                            # 대상 칸이 찬 액션은 섹터 없는 실행에 나오지 않음


def test_timing_survives_review_only_for_sector_runs(demo):
    db, rid, _ = demo["plain"]
    rx = Store(db).get(rid, "prescriptions") or []
    tm = [p["timing"] for p in rx if p.get("timing")]
    assert tm and all(t["due"].endswith("-28") and "성수기" in t["reason"] for t in tm)
    assert {t["basis"] for t in tm} == {"가정"}                         # 22개월 자료라 계절 달력 가정(25부 C)
    assert all("가정(계절 달력" in t["reason"] for t in tm)
    db, rid, _ = demo["off"]
    assert not any("timing" in p for p in Store(db).get(rid, "prescriptions") or [])


def test_sector_page_model_totals(demo):
    from axagent.ui import sector_page

    db, rid, _ = demo["plain"]
    m = sector_page.model(Store(db), rid, 3)
    assert sum(m["total_contrib"].values()) == pytest.approx(m["total_change"], abs=1e-9)
    assert {s["name"] for s in m["sectors"]} == {"사진 서비스 매장", "판매 채널", "행사·제휴"}
    assert sector_page.screener(m, "업종", rid, "", "").shape[0] == 9
    assert sector_page.personal_view(Store(db), rid)["n"] == 146          # 개인 고객은 따로 보이는 칸


# --------------------------------------------------------------------------- 작은 단위


class _A:
    def __init__(self, **kw):
        self.target_sectors = kw.get("sectors", [])
        self.target_industries = kw.get("industries", [])
        self.target_occasions = kw.get("occasions", [])
        self.target_stages = kw.get("stages", [])


def test_fits_filters_targeted_actions():
    assert spl.fits(_A(), None) and spl.fits(_A(), {"sector": "행사·제휴"})
    wed = _A(sectors=["행사·제휴"], industries=["웨딩·예식"])
    assert not spl.fits(wed, None)                              # 섹터 문맥이 없으면 쓰지 않음
    assert spl.fits(wed, {"sector": "행사·제휴", "industry": "웨딩·예식"})
    assert not spl.fits(wed, {"sector": "행사·제휴", "industry": "기업 행사·컨벤션"})
    trip = _A(occasions=["여행·나들이"], stages=["재구매 끊김"])
    assert spl.fits(trip, {"occasion": "여행·나들이", "stage": "재구매 끊김"})
    assert not spl.fits(trip, {"occasion": "여행·나들이", "stage": "처음 구매"})


def test_candidates_without_sector_context_skip_targeted_actions():
    from axagent.decide.prescribe import Target, candidates
    from axagent.refdata import load_refdata

    ref = load_refdata()
    assert {a.action_id for a in ref.sector_actions} == SECTOR_ACTIONS
    assert not SECTOR_ACTIONS & {a.action_id for a in ref.actions}     # 목록을 도는 곳(프롬프트·비교 후보)에는 없음
    assert SECTOR_ACTIONS <= set(ref.actions_by_id)                     # ID로는 찾음
    for a in ref.sector_actions:
        base = dict(target="X", kind="거래처", customer_type=(a.segments or [None])[0], decision="처방 확정",
                    cause_codes=list(a.cause_codes))
        cases = [{"cause_codes": list(a.cause_codes)}]
        got, _ = candidates(Target(**base), ref, cases)
        assert a.action_id not in {x.action_id for x in got}       # 섹터 없는 실행: 후보에 없음
        ctx = {"sector": (a.target_sectors or [None])[0], "industry": (a.target_industries or [None])[0],
               "occasion": (a.target_occasions or [None])[0], "stage": (a.target_stages or [None])[0]}
        got, _ = candidates(Target(**base, sector=ctx), ref, cases)
        assert a.action_id in {x.action_id for x in got}           # 맞는 섹터 문맥이면 후보에 들어옴


def test_merge_small_personal_groups():
    g = {("C01", "여행", "꾸준"): [f"p{i}" for i in range(25)], ("C01", "여행", "처음"): ["a", "b"],
         ("C01", "여행", "끊김"): ["c"], ("C01", "육아", "꾸준"): ["d", "e"], ("C05", "모임", "처음"): ["f"]}
    out = pp.merge_groups(g, 20)
    levels = {(x["cause"], x["occasion"], x["stage"]): (x["level"], len(x["people"])) for x in out}
    assert levels[("C01", "여행", "꾸준")] == ("원인 × 상황 × 단계", 25)
    assert levels[("C01", "", "")] == ("원인", 5)                # 여행 3명(처음 2 + 끊김 1) + 육아 2명 → 원인으로
    assert levels[("C05", "", "")][1] == 1 and next(x for x in out if x["cause"] == "C05")["small"]
    assert sum(len(x["people"]) for x in out) == 31             # 사람을 잃지 않음


def test_timing_due_month_before_peak():
    idx = {f"{y}-{m:02d}": (150.0 if m == 5 else 100.0) for y in (2025, 2026) for m in range(1, 13)}
    t = spl.timing(idx, "2026-11-24", industry="웨딩·예식")
    assert t["peak_month"] == 5 and t["due"] == "2027-04-28" and "5월" in t["reason"]
    flat = {k: 100.0 for k in idx}
    assert spl.timing(flat, "2026-11-24", industry="x") is None   # 성수기가 뚜렷하지 않으면 없음
    assert spl.timing(dict(list(idx.items())[:6]), "2026-11-24", industry="x") is None


def test_purchase_stage():
    kw = dict(first_months=3, steady_months=3, lapse_months=3)
    assert pp.purchase_stage([], "2026-10", **kw) == "모름"
    assert pp.purchase_stage(["2026-09", "2026-10"], "2026-10", **kw) == "처음 구매"
    assert pp.purchase_stage(["2025-03", "2025-06", "2026-02"], "2026-10", **kw) == "재구매 끊김"
    assert pp.purchase_stage(["2025-01", "2026-06", "2026-08", "2026-10"], "2026-10", **kw) == "꾸준히 구매"
    assert pp.purchase_stage(["2025-01", "2026-09"], "2026-10", **kw) == "가끔 구매"


def test_ai_classification_checks_list_type_and_confidence():
    from axagent.sectors import classify as cl
    from axagent.sectors import load_book

    book = load_book()
    accts = [{"code": "B-1", "customer_type": "기업과 제휴처", "memos": "예식장 하객용 필름", "items": "필름"},
             {"code": "B-2", "customer_type": "기업과 제휴처", "memos": "셀프 사진관 소모품", "items": ""},  # 유형과 섹터가 안 맞는 답
             {"code": "B-3", "customer_type": "기업과 제휴처", "memos": "방문 상담", "items": ""},            # 확신 낮음
             {"code": "B-4", "customer_type": "모르는 유형", "memos": "여행 캠핑 필름", "items": ""}]        # 답이 빠짐
    sent = []

    def ask(system, user):
        sent.append(user)
        return cl.IndustryBatch(items=[cl.IndustryItem(code="B-1", industry="웨딩·예식", confidence=0.9, basis="예식장"),
                                       cl.IndustryItem(code="B-2", industry="셀프 사진관", confidence=0.9, basis="셀프"),
                                       cl.IndustryItem(code="B-3", industry="기업 행사·컨벤션", confidence=0.3, basis="")])
    out, _ = cl.ai(accts, book, ask, low=0.6)
    assert out["B-1"]["industry"] == "웨딩·예식" and not out["B-1"]["needs_check"] and out["B-1"]["source"] == "AI"
    assert out["B-2"]["needs_check"] and out["B-2"]["industry"] != "셀프 사진관"    # 키오스크 업종은 제휴처에 안 맞음
    assert out["B-3"]["needs_check"] and out["B-4"]["needs_check"]
    assert all(book.industry(v["industry"]).sector != "개인 고객" for v in out.values())   # 거래처는 개인 고객 업종이 아님
    assert all("이름" not in u for u in sent)                     # 기본: 상호는 보내지 않음


def test_ai_occasion_quote_must_be_in_text():
    from axagent.sectors import load_book

    book = load_book()
    items = [{"item_id": "1", "customer_code": "P-1", "text": "여행 가서 찍은 사진 뽑으려는데 필름이 비싸요"},
             {"item_id": "2", "customer_code": "P-2", "text": "필름이 비싸요"}]

    def ask(system, user):
        return pp.OccasionBatch(items=[pp.OccasionItem(item_id="1", code="O01", quote="여행 가서 찍은 사진"),
                                       pp.OccasionItem(item_id="2", code="O01", quote="캠핑 사진")])   # 원문에 없는 인용
    out, _ = pp.ai_occasions(items, book, ask)
    got = {o["item_id"]: o for o in out}
    assert got["1"]["code"] == "O01" and got["1"]["quote_ok"]
    assert got["2"]["code"] == "" and got["2"]["dropped"]


def test_fixing_classification_recomputes_index(demo, tmp_path):
    import json
    import shutil

    from axagent.sectors import classify as cl
    from axagent.sectors import step as sst

    db0, rid, _ = demo["plain"]
    db = tmp_path / "fix.sqlite"
    shutil.copy(db0, db)
    st = Store(db)
    truth = json.loads((demo["data"] / "answers.json").read_text(encoding="utf-8"))["industry_of"]
    assign = st.get(rid, "sector_assign")
    code = next(c for c, a in assign.items() if c in truth and a["industry"] != truth[c])     # 틀린 분류 하나
    st.put(rid, "sector_overrides", {code: cl.override_entry(code, assign[code], truth[code], "영업 팀장")}, step="test")
    idx = sst.recompute(st, rid, by="영업 팀장")
    got = st.get(rid, "sector_assign")[code]
    assert got["industry"] == truth[code] and got["source"] == "사람" and not got["needs_check"]
    assert code in idx["industries"][truth[code]]["members"]
    assert any(e["kind"] == "edited" for e in st.events(rid))



# --------------------------------------------------------------------------- 25부 A: 같은 숫자, 평소 흔들림, 거래 중단


def test_same_number_on_every_screen_for_k024(demo):
    """같은 거래처·기간·기준이면 지도(모델), 목록, 거래처 상세(저장한 값), 숨은 문제 신호가 같은 숫자."""
    import json

    from axagent.sectors import measure as ms
    from axagent.ui import sector_page

    db, rid, _ = demo["plain"]
    st = Store(db)
    one = json.loads((demo["data"] / "answers.json").read_text(encoding="utf-8"))["planted"]["업종은 오르는데 그 거래처만 하락"]
    stored = st.get(rid, "sector_adjusted")[one]                        # 거래처 상세와 숨은 문제 신호가 쓰는 값
    m = sector_page.model(st, rid, 3)
    acc = next(a for a in m["accounts"] if a["code"] == one)
    row = sector_page.screener(m, "거래처", rid, "", "")
    row = row[row["상세"].str.endswith(one)].iloc[0]
    assert acc["adjusted"] == pytest.approx(stored["adjusted"]) == pytest.approx(row["업종 흐름 뺀 변화"])
    assert acc["kind"] == stored["kind"] == row["구분"] == "거래처 문제"
    assert row["이름"].startswith(sector_page.PROBLEM)
    assert m["basis"] == ms.YOY and stored["period"] == ms.label(3, ms.YOY)      # 22개월 자료라 기본은 작년 대비
    assert stored["signal"] > 0                                          # 평소 흔들림 밖 하락이라 신호가 있음


def test_wedding_down_year_over_year(demo):
    from axagent.ui import sector_page

    db, rid, _ = demo["plain"]
    m = sector_page.model(Store(db), rid, 3)
    wed = next(i for i in m["industries"] if i["name"] == "웨딩·예식")
    assert wed["change"] < 0                                            # 계절을 지운 작년 대비로는 하락


def test_measure_change_definitions():
    from axagent.sectors import measure as ms

    months = [f"2025-{m:02d}" for m in range(1, 13)] + ["2026-01", "2026-02", "2026-03"]
    v = {m: 10.0 for m in months}
    v.update({"2025-01": 20.0, "2025-02": 20.0, "2025-03": 20.0, "2026-01": 5.0, "2026-02": 5.0, "2026-03": 5.0})
    assert ms.change(v, months, 3, ms.PREV) == pytest.approx(15 / 30 - 1)           # 최근 3개월 합 ÷ 앞 3개월 합 − 1
    assert ms.change(v, months, 3, ms.YOY) == pytest.approx(15 / 60 - 1)            # 작년 같은 3개월
    assert ms.change(v, months, 12, ms.YOY) is None                                 # 작년 12개월이 자료 밖
    assert ms.default_basis(months) == ms.YOY and ms.default_basis(months[:12]) == ms.PREV


def test_exit_counts_as_minus_100_and_new_account_waits_two_months():
    from axagent.sectors import index as ix

    months = ["2025-01", "2025-02", "2025-03"]
    v = {"A": {"2025-01": 100, "2025-02": 100, "2025-03": 100}, "B": {"2025-01": 50},          # B는 2월에 끊김
         "C": {"2025-02": 30, "2025-03": 60}}                                               # C는 2월에 새로 옴
    ch = ix.chain(v, months)
    assert ch["returns"]["2025-02"] == pytest.approx(100 / 150 - 1)        # B는 -100%로 들어감, C는 아직 안 들어감
    assert ch["returns"]["2025-03"] == pytest.approx(160 / 130 - 1)        # C는 둘째 달부터


def test_swing_judge_and_small_sample():
    from axagent.sectors import measure as ms

    months = [f"2025-{m:02d}" for m in range(1, 13)] + [f"2026-{m:02d}" for m in range(1, 7)]
    calm = {m: 100.0 for m in months}
    flow = {m: 100.0 for m in months}
    swing, used = ms.usual_swing({**calm, "2025-05": 104.0, "2025-06": 96.0}, flow, months, 3)
    assert swing and used == 12
    assert ms.judge(-0.03, swing, k=2, small=False)["state"] == "범위 안"
    assert ms.judge(-0.5, swing, k=2, small=False)["state"] == "벗어난 하락"
    assert ms.judge(-0.5, swing, k=2, small=True)["state"] == "표본 적음"
    assert ms.is_small({"2026-06": 10.0}, months, unit_price=1.0, min_months=6, min_revenue=1e6)
    v = ms.judge(-0.5, swing, k=2, small=False)
    assert ms.problem_kind(-0.5, 0.0, v, 0.2) == "거래처 문제" and ms.signal(-0.5, v, 0.5) == 1.0
    inside = ms.judge(-0.01, swing, k=2, small=False)
    assert ms.problem_kind(-0.3, -0.29, inside, 0.2) == "시장 문제" and ms.signal(-0.01, inside, 0.5) == 0.0


def test_sum_contrib_matches_change_exactly(demo):
    from axagent.sectors import measure as ms

    db, rid, _ = demo["plain"]
    idx = Store(db).get(rid, "sector_index")
    for n in (1, 3, 6):
        for b in ms.BASES:
            for s in list(idx["sectors"].values()) + [idx["total"]]:
                c, t = ms.sum_contrib(s, idx["months"], n, b), ms.change(s["index"], idx["months"], n, b)
                if t is not None:
                    assert sum(c.values()) == pytest.approx(t, abs=1e-12)


def test_risk_rank_grades():
    from axagent.ui import sector_page

    r = sector_page.risk_rank({f"x{i}": float(i) for i in range(100)}, None)
    assert r["x99"] == (1, "높음") and r["x80"][1] == "중간" and r["x10"][1] == "낮음"



# --------------------------------------------------------------------------- 25부 C: 계절 달력


def test_season_calendar_is_assumption_and_levels_average_one():
    from axagent.sectors import season as sea

    cal = sea.load_calendar()
    assert cal and all(e["source"].startswith("가정") for e in cal)
    lv = sea.assumed_levels("웨딩·예식", "행사·제휴", cal)
    assert sum(lv.values()) / 12 == pytest.approx(1.0)
    assert {m for m, v in lv.items() if v >= sea.PEAK} == {4, 5, 9, 10, 11}
    assert sea.upcoming_months("2026-11-24") == [11, 12, 1]


def test_season_basis_data_then_sector_then_assumption():
    from axagent.sectors import season as sea

    months = [f"{y}-{m:02d}" for y in (2024, 2025) for m in range(1, 13)]
    may = {mm: (150.0 if mm.endswith("-05") else 100.0) for mm in months}
    idx = {"industries": {"A": {"sector": "S", "index": may, "small": False},
                          "B": {"sector": "S", "index": dict(list(may.items())[:12]), "small": False},
                          "C": {"sector": "T", "index": dict(list(may.items())[:12]), "small": False}},
           "sectors": {"S": {"index": may}, "T": {"index": dict(list(may.items())[:12])}}}
    cal = sea.load_calendar()
    a, b, c = (sea.levels_for(x, idx, cal) for x in "ABC")
    assert a["basis"] == "데이터" and a["years"] == 2 and max(a["levels"], key=a["levels"].get) == 5
    assert b["basis"] == "섹터" and c["basis"] == "가정"
    t = sea.timing_from_levels(a["levels"], "2026-11", industry="A", basis=a["basis"], years=a["years"])
    assert t["due"] == "2027-04-28" and t["reason"].startswith("2년 자료로 정함")


def test_watch_list_and_brief_line(demo):
    """29부 기준: 공급 원인이 있거나 작년 대비 하락이 평소 범위 밖, 걸린 돈 큰 순, 거래가 멈춘 곳은 따로."""
    import json

    from axagent.refdata import load_refdata
    from axagent.sectors import season as sea
    from axagent.ui import sector_page

    db, rid, _ = demo["plain"]
    st = Store(db)
    m = sector_page.model(st, rid, 3)
    cal = sea.load_calendar()
    rows = sea.watch_list(m, st, rid, "2026-11-24", cal, th=load_refdata().th)
    live = [r for r in rows if not r["stopped"]]
    assert live and all(any(k in r["why"] for k in ("지도 빨간색", "공급 원인", "평소 범위 밖")) for r in live)
    reds = {a["code"] for a in m["accounts"] if a["state"] == "벗어난 하락"
            and any(r["industry"] == a["industry"] for r in rows)}
    assert reds <= {r["code"] for r in rows}                           # 30부: 지도 빨간 거래처는 목록에도 있음
    assert all(r["peak_month"] in (11, 12, 1) for r in rows)
    money = [r["stake"] for r in live if r["stake_unit"] == "원"]
    assert money == sorted(money, reverse=True)                        # 걸린 돈 큰 순
    units = [r["stake_unit"] for r in live]
    assert units == sorted(units, key=lambda u: u == "매")              # 금액 없는 기기 업종은 뒤
    ans = json.loads((demo["data"] / "answers.json").read_text(encoding="utf-8"))
    stopped = {r["code"] for r in rows if r["stopped"]}
    assert stopped and stopped <= set(ans["planted"]["중간 이탈"])          # 거래 멈춤은 심은 이탈 거래처
    assert len(live) < sea.watch_count_old(m, st, rid, "2026-11-24", cal)  # 예전 기준(하락이면 모두)보다 적음
    one = ans["planted"]["업종은 오르는데 그 거래처만 하락"]
    k024 = next(r for r in rows if r["code"] == one)
    assert "지도 빨간색" in k024["why"]                                  # 지도와 목록이 어긋나지 않음
    assert sea.brief_line(st, rid, one).startswith("다가오는 성수기: 셀프 사진관")
    db_off, rid_off, _ = demo["off"]
    assert sea.brief_line(Store(db_off), rid_off, one) is None        # 섹터 없는 실행은 줄이 없음


def test_spread_tags_and_single_choice():
    from axagent.ui import sector_page as sp

    tags = sp.spread_tags([(100.0, "a"), (99.0, "b"), (130.0, "c")])
    ys = sorted(t[1] for t in tags)
    assert all(b - a >= 4.0 for a, b in zip(ys, ys[1:]))                # 99와 100도 떨어뜨림
    assert {t[0] for t in tags} == {100.0, 99.0, 130.0}                 # 보이는 값은 그대로
    assert sp.ko_month("2025-11") == "25년 11월"


def test_sector_signal_not_in_risk_score_by_default(demo):
    """26부: Olist 검증 '효과 없음'이라 기본은 위험 점수에 넣지 않는다(화면 정보로만)."""
    from axagent.analysis.blindspot import ADJ_LABEL

    db, rid, _ = demo["plain"]
    rows = Store(db).get(rid, "blindspots") or []
    assert rows and not any(ADJ_LABEL in (r.get("signals") or {}) for r in rows)



def test_calendar_shows_csv_peaks_for_camera_retail():
    """30부: 연평균 1 맞춤 뒤 화면 값이 대리점·온라인 2·3·5월 1.1, 12월 1.3."""
    from axagent.sectors import season as sea

    cal = sea.load_calendar()
    for ind in ("대리점·카메라 매장", "온라인 판매처"):
        lv = sea.assumed_levels(ind, "판매 채널", cal)
        shown = {mm: f"{v:.1f}" for mm, v in lv.items()}
        assert [shown[x] for x in (2, 3, 5, 12)] == ["1.1", "1.1", "1.1", "1.3"]
