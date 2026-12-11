"""Executor: the one path every capability call takes (the diagram's "OpsRuntime").

read:   validate inputs -> run -> stamp provenance -> audit
write:  validate inputs -> plan -> precheck -> policy -> (dry run stops here)
        -> approval (if tier needs it) -> re-plan and compare hash (state unchanged?)
        -> apply -> [async: job stored, poll later] -> verify -> rollback if verify fails
        -> audit at every step

Any exception from connector code - vendor library errors included - is turned into a
canonical error by the connector's classify_error() and reported, never crashing the
caller and never claiming success.
"""
from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ..errors import ACFError, InputError, PolicyDenied
from ..model import MODEL_VERSION, Base, Plan, Ref
from .policy import ALLOW, DENY, DRY_RUN_ONLY, NEEDS_APPROVAL, Decision, PolicyEngine

MAX_READ_ITEMS = 1000
DEFAULT_JOB_TIMEOUT_S = 3600


@dataclass
class Result:
    status: str   # ok | noop | dry_run | needs_approval | denied | running | applied | rolled_back | failed
    capability: str
    message: str = ""
    data: Any = None
    plan: dict[str, Any] | None = None
    decision: dict[str, str] | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out = {"status": self.status, "capability": self.capability, "message": self.message}
        for key in ("data", "plan", "decision"):
            if getattr(self, key) is not None:
                out[key] = getattr(self, key)
        out.update(self.extra)
        return out


class Executor:
    def __init__(self, connector, policy_engine: PolicyEngine, audit, approvals, jobs=None):
        self.connector = connector
        self.engine = policy_engine
        self.audit = audit
        self.approvals = approvals
        self.jobs = jobs

    @property
    def cid(self) -> str:
        return self.connector.manifest.id

    # ------------------------------------------------------------------ helpers
    def _error(self, exc: BaseException) -> ACFError:
        try:
            err = self.connector.classify_error(exc)
        except Exception:  # noqa: BLE001 - a broken classifier must not hide the original failure
            err = None
        if not isinstance(err, ACFError):
            err = ACFError(f"unexpected {type(exc).__name__}", "internal")
        return err

    def _fail(self, event: str, capability: str, exc: BaseException, prefix: str = "", **fields) -> Result:
        err = self._error(exc)
        self.audit.write(event, connector=self.cid, capability=capability, reason=str(err),
                         error_code=err.code, **fields)
        return Result("failed", capability, f"{prefix}{err}", extra={"error_code": err.code},
                      plan=fields.get("_plan"))

    def _stamp(self) -> dict[str, Any]:
        """Provenance stamp: where and when every record came from (the diagram's
        'normalize + stamp')."""
        m = self.connector.manifest
        return {"connector": m.id, "connector_version": m.version, "instance": self.connector.instance,
                "model_version": MODEL_VERSION,
                "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}

    @staticmethod
    def _serialise(value: Any, stamp: dict[str, Any]) -> Any:
        if isinstance(value, Base):
            value = value.to_dict()
        if isinstance(value, dict):
            return {**value, "_source": stamp}
        return value

    # ------------------------------------------------------------------ entry point
    def run(self, capability: str, inputs: dict[str, Any] | None = None, *, requester: str,
            apply: bool = False, approval_token: str | None = None,
            limit: int = MAX_READ_ITEMS) -> Result:
        try:
            spec = self.connector.manifest.capability(capability)
            clean = spec.validate_inputs(inputs or {})
        except (InputError, ACFError) as exc:
            self.audit.write("rejected", connector=self.cid, capability=capability,
                             requester=requester, reason=str(exc))
            return Result("denied", capability, str(exc), extra={"error_code": "invalid_input"})
        if spec.kind == "read":
            return self._read(spec, clean, requester, limit)
        return self._write(spec, clean, requester, apply, approval_token)

    # ------------------------------------------------------------------ reads
    def _read(self, spec, inputs, requester, limit) -> Result:
        self.connector.skipped = []
        stamp = self._stamp()
        try:
            out = self.connector.read_handler(spec.name)(**inputs)
            if out is None or isinstance(out, (Base, dict)):
                data = self._serialise(out, stamp)
                count = 0 if out is None else 1
            else:
                data = [self._serialise(x, stamp) for x in itertools.islice(out, limit)]
                count = len(data)
        except Exception as exc:  # noqa: BLE001 - classified below
            return self._fail("read_failed", spec.name, exc, requester=requester)
        skipped = list(self.connector.skipped)
        self.audit.write("read", connector=self.cid, capability=spec.name, requester=requester,
                         inputs=inputs, count=count, skipped=len(skipped))
        msg = f"{count} item(s)" + (f"; {len(skipped)} malformed record(s) skipped" if skipped else "")
        return Result("ok", spec.name, msg, data=data, extra={"skipped": skipped} if skipped else {})

    # ------------------------------------------------------------------ writes
    def _plan(self, spec, handlers, inputs) -> tuple[Plan, list[str]]:
        plan = handlers["plan"](**inputs)
        if not isinstance(plan, Plan) or plan.capability != spec.name:
            raise ACFError(f"plan_{spec.name} must return a Plan for '{spec.name}'", "internal")
        problems = list(handlers["precheck"](plan)) if callable(handlers["precheck"]) else []
        return plan, problems

    def _write(self, spec, inputs, requester, apply, approval_token) -> Result:
        name = spec.name
        handlers = self.connector.write_handlers(name)
        try:
            plan, problems = self._plan(spec, handlers, inputs)
        except Exception as exc:  # noqa: BLE001
            return self._fail("plan_failed", name, exc, requester=requester)
        pd = plan.to_dict()
        self.audit.write("planned", connector=self.cid, capability=name, requester=requester,
                         plan_hash=plan.hash, summary=plan.summary, noop=plan.noop)
        if plan.noop:
            return Result("noop", name, "already in the desired state; nothing to do", plan=pd)
        if problems:
            self.audit.write("denied", connector=self.cid, capability=name, requester=requester,
                             plan_hash=plan.hash, reason="; ".join(problems))
            return Result("denied", name, "; ".join(problems), plan=pd,
                          extra={"error_code": "policy_violation"})

        try:
            decision: Decision = self.engine.decide(spec, plan, self.connector)
        except Exception as exc:  # noqa: BLE001 - e.g. in_scope() hit a vendor error: fail closed
            return self._fail("denied", name, exc, "could not check scope: ", requester=requester)
        dd = decision.to_dict()
        if decision.outcome == DENY:
            self.audit.write("denied", connector=self.cid, capability=name, requester=requester,
                             plan_hash=plan.hash, reason=decision.reason)
            return Result("denied", name, decision.reason, plan=pd, decision=dd,
                          extra={"error_code": "policy_violation"})
        if not apply or decision.outcome == DRY_RUN_ONLY:
            return Result("dry_run", name, f"dry run: would {plan.summary}", plan=pd, decision=dd)

        approvers: list[str] = []
        if decision.outcome == NEEDS_APPROVAL:
            if not approval_token:
                rid = self.approvals.request(name, plan.hash, requester, plan.summary)
                self.audit.write("approval_requested", connector=self.cid, capability=name,
                                 requester=requester, plan_hash=plan.hash, request_id=rid)
                return Result("needs_approval", name, "waiting for approval", plan=pd,
                              decision=dd, extra={"approval_request": rid})
            try:   # re-plan: if the world changed since approval, the hash differs and approval is void
                fresh, problems = self._plan(spec, handlers, inputs)
                if problems:
                    raise PolicyDenied("; ".join(problems))
                again = self.engine.decide(spec, fresh, self.connector)
                if again.outcome == DENY:
                    raise PolicyDenied(again.reason)
                approvers = self.approvals.consume(approval_token, name, fresh.hash)
                plan = fresh
            except PolicyDenied as exc:
                self.audit.write("denied", connector=self.cid, capability=name,
                                 requester=requester, plan_hash=plan.hash, reason=exc.reason)
                return Result("denied", name, exc.reason, plan=pd, decision=dd,
                              extra={"error_code": "policy_violation"})
            except Exception as exc:  # noqa: BLE001
                return self._fail("denied", name, exc, "could not re-check the plan: ", requester=requester)
        elif decision.outcome != ALLOW:  # pragma: no cover - defensive
            return Result("denied", name, "unexpected policy outcome", plan=pd, decision=dd)

        try:
            result = handlers["apply"](plan) or {}
        except Exception as exc:  # noqa: BLE001
            return self._fail("write_failed", name, exc, "apply failed: ", requester=requester,
                              plan_hash=plan.hash)
        self.audit.write("write_applied", connector=self.cid, capability=name, requester=requester,
                         approvers=approvers, plan_hash=plan.hash, summary=plan.summary,
                         async_job=bool(spec.is_async))
        if spec.is_async:
            return self._start_job(spec, plan, result, requester, pd, dd, approvers)
        return self._finish(spec, handlers, plan, result, pd, dd, approvers)

    def _finish(self, spec, handlers, plan, result, pd, dd, approvers) -> Result:
        name = spec.name
        try:
            verified = bool(handlers["verify"](plan, result))
        except Exception as exc:  # noqa: BLE001 - an error while checking = not verified
            self.audit.write("verify_error", connector=self.cid, capability=name, plan_hash=plan.hash,
                             error_code=self._error(exc).code)
            verified = False
        if verified:
            self.audit.write("verified", connector=self.cid, capability=name, plan_hash=plan.hash)
            return Result("applied", name, f"done: {plan.summary}", plan=pd, decision=dd,
                          data=result, extra={"approvers": approvers})
        if spec.reversible and callable(handlers["rollback"]):
            try:
                handlers["rollback"](plan, result)
                self.audit.write("rolled_back", connector=self.cid, capability=name,
                                 plan_hash=plan.hash, reason="verification failed")
                return Result("rolled_back", name, "verification failed; change was rolled back",
                              plan=pd, decision=dd)
            except Exception as exc:  # noqa: BLE001
                self.audit.write("rollback_failed", connector=self.cid, capability=name,
                                 plan_hash=plan.hash, error_code=self._error(exc).code)
        self.audit.write("verify_failed", connector=self.cid, capability=name, plan_hash=plan.hash)
        return Result("failed", name, "verification failed; needs a person to check",
                      plan=pd, decision=dd, extra={"error_code": "vendor_error"})

    # ------------------------------------------------------------------ async jobs
    def _start_job(self, spec, plan, result, requester, pd, dd, approvers) -> Result:
        if self.jobs is None or "job" not in result:
            return Result("failed", spec.name, "async capability needs a job store and a job handle",
                          plan=pd, extra={"error_code": "internal"})
        stored = {"capability": plan.capability, "inputs": plan.inputs, "summary": plan.summary,
                  "targets": [t.__dict__ for t in plan.targets], "before": plan.before,
                  "after": plan.after, "data": plan.data, "hash": plan.hash, "approvers": approvers,
                  "result": result}
        job_id = self.jobs.create(self.cid, spec.name, requester, stored, result["job"],
                                  int(spec.timeout_s or DEFAULT_JOB_TIMEOUT_S))
        self.audit.write("job_started", connector=self.cid, capability=spec.name, job_id=job_id,
                         plan_hash=plan.hash)
        return Result("running", spec.name, f"started: {plan.summary}", plan=pd, decision=dd,
                      extra={"job_id": job_id})

    def poll(self, job_id: str) -> Result:
        job = self.jobs.get(job_id) if self.jobs else None
        if not job:
            return Result("failed", "poll", "no such job", extra={"error_code": "not_found"})
        name = job["capability"]
        if job["status"] != "running":
            return Result(job["status"], name, job["message"], extra={"job_id": job_id})
        spec = self.connector.manifest.capability(name)
        stored = job["plan"]
        plan = Plan(stored["capability"], stored["inputs"], [Ref(**t) for t in stored["targets"]],
                    stored["summary"], stored["before"], stored["after"], data=stored["data"])
        handlers = self.connector.write_handlers(name)
        if time.time() > job["deadline"]:
            self.jobs.update(job_id, "timed_out", "job passed its deadline")
            self.audit.write("job_timed_out", connector=self.cid, capability=name, job_id=job_id)
            return Result("failed", name, "job timed out; needs a person to check",
                          extra={"job_id": job_id, "error_code": "unavailable"})
        try:
            state = getattr(self.connector, f"poll_{name}")(plan, job["handle"])
        except Exception as exc:  # noqa: BLE001
            err = self._error(exc)
            self.jobs.update(job_id, "running", f"poll error: {err.code}", polled=True)
            return Result("running", name, f"still running (poll error: {err.code})",
                          extra={"job_id": job_id, "error_code": err.code})
        if state.get("state") == "running":
            self.jobs.update(job_id, "running", state.get("detail", "running"), polled=True)
            return Result("running", name, state.get("detail", "still running"), extra={"job_id": job_id})
        if state.get("state") == "failed":
            self.jobs.update(job_id, "failed", "vendor reported failure", polled=True)
            self.audit.write("job_failed", connector=self.cid, capability=name, job_id=job_id)
            return Result("failed", name, "vendor job failed", extra={"job_id": job_id,
                                                                       "error_code": "vendor_error"})
        final = self._finish(spec, handlers, plan, {**stored["result"], **state}, None, None,
                             stored["approvers"])
        self.jobs.update(job_id, final.status, final.message, polled=True)
        final.extra["job_id"] = job_id
        return final
