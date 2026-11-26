"""홈 화면 재료 (C-추가25 H장, M-1). 새 계산 없이 보고서(dash.build)·근거 서랍·실행안 계산을 모아 규칙으로 고름. AI 없음.

헤드라인 다섯 줄: 전후 판정(캠페인 후 회차가 있으면 맨 위), 고객층(차이 가장 큰 빨간 칸), 고객의 말 1위, 경쟁(대체재), 이탈 신호(차이 가장 큰 파란 칸),
확인 필요(근거 부족 칸 중 응답 가장 많은 칸). 역할별로 영업은 판매 KPI 두 줄과 접점별 응답, MD는 원하는 구성과 금액 구간 1위가 앞에.
안건 표(study_agenda): 홈 '오늘 결정할 것' 카드를 [안건화]하면 번호를 붙여 저장. 채택은 회의 뒤 ⑤ 실행안에서.
"""

from __future__ import annotations

import json
import time
from typing import Any

SCHEMA = ("CREATE TABLE IF NOT EXISTS study_agenda (study_id TEXT, target TEXT, kind TEXT, title TEXT, original TEXT, edited TEXT, "
          "level TEXT, numbers TEXT, at REAL, status TEXT, role TEXT, PRIMARY KEY (study_id, target, role))")
KINDS = ("실행안", "후속 질문", "확인 질문")
SHORT = {"외부 모집": "외부", "행사장 태블릿": "태블릿", "자사몰": "자사몰"}


def _mid(v: Any) -> float:
    if isinstance(v, dict):
        return float(v.get("mid") or v.get("lo") or 0)
    return float(v or 0)


def _pct(p: float | None) -> str:
    return "—" if p is None else f"{round(100 * p)}%"


def _level(n: int, lo: float | None, hi: float | None, undecided: bool = False) -> str:
    from axagent.study import evidence as E

    return E.strength(n, lo, hi, undecided=undecided, mismatch=False)[0]


def headlines(ss, sid: str, d: dict, m: dict, role: str = "브랜딩", k: int = 5) -> list[dict[str, Any]]:
    from axagent.study import dash
    from axagent.study.stats import diff_ci, verdict_phrase, wilson

    og = d.get("overall_gift")
    boxes = [b for b in d["boxes"] if b.get("p") is not None]
    out: list[dict] = []
    post = d["big"].get("post")
    if post:
        tr = d["big"].get("series") or []
        c = next((x for x in reversed(tr) if x.get("den")), {})
        if c.get("den"):
            ph = verdict_phrase(c["num"], c["den"], post["num"], post["den"])
            dd = diff_ci(c["num"], c["den"], post["num"], post["den"])
            und = not dd or dd[1] <= 0 <= dd[2]
            out.append({"tag": "전후 판정", "text": "최초 상기 " + ph.split(" · ")[0], "hl": "", "color": "red" if not und else "gray",
                        "level": _level(post["den"], post.get("lo"), post.get("hi"), und), "card": ("post", None)})
    gen: list[dict] = []
    reds = sorted([b for b in boxes if b["color"] == dash.RED and b["den"] >= 30], key=lambda b: -(b["p"] - (og or 0)))
    if reds and og is not None:
        b = reds[0]
        lo, hi = wilson(round(b["p"] * b["den"]), b["den"])
        gen.append({"tag": "고객층", "hl": f"{b['state']} × {b['purpose']} {_pct(b['p'])}", "text": f" · 전체보다 {round(100 * (b['p'] - og))}%p 높음",
                    "color": "red", "level": _level(b["den"], lo, hi), "card": ("box", (b["state"], b["purpose"]))})
    if d.get("voices"):
        v = d["voices"][0]
        gen.append({"tag": "고객의 말", "hl": "", "text": f"연말에 남기고 싶은 순간 1위 {v['name']} {_pct(v['p'])}", "color": "",
                    "level": _level(d.get("voice_n") or 0, v["lo"], v["hi"]), "card": ("cluster", v["cid"])})
    sub = next((c for c in m.get("clues", []) if c.get("kind") == "대체재 언급"), None)
    if sub:
        n = len(sub.get("ids") or [])
        den = (m["metrics"].get("recall") or {}).get("den") or 0
        lo, hi = wilson(n, den) if den else (None, None)
        top = " · ".join(x.split(" ")[0] for x in (sub.get("detail") or "").split(", ")[:2]).replace("포토부스·인생네컷류", "인생네컷")
        gen.append({"tag": "경쟁", "hl": "", "text": f"가장 먼저 떠올린 답에 {top.replace(' · ', '·')} {n}명", "color": "",
                    "level": _level(n, lo, hi), "card": ("metric", "substitute")})
    blues = sorted([b for b in boxes if b["color"] == dash.BLUE and b["den"] >= 30], key=lambda b: (b["p"] - (og or 0)))
    if blues:
        b = blues[0]
        lo, hi = wilson(round(b["p"] * b["den"]), b["den"])
        gen.append({"tag": "이탈 신호", "hl": f"{b['state']} × {b['purpose']} {_pct(b['p'])}", "text": " · 가장 낮음", "color": "blue",
                    "level": _level(b["den"], lo, hi), "card": ("box", (b["state"], b["purpose"]))})
    weak = sorted([b for b in d["boxes"] if 0 < (b.get("den") or 0) < 30], key=lambda b: -b["den"])
    if weak:
        b = weak[0]
        gen.append({"tag": "확인 필요", "hl": "", "text": f"{b['state']} × {b['purpose']} {b['den']}명 · {30 - b['den']}명 더 필요",
                    "color": "", "level": "부족", "card": ("box", (b["state"], b["purpose"]))})
    front: list[dict] = []
    if role == "영업":
        from axagent.study import sales as SL

        t = SL.kpi_table(SL.DEMO_MULT)
        for r in [x for x in t.get("rows", []) if x["kpi"] in ("매출", "구매 전환율")][:2]:
            amt = f"{r['did_pp'] * 100:+.1f}%p" if r.get("did_pp") is not None else f"{r['did'] * 100:+.1f}%"
            front.append({"tag": "판매 · 가상", "hl": "", "text": f"{r['kpi']} 순변화 {amt} · {r['verdict']}", "color": "red" if r["verdict"] == "상승" else "",
                          "level": "가상", "card": None})
        from collections import Counter

        ch = Counter(r.get("channel") for r in ss.responses(sid) if (r.get("stage") or "기준선") != "종료 후")
        front.append({"tag": "접점", "hl": "", "text": "접점별 응답 " + "·".join(f"{SHORT.get(k, k)} {v:,}" for k, v in ch.most_common(3)), "color": "",
                      "level": "", "card": None})
    elif role == "MD":
        for key, name in (("P1", "원하는 구성 1위"), ("P2", "선물 금액 구간 1위")):
            rows = sorted(m.get("branch", {}).get(key) or [], key=lambda r: -(r.get("p") or 0))
            if rows:
                r = rows[0]
                lo, hi = r.get("lo"), r.get("hi")
                front.append({"tag": "MD", "hl": "", "text": f"{name} {r['option']} {_pct(r.get('p'))}", "color": "",
                              "level": _level(r.get("den") or 0, lo, hi) if r.get("den") else "", "card": None})
    return (out + front + gen)[:k]


# --------------------------------------------------------------------------- 오늘 결정할 것(안건 후보)
def _short_line(t: str) -> str:
    """카드 설명 줄을 한 줄 안에(따옴표와 '후보' 같은 말을 덜어 냄)."""
    t = t.replace("새 묶음 후보", "새 묶음").replace("'", "").replace("’", "").replace("‘", "")
    return t


def short_fu(c: dict) -> str:
    """후속 질문 카드의 짧은 이름(18자 안쪽). 질문 원문은 설명 줄로."""
    fid = c.get("fid") or ""
    if "SUB" in fid:
        return "대체재 문항 추가 · 사진관·즉석카메라"
    if "PET" in fid:
        return "새 묶음 확인 · 반려동물"
    if "CONTRA" in fid:
        return "모순 응답 확인 문항"
    if "UNK" in fid:
        return "사전 밖 브랜드 확인"
    t = ((c.get("question") or {}).get("text") or c.get("title") or "")
    return ("후속 문항 · " + t)[:18]


ROLE_WORDS = {"영업": ("구매", "가격", "어디서", "접점", "매장", "사진관", "즉석카메라"), "MD": ("구성", "금액", "필름", "세트", "얼마")}


def decide_cards(ss, sid: str, d: dict, m: dict, plans: list[dict], role: str = "브랜딩") -> list[dict[str, Any]]:
    """카드 세 장: 아직 채택되지 않은 1순위 실행안, 채택 대기 후속 질문(문항) 중 근거가 가장 강한 것, 근거 부족 칸 확인 질문."""
    from axagent.study import evidence as E
    from axagent.study import plans as P

    hold = set((ss.get_art(sid, "home_hold") or {}).get("targets", []))
    adopted = {pid for pid, x in P.decisions(ss, sid).items() if x["decision"] in ("채택", "수정 후 채택")}
    cards = []
    mine = [p for p in plans if p.get("role") == PLAN_ROLE.get(role)] or [p for p in plans if p.get("role") == "영업 담당자"] or list(plans)
    for p in P.sort_plans(mine, "근거 강도"):
        if p["pid"] in adopted or f"plan:{p['pid']}" in hold:
            continue
        st_, pur = (p["target"].split("|") + [""])[:2]
        box = next((b for b in d["boxes"] if b["state"] == st_ and b["purpose"] == pur), {})
        md_sub = role == "MD" and p.get("role") != "MD"          # C-추가27 4: MD 실행안 조합이 없어 영업 실행안을 MD가 검토
        cards.append({"kind": "실행안", "target": f"plan:{role}:{p['pid']}", "role": role,
                      "head": "영업 실행안 · MD 검토" if md_sub else "1순위 실행안 · 기획안 추천",
                      "title": f"{st_} × {pur} · {p.get('participation') or ''}",
                      "line1": f"근거 {'강함' if box.get('color') == '#B3261E' else '보통'} · {box.get('den', 0)}명 중 {_pct(box.get('p'))} 선물 고려",
                      "line2": f"예산 {p['cost'] / 1e4:,.0f}만 원 · 예상 참여 {_mid(p.get('joined')):,.0f}명",
                      "level": "강함" if box.get("color") == "#B3261E" else "보통", "plan": p})
        break
    qs = (ss.latest_version(sid) or {}).get("questions", [])
    decided = {h["data"].get("fid") for h in ss.history(sid, "followup_decision")}
    fus = [c for c in P.followups(m, qs) if c.get("type") == "문항" and c.get("fid") not in decided and f"fu:{c['fid']}" not in hold]
    if fus:
        words = ROLE_WORDS.get(role)
        pick = [c for c in fus if words and any(w in ((c.get("question") or {}).get("text") or "") for w in words)]
        c = max(pick or fus, key=lambda c: c.get("n") or 0)
        if role == "MD" and not pick and len(fus) > 1:          # 쓰임 꼬리표가 없으면 역할마다 다른 질문(두 번째)
            c = sorted(fus, key=lambda c: -(c.get("n") or 0))[1]
        q = (c.get("question") or {})
        cards.append({"kind": "후속 질문", "target": f"fu:{c['fid']}", "role": role, "head": "후속 질문 · 안건 후보", "title": short_fu(c),
                      "short": short_fu(c), "line1": q.get("text") or c.get("title", ""),
                      "line2": f"근거 {'보통' if (c.get('n') or 0) < 100 else '강함'} · {c.get('title', '')} · +1문항",
                      "disp1": _short_line(c.get("title", "")), "disp2": f"근거 {'보통' if (c.get('n') or 0) < 100 else '강함'} · 다음 회차 +1문항", "level": "보통" if (c.get("n") or 0) < 100 else "강함",
                      "question": q, "fu": c})
    weak = sorted([b for b in d["boxes"] if 0 < (b.get("den") or 0) < 30 and f"box:{b['state']}|{b['purpose']}" not in hold],
                  key=lambda b: -b["den"])
    if weak:
        b = weak[0]
        card = E.box_card(ss, sid, m, b["state"], b["purpose"])
        a = card.get("ask") or {}
        cards.append({"kind": "확인 질문", "target": f"box:{b['state']}|{b['purpose']}", "role": role, "head": "확인 질문 · 근거 부족",
                      "title": f"{b['state']} × {b['purpose']} 확인", "short": f"{b['state']} × {b['purpose']} 확인",
                      "line1": f"지금 {b['den']}명 · 판정에 약 {a.get('need') or 30 - b['den']}명 필요",
                      "line2": "설문 길이 +1문항" + (f", 약 +{a['seconds']}초" if a.get("seconds") else ""), "level": "부족",
                      "question": a.get("question") or {}, "box": card})
    return cards


def last_decisions(ss, sid: str) -> list[str]:
    from axagent.study import plans as P

    out = []
    for pid, x in P.decisions(ss, sid).items():
        if x["decision"] in ("채택", "수정 후 채택"):
            p = x.get("plan") or {}
            st_, pur = ((p.get("target") or "").split("|") + [""])[:2]
            out.append(f"지난 회의 결정(11/18) · {pid} {st_} × {pur} · {p.get('participation') or ''} {x['decision']}")
    try:                                           # M-4: 회의 결정 넣기로 남긴 결정
        from axagent.study import decisions as R

        for x in R.decisions(sid, limit=20):
            if x["screen"] == "회의 결정":
                out.insert(0, f"지난 회의 결정({time.strftime('%m/%d', time.localtime(x['at'] or 0))}) · {x['target']} · {x['decision']}"
                           + (f" · {x['reason']}" if x.get("reason") else ""))
    except Exception:  # noqa: BLE001
        pass
    return out[:3]


# --------------------------------------------------------------------------- 안건 표
def _ensure(ss) -> None:
    ss.db.execute(SCHEMA)
    cols = [r[1] for r in ss.db.execute("PRAGMA table_info(study_agenda)").fetchall()]
    if "role" not in cols:                      # 이전 판 표: 역할 칸이 없으면 새로 만듦(안건은 시연 상태라 비움)
        ss.db.execute("DROP TABLE study_agenda")
        ss.db.execute(SCHEMA)


def agenda(ss, sid: str, role: str | None = None) -> list[dict]:
    """안건(번호는 역할마다 1부터). role이 없으면 전체."""
    _ensure(ss)
    rows = ss.db.execute("SELECT target, kind, title, original, edited, level, numbers, at, role FROM study_agenda WHERE study_id=? AND status='안건' "
                         "AND (? IS NULL OR role=?) ORDER BY at", (sid, role, role)).fetchall()
    return [{"no": i, "target": r[0], "kind": r[1], "title": r[2], "original": r[3], "edited": r[4], "level": r[5],
             "numbers": json.loads(r[6] or "{}"), "at": r[7], "role": r[8]} for i, r in enumerate(rows, 1)]


def add(ss, sid: str, card: dict, *, edited: str = "", now: float | None = None) -> int:
    _ensure(ss)
    nums = {k: card.get(k) for k in ("line1", "line2")}
    role = card.get("role") or "브랜딩"
    ss.db.execute("INSERT OR REPLACE INTO study_agenda VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (sid, card["target"], card["kind"], card["title"], card.get("title", ""), edited, card.get("level", ""),
                   json.dumps({**nums, "card": _slim(card)}, ensure_ascii=False, default=str), now or time.time(), "안건", role))
    ss.db.commit() if hasattr(ss.db, "commit") else None
    from axagent.study import decisions as R

    R.log_decision(sid, "홈", card["title"], "안건화", level=card.get("level", ""), after=edited)
    return next(a["no"] for a in agenda(ss, sid, role) if a["target"] == card["target"])


def remove(ss, sid: str, target: str, role: str | None = None) -> None:
    _ensure(ss)
    ss.db.execute("UPDATE study_agenda SET status='뺌' WHERE study_id=? AND target=? AND (? IS NULL OR role=?)", (sid, target, role, role))
    ss.db.commit() if hasattr(ss.db, "commit") else None
    from axagent.study import decisions as R

    R.log_decision(sid, "홈", target, "안건에서 빼기")


def reset(ss, sid: str) -> None:
    _ensure(ss)
    ss.db.execute("DELETE FROM study_agenda WHERE study_id=?", (sid,))
    ss.db.commit() if hasattr(ss.db, "commit") else None


def _slim(card: dict) -> dict:
    keep = {k: card.get(k) for k in ("kind", "target", "head", "title", "line1", "line2", "level", "question")}
    if card.get("plan"):
        p = card["plan"]
        keep["plan"] = {k: p.get(k) for k in ("pid", "target", "participation", "channels", "cost", "joined", "schedule", "message", "risks",
                                              "measure", "evidence")}
    if card.get("box"):
        b = card["box"]
        keep["box"] = {k: b.get(k) for k in ("title", "value", "level", "reason", "quotes", "opposite", "n", "p", "lo", "hi", "ask")}
    if card.get("fu"):
        keep["fu"] = {k: card["fu"].get(k) for k in ("fid", "title", "detail", "n", "quotes", "why")}
    return keep


# --------------------------------------------------------------------------- C-추가26 H-9·H-11 역할별 KPI와 상태 지표
ROLE_LABEL = {"브랜딩": "브랜드 마케팅", "영업": "영업", "MD": "MD"}
PLAN_ROLE = {"브랜딩": "브랜딩 마케터", "영업": "영업 담당자", "MD": "MD"}
SALES_TARGET_NOTE = "잠긴 판매 감지 한계"


def _ceil_half(x: float | None) -> float | None:
    import math

    return None if x is None else math.ceil(x * 200 - 1e-9) / 200


def _rates(ss, sid: str, stage: str) -> dict[str, tuple[int, int]]:
    """설문 응답에서 바로 세는 비율: 연말 구매 계획 있음(10번), 정보 접점 1위(9번). 걸러 낸 응답 제외."""
    from collections import Counter

    from axagent.study import aggregate as G

    rs = [r for r in ss.responses(sid) if ((r.get("stage") or "기준선") == "종료 후") == (stage == "종료 후")]
    vers = {v: (ss.version(sid, v) or {}).get("questions", []) for v in {int(r.get("version", 1)) for r in rs}}
    kept, _, _ = G.screen(rs, vers)
    q10 = [r["answers"].get("Q10") for r in kept if r["answers"].get("Q10")]
    plan = sum(1 for v in q10 if "계획 없음" not in (v if isinstance(v, list) else [v]))
    q9 = [x for r in kept for x in (r["answers"].get("Q9") or [])]
    n9 = sum(1 for r in kept if r["answers"].get("Q9"))
    top9 = Counter(q9).most_common(1)
    return {"plan": (plan, len(q10)), "touch": (top9[0][1] if top9 else 0, n9), "touch_name": top9[0][0] if top9 else ""}


def _opt(m: dict, key: str, option: str | None = None) -> tuple[int, int, str]:
    rows = m.get("branch", {}).get(key) or []
    if not rows:
        return 0, 0, ""
    r = next((x for x in rows if x["option"] == option), None) if option else max(rows, key=lambda x: x.get("p") or 0)
    return (r.get("num") or 0, r.get("den") or 0, r["option"]) if r else (0, 0, option or "")


def kpis(ss, sid: str, m: dict, mp: dict | None, role: str) -> list[dict[str, Any]]:
    """역할별 KPI 세 개(H-11). 설문 KPI는 캠페인 전과 후 비율, 판매 KPI는 가상 판매 자료의 이중 차이."""
    from axagent.study import evidence as E
    from axagent.study import kpi as K
    from axagent.study.stats import diff_ci, mde, verdict_phrase, wilson

    out: list[dict] = []
    card = next(iter(K.plans(ss, sid)), None)

    def survey(name: str, pre: tuple, post: tuple | None, *, rep: bool = False, key: str | None = None, note: str = "") -> dict:
        pn, pd = pre[0], pre[1]
        x = {"name": name, "rep": rep, "kind": "설문", "virtual": True, "key": key, "pre": pn / pd if pd else None}
        tgt = (card or {}).get("target_delta") if rep else _ceil_half(mde(x["pre"] or 0.1, (post or pre)[1] or 1))
        x["target"] = tgt
        x["target_src"] = ("KPI 계획 카드 목표(회당 2,000명 기준)" if rep else f"회당 2,000명 기준 최소 감지 변화 {tgt * 100:.1f}%p를 0.5%p 단위로 올림")
        if post and post[1]:
            qn, qd = post[0], post[1]
            x["post"] = qn / qd
            x["delta"] = x["post"] - (x["pre"] or 0)
            dd = diff_ci(pn, pd, qn, qd)
            und = not dd or dd[1] <= 0 <= dd[2]
            x["verdict"] = verdict_phrase(pn, pd, qn, qd).split(" · ")[0].replace("캠페인 전후 ", "")
            lo, hi = wilson(qn, qd)
            x["level"] = E.strength(qd, lo, hi, undecided=und, mismatch=False)[0]
            x["progress"] = (x["delta"] / tgt) if tgt else None
            x["color"] = "red" if (dd and dd[1] > 0) else ("blue" if (dd and dd[2] < 0) else "gray")
        else:
            x.update({"post": None, "delta": None, "verdict": "캠페인 후 조사 전", "level": "", "progress": None, "color": "gray"})
        x["note"] = note
        return x

    def sales(kpi_name: str) -> dict:
        from axagent.study import sales as SL

        t = SL.kpi_table(SL.DEMO_MULT)
        r = next(x for x in t["rows"] if x["kpi"] == kpi_name)
        lim = t["detection_limits"][kpi_name]
        rate = r.get("did_pp") is not None
        x = {"name": f"{kpi_name}", "rep": False, "kind": "판매", "virtual": True, "key": None, "pre": r["campaign_before"], "post": r["campaign_after"],
             "delta": r["did"], "delta_pp": r.get("did_pp"), "target": lim, "target_src": f"{SALES_TARGET_NOTE} +{lim * 100:.0f}%(주별 흔들림 기준)",
             "progress": r["did"] / lim if lim else None, "rate": rate, "money": kpi_name in ("매출", "객단가"),
             "verdict": (f"최소 {r['lo'] * 100:+.1f}% 상승" if r["verdict"] == "상승" else (f"최소 {abs(r['hi']) * 100:.1f}% 하락" if r["verdict"] == "하락"
                                                                                        else "판단 불가 · 효과 없음 아님")),
             "level": "가상", "color": {"상승": "red", "하락": "blue"}.get(r["verdict"], "gray"), "note": "이중 차이"}
        return x

    mm = (mp or {}).get("metrics") or {}
    if role == "브랜딩":
        rc = m["metrics"]["recall"]
        out.append(survey("최초 상기율", (rc["num"], rc["den"]), (mm["recall"]["num"], mm["recall"]["den"]) if mm.get("recall") else None, rep=True,
                          key="recall"))
        g = m["metrics"].get("message") or {}
        out.append(survey("메시지 동의 · 13번 상위 두 칸", (g.get("num") or 0, g.get("den") or 0),
                          (mm["message"]["num"], mm["message"]["den"]) if mm.get("message") else None, key="message"))
        g = m["metrics"].get("gift") or {}
        out.append(survey("연말 선물 고려율", (g.get("num") or 0, g.get("den") or 0), (mm["gift"]["num"], mm["gift"]["den"]) if mm.get("gift") else None,
                          key="gift"))
    elif role == "영업":
        out += [sales("매출"), sales("구매 전환율"), sales("필름 재구매율")]
    else:
        out.append(sales("객단가"))
        a = _opt(m, "P1", "카메라와 필름")
        b = _opt(mp or {}, "P1", "카메라와 필름") if mp else None
        out.append(survey("카메라와 필름 세트 선호", a[:2], b[:2] if b and b[1] else None, key=None))
        a2 = _opt(m, "P2")
        b2 = _opt(mp or {}, "P2", a2[2]) if mp else None
        out.append(survey(f"금액 구간 1위 · {a2[2].replace(' 원', '')}", a2[:2], b2[:2] if b2 and b2[1] else None, key=None))
    return out


def status_tiles(ss, sid: str, d: dict, m: dict, role: str, rates: dict | None = None) -> list[dict[str, Any]]:
    """상태 지표 세 칸(H-9 표에서 그 역할의 나머지 지표)."""
    from axagent.study import sales as SL

    if role == "브랜딩":
        keep = {"recall_total", "aided", "interest"}
        tiles = [t for t in d["tiles"] if t["key"] != "recall" and t["key"] not in ("gift", "aov")][:3]
        return [{"name": t["name"].replace("인스탁스 ", ""), "value": t, "sub": t.get("chip") or "", "virtual": False} for t in tiles] if keep else []
    rates = rates or _rates(ss, sid, "기준선")
    pn, pd = rates["plan"]
    plan = {"name": "연말 구매 계획 있음", "text": f"{pn / pd * 100:.1f}%" if pd else "—", "sub": f"10번 · 응답 {pd:,}명", "virtual": False}
    t = SL.kpi_table(SL.DEMO_MULT)
    row = {r["kpi"]: r for r in t["rows"]}
    if role == "영업":
        tn, td = rates["touch"]
        return [{"name": "객단가 · 가상", "text": f"{row['객단가']['campaign_before'] / 1e4:.1f}만 원", "sub": "캠페인 접점 전 · 가상 판매 자료", "virtual": True},
                plan, {"name": "정보 접점 1위", "text": f"{tn / td * 100:.1f}%" if td else "—", "sub": f"9번 · {rates['touch_name'].split(' (')[0][:12]}", "virtual": False}]
    a = _opt(m, "P1")
    return [plan, {"name": "원하는 구성 1위", "text": f"{a[0] / a[1] * 100:.1f}%" if a[1] else "—", "sub": f"{a[2]} · 응답 {a[1]:,}명", "virtual": False},
            {"name": "필름 재구매율 · 가상", "text": f"{row['필름 재구매율']['campaign_before'] * 100:.1f}%", "sub": "캠페인 접점 전 · 가상 판매 자료",
             "virtual": True}]


def role_headlines(ss, sid: str, d: dict, m: dict, role: str, rates: dict | None = None) -> list[dict[str, Any]]:
    """역할별 헤드라인 다섯 줄(H-9 표). 브랜드 마케팅은 H-3 규칙 그대로."""
    base = headlines(ss, sid, d, m, "브랜딩", k=6)
    weak = next((h for h in base if h["tag"] == "확인 필요"), None)
    red = next((h for h in base if h["tag"] == "고객층"), None)
    if role == "브랜딩":
        return base[:5]
    out: list[dict] = []
    if role == "영업":
        from collections import Counter

        from axagent.study import sales as SL

        t = SL.kpi_table(SL.DEMO_MULT)
        r = next(x for x in t["rows"] if x["kpi"] == "매출")
        out.append({"tag": "판매 · 가상", "hl": "", "text": f"매출 순변화 {r['did'] * 100:+.1f}% · " + ("최소 " + f"{r['lo'] * 100:+.1f}% 상승" if r["verdict"] == "상승" else r["verdict"]),
                    "color": "red" if r["verdict"] == "상승" else "", "level": "가상", "card": None})
        ch = Counter(x.get("channel") for x in ss.responses(sid) if (x.get("stage") or "기준선") != "종료 후")
        k, v = ch.most_common(1)[0]
        out.append({"tag": "접점", "hl": "", "text": f"접점별 응답 1위 {SHORT.get(k, k)} {v:,}건", "color": "", "level": "", "card": None})
        if red:
            out.append({**red, "tag": "고객층 기회"})
        n1 = sorted(m.get("branch", {}).get("N1") or [], key=lambda x: -(x.get("p") or 0))
        if n1:
            out.append({"tag": "구매 장벽", "hl": "", "text": f"사지 않은 이유 1위 {n1[0]['option']} {_pct(n1[0].get('p'))}", "color": "",
                        "level": _level(n1[0].get("den") or 0, n1[0].get("lo"), n1[0].get("hi")), "card": None})
    else:
        for key, name in (("P1", "원하는 구성 1위"), ("P2", "선물 금액 구간 1위")):
            rows = sorted(m.get("branch", {}).get(key) or [], key=lambda r: -(r.get("p") or 0))
            if rows:
                r = rows[0]
                out.append({"tag": "MD", "hl": "", "text": f"{name} {r['option']} {_pct(r.get('p'))}", "color": "",
                            "level": _level(r.get("den") or 0, r.get("lo"), r.get("hi")), "card": None})
        bb = m.get("box_branch") or {}
        best = None
        for box, br in bb.items():
            rows = (br or {}).get("P1") or []
            r = next((x for x in rows if x.get("option") == "카메라와 필름"), None)
            if r and (r.get("den") or 0) >= 30 and (best is None or (r.get("p") or 0) > best[1]):
                best = (box, r.get("p") or 0, r.get("den") or 0)
        if best:
            st_, pur = best[0].split("|")
            out.append({"tag": "고객층", "hl": f"{st_} × {pur}", "text": f" 카메라와 필름 {_pct(best[1])}", "color": "red", "level": _level(best[2], None, None),
                        "card": ("box", (st_, pur))})
        if not best:                                   # 고객층별 구성 차이 칸을 못 구하면 같은 역할의 구매 계획 지표로 바꿈(보고)
            pn, pd = (rates or _rates(ss, sid, "기준선"))["plan"]
            out.append({"tag": "구매 계획", "hl": "", "text": f"연말 구매 계획 있음 {_pct(pn / pd if pd else None)} · 응답 {pd:,}명", "color": "",
                        "level": "", "card": None})
        f = next((x for x in (m.get("branch", {}).get("P1") or []) if x.get("option") == "필름 묶음"), None)
        if f:
            out.append({"tag": "필름", "hl": "", "text": f"필름 묶음 수요 {_pct(f.get('p'))} · 응답 {f.get('den', 0):,}명", "color": "",
                        "level": _level(f.get("den") or 0, f.get("lo"), f.get("hi")), "card": None})
    if weak:
        out.append(weak)
    return out[:5]
