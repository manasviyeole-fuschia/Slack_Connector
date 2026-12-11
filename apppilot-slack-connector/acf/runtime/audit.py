"""Append-only, hash-chained audit log (JSON lines).

Each entry stores the hash of the previous entry, so editing or deleting a line
breaks the chain and `verify()` reports where. Secrets are redacted on write.
Phase 3 ships these entries to the customer's SIEM / write-once storage.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SECRET_KEY_RE = re.compile(r"(secret|token|password|authorization|api[_-]?key|cookie)", re.I)
GENESIS = "0" * 64


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("<redacted>" if SECRET_KEY_RE.search(str(k)) else redact(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def _digest(entry: dict[str, Any]) -> str:
    body = json.dumps(entry, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode()).hexdigest()


class AuditLog:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _last_hash(self) -> str:
        if not self.path.exists():
            return GENESIS
        last = GENESIS
        with self.path.open(encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    last = json.loads(line)["hash"]
        return last

    def write(self, event: str, **fields: Any) -> dict[str, Any]:
        with self._lock:
            entry = {"time": datetime.now(timezone.utc).isoformat(), "event": event,
                     **redact(fields), "prev": self._last_hash()}
            entry["hash"] = _digest(entry)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, default=str) + "\n")
            return entry

    def entries(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        with self.path.open(encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def verify(self) -> tuple[bool, int | None]:
        """Returns (ok, first_bad_line_number)."""
        prev = GENESIS
        for n, entry in enumerate(self.entries(), start=1):
            stored = entry.pop("hash", None)
            if entry.get("prev") != prev or _digest(entry) != stored:
                return False, n
            prev = stored
        return True, None

    def count_since(self, event: str, since: timedelta, **match: Any) -> int:
        cutoff = datetime.now(timezone.utc) - since
        return sum(1 for e in self.entries()
                   if e["event"] == event and datetime.fromisoformat(e["time"]) >= cutoff
                   and all(e.get(k) == v for k, v in match.items()))
