"""조사 모드 저장. 기존 실행 기록 DB(같은 SQLite 파일)에 study_* 표를 더한다.

- study: 조사 설정
- study_version: 문항 버전(v1, v2…). 공개하면 published_at과 응답 열쇠
- study_response: 응답 하나(꼬리표 포함)
- study_artifact: 집계 결과, 보고서 버전, 후속 질문, 실행안 후보와 결정, KPI 계획(잠금), 사전과 묶음표 버전, 기록
표는 조사 모드를 처음 쓸 때 만든다(거래처 화면만 쓰는 DB는 그대로).
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from axagent.state.store import Store

_SCHEMA = """
CREATE TABLE IF NOT EXISTS study (
    study_id TEXT PRIMARY KEY,
    title TEXT,
    config_json TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS study_version (
    study_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    questions_json TEXT NOT NULL,
    note TEXT,
    access_json TEXT,
    created_at REAL NOT NULL,
    published_at REAL,
    PRIMARY KEY (study_id, version)
);
CREATE TABLE IF NOT EXISTS study_response (
    resp_id TEXT PRIMARY KEY,
    study_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    channel TEXT,
    submitted_at REAL NOT NULL,
    data_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS study_response_by_study ON study_response (study_id, submitted_at);
CREATE TABLE IF NOT EXISTS study_artifact (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    study_id TEXT NOT NULL,
    key TEXT NOT NULL,
    version INTEGER NOT NULL,
    data_json TEXT NOT NULL,
    by TEXT,
    created_at REAL NOT NULL,
    UNIQUE (study_id, key, version)
);
"""

TABLES = ("study", "study_version", "study_response", "study_artifact")


def _dump(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, sort_keys=True, default=str)


class StudyStore:
    def __init__(self, store: Store):
        self.store = store
        self.db = store.db
        self.db.executescript(_SCHEMA)

    # ------------------------------------------------------------------ 조사
    def create(self, study_id: str, config: dict, now: float | None = None) -> str:
        self.db.execute("INSERT OR REPLACE INTO study VALUES (?,?,?,?,?)",
                        (study_id, config.get("product") or "", _dump(config), "설정", now or time.time()))
        return study_id

    def get(self, study_id: str) -> dict | None:
        r = self.db.execute("SELECT * FROM study WHERE study_id=?", (study_id,)).fetchone()
        if r is None:
            return None
        return {"study_id": r["study_id"], "title": r["title"], "config": json.loads(r["config_json"]),
                "status": r["status"], "created_at": r["created_at"]}

    def update_config(self, study_id: str, config: dict) -> None:
        self.db.execute("UPDATE study SET config_json=?, title=? WHERE study_id=?",
                        (_dump(config), config.get("product") or "", study_id))

    def set_status(self, study_id: str, status: str) -> None:
        self.db.execute("UPDATE study SET status=? WHERE study_id=?", (status, study_id))

    def list(self) -> list[dict]:
        return [self.get(r["study_id"]) for r in
                self.db.execute("SELECT study_id FROM study ORDER BY created_at DESC").fetchall()]

    def delete(self, study_id: str) -> None:
        for t in TABLES:
            self.db.execute(f"DELETE FROM {t} WHERE study_id=?", (study_id,))

    # ------------------------------------------------------------------ 문항 버전
    def save_version(self, study_id: str, questions: list[dict], note: str = "", now: float | None = None,
                     version: int | None = None) -> int:
        """초안 저장. 아직 공개 안 한 마지막 버전이 있으면 그 버전을 덮어쓴다."""
        last = self.latest_version(study_id)
        if version is None:
            version = last["version"] if last and last["published_at"] is None else (last["version"] + 1 if last else 1)
        self.db.execute("INSERT OR REPLACE INTO study_version VALUES (?,?,?,?,?,?,?)",
                        (study_id, version, _dump(questions), note, None, now or time.time(), None))
        return version

    def publish(self, study_id: str, version: int, access: dict, now: float | None = None) -> None:
        self.db.execute("UPDATE study_version SET published_at=?, access_json=? WHERE study_id=? AND version=?",
                        (now or time.time(), _dump(access), study_id, version))
        self.set_status(study_id, "응답 받는 중")

    def versions(self, study_id: str) -> list[dict]:
        rows = self.db.execute("SELECT * FROM study_version WHERE study_id=? ORDER BY version", (study_id,)).fetchall()
        return [{"version": r["version"], "questions": json.loads(r["questions_json"]), "note": r["note"],
                 "access": json.loads(r["access_json"]) if r["access_json"] else None,
                 "created_at": r["created_at"], "published_at": r["published_at"]} for r in rows]

    def latest_version(self, study_id: str, published: bool = False) -> dict | None:
        vs = [v for v in self.versions(study_id) if not published or v["published_at"] is not None]
        return vs[-1] if vs else None

    def version(self, study_id: str, version: int) -> dict | None:
        return next((v for v in self.versions(study_id) if v["version"] == version), None)

    # ------------------------------------------------------------------ 응답
    def add_response(self, study_id: str, resp: dict) -> str:
        self.db.execute("INSERT OR REPLACE INTO study_response VALUES (?,?,?,?,?,?)",
                        (resp["resp_id"], study_id, int(resp["version"]), resp.get("channel"), float(resp["submitted_at"]),
                         _dump(resp)))
        return resp["resp_id"]

    def add_responses(self, study_id: str, resps: list[dict]) -> None:
        self.db.executemany("INSERT OR REPLACE INTO study_response VALUES (?,?,?,?,?,?)",
                            [(r["resp_id"], study_id, int(r["version"]), r.get("channel"), float(r["submitted_at"]), _dump(r))
                             for r in resps])

    def responses(self, study_id: str, until: float | None = None) -> list[dict]:
        sql, args = "SELECT data_json FROM study_response WHERE study_id=?", [study_id]
        if until is not None:
            sql += " AND submitted_at<?"
            args.append(until)
        return [json.loads(r["data_json"]) for r in self.db.execute(sql + " ORDER BY submitted_at, resp_id", args).fetchall()]

    def count(self, study_id: str) -> int:
        return self.db.execute("SELECT COUNT(*) FROM study_response WHERE study_id=?", (study_id,)).fetchone()[0]

    # ------------------------------------------------------------------ 산출물
    def put(self, study_id: str, key: str, data: Any, by: str | None = None, now: float | None = None) -> int:
        row = self.db.execute("SELECT MAX(version) FROM study_artifact WHERE study_id=? AND key=?", (study_id, key)).fetchone()
        v = (row[0] or 0) + 1
        self.db.execute("INSERT INTO study_artifact (study_id, key, version, data_json, by, created_at) VALUES (?,?,?,?,?,?)",
                        (study_id, key, v, _dump(data), by, now or time.time()))
        return v

    def get_art(self, study_id: str, key: str, version: int | None = None) -> Any:
        if version is None:
            r = self.db.execute("SELECT data_json FROM study_artifact WHERE study_id=? AND key=? ORDER BY version DESC LIMIT 1",
                                (study_id, key)).fetchone()
        else:
            r = self.db.execute("SELECT data_json FROM study_artifact WHERE study_id=? AND key=? AND version=?",
                                (study_id, key, version)).fetchone()
        return None if r is None else json.loads(r["data_json"])

    def history(self, study_id: str, key: str) -> list[dict]:
        rows = self.db.execute("SELECT version, data_json, by, created_at FROM study_artifact WHERE study_id=? AND key=? "
                               "ORDER BY version", (study_id, key)).fetchall()
        return [{"version": r["version"], "data": json.loads(r["data_json"]), "by": r["by"], "created_at": r["created_at"]}
                for r in rows]

    def log(self, study_id: str, kind: str, message: str, by: str = "", now: float | None = None) -> None:
        self.put(study_id, "log", {"kind": kind, "message": message}, by=by, now=now)

    # ------------------------------------------------------------------ 지문
    def fingerprint(self, study_id: str) -> str:
        """조사 내용 지문(설정, 문항 버전, 응답, 산출물의 내용). 같은 입력이면 같은 값(파일 머리와 무관)."""
        h = hashlib.sha256()
        s = self.get(study_id)
        h.update(_dump(s["config"] if s else None).encode())
        for v in self.versions(study_id):
            h.update(_dump([v["version"], v["questions"], v["note"], v["access"], v["created_at"], v["published_at"]]).encode())
        for r in self.responses(study_id):
            h.update(_dump(r).encode())
        for r in self.db.execute("SELECT key, version, data_json, by, created_at FROM study_artifact WHERE study_id=? "
                                 "ORDER BY key, version", (study_id,)).fetchall():
            h.update(_dump([r["key"], r["version"], r["data_json"], r["by"], r["created_at"]]).encode())
        return h.hexdigest()


def db_path() -> str:
    import os

    from axagent.config import Settings

    return os.getenv("AX_DB_PATH") or str(Settings().db_path)


def open_study(path: Any = None) -> StudyStore:
    return StudyStore(Store(path or db_path()))
