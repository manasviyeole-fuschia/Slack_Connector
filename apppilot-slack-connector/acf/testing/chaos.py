"""Crash tests and error coverage (the diagram's "Crash Test" and "Error Coverage").

crash_matrix: makes each step of a write (plan, precheck, apply, verify, rollback) blow
up in turn, and proves the executor never crashes, never reports success, rolls back
when it can, and keeps the audit chain intact.

error_matrix: makes apply fail with each canonical error code and proves the code is
reported to the caller unchanged (so retries, dashboards and agents can rely on it).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..errors import ACFError

STEPS = ("plan", "precheck", "apply", "verify", "rollback")
CODES = ("not_found", "conflict", "permission_denied", "throttled", "unavailable", "invalid_input")


@dataclass
class ChaosReport:
    capability: str
    rows: list[tuple[str, str, bool, str]] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(ok for _, _, ok, _ in self.rows)

    def render(self) -> str:
        lines = [f"Chaos: {self.capability}"]
        lines += [f"  [{'PASS' if ok else 'FAIL'}] {case}: {status} {note}" for case, status, ok, note in self.rows]
        return "\n".join(lines)


def _run(session, capability, inputs):
    ex = session.executor
    res = ex.run(capability, inputs, requester="chaos-requester", apply=True)
    if res.status == "needs_approval":
        token = session.approvals.approve(res.extra["approval_request"], "chaos-approver-1", mfa=True)
        if token is None:
            token = session.approvals.approve(res.extra["approval_request"], "chaos-approver-2", mfa=True)
        res = ex.run(capability, inputs, requester="chaos-requester", apply=True, approval_token=token)
    return res


def _patched(conn, name: str, fn):
    had = name in conn.__dict__
    old = conn.__dict__.get(name)
    setattr(conn, name, fn)
    return had, old


def _restore(conn, name: str, had: bool, old: Any) -> None:
    if had:
        setattr(conn, name, old)
    else:
        delattr(conn, name)


def crash_matrix(session, capability: str, inputs: dict[str, Any]) -> ChaosReport:
    conn = session.connector
    report = ChaosReport(capability)

    def boom(*a, **k):
        raise RuntimeError("injected crash")

    for step in STEPS:
        patches = [(f"{step}_{capability}", boom)]
        if step == "rollback":
            patches.append((f"verify_{capability}", lambda plan, result: False))
        saved = [(n, *_patched(conn, n, f)) for n, f in patches]
        try:
            res = _run(session, capability, inputs)
            status, ok = res.status, res.status != "applied"
            if step == "verify":
                ok = ok and res.status in ("rolled_back", "failed")
            note = res.extra.get("error_code", "")
        except Exception as exc:  # noqa: BLE001 - the point is that nothing escapes
            status, ok, note = "EXCEPTION", False, type(exc).__name__
        finally:
            for n, had, old in saved:
                _restore(conn, n, had, old)
        report.rows.append((f"crash in {step}", status, ok, note))
    report.rows.append(("audit chain intact", "ok" if session.audit.verify()[0] else "broken",
                        session.audit.verify()[0], ""))
    return report


def error_matrix(session, capability: str, inputs: dict[str, Any]) -> ChaosReport:
    conn = session.connector
    report = ChaosReport(capability)
    for code in CODES:
        def fail(plan, _code=code):
            raise ACFError(f"injected {_code}", _code)
        name = f"apply_{capability}"
        had, old = _patched(conn, name, fail)
        try:
            res = _run(session, capability, inputs)
            got = res.extra.get("error_code")
            report.rows.append((f"apply raises {code}", res.status, res.status == "failed" and got == code,
                                f"reported {got}"))
        finally:
            _restore(conn, name, had, old)
    return report
