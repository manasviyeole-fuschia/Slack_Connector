"""Lab sessions: one line to open a connector against its offline simulator in a test.

    s = lab_session(tmp_path, "connectors/jira", settings={"base_url": "https://acme.atlassian.net"},
                    scope={"managed_groups": ["apppilot-managed"]})
    s.run("list_accounts")                       # read
    s.run("add_to_group", {...})                 # write, applied
    s.approve_and_run("remove_from_group", {...})  # write that needs approval

The session goes through open_target exactly like production: policy, approvals,
audit, provenance and error classification all run. Only the network is simulated.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from ..config import open_target
from ..runtime import StaticSecrets

LAB_POLICY = {"mode": "live", "limits": {"max_writes_per_hour": 500, "max_targets_per_action": 10},
              "protected": {"names": [], "patterns": ["admin@*", "*break-glass*"]}}


class LabSession:
    def __init__(self, session):
        self.session = session
        self.executor = session.executor
        self.approvals = session.approvals
        self.connector = session.connector
        self.audit = session.audit
        self.sources = session.sources
        self.jobs = session.jobs

    @property
    def sim(self):
        return self.connector.http._client._transport      # the simulator, for assertions

    def run(self, capability: str, inputs: dict[str, Any] | None = None, apply: bool = True,
            requester: str = "bhuvan"):
        return self.executor.run(capability, inputs or {}, requester=requester, apply=apply)

    def approve_and_run(self, capability: str, inputs: dict[str, Any], approver: str = "anil"):
        pending = self.run(capability, inputs)
        if pending.status != "needs_approval":
            raise AssertionError(f"expected needs_approval, got {pending.status}: {pending.message}")
        token = self.approvals.approve(pending.extra["approval_request"], approver, mfa=True)
        return self.executor.run(capability, inputs, requester="bhuvan", apply=True, approval_token=token)


def lab_session(tmp_path: str | Path, connector: str | Path, *, settings: dict[str, Any],
                scope: dict[str, Any], policy: dict[str, Any] | None = None,
                auth: dict[str, Any] | None = None, secrets: dict[str, str] | None = None,
                target: str = "lab") -> LabSession:
    tmp_path = Path(tmp_path)
    merged_policy = {**LAB_POLICY, **(policy or {})}
    cfg = {"state_dir": str(tmp_path / "state"), "policy": merged_policy,
           "targets": {target: {"connector": str(Path(connector).resolve()),
                                "settings": {"simulated": True, "state_file": str(tmp_path / f"{target}.json"),
                                             **settings},
                                "auth": auth or {"type": "none"}, "scope": scope}}}
    path = tmp_path / "targets.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return LabSession(open_target(path, target, secrets=StaticSecrets(secrets or {})))
