"""참고 자료 연결 (설계 A-6 표의 참고 자료). 참고 값은 data/study_reference.json에만 둔다(커밋하지 않음).

이 파일이 없으면 화면에 '참고 자료 없음'. 값마다 출처 파일, 시트, 표 제목, 쪽과 정의 차이 메모가 붙는다.
응답과 참고 자료는 한 문장에 섞지 않는다(보고서 검사). 참고 값은 참고로만, 기준선은 이번에 잰 값.
"""

from __future__ import annotations

from typing import Any

from axagent.study import assets as A

NONE_TEXT = "참고 자료 없음"


def items(topic: str | None = None) -> list[dict]:
    ref = A.reference()
    rows = ref.get("items", [])
    return [r for r in rows if topic is None or r.get("topic") == topic]


def by_id(rid: str) -> dict | None:
    return next((r for r in items() if r.get("id") == rid), None)


def label(r: dict) -> str:
    """회색 꼬리표 글: 출처와 연도, 위치."""
    where = " · ".join(x for x in [r.get("file_label") or r.get("file"), r.get("sheet"), r.get("table"),
                                    f"{r['page']}쪽" if r.get("page") else ""] if x)
    return f"참고 자료 {r.get('year', '')} · {where}".strip()


def conflicts(m: dict) -> list[dict]:
    """응답과 참고 자료 엇갈림: 같은 주제에서 방향이 반대인 것. 참고 자료에 direction(높음|낮음)과 비교 기준이 있을 때만."""
    out = []
    for r in items():
        d = r.get("direction")
        if not d or not r.get("metric") or r["metric"] not in (m.get("metrics") or {}):
            continue
        cur = m["metrics"][r["metric"]]
        if cur.get("p") is None or r.get("threshold") is None:
            continue
        mine = "높음" if cur["p"] >= float(r["threshold"]) else "낮음"
        if mine != d:
            out.append({"wid": f"W-REF-{r['id']}", "kind": "응답과 참고 자료 엇갈림",
                        "title": f"{r.get('name', r['metric'])} 응답 {mine}, 참고 자료 {d}", "detail": label(r), "ids": [],
                        "ref": r["id"], "follow": None})
    return out


def available() -> bool:
    return bool(A.reference().get("items"))


def summary() -> dict[str, Any]:
    ref = A.reference()
    return {"available": bool(ref.get("items")), "files": ref.get("files", []), "n": len(ref.get("items", []))}
