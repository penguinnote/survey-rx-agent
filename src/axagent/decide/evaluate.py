"""평가 (M15, 옛 B9). D5 기준: 회차가 2개 이상이면 마지막 회차로, AI 추천을 규칙 기반 추천, 무작위 추천과 비교한다.

잴 것
1. 고객 선별
   - 정답: 평가 회차 무응답, 또는 평가 기간 매출 지표가 계절 보정으로 기준(10%) 이상 하락
   - 숨은 문제 평가: 학습 기간 끝에 매출 하락이 없던 거래처만. 사각지대 점수 상위 N, 설문 만족도 낮은 순 N(회사 방식),
     무작위(기대값), 오케스트레이터 선택. N은 D3 상한. "매출이 떨어지기 전에 찾았다"를 보이는 핵심 숫자
   - 확인된 문제(학습 기간 끝에 이미 하락)는 따로: 평가 기간에도 하락이 이어졌는지 건수로
2. 처방 적중: 평가 기간에 '성공'으로 적힌 사례의 액션이 추천 첫 번째, 상위 3개에 드는지. 원인 코드마다 후보 액션 수도
3. 원인 적중: AI가 처방한 원인 코드가 그 거래처의 평가 회차 응답에서 실제로 나왔는지. 규칙 기반(학습 기간에 가장 많이
   나온 원인), 무작위(기대값)와 비교. 평가 기간 회사 문서가 없어도 설문만으로 잰다
4. 관찰 유지 수(점수 상위 후보, 무작위 후보), 인터뷰로 간 거래처 수

표본이 작을 때를 위해 모든 비율에 건수를 붙이고, 평가 건수가 기준보다 적으면 '표본 적음'을 표시한다.
평가 코드는 순수 함수다. 정답 데이터(scripts/scoring_m15.py)로 숫자를 그대로 내는지 확인한다.
"""

from __future__ import annotations

import re

from typing import Any

from pydantic import BaseModel

SMALL_SAMPLE = 10
AI, RULE, RANDOM, SATISFACTION, ORCH, BLIND = "AI", "규칙 기반", "무작위", "설문 만족도 낮은 순", "오케스트레이터 선택", \
    "사각지대 점수 상위"
AGENT = "에이전트 판단"           # 오케스트레이터가 관찰 유지가 아닌 결정을 내린 거래처 (점수로 넓게 잡고 조사로 걸러낸 결과)
MIN_POOL_FOR_TOP3 = 4            # 후보가 3개 이하면 상위 3개 적중은 비교 의미 없음


class Account(BaseModel):
    code: str
    customer_type: str
    rank: int                           # 사각지대 목록 순서 (rank_key, 0이 가장 위)
    train_change: float | None = None   # 학습 기간 끝의 계절 보정 매출 지표 변화
    satisfaction: float | None = None   # 진단 회차 척도 답 평균 (무응답이면 없음)
    random_pick: bool = False           # M7 무작위 후보
    orchestrator_pick: bool = False     # 오케스트레이터가 심층 조사로 고름(다음 설문에서 확인, 인터뷰)
    agent_pick: bool = False            # 오케스트레이터가 관찰 유지가 아닌 결정을 내림(처방 확정, 조사, 보류 포함)
    watch: bool = False                 # 관찰 유지
    candidate: bool = False             # 오케스트레이터 후보였음 (점수 상위 또는 무작위)
    interview: bool = False             # 인터뷰, 담당자 연락(방문이나 전화)
    eval_no_response: bool = False      # 평가 회차 무응답
    eval_change: float | None = None    # 평가 기간 계절 보정 매출 지표 변화


class EvalCase(BaseModel):
    """평가 기간에 결과가 적힌 사례 (평가 전용으로 뽑음. 사례집과 따로)."""
    cause_code: str
    customer_type: str
    action_id: str
    result: str
    account: str | None = None          # 사례에 적힌 거래처. AI가 그 거래처에 실제로 낸 처방으로 잰다


def case_key(c: EvalCase) -> str:
    """추천 순서를 찾는 열쇠. 거래처가 적힌 사례는 그 거래처의 처방으로, 아니면 (원인, 유형)으로."""
    return f"{c.cause_code}|{c.customer_type}" + (f"|{c.account}" if c.account else "")


class EvalInput(BaseModel):
    accounts: list[Account]
    cap: int                                         # N (D3 상한)
    metric_drop: float = 0.10
    cases: list[EvalCase] = []
    rankings: dict[str, dict[str, list[str]]] = {}   # 방법(AI, 규칙 기반) → "원인|유형" → 추천 액션 순서
    pools: dict[str, int] = {}                       # "원인|유형" → 후보 액션 수 (AI와 규칙 기반의 후보)
    random_pools: dict[str, list[str]] = {}          # "원인|유형" → 무작위가 고르는 액션들 (고객 유형에 맞는 액션)
    prescribed: dict[str, dict[str, list[str]]] = {}  # 방법(AI, 규칙 기반) → 거래처 → 처방 원인 코드
    eval_causes: dict[str, list[str]] = {}           # 거래처 → 평가 회차 응답에서 나온 원인 코드
    type_codes: dict[str, list[str]] = {}            # 고객 유형 → 그 유형에 쓰는 원인 코드 (무작위 원인)


def frac(hit: float, n: int, unit: str = "곳") -> dict:
    """비율에는 늘 건수를 붙인다."""
    rate = (hit / n) if n else None
    return {"hit": hit, "n": n, "rate": rate, "small": n < SMALL_SAMPLE,
            "text": (f"{hit:g}/{n}{unit}" + (f" ({rate * 100:.0f}%)" if rate is not None else "")) if n else "해당 없음"}


def positive(a: Account, drop: float) -> bool:
    return a.eval_no_response or (a.eval_change is not None and a.eval_change <= -drop)


def selection(inp: EvalInput) -> dict:
    drop = inp.metric_drop
    hidden = [a for a in inp.accounts if a.train_change is None or a.train_change > -drop]
    known = [a for a in inp.accounts if a.train_change is not None and a.train_change <= -drop]
    pos = {a.code for a in hidden if positive(a, drop)}
    n = inp.cap

    def score(picked: list[Account]) -> dict:
        codes = [a.code for a in picked]
        hits = [c for c in codes if c in pos]
        return {"picked": codes, "hits": hits, "precision": frac(len(hits), len(codes)),
                "recall": frac(len(hits), len(pos))}

    ranked_sat = sorted([a for a in hidden if a.satisfaction is not None], key=lambda a: (a.satisfaction, a.code))

    def random_at(k: int) -> dict:
        exp = (len(pos) / len(hidden) * k) if hidden else 0.0
        return {"picked": [], "hits": [], "precision": frac(round(exp, 2), k), "recall": frac(round(exp, 2), len(pos)),
                "note": f"기대값: 숨은 문제 평가 대상에서 {k}곳을 무작위로 고를 때"}

    blind = sorted(hidden, key=lambda a: a.rank)[:n]
    sat = ranked_sat[:n]
    orch = [a for a in hidden if a.orchestrator_pick]
    rnd = random_at(n)
    agent = [a for a in hidden if a.agent_pick]
    k = len(agent)
    m7 = [a for a in hidden if a.random_pick]
    unranked = sorted(a.code for a in hidden if a.satisfaction is None)
    unranked_pos = sorted(set(unranked) & pos)
    out = {"pool": len(hidden), "positives": sorted(pos), "positives_n": len(pos), "n": n,
           "methods": {BLIND: score(blind), SATISFACTION: score(sat), RANDOM: rnd, ORCH: score(orch)},
           "m7_random": score(m7),
           "satisfaction_unranked": unranked,
           # 에이전트 판단: 같은 수(k곳)로 비교 기준을 다시 잼
           "agent": {"k": k, "agent": score(agent), SATISFACTION: score(ranked_sat[:k]), RANDOM: random_at(k)},
           # 설문 만족도 순으로는 아예 볼 수 없는 정답 거래처(진단 회차 무응답). 설문 점수만 보는 방식이 놓치는 곳
           "unranked_positives": {"codes": unranked_pos, "rate": frac(len(unranked_pos), len(pos)),
                                  "blind_caught": sorted(set(unranked_pos) & {a.code for a in blind}),
                                  "agent_caught": sorted(set(unranked_pos) & {a.code for a in agent})}}
    cont = [a.code for a in known if a.eval_change is not None and a.eval_change <= -drop]
    out["known"] = {"n": len(known), "continued": sorted(cont), "rate": frac(len(cont), len(known)),
                    "no_eval_metric": sorted(a.code for a in known if a.eval_change is None)}
    return out


def rx_hits(inp: EvalInput) -> dict:
    cases = [c for c in inp.cases if c.result == "성공"]
    out: dict[str, Any] = {"cases": len(cases), "methods": {}, "pools": {}}
    for m in (AI, RULE):
        top1 = top3 = 0
        rows = []
        for c in cases:
            key = case_key(c)
            r = inp.rankings.get(m, {}).get(key, [])
            h1, h3 = bool(r[:1]) and r[0] == c.action_id, c.action_id in r[:3]
            top1 += h1
            top3 += h3
            rows.append({"case": key, "action": c.action_id, "ranking": r[:3], "top1": h1, "top3": h3})
        meaningful = [r for r, c in zip(rows, cases) if inp.pools.get(case_key(c), 0) >= MIN_POOL_FOR_TOP3]
        for r, c in zip(rows, cases):
            r["top3_meaningful"] = inp.pools.get(case_key(c), 0) >= MIN_POOL_FOR_TOP3
        out["methods"][m] = {"top1": frac(top1, len(cases), "건"), "top3": frac(top3, len(cases), "건"), "rows": rows,
                             # 후보가 3개 이하인 원인 코드는 상위 3개면 거의 다 맞으므로 빼고 셈
                             "top3_meaningful": frac(sum(r["top3"] for r in meaningful), len(meaningful), "건"),
                             "top3_excluded": len(cases) - len(meaningful)}
    e1 = e3 = 0.0
    for c in cases:
        key = case_key(c)
        pool = inp.random_pools.get(key, [])
        if c.action_id in pool and pool:
            e1 += 1 / len(pool)
            e3 += min(3, len(pool)) / len(pool)
    em3, nm = 0.0, 0
    for c in cases:
        key = case_key(c)
        pool = inp.random_pools.get(key, [])
        if inp.pools.get(key, 0) >= MIN_POOL_FOR_TOP3:
            nm += 1
            if c.action_id in pool and pool:
                em3 += min(3, len(pool)) / len(pool)
    out["methods"][RANDOM] = {"top1": frac(round(e1, 2), len(cases), "건"), "top3": frac(round(e3, 2), len(cases), "건"),
                              "top3_meaningful": frac(round(em3, 2), nm, "건"), "top3_excluded": len(cases) - nm,
                              "note": "기대값: 고객 유형에 맞는 액션 중 무작위"}
    out["pools"] = {case_key(c): inp.pools.get(case_key(c), 0) for c in cases}
    return out


def cause_hits(inp: EvalInput) -> dict:
    """원인 적중. 평가 대상은 AI가 처방한 거래처 중 평가 회차 응답에서 원인 코드가 나온 곳."""
    ai = inp.prescribed.get(AI, {})
    targets = [t for t in ai if inp.eval_causes.get(t)]
    out: dict[str, Any] = {"evaluable": len(targets), "targets": targets, "methods": {}}
    for m in (AI, RULE):
        pres = inp.prescribed.get(m, {})
        hits = [t for t in targets if set(pres.get(t, [])) & set(inp.eval_causes[t])]
        out["methods"][m] = {"hit": frac(len(hits), len(targets)), "hits": hits}
    exp = 0.0
    types = {a.code: a.customer_type for a in inp.accounts}
    for t in targets:
        codes = inp.type_codes.get(types.get(t, ""), [])
        if codes:
            exp += len(set(codes) & set(inp.eval_causes[t])) / len(codes)
    out["methods"][RANDOM] = {"hit": frac(round(exp, 2), len(targets)), "note": "기대값: 그 고객 유형의 원인 코드 중 무작위"}
    return out


def others(inp: EvalInput) -> dict:
    top = [a for a in inp.accounts if a.candidate and not a.random_pick]
    rnd = [a for a in inp.accounts if a.candidate and a.random_pick]
    return {"watch_top": frac(sum(a.watch for a in top), len(top)), "watch_random": frac(sum(a.watch for a in rnd), len(rnd)),
            "interviews": sum(a.interview for a in inp.accounts),
            "interview_codes": sorted(a.code for a in inp.accounts if a.interview)}


def evaluate_all(inp: EvalInput) -> dict:
    return {"selection": selection(inp), "rx": rx_hits(inp), "cause": cause_hits(inp), "others": others(inp)}


FALLBACK = "규칙 대체로 낸 결과"
# 슬라이드 행마다 어느 단계의 LLM 판단에 기대는가 (규칙 대체 표시를 붙일 때 쓴다)
ROW_DEPENDS = ("", "agent", "agent", "rx", "rx", "cause")


SETTING = "규칙 모드로 낸 결과(설정)"
_SETTING_TEXT = ("오케스트레이터를 규칙 모드로 돌림", "처방 고르기(M9)를 규칙으로 돌림")


def is_setting(f: dict) -> bool:
    """실패해서 대신한 것이 아니라 설정으로 규칙 모드를 고른 것(시연용 가상 모델 등). 11/21 전 기록은 글로 가린다."""
    return f.get("kind") == "setting" or str(f.get("text") or "").startswith(_SETTING_TEXT)


def mark_fallbacks(rows: list[dict], fallbacks: list[dict]) -> list[dict]:
    """어떤 단계든 실패해서 규칙으로 대신 돌았으면 그 단계에 기대는 행의 항목 끝에 '규칙 대체로 낸 결과'를, 설정으로 규칙 모드를
    골랐으면 '규칙 모드로 낸 결과(설정)'를 붙인다. 이미 붙은 표시는 지우고 다시 붙인다(저장된 표를 화면에서 다시 표시할 때)."""
    fail = {r for f in fallbacks or [] if not is_setting(f) for r in f.get("rows") or []}
    sett = {r for f in fallbacks or [] if is_setting(f) for r in f.get("rows") or []}
    for row, dep in zip(rows, ROW_DEPENDS):
        label = row["항목"].replace(f" · {FALLBACK}", "").replace(f" · {SETTING}", "")
        if dep and dep in fail:
            label += f" · {FALLBACK}"
        elif dep and dep in sett:
            label += f" · {SETTING}"
        row["항목"] = label
    return rows


def fallback_notes(fallbacks: list[dict]) -> list[str]:
    """실패해서 규칙으로 대신한 것만(빨간 표시)."""
    return [f"{FALLBACK}: {f['text']}" for f in fallbacks or [] if not is_setting(f)]


def setting_notes(fallbacks: list[dict]) -> list[str]:
    """설정으로 규칙 모드를 고른 것(회색 안내)."""
    return [f"{SETTING}: {f['text']}" for f in fallbacks or [] if is_setting(f)]


def slide_table(rep: dict) -> list[dict]:
    """발표 슬라이드에 그대로 옮길 표 한 장. 비교 기준은 행마다 이름을 적는다(고객 선별은 설문 만족도 낮은 순, 처방은 규칙 기반).
    칸마다 건수와 비율."""
    sel, rx, cause = rep["selection"], rep["rx"], rep["cause"]
    sm, ag, un = sel["methods"], sel["agent"], sel["unranked_positives"]

    def pr(m: dict) -> str:
        return f"정밀도 {m['precision']['text']} · 재현율 {m['recall']['text']}"

    def top3(m: dict) -> str:
        t, ex = m["top3_meaningful"], m["top3_excluded"]
        return (t["text"] if t["n"] else "비교 의미 없음") + (f" · 후보 3개 이하 {ex}건 뺌" if ex else "")

    pos = f"정답 {sel['positives_n']}곳 (학습 기간 끝에 하락 없던 {sel['pool']}곳 중)"
    rows = [
        {"항목": f"숨은 문제 찾기 · 사각지대 점수 상위 {sel['n']}곳 (코드 순위)", "우리 방식": pr(sm[BLIND]),
         "비교 기준": SATISFACTION, "비교 기준 값": pr(sm[SATISFACTION]), "무작위": pr(sm[RANDOM]), "평가 건수": pos},
        {"항목": f"숨은 문제 찾기 · 에이전트 판단 {ag['k']}곳 (관찰 유지가 아닌 결정)", "우리 방식": pr(ag["agent"]),
         "비교 기준": f"{SATISFACTION} {ag['k']}곳", "비교 기준 값": pr(ag[SATISFACTION]), "무작위": pr(ag[RANDOM]),
         "평가 건수": pos},
        {"항목": "설문 만족도 순으로는 볼 수 없는 정답 거래처 (진단 회차 무응답)",
         "우리 방식": f"점수 상위 {len(un['blind_caught'])}/{len(un['codes'])}곳 · 에이전트 판단 "
                     f"{len(un['agent_caught'])}/{len(un['codes'])}곳 잡음",
         "비교 기준": SATISFACTION, "비교 기준 값": f"순위에 못 올림 {un['rate']['text']} (0곳 잡음)", "무작위": "",
         "평가 건수": f"정답 {sel['positives_n']}곳"},
        {"항목": "처방 적중 · 첫 번째 추천", "우리 방식": rx["methods"][AI]["top1"]["text"], "비교 기준": RULE,
         "비교 기준 값": rx["methods"][RULE]["top1"]["text"], "무작위": rx["methods"][RANDOM]["top1"]["text"],
         "평가 건수": f"성공 사례 {rx['cases']}건"},
        {"항목": "처방 적중 · 상위 3개 (후보 4개 이상인 원인 코드만)", "우리 방식": top3(rx["methods"][AI]),
         "비교 기준": RULE, "비교 기준 값": top3(rx["methods"][RULE]), "무작위": top3(rx["methods"][RANDOM]),
         "평가 건수": f"성공 사례 {rx['cases']}건"},
        {"항목": "원인 적중 · 처방한 원인이 평가 회차 응답에 나옴", "우리 방식": cause["methods"][AI]["hit"]["text"],
         "비교 기준": RULE, "비교 기준 값": cause["methods"][RULE]["hit"]["text"],
         "무작위": cause["methods"][RANDOM]["hit"]["text"], "평가 건수": f"{cause['evaluable']}곳"},
    ]
    return mark_fallbacks(rows, rep.get("fallbacks") or [])


# --------------------------------------------------------------------------- 평가 입력 만들기 (파이프라인에서)


# 평가 전용 자료의 이름은 state.machine.EVAL_ONLY_KEYS (평가 단계만 읽는다. 앞 단계가 읽으면 오류)


_ACCOUNT = re.compile(r"\b[A-Z]-\d{2,3}\b")


def synth_evidence(rows: list[dict], cause: str, ctype: str, eval_rounds: set[str], n: int = 5) -> list[dict]:
    """거래처가 적히지 않은 평가 사례의 가상 대상에 줄 근거. 학습 기간 원인 코딩 결과에서 같은 고객 유형, 같은 원인 코드가
    붙은 응답을 고객이 겹치지 않게 앞에서부터 n개(3~5개). 평가 기간 회차는 쓰지 않는다. 근거가 없으면 AI 처방 고르기가
    늘 검사에 걸려 기본 템플릿이 되어 AI와 규칙의 차이가 안 보이던 일 때문(11/20)."""
    pool = [r for r in rows if str(r.get("round")) not in eval_rounds and r.get("customer_type") == ctype
            and any(c.get("code") == cause for c in r.get("codes") or [])]
    pool.sort(key=lambda r: (str(r.get("customer_code")), str(r.get("item_id"))))
    first, rest, seen = [], [], set()
    for r in pool:
        (rest if r.get("customer_code") in seen else first).append(r)
        seen.add(r.get("customer_code"))
    return [{"id": r["item_id"], "source": "설문 응답", "text": r.get("text") or ""} for r in (first + rest)[:n]]


def account_of(summary: str, quote: str, chunk_text: str, heading: str, known: set[str]) -> str | None:
    """평가 기간 사례가 어느 거래처 이야기인지. 1) 요약이나 인용에 적힌 코드 2) 문서 조각에서 인용 바로 앞에 나온 코드
    3) 조각 제목의 코드. 조각 하나에 사례가 여럿 든 문서에서 제목(첫 사례의 거래처)이 모든 사례에 붙던 일 때문(11/20)."""
    for x in _ACCOUNT.findall(f"{summary or ''} {quote or ''}"):
        if x in known:
            return x
    q = (quote or "").strip()
    pos = chunk_text.find(q) if q and chunk_text else -1
    if pos >= 0:
        before = [x for x in _ACCOUNT.findall(chunk_text[:pos]) if x in known]
        if before:
            return before[-1]
    return next((x for x in _ACCOUNT.findall(heading or "") if x in known), None)


def monthly(rows: list[dict], date_field: str, value_fields: tuple[str, ...]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for r in rows:
        code, d = r.get("customer_code"), str(r.get(date_field) or "")[:7]
        v = next((r.get(f) for f in value_fields if r.get(f) not in (None, "")), None)
        if code and d and v is not None:
            out.setdefault(str(code), {}).setdefault(d, 0.0)
            out[str(code)][d] += float(v)
    return out


def eval_changes(train: dict[str, dict[str, float]], ev: dict[str, dict[str, float]], codes: list[str],
                 method: str | None) -> dict[str, float]:
    """평가 기간 매출 지표 변화(계절 보정). 같은 시기 같은 유형 평균 대비: (평가 기간 월평균 ÷ 학습 기간 월평균) ÷ 유형 전체의
    같은 비율 - 1. 전년 같은 달 대비: 평가 기간 합 ÷ 12개월 전 같은 달들의 합 - 1. 평가 기간 기록이 없는 거래처는 0으로 본다
    (거래 끊김)."""
    from axagent.ingest.profile import SEASONAL_YOY

    tmonths = sorted({m for c in codes for m in train.get(c, {})})
    emonths = sorted({m for c in codes for m in ev.get(c, {})})
    if not tmonths or not emonths:
        return {}
    out = {}
    if method == SEASONAL_YOY:
        def back(m: str) -> str:
            return f"{int(m[:4]) - 1:04d}{m[4:]}"
        for c in codes:
            prev = sum(train.get(c, {}).get(back(m), 0.0) for m in emonths)
            if prev > 0:
                out[c] = sum(ev.get(c, {}).get(m, 0.0) for m in emonths) / prev - 1
        return out
    base_tot = sum(train.get(c, {}).get(m, 0.0) for c in codes for m in tmonths) / len(tmonths)
    ev_tot = sum(ev.get(c, {}).get(m, 0.0) for c in codes for m in emonths) / len(emonths)
    if base_tot <= 0 or ev_tot <= 0:
        return {}
    idx = ev_tot / base_tot
    for c in codes:
        b = sum(train.get(c, {}).get(m, 0.0) for m in tmonths) / len(tmonths)
        if b > 0:
            e = sum(ev.get(c, {}).get(m, 0.0) for m in emonths) / len(emonths)
            out[c] = (e / b) / idx - 1
    return out


def satisfaction(rows: list[dict], qtypes: dict[tuple[str, str], str]) -> dict[str, float]:
    """진단 회차 척도 답 평균. 회사가 지금 설문을 보는 방식(만족도 낮은 순)의 기준."""
    by: dict[str, list[float]] = {}
    for r in rows:
        if qtypes.get((str(r["round"]), str(r["question_id"]))) == "척도":
            try:
                by.setdefault(str(r["customer_code"]), []).append(float(str(r.get("answer"))))
            except ValueError:
                continue
    return {c: sum(v) / len(v) for c, v in by.items() if v}



SLIDE_COLS = ("항목", "우리 방식", "비교 기준", "비교 기준 값", "무작위", "평가 건수")


def slide_markdown(rows: list[dict], notes: list[str] | None = None) -> str:
    """슬라이드에 붙일 마크다운 표. 비교 기준 이름은 행마다 적혀 있다. notes는 표 아래 각주(규칙 대체 이유 등)."""
    lines = ["| " + " | ".join(SLIDE_COLS) + " |", "|" + "---|" * len(SLIDE_COLS)]
    lines += ["| " + " | ".join(str(r[c]) for c in SLIDE_COLS) + " |" for r in rows]
    lines += [""] + [f"※ {n}" for n in notes] if notes else []
    return "\n".join(lines)


def slide_csv(rows: list[dict]) -> str:
    import csv
    import io

    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(SLIDE_COLS))
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()
