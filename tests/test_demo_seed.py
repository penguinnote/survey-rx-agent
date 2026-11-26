"""시연용 실행(demo_seed.py). 가상 회사 문서가 지식 카드에 보이고, 사례집이 다음 단계로 넘어간다."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _mod():
    spec = importlib.util.spec_from_file_location("demo_seed", ROOT / "scripts" / "demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_demo_seed_makes_five_runs_with_knowledge_card(tmp_path):
    from axagent.review import roles
    from axagent.review.cards import ApprovalCard, card_key
    from axagent.state import Store

    made = _mod().seed(tmp_path / "d.sqlite", tmp_path / "demo")
    assert [(m[0], m[2], m[3]) for m in made] == [
        ("A", "waiting_approval", "map"), ("B", "waiting_approval", "profile"),
        ("C", "waiting_approval", "knowledge"), ("D", "waiting_approval", "cause_coding"), ("E", "waiting_approval", "actionplan"),
        ("F", "waiting_approval", "questionnaire"), ("G", "done", None), ("H", "waiting_approval", "interview"),
        ("I", "waiting_approval", "actionplan"), ("J", "waiting_approval", "questionnaire"),
        ("K", "waiting_approval", "actionplan")]                            # 18부: J 다음 분기를 이어 붙인 실행
    store = Store(tmp_path / "d.sqlite")
    c, d = made[2][1], made[3][1]

    assert store.pending_approval(c)["approver"] == roles.SALES
    card = ApprovalCard.model_validate(store.get(c, card_key("knowledge")))
    groups = {j.group for j in card.judgments}
    assert "기본 제외 (결과 있는 사례, 날짜 없음)" in groups                  # 날짜 없는 결과 사례
    out = next(j for j in card.judgments if j.group.startswith("기본 제외"))
    assert out.subject.startswith("B-202")
    items = store.get(c, "knowledge_items")
    by = {it["data"].get("summary", "")[:5]: it for it in items if it["kind"] == "사례"}
    assert "B-201" not in by and store.get(c, "knowledge_stats")["eval_chunks"] == 1   # 평가 기간 절은 보내지 않음
    assert by["S-101"]["status"] == "포함" and by["S-101"]["quote_ok"]
    assert sum(it["kind"] == "문항" for it in items) == 3

    lib = store.get(d, "case_library")                                        # 승인한 실행은 사례집이 남는다
    codes = {x["summary"][:5] for x in lib["cases"] + lib["holdout"]}
    assert {"S-101", "S-102", "S-103"} <= codes and not {"B-201", "B-202"} & codes
    assert lib["default_templates"] and lib["by_cause"]
    assert store.get(d, "cases") == lib["cases"]


def test_demo_inbox_shows_knowledge_card(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from axagent.review import roles

    made = _mod().seed(tmp_path / "d.sqlite", tmp_path / "demo")
    monkeypatch.setenv("AX_DB_PATH", str(tmp_path / "d.sqlite"))

    def app():
        from axagent.ui import inbox

        inbox.render()

    at = AppTest.from_function(app, default_timeout=30)
    at.session_state["user_role"] = roles.SALES
    at.run()
    assert not at.exception
    heads = [h.value for h in at.subheader]
    assert "지식 추출 확인" in heads and len(made) == 11
    text = " ".join(m.value for m in at.markdown)
    assert "기본 제외" in text



def test_demo_seed_interview_flow_and_replays(tmp_path):
    """H: 규칙 오케스트레이터가 고른 인터뷰가 마감을 기다림. I: 마감 뒤 B-04가 인터뷰를 별도 출처로 세어 처방 확정.
    G: 재생용 대화(실제 시험 기록 그대로)가 시연 대화로 들어 있고 손으로 고치지 않음."""
    import json
    from pathlib import Path

    from axagent.decide import interview as iv
    from axagent.state import Store

    made = {m[0]: m for m in _mod().seed(tmp_path / "d.sqlite", tmp_path / "demo")}
    store = Store(tmp_path / "d.sqlite")
    h, i, g = made["H"][1], made["I"][1], made["G"][1]
    assert store.pending_approval(h)["approver"] == "영업 담당자"
    hs = {s.account: s for s in iv.load_sessions(store, h)}
    assert set(hs) == {"B-04", "K-12"} and not any(s.demo for s in hs.values())
    assert hs["B-04"].status == iv.CONFIRMED and hs["K-12"].status == iv.HANDOFF_STATUS
    dec = {d["target"]: d for d in store.get(i, "orchestrator_decisions")}
    assert dec["B-04"]["action"] == "처방 확정" and "인터뷰" in dec["B-04"]["sources"]
    assert any(p["target"] == "B-04" for p in store.get(i, "prescriptions"))
    lib = json.loads((Path("docs/assets/interview_replays.json")).read_text(encoding="utf-8"))
    gs = iv.load_sessions(store, g)
    assert len(gs) == 4 and all(s.demo and s.replay_source.startswith(lib["source"]) for s in gs)
    by_scene = {c["scene"]: c for c in lib["conversations"]}
    for s in gs:
        assert [[t.role, t.text] for t in s.turns] == by_scene[s.hypothesis["reason"]]["transcript"]   # 고치지 않음
    assert iv.demo_evidence(gs, "S-101") and not iv.demo_evidence(gs, "S-999")


def test_demo_seed_is_the_same_every_time(tmp_path):
    """시연 데이터는 실행마다 같아야 한다(리허설과 본선 화면이 같게). 11/20: 무작위 씨앗이 실행 ID(시각과 임의 문자)였던 탓에
    심층 조사 무작위 후보와 묶음 나누기가 실행마다 달라져, H의 인터뷰 대상이 가끔 바뀌어 이 파일의 시험이 한 번 실패했다."""
    from axagent.state import Store

    def snapshot(folder):
        made = {m[0]: m[1] for m in _mod().seed(folder / "d.sqlite", folder / "demo")}
        store = Store(folder / "d.sqlite")
        out = {}
        for label, rid in sorted(made.items()):
            out[label] = {
                "candidates": store.get(rid, "deep_candidates"),
                "decisions": [(d["target"], d["action"], d.get("cause_codes")) for d in store.get(rid, "orchestrator_decisions") or []],
                # 처방은 행마다 액션 하나(action_id). 예전에는 action_ids를 읽어 늘 None이라 액션은 비교하지 않았다(16부에 고침)
                "prescriptions": [(p["target"], p.get("action_id")) for p in store.get(rid, "prescriptions") or []],
                "questionnaire": [(q["qid"], q["text"], q["options"]) for q in store.get(rid, "questionnaire") or []],
                "seed": store.get_run(rid)["config"].get("seed"),
            }
        return out

    a, b = snapshot(tmp_path / "a"), snapshot(tmp_path / "b")
    assert a["H"]["seed"] == "시연"
    for label in a:
        diff = {k: (a[label][k], b[label][k]) for k in a[label] if a[label][k] != b[label][k]}
        assert not diff, (label, diff)


def test_seed_falls_back_to_data_fingerprint_not_run_id(tmp_path):
    from axagent.llm import LLM
    from axagent.llm.demo import demo_provider
    from axagent.pipelines import registry
    from axagent.state import Runner, Store

    files = _mod().write_files(tmp_path / "f", docs=False)
    store = Store(tmp_path / "d.sqlite")
    runner = Runner(store, LLM(demo_provider(), db_path=tmp_path / "d.sqlite", cache=False), registry())
    seeds = []
    for _ in range(2):
        rid = runner.start("survey", {"inputs": files, "llm_mapping": False, "llm_provider": "fake-demo",
                                      "raw_dir": str(tmp_path / "raw")})
        runner.run(rid)
        seeds.append(store.get(rid, "data_seed"))
    assert seeds[0] == seeds[1] and seeds[0].startswith("data-")


def test_demo_run_k_shows_new_risk_recovery_and_rx_response(tmp_path):
    """18부: 실행 K(J + 다음 분기)의 변화 화면에 새로 위험해진 곳, 회복 중인 곳, 처방 반응이 보인다. 방문 브리핑 3곳(실행 I)."""
    from axagent.state import Store

    made = {m[0]: m[1] for m in _mod().seed(tmp_path / "d.sqlite", tmp_path / "demo")}
    store = Store(tmp_path / "d.sqlite")
    ch = store.get(made["K"], "changes")
    assert ch["base_run"] == made["J"]
    assert [x["code"] for x in ch["items"]["new_risky"]] == ["B-202"]
    assert [x["code"] for x in ch["items"]["recovering"]] == ["S-102"] and "새 자료 안" in ch["items"]["recovering"][0]["basis"]
    rx = {x["code"]: x for x in ch["items"]["rx_response"]}
    assert set(rx) == {"B-201", "개인 고객"} and all(x["actual_change"] > 0 for x in rx.values())
    assert rx["개인 고객"]["segment"] and not rx["B-201"].get("segment")      # 세그먼트 처방 반응(실제 J는 개인 고객만 처방)
    assert len(store.get(made["I"], "briefs") or {}) == 3
    assert all(store.get_run(r)["config"].get("today") == "2026-11-24" for r in made.values())
