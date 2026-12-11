"""Async operations: vendor jobs that take minutes (bulk changes, imports, wipes).

The connector's apply_<cap> starts the job and returns {"job": <vendor handle>}; the
executor stores it here and returns status "running" with a job id. Later,
executor.poll(job_id) asks the connector's poll_<cap> for progress; when the vendor
says the job finished, the normal verify -> rollback steps run. A job that passes its
deadline is marked failed, never left hanging.

SQLite keeps POC jobs across restarts on one machine; Phase 3 swaps in the App Pilot
database behind the same methods.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

TERMINAL = {"applied", "failed", "rolled_back", "timed_out"}


class JobStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, connector TEXT, capability TEXT, requester TEXT,
                plan TEXT, handle TEXT, status TEXT, message TEXT,
                created REAL, updated REAL, deadline REAL, polls INTEGER DEFAULT 0)""")

    def _db(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def create(self, connector: str, capability: str, requester: str, plan: dict[str, Any],
               handle: Any, timeout_s: int) -> str:
        job_id = "job-" + secrets.token_hex(6)
        now = time.time()
        with self._lock, self._db() as db:
            db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?,?,0)",
                       (job_id, connector, capability, requester, json.dumps(plan, default=str),
                        json.dumps(handle, default=str), "running", "started", now, now, now + timeout_s))
        return job_id

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._db() as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return None
        job = dict(row)
        job["plan"], job["handle"] = json.loads(job["plan"]), json.loads(job["handle"])
        return job

    def update(self, job_id: str, status: str, message: str, polled: bool = False) -> None:
        with self._lock, self._db() as db:
            db.execute("UPDATE jobs SET status=?, message=?, updated=?, polls=polls+? WHERE id=?",
                       (status, message, time.time(), 1 if polled else 0, job_id))

    def list(self, open_only: bool = False) -> list[dict[str, Any]]:
        with self._db() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT id, capability, requester, status, message, created, polls "
                              "FROM jobs ORDER BY created DESC").fetchall()
        jobs = [dict(r) for r in rows]
        return [j for j in jobs if j["status"] not in TERMINAL] if open_only else jobs
