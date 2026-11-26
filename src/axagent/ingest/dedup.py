"""같은 내용 파일 (11/22 규모 시험). 지금까지는 파일이 바이트까지 완전히 같을 때만 한 번 읽었다. 같은 자료를 CSV와 엑셀로 한 번씩,
문서를 다시 저장하거나 다시 스캔해 넣는 일이 잦아(연금 과제: 파일 315개 중 고유 문서 160건) 내용으로 본다.

- 표: 같은 표 종류(매핑한 표준 표)의 두 파일에서 매핑한 칸의 값(표준 형식으로 바꾼 값)으로 만든 행이 거의 모두 겹치면
  (겹친 행 ÷ 두 표 중 큰 표의 행, 기준은 thresholds.csv '같은 내용 표 행 겹침 기준') 뒤 파일을 같은 내용 파일로 보고 표준 표에는
  한 번만 넣는다. 한 파일 안의 같은 행은 그대로 둔다(실제로 같은 주문일 수 있음). 월별 파일과 1년치 합본처럼 한쪽이 다른 쪽에
  들어 있기만 한 경우는 같은 내용으로 보지 않는다(큰 표 기준이라).
- 문서: 정규화한 본문(NFC, 띄어쓰기·줄바꿈·문장부호 뺌)이 같거나, 8자 조각을 내용으로 골라(crc32가 16의 배수인 조각) 만든 조각
  집합의 겹침(자카드)이 기준('같은 내용 문서 글 겹침 기준') 이상이면 지식 추출에는 한 번만 쓴다.
- 원본은 모두 보관한다. 어느 파일과 같은지는 파일 읽기 요약과 열 매핑 카드에 보이고, 데이터 담당자가 카드에서 되돌릴 수 있다
  (mapping_extras.use_duplicates에 넣은 파일은 같은 내용이어도 쓴다).
"""

from __future__ import annotations

import re
import unicodedata
import zlib
from collections import Counter
from typing import Any

SHINGLE, SAMPLE = 8, 16
SHORT = 20_000                  # 이보다 짧은 글은 조각을 고르지 않고 모두 쓴다(짧은 글에서 고른 조각이 적어 겹침이 흔들림)
_STRIP = re.compile(r"[\s\W_]+", re.UNICODE)


def _cell(field: Any, v: Any) -> str:
    """칸 값을 표준 형식으로(CSV의 '12'와 엑셀의 12, 날짜 글과 날짜 값, 엑셀 날짜 숫자를 같게)."""
    from axagent.ingest.mapping import convert

    try:
        x = convert(field, v) if field is not None else v
    except Exception:  # noqa: BLE001 — 바꿀 수 없는 값은 글 그대로
        x = v
    if isinstance(x, float) and x.is_integer():
        x = int(x)
    return "" if x is None else str(x).strip()


def row_signature(t: Any, table: Any) -> Counter:
    """매핑한 칸 값으로 만든 행들의 여러 집합(같은 행이 몇 번 있는지까지)."""
    from axagent.ingest.standard import TABLES

    spec = TABLES.get(t.target_table) if t.target_table else None
    idx = {c: i for i, c in enumerate(table.columns)}
    cols = sorted(((a.target, idx[a.column]) for a in t.columns if a.column in idx), key=lambda x: x[0])
    qcols = [idx[q] for q in t.question_columns if q in idx]
    out: Counter = Counter()
    for row in table.rows:
        key = tuple(_cell(spec.field(name) if spec else None, row[i] if i < len(row) else None) for name, i in cols)
        if qcols:
            key += tuple(_cell(None, row[i] if i < len(row) else None) for i in qcols)
        out[key] += 1
    return out


def table_duplicates(m: Any, tables: dict[str, Any], files: dict[str, str], threshold: float,
                     keep: set[str] = frozenset()) -> list[dict]:
    """같은 표 종류 안에서 행이 거의 모두 겹치는 표. 앞(원본 표 ID 순) 표를 남기고 뒤 표를 같은 내용으로 본다.
    keep에 든 파일의 표는 같은 내용이어도 쓴다(데이터 담당자가 되돌림)."""
    by_target: dict[str, list[Any]] = {}
    for t in m.tables:
        if t.target_table and t.source_id in tables:
            by_target.setdefault(t.target_table, []).append(t)
    out = []
    for target, ts in by_target.items():
        sigs = {t.source_id: row_signature(t, tables[t.source_id]) for t in ts}
        sizes = {k: sum(v.values()) for k, v in sigs.items()}
        dup: set[str] = set()
        ordered = sorted(ts, key=lambda t: t.source_id)
        for i, a in enumerate(ordered):
            if a.source_id in dup:
                continue
            for b in ordered[i + 1:]:
                if b.source_id in dup or files.get(b.source_id) == files.get(a.source_id):
                    continue
                na, nb = sizes[a.source_id], sizes[b.source_id]
                if not na or not nb or min(na, nb) / max(na, nb) < threshold:
                    continue
                inter = sum((sigs[a.source_id] & sigs[b.source_id]).values())
                share = inter / max(na, nb)
                if share >= threshold:
                    dup.add(b.source_id)
                    out.append({"kind": "표", "source_id": b.source_id, "file": files.get(b.source_id, ""),
                                "same_as_source": a.source_id, "same_as": files.get(a.source_id, ""), "target": target,
                                "overlap": round(share, 4), "rows": nb, "kept": files.get(b.source_id, "") in keep})
    return out


def normalize_text(s: str) -> str:
    return _STRIP.sub("", unicodedata.normalize("NFC", s or "")).lower()


def _shingles(norm: str) -> set[int]:
    every = 1 if len(norm) < SHORT else SAMPLE
    out = set()
    for i in range(0, max(0, len(norm) - SHINGLE + 1)):
        h = zlib.crc32(norm[i:i + SHINGLE].encode("utf-8"))
        if h % every == 0:
            out.add(h)
    return out


def doc_duplicates(texts: dict[str, str], threshold: float, keep: set[str] = frozenset()) -> list[dict]:
    """정규화한 본문이 같거나 거의 같은 문서. 앞(파일 이름 순) 문서를 남긴다. 길이가 기준 비율보다 차이 나면 비교하지 않는다."""
    names = sorted(n for n, t in texts.items() if (t or "").strip())
    norm = {n: normalize_text(texts[n]) for n in names}
    exact: dict[int, str] = {}
    out, dup = [], set()
    for n in names:
        h = zlib.crc32(norm[n].encode("utf-8")) ^ len(norm[n])
        if h in exact and norm[exact[h]] == norm[n]:
            dup.add(n)
            out.append({"kind": "문서", "file": n, "same_as": exact[h], "similarity": 1.0, "kept": n in keep})
        else:
            exact.setdefault(h, n)
    rest = [n for n in names if n not in dup and norm[n]]
    sh = {n: _shingles(norm[n]) for n in rest}
    for i, a in enumerate(rest):
        if a in dup:
            continue
        for b in rest[i + 1:]:
            if b in dup:
                continue
            la, lb = len(norm[a]), len(norm[b])
            if min(la, lb) / max(la, lb) < threshold:
                continue
            sa, sb = sh[a], sh[b]
            if not sa or not sb:
                sim = 1.0 if norm[a] == norm[b] else 0.0
            else:
                sim = len(sa & sb) / len(sa | sb)
            if sim >= threshold:
                dup.add(b)
                out.append({"kind": "문서", "file": b, "same_as": a, "similarity": round(sim, 4), "kept": b in keep})
    return out


def skipped(dups: list[dict]) -> set[str]:
    """한 번만 쓰고 뺄 것: 표는 원본 표 ID, 문서는 파일 이름(되돌린 것은 빼지 않음)."""
    return {d["source_id"] if d["kind"] == "표" else d["file"] for d in dups if not d.get("kept")}
