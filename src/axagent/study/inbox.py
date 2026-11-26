"""응답함 (C-추가25 R장, GitHub 알림함 방식). 설문 응답이 들어오면 담당자가 한곳에서 바로 확인.

읽음 상태는 시연 DB의 study_read 표에 저장. 시연 시작 상태(study-demo --reset, --restore)에서는 가상 응답을 모두 읽음 처리해 배지 0.
이름과 연락처는 받지 않음. '누가'는 응답 ID, 채널, 고객층으로만.
"""

from __future__ import annotations

import time
from typing import Any

SCHEMA = "CREATE TABLE IF NOT EXISTS study_read (study_id TEXT, resp_id TEXT, read_at REAL, PRIMARY KEY (study_id, resp_id))"
CHANNEL_NAME = {"자사몰": "자사몰 QR", "행사장 태블릿": "행사장 태블릿", "외부 모집": "외부 모집"}


def _ensure(ss) -> None:
    ss.db.execute(SCHEMA)


def read_ids(ss, sid: str) -> set[str]:
    _ensure(ss)
    return {r[0] for r in ss.db.execute("SELECT resp_id FROM study_read WHERE study_id=?", (sid,))}


def mark_read(ss, sid: str, ids: list[str], now: float | None = None) -> None:
    _ensure(ss)
    now = now or time.time()
    ss.db.executemany("INSERT OR IGNORE INTO study_read VALUES (?,?,?)", [(sid, i, now) for i in ids])
    ss.db.commit() if hasattr(ss.db, "commit") else None


def mark_all(ss, sid: str, now: float | None = None) -> int:
    ids = [r[0] for r in ss.db.execute("SELECT resp_id FROM study_response WHERE study_id=?", (sid,))]
    mark_read(ss, sid, ids, now)
    return len(ids)


def unread_count(ss, sid: str) -> int:
    _ensure(ss)
    return ss.db.execute("SELECT COUNT(*) FROM study_response r WHERE r.study_id=? AND NOT EXISTS "
                         "(SELECT 1 FROM study_read x WHERE x.study_id=r.study_id AND x.resp_id=r.resp_id)", (sid,)).fetchone()[0]


def badge_text(n: int) -> str:
    return "" if n <= 0 else ("99+" if n >= 100 else str(n))


def ago(ts: float, now: float | None = None) -> str:
    now = now or time.time()
    d = now - (ts or 0)
    if d < 0:                                       # 가상 사후 회차처럼 미래 날짜면 날짜로
        return time.strftime("%m/%d", time.localtime(ts))
    if d < 60:
        return "방금"
    if d < 3600:
        return f"{int(d // 60)}분 전"
    if time.strftime("%Y-%m-%d", time.localtime(ts)) == time.strftime("%Y-%m-%d", time.localtime(now)):
        return f"{int(d // 3600)}시간 전"
    if d < 2 * 86400:
        return "어제"
    return time.strftime("%m/%d", time.localtime(ts))


def day_group(ts: float, now: float | None = None) -> str:
    now = now or time.time()
    day = lambda t: time.strftime("%Y-%m-%d", time.localtime(t))   # noqa: E731
    if ts > now:
        return "이전"
    if day(ts) == day(now):
        return "오늘"
    if day(ts) == day(now - 86400):
        return "어제"
    if now - ts < 7 * 86400:
        return "이번 주"
    return "이전"


def items(ss, sid: str, now: float | None = None) -> list[dict[str, Any]]:
    """응답 한 건마다 한 줄: 읽음 여부, 첫 줄(조사 · 버전 · #ID), 핵심 한 줄, 채널, 시각, 고객층, 걸러 냄 이유."""
    from axagent.study import aggregate as G
    from axagent.study import assets as A
    from axagent.study import survey as S

    st_ = ss.get(sid)
    title = (st_ or {}).get("config", {}).get("product") or sid
    resps = ss.responses(sid)
    vers = {v: (ss.version(sid, v) or {}).get("questions", []) for v in {int(r.get("version", 1)) for r in resps}}
    kept, out, under = G.screen(resps, vers)
    why = {r["resp_id"]: r["excluded"] for r in out}
    why.update({r["resp_id"]: "14세 미만 종료" for r in under})
    bd = G.BrandDict(A.brand_rows())
    read = read_ids(ss, sid)
    rows = []
    for r in resps:
        a = r.get("answers") or {}
        state, purpose = G.owner_state(a), G.purpose(a)
        first = sorted(G.brands_of(a.get("Q1", ""), bd)) if a.get("Q1") else []
        q11 = (a.get("Q11") or "").strip()
        core = f"“{q11.splitlines()[0][:60]}”" if q11 else " · ".join(x for x in (state, purpose and purpose.replace("용", "용"),
                                                                                     f"가장 먼저 떠올린 브랜드 {first[0]}" if first else "") if x)
        rows.append({"resp_id": r["resp_id"], "unread": r["resp_id"] not in read, "head": f"{title} · v{r.get('version', 1)} · #{r['resp_id']}",
                     "core": core or "응답 요약 없음", "channel": CHANNEL_NAME.get(r.get("channel"), r.get("channel") or ""),
                     "at": r.get("submitted_at") or 0, "ago": ago(r.get("submitted_at") or 0, now), "group": day_group(r.get("submitted_at") or 0, now),
                     "state": state, "purpose": purpose, "first": first[0] if first else "", "q11": q11, "plan": ", ".join(a.get("Q10") or []),
                     "n_answers": len([k for k, v in a.items() if v not in (None, "", [])]), "seconds": r.get("seconds"),
                     "excluded": why.get(r["resp_id"]), "version": int(r.get("version", 1)), "virtual": bool(r.get("virtual")),
                     "stage": r.get("stage") or "기준선"})
    rows.sort(key=lambda x: (x["virtual"], -x["at"]))          # 실제 응답(내 폰 응답) 먼저, 그 안에서 최신순
    return rows


def counts(rows: list[dict]) -> dict[str, dict[str, int]]:
    from collections import Counter

    return {"channel": dict(Counter(r["channel"] for r in rows)), "state": dict(Counter(r["state"] for r in rows if r["state"])),
            "excluded": sum(1 for r in rows if r["excluded"]), "version": dict(Counter(f"v{r['version']}" for r in rows)),
            "unread": sum(1 for r in rows if r["unread"]), "total": len(rows)}
