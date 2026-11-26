"""결정 기록. 모든 화면의 안건화·수정·보류·채택을 결정 표 하나에 남긴다.

data/decisions.sqlite(커밋하지 않음). 시험은 AX_DECISIONS_DB로 다른 파일을 쓴다.
"""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DB = ROOT / "data" / "decisions.sqlite"
SCHEMA = """
CREATE TABLE IF NOT EXISTS decision_log (id INTEGER PRIMARY KEY AUTOINCREMENT, study_id TEXT, at REAL, screen TEXT, target TEXT, decision TEXT,
                                         reason TEXT, level TEXT, before_text TEXT, after_text TEXT);
"""


def db_path() -> Path:
    return Path(os.environ.get("AX_DECISIONS_DB") or DEFAULT_DB)


def connect(path: Path | None = None) -> sqlite3.Connection:
    p = Path(path or db_path())
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.executescript(SCHEMA)
    return con


def log_decision(study_id: str, screen: str, target: str, decision: str, *, reason: str = "", level: str = "", before: str = "",
                 after: str = "", at: float | None = None, path: Path | None = None) -> None:
    con = connect(path)
    con.execute("INSERT INTO decision_log (study_id, at, screen, target, decision, reason, level, before_text, after_text) "
                "VALUES (?,?,?,?,?,?,?,?,?)", (study_id, at or time.time(), screen, target, decision, reason, level, before, after))
    con.commit()
    con.close()


def decisions(study_id: str | None = None, limit: int | None = None, path: Path | None = None) -> list[dict]:
    p = Path(path or db_path())
    if not p.exists():
        return []
    con = connect(p)
    q = "SELECT at, screen, target, decision, reason, level, before_text, after_text FROM decision_log"
    args: tuple = ()
    if study_id:
        q += " WHERE study_id=?"
        args = (study_id,)
    q += " ORDER BY at DESC, id DESC" + (f" LIMIT {int(limit)}" if limit else "")
    out = [dict(zip(("at", "screen", "target", "decision", "reason", "level", "before", "after"), r)) for r in con.execute(q, args)]
    con.close()
    return out


def reset_decisions(study_id: str, path: Path | None = None) -> None:
    p = Path(path or db_path())
    if not p.exists():
        return
    con = connect(p)
    con.execute("DELETE FROM decision_log WHERE study_id=?", (study_id,))
    con.commit()
    con.close()
