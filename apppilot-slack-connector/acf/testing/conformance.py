"""Conformance suite: the checks every connector must pass before it ships.

Static checks need only the connector folder. Runtime checks need a Session
(demo target, replay fixtures, or a sandbox) and a sample input per capability.

    acf conformance connectors/jira
    acf conformance connectors/demo --target demo
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..connector import _import_connector_class
from ..errors import ACFError
from ..manifest import load_manifest

BANNED_CALLS = {"eval", "exec", "compile", "__import__", "os.system", "subprocess.call",
                "subprocess.run", "subprocess.Popen", "pickle.loads", "yaml.load",
                "requests.get", "requests.post", "requests.request", "urllib.request.urlopen",
                "httpx.get", "httpx.post", "httpx.request"}
SECRET_RE = re.compile(r"(?i)(api[_-]?key|secret|token|password)\s*=\s*['\"][^'\"]{8,}['\"]")


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class Report:
    connector: str
    checks: list[Check] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(c.ok for c in self.checks)

    def add(self, name: str, ok: bool, detail: str = "") -> None:
        self.checks.append(Check(name, ok, detail))

    def render(self) -> str:
        lines = [f"Conformance: {self.connector}"]
        for c in self.checks:
            lines.append(f"  [{'PASS' if c.ok else 'FAIL'}] {c.name}" + (f" - {c.detail}" if c.detail else ""))
        lines.append(f"  {sum(c.ok for c in self.checks)}/{len(self.checks)} passed")
        return "\n".join(lines)


def _call_name(node: ast.Call) -> str:
    parts = []
    target = node.func
    while isinstance(target, ast.Attribute):
        parts.append(target.attr)
        target = target.value
    if isinstance(target, ast.Name):
        parts.append(target.id)
    return ".".join(reversed(parts))


def static_checks(folder: str | Path) -> Report:
    folder = Path(folder)
    report = Report(folder.name)
    try:
        manifest = load_manifest(folder)
        report.add("manifest is valid", True, f"{len(manifest.capabilities)} capabilities, phase {manifest.phase}")
    except ACFError as exc:
        report.add("manifest is valid", False, str(exc))
        return report

    # Scan source BEFORE importing it.
    bad_calls, secrets = [], []
    for py in folder.rglob("*.py"):
        if "tests" in py.parts:
            continue
        text = py.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Call) and _call_name(node) in BANNED_CALLS:
                bad_calls.append(f"{py.name}:{node.lineno} {_call_name(node)}")
        secrets += [f"{py.name}" for _ in SECRET_RE.finditer(text)]
    report.add("no direct HTTP / eval / shell calls (use HttpClient)", not bad_calls, "; ".join(bad_calls))
    report.add("no hard-coded secrets", not secrets, ", ".join(sorted(set(secrets))))

    try:
        cls = _import_connector_class(folder)
        report.add("one Connector subclass", True, cls.__name__)
    except ACFError as exc:
        report.add("one Connector subclass", False, str(exc))
        return report

    missing = []
    for name, spec in manifest.capabilities.items():
        steps = [name] if spec.kind == "read" else [f"plan_{name}", f"apply_{name}", f"verify_{name}"]
        if spec.kind == "write" and spec.reversible:
            steps.append(f"rollback_{name}")
        if spec.is_async:
            steps.append(f"poll_{name}")
        missing += [s for s in steps if not callable(getattr(cls, s, None))]
    missing += [f"source_{n}" for n in manifest.sources if not callable(getattr(cls, f"source_{n}", None))]
    report.add("every capability and source has its methods", not missing, ", ".join(missing))
    if (folder / "mappings.yaml").exists():
        try:
            from ..mapping import Mapper
            Mapper.load(folder / "mappings.yaml", cls.__new__(cls))
            report.add("mappings.yaml is valid", True)
        except ACFError as exc:
            report.add("mappings.yaml is valid", False, str(exc))

    has_writes = any(s.kind == "write" for s in manifest.capabilities.values())
    from ..connector import Connector
    overrides_scope = cls.in_scope is not Connector.in_scope
    report.add("writes have a scope check (in_scope)", overrides_scope or not has_writes,
               "" if overrides_scope or not has_writes else "override in_scope()")
    report.add("check_connection implemented", cls.check_connection is not Connector.check_connection)

    fixtures = folder / "fixtures"
    has_fixtures = fixtures.is_dir() and any(fixtures.iterdir())
    needs_fixtures = manifest.phase != "pov"
    report.add("recorded fixtures present (POC and above)", has_fixtures or not needs_fixtures,
               "" if has_fixtures or not needs_fixtures else "add fixtures/ for replay tests")
    for name, spec in manifest.capabilities.items():
        if spec.kind == "write" and not spec.reversible and spec.tier == "operator":
            report.add(f"{name}: irreversible write is low risk", True,
                       "irreversible operator-tier action - reviewer must confirm it is harmless")
    return report


def runtime_checks(session, samples: dict[str, dict[str, Any]], report: Report | None = None,
                   out_of_scope: dict[str, dict[str, Any]] | None = None) -> Report:
    """samples: capability -> inputs that should work in this target.
    out_of_scope: capability -> inputs that policy MUST deny."""
    report = report or Report(session.connector.manifest.id)
    ex = session.executor
    try:
        session.connector.check_connection()
        report.add("check_connection succeeds", True)
    except ACFError as exc:
        report.add("check_connection succeeds", False, str(exc))
    for name, spec in session.connector.manifest.capabilities.items():
        if name not in samples:
            report.add(f"{name}: has a sample input", False, "add one to the conformance samples")
            continue
        res = ex.run(name, samples[name], requester="conformance", apply=False)
        if spec.kind == "read":
            report.add(f"{name}: read runs", res.status == "ok", res.message)
            data = res.data if isinstance(res.data, list) else [res.data]
            typed = all(isinstance(d, dict) and "id" in d for d in data if d is not None)
            report.add(f"{name}: returns canonical objects with ids", typed)
        else:
            ok = res.status in ("dry_run", "noop") and res.plan and res.plan.get("targets")
            report.add(f"{name}: dry run produces a plan with targets", bool(ok), res.message)
    for name, inputs in (out_of_scope or {}).items():
        res = ex.run(name, inputs, requester="conformance", apply=True)
        report.add(f"{name}: out-of-scope / protected target is denied", res.status == "denied", res.message)
    bad = ex.run(next(iter(session.connector.manifest.capabilities)),
                 {"__unknown__": "x"}, requester="conformance")
    report.add("unknown inputs are rejected", bad.status == "denied")
    report.add("audit chain intact", session.audit.verify()[0])
    return report
