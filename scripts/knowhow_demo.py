"""고객 노하우 시연 경로 (11/23 36부 부분 2 2-H). 고정본 '복사본'에 가상 스스로 회복 거래처와 가상 응답을 넣어 화면(돌파구의 고객 노하우 줄,
승인 ①의 새 문항, 액션 후보 카드)을 볼 수 있게 한다. 고정본 원본과 지문은 건드리지 않는다. 키 없음, 실제 호출 없음.

    .venv/bin/python scripts/knowhow_demo.py [--out DIR]

순서
1. 고정본 복사, 설정값 표 복사본에서 '고객 노하우'만 켜짐(AX_ASSETS_DIR).
2. 실행 I에 '가상' 스스로 회복 거래처 4곳(키오스크와 사진관, 원인 C12 상권 변화)을 적는다(knowhow_virtual. 시연 실행에서만 읽힘).
3. 실행 I 승인 ②(응답 캐시 재생) → 설문 단계가 돌며 회복 방법 문항 2개가 4곳에만 붙어 승인 ① 대기.
4. 가상 응답(4곳 모두 '가상', 한 곳은 '바꾼 것 없음')을 회복 방법 코드로 읽는다(가상 모델, 경계 층의 가림을 거침) → knowhow_cases.
5. 같은 원인에서 같은 회복 방법 3건 이상이고 액션 목록에 없음 → '액션 목록에 추가(고객 노하우)' 카드(기획 연결 경로, 초안은 코드).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
FIXED = ROOT / "data" / "runs" / "demo_fixed.sqlite"
CAUSE = "C12"
VIRTUAL_ACCOUNTS = ("K-01", "K-02", "K-04", "K-06")
ANSWERS = {   # 거래처 → (1번 문항 고른 것, 2번 문항 글). 모두 가상
    "K-01": ("홍보와 SNS;행사와 이벤트", "인스타그램에 손님 사진 후기를 올리기 시작했어요"),
    "K-02": ("홍보와 SNS", "블로그 리뷰 이벤트를 하니까 동네 손님이 늘었어요"),
    "K-04": ("홍보와 SNS;장비나 키오스크 위치", "SNS에 매장 사진을 자주 올렸어요"),
    "K-06": ("바꾼 것 없음", "특별히 바꾼 건 없어요"),
}


def assets_on(dst: Path, switches: tuple[str, ...] = ("고객 노하우",)) -> Path:
    src = ROOT / "docs" / "assets"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    p = dst / "thresholds.csv"
    lines = p.read_text(encoding="utf-8-sig").splitlines()
    out = []
    for ln in lines:
        name = ln.split(",", 1)[0]
        out.append(f"{name},켜짐," + ln.split(",", 2)[2] if name in switches else ln)
    p.write_text("﻿" + "\n".join(out) + "\n", encoding="utf-8")
    return dst


def _names() -> dict[str, str]:
    out = {}
    for line in (ROOT / "data" / "runs" / "demo_fixed_runs.txt").read_text(encoding="utf-8").splitlines():
        p = line.split()
        if len(p) >= 2:
            out[p[0]] = p[1].rstrip(":")
    return out


def run(out: Path) -> dict:
    from axagent.cases import knowhow as khm
    from axagent.config import Settings
    from axagent.llm import build_llm
    from axagent.llm.client import REPLAY_PROVIDER, UnavailableProvider, build_replay_llm
    from axagent.llm.demo import demo_provider
    from axagent.pipelines import registry
    from axagent.refdata import load_refdata
    from axagent.state import Runner, Store
    from axagent.track.handoff import base_masker

    db = out / "knowhow_on.sqlite"
    for p in (db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
        p.unlink(missing_ok=True)
    shutil.copyfile(FIXED, db)
    os.chmod(db, 0o644)
    assets = assets_on(out / "assets_on")
    os.environ["AX_ASSETS_DIR"] = str(assets)
    ref = load_refdata(assets)
    st = Store(db)
    s = dataclasses.replace(Settings(), db_path=db, provider=REPLAY_PROVIDER)
    llm = build_replay_llm(s, real=UnavailableProvider(s.provider, s.resolved_model, "시연 스크립트: 실제 호출 막음"))
    rn = Runner(st, llm, registry())
    i_rid = _names()["I"]
    custs = {str(c["customer_code"]): c for c in st.get(i_rid, "table:customers") or []}
    st.put(i_rid, "knowhow_virtual", {"label": khm.VIRTUAL, "accounts": [
        {"code": c, "customer_type": custs.get(c, {}).get("customer_type") or "키오스크와 사진관", "cause_codes": [CAUSE],
         "group": custs.get(c, {}).get("customer_type") or "키오스크와 사진관", "group_kind": "고객 유형", "virtual": True}
        for c in VIRTUAL_ACCOUNTS]}, step="시연:고객 노하우")
    calls0 = st.db.execute("SELECT COALESCE(MAX(rowid), 0) FROM llm_calls").fetchone()[0]
    r = st.get_run(i_rid)
    if r["status"] == "waiting_approval" and r["current_step"] == "actionplan":
        rn.approve(i_rid, by="영업 팀장")
    r = st.get_run(i_rid)
    rows = st.db.execute("SELECT COUNT(*), COALESCE(SUM(cached),0), COALESCE(SUM(cost_usd),0) FROM llm_calls WHERE rowid > ?",
                         (calls0,)).fetchone()
    q = [x for x in st.get(i_rid, "questionnaire") or [] if x.get("survey") == "회복 방법 확인 설문"]
    # 가상 응답 읽기(가상 모델, 경계 층의 가림을 거침)
    fake = build_llm(dataclasses.replace(Settings(), db_path=db), provider=demo_provider())
    masker = base_masker(st, i_rid)
    resp = []
    for c, (multi, text) in ANSWERS.items():
        resp.append({"customer_code": c, "question_id": khm.Q1_ID, "answer": multi, "round": "4(가상)"})
        resp.append({"customer_code": c, "question_id": khm.Q2_ID, "answer": text, "round": "4(가상)"})
    found = khm.find(st, i_rid, ref)
    groups = {a["code"]: a for a in found["accounts"]}
    cases, log = khm.read_answers(resp, book=khm.methods(assets), masker=masker,
                                  call=lambda schema, system, user: fake.structured(schema, system=system,
                                                                                     user=masker.mask_text(user),
                                                                                     task="knowhow", run_id=i_rid),
                                  customers=custs, causes={c: a.get("cause_codes") or [] for c, a in groups.items()},
                                  groups=groups, virtual=True, run_id=i_rid)
    st.put(i_rid, "knowhow_cases", cases, step="시연:고객 노하우")
    st.put(i_rid, "knowhow_read_log", log, step="시연:고객 노하우")
    cands = khm.candidates(cases, ref)
    plans = []
    os.environ.setdefault("AX_COMPANY_DIR", tempfile.mkdtemp(prefix="kh_"))
    for cand in cands:
        pid = khm.propose(st, rn, i_rid, cand, ref)
        if pid:
            plans.append({"run": pid, "status": st.get_run(pid)["status"], "step": st.get_run(pid)["current_step"],
                          "cause": cand["cause"], "method": cand["method_name"], "n": cand["n"]})
    ev = khm.by_cause(cases, ref.th)
    return {"db": str(db), "assets": str(assets), "I": i_rid, "I_status": f"{r['status']} @ {r['current_step']}",
            "approve_calls": {"n": rows[0], "cached": rows[1], "cost": rows[2]},
            "questions": [{k: x[k] for k in ("qid", "text", "options", "target_types")} for x in q],
            "recipients": ((st.get(i_rid, "approval_card:questionnaire") or {}).get("extra") or {}).get("recipients", {}).get(
                "회복 방법 확인 설문"),
            "found": {"accounts": [a["code"] for a in found["accounts"]], "virtual": found["virtual"],
                      "natural": khm.natural_rates(found)},
            "cases": cases, "read_log": log, "evidence": {k: [khm.line(e) for e in v] for k, v in ev.items()},
            "candidates": cands, "plans": plans}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "data" / "knowhow_demo"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        os.environ.pop(k, None)
    r = run(out)
    (out / "knowhow_demo.json").write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: r[k] for k in ("I_status", "approve_calls", "recipients", "found", "evidence", "plans", "read_log")},
                     ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
