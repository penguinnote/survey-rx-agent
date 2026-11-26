"""오케스트레이터 도구 '사례 보기(묶음)' (8부 방안 1-14). 묶음의 시장 사례와 회사 안 회복 사례를 돌려준다. 판단 이유에 쓰면 사례
ID(MC-묶음-출처)를 함께 남기게 한다. 사례가 없거나 근거 부족이면 그렇게 답한다."""

from __future__ import annotations

from typing import Any

from axagent.cases import market as mk


def case_id(gid: str, source_id: str) -> str:
    return f"MC-{gid[2:]}-{source_id}"


def find_group(cases: dict, group: str = "", customer_code: str = "") -> dict | None:
    gs = [g for g in cases.get("groups") or [] if g.get("unit") in ("원인", "고객 유형")]   # 16부 원인 단위, 8부 결과는 고객 유형
    if group:
        return next((g for g in gs if group in (g["gid"], g["key"])), None)
    if customer_code:
        return next((g for g in gs if customer_code in g.get("members", [])), None)
    return None


def view_cases(cases: dict | None, group: str = "", customer_code: str = "", knowhow: dict | None = None) -> dict[str, Any]:
    if not cases or not cases.get("groups"):
        return {"상태": "사례 조사 결과가 없음(이 실행은 사례 조사를 하지 않았거나 실패함)"}
    g = find_group(cases, group, customer_code)
    if g is None:
        return {"상태": "그 묶음이나 거래처가 속한 조사 묶음이 없음",
                "조사 묶음": [x["gid"] + " " + x["key"] for x in cases["groups"] if x.get("investigate")]}
    out: dict[str, Any] = {"묶음": f"{g['gid']} {g['key']}", "거래처 수": g["n"]}
    m = (cases.get("market") or {}).get(g["gid"])
    if not m:
        out["시장 사례"] = "조사하지 않은 묶음"
    elif m.get("status") != mk.FOUND:
        out["시장 사례"] = m.get("status")
    else:
        vis = {s["id"] for s in mk.visible_sources(m)}
        out["시장 사례"] = {"한 줄": m["line"]["text"],
                         "사례": [{"id": case_id(g["gid"], c["source_id"]), "회사": c["company"], "업종": c["industry"],
                                  "한 일": c["action"], "결과": c["result"], "관련도": c["relevance"]}
                                 for c in m.get("cases") or [] if c.get("relevance", 0) >= 3 and c["source_id"] in vis]}
    i = (cases.get("internal") or {}).get(g["gid"])
    if i:
        out["회사 안 사례"] = {"상태": i.get("status"), "한 줄": (i.get("line") or {}).get("text") or "",
                           "변화": [f"{f['change']}: 회복 {f['recovered'][1]}곳 중 {f['recovered'][0]}곳" for f in i.get("facts") or []],
                           "주의": i.get("caveat")}
    if knowhow:                                   # 36부: 고객 노하우(같은 원인, 스스로 회복). 거래처 이름과 코드는 없음
        from axagent.cases import knowhow as khm

        evs = knowhow.get(g.get("cause") or "") or []
        out["고객 노하우"] = [khm.line(e) for e in evs] or "같은 원인을 겪고 스스로 회복한 고객 답이 없거나 보일 만큼 많지 않음"
    return out
