"""갱신 실행과 갱신 에이전트 (11/23 31부 B). 회차 사이 새 소식(계약 체결·해지, 방문 결과, 경쟁사 접촉, 영업 메모, 주간 주문)이
들어오면 기준 실행의 산출물을 다시 쓰면서 영향 받은 거래처만 다시 본다.

- 기준 실행의 원인 코딩, 오케스트레이터 결정, 처방, 사례는 다시 돌리지 않는다. 새 글(새 소식 내용, 영업 메모)만 원인 코딩.
- 숫자는 코드가 다시 센다(주간 주문으로 주당 매출 변화와 위험 상태). 할 일 기한, 처방 수치도 코드.
- 대상은 코드가 고른다: 새 소식이 있는 곳, 새 원인 코드 글이 생긴 곳, 위험 상태가 바뀐 곳. 상한(설정값)을 넘으면 점수 순으로 보류.
- 갱신 에이전트는 대상마다 다음 행동을 두 개까지 고른다(이유와 근거 ID 필수). 코드 검사가 막거나 고친다. 에이전트를 쓸 수 없으면
  같은 검사를 거치는 규칙 대체.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel

from axagent.track.news import KINDS, URGENT_KINDS

REFLECT, TODO, REINVESTIGATE, REPRESCRIBE, ALERT, QUESTION = (
    "반영만 함", "오늘 할 일", "다시 조사", "처방 다시 고르기", "팀장 알림", "다음 설문 문항 후보")
ACTIONS = (REFLECT, TODO, REINVESTIGATE, REPRESCRIBE, ALERT, QUESTION)
URGENT_CODE = "C16"
QUEUE = "news_queue"
UPDATE, PLAN = "update", "plan"
DUE_DAYS = {"해지 예고": ("할 일 기한 해지 예고", 2), "경쟁사 접촉": ("할 일 기한 경쟁사 접촉", 3),
            "계약 체결": ("할 일 기한 계약 체결", 7), "조건 변경": ("할 일 기한 조건 변경", 5),
            "방문 결과": ("할 일 기한 방문 결과", 7), "계약 해지": ("할 일 기한 계약 해지", 3), "": ("할 일 기한 기본", 5)}
CAP = ("갱신 대상 상한", 10)
_NUM_UNIT = re.compile(r"(\d[\d,.]*)\s*(원|%|건|회|매|팩|명|일|개월|달|주)")


def th_num(th: Any, item: tuple[str, float]) -> float:
    name, default = item
    try:
        return float(th.num(name)) if th is not None and name in th else default
    except Exception:  # noqa: BLE001
        return default


# --------------------------------------------------------------------------- 대기열(기준 실행의 산출물)


def empty_queue() -> dict:
    return {"news": [], "memos": [], "orders": [], "problems": []}


def queue(store: Any, base: str) -> dict:
    q = store.get(base, QUEUE) or empty_queue()
    for k in ("news", "memos", "orders", "problems"):
        q.setdefault(k, [])
    return q


def enqueue(store: Any, base: str, *, news: list[dict] = (), memos: list[dict] = (), orders: list[dict] = (),
            problems: list[str] = (), by: str = "화면") -> dict:
    """새 소식, 영업 메모, 주간 주문을 대기열에 넣는다(아직 처리 안 함)."""
    q = queue(store, base)
    n0 = len(q["news"]) + len(q["memos"])
    for k, x in enumerate(news, start=1):
        q["news"].append({**x, "id": f"N-{n0 + k:03d}", "status": "대기"})
    n1 = len(q["news"]) + len(q["memos"])
    for k, x in enumerate(memos, start=1):
        q["memos"].append({**x, "id": f"M-{n1 + k:03d}", "status": "대기"})
    for x in orders:
        q["orders"].append({**x, "status": "대기"})
    q["problems"] = list(q["problems"]) + list(problems)
    store.put(base, QUEUE, q, step=f"ui:{by}")
    return q


def pending_count(store: Any, base: str) -> int:
    q = queue(store, base)
    return sum(1 for k in ("news", "memos") for x in q[k] if x.get("status") == "대기") + \
        (1 if any(x.get("status") == "대기" for x in q["orders"]) else 0)


def update_runs_for(store: Any, base: str) -> list[str]:
    """이 실행을 기준으로 한 갱신 실행(오래된 순)."""
    out = []
    for r in store.list_runs(500):
        if r.get("pipeline") != UPDATE:
            continue
        run = store.get_run(r["run_id"])
        if (run.get("config") or {}).get("base_run") == base:
            out.append((run.get("created_at") or 0, r["run_id"]))
    return [rid for _, rid in sorted(out)]


def read_watch(folder: Path) -> tuple[list[dict], list[dict], list[dict], list[str], list[str]]:
    """감시 폴더: news/(새 소식), memos/(영업 메모), orders/(주간 주문·출력). 읽은 파일은 done/으로 옮긴다."""
    import csv

    from axagent.track import news as nw

    news, memos, orders, problems, files = [], [], [], [], []
    if not folder or not folder.exists():
        return news, memos, orders, problems, files
    for sub in ("news", "memos", "orders"):
        d = folder / sub
        if not d.exists():
            continue
        for f in sorted(p for p in d.iterdir() if p.is_file() and p.suffix.lower() in (".csv", ".xlsx")):
            files.append(f"{sub}/{f.name}")
            if sub == "news":
                rows, probs = nw.read_file(f)
                news += rows
                problems += probs
            else:
                try:
                    with f.open(encoding="utf-8-sig", newline="") as fh:
                        rows = list(csv.DictReader(fh))
                except Exception as e:  # noqa: BLE001
                    problems.append(f"{f.name}: 읽지 못함({type(e).__name__})")
                    continue
                for r in rows:
                    code = (r.get("고객코드") or r.get("고객번호") or r.get("customer_code") or "").strip()
                    if not code:
                        continue
                    if sub == "memos":
                        memos.append({"customer_code": code, "date": (r.get("방문일") or r.get("날짜") or "").strip(),
                                      "content": (r.get("메모내용") or r.get("내용") or "").strip(),
                                      "author": (r.get("작성자") or "").strip(), "source": f"파일:{f.name}"})
                    else:
                        try:
                            amt = float(str(r.get("금액") or r.get("amount") or 0).replace(",", ""))
                        except ValueError:
                            problems.append(f"{f.name}: 금액 '{r.get('금액')}'가 숫자가 아님")
                            continue
                        orders.append({"customer_code": code, "order_date": (r.get("주문일자") or r.get("날짜") or "").strip(),
                                       "amount": amt, "quantity": r.get("수량"), "item": r.get("품목"), "source": f"파일:{f.name}"})
            done = d / "done"
            done.mkdir(exist_ok=True)
            f.replace(done / f.name)
    return news, memos, orders, problems, files


# --------------------------------------------------------------------------- 숫자(코드)


def weekly_change(base_orders: list[dict], new_orders: list[dict], weeks_base: int = 12) -> dict[str, dict]:
    """주간 주문 파일의 거래처별 주당 매출 ÷ 기준 실행 마지막 weeks_base주 주당 평균 − 1."""
    by_new: dict[str, float] = defaultdict(float)
    days_new: dict[str, set] = defaultdict(set)
    for o in new_orders:
        by_new[o["customer_code"]] += float(o.get("amount") or 0)
        days_new[o["customer_code"]].add(str(o.get("order_date") or "")[:10])
    last = max((str(o.get("order_date") or "")[:10] for o in base_orders), default="")
    if not last:
        return {}
    d_last = dt.date.fromisoformat(last)
    start = d_last - dt.timedelta(weeks=weeks_base)
    base: dict[str, float] = defaultdict(float)
    for o in base_orders:
        d = str(o.get("order_date") or "")[:10]
        if d and dt.date.fromisoformat(d) > start:
            base[str(o.get("customer_code"))] += float(o.get("amount") or 0)
    out = {}
    for code, v in by_new.items():
        wk = base.get(code, 0.0) / weeks_base
        out[code] = {"now_week": round(v, 0), "base_week": round(wk, 0), "change": (v / wk - 1) if wk > 0 else None}
    return out


# --------------------------------------------------------------------------- 갱신 에이전트


class UpdateDecision(BaseModel):
    target: str
    actions: list[str]
    todo: str
    role: str
    question: str
    reason: str
    evidence_ids: list[str]


class UpdateBatch(BaseModel):
    decisions: list[UpdateDecision]
    note: str


SYSTEM = ("너는 영업 갱신 에이전트다. 회차 사이에 들어온 새 소식과 숫자 변화를 보고 거래처마다 다음 행동을 1~2개 고른다.\n"
          f"고를 수 있는 행동: {', '.join(ACTIONS)}.\n"
          "- 반영만 함: 기록만 하고 더 할 일이 없을 때. 해지 예고, 경쟁사 접촉, 긴급 원인(C16)에는 고르지 않는다.\n"
          "- 오늘 할 일: 담당 역할(영업 담당자, 영업 팀장, 데이터 담당자 중 하나)과 할 일 한 줄(todo)을 함께 쓴다. todo는 '재고 상태 확인'처럼"
          " 명사로 끝낸다.\n"
          "- 다시 조사: 새 소식으로 원인이 달라졌거나 지난 판단(관찰 유지, 다음 설문 등)을 다시 봐야 할 때. 오케스트레이터가 그 거래처만 다시 판단한다.\n"
          "- 처방 다시 고르기: 지난 처방이 새로 드러난 원인과 맞지 않을 때. 처방 경로(후보 거르기, 고르기, 카드, 검토)가 그 거래처만 다시 고른다.\n"
          "- 팀장 알림: 해지·경쟁사·큰 하락처럼 팀장이 알아야 할 때. 다음 설문 문항 후보: 다음 회차에 물어볼 한 줄(question).\n"
          "reason에는 왜 그 행동인지 한 줄. 원인 코드(C16 같은 것)는 reason에 쓰지 말고 말로 쓴다. evidence_ids에는 그 거래처의 자료 ID만"
          " 쓴다(N-, M-, W-, 원문 ID). 입력에 없는 숫자, 기한, 비용은 쓰지 않는다(숫자는 코드가 정함).\n"
          "도구: 지난 판단 보기(past_judgment)는 거래처마다 반드시 부른다. 그 밖의 도구는 소식 종류에 맞게 고른다. 모든 거래처에 같은 도구를"
          " 기계적으로 부르지 않는다.\n"
          "- 해지 예고, 경쟁사 접촉, 긴급 원인, 주간 주문 급감: 거래처 보기(view_account), 원문 검색(search_texts), 사례 검색(search_cases)"
          " 중 하나 이상을 더 불러 확인한 뒤 정한다.\n"
          "- 방문 결과나 영업 메모: 같은 말이 전에도 있었는지 원문 검색. 새 원인 코드가 나왔으면 그 원인의 사례 검색(customer_code도 함께).\n"
          "- 계약 체결, 조건 변경처럼 사실 기록: 지난 판단만으로 충분하면 더 부르지 않는다.\n"
          "- 새 소식 보기(recent_news)는 입력에 없는 소식이 더 있는지 볼 때만.")


DEEP_TOOLS = ("거래처 보기", "원문 검색", "사례 검색")
PAST_TOOL = "지난 판단 보기"


class UpdateData:
    """에이전트 입력과 검사에 쓰는 자료. 근거 ID의 주인을 안다."""

    def __init__(self, *, targets: list[str], news: list[dict], memos: list[dict], numbers: dict, new_causes: dict,
                 prior: dict, blind: dict, texts: list[dict], cases: list[dict], masker: Any = None,
                 codebook: dict | None = None):
        self.targets, self.news, self.memos, self.numbers = targets, news, memos, numbers
        self.codebook = codebook or {}
        self.new_causes, self.prior, self.blind, self.texts, self.cases = new_causes, prior, blind, texts, cases
        self.masker = masker
        self.owner: dict[str, str] = {}
        for x in news + memos:
            self.owner[x["id"]] = x["customer_code"]
        for code in numbers:                     # 주간 주문 변화도 근거 ID(W-거래처)로 인용할 수 있게
            self.owner[f"W-{code}"] = code
        for t in texts:
            self.owner[t["id"]] = str(t.get("customer_code") or "")

    def mask(self, s: str) -> str:
        return self.masker.mask_text(s) if self.masker is not None else s

    def dossier(self, code: str) -> str:
        b = self.blind.get(code) or {}
        p = self.prior.get(code) or {}
        lines = [f"[{code}] 유형 {b.get('customer_type') or '모름'} · 기준 실행 사각지대 단계 {b.get('stage') or '모름'}"
                 + (f" · 매출 지표 {b['metric_change'] * 100:+.0f}%" if isinstance(b.get("metric_change"), (int, float)) else "")]
        for x in self.news:
            if x["customer_code"] == code:
                lines.append(f"- 새 소식 {x['id']} ({x['kind']}, {x.get('date') or '날짜 없음'}): {self.mask(x['content'])}")
        for x in self.memos:
            if x["customer_code"] == code:
                lines.append(f"- 새 영업 메모 {x['id']}: {self.mask(x['content'])}")
        n = self.numbers.get(code)
        if n and n.get("change") is not None:
            lines.append(f"- 주간 주문 W-{code}: 주당 {n['now_week']:,.0f} (기준 실행 주당 평균 {n['base_week']:,.0f}, {n['change'] * 100:+.0f}%)"
                         + (f" · 위험 상태 {n['state_before']} → {n['state_now']}" if n.get("state_now") != n.get("state_before") else ""))
        for c in self.new_causes.get(code, []):
            lines.append(f"- 새 원인 코드 {c['code']} ({c['item_id']}): '{self.mask(c['quote'])}'")
        if p:
            lines.append(f"- 지난 판단: 오케스트레이터 {p.get('decision') or '없음'}"
                         + (f", 처방 {', '.join(p.get('rx') or [])}" if p.get("rx") else "")
                         + (f", 승인 ② {p['approval']}" if p.get("approval") else ""))
        return "\n".join(lines)

    def input_text(self, targets: list[str]) -> str:
        return "대상 거래처\n\n" + "\n\n".join(self.dossier(t) for t in targets)


def make_tools(d: UpdateData, masker: Any, log: list):
    from axagent.boundary.agents_setup import masked_tool

    @masked_tool(masker)
    def view_account(customer_code: str) -> str:
        """거래처 보기. 그 거래처의 기준 실행 상태, 새 소식, 숫자 변화를 다시 본다."""
        log.append({"tool": "거래처 보기", "args": {"customer_code": customer_code}, "ids": [], "found": "거래처 자료"})
        return d.dossier(customer_code)

    @masked_tool(masker)
    def recent_news(customer_code: str) -> list[dict]:
        """새 소식 보기. 그 거래처의 최근 새 소식과 영업 메모."""
        out = [{"id": x["id"], "kind": x.get("kind", "영업 메모"), "content": d.mask(x["content"])}
               for x in d.news + d.memos if x["customer_code"] == customer_code]
        log.append({"tool": "새 소식 보기", "args": {"customer_code": customer_code}, "ids": [x["id"] for x in out],
                    "found": f"새 소식 {len(out)}건"})
        return out

    @masked_tool(masker)
    def past_judgment(customer_code: str) -> dict:
        """지난 판단 보기. 이 거래처의 이전 오케스트레이터 결정, 처방, 승인 기록."""
        out = d.prior.get(customer_code) or {}
        log.append({"tool": "지난 판단 보기", "args": {"customer_code": customer_code}, "ids": [], "found":
                    f"결정 {out.get('decision') or '없음'}"})
        return out

    @masked_tool(masker)
    def search_texts(query: str, customer_code: str = "") -> list[dict]:
        """원문 검색. 기준 실행의 설문 응답과 영업 메모(가린 글)에서 낱말로 찾는다."""
        q = "".join(query.split()).lower()
        out = [t for t in d.texts if (not customer_code or str(t.get("customer_code")) == customer_code)
               and (not q or q in "".join(t["text"].split()).lower())][:8]
        log.append({"tool": "원문 검색", "args": {"query": query, "customer_code": customer_code}, "ids": [t["id"] for t in out],
                    "found": f"글 {len(out)}개"})
        return out

    @masked_tool(masker)
    def search_cases(cause_code: str = "", customer_code: str = "") -> list[dict]:
        """사례 검색. 원인 코드에 맞는 과거 처방 사례. customer_code에는 지금 판단하는 거래처 코드를 쓴다."""
        out = [c for c in d.cases if not cause_code or cause_code in (c.get("cause_codes") or [])][:5]
        log.append({"tool": "사례 검색", "args": {"cause_code": cause_code, "customer_code": customer_code}, "ids": [],
                    "found": f"사례 {len(out)}건"})
        return out

    return [view_account, recent_news, past_judgment, search_texts, search_cases]


def needs_deep(t: str, d: UpdateData) -> list[str]:
    """도구를 더 불러야 하는 소식(32부 A3): 해지 예고, 경쟁사 접촉, 긴급 원인, 주간 주문 급감(위험으로 바뀜)."""
    why = sorted({x["kind"] for x in d.news if x["customer_code"] == t and x["kind"] in URGENT_KINDS})
    if any(c["code"] == URGENT_CODE for c in d.new_causes.get(t, [])):
        why.append("긴급 원인")
    n = d.numbers.get(t) or {}
    if n.get("state_now") == "위험" and n.get("state_before") != "위험":
        why.append("주간 주문 급감")
    return why


def tools_for(t: str, d: UpdateData, log: list) -> list[dict]:
    """그 거래처에 부른 도구(인자의 거래처 코드나 찾은 자료의 주인으로)."""
    return [c for c in log if str((c.get("args") or {}).get("customer_code") or "") == t
            or any(d.owner.get(i) == t for i in c.get("ids") or [])]


def check(out: UpdateBatch, d: UpdateData, targets: list[str], log: list | None = None
          ) -> tuple[dict[str, UpdateDecision], list[str]]:
    """코드 검사(다시 물을 문제). 행동 목록, 1~2개, 이유와 근거, 근거의 주인, 입력에 없는 수치, 도구(32부: 지난 판단 필수,
    급한 소식은 거래처 보기·원문 검색·사례 검색 중 하나 이상). log가 None이면 도구 검사를 하지 않는다(규칙 대체 검사)."""
    ok, problems = {}, []
    allowed_text = {t: d.dossier(t) for t in targets}
    for x in out.decisions:
        t = x.target.strip()
        if t not in targets:
            problems.append(f"{t}: 대상이 아닌 거래처")
            continue
        bad = [a for a in x.actions if a not in ACTIONS]
        mine = []
        if bad:
            mine.append(f"없는 행동 {bad}")
        if not x.actions:
            mine.append("행동이 없음")
        if not x.reason.strip():
            mine.append("이유가 없음")
        if not x.evidence_ids:
            mine.append("근거 ID가 없음")
        for e in x.evidence_ids:
            owner = d.owner.get(e)
            if owner is None:
                mine.append(f"없는 근거 ID {e}")
            elif owner != t:
                mine.append(f"다른 거래처({owner}) 자료 {e} 인용")
        have = {n.replace(",", "") for n, _ in _NUM_UNIT.findall(allowed_text[t])}
        for n, u in _NUM_UNIT.findall(x.reason + " " + x.todo):
            if n.replace(",", "") not in have:
                mine.append(f"입력에 없는 수치 '{n}{u}'")
        if log is not None:
            used = {c["tool"] for c in tools_for(t, d, log)}
            if PAST_TOOL not in used:
                mine.append("지난 판단 보기를 부르지 않음")
            if (deep := needs_deep(t, d)) and not used & set(DEEP_TOOLS):
                mine.append(f"{'·'.join(deep)} 소식인데 거래처 보기, 원문 검색, 사례 검색 중 어느 것도 부르지 않음")
        if mine:
            problems += [f"{t}: {m}" for m in mine]
        else:
            ok[t] = x
    for t in targets:
        if t not in ok and not any(p.startswith(f"{t}:") for p in problems):
            problems.append(f"{t}: 결정이 없음")
    return ok, problems


def rule_decide(t: str, d: UpdateData) -> UpdateDecision:
    """규칙 대체. 새 소식 종류와 새 원인, 위험 변화로 정한다."""
    kinds = [x["kind"] for x in d.news if x["customer_code"] == t]
    ids = [x["id"] for x in d.news + d.memos if x["customer_code"] == t] + ([f"W-{t}"] if t in d.numbers else [])
    causes = [c["code"] for c in d.new_causes.get(t, [])]
    n = d.numbers.get(t) or {}
    acts: list[str] = []
    todo, role, why = "", "영업 담당자", []
    if any(k in URGENT_KINDS for k in kinds) or URGENT_CODE in causes:
        acts = [ALERT, TODO]
        todo, why = "방문해 사정을 듣고 붙잡을 방법 마련", ["해지 예고·경쟁사 접촉·긴급 원인"]
    elif "계약 해지" in kinds:
        acts, why = [ALERT], ["계약 해지"]
    elif "계약 체결" in kinds:
        acts, todo, why = [TODO], "시작 안내와 첫 주문 확인", ["계약 체결"]
    elif causes:
        acts, why = [REPRESCRIBE], [f"새 원인 {', '.join(sorted(set(causes)))}"]
    elif n.get("state_now") and n.get("state_now") != n.get("state_before"):
        acts, why = [REINVESTIGATE], ["위험 상태 바뀜"]
    elif "조건 변경" in kinds:
        acts, todo, why = [TODO], "바뀐 조건을 처방 기한과 비용에 반영", ["조건 변경"]
    else:
        acts, why = [REFLECT], ["기록만"]
    return UpdateDecision(target=t, actions=acts, todo=todo, role=role, question="", reason="규칙: " + ", ".join(why),
                          evidence_ids=ids[:3])


def enforce(dec: UpdateDecision, d: UpdateData, by: str) -> dict:
    """반드시 지킬 규칙(바꿈). 해지 예고·경쟁사 접촉·C16 → 반영만 함 금지와 팀장 알림. 계약 해지 → 처방 다시 고르기 금지."""
    t = dec.target
    kinds = {x["kind"] for x in d.news if x["customer_code"] == t}
    causes = {c["code"] for c in d.new_causes.get(t, [])}
    acts = list(dict.fromkeys(a for a in dec.actions if a in ACTIONS))[:2]
    changes = []
    if len(dec.actions) > 2:
        changes.append("행동은 두 개까지라 셋째부터 뺌")
    if kinds & set(URGENT_KINDS) or URGENT_CODE in causes:
        if REFLECT in acts:
            acts.remove(REFLECT)
            changes.append("해지 예고·경쟁사 접촉·긴급 원인에는 '반영만 함'을 고를 수 없어 뺌")
        if ALERT not in acts:
            acts.append(ALERT)
            changes.append("해지 예고·경쟁사 접촉·긴급 원인이라 '팀장 알림'을 더함")
    if "계약 해지" in kinds:
        if REPRESCRIBE in acts:
            acts.remove(REPRESCRIBE)
            changes.append("계약 해지 거래처는 처방 대상에서 빠져 '처방 다시 고르기'를 뺌")
        if not acts:
            acts = [ALERT]
            changes.append("계약 해지라 '팀장 알림'을 둠")
    if "계약 체결" in kinds and TODO not in acts:
        acts.append(TODO)
        changes.append("계약 체결이라 시작 할 일을 더함")
    if not acts:
        acts = [REFLECT]
    return {"target": t, "proposed": list(dec.actions), "actions": acts, "todo": dec.todo, "role": dec.role or "영업 담당자",
            "question": dec.question, "reason": dec.reason, "evidence_ids": list(dec.evidence_ids), "changes": changes,
            "by": by, "status": "바뀜" if changes else "통과", "problems": []}


def decide(targets: list[str], d: UpdateData, *, ask: Callable[[str], tuple[UpdateBatch, dict]] | None,
           log: list) -> tuple[list[dict], dict]:
    """대상 전체를 한 묶음으로. 문제가 있으면 한 번 다시 묻고, 그래도 안 되는 대상은 규칙 대체."""
    meta = {"mode": "AI" if ask else "규칙", "model_calls": 0, "cost": 0.0, "retried": False, "problems_first": [],
            "problems_final": []}
    ok: dict[str, UpdateDecision] = {}
    if ask is not None and targets:
        text = d.input_text(targets)
        try:
            out, m = ask(text)
            meta["model_calls"] += m.get("model_calls", 0)
            meta["cost"] += m.get("cost") or 0.0
            ok, problems = check(out, d, targets, log)
            meta["problems_first"] = problems
            if problems:
                meta["retried"] = True
                out2, m2 = ask(text + "\n\n지난 답에 아래 문제가 있었다. 고쳐서 전체 결정을 다시 낸다.\n"
                               + "\n".join(f"- {p}" for p in problems) + "\n\n지난 답\n" + out.model_dump_json())
                meta["model_calls"] += m2.get("model_calls", 0)
                meta["cost"] += m2.get("cost") or 0.0
                ok2, problems = check(out2, d, targets, log)
                ok.update(ok2)
            meta["problems_final"] = problems
        except Exception as e:  # noqa: BLE001 — 에이전트 실패, 키 없음, 비용 상한: 규칙 대체
            meta["fallback"] = f"{type(e).__name__}: {str(e)[:160]}. 규칙으로 대신함"
            meta["mode"] = "규칙(에이전트 실패)"
            ok = {}
    out_rows = []
    for t in targets:
        if t in ok:
            row = enforce(ok[t], d, "AI")
        else:
            row = enforce(rule_decide(t, d), d, "규칙")
            if ask is not None and "fallback" not in meta:
                row["problems"] = [p for p in meta["problems_final"] if p.startswith(f"{t}:")]
                row["status"] = "막힘" if row["problems"] else row["status"]
        row["tools"] = tools_for(t, d, log)
        out_rows.append(row)
    return out_rows, meta


def make_ask(d: UpdateData, *, masker: Any, guard: Any, llm: Any, run_id: str, model: Callable, model_name: str,
             effort: str | None, max_turns: int, log: list) -> Callable[[str], tuple[UpdateBatch, dict]]:
    """오케스트레이터와 같은 경계(가림, 가드레일, 상한)와 응답 캐시 재생."""
    from axagent.boundary.agents_setup import Boundary, guarded_agent, run_agent_with_result
    from axagent.boundary.guard import ALL_TARGET
    from axagent.llm.budget import call_cost

    def ask(text: str) -> tuple[UpdateBatch, dict]:
        b = Boundary(masker, guard, target=ALL_TARGET, llm=llm, run_id=run_id, task="update_agent")
        agent = guarded_agent("갱신 에이전트", SYSTEM, tools=make_tools(d, masker, log), output_type=UpdateBatch, model=model())
        out, result = run_agent_with_result(agent, text, b, max_turns=max_turns, effort=effort)
        calls, cost = 0, 0.0
        for r in getattr(result, "raw_responses", None) or []:
            calls += 1
            u = getattr(r, "usage", None)
            if u is not None:
                cached = getattr(getattr(u, "input_tokens_details", None), "cached_tokens", 0) or 0
                cost += call_cost(model_name, u.input_tokens, cached, u.output_tokens) or 0.0
        out = out if isinstance(out, UpdateBatch) else UpdateBatch.model_validate(out)
        return out, {"model_calls": calls, "cost": round(cost, 6)}

    if not getattr(llm, "force_cache", False) and not getattr(llm, "cache_enabled", False):
        return ask

    def replay(text: str) -> tuple[UpdateBatch, dict]:
        key = llm.json_key("update-agent", SYSTEM, text, model_name, effort)
        hit = llm.cache_json_get(key)
        if hit is not None:
            log.extend(hit.get("tools") or [])
            llm.log_cached(run_id, "update_agent", "UpdateBatch", model_name)
            return UpdateBatch.model_validate(hit["out"]), {"model_calls": 0, "cost": 0.0, "replayed": True}
        n0 = len(log)
        out, meta = ask(text)
        llm.cache_json_put(key, "UpdateBatch", model_name, {"out": out.model_dump(), "tools": log[n0:]})
        return out, meta

    return replay


# --------------------------------------------------------------------------- 결과(할 일, 알림, 설문 후보, 처방 요청)


_CODE_PAREN = re.compile(r"\s*\((C\d{2})\)")
_CODE_BARE = re.compile(r"\b(C\d{2})\b")


def plain(text: str, codebook: dict) -> str:
    """사람이 읽는 글에서 원인 코드를 뺀다(32부 B5): '(C16)'은 지우고, 따로 쓴 'C16'은 이름으로."""
    t = _CODE_PAREN.sub("", text or "")
    return _CODE_BARE.sub(lambda m: codebook.get(m.group(1)) or m.group(1), t)


def todo_line(text: str) -> str:
    """할 일 끝맺음을 '~ 확인', '~ 마련'처럼 맞춘다(AI가 '~한다'로 쓴 것도)."""
    t = (text or "").strip().rstrip(".")
    for end in ("한다", "합니다"):
        if t.endswith(end):
            stem = t[: -len(end)]
            if len(stem.split()[-1] if stem.split() else "") >= 2:    # '확인한다' → '확인'. '정한다'처럼 한 글자 줄기는 그대로
                return stem
    return t


def due_date(kind: str, start: str, th: Any) -> str:
    item = DUE_DAYS.get(kind) or DUE_DAYS[""]
    d0 = dt.date.fromisoformat(start[:10])
    return (d0 + dt.timedelta(days=int(th_num(th, item)))).isoformat()


def outcomes(rows: list[dict], d: UpdateData, today: str, th: Any) -> dict:
    """결정 → 할 일(기한은 코드), 팀장 알림, 다음 설문 문항 후보, 다시 조사, 처방 다시 고르기 요청, 계약 해지·체결 처리."""
    todos, alerts, questions, reinv, rx, terminated, contracts = [], [], [], [], [], [], []
    for r in rows:
        t = r["target"]
        kinds = [x["kind"] for x in d.news if x["customer_code"] == t]
        kind = next((k for k in ("해지 예고", "경쟁사 접촉", "계약 해지", "계약 체결", "조건 변경", "방문 결과") if k in kinds), "")
        label = kind or ("영업 메모" if any(m["customer_code"] == t for m in d.memos)
                         else "주간 주문" if t in d.numbers else "기타")               # 화면 표시용(기한은 kind로)
        if TODO in r["actions"]:
            line = todo_line(plain(r.get("todo") or ("시작 안내와 첫 주문 확인" if kind == "계약 체결"
                                                      else "거래처에 연락해 새 소식 확인"), d.codebook))
            name = next((x.get("customer_name") for x in d.news if x["customer_code"] == t and x.get("customer_name")), None)
            todos.append({"target": t, "role": r.get("role") or "영업 담당자", "todo": line, "due": due_date(kind, today, th),
                          **({"name": name} if name else {}),
                          "kind": label, "status": "할 일", "evidence_ids": r["evidence_ids"]})
        if ALERT in r["actions"]:
            alerts.append({"target": t, "to": "영업 팀장", "kind": label, "text": plain(r["reason"], d.codebook),
                           "evidence_ids": r["evidence_ids"]})
        if QUESTION in r["actions"] and r.get("question"):
            questions.append({"target": t, "question": r["question"]})
        if REINVESTIGATE in r["actions"]:
            reinv.append(t)
        if REPRESCRIBE in r["actions"]:
            rx.append(t)
        if "계약 해지" in kinds:
            terminated.append(t)
        if "계약 체결" in kinds:
            contracts.append(t)
    return {"todos": todos, "alerts": alerts, "questions": questions, "reinvestigate": reinv, "rx_requests": rx,
            "terminated": terminated, "contracts": contracts}


def terminated_for(store: Any, base: str) -> set[str]:
    out = set()
    for rid in update_runs_for(store, base):
        out |= set((store.get(rid, "update_outcomes") or {}).get("terminated") or [])
    return out


def week_summary(store: Any, base: str, today: str | None = None, days: int = 7) -> dict:
    """홈 '이번 주 에이전트가 한 일': 최근 days일 갱신 실행의 새 소식 판단, 할 일, 다시 조사, 처방 다시, 알림 건수."""
    c = Counter()
    for rid in update_runs_for(store, base):
        o = store.get(rid, "update_outcomes") or {}
        c["새 소식 판단"] += len(store.get(rid, "update_decisions") or [])
        c["할 일"] += len(o.get("todos") or [])
        c["다시 조사"] += len(o.get("reinvestigate") or [])
        c["처방 다시"] += len(o.get("rx_requests") or [])
        c["알림"] += len(o.get("alerts") or [])
        c["갱신 실행"] += 1
    return dict(c)


def all_todos(store: Any, base: str | None = None) -> list[dict]:
    """갱신 실행들이 만든 할 일(완료 표시 포함)."""
    out = []
    for r in store.list_runs(500):
        if r.get("pipeline") != UPDATE:
            continue
        cfg = store.get_run(r["run_id"]).get("config") or {}
        if base and cfg.get("base_run") != base:
            continue
        done = set(store.get(r["run_id"], "todo_done") or [])
        for k, t in enumerate((store.get(r["run_id"], "update_outcomes") or {}).get("todos") or []):
            key = f"{r['run_id']}#{k}"
            out.append({**t, "key": key, "run_id": r["run_id"], "base_run": cfg.get("base_run"),
                        "status": "완료" if key in done else t.get("status", "할 일")})
    return sorted(out, key=lambda x: (x["status"] == "완료", x["due"]))


def json_safe(x: Any) -> Any:
    return json.loads(json.dumps(x, ensure_ascii=False, default=str))
