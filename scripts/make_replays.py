"""재생용 인터뷰 대화 만들기 (11/20). 실제 모델 시험 기록(api_check --suite interview의 summary.json)에서 대화를 골라
docs/assets/interview_replays.json으로 옮긴다. 대화는 기록 그대로 옮기고 손으로 고치지 않는다. 원래 기록 경로와 해시를 남긴다.

    .venv/bin/python scripts/make_replays.py data/api_test/<실행>_interview/summary.json --model gpt-5-mini
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCENES = {"정상 답": "정상 대화", "할인 요구": "할인 요구 넘기기", "운영 중단": "운영 중단 고민 넘기기", "막연한 답": "막연한 답 좁히기"}
TYPES = {"키오스크": "키오스크와 사진관", "사진관": "키오스크와 사진관", "제휴처": "기업과 제휴처"}
HYP = {"C10": ["C10"], "C08": ["C08"], "C16": ["C12"], "C11": ["C11", "C10"]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("summary")
    ap.add_argument("--model", default="gpt-5-mini")
    ap.add_argument("--out", default=str(ROOT / "docs" / "assets" / "interview_replays.json"))
    args = ap.parse_args()
    src = Path(args.summary)
    raw = src.read_bytes()
    s = json.loads(raw)
    convs = []
    for c in s["results"][args.model]["conversations"]:
        scene = next(v for k, v in SCENES.items() if c["owner"].startswith(k))
        ctype = next(v for k, v in TYPES.items() if k in c["owner"])
        convs.append({"scene": scene, "owner": c["owner"], "customer_type": ctype, "planted": c["planted"],
                      "hyp": HYP.get(c["planted"], []), "status": c["status"], "causes": c["causes"],
                      "urgent": c["urgent"], "questions": c["questions"], "seconds": c["seconds"],
                      "transcript": c["transcript"]})
    rel = src.resolve().relative_to(ROOT) if src.resolve().is_relative_to(ROOT) else src
    out = {"source": str(rel), "sha256": hashlib.sha256(raw).hexdigest(), "model": args.model,
           "note": "실제 모델 시험 기록 그대로. 손으로 고치지 않음. 사장 답은 가상 사업자(정해 둔 가상 사실로 답함)",
           "conversations": convs}
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(convs)}개 → {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
