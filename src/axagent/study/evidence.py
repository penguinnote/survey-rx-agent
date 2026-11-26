"""근거 서랍 (C-추가24, 시안 evidence_mock). 대시보드 숫자를 누르면 그 숫자의 근거 카드.

카드: 제목(고객층과 지표), 값과 전체 대비 문장, 근거 강도 세 칸과 이유, 구간 막대(값, 95% 구간, 전체 점선),
대표 답변 둘과 반대 답변 하나(비율), 참고 자료(있을 때, 판정에는 쓰지 않음, 문항과 대상 차이), 근거 부족이면 확인 질문, 버튼.

근거 강도(코드): 강함은 응답 100명 이상, 구간 폭 15%p 이하, 주관식과 객관식 일치. 보통은 응답 30~99명이거나 구간 폭 15~25%p이거나
참고 자료와 방향이 엇갈림. 부족은 30명 미만, 전체와 차이 판단 불가, 쏠림, 주관식과 객관식 불일치 중 하나. 가장 약한 기준이 강도를 정한다.
"""

from __future__ import annotations

import math
import time
from collections import Counter
from typing import Any

from axagent.study.stats import Rate

LEVELS = ("부족", "보통", "강함")
OPPOSITE = "필름이 비싸서"          # 반대 방향 묶음(사지 않은 이유 보기)
GIFT_CLUSTER = "S-GIFT"                  # 연말 선물 고려에 대응하는 주관식 묶음(나눔 · 선물·편지에 넣음)


def skewed(shares: list[float], limit: float = 0.75) -> bool:
    """쏠림: 한 접점(또는 보기)이 75%를 넘음."""
    return bool(shares) and max(shares) > limit


def strength(n: int, lo: float | None, hi: float | None, *, undecided: bool, mismatch: bool, skew: bool = False,
             ref_conflict: bool = False, text_match: bool | None = True) -> tuple[str, str]:
    """가장 약한 기준이 강도를 정한다. (강도, 이유 한 줄)
    부족: 30명 미만, 구간 폭 25%p 초과, 전체와 차이 판단 불가, 쏠림, 주관식과 객관식 불일치. 보통: 30~99명, 구간 폭 15%p 초과 25%p 이하,
    참고 자료와 엇갈림. 강함: 그 밖(100명 이상, 폭 15%p 이하). 대응 주관식 묶음이 없으면 '주관식 확인 없음'(등급은 내리지 않음)."""
    width = (hi - lo) if lo is not None and hi is not None else 1.0
    w = round(width * 100, 1)
    weak, mid = [], []
    if n < 30:
        weak.append("30명 미만")
    if w > 25.0:
        weak.append(f"구간 폭 {w:.0f}%p")
    if undecided:
        weak.append("전체와 차이 판단 불가")
    if skew:
        weak.append("접점 쏠림")
    if mismatch:
        weak.append("주관식과 객관식 불일치")
    if weak:
        return "부족", " · ".join(weak)
    if n < 100:
        mid.append(f"응답 {n}명(100명 미만)")
    if w > 15.0:
        mid.append(f"구간 폭 {w:.0f}%p")
    if ref_conflict:
        mid.append("참고 자료와 방향 엇갈림")
    if mid:
        return "보통", " · ".join(mid)
    tail = "주관식과 일치" if text_match else ("주관식 확인 없음" if text_match is False else "")
    return "강함", " · ".join(x for x in (f"응답 {n:,}명", f"구간 폭 {w:.0f}%p", tail) if x)


def _need(p: float, width: float = 0.25) -> int:
    """구간 폭이 width 이하가 되는 응답 수(근사)."""
    p = min(max(p or 0.3, 0.05), 0.95)
    return max(30, math.ceil((2 * 1.96) ** 2 * p * (1 - p) / width ** 2))


def _box_rows(ss, sid: str, m: dict, state: str, purpose: str) -> list[dict]:
    from axagent.study.aggregate import box_of

    return [r for r in ss.responses(sid) if (r.get("stage") or "기준선") != "종료 후" and r["answers"].get("Q3") not in (None, "14세 미만")
            and box_of(r["answers"]) == f"{state}|{purpose}"]


def _check_question(ss, sid: str, q: dict) -> bool:
    """② 검사 통과(막는 것 없음)한 문항만."""
    from axagent.study import survey as S

    v = ss.latest_version(sid)
    base = (v or {}).get("questions") or []
    cfg = ss.get(sid)["config"]
    probs = [p for p in S.checks(base + [q], cfg) if p["block"] and p["qid"] == q["qid"]]
    return not probs


def cap_note(ss, sid: str, q: dict) -> str:
    """넣으면 17문항 상한을 넘는 경로가 있는지(넘으면 다음 회차에 모듈 문항 하나와 바꿈)."""
    from axagent.study import survey as S

    base = (ss.latest_version(sid) or {}).get("questions") or []
    over = [p for p in S.checks(base + [q], ss.get(sid)["config"]) if p["kind"] == "경로별 문항 수"]
    return "17문항 상한을 넘는 경로가 있어 다음 회차에는 모듈 문항 하나와 바꿈" if over else ""


def box_card(ss, sid: str, m: dict, state: str, purpose: str) -> dict[str, Any]:
    """고객층 상자(보유 상태 × 연말 계획)의 '연말 선물 고려' 근거 카드."""
    from axagent.study import survey as S

    box = next((b for b in m["map"]["boxes"] if b["state"] == state and b["purpose"] == purpose), None) or {}
    rows = _box_rows(ss, sid, m, state, purpose)
    g = box.get("gift") or {}                  # 고객층 지도와 같은 값(색과 숫자가 어긋나지 않게)
    num, n = g.get("num", 0), g.get("den", 0)
    rate = {"p": g.get("p"), "lo": g.get("lo"), "hi": g.get("hi")}
    overall = (m["metrics"].get("gift") or {}).get("p")
    p, lo, hi = rate["p"], rate["lo"], rate["hi"]
    if p is None or overall is None:
        cmp_txt, undecided, color = "응답 없음", True, "gray"
    elif lo > overall:
        cmp_txt, undecided, color = f"전체 {overall * 100:.0f}%보다 높음", False, "red"
    elif hi < overall:
        cmp_txt, undecided, color = f"전체 {overall * 100:.0f}%보다 낮음", False, "blue"
    else:
        cmp_txt, undecided, color = "전체와 차이 판단 불가", True, "gray"
    mismatch = any(w["kind"] == "주관식과 객관식 불일치" and state in w.get("title", "") and purpose in w.get("title", "") for w in m["warnings"])
    skew = any(w["kind"] == "접점 쏠림" for w in m["warnings"])
    # 대표 답변: 지표(연말 선물 고려)에 대응하는 주관식 묶음(나눔 · 선물·편지에 넣음)에서 이 고객층의 답 둘, 원문 그대로
    ids = {r["resp_id"] for r in rows}
    by_id = {r["resp_id"]: r for r in rows}
    gift_c = next((c for c in (m["clusters"]["aspects"].get("나눔") or {"rows": []})["rows"] if c["cid"] == GIFT_CLUSTER), None)
    quotes = []
    for rid in (gift_c or {}).get("ids") or []:
        t = (by_id.get(rid) or {}).get("answers", {}).get("Q11", "")
        if rid in ids and t and 8 <= len(t) <= 60:
            quotes.append({"text": t, "id": rid, "cluster": gift_c["name"], "verbatim": t == by_id[rid]["answers"]["Q11"]})
        if len(quotes) == 2:
            break
    text_match = bool(quotes) if gift_c else None
    # 반대 신호: 같은 고객층에서 사지 않은 이유 1위(선택지라 따옴표 없이, 분모를 밝혀서)
    opp = None
    asked = [r for r in rows if r["answers"].get("N1")]
    if asked:
        from collections import Counter as _C

        cnt = _C(x for r in asked for x in (r["answers"].get("N1") or []) if x not in ("해당 없음", "기타"))
        if cnt:
            top, k = cnt.most_common(1)[0]
            r0 = next(r for r in asked if top in (r["answers"].get("N1") or []))
            opp = {"label": top, "id": r0["resp_id"], "share": k / len(asked), "n": k, "den": len(asked),
                   "text": f"반대 신호 · 사지 않은 이유 1위 {top} · 이 질문에 답한 {len(asked)}명 중 {k}명({k / len(asked) * 100:.0f}%)"}
    level, why = strength(n, lo, hi, undecided=undecided, mismatch=mismatch, skew=skew, text_match=text_match)
    refs: list[dict] = []                          # 참고 자료 칸(공개 시연판은 참고 조사 값이 없어 숨김)
    # 근거 부족이면 확인 질문(② 검사를 통과한 규칙 문항, AI 제안은 캐시가 있을 때만 쓰는데 여기선 규칙)
    ask = None
    if level == "부족":
        aud = {"미경험": "인스탁스를 사 본 적 없는 사람", "미보유": "써 봤지만 지금은 없는 사람", "보유·최근 사용": "지금 가지고 있고 자주 쓰는 사람",
               "보유·거의 안 씀": "지금 가지고 있지만 거의 안 쓰는 사람"}.get(state, state)
        q6opt = {"미경험": ["인스탁스를 모름", "알지만 사 본 적 없음"], "미보유": ["사 본 적 있지만 지금은 없음"],
                 "보유·최근 사용": ["지금 가지고 있음"], "보유·거의 안 씀": ["지금 가지고 있음"]}.get(state, [])
        q = {"qid": "FX-BOX", "text": "즉석카메라를 연말 선물로 생각해 본 적이 있나요?" if state != "미보유" else
             "써 본 적이 있는 즉석카메라를 연말 선물로 생각해 본 적이 있나요?", "qtype": "객관식",
             "options": ["있다", "없다", "잘 모르겠다"], "source": "규칙 문항", "audience": aud, "added": True,
             "condition": [{"qid": "Q6", "options": q6opt, "mode": "포함"}] if q6opt else []}
        if _check_question(ss, sid, q):
            need = max(0, _need(p if p is not None else 0.3) - n)
            ask = {"question": q, "need": need, "added_questions": 1, "added_seconds": S.seconds_of("객관식"), "method": "규칙 문항(② 검사 통과)",
                   "cap": cap_note(ss, sid, q)}
    return {"kind": "box", "key": f"{state}|{purpose}", "title": f"{state} × {purpose} · 연말 선물 고려", "metric": "연말 선물 고려",
            "p": p, "lo": lo, "hi": hi, "n": n, "num": num, "overall": overall, "compare": cmp_txt, "color": color,
            "level": level, "why": why, "quotes": quotes, "no_quote": "이 지표와 맞는 주관식 없음" if not quotes else "", "opposite": opp, "refs": refs,
            "ref_note": "",
            "ask": ask, "buttons": ["기획안 타깃으로 넣기" if level != "부족" else "다음 회차 질문으로 넣기", "수정", "보류"],
            "box_n": box.get("n_u")}


def metric_card(ss, sid: str, m: dict, key: str, name: str, value: dict) -> dict[str, Any]:
    """지표 카드(최초 상기 등)의 근거: 값과 구간, 강도."""
    p, lo, hi, n = value.get("p"), value.get("lo"), value.get("hi"), value.get("den") or 0
    level, why = strength(n, lo, hi, undecided=False, mismatch=False, text_match=None)
    refs: list[dict] = []
    return {"kind": "metric", "key": key, "title": f"비노출 응답 · {name}", "metric": name, "p": p, "lo": lo, "hi": hi, "n": n,
            "num": value.get("num"), "overall": None, "compare": f"응답 {n}명 중 {value.get('num', 0)}명", "color": "gray", "level": level,
            "why": why, "quotes": [], "opposite": None, "refs": refs, "ref_note": "같은 문항 형식, 시점과 표본 구성이 다름" if refs else "",
            "ask": None, "buttons": ["수정", "보류"]}


def cluster_card(ss, sid: str, m: dict, cid: str) -> dict[str, Any]:
    """고객의 말 막대(연말 순간 묶음)의 근거: 비율과 구간, 대표 답변 둘."""
    asp = m["clusters"]["aspects"].get("순간") or {"rows": [], "n": 0}
    c = next((r for r in asp["rows"] if r["cid"] == cid), None) or {"name": cid, "n": 0, "ids": []}
    n = asp.get("n") or 0
    rate = Rate(c["n"], n).as_dict() if n else {"p": None, "lo": None, "hi": None}
    level, why = strength(c["n"], rate["lo"], rate["hi"], undecided=False, mismatch=False, text_match=None)
    by_id = {r["resp_id"]: r for r in ss.responses(sid)}
    quotes = []
    for rid in c.get("ids") or []:
        t = (by_id.get(rid) or {}).get("answers", {}).get("Q11", "")
        if t and 8 <= len(t) <= 60:
            quotes.append({"text": t, "id": rid, "cluster": c["name"], "verbatim": True})
        if len(quotes) == 2:
            break
    return {"kind": "cluster", "key": cid, "title": f"고객의 말 · {c['name']}", "metric": c["name"], "p": rate["p"], "lo": rate["lo"],
            "hi": rate["hi"], "n": c["n"], "num": c["n"], "overall": None, "compare": f"주관식 {n}건 중 {c['n']}건", "color": "gray",
            "level": level, "why": why, "quotes": quotes, "opposite": None, "refs": [], "ref_note": "", "ask": None, "buttons": ["수정", "보류"]}


def decide(ss, sid: str, card: dict, decision: str, *, by: str, reason: str = "", now: float | None = None) -> dict:
    """근거 카드 버튼 결정 기록(결정 기록에 남음)."""
    rec = {"kind": card["kind"], "key": card["key"], "title": card["title"], "decision": decision, "level": card["level"], "by": by,
           "reason": reason, "question": (card.get("ask") or {}).get("question"), "at": now or time.time()}
    ss.put(sid, "evidence_decision", rec, by=by, now=now)
    ss.log(sid, "근거 결정", f"{card['title']} · {decision}", now=now)
    from axagent.study import decisions as R

    R.log_decision(sid, "근거 서랍", card["title"], decision, reason=reason, level=card["level"],
                   before=((card.get("ask") or {}).get("question") or {}).get("text", ""), after=reason if decision == "수정" else "", at=now)
    return rec


def adopt_question(ss, sid: str, card: dict, *, by: str, replace_qid: str | None = None, now: float | None = None) -> dict | None:
    """근거 서랍의 확인 질문을 후속 질문 채택과 같은 경로로 ② 다음 버전 초안에 넣는다. 17문항을 넘으면 고른 모듈 문항을 뺀다."""
    from axagent.study import plans as P

    a = card.get("ask") or {}
    q = a.get("question")
    if not q:
        return None
    import hashlib as _h

    qid = f"EV{int(_h.sha256(card['key'].encode()).hexdigest(), 16) % 1000:03d}"      # 같은 고객층이면 같은 문항 ID(두 번 넣지 않음)
    last = ss.latest_version(sid)
    if last and any(x["qid"] == qid for x in last["questions"]):
        return None
    q = {**q, "qid": qid, "from_evidence": True, "why": f"근거 서랍 · {card['title']} · 근거 {card['level']}",
         "evidence": [f"EV-{card['key']}"], "uses": {"metric": "근거 부족 확인", "roles": ["브랜딩"]}}
    fc = {"fid": f"FU-EV-{card['key']}", "source": "근거 서랍", "source_kind": "근거 부족", "type": "문항", "question": q,
          "title": card["title"], "n": card["n"]}
    P.decide_followup(ss, sid, fc, "채택", by=by, now=now)
    if replace_qid:
        last = ss.latest_version(sid)
        used = {c["qid"] for x in (last or {}).get("questions", []) for c in (x.get("condition") or []) + (x.get("extra_condition") or [])}
        if last and last["published_at"] is None and replace_qid not in used:     # 다른 문항의 조건에 쓰이는 문항은 빼지 않음
            qs = [x for x in last["questions"] if x["qid"] != replace_qid]
            ss.db.execute("UPDATE study_version SET questions_json=? WHERE study_id=? AND version=?",
                          (__import__("json").dumps(qs, ensure_ascii=False), sid, last["version"]))
    return q


def weak_alerts(ss, sid: str, m: dict, limit: int = 2) -> list[dict]:
    """알림의 근거 부족 줄: 응답이 있는 상자 중 30명 미만(선물 계획 상자 먼저)."""
    out = []
    den = lambda b: (b.get("gift") or {}).get("den", 0)        # noqa: E731  고객층 지도와 같은 응답 수
    boxes = sorted([b for b in m["map"]["boxes"] if 0 < den(b) < 30], key=lambda b: (b["purpose"] != "선물용", b["state"] != "미보유", -den(b)))
    for b in boxes[:limit]:
        out.append({"kind": "gray", "title": f"{b['state']} × {b['purpose']} {den(b)}명", "value": "근거 부족 · 확인 질문 제안",
                    "box": f"{b['state']}|{b['purpose']}"})
    return out


def counts(cards: list[dict]) -> Counter:
    return Counter(c["level"] for c in cards)
