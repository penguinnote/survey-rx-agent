"""화면 테마와 새 홈 (11/21). SVG 만드는 순수 함수의 값 반영, 빈 상태, 특수문자 이스케이프, unsafe_allow_html 사용처,
홈 화면 AppTest(실행 J 앞당기기 전과 후, 실행 I)."""

from __future__ import annotations

import ast
import importlib.util
import re
import tomllib
from html.parser import HTMLParser
from pathlib import Path

import pytest

from axagent.ui import home_cards as hc
from axagent.ui import theme

SRC = Path(__file__).resolve().parents[1] / "src" / "axagent"
BAD = ["<script>alert(1)</script>", '"><img src=x onerror=alert(1)>', "</svg><b>x</b>", "A&B \"상회\" '점'"]
SAFE_TAGS = {"div", "span", "svg", "defs", "lineargradient", "stop", "path", "circle", "rect", "line", "text", "title", "g"}


class Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[str] = []
        self.attrs: list[tuple[str, str | None]] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs += attrs


def parse(markup: str) -> Tags:
    p = Tags()
    p.feed(markup)
    return p


def assert_safe(markup: str) -> None:
    p = parse(markup)
    assert set(p.tags) <= SAFE_TAGS, set(p.tags) - SAFE_TAGS
    assert not any(k.startswith("on") for k, _ in p.attrs)                   # onerror 같은 속성이 생기지 않음
    for raw in ("<script", "<img", "</svg><b>", "<b>"):
        assert raw not in markup
    assert "\n" not in markup                                                # 한 덩어리(빈 줄, 들여쓰기 없음)


# --------------------------------------------------------------------------- 순수 함수


def _cx(markup: str) -> float:
    return float(re.search(r'<circle cx="([\d.]+)"', markup).group(1))


def test_gauge_reflects_value_and_lines():
    out = hc.gauge(0.97, upper=1.2, low=0.8, high=0.95, vs_base=0.041, to_goal=1_200_000, uid="t")
    assert "97%" in out and "▲ 4.1%" in out and "조치하지 않으면 대비" in out
    assert "▼ 120만 원" in out and "목표까지" in out and "120%" in out
    assert 'id="t-bad"' in out and 'id="t-good"' in out and "linearGradient" in out
    lo, hi = hc.gauge(0.5, vs_base=-0.02, to_goal=-30_000), hc.gauge(1.1, vs_base=None, to_goal=None)
    assert _cx(lo) < _cx(hi)                                                 # 값이 클수록 오른쪽
    assert "▼ 2.0%" in lo and "▲ 3만 원" in lo and "목표 넘음" in lo
    assert "▲" not in hi and "▼" not in hi
    over = hc.gauge(1.5, upper=1.2)
    assert "150%" in over and _cx(over) == pytest.approx(_cx(hc.gauge(1.2, upper=1.2)))   # 상한에서 멈춤
    assert_safe(out)


def test_gauge_empty_shows_reason_not_numbers():
    out = hc.gauge(None, empty="승인 ② 전입니다")
    assert hc.EMPTY in out and "승인 ② 전입니다" in out
    assert "%</text>" not in out and "<circle" not in out


def _rows(virtual: bool):
    rows = []
    for i, m in enumerate(["2026-01", "2026-02", "2026-03", "2026-04", "2026-05"]):
        future = i > 2
        r = {"month": m, "virtual": virtual and future, "actual": None if (future and not virtual) else 590_000 + i * 1e4,
             "expected": None, "baseline": None, "low": None, "high": None}
        if i >= 2:
            r.update(expected=600_000 + i * 2e4, baseline=600_000 - i * 1e4, low=580_000 + i * 1e4, high=620_000 + i * 3e4)
        if virtual and i == 4:
            r["actual"] = 500_000                                            # 기대보다 낮아짐
        rows.append(r)
    return rows


def test_flow_values_virtual_region_and_red_segment():
    before = hc.flow(_rows(False), "2026-03", uid="f1")
    assert "가상 결과 예시" not in before.split("</div>", 1)[1]               # 범례 뒤 그래프에 가상 구간 없음
    # 값 글자는 오늘 점과 가상 결과의 실제 점, 끝 값에만. 소수 첫째 자리(11/21 3부 C)
    assert ">61.0<" in before and ">59.0<" not in before and ">60.0<" not in before and "오늘 2026-03" in before
    assert "68.0 처방하면 기대 · 조치하지 않으면 대비 +21.4%" in before and "56.0 조치하지 않으면" in before
    assert theme.COLORS["red"] not in before.split("</div>", 1)[1]
    after = hc.flow(_rows(True), "2026-03", uid="f2")
    assert "가상 결과 예시" in after and hc.VIRTUAL_FILL in after
    assert f'stroke="{theme.COLORS["red"]}"' in after and ">50.0<" in after and ">62.0<" in after   # 가상 실제 점의 값
    assert ">59.0<" not in after
    assert "stroke-dasharray=\"5 4\"" in after                             # 조치하지 않으면은 점선
    assert_safe(after)
    assert "그릴 수 없습니다" in hc.flow([], None)


def test_monotone_curve_passes_through_points_without_overshoot():
    pts = [(0, 10), (10, 20), (20, 20), (30, 5)]
    segs = hc.monotone(pts)
    assert [s[0] for s in segs] + [segs[-1][3]] == pts
    for (a, c1, c2, b) in segs:                                              # 조절점이 두 점 사이 높이를 넘지 않음
        lo, hi = min(a[1], b[1]), max(a[1], b[1])
        assert lo - 1e-9 <= c1[1] <= hi + 1e-9 and lo - 1e-9 <= c2[1] <= hi + 1e-9


def test_type_goals_values_and_empty():
    out = hc.type_goals([{"name": "전체", "goal": {"value": 0.97, "actual": 970_000, "target": 1_000_000}, "why": ""},
                         {"name": "개인 고객", "goal": {"value": 1.05, "actual": 1_050_000, "target": 1_000_000}, "why": ""},
                         {"name": "기업과 제휴처", "goal": None, "why": "매출 자료 없음"}])
    assert "97%" in out and "▼ 3만 원" in out and "105%" in out and "▲ 5만 원" in out
    assert hc.EMPTY in out and "매출 자료 없음" in out
    assert theme.COLORS["bad_text"] in out and theme.COLORS["good_text"] in out


def test_donuts_counts_and_empty():
    st = {"승인": 3, "확인 필요": 1, "반려": 0, "담당자 넘김": 2, "실행": 4, "승인 전 제안": 0, "한도 초과 보류": 1}
    out = hc.status_donut(st, ("승인", "확인 필요", "반려", "담당자 넘김", "실행"), ("승인 전 제안", "한도 초과 보류"))
    assert "11건" in out and "한도 초과 보류" in out and "승인 전 제안" not in out
    assert "반려" not in out and "0건" not in out                            # 0건은 범례에서 뺌(11/21 3부 C)
    assert out.count('stroke-dasharray') == 5                                # 0건은 고리 조각을 그리지 않음
    c = hc.cause_donut({"rows": [{"code": "C03", "name": "필름 값 부담", "value": 60.0, "share": 0.6},
                                 {"code": "", "name": "기타", "value": 40.0, "share": 0.4}], "total": 100.0})
    assert "60%" in c and "40%" in c and "필름 값 부담" in c
    assert "남은 기회 없음" in hc.cause_donut({"rows": [], "total": 0})
    one = hc.cause_donut({"rows": [{"code": "C10", "name": "공급 지연", "value": 31_000.0, "share": 1.0}], "total": 31_000.0})
    assert "<svg" not in one and "남은 기회 원인 ·" in one and "공급 지연" in one and "3.1만 원" in one   # 한 조각은 한 줄
    st1 = hc.status_donut({"승인": 3}, ("승인", "확인 필요"), ())
    assert "<svg" not in st1 and "처방 상태 ·" in st1 and "3건" in st1


def test_voices_clip_and_empty():
    long = "가" * 80
    out = hc.voices([{"type": "개인 고객", "quote": long, "who": "개인 고객", "tag": "필름 값 부담"}])
    assert "가" * 59 + "…" in out and "가" * 61 not in out
    assert hc.NO_QUOTE in hc.voices([{"type": "개인 고객", "quote": None}])


def test_escape_everywhere():
    b = " ".join(BAD)
    pieces = [
        hc.voices([{"type": t, "quote": t, "who": t, "tag": t} for t in BAD]),
        hc.type_goals([{"name": t, "goal": None, "why": t} for t in BAD]),
        hc.cause_donut({"rows": [{"code": t, "name": t, "value": 1.0, "share": 0.25} for t in BAD], "total": 4.0}),
        hc.donut([{"name": t, "value": 1, "color": t, "label": t, "hover": t} for t in BAD], center=b, uid=b),
        hc.kpi_strip([{"label": t, "value": t, "hover": t} for t in BAD]),
        hc.gauge(None, empty=b, uid=b),
        hc.gauge(0.9, uid=b),
        hc.flow([{**r, "month": m} for r, m in zip(_rows(True), BAD + ["2026-05"])], BAD[0], uid=b),
    ]
    for p in pieces:
        assert_safe(p)
        assert "&lt;script&gt;" in p or "&lt;" in p or "&amp;" in p or "&quot;" in p


# --------------------------------------------------------------------------- 규칙 검사


def test_unsafe_allow_html_only_in_theme_html():
    """unsafe_allow_html은 theme.html() 한 곳에서만(카드 CSS는 st.html로 넣어 쓰지 않음). 다른 곳에서 쓰면 실패."""
    found = []
    for f in SRC.rglob("*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))] + [tree]:
            body = fn.body if not isinstance(fn, ast.Module) else [n for n in fn.body if not isinstance(
                n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
            for node in [x for b in body for x in ast.walk(b)]:
                if isinstance(node, ast.keyword) and node.arg == "unsafe_allow_html":
                    found.append((f.relative_to(SRC).as_posix(), getattr(fn, "name", "<module>")))
    allowed = {("ui/theme.py", "html")}
    # 조사 모드 화면(ui/study_*.py, app.py 전역 CSS)은 SVG 그림 때문에 st.markdown을 씀(st.html은 SVG를 지움). 글은 theme.esc로 거름
    found = [x for x in found if not (x[0].startswith("ui/study_") or x[0] == "ui/app.py")]
    assert set(found) <= allowed, set(found) - allowed
    assert ("ui/theme.py", "html") in set(found)


def test_config_colors_match_theme():
    cfg = tomllib.loads((SRC / "ui" / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
    t = cfg["theme"]
    c = theme.COLORS
    assert (t["primaryColor"], t["backgroundColor"], t["textColor"]) == (c["primary"], c["bg"], c["ink"])
    assert (t["greenTextColor"], t["redTextColor"]) == (c["good_text"], c["bad_text"])
    assert cfg["server"]["enableStaticServing"] is True
    faces = t["fontFaces"]
    assert {f["family"] for f in faces} == {"AppSans"} and t["font"].startswith("AppSans")
    assert sum("unicodeRange" in f for f in faces) == 3                      # Lato 셋은 라틴 범위, Pretendard는 나머지
    for f in faces:
        assert (SRC / "ui" / f["url"].removeprefix("app/")).exists()
    assert (SRC / "ui" / "static" / "fonts" / "LICENSE-Lato.txt").exists()
    assert (SRC / "ui" / "static" / "fonts" / "LICENSE-Pretendard.txt").exists()


def test_arrow_and_one_line():
    assert theme.arrow(3.24, "%p") == ("▲ 3.2%p", "good")
    assert theme.arrow(-1.0, "%p") == ("▼ 1.0%p", "bad")
    assert theme.arrow(-1.0, "%p", good_up=False) == ("▼ 1.0%p", "good")
    assert theme.one_line("<div>\n\n    <span>a</span>\n</div>") == "<div><span>a</span></div>"
    assert theme.clip("가" * 70) == "가" * 59 + "…"


# --------------------------------------------------------------------------- 홈 화면 (시연 DB)


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("home_theme")
    spec = importlib.util.spec_from_file_location("demo_seed", "scripts/demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = {m[0]: m[1] for m in mod.seed(tmp / "d.sqlite", tmp / "demo")}
    return tmp, made


def _home(tmp, monkeypatch, run_id):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("AX_DB_PATH", str(tmp / "d.sqlite"))

    def page():
        from axagent.ui import home

        home.render()

    at = AppTest.from_function(page, default_timeout=60)
    at.session_state["run_id"] = run_id
    at.run()
    assert not at.exception, at.exception
    return at, " ".join(m.value for m in at.markdown)


def test_home_numbers_come_from_impact(seeded):
    from axagent.decide import impact as im
    from axagent.state import Store
    from axagent.ui import data

    tmp, made = seeded
    store = Store(tmp / "d.sqlite")
    h = data.home(store, made["I"])
    res, inp, (ref, _, _) = data.impact(store, made["I"])
    k = im.kpis(res, inp, ref, im.REVENUE, h["months"])
    assert h["kpi"]["plan"] == k["plan"]
    assert sum(r["share"] for r in h["causes"]["rows"]) == pytest.approx(1.0)
    assert h["gauge"] == {"upper": 1.2, "low": 0.8, "high": 0.95}
    assert set(h["status"]) >= {"승인", "확인 필요", "반려", "담당자 넘김", "실행"}
    for v in h["voices"]:
        if v["quote"]:
            assert v["type"] != im.PERSONAL or v["who"] == "개인 고객"         # 개인 고객은 이름 대신 '개인 고객'
            assert len(v["quote"]) > 0


def test_home_page_before_and_after_time_forward(seeded, monkeypatch):
    from axagent.state import Store
    from axagent.ui import data

    tmp, made = seeded
    at, text = _home(tmp, monkeypatch, made["J"])
    assert at.title[0].value == "홈 / 이번 회차"
    assert "<svg" in text and "가상 결과 예시" not in text.split("월 매출 흐름")[0]
    subs = " ".join(s.value for s in at.subheader)
    # 실행 전: 처방 승인율(청록 한 색)과 유형별 남은 기회 금액. 네 줄 모두 '실행 뒤에 집계'인 카드는 없다(11/21 3부 C)
    for t in ("이번 주 에이전트가 한 일", "월 매출 흐름", "유형별 남은 기회 (월)", "원인과 처방 상태", "고객의 말"):  # 31부: 승인율 대신 에이전트 칸
        assert t in subs
    h = data.home(Store(tmp / "d.sqlite"), made["J"])
    a = h["approval"]
    assert a["proposed"] and f"처방 제안 {a['proposed']}건 중 승인 {a['approved']}건" in subs   # 31부: 칸 제목 옆으로
    assert "새 소식 판단" in text and "url(#home-gauge-bad)" not in text      # 31부: 이번 주 에이전트가 한 일 칸
    assert text.count(hc.EMPTY) <= 1                                         # 머리 줄 처방 실행률만(31부: 승인율 칸 글은 없어짐)
    assert len(h["causes"]["rows"]) == 3                                     # 사업 효과 '원인별'과 같은 기준(공급 지연 포함)
    assert h["status"]["담당자 넘김"] == 1                                    # B-202 운영 중단 고민(지킬 매출과 같은 기준)
    assert any("승인 대기 · 이 실행" in c.value and "· 전체" in c.value for c in at.caption)   # 메뉴 숫자와 기준을 함께
    store = Store(tmp / "d.sqlite")
    before = [(v["type"], v.get("quote")) for v in h["voices"]]
    data.time_forward(store, made["J"], "시험")
    at, text = _home(tmp, monkeypatch, made["J"])
    assert "이후는 가상 결과 예시" in text                                      # 머리 줄 표시
    assert re.search(r">\d+%</text>", text)                                  # 게이지 큰 숫자
    assert "조치하지 않으면 대비" in text and "가상 결과 예시" in text
    subs = " ".join(s.value for s in at.subheader)
    # 게이지, 유형별, 월 매출 흐름이 모두 처방 대상 기준(4부 앞 홈 손보기)
    assert "목표 달성률 :gray[2026-06 · 처방 대상" in subs and "유형별 목표 달성 :gray[처방 대상" in subs
    assert "만 원 · 처방 대상" in subs
    h2 = data.home(store, made["J"])
    from axagent.decide import impact as im

    res = data.impact(store, made["J"])[0]
    tv = im.view_of(res, im.TOTAL, im.REVENUE, im.TARGETS)
    assert h2["goal"] == im.goal_of(tv["rows"], res["today"])                 # 처방 대상 줄의 목표 달성
    assert [(v["type"], v.get("quote")) for v in h2["voices"]] == before      # 앞당기기 전후로 같은 문장
    rows = {r["item_id"]: r for r in data.impact(store, made["J"])[1].cause_results}
    texts = [v["quote"] for v in h2["voices"] if v.get("quote")]
    assert "인화지 질감이 생각보다 별로예요" not in texts                      # 유형 불일치로 '확인 필요'인 글은 쓰지 않음
    assert all(any(r["status"] == "확인됨" and q in r.get("text", "") for r in rows.values()) for q in texts)


def test_home_page_run_i(seeded, monkeypatch):
    tmp, made = seeded
    at, text = _home(tmp, monkeypatch, made["I"])
    assert "<svg" in text and "월 매출 흐름" in " ".join(s.value for s in at.subheader)
    assert "인용할 응답 없음" in text or "“" in text
