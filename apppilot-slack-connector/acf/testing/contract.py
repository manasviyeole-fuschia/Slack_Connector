"""Contract drift checks (the diagram's "Contract Suites").

record_shapes() captures which fields the vendor returns for each read capability
(from a sandbox) into fixtures/contract_shapes.json. check_shapes() runs the same reads
later - nightly in Phase 3 - and reports fields that disappeared (breaking drift) or
appeared (informational). Field NAMES only are stored, never values.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path
from typing import Any

from ..model import Base


def _shapes(session, samples: dict[str, dict[str, Any]], per_cap: int = 25) -> dict[str, list[str]]:
    conn = session.connector
    out: dict[str, list[str]] = {}
    for cap, inputs in samples.items():
        if conn.manifest.capability(cap).kind != "read":
            continue
        result = conn.read_handler(cap)(**inputs)
        items = [result] if isinstance(result, (Base, dict)) else list(itertools.islice(result, per_cap))
        keys: set[str] = set()
        for item in items:
            native = item.native if isinstance(item, Base) else (item.get("native") or {})
            keys |= set(native)
        out[cap] = sorted(keys)
    return out


def record_shapes(session, samples, folder: str | Path) -> dict[str, list[str]]:
    shapes = _shapes(session, samples)
    path = Path(folder) / "fixtures" / "contract_shapes.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(shapes, indent=2) + "\n", encoding="utf-8")
    return shapes


def check_shapes(session, samples, folder: str | Path) -> dict[str, dict[str, list[str]]]:
    recorded = json.loads((Path(folder) / "fixtures" / "contract_shapes.json").read_text(encoding="utf-8"))
    now = _shapes(session, samples)
    report = {}
    for cap, keys in recorded.items():
        current = set(now.get(cap, []))
        report[cap] = {"missing": sorted(set(keys) - current), "new": sorted(current - set(keys))}
    return report
