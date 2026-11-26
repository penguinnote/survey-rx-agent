"""실제 모델 참고값에 쓸 기록 파일을 만든다 (11/21 3부 E). 화면은 이 파일만 읽는다(다른 시험 DB가 생겨도 참고값이 안 바뀜).

    .venv/bin/python scripts/make_reference.py                       # data 아래 모든 sqlite(시연 고정본 뺌)로 만듦
    .venv/bin/python scripts/make_reference.py --from a.sqlite b.sqlite

기록에는 단계와 모델마다 호출당 평균 시간(초), 호출 수, 원래 DB 경로, 기록 시각만 남긴다. 보낸 글이나 답은 남기지 않는다.
원래 DB는 모두 가상 데이터로 실제 모델을 부른 시험 기록이다(주최 측 데이터 아님). 읽기 전용으로 연다.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "assets" / "real_reference.json"
STEPS = {"map", "knowledge", "cause_coding", "orchestrate", "prescribe", "card", "review", "evaluate", "actionplan",
         "questionnaire", "interview"}                 # 파이프라인 단계만 남긴다(호출 형식 시험 이름은 뺌)


def build(paths: list[Path]) -> dict:
    sys.path.insert(0, str(ROOT / "src"))
    from axagent.llm import reference as rf

    rec = rf.latest_record([p for p in paths if p.exists()])
    if rec is None:
        raise SystemExit("실제 모델 기록이 없습니다")

    def rel(x: dict) -> dict:
        p = Path(x["path"])
        try:
            p = p.relative_to(ROOT)
        except ValueError:
            pass
        return {**x, "path": str(p)}

    tm = [{"task": t, "model": m, **rel(v)} for (t, m), v in sorted(rec["by_task_model"].items()) if t in STEPS]
    bm = [{"model": m, **rel(v)} for m, v in sorted(rec["by_model"].items())]
    al = rel(rec["all"])
    return {"note": "실제 모델 참고값 기록(scripts/make_reference.py). 가상 데이터 시험의 호출당 평균 시간만",
            "sources": sorted({x["path"] for x in tm + bm + [al]}), "by_task_model": tm, "by_model": bm, "all": al}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="src", nargs="*", default=None)
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    sys.path.insert(0, str(ROOT / "src"))
    from axagent.llm.reference import candidates

    paths = [Path(p) if Path(p).is_absolute() else ROOT / p for p in a.src] if a.src else candidates(ROOT / "data")
    out = build(paths)
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"기록 {len(out['by_task_model'])}줄: {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
