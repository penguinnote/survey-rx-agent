"""요청 시 실제 실행 (11/24 37부 2부분). 심사위원이 "지금 실제로 돌려 보라"고 할 때 1~2분 안에 보여 준다.

    .venv/bin/python scripts/live_one.py reset             # 복사본(data/live_one/live.sqlite)을 고정본 그대로 되돌림
    .venv/bin/python scripts/live_one.py run [--budget 0.1] # 새 소식 한 건을 넣고 실제 모델로 갱신 에이전트(응답 캐시 안 씀)
    .venv/bin/python scripts/live_one.py ui [--port 8540]   # 복사본으로 담당자 화면. 오늘 할 일 위에 '실제 모델로 돌리기' 버튼

키는 .env에서 읽고 출력하지 않는다. AX_LLM_PROVIDER가 fake면 openai로 바꿔 부른다. 키나 네트워크가 실패하면 갱신 에이전트가
규칙 대체로 끝나고 화면에 '규칙 대체'로 보인다. 원래 시연 경로(data/runs/demo.sqlite, 응답 캐시 재생)는 건드리지 않는다.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    from axagent.track import live

    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("reset")
    p = sub.add_parser("run")
    p.add_argument("--budget", type=float, help=f"한 번 상한 달러(기본 {live.BUDGET})")
    p = sub.add_parser("ui")
    p.add_argument("--port", type=int, default=8540)
    args = ap.parse_args()
    if args.cmd == "reset":
        print(f"되돌림: {live.reset()}")
        return 0
    if args.cmd == "run":
        if args.budget is not None:
            os.environ["AX_LIVE_ONE_BUDGET"] = str(args.budget)
        x = live.run_one()
        print(f"실행 {x['run']} ({x['status']} @ {x['step']})")
        print(live.summary_line(x))
        if x.get("fallback"):
            print(f"규칙 대체 이유: {x['fallback'][:200]}")
        return 0
    if not live.LIVE_DB.exists():
        live.reset()
    env = {**os.environ, "AX_LIVE_ONE": "1"}
    return subprocess.call([sys.executable, "-m", "axagent.cli", "ui", "--db", str(live.LIVE_DB), "--port", str(args.port),
                            "--run", live.fixed_run("I")], cwd=ROOT, env=env)


if __name__ == "__main__":
    raise SystemExit(main())
