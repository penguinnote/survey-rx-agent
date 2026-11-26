"""조사 모드 AI 부분 (설계 A-6 5단계, A-8 만드는 방법, A-9 추천 이유, C-추가3 단계별 모델).

AI는 해석 문장, 주관식 묶기, 메시지 후보, 추천 이유, 문항 제안만 한다. 숫자, 표, 비교 문장, 카드 선정은 모두 코드.
모든 AI 출력은 구조화 출력이고 코드 검사를 거친다:
- 입력에 없는 숫자 차단, 인용 원문 확인, 근거 ID 존재와 주인 확인, 비교 표현은 코드 비교 문장이 있을 때만,
  금지 표현(할인 약속 등), 응답과 참고 자료를 한 문장에 섞지 않음. 문장 강도는 인용한 근거 중 가장 약한 것.
- 다른 모델 검토(study_review, 쓴 모델과 다른 모델). 실패하면 규칙 문장만으로 완성.
LLM 모드(AX_STUDY_LLM): cache(기본, 이 DB의 응답 캐시만, 없으면 시연용 가상 모델), demo(가상 모델), real(캐시 먼저, 없으면 실제 모델).
"""

from __future__ import annotations

import copy
import json
import os
import re
from typing import Any

from pydantic import BaseModel

from axagent.boundary.quoting import quote, with_data_rule

STUDY_TASKS = ("study_coding", "study_brand", "study_question", "study_report", "study_message", "study_idea", "study_plan",
               "study_review")
AI_TAG = "AI 작성"
_NUM = re.compile(r"\d+(?:[.,]\d+)?")
_CMP = re.compile(r"(높|낮|많|적|앞서|뒤처|크게|작게)")


# --------------------------------------------------------------------------- LLM
def study_llm(db_path: Any = None, mode: str | None = None):
    """조사 모드 LLM. 캐시 키가 실제 모델 이름으로 맞게 공급자 설정을 openai와 조사 모드 단계 모델로 둔다."""
    import dataclasses

    from axagent.config import Settings
    from axagent.llm import LLM
    from axagent.llm.client import UnavailableProvider, build_llm, build_provider
    from axagent.llm.demo import demo_provider

    mode = (mode or os.getenv("AX_STUDY_LLM") or "cache").strip().lower()
    st = Settings()
    if db_path is not None:
        st = dataclasses.replace(st, db_path=db_path)
    if mode == "demo":
        return LLM(demo_provider(), db_path=st.db_path, cache=False)
    st = dataclasses.replace(st, provider="openai", step_models={**_study_models(), **st.step_models})
    if mode == "real":
        if not os.environ.get("OPENAI_API_KEY"):
            raise RuntimeError("실제 모델 모드인데 OPENAI_API_KEY가 없음")
        real = build_provider(st)
    else:
        real = UnavailableProvider("openai", st.resolved_model, "캐시 재생(실제 모델을 부르지 않음)")
    llm = build_llm(st, provider=real)
    llm.force_cache = True
    if mode == "real":
        llm.fallback_provider = demo_provider()
    else:
        # C-추가9: 캐시 재생은 엄격하게. 캐시에 없으면 가상 모델로 대신하지 않고 오류를 내고, 화면은 저장해 둔 AI 결과(몇 건 기준)를 쓴다
        llm.fallback_provider = None
        llm.strict_cache = True
    return llm


def mode_label(llm) -> str:
    if llm is None:
        return "규칙 대체"
    if getattr(llm, "strict_cache", False):
        return "AI 모드 · 캐시 재생(실제 호출 없음)"
    if getattr(getattr(llm, "provider", None), "name", "") == "demo":
        return "AI 모드 · 시연용 가상 모델"
    return "AI 모드 · 실제 모델"


def signature(p: dict) -> str:
    """실행안 서명(타깃, 채널, 참여 방식, 규모). 응답이 늘어 순위가 바뀌어도 저장해 둔 추천 이유를 같은 안에 붙이려고."""
    return f"{p.get('target')}|{','.join(p.get('channels') or [])}|{p.get('participation')}|{p.get('scale')}"


def _study_models() -> dict[str, str]:
    from axagent.config import STUDY_STEP_MODEL_OPENAI

    return dict(STUDY_STEP_MODEL_OPENAI)


def model_of(llm, task: str) -> str:
    try:
        return llm.resolve(task)[0]
    except Exception:  # noqa: BLE001
        return getattr(getattr(llm, "provider", None), "model", "") or ""


def used_model(llm, task: str) -> str:
    """방금 그 단계에서 실제로 답한 모델(캐시면 캐시를 채운 모델, 대신했으면 가상 모델)."""
    try:
        row = llm._db.execute("SELECT model, cached, provider FROM llm_calls WHERE task=? ORDER BY rowid DESC LIMIT 1", (task,)).fetchone()
        if row:
            return f"{row[0]}" + (" · 캐시" if row[1] else "")
    except Exception:  # noqa: BLE001
        pass
    return model_of(llm, task)


# --------------------------------------------------------------------------- 검사
def numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUM.findall(text or "")}


def check_sentence(s: dict, *, facts_text: str, allowed: dict[str, dict], comparisons: list[dict], guard) -> list[str]:
    """AI 문장 하나의 검사. 문제 목록(비면 통과)."""
    probs = []
    text = s.get("text", "")
    extra = numbers(text) - numbers(facts_text)
    if extra:
        probs.append(f"입력에 없는 숫자 {', '.join(sorted(extra))}")
    ids = [e for e in s.get("evidence", []) if e]
    if not ids:
        probs.append("근거 ID 없음")
    bad = [e for e in ids if e not in allowed]
    if bad:
        probs.append(f"없거나 이 칸의 것이 아닌 근거 ID {', '.join(bad)}")
    kinds = {allowed[e]["kind"] for e in ids if e in allowed}
    if len(kinds) > 1:
        probs.append("응답과 참고 자료(또는 가정)를 한 문장에 섞음")
    if _CMP.search(text) and not any(c["kind"] in ("높음", "낮음") for c in comparisons):
        probs.append("코드 비교 문장 없이 비교 표현")
    if guard is not None:
        probs += [f"금지 표현 '{v.matched}'" for v in guard.check(text) if v.blocks]
    for q in s.get("quotes", []) or []:
        rid, qt = q.get("id"), q.get("text", "")
        src = allowed.get(rid, {}).get("text") or ""
        if qt and qt not in src:
            probs.append(f"인용이 원문과 다름({rid})")
    return probs


def weakest(levels: list[str]) -> str:
    order = {"없음": 0, "판단 보류": 1, "확인": 2}
    return min(levels, key=lambda x: order.get(x, 0)) if levels else "없음"


def _guard():
    from axagent.boundary.guard import Guard
    from axagent.refdata import load_refdata

    return Guard(load_refdata().banned)


# --------------------------------------------------------------------------- 스키마
class ClusterItem(BaseModel):
    id: str
    moment: str
    with_whom: str
    share: str
    quote: str
    new_moment: str


class ClusterBatch(BaseModel):
    items: list[ClusterItem]
    note: str


class FeedbackItem(BaseModel):
    id: str
    good: list[str]
    improve: list[str]
    quote: str


class FeedbackBatch(BaseModel):
    items: list[FeedbackItem]
    note: str


class StudySentence(BaseModel):
    slot: str
    text: str
    evidence: list[str]


class StudySentences(BaseModel):
    sentences: list[StudySentence]


class StudyReviewItem(BaseModel):
    index: int
    ok: bool
    why: str


class StudyReview(BaseModel):
    items: list[StudyReviewItem]


class StudyMessage(BaseModel):
    text: str
    basis: list[str]
    quote_id: str


class StudyMessages(BaseModel):
    items: list[StudyMessage]


class StudyPlanReason(BaseModel):
    pid: str
    text: str
    evidence: list[str]


class StudyPlanReasons(BaseModel):
    items: list[StudyPlanReason]


class StudyQuestion(BaseModel):
    text: str
    qtype: str
    options: list[str]
    why: str
    evidence: list[str]


class StudyBrandGuess(BaseModel):
    term: str
    brand: str
    kind: str
    why: str


class StudyBrandGuesses(BaseModel):
    items: list[StudyBrandGuess]


# --------------------------------------------------------------------------- 주관식 묶기
CLUSTER_SYSTEM = """너는 설문 주관식 답을 묶는다. 질문은 '연말에 누구와 어떤 순간을 사진으로 남기고, 어떻게 나누고 싶나요?'.
답마다 세 측면을 따로 고른다: 순간(moment), 함께하는 사람(with_whom), 나누는 방식(share).
각 측면은 아래 묶음표의 묶음 ID 하나를 고르고, 맞는 것이 없으면 '없음'.
순간이 묶음표에 없지만 뚜렷하면 moment는 '없음'으로 두고 new_moment에 짧은 새 묶음 이름(예 '반려동물과 찍는 연말')을 적는다. 아니면 빈 문자열.
quote에는 고른 묶음의 근거가 되는 구절을 답에서 그대로 옮긴다(글자를 바꾸지 않음). 숫자를 지어내지 않는다."""


def _table_text(clusters: list[dict]) -> str:
    asp = {"순간": "moment", "함께": "with_whom", "나눔": "share"}
    return "\n".join(f"- {asp[c['aspect']]} · {c['cid']} · {c['name']}" for c in clusters)


FEEDBACK_SYSTEM = """너는 행사 참가자 설문의 주관식 답을 묶는다. 질문은 '좋았던 점과 아쉬웠던 점'.
답마다 두 측면을 따로 고른다: 좋았던 점(good), 아쉬운 점(improve).
각 측면은 아래 묶음표의 묶음 ID를 맞는 만큼 모두 고르고(여러 개 가능), 맞는 것이 없으면 빈 목록.
말뜻으로 고른다. 낱말이 같아도 그 측면에 대한 만족이나 불만이 아니면 고르지 않는다.
quote에는 고른 묶음의 근거가 되는 구절을 답에서 그대로 옮긴다(글자를 바꾸지 않음). 고른 묶음이 없으면 빈 문자열. 숫자를 지어내지 않는다."""
def feedback_labels(llm, texts: dict[str, str], book: list[dict], *, run_id: str = "feedback", batch: int = 40) -> dict[str, dict]:
    """주관식 답 AI 묶기(study_coding, 여러 묶음 가능). 묶음표에 없는 ID는 버리고, 인용이 원문에 없으면 그 답은 규칙으로."""
    from axagent.boundary.masker import mask_patterns
    from axagent.study.feedback import rule_label

    asps = list(dict.fromkeys(c["aspect"] for c in book))
    known = {c["cid"]: c["aspect"] for c in book}
    table = "\n".join(f"- {'good' if c['aspect'] == asps[0] else 'improve'} · {c['cid']} · {c['name']}"
                      + (f" · {c['define']}" if c.get("define") else "") for c in book)
    sysmsg = with_data_rule(FEEDBACK_SYSTEM + "\n\n묶음표\n" + table)
    out_labels: dict[str, dict] = {}
    ids = sorted(texts)
    for i in range(0, len(ids), batch):
        part = ids[i:i + batch]
        user = "\n".join(quote(mask_patterns(texts[r], names=False), r) for r in part)
        out = llm.structured(FeedbackBatch, system=sysmsg, user=user, task="study_coding", run_id=run_id)
        got = {x.id: x for x in out.items}
        for r in part:
            x = got.get(r)
            rule = rule_label(texts[r], book)
            pieces = [q.strip() for q in re.split(r"\s+/\s+|;\s*", x.quote if x else "") if q.strip()]   # 여러 구절은 ' / '나 ';'로 이음
            if x is None or any(q not in texts[r] for q in pieces) or (not pieces and (x.good or x.improve)):
                out_labels[r] = {**rule, "_method": "규칙(모델 답 없음이나 인용 불일치)"}
                continue
            out_labels[r] = {asps[0]: [c for c in dict.fromkeys(x.good) if known.get(c) == asps[0]],
                             asps[1]: [c for c in dict.fromkeys(x.improve) if known.get(c) == asps[1]], "_method": "모델"}
    return out_labels


def cluster_labels(llm, texts: dict[str, str], clusters: list[dict], *, study_id: str = "", batch: int = 50
                   ) -> tuple[dict[str, dict], list[dict]]:
    """AI 분류(study_coding). 인용 검사를 못 넘거나 묶음표에 없는 ID면 그 측면은 규칙 분류로 돌아간다."""
    from axagent.boundary.masker import mask_patterns
    from axagent.study.cluster import rule_label

    known = {c["cid"]: c["aspect"] for c in clusters}
    labels: dict[str, dict] = {}
    cands: dict[str, dict] = {}
    ids = sorted(texts)
    sysmsg = with_data_rule(CLUSTER_SYSTEM + "\n\n묶음표\n" + _table_text(clusters))
    for i in range(0, len(ids), batch):
        part = ids[i:i + batch]
        # 익명 설문(이름을 묻지 않음)이라 형태가 분명한 것(전화, 이메일, 주소, 카드번호)만 가린다. 이름 규칙은 '부모님'을 이름으로 가려 뺌
        user = "\n".join(quote(mask_patterns(texts[r], names=False), r) for r in part)
        out = llm.structured(ClusterBatch, system=sysmsg, user=user, task="study_coding", run_id=f"study:{study_id}")
        got = {x.id: x for x in out.items}
        for r in part:
            rule = rule_label(texts[r], clusters)
            x = got.get(r)
            if x is None:
                labels[r] = rule
                continue
            ok_quote = bool(x.quote) and x.quote in texts[r]
            lab = {}
            for asp, val in (("순간", x.moment), ("함께", x.with_whom), ("나눔", x.share)):
                lab[asp] = val if (val == "없음" or known.get(val) == asp) and ok_quote else rule[asp]
            labels[r] = lab
            if x.new_moment.strip() and ok_quote:
                key = "NEW-" + re.sub(r"\s+", "", x.new_moment.strip())[:20]
                d = cands.setdefault(key, {"aspect": "순간", "key": key, "name": x.new_moment.strip(), "ids": []})
                d["ids"].append(r)
    return labels, list(cands.values())


# --------------------------------------------------------------------------- 보고서 해석 문장
REPORT_SYSTEM = """너는 주간 설문 보고서의 해석 문장을 쓴다. 숫자와 비교 문장은 코드가 이미 계산했다.
- 아래 사실(facts)에 있는 숫자만 쓴다. 새 숫자를 만들지 않는다.
- 문장마다 근거 ID(evidence)를 사실의 id에서 고른다. 응답 근거와 참고 자료 근거를 한 문장에 섞지 않는다.
- '높다', '낮다', '많다' 같은 비교는 사실의 비교 문장(comparisons)에 있을 때만 쓴다.
- 할인이나 보상을 약속하지 않는다. 짧은 명사형 문장으로 쓴다. 칸(slot)마다 한두 문장."""


def report_facts(m: dict) -> dict[str, Any]:
    """칸별 사실 묶음. 문장 검사도 이 묶음만 본다(근거 주인)."""
    from axagent.study.report import strength
    from axagent.study.stats import Rate

    facts: dict[str, Any] = {"moments": [], "target": [], "values": [], "touchpoints": []}
    asp = m["clusters"]["aspects"]
    for k, a in asp.items():
        for r in a["rows"][:3]:
            if r["n"]:
                rr = Rate(r["n"], a["n"]).as_dict()
                facts["moments"].append({"id": f"C-{r['cid']}", "kind": "응답", "text": f"{a['name']} '{r['name']}' {r['n']}건(전체 {a['n']}건)",
                                         "strength": strength(rr)})
    for key in m["map"]["targets"][:2]:
        b = next(x for x in m["map"]["boxes"] if x["key"] == key)
        facts["target"].append({"id": f"B-{key}", "kind": "응답", "strength": strength(b["recall"]),
                                "text": f"{b['state']} × {b['purpose']} 상자 응답 비율 {round(b['share'] * 100, 1)}%, 비노출 상기율 "
                                        f"{round((b['recall']['p'] or 0) * 100, 1)}%"})
    for r in sorted(m["values"], key=lambda x: -(x["p"] or 0))[:3]:
        facts["values"].append({"id": f"V-{r['option']}", "kind": "응답", "strength": strength(r),
                                "text": f"끌리는 이유 '{r['option']}' {round((r['p'] or 0) * 100, 1)}%"})
    for r in sorted(m["touchpoints"], key=lambda x: -(x["p"] or 0))[:3]:
        facts["touchpoints"].append({"id": f"T-{r['option']}", "kind": "응답", "strength": strength(r),
                                     "text": f"정보 접점 '{r['option']}' {round((r['p'] or 0) * 100, 1)}%"})
    # 참고 자료는 AI 사실 묶음에 넣지 않는다. 화면과 PDF의 회색 줄(코드)로만 보인다.
    # 응답 캐시와 보고서 산출물에 그 값이 남지 않게(제출 시연DB는 가상 데이터만), 참고 자료 파일이 없는 컴퓨터에서도 캐시 키가 같게.
    return facts


def report_sentences(llm, m: dict, rule: dict) -> tuple[dict, dict]:
    """칸별 AI 해석 문장. 검사를 못 넘은 문장은 빼고, 다른 모델 검토를 못 넘으면 규칙 문장으로."""
    facts = report_facts(m)
    comps = [c for c in m["comparisons"] if c["kind"] in ("높음", "낮음")]
    user = json.dumps({"facts": facts, "comparisons": [c["text"] for c in comps]}, ensure_ascii=False)
    out = llm.structured(StudySentences, system=REPORT_SYSTEM, user=user, task="study_report", run_id=f"study:{m['study_id']}")
    model = used_model(llm, "study_report")
    guard = _guard()
    result: dict[str, list] = {k: list(v) for k, v in rule.items()}
    blocked = 0
    passed: list[dict] = []
    for s in out.sentences:
        allowed = {f["id"]: f for f in facts.get(s.slot, [])}
        if not allowed:
            blocked += 1
            continue
        ftxt = " ".join(f["text"] for f in allowed.values()) + " " + " ".join(c["text"] for c in comps)
        probs = check_sentence(s.model_dump(), facts_text=ftxt, allowed=allowed, comparisons=comps, guard=guard)
        if probs:
            blocked += 1
            continue
        lv = weakest([allowed[e]["strength"] for e in s.evidence if e in allowed])
        kind = allowed[s.evidence[0]]["kind"]
        passed.append({"slot": s.slot, "text": s.text, "kind": kind, "evidence": s.evidence, "author": AI_TAG,
                       "model": model, "checked": True, "strength": lv, "basis_n": m["counts"]["kept"]})
    review = review_sentences(llm, passed, facts, m["study_id"])
    if review is None:
        return result, {"used": False, "method": "규칙 문장(다른 모델 검토 실패)", "blocked": blocked, "model": model}
    ok = [p for p, r in zip(passed, review) if r]
    blocked += len(passed) - len(ok)
    for slot in {p["slot"] for p in ok}:
        result[slot] = [p for p in ok if p["slot"] == slot]
    return result, {"used": bool(ok), "method": f"AI 작성(검사 통과 {len(ok)}문장, 걸린 문장 {blocked})", "blocked": blocked,
                    "model": model, "review_model": used_model(llm, "study_review")}


REVIEW_SYSTEM = """너는 다른 모델이 쓴 보고서 문장을 검토한다. 문장마다 사실(facts)과 맞는지, 사실에 없는 주장이나 과장이 없는지 본다.
맞으면 ok=true, 아니면 ok=false와 짧은 이유."""


def review_sentences(llm, passed: list[dict], facts: dict, study_id: str) -> list[bool] | None:
    if not passed:
        return []
    try:
        user = json.dumps({"facts": facts, "sentences": [{"index": i, "slot": p["slot"], "text": p["text"]} for i, p in enumerate(passed)]},
                          ensure_ascii=False)
        out = llm.structured(StudyReview, system=REVIEW_SYSTEM, user=user, task="study_review", run_id=f"study:{study_id}")
    except Exception:  # noqa: BLE001  검토 실패면 규칙 문장만으로
        return None
    by = {x.index: x.ok for x in out.items}
    return [bool(by.get(i, False)) for i in range(len(passed))]


# --------------------------------------------------------------------------- 메시지 후보
MESSAGE_SYSTEM = """너는 브랜드 마케터를 위해 메시지 후보 3~4개를 쓴다. 고객이 실제로 쓴 답(data)의 장면을 바탕으로 한다.
- 문장마다 '인스탁스'와 사용 장면(연말 모임, 크리스마스, 여행 등)을 넣는다. 한 문장, 해요체, 25자 안팎.
- 숫자, 할인, 보상, 최고·최초 같은 과장을 쓰지 않는다.
- basis에는 바탕이 된 묶음 ID(C-…)를, quote_id에는 바탕이 된 고객 답 ID 하나를 적는다."""


def message_candidates(llm, m: dict, rule_msgs: list[dict]) -> list[dict] | None:
    from axagent.study.report import checks_message

    asp = m["clusters"]["aspects"]
    rows = [r for a in asp.values() for r in a["rows"][:3] if r["n"]]
    cids = {f"C-{r['cid']}": r for r in rows}
    sample = {}
    resp_text = m.get("_texts", {})
    for r in rows:
        for rid in r["ids"][:2]:
            if rid in resp_text:
                sample[rid] = resp_text[rid]
    user = ("묶음\n" + "\n".join(f"- {k} {v['name']} {v['n']}건" for k, v in cids.items()) + "\n\n고객 답\n"
            + "\n".join(quote(t, rid) for rid, t in sample.items()))
    out = llm.structured(StudyMessages, system=with_data_rule(MESSAGE_SYSTEM), user=user, task="study_message",
                         run_id=f"study:{m['study_id']}")
    model = used_model(llm, "study_message")
    res = []
    for i, x in enumerate(out.items[:4], 1):
        probs = checks_message(x.text) + ([f"입력에 없는 숫자"] if numbers(x.text) else [])
        basis = [b for b in x.basis if b in cids]
        if probs or not basis or (x.quote_id and x.quote_id not in sample):
            continue
        n_basis = len(set.intersection(*[set(cids[b]["ids"]) for b in basis])) if basis else 0
        res.append({"mid": f"MSG{i}", "text": x.text, "author": AI_TAG, "model": model, "basis": basis, "quote_id": x.quote_id or None,
                    "n_basis": n_basis, "status": "후보", "problems": [], "basis_n": m["counts"]["kept"]})
    return res if len(res) >= 2 else None


# --------------------------------------------------------------------------- 실행안 추천 이유
PLAN_SYSTEM = """너는 실행안 비교표의 'AI 추천 이유'를 안마다 한 문장 쓴다. 숫자, 근거 강도, 비용은 코드가 이미 계산했다.
사실(facts)에 있는 숫자만 쓰고, 효과를 약속하거나 상기율이 오른다고 단정하지 않는다. evidence에는 사실의 근거 이름을 적는다."""


def plan_reasons(llm, plans: list[dict], study_id: str) -> dict[str, dict]:
    facts = [{"pid": p["pid"], "target": p["target"], "channels": p["channels"], "participation": p.get("participation"),
              "evidence": p["evidence"], "cost_만원": round(p["cost"] / 1e4), "post_n": p["measure"]["post_n"]} for p in plans]
    out = llm.structured(StudyPlanReasons, system=PLAN_SYSTEM, user=json.dumps(facts, ensure_ascii=False), task="study_plan",
                         run_id=f"study:{study_id}")
    model = used_model(llm, "study_plan")
    guard = _guard()
    res = {}
    ftxt = json.dumps(facts, ensure_ascii=False)
    for x in out.items:
        if x.pid not in {p["pid"] for p in plans}:
            continue
        probs = [] if not (numbers(x.text) - numbers(ftxt)) else ["입력에 없는 숫자"]
        probs += [v.matched for v in guard.check(x.text) if v.blocks]
        if not probs:
            res[x.pid] = {"text": x.text, "author": AI_TAG, "model": model}
    return res


# --------------------------------------------------------------------------- 문항 제안
QUESTION_SYSTEM = """너는 설문 문항 하나를 제안한다. 개인 고객이 휴대폰으로 답한다.
- 해요체, 40자 안, 물음표 하나. 객관식이나 모두 고르기. 보기는 같은 끝맺음(명사형)으로, 모두 고르기면 마지막에 '해당 없음'.
- 이름, 연락처 같은 개인정보와 브랜드 이름을 묻지 않는다. why에는 이 문항이 풀 판단 보류를 한 줄로."""


def propose_question(llm, context: str, *, qid: str, cfg: dict, base: list[dict], study_id: str = "",
                     slot: str = "") -> dict | None:
    """AI 문항 제안(study_question). ② 검사(새 검사 포함)를 막힘 없이 넘으면 쓰고, 아니면 None(규칙 문항)."""
    from axagent.study import survey as S
    from axagent.study.assets import AI as AI_SRC

    out = llm.structured(StudyQuestion, system=QUESTION_SYSTEM, user=context, task="study_question", run_id=f"study:{study_id}")
    q = {"qid": qid, "text": out.text.strip(), "qtype": out.qtype if out.qtype in ("객관식", "모두 고르기") else "객관식",
         "options": [o.strip() for o in out.options if o.strip()], "source": AI_SRC, "added": slot != "가치",
         "why": out.why, "evidence": out.evidence, "condition": [], "audience": "전원", "author": AI_TAG,
         "model": used_model(llm, "study_question"), "uses": {"metric": "AI 제안", "roles": ["브랜딩"]}}
    if slot:
        q["slot"] = slot
    trial = [x for x in base if x["qid"] != qid] + [q]
    if any(p["qid"] == qid and p["block"] for p in S.checks(trial, cfg)):
        return None
    return q


# 12번(가치) 다시 제안용 보기 묶음(규칙 대체)
Q12_SETS = [
    ["그 자리에서 바로 나눔", "손에 남는 한 장", "한 장뿐이라 특별함", "꾸미고 붙이기 좋음", "선물로 주기 좋음", "필름 특유의 색감", "기타", "해당 없음"],
    ["찍자마자 볼 수 있음", "사진이 실물로 남음", "모임 분위기가 좋아짐", "선물로 주기 좋음", "꾸미기 재료가 됨", "기타", "해당 없음"],
]


def repropose(q: dict, cfg: dict, llm=None, base: list[dict] | None = None, study_id: str = "") -> dict:
    """AI 문항 다시 제안. 모델이 있으면 study_question, 검사에 막히거나 실패하면 규칙 대체(정해 둔 보기 묶음을 돌림)."""
    if llm is not None and base is not None:
        try:
            ctx = (f"자리: {q.get('slot') or '추가 문항'}. 지금 문항: {q['text']} / 보기: {', '.join(q.get('options', []))}. "
                   f"조사: {cfg.get('product')}, 목적 {cfg.get('purpose')}. 다른 각도로 다시 제안.")
            new = propose_question(llm, ctx, qid=q["qid"], cfg=cfg, base=base, study_id=study_id, slot=q.get("slot", ""))
            if new:
                new.update({k: q[k] for k in ("no", "max_pick", "exclusive") if k in q and k != "exclusive"})
                return new
        except Exception:  # noqa: BLE001
            pass
    q = copy.deepcopy(q)
    if q.get("slot") == "가치":
        cur = q.get("options", [])
        i = next((k for k, s in enumerate(Q12_SETS) if s == cur), -1)
        q["options"] = Q12_SETS[(i + 1) % len(Q12_SETS)]
        q["why"] = "다시 제안(규칙 대체) · 보기 묶음 바꿈"
    return q


# --------------------------------------------------------------------------- 브랜드 후보
BRAND_SYSTEM = """너는 설문 주관식에 나온 낯선 표기가 어떤 브랜드인지 추정한다. 표기마다 brand(브랜드 이름, 모르면 '모름'),
kind(브랜드, 대체재, 모름), why(짧은 이유)를 적는다. 확신이 없으면 '모름'. 사람이 확인한 뒤에만 사전에 들어간다."""


def brand_candidates(llm, terms: list[dict], study_id: str = "") -> list[dict]:
    if not terms:
        return []
    user = "\n".join(quote(f"{t['term']} ({t['n']}건) 예: {' / '.join(t['examples'][:2])}", t["term"]) for t in terms)
    out = llm.structured(StudyBrandGuesses, system=with_data_rule(BRAND_SYSTEM), user=user, task="study_brand",
                         run_id=f"study:{study_id}")
    model = used_model(llm, "study_brand")
    want = {t["term"] for t in terms}
    return [{**x.model_dump(), "author": AI_TAG, "model": model} for x in out.items if x.term in want]


# --------------------------------------------------------------------------- 실행안 한 줄 추천(영감용, C-추가6)
class StudyInspireItem(BaseModel):
    pid: str
    text: str
    quote_id: str


class StudyInspire(BaseModel):
    items: list[StudyInspireItem]


INSPIRE_SYSTEM = """너는 실행안 후보마다 영감용 한 줄 추천을 쓴다. 숫자를 쓰지 않는다. 효과를 약속하지 않는다.
후보의 타깃 고객이 실제로 쓴 답(data) 하나를 quote_id로 골라, 그 장면을 살린 한 줄(해요체, 30자 안팎)을 쓴다."""


def inspire_lines(llm, plans: list[dict], m: dict, study_id: str = "", per_box: int = 4) -> dict[str, dict]:
    """AI 실행안 후보마다 한 줄 추천과 고객 답 인용 하나. 숫자가 있거나 인용 ID가 그 타깃 상자 응답이 아니면 뺀다."""
    texts = m.get("_texts", {})
    boxes = {b["key"]: b for b in m["map"]["boxes"]}
    lines, data = [], {}
    for p in plans:
        b = boxes.get(p["target"])
        if not b:
            continue
        ids = [i for i in b["ids"] if i in texts][:per_box]
        for i in ids:
            data[i] = texts[i]
        lines.append(f"- {p['pid']} · 타깃 {p['target'].replace('|', ' × ')} · 참여 {p.get('participation') or '없음'} · "
                     f"채널 {', '.join(p['channels'])} · 고객 답 ID {', '.join(ids)}")
    if not lines:
        return {}
    user = "후보\n" + "\n".join(lines) + "\n\n고객 답\n" + "\n".join(quote(t, i) for i, t in data.items())
    out = llm.structured(StudyInspire, system=with_data_rule(INSPIRE_SYSTEM), user=user, task="study_plan", run_id=f"study:{study_id}")
    model = used_model(llm, "study_plan")
    guard = _guard()
    res = {}
    by_pid = {p["pid"]: p for p in plans}
    for x in out.items:
        p = by_pid.get(x.pid)
        if not p or numbers(x.text) or x.quote_id not in set(boxes.get(p["target"], {}).get("ids", [])) or x.quote_id not in texts:
            continue
        if any(v.blocks for v in guard.check(x.text)):
            continue
        res[x.pid] = {"text": x.text, "quote_id": x.quote_id, "quote": texts[x.quote_id], "author": AI_TAG, "model": model}
    return res
