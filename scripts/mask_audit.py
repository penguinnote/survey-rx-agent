"""가림 시험 (11/23 32부). 모델로 나가기 직전 요청을 가로채, 가림 사전 값(상호, 이름, 주소)이 남아 있지 않은지 본다. 실제 API는 부르지 않는다.

    .venv/bin/python scripts/mask_audit.py                  # data/mask_audit/ 아래에 DB와 보고서(mask_audit.md)

31부 갱신 실행이 자기 실행의 가림 사전(없음)을 써서 이름이 가려지지 않을 수 있었던 일 뒤에 만든 시험. 대상:
회차 실행(열 매핑, 원인 코딩, 오케스트레이터 에이전트, 처방, 카드, 검토 등), 갱신 실행(새 글 원인 코딩, 갱신 에이전트), 넘기기(오케스트레이터,
처방 고르기, 카드, 검토), 기획 연결(기획 연결 에이전트). 33부: 다음 회차(갱신 결과의 새 소식이 영업 메모로 들어간 이어 붙이기 실행),
우리 처방 결과를 쓰는 처방 다시 고르기. 36부: 고객 노하우 자유응답 읽기(답에 상호, 이름, 전화번호).

가로채는 곳: 공급자(LLM 계층 아래, 가림을 마친 뒤 실제로 보낼 시스템 지시와 사용자 글)와 에이전트 모델(Agents SDK가 모델에 넘기는 지시, 입력,
도구 결과). 가짜 에이전트 모델은 도구를 한 번 부르게 해서 도구 결과가 실린 다음 요청까지 잡고, 그다음은 실패로 멈춘다(규칙 대체 경로).
검사: 보낸 글을 기준 실행의 가림 사전으로 한 번 더 가렸을 때 바뀌면 가리지 않은 값이 있는 것(사전 값이 그대로 남음).
새 소식, 영업 메모, 기획안 제목과 본문에는 일부러 상호와 이름을 넣는다.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))


class Recorder:
    """모델로 나가는 요청을 모두 적는 공급자. 구조화 호출은 시연용 가상 모델이 답하고, 에이전트는 도구 한 번 뒤 멈춘다."""

    name, model = "openai", "gpt-5-mini"
    handles_http_retries = True
    max_output_tokens = None

    def __init__(self) -> None:
        from axagent.llm.demo import demo_provider

        self.demo = demo_provider()
        self.sent: list[dict] = []
        self.where = "?"

    def structured(self, **kw):
        self.sent.append({"where": self.where, "kind": "구조화 호출", "schema": getattr(kw.get("schema"), "__name__", ""),
                          "text": f"{kw.get('system') or ''}\n{kw.get('user') or ''}"})
        return self.demo.structured(**kw)

    def agent_model(self, model: str):
        from agents.items import ModelResponse
        from agents.models.interface import Model
        from agents.usage import Usage
        from openai.types.responses import ResponseFunctionToolCall

        rec = self

        class RecModel(Model):
            def __init__(self) -> None:
                self.model, self.turn = model, 0

            async def get_response(self, system_instructions, input, model_settings, tools, output_schema, handoffs,
                                   tracing, **kw):
                self.turn += 1
                text = input if isinstance(input, str) else json.dumps(input, ensure_ascii=False, default=str)
                rec.sent.append({"where": rec.where, "kind": f"에이전트 {self.turn}턴", "schema": "",
                                 "text": f"{system_instructions or ''}\n{text}"})
                if self.turn == 1 and tools:
                    name, args = _pick_tool(tools, text)
                    if name:
                        call = ResponseFunctionToolCall(arguments=json.dumps(args, ensure_ascii=False), call_id="c1",
                                                        name=name, type="function_call", id="fc1", status="completed")
                        return ModelResponse(output=[call], usage=Usage(), response_id=None)
                raise RuntimeError("가림 시험: 요청을 적고 멈춤(규칙 대체로)")

            def stream_response(self, *a, **k):
                raise RuntimeError("가림 시험: 스트림은 쓰지 않음")

        return RecModel()


def _pick_tool(tools, text: str) -> tuple[str | None, dict]:
    """거래처 코드를 받는 도구를 먼저(입력에 나온 코드로), 없으면 원인 코드, 없으면 인자 없는 도구."""
    code = (re.search(r"\b[A-Z]-\d{2,3}\b", text) or [None])[0]
    for want, val in (("customer_code", code), ("cause_code", "C07"), (None, None)):
        for t in tools:
            props = (getattr(t, "params_json_schema", None) or {}).get("properties") or {}
            req = (getattr(t, "params_json_schema", None) or {}).get("required") or []
            if want is None and not req:
                return t.name, {}
            if want and want in props and val:
                args = {want: val}
                args.update({r: "" for r in req if r not in args})
                return t.name, args
    return None, {}


def _agent_name(text: str) -> str:
    for key, name in (("갱신 에이전트다", "갱신 에이전트"), ("오케스트레이터다", "오케스트레이터 에이전트"), ("기획안", "기획 연결 에이전트")):
        if key in text:
            return name
    return "에이전트"


def leaks(sent: list[dict], masker) -> list[dict]:
    """가림 사전으로 한 번 더 가려서 바뀌는 요청(가리지 않은 값이 남음)."""
    out = []
    for s in sent:
        m = masker.mask_text(s["text"])
        if m != s["text"]:
            words = sorted({w for w in _diff_words(s["text"], m)})[:5]
            out.append({**s, "values": words, "text": s["text"][:200]})
    return out


def _diff_words(a: str, b: str) -> list[str]:
    import difflib

    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return [a[i1:i2] for tag, i1, i2, _, _ in sm.get_opcodes() if tag in ("replace", "delete") and a[i1:i2].strip()]


def run(out: Path) -> dict:
    import importlib.util

    from e2e_defects import _fresh, drive

    from axagent.boundary.masker import Masker, Vocabulary
    from axagent.llm import LLM
    from axagent.pipelines import registry
    from axagent.state import Runner, Store
    from axagent.track import update as up

    out.mkdir(parents=True, exist_ok=True)
    db = out / "mask.sqlite"
    _fresh(db)
    spec = importlib.util.spec_from_file_location("demo_seed", ROOT / "scripts" / "demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = {m[0]: m[1] for m in mod.seed(db, out / "demo")}
    store = Store(db)
    prov = Recorder()
    runner = Runner(store, LLM(prov, db_path=db, cache=False, retries=0, max_calls_per_run=500, max_cost_per_run=3.0), registry())
    cfg = {k: v for k, v in store.get_run(made["I"])["config"].items() if k not in ("llm_provider", "real_generated")}
    cfg.update(orchestrator="agent", llm_mapping=True, seed="가림시험")
    t0 = time.perf_counter()
    prov.where = "회차 실행"
    rid = runner.start("survey", cfg)
    run_, stops = drive(store, runner, rid, by="가림시험")
    vocab = Vocabulary.from_json(store.get(rid, "vocabulary"))
    masker = Masker(vocab)
    biz = {v: k for k, v in vocab.businesses.items()}          # 코드 → 상호 원문
    names = sorted(vocab.names)
    b04, k03 = biz.get("B-04", "B-04"), biz.get("K-03", "K-03")
    person = names[0] if names else "김가상"
    prov.where = "갱신 실행·넘기기"
    up.enqueue(store, rid, news=[
        {"customer_code": "B-04", "date": "2026-03-20", "kind": "해지 예고", "author": "가림시험", "source": "화면",
         "content": f"{b04} {person} 사장님이 다음 달 해지를 통보함. 단가 부담"},
        {"customer_code": "K-03", "date": "2026-03-21", "kind": "방문 결과", "author": "가림시험", "source": "화면",
         "content": f"{k03}에서 인화지 재고가 또 바닥났다고 {person} 님이 말함"}],
        memos=[{"customer_code": "B-04", "date": "2026-03-21", "author": "가림시험", "source": "화면",
                "content": f"{person} 사장님({b04})이 다른 곳 가격을 알아보는 중"}])
    urid = runner.start(up.UPDATE, {"base_run": rid, "update_agent": "agent", "seed": "가림시험",
                                    "force_handoff": {"reinvestigate": ["B-04"], "represcribe": ["K-03"]}})
    runner.run(urid)
    prov.where = "기획 연결"
    plan = {"title": f"{b04} 웨딩홀 포토존 필름 키트", "content": f"{person} 사장님이 요청한 포토존 필름 키트를 {b04}와 비슷한 웨딩홀에 빌려준다.",
            "target": "기업과 제휴처", "cost": "키트당 30000원", "period": "3개월"}
    prid = runner.start("plan", {"base_run": rid, "plan": plan, "update_agent": "agent", "today": cfg.get("today")})
    runner.run(prid)
    # 33부: 다음 회차(갱신 결과가 들어간 이어 붙이기 실행)와 우리 처방 결과를 쓰는 처방 다시 고르기
    from axagent.track.append import start_append

    prov.where = "다음 회차(순환)"
    nrid = start_append(store, runner, rid, [], by="가림시험")
    nrun, _ = drive(store, runner, nrid, by="가림시험")
    li = store.get(nrid, "loop_inputs") or {}
    prov.where = "우리 처방 결과 넘기기"
    store.put(rid, "rx_outcome_cases", [{"id": f"OUR-{rid[-4:]}-K-03-A11", "source": "우리 처방 결과", "cause_codes": ["C10"],
                                         "action_ids": ["A11"], "target": "K-03", "result": "성공", "virtual": False}])
    orid = runner.start(up.UPDATE, {"base_run": rid, "update_agent": "agent", "seed": "가림시험2",
                                    "force_handoff": {"represcribe": ["K-03", "B-04"]}})
    runner.run(orid)
    # 36부: 고객 노하우 자유응답 읽기(같은 경계: 가림 → 호출). 답에 상호, 이름, 주소, 전화번호를 일부러 넣음
    from axagent.cases import knowhow as khm

    prov.where = "고객 노하우 자유응답 읽기"
    addr = sorted(getattr(vocab, "addresses", {}) or {})[:1]
    kh_rows = [{"customer_code": "K-03", "question_id": khm.Q1_ID, "answer": "홍보와 SNS"},
               {"customer_code": "K-03", "question_id": khm.Q2_ID,
                "answer": f"{k03} {person} 사장님이 인스타에 후기를 올렸어요. 연락은 010-2345-6789"
                          + (f", 매장은 {addr[0]}" if addr else "")},
               {"customer_code": "B-04", "question_id": khm.Q2_ID, "answer": f"{b04}에서 행사 이벤트를 열었다고 {person} 님이 말함"}]
    kh_masker = Masker(vocab)
    kh_cases, kh_log = khm.read_answers(kh_rows, book=khm.methods(), masker=kh_masker,
                                        call=lambda schema, system, user: runner.llm.structured(
                                            schema, system=system, user=kh_masker.mask_text(user), task="knowhow", run_id=rid),
                                        run_id=rid)
    found = leaks(prov.sent, masker)
    by_where: dict[str, dict] = {}
    for s in prov.sent:
        w = by_where.setdefault(s["where"], {"requests": 0, "agent": 0, "leaks": 0, "kinds": {}})
        w["requests"] += 1
        w["agent"] += s["kind"].startswith("에이전트")
        k = s["schema"] or _agent_name(s["text"])
        w["kinds"][k] = w["kinds"].get(k, 0) + 1
    for f in found:
        by_where[f["where"]]["leaks"] += 1
    hs = store.get(urid, "update_handoffs") or []
    return {"survey": rid, "survey_status": run_["status"], "stops": len(stops), "update": urid,
            "update_status": store.get_run(urid)["status"], "plan": prid, "plan_status": store.get_run(prid)["status"],
            "handoffs": [(h["to"], h["target"], h.get("mode")) for h in hs], "sent": len(prov.sent), "by_where": by_where,
            "next_round": nrid, "next_status": nrun["status"], "loop_memos": len(li.get("memos") or []),
            "knowhow": {"cases": len(kh_cases), "model_calls": kh_log["model_calls"], "rule": kh_log["rule"],
                        "quotes": [c["quote"] for c in kh_cases]},
            "own_update": orid, "own_cases_used": (store.get(orid, "update_rx_result") or {}).get("log", {}).get("own_cases"),
            "leaks": found, "planted": {"business": b04, "person": person}, "seconds": round(time.perf_counter() - t0, 1)}


def report(r: dict) -> str:
    lines = [f"# 가림 시험 ({time.strftime('%Y-%m-%d %H:%M')})", "",
             "모델로 나가기 직전 요청(공급자 호출과 에이전트 모델 입력)을 모두 적고, 기준 실행의 가림 사전으로 한 번 더 가려 바뀌는 요청을 센다. "
             "실제 API는 부르지 않았다. 새 소식, 영업 메모, 기획안에 상호와 이름을 일부러 넣었다"
             f"(상호 '{r['planted']['business']}', 이름 '{r['planted']['person']}').", "",
             f"- 회차 실행 {r['survey']} {r['survey_status']}, 갱신 실행 {r['update']} {r['update_status']}, 기획 연결 {r['plan']} {r['plan_status']}",
             f"- 넘기기 {r['handoffs']}",
             f"- 다음 회차 {r['next_round']} {r['next_status']}(갱신 결과 새 소식 메모 {r['loop_memos']}건), "
             f"우리 처방 결과를 쓴 처방 다시 고르기 {r['own_update']} {r['own_cases_used']}",
             f"- 고객 노하우 자유응답 읽기 {r['knowhow']}(36부, 답에 상호·이름·전화번호를 넣음)",
             f"- 가로챈 요청 {r['sent']}건, 가리지 않은 값이 남은 요청 {len(r['leaks'])}건", "",
             "| 길 | 요청 | 에이전트 턴 | 남은 값 | 요청 종류(스키마나 에이전트) |", "|---|---|---|---|---|"]
    lines += [f"| {w} | {v['requests']} | {v['agent']} | {v['leaks']} | "
              + ", ".join(f"{k} {n}" for k, n in v["kinds"].items()) + " |" for w, v in r["by_where"].items()]
    if r["leaks"]:
        lines += ["", "## 남은 값", ""] + [f"- {x['where']} · {x['kind']} {x['schema']}: {x['values']}" for x in r["leaks"][:30]]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "data" / "mask_audit"))
    args = ap.parse_args()
    import os

    os.environ["OPENAI_API_KEY"] = "fake-maskaudit-not-a-real-key"     # 혹시 실제 클라이언트가 만들어져도 나가지 않게
    os.environ["OPENAI_BASE_URL"] = "http://127.0.0.1:9/v1"
    r = run(Path(args.out))
    (Path(args.out) / "mask_audit.md").write_text(report(r), encoding="utf-8")
    print(report(r))
    return 0 if not r["leaks"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
