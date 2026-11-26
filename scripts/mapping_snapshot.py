"""매핑 결과 스냅숏 (11/21 4부). 시연 데이터, M15 데이터, 결함 데이터의 열 매핑 제안을 JSON으로 남긴다.

    .venv/bin/python scripts/mapping_snapshot.py tests/fixtures/mapping_golden.json

tests/test_intake.py가 지금 코드의 매핑 제안이 이 스냅숏과 같은지 본다(회사 데이터 받아들이기 보강 뒤에도 기존 데이터의
매핑이 바뀌지 않는지). 새 칸(joins, round_by)은 비어 있으면 비교에서 뺀다.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))


def datasets(tmp: Path) -> dict[str, list[str]]:
    from demo_seed import write_files
    from fake_defects import write_defect_data
    from fake_m15 import write_m15_data

    return {"demo": write_files(tmp / "demo", docs=True), "demo_j": write_files(tmp / "j", docs=True, extra_personal=24),
            "m15": write_m15_data(tmp / "m15"),
            "defects": write_defect_data(tmp / "defects", hwp_dir=None),
            "defects_single": write_defect_data(tmp / "single", variant="single_round", hwp_dir=None),
            "defects_survey": write_defect_data(tmp / "survey", variant="survey_only", hwp_dir=None)}


def proposal_for(files: list[str]) -> dict:
    from axagent.ingest import mapping as mp
    from axagent.ingest.masking import Pseudonymizer
    from axagent.ingest.readers import read_any

    loaded = []
    for f in files:
        try:
            loaded += [(Path(f).name, t) for t in read_any(Path(f)).tables]
        except Exception:
            continue
    ids = mp.source_ids(loaded)
    pseudo = Pseudonymizer({})
    summaries = [mp.summarize_table(sid, name, t, pseudo) for sid, (name, t) in zip(ids, loaded)]
    tables = {sid: t for sid, (_, t) in zip(ids, loaded)}
    propose = getattr(mp, "propose", None)
    m = propose(summaries, tables)[0] if propose else mp.rule_propose(summaries)
    return normalize(m.model_dump())


def normalize(d: dict) -> dict:
    out = []
    for t in d["tables"]:
        t = {k: v for k, v in t.items() if not (k in ("joins", "round_by") and not v)}
        out.append(t)
    return {"tables": sorted(out, key=lambda t: t["source_id"])}


def snapshot() -> dict:
    with tempfile.TemporaryDirectory() as d:
        return {name: proposal_for(files) for name, files in datasets(Path(d)).items()}


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "tests" / "fixtures" / "mapping_golden.json"
    snap = snapshot()
    out.write_text(json.dumps(snap, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print({k: len(v["tables"]) for k, v in snap.items()}, out)
