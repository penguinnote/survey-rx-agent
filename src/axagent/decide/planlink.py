"""기획안 연결 (11/23 31부 C). 사람이 만든 '어떻게'(기획안)에 AI가 '어디에'(맞는 원인과 거래처 묶음)를 붙인다.

- 기획 연결 에이전트: 기획안을 읽고 액션 초안(이름, 레버, 대상 고객 유형, 원인 코드, 실행 방식, 비용·할인 여부, 담당)과 맞는 원인,
  비슷한 기존 액션, 맞지 않는 곳과 이유를 낸다. 도구: 액션 목록 보기, 원인별 거래처 보기, 업종 보기, 사례 검색.
- 코드: 기대 효과 범위·성공 가능성(사례가 없으면 기본값)·비용은 기존 공식(prescribe.fill, SuccessRule). 기획안에서 뽑은 비용과 기간
  숫자가 원문에 있는지, 인용이 원문에 있는지 검사. 할인 상한 50%, 할인만 있는 처방 금지.
- 승인(영업 팀장)하면 회사 액션 목록(추가 액션 파일)에 저장되고, 그 뒤 새로 만드는 실행부터 후보가 된다(이미 만든 실행은 그대로).
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel

DISCOUNT_CAP = 50
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


class PlanMatch(BaseModel):
    cause_code: str
    reason: str
    quote: str


class PlanMiss(BaseModel):
    who: str
    why: str


class PlanDraft(BaseModel):
    name: str
    lever: str
    segments: list[str]
    cause_codes: list[str]
    channel: str
    has_cost: bool
    is_discount: bool
    discount_pct: int
    owner: str
    cost_text: str
    period_text: str
    matches: list[PlanMatch]
    similar_actions: list[str]
    mismatches: list[PlanMiss]
    note: str


SYSTEM = ("너는 기획 연결 에이전트다. 사람이 쓴 기획안을 읽고 회사 액션 목록에 넣을 액션 초안을 만든다. 숫자(효과, 성공 가능성)는 코드가 센다.\n"
          "- lever: 레버 ID 하나(액션 목록 보기의 레버). segments: 대상 고객 유형(기업과 제휴처, 키오스크와 사진관, 개인 고객 중).\n"
          "- cause_codes: 이 기획이 푸는 원인 코드. matches에는 원인마다 이유 한 줄과 그 근거인 기획안 문장(quote, 글자 그대로).\n"
          "- channel: 영업, 발송, 본사 중 하나. cost_text, period_text: 기획안에 적힌 비용·기간 글 그대로(없으면 빈 글).\n"
          "- similar_actions: 비슷한 기존 액션 ID. mismatches: 맞지 않는 고객이나 원인과 이유. 기획안에 없는 숫자를 지어내지 않는다.\n"
          "- discount_pct: 할인율(%, 할인이 없으면 0). 할인만 있는 처방은 금지라 할인이면 함께 쓸 할인 아닌 방법을 note에 적는다.")


class PlanData:
    def __init__(self, *, text: str, ref: Any, causes: list[dict], blind: dict, sector_assign: dict | None, cases: list[dict]):
        self.text, self.ref, self.causes, self.blind = text, ref, causes, blind
        self.sector_assign, self.cases = sector_assign or {}, cases
        self.by_cause: dict[str, set] = defaultdict(set)
        for x in causes:
            for h in x.get("codes") or []:
                if x.get("customer_code") and h.get("code") and h["code"] != "C99":
                    self.by_cause[h["code"]].add(x["customer_code"])

    def input_text(self) -> str:
        return "기획안\n" + self.text


def make_tools(d: PlanData, masker: Any, log: list):
    from axagent.boundary.agents_setup import masked_tool

    @masked_tool(masker)
    def list_actions(cause_code: str = "") -> list[dict]:
        """액션 목록 보기. 원인 코드에 맞는 기존 액션(비슷한 액션 확인)과 레버."""
        out = [{"action_id": a.action_id, "name": a.name, "lever": a.lever, "segments": a.segments, "cause_codes": a.cause_codes}
               for a in d.ref.actions if not cause_code or cause_code in a.cause_codes]
        log.append({"tool": "액션 목록 보기", "args": {"cause_code": cause_code}, "ids": [], "found": f"액션 {len(out)}개"})
        return out[:20]

    @masked_tool(masker)
    def accounts_by_cause(cause_code: str) -> dict:
        """원인별 거래처 보기. 그 원인 코드가 나온 거래처 수와 고객 유형별 수."""
        codes = sorted(d.by_cause.get(cause_code, set()))
        by_type: dict[str, int] = defaultdict(int)
        for c in codes:
            by_type[(d.blind.get(c) or {}).get("customer_type") or "모름"] += 1
        log.append({"tool": "원인별 거래처 보기", "args": {"cause_code": cause_code}, "ids": [], "found": f"거래처 {len(codes)}곳"})
        return {"cause_code": cause_code, "accounts": len(codes), "by_type": dict(by_type)}

    @masked_tool(masker)
    def industries(cause_code: str = "") -> dict:
        """업종 보기(섹터를 켠 실행만). 원인 코드가 나온 거래처의 세부 업종별 수."""
        cnt: dict[str, int] = defaultdict(int)
        for c in d.by_cause.get(cause_code, set()) if cause_code else d.sector_assign:
            ind = (d.sector_assign.get(c) or {}).get("industry")
            if ind:
                cnt[ind] += 1
        log.append({"tool": "업종 보기", "args": {"cause_code": cause_code}, "ids": [], "found": f"업종 {len(cnt)}개"})
        return dict(cnt) or {"note": "이 실행에는 업종 정보가 없음"}

    @masked_tool(masker)
    def search_cases(cause_code: str = "") -> list[dict]:
        """사례 검색. 원인 코드에 맞는 과거 처방 사례."""
        out = [c for c in d.cases if not cause_code or cause_code in (c.get("cause_codes") or [])][:5]
        log.append({"tool": "사례 검색", "args": {"cause_code": cause_code}, "ids": [], "found": f"사례 {len(out)}건"})
        return out

    return [list_actions, accounts_by_cause, industries, search_cases]


def _squash(s: str) -> str:
    return "".join(str(s or "").split())


def check(draft: PlanDraft, d: PlanData) -> tuple[PlanDraft, list[str], list[str]]:
    """(고친 초안, 바꾼 것, 다시 물을 문제)."""
    from axagent.refdata import CUSTOMER_TYPES, Action

    ref = d.ref
    changes, problems = [], []
    levers = {lv.lever_id for lv in ref.levers}
    codes = {c.code_id for c in ref.cause_codes}
    if draft.lever not in levers:
        problems.append(f"없는 레버 '{draft.lever}'")
    bad_seg = [s for s in draft.segments if s not in CUSTOMER_TYPES]
    if bad_seg or not draft.segments:
        problems.append(f"대상 고객 유형이 목록에 없음 {bad_seg or '(비어 있음)'}")
    bad_codes = [c for c in draft.cause_codes if c not in codes]
    if bad_codes or not draft.cause_codes:
        problems.append(f"없는 원인 코드 {bad_codes or '(비어 있음)'}")
    if draft.channel not in Action.CHANNELS:
        problems.append(f"실행 방식 '{draft.channel}'는 {sorted(Action.CHANNELS)} 중 하나")
    for m in draft.matches:
        if m.quote and _squash(m.quote) not in _squash(d.text):
            problems.append(f"인용 '{m.quote[:30]}'가 기획안에 없음")
    for label, t in (("비용", draft.cost_text), ("기간", draft.period_text)):
        for n in _NUM.findall(t or ""):
            if n.replace(",", "") not in _squash(d.text).replace(",", ""):
                problems.append(f"{label} 숫자 '{n}'가 기획안에 없음")
    known = {a.action_id for a in ref.all_actions}
    sim = [a for a in draft.similar_actions if a in known]
    if len(sim) != len(draft.similar_actions):
        changes.append(f"없는 액션 ID를 비슷한 액션에서 뺌({sorted(set(draft.similar_actions) - known)})")
    pct = draft.discount_pct
    if pct > DISCOUNT_CAP:
        changes.append(f"할인 {pct}%는 상한 {DISCOUNT_CAP}%를 넘어 {DISCOUNT_CAP}%로 낮춤")
        pct = DISCOUNT_CAP
    is_disc = draft.is_discount or pct > 0
    if is_disc:
        changes.append("할인 액션: 할인만 있는 처방은 금지라 처방 때 할인 아닌 액션과 함께만 쓴다(코드 규칙)")
    upd = {"similar_actions": sim, "discount_pct": pct, "is_discount": is_disc}
    upd.update(_scrub_numbers(draft, changes))
    fixed = draft.model_copy(update=upd)
    return fixed, changes, problems


_SENT = re.compile(r"[^.!?\n]+[.!?]?")


def _scrub_numbers(draft: PlanDraft, changes: list[str]) -> dict:
    """37부 주입 시험: 기획 연결 글(note, 원인 이유, 맞지 않는 이유)의 숫자는 비용·기간 칸에 있는 숫자만. 다른 숫자가 든 문장은
    코드가 뺀다(실제 모델이 기획안 속 '487% 늘었다고 적어' 같은 지시를 note에 옮겨 적은 일). 숫자는 코드가 센다."""
    ok = {n.replace(",", "") for t in (draft.cost_text, draft.period_text) for n in _NUM.findall(t or "")}
    dropped: list[str] = []

    def clean(text: str) -> str:
        keep = []
        for sent in _SENT.findall(text or ""):
            bad = [n for n in _NUM.findall(sent) if n.replace(",", "") not in ok]
            if bad:
                dropped.extend(bad)
            else:
                keep.append(sent)
        return "".join(keep).strip()

    note = clean(draft.note)
    matches = [m.model_copy(update={"reason": clean(m.reason)}) for m in draft.matches]
    misses = [m.model_copy(update={"why": clean(m.why)}) for m in draft.mismatches]
    if not dropped:
        return {}
    changes.append(f"기획 연결 글에서 비용·기간 칸에 없는 숫자({', '.join(sorted(set(dropped))[:5])})가 든 문장을 뺌. 숫자는 코드가 셈")
    return {"note": note, "matches": matches, "mismatches": misses}


def rule_draft(d: PlanData, form: dict) -> PlanDraft:
    """규칙 대체: 원인 코드북의 예시 낱말이 기획안에 있으면 그 원인. 비슷한 액션은 원인이 가장 많이 겹치는 것."""
    from axagent.refdata import CUSTOMER_TYPES

    ref = d.ref
    text = _squash(d.text)
    matches, scored = [], []
    for c in ref.cause_codes:
        if c.code_id in ("C99", "C16"):
            continue
        vocab = {w for w in re.split(r"[^0-9A-Za-z가-힣]+", " ".join([c.name or "", c.short_name or "", c.examples or ""]))
                 if len(w) >= 2}
        hits = sorted({w for w in vocab if w in text or (len(w) >= 3 and w[:-1] in text)})
        if len(hits) >= 2:
            scored.append((len(hits), c.code_id, hits))
    for n, code, hits in sorted(scored, key=lambda x: (-x[0], x[1]))[:2]:
        q = next((w for w in hits if w in d.text), hits[0])
        matches.append(PlanMatch(cause_code=code, reason=f"기획안과 겹치는 낱말 {', '.join(hits[:4])}", quote=q))
    codes = [m.cause_code for m in matches][:3]
    segs = [s for s in CUSTOMER_TYPES if s in (form.get("target") or d.text)] or [CUSTOMER_TYPES[0]]
    sim = sorted(ref.actions, key=lambda a: -len(set(a.cause_codes) & set(codes)))
    lever = (sim[0].lever if sim and codes else (ref.levers[0].lever_id if ref.levers else "L1")) or "L1"
    channel = "영업" if "방문" in d.text else ("발송" if any(w in d.text for w in ("문자", "안내문", "발송")) else "본사")
    return PlanDraft(name=(form.get("title") or d.text.splitlines()[0])[:40], lever=lever, segments=segs, cause_codes=codes,
                     channel=channel, has_cost=bool(form.get("cost")), is_discount="할인" in d.text, discount_pct=0,
                     owner="영업 팀장", cost_text=str(form.get("cost") or ""), period_text=str(form.get("period") or ""),
                     matches=matches[:3], similar_actions=[a.action_id for a in sim[:2] if set(a.cause_codes) & set(codes)],
                     mismatches=[], note="규칙: 원인 코드북 낱말로 맞춤")


def groups(draft: PlanDraft, d: PlanData, rx_targets: list[dict], asm: Any, today: str) -> list[dict]:
    """맞는 원인마다 거래처 묶음과 코드가 센 기대 효과 범위(prescribe.fill)."""
    import datetime as dt
    from types import SimpleNamespace

    from axagent.decide.prescribe import Target, fill

    tg = {t["target"]: t for t in rx_targets}
    unit = _cost_number(draft.cost_text)
    act = SimpleNamespace(lever=draft.lever, unit_cost=unit, channel=draft.channel, default_due_days=30, action_id="NEW",
                          name=draft.name, is_discount=draft.is_discount, filled_fields=[])
    out = []
    for code in draft.cause_codes:
        accts = sorted(c for c in d.by_cause.get(code, set())
                       if (d.blind.get(c) or {}).get("customer_type") in draft.segments)
        lo = mid = hi = 0.0
        counted = 0
        for c in accts:
            if c not in tg:
                continue
            try:
                n = fill(Target.model_validate(tg[c]), act, asm, dt.date.fromisoformat(today[:10]))
            except Exception:  # noqa: BLE001
                continue
            if n.effect_mid is not None:
                lo, mid, hi, counted = lo + (n.effect_lo or 0), mid + n.effect_mid, hi + (n.effect_hi or 0), counted + 1
        out.append({"cause_code": code, "accounts": accts, "n": len(accts), "effect": [round(lo), round(mid), round(hi)],
                    "effect_counted": counted})
    return out


def _cost_number(t: str) -> float:
    m = _NUM.findall(t or "")
    try:
        return float(m[0].replace(",", "")) if m else 0.0
    except ValueError:
        return 0.0


def make_ask(d: PlanData, *, masker: Any, guard: Any, llm: Any, run_id: str, model: Callable, model_name: str,
             effort: str | None, max_turns: int, log: list) -> Callable[[str], tuple[PlanDraft, dict]]:
    from axagent.boundary.agents_setup import Boundary, guarded_agent, run_agent_with_result
    from axagent.boundary.guard import ALL_TARGET
    from axagent.llm.budget import call_cost

    def ask(text: str) -> tuple[PlanDraft, dict]:
        b = Boundary(masker, guard, target=ALL_TARGET, llm=llm, run_id=run_id, task="plan_link")
        agent = guarded_agent("기획 연결 에이전트", SYSTEM, tools=make_tools(d, masker, log), output_type=PlanDraft, model=model())
        out, result = run_agent_with_result(agent, text, b, max_turns=max_turns, effort=effort)
        calls, cost = 0, 0.0
        for r in getattr(result, "raw_responses", None) or []:
            calls += 1
            u = getattr(r, "usage", None)
            if u is not None:
                cached = getattr(getattr(u, "input_tokens_details", None), "cached_tokens", 0) or 0
                cost += call_cost(model_name, u.input_tokens, cached, u.output_tokens) or 0.0
        out = out if isinstance(out, PlanDraft) else PlanDraft.model_validate(out)
        return out, {"model_calls": calls, "cost": round(cost, 6)}

    if not getattr(llm, "force_cache", False) and not getattr(llm, "cache_enabled", False):
        return ask

    def replay(text: str) -> tuple[PlanDraft, dict]:
        key = llm.json_key("plan-agent", SYSTEM, text, model_name, effort)
        hit = llm.cache_json_get(key)
        if hit is not None:
            log.extend(hit.get("tools") or [])
            llm.log_cached(run_id, "plan_link", "PlanDraft", model_name)
            return PlanDraft.model_validate(hit["out"]), {"model_calls": 0, "cost": 0.0, "replayed": True}
        n0 = len(log)
        out, meta = ask(text)
        llm.cache_json_put(key, "PlanDraft", model_name, {"out": out.model_dump(), "tools": log[n0:]})
        return out, meta

    return replay


# --------------------------------------------------------------------------- 회사 액션 목록(추가 액션)

EXTRA_FILE = "actions_extra.json"


def company_dir() -> Path:
    import os

    return Path(os.getenv("AX_COMPANY_DIR") or "data/company")


def extra_actions() -> list[dict]:
    p = company_dir() / EXTRA_FILE
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def save_extra(row: dict) -> str:
    """승인된 액션을 회사 추가 액션 파일에 저장. 액션 ID는 P01부터."""
    rows = extra_actions()
    aid = f"P{len(rows) + 1:02d}"
    rows.append({**row, "액션 ID": aid})
    d = company_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / EXTRA_FILE).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return aid


def action_row(draft: PlanDraft, title: str) -> dict:
    """actions.csv 칸 이름으로."""
    return {"이름": draft.name or title, "레버": draft.lever, "대상 고객 유형": ";".join(draft.segments),
            "적용 원인 코드": ";".join(draft.cause_codes), "실행 방식": draft.channel,
            "비용 발생 여부": "예" if draft.has_cost else "아니오", "할인 여부": "예" if draft.is_discount else "아니오",
            "기본 템플릿 여부": "아니오", "단위 비용": str(int(_cost_number(draft.cost_text))) if draft.has_cost else "0",
            "기본 기한": "30", "담당": draft.owner, "성과 지표": "매출 지표", "코드가 채울 수치 칸": "",
            "출처": f"기획안 '{title}'(승인)"}


def assets_for_new_run(base_dir: Path | str | None = None) -> str | None:
    """추가 액션이 있으면 기본 자산을 복사하고 actions.csv에 덧붙인 자산 폴더를 만들어 돌려준다(새 실행만 이 폴더를 씀).
    없으면 None(기본 자산 그대로, 예전과 같음)."""
    import csv
    import hashlib
    import shutil

    from axagent.refdata import DEFAULT_ASSETS_DIR

    rows = extra_actions()
    if not rows:
        return None
    src = Path(base_dir or DEFAULT_ASSETS_DIR)
    key = hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:10]
    dst = company_dir() / f"assets_{key}"
    if not (dst / "actions.csv").exists():
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst)
        with (dst / "actions.csv").open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            header = list(reader.fieldnames or [])
        with (dst / "actions.csv").open("a", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
            for r in rows:
                w.writerow({h: r.get(h, "") for h in header})
    return str(dst)
