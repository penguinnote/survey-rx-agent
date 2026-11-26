"""주관식 묶기 (설계 A-6 5단계). 11번은 순간, 함께하는 사람, 나누는 방식 세 측면으로 따로 묶는다.

- 묶음표는 버전으로 고정. 첫 주에는 중간 점검(시연 데이터는 3일차) 때 측면별 묶음표를 확정하고, 그 뒤로는 기존 묶음으로 분류.
  새 묶음은 후보로 올려 사람이 승인하면 묶음표 다음 버전에 들어간다.
- P1은 규칙 대체: 묶음표 열쇠말로 분류(측면마다 열쇠말이 가장 많이 맞는 묶음, 같으면 글에서 먼저 나온 것).
  P2에서 AI 분류(구조화 출력, 인용 검사)를 얹고 실패하면 이 규칙으로 돌아간다.
- 가상 응답의 정답 꼬리표가 있으면 정확도를 잰다.
"""

from __future__ import annotations

import os

from collections import Counter, defaultdict
from typing import Any

from axagent.study import assets as A

ASPECT_KEYS = ("순간", "함께", "나눔")
NONE = "없음"
# 규칙 대체의 새 묶음 후보 열쇠말(측면, 후보 키, 이름, 열쇠말). AI 분류가 붙으면 AI가 후보를 낸다
RULE_CANDIDATES = [("순간", "NEW-PET", "반려동물과 찍는 연말", ["강아지", "고양이", "반려", "댕댕", "냥이", "반려견", "반려묘"])]


def table(ss, study_id: str, until: float | None = None) -> dict:
    """지금 쓰는 묶음표(확정된 마지막 버전). 확정 전이면 기본 묶음표(v0, 확정 전)."""
    hist = [h for h in ss.history(study_id, "cluster_table") if until is None or h["created_at"] < until]
    if hist:
        h = hist[-1]
        return {**h["data"], "version": h["version"], "confirmed": True}
    return {"clusters": A.clusters(), "version": 0, "confirmed": False}


def confirm_table(ss, study_id: str, clusters: list[dict], note: str, now: float | None = None, by: str = "담당자") -> int:
    return ss.put(study_id, "cluster_table", {"clusters": clusters, "note": note}, by=by, now=now)


def rule_label(text: str, clusters: list[dict]) -> dict[str, str]:
    t = text or ""
    out = {}
    for asp in ASPECT_KEYS:
        best, best_key = None, None
        for c in clusters:
            if c["aspect"] != asp:
                continue
            hits = [t.find(k) for k in c["keywords"] if k and k in t]
            if not hits:
                continue
            key = (-len(hits), min(hits))
            if best_key is None or key < best_key:
                best, best_key = c["cid"], key
        out[asp] = best or NONE
    return out


def rule_candidates(text: str) -> list[tuple[str, str, str]]:
    return [(asp, key, name) for asp, key, name, words in RULE_CANDIDATES if any(w in (text or "") for w in words)]


def label_all(ss, study_id: str, kept: list[dict], *, until: float | None = None, llm: Any = None) -> dict:
    """남긴 응답의 11번을 세 측면으로 묶는다. llm이 있으면 AI 분류(P2), 없거나 실패하면 규칙."""
    tb = table(ss, study_id, until)
    clusters = tb["clusters"]
    texts = {r["resp_id"]: r["answers"].get("Q11", "") for r in kept if (r["answers"].get("Q11") or "").strip()}
    # C-추가9: 이미 묶은 답은 저장된 결과를 그대로 쓰고, 새 답만 묶는다. 캐시 재생 모드면 새 답은 규칙 분류로(그 건만)
    saved = (ss.get_art(study_id, "cluster_labels") or {}) if hasattr(ss, "get_art") else {}
    old_labels = {k: v for k, v in (saved.get("labels") or {}).items() if k in texts}
    new_texts = {k: v for k, v in texts.items() if k not in old_labels}
    method, labels, ai_cands = saved.get("method") or "규칙 대체", dict(old_labels), list(saved.get("cands") or [])
    strict = bool(getattr(llm, "strict_cache", False))
    no_ai = os.environ.get("AX_STUDY_NO_AI_CODING") == "1"       # 비용 상한 때 주관식 묶기는 규칙으로(실제 모델 한 바퀴 선택)
    if new_texts and llm is not None and not strict and not no_ai:
        try:
            from axagent.study import ai

            got, cands_new = ai.cluster_labels(llm, new_texts, clusters, study_id=study_id)
            labels.update(got)
            ai_cands += cands_new
            method = "AI 분류(검사 통과)"
        except Exception:  # noqa: BLE001  모델 실패는 규칙으로
            labels.update({rid: rule_label(t, clusters) for rid, t in new_texts.items()})
            method = "규칙 대체(AI 실패)"
    elif new_texts:
        labels.update({rid: rule_label(t, clusters) for rid, t in new_texts.items()})
        if old_labels:
            method = f"{method} · 새 답 {len(new_texts)}건 규칙 분류"
    known = {c["cid"] for c in clusters}
    cand: dict[str, dict] = {}
    for rid, t in texts.items():
        found = [(c["aspect"], c["key"], c["name"]) for c in ai_cands if rid in c["ids"]]
        if not found and (not ai_cands or rid in new_texts):
            found = rule_candidates(t)
        for asp, key, name in found:
            if key in known:
                continue
            d = cand.setdefault(key, {"key": key, "name": name, "aspect": asp, "ids": [], "quotes": []})
            d["ids"].append(rid)
            if len(d["quotes"]) < 3:
                d["quotes"].append({"id": rid, "text": t})
    for d in cand.values():
        d["n"] = len(d["ids"])
    names = {c["cid"]: c for c in clusters}
    summary: dict[str, Any] = {"table_version": tb["version"], "confirmed": tb["confirmed"], "method": method,
                               "candidates": sorted(cand.values(), key=lambda x: -x["n"]), "aspects": {}}
    n = len(texts)
    for asp in ASPECT_KEYS:
        cnt = Counter(lab[asp] for lab in labels.values())
        ids = defaultdict(list)
        for rid, lab in labels.items():
            ids[lab[asp]].append(rid)
        rows = []
        for c in [c for c in clusters if c["aspect"] == asp]:
            rows.append({"cid": c["cid"], "name": c["name"], "n": cnt.get(c["cid"], 0), "rate": cnt.get(c["cid"], 0) / n if n else None,
                         "ids": sorted(ids.get(c["cid"], [])), "gift": c.get("gift", False)})
        rows.sort(key=lambda r: -r["n"])
        summary["aspects"][asp] = {"name": A.ASPECTS[asp], "rows": rows, "none": cnt.get(NONE, 0), "n": n}
    cand_ids = {rid for c in cand.values() for rid in c["ids"]}
    acc = accuracy(labels, kept, cand_ids)
    summary_store = {"labels": labels, "method": method, "cands": ai_cands}
    if acc:
        summary["accuracy"] = acc
    summary["names"] = {k: v["name"] for k, v in names.items()}
    return {"labels": labels, "summary": summary, "store": summary_store}


def accuracy(labels: dict[str, dict], kept: list[dict], cand_ids: set[str] | None = None) -> dict | None:
    """가상 응답 정답 꼬리표 대비 정확도(측면별, 세 측면 모두 맞은 비율). 정답이 새 묶음 후보(NEW-…)인 답은 '없음'이면서
    새 묶음 후보로 올라갔으면 맞은 것으로 센다(묶음표에 없는 묶음은 후보로 올리는 것이 정답)."""
    truth = {r["resp_id"]: (r.get("truth") or {}).get("Q11") for r in kept if (r.get("truth") or {}).get("Q11")}
    ids = [i for i in labels if i in truth]
    if not ids:
        return None
    cand_ids = cand_ids or set()

    def hit(i: str, asp: str) -> bool:
        t = truth[i][asp]
        return labels[i][asp] == t or (t.startswith("NEW-") and labels[i][asp] == NONE and i in cand_ids)
    out = {}
    for asp in ASPECT_KEYS:
        ok = sum(1 for i in ids if hit(i, asp))
        out[asp] = {"ok": ok, "n": len(ids), "rate": ok / len(ids)}
    allok = sum(1 for i in ids if all(hit(i, a) for a in ASPECT_KEYS))
    out["all"] = {"ok": allok, "n": len(ids), "rate": allok / len(ids)}
    return out
