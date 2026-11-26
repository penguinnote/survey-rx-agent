"""주관식 묶기 시험. 행사 참가자 설문의 '좋았던 점과 아쉬운 점' 답을 묶음표로 묶고, 정답을 먼저 정해 쓴 가상 시험 세트로 채점한다.

- 묶음표: docs/assets/study/feedback_clusters.csv(일반 낱말로 지은 가정 묶음, 열쇠말과 정의).
- 시험 세트: tests/fixtures/feedback_dev_120.csv(개발, 방법을 고칠 때 봄), feedback_check_120.csv(확인, 방법을 잠근 뒤 한 번만 채점).
  둘 다 실제 고객 답 없이 새로 지은 가상 문장이고, 쓴 사람과 묶는 모델이 다르다.
- 규칙(열쇠말)과 모델(study_coding) 각각 정답과 묶음 집합이 똑같은 비율, 묶음별 정밀도·재현율·κ, 유형별 정확 일치, 모델이 틀린 예.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from axagent.study import assets as A

ROOT = Path(__file__).resolve().parents[3]
DEV = ROOT / "tests" / "fixtures" / "feedback_dev_120.csv"
CHECK = ROOT / "tests" / "fixtures" / "feedback_check_120.csv"
OUT = ROOT / "data" / "feedback" / "dev_eval.json"
CHECK_OUT = ROOT / "data" / "feedback" / "check_eval.json"
DB = ROOT / "data" / "feedback" / "llm.sqlite"
LABEL = "가상 시험 세트(개발) · 정답을 먼저 정하고 쓴 가상 답 120개 · 실제 고객 답 아님"
CHECK_LABEL = "가상 시험 세트(확인) · 방법을 잠근 뒤 한 번 채점한 가상 답 120개 · 실제 고객 답 아님"


def codebook() -> list[dict]:
    return [{"aspect": r["측면"], "cid": r["묶음 ID"], "name": r["이름"], "keywords": [k for k in r["열쇠말"].split(";") if k],
             "define": r.get("정의", "")} for r in A.read_csv("feedback_clusters.csv")]


def rule_label(text: str, book: list[dict]) -> dict[str, list[str]]:
    """측면마다 열쇠말이 맞는 묶음 모두(한 답에 좋았던 점과 아쉬운 점이 함께 있음). 없으면 빈 목록."""
    out: dict[str, list[str]] = {}
    for asp in dict.fromkeys(c["aspect"] for c in book):
        out[asp] = [c["cid"] for c in book if c["aspect"] == asp and any(k in text for k in c["keywords"])]
    return out


def parse(v: str) -> set[str]:
    v = (v or "").strip()
    return set() if v in ("", "없음") else {x.strip() for x in v.replace(",", ";").split(";") if x.strip()}


def load_set(path: Path = DEV) -> list[dict]:
    """시험 세트 CSV(응답 ID, 원문, 정답(좋았던 점), 정답(아쉬운 점), 유형)."""
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    if not rows:
        return []
    cols = list(rows[0])
    pick = lambda *keys: next((c for c in cols if any(k in c for k in keys)), None)   # noqa: E731
    cid, ctext, cg, ci, ct = pick("응답 ID", "ID"), pick("원문"), pick("좋았던"), pick("아쉬운"), pick("유형")
    return [{"id": r[cid], "text": r[ctext], "good": parse(r[cg]), "improve": parse(r[ci]), "type": r.get(ct, "") if ct else ""} for r in rows]


def kappa(a: list[bool], b: list[bool]) -> float | None:
    """두 판정(있음/없음)의 코헨 κ."""
    n = len(a)
    if not n:
        return None
    po = sum(1 for x, y in zip(a, b) if x == y) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return None if pe >= 1 else (po - pe) / (1 - pe)


def score(items: list[dict], pred: dict[str, dict], book: list[dict]) -> dict[str, Any]:
    asps = list(dict.fromkeys(c["aspect"] for c in book))
    exact = []
    by_type: dict[str, list[bool]] = {}
    for it in items:
        p = pred.get(it["id"], {})
        ok = set(p.get(asps[0], [])) == it["good"] and set(p.get(asps[1], [])) == it["improve"]
        exact.append(ok)
        by_type.setdefault(it["type"], []).append(ok)
    per = []
    for c in book:
        truth = [c["cid"] in (it["good"] if c["aspect"] == asps[0] else it["improve"]) for it in items]
        got = [c["cid"] in set(pred.get(it["id"], {}).get(c["aspect"], [])) for it in items]
        tp = sum(1 for x, y in zip(truth, got) if x and y)
        per.append({"cid": c["cid"], "name": c["name"], "n_truth": sum(truth), "n_pred": sum(got),
                    "precision": tp / sum(got) if sum(got) else None, "recall": tp / sum(truth) if sum(truth) else None,
                    "kappa": kappa(truth, got)})
    ks = [x["kappa"] for x in per if x["kappa"] is not None]
    return {"exact": sum(exact), "n": len(items), "exact_rate": sum(exact) / len(items) if items else None,
            "by_type": {t: {"n": len(v), "exact": sum(v), "rate": sum(v) / len(v)} for t, v in sorted(by_type.items())},
            "per_cluster": per, "kappa_mean": sum(ks) / len(ks) if ks else None, "flags": exact}


def run(llm=None, path: Path = DEV, run_id: str = "feedback:dev") -> dict[str, Any]:
    """규칙과 모델(있으면) 채점. 모델 결과는 llm의 응답 캐시에 남아 다시 돌려도 호출 0."""
    from axagent.study import ai

    book = codebook()
    items = load_set(path)
    rule_pred = {it["id"]: rule_label(it["text"], book) for it in items}
    res: dict[str, Any] = {"label": LABEL, "set": str(path.name), "rule": score(items, rule_pred, book)}
    if llm is not None:
        try:
            model_pred = ai.feedback_labels(llm, {it["id"]: it["text"] for it in items}, book, run_id=run_id)
        except Exception as e:  # noqa: BLE001  캐시 재생인데 캐시가 없거나 모델을 부를 수 없음
            res["model_note"] = f"모델 점수 없음 · {type(e).__name__}"
            res["rule"].pop("flags", None)
            return res
        fallback = sum(1 for v in model_pred.values() if v.get("_method", "").startswith("규칙"))
        res["model_fallback"] = fallback
        if items and fallback == len(items):            # 모델 답이 하나도 없으면 규칙 결과를 모델 점수로 쓰지 않음
            res["model_note"] = "모델 답 없음(모델을 부르지 못했거나 모든 답이 인용 검사에 걸림) · 모델 점수 없음"
            res["rule"].pop("flags", None)
            return res
        sc = score(items, model_pred, book)
        res["model"] = sc
        asps = list(dict.fromkeys(c["aspect"] for c in book))
        wrong = [it for it, ok in zip(items, sc["flags"]) if not ok][:5]
        res["model_wrong"] = [{"id": it["id"], "text": it["text"], "type": it["type"],
                               "truth": f"{';'.join(sorted(it['good'])) or '없음'} / {';'.join(sorted(it['improve'])) or '없음'}",
                               "model": f"{';'.join(model_pred[it['id']].get(asps[0], [])) or '없음'} / "
                                        f"{';'.join(model_pred[it['id']].get(asps[1], [])) or '없음'}"} for it in wrong]
    for k in ("rule", "model"):
        if k in res:
            res[k].pop("flags", None)
    return res


def save(res: dict, out: Path = OUT) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def load(out: Path = OUT) -> dict | None:
    try:
        return json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
