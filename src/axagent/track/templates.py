"""매핑 틀 (9부 1). 승인된 매핑을 틀로 저장하고, 새 파일의 열 구성이 틀과 같으면 자동 적용한다.

- 틀: 원래 파일 이름, 열 이름 집합, 열 값 형태 지문(열마다 추정 형식), 표 매핑(표준 표, 열 배정, 문항 열, 고정값, 표 잇기),
  승인 역할과 날짜. 표준 표를 만들 때(build) 그 실행의 산출물 'mapping_templates'로 남긴다.
- 적용: 이어 붙이기·폴더 감시 실행(config base_run, 또는 use_templates)의 열 매핑 단계에서 모든 실행의 틀(최근 것부터)을 본다.
  새로 시작한 실행은 예전처럼 열 매핑 승인을 받는다(같은 파일로 여러 실행을 만드는 시험과 시연이 바뀌지 않게). 표마다 열 이름 집합이 같은 틀이 있으면 그 매핑을 쓴다.
  모든 표가 같으면 승인 없이 넘어가고(자동 적용 기록이 승인함에 남음) 데이터 담당자가 되돌릴 수 있다.
- 열이 늘거나 빠지거나 이름이 바뀐 표: 같은 파일 이름(또는 열이 절반 이상 겹치는) 틀의 배정을 겹치는 열에만 쓰고, 바뀐 열만
  카드에 '매핑 틀과 다른 열'로 올려 데이터 담당자 승인을 받는다.
- 실행 config의 no_template가 참이면(되돌린 실행) 틀을 쓰지 않는다.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

AUTO_BY = "자동 적용(매핑 틀)"


def _name(file: str) -> str:
    return Path(str(file)).name


def shape(summary: Any) -> dict[str, str]:
    return {c.column: c.inferred_type for c in summary.columns}


def make_templates(proposal: Any, summaries: list[Any], *, approver: str) -> list[dict]:
    by = {s.source_id: s for s in summaries}
    file_of = {s.source_id: _name(s.file) + ("" if s.source in ("", None) else f"#{s.source}") for s in summaries}
    out = []
    for t in proposal.tables:
        s = by.get(t.source_id)
        if s is None:
            continue
        m = t.model_dump()
        for j in m.get("joins") or []:
            j["from_table"] = file_of.get(j["from_table"], j["from_table"])     # 다른 표는 파일 이름으로 기억
        out.append({"file": file_of[t.source_id], "columns": sorted(c.column for c in s.columns), "shape": shape(s),
                    "mapping": m, "approved_by": approver, "date": time.strftime("%Y-%m-%d %H:%M")})
    return out


def all_templates(store: Any, exclude_run: str | None = None) -> list[dict]:
    """모든 실행의 매핑 틀, 최근 실행 것부터."""
    out = []
    for r in store.list_runs(200):
        if r["run_id"] == exclude_run:
            continue
        for t in store.get(r["run_id"], "mapping_templates") or []:
            out.append({**t, "run_id": r["run_id"]})
    return out


def match(summaries: list[Any], templates: list[dict]) -> dict[str, Any]:
    """표마다 같은 틀(열 이름 집합이 같음) 또는 바뀐 틀(파일 이름이 같거나 열이 절반 이상 겹침)을 찾는다."""
    file_of = {s.source_id: _name(s.file) + ("" if s.source in ("", None) else f"#{s.source}") for s in summaries}
    src_of_file = {v: k for k, v in file_of.items()}
    dir_of = {s.source_id: str(Path(str(s.file)).parent) for s in summaries}
    # 같은 이름 파일이 여러 폴더에 있으면(날짜로 나눈 파일) 표 잇기는 같은 폴더의 표로 한다
    src_of_dir_file = {(dir_of[k], v): k for k, v in file_of.items()}
    same, changed, none = {}, {}, []
    for s in summaries:
        cols = sorted(c.column for c in s.columns)
        exact = next((t for t in templates if t["columns"] == cols), None)
        if exact:
            same[s.source_id] = exact
            continue
        best, score = None, 0.0
        for t in templates:
            ov = len(set(t["columns"]) & set(cols)) / max(1, len(set(t["columns"]) | set(cols)))
            if _name(t["file"]).split("#")[0] == _name(s.file):
                ov += 0.5
            if ov > score:
                best, score = t, ov
        if best is not None and score >= 0.5:
            added = sorted(set(cols) - set(best["columns"]))
            removed = sorted(set(best["columns"]) - set(cols))
            changed[s.source_id] = {"template": best, "added": added, "removed": removed}
        else:
            none.append(s.source_id)
    return {"same": same, "changed": changed, "none": none, "src_of_file": src_of_file, "dir_of": dir_of,
            "src_of_dir_file": src_of_dir_file}


def apply(proposal: Any, m: dict[str, Any]) -> tuple[Any, dict[str, list[str]]]:
    """틀의 배정을 제안에 덮어쓴다. 바뀐 표는 겹치는 열의 배정만 쓰고, 바뀐 열 목록을 돌려준다."""
    from axagent.ingest.mapping import TableMapping

    src_of_file = m["src_of_file"]
    review: dict[str, list[str]] = {}
    tables = []
    for t in proposal.tables:
        tpl = (m["same"].get(t.source_id) or (m["changed"].get(t.source_id) or {}).get("template"))
        if tpl is None:
            tables.append(t)
            continue
        d = dict(tpl["mapping"])
        d["source_id"] = t.source_id
        for j in d.get("joins") or []:
            here = (m.get("dir_of") or {}).get(t.source_id)
            j["from_table"] = ((m.get("src_of_dir_file") or {}).get((here, j["from_table"]))
                               or src_of_file.get(j["from_table"], j["from_table"]))
        if t.source_id in m["changed"]:
            ch = m["changed"][t.source_id]
            keep = {c.column for c in t.columns} - set(ch["added"])
            d["columns"] = [c for c in d["columns"] if c["column"] not in set(ch["removed"])]
            have = {c["column"] for c in d["columns"]}
            d["columns"] += [c.model_dump() for c in t.columns if c.column in set(ch["added"]) and c.column not in have]
            d["question_columns"] = [q for q in d.get("question_columns") or [] if q in keep | set(ch["added"])]
            review[t.source_id] = ch["added"] + [f"{x}(빠짐)" for x in ch["removed"]]
        tables.append(TableMapping.model_validate(d))
    return proposal.model_copy(update={"tables": tables}), review
