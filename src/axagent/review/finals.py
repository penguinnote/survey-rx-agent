"""본선 측정 도구 (11/24 37부 1부분). 실데이터 실행 하나로 발표 슬라이드 두 장(사업 효과 네 칸, 본선 결과 다섯 줄)의 빈칸을 채운다.

    axagent coding-sheet <실행 ID> --export [파일.xlsx] [--n 40]   사람 코딩 시트 내보내기(모델 코드는 숨김)
    axagent coding-sheet <실행 ID> --import 파일.xlsx               사람이 채운 시트 읽기(일치율, 카파, 코드별 어긋남)
    axagent finals-metrics <실행 ID> [--out 본선_측정.md]           측정 표(.md)와 같은 이름의 .json

숫자는 모두 코드가 센다. 모델을 부르지 않는다. 정의는 docs/archive/evaluation.md '본선 측정 도구' 절.
- 코딩 시트: 원인 코딩 결과(자유응답, 영업 메모)를 첫 원인 코드(없으면 '없음')와 고객 유형으로 층화해 N건(설정값 '본선 코딩 표본 수').
  원문과 원인 코드표만 보이고 모델 코드는 실행 DB(finals_coding_key)에만 둔다. 둘째 시트는 오케스트레이터의 처방 확정 판정
  표본(설정값 '본선 처방 확정 판정 표본 수'). 코드 판정은 숨기고 근거만 보인다.
- 판정 기준: docs/archive/본선_판정기준.md의 표. 측정 표에 그 파일의 마지막 커밋 시각과 실행 시각을 함께 적는다.
"""

from __future__ import annotations

import json
import random
import subprocess
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
CRITERIA = ROOT / "docs" / "archive" / "본선_판정기준.md"
N_KEY = "본선 코딩 표본 수"
RX_KEY = "본선 처방 확정 판정 표본 수"
NONE = "없음"
CONFIRM = "처방 확정"
SHEET_CAUSE, SHEET_BOOK, SHEET_RX, SHEET_HELP = "원인 코딩", "원인 코드표", "처방 확정 판정", "쓰는 법"
CAUSE_HEAD = ("번호", "글 종류", "고객 유형", "회차", "원문", "사람 코드", "메모")
RX_HEAD = ("번호", "고객 유형", "원인 코드", "근거 출처", "근거", "사람 판정", "메모")
RX_YES, RX_NO = "확정", "확정 아님"
NEED_ANSWER = "담당자 답 필요"
NA = "셀 수 없음"
SLIDE_MONTHS = 6


def _th_int(ref: Any, name: str, default: int) -> int:
    try:
        return int(ref.th.num(name)) if name in ref.th else default
    except Exception:  # noqa: BLE001
        return default


def _ref(store: Any, run_id: str) -> Any:
    from axagent.refdata import load_refdata

    return load_refdata((store.get_run(run_id).get("config") or {}).get("assets_dir"))


def _first(codes: list) -> str:
    c = [(x.get("code") if isinstance(x, dict) else x) for x in codes or []]
    return c[0] if c else NONE


def _codes(codes: list) -> list[str]:
    return sorted({(x.get("code") if isinstance(x, dict) else x) for x in codes or [] if x})


# --------------------------------------------------------------------------- 표본 뽑기


def stratified(items: list[dict], n: int, key, seed: str) -> list[dict]:
    """층마다 비례 배분(최대 나머지 방식), 층마다 1건은 먼저(층 수가 n보다 많으면 큰 층부터). 같은 실행이면 같은 표본."""
    groups: dict[Any, list[dict]] = defaultdict(list)
    for it in items:
        groups[key(it)].append(it)
    rng = random.Random(seed)
    for k in sorted(groups, key=str):
        rng.shuffle(groups[k])
    n = min(n, len(items))
    order = sorted(groups, key=lambda k: (-len(groups[k]), str(k)))
    take = {k: 0 for k in order}
    for k in order[:n]:
        take[k] = 1
    left = n - sum(take.values())
    if left > 0:                                  # 남은 수는 층마다 (크기 - 이미 뽑은 수)에 비례, 최대 나머지 방식
        room = {k: len(groups[k]) - take[k] for k in order}
        total = sum(room.values())
        quota = {k: room[k] / total * left for k in order} if total else {k: 0.0 for k in order}
        for k in order:
            take[k] += min(room[k], int(quota[k]))
        left = n - sum(take.values())
        for k in sorted(order, key=lambda k: (-(quota[k] - int(quota[k])), str(k))):
            if left <= 0:
                break
            if take[k] < len(groups[k]):
                take[k] += 1
                left -= 1
    picked = [it for k in order for it in groups[k][:take[k]]]
    rng.shuffle(picked)
    return picked


# --------------------------------------------------------------------------- 코딩 시트 내보내기


def export_sheet(store: Any, run_id: str, path: Path, n: int | None = None, n_rx: int | None = None,
                 by: str = "cli") -> dict:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    ref = _ref(store, run_id)
    n = n or _th_int(ref, N_KEY, 40)
    n_rx = n_rx if n_rx is not None else _th_int(ref, RX_KEY, 20)
    items = [x for x in store.get(run_id, "cause_codes") or [] if (x.get("text") or "").strip()]
    pick = stratified(items, n, lambda x: (_first(x.get("codes")), x.get("customer_type") or ""), f"{run_id}|코딩 시트")
    decs = [d for d in store.get(run_id, "orchestrator_decisions") or [] if d.get("kind") == "거래처" and d.get("evidence")]
    rx_pick = stratified(decs, n_rx, lambda d: (d.get("action") == CONFIRM, d.get("customer_type") or ""),
                         f"{run_id}|처방 확정 판정") if n_rx else []
    wb = Workbook()
    head = PatternFill("solid", fgColor="DDE6F0")
    fill = PatternFill("solid", fgColor="FFF6D5")
    ws = wb.active
    ws.title = SHEET_HELP
    for line in ("사람 코딩 시트 (본선 측정)", "",
                 f"1. '{SHEET_CAUSE}' 시트: 원문을 읽고 '사람 코드' 칸에 원인 코드를 적습니다. 여러 개면 세미콜론(;)으로, 원인이 없으면 '없음'.",
                 f"2. 코드는 '{SHEET_BOOK}' 시트에서 고릅니다. 모델이 붙인 코드는 이 파일에 없습니다.",
                 f"3. '{SHEET_RX}' 시트(있을 때): 근거만 보고 이 거래처의 처방을 확정해도 되는지 '{RX_YES}' 또는 '{RX_NO}'를 적습니다.",
                 "4. 빈칸으로 둔 줄은 세지 않습니다. 저장한 뒤 axagent coding-sheet <실행 ID> --import <파일>로 읽어 들입니다.",
                 f"실행 {run_id}, 원인 표본 {len(pick)}건, 처방 확정 표본 {len(rx_pick)}건"):
        ws.append([line])
    ws.column_dimensions["A"].width = 120
    ws = wb.create_sheet(SHEET_CAUSE)
    ws.append(list(CAUSE_HEAD))
    key_rows = []
    for i, it in enumerate(pick, 1):
        ws.append([i, it.get("kind") or "", it.get("customer_type") or "", it.get("round") or "", it.get("text") or "", "", ""])
        key_rows.append({"no": i, "item_id": it["item_id"], "model": _codes(it.get("codes")), "first": _first(it.get("codes")),
                         "customer_type": it.get("customer_type") or "", "kind": it.get("kind") or "",
                         "status": it.get("status") or ""})
    for col, w in zip("ABCDEFG", (6, 10, 16, 14, 80, 14, 24)):
        ws.column_dimensions[col].width = w
    for c in ws[1]:
        c.fill, c.font = head, Font(bold=True)
    for row in ws.iter_rows(min_row=2):
        row[4].alignment = Alignment(wrap_text=True, vertical="top")
        row[5].fill = fill
    ws.freeze_panes = "A2"
    ws = wb.create_sheet(SHEET_BOOK)
    ws.append(["코드", "이름", "정의", "포함 예시", "헷갈리는 코드와 구분하는 기준"])
    for c in ref.cause_codes:
        ws.append([c.code_id, c.name or "", c.definition or "", c.examples or "", c.distinguish or ""])
    ws.append([NONE, "원인 없음", "매출이나 거래에 영향을 주는 원인이 글에 없음", "", ""])
    for col, w in zip("ABCDE", (8, 22, 60, 50, 50)):
        ws.column_dimensions[col].width = w
    for c in ws[1]:
        c.fill, c.font = head, Font(bold=True)
    rx_rows = []
    if rx_pick:
        ws = wb.create_sheet(SHEET_RX)
        ws.append(list(RX_HEAD))
        for i, d in enumerate(rx_pick, 1):
            ev = "\n".join(f"[{e.get('source') or ''}] {e.get('text') or ''}" for e in (d.get("evidence") or [])[:6])
            ws.append([i, d.get("customer_type") or "", ";".join(d.get("cause_codes") or []), ", ".join(d.get("sources") or []),
                       ev, "", ""])
            rx_rows.append({"no": i, "target": d.get("target"), "action": d.get("action"),
                            "code_confirm": d.get("action") == CONFIRM, "customer_type": d.get("customer_type") or ""})
        for col, w in zip("ABCDEFG", (6, 16, 14, 18, 90, 14, 24)):
            ws.column_dimensions[col].width = w
        for c in ws[1]:
            c.fill, c.font = head, Font(bold=True)
        for row in ws.iter_rows(min_row=2):
            row[4].alignment = Alignment(wrap_text=True, vertical="top")
            row[5].fill = fill
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    key = {"run_id": run_id, "file": str(path), "at": time.time(), "by": by, "n": len(key_rows), "rows": key_rows,
           "rx_rows": rx_rows, "pool": len(items), "rx_pool": len(decs),
           "strata": dict(Counter(f"{r['first']} · {r['customer_type']}" for r in key_rows))}
    store.put(run_id, "finals_coding_key", key, step=f"측정:{by}")
    store.event(run_id, "finals", "log", f"{by}가 사람 코딩 시트를 내보냄: 원인 {len(key_rows)}건, 처방 확정 {len(rx_rows)}건")
    return key


# --------------------------------------------------------------------------- 읽어 들이기


def _parse_codes(v: Any, valid: set[str]) -> tuple[list[str] | None, str]:
    s = str(v or "").strip()
    if not s:
        return None, ""
    parts = [p.strip().upper() for p in s.replace(",", ";").replace("/", ";").split(";") if p.strip()]
    if any(p in (NONE, "없음".upper()) for p in parts):
        return ([], "") if len(parts) == 1 else (None, f"'{s}': 없음과 코드를 함께 적음")
    bad = [p for p in parts if p not in valid]
    if bad:
        return None, f"'{s}': 코드표에 없는 코드 {', '.join(bad)}"
    return sorted(set(parts)), ""


def kappa(a: list[str], b: list[str]) -> float | None:
    """코언 카파. 두 사람(여기서는 모델과 사람)이 같은 칸에 붙인 범주가 우연보다 얼마나 더 맞는지."""
    n = len(a)
    if not n:
        return None
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    if pe >= 1.0:
        return None
    return (po - pe) / (1 - pe)


def cause_agreement(rows: list[dict]) -> dict:
    """rows: model(코드 목록), human(코드 목록). 일치율 = 코드 묶음이 같음, 부분 일치 = 겹치는 코드가 있거나 둘 모두 없음.
    카파 = 첫 코드(없으면 '없음') 기준. 코드별 어긋남 = 그 코드를 모델만, 사람만, 둘 다 붙인 수."""
    n = len(rows)
    if not n:
        return {"n": 0, "value": None, "note": "사람이 채운 줄이 없음"}
    same = sum(set(r["model"]) == set(r["human"]) for r in rows)
    part = sum((not r["model"] and not r["human"]) or bool(set(r["model"]) & set(r["human"])) for r in rows)
    k = kappa([r["model"][0] if r["model"] else NONE for r in rows], [r["human"][0] if r["human"] else NONE for r in rows])
    per: dict[str, dict[str, int]] = defaultdict(lambda: {"both": 0, "model_only": 0, "human_only": 0})
    for r in rows:
        m = set(r["model"]) or {NONE}
        h = set(r["human"]) or {NONE}
        for c in m & h:
            per[c]["both"] += 1
        for c in m - h:
            per[c]["model_only"] += 1
        for c in h - m:
            per[c]["human_only"] += 1
    table = sorted(({"code": c, **v, "miss": v["model_only"] + v["human_only"]} for c, v in per.items()),
                   key=lambda x: (-x["miss"], x["code"]))
    return {"n": n, "value": same / n, "same": same, "partial": part / n, "kappa": k, "by_code": table}


def import_sheet(store: Any, run_id: str, path: Path, by: str = "cli") -> dict:
    from openpyxl import load_workbook

    key = store.get(run_id, "finals_coding_key")
    if not key:
        raise ValueError("이 실행에서 내보낸 코딩 시트가 없습니다. 먼저 --export로 내보내세요")
    ref = _ref(store, run_id)
    valid = set(ref.cause_codes_by_id)
    wb = load_workbook(Path(path), read_only=True, data_only=True)
    if SHEET_CAUSE not in wb.sheetnames:
        raise ValueError(f"'{SHEET_CAUSE}' 시트가 없습니다")
    by_no = {r["no"]: r for r in key["rows"]}
    rows, bad, empty = [], [], 0
    for i, row in enumerate(wb[SHEET_CAUSE].iter_rows(min_row=2, values_only=True), 2):
        if not row or row[0] in (None, ""):
            continue
        try:
            k = by_no[int(row[0])]
        except (KeyError, ValueError, TypeError):
            bad.append(f"{i}행: 번호 {row[0]}가 내보낸 시트에 없음")
            continue
        codes, why = _parse_codes(row[5] if len(row) > 5 else None, valid)
        if why:
            bad.append(f"{i}행: {why}")
            continue
        if codes is None:
            empty += 1
            continue
        rows.append({"no": k["no"], "item_id": k["item_id"], "model": k["model"], "human": codes,
                     "customer_type": k["customer_type"], "kind": k["kind"]})
    rx, rx_bad, rx_empty = [], [], 0
    if key.get("rx_rows") and SHEET_RX in wb.sheetnames:
        rx_by = {r["no"]: r for r in key["rx_rows"]}
        for i, row in enumerate(wb[SHEET_RX].iter_rows(min_row=2, values_only=True), 2):
            if not row or row[0] in (None, ""):
                continue
            k = rx_by.get(int(row[0])) if str(row[0]).isdigit() else None
            v = str(row[5] or "").strip() if len(row) > 5 else ""
            if k is None:
                rx_bad.append(f"{i}행: 번호 {row[0]}가 내보낸 시트에 없음")
            elif not v:
                rx_empty += 1
            elif v not in (RX_YES, RX_NO):
                rx_bad.append(f"{i}행: '{v}'는 '{RX_YES}'나 '{RX_NO}'가 아님")
            else:
                rx.append({"no": k["no"], "target": k["target"], "code": k["code_confirm"], "human": v == RX_YES})
    res = {"run_id": run_id, "file": str(path), "at": time.time(), "by": by, "exported": key["n"], "filled": len(rows),
           "empty": empty, "bad": bad, "cause": cause_agreement(rows), "rows": rows,
           "rx": {"exported": len(key.get("rx_rows") or []), "filled": len(rx), "empty": rx_empty, "bad": rx_bad, "rows": rx}}
    store.put(run_id, "finals_coding_result", res, step=f"측정:{by}")
    store.event(run_id, "finals", "log", f"{by}가 사람 코딩 시트를 읽음: 원인 {len(rows)}건, 처방 확정 {len(rx)}건, 읽지 못한 줄 {len(bad) + len(rx_bad)}")
    return res


# --------------------------------------------------------------------------- 사업 효과 네 칸


def hours(store: Any, run_id: str, inp: Any, ref: Any, asm: Any) -> dict:
    from axagent.decide import impact as im

    ws = im.work_summary(inp, ref, asm)
    rows = []
    for role in im.ROLES:
        rec, cur = ws["roles"][role], ws["current"][role]
        rows.append({"role": role, "recorded_seconds": rec["seconds"], "cards": rec["cards"],
                     "current_hours": cur["hours"], "current_filled": f"{cur['filled']}/{cur['of']}",
                     "current_text": NEED_ANSWER if cur["hours"] is None else f"{cur['hours']:g}시간",
                     "saved_seconds": cur["saved_seconds"]})
    return {"rows": rows, "recorded": ws["recorded"], "need_answer": [r["role"] for r in rows if r["current_hours"] is None],
            "cap_minutes": ws["cap_minutes"]}


def protect_profit(res: dict, months: int = SLIDE_MONTHS) -> dict:
    from axagent.decide import impact as im

    v = im.view_of(res, im.TOTAL, im.PROFIT, im.ALL)
    if not v:
        return {"value": None, "note": "이익을 셀 매출 자료가 없음"}
    p = im.protected(v, res["future"], months)
    return {"lo": p["lo"], "mid": p["mid"], "hi": p["hi"], "months": p["months"], "of": months,
            "note": "" if p["months"] >= months else f"전망 {p['months']}개월만 있음"}


def rx_cost(store: Any, run_id: str) -> dict:
    plan = store.get(run_id, "action_plan") or {}
    rows = plan.get("rows") or []
    total = sum(float(r.get("비용(원)") or 0) for r in rows)
    approved = any(a["step"] == "actionplan" and a["status"] == "approved" for a in store.approvals(run_id))
    return {"total": total, "rows": len(rows), "approved": approved,
            "note": "" if approved else "승인 ② 전이라 제안 기준"}


def model_cost(store: Any, run_id: str, inp: Any) -> dict:
    from axagent.decide import impact as im

    custs = store.get(run_id, "table:customers") or []
    acc = [c for c in custs if (c.get("customer_type") or "") != "개인 고객"]
    try:
        n, cached = store.db.execute("SELECT COUNT(*), COALESCE(SUM(cached),0) FROM llm_calls WHERE run_id = ?",
                                     (run_id,)).fetchone()
    except Exception:  # noqa: BLE001
        n, cached = 0, 0
    return {"cost_usd": inp.cost_usd, "ai_seconds": im.step_seconds(inp.events), "accounts": len(acc),
            "customers": len(custs), "calls": n, "cached": cached}


# --------------------------------------------------------------------------- 본선 결과 다섯 줄


def hidden_auc(store: Any, run_id: str) -> dict:
    """숨은 문제 찾기 AUC: 학습 기간에 하락이 보이지 않던 거래처(숨은 문제 평가 대상)를 사각지대 순위로 줄 세웠을 때
    평가 기간에 실제로 하락했거나 응답이 끊긴 곳을 위로 올렸는지. 기간을 나눌 수 있고 양성과 음성이 둘 다 있을 때만."""
    from axagent.analysis.risk import auc
    from axagent.decide.evaluate import EvalInput, positive

    split = store.get(run_id, "period_split") or {}
    raw = store.get(run_id, "eval_input")
    if not split.get("eval_rounds") and not split.get("eval_start"):
        return {"value": None, "status": NA, "why": "평가 기간을 나눌 수 없음(회차와 날짜가 하나뿐)"}
    if not raw:
        return {"value": None, "status": NA, "why": "평가 입력(eval_input)이 없음"}
    inp = EvalInput.model_validate(raw)
    drop = inp.metric_drop
    hidden = [a for a in inp.accounts if a.train_change is None or a.train_change > -drop]
    y = [positive(a, drop) for a in hidden]
    pos, neg = sum(y), len(y) - sum(y)
    if not pos or not neg:
        return {"value": None, "status": NA, "n": len(hidden), "positives": pos,
                "why": f"숨은 문제 평가 대상 {len(hidden)}곳이 모두 " + ("하락이나 무응답" if pos else "유지") + "이라 순위를 잴 수 없음"}
    scores = [-float(a.rank) for a in hidden]
    return {"value": auc(scores, y), "status": "", "n": len(hidden), "positives": pos, "method": split.get("evaluation_method")}


def rx_confirm(coding: dict | None) -> dict:
    rx = (coding or {}).get("rx") or {}
    rows = rx.get("rows") or []
    if not coding:
        return {"value": None, "status": NA, "why": "사람 코딩 시트를 아직 읽어 들이지 않음"}
    if not rx.get("exported"):
        return {"value": None, "status": NA, "why": "근거가 붙은 오케스트레이터 판정이 없어 판정 시트를 만들지 않음"}
    if not rows:
        return {"value": None, "status": NA, "why": f"판정 시트 {rx['exported']}건 중 사람이 채운 줄이 없음"}
    if not any(r["code"] for r in rows):
        return {"value": None, "status": NA, "why": "채운 줄에 코드가 처방 확정한 건이 없음"}
    ok = sum(r["code"] == r["human"] for r in rows)
    tp = sum(r["code"] and r["human"] for r in rows)
    return {"value": ok / len(rows), "status": "", "n": len(rows), "ok": ok,
            "precision": tp / sum(r["code"] for r in rows),
            "small": len(rows) < 20}


def agreement_by_card(store: Any, run_id: str) -> dict:
    from axagent.review import agreement as ag

    r = ag.agreement(store, [run_id])
    out = {"stages": r["stages"], "screen": bool(r["runs"]), "flipped": r["flipped"]}
    if not r["runs"]:
        out["why"] = "화면(승인함)에서 결정한 승인 기록이 없음(스크립트나 터미널 승인은 세지 않음)"
        out["all"] = [{"step": k, "label": label, **ag.cell(*ag.COUNTERS[k](store, run_id))} for k, label in ag.STAGES
                      if any(a["step"] == k and a["status"] == "approved" for a in store.approvals(run_id))]
    return out


def file_reading(store: Any, run_id: str) -> dict:
    from axagent.review.agreement import _mapping

    cfg = store.get_run(run_id).get("config") or {}
    files = [Path(p).name for p in cfg.get("inputs") or []]
    info = store.get(run_id, "read_info") or {}
    mp = store.get(run_id, "mapping") or {}
    tables = mp.get("tables") if isinstance(mp, dict) else []
    to_std = {t["source_id"].split("#")[0] for t in tables or [] if t.get("target_table")}
    kept, total = _mapping(store, run_id)
    return {"files": len(files) or len(info), "to_standard": len(to_std & set(files or info)) if (files or info) else len(to_std),
            "tables": sum(1 for t in tables or [] if t.get("target_table")), "columns": total, "human_fixed": total - kept,
            "documents": sum(1 for f, v in info.items() if (v or {}).get("kind") in ("pdf", "hwpx", "hwp", "docx", "txt", "md"))}


# --------------------------------------------------------------------------- 판정 기준과 표


def git_time(path: Path) -> str | None:
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%cI", "--", str(path)], cwd=ROOT, capture_output=True,
                             text=True, timeout=10).stdout.strip()
        return out or None
    except Exception:  # noqa: BLE001
        return None


def criteria(path: Path = CRITERIA) -> dict[str, str]:
    """판정 기준 파일의 표에서 '항목 | 기준' 두 칸을 읽는다. 기준이 비었으면 빈 문자열."""
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.lstrip().startswith("|") and len(cells) >= 3 and cells[0] and not set(cells[0]) <= {"-", ":"} and cells[0] != "칸":
            out[cells[0]] = cells[2]
    return out


def _won(v: float | None) -> str:
    return "—" if v is None else f"{v:,.0f}원"


def _pct(v: float | None) -> str:
    return "—" if v is None else f"{v * 100:.0f}%"


def measure(store: Any, run_id: str, criteria_path: Path = CRITERIA) -> dict:
    from axagent.decide import retention
    from axagent.ui import data as ud

    run = store.get_run(run_id)
    res, inp, (ref, asm, _units) = ud.impact(store, run_id)
    coding = store.get(run_id, "finals_coding_result")
    prot = protect_profit(res)
    cost = rx_cost(store, run_id)
    mult = (prot.get("lo") / cost["total"]) if prot.get("lo") is not None and cost["total"] else None
    out = {
        "run_id": run_id, "run_at": run.get("created_at"), "measured_at": time.time(), "status": run.get("status"),
        "criteria": {"file": str(criteria_path.relative_to(ROOT)) if criteria_path.is_relative_to(ROOT) else str(criteria_path),
                     "committed_at": git_time(criteria_path), "values": criteria(criteria_path)},
        "business": {
            "hours": hours(store, run_id, inp, ref, asm),
            "protect": {**prot, "retention_on": retention.is_on(ref.th), "view": "이익"},
            "cost": {**cost, "multiple": mult},
            "model": model_cost(store, run_id, inp)},
        "results": {
            "cause": (coding or {}).get("cause") or {"value": None, "status": NA, "why": "사람 코딩 시트를 아직 읽어 들이지 않음"},
            "auc": hidden_auc(store, run_id),
            "rx_confirm": rx_confirm(coding),
            "agreement": agreement_by_card(store, run_id),
            "files": file_reading(store, run_id)},
    }
    if coding:
        out["results"]["cause"]["status"] = ""
        out["coding"] = {"file": coding["file"], "exported": coding["exported"], "filled": coding["filled"],
                         "empty": coding["empty"], "bad": coding["bad"]}
    return out


def _ts(t: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) if t else "—"


def markdown(m: dict) -> str:
    from axagent.decide.impact import duration

    b, r, cr = m["business"], m["results"], m["criteria"]
    crit = cr["values"]

    def c(name: str) -> str:
        return crit.get(name) or "기준 비어 있음"

    committed = cr["committed_at"]
    before = None
    if committed:
        try:
            from datetime import datetime

            before = datetime.fromisoformat(committed).timestamp() <= (m["run_at"] or 0)
        except ValueError:
            before = None
    L = [f"# 본선 측정 (실행 {m['run_id']})", "",
         f"- 실행 시각: {_ts(m['run_at'])} · 측정 시각: {_ts(m['measured_at'])} · 실행 상태: {m['status']}",
         f"- 판정 기준 파일: {cr['file']} · 마지막 커밋 {committed or '기록 없음(아직 커밋 전)'}"
         + ("" if before is None else (" · 실행보다 먼저 커밋됨" if before else " · 실행보다 나중에 커밋됨(기준을 결과 뒤에 고친 것인지 확인)")),
         "", "## 사업 효과 슬라이드", "", "| 칸 | 값 | 판정 기준 |", "|---|---|---|"]
    h = b["hours"]
    for x in h["rows"]:
        rec = f"{duration(x['recorded_seconds'])}(카드 {x['cards']}장)" if x["cards"] else "없음"
        L.append(f"| 사람 시간 · {x['role']} | 기록 {rec} · 지금 방식 {x['current_text']}"
                 + (f" · 줄어든 시간 {duration(x['saved_seconds'])}" if x["saved_seconds"] is not None else "") + f" | {c('사람 시간')} |")
    p = b["protect"]
    pv = ("—" if p.get("mid") is None else f"하한 {_won(p['lo'])} · 중간 {_won(p['mid'])} · 상한 {_won(p['hi'])}")
    L.append(f"| 지키는 이익({SLIDE_MONTHS}개월, 이익 보기) | {pv}{(' · ' + p['note']) if p.get('note') else ''}"
             f" · 유지 가치 스위치 {'켜짐' if p['retention_on'] else '꺼짐'} | {c('지키는 이익')} |")
    co = b["cost"]
    mult = "—" if co["multiple"] is None else f"{co['multiple']:.1f}배"
    L.append(f"| 처방 비용 합계와 배수 | 비용 {_won(co['total'])}(액션플랜 {co['rows']}줄{', ' + co['note'] if co['note'] else ''})"
             f" · 배수 {mult}(지키는 이익 하한 ÷ 비용) | {c('처방 비용 배수')} |")
    mo = b["model"]
    L.append(f"| 모델 비용과 처리 시간 | {mo['cost_usd']:.4f}달러 · AI 단계 {duration(mo['ai_seconds'])} · 거래처 {mo['accounts']}곳"
             f"(고객 전체 {mo['customers']}) · 호출 {mo['calls']}번(캐시 {mo['cached']}) | {c('모델 비용')} |")
    if h["need_answer"]:
        L += ["", f"지금 방식 시간이 비어 있는 역할: {', '.join(h['need_answer'])} ({NEED_ANSWER}, docs/assets/assumptions.csv '지금 방식 시간' 줄)"]
    L += ["", "## 본선 결과 슬라이드", "", "| 줄 | 값 | 판정 기준 |", "|---|---|---|"]
    ca = r["cause"]
    if ca.get("value") is None:
        L.append(f"| 원인 코드 일치율 | {NA}: {ca.get('why') or ca.get('note')} | {c('원인 코드 일치율')} |")
    else:
        k = "—" if ca["kappa"] is None else f"{ca['kappa']:.2f}"
        L.append(f"| 원인 코드 일치율 | {_pct(ca['value'])}({ca['n']}건 중 {ca['same']}건) · 부분 일치 {_pct(ca['partial'])} · 카파 {k}"
                 f" | {c('원인 코드 일치율')} |")
    au = r["auc"]
    L.append(f"| 숨은 문제 찾기(AUC) | " + (f"{NA}: {au['why']}" if au["value"] is None else
                                          f"{au['value']:.2f}(대상 {au['n']}곳, 양성 {au['positives']}곳)") + f" | {c('숨은 문제 찾기')} |")
    rc = r["rx_confirm"]
    L.append(f"| 처방 확정 정확도 | " + (f"{NA}: {rc['why']}" if rc["value"] is None else
                                     f"{_pct(rc['value'])}({rc['n']}건 중 {rc['ok']}건) · 확정한 건 중 사람도 확정 {_pct(rc['precision'])}"
                                     + (" · 표본 적음" if rc.get("small") else "")) + f" | {c('처방 확정 정확도')} |")
    ag = r["agreement"]
    if ag["screen"]:
        txt = " · ".join(f"{s['label']} {s['text']}" for s in ag["stages"] if s["n"])
    else:
        txt = f"{NA}: {ag['why']}" + ((" · 참고(스크립트 승인 포함) " + " · ".join(f"{s['label']} {s['text']}" for s in ag.get("all") or []))
                                     if ag.get("all") else "")
    L.append(f"| 사람 확인 일치율 | {txt or '집계할 건 없음'} | {c('사람 확인 일치율')} |")
    fr = r["files"]
    L.append(f"| 파일 읽기 | 받은 파일 {fr['files']}개 중 표준 표로 옮긴 파일 {fr['to_standard']}개(표 {fr['tables']}개, 문서 {fr['documents']}개는 지식으로)"
             f" · 열 매핑 {fr['columns']}열 중 사람이 고친 열 {fr['human_fixed']}열 | {c('파일 읽기')} |")
    if ca.get("by_code"):
        L += ["", "## 원인 코드별 어긋남", "", "| 코드 | 둘 다 | 모델만 | 사람만 |", "|---|---|---|---|"]
        L += [f"| {x['code']} | {x['both']} | {x['model_only']} | {x['human_only']} |" for x in ca["by_code"]]
    if m.get("coding"):
        cd = m["coding"]
        L += ["", f"코딩 시트: {cd['file']} · 내보낸 {cd['exported']}건, 채운 {cd['filled']}건, 빈칸 {cd['empty']}건, 읽지 못한 줄 {len(cd['bad'])}건"]
        L += [f"- {x}" for x in cd["bad"][:10]]
    return "\n".join(L) + "\n"


def write(store: Any, run_id: str, out: Path, criteria_path: Path = CRITERIA) -> dict:
    m = measure(store, run_id, criteria_path)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(markdown(m), encoding="utf-8")
    out.with_suffix(".json").write_text(json.dumps(m, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    store.put(run_id, "finals_metrics", m, step="측정")
    return m
