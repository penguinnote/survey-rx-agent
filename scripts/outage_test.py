"""OpenAI 전체 장애 시험 (11/21). 모든 모델 호출이 실패하는 상황을 가짜 오류로 만든다. 실제 API는 부르지 않는다.

    .venv/bin/python scripts/outage_test.py                 # data/outage_test/ 아래에 데이터, DB, 보고서(outage_report.md)

결함 데이터(scripts/fake_defects.py)로 처음부터 끝까지 돌리며 승인 지점마다 그대로 승인한다. 공급자는 이름만 openai이고
부를 때마다 'HTTP 503 서비스 장애'를 낸다. 오케스트레이터 에이전트의 모델도 이 공급자가 만들고(공통 클라이언트 LLM.agent_model),
네트워크 없이 503을 낸다. LLM 열 매핑과 오케스트레이터 에이전트를 켜서 대체 경로를 모두 지나가게 한다.
확인하는 것: 실행이 끝까지 도는지, 규칙 대체로 결과가 나오는지, 화면과 결과물에 '규칙 대체로 낸 결과' 표시가 붙는지,
비용이 0이고 실패 기록이 남는지.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

FALLBACK = "규칙 대체로 낸 결과"


class Down:
    """부를 때마다 503을 내는 공급자(OpenAI 전체 장애 흉내)."""

    name, model = "openai", "gpt-5-mini"
    handles_http_retries = True            # SDK가 이미 다시 보낸 뒤라고 보고 이 계층은 다시 부르지 않는다
    max_output_tokens = None

    def __init__(self) -> None:
        self.calls = 0
        self.agent_calls = 0

    def structured(self, **kw):
        from e2e_defects import FakeHTTPError

        self.calls += 1
        raise FakeHTTPError(503, "OpenAI 서비스 장애 (흉내): 모든 호출 실패")

    def web_search(self, **kw):
        """web_search도 503(8부 시장 사례 조사 실패 흉내)."""
        from e2e_defects import FakeHTTPError

        self.calls += 1
        raise FakeHTTPError(503, "OpenAI 서비스 장애 (흉내): 검색 실패")

    def agent_model(self, model: str):
        """에이전트 모델도 네트워크 없이 503을 낸다. LLM.agent_model이 이것을 부른다."""
        from agents.models.interface import Model
        from e2e_defects import FakeHTTPError

        prov = self

        class DownModel(Model):
            def __init__(self) -> None:
                self.model = model

            async def get_response(self, *a, **k):
                prov.agent_calls += 1
                raise FakeHTTPError(503, "OpenAI 서비스 장애 (흉내): 모든 호출 실패")

            def stream_response(self, *a, **k):
                raise FakeHTTPError(503, "OpenAI 서비스 장애 (흉내): 모든 호출 실패")

        return DownModel()


DEAD = "http://127.0.0.1:9/v1"              # 닫힌 포트: 혹시 클라이언트가 만들어져도 이 컴퓨터 밖으로 나가지 않는다


FAKE_KEY = "fake-outage-test-not-a-real-key"


def block_real_api() -> None:
    """한 겹 더 막는다. 에이전트 모델은 이제 공통 클라이언트(공급자)만 만들지만(11/21 첫 시험에서 .env의 키로 2번 나간 뒤 고침),
    키를 가짜 값으로 바꾸고 주소를 닫힌 포트로 돌려 둔다."""
    import os

    os.environ["OPENAI_API_KEY"] = FAKE_KEY
    os.environ["OPENAI_BASE_URL"] = DEAD
    os.environ["ANTHROPIC_API_KEY"] = FAKE_KEY


def run(out: Path, *, block: bool = True) -> dict:
    """block=False는 부르는 쪽(시험)이 이미 막아 둔 경우(monkeypatch로 되돌리게)."""
    from e2e_defects import _fresh, drive
    from fake_defects import write_defect_data

    if block:
        block_real_api()

    from axagent.llm import LLM
    from axagent.pipelines import registry
    from axagent.review import safeguards as sg
    from axagent.state import Runner, Store
    from axagent.ui import data

    out.mkdir(parents=True, exist_ok=True)
    db = out / "outage.sqlite"
    _fresh(db)
    files = write_defect_data(out / "data", hwp_dir=None)
    prov = Down()
    store = Store(db)
    llm = LLM(prov, db_path=db, cache=False, retries=0, max_calls_per_run=300, max_cost_per_run=3.0)
    runner = Runner(store, llm, registry())
    t0 = time.perf_counter()
    rid = runner.start("survey", {"inputs": files, "raw_dir": str(out / "raw"), "seed": "장애시험", "llm_mapping": True,
                                  "orchestrator": "agent"})
    run_, stops = drive(store, runner, rid, by="장애시험")
    seconds = round(time.perf_counter() - t0, 1)
    calls = [dict(r) for r in store.db.execute(
        "SELECT task, COUNT(*) AS n, SUM(ok) AS ok, COALESCE(SUM(cost_usd), 0) AS cost, MIN(error) AS error "
        "FROM llm_calls WHERE run_id = ? GROUP BY task ORDER BY MIN(id)", (rid,)).fetchall()]
    g = lambda k: store.get(rid, k)          # noqa: E731
    cards = g("rx_cards") or []
    slide = (g("eval_report") or {}).get("slide") or []
    notes = data.fallback_notes(store, rid)
    guards = {x["key"]: x for x in sg.safeguards(store, rid)}
    checks = [
        ("실행이 끝까지 돎", run_["status"] == "done", f"상태 {run_['status']}, 멈춘 승인 {len(stops)}곳"),
        ("모델 호출이 모두 실패로 기록됨(성공한 호출 0번)", bool(calls) and all(c["ok"] == 0 for c in calls)
         and all(c["error"] for c in calls), f"{sum(c['n'] for c in calls)}번, 단계 {len(calls)}개"),
        ("가짜 공급자만 부름(에이전트 모델도 공급자가 만든 가짜)",
         prov.calls + prov.agent_calls == sum(c["n"] for c in calls) and prov.agent_calls > 0,
         f"구조화 호출 {prov.calls}번, 오케스트레이터 에이전트 {prov.agent_calls}번(모두 실패로 기록)"),
        ("비용 0", sum(c["cost"] or 0 for c in calls) == 0, f"${sum(c['cost'] or 0 for c in calls):.4f}"),
        ("열 매핑은 규칙 제안으로", any(FALLBACK in str(n) for n in g("mapping_notes") or []), "매핑 메모"),
        ("오케스트레이터는 규칙 결정으로", bool((g("orchestrator_log") or {}).get("fallback_batches")),
         f"대신한 묶음 {(g('orchestrator_log') or {}).get('fallback_batches')}개"),
        ("처방 고르기는 규칙으로", any(b.get("fallback") for b in (g("rx_log") or {}).get("batches") or []), "처방 묶음"),
        ("처방 카드는 코드 줄만 남기고 표시", bool(cards) and all(any(FALLBACK in c for c in x.get("checks") or [])
                                                     for x in cards), f"카드 {len(cards)}장"),
        ("검토 안 된 카드는 확인 필요", bool((g("review_log") or {}).get("not_reviewed")), "검토 기록"),
        ("성과판·슬라이드 표에 표시", any(FALLBACK in json.dumps(r, ensure_ascii=False) for r in slide),
         f"표시 붙은 행 {sum(FALLBACK in json.dumps(r, ensure_ascii=False) for r in slide)}개"),
        ("회차 진행판 맨 위 요약", any(FALLBACK in n for n in notes), f"{len(notes)}줄"),
        ("안전장치 기록의 규칙 대체 묶음", guards["fallback"]["n"] >= 3, f"{guards['fallback']['n']}개 {guards['fallback']['by']}"),
        ("설문 내보내기까지 감", bool(g("survey_export")), "다음 회차 설문 파일"),
        _cases_check(g("cases")),
        _link_check(),
    ] + _update_checks(store, runner, rid, out) + _handoff_checks(store, runner, rid, db)
    return {"run_id": rid, "status": run_["status"], "seconds": seconds, "stops": [s["step"] for s in stops],
            "calls": calls, "provider_calls": prov.calls, "checks": checks, "notes": notes, "db": str(db)}


def _update_checks(store, runner, rid: str, out: Path) -> list[tuple[str, bool, str]]:
    """31부: 갱신 에이전트 장애 경우. 공급자 장애(에이전트 실패), 키 없음, 비용 상한, 없는 근거 ID, 다른 거래처 자료 인용, 새 소식 파일 형식 오류."""
    from axagent.llm.budget import BudgetExceeded
    from axagent.llm.client import ProviderUnavailable
    from axagent.pipelines.update import start
    from axagent.track import update as up

    codes = [b["code"] for b in store.get(rid, "blindspots") or []][:3]
    watch = out / "watch"
    (watch / "news").mkdir(parents=True, exist_ok=True)
    (watch / "news" / "깨진소식.csv").write_text("고객코드,날짜,종류,내용\nX-1,2026/13/40,모름,내용\n", encoding="utf-8")
    up.enqueue(store, rid, news=[{"customer_code": codes[0], "date": "2026-03-20", "kind": "해지 예고", "content": "해지 통보",
                                   "author": "장애시험", "source": "화면"}])
    cfg = store.get_run(rid)["config"]
    urid = runner.start(up.UPDATE, {"base_run": rid, "update_agent": "agent", "watch_dir": str(watch), "seed": cfg.get("seed")})
    runner.run(urid)
    urun = store.get_run(urid)
    ulog = store.get(urid, "update_log") or {}
    inp = store.get(urid, "update_inputs") or {}
    dec = store.get(urid, "update_decisions") or []
    out_rows = [("갱신 에이전트 실패(공급자 장애) → 규칙 대체, 갱신 실행은 끝까지",
                 urun["status"] in ("done", "waiting_approval") and str(ulog.get("mode", "")).startswith("규칙")
                 and any(up.ALERT in d["actions"] for d in dec), f"상태 {urun['status']}, 방식 {ulog.get('mode')}"),
                ("새 소식 파일 형식 오류는 '읽지 못함'으로 남고 멈추지 않음", any("깨진소식" in p for p in inp.get("problems") or []),
                 f"문제 {len(inp.get('problems') or [])}건")]
    d = up.UpdateData(targets=codes[:2], news=[{"id": "N-1", "customer_code": codes[0], "kind": "방문 결과", "content": "방문"},
                                               {"id": "N-2", "customer_code": codes[1], "kind": "방문 결과", "content": "방문"}],
                      memos=[], numbers={}, new_causes={}, prior={}, blind={}, texts=[], cases=[])
    for label, exc in (("키 없음", ProviderUnavailable("OPENAI_API_KEY가 없음")), ("비용 상한", BudgetExceeded("비용 상한"))):
        rows, meta = up.decide(codes[:2], d, ask=lambda t, e=exc: (_ for _ in ()).throw(e), log=[])
        out_rows.append((f"갱신 에이전트 {label} → 규칙 대체", meta["mode"] == "규칙(에이전트 실패)" and all(r["by"] == "규칙" for r in rows),
                         meta.get("fallback", "")[:60]))
    for label, ev in (("없는 근거 ID", "N-404"), ("다른 거래처 자료 인용", "N-2")):
        bad = up.UpdateBatch(decisions=[up.UpdateDecision(target=codes[0], actions=[up.TODO], todo="방문", role="영업 담당자",
                                                          question="", reason="방문 결과", evidence_ids=[ev])], note="")
        rows, meta = up.decide([codes[0]], d, ask=lambda t, b=bad: (b, {}), log=[])
        out_rows.append((f"{label} → 한 번 다시 묻고 규칙 대체(막힘)", meta["retried"] and rows[0]["by"] == "규칙",
                         "; ".join(meta.get("problems_final") or [])[:80]))
    return out_rows


class Broke(Down):
    """32부: 비용 상한에 닿은 것처럼 모든 호출이 BudgetExceeded를 낸다."""

    def structured(self, **kw):
        from axagent.llm.budget import BudgetExceeded

        self.calls += 1
        raise BudgetExceeded("비용 상한(AX_MAX_COST_USD)에 닿음 (흉내)")

    def agent_model(self, model: str):
        from agents.models.interface import Model

        from axagent.llm.budget import BudgetExceeded

        class BrokeModel(Model):
            def __init__(self) -> None:
                self.model = model

            async def get_response(self, *a, **k):
                raise BudgetExceeded("비용 상한(AX_MAX_COST_USD)에 닿음 (흉내)")

            def stream_response(self, *a, **k):
                raise BudgetExceeded("비용 상한(AX_MAX_COST_USD)에 닿음 (흉내)")
        return BrokeModel()


def _handoff_checks(store, runner, rid: str, db: Path) -> list[tuple[str, bool, str]]:
    """32부: 넘기기 장애. 넘겨받은 오케스트레이터 실패, 처방 경로 실패(공급자 장애), 비용 상한 → 같은 검사를 거치는 규칙 대체."""
    from axagent.llm import LLM
    from axagent.pipelines import registry
    from axagent.state import Runner
    from axagent.track import update as up

    codes = [b["code"] for b in store.get(rid, "blindspots") or []][:2]
    cfg = {"base_run": rid, "update_agent": "agent", "seed": store.get_run(rid)["config"].get("seed"),
           "force_handoff": {"reinvestigate": [codes[0]], "represcribe": [codes[1]]}}
    rows = []
    for label, rn in (("공급자 장애", runner),
                      ("비용 상한", Runner(store, LLM(Broke(), db_path=db, cache=False, retries=0), registry()))):
        urid = rn.start(up.UPDATE, dict(cfg))
        rn.run(urid)
        run_ = store.get_run(urid)
        hs = store.get(urid, "update_handoffs") or []
        orch = next((h for h in hs if h.get("to") == "오케스트레이터"), {})
        rx = store.get(urid, "update_rx_result") or {}
        rmode = (rx.get("log") or {}).get("mode", "")
        picks = [p for p in rx.get("prescriptions") or []]
        if label == "공급자 장애":
            rows.append(("넘겨받은 오케스트레이터 실패 → 그 거래처만 규칙 결정",
                         str(orch.get("mode", "")).startswith("규칙") and bool(orch.get("final")),
                         f"방식 {orch.get('mode')}, 결정 {(orch.get('final') or {}).get('action') or (orch.get('final') or {}).get('status')}"))
            rows.append(("처방 경로 실패 → 규칙 대체(후보 거르기와 한도는 같은 검사), 갱신은 끝까지",
                         rmode.startswith("규칙") and run_["status"] in ("done", "waiting_approval"),
                         f"방식 {rmode}, 처방 {len(picks)}건, 상태 {run_['status']}"))
        else:
            rows.append(("넘기기 중 비용 상한 → 오케스트레이터와 처방 경로 모두 규칙 대체",
                         str(orch.get("mode", "")).startswith("규칙") and rmode.startswith("규칙")
                         and run_["status"] in ("done", "waiting_approval"),
                         f"오케스트레이터 {orch.get('mode')}, 처방 {rmode}, 상태 {run_['status']}"))
    return rows


def _cases_check(cases: dict | None) -> tuple[str, bool, str]:
    """8부: 사례 조사 단계가 실패해도 멈추지 않고, 조사한 묶음은 '조사 실패'로 남는다(검색 실패)."""
    from axagent.cases import market as mk

    m = (cases or {}).get("market") or {}
    ok = cases is not None and all(v.get("status") == mk.FAILED for v in m.values())
    return ("사례 조사(검색) 실패는 묶음만 '조사 실패', 실행은 이어짐", ok,
            f"조사 묶음 {len(m)}개, 상태 {sorted({v.get('status') for v in m.values()}) or '조사 묶음 없음'}")


def _link_check() -> tuple[str, bool, str]:
    """8부: 열리지 않는 링크(닫힌 포트)는 '열리지 않음'으로 빼고 화면에 내보내지 않는다."""
    from axagent.cases import links as lk
    from axagent.cases import market as mk

    chk = lk.check(DEAD + "/case", timeout=2)
    res = {"sources": [{"id": "S1", "url": DEAD + "/case", "title": "", "kind": "기타"}], "links": {"S1": chk}}
    return ("링크 확인 실패는 화면에 내보내지 않음", chk["state"] == lk.BROKEN and mk.visible_sources(res) == [],
            f"상태 {chk['state']}, 보이는 출처 {len(mk.visible_sources(res))}건")


def report(r: dict) -> str:
    ok = sum(1 for _, passed, _ in r["checks"] if passed)
    lines = [f"# OpenAI 전체 장애 시험 ({time.strftime('%Y-%m-%d %H:%M')})", "",
             "모든 모델 호출이 'HTTP 503 서비스 장애'로 실패하는 가짜 공급자로 결함 데이터를 처음부터 끝까지 돌렸다. 실제 API는 부르지 않았다.",
             "", f"- 실행 {r['run_id']} · 상태 {r['status']} · {r['seconds']}초 · 승인 지점 {', '.join(r['stops'])}",
             f"- 확인 {ok}/{len(r['checks'])} 통과", "", "| 확인 | 결과 | 근거 |", "|---|---|---|"]
    lines += [f"| {name} | {'통과' if passed else '실패'} | {why} |" for name, passed, why in r["checks"]]
    lines += ["", "## 단계별 모델 호출 (모두 실패)", "", "| 단계 | 호출 | 성공 | 비용($) | 오류 |", "|---|---|---|---|---|"]
    lines += [f"| {c['task']} | {c['n']} | {c['ok']} | {c['cost']:.4f} | {str(c['error'])[:70]} |" for c in r["calls"]]
    lines += ["", "## 회차 진행판에 뜨는 요약", ""] + [f"- {n}" for n in r["notes"]]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "data" / "outage_test"))
    args = ap.parse_args()
    out = Path(args.out)
    r = run(out)
    (out / "outage_report.md").write_text(report(r), encoding="utf-8")
    ok = all(p for _, p, _ in r["checks"])
    print(report(r))
    print(f"보고서: {out / 'outage_report.md'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
