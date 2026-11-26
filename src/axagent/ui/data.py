"""화면이 읽고 쓰는 값 (U1). Streamlit 없이 테스트할 수 있게 화면 코드와 나눴다.

화면은 단계를 직접 돌리지 않는다. 승인이나 반려만 기록하고, 다음 단계는 따로 띄운 작업자(axagent run)가 돌린다.
같은 실행을 두 곳에서 돌리지 않게 작업자는 실행 잠금을 잡는다.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from axagent.config import Settings
from axagent.ingest.mapping import MappingProposal, TableSummary, check_mapping
from axagent.ingest.standard import TABLES
from axagent.pipelines import registry
from axagent.review.cards import ApprovalCard, card_key
from axagent.review.reveal import Revealer
from axagent.state import Pipeline, Runner, Store

ROOT = Path(__file__).resolve().parents[3]

STATUS_KO = {"running": "진행 중", "waiting_approval": "승인 대기", "failed": "실패", "done": "완료"}


def db_path() -> Path:
    return Path(os.getenv("AX_DB_PATH") or Settings().db_path)


def sector_db_path() -> Path:
    """C-추가31 1-2: 거래처 화면(확장·더 보기)이 볼 DB. demo-start가 AX_SECTOR_DB로 거래처 시연 작업본을 붙임. 없으면 실행 기록 DB."""
    return Path(os.getenv("AX_SECTOR_DB") or db_path())


def open_store(path: Path | str | None = None) -> Store:
    """거래처 화면 기본 DB. 조사 화면은 study_common.ss()가 db_path()를 직접 씀."""
    return Store(path or sector_db_path())


RUN_ID = re.compile(r"\b\d{4}-\d{6}-[0-9a-f]{4}\b")


def run_labels(path: Path | None = None) -> dict[str, str]:
    """시연 DB 옆 '<DB 이름>_runs.txt'(restore가 씀)의 실행 이름(A~K). 없으면 빈 사전(19부: 화면에 실행 ID 대신 이름)."""
    p = path or db_path()
    # 32부: 복사본(캡처, 점검용)에는 옆 파일이 없어 ID만 보였다. 옆 파일을 먼저, 그다음 data/runs의 시연 이름 파일(고정본, 분야
    # 시연)을 본다. 실행 ID는 만든 시각이라 겹치지 않아 합쳐도 된다
    files = [p.with_name(p.stem + "_runs.txt")] + [ROOT / "data" / "runs" / n for n in
                                                   ("demo_fixed_runs.txt", "demo_sector_runs.txt", "demo_runs.txt")]
    out: dict[str, str] = {}
    for f in files:
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) >= 2 and RUN_ID.fullmatch(parts[1].rstrip(":")):
                out.setdefault(parts[1].rstrip(":"), parts[0])
    return out


def run_title(store: Store, run_id: str, labels: dict[str, str] | None = None) -> str:
    """'실행 K(11/22)'. 이름이 없으면 '실행 11/22 13:44'(만든 날짜와 시각)."""
    labels = run_labels() if labels is None else labels
    try:
        at = time.localtime(store.get_run(run_id)["created_at"])
    except (KeyError, TypeError):
        return run_id
    name = labels.get(run_id)
    return f"실행 {name}({time.strftime('%m/%d', at)})" if name else f"실행 {time.strftime('%m/%d %H:%M', at)}"


def run_label(run_id: str, labels: dict[str, str] | None = None) -> str:
    """'실행 A · 1122-…'(실행 선택과 같은 꼴, 21부). 이름이 없으면 '실행 1122-…'."""
    labels = run_labels() if labels is None else labels
    if run_id in labels:
        return f"실행 {labels[run_id]} · {run_id}"
    base = _side_base(run_id)                       # 32부: 갱신 실행은 기준 실행 이름으로('실행 I의 갱신 · …')
    if base and base in labels:
        return f"실행 {labels[base]}의 갱신 · {run_id}"
    return f"실행 {run_id}"


_SIDE: dict[str, str | None] = {}


def _side_base(run_id: str) -> str | None:
    if run_id not in _SIDE:
        try:
            run = open_store().get_run(run_id)
            _SIDE[run_id] = (run.get("config") or {}).get("base_run") if run.get("pipeline") == "update" else None
        except Exception:  # noqa: BLE001 — 실행이 없거나 DB를 못 열면 이름 없이
            _SIDE[run_id] = None
    return _SIDE[run_id]


def titled(store: Store, text: str, labels: dict[str, str] | None = None) -> str:
    """글 속 실행 ID를 실행 이름과 날짜로."""
    labels = run_labels() if labels is None else labels
    return RUN_ID.sub(lambda m: run_title(store, m.group(0), labels), text or "")


WAITING = "승인 대기"


def waited_for(run: dict[str, Any] | None, since: float) -> str:
    """기다린 시간. 21부: 고정본(시연) 실행은 고정본을 만든 시각부터 세면 시연 날 며칠째로 보여 '승인 대기'로만."""
    if run is not None and is_showcase_run(run):
        return WAITING
    return waited(since)


def waited(since: float, now: float | None = None) -> str:
    sec = max(0, int((now or time.time()) - since))
    if sec < 60:
        return "방금"
    if sec < 3600:
        return f"{sec // 60}분째"
    if sec < 86400:
        return f"{sec // 3600}시간 {sec % 3600 // 60}분째"
    return f"{sec // 86400}일째"


# --------------------------------------------------------------------------- 승인함


def load_card(store: Store, run_id: str, step: str) -> ApprovalCard | None:
    d = store.get(run_id, card_key(step))
    return ApprovalCard.model_validate(d) if d else None


def inbox_items(store: Store, role: str | None = None) -> list[dict[str, Any]]:
    """대기 중 승인 목록. role을 주면 그 역할 몫만."""
    out = []
    for a in store.pending_approvals():
        if role and a.get("approver") and a["approver"] != role:
            continue
        card = load_card(store, a["run_id"], a["step"])
        out.append({
            "approval_id": a["id"], "run_id": a["run_id"], "step": a["step"], "approver": a.get("approver") or "담당 미정",
            "title": card.title if card else a["step"], "waited": waited_for(store.get_run(a["run_id"]), a["created_at"]),
            "needs_check": sum(j.needs_check for j in card.judgments) if card else 0,
            "card": card, "summary": a.get("summary") or "",
        })
    return out


def revealer(store: Store, run_id: str) -> Revealer:
    rv = Revealer.from_artifacts(lambda k: store.get(run_id, k))
    rv.code_names = code_names(store, run_id)         # 34부: 화면에서만 원인·액션 코드 옆에 이름
    return rv


SIGNAL = "설문 신호"          # 34부: 화면 이름. 저장 산출물의 단계 값(정상·주의·사각지대·끊김)은 그대로


def stage_name(v: str | None) -> str:
    """사각지대 단계 값의 화면 이름. '정상'은 '신호 없음'."""
    return "신호 없음" if v == "정상" else (v or "")


_CODE_NAMES: dict[str, dict[str, str]] = {}


def code_names(store: Store, run_id: str) -> dict[str, str]:
    """원인 코드와 액션 ID → 이름(실행의 회사 자료 기준). 못 읽으면 빈 사전."""
    try:
        d = str(store.get_run(run_id)["config"].get("assets_dir") or "")
    except Exception:  # noqa: BLE001
        return {}
    if d not in _CODE_NAMES:
        try:
            from axagent.refdata import load_refdata

            ref = load_refdata(d or None)
            _CODE_NAMES[d] = {c.code_id: c.name for c in ref.cause_codes if c.name} | \
                {a.action_id: a.name for a in ref.all_actions if a.name}
        except Exception:  # noqa: BLE001
            _CODE_NAMES[d] = {}
    return _CODE_NAMES[d]


def start_worker(run_id: str) -> int:
    """다음 단계를 따로 띄운 작업자로 돌린다. 화면은 기다리지 않는다."""
    logs = ROOT / "data" / "runs" / "worker-logs"
    logs.mkdir(parents=True, exist_ok=True)
    log = open(logs / f"{run_id}.log", "a", encoding="utf-8")
    env = {**os.environ, "AX_DB_PATH": str(db_path().resolve())}
    p = subprocess.Popen([sys.executable, "-m", "axagent.cli", "run", run_id], cwd=ROOT, env=env, stdout=log,
                         stderr=subprocess.STDOUT, start_new_session=True)
    return p.pid


def decide(store: Store, run_id: str, approve: bool, *, by: str, comment: str | None = None,
           start: Any = None) -> str:
    """승인이나 반려를 기록하고 작업자를 띄운다. 반려 사유는 다음 LLM 호출에 붙는다."""
    runner = Runner(store, None, registry())
    appr = store.pending_approval(run_id)
    if approve:
        runner.approve(run_id, comment, by=by, resume=False)
        msg = "승인했습니다. 다음 단계를 진행합니다."
    else:
        if not (comment or "").strip():
            raise ValueError("반려 사유를 적어 주세요")
        runner.reject(run_id, comment, by=by, resume=False)
        msg = "반려했습니다. 사유를 붙여 다시 진행합니다."
    if appr:                               # 이 카드에 사람이 쓴 시간(처음 연 때부터, 상한에서 자름)
        store.close_card(appr["id"], "승인" if approve else "반려", by, card_time_cap(store, run_id))
    (start or start_worker)(run_id)
    return msg


def card_time_cap(store: Store, run_id: str) -> float:
    """설정값 표 '승인 카드 시간 상한'(분)을 초로."""
    from axagent.refdata import K, load_refdata

    return load_refdata(store.get_run(run_id)["config"].get("assets_dir")).th.num(K.CARD_TIME_CAP) * 60


# --------------------------------------------------------------------------- 매핑 고치기


def mapping_state(store: Store, run_id: str) -> tuple[MappingProposal, list[TableSummary], dict[str, list[str]]]:
    m = store.get(run_id, "mapping", MappingProposal)
    summaries = [TableSummary.model_validate(s) for s in store.get(run_id, "column_summaries") or []]
    return m, summaries, check_mapping(m, summaries)


def field_options(table: str | None) -> list[str]:
    return [""] + (TABLES[table].field_names if table in TABLES else [])


def raw_tables(store: Store, run_id: str) -> dict[str, Any]:
    """원본 표(이 컴퓨터에만 있음). 표 잇기의 키 일치율을 화면에서 다시 셀 때 쓴다."""
    from axagent.ingest.readers import Table

    return {sid: Table(d["source"], d["columns"], d["rows"]) for sid, d in (store.get(run_id, "raw_tables") or {}).items()}


def apply_table_edit(m: MappingProposal, source_id: str, *, target_table: str | None,
                     assignments: dict[str, str], question_columns: list[str],
                     constants: dict[str, str], joins: list[dict] | None = None,
                     round_by: str | None = None) -> MappingProposal:
    """원본 표 하나의 매핑을 사람이 고친 값으로 바꾼다. 사람이 고친 열은 확신 1, 이유 '담당자가 지정'.
    joins는 표 잇기 줄(target, key_column, from_table, from_key, from_value), round_by는 회차 나누기 단위(4부)."""
    data = m.model_dump()
    for t in data["tables"]:
        if t["source_id"] != source_id:
            continue
        old = {a["column"]: a for a in t["columns"]}
        cols = []
        for col, target in assignments.items():
            if not target:
                continue
            o = old.get(col)
            if o and o["target"] == target:
                cols.append(o)
            else:
                cols.append({"column": col, "target": target, "confidence": 1.0, "reason": "담당자가 지정"})
        t["target_table"] = target_table or None
        t["columns"] = cols
        t["question_columns"] = list(question_columns)
        t["constants"] = [{"target": k, "value": v} for k, v in constants.items() if k and str(v).strip()]
        if joins is not None:
            keys = ("target", "key_column", "from_table", "from_key", "from_value")
            old_j = {tuple(x[k] for k in keys): x for x in t.get("joins") or []}
            def _s(v: Any) -> str:                 # 표 편집기의 빈 칸은 None이나 NaN
                return "" if v is None or (isinstance(v, float) and v != v) else str(v).strip()

            rows = [{k: _s(j.get(k)) for k in keys} for j in joins]
            rows = [j for j in rows if all(j.values())]
            t["joins"] = [old_j.get(tuple(j[k] for k in keys)) or {**j, "reason": "담당자가 지정"} for j in rows] or None
        if round_by is not None:
            t["round_by"] = round_by or None
    return MappingProposal.model_validate(data)


def save_mapping(store: Store, run_id: str, m: MappingProposal, by: str) -> dict[str, list[str]]:
    """고친 매핑을 저장한다(터미널 put mapping과 같은 자리). 검사 결과를 돌려준다."""
    summaries = [TableSummary.model_validate(s) for s in store.get(run_id, "column_summaries") or []]
    store.put(run_id, "mapping", m, step=f"ui:{by}")
    store.event(run_id, "map", "edited", f"{by}가 화면에서 매핑을 고침")
    return check_mapping(m, summaries)


def choose_account_code(store: Store, run_id: str, source_id: str, column: str, by: str) -> list[str]:
    """담당자가 거래처 코드 후보를 고른다(11/21 나). 매핑에 넣고 표 잇기 제안을 만든 뒤, 보강 결과와 승인 카드를 다시 만든다.
    값은 이 컴퓨터의 원본 표에서만 센다(모델을 부르지 않음)."""
    from axagent.ingest.mapping import apply_account_code, enrich

    m, summaries, _ = mapping_state(store, run_id)
    raw = raw_tables(store, run_id)
    notes = apply_account_code(m, summaries, raw, source_id, column)
    old = store.get(run_id, "mapping_extras") or {}
    extras = enrich(m, summaries, raw)
    extras["dropped"] = old.get("dropped") or []
    extras["account_choice"] = {"table": source_id, "column": column, "by": by, "notes": notes}
    store.put(run_id, "mapping", m, step=f"ui:{by}")
    store.put(run_id, "mapping_extras", extras, step=f"ui:{by}")
    store.event(run_id, "map", "edited", f"{by}가 거래처 코드 후보에서 {source_id}의 '{column}'을 고름: " + "; ".join(notes))
    rebuild_mapping_card(store, run_id)
    return notes


def rebuild_mapping_card(store: Store, run_id: str) -> None:
    """지금 매핑과 보강 결과로 열 매핑 승인 카드를 다시 만든다(제안한 쪽 표시는 처음 카드를 따름)."""
    from axagent.ingest.mapping import business_index, business_link_counts
    from axagent.refdata import load_refdata
    from axagent.review import roles
    from axagent.review.cards import ConfidenceRules, card_key, mapping_card

    run = store.get_run(run_id)
    step = run.get("current_step") or "map"
    old = store.get(run_id, card_key(step)) or {}
    if old.get("kind") != "mapping":
        return
    m, summaries, issues = mapping_state(store, run_id)
    raw = raw_tables(store, run_id)
    link = business_link_counts(m, raw, business_index(m, raw)) if raw else {}
    llm_used = any(j.get("proposed_by") == "AI" for j in old.get("judgments") or [])
    card = mapping_card(m, summaries, issues, store.get(run_id, "mapping_notes") or [], link,
                        ConfidenceRules.from_ref(load_refdata(run["config"].get("assets_dir"))), step=step,
                        approver=old.get("approver") or roles.DATA, llm_used=llm_used,
                        extras=store.get(run_id, "mapping_extras") or {})
    store.put(run_id, card_key(step), card.model_dump(), step=step)


# --------------------------------------------------------------------------- 원인 코드 고치기


def save_overrides(store: Store, run_id: str, decisions: dict[str, list[str]], by: str) -> dict[str, Any]:
    """사람이 고른 코드를 cause_overrides로 저장한다. 먼저 검사해 틀린 값이면 ValueError."""
    from axagent.coding.cause import CauseResult, apply_overrides
    from axagent.refdata import load_refdata

    run = store.get_run(run_id)
    ref = load_refdata(run["config"].get("assets_dir"))
    results = [CauseResult.model_validate(x) for x in store.get(run_id, "cause_codes_draft") or []]
    overrides = {k: (v if len(v) > 1 else v[0]) for k, v in decisions.items() if v}
    apply_overrides(results, overrides, store.get(run_id, "cause_review_index") or {}, ref.cause_codes)
    store.put(run_id, "cause_overrides", overrides, step=f"ui:{by}")
    store.event(run_id, "cause_coding", "edited", f"{by}가 화면에서 원인 코드 {len(overrides)}건을 고침")
    return overrides


# --------------------------------------------------------------------------- 회차 진행판


def step_states(store: Store, run: dict[str, Any], pipe: Pipeline) -> list[dict[str, Any]]:
    skipped = {e["step"] for e in store.events(run["run_id"]) if e["kind"] == "skipped"}
    cur = run["current_step"]
    idx = {s.name: i for i, s in enumerate(pipe.steps)}
    cur_i = idx.get(cur, len(pipe.steps)) if run["status"] != "done" else len(pipe.steps)
    out = []
    for i, s in enumerate(pipe.steps):
        if s.quiet_when_off and s.enabled is not None and not s.enabled(run["config"]):
            continue                        # 켜지 않은 섹터 단계는 보이지 않음(예전 회차 진행판 그대로)
        visits = store.visits(run["run_id"], s.name)
        if s.name in skipped:
            state = "건너뜀"
        elif i < cur_i:
            state = "완료"
        elif i == cur_i:
            state = {"waiting_approval": "승인 대기", "failed": "실패", "running": "진행 중"}.get(run["status"], "대기")
        else:
            state = "대기"
        out.append({"단계": s.stage or "", "이름": s.description or s.name, "코드 이름": s.name, "상태": state,
                    "방문": visits, "승인": s.approver or ("필요" if s.requires_approval else "")})
    return out


def status_sentence(store: Store, run: dict[str, Any], pipe: Pipeline | None) -> str:
    st = run["status"]
    step = pipe.step(run["current_step"]) if pipe and run.get("current_step") and pipe.has(run["current_step"]) else None
    name = (step.description if step else run.get("current_step")) or ""
    if st == "waiting_approval":
        a = store.pending_approval(run["run_id"]) or {}
        who = a.get("approver") or "담당자"
        w = waited_for(run, a.get("created_at", time.time()))
        return f"'{name}'을(를) {who}가 확인하기를 기다리는 중입니다" + ("." if w == WAITING else f" ({w}).")
    if st == "running":
        lock = store.lock_holder(run["run_id"])
        return f"'{name}' 단계를 진행하고 있습니다." + ("" if lock else " (작업자가 없습니다. 다시 실행을 눌러 주세요)")
    if st == "failed":
        return f"'{name}' 단계에서 멈췄습니다. 오류를 확인하고 다시 실행해 주세요."
    return "모든 단계를 마쳤습니다."


def usage_by_step(store: Store, run_id: str) -> list[dict[str, Any]]:
    """단계별 LLM 호출 기록. 호출 기록은 실행 DB와 같은 파일에 있다."""
    try:
        rows = store.db.execute(
            "SELECT task, COUNT(*) AS calls, COALESCE(SUM(cached),0) AS cached, COALESCE(SUM(1-ok),0) AS errors, "
            "COALESCE(SUM(input_tokens),0) AS input_tokens, COALESCE(SUM(output_tokens),0) AS output_tokens, "
            "COALESCE(SUM(cost_usd),0) AS cost_usd FROM llm_calls WHERE run_id = ? GROUP BY task ORDER BY MIN(id)",
            (run_id,)).fetchall()
    except Exception:          # 아직 LLM을 한 번도 부르지 않은 DB
        return []
    return [dict(r) for r in rows]


def totals(usage: list[dict[str, Any]]) -> dict[str, float]:
    calls = sum(u["calls"] - u["cached"] for u in usage)      # 캐시 적중은 상한에 세지 않는다
    return {"calls": calls, "cost": round(sum(u["cost_usd"] or 0 for u in usage), 4)}


def caps() -> dict[str, float]:
    s = Settings()
    return {"calls": s.max_calls_per_run, "cost": s.max_cost_per_run}


def run_rows(store: Store, limit: int = 50) -> list[dict[str, Any]]:
    out = []
    for r in store.list_runs(limit):
        out.append({"실행": r["run_id"], "파이프라인": r["pipeline"], "상태": STATUS_KO.get(r["status"], r["status"]),
                    "현재 단계": r["current_step"] or "", "갱신": time.strftime("%m-%d %H:%M", time.localtime(r["updated_at"]))})
    return out


def llm_for(run: dict[str, Any]) -> Any:
    """이 실행에 쓸 LLM 계층. 시연 실행은 시연용 가상 모델(실제 API를 부르지 않음), 아니면 설정의 공급자."""
    from axagent.llm import build_llm
    from axagent.llm.client import REPLAY, build_replay_llm
    from axagent.llm.demo import DEMO, demo_provider

    if run["config"].get("llm_provider") == REPLAY:       # 캐시를 채운 공급자 이름과 단계 모델로(.env가 fake여도)
        return build_replay_llm(Settings(), provider=(run["config"].get("real_generated") or {}).get("provider"))
    return build_llm(Settings(), provider=demo_provider() if run["config"].get("llm_provider") == DEMO else None)


def pipeline_of(run: dict[str, Any]) -> Pipeline | None:
    return registry().get(run["pipeline"])


def start_run(store: Store, files: list[tuple[str, bytes]], *, llm_mapping: bool, demo_llm: bool,
              start: Any = None) -> str:
    """올린 파일로 새 실행을 만들고 작업자를 띄운다. 파일은 data/ 아래에만 둔다(git에 올라가지 않음)."""
    from axagent.llm.demo import DEMO

    up = ROOT / "data" / "uploads" / time.strftime("%Y%m%d-%H%M%S")
    up.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, content in files:
        p = up / Path(name).name
        p.write_bytes(content)
        paths.append(str(p))
    config: dict[str, Any] = {"inputs": paths, "llm_mapping": llm_mapping}
    from axagent.decide.planlink import assets_for_new_run

    if (extra := assets_for_new_run()):            # 31부: 승인된 기획안 액션이 있으면 새 실행부터 후보(이미 만든 실행은 그대로)
        config["assets_dir"] = extra
    if demo_llm:
        config["llm_provider"] = DEMO
    run_id = Runner(store, None, registry()).start("survey", config)
    (start or start_worker)(run_id)
    return run_id



def save_knowledge_overrides(store: Store, run_id: str, decisions: dict[str, str], by: str) -> dict[str, str]:
    """지식 추출 항목의 포함, 제외를 knowledge_overrides로 저장한다. 먼저 검사해 틀린 값이면 ValueError."""
    from axagent.knowledge.extract import KnowledgeItem, apply_overrides

    items = [KnowledgeItem.model_validate(x) for x in store.get(run_id, "knowledge_items") or []]
    overrides = {k: v for k, v in decisions.items() if v}
    if errors := apply_overrides(items, overrides):
        raise ValueError("; ".join(errors))
    store.put(run_id, "knowledge_overrides", overrides, step=f"ui:{by}")
    store.event(run_id, "knowledge", "edited", f"{by}가 화면에서 지식 추출 항목 {len(overrides)}건을 고침")
    return overrides



def save_questionnaire_edit(store: Store, run_id: str, qid: str, text: str, options_text: str, by: str,
                            form: str | None = None) -> dict:
    """승인 ①에서 영업 팀장이 고친 문항을 저장한다. 코드 검사만 다시 돌리고(자동 검수는 다시 하지 않음),
    누가 무엇을 고쳤는지 questionnaire_edits에 남긴다."""
    import time as _time

    from axagent.decide.questionnaire import Question, apply_edit
    from axagent.refdata import load_refdata

    qs = [Question.model_validate(x) for x in store.get(run_id, "questionnaire") or []]
    opts = [o for o in (x.strip() for x in options_text.replace(";", "/").split("/")) if o]
    q, res, entry = apply_edit(qs, qid, text, opts, load_refdata(), by=by, form=form)
    entry["at"] = _time.time()
    store.put(run_id, "questionnaire", [x.model_dump() for x in qs], step=f"ui:{by}")
    log = store.get(run_id, "questionnaire_edits") or []
    store.put(run_id, "questionnaire_edits", log + [entry], step=f"ui:{by}")
    store.event(run_id, "questionnaire", "edited",
                f"{by}가 승인 ① 화면에서 {qid}를 고침: '{entry['before']['text']}' → '{q.text}'"
                + (f" (코드 검사에 걸림: {'; '.join(entry['check'])[:120]})" if entry["fails"] else " (코드 검사 통과)"))
    return entry


REMOVED_BY_PERSON = "사람이 뺌"


def toggle_question(store: Store, run_id: str, qid: str, by: str, *, remove: bool) -> dict:
    """36부: 승인 ①에서 고객 노하우 문항을 빼거나 다시 넣는다(정해진 문구라 고치기 외에 빼기도 둠). 기록은 questionnaire_edits."""
    import time as _time

    from axagent.decide.questionnaire import INCLUDED

    qs = store.get(run_id, "questionnaire") or []
    q = next((x for x in qs if x["qid"] == qid), None)
    if q is None:
        raise ValueError(f"문항 {qid}가 없습니다")
    if q.get("fixed"):
        raise ValueError(f"문항 {qid}는 바꾸지 않는 문항이라 뺄 수 없습니다")
    before = q["status"]
    q["status"] = REMOVED_BY_PERSON if remove else INCLUDED
    q["edited_by"] = by
    store.put(run_id, "questionnaire", qs, step=f"ui:{by}")
    entry = {"qid": qid, "by": by, "at": _time.time(), "before": {"status": before}, "after": {"status": q["status"]},
             "check": [], "fails": False}
    store.put(run_id, "questionnaire_edits", (store.get(run_id, "questionnaire_edits") or []) + [entry], step=f"ui:{by}")
    store.event(run_id, "questionnaire", "edited", f"{by}가 승인 ① 화면에서 {qid}를 " + ("뺌" if remove else "다시 넣음"))
    return entry


# --------------------------------------------------------------------------- 승인 ② (M16)


def save_action_decisions(store: Store, run_id: str, decisions: dict[str, dict], by: str) -> dict[str, dict]:
    """승인 ② 화면에서 단위마다 고른 승인, 반려(사유 필수)를 action_decisions로 저장한다. 결정 전은 저장하지 않는다."""
    import time as _time

    from axagent.decide.actionplan import APPROVED, REJECTED, Unit, notice_blocked

    units = {u["unit_id"]: Unit.model_validate(u) for u in store.get(run_id, "action_units") or []}
    known = set(units)
    out = dict(store.get(run_id, "action_decisions") or {})
    for uid, d in decisions.items():
        if uid not in known:
            raise ValueError(f"없는 승인 단위: {uid}")
        dec, why = d.get("decision"), (d.get("reason") or "").strip()
        if dec not in (APPROVED, REJECTED):
            out.pop(uid, None)
            continue
        if dec == REJECTED and not why:
            raise ValueError(f"반려 사유를 적어 주세요: {uid}")
        if dec == APPROVED and (stop := notice_blocked(units[uid])):
            raise ValueError(f"{uid}는 승인할 수 없습니다. {stop}. 안내문 칸을 채우거나 고친 뒤 승인하세요")
        out[uid] = {"decision": dec, "reason": why, "by": by, "at": _time.time()}
    store.put(run_id, "action_decisions", out, step=f"ui:{by}")
    n_rej = sum(d["decision"] == REJECTED for d in out.values())
    store.event(run_id, "actionplan", "edited", f"{by}가 승인 ② 결정 저장: 승인 {len(out) - n_rej}개, 반려 {n_rej}개")
    return out


def action_plan_export(store: Store, run_id: str) -> tuple[list[dict], str]:
    """확정된 액션플랜을 내보낼 표로. 실명 복원은 여기서만: 거래처는 상호, 개인 고객은 동의 고객만.
    대표자 이름과 전화번호는 되돌리지 않는다."""
    import csv
    import io

    from axagent.decide.actionplan import PLAN_COLS

    plan = store.get(run_id, "action_plan") or {}
    rv = revealer(store, run_id)
    # 개인 고객 발송 목록은 따로(send_list_csv). 여기 표는 담당자별 실행 표
    rows = []
    for r in plan.get("rows") or []:
        x = {k: r.get(k, "") for k in PLAN_COLS}
        x["대상"] = rv.customer(r["대상"], r.get("고객 유형")) if r.get("고객 유형") != "개인 고객" else r["대상"]
        x["확인할 것"] = r.get("_flags", "")
        rows.append(x)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(PLAN_COLS) + ["확인할 것"])
    w.writeheader()
    w.writerows(rows)
    return rows, buf.getvalue()


def save_notice_edit(store: Store, run_id: str, unit_id: str, slots: dict[str, str], by: str) -> dict:
    """승인 ②에서 사람이 안내문 칸을 채우거나 고친다. 금지 표현과 문체 검사를 다시 돌리고, 누가 무엇을 고쳤는지 남긴다."""
    import time as _time

    from axagent.decide.actionplan import Unit, edit_notice
    from axagent.refdata import load_refdata

    run = store.get_run(run_id)
    units = [Unit.model_validate(u) for u in store.get(run_id, "action_units") or []]
    u = next((x for x in units if x.unit_id == unit_id), None)
    if u is None:
        raise ValueError(f"없는 승인 단위: {unit_id}")
    entry = edit_notice(u, slots, load_refdata(run["config"].get("assets_dir")), by=by) | {"at": _time.time()}
    store.put(run_id, "action_units", [x.model_dump() for x in units], step=f"ui:{by}")
    log = store.get(run_id, "action_notice_edits") or []
    store.put(run_id, "action_notice_edits", log + [entry], step=f"ui:{by}")
    store.event(run_id, "actionplan", "edited", f"{by}가 승인 ② 안내문을 고침: {unit_id} → {entry['status'][:120]}")
    return entry


def send_list_csv(rows: list[dict]) -> str:
    """개인 고객 발송 목록이나 대조군 목록. 회사 고객 ID만 있고 이름과 전화번호는 없다(회사 발송 시스템이 ID로 보냄)."""
    import csv
    import io

    buf = io.StringIO()
    cols = list(rows[0]) if rows else ["회사 고객 ID"]
    w = csv.DictWriter(buf, fieldnames=cols)
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


# --------------------------------------------------------------------------- 오늘 할 일 (U2 첫 화면)


def today_items(store: Store, role: str | None = None, runs: int = 20) -> dict[str, Any]:
    """역할별 오늘 할 일. 승인 대기와 확인 필요(화면마다 흩어진 것)를 모은다. role이 없으면 모든 역할."""
    from axagent.decide import actionplan as ap
    from axagent.decide import interview as iv
    from axagent.review import roles as R

    approvals = inbox_items(store, role)
    checks: list[dict[str, Any]] = []

    def add(owner: str, kind: str, run_id: str, what: str, page: str, target: str = "") -> None:
        if not role or owner == role:
            checks.append({"역할": owner, "종류": kind, "실행": run_id, "대상": target, "내용": what, "화면": page})

    for r in store.list_runs(runs):
        rid = r["run_id"]
        if r["status"] == "failed":
            add(R.DATA, "실패한 실행", rid, (r.get("error") or "")[:120], "progress")
        for c in store.get(rid, "rx_cards") or []:
            if (c.get("style") or {}).get("status") == "문체 확인 필요":
                add(R.LEAD, "처방 카드 문체 확인", rid, "문체 검사에 걸림", "progress", c["target"])
            if (c.get("review") or {}).get("status") == "확인 필요":
                add(R.LEAD, "검토 에이전트 반려 남음", rid, "검토 안 됨" if c["review"].get("not_reviewed")
                    else "검토가 끝까지 반려해 사람이 확인해야 함", "progress", c["target"])
        pending = store.pending_approval(rid) if r["status"] == "waiting_approval" else None
        if pending and pending["step"] == "actionplan":          # 지금 승인 ②를 기다리는 실행만
            for u in store.get(rid, "action_units") or []:
                unit = ap.Unit.model_validate(u)
                if (why := ap.notice_blocked(unit)):
                    add(R.LEAD, "안내문 빈칸", rid, why, "inbox", unit.title())
        for s in iv.load_sessions(store, rid):
            if s.demo:                             # 시연 대화는 할 일이 아니다
                continue
            if s.urgent:
                add(R.SALES, "담당자에게 넘긴 인터뷰", rid, f"'{s.urgent['quote']}'", "interview", s.account)
            elif s.status == iv.ACTIVE and not s.demo:
                add(R.SALES, "진행 중인 인터뷰", rid, f"{s.route} · 질문 {s.questions}개", "interview", s.account)
    by_role: dict[str, dict[str, int]] = {}
    for a in approvals:
        by_role.setdefault(a["approver"], {"승인": 0, "확인 필요": 0})["승인"] += 1
        by_role[a["approver"]]["확인 필요"] += a["needs_check"]
    for c in checks:
        by_role.setdefault(c["역할"], {"승인": 0, "확인 필요": 0})["확인 필요"] += 1
    return {"approvals": approvals, "checks": checks, "by_role": by_role}


# --------------------------------------------------------------------------- 시간 앞당기기 (B10, 시연 실행에서만)


SYNTH_DIRS = ("data/demo/", "data/e2e_defects/", "data/e2e_real/", "data/api_test/", "data/scale_test/",
              "data/outage_test/")


def synthetic_data(run: dict) -> bool:
    """가상 데이터(정답을 우리가 심은 데이터)로 만든 실행인지. config의 synthetic이 우선이고, 없으면(11/21 전 실행) 입력 파일이
    모두 시험·시연 데이터 폴더에 있는지로 본다. 실데이터는 올리기(data/uploads)로 들어와 해당하지 않는다.
    시연용 가상 모델(llm_provider)과는 따로 본다(실데이터를 가상 모델로 돌릴 수도 있어서)."""
    c = run.get("config") or {}
    if "synthetic" in c:
        return bool(c["synthetic"])
    ins = [str(x).replace("\\", "/") for x in c.get("inputs") or []]
    return bool(ins) and all(any(d in p for d in SYNTH_DIRS) for p in ins)


def is_demo_run(run: dict) -> bool:
    from axagent.llm.demo import DEMO

    return run["config"].get("llm_provider") == DEMO or bool(run["config"].get("demo"))


def is_showcase_run(run: dict) -> bool:
    """가상 데이터로 만든 시연 실행인가(시간 앞당기기를 쓸 수 있는가). 시연용 가상 모델 실행, 실제 모델로 만든 시연 실행
    (real_generated), 응답 캐시 재생 고정본(18부 fill-cache 뒤) 모두. 20부: 재생 고정본에서 앞당기기 버튼이 사라졌던 것을 고침."""
    from axagent.llm.client import REPLAY

    cfg = run["config"]
    return is_demo_run(run) or cfg.get("llm_provider") == REPLAY or bool(cfg.get("real_generated"))


def time_forward(store: Store, run_id: str, by: str) -> dict[str, Any]:
    """회차 마감으로 시간을 옮겨 다음 회차 응답 도착, 인터뷰 마감, 무응답 처리, 처방 결과를 가상으로 만든다.
    시연 실행에서만, 액션플랜이 확정된 뒤에만. 모든 결과에 '가상 결과 예시'를 붙여 time_forward 산출물로 남긴다."""
    import time as _time

    from axagent.decide import followup as fu
    from axagent.decide import interview as iv
    from axagent.decide.prescribe import Assumptions
    from axagent.refdata import K, load_refdata

    run = store.get_run(run_id)
    if not is_showcase_run(run):
        raise ValueError("시간 앞당기기는 시연 실행에서만 씁니다")
    plan = store.get(run_id, "action_plan")
    if not plan:
        raise ValueError("액션플랜이 확정된 뒤(승인 ② 뒤)에만 시간을 앞당길 수 있습니다")
    ref = load_refdata(run["config"].get("assets_dir"))
    keys = list(((store.get(run_id, "field_access") or {}).get("keys") or {}).values())
    recipients = [k["code"] for k in keys] or sorted({r["customer_code"] for r in store.get(run_id, "table:customers") or []})
    base = (store.get_run(run_id) or {}).get("config", {}).get("seed") or store.get(run_id, "data_seed") or run_id
    seed = f"{base}|{(store.get(run_id, 'summary_list') or {}).get('diagnosis_round')}"   # 같은 자료면 같은 가상 결과
    from axagent.decide.impact import TOTAL, response_rates

    rounds = list((store.get(run_id, "period_split") or {}).get("rounds") or [])
    rates = response_rates(store.get(run_id, "table:responses") or [], store.get(run_id, "table:customers") or [], rounds)
    current = rates[rounds[-1]][TOTAL] if rounds else None
    # 21부: 거래처는 가정(마감 전 70%, 다시 보낸 뒤 30%) 그대로, 개인 고객은 지금 응답률 ±5%p(가상)
    types = {str(c.get("customer_code")): c.get("customer_type") for c in store.get(run_id, "table:customers") or []}
    personal_rate = rates[rounds[-1]].get(fu.PERSONAL) if rounds else None
    dl = fu.deadline_split({fu.ACCOUNTS: [c for c in recipients if types.get(str(c)) != fu.PERSONAL],
                            fu.PERSONAL: [c for c in recipients if types.get(str(c)) == fu.PERSONAL]},
                           seed=seed, rates={fu.PERSONAL: personal_rate})
    accounts = {b["code"] for b in store.get(run_id, "blindspots") or []}
    signals = fu.next_signals(store.get(run_id, "blindspots") or [], [c for c in dl["missing"] if c in accounts],
                              cut_consecutive=ref.th.int(K.CUT_CONSECUTIVE))
    interviews = fu.interview_deadline(iv.load_sessions(store, run_id), seed=seed)
    executed = fu.execution(plan.get("rows") or [], seed=seed)
    from axagent.track import loop

    ex = loop.executed_keys(store, run_id)                 # 33부: 실행 기록이 있는 처방은 가상 비율과 관계없이 실행함
    for e in executed:
        if loop.rx_key(run_id, e["대상"], str(e["액션"]).split(" ")[0]) in ex:
            e["실행"], e["실행 기록"] = True, True
    effects = fu.effects(plan.get("rows") or [], store.get(run_id, "action_rx") or store.get(run_id, "prescriptions") or [],
                         seed=seed, executed=executed)
    ups = loop.forward_update_rows(store, run_id)          # 33부: 갱신에서 승인한 처방도 같은 규칙(씨앗은 따로라 회차 줄은 그대로)
    if ups:
        up_exec = fu.execution(ups, seed=f"{seed}|갱신")
        for e, u in zip(up_exec, ups):
            e["출처"], e["_run"] = loop.UPDATE_SRC, u["_x"]["run"]
            if u["_key"] in ex:
                e["실행"], e["실행 기록"] = True, True
        up_rx = [{"target": u["_x"]["target"], "action_id": u["_x"]["action_id"], "numbers": u["_x"]["numbers"]} for u in ups]
        up_eff = fu.effects(ups, up_rx, seed=f"{seed}|갱신", executed=up_exec)
        for e, u in zip(up_eff, ups):
            e["출처"], e["_run"] = loop.UPDATE_SRC, u["_x"]["run"]
        executed, effects = executed + up_exec, effects + up_eff
    asm = Assumptions(ref, run["config"].get("assumption_overrides"))
    l1 = asm.lever_rate("L1")
    targets = {t["target"]: t for t in store.get(run_id, "rx_targets") or []}
    base = next((t.get("per_person") for t in targets.values() if t.get("per_person")), None) or 1.0
    ctl = fu.control_compare(sorted({r["회사 고객 ID"] for r in plan.get("send_list") or []}),     # 사람 단위
                             sorted({r["회사 고객 ID"] for r in plan.get("control_list") or []}),
                             base=base, uplift=(l1.low / 100 / 2) if l1 else 0.025, seed=seed,
                             min_n=ref.th.int(K.CONTROL_JUDGE_MIN))
    out = {"at": _time.time(), "by": by, "label": fu.VIRTUAL, "deadline": dl, "recipients": len(recipients),
           "signals": signals, "interviews": interviews, "effects": effects, "control": ctl,
           "executed": executed, "months": fu.NEXT_MONTHS, "seed": seed, "current_rate": current,
           "basis": {"first_rate": fu.FIRST_RATE, "resend_rate": fu.RESEND_RATE, "swing": fu.SWING,
                     "personal_rate": personal_rate, "rate_band": fu.RATE_BAND,
                     "uplift": (l1.low / 100 / 2) if l1 else 0.025, "exec_rate": fu.EXEC_RATE}}
    store.put(run_id, "time_forward", out, step=f"ui:{by}")
    cases = loop.forward_cases(store, run_id, out)         # 33부 추가: 실행한 처방의 가상 결과를 '가상' 사례로(시연 실행에서만 셈)
    store.put(run_id, "rx_outcome_cases", cases, step=f"ui:{by}")
    out["own_cases"] = len(cases)
    store.event(run_id, "time_forward", "time_forward",
                f"{by}가 시간을 회차 마감으로 앞당김(시연, {fu.VIRTUAL}): 응답 {len(dl['responded'])}, 다시 보냄 "
                f"{len(dl['resent'])}, 늦게 온 답 {len(dl['late'])}, 무응답 {len(dl['missing'])}")
    return out


# --------------------------------------------------------------------------- 사업 효과 (U3)


def impact(store: Store, run_id: str) -> tuple[dict[str, Any], Any, Any]:
    """사업 효과 계산 결과와 입력, 단가 표. 가정값은 실행 config의 시연용 가정까지 반영한다."""
    from axagent.decide import impact as im
    from axagent.decide.prescribe import Assumptions
    from axagent.refdata import load_refdata

    run = store.get_run(run_id)
    ref = load_refdata(run["config"].get("assets_dir"))
    asm = Assumptions(ref, run["config"].get("assumption_overrides"))
    inp = im.load_inputs(store, run_id)
    from axagent.decide import retention

    inp.retention = retention.impact_inputs(store, run_id, ref)      # 36부: 유지 가치 스위치가 꺼져 있으면 None
    from axagent.cases import knowhow as khm

    found = khm.find(store, run_id, ref) if khm.is_on(ref.th) else None
    inp.natural = khm.impact_natural(store, run_id, ref, found) if found is not None else None   # 36부: 보정 스위치
    res = im.compute(inp, ref, asm)
    if found is not None:                                            # 36부: 참고 줄(고객 노하우 스위치가 켜졌을 때만)
        res["natural_ref"] = khm.natural_rates(found)
    return res, inp, (ref, asm, res["unit_table"])


def save_impact_target(store: Store, run_id: str, ctype: str, value: float | None, by: str, role: str) -> dict:
    """영업 팀장이 유형별 월 매출 목표를 고친다. None이면 기본값(처방 실행 시 기대)으로 되돌린다. 누가 언제 바꿨는지 남긴다."""
    import time as _time

    from axagent.decide.impact import TYPES
    from axagent.review.roles import LEAD

    if role != LEAD:
        raise PermissionError("월 목표는 영업 팀장만 고칠 수 있습니다")
    if ctype not in TYPES:
        raise ValueError(f"없는 고객 유형: {ctype}")
    if value is not None and value < 0:
        raise ValueError("목표는 0원 이상이어야 합니다")
    cur = dict(store.get(run_id, "impact_targets") or {})
    old = (cur.get(ctype) or {}).get("value")
    at = _time.time()
    if value is None:
        cur.pop(ctype, None)
    else:
        cur[ctype] = {"value": float(value), "by": by, "at": at}
    store.put(run_id, "impact_targets", cur, step=f"ui:{by}")
    entry = {"유형": ctype, "전": old, "후": value, "누가": by, "언제": at}
    log = store.get(run_id, "impact_target_log") or []
    store.put(run_id, "impact_target_log", log + [entry], step=f"ui:{by}")
    store.event(run_id, "impact", "edited", f"{by}가 {ctype} 월 매출 목표를 바꿈: "
                f"{'기본값' if old is None else f'{old:,.0f}원'} → {'기본값' if value is None else f'{value:,.0f}원'}")
    return entry


# --------------------------------------------------------------------------- 홈 (11/21)

STATUS_ORDER = ("승인", "확인 필요", "반려", "담당자 넘김", "실행")       # 처방 상태 도넛(지시된 다섯 칸)
STATUS_EXTRA = ("승인 전 제안", "한도 초과 보류")                         # 있을 때만 더 그린다
QUOTE_SOURCES = ("LLM", "인터뷰어", "사람")    # 고객이 한 말(선택지는 뺌). '사람'은 사람이 코드를 고친 글(문장은 고객 것)


def rx_status(store: Store, run_id: str, res: dict[str, Any]) -> dict[str, int]:
    """처방 상태 건수. 처방(대상 × 액션) 단위: 승인, 확인 필요, 반려(승인 ②에서 반려), 실행(시간 앞당기기 뒤 실행).
    담당자 넘김은 처방 대신 사람에게 넘긴 거래처 수: 오케스트레이터가 '담당자 연락'을 고른 곳, 인터뷰에서 넘긴 곳,
    원인 코딩에서 운영 중단 고민(C16)으로 담당자에게 알린 곳(cause_urgent). 사업 효과 '지킬 매출'의 운영 중단 고민과
    같은 기준이다(11/21 3부 C. 끊김 단계 거래처는 지킬 매출에만 든다)."""
    from axagent.decide import impact as im
    from axagent.decide import interview as iv
    from axagent.decide.actionplan import HELD_REJECTED
    from axagent.decide.orchestrator import VISIT_INTERVIEW

    plan = store.get(run_id, "action_plan") or {}
    rejected = {(h.get("target"), h.get("action_id")) for h in plan.get("held") or [] if h.get("status") == HELD_REJECTED}
    out = {k: 0 for k in (*STATUS_ORDER, *STATUS_EXTRA)}
    for e in res["effects"]:
        if (e.target, e.action_id) in rejected:
            out["반려"] += 1
        elif e.status == im.APPROVED:
            out["실행" if e.executed else "승인"] += 1
        elif e.status == im.CHECK:
            out["확인 필요"] += 1
        elif e.status == im.PROPOSED:
            out["승인 전 제안"] += 1
        elif e.status == im.HELD:
            out["한도 초과 보류"] += 1
    handed = {d["target"] for d in store.get(run_id, "orchestrator_decisions") or []
              if d.get("kind") == "거래처" and d.get("action") == VISIT_INTERVIEW}
    handed |= {s.account for s in iv.load_sessions(store, run_id) if s.urgent and not s.demo}
    handed |= {str(x.get("customer_code")) for x in store.get(run_id, "cause_urgent") or []
               if x.get("customer_code") and x.get("customer_type") != im.PERSONAL}
    out["담당자 넘김"] = len(handed)
    return out


def voices(res: dict[str, Any], cause_results: list[dict], rv: Revealer, prefer: list[str] = ()) -> list[dict[str, Any]]:
    """고객의 말: 고객 유형마다 1건. 원인 코딩에서 인용 확인을 통과한 문장(quote_ok)만. 거래처는 가명 ID와 상호,
    개인 고객은 '개인 고객'으로만 보이고 사람 이름은 되돌리지 않는다(문장은 가린 원문 그대로).
    원인 코딩이 확실한 문장만: 코드 검사를 모두 통과했거나(상태 '확인됨', 유형 불일치 등으로 '확인 필요'인 글은 뺌)
    사람이 확인한 글. 원인 코딩에는 모델 확신 값이 없어 이 상태로 가린다(11/21 4부 앞 홈 손보기).
    고르는 순서: 그 실행의 처방 원인 전체(처방 수 많은 순, 같으면 코드 순. 남은 기회 금액이 아니라서 시간 앞당기기 전후로
    같은 문장) → 긴 문장 → 항목 ID. 꼬리표가 '기타'인 문장은 그 유형에 다른 문장이 없을 때만 쓴다."""
    from axagent.coding.cause import OK
    from axagent.decide import impact as im

    count: dict[str, int] = {}
    for e in res["effects"]:
        if e.cause:
            count[e.cause] = count.get(e.cause, 0) + 1
    prescribed = list(prefer) or sorted(count, key=lambda c: (-count[c], c))
    rank = {c: i for i, c in enumerate(prescribed)}
    other = {c for c, n in res["names"]["cause"].items() if n == "기타"}
    out = []
    for t in im.TYPES:
        cands = []
        for r in cause_results:
            if r.get("source", "LLM") not in QUOTE_SOURCES or (r.get("customer_type") or "") != t:
                continue
            if r.get("status", OK) != OK:            # 확인 필요(유형 불일치, 인용 확인 실패 등)는 쓰지 않는다
                continue
            for h in r.get("codes") or []:
                q = " ".join(str(h.get("quote") or "").split())
                if h.get("quote_ok") and q and h.get("code") not in ("없음", None):
                    cands.append((h["code"] in other, rank.get(h["code"], len(rank)), -len(q), str(r.get("item_id")), q,
                                  h["code"], r))
        if not cands:
            out.append({"type": t, "quote": None})
            continue
        _, _, _, _, q, code, r = sorted(cands, key=lambda x: x[:4])[0]
        who = "개인 고객" if t == im.PERSONAL else rv.customer(r.get("customer_code"), t)
        out.append({"type": t, "quote": q, "who": who, "code": code, "tag": res["names"]["cause"].get(code, code)})
    return out


def home(store: Store, run_id: str) -> dict[str, Any]:
    """홈 화면 숫자. 모두 사업 효과 계산(decide/impact.py)과 실행 산출물에서 가져온다. 새 가정을 만들지 않는다."""
    from axagent.decide import impact as im
    from axagent.refdata import K

    res, inp, (ref, asm, units) = impact(store, run_id)
    view = im.REVENUE
    months = int(res["settings"]["outlook_months"])
    k = im.kpis(res, inp, ref, view, months)
    today = res["today"]
    has_targets = any(res["groups"][t].get("target_codes") for t in im.TYPES)
    scope = im.TARGETS if has_targets else im.ALL
    flow = []
    v = im.view_of(res, im.TOTAL, view, scope)
    if v and today:
        lo, hi = im.shift(today, -5), im.shift(today, months)
        flow = [r for r in v["rows"] if lo <= r["month"] <= hi]
    causes = im.cause_opportunity(res, units, view)
    by_type = {r["type"]: r["value"] for r in im.group_sum(im.opportunities(res, units, view), "type")}
    # 게이지, 유형별 카드, 월 매출 흐름은 모두 같은 기준(처방 대상, 처방 대상이 없으면 전체 고객). 전체 고객 기준은 사업 효과의
    # 전환 버튼에만 둔다(4부 앞 홈 손보기: 게이지 +1.2%와 곡선 +11.4%가 서로 다른 기준이라 안 맞아 보였음)
    tv = im.view_of(res, im.TOTAL, view, scope)
    goal = im.goal_of(tv["rows"], today) if (tv and k["result"]["집계"]) else None
    status = rx_status(store, run_id, res)
    approved = status["승인"] + status["실행"]
    proposed = sum(v for key, v in status.items() if key != "담당자 넘김")
    rv = revealer(store, run_id)
    th = ref.th
    return {"today": today, "virtual": res["virtual"], "months": months, "kpi": k, "proposal": res["proposal"],
            "scope": scope, "flow": flow, "goal": goal, "types": im.goals_by_type(res, view, scope), "causes": causes,
            "type_opps": [{"name": t, "value": by_type.get(t, 0.0)} for t in im.TYPES],
            "approval": {"approved": approved, "proposed": proposed,
                         "value": (approved / proposed) if proposed else None},
            "status": status,
            "voices": voices(res, inp.cause_results, rv),
            "gauge": {"upper": th.num(K.GAUGE_MAX) / 100, "low": th.num(K.GAUGE_LOW) / 100,
                      "high": th.num(K.GAUGE_HIGH) / 100}}


def real_reference(store: Store, run_id: str) -> dict[str, Any] | None:
    """시연용 가상 모델로 돈 실행이면 '실제 모델 기준' 참고값(시간과 비용, 근거 글). 아니면 None. llm/reference.py."""
    from axagent.decide.prescribe import Assumptions
    from axagent.llm import reference as rf
    from axagent.refdata import A, load_refdata

    run = store.get_run(run_id)
    if not run or not is_demo_run(run):
        return None
    calls = rf.step_calls(store.db, run_id)
    if not calls:
        return None
    rec = rf.load_record()               # 정해 둔 기록 파일(다른 시험 DB가 생겨도 시연 화면 값이 안 바뀜)
    texts = [str(r.get("text")) for r in store.get(run_id, "cause_codes") or []
             if r.get("source", "LLM") == "LLM" and r.get("text")]
    ref = load_refdata(run["config"].get("assets_dir"))
    fx = Assumptions(ref, run["config"].get("assumption_overrides")).get(A.FX_KRW).value
    est = rf.estimate(calls, Settings(), rec, texts=texts, fx=fx)
    est["about"] = rf.about(est, ROOT)
    return est



def fallback_notes(store: Store, run_id: str) -> list[str]:
    """모델 장애 등으로 규칙 대체로 낸 결과와 모델 실패로 사람 확인에 넘긴 일(11/21 전체 장애 시험). 회차 진행판 맨 위에 보인다."""
    out = [str(n) for n in store.get(run_id, "mapping_notes") or [] if "규칙 대체" in str(n)]
    olog = store.get(run_id, "orchestrator_log") or {}
    if olog.get("fallback_batches"):
        out.append(f"규칙 대체로 낸 결과: 오케스트레이터 에이전트가 실패해 규칙으로 대신한 묶음 {olog['fallback_batches']}개")
    rx = [b for b in (store.get(run_id, "rx_log") or {}).get("batches") or [] if b.get("fallback")]
    if rx:
        out.append(f"규칙 대체로 낸 결과: 처방 고르기 모델 호출이 실패해 규칙으로 대신한 묶음 {len(rx)}개")
    card = store.get(run_id, "card_log") or {}
    if card.get("fallback_batches"):
        out.append(f"규칙 대체로 낸 결과: 처방 카드 글을 쓰지 못해 코드가 쓴 숫자와 근거만 남긴 묶음 {card['fallback_batches']}개")
    cause = store.get(run_id, "cause_run") or {}
    if cause.get("failed_batches"):
        out.append(f"모델 호출 실패로 원인 코딩 묶음 {cause['failed_batches']}개를 '확인 필요'로 남김(승인함에서 사람이 코드를 고름)")
    know = store.get(run_id, "knowledge_stats") or {}
    if know.get("failed_chunks"):
        out.append(f"모델 호출 실패로 지식 추출을 못 한 문서 조각 {know['failed_chunks']}개(그 조각의 사례와 문항은 빠짐)")
    review = store.get(run_id, "review_log") or {}
    if review.get("not_reviewed"):
        out.append(f"검토 에이전트 답이 없어 검토 안 된 카드 {len(review['not_reviewed'])}장('확인 필요', 통과로 보지 않음)")
    notices = (store.get(run_id, "action_log") or {}).get("notices") or {}
    if notices.get("error"):
        out.append("모델 호출 실패로 안내문 빈칸을 채우지 못함(승인 ②에서 사람이 칸을 채우거나 그 단위를 반려)")
    try:                                   # 응답 캐시 재생에서 캐시에 없고 키나 네트워크가 없어 가상 모델로 대신한 호출(17부 결정 2)
        from axagent.llm.demo import DEMO as _DEMO

        n = store.db.execute("SELECT COUNT(*) FROM llm_calls WHERE run_id = ? AND provider = ? AND error LIKE '대신함%'",
                             (run_id, _DEMO)).fetchone()[0]
    except Exception:  # noqa: BLE001 — 호출 기록 표가 없는 DB
        n = 0
    if n:
        out.append(f"가상 모델로 대신한 결과: 응답 캐시에 없고 키나 네트워크가 없어 시연용 가상 모델로 대신한 호출 {n}번"
                   "(그 단계의 결과는 실제 모델 결과가 아님)")
    covered = {"prescribe"} if rx else set()
    covered |= {"orchestrate"} if olog.get("fallback_batches") else set()
    for f in (store.get(run_id, "eval_report") or {}).get("fallbacks") or []:
        t = f"규칙 대체로 낸 결과: {f.get('text')}"
        if f.get("step") not in covered and t not in out:
            out.append(t)
    return out


def revert_auto_mapping(store: Store, run_id: str) -> None:
    """9부: 자동 적용한 열 매핑을 되돌린다. config에 no_template를 넣고 열 매핑 단계부터 다시 돌린다(이번에는 승인을 기다림)."""
    import json as _json

    run = store.get_run(run_id)
    cfg = {**run["config"], "no_template": True}
    with store.tx():
        store.db.execute("UPDATE runs SET config_json = ? WHERE run_id = ?", (_json.dumps(cfg, ensure_ascii=False), run_id))
        store.event(run_id, "map", "log", "자동 적용한 열 매핑을 데이터 담당자가 되돌림. 열 매핑부터 다시")
        store.update_run(run_id, status="running", current_step="map")
    start_worker(run_id)



def save_use_duplicates(store: Store, run_id: str, files: list[str], by: str) -> dict:
    """같은 내용 파일 중 둘 다 쓸 파일(데이터 담당자가 되돌림, 규모 시험). 승인 뒤 표준 표와 지식 추출이 이 목록을 따른다."""
    ex = dict(store.get(run_id, "mapping_extras") or {})
    ex["use_duplicates"] = sorted(set(files))
    for d in ex.get("duplicates") or []:
        d["kept"] = d["file"] in ex["use_duplicates"]
    from axagent.pipelines.survey import read_summary

    ex["read_summary"] = read_summary(store.get(run_id, "read_info") or {}, store.get(run_id, "ingest_skipped") or [],
                                      ex.get("duplicates"))
    store.put(run_id, "mapping_extras", ex, step="map")
    store.event(run_id, "map", "log", f"같은 내용 처리 저장({by}): 둘 다 쓸 파일 {len(ex['use_duplicates'])}개")
    return ex
