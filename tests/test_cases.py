"""'어떻게' 추천 두 가지 (11/22 밤 8부). 실제 API는 부르지 않는다(녹화한 응답과 가짜 링크 확인).

통과 기준
- 본문 주소를 링크로 쓴 경우 0건, 열리지 않는 링크 노출 0건
- 거래처 정보가 섞인 검색어가 나간 경우 0건
- 근거 부족, 조사 실패, 가상 모드 표시
- 회사 안 사례 한 줄에 사실 목록 밖 숫자 0건
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace as NS

import pytest

from axagent.cases import groups as gp
from axagent.cases import internal as ic
from axagent.cases import links as lk
from axagent.cases import market as mk
from axagent.llm.providers import parse_web_search

BODY_URL = "https://body-only.example.com/made-up"


def _resp(text: str, cites: list[tuple[str, str]], sources: list[str], calls: int = 1):
    """녹화한 Responses API 응답 모양. 본문에는 모델이 쓴 주소(BODY_URL)를 일부러 넣는다."""
    ann = [NS(type="url_citation", url=u, title=t, start_index=0, end_index=1) for u, t in cites]
    out = [NS(type="web_search_call", action=NS(type="search", sources=[NS(type="url", url=u) for u in sources]))
           for _ in range(calls)]
    out.append(NS(type="message", content=[NS(type="output_text", text=text + f" 자세한 내용은 {BODY_URL} 참고", annotations=ann)]))
    return NS(output=out, usage=None)


def test_links_come_only_from_annotations_sources_and_papers():
    r = parse_web_search(_resp("A사는 배송을 바꿨다", [("https://news.example.com/a", "A사 기사")],
                               ["https://news.example.com/a", "https://www.youtube.com/watch?v=1"], calls=2))
    assert r.calls == 2 and BODY_URL in r.text
    srcs = mk.sources_from([{**r.model_dump(), "query_no": 1}], [{"url": "https://doi.org/10.1/x", "title": "논문", "year": 2020}],
                           "2026-11-22")
    urls = [s["url"] for s in srcs]
    assert BODY_URL not in urls                                   # 본문 주소는 링크가 아님
    assert urls == ["https://news.example.com/a", "https://www.youtube.com/watch?v=1", "https://doi.org/10.1/x"]
    assert [s["kind"] for s in srcs] == ["뉴스", "영상", "논문"] and srcs[0]["origin"] == "url_citation"   # news. 주소는 뉴스


def test_queries_with_account_info_are_dropped():
    banned = mk.banned_terms(codes=["S-101", "B-201"], names=["김가상", "행복사진관가상"], pseudonyms=["상호-01"])
    qs = ["S-101 매출 감소 대응", "행복사진관가상 사례", "photo kiosk supply delay recovery", "상호-01 위기",
          "인화지가 2주째 안 와요 해결", "소모품 공급 지연 극복 사례"]
    kept, dropped = mk.check_queries(qs, banned, ["김가상 사장님 말로는 인화지가 2주째 안 와요"])
    assert kept == ["photo kiosk supply delay recovery", "소모품 공급 지연 극복 사례"]
    assert len(dropped) == 4 and all(d["query"] == "(가림)" for d in dropped)


class _LLM:
    """녹화한 응답으로 답하는 LLM. web_search 응답도 녹화본. 한 줄은 차례로(다시 쓰기)."""

    can_web_search = True

    def __init__(self, *, plan, search, cases, rel, line, review, fail_search=False):
        self.plan, self.search, self.cases, self.rel, self.review = plan, search, cases, rel, review
        self.lines = list(line) if isinstance(line, list) else [line]
        self.fail_search = fail_search
        self.searched: list[str] = []
        self.users: dict[str, list[str]] = {}

    def resolve(self, task, model=None, effort=None):
        return ("gpt-5" if task == "review" else "gpt-5-mini"), None

    def structured(self, schema, *, system, user, task="", run_id=None, use_cache=None, model=None, effort=None):
        self.users.setdefault(task, []).append(user)
        if task == "cases_line":
            return self.lines.pop(0) if len(self.lines) > 1 else self.lines[0]
        return {"cases_plan": self.plan, "cases_extract": self.cases, "cases_relevance": self.rel,
                "cases_review": self.review}[task]

    def web_search(self, *, system, query, task="", run_id=None, use_cache=None, max_tool_calls=None):
        if self.fail_search:
            raise RuntimeError("HTTP 503 서비스 장애")
        self.searched.append(query)
        self.max_tool_calls = getattr(self, "max_tool_calls", []) + [max_tool_calls]
        return self.search


S1_TEXT = "한국식품은 2021년 원료 공급이 늦어지자 대리점마다 주 1회 재고를 물어 부족분을 미리 보냈다. 그 뒤 결품이 절반으로 줄었다."
S2_TEXT = "Acme Foods began weekly stock calls with its distributors in 2021 and cut stockouts by 30 percent."
S3_TEXT = "솔루션사 고객 사례: 우리 재고 앱을 쓴 가나유통은 재고 알림으로 결품을 줄였습니다."
S5_TEXT = "Beta Retail reduced late deliveries in 2010 by moving to a two-week reorder cycle with suppliers."


def _search():
    text = (f"{S1_TEXT} ([한국식품 기사](https://news.example.com/1))\n{S2_TEXT} ([Acme](https://www.reuters.com/acme))\n"
            f"{S3_TEXT} ([고객 사례](https://solution.example.com/customers/gana))")
    cites = []
    for url, title, head in (("https://news.example.com/1", "한국식품 기사", S1_TEXT), ("https://www.reuters.com/acme", "Acme", S2_TEXT),
                             ("https://solution.example.com/customers/gana", "고객 사례", S3_TEXT)):
        i = text.index(head) + len(head) + 1
        cites.append(NS(type="url_citation", url=url, title=title, start_index=i, end_index=i + 5))
    out = [NS(type="web_search_call", action=NS(type="search", sources=[NS(type="url", url="https://c.example.com/3")]))]
    out.append(NS(type="message", content=[NS(type="output_text", text=text + f" 자세한 내용은 {BODY_URL} 참고", annotations=cites)]))
    return parse_web_search(NS(output=out, usage=None)).model_dump()


def _case(src, company, action_quote, result="결품 감소", year="2021", action="주 1회 재고 확인"):
    return mk.CaseItem(source_id=src, company=company, industry="식품", year=year, crisis="공급 지연", action=action,
                       action_quote=action_quote, result=result)


def _recorded(**over):
    kw = dict(
        plan=mk.SearchPlan(crisis_types=[mk.CrisisType(name="공급 지연", description="소모품이 늦게 옴")],
                           queries_ko=["소모품 공급 지연 극복 사례", "S-101 대응"], queries_en=["supply delay recovery case"],
                           queries_academic=["supply chain disruption recovery"]),
        search=_search(),
        cases=mk.CaseList(
            cases=[_case("S1", "한국식품", "대리점마다 주 1회 재고를 물어 부족분을 미리 보냈다"),
                   _case("S2", "Acme Foods", "began weekly stock calls with its distributors", year="2021"),
                   _case("S3", "가나유통", "재고 알림으로 결품을 줄였습니다"),
                   _case("S2", "없는회사", "began weekly stock calls with its distributors"),          # 회사 이름이 글에 없음
                   _case("S1", "한국식품", "매일 전화를 돌렸다"),                                         # 한 일 문장이 글에 없음
                   _case("S1", "한국식품", "대리점마다 주 1회 재고를 물어 부족분을 미리 보냈다", result="")],  # 결과 빈 칸
            sources=[mk.SourceNote(source_id="S1", kind="뉴스", publisher="뉴스", korean=True, year="2021"),
                     mk.SourceNote(source_id="S2", kind="뉴스", publisher="Reuters", korean=False, year="2021"),
                     mk.SourceNote(source_id="S3", kind="업체 홍보 글", publisher="솔루션사", korean=True, year="2023")]),
        rel=mk.RelevanceList(items=[
            mk.RelevanceItem(target_check="같은 대상", same_target=True, case_no=1, score=5, reason="같은 위기, 대리점", quote="원료 공급이 늦어지자 대리점마다 주 1회 재고를 물어"),
            mk.RelevanceItem(target_check="같은 대상", same_target=True, case_no=2, score=4, reason="같은 위기", quote="weekly stock calls with its distributors"),
            mk.RelevanceItem(target_check="같은 대상", same_target=True, case_no=3, score=3, reason="비슷함", quote="재고 알림으로 결품을 줄였습니다")]),
        line=[mk.OneLine(line="공급망 리스크 완화 방안 체계화", source_ids=["S1"]),
              mk.OneLine(line="대리점마다 재고를 묻고 모자란 소모품을 미리 보내 두기", source_ids=["S1", "S2"])],
        review=mk.CaseReview(verdict="통과", reason="뒷받침됨"))
    kw.update(over)
    return _LLM(**kw)


GROUP = {"gid": "G-abc123", "key": "C10 소모품 공급 지연", "unit": "원인", "customer_type": "키오스크와 사진관",
         "types": {"키오스크와 사진관": 3}, "cause": "C10", "cause_name": "소모품 공급 지연", "sales_change": -0.3,
         "freq_change": -0.2, "months": "2026-01~03 대비 2026-04~06", "members": ["S-101", "S-103", "S-105"]}
PAGES = {"https://news.example.com/1": S1_TEXT, "https://www.reuters.com/acme": S2_TEXT,
         "https://solution.example.com/customers/gana": S3_TEXT, "https://c.example.com/3": ""}


def _links(states: dict[str, str], pages: dict[str, str] | None = None):
    pages = PAGES if pages is None else pages

    def check(url):
        st = states.get(url, lk.OPEN)
        return {"url": url, "status": 200 if st == lk.OPEN else 403 if st == lk.UNVERIFIED else 404, "final_url": url,
                "title": "t", "state": st, "text": pages.get(url, "") if st == lk.OPEN else ""}
    return check


def test_investigate_quality_path_grounded_cases_evidence_lines_and_plain_line():
    """17부: 사례는 출처 글에 회사 이름과 한 일 문장이 그대로 있을 때만, 근거 줄은 '회사(업종, 연도) · 한 일 · 결과'와 링크,
    한 줄은 명사 쌓기 검사에 걸리면 다시 쓴다. 업체 홍보 글은 표시한다."""
    llm = _recorded()
    banned = mk.banned_terms(codes=["S-101"], names=[], pseudonyms=[])
    out = mk.investigate(GROUP, llm=llm, run_id="r", guard=None, banned=banned, responses=[], papers=False,
                         check_link=_links({}), today=date(2026, 11, 22))
    assert out["status"] == mk.FOUND, out["notes"]
    assert out["dropped_queries"] and all("S-101" not in q for q in llm.searched)       # 거래처 코드 검색어는 나가지 않음
    assert llm.searched[0].endswith("검색어: 소모품 공급 지연 극복 사례")               # 한국어 검색어 먼저
    whys = sorted(d["why"] for d in out["dropped_cases"])
    assert len(whys) == 3 and any("회사 이름" in w for w in whys) and any("한 일 문장" in w for w in whys) \
        and any("빈 칸" in w for w in whys)
    assert [r["problems"] == [] for r in out["rewrites"]] == [False, True]               # 첫 줄은 명사 쌓기로 다시 씀
    assert out["line"]["text"] == "대리점마다 재고를 묻고 모자란 소모품을 미리 보내 두기"
    ev = out["evidence"]
    assert [e["source_id"] for e in ev][:1] == ["S1"]                                   # 한국 출처가 먼저
    assert ev[0]["text"] == "한국식품(식품, 2021) · 주 1회 재고 확인 · 결품 감소" and ev[0]["url"] == "https://news.example.com/1"
    promo = next(e for e in ev if e["source_id"] == "S3")
    assert promo["kind"] == mk.PROMO and promo["grade"] == 3 and mk.PROMO in promo["labels"]
    assert "본문 일부: " + S1_TEXT[:20] in llm.users["cases_extract"][0]                 # 사례 뽑기에 출처의 실제 글을 넣음
    assert all(s["url"] != BODY_URL for s in out["sources"])


def test_relevance_quote_must_be_in_source_text_and_promo_only_is_hidden():
    bad = _recorded(rel=mk.RelevanceList(items=[mk.RelevanceItem(target_check="같은 대상", same_target=True, case_no=i, score=5, reason="", quote="출처에 없는 문장")
                                                for i in (1, 2, 3)]))
    out = mk.investigate(GROUP, llm=bad, run_id="r", guard=None, banned=[], responses=[], papers=False, check_link=_links({}))
    assert out["status"] == mk.WEAK and out["line"] is None and all(c["relevance"] == 0 for c in out["cases"])
    promo_only = _recorded(cases=mk.CaseList(
        cases=[_case("S3", "가나유통", "재고 알림으로 결품을 줄였습니다"), _case("S4", "다라상사", "재고 알림")],
        sources=[mk.SourceNote(source_id="S3", kind="업체 홍보 글", publisher="", korean=True, year="")]))
    search = _search()
    pages = {**PAGES, "https://c.example.com/3": "솔루션 고객 사례: 우리 앱을 쓴 다라상사는 재고 알림으로 결품을 줄였다."}
    promo_only.search = search
    promo_only.cases.sources.append(mk.SourceNote(source_id="S4", kind="업체 홍보 글", publisher="", korean=True, year=""))
    promo_only.rel = mk.RelevanceList(items=[mk.RelevanceItem(target_check="같은 대상", same_target=True, case_no=1, score=4, reason="", quote="재고 알림으로 결품을 줄였습니다"),
                                             mk.RelevanceItem(target_check="같은 대상", same_target=True, case_no=2, score=4, reason="", quote="재고 알림으로 결품을 줄였다")])
    out = mk.investigate(GROUP, llm=promo_only, run_id="r", guard=None, banned=[], responses=[], papers=False,
                         check_link=_links({}, pages))
    assert out["status"] == mk.WEAK and out["line"]["hidden"] and mk.PROMO_ONLY in out["notes"]


def test_weak_when_fewer_than_two_evidence_or_review_rejects_or_line_never_passes():
    rej = _recorded(review=mk.CaseReview(verdict="반려", reason="과장"))
    out = mk.investigate(GROUP, llm=rej, run_id="r", guard=None, banned=[], responses=[], papers=False, check_link=_links({}))
    assert out["status"] == mk.WEAK and out["line"]["hidden"] and "반려" in " ".join(out["notes"])
    broken = _recorded()
    out = mk.investigate(GROUP, llm=broken, run_id="r", guard=None, banned=[], responses=[], papers=False,
                         check_link=_links({"https://news.example.com/1": lk.BROKEN, "https://www.reuters.com/acme": lk.BROKEN}))
    assert out["status"] == mk.WEAK                                   # 링크가 열리는 근거가 1건뿐
    nouny = _recorded(line=[mk.OneLine(line="공급망 리스크 완화 방안 체계화", source_ids=[])])
    out = mk.investigate(GROUP, llm=nouny, run_id="r", guard=None, banned=[], responses=[], papers=False, check_link=_links({}))
    assert out["status"] == mk.WEAK and out["line"]["hidden"] and len(out["rewrites"]) == 3


def test_line_problems_catch_nouny_words_example_copy_and_non_action():
    assert mk.line_problems("대리점마다 재고를 묻고 모자란 소모품을 미리 보내 두기") == []
    assert any("명사" in p for p in mk.line_problems("행사 수요 감소 대응 방안 다각화와 고도화 추진하기"))
    assert any("예시" in p for p in mk.line_problems(mk.EXAMPLE_LINE))
    assert any("-기" in p for p in mk.line_problems("거래처마다 재고를 물어보는 것이 좋습니다"))
    assert any("-기" in p for p in mk.line_problems("제휴 행사 일정 확인해 이동형 프린터 현장 투입 요청…하기"))   # 17부 실제 시험
    assert any("시작함" in p for p in mk.line_problems("영업 담당이 이번 주에 행사 일정을 묻고 필름을 보내 두기"))
    assert any("길이" in p for p in mk.line_problems("재고 묻기"))


def test_kind_and_grade_rules():
    assert mk.final_kind("https://www.hankyung.com/article/1", mk.PROMO) == mk.NEWS        # 뉴스 주소는 모델 판단보다 먼저
    assert mk.final_kind("https://doi.org/10.1/x") == mk.PAPER
    assert mk.final_kind("https://dart.fss.or.kr/x") == mk.REPORT
    assert mk.final_kind("https://www.hbs.edu/faculty/case") == mk.SCHOOL
    assert mk.final_kind("https://blog.naver.com/a/1") == mk.BLOG and mk.grade_of(mk.BLOG) == 2
    assert mk.final_kind("https://vendor.example.com/customers/acme") == mk.PROMO and mk.grade_of(mk.PROMO) == 3
    assert mk.final_kind("https://vendor.example.com/about", mk.PROMO) == mk.PROMO
    assert mk.final_kind("https://unknown.example.com/x", "") == mk.OTHER_KIND and mk.grade_of(mk.OTHER_KIND) == 3


def test_pick_evidence_recent_and_korean_first_old_last():
    def c(src, grade=1, rel=4, korean=False, old=False):
        return {"source_id": src, "grade": grade, "relevance": rel, "korean": korean, "old": old}
    ev = mk.pick_evidence([c("S1", rel=5), c("S2", rel=5), c("S3", rel=4), c("S4", grade=2, korean=True, old=True)])
    assert [e["source_id"] for e in ev] == ["S1", "S2", "S4"]          # 한국 출처를 하나 넣고, 오래된 사례는 끝
    ev = mk.pick_evidence([c("S1", old=True, rel=5), c("S2", rel=3), c("S3", grade=2, korean=True)])
    assert [e["source_id"] for e in ev] == ["S3", "S2", "S1"]


def test_virtual_mode_does_not_search_or_make_links():
    out = mk.investigate(GROUP, llm=NS(can_web_search=False), run_id="r", guard=None, banned=[], responses=[])
    assert out["status"] == mk.VIRTUAL and out["sources"] == [] and mk.visible_sources(out) == []


def test_search_failure_marks_only_that_group_failed(tmp_path):
    from axagent.analysis.blindspot import BlindSpotRules
    from axagent.cases.step import run_cases
    from axagent.refdata import load_refdata

    ref = load_refdata()
    rows = [{"code": f"K-{i}", "customer_type": "키오스크와 사진관", "metric_change": -0.4} for i in range(4)]
    causes = [{"customer_code": f"K-{i}", "kind": "자유응답", "item_id": f"t{i}", "codes": [{"code": "C10"}]} for i in range(4)]
    arts = {"blindspots": rows, "cause_codes": causes, "table:customers": [], "train:orders": []}
    out = run_cases(store=None, run_id="r", get=arts.get, llm=_recorded(fail_search=True), ref=ref,
                    rules=BlindSpotRules.from_ref(ref))
    gid = out["investigate"][0]
    assert out["market"][gid]["status"] == mk.FAILED and "503" in out["market"][gid]["notes"][0]


def test_internal_line_numbers_must_come_from_facts():
    facts = [{"change": "주문 빈도가 하락 전의 90% 이상으로 돌아옴", "recovered": [4, 5], "not_recovered": [1, 7], "diff": 0.66}]
    assert ic.numbers_ok("회복한 5곳 중 4곳에서 주문 빈도가 돌아옴(80%)", facts)[0]
    ok, bad = ic.numbers_ok("회복한 곳 70%에서 주문이 3배 늘어남", facts)
    assert not ok and bad == ["70", "3"]
    assert ic.numbers_ok(ic.template_line(facts), facts)[0]


def test_groups_merge_small_and_cap():
    rows = ([{"code": f"A{i}", "customer_type": "키오스크와 사진관", "metric_change": -0.5} for i in range(4)]
            + [{"code": f"B{i}", "customer_type": "기업과 제휴처", "metric_change": -0.3} for i in range(2)]
            + [{"code": "P1", "customer_type": "개인 고객", "metric_change": -0.9},
               {"code": "OK", "customer_type": "키오스크와 사진관", "metric_change": 0.1}])
    causes = [{"customer_code": f"A{i}", "kind": "자유응답", "item_id": str(i), "codes": [{"code": "C10"}]} for i in range(4)]
    g = gp.build_groups(rows, causes, [], [], drop=0.1, codebook={"C10": "소모품 공급 지연"}, min_size=3, cap=8)
    keys = {x["key"]: x for x in g["groups"]}
    assert g["declining"] == 6                                       # 개인 고객과 오르는 곳은 뺌
    assert "C10 소모품 공급 지연" in keys and keys["C10 소모품 공급 지연"]["investigate"]
    other = next(x for x in g["groups"] if x["cause"] == gp.OTHER)
    assert other["n"] == 2 and not other["investigate"]
    capped = gp.build_groups(rows, causes, [], [], drop=0.1, codebook={}, min_size=1, cap=1)
    assert len(capped["investigate"]) == 1


def test_groups_by_cause_across_types():
    """11/22 16부: 묶음은 원인 단위. 떨어진 거래처가 적고 유형이 달라도 같은 원인이면 한 묶음, 1곳이어도 조사한다.
    원인 코드가 없는 곳('원인 미확인')은 같은 위기의 사례를 찾을 수 없어 조사하지 않는다."""
    rows = [{"code": "K1", "customer_type": "키오스크와 사진관", "metric_change": -0.4},
            {"code": "B1", "customer_type": "기업과 제휴처", "metric_change": -0.2},
            {"code": "B2", "customer_type": "기업과 제휴처", "metric_change": -0.3},
            {"code": "N1", "customer_type": "기업과 제휴처", "metric_change": -0.5}]
    causes = [{"customer_code": c, "kind": "자유응답", "item_id": c, "codes": [{"code": code}]}
              for c, code in (("K1", "C10"), ("B1", "C10"), ("B2", "C07"))]
    g = gp.build_groups(rows, causes, [], [], drop=0.1, codebook={"C10": "소모품 공급 지연", "C07": "행사 중 필름 부족"},
                        min_size=1, cap=8)
    keys = {x["key"]: x for x in g["groups"]}
    c10 = keys["C10 소모품 공급 지연"]
    assert c10["unit"] == gp.CAUSE_UNIT and c10["members"] == ["B1", "K1"] and c10["investigate"]
    assert c10["types"] == {"기업과 제휴처": 1, "키오스크와 사진관": 1}
    assert keys["C07 행사 중 필름 부족"]["investigate"] and keys["C07 행사 중 필름 부족"]["customer_type"] == "기업과 제휴처"
    assert not keys[gp.NO_CAUSE]["investigate"] and "원인 코드" in keys[gp.NO_CAUSE]["why"]
    assert set(g["investigate"]) == {c10["gid"], keys["C07 행사 중 필름 부족"]["gid"]}


def test_recovery_events_and_comparison():
    """하락 뒤 2분기 안에 90%로 돌아온 곳은 회복. 회복한 곳에서 주문 빈도가 돌아온 비율이 높게 나온다."""
    from axagent.analysis import risk as rk

    orders = []
    for i in range(12):
        code, rec = f"K-{i:02d}", i < 6
        for m in range(1, 25):
            month = f"{2024 + (m - 1) // 12}-{(m - 1) % 12 + 1:02d}"
            low = 7 <= m <= 9 or (not rec and m >= 7)
            n = 1 if low else 3
            for d in range(n):
                orders.append({"customer_code": code, "order_date": f"{month}-{5 + 7 * d:02d}", "item": "인화지", "amount": 100})
        for m in range(1, 25):                                           # 다른 거래처 흐름(시장)은 평평
            pass
    flat = [{"customer_code": f"F-{j}", "order_date": f"{2024 + (m - 1) // 12}-{(m - 1) % 12 + 1:02d}-10", "item": "x",
             "amount": 300} for j in range(20) for m in range(1, 25)]
    sales = rk.sales_data(orders + flat)
    types = {c: "키오스크와 사진관" for c in sales.monthly}
    events, st = ic.drop_events(sales, sorted(sales.monthly), types, drop=0.1)
    ev = {e.code: e for e in events}
    assert sum(e.recovered for e in events if e.code.startswith("K")) == 6 and not ev["K-07"].recovered
    cmp = ic.compare([e for e in events if e.code.startswith("K")], orders + flat, [])
    top = cmp["facts"][0]
    assert top["change"] == ic.FEATURES[0] and top["recovered"] == [6, 6] and top["not_recovered"][0] == 0


def _ev(code, ctype, cause, band):
    from datetime import date as _d

    e = ic.Event(code=code, ctype=ctype, t=_d(2025, 1, 1), pre=100.0, change=-0.3, recovered=False, tercile=1, band=band)
    return e, cause


def test_internal_comparison_widens_step_by_step():
    """16부: 비교 거래처는 같은 유형·같은 원인 → 5곳 미만이면 같은 원인만 → 그래도 5곳 미만이면 같은 유형만. 넓힌 단계를 남긴다."""
    from axagent.analysis import risk as rk

    band = ic.band_of(-0.3)
    g = {"gid": "G-1", "members": ["M1"], "types": {"키오스크와 사진관": 1}, "cause": "C10", "sales_change": -0.3}
    evs = [_ev(f"K{i}", "키오스크와 사진관", "C10", band) for i in range(2)] \
        + [_ev(f"B{i}", "기업과 제휴처", "C10", band) for i in range(2)] + [_ev(f"X{i}", "키오스크와 사진관", "C11", band) for i in range(1)]
    events, causes = [e for e, _ in evs], {e.code: c for e, c in evs}
    out = ic.for_group(g, events, [], [], sales=rk.Sales(), t=None, causes=causes)
    assert out["status"] == ic.FEW and out["step"] == 3 and [s["n"] for s in out["steps"]] == [2, 4, 3]
    assert out["steps"][1]["basis"].startswith("같은 원인")


def test_groups_breakdown_and_no_decline_guidance(tmp_path):
    rows = [{"code": "K1", "customer_type": "키오스크와 사진관", "metric_change": -0.4},
            {"code": "B1", "customer_type": "기업과 제휴처", "metric_change": -0.2}]
    causes = [{"customer_code": c, "kind": "자유응답", "item_id": c, "codes": [{"code": "C10"}]} for c in ("K1", "B1")]
    g = gp.build_groups(rows, causes, [{"customer_code": "K1", "region": "서울 강남"}, {"customer_code": "B1", "region": "부산"}], [],
                        drop=0.1, codebook={"C10": "소모품 공급 지연"}, min_size=1)
    bd = g["groups"][0]["breakdown"]
    assert {(b["단위"], b["값"], b["거래처"]) for b in bd} == {("고객 유형", "키오스크와 사진관", 1), ("고객 유형", "기업과 제휴처", 1),
                                                           ("지역", "서울", 1), ("지역", "부산", 1)}
    none = gp.build_groups([{"code": "K1", "customer_type": "키오스크와 사진관", "metric_change": 0.1}], [], [], [], drop=0.1,
                           codebook={}, min_size=1)
    assert none["declining"] == 0 and none["groups"] == []
    from axagent.state import Store
    from axagent.ui import fit

    store = Store(tmp_path / "s.sqlite")
    a, b = store.create_run("survey", {}), store.create_run("survey", {})
    store.put(a, "breakthrough", none, step="breakthrough")
    store.put(b, "breakthrough", {**g, "market": {}}, step="breakthrough")
    s = fit.check(store, a, "breakthrough", [a, b])
    assert s and s["best"] == b and s["why_now"] == gp.NO_DECLINE


def test_search_calls_capped_per_cause_and_promo_only_reference():
    """17부 후속: 원인 하나당 web_search 호출 최대 6번(요청마다 남은 횟수를 max_tool_calls로), 학술 검색어는 OpenAlex에 따로.
    업체 홍보 글만 있으면 한 줄을 만들지 않고 '업체 홍보 글만 있어 한 줄을 만들지 않음'과 함께 참고로 남긴다."""
    search = dict(_search())
    search["calls"] = 4                                    # 한 요청이 검색을 4번 함
    llm = _recorded(search=search)
    asked = []
    out = mk.investigate(GROUP, llm=llm, run_id="r", guard=None, banned=[], responses=[], papers=True,
                         openalex_fn=lambda q: asked.append(q) or [], check_link=_links({}))
    assert llm.max_tool_calls == [6, 2] and out["search_calls"] == 8 - 0 and "검색 호출 상한" in " ".join(out["notes"])
    assert asked == ["supply chain disruption recovery"]
    promo = _recorded(cases=mk.CaseList(
        cases=[_case("S3", "가나유통", "재고 알림으로 결품을 줄였습니다")],
        sources=[mk.SourceNote(source_id="S3", kind="업체 홍보 글", publisher="", korean=True, year="")]))
    promo.rel = mk.RelevanceList(items=[mk.RelevanceItem(target_check="같은 대상", same_target=True, case_no=1, score=4, reason="", quote="재고 알림으로 결품을 줄였습니다")])
    pages = {**PAGES, "https://c.example.com/3": "다른 솔루션 고객 사례: 다라상사는 재고 알림으로 결품을 줄였다."}
    promo.cases.cases.append(_case("S4", "다라상사", "재고 알림으로 결품을 줄였다"))
    promo.cases.sources.append(mk.SourceNote(source_id="S4", kind="업체 홍보 글", publisher="", korean=True, year=""))
    promo.rel.items.append(mk.RelevanceItem(target_check="같은 대상", same_target=True, case_no=2, score=4, reason="", quote="재고 알림으로 결품을 줄였다"))
    out = mk.investigate(GROUP, llm=promo, run_id="r", guard=None, banned=[], responses=[], papers=False,
                         check_link=_links({}, pages))
    assert out["status"] == mk.WEAK and out.get("promo_only") and mk.PROMO_ONLY in out["notes"] and len(out["evidence"]) == 2
    assert "cases_line" not in promo.users                 # 한 줄은 부르지 않음


def test_cost_cap_per_cause_stops_before_expensive_call():
    class Spending(_LLM):
        def __init__(self, **kw):
            super().__init__(**kw)
            self.cost = 0.0

        def spent(self, run_id):
            return 0, self.cost

        def web_search(self, **kw):
            self.cost += 0.12                               # 검색 한 번에 0.12달러(비싼 검색)
            return super().web_search(**kw)

    base = _recorded()
    llm = Spending(plan=base.plan, search=base.search, cases=base.cases, rel=base.rel, line=base.lines, review=base.review)
    out = mk.investigate(GROUP, llm=llm, run_id="r", guard=None, banned=[], responses=[], papers=False, check_link=_links({}),
                         cost_cap=0.25)
    assert out["status"] != mk.FOUND and "원인당 비용 상한" in " ".join(out["notes"]) and len(llm.searched) == 2
    assert "cases_relevance" not in llm.users


def test_same_word_different_target_scores_zero_and_plain_reason():
    """19부: 낱말만 같고 다른 대상(농업용 필름 등)을 가리키는 사례는 검토 모델이 한 줄로 확인하고 0점. 한 줄을 만들지 않은 이유는
    쉬운 한 줄(내부 표현은 조사 기록에만). 관련도 지시문에 우리 제품과 고객을 넣는다."""
    llm = _recorded(rel=mk.RelevanceList(items=[
        mk.RelevanceItem(target_check="농업용 비닐 필름이라 사진 필름과 다른 대상", same_target=False, case_no=1, score=5,
                         reason="같은 위기", quote="원료 공급이 늦어지자 대리점마다 주 1회 재고를 물어"),
        mk.RelevanceItem(target_check="같은 대상", same_target=True, case_no=2, score=4, reason="같은 위기",
                         quote="weekly stock calls with its distributors"),
        mk.RelevanceItem(target_check="같은 대상", same_target=True, case_no=3, score=2, reason="홍보", quote="")]))
    out = mk.investigate(GROUP, llm=llm, run_id="r", guard=None, banned=[], responses=[], papers=False, check_link=_links({}))
    first = next(c for c in out["cases"] if c["source_id"] == "S1" and c["company"] == "한국식품")
    assert first["relevance"] == 0 and "다른 대상" in first["relevance_reason"]
    assert out["status"] == mk.WEAK and len(out["evidence"]) == 1
    assert mk.plain_reason(out) == "관련 있는 사례가 1건뿐이라 한 줄을 만들지 않음"
    assert "검색 호출" not in mk.plain_reason(out) and "관련도" not in mk.plain_reason(out)
    assert mk.OUR_PRODUCT in llm.users["cases_relevance"][0]
    assert mk.plain_reason({"notes": ["근거 사례가 0건(2건 미만: …)"], "evidence": []}) == "관련 있는 사례를 찾지 못해 한 줄을 만들지 않음"


def test_industry_tag_self_same_other():
    """19부: 사례마다 '자사'(후지필름), '같은 업종'(사진·영상·인쇄), '다른 업종'. 저장된 사례에도 회사 이름과 업종 글로 붙인다."""
    assert mk.industry_tag("FUJIFILM Holdings", "사진·이미징 → 헬스케어·첨단소재 전환") == mk.SELF
    assert mk.industry_tag("Eastman Kodak Company", "Imaging/Photographic/Technology") == mk.SAME_INDUSTRY
    assert mk.industry_tag("Caxton and CTP Publishers and Printers Limited", "Publishing/Printing") == mk.SAME_INDUSTRY
    assert mk.industry_tag("농림축산식품부", "농업") == mk.OTHER_INDUSTRY
    assert mk.industry_tag("신라호텔", "호텔") == mk.OTHER_INDUSTRY
    assert mk.industry_tag("Massimo Group", "도매·유통(리테일 채널)") == mk.OTHER_INDUSTRY
