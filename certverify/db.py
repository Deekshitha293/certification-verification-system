"""SQLite storage for jobs, results and the certificate registry.

Certificate files themselves are never stored: only the verification results.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL,
    total INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '[]',
    error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS results (
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    status TEXT NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (job_id, idx)
);
CREATE TABLE IF NOT EXISTS registry (
    platform TEXT NOT NULL,
    cert_id TEXT NOT NULL,
    student_name TEXT NOT NULL,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS registry_cert ON registry(platform, cert_id);
CREATE INDEX IF NOT EXISTS jobs_created ON jobs(created_at);
"""

RUNNING, DONE, FAILED = "running", "done", "failed"


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._local = threading.local()
        with self.connect() as conn:
            conn.executescript(SCHEMA)

    def connect(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            self._local.conn = conn
        return conn

    # ---- jobs
    def create_job(self, job_id: str, kind: str, title: str, total: int, notes: list[str]) -> None:
        with self.connect() as c:
            c.execute("INSERT INTO jobs(id, created_at, kind, title, status, total, notes) VALUES (?,?,?,?,?,?,?)",
                      (job_id, now(), kind, title, RUNNING, total, json.dumps(notes)))

    def save_result(self, job_id: str, idx: int, status: str, data: dict[str, Any], count: bool = True) -> None:
        with self.connect() as c:
            c.execute("INSERT OR REPLACE INTO results(job_id, idx, status, data) VALUES (?,?,?,?)",
                      (job_id, idx, status, json.dumps(data)))
            if count:
                c.execute("UPDATE jobs SET done = done + 1 WHERE id = ?", (job_id,))

    def finish_job(self, job_id: str, status: str = DONE, error: str = "") -> None:
        with self.connect() as c:
            c.execute("UPDATE jobs SET status = ?, error = ? WHERE id = ?", (status, error, job_id))

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        row = self.connect().execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return None
        job = dict(row)
        job["notes"] = json.loads(job["notes"])
        counts = self.connect().execute(
            "SELECT status, COUNT(*) n FROM results WHERE job_id = ? GROUP BY status", (job_id,)).fetchall()
        job["counts"] = {r["status"]: r["n"] for r in counts}
        return job

    def recent_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.connect().execute("SELECT id FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [j for j in (self.get_job(r["id"]) for r in rows) if j]

    def get_results(self, job_id: str) -> list[dict[str, Any]]:
        rows = self.connect().execute("SELECT data FROM results WHERE job_id = ? ORDER BY idx", (job_id,))
        return [json.loads(r["data"]) for r in rows]

    def get_result(self, job_id: str, idx: int) -> dict[str, Any] | None:
        row = self.connect().execute("SELECT data FROM results WHERE job_id = ? AND idx = ?",
                                     (job_id, idx)).fetchone()
        return json.loads(row["data"]) if row else None

    # ---- registry of certificates seen before
    def register(self, platform: str, cert_id: str, student_name: str, job_id: str, source: str) -> None:
        with self.connect() as c:
            c.execute("INSERT INTO registry VALUES (?,?,?,?,?,?)",
                      (platform, cert_id, student_name, job_id, source, now()))

    def history(self, platform: str, cert_id: str, exclude_job: str) -> list[dict[str, Any]]:
        rows = self.connect().execute(
            "SELECT * FROM registry WHERE platform = ? AND cert_id = ? AND job_id != ? ORDER BY created_at",
            (platform, cert_id, exclude_job)).fetchall()
        return [dict(r) for r in rows]

    # ---- housekeeping
    def purge_older_than(self, days: int) -> int:
        cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
        with self.connect() as c:
            return c.execute("DELETE FROM jobs WHERE created_at < ?", (cutoff,)).rowcount

    def mark_interrupted(self) -> None:
        with self.connect() as c:
            c.execute("UPDATE jobs SET status = ?, error = ? WHERE status = ?",
                      (FAILED, "The server restarted while this batch was running. Please upload it again.", RUNNING))
