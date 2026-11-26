"""이어 붙이기와 폴더 감시 (9부 2~3).

- 이어 붙이기: 기준 실행의 원본 파일 + 새 파일로 새 실행을 만들고 기준 실행과 잇는다(config base_run). 표준 표는 기준 실행의 원본과
  새 파일을 합쳐 처음부터 만든다(중복은 기존 규칙: 같은 파일은 한 번, 같은 응답은 합침). 같은 열 구성은 매핑 틀로 자동 적용되고,
  원인 코딩은 기준 실행에서 이미 코딩한 같은 글을 다시 부르지 않는다. 사례 조사는 응답 캐시와 기준 실행 결과를 쓴다.
- 폴더 감시: 폴더를 보다가 새 파일(내용 지문 기준)이 생기면 이어 붙이기를 돌린다. 승인이 필요한 단계에서 멈추고 승인함에 올린다.
  앞 실행이 승인 대기 중이면 새 실행을 만들지 않고 기다린다. 입력 제외 규칙(에이전트 산출물, 내부 파일)을 그대로 지킨다.
  상시 실행(launchd, cron)은 문서에 방법만 적고 설치하지 않는다(당일운영 6-3).
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

DROP_KEYS = ("real_generated", "no_template")


def chain(store: Any, run_id: str) -> list[str]:
    """기준 실행으로 거슬러 올라간 사슬(가장 오래된 것부터)."""
    out, cur, seen = [], run_id, set()
    while cur and cur not in seen:
        seen.add(cur)
        out.append(cur)
        try:
            cur = store.get_run(cur)["config"].get("base_run")
        except KeyError:
            break
    return list(reversed(out))


def start_append(store: Any, runner: Any, base_run: str, files: list[str], *, by: str = "append") -> str:
    base = store.get_run(base_run)
    cfg = {k: v for k, v in base["config"].items() if k not in DROP_KEYS}
    ins = [str(Path(f).resolve()) for f in base["config"].get("inputs") or []]
    new = [str(Path(f).resolve()) for f in files]
    cfg["inputs"] = list(dict.fromkeys(ins + new))
    cfg["base_run"] = base_run
    cfg["appended_files"] = new
    rid = runner.start(base["pipeline"], cfg)
    store.event(rid, None, "log", f"이어 붙이기({by}): 기준 실행 {base_run} + 새 파일 {len(new)}개")
    return rid


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def watch_once(store: Any, runner: Any, folder: Path, base_run: str, state_path: Path) -> dict[str, Any]:
    """폴더를 한 번 본다. 새 파일이 있으면 이어 붙이기 실행을 만들어 승인 단계까지 돌린다."""
    from axagent.ingest.exclude import expand_inputs

    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {"seen": {}, "runs": []}
    files, skipped = expand_inputs([str(folder)])
    fresh = [Path(f) for f in files if _sha(Path(f)) not in state["seen"]]
    out: dict[str, Any] = {"new_files": [str(f) for f in fresh], "skipped": skipped, "run": None, "note": ""}
    if not fresh:
        out["note"] = "새 파일 없음"
        return out
    last = state["runs"][-1] if state["runs"] else base_run
    run = store.get_run(last)
    if last != base_run and run["status"] == "waiting_approval" and run["current_step"] in ("map", "profile"):
        out["note"] = f"앞 실행 {last}이 {run['current_step']} 승인 대기 중이라 새 파일은 기다림"
        return out
    rid = start_append(store, runner, last, [str(f) for f in fresh], by="watch")
    r = runner.run(rid)
    for f in fresh:
        state["seen"][_sha(f)] = {"file": f.name, "run": rid, "at": time.strftime("%Y-%m-%d %H:%M")}
    state["runs"].append(rid)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    out.update(run=rid, status=r["status"], step=r["current_step"])
    return out


def seed_state(folder: Path, state_path: Path) -> None:
    """감시를 시작할 때 이미 있는 파일은 기준 실행에 들어간 것으로 본다."""
    from axagent.ingest.exclude import expand_inputs

    files, _ = expand_inputs([str(folder)])
    state = {"seen": {_sha(Path(f)): {"file": Path(f).name, "run": "기준", "at": time.strftime("%Y-%m-%d %H:%M")}
                      for f in files}, "runs": []}
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
