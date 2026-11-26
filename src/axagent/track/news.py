"""새 소식 표준 표 (11/23 31부 B). 회차 사이에 들어오는 계약 체결·해지, 방문 결과 같은 소식.

칸: 고객 코드, 날짜, 종류, 내용, 입력한 사람, 출처. 종류는 KINDS 일곱 가지(다른 이름은 맞춰 읽음).
기존 열 매핑 프롬프트를 바꾸지 않으려고 회차 실행의 표준 표가 아니라 이 모듈이 열 이름 동의어로 직접 읽는다(감시 폴더 파일).
"""

from __future__ import annotations

import csv
import re
import unicodedata
from pathlib import Path
from typing import Any

KINDS = ("계약 체결", "계약 해지", "해지 예고", "조건 변경", "방문 결과", "경쟁사 접촉", "기타")
URGENT_KINDS = ("해지 예고", "경쟁사 접촉")           # 반영만 함 금지, 팀장 알림 필수
KIND_ALIASES = {
    "계약 체결": ("계약체결", "신규 계약", "신규계약", "계약", "체결", "신규"),
    "계약 해지": ("계약해지", "해지", "거래 종료", "거래종료", "해지 완료"),
    "해지 예고": ("해지예고", "해지 예정", "해지예정", "해지 검토", "해지 통보", "거래 중단 예고"),
    "조건 변경": ("조건변경", "단가 변경", "조건 조정", "계약 변경"),
    "방문 결과": ("방문결과", "방문", "방문 메모", "상담 결과"),
    "경쟁사 접촉": ("경쟁사접촉", "경쟁사", "타사 접촉", "경쟁 업체", "타사"),
    "기타": ("기타", "그 밖", "etc"),
}
HEADERS = {
    "customer_code": ("고객코드", "고객 코드", "거래처코드", "거래처 코드", "고객번호", "customer_code", "account", "코드"),
    "date": ("날짜", "일자", "등록일", "발생일", "date"),
    "kind": ("종류", "구분", "유형", "소식 종류", "kind", "type"),
    "content": ("내용", "소식", "메모", "내용 요약", "content", "note"),
    "author": ("입력한 사람", "입력자", "작성자", "담당자", "author"),
    "source": ("출처", "경로", "source"),
    "customer_name": ("상호", "거래처명", "거래처 이름", "고객명", "customer_name"),   # 32부: 새 계약 거래처처럼 표에 없는 곳의 이름
}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _n(s: Any) -> str:
    return re.sub(r"[\s_·\-]+", "", unicodedata.normalize("NFC", str(s or ""))).lower()


def norm_kind(v: Any) -> str | None:
    n = _n(v)
    for k, alts in KIND_ALIASES.items():
        if n == _n(k) or n in {_n(a) for a in alts}:
            return k
    return None


def header_map(columns: list[str]) -> dict[str, str]:
    """열 이름 → 표준 칸. 동의어로만 맞춘다(모델 안 씀)."""
    out = {}
    for c in columns:
        n = _n(c)
        for std, alts in HEADERS.items():
            if std not in out.values() and n in {_n(a) for a in alts}:
                out[c] = std
                break
    return out


def read_rows(rows: list[dict], *, source: str) -> tuple[list[dict], list[str]]:
    """표 행 → 새 소식. (소식, 문제). 고객 코드나 내용이 없거나 종류를 모르면 그 행은 문제로."""
    if not rows:
        return [], []
    hm = header_map(list(rows[0].keys()))
    missing = [k for k in ("customer_code", "content") if k not in hm.values()]
    if missing:
        return [], [f"{source}: 필요한 칸이 없음({', '.join(missing)}). 열 이름 {list(rows[0].keys())}"]
    out, problems = [], []
    for i, r in enumerate(rows, start=2):
        v = {std: str(r.get(col) or "").strip() for col, std in hm.items()}
        if not v.get("customer_code") or not v.get("content"):
            problems.append(f"{source} {i}행: 고객 코드나 내용이 비어 있음")
            continue
        kind = norm_kind(v.get("kind")) if v.get("kind") else "기타"
        if kind is None:
            problems.append(f"{source} {i}행: 종류 '{v.get('kind')}'를 모름({', '.join(KINDS)} 중 하나)")
            continue
        d = v.get("date", "")
        if d and not _DATE.match(d):
            problems.append(f"{source} {i}행: 날짜 '{d}' 형식이 YYYY-MM-DD가 아님")
            continue
        row = {"customer_code": v["customer_code"], "date": d, "kind": kind, "content": v["content"],
               "author": v.get("author", ""), "source": v.get("source") or source}
        if v.get("customer_name"):
            row["customer_name"] = v["customer_name"]
        out.append(row)
    return out, problems


def read_file(path: Path) -> tuple[list[dict], list[str]]:
    """CSV나 엑셀 새 소식 파일. 깨진 파일은 문제로 돌려준다(멈추지 않음)."""
    try:
        if path.suffix.lower() in (".xlsx", ".xls"):
            import pandas as pd

            rows = pd.read_excel(path, dtype=str).fillna("").to_dict("records")
        else:
            with path.open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
    except Exception as e:  # noqa: BLE001
        return [], [f"{path.name}: 읽지 못함({type(e).__name__})"]
    return read_rows(rows, source=f"파일:{path.name}")
