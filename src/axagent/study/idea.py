"""⑤ 내 아이디어 넣기 (본선 지시문 C-추가 A-14).

담당자의 한두 문장 아이디어를 정리(AI, 구조화 출력) → 계산(코드, 다른 안과 같은 값) → 피드백 카드
(근거 대조·반대 의견·가장 비슷한 AI 안은 코드, 약점·검증 질문·디테일 질문은 AI) → 디테일 답이나 고친 칸으로 다음 버전.
AI는 숫자를 만들지 않는다. 모델이 실패하면 규칙 대체(열쇠말로 구성 요소에 맞춤)와 코드 피드백만.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from pydantic import BaseModel

from axagent.boundary.quoting import quote, with_data_rule
from axagent.study import assets as A
from axagent.study import plans as P

UNSET = "정해지지 않음"
FIELDS = ("타깃", "메시지", "채널", "참여 방식", "예산 규모", "희망 일정")
EXAMPLE = "연말에 서점에서 인스탁스로 찍고 바로 편지에 붙여 선물하는 팝업"
MENTOR_EXAMPLE = "연말 모임에서 써 보는 인스탁스 체험단"     # 예시 아이디어(예시 버튼)
KEYWORDS = {   # 규칙 대체: 열쇠말 → 구성 요소
    "팝업": "팝업 체험", "체험단": "체험단", "공모전": "사진 공모전", "선물 이벤트": "선물 이벤트", "무료 체험": "무료 체험", "워크숍": "워크숍",
    "인스타": "SNS 광고", "유튜브": "유튜브·숏폼 광고", "숏폼": "유튜브·숏폼 광고", "검색": "포털 검색 광고", "블로그": "블로그·커뮤니티 후기",
    "후기": "블로그·커뮤니티 후기", "크리에이터": "셀럽·크리에이터 콘텐츠", "셀럽": "셀럽·크리에이터 콘텐츠", "매장": "매장·판매처 진열",
    "진열": "매장·판매처 진열", "자사몰": "자사몰 기획전", "기획전": "자사몰 기획전",
}
PLACES = ("서점", "백화점", "사진관", "쇼핑몰", "마트", "공연장", "카페")


class IdeaParse(BaseModel):
    target: str
    message: str
    channels: list[str]
    participation: str
    scale: str
    schedule: str
    outside: list[str]


class IdeaWeak(BaseModel):
    text: str
    evidence: str


class IdeaQ(BaseModel):
    text: str
    qtype: str
    options: list[str]
    why: str


class IdeaFeedback(BaseModel):
    weaknesses: list[IdeaWeak]
    verify_questions: list[IdeaQ]
    detail_questions: list[str]


PARSE_SYSTEM = """너는 마케팅 담당자의 아이디어를 실행안 칸으로 정리한다. 칸: target(고객층 상자 이름, 아래 목록에서), message(메시지 한 문장),
channels(아래 채널 목록에서), participation(아래 참여 방식 목록에서 하나), scale(소, 중, 대), schedule(희망 일정 글), outside(목록에 없는 요소).
아이디어에 없는 칸은 지어내지 말고 빈 값으로 둔다. 목록에 없는 장소나 방식은 outside에 그대로 적는다. 숫자를 만들지 않는다."""

FEEDBACK_SYSTEM = """너는 담당자 아이디어의 피드백을 쓴다. 숫자와 근거 강도는 코드가 이미 계산했다(facts).
- weaknesses: 약점 셋 이하. 약점마다 evidence에 facts의 근거 ID나 가정 이름을 꼭 하나 적는다. 숫자를 새로 만들지 않는다.
- verify_questions: 약점을 다음 주 설문으로 확인할 문항 한두 개(해요체, 40자 안, 객관식, 보기 같은 끝맺음).
- detail_questions: 비어 있거나 약한 칸을 채우려고 담당자에게 되묻는 질문 둘이나 셋(예 '팝업 장소와 기간은 어떻게 생각하시나요?')."""


def options(m: dict, cfg: dict, role: str = "브랜딩 마케터") -> dict:
    comps = A.components(cfg["business"], role)
    return {"targets": [b["key"] for b in m["map"]["boxes"]], "channels": [c["name"] for c in comps if c["kind"] == "채널"],
            "participation": [c["name"] for c in comps if c["kind"] == "참여 방식"]}


def rule_parse(text: str, m: dict, cfg: dict, role: str = "브랜딩 마케터") -> dict:
    """규칙 대체: 열쇠말로 구성 요소에 맞춤. 없는 칸은 비움."""
    opt = options(m, cfg, role)
    found = []
    for k, v in KEYWORDS.items():
        if k in text and v not in found:
            found.append(v)
    chans = [x for x in found if x in opt["channels"]]
    parts = [x for x in found if x in opt["participation"]]
    target = ""
    purpose = "선물용" if "선물" in text else ("본인용" if any(w in text for w in ("내가 쓸", "본인", "나를 위한")) else "")
    if purpose:
        target = next((t for t in m["map"]["targets"] if t.endswith(purpose)), "")
    scale = next((s for s in P.SCALES if f"{s} 규모" in text or f"예산 {s}" in text), "")
    sched = next((w for w in ("연말", "크리스마스", "12월", "송년") if w in text), "")
    msg = ""
    if "인스탁스" in text:
        msg = re.split(r"(?:하는|팝업|이벤트|체험)", text)[0].strip()
    outside = [p for p in PLACES if p in text]
    return {"target": target, "message": msg, "channels": chans, "participation": parts[0] if parts else "", "scale": scale,
            "schedule": sched, "outside": outside}


def parse(llm, text: str, m: dict, cfg: dict, role: str = "브랜딩 마케터", study_id: str = "") -> tuple[dict, str]:
    """정리(AI, study_idea). 코드가 상자와 요소가 실제로 있는지 확인하고, 없는 것은 목록 밖 요소로 옮긴다."""
    opt = options(m, cfg, role)
    method = "규칙 대체(열쇠말)"
    raw = None
    if llm is not None:
        try:
            user = (f"고객층 상자: {', '.join(opt['targets'])}\n채널: {', '.join(opt['channels'])}\n참여 방식: {', '.join(opt['participation'])}\n\n"
                    + quote(text, "idea"))
            out = llm.structured(IdeaParse, system=with_data_rule(PARSE_SYSTEM), user=user, task="study_idea", run_id=f"study:{study_id}")
            raw = out.model_dump()
            from axagent.study.ai import used_model

            method = f"AI 정리 · {used_model(llm, 'study_idea')}"
        except Exception:  # noqa: BLE001
            raw = None
    if raw is None:
        raw = rule_parse(text, m, cfg, role)
    return verify(raw, opt), method


def verify(raw: dict, opt: dict) -> dict:
    out = {"target": raw.get("target") if raw.get("target") in opt["targets"] else "",
           "message": (raw.get("message") or "").strip(), "channels": [c for c in raw.get("channels", []) if c in opt["channels"]],
           "participation": raw.get("participation") if raw.get("participation") in opt["participation"] else "",
           "scale": raw.get("scale") if raw.get("scale") in P.SCALES else "", "schedule": (raw.get("schedule") or "").strip()}
    outside = list(raw.get("outside") or [])
    outside += [c for c in raw.get("channels", []) if c not in opt["channels"]]
    if raw.get("participation") and raw.get("participation") not in opt["participation"]:
        outside.append(raw["participation"])
    if raw.get("target") and raw.get("target") not in opt["targets"]:
        outside.append(f"상자 '{raw['target']}'")
    out["outside"] = list(dict.fromkeys(x for x in outside if x))
    return out


def as_plan(f: dict, m: dict, cfg: dict, role: str, over: dict | None = None) -> dict:
    """다른 안과 같은 값을 코드로. 비어 있는 칸은 계산에서 빼고 '정해지지 않음'으로 남긴다(규모가 비면 계산은 중 규모로 하고 표시)."""
    msg = {"text": f["message"], "author": "담당자 안", "basis": [], "quote_id": None, "n_basis": 0} if f["message"] else None
    p = P.compute({"target": f["target"], "message": msg, "channels": f["channels"], "participation": f["participation"] or None,
                   "scale": f["scale"] or "중", "role": role, "origin": "담당자 안"}, m, cfg, over=over)
    p["unset"] = [k for k, v in (("타깃", f["target"]), ("메시지", f["message"]), ("채널", f["channels"]), ("참여 방식", f["participation"]),
                                 ("예산 규모", f["scale"]), ("희망 일정", f["schedule"])) if not v]
    p["outside"] = f["outside"]
    if f["outside"]:
        p["risks"] = p["risks"] + [f"목록 밖 요소 {', '.join(f['outside'])} · 가정값 표에 단가를 넣어 주세요"]
    return p


def evidence_check(p: dict, m: dict) -> list[dict]:
    """근거 대조(코드): 요소마다 근거 있음, 엇갈림, 없음과 응답 ID."""
    out = []
    box = next((b for b in m["map"]["boxes"] if b["key"] == p["target"]), None)
    if box is None:
        out.append({"field": "타깃", "state": "없음", "why": UNSET, "ids": []})
    else:
        st = "근거 있음" if p["evidence"]["타깃"] == "확인" else "엇갈림"
        out.append({"field": "타깃", "state": st, "why": f"비노출 {box['n_u']}명, 상기율 구간 반폭" + (" 15%p 넘음" if st == "엇갈림" else " 안"),
                    "ids": box["ids"][:10]})
    tp = m["segment_touchpoints"].get(p["target"]) or []
    comps = {c["name"]: c for c in A.components(m.get("business", "인스탁스"))}
    for ch in p["channels"] or [None]:
        if ch is None:
            out.append({"field": "채널", "state": "없음", "why": UNSET, "ids": []})
            continue
        rows = [r for r in tp if r["option"] in comps[ch]["touchpoints"]]
        if not rows:
            out.append({"field": f"채널 {ch}", "state": "없음", "why": "이 타깃의 정보 접점 응답 없음", "ids": []})
            continue
        r = max(rows, key=lambda x: x["p"] or 0)
        top3 = sorted(tp, key=lambda x: -(x["p"] or 0))[:3]
        st = "근거 있음" if r in top3 else "엇갈림"
        out.append({"field": f"채널 {ch}", "state": st, "why": f"정보 접점 '{r['option']}' {round((r['p'] or 0) * 100)}%"
                    + ("(상위 셋 안)" if st == "근거 있음" else "(상위 셋 밖)"), "ids": r["ids"][:10]})
    part = p.get("participation")
    if not part:
        out.append({"field": "참여 방식", "state": "없음", "why": UNSET, "ids": []})
    else:
        ev = comps.get(part, {}).get("evidence_option") or ""
        rows = (m.get("box_branch", {}).get(p["target"], {}) or {}).get("N2") or m["branch"].get("N2", [])
        opt = ev.split(":", 1)[1] if ":" in ev else None
        r = next((x for x in rows if x["option"] == opt), None)
        if r is None:
            out.append({"field": "참여 방식", "state": "없음", "why": "사 볼 조건 문항에 없는 방식", "ids": []})
        else:
            med = sorted(x["p"] or 0 for x in rows)[len(rows) // 2] if rows else 0
            st = "근거 있음" if (r["p"] or 0) >= med and r["num"] >= 10 else "엇갈림"
            out.append({"field": "참여 방식", "state": st, "why": f"사 볼 조건 '{opt}' {round((r['p'] or 0) * 100)}%({r['num']}/{r['den']})",
                        "ids": r["ids"][:10]})
    out.append({"field": "메시지", "state": "없음" if not p.get("message") else "엇갈림",
                "why": UNSET if not p.get("message") else "담당자 문장이라 바탕 고객 답 없음(판단 보류)", "ids": []})
    return out


def opposition(p: dict, m: dict, resps: dict[str, dict]) -> dict:
    """반대 의견(코드): 그 타깃 상자에서 14번 1~2점 응답자의 답, 관련 장벽 응답."""
    box = next((b for b in m["map"]["boxes"] if b["key"] == p["target"]), None)
    if box is None:
        return {"against": [], "barriers": []}
    ids = set(box["ids"])
    against = [{"id": i, "text": resps[i]["answers"].get("Q11", ""), "q14": resps[i]["answers"].get("Q14")}
               for i in sorted(ids) if i in resps and str(resps[i]["answers"].get("Q14")) in ("1", "2")][:2]
    bar = (m.get("box_branch", {}).get(p["target"], {}) or {}).get("N1") or []
    return {"against": against, "barriers": [{"option": r["option"], "p": r["p"], "num": r["num"], "den": r["den"]}
                                             for r in sorted(bar, key=lambda x: -(x["p"] or 0))[:3] if r["option"] != "해당 없음"]}


def similar(p: dict, plans: list[dict]) -> dict | None:
    """가장 비슷한 AI 안(코드): 요소가 가장 많이 겹치는 후보, 다른 칸만 나란히."""
    def score(q: dict) -> int:
        return (q["target"] == p["target"]) * 2 + len(set(q["channels"]) & set(p["channels"])) + (q.get("participation") == p.get("participation")) * 2 \
            + (q["scale"] == p["scale"])
    ai = [q for q in plans if q.get("origin") == "AI 안"]
    if not ai:
        return None
    best = max(ai, key=lambda q: (score(q), -q.get("rank", 99)))
    diff = []
    for k, label in (("target", "타깃"), ("channels", "채널"), ("participation", "참여 방식"), ("scale", "예산 규모"), ("cost", "예산")):
        if best.get(k) != p.get(k):
            diff.append({"field": label, "mine": p.get(k), "ai": best.get(k)})
    return {"pid": best.get("pid"), "score": score(best), "diff": diff}


def feedback(llm, p: dict, ev: list[dict], m: dict, study_id: str = "") -> tuple[dict, str]:
    """약점(근거 ID나 가정 이름이 없으면 코드가 뺌), 검증 질문, 디테일 질문(AI). 실패하면 빈 목록(코드 피드백만)."""
    from axagent.study.ai import numbers

    allowed = {f"B-{b['key']}" for b in m["map"]["boxes"]} | {f"N2-{r['option']}" for r in m["branch"].get("N2", [])}
    allowed |= {f"A-{k}" for k in A.assumptions()} | {f"A-단가:{c['name']}" for c in A.components(m.get("business", "인스탁스"))}
    allowed |= {f"A-참여율:{c['name']}" for c in A.components(m.get("business", "인스탁스")) if c["rate"] is not None}
    facts = {"plan": {k: p.get(k) for k in ("target", "channels", "participation", "scale")}, "evidence": p["evidence"],
             "cost_만원": round(p["cost"] / 1e4), "unset": p.get("unset", []), "outside": p.get("outside", []),
             "evidence_check": [{k: e[k] for k in ("field", "state")} for e in ev], "allowed_ids": sorted(allowed)}
    # C-추가9: 응답 수가 든 설명(why)은 넣지 않는다. 시연 중 응답 한 건이 더해져도 같은 사실 묶음(캐시 키)이 되게
    if llm is None:
        return {"weaknesses": [], "verify_questions": [], "detail_questions": [], "dropped": 0}, "규칙 대체(코드 피드백만)"
    try:
        out = llm.structured(IdeaFeedback, system=FEEDBACK_SYSTEM, user=json.dumps(facts, ensure_ascii=False), task="study_idea",
                             run_id=f"study:{study_id}")
    except Exception:  # noqa: BLE001
        return {"weaknesses": [], "verify_questions": [], "detail_questions": [], "dropped": 0}, "규칙 대체(모델 실패, 코드 피드백만)"
    ftxt = json.dumps(facts, ensure_ascii=False)
    weak = [w.model_dump() for w in out.weaknesses[:3] if w.evidence in allowed and not (numbers(w.text) - numbers(ftxt))]
    from axagent.study.ai import used_model

    return {"weaknesses": weak, "verify_questions": [q.model_dump() for q in out.verify_questions[:2]],
            "detail_questions": [q for q in out.detail_questions[:3] if q.strip()], "dropped": len(out.weaknesses[:3]) - len(weak),
            "model": used_model(llm, "study_idea")}, "AI 피드백"


def step(ss, study_id: str, text: str, m: dict, cfg: dict, plans: list[dict], *, llm=None, role: str = "브랜딩 마케터",
         fields: dict | None = None, answers: dict | None = None, now: float | None = None, by: str = "담당자",
         answer_ids: dict | None = None) -> dict:
    """한 버전: 정리(처음이나 디테일 답이 있으면 다시 정리) 또는 고친 칸 → 계산 → 피드백. 버전 기록에 바뀐 칸과 걸린 시간."""
    now = now or time.time()
    hist = ss.history(study_id, "idea")
    prev = hist[-1]["data"] if hist else None
    if fields is not None:
        f, method = verify(fields, options(m, cfg, role)), "담당자가 칸을 고침"
        f["outside"] = fields.get("outside", f["outside"])
    else:
        body = text + ("\n" + "\n".join(f"{q} {a}" for q, a in (answers or {}).items() if a) if answers else "")
        f, method = parse(llm, body, m, cfg, role, study_id)
        if prev and answers:                         # 디테일 답으로 채운 칸만 바꾸고 나머지는 앞 버전 그대로
            for k, v in prev["fields"].items():
                if not f.get(k) and v:
                    f[k] = v
    p = as_plan(f, m, cfg, role, ss.get_art(study_id, "assumption_override") or {})
    ev = evidence_check(p, m)
    resps = {r["resp_id"]: r for r in ss.responses(study_id)}
    fb, fb_method = feedback(llm, p, ev, m, study_id)
    rec = {"version": len(hist) + 1, "text": text, "answers": answers or {}, "fields": f, "method": method, "fb_method": fb_method,
           "plan": {k: p[k] for k in ("cost", "measure_cost", "evidence", "evidence_score", "risks", "schedule", "flow", "reach", "joined",
                                      "unset", "outside", "channels", "participation", "scale", "target", "measure")},
           "evidence_check": ev, "opposition": opposition(p, m, resps), "similar": similar(p, plans), "feedback": fb, "at": now,
           "elapsed": round(now - prev["at"], 1) if prev else None,
           "detail_ids": {q: list(ids) for q, ids in (answer_ids or {}).items() if ids},
           "options": {q: detail_options(q, f, m) for q in fb.get("detail_questions", [])}}
    rec["loop_seconds"] = rec["elapsed"]          # 피드백 한 바퀴: 앞 버전이 나온 때부터 이 버전이 나올 때까지
    if prev:
        rec["changed"] = [k for k in ("target", "message", "channels", "participation", "scale", "schedule") if prev["fields"].get(k) != f.get(k)]
        rec["delta"] = {"evidence_score": p["evidence_score"] - prev["plan"]["evidence_score"], "cost": p["cost"] - prev["plan"]["cost"],
                        "risks": len(p["risks"]) - len(prev["plan"]["risks"])}
    ss.put(study_id, "idea", rec, by=by, now=now)
    return rec


def to_compare(ss, study_id: str, rec: dict, by: str = "담당자", now: float | None = None) -> str:
    """다듬은 안을 비교표에 '담당자 안'으로. 다른 안과 같은 방식으로 채택, 보류할 수 있다."""
    n = len(ss.history(study_id, "idea_plan")) + 1
    f = rec["fields"]
    pid = f"H{n:02d}"
    ss.put(study_id, "idea_plan", {"pid": pid, "target": f["target"], "message": {"text": f["message"], "author": "담당자 안", "basis": [],
                                                                               "quote_id": None, "n_basis": 0} if f["message"] else None,
                                   "channels": f["channels"], "participation": f["participation"] or None, "scale": f["scale"] or "중",
                                   "role": "브랜딩 마케터", "idea_version": rec["version"]}, by=by, now=now)
    return pid


def send_verify(ss, study_id: str, q: dict, by: str = "담당자", now: float | None = None) -> str:
    """검증 질문을 A 후속 질문 카드로 보낸다."""
    cur = ss.get_art(study_id, "extra_followups") or {"cards": []}
    fid = f"FU-IDEA-{len(cur['cards']) + 1}"
    cur["cards"].append({"fid": fid, "source": "내 아이디어", "source_kind": "내 아이디어 검증", "title": q["text"], "detail": q.get("why", ""),
                         "n": 0, "quotes": [], "type": "문항", "status": "제안", "author": "AI 작성",
                         "question": {"qid": f"FI{len(cur['cards']) + 1}", "text": q["text"], "qtype": q.get("qtype") or "객관식",
                                      "options": q.get("options") or [], "audience": "전원", "condition": [], "source": A.AI, "added": True,
                                      "why": q.get("why", "")},
                         "resolves": "아이디어 약점 확인", "need": P.need_n(), "length": {"max_n": 0, "max_seconds": 0},
                         "why": "내 아이디어 넣기의 검증 질문"})
    ss.put(study_id, "extra_followups", cur, by=by, now=now)
    return fid


def stats(ss, study_id: str) -> dict:
    """측정 숫자 표용: 아이디어 버전 수와 버전 사이 걸린 시간(피드백 한 바퀴)."""
    hist = [h["data"] for h in ss.history(study_id, "idea")]
    return {"versions": len(hist), "elapsed": [h["elapsed"] for h in hist if h.get("elapsed") is not None]}


def detail_options(question: str, f: dict, m: dict) -> list[dict]:
    """디테일 질문의 선택지 둘이나 셋(C-추가6). 코드가 그 타깃 상자의 묶음 상위와 대표 답변에서 뽑고 출처 응답 ID를 붙인다.
    타깃이 정해지지 않았으면 기회 타깃 상자에서."""
    texts = m.get("_texts", {})
    box = next((b for b in m["map"]["boxes"] if b["key"] == f.get("target")), None)
    if any(w in question for w in ("타깃", "누구", "고객층", "대상")):
        out = []
        keys = list(m["map"]["targets"])
        extra = sorted([b for b in m["map"]["boxes"] if b["state"] in ("미경험", "미보유") and b["purpose"] in ("선물용", "본인용")
                        and b["key"] not in keys and b["n_all"]], key=lambda b: -b["share"])
        keys += [b["key"] for b in extra]                         # 기회 타깃이 둘보다 적으면 다른 새 고객 상자(응답 비율 순)
        for key in keys[:3]:
            b = next(x for x in m["map"]["boxes"] if x["key"] == key)
            rep = (b["reps"] or [{}])[0]
            out.append({"text": f"{b['state']} × {b['purpose']} 상자", "quote": rep.get("text", ""), "ids": [i for i in [rep.get("id")] if i] or b["ids"][:1]})
        return out
    if any(w in question for w in ("규모", "예산")):          # 예산 규모는 응답에서 오지 않는 칸이라 선택지 없이 직접 입력
        return []
    ids = set(box["ids"]) if box else set(texts)              # 타깃이 정해지지 않았으면 전체 응답에서
    if any(w in question for w in ("채널", "알릴", "알리")):
        rows = sorted((m["segment_touchpoints"].get(box["key"]) if box else None) or m["touchpoints"], key=lambda r: -(r["p"] or 0))[:3]
        return [{"text": f"{r['option']} 중심으로 알림", "quote": "", "ids": [i for i in r["ids"] if i in ids][:5] or r["ids"][:5]} for r in rows]
    out = []
    asp = m["clusters"]["aspects"]
    want = "나눔" if any(w in question for w in ("메시지", "나누", "문장")) else "순간"
    rows = sorted(asp.get(want, {}).get("rows", []), key=lambda r: -len(ids & set(r["ids"])))
    for r in rows[:3]:
        mine = sorted(ids & set(r["ids"]))
        if not mine:
            continue
        rid = mine[0]
        label = f"{r['name']} 장면" if want == "순간" else f"사진을 {r['name']}"
        out.append({"text": label, "quote": texts.get(rid, ""), "ids": mine[:5]})
    return out


def send_next_survey(ss, study_id: str, q: dict, by: str = "담당자", now: float | None = None) -> dict:
    """검증 질문을 '다음 주 설문으로 보내기': 후속 질문 카드를 만들고 바로 채택해 설문 다음 버전 후보에 넣는다(채택 기록이 남음).
    공개는 ② 검사를 다시 통과해야 한다."""
    fid = send_verify(ss, study_id, q, by=by, now=now)
    card = next(c for c in ss.get_art(study_id, "extra_followups")["cards"] if c["fid"] == fid)
    return P.decide_followup(ss, study_id, card, "채택", by=by, now=now)


# --------------------------------------------------------------------------- 시연용 가상 모델 응답
def fake_parse(system: str, user: str, schema) -> dict:
    """규칙 정리를 흉내(목록은 user 앞부분). 서점 같은 장소는 목록 밖 요소."""
    lines = dict(ln.split(": ", 1) for ln in user.splitlines()[:3] if ": " in ln)
    text = re.sub(r"<[^>]+>", "", user.split("\n\n", 1)[-1])
    targets = lines.get("고객층 상자", "").split(", ")
    found = [v for k, v in KEYWORDS.items() if k in text]
    chans = [c for c in lines.get("채널", "").split(", ") if c in found]
    parts = [c for c in lines.get("참여 방식", "").split(", ") if c in found]
    target = next((t for t in targets if "선물" in text and t.endswith("선물용") and t.startswith("미경험")), "")
    scale = next((s for s in P.SCALES if f"{s} 규모" in text), "")
    sched = next((w for w in ("12월 둘째 주", "12월", "크리스마스", "연말") if w in text), "")
    return {"target": target, "message": "인스탁스로 찍고 바로 편지에 붙여 선물해요" if "편지" in text else "",
            "channels": chans, "participation": parts[0] if parts else "", "scale": scale, "schedule": sched,
            "outside": [p for p in PLACES if p in text]}


def fake_feedback(system: str, user: str, schema) -> dict:
    d = json.loads(user)
    allowed = d["allowed_ids"]
    weak = []
    tgt = d["plan"].get("target")
    if d["evidence"].get("참여 방식") != "확인" and d["plan"].get("participation"):
        weak.append({"text": f"{d['plan']['participation']} 반응 근거가 약함", "evidence": f"N2-{d['plan']['participation']}"
                     if f"N2-{d['plan']['participation']}" in allowed else f"A-참여율:{d['plan']['participation']}"})
    if d.get("outside"):
        weak.append({"text": f"목록 밖 요소({', '.join(d['outside'])})의 비용을 몰라 예산이 가정", "evidence": "A-외부 조사 응답 단가"})
    if not d["plan"].get("channels"):
        weak.append({"text": "알릴 채널이 정해지지 않아 노출을 셀 수 없음", "evidence": f"B-{tgt}" if f"B-{tgt}" in allowed else "A-노출 범위 폭"})
    weak.append({"text": "근거 없는 약점 예시", "evidence": "없는-근거"})
    det = []
    if "타깃" in d.get("unset", []):
        det.append("누구에게 먼저 보여 줄 생각인가요? 고객층 상자 중에서요")
    if d.get("outside") or "희망 일정" in d.get("unset", []):
        det.append("팝업 장소와 기간은 어떻게 생각하시나요?")
    if not d["plan"].get("channels"):
        det.append("팝업을 어떤 채널로 알릴 생각인가요? 인스타그램이나 매장 진열 중에서요")
    if "예산 규모" in d.get("unset", []):
        det.append("예산 규모는 소, 중, 대 중 어느 쪽인가요?")
    return {"weaknesses": weak, "verify_questions": [{"text": "연말 선물에 사진 편지를 넣을 생각이 있나요?", "qtype": "객관식",
                                                      "options": ["넣을 생각 있음", "넣을 생각 없음", "모르겠음"], "why": "편지 선물 장면 확인"}],
            "detail_questions": det[:3] or ["메시지를 한 문장으로 다듬는다면 어떻게 쓰시겠어요?"]}


FAKE = {"IdeaParse": fake_parse, "IdeaFeedback": fake_feedback}
