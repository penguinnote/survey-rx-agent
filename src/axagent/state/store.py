"""SQLite 상태 저장소. 실행(run), 산출물(artifact), 승인(approval), 이벤트(event)를 저장한다.

산출물은 단계마다 버전을 쌓아 두므로, 검토 반려 후 수정 이력도 그대로 보여 줄 수 있다.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from pydantic import BaseModel

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    pipeline TEXT NOT NULL,
    status TEXT NOT NULL,              -- running | waiting_approval | failed | done
    current_step TEXT,
    config_json TEXT NOT NULL DEFAULT '{}',
    error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS artifacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    key TEXT NOT NULL,
    version INTEGER NOT NULL,
    step TEXT,
    schema_name TEXT,
    data_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    UNIQUE (run_id, key, version)
);
CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    step TEXT NOT NULL,
    status TEXT NOT NULL,              -- pending | approved | rejected
    summary TEXT,
    comment TEXT,
    decided_by TEXT,
    created_at REAL NOT NULL,
    decided_at REAL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    step TEXT,
    kind TEXT NOT NULL,
    message TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS step_visits (
    run_id TEXT NOT NULL,
    step TEXT NOT NULL,
    visits INTEGER NOT NULL,
    PRIMARY KEY (run_id, step)
);
CREATE TABLE IF NOT EXISTS work_times (    -- 승인 카드마다 사람이 쓴 시간 (11/21). 예전 DB도 열 때 이 표가 생긴다
    approval_id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL,
    step TEXT,
    role TEXT,
    opened_at REAL NOT NULL,            -- 카드를 처음 연 때
    decided_at REAL,                    -- 승인이나 반려를 저장한 때
    decision TEXT,
    decided_by TEXT,
    seconds REAL                        -- decided_at - opened_at, 상한(설정값 표)에서 자름
);
CREATE TABLE IF NOT EXISTS run_locks (     -- 한 실행을 두 곳(화면, 터미널)에서 동시에 돌리지 않게
    run_id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    pid INTEGER NOT NULL,
    acquired_at REAL NOT NULL
);
"""


PROTECTED = re.compile(r"^(demo_(fixed(_prev)?|sector)|study_fixed)\.sqlite$")   # 24부: 분야 시연 고정본도, 본선 C: 조사 모드 고정본도


class ProtectedDB(PermissionError):
    """고정본 파일을 앱이나 스크립트가 직접 열려고 함(11/22 16부). 복사본(restore로 만든 작업본)만 연다."""


def guard_protected(path: Path | str) -> None:
    """고정본(demo_fixed.sqlite, demo_fixed_prev.sqlite, demo_sector.sqlite)은 열지 않는다. 밤사이 이전 고정본을 앱의 Store로 열어 파일 머리가 바뀐 일 뒤."""
    if str(path) != ":memory:" and PROTECTED.match(Path(path).name):
        raise ProtectedDB(f"고정본 파일 {Path(path).name}은 직접 열지 않습니다. `scripts/demo_fixed.py restore`로 만든 작업본"
                          "(data/runs/demo.sqlite)이나 복사본을 여세요")


class _Rows:
    """미리 다 읽은 결과. 여러 스레드가 한 연결을 쓸 때 커서가 섞이지 않게 실행과 읽기를 잠금 안에서 끝낸다."""

    def __init__(self, rows: list[Any], lastrowid: int | None, rowcount: int) -> None:
        self._rows, self._i = rows, 0
        self.lastrowid, self.rowcount = lastrowid, rowcount

    def fetchone(self) -> Any:
        if self._i >= len(self._rows):
            return None
        self._i += 1
        return self._rows[self._i - 1]

    def fetchall(self) -> list[Any]:
        rest, self._i = self._rows[self._i:], len(self._rows)
        return rest

    def __iter__(self) -> Iterator[Any]:
        return iter(self.fetchall())


class _SafeConnection:
    """sqlite3 연결을 스레드 사이에서 안전하게. 단계 안에서 동시에 도는 묶음(run_parallel)이 같은 저장소를 읽으면
    한 연결의 문장 캐시가 섞여 'tuple index out of range' 같은 오류가 났다(11/22 16부). 문장마다 잠그고 결과를 다 읽어 돌려준다."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        object.__setattr__(self, "_conn", conn)
        object.__setattr__(self, "_lock", threading.RLock())

    def execute(self, sql: str, params: Any = ()) -> _Rows:
        with self._lock:
            cur = self._conn.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
            return _Rows(rows, cur.lastrowid, cur.rowcount)

    def executemany(self, sql: str, seq: Any) -> _Rows:
        with self._lock:
            cur = self._conn.executemany(sql, seq)
            return _Rows([], cur.lastrowid, cur.rowcount)

    def executescript(self, script: str) -> Any:
        with self._lock:
            return self._conn.executescript(script)

    def __enter__(self) -> Any:
        self._lock.acquire()
        return self._conn.__enter__()

    def __exit__(self, *exc: Any) -> Any:
        try:
            return self._conn.__exit__(*exc)
        finally:
            self._lock.release()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._conn, name, value)


class Store:
    def __init__(self, db_path: Path | str):
        p = Path(db_path)
        guard_protected(p)
        if str(p) != ":memory:":
            p.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(p), check_same_thread=False, isolation_level=None)
        conn.row_factory = sqlite3.Row
        self.db = _SafeConnection(conn)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(_SCHEMA)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(approvals)")}
        if "approver" not in cols:      # 담당 역할 칸 (U1에서 더함)
            self.db.execute("ALTER TABLE approvals ADD COLUMN approver TEXT")
        self._depth = 0

    @contextmanager
    def tx(self) -> Iterator[None]:
        """중첩 가능한 트랜잭션. 단계 결과와 다음 단계 이동을 한 번에 커밋한다."""
        if self._depth == 0:
            self.db.execute("BEGIN IMMEDIATE")
        self._depth += 1
        try:
            yield
        except BaseException:
            self._depth -= 1
            if self._depth == 0:
                self.db.execute("ROLLBACK")
            raise
        self._depth -= 1
        if self._depth == 0:
            self.db.execute("COMMIT")

    # ------------------------------------------------------------------ runs

    def create_run(self, pipeline: str, config: dict[str, Any] | None = None, first_step: str | None = None,
                   run_id: str | None = None) -> str:
        if run_id is None:
            # 첫 ID를 만드는 방식은 그대로(시연 씨앗 결과와 지문이 바뀌지 않게). 같은 초에 실행을 여러 개 만들면 무작위 4자리가
            # 드물게 겹쳐(uuid4, 0~65535) 저장이 막혔다(test_brief). 같은 ID가 있으면 무작위 부분만 다시 뽑는다(최대 5번)
            prefix = time.strftime("%m%d-%H%M%S-")
            run_id = prefix + uuid.uuid4().hex[:4]
            for _ in range(5):
                if self.db.execute("SELECT 1 FROM runs WHERE run_id=?", (run_id,)).fetchone() is None:
                    break
                run_id = prefix + uuid.uuid4().hex[:4]
            else:
                if self.db.execute("SELECT 1 FROM runs WHERE run_id=?", (run_id,)).fetchone() is not None:
                    raise RuntimeError(f"실행 ID가 다섯 번 다시 뽑아도 겹침({prefix}…). 잠시 뒤 다시 시작하세요")
        now = time.time()
        self.db.execute(
            "INSERT INTO runs (run_id, pipeline, status, current_step, config_json, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (run_id, pipeline, "running", first_step, json.dumps(config or {}, ensure_ascii=False), now, now),
        )
        self.event(run_id, None, "created", f"pipeline={pipeline}")
        return run_id

    def get_run(self, run_id: str) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(f"실행을 찾을 수 없습니다: {run_id}")
        d = dict(row)
        d["config"] = json.loads(d.pop("config_json"))
        return d

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT run_id, pipeline, status, current_step, updated_at FROM runs ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def update_run(self, run_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(f"UPDATE runs SET {cols} WHERE run_id = ?", (*fields.values(), run_id))

    # ------------------------------------------------------------------ artifacts

    def put(self, run_id: str, key: str, value: BaseModel | dict | list | str | int | float | None,
            step: str | None = None) -> int:
        if isinstance(value, BaseModel):
            data, schema = value.model_dump_json(), type(value).__name__
        else:
            data, schema = json.dumps(value, ensure_ascii=False, default=str), None
        row = self.db.execute(
            "SELECT COALESCE(MAX(version), 0) FROM artifacts WHERE run_id = ? AND key = ?", (run_id, key)
        ).fetchone()
        version = row[0] + 1
        self.db.execute(
            "INSERT INTO artifacts (run_id, key, version, step, schema_name, data_json, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (run_id, key, version, step, schema, data, time.time()),
        )
        return version

    def get(self, run_id: str, key: str, schema: type[BaseModel] | None = None, version: int | None = None,
            default: Any = None) -> Any:
        if version is None:
            row = self.db.execute(
                "SELECT data_json FROM artifacts WHERE run_id = ? AND key = ? ORDER BY version DESC LIMIT 1",
                (run_id, key),
            ).fetchone()
        else:
            row = self.db.execute(
                "SELECT data_json FROM artifacts WHERE run_id = ? AND key = ? AND version = ?",
                (run_id, key, version),
            ).fetchone()
        if row is None:
            return default
        return schema.model_validate_json(row[0]) if schema else json.loads(row[0])

    def history(self, run_id: str, key: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT version, step, data_json, created_at FROM artifacts WHERE run_id = ? AND key = ? ORDER BY version",
            (run_id, key),
        ).fetchall()
        return [{"version": r["version"], "step": r["step"], "data": json.loads(r["data_json"]),
                 "created_at": r["created_at"]} for r in rows]

    def artifact_keys(self, run_id: str) -> list[str]:
        rows = self.db.execute(
            "SELECT DISTINCT key FROM artifacts WHERE run_id = ? ORDER BY key", (run_id,)
        ).fetchall()
        return [r[0] for r in rows]

    # ------------------------------------------------------------------ approvals

    def request_approval(self, run_id: str, step: str, summary: str, approver: str | None = None) -> int:
        cur = self.db.execute(
            "INSERT INTO approvals (run_id, step, status, summary, approver, created_at) VALUES (?,?,?,?,?,?)",
            (run_id, step, "pending", summary, approver, time.time()),
        )
        return cur.lastrowid

    def pending_approvals(self) -> list[dict[str, Any]]:
        """모든 실행의 대기 중 승인. 오래 기다린 것부터."""
        rows = self.db.execute(
            "SELECT a.*, r.pipeline, r.status AS run_status FROM approvals a JOIN runs r ON r.run_id = a.run_id "
            "WHERE a.status = 'pending' AND r.status = 'waiting_approval' ORDER BY a.created_at"
        ).fetchall()
        return [dict(r) for r in rows]

    def approvals(self, run_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM approvals WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
        return [dict(r) for r in rows]

    def pending_approval(self, run_id: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT * FROM approvals WHERE run_id = ? AND status = 'pending' ORDER BY id DESC LIMIT 1", (run_id,)
        ).fetchone()
        return dict(row) if row else None

    def decide_approval(self, approval_id: int, status: str, comment: str | None, decided_by: str | None) -> None:
        self.db.execute(
            "UPDATE approvals SET status = ?, comment = ?, decided_by = ?, decided_at = ? WHERE id = ?",
            (status, comment, decided_by, time.time(), approval_id),
        )

    # ------------------------------------------------------------------ events / visits

    def event(self, run_id: str, step: str | None, kind: str, message: str = "") -> None:
        self.db.execute(
            "INSERT INTO events (run_id, step, kind, message, created_at) VALUES (?,?,?,?,?)",
            (run_id, step, kind, message, time.time()),
        )

    def events(self, run_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM events WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ locks

    def acquire_lock(self, run_id: str, owner: str, pid: int | None = None) -> bool:
        """실행 잠금을 잡는다. 이미 다른 살아 있는 프로세스가 잡고 있으면 False. 죽은 프로세스의 잠금은 넘겨받는다."""
        pid = os.getpid() if pid is None else pid
        with self.tx():
            row = self.db.execute("SELECT owner, pid FROM run_locks WHERE run_id = ?", (run_id,)).fetchone()
            if row is not None and _alive(row["pid"]) and not (row["pid"] == pid and row["owner"] == owner):
                return False
            self.db.execute(
                "INSERT INTO run_locks (run_id, owner, pid, acquired_at) VALUES (?,?,?,?) "
                "ON CONFLICT (run_id) DO UPDATE SET owner = excluded.owner, pid = excluded.pid, "
                "acquired_at = excluded.acquired_at",
                (run_id, owner, pid, time.time()),
            )
        return True

    def release_lock(self, run_id: str, pid: int | None = None) -> None:
        pid = os.getpid() if pid is None else pid
        self.db.execute("DELETE FROM run_locks WHERE run_id = ? AND pid = ?", (run_id, pid))

    def lock_holder(self, run_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM run_locks WHERE run_id = ?", (run_id,)).fetchone()
        if row is None or not _alive(row["pid"]):
            return None
        return dict(row)

    # ------------------------------------------------------------------ 사람이 쓴 시간 (승인 카드)

    def open_card(self, approval_id: int, run_id: str, step: str | None, role: str | None, at: float | None = None) -> None:
        """승인 카드를 화면에 처음 연 때. 이미 열었던 카드는 그대로 둔다(처음 연 때만 남김)."""
        self.db.execute("INSERT OR IGNORE INTO work_times (approval_id, run_id, step, role, opened_at) VALUES (?, ?, ?, ?, ?)",
                        (approval_id, run_id, step, role, at if at is not None else time.time()))

    def close_card(self, approval_id: int, decision: str, by: str | None, cap_seconds: float,
                   at: float | None = None) -> float | None:
        """승인이나 반려를 저장한 때. 연 때부터 걸린 시간을 상한에서 잘라 남긴다. 연 기록이 없으면(터미널 승인 등) 남기지 않는다."""
        row = self.db.execute("SELECT opened_at, decided_at FROM work_times WHERE approval_id = ?", (approval_id,)).fetchone()
        if row is None or row["decided_at"] is not None:
            return None
        now = at if at is not None else time.time()
        secs = max(0.0, min(now - row["opened_at"], cap_seconds))
        self.db.execute("UPDATE work_times SET decided_at = ?, decision = ?, decided_by = ?, seconds = ? WHERE approval_id = ?",
                        (now, decision, by, secs, approval_id))
        return secs

    def work_times(self, run_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute("SELECT * FROM work_times WHERE run_id = ? ORDER BY opened_at", (run_id,))]

    def visits(self, run_id: str, step: str) -> int:
        row = self.db.execute(
            "SELECT visits FROM step_visits WHERE run_id = ? AND step = ?", (run_id, step)
        ).fetchone()
        return row[0] if row else 0

    def bump_visit(self, run_id: str, step: str) -> int:
        self.db.execute(
            "INSERT INTO step_visits (run_id, step, visits) VALUES (?,?,1) "
            "ON CONFLICT (run_id, step) DO UPDATE SET visits = visits + 1",
            (run_id, step),
        )
        return self.db.execute(
            "SELECT visits FROM step_visits WHERE run_id = ? AND step = ?", (run_id, step)
        ).fetchone()[0]


def _alive(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:      # 다른 사용자의 살아 있는 프로세스
        return True
    return True
