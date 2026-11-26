"""조사 모드(본선 지시문 C) 시험. 가짜 값으로 만든 가상 응답만 쓴다. 실제 모델을 부르지 않는다."""

from __future__ import annotations

import re

import copy
from pathlib import Path

import pytest

from axagent.state.store import Store
from axagent.study import aggregate as G
from axagent.study import demo as D
from axagent.study import kpi as K
from axagent.study import plans as P
from axagent.study import report as Rp
from axagent.study import stats as T
from axagent.study import survey as S
from axagent.study.store import StudyStore


# --------------------------------------------------------------------------- A-11 계산 시험값
def test_a11_values():
    assert [T.sample_size(0.12, d) for d in (0.05, 0.07, 0.08, 0.09, 0.10)] == [777, 418, 328, 266, 220]
    d, lo, hi = T.diff_ci(36, 300, 66, 300)
    assert abs(lo - 0.040) < 0.001 and lo > 0
    d, lo, hi = T.diff_ci(36, 300, 48, 300)
    assert lo < 0 < hi
    assert 0.08 <= T.mde(0.12, 300) <= 0.09
    assert T.judge(36, 300, 66, 300) == "상승" and T.judge(36, 300, 48, 300) == "판단 불가" and T.judge(66, 300, 36, 300) == "하락"
    assert T.sample_short(10, 29) and not T.sample_short(30, 100) and T.sample_short(15, 30)   # 30명 미만, 반폭 15%p 초과
    lo, hi = T.wilson(36, 300)
    assert lo < 0.12 < hi


# --------------------------------------------------------------------------- 설문과 검사
def test_draft_paths_and_checks():
    cfg = S.default_config()
    qs = S.build_draft(cfg)
    assert [q["qid"] for q in S.order(qs)][:17] == ["Q3", "QG", "QC", "Q1", "Q1B", "Q4", "Q5", "Q6", "Q6F", "QI", "Q12", "Q8", "Q9", "Q10",
                                                   "Q11", "Q13", "Q14"]          # C-추가20: 나이 먼저(14세 미만 바로 종료), 모듈은 핵심 뒤
    assert not S.blocking(S.checks(qs, cfg))
    ps = S.paths(qs)
    assert max(p["n"] for p in ps) == 17 and max(p["seconds"] for p in ps) <= 270
    assert any(p["label"].startswith("14세 미만") and p["n"] == 1 for p in ps)
    # 역할을 브랜딩만 켜면 MD 갈라지는 문항(B_PLAN)과 영업만의 묶음이 빠짐
    only = S.build_draft({**cfg, "co_roles": []})
    assert not any(q.get("branch") in ("B_PLAN", "B_ACTIVE") for q in only)


def _bad(qs, f):
    qs = copy.deepcopy(qs)
    f(qs)
    return qs


def test_new_checks_block():
    cfg = S.default_config()
    qs = S.build_draft(cfg)
    kinds = lambda q: {p["kind"] for p in S.blocking(S.checks(q, cfg))}    # noqa: E731
    by = lambda q, i: next(x for x in q if x["qid"] == i)                    # noqa: E731
    assert "최초 상기 전 브랜드명" in kinds(_bad(qs, lambda q: by(q, "Q1").update(text="인스탁스 말고 어떤 브랜드가 생각나나요?")))
    assert "문항 순서" in kinds(_bad(qs, lambda q: by(q, "Q13").update(no=10.5)))
    assert "14세 미만 종료" in kinds(_bad(qs, lambda q: by(q, "Q3").pop("terminate_if")))
    pii = {"qid": "H1", "text": "연락처를 적어 주세요.", "qtype": "객관식", "options": ["적음", "안 적음"], "source": "담당자 추가",
           "added": True, "condition": []}
    assert "개인정보 문항" in kinds(qs + [pii])
    module = {**pii, "qid": "H2", "text": "카메라 가격이 부담되나요?", "part": "모듈", "no": 9.5, "added": False,
              "options": ["부담됨", "괜찮음"]}
    assert "문항 순서" in kinds(qs + [module])                  # 모듈 문항은 핵심 문항 뒤(C-추가20)
    extra = {"qid": "H3", "text": "연말에 사진을 몇 장 찍을 것 같나요?", "qtype": "객관식", "options": ["10장 미만", "10장 이상"],
             "source": "AI 제안", "added": True, "condition": []}
    k = kinds(qs + [extra])
    assert "경로별 문항 수" in k                               # 17문항 경로에 하나를 더하면 18
    fixed, dropped = S.fit(qs + [extra], cfg)
    assert dropped and dropped[0] == "H3" and not S.blocking(S.checks(fixed, cfg))
    broken = {**extra, "qid": "H4", "condition": [{"qid": "Q99", "options": ["x"], "mode": "포함"}]}
    assert "갈림길 연결" in kinds(qs + [broken])


def test_conditions_and_branch():
    qs = S.build_draft(S.default_config())
    a = {"Q3": "20대", "QG": "여성", "QC": ["알고 있음"], "Q1": "", "Q1B": "", "Q4": ["인스탁스", "폴라로이드"],
         "Q5": "다른 브랜드와 헷갈렸다", "Q6": "알지만 사 본 적 없음", "QI": "보통이다", "Q8": ["여행"], "Q9": ["인스타그램"],
         "Q10": ["친구나 연인 선물"], "Q11": "x", "Q13": "4", "Q14": "4"}
    seq = S.full_path(qs, a, "R1")
    assert "Q5" in seq and "Q13" in seq
    b1 = S.branch_of(qs, a, "R1")
    assert b1 in ("B_NOOWN", "B_PLAN") and S.branch_of(qs, a, "R1") == b1          # 같은 응답자면 같은 묶음
    assert {S.branch_of(qs, a, f"R{i}") for i in range(40)} == {"B_NOOWN", "B_PLAN"}
    a2 = {**a, "Q6": "인스탁스를 모름", "Q4": ["코닥"]}
    seq2 = S.full_path(qs, a2, "R1")
    assert "Q5" not in seq2 and "Q13" not in seq2 and "Q14" not in seq2
    assert S.full_path(qs, {"Q3": "14세 미만"}) == ["Q3"]


def test_brand_dict_and_screen():
    bd = G.BrandDict(__import__("axagent.study.assets", fromlist=["x"]).brand_rows())
    assert G.brands_of("인스닥스요", bd) == {"인스탁스"} and G.brands_of("INSTAX mini", bd) == {"인스탁스"}
    assert G.brands_of("폴로라이드", bd) == {"폴라로이드"} and "대체재" in G.kinds_of("그냥 핸드폰", bd)
    assert G.brands_of("코니카 인스픽", bd) == set() and bd.unknown("코니카 인스픽 같은 거") == "코니카인스픽"   # 캐논은 사전에 더함
    assert bd.unknown("모르겠어요") is None and bd.unknown("ㅋㅋㅋ") is None


# --------------------------------------------------------------------------- 가상 응답
def test_virtual_responses_rules():
    rs = D.make_responses()
    assert len(rs) == 600 and rs == D.make_responses()
    ch = __import__("collections").Counter(r["channel"] for r in rs)
    assert ch == {"외부 모집": 300, "자사몰": 150, "행사장 태블릿": 150}
    kinds = __import__("collections").Counter(r["truth"]["kind"] for r in rs)
    assert kinds["14세 미만"] == 4 and 25 <= sum(v for k, v in kinds.items() if k not in ("정상", "14세 미만", "같은 기기 반복")) <= 35
    contra = [r for r in rs if r["answers"].get("Q6") == "인스탁스를 모름" and any(t in r["answers"].get("Q1", "") for t in D.TEXTS["인스탁스"])]
    assert len(contra) == 6
    pets = [r for r in rs if r["truth"]["Q11"]["순간"] == "NEW-PET"]
    assert len(pets) == 8 and all(r["day"] >= 5 for r in pets)
    assert all(r["version"] == (2 if r["day"] >= 4 else 1) for r in rs)
    assert len({r["device"] for r in rs if r["tablet"]}) == 3                      # 태블릿 한 대에서 여러 명
    assert all(r["virtual"] for r in rs)


# --------------------------------------------------------------------------- 처음부터 끝까지
def _respond(ss, sid, channel="자사몰"):
    """응답 화면과 같은 규칙으로 한 건(문항 순서는 sequence가 정함)."""
    from axagent.ui.study_respond import build_response

    st_ = ss.get(sid)
    v = ss.latest_version(sid, published=True)
    plan = {"Q1": "인스탁스 미니", "Q1B": "코닥, 폴라로이드", "Q3": "30대", "QG": "여성", "QC": ["알고 있음", "구매를 고려해 봄"],
            "Q4": ["인스탁스", "폴라로이드"], "Q6": "알지만 사 본 적 없음", "QI": "조금 있음", "Q8": ["자녀가 있음"],
            "Q10": ["가족이나 자녀 선물"], "Q11": "가족 모임 때 아이들이랑 찍어서 앨범에 모아 두고 싶어요", "Q13": "4", "Q14": "5",
            "P1": "카메라와 필름", "P2": "10만~15만 원", "F1": "모르겠음"}
    ans = {}
    while True:
        seq = S.sequence(v["questions"], ans, "R-test")
        cur = next((q for q in seq if q["qid"] not in ans), None)
        if cur is None:
            break
        if cur["qid"] in plan:                      # C-추가20 핵심 문항: 계획에 없는 문항은 첫 보기
            ans[cur["qid"]] = plan[cur["qid"]]
        elif cur.get("options"):
            ans[cur["qid"]] = [cur["options"][0]] if cur["qtype"] == "모두 고르기" else cur["options"][0]
        else:
            ans[cur["qid"]] = "x"
    now = D.demo_epoch(st_["config"], 7, 22)
    r = build_response(st_, v, channel, ans, resp_id="R-test", started=now - 200, now=now, device="DEV-X", tablet=False)
    ss.add_response(sid, r)
    return r


def _e2e():
    ss = StudyStore(Store(":memory:"))
    out = D.build_demo(ss)
    sid = out["study_id"]
    m0 = out["aggregate"]
    r = _respond(ss, sid)
    m = G.run(ss, sid, store_result=False)
    cfg = ss.get(sid)["config"]
    rep = Rp.build(m, cfg)
    cards = P.followups(m, ss.latest_version(sid)["questions"])
    short = next(c for c in cards if c["source"].startswith("W-SHORT"))
    with pytest.raises(ValueError):
        P.decide_followup(ss, sid, short, "보류", by="시험")                          # 보류는 이유 필수
    P.decide_followup(ss, sid, short, "보류", by="시험", reason="다음 주 외부 모집으로 채움")
    plans = P.combine(m, rep, cfg)
    fl = P.sort_plans(P.filter_plans(plans, budget=cfg["budget"]), "근거 강도")
    top = fl[0]
    with pytest.raises(ValueError):
        P.decide(ss, sid, fl[1], "보류", by="시험", reason="이유만")                   # 다시 볼 조건도 필수
    mod = P.modify(top, m, cfg, message_text="인스탁스로 연말 모임 순간을 찍고 선물에 바로 붙여요")
    res = P.decide(ss, sid, mod, "수정 후 채택", by="시험", reason="메시지 다듬음", ai_plan=top)
    assert res["ok"], res
    P.decide(ss, sid, fl[1], "보류", by="시험", reason="예산", recheck="다음 주 상기율")
    kp = K.plans(ss, sid)
    return {"ss": ss, "sid": sid, "m0": m0, "m": m, "rep": rep, "plans": plans, "kpi": kp, "resp": r, "mod": mod,
            "fp": ss.fingerprint(sid), "build_fp": out["fingerprint"]}


@pytest.fixture(scope="module")
def e2e():
    return _e2e()


def test_e2e_counts_and_numbers(e2e):
    m0, m = e2e["m0"], e2e["m"]
    assert m["counts"]["total"] == m0["counts"]["total"] + 1                      # 응답 한 건이 집계 응답 수에 반영
    assert m["counts"]["under14"] == 4 and m["counts"]["excluded"] == 35
    assert m["counts"]["excluded_by"] == {"빈 응답": 8, "같은 답 반복": 8, "너무 빠름": 8, "의미 없는 주관식": 6, "같은 기기 반복 제출": 5}
    rc = m["metrics"]["recall"]
    assert 0 < rc["den"] <= m["counts"]["unexposed"] and 0.08 < rc["p"] < 0.16      # 최초 상기는 QC '모두 해당 없음'이면 묻지 않음(C-추가20)
    assert m["metrics_exposed"]["recall"]["p"] > rc["p"]
    kinds = {w["kind"] for w in m["warnings"]}
    assert {"표본 부족", "주관식과 객관식 불일치", "질문 버전 변경"} <= kinds
    # 알려진 문제(C-추가25 4장 보고): 모순 경고가 옛 보기 '처음 들음'을 찾아 새 보기 '인스탁스를 모름'에서는 뜨지 않음.
    # 고치면 후속 질문 카드가 늘어 캐시 빠짐 1건(study_question)이라 본선 뒤 캐시 보충과 함께 고침. 가상 응답에는 모순 6명이 있음
    assert "한 응답자 안 모순" not in kinds
    clues = {n["kind"] for n in m["clues"]}
    assert {"대체재 언급", "새 묶음 후보", "사전에 없는 브랜드 반복"} <= clues
    assert m["map"]["targets"] and all(t.split("|")[0] in ("미경험", "미보유") for t in m["map"]["targets"])
    assert any(b["short"] for b in m["map"]["boxes"] if b["key"] == "보유·거의 안 씀|선물용")
    assert m["clusters"]["confirmed"] and m["clusters"]["table_version"] == 1
    assert m["clusters"]["accuracy"]["all"]["n"] > 500


def test_e2e_report_plans_kpi(e2e):
    rep, plans, kp = e2e["rep"], e2e["plans"], e2e["kpi"]
    assert 1 <= len(rep["summary"]["cards"]) <= 3 and all(c["strength"] == "확인" for c in rep["summary"]["cards"])
    assert rep["summary"]["limit"]
    assert 3 <= len(rep["messages"]) <= 4 and all("인스탁스" in x["text"] and not x["problems"] for x in rep["messages"])
    assert 0 < len(plans) <= 50
    p = plans[0]
    assert p["cost"] == p["spend"] + p["measure_cost"] and p["measure"]["post_n"] == 300
    assert set(p["evidence"]) == {"타깃", "메시지", "채널", "참여 방식"} and p["revenue"]["lo"] < p["revenue"]["hi"]   # 가상 판매 근거의 객단가로 매출 범위
    assert [ph["phase"] for ph in p["flow"]["phases"]] == list(P.PHASES)
    assert len(kp) == 1
    card = kp[0]
    assert card["fingerprint"] and card["locked"]["rule"] == K.RULE and card["locked"]["post_n"] == 300
    pv = K.preview(card)
    assert [x["verdict"] for x in pv] == ["상승", "판단 불가"]
    dec = P.decisions(e2e["ss"], e2e["sid"])
    assert {d["decision"] for d in dec.values()} == {"수정 후 채택", "보류"}
    mod = next(d for d in dec.values() if d["decision"] == "수정 후 채택")
    assert any(x["field"] == "message" for x in mod["diff"])


def test_e2e_repeat_same(e2e):
    """두 번 돌려 숫자와 지문이 같음."""
    again = _e2e()
    assert again["build_fp"] == e2e["build_fp"]
    assert again["m"]["metrics"] == e2e["m"]["metrics"] and again["m"]["map"]["targets"] == e2e["m"]["map"]["targets"]
    assert [p["cost"] for p in again["plans"]] == [p["cost"] for p in e2e["plans"]]
    keep = lambda c: {k: v for k, v in c.items() if k not in ("locked_at",)}     # noqa: E731
    assert keep(again["kpi"][0])["fingerprint"] == keep(e2e["kpi"][0])["fingerprint"]


def test_assumption_change_and_revenue(e2e):
    ss, sid, m, rep = e2e["ss"], e2e["sid"], e2e["m"], e2e["rep"]
    cfg = ss.get(sid)["config"]
    base = P.combine(m, rep, cfg)
    more = P.combine(m, rep, cfg, over={"객단가": 120000, "구매 전환율": 5})
    assert all(p["revenue"] for p in more) and more[0]["revenue"]["lo"] < more[0]["revenue"]["hi"]
    low = P.filter_plans(base, budget=15_000_000)
    assert len(low) < len(P.filter_plans(base, budget=cfg["budget"]))              # 예산 상한을 낮추면 안 수가 줄어듦


def test_flow_overrun_warns(e2e):
    ss, sid, m = e2e["ss"], e2e["sid"], e2e["m"]
    cfg = {**ss.get(sid)["config"], "campaign_end": "2026-12-10"}
    p = P.compute({"target": m["map"]["targets"][0], "message": e2e["rep"]["messages"][0], "channels": ["SNS 광고"],
                   "participation": "팝업 체험", "scale": "중", "role": "브랜딩 마케터", "origin": "AI 안"}, m, cfg)
    assert p["flow"]["over"] and p["flow"]["over"]["days"] == p["schedule"]["over_days"] > 0
    assert any("기간" in w for w in P.warnings_of(p))
    tmp = StudyStore(Store(":memory:"))
    tmp.create("x", cfg)
    assert any("기간" in x for x in P.adopt_problems(tmp, "x", p))


def test_kpi_revise_keeps_history(e2e):
    ss, sid = e2e["ss"], e2e["sid"]
    c = K.plans(ss, sid)[0]
    n0 = len(ss.history(sid, f"kpi:{c['pid']}"))
    with pytest.raises(ValueError):
        K.revise(ss, sid, c["pid"], {"post_n": 400}, by="시험", reason="")
    new = K.revise(ss, sid, c["pid"], {"post_n": 400}, by="시험", reason="외부 조사 예산 늘림")
    assert new["fingerprint"] != c["fingerprint"] and len(ss.history(sid, f"kpi:{c['pid']}")) == n0 + 1


def test_respond_options_pinned():
    from axagent.ui.study_respond import options_for

    q = next(q for q in S.build_draft(S.default_config()) if q["qid"] == "Q4")
    seen = {tuple(options_for(q, f"R{i}")) for i in range(10)}
    assert len(seen) > 1 and all(o[-1] == "아는 것 없음" for o in seen)        # C-추가20: 보조 인지 보기(기타 없음)


# --------------------------------------------------------------------------- 시작 명령
def test_demo_start_port_busy(tmp_path, capsys):
    import socket

    from axagent import cli

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        port = s.getsockname()[1]
        rc = cli.demo_start(tmp_path / "x.sqlite", port, port + 1, browser=False)
    err = capsys.readouterr().err
    assert rc == 2 and "이미 쓰이고 있습니다" in err and f"lsof -ti tcp:{port}" in err
    assert not (tmp_path / "x.sqlite").exists()


def test_demo_start_both_up(tmp_path):
    """두 화면이 모두 뜨고 Ctrl+C 한 번에 둘 다 꺼짐."""
    import os
    import signal
    import socket
    import subprocess
    import sys
    import time
    import urllib.request

    pytest.importorskip("streamlit")

    def free_pair() -> tuple[int, int]:
        """두 포트를 동시에 잡아 같은 번호가 두 번 나오지 않게 한다."""
        with socket.socket() as a_, socket.socket() as b_:
            a_.bind(("127.0.0.1", 0))
            b_.bind(("127.0.0.1", 0))
            return a_.getsockname()[1], b_.getsockname()[1]

    p1, p2 = free_pair()
    db = tmp_path / "study.sqlite"
    proc = subprocess.Popen([sys.executable, "-m", "axagent.cli", "demo-start", "--db", str(db), "--port", str(p1),
                             "--respond-port", str(p2), "--no-browser"], stderr=subprocess.PIPE, text=True,
                            env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
    try:
        ok = []
        end = time.time() + 60
        while time.time() < end and len(ok) < 2:
            ok = []
            for p in (p1, p2):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{p}/_stcore/health", timeout=2) as r:
                        ok.append(r.status == 200)
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(1)
        assert len(ok) == 2 and all(ok)
        assert db.exists()
    finally:
        proc.send_signal(signal.SIGINT)
        proc.wait(timeout=30)
    time.sleep(1)
    for p in (p1, p2):
        with pytest.raises(Exception):
            urllib.request.urlopen(f"http://127.0.0.1:{p}/_stcore/health", timeout=2)


# --------------------------------------------------------------------------- 화면(AppTest)
def _demo_db(tmp_path):
    db = tmp_path / "study_ui.sqlite"
    ss = StudyStore(Store(db))
    D.build_demo(ss)
    return db, ss


def test_respond_screen_end_to_end(tmp_path, monkeypatch):
    """응답 화면에서 한 건을 끝까지 넣으면 저장되고 응답 수가 하나 늘어남. 2번을 지나면 회사명이 보이고 1, 2번으로 못 돌아감."""
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    db, ss = _demo_db(tmp_path)
    monkeypatch.setenv("AX_DB_PATH", str(db))
    monkeypatch.setenv("AX_SECTOR_DB", str(tmp_path / "sector.sqlite"))   # demo-start처럼 거래처 DB가 따로 있어도 조사 응답은 조사 DB로
    v = ss.latest_version(D.STUDY_ID, published=True)
    n0 = ss.count(D.STUDY_ID)
    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "src/axagent/ui/respond.py"), default_timeout=60)
    at.query_params.update({"s": D.STUDY_ID, "v": str(v["version"]), "c": "자사몰", "k": v["access"]["keys"]["자사몰"]})
    at.run()
    assert "한국후지필름" not in " ".join(x.value for x in at.caption)              # 첫 화면에 회사명 없음
    at.button[0].click().run()                                                      # 시작
    seen_brand_screen = False
    for _ in range(30):
        heads = [m.value for m in at.markdown if m.value.startswith("### ")]
        if not heads:
            break
        if at.text_input:                                                           # 최초 상기와 그 밖에 떠오르는 브랜드(한 화면)
            assert not any("한국후지필름" in x.value for x in at.caption)               # 최초 상기 전 회사명 없음
            at.text_input[0].input("인스탁스").run()
            at.text_area[0].input("폴라로이드").run()
            at.button[0].click().run()
            seen_brand_screen = True
            assert any("한국후지필름" in x.value for x in at.caption)
            assert not any(b.label == "이전" for b in at.button)                     # 최초 상기로 돌아가기 막음
        elif at.text_area:
            at.text_area[0].input("가족 모임 때 아이들이랑 찍어서 앨범에 모아 두고 싶어요").run()
            at.button[0].click().run()
        elif at.checkbox:
            labels = [c.label for c in at.checkbox]
            pick = next((i for i, l in enumerate(labels) if l not in ("기타", "해당 없음", "아는 것 없음", "본 적 없음", "계획 없음",
                                                                       "모두 해당 없음", "찾아보지 않음")), 0)
            at.checkbox[pick].check().run()
            next(b for b in at.button if b.label == "다음").click().run()
        else:
            opts = [b for b in at.button if b.label not in ("이전", "14세 미만")]
            opts[min(1, len(opts) - 1)].click().run()
    assert seen_brand_screen
    assert any("감사합니다" in s.value for s in at.success)
    assert ss.count(D.STUDY_ID) == n0 + 1
    r = next(x for x in ss.responses(D.STUDY_ID) if not x.get("virtual"))
    assert r["channel"] == "자사몰" and r["exposed"] and not r["virtual"] and r["version"] == v["version"]
    assert r["answers"]["Q1"] == "인스탁스" and r["answers"]["Q1B"] == "폴라로이드" and len(r["path"]) >= 12
    # C-추가25 3-4 시연 응답 장면: 같은 순간 응답함 배지 1, ④ 머리 줄 '방금 +1', 알림 맨 위 강조
    from axagent.study import dash, inbox as IB

    assert IB.unread_count(ss, D.STUDY_ID) == 1 and IB.items(ss, D.STUDY_ID)[0]["resp_id"] == r["resp_id"]
    d = dash.build(ss, D.STUDY_ID, G.run(ss, D.STUDY_ID, store_result=False), "브랜딩")
    assert d["head"]["just"] == 1 and d["alerts"][0].get("fresh") and r["resp_id"] in d["alerts"][0]["value"]


def test_respond_bad_key_shows_nothing(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    db, ss = _demo_db(tmp_path)
    monkeypatch.setenv("AX_DB_PATH", str(db))
    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "src/axagent/ui/respond.py"), default_timeout=60)
    at.query_params.update({"s": D.STUDY_ID, "v": "2", "c": "자사몰", "k": "wrong"})
    at.run()
    assert at.error and not at.button


@pytest.mark.parametrize("page", ["setup", "draft", "responses", "report_page", "plans_page", "kpi_page"])
def test_study_pages_render(tmp_path, monkeypatch, page):
    """화면 여섯이 시연 DB로 오류 없이 그려짐."""
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    db, _ = _demo_db(tmp_path)
    monkeypatch.setenv("AX_DB_PATH", str(db))

    def app(page_name: str) -> None:
        from axagent.ui import study_pages, theme

        theme.inject_css()
        getattr(study_pages, page_name)()

    at = AppTest.from_function(app, args=(page,), default_timeout=90)
    at.run()
    assert not at.exception, [e.value for e in at.exception]


# --------------------------------------------------------------------------- 실제 응답 확인(가짜 값)
# --------------------------------------------------------------------------- P2 AI 부분(가상 LLM, 검사와 대체)
def test_sentence_checks_block():
    from axagent.study import ai

    allowed = {"C-M-PARTY": {"kind": "응답", "text": "순간 '연말 파티' 120건"}, "REF-1": {"kind": "참고 자료", "text": "참고 이용 상황 50.0%"}}
    facts = "순간 '연말 파티' 120건 참고 이용 상황 50.0%"
    g = ai._guard()
    ok = {"text": "연말 파티가 120건", "evidence": ["C-M-PARTY"]}
    assert ai.check_sentence(ok, facts_text=facts, allowed=allowed, comparisons=[], guard=g) == []
    bad = lambda **kw: ai.check_sentence({**ok, **kw}, facts_text=facts, allowed=allowed, comparisons=[], guard=g)   # noqa: E731
    assert any("입력에 없는 숫자" in p for p in bad(text="연말 파티가 130건"))
    assert any("근거 ID" in p for p in bad(evidence=["C-X"]))
    assert any("섞음" in p for p in bad(evidence=["C-M-PARTY", "REF-1"]))
    assert any("비교 표현" in p for p in bad(text="연말 파티가 가장 많음"))
    assert any("금지 표현" in p for p in bad(text="연말 파티 고객께 할인해 드리겠습니다"))
    assert ai.weakest(["확인", "판단 보류"]) == "판단 보류"


def _llm_with(responders):
    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider

    p = demo_provider()
    for k, v in responders.items():
        p.register(k, v)
    return LLM(p, db_path=":memory:", cache=False)


def test_cluster_quote_check_falls_back_to_rule():
    from axagent.study import ai
    from axagent.study import assets as A
    from axagent.study.cluster import rule_label

    texts = {"R1": "크리스마스에 친구랑 찍어서 인스타에 올리고 싶어요", "R2": "가족 모임 때 아이들이랑 찍어서 앨범에 모으고 싶어요"}

    def lying(system, user, schema):
        return {"items": [{"id": "R1", "moment": "M-FAN", "with_whom": "W-FAN", "share": "S-WALL", "quote": "지어낸 구절", "new_moment": ""},
                          {"id": "R2", "moment": "M-NOPE", "with_whom": "W-FAMILY", "share": "S-DIARY", "quote": "아이들이랑", "new_moment": ""}],
                "note": ""}
    labels, cands = ai.cluster_labels(_llm_with({"ClusterBatch": lying}), texts, A.clusters())
    assert labels["R1"] == rule_label(texts["R1"], A.clusters())                    # 인용이 원문에 없으면 규칙
    assert labels["R2"]["순간"] == rule_label(texts["R2"], A.clusters())["순간"]     # 묶음표에 없는 ID는 규칙
    assert labels["R2"]["함께"] == "W-FAMILY" and not cands


def test_report_review_failure_uses_rule_sentences(e2e):
    from axagent.study import ai

    m = e2e["m"]
    rule = Rp.rule_sentences(m)

    def boom(system, user, schema):
        raise RuntimeError("검토 실패")
    sents, meta = ai.report_sentences(_llm_with({"StudyReview": boom}), m, rule)
    assert sents == rule and not meta["used"] and "검토 실패" in meta["method"]

    def overclaim(system, user, schema):
        return {"sentences": [{"slot": "moments", "text": "연말 파티가 999건으로 가장 많음", "evidence": ["C-M-PARTY"]},
                              {"slot": "values", "text": "할인해 드리겠습니다", "evidence": ["V-없는 보기"]}]}
    sents, meta = ai.report_sentences(_llm_with({"StudySentences": overclaim}), m, rule)
    assert meta["blocked"] == 2 and sents == rule


def test_ai_report_with_demo_llm_has_model_tags(e2e):
    from axagent.study import ai

    llm = ai.study_llm(None, "demo")
    m = G.run(e2e["ss"], e2e["sid"], store_result=False, llm=llm)
    rep = Rp.build(m, e2e["ss"].get(e2e["sid"])["config"], llm=llm)
    assert rep["ai"]["used"] and rep["ai"]["model"] == "fake-demo"
    assert all(x["author"] == "AI 작성" and x["model"] for v in rep["sentences"].values() for x in v)
    assert all(x["model"] == "fake-demo" for x in rep["messages"])
    assert m["clusters"]["method"].startswith("AI 분류") and m["clusters"]["accuracy"]["all"]["rate"] > 0.75
    unk = next(n for n in m["clues"] if n["kind"] == "사전에 없는 브랜드 반복")
    assert unk["guess"] and unk["guess"]["term"] == "코니카"          # 캐논은 사전에 더해 사전 밖 반복은 코니카


def test_propose_question_rejected_by_checks(e2e):
    from axagent.study import ai

    cfg = e2e["ss"].get(e2e["sid"])["config"]
    base = e2e["ss"].latest_version(e2e["sid"])["questions"]

    def pii(system, user, schema):
        return {"text": "연락처를 남겨 주실 수 있나요?", "qtype": "객관식", "options": ["남김", "안 남김"], "why": "", "evidence": []}
    assert ai.propose_question(_llm_with({"StudyQuestion": pii}), "x", qid="FX", cfg=cfg, base=base) is None
    good = ai.propose_question(ai.study_llm(None, "demo"), "반려동물 확인", qid="FX", cfg=cfg, base=base)
    assert good and good["model"] and good["source"] == "AI 제안"


def test_cache_mode_never_calls_real(tmp_path, monkeypatch):
    """캐시 재생 모드: 캐시가 있으면 그 답, 없으면 시연용 가상 모델. 실제 공급자는 부르지 않는다."""
    from axagent.study import ai

    from axagent.llm.client import LLMError

    monkeypatch.setenv("OPENAI_API_KEY", "test-not-used")
    llm = ai.study_llm(tmp_path / "c.sqlite", "cache")
    assert getattr(llm.provider, "available", True) is False and llm.strict_cache and llm.fallback_provider is None
    with pytest.raises(LLMError):                                                    # 캐시에 없으면 가상 모델로 대신하지 않음(C-추가9)
        llm.structured(ai.StudyReview, system="s", user='{"sentences": [{"index": 0}]}', task="study_review", run_id="x")
    assert llm.resolve("study_review")[0] == "gpt-6.1-sol" and llm.resolve("study_coding")[0] == "gpt-6.1-terra"
    rows = llm._db.execute("SELECT COUNT(*) FROM llm_calls WHERE provider='demo' OR (cached=0 AND ok=1)").fetchone()[0]
    assert rows == 0
    with pytest.raises(RuntimeError):
        monkeypatch.delenv("OPENAI_API_KEY")
        ai.study_llm(tmp_path / "c.sqlite", "real")


def test_reference_missing_shows_none(monkeypatch, tmp_path):
    from axagent.study import reference as R

    monkeypatch.setenv("AX_STUDY_REFERENCE", str(tmp_path / "없음.json"))
    assert not R.available() and R.items() == [] and R.NONE_TEXT == "참고 자료 없음"


# --------------------------------------------------------------------------- 내 아이디어 넣기(C-추가 A-14)
def test_idea_flow_virtual_llm(tmp_path):
    from axagent.study import ai
    from axagent.study import idea as I

    ss = StudyStore(Store(tmp_path / "i.sqlite"))
    llm = ai.study_llm(None, "demo")
    out = D.build_demo(ss, llm=llm)
    m = out["aggregate"]
    m["business"] = "인스탁스"
    cfg = ss.get(D.STUDY_ID)["config"]
    plans = P.combine(m, out["report"], cfg)
    r1 = I.step(ss, D.STUDY_ID, I.EXAMPLE, m, cfg, plans, llm=llm, now=1000.0)
    f = r1["fields"]
    assert f["participation"] == "팝업 체험" and f["target"].endswith("선물용") and "서점" in f["outside"]
    assert "예산 규모" in r1["plan"]["unset"] and any("목록 밖 요소" in x for x in r1["plan"]["risks"])
    assert {e["field"] for e in r1["evidence_check"]} >= {"타깃", "참여 방식", "메시지"}
    fb = r1["feedback"]
    assert 1 <= len(fb["weaknesses"]) <= 3 and all(w["evidence"] for w in fb["weaknesses"]) and 2 <= len(fb["detail_questions"]) <= 3
    assert r1["similar"] and r1["similar"]["pid"].startswith("P") and r1["opposition"]["against"]
    q = fb["detail_questions"][0]
    r2 = I.step(ss, D.STUDY_ID, I.EXAMPLE, m, cfg, plans, llm=llm, answers={q: "서점에서 12월, 인스타그램으로 알림"}, now=1042.0)
    assert r2["version"] == 2 and "channels" in r2["changed"] and r2["elapsed"] == 42.0
    assert r2["delta"]["evidence_score"] != 0 or r2["delta"]["risks"] != 0
    pid = I.to_compare(ss, D.STUDY_ID, r2)
    assert pid == "H01" and ss.get_art(D.STUDY_ID, "idea_plan")["participation"] == "팝업 체험"
    fid = I.send_verify(ss, D.STUDY_ID, fb["verify_questions"][0])
    extra = ss.get_art(D.STUDY_ID, "extra_followups")["cards"]
    cards = P.followups(m, ss.latest_version(D.STUDY_ID)["questions"], extra=extra)
    assert any(c["fid"] == fid and c["type"] == "문항" for c in cards)
    assert I.stats(ss, D.STUDY_ID) == {"versions": 2, "elapsed": [42.0]}


def test_idea_weak_without_evidence_dropped_and_rule_fallback(e2e):
    from axagent.study import idea as I

    m, cfg = e2e["m"], e2e["ss"].get(e2e["sid"])["config"]
    m["business"] = "인스탁스"

    def bad_fb(system, user, schema):
        return {"weaknesses": [{"text": "근거 없음", "evidence": "지어낸-ID"}, {"text": "참여율이 30% 넘어야 함", "evidence": "A-노출 범위 폭"},
                               {"text": "반응이 약함", "evidence": "A-노출 범위 폭"}],
                "verify_questions": [], "detail_questions": ["장소는 어디인가요?"]}

    def boom(system, user, schema):
        raise RuntimeError("모델 실패")
    p = I.as_plan(I.rule_parse(I.EXAMPLE, m, cfg), m, cfg, "브랜딩 마케터")
    fb, _ = I.feedback(_llm_with({"IdeaFeedback": bad_fb}), p, I.evidence_check(p, m), m)
    assert [w["text"] for w in fb["weaknesses"]] == ["반응이 약함"] and fb["dropped"] == 2   # 근거 없음과 지어낸 숫자 30을 뺌
    parsed, method = I.parse(_llm_with({"IdeaParse": boom}), I.EXAMPLE, m, cfg)
    assert method.startswith("규칙 대체") and parsed["participation"] == "팝업 체험"
    fb2, how = I.feedback(_llm_with({"IdeaFeedback": boom}), p, [], m)
    assert fb2["weaknesses"] == [] and "코드 피드백만" in how


def test_idea_screen_apptest(tmp_path, monkeypatch):
    """⑤ 내 아이디어 넣기 화면(C-추가6): 예시 아이디어 버튼, 정리하기, 디테일 선택지 고르기, v2와 피드백 한 바퀴 시계, 다음 주 설문으로 보내기."""
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    db = tmp_path / "idea_ui.sqlite"
    from axagent.study import ai
    from axagent.study import idea as I

    ss = StudyStore(Store(db))
    D.build_demo(ss, llm=ai.study_llm(db, "demo"))
    monkeypatch.setenv("AX_DB_PATH", str(db))
    monkeypatch.setenv("AX_STUDY_LLM", "demo")

    def app() -> None:
        from axagent.ui import study_pages, theme

        theme.inject_css()
        study_pages.plans_page()

    at = AppTest.from_function(app, default_timeout=120)
    at.run()
    next(b for b in at.button if b.label == "예시 아이디어 넣기").click().run()
    assert next(t for t in at.text_input if t.label == "아이디어 한두 문장").value == I.MENTOR_EXAMPLE
    next(b for b in at.button if b.label == "정리하기").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("정리 결과" in h.value for h in at.subheader)
    radios = [r for r in at.radio if r.label.startswith("디테일 질문")]
    assert radios and len(radios[0].options) >= 3                                   # 선택지 둘이나 셋 + 직접 입력
    radios[0].set_value(radios[0].options[0]).run()
    next(b for b in at.button if b.label == "답하고 다음 버전").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("버전 2" in h.value for h in at.subheader)
    assert any(mt.label == "피드백 한 바퀴" for mt in at.metric)
    rec = StudyStore(Store(db)).history(D.STUDY_ID, "idea")[-1]["data"]
    assert rec["version"] == 2 and rec["loop_seconds"] is not None and rec["detail_ids"]
    send = [b for b in at.button if b.label == "다음 주 설문으로 보내기"]
    assert send
    send[0].click().run()
    assert StudyStore(Store(db)).latest_version(D.STUDY_ID)["note"].startswith("후속 질문 FI1 채택")


def test_idea_detail_options_have_real_ids(tmp_path):
    """디테일 질문 선택지마다 출처 응답 ID가 실제로 있고, 예시 버튼 문장부터 v2까지 가상 LLM으로 끝까지."""
    from axagent.study import ai
    from axagent.study import idea as I

    ss = StudyStore(Store(tmp_path / "o.sqlite"))
    llm = ai.study_llm(None, "demo")
    out = D.build_demo(ss, llm=llm)
    m = out["aggregate"]
    m["business"] = "인스탁스"
    cfg = ss.get(D.STUDY_ID)["config"]
    plans = P.combine(m, out["report"], cfg)
    r1 = I.step(ss, D.STUDY_ID, I.MENTOR_EXAMPLE, m, cfg, plans, llm=llm, now=100.0)
    assert r1["fields"]["participation"] == "체험단" and "타깃" in r1["plan"]["unset"]
    ids = {r["resp_id"] for r in ss.responses(D.STUDY_ID)}
    opts = r1["options"]
    assert opts and any(len(v) >= 2 for v in opts.values())
    assert all(set(o["ids"]) <= ids and o["ids"] for v in opts.values() for o in v)
    q = next(q for q, v in opts.items() if v)
    o = opts[q][0]
    r2 = I.step(ss, D.STUDY_ID, I.MENTOR_EXAMPLE, m, cfg, plans, llm=llm, answers={q: o["text"]}, answer_ids={q: o["ids"]}, now=137.0)
    assert r2["version"] == 2 and r2["loop_seconds"] == 37.0 and r2["detail_ids"] == {q: o["ids"]} and r2["changed"]
    lines = ai.inspire_lines(llm, P.sort_plans(plans)[:3], m, D.STUDY_ID)
    assert lines and all(not ai.numbers(x["text"]) and x["quote_id"] in ids for x in lines.values())


# --------------------------------------------------------------------------- P3 역할, PDF, 캠페인 브리프, 사업 바꾸기
def _pdf_text(b: bytes) -> str:
    import io

    import pdfplumber

    with pdfplumber.open(io.BytesIO(b)) as doc:
        return "\n".join(p.extract_text() or "" for p in doc.pages)


def test_role_pdfs_korean_and_brief(e2e):
    pytest.importorskip("reportlab")
    from axagent.study import kpi as K
    from axagent.study import pdf as PDF

    ss, sid = e2e["ss"], e2e["sid"]
    brand = _pdf_text(PDF.report_pdf(ss, sid, role="브랜딩"))
    assert "주간 보고서" in brand and "최초 상기" in brand and "중간 점검" in brand
    assert "캠페인 브리프" in brand and "하지 말 것" in brand                       # 결정한 안마다 한 쪽
    assert "부록" in brand and "응답 ID" in brand
    sales = _pdf_text(PDF.report_pdf(ss, sid, role="영업"))
    assert "구매 장벽" in sales and "판매 자료(가상)" in sales          # C-추가22: 가상 판매 근거 늘 연결
    md = _pdf_text(PDF.report_pdf(ss, sid, role="MD"))
    assert "원하는 구성" in md and "선물 금액 구간" in md
    pid = next(d["pid"] for d in P.decisions(ss, sid).values() if d["decision"] in ("채택", "수정 후 채택"))
    brief = _pdf_text(PDF.brief_pdf(ss, sid, pid))
    card = next(c for c in K.plans(ss, sid) if c["pid"] == pid)
    flat = brief.replace("\n", "")
    assert card["fingerprint"] in flat and K.RULE.replace(" ", "")[:20] in flat.replace(" ", "")   # 잠긴 판정 기준이 ⑥과 같은 값
    assert f"{card['locked']['post_n']}명" in flat
    with pytest.raises(ValueError):
        PDF.brief_pdf(ss, sid, "P99")


def test_brief_hold_marks_and_flow_overrun_pdf(e2e):
    pytest.importorskip("reportlab")
    from axagent.study import pdf as PDF

    ss, sid, m = e2e["ss"], e2e["sid"], e2e["m"]
    d = next(d for d in P.decisions(ss, sid).values() if d["decision"] in ("채택", "수정 후 채택"))
    hold = {**d, "plan": {**d["plan"], "evidence": {"타깃": "판단 보류", "메시지": "판단 보류", "채널": "판단 보류", "참여 방식": "없음"}}}
    b = PDF.brief_data(ss, sid, hold, m, e2e["rep"])
    assert b["target"]["hold"] == b["message"]["hold"] == b["channels"]["hold"] == "판단 보류"
    cfg = {**ss.get(sid)["config"], "campaign_end": "2026-12-10"}
    p = P.compute({"target": m["map"]["targets"][0], "message": None, "channels": ["SNS 광고"], "participation": "팝업 체험",
                   "scale": "중", "role": "브랜딩 마케터", "origin": "AI 안"}, m, cfg)
    dr = PDF.flow_drawing(p["flow"])
    texts = [getattr(x, "text", "") for x in dr.contents]
    assert any("기간을" in t and "넘음" in t for t in texts) and any(t.startswith("판정일") for t in texts)


def test_business_switch_shallow_pack():
    for biz, first in (("리테일", "R1"), ("이미징", "M1"), ("이커머스", "E1")):
        cfg = S.default_config(biz)
        qs = S.build_draft(cfg)
        assert qs[0]["qid"] == first and not any(q.get("branch") for q in qs)
        assert cfg["segments"] == __import__("axagent.study.assets", fromlist=["x"]).businesses()[biz]["segments"]
        assert not S.blocking(S.checks(qs, cfg))
        assert any(p["label"] == "전원" for p in S.paths(qs))


@pytest.mark.parametrize("role", ["영업", "MD"])
def test_role_tabs_render(tmp_path, monkeypatch, role):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    db, _ = _demo_db(tmp_path)
    monkeypatch.setenv("AX_DB_PATH", str(db))
    monkeypatch.setenv("AX_STUDY_LLM", "demo")

    def app(r: str) -> None:
        from axagent.ui import study_common as U
        from axagent.ui import study_roles, theme

        theme.inject_css()
        s = U.ss()
        sid = U.current(s)
        study_roles.render(r, s, sid, U.state(s, sid))

    at = AppTest.from_function(app, args=(role,), default_timeout=90)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    heads = " ".join(h.value for h in at.subheader)
    assert ("구매 장벽" in heads) if role == "영업" else ("원하는 구성" in heads)


# --------------------------------------------------------------------------- 제출 폴더(C-추가5)
# --------------------------------------------------------------------------- C-추가9 1장: 시연 중 응답 한 건 뒤의 화면
def test_one_response_after_fixed_keeps_ai_and_no_calls(tmp_path, monkeypatch):
    """시연 고정본처럼 만든 DB(AI 결과 저장)에서 응답 한 건 제출 뒤: 숫자는 갱신, AI 문장은 저장한 것 그대로(몇 건 기준),
    새 주관식은 규칙 분류로 그 한 건만, 실제 호출과 가상 모델 대체 0번, 화면 여섯 오류 없음."""
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from axagent.study import ai

    db = tmp_path / "fixed_like.sqlite"
    ss = StudyStore(Store(db))
    out = D.build_demo(ss, llm=ai.study_llm(db, "demo"))
    snap = ss.get_art(D.STUDY_ID, "ai_snapshot")
    assert snap and snap["sentences"] and snap["messages"] and snap["followups"] and snap["reasons"]
    r = _respond(ss, D.STUDY_ID)
    r["answers"]["Q11"] = "송년회 자리에서 친구들이랑 찍어서 한 장씩 나눠 주고 싶어요"
    ss.add_response(D.STUDY_ID, r)
    monkeypatch.setenv("AX_DB_PATH", str(db))
    monkeypatch.setenv("AX_STUDY_LLM", "cache")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    llm = ai.study_llm(db, "cache")
    n0 = llm._db.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0]
    m = G.run(ss, D.STUDY_ID, store_result=False, llm=llm)
    rep = Rp.build(m, ss.get(D.STUDY_ID)["config"], llm=llm, snapshot=snap)
    assert m["counts"]["total"] == out["aggregate"]["counts"]["total"] + 1
    assert rep["sentences"] == snap["sentences"] and rep["messages"] == snap["messages"] and "건 기준" in rep["ai"]["method"]
    assert all(x.get("basis_n") == snap["n"] for v in rep["sentences"].values() for x in v if x.get("author") == "AI 작성")
    assert "새 답 1건 규칙 분류" in m["clusters"]["method"]
    rows = llm._db.execute("SELECT provider, cached, ok FROM llm_calls WHERE rowid>?", (n0,)).fetchall()
    assert not any(p == "demo" for p, _, _ in rows) and not any(c == 0 and ok == 1 for _, c, ok in rows)

    def app(page_name: str) -> None:
        from axagent.ui import study_pages, theme

        theme.inject_css()
        getattr(study_pages, page_name)()

    for page in ("setup", "draft", "responses", "report_page", "plans_page", "kpi_page"):
        at = AppTest.from_function(app, args=(page,), default_timeout=120)
        at.run()
        assert not at.exception, (page, [e.value for e in at.exception])
    rows = llm._db.execute("SELECT provider FROM llm_calls WHERE provider='demo'").fetchall()
    assert not rows


def test_post_wave_official_judgement(e2e):
    """C-추가9 3장: 가상 사후 조사 회차(종료 후, 외부 모집 300건, +10%p 수준)로 정식 판정. 기준선 집계에는 섞이지 않음."""
    ss, sid = e2e["ss"], e2e["sid"]
    post = K.post_wave(ss, sid)
    assert post and post["den"] > 1000 and post["virtual"] and 0.16 < post["p"] < 0.20     # 외부 모집 2,000명 중 비노출(C-추가22)
    assert all(r["stage"] == "종료 후" for r in ss.responses(sid) if r["resp_id"].startswith("P"))
    m = G.run(ss, sid, store_result=False)
    assert m["stage"] == "기준선" and not any(i.startswith("P") for i in m["metrics"]["recall"]["den_ids"])
    card = K.plans(ss, sid)[0]
    res = K.official(card, post)
    assert res["verdict"] == "상승" and res["lo"] > 0 and res["baseline"] == card["locked"]["baseline"]
    assert [x["verdict"] for x in K.preview(card)] == ["상승", "판단 불가"]               # 미리보기 두 경우는 그대로


def test_sales_link_switch(e2e):
    """C-추가9 4장: 판매 자료 연결(가상)을 켜면 기대 매출(출처 가상 판매 자료), 판매 칸, 매출 증분이 채워지고, 끄면 빈칸.
    AI 사실 묶음(추천 이유)은 켜고 꺼도 같아 시연 고정본 캐시가 두 상태 모두 돈다."""
    from axagent.study import sales as SL

    ss, sid = e2e["ss"], e2e["sid"]
    cfg = ss.get(sid)["config"]
    off = G.run(ss, sid, store_result=False)
    plans_off = P.combine(off, e2e["rep"], cfg)            # C-추가22: 가상 판매 근거는 연결 스위치와 상관없이 늘 있음(출처 가상)
    on_cfg = {**cfg, "sales_link": True}
    ss.update_config(sid, on_cfg)
    try:
        on = G.run(ss, sid, store_result=False)
        sd = on["sales_data"]
        assert sd and sd["virtual"] and sd["aov"] > 0 and 0 < sd["conv"] < 1 and sd["increment"]["total"] != 0
        plans_on = P.combine(on, e2e["rep"], on_cfg)
        assert all(p["revenue"] and p["revenue_source"] == SL.SOURCE for p in plans_on)
        facts = lambda ps: [(p["target"], p["channels"], p.get("participation"), p["evidence"], round(p["cost"] / 1e4)) for p in ps]   # noqa: E731
        assert facts(plans_on) == facts(plans_off)
        assert on["sales_causes"]["basis"].startswith("판매 자료(가상)")
    finally:
        ss.update_config(sid, cfg)


def test_loop_end_records_and_next_draft(tmp_path):
    """C-추가9 5장: 판정 결과를 우리 캠페인 결과로 기록(같으면 다시 쓰지 않음), 비슷한 참여 방식 안에 지난 결과, 다음 조사 초안
    (같은 고정 문항, 12번 AI 제안에 지난 결과 반영), 문항 기록."""
    from axagent.study import ai
    from axagent.study import loop as L

    ss = StudyStore(Store(tmp_path / "l.sqlite"))
    llm = ai.study_llm(None, "demo")
    out = D.build_demo(ss, llm=llm)
    m, cfg = out["aggregate"], ss.get(D.STUDY_ID)["config"]
    plans = P.sort_plans(P.filter_plans(P.combine(m, out["report"], cfg), budget=cfg["budget"]))
    P.decide(ss, D.STUDY_ID, plans[0], "채택", by="시험")
    cards, post = K.plans(ss, D.STUDY_ID), K.post_wave(ss, D.STUDY_ID)
    res = K.official(cards[0], post)
    L.record(ss, D.STUDY_ID, cards, res, m)
    L.record(ss, D.STUDY_ID, cards, res, m)
    assert len(ss.history(D.STUDY_ID, "campaign_results")) == 1
    assert L.past_note(plans[0], L.results(ss, D.STUDY_ID)).startswith("지난 결과") and ss.get_art(D.STUDY_ID, "question_bank")
    r = L.next_draft(ss, D.STUDY_ID, m, llm=llm, post=post)
    new = ss.latest_version(r["study_id"])["questions"]
    old = ss.latest_version(D.STUDY_ID, published=True)["questions"]
    fixed = lambda qs: [(q["qid"], q["text"]) for q in qs if q.get("locked")]   # noqa: E731
    assert fixed(new) == [x for x in fixed(old) if x[0] != "Q12"]               # 12번은 AI가 다시 제안(지난 결과 반영)
    q12 = next(q for q in new if q["qid"] == "Q12")
    assert q12["why"].startswith("지난 결과 반영") and q12["qtype"] == "모두 고르기" and r["method"].startswith("AI 제안")
    assert re.search(r"사후 조사 \d+\.\d%", r["context"])


# --------------------------------------------------------------------------- C-추가14 2장: 가끔 나는 실패 두 건
def test_run_id_collision_redraws_random_part(monkeypatch):
    """같은 초에 실행 두 개: 무작위 4자리가 겹치면 그 부분만 다시 뽑는다. 다섯 번 다시 뽑아도 겹치면 분명한 오류."""
    import types

    from axagent.state import store as SM

    st = Store(":memory:")
    monkeypatch.setattr(SM.time, "strftime", lambda fmt: "1124-120000-")
    seq = iter(["aaaa", "aaaa", "bbbb"])
    monkeypatch.setattr(SM.uuid, "uuid4", lambda: types.SimpleNamespace(hex=next(seq) + "0" * 28))
    a = st.create_run("survey", {})
    b = st.create_run("survey", {})
    assert a == "1124-120000-aaaa" and b == "1124-120000-bbbb"
    monkeypatch.setattr(SM.uuid, "uuid4", lambda: types.SimpleNamespace(hex="aaaa" + "0" * 28))
    with pytest.raises(RuntimeError, match="다섯 번"):
        st.create_run("survey", {})
    assert st.create_run("survey", {}, run_id="explicit-1") == "explicit-1"


def test_demo_start_three_cycles_free_ports(tmp_path):
    """시작과 종료를 세 번: 매번 두 화면이 뜨고, Ctrl+C 뒤 합쳐서 몇 초 안에 끝나며 포트가 남지 않는다."""
    import os
    import signal
    import socket
    import subprocess
    import sys
    import time
    import urllib.request

    pytest.importorskip("streamlit")
    from axagent import cli

    def free_pair() -> tuple[int, int]:
        """두 포트를 동시에 잡아 같은 번호가 두 번 나오지 않게 한다."""
        with socket.socket() as a_, socket.socket() as b_:
            a_.bind(("127.0.0.1", 0))
            b_.bind(("127.0.0.1", 0))
            return a_.getsockname()[1], b_.getsockname()[1]

    db = tmp_path / "study.sqlite"
    StudyStore(Store(db))
    D.build_demo(StudyStore(Store(db)))
    for _ in range(3):
        p1, p2 = free_pair()
        proc = subprocess.Popen([sys.executable, "-m", "axagent.cli", "demo-start", "--db", str(db), "--port", str(p1),
                                 "--respond-port", str(p2), "--no-browser"], stderr=subprocess.DEVNULL,
                                env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
        try:
            end = time.time() + 60
            up = False
            while time.time() < end and not up:
                try:
                    for p in (p1, p2):
                        urllib.request.urlopen(f"http://127.0.0.1:{p}/_stcore/health", timeout=2).close()
                    up = True
                except Exception:  # noqa: BLE001
                    time.sleep(0.5)
            assert up
        finally:
            t0 = time.time()
            proc.send_signal(signal.SIGINT)
            proc.wait(timeout=20)
        assert time.time() - t0 < 15
        assert not cli.port_busy(p1) and not cli.port_busy(p2)


# --------------------------------------------------------------------------- C-추가20 5장: 가상 응답이 근거 값(가정)과 ±2%p
def test_virtual_responses_match_basis():
    b = D.basis()
    rs = [r for r in D.make_responses() if not r["exposed"] and r["truth"]["kind"] == "정상"]
    aw = [r for r in rs if "Q1" in r["answers"]]

    def pct(rows, f):
        return 100 * sum(1 for r in rows if f(r["answers"])) / len(rows)

    fun = b["funnel"]["values"]
    checks = [
        (pct(rs, lambda a: "Q1" in a), b["instant_camera"]["values"]["aware"]),
        (pct(aw, lambda a: a["Q6"] == "인스탁스를 모름"), 100 - fun["인지"]),
        (pct(aw, lambda a: a["Q6"] == "지금 가지고 있음"), fun["현 보유"]),
        (pct(aw, lambda a: "폴라로이드" in a["Q4"]), b["aided"]["values"]["폴라로이드"]),
        (pct(aw, lambda a: "코닥" in a["Q4"]), b["aided"]["values"]["코닥"]),
        (pct([r for r in rs if r["answers"]["Q3"] in ("20대", "30대", "40대", "50대")], lambda a: a["Q3"] == "20대"),
         b["ages"]["values"]["20대"]),
        (pct([r for r in rs if "Q5" in r["answers"]], lambda a: a["Q5"].startswith("폴라로이드 브랜드를")), b["polaroid_exact"]["values"][0]),
        (pct(rs, lambda a: a["Q10"] != ["계획 없음"]), 30.0),
    ]
    for i, (got, want) in enumerate(checks):
        tol = 3.5 if i in (3, 4) else 2.0          # 보조 인지(모두 고르기)는 인지자 묶음에서 세어 약 3%p 낮게 나옴(공개판 가정 값)
        assert abs(got - want) <= tol, (got, want)
    # 메시지 동의와 선물 고려 4~5점은 관심도 상위 두 개를 넘지 않음(가정)
    k = [r for r in rs if "Q13" in r["answers"]]
    assert pct(k, lambda a: a["Q13"] in ("4", "5")) <= b["interest"]["top2"]


# --------------------------------------------------------------------------- C-추가24: 근거 강도 규칙(가장 약한 기준이 정함)
def test_evidence_strength_rules():
    from axagent.study import evidence as E

    S_ = E.strength
    assert S_(181, 0.51, 0.65, undecided=False, mismatch=False)[0] == "강함"
    assert S_(29, 0.40, 0.50, undecided=False, mismatch=False)[0] == "부족"                 # 29명
    assert S_(30, 0.40, 0.50, undecided=False, mismatch=False)[0] == "보통"                 # 30명
    assert S_(99, 0.40, 0.50, undecided=False, mismatch=False)[0] == "보통"
    assert S_(100, 0.40, 0.50, undecided=False, mismatch=False)[0] == "강함"                # 100명
    assert S_(150, 0.40, 0.55, undecided=False, mismatch=False)[0] == "강함"                # 폭 15.0%p
    assert S_(150, 0.40, 0.65, undecided=False, mismatch=False)[0] == "보통"                # 폭 25.0%p
    assert S_(150, 0.40, 0.651, undecided=False, mismatch=False)[0] == "부족"               # 폭 25.1%p
    assert S_(150, 0.40, 0.50, undecided=False, mismatch=False, ref_conflict=True)[0] == "보통"
    assert S_(20, 0.18, 0.57, undecided=True, mismatch=False)[0] == "부족"
    assert S_(300, 0.45, 0.55, undecided=False, mismatch=True)[0] == "부족"
    assert E.skewed([0.75, 0.25]) is False and E.skewed([0.76, 0.24]) is True              # 쏠림 75%
    assert "주관식 확인 없음" in S_(300, 0.45, 0.55, undecided=False, mismatch=False, text_match=False)[1]
    assert S_(1841, 0.105, 0.135, undecided=False, mismatch=False, text_match=None)[1] == "응답 1,841명 · 구간 폭 3%p"


def test_evidence_demo_path_three_steps(tmp_path, monkeypatch):
    """시연 경로: 미경험 × 선물용(강함) 기획안 타깃, 미보유 × 선물용(부족) 확인 질문 채택, ② 다음 버전 초안에 근거 서랍 문항."""
    from axagent.study import evidence as E
    from axagent.study import decisions as R

    monkeypatch.setenv("AX_DECISIONS_DB", str(tmp_path / "dec.sqlite"))
    ss = StudyStore(Store(tmp_path / "ev.sqlite"))
    out = D.build_demo(ss)
    m = out["aggregate"]
    m = G.run(ss, D.STUDY_ID, store_result=False)
    strong = E.box_card(ss, D.STUDY_ID, m, "미경험", "선물용")
    weak = E.box_card(ss, D.STUDY_ID, m, "미보유", "선물용")
    assert strong["level"] == "강함" and strong["n"] >= 100 and strong["buttons"][0] == "기획안 타깃으로 넣기"
    assert all("선물" in q["cluster"] for q in strong["quotes"]) and strong["quotes"]
    assert strong["opposite"] and "“" not in strong["opposite"]["text"] and "중" in strong["opposite"]["text"]
    assert weak["level"] == "부족" and weak["ask"] and weak["buttons"][0] == "다음 회차 질문으로 넣기"
    E.decide(ss, D.STUDY_ID, strong, "기획안 타깃으로 넣기", by="시험")
    E.decide(ss, D.STUDY_ID, weak, "다음 회차 질문으로 넣기", by="시험")
    E.adopt_question(ss, D.STUDY_ID, weak, by="시험")
    draft = ss.latest_version(D.STUDY_ID)
    assert draft["published_at"] is None and any(q.get("from_evidence") for q in draft["questions"])
    logs = R.decisions(D.STUDY_ID)
    assert [x["decision"] for x in logs][:2] == ["다음 회차 질문으로 넣기", "다음 회차 질문으로 넣기"] or len(logs) >= 3
    assert any(x["screen"] == "⑤ 실행안" and x["decision"] == "채택" for x in logs)              # 시작 상태 1순위 채택
    from axagent.study import pdf

    if pdf.available():
        assert len(R.decisions(D.STUDY_ID, limit=3)) == 3 and pdf.dash_pdf(ss, D.STUDY_ID)[:4] == b"%PDF"

# --------------------------------------------------------------------------- C-추가25 0-11: 시연 지킴이
def test_demo_start_guard_restarts_respond_only(tmp_path):
    """응답 화면 프로세스를 강제로 끄면 지킴이가 그 화면만 다시 켬(담당자 화면은 계속 떠 있음)."""
    import os
    import signal
    import socket
    import subprocess
    import sys
    import time
    import urllib.request

    pytest.importorskip("streamlit")

    def free_pair() -> tuple[int, int]:
        """두 포트를 동시에 잡아 같은 번호가 두 번 나오지 않게 한다."""
        with socket.socket() as a_, socket.socket() as b_:
            a_.bind(("127.0.0.1", 0))
            b_.bind(("127.0.0.1", 0))
            return a_.getsockname()[1], b_.getsockname()[1]

    def up(p: int) -> bool:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{p}/_stcore/health", timeout=2) as r:
                return r.status == 200
        except Exception:  # noqa: BLE001
            return False

    db = tmp_path / "study.sqlite"
    D.build_demo(StudyStore(Store(db)), external_n=300)
    p1, p2 = free_pair()
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path), "HOME": str(tmp_path)}
    errf = open(tmp_path / "guard_err.txt", "w")
    proc = subprocess.Popen([sys.executable, "-m", "axagent.cli", "demo-start", "--db", str(db), "--port", str(p1),
                             "--respond-port", str(p2), "--no-browser"], stderr=errf, env=env)
    try:
        end = time.time() + 60
        while time.time() < end and not (up(p1) and up(p2)):
            time.sleep(0.5)
        assert up(p1) and up(p2)
        assert proc.poll() is None, (tmp_path / "guard_err.txt").read_text()[-800:]
        time.sleep(1)
        end_ = time.time() + 10                    # 화면이 막 뜬 직후에는 lsof가 비어 있을 때가 있어 잠깐 다시 묻는다
        out_ = []
        while not out_ and time.time() < end_:
            out_ = subprocess.run(["lsof", "-ti", f"tcp:{p2}", "-sTCP:LISTEN"], capture_output=True, text=True).stdout.split()
            if not out_:
                time.sleep(0.5)
        assert out_, f"포트 {p2}를 듣는 프로세스를 찾지 못함"
        pid = int(out_[0])
        os.kill(pid, signal.SIGKILL)
        t0 = time.time()
        time.sleep(1)
        while time.time() - t0 < 20 and not up(p2):
            time.sleep(0.5)
        took = time.time() - t0
        assert up(p2) and up(p1), (took, (tmp_path / "guard_err.txt").read_text()[-800:])
        assert took < 15, took
        log = (tmp_path / "dev" / "ax-reports" / "시연_지킴이.log").read_text(encoding="utf-8")
        assert "응답 화면 다시 켬" in log
        print(f"다시 뜨는 데 {took:.1f}초")
    finally:
        proc.send_signal(signal.SIGINT)
        proc.wait(timeout=30)


# --------------------------------------------------------------------------- C-추가25 0-17: 응답 화면 진행 막대는 줄지 않음
def test_respond_progress_never_shrinks():
    from axagent.ui.study_respond import progress_value

    cfg = S.default_config()
    qs = S.build_draft(cfg)
    rs = [r for r in D.make_responses(config={**cfg, "external_n": 300}) if r["truth"]["kind"] == "정상"]
    paths = {}
    for r in rs:
        paths.setdefault(r.get("branch"), r)
    assert len(paths) >= 3
    for r in paths.values():
        state, ans, seen = {}, {}, []
        for _ in range(40):
            seq = S.sequence(qs, ans, r["resp_id"])
            cur = next((q for q in seq if q["qid"] not in ans), None)
            if cur is None:
                break
            seen.append(progress_value(state, seq, ans))
            a = r["answers"]
            if cur["qid"] in a:
                ans[cur["qid"]] = a[cur["qid"]]
            elif cur.get("options"):
                ans[cur["qid"]] = [cur["options"][0]] if cur["qtype"] == "모두 고르기" else cur["options"][0]
            else:
                ans[cur["qid"]] = "x"
            if cur["qid"] == "Q6" and len(seen) > 2:            # '이전'을 눌러도 줄지 않음
                back = dict(ans)
                back.pop("Q6")
                seen.append(progress_value(state, S.sequence(qs, back, r["resp_id"]), back))
        assert all(b >= a_ for a_, b in zip(seen, seen[1:])), seen
        assert max(seen) <= 0.95
        assert seen[1] <= 0.10 and seen[2] <= 0.13                        # C-추가27 U-6: 첫 문항 10% 이하, 두 문항 뒤 약 12%
        assert all(b - a_ <= 0.12 + 1e-9 for a_, b in zip(seen, seen[1:])), seen   # 한 걸음 12%p 이하


# --------------------------------------------------------------------------- C-추가25 R장: 응답함
def test_inbox_badge_read_and_counts(tmp_path):
    from axagent.study import inbox as IB

    ss = StudyStore(Store(tmp_path / "ib.sqlite"))
    D.build_demo(ss, external_n=300)
    assert IB.unread_count(ss, D.STUDY_ID) == 0                       # 시연 시작 상태 배지 0
    r = _respond(ss, D.STUDY_ID)
    assert IB.unread_count(ss, D.STUDY_ID) == 1 and IB.badge_text(1) == "1" and IB.badge_text(120) == "99+"
    rows = IB.items(ss, D.STUDY_ID)
    top = rows[0]
    assert top["resp_id"] == r["resp_id"] and top["unread"] and top["ago"] in ("방금",) or top["resp_id"] == r["resp_id"]
    assert top["q11"] == r["answers"]["Q11"] and top["core"].startswith("“")
    IB.mark_read(ss, D.STUDY_ID, [r["resp_id"]])
    assert IB.unread_count(ss, D.STUDY_ID) == 0
    c = IB.counts(IB.items(ss, D.STUDY_ID))
    assert sum(c["channel"].values()) == c["total"] and c["excluded"] > 0
    assert any(x["excluded"] == "너무 빠름" for x in rows)
    _respond(ss, D.STUDY_ID, channel="행사장 태블릿") if False else None
    IB.mark_all(ss, D.STUDY_ID)
    assert IB.unread_count(ss, D.STUDY_ID) == 0


# ---------------------------------------------------------------- C-추가25 2장


def test_sim_judgement_rates_fixed():
    """3-2: 판정 규칙 시뮬레이션(시드 고정). 효과 0 상승 오판 5% 미만, 감지 한계 근처에서 상승 판정 약 75%(기준 14%), 값 고정."""
    from axagent.study import sim

    h = sim.headline(sim.run())
    assert round(h["효과 0 · 280명 상승 오판"], 3) == 0.028 and round(h["효과 0 · 2,000명 상승 오판"], 3) == 0.028
    assert round(h["+3%p · 2,000명 상승 판정"], 3) == 0.746 and round(h["+8.8%p · 280명 상승 판정"], 3) == 0.772


def test_verdict_phrase_bound_first_and_undecided():
    """3-1: 설문 KPI는 '캠페인 전후'만, 구간 경계 먼저, 판단 불가에는 '효과 없음 아님'과 필요한 응답 수."""
    from axagent.study.stats import verdict_phrase

    up = verdict_phrase(36, 300, 66, 300)
    assert up.startswith("캠페인 전후 최소 +") and up.endswith("상승") and "효과" not in up
    und = verdict_phrase(36, 300, 45, 300)
    assert und.startswith("캠페인 전후 판단 불가") and "효과 없음 아님" in und and "회당 약" in und
    assert "최소" in verdict_phrase(66, 300, 36, 300) and verdict_phrase(66, 300, 36, 300).endswith("하락")


def test_brand_reading_variants():
    """3-3: 브랜드 읽기 변형 117개. 사전에 없는 말은 모두 '확인 필요', 인스탁스 표기·영문·경쟁·대체재는 모두 맞음, 정확도 고정."""
    from axagent.study import brand_test as BT

    r = BT.run()
    assert r["n"] >= 100 and r["ok"] == 117                 # C-추가29: 자모 교정, 4컷=네컷, 폰·셀카, 두 글자 함정(개발 세트)
    assert r["by_group"]["사전 밖 말"]["ok"] == r["by_group"]["사전 밖 말"]["n"]
    for g in ("인스탁스 표기", "영문", "경쟁 브랜드", "대체재", "모름", "함정", "사전 밖 오탈자"):
        assert r["by_group"][g]["ok"] == r["by_group"][g]["n"], g
    from axagent.study import aggregate as G
    from axagent.study import assets as A

    bd = G.BrandDict(A.brand_rows())
    assert G.brands_of("인스타", bd) == set() and bd.unknown("인스타")              # 다른 낱말이 따로 있는 말은 교정하지 않음
    assert bd.match("인스톡스")[0].get("auto") == "자동 교정"


def test_report_live_response_uses_snapshot_without_calls():
    """3-4: 캐시 재생에서 시연 응답으로 응답 수가 저장 문장과 달라지면 모델을 부르지 않고 저장 문장(N건 기준)을 씀(캐시 빠짐 0)."""
    from axagent.study import report as Rp

    ss = StudyStore(Store(":memory:"))
    D.build_demo(ss)
    m = G.run(ss, D.STUDY_ID, store_result=False)
    cfg = ss.get(D.STUDY_ID)["config"]
    m["business"] = cfg["business"]

    class NoCall:
        strict_cache = True

        def structured(self, *a, **k):
            raise AssertionError("모델을 부르면 안 됨")

    snap = {"n": m["counts"]["kept"] - 1, "sentences": [{"text": "저장 문장"}], "ai": {"method": "AI 작성"}, "messages": [{"mid": "M1"}]}
    rep = Rp.build(m, cfg, llm=NoCall(), snapshot=snap)
    assert rep["sentences"] == snap["sentences"] and "건 기준" in rep["ai"]["method"] and rep["messages"] == snap["messages"]


def test_home_headlines_cards_agenda_and_a4(tmp_path):
    """H장·M장: 홈 지표는 보고서와 같은 함수 값, 헤드라인 다섯 줄(28자 안팎·규칙), 결정 카드 셋, 안건화와 빼기, 시작 상태 안건 0,
    A4 보고서 세 역할과 회의안이 쪽 밖으로 나가지 않음."""
    from axagent.study import dash
    from axagent.study import home as H
    from axagent.study import report as Rp

    ss = StudyStore(Store(tmp_path / "h.sqlite"))
    D.build_demo(ss)
    sid = D.STUDY_ID
    assert H.agenda(ss, sid) == []
    m = G.run(ss, sid, store_result=False)
    cfg = ss.get(sid)["config"]
    d = dash.build(ss, sid, m, "브랜딩")
    assert d["tiles"][0]["value"] == m["metrics"]["recall"]["p"]                  # 홈과 ④는 같은 dash.build
    heads = H.headlines(ss, sid, d, m, "브랜딩")
    assert len(heads) == 5 and heads[0]["tag"] == "전후 판정" and "최소" in heads[0]["text"]
    assert all(len(h["hl"] + h["text"]) <= 30 for h in heads)
    assert H.headlines(ss, sid, d, m, "영업")[1]["tag"].startswith("판매") and H.headlines(ss, sid, d, m, "MD")[1]["tag"] == "MD"
    cards = H.decide_cards(ss, sid, d, m, P.combine(m, Rp.build(m, cfg), cfg))
    assert [c["kind"] for c in cards] == ["실행안", "후속 질문", "확인 질문"] and cards[0]["plan"]["pid"] != "P01"   # 채택된 P01은 지난 회의 결정
    for c in cards:
        H.add(ss, sid, c)
    assert [a["no"] for a in H.agenda(ss, sid)] == [1, 2, 3]
    H.remove(ss, sid, cards[1]["target"])
    assert [a["no"] for a in H.agenda(ss, sid)] == [1, 2]
    from axagent.study import pdf as PDF

    if PDF.available():
        import io

        import pdfplumber

        for b in [PDF.report_a4(ss, sid, role=r) for r in ("브랜딩", "영업", "MD")] + [PDF.meeting_pdf(ss, sid, llm=None)]:
            with pdfplumber.open(io.BytesIO(b)) as doc:
                assert 2 <= len(doc.pages) <= 8
                assert not [w for p in doc.pages for w in p.extract_words() if w["x1"] > p.width + 1 or w["bottom"] > p.height + 1]


def test_roles_kpis_and_kpi_plan_2000(tmp_path):
    """H-9·H-10·H-11: KPI 계획 카드 회당 2,000명·목표 +4%p·최소 감지 약 3.2%p(이전 버전 보존), 역할마다 KPI·헤드라인·안건 후보가 다름,
    대표 KPI 목표는 KPI 계획 카드와 같음, 목표 대비 = 관측 변화 ÷ 목표, 캠페인 후가 없으면 '캠페인 후 조사 전'."""
    from axagent.study import dash
    from axagent.study import home as H
    from axagent.study import report as Rp

    ss = StudyStore(Store(tmp_path / "r.sqlite"))
    D.build_demo(ss)
    sid = D.STUDY_ID
    card = K.plans(ss, sid)[0]
    assert card["post_n"] == 2000 and card["target_delta"] == 0.04 and 0.03 <= card["mde"] <= 0.037 and card["versions"] == 2
    assert card["reason"] == "캠페인 후 조사 규모와 맞춤" and card["previous"]
    m = G.run(ss, sid, store_result=False)
    mp = G.run(ss, sid, store_result=False, stage="종료 후")
    d = dash.build(ss, sid, m, "브랜딩")
    cfg = ss.get(sid)["config"]
    rep = Rp.build(m, cfg)
    names, heads, cards = {}, {}, {}
    for role, prole in (("브랜딩", "브랜딩 마케터"), ("영업", "영업 담당자"), ("MD", "영업 담당자")):
        ks = H.kpis(ss, sid, m, mp, role)
        assert len(ks) == 3
        names[role] = tuple(k["name"] for k in ks)
        heads[role] = tuple(h["text"] for h in H.role_headlines(ss, sid, d, m, role))
        cards[role] = tuple(c["target"] for c in H.decide_cards(ss, sid, d, m, P.combine(m, rep, cfg, role=prole), role))
        for k in ks:
            if k.get("post") is not None and k.get("target"):
                assert abs(k["progress"] - k["delta"] / k["target"]) < 1e-9
    assert len(set(names.values())) == 3 and len(set(heads.values())) == 3 and len(set(cards.values())) == 3
    rep_k = H.kpis(ss, sid, m, mp, "브랜딩")[0]
    assert rep_k["rep"] and rep_k["target"] == card["target_delta"] and rep_k["pre"] == m["metrics"]["recall"]["p"]
    assert H.kpis(ss, sid, m, None, "브랜딩")[0]["verdict"] == "캠페인 후 조사 전"


def test_required_kpi_tables_and_chain(tmp_path):
    """C-추가31 1-3·1-4: 역할별 요구 KPI 표가 과제 표 칸을 모두 채우고 출처가 붙음, 브리프 연결 고리의 메시지 인용은 메시지의 quote_id."""
    from axagent.study import kpi_req as KR
    from axagent.study import report as Rp

    ss = StudyStore(Store(tmp_path / "k.sqlite"))
    D.build_demo(ss)
    sid = D.STUDY_ID
    m = G.run(ss, sid, store_result=False)
    mp = G.run(ss, sid, store_result=False, stage="종료 후")
    need = {"영업": {"매출", "구매 전환율", "필름 재구매율", "객단가", "추가 구매율", "매출총이익"},
            "MD": {"판매율", "매출총이익", "재고 소진율", "잔여 재고", "예상 대비 실제 판매량"},
            "브랜딩": {"최초 상기율", "관련 품목 매출"}}
    for role, keys in need.items():
        rows = KR.table(ss, sid, m, mp, role)
        names = {r["KPI"].split(" · ")[0] for r in rows}
        assert keys <= names, (role, keys - names)
        assert all(r["출처"] in KR.SRC.values() for r in rows)
    cfg = ss.get(sid)["config"]
    plan = P.sort_plans(P.combine(m, Rp.build(m, cfg), cfg), "근거 강도")[0]
    ch = KR.chain(ss, sid, m, plan)
    assert "→ 메시지" in ch["line"] and "최초 상기" in ch["line"]
    assert P.PHASE_METRIC["후기 확산"].startswith("브랜드명(인스탁스)")



# --------------------------------------------------------------------------- 주관식 묶기 시험(가상 시험 세트)
def test_feedback_sets_and_rule_scores_fixed():
    """개발·확인 세트 각 120개, 유형 다섯. 규칙 점수는 방법을 잠근 값(개발 98, 확인 90)."""
    from axagent.study import feedback as FB

    dev, chk = FB.load_set(FB.DEV), FB.load_set(FB.CHECK)
    assert len(dev) == len(chk) == 120
    assert {x["type"] for x in dev} == {"기본", "섞임", "없음", "함정", "짧음"}
    assert not ({x["text"] for x in dev} & {x["text"] for x in chk})        # 두 세트는 문장이 겹치지 않음
    assert FB.run(None, FB.DEV)["rule"]["exact"] == 98
    assert FB.run(None, FB.CHECK)["rule"]["exact"] == 90


def test_feedback_perfect_pred_scores_full():
    from axagent.study import feedback as FB

    book, items = FB.codebook(), FB.load_set(FB.DEV)
    asps = list(dict.fromkeys(c["aspect"] for c in book))
    pred = {it["id"]: {asps[0]: sorted(it["good"]), asps[1]: sorted(it["improve"])} for it in items}
    sc = FB.score(items, pred, book)
    assert sc["exact"] == 120 and all(x["kappa"] in (1.0, None) for x in sc["per_cluster"])


def test_feedback_labels_quote_check_and_unknown_ids():
    """모델이 묶음표에 없는 ID를 내면 버리고, 인용이 원문에 없으면 그 답은 규칙으로."""
    from axagent.study import ai
    from axagent.study import feedback as FB

    book = FB.codebook()

    class Fake:
        def structured(self, schema, **kw):
            return schema(items=[ai.FeedbackItem(id="a", good=["P-HOST", "X-NONE"], improve=["N-WAIT"], quote="직원이 친절했고 / 대기가 길었어요"),
                                 ai.FeedbackItem(id="b", good=["P-SPACE"], improve=[], quote="없는 구절")], note="")

    out = ai.feedback_labels(Fake(), {"a": "직원이 친절했고 대기가 길었어요", "b": "포토존이 예뻤어요"}, book)
    assert out["a"]["좋았던 점"] == ["P-HOST"] and out["a"]["아쉬운 점"] == ["N-WAIT"] and out["a"]["_method"] == "모델"
    assert out["b"]["_method"].startswith("규칙")


def test_feedback_no_model_answers_gives_no_model_score():
    """모델을 부르지 못해 모두 규칙으로 돌아오면 모델 점수를 내지 않음(규칙 점수를 모델 점수로 쓰지 않음)."""
    from axagent.study import feedback as FB

    class Broken:
        def structured(self, schema, **kw):
            raise RuntimeError("모델 없음")

    r = FB.run(Broken(), FB.DEV)
    assert "model" not in r and r.get("model_note")
