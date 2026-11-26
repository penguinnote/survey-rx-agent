"""파일 읽기 정확도 시험 (11/21 다). 내용을 미리 아는 기준 파일(tests/read_fixtures.py)을 만들어 읽고, 정답과 칸 단위,
글자 단위로 비교한다. 원본 보관본의 해시가 원본과 같은지도 본다. 실제 회사 자료는 쓰지 않는다.

    .venv/bin/python scripts/read_accuracy.py                 # 표를 화면에
    .venv/bin/python scripts/read_accuracy.py --out docs/archive/파일읽기_정확도.md
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import tempfile
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "src"))

from read_fixtures import build_all  # noqa: E402

from axagent.ingest.readers import ReadError, judge, read_any, save_raw  # noqa: E402


def _norm(s: str) -> str:
    return " ".join(unicodedata.normalize("NFC", s).split())


def compare(case, f) -> dict:
    """칸 단위: 정답 표의 칸 이름과 값마다 같은 이름의 읽은 표, 같은 자리 값이 글자까지 같은지. 글자 단위: 본문을 공백 정리 후
    맞는 글자 수 ÷ 긴 쪽 글자 수."""
    got = {t.source: t for t in (f.tables if f else [])}
    cells = ok = 0
    wrong: list[str] = []
    expected_loss = 0
    for src, cols, rows in case.tables:
        t = got.get(src)
        grid = [cols, *rows]
        rgrid = [t.columns, *t.rows] if t else []
        for i, row in enumerate(grid):
            for j, v in enumerate(row):
                cells += 1
                r = rgrid[i][j] if i < len(rgrid) and j < len(rgrid[i]) else None
                if r is not None and unicodedata.normalize("NFC", r) == v:
                    ok += 1
                elif (src, i - 1, j) in case.lost:                      # i - 1 = -1은 칸 이름 행
                    expected_loss += 1
                    wrong.append(f"{src} {i}행 {j + 1}열: 정답 {v!r}, 읽음 {r!r}(한계, 경고로 알림)")
                else:
                    wrong.append(f"{src} {i}행 {j + 1}열: 정답 {v!r}, 읽음 {r!r}")
        if t and len(t.rows) != len(rows):
            wrong.append(f"{src}: 행 수 정답 {len(rows)}, 읽음 {len(t.rows)}")
    for src in got:
        if src not in {x[0] for x in case.tables}:
            wrong.append(f"정답에 없는 표를 읽음: {src}")
    a, b = _norm(case.text), _norm(f.text if f else "")
    if a or b:
        m = sum(x.size for x in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
        text_rate = m / max(len(a), len(b))
        if text_rate < 1:
            wrong.append(f"본문: 정답 {len(a)}자, 읽음 {len(b)}자, 맞는 글자 {m}자")
    else:
        text_rate = None
    return {"cells": cells, "ok": ok, "loss": expected_loss, "cell_rate": ok / cells if cells else None,
            "text_rate": text_rate, "wrong": wrong}


def run(tmp: Path) -> list[dict]:
    out = []
    for c in build_all(tmp / "fx"):
        err, f = None, None
        try:
            f = read_any(c.path)
        except ReadError as e:
            err = str(e)
        j = judge(f, err)
        saved, digest = save_raw(c.path, tmp / "raw")
        same = hashlib.sha256(c.path.read_bytes()).hexdigest() == digest == hashlib.sha256(saved.read_bytes()).hexdigest()
        cmp = compare(c, f)
        warns = (f.warnings if f else [err or ""])
        missing = [w for w in c.warn if not any(w in x for x in warns + [j["why"]])]
        out.append({"case": c, "judge": j, "cmp": cmp, "hash_ok": same, "warnings": warns, "missing_warn": missing})
    for p in sorted((ROOT / "tests" / "fixtures" / "hwp").glob("*.hwp")):       # 공개 픽스처: 정답 없음
        err, f = None, None
        try:
            f = read_any(p)
        except ReadError as e:
            err = str(e)
        j = judge(f, err)
        out.append({"public": p.name, "judge": j, "via": f.via if f else [], "warnings": f.warnings if f else [err]})
    return out


def table(results: list[dict]) -> str:
    def pct(v):
        return "—" if v is None else f"{v * 100:.1f}%"

    lines = ["| 형식 | 파일 | 상태(기대 → 판정) | 칸 일치 | 글자 일치 | 원본 보관 해시 | 경고 | 틀린 곳 |", "|---|---|---|---|---|---|---|---|"]
    for r in results:
        if "public" in r:
            j = r["judge"]
            lines.append(f"| HWP(공개 픽스처, 정답 없음) | {r['public'][:28]}… | {j['status']} | — | 글자 {j['chars']}자, 표 행 {j['rows']}개 | — | "
                         f"{len(r['warnings'])}개 | 경로 {'+'.join(r['via'])} |")
            continue
        c, j, m = r["case"], r["judge"], r["cmp"]
        stat = f"{c.status} → {j['status']}" + ("" if c.status == j["status"] else " (다름)")
        cell = "—" if m["cell_rate"] is None else f"{m['ok']}/{m['cells']} ({pct(m['cell_rate'])})"
        warn = f"{len(r['warnings'])}개" + (f", 빠진 경고: {', '.join(r['missing_warn'])}" if r["missing_warn"] else "")
        wrong = "<br>".join(x.replace("|", "\\|").replace("\n", "\\n") for x in m["wrong"][:4]) or "없음"
        lines.append(f"| {c.fmt} | {unicodedata.normalize('NFC', c.name)} | {stat} | {cell} | {pct(m['text_rate'])} | "
                     f"{'같음' if r['hash_ok'] else '다름'} | {warn} | {wrong} |")
    return "\n".join(lines)


def summary(results: list[dict]) -> str:
    by: dict[str, list[int]] = {}
    for r in results:
        if "public" in r:
            continue
        m = r["cmp"]
        b = by.setdefault(r["case"].fmt, [0, 0, 0, 0, 0])
        b[0] += m["ok"]
        b[1] += m["cells"]
        b[2] += m["loss"]
        b[3] += 1
        b[4] += int(r["case"].status == r["judge"]["status"])
    lines = ["| 형식 | 파일 수 | 칸 일치 | 한계로 못 읽은 칸(경고) | 상태 판정 맞음 |", "|---|---|---|---|---|"]
    for k, (ok, n, loss, files, st) in by.items():
        lines.append(f"| {k} | {files} | {'—' if not n else f'{ok}/{n} ({ok / n * 100:.1f}%)'} | {loss} | {st}/{files} |")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as d:
        res = run(Path(d))
    text = "## 형식별 요약\n\n" + summary(res) + "\n\n## 파일별\n\n" + table(res) + "\n"
    print(text)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
