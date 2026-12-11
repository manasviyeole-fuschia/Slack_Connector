"""Event sources (the diagram's "sources"): pull what changed since a saved cursor.

The connector implements source_<name>(cursor) -> (events, next_cursor). The runner
keeps one cursor per target and source, saves it only after a successful pull (so a
crash re-reads instead of losing events), stamps provenance and audits the count.
Phase 3: vendor webhooks push into the same Event shape.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..model import MODEL_VERSION, Base


class SourceRunner:
    def __init__(self, connector, audit, state_dir: str | Path):
        self.connector, self.audit = connector, audit
        self.path = Path(state_dir) / "cursors.json"

    def _cursors(self) -> dict[str, Any]:
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def cursor(self, name: str) -> Any:
        return self._cursors().get(name)

    def poll(self, name: str, reset: bool = False) -> dict[str, Any]:
        m = self.connector.manifest
        if name not in m.sources:
            return {"status": "denied", "message": f"unknown source '{name}'", "error_code": "invalid_input"}
        cursors = self._cursors()
        cursor = None if reset else cursors.get(name)
        try:
            events, next_cursor = self.connector.source_handler(name)(cursor)
            events = list(events)
        except Exception as exc:  # noqa: BLE001
            err = self.connector.classify_error(exc)
            self.audit.write("source_failed", connector=m.id, source=name, error_code=err.code)
            return {"status": "failed", "message": str(err), "error_code": err.code}
        stamp = {"connector": m.id, "connector_version": m.version, "instance": self.connector.instance,
                 "model_version": MODEL_VERSION,
                 "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}
        data = [{**(e.to_dict() if isinstance(e, Base) else e), "_source": stamp} for e in events]
        cursors[name] = next_cursor
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(cursors, indent=1, default=str), encoding="utf-8")
        self.audit.write("source_polled", connector=m.id, source=name, count=len(data), cursor=str(next_cursor))
        return {"status": "ok", "message": f"{len(data)} event(s)", "data": data, "cursor": next_cursor}
