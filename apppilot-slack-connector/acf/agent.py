"""Outbound-only agent for systems inside the customer's network (AD, AD CS, on-prem apps).

Same pattern as Okta's AD agent: a small process on a server inside the network that
makes OUTBOUND HTTPS calls only. It asks App Pilot for work, runs it through the normal
ACF executor against locally configured targets, and posts the result back. No inbound
firewall rules; credentials and policy stay on the customer side.

Safety rules the agent enforces itself (App Pilot cannot override them):
- a job may only name targets configured in this agent's own targets.yaml
- jobs cannot change policy, scope or tiers; approvals are checked by the executor
- results sent back never include adapter-private plan data or secrets
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Protocol

from .config import Session, open_target
from .errors import ACFError
from .transport.auth import AuthStrategy
from .transport.http import HttpClient, seg

JOB_KEYS = {"id", "target", "capability", "inputs", "requester", "apply", "approval_token", "kind",
            "job_id", "source"}


class JobQueue(Protocol):
    def next(self) -> dict[str, Any] | None: ...
    def complete(self, job_id: str, result: dict[str, Any]) -> None: ...


class HttpJobQueue:
    """App Pilot side: GET /agent/v1/jobs/next, POST /agent/v1/jobs/{id}/result (outbound only)."""

    def __init__(self, base_url: str, agent_id: str, auth: AuthStrategy, transport=None):
        self.agent_id = agent_id
        self.http = HttpClient(base_url, auth, transport=transport)

    def next(self) -> dict[str, Any] | None:
        resp = self.http.request("GET", "/agent/v1/jobs/next", params={"agent": self.agent_id}, allow_404=True)
        return None if resp.status_code in (204, 404) or not resp.content else resp.json()

    def complete(self, job_id: str, result: dict[str, Any]) -> None:
        self.http.send_json("POST", f"/agent/v1/jobs/{seg(job_id)}/result", result)


@dataclass
class Agent:
    config_path: str
    queue: JobQueue
    allowed_targets: set[str]

    def __post_init__(self):
        self._sessions: dict[str, Session] = {}

    def session(self, target: str) -> Session:
        if target not in self.allowed_targets:
            raise ACFError(f"target '{target}' is not served by this agent", "permission_denied")
        if target not in self._sessions:
            self._sessions[target] = open_target(self.config_path, target)
        return self._sessions[target]

    def handle(self, job: dict[str, Any]) -> dict[str, Any]:
        unknown = set(job) - JOB_KEYS
        if unknown:
            return {"status": "denied", "message": f"unknown job fields: {', '.join(sorted(unknown))}"}
        try:
            s = self.session(str(job.get("target", "")))
            kind = job.get("kind", "run")
            if kind == "poll":
                res = s.executor.poll(str(job["job_id"])).to_dict()
            elif kind == "source":
                res = s.sources.poll(str(job["source"]))
            else:
                res = s.executor.run(str(job["capability"]), job.get("inputs") or {},
                                     requester=str(job.get("requester") or "app-pilot"),
                                     apply=bool(job.get("apply", False)),
                                     approval_token=job.get("approval_token")).to_dict()
        except ACFError as exc:
            res = {"status": "denied", "message": str(exc), "error_code": exc.code}
        except Exception as exc:  # noqa: BLE001 - never let one job kill the agent
            res = {"status": "failed", "message": f"agent error: {type(exc).__name__}", "error_code": "internal"}
        return res

    def run_once(self) -> bool:
        job = self.queue.next()
        if not job:
            return False
        self.queue.complete(str(job.get("id")), self.handle(job))
        return True

    def run_forever(self, idle_s: float = 5.0) -> None:  # pragma: no cover - loop
        while True:
            if not self.run_once():
                time.sleep(idle_s)
