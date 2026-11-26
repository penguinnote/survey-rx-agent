"""판정 규칙 시뮬레이션 (C-추가25 3-2). API 호출 없음, 시드 고정.

캠페인 전 비율 14%(가정, 사후 조사 감지 한계 계산과 같은 값)에서 효과 0, +3%p, +8.8%p와 회당 280명, 2,000명을 곱한 6개 조합.
조합마다 캠페인 전과 후를 각각 이항 추출해 판정 규칙(차이 95% 구간 하한 > 0 상승, 상한 < 0 하락, 나머지 판단 불가)을 적용.
280명은 사후 조사 300명 중 캠페인을 본 사람 몫, 감지 한계 8.8%p. 2,000명은 감지 한계 약 3.1%p.
"""

from __future__ import annotations

import random

from axagent.study.stats import judge

BASE = 0.14
EFFECTS = (0.0, 0.03, 0.088)
NS = (280, 2000)
RUNS = 500
SEED = 20261124


def _binom(rng: random.Random, n: int, p: float) -> int:
    return sum(1 for _ in range(n) if rng.random() < p)


def run(runs: int = RUNS, seed: int = SEED, base: float = BASE) -> list[dict]:
    rng = random.Random(seed)
    out = []
    for eff in EFFECTS:
        for n in NS:
            c = {"상승": 0, "판단 불가": 0, "하락": 0}
            for _ in range(runs):
                c[judge(_binom(rng, n, base), n, _binom(rng, n, base + eff), n)] += 1
            out.append({"effect": eff, "n": n, "runs": runs, **{k: v / runs for k, v in c.items()}, "counts": c})
    return out


def table_md(rows: list[dict]) -> str:
    lines = ["| 실제 변화 | 회당 응답 | 상승 | 판단 불가 | 하락 |", "|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['effect'] * 100:+.1f}%p | {r['n']:,}명 | {r['상승']:.1%} | {r['판단 불가']:.1%} | {r['하락']:.1%} |")
    return "\n".join(lines)


def headline(rows: list[dict]) -> dict[str, float]:
    g = {(r["effect"], r["n"]): r for r in rows}
    return {"효과 0 · 280명 상승 오판": g[(0.0, 280)]["상승"], "효과 0 · 2,000명 상승 오판": g[(0.0, 2000)]["상승"],
            "+3%p · 2,000명 상승 판정": g[(0.03, 2000)]["상승"], "+3%p · 280명 상승 판정": g[(0.03, 280)]["상승"],
            "+8.8%p · 280명 상승 판정": g[(0.088, 280)]["상승"]}
