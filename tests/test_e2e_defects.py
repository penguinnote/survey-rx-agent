"""결함을 넣은 가상 데이터로 처음부터 끝까지 (scripts/e2e_defects.py). 시연용 가상 LLM이라 비용 0."""

import importlib.util
import sys
from pathlib import Path


def test_defect_data_runs_end_to_end_and_every_defect_is_handled(tmp_path):
    sys.path.insert(0, str(Path("scripts").resolve()))
    spec = importlib.util.spec_from_file_location("e2e_defects", "scripts/e2e_defects.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    r = mod.run(tmp_path / "e2e")
    failed = [(c["defect"], c["check"], c["evidence"]) for c in r["checks"] if not c["ok"]]
    assert r["status"] == "done", r.get("error")
    assert not failed, failed
    hwp = {"docs_hwp5", "docs_hwpx"} if mod.FIXTURES_HWP.exists() else set()   # HWP 샘플은 git에 없어 있을 때만
    assert {c["defect"] for c in r["checks"]} >= (set(r["planted"]) - {"docs_hwp5", "docs_hwpx"}) | hwp | {"end_to_end"}
    assert [s["step"] for s in r["stops"]] == ["map", "profile", "knowledge", "cause_coding", "actionplan", "questionnaire"]
