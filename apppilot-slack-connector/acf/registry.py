"""Connector registry (the diagram's "registry").

`acf registry lock` records every connector's id, version, phase and a SHA-256 of its
code and config into registry.lock.json (commit it; CI regenerates and diffs it).
When a target config sets `enforce_registry: true`, open_target refuses any connector
that is not in the lock file or whose files changed since it was locked - so only
reviewed, released connector code ever runs against a customer.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .errors import ACFError
from .manifest import load_manifest

LOCK_NAME = "registry.lock.json"
HASHED = ("connector.yaml", "connector.py", "mappings.yaml")


def fingerprint(folder: Path) -> str:
    h = hashlib.sha256()
    for name in HASHED:
        f = folder / name
        if f.exists():
            h.update(name.encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


class Registry:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.lock_path = self.root / LOCK_NAME

    def discover(self) -> dict[str, dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}
        for manifest_file in sorted((self.root / "connectors").glob("*/connector.yaml")):
            m = load_manifest(manifest_file)
            if m.id in found:
                raise ACFError(f"two connectors use id '{m.id}'", "conflict")
            found[m.id] = {"folder": str(manifest_file.parent.relative_to(self.root)), "name": m.name,
                           "version": m.version, "phase": m.phase, "family": m.family,
                           "capabilities": len(m.capabilities), "sources": len(m.sources),
                           "sha256": fingerprint(manifest_file.parent)}
        return found

    def lock(self) -> dict[str, dict[str, Any]]:
        entries = self.discover()
        self.lock_path.write_text(json.dumps(entries, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return entries

    def locked(self) -> dict[str, dict[str, Any]]:
        if not self.lock_path.exists():
            raise ACFError("no registry.lock.json - run `acf registry lock` and commit it", "not_found")
        return json.loads(self.lock_path.read_text(encoding="utf-8"))

    def verify(self, folder: str | Path) -> dict[str, Any]:
        folder = Path(folder)
        m = load_manifest(folder)
        entry = self.locked().get(m.id)
        if not entry:
            raise ACFError(f"connector '{m.id}' is not in the registry", "permission_denied")
        if entry["version"] != m.version:
            raise ACFError(f"connector '{m.id}' version {m.version} is not the registered {entry['version']}",
                           "permission_denied")
        if entry["sha256"] != fingerprint(folder):
            raise ACFError(f"connector '{m.id}' files changed since it was registered", "permission_denied")
        return entry
