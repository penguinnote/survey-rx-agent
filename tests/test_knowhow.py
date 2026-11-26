"""고객 노하우 (11/23 36부 부분 2). 찾기, 묻기, 읽기, 근거, 액션 후보, 자연 회복 비율. 가상 모델이나 모델 호출 없음."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from axagent.cases import knowhow as khm
from axagent.refdata import load_refdata
from axagent.state import Store

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def _mod(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def refs(tmp_path_factory):
    d = tmp_path_factory.mktemp("a")
    kd = _mod("knowhow_demo")
    return load_refdata(), load_refdata(kd.assets_on(d / "on")), load_refdata(
        kd.assets_on(d / "both", ("고객 노하우", "자연 회복 비율 보정", "유지 가치 계산")))


def test_switches_default_off_and_rows(refs):
    off, on, both = refs
    assert not khm.is_on(off.th) and not khm.natural_on(off.th) and khm.is_on(on.th) and not khm.natural_on(on.th)
    assert khm.natural_on(both.th)
    assert khm.th_num(off.th, khm.ADJ_MIN) == 10 and khm.th_num(off.th, khm.SHOW_MIN) == 2 and khm.th_num(off.th, khm.PROPOSE_MIN) == 3


def test_codebook_and_question_text_exact(refs):
    book = khm.methods()
    assert khm.options(book) == ["가격", "상품 구성", "홍보와 SNS", "행사와 이벤트", "장비나 키오스크 위치", "운영 시간",
                                 "직원과 응대", "바꾼 것 없음", "기타"]
    qs, rec = khm.questions({"accounts": [{"code": "K-01", "customer_type": "키오스크와 사진관"}]}, refs[1])
    assert [q.text for q in qs] == ["최근 주문이 다시 늘었습니다. 지난 몇 달 동안 매장에서 바꾼 것을 모두 골라 주세요.",
                                    "그중 효과가 가장 컸던 것 한 가지를 적어 주세요."]
    assert qs[0].options == khm.options(book) and qs[0].qtype == "모두 고르기" and qs[1].qtype == "짧은 주관식"
    assert rec["codes"] == ["K-01"] and all(not q.fixed for q in qs)       # 사람이 고치거나 뺄 수 있음
    assert khm.questions({"accounts": []}, refs[1]) == ([], {})


def _run(st: Store, cfg: dict | None = None) -> str:
    return st.create_run("survey", cfg or {})


def _orders(code: str, months: dict[str, int]) -> list[dict]:
    return [{"customer_code": code, "order_date": f"{m}-15", "quantity": q, "amount": q * 1000} for m, q in months.items()]


def _synthetic(tmp_path) -> tuple[Store, str]:
    """하락 4곳(B-1 처방 없이 회복, B-2 처방 있음, B-3 회복 못 함, K-1 유형 전체가 같이 올라 흐름만큼만 회복) + 흐름 거래처."""
    st = Store(tmp_path / "s.sqlite")
    rid = _run(st)
    pre = {"2026-01": 100, "2026-02": 100, "2026-03": 100}
    rows = []
    rows += _orders("B-1", pre | {"2026-04": 40, "2026-05": 100})
    rows += _orders("B-2", pre | {"2026-04": 40, "2026-05": 100})
    rows += _orders("B-3", pre | {"2026-04": 40, "2026-05": 45})
    rows += _orders("K-1", pre | {"2026-04": 40, "2026-05": 100})
    for k in range(5, 9):
        rows += _orders(f"B-{k}", pre | {"2026-04": 100, "2026-05": 100})
        rows += _orders(f"K-{k}", pre | {"2026-04": 40, "2026-05": 100})
    st.put(rid, "table:orders", rows)
    st.put(rid, "period_split", {"eval_start": "2026-05-01"})
    t = "기업과 제휴처"
    bl = [{"code": f"B-{k}", "customer_type": t, "metric_change": -0.6 if k <= 3 else 0.0, "metric_expected": 100,
           "metric_current": 40 if k <= 3 else 100, "metric_table": "orders"} for k in (1, 2, 3, 5, 6, 7, 8)]
    bl += [{"code": f"K-{k}", "customer_type": "키오스크와 사진관", "metric_change": -0.6 if k == 1 else 0.0,
            "metric_expected": 100, "metric_current": 40, "metric_table": "orders"} for k in (1, 5, 6, 7, 8)]
    st.put(rid, "blindspots", bl)
    st.put(rid, "cause_codes", [{"customer_code": c, "codes": [{"code": "C08", "quote": "x", "quote_ok": True}]}
                                for c in ("B-1", "B-2", "B-3", "K-1")])
    st.put(rid, "action_plan", {"rows": [{"대상": "B-2", "액션": "A10 비수기 행사 연계 제안", "담당": "영업 담당"}]})
    return st, rid


def test_find_self_recovered_excludes_treated_and_flow(refs, tmp_path):
    st, rid = _synthetic(tmp_path)
    f = khm.find(st, rid, refs[1])
    assert [a["code"] for a in f["accounts"]] == ["B-1"]
    a = f["accounts"][0]
    assert a["group_kind"] == "고객 유형" and a["cause_codes"] == ["C08"] and a["adj_change"] >= 0.1
    nat = khm.natural_rates(f)["C08"]
    assert (nat["dropped"], nat["recovered"]) == (3, 1)                    # B-2는 처방이 있어 빠짐
    assert f["excluded"] == {"처방 있음": 1, "회복 못 함": 1, "업종 흐름 뺀 회복이 기준 미만": 1}


def test_read_answers_codes_quotes_none_and_fallback(refs):
    book = khm.methods()
    rows = [{"customer_code": "K-1", "question_id": "RK1", "answer": "홍보와 SNS;행사와 이벤트"},
            {"customer_code": "K-1", "question_id": "RK2", "answer": "인스타그램 후기를 올렸어요"},
            {"customer_code": "K-2", "question_id": "RK1", "answer": "바꾼 것 없음"},
            {"customer_code": "K-3", "question_id": "RK2", "answer": "매장 입구로 키오스크를 옮겼어요"},
            {"customer_code": "K-4", "question_id": "Q1", "answer": "5"}]

    class Out:
        def __init__(self, items):
            self.items = [khm.KnowhowLine(**x) for x in items]

    def call(schema, system, user):
        assert schema is khm.KnowhowBatch and "<data" in user
        return Out([{"id": "K1", "code": "R03", "quote": "인스타그램 후기를"}, {"id": "K2", "code": "R05", "quote": "없는 인용"}])

    cases, log = khm.read_answers(rows, book=book, call=call)
    by = {c["customer_code"]: c for c in cases}
    assert set(by) == {"K-1", "K-2", "K-3"}
    assert by["K-1"]["methods"] == ["R03", "R04"] and by["K-1"]["quote_ok"] and by["K-1"]["coded_by"] == "AI"
    assert by["K-2"]["none"] and by["K-2"]["methods"] == []
    assert by["K-3"]["coded_by"] == "규칙" and by["K-3"]["top_method"] == "R05" and log["quote_fail"] == 1

    def boom(*a):
        raise RuntimeError("키 없음")

    cases2, log2 = khm.read_answers(rows, book=book, call=boom)
    assert log2["fallback"].startswith("RuntimeError") and all(c["coded_by"] in ("규칙", "") for c in cases2)


def _cases(n: int, method: str = "R03", cause: str = "C12", t: str = "키오스크와 사진관", none: int = 0) -> list[dict]:
    out = [{"customer_code": f"K-{k}", "customer_type": t, "group": t, "group_kind": "고객 유형", "cause_codes": [cause],
            "methods": [method], "top_method": method, "quote": f"인스타 후기 {k}", "quote_ok": True, "none": False}
           for k in range(n)]
    out += [{"customer_code": f"N-{k}", "customer_type": t, "group": t, "group_kind": "고객 유형", "cause_codes": [cause],
             "methods": [], "quote": "", "quote_ok": False, "none": True} for k in range(none)]
    return out


def test_evidence_hidden_below_min_and_no_codes(refs):
    th = refs[1].th
    assert khm.evidence(_cases(1, none=3), "C12", group="키오스크와 사진관", th=th) is None   # 바꾼 것 없음은 세지 않음
    ev = khm.evidence(_cases(2), "C12", group="키오스크와 사진관", th=th)
    text = khm.line(ev)
    assert ev["n"] == 2 and text.startswith("같은 원인을 겪고 스스로 회복한 같은 고객 유형 고객 2곳 · 홍보와 SNS 2곳")
    assert "K-0" not in text and "K-1" not in text and ":" not in text and "→" not in text


def test_candidates_threshold_and_existing_action(refs):
    ref = refs[1]
    assert khm.candidates(_cases(2), ref) == []
    c = khm.candidates(_cases(3), ref)
    assert [(x["cause"], x["method"], x["n"]) for x in c] == [("C12", "R03", 3)]
    assert khm.candidates(_cases(3, method="R05", cause="C12"), ref) == []     # A15 기기 재배치가 C12에 이미 있음
    assert khm.candidates(_cases(3, method="R05", cause="C10"), ref)          # C10에는 맞는 액션이 없음


# --------------------------------------------------------------------------- 시연 씨앗: 승인 ①과 액션 후보 카드


def _seed(d: Path) -> dict:
    mod = _mod("demo_seed")
    return {m[0]: m[1] for m in mod.seed(d / "d.sqlite", d / "demo")}


def test_seed_questionnaire_card_and_plan_card(tmp_path, monkeypatch, refs):
    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner
    from axagent.ui import data

    made = _seed(tmp_path)
    db = tmp_path / "d.sqlite"
    st = Store(db)
    rn = Runner(st, LLM(demo_provider(), db_path=db, cache=False), registry())
    kd = _mod("knowhow_demo")
    monkeypatch.setenv("AX_ASSETS_DIR", str(kd.assets_on(tmp_path / "on")))
    monkeypatch.setenv("AX_COMPANY_DIR", str(tmp_path / "company"))
    ref = load_refdata()
    base = made["I"]
    st.put(base, "knowhow_virtual", {"accounts": [{"code": c, "customer_type": "키오스크와 사진관", "cause_codes": ["C12"],
                                                   "group": "키오스크와 사진관", "group_kind": "고객 유형"}
                                                  for c in ("K-01", "K-02", "K-04", "K-06")]})
    if st.get_run(base)["current_step"] == "actionplan":
        rn.approve(base, by="영업 팀장")
    assert st.get_run(base)["current_step"] == "questionnaire"
    qs = [q for q in st.get(base, "questionnaire") if q["survey"] == "회복 방법 확인 설문"]
    assert [q["qid"] for q in qs] == ["RK1", "RK2"]
    card = st.get(base, "approval_card:questionnaire")
    found = st.get(base, "knowhow_found")
    real = [a["code"] for a in found["accounts"] if not a["virtual"]]       # 씨앗 자료에서 실제로 찾은 곳(B-02: 처방 없이 회복)
    assert card["extra"]["recipients"]["회복 방법 확인 설문"]["codes"] == sorted(real + ["K-01", "K-02", "K-04", "K-06"])
    assert found["virtual"] == ["K-01", "K-02", "K-04", "K-06"]
    assert sum(j["group"] == "회복 방법 확인 설문" for j in card["judgments"]) == 2
    data.toggle_question(st, base, "RK2", "영업 팀장", remove=True)
    assert next(q for q in st.get(base, "questionnaire") if q["qid"] == "RK2")["status"] == data.REMOVED_BY_PERSON
    # 액션 후보 카드(기획 연결 경로, 코드 초안)
    cand = khm.candidates(_cases(3), ref)[0]
    pid = khm.propose(st, rn, base, cand, ref)
    run = st.get_run(pid)
    assert run["status"] == "waiting_approval" and run["current_step"] == "plan_approve"
    pc = st.get(pid, "approval_card:plan_approve")
    assert pc["title"].startswith("액션 목록에 추가(고객 노하우)")
    assert not any(f"K-{k}" in str(pc) for k in range(3))                  # 거래처 코드가 카드에 없음
    assert khm.propose(st, rn, base, cand, ref) is None                    # 같은 원인·방법 카드는 한 번만
    rn.approve(pid, by="영업 팀장")
    saved = st.get(pid, "plan_saved")
    from axagent.decide import planlink as pl

    row = next(r for r in pl.extra_actions() if r["액션 ID"] == saved["action_id"])
    assert row["출처"].startswith("고객 노하우") and row["적용 원인 코드"] == "C12"


def test_seed_off_has_no_knowhow(tmp_path, monkeypatch):
    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner

    made = _seed(tmp_path)
    db = tmp_path / "d.sqlite"
    st = Store(db)
    rn = Runner(st, LLM(demo_provider(), db_path=db, cache=False), registry())
    monkeypatch.delenv("AX_ASSETS_DIR", raising=False)
    base = made["I"]
    st.put(base, "knowhow_virtual", {"accounts": [{"code": "K-01", "cause_codes": ["C12"]}]})
    if st.get_run(base)["current_step"] == "actionplan":
        rn.approve(base, by="영업 팀장")
    assert not any(q["survey"] == "회복 방법 확인 설문" for q in st.get(base, "questionnaire"))
    assert st.get(base, "knowhow_found") is None


# --------------------------------------------------------------------------- 자연 회복 비율과 유지 가치를 함께 켤 때


def test_natural_and_retention_order_no_double_count(refs):
    from axagent.decide import impact as im
    from axagent.decide.prescribe import Assumptions

    both = refs[2]
    asm = Assumptions(both)
    eff = [im.RxEffect({"target": "B-1", "action_id": "A10"}, im.APPROVED, None, "필름 1팩 마진", [("B-1", "기업과 제휴처", "")],
                       10.0, 20.0, 30.0),
           im.RxEffect({"target": "B-2", "action_id": "A10"}, im.APPROVED, None, "필름 1팩 마진", [("B-2", "기업과 제휴처", "")],
                       10.0, 20.0, 30.0)]
    custs = [{"customer_code": c, "customer_type": "기업과 제휴처"} for c in ("B-1", "B-2")]
    inp = im.Inputs(customers=custs, orders=[], devices=[], device_links=[], profiles=[], prescriptions=[], targets=[],
                    plan=None, consent=[])
    inp.retention = {"accounts": {"B-2": {"kind": "해지 예고", "evidence": ["N-1"], "q": 50.0, "table": "orders"}},
                     "picks": {}, "months": 6}
    inp.natural = {"rates": {"C08": 0.25}, "accounts": {c: {"cause": "C08", "rate": 0.25, "lost_q": 40.0, "table": "orders"}
                                                         for c in ("B-1", "B-2")}}
    risk = im.apply_retention(eff, inp, asm, im.APPROVED)
    nat = im.apply_natural(eff, inp, risk)
    assert set(nat["기업과 제휴처"]) == {"B-1"}                               # 해지 위험 거래처 B-2는 자연 회복에서 빠짐
    assert nat["기업과 제휴처"]["B-1"]["gain_q"] == pytest.approx(40 * 0.25)
    assert (eff[0].q_lo, eff[0].q_mid, eff[0].q_hi) == (pytest.approx(7.5), pytest.approx(15.0), pytest.approx(22.5))
    assert (eff[1].q_mid,) == (20.0,)                                        # B-2 처방 효과는 자연 회복으로 줄지 않음
    # B-1: 조치하지 않으면 + 자연 회복 10, 처방 효과 15 → 합 25 = 자연 회복 없이 센 효과 20을 넘지 않는 한도 안(떨어진 40 안)
    assert nat["기업과 제휴처"]["B-1"]["gain_q"] + eff[0].q_mid <= 40


def test_free_text_reading_is_masked_and_positive_control():
    """자유응답 읽기로 나가는 글에 상호, 이름, 전화번호가 남지 않는다. 가림기를 빼면(양성 대조) 남는 것을 잡는다."""
    from axagent.boundary.masker import Masker, Vocabulary

    vocab = Vocabulary({"김가상"}, set(), {"가상사진관12": "K-12"})
    rows = [{"customer_code": "K-12", "question_id": "RK2", "answer": "가상사진관12 김가상 사장님이 인스타에 후기를 올림. 010-2345-6789"}]
    sent: list[str] = []

    def call(schema, system, user):
        sent.append(user)
        raise RuntimeError("기록만")

    khm.read_answers(rows, book=khm.methods(), masker=Masker(vocab), call=call)
    assert sent and all(w not in sent[-1] for w in ("가상사진관12", "김가상", "010-2345-6789"))
    khm.read_answers(rows, book=khm.methods(), masker=None, call=call)           # 양성 대조: 가림기 없음
    assert "가상사진관12" in sent[-1] and Masker(vocab).mask_text(sent[-1]) != sent[-1]


def test_natural_correction_uses_only_real_rates_with_enough_accounts(refs, tmp_path):
    st, rid = _synthetic(tmp_path)
    both = refs[2]
    nat = khm.impact_natural(st, rid, both)
    assert nat["rates"] == {"C08": pytest.approx(1 / 3, abs=1e-3)}           # 처방 없던 하락 3곳 중 1곳
    found = khm.find(st, rid, both)
    found["natural"]["C08"]["virtual"] = True
    assert khm.impact_natural(st, rid, both, found) is None                  # 가상이 섞인 비율은 보정에 쓰지 않음
    found["natural"]["C08"].update(virtual=None, dropped=1)
    assert khm.impact_natural(st, rid, both, found) is None                  # 1곳짜리 비율도 쓰지 않음
    assert khm.impact_natural(st, rid, refs[1]) is None                      # 보정 스위치 꺼짐
