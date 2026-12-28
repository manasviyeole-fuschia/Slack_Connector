"""Local HTTP API for the App Pilot Slack connector.

The UI never talks to Slack directly. It talks to this server, and this server talks
to the framework (acf) and the App Pilot SQLite database (api/db.py).

Authentication & Authorization:
- Binds strictly to localhost (127.0.0.1 / ::1). No unauthenticated bypass / open mode.
- Human users sign in with their @alias.id work email + an access key from .env
  (`ACF_OPERATOR_KEY` for operator role; `ACF_OWNER_KEY` or `ACF_APPROVER_KEY` for
  admin + approver roles) verified against active full members of `slack-sandbox`.
- Roles come strictly from the key used for each session; same email cannot approve its own request.
- SSO is off by default and unused.
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from acf.config import open_target  # noqa: E402
from acf.errors import ACFError, PolicyDenied  # noqa: E402
from api.db import AppDatabase  # noqa: E402
from api.security import SESSION_COOKIE_NAME, ensure_localhost, hash_token  # noqa: E402
from api.slack_bridge import SlackBridge  # noqa: E402
from api.slack_catalog import (  # noqa: E402
    DEFAULT_READ_SCOPES,
    SLACK_CAPABILITY_SCOPE_TABLE,
    SLACK_PERMISSION_GROUPS,
)

LOCAL_ORIGIN = re.compile(r"^https?://localhost(:\d+)?$")
LOCK = threading.Lock()
RISK_FROM_TIER = {"read": "low", "operator": "medium", "approval": "high", "never": "high"}
ALLOWED_WORK_EMAIL_DOMAIN = "alias.id"


class _LoginRateLimiter:
    """In-memory sliding-window rate limiter for repeated failed sign-in attempts."""

    def __init__(self, *, max_attempts: int = 5, max_ip_attempts: int = 15, window_seconds: int = 300):
        self.max_attempts = max_attempts
        self.max_ip_attempts = max_ip_attempts
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._by_key: dict[tuple[str, str], list[float]] = {}
        self._by_ip: dict[str, list[float]] = {}

    def _prune(self, bucket: list[float], now: float) -> list[float]:
        cutoff = now - self.window_seconds
        return [t for t in bucket if t > cutoff]

    def check_allowed(self, ip: str, email: str) -> int | None:
        now = time.monotonic()
        k = (ip, email.strip().lower())
        with self._lock:
            pair_hits = self._prune(self._by_key.get(k, []), now)
            ip_hits = self._prune(self._by_ip.get(ip, []), now)
            self._by_key[k] = pair_hits
            self._by_ip[ip] = ip_hits
            if len(pair_hits) >= self.max_attempts:
                oldest = pair_hits[0]
                return max(1, int(self.window_seconds - (now - oldest)))
            if len(ip_hits) >= self.max_ip_attempts:
                oldest = ip_hits[0]
                return max(1, int(self.window_seconds - (now - oldest)))
        return None

    def record_failure(self, ip: str, email: str) -> None:
        now = time.monotonic()
        k = (ip, email.strip().lower())
        with self._lock:
            pair_hits = self._prune(self._by_key.get(k, []), now)
            pair_hits.append(now)
            self._by_key[k] = pair_hits
            ip_hits = self._prune(self._by_ip.get(ip, []), now)
            ip_hits.append(now)
            self._by_ip[ip] = ip_hits

    def reset(self, ip: str, email: str) -> None:
        k = (ip, email.strip().lower())
        with self._lock:
            self._by_key.pop(k, None)


def validate_login_keys_from_env() -> dict[str, Any]:
    """Inspect .env login keys without exposing or printing any values."""
    op_key = (os.environ.get("ACF_OPERATOR_KEY") or "").strip()
    owner_key = (os.environ.get("ACF_OWNER_KEY") or "").strip()
    approver_key = (os.environ.get("ACF_APPROVER_KEY") or "").strip()

    owner_entries = [
        (name, val)
        for name, val in (("ACF_OWNER_KEY", owner_key), ("ACF_APPROVER_KEY", approver_key))
        if val
    ]
    conflict_error: str | None = None
    if op_key:
        for kname, oval in owner_entries:
            if hmac.compare_digest(op_key.encode("utf-8"), oval.encode("utf-8")):
                conflict_error = (
                    f"ACF_OPERATOR_KEY equals {kname}; the operator key and owner key must be different"
                )
                break

    missing_required: list[str] = []
    if not op_key:
        missing_required.append("ACF_OPERATOR_KEY")
    if not owner_entries:
        missing_required.append("ACF_OWNER_KEY (or ACF_APPROVER_KEY)")

    missing_named: list[str] = []
    if not op_key:
        missing_named.append("ACF_OPERATOR_KEY")
    if not owner_key:
        missing_named.append("ACF_OWNER_KEY")

    return {
        "operator_key": op_key,
        "owner_keys": [val for _, val in owner_entries],
        "missing": missing_required,
        "missing_named": missing_named,
        "conflict_error": conflict_error,
        "configured": not missing_required and conflict_error is None,
    }


def verify_slack_member_email(reg: Any, raw_email: str) -> dict[str, str]:
    """Look up email in slack-sandbox via .env Slack token; allow active full @alias.id members only."""
    norm = raw_email.strip().lower()
    if not norm or norm.count("@") != 1:
        raise ACFError(f"Sign-in requires a valid @{ALLOWED_WORK_EMAIL_DOMAIN} email.", "invalid_credentials")
    local, domain = norm.split("@", 1)
    if not local or domain != ALLOWED_WORK_EMAIL_DOMAIN or any(ch.isspace() for ch in norm):
        raise PolicyDenied(f"Only @{ALLOWED_WORK_EMAIL_DOMAIN} emails may sign in.")

    lookup_target = "slack-sandbox" if "slack-sandbox" in reg.targets else reg.default
    lookup_api = reg.get(lookup_target)
    conn = lookup_api.session.connector
    try:
        resp = conn._api("users.lookupByEmail", {"email": norm})
    except ACFError as exc:
        msg_low = str(exc).lower()
        if "users_not_found" in msg_low or "not_found" in getattr(exc, "code", ""):
            raise PolicyDenied(f"That @{ALLOWED_WORK_EMAIL_DOMAIN} email is not in {lookup_target}.") from exc
        raise ACFError(f"Slack directory lookup failed on {lookup_target}: {exc}", "vendor_error") from exc

    user = resp.get("user") if isinstance(resp, dict) else None
    if not isinstance(user, dict):
        raise PolicyDenied(f"User record missing in {lookup_target}.")

    expected_team = str(conn.settings.get("team_id") or "").strip()
    actual_team = str(user.get("team_id") or "").strip()
    if expected_team and actual_team and actual_team != expected_team:
        raise PolicyDenied("External workspace users cannot sign in.")

    if user.get("deleted") or user.get("is_invited_user"):
        raise PolicyDenied("Slack account is inactive.")
    if (
        user.get("is_bot")
        or user.get("is_app_user")
        or user.get("is_workflow_bot")
        or user.get("id") == "USLACKBOT"
        or user.get("is_restricted")
        or user.get("is_ultra_restricted")
        or user.get("is_stranger")
    ):
        raise PolicyDenied("Only active full members of the Slack workspace may sign in.")

    profile = user.get("profile") or {}
    slack_email = str(profile.get("email") or "").strip().lower()
    if slack_email and (not slack_email.endswith(f"@{ALLOWED_WORK_EMAIL_DOMAIN}") or slack_email != norm):
        raise PolicyDenied(f"Slack profile email must match your @{ALLOWED_WORK_EMAIL_DOMAIN} email.")

    display_name = (
        str(profile.get("real_name") or "").strip()
        or str(profile.get("display_name") or "").strip()
        or str(user.get("real_name") or "").strip()
        or str(user.get("name") or "").strip()
        or local
    )
    return {
        "email": norm,
        "display_name": display_name,
        "slack_user_id": str(user.get("id") or ""),
    }


def load_dotenv(path: Path) -> None:
    """Same convention as the CLI: KEY=value lines in .env, real environment wins."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


def abilities(principal: dict[str, Any]) -> dict[str, bool]:
    """Compute UI and server enforcement capabilities for the authenticated principal."""
    if principal["type"] == "service_token":
        scopes = set(principal.get("scopes") or [])
        return {
            "manage_access": False,
            "run_read": bool(scopes & {"read", "run:read", "run:operator"}),
            "run_operator_tier": "run:operator" in scopes,
            "request_approval_tier": "request_approval" in scopes,
            "approve": False,
            "pause": "pause" in scopes,
            "resume": False,
        }
    roles = set(principal.get("roles") or [])
    return {
        "manage_access": "admin" in roles,
        "run_read": bool(roles & {"viewer", "operator", "approver", "admin"}),
        "run_operator_tier": bool(roles & {"operator", "admin"}),
        "request_approval_tier": "operator" in roles,
        "approve": "approver" in roles,
        "pause": bool(roles & {"operator", "admin"}),
        "resume": bool(roles & {"approver", "admin"}),
    }


def _display_name_from_principal(principal: dict[str, Any]) -> str:
    if principal["type"] == "service_token":
        return str(principal["name"])
    return str(principal.get("display_name") or principal.get("email") or principal["name"])


class DbApprovalAuthority:
    """Single source of truth for API approvals via apppilot.sqlite; never trusts approvals.json."""

    def __init__(self, db: AppDatabase, org_id: str, target: str):
        self.db = db
        self.org_id = org_id
        self.target = target
        self._exec_leases: dict[str, tuple[str, list[str]]] = {}

    def request(self, capability: str, plan_hash: str, requester: str, summary: str) -> str:
        return secrets.token_hex(8)

    def pending(self) -> dict[str, Any]:
        return {}

    def approve(self, request_id: str, approver: str, mfa: bool, *, allow_self: bool = False) -> str | None:
        raise PolicyDenied("approvals must be recorded in apppilot.sqlite")

    def issue_exec_handle(self, request_id: str, actor_roles: list[str] | None = None) -> str:
        handle = f"dbexec.{secrets.token_urlsafe(24)}"
        self._exec_leases[handle] = (request_id, list(actor_roles or []))
        return handle

    def consume(self, token: str, capability: str, plan_hash: str) -> list[str]:
        entry = self._exec_leases.pop(token, None)
        if not entry:
            raise PolicyDenied("approval handle is invalid or already used")
        rid, actor_roles = entry
        _, approvers = self.db.consume_approved_execution(
            org_id=self.org_id,
            request_id=rid,
            capability=capability,
            plan_hash=plan_hash,
            actor_roles=actor_roles,
        )
        return approvers


class Api:
    def __init__(self, config: Path, target: str, *, db: AppDatabase | None = None, org_id: str = "default"):
        self.target = target
        self.org_id = org_id
        self.config = Path(config).resolve()
        self.loaded_mtime = self.config.stat().st_mtime
        self.bridge: SlackBridge | None = None
        self.session = open_target(config, target)
        self.manifest = self.session.connector.manifest
        if db is not None:
            self.db = db
        else:
            state_dir = self.session.audit.path.parent.parent
            self.db = AppDatabase(state_dir / "apppilot.sqlite")
        self.approval_authority = DbApprovalAuthority(self.db, self.org_id, self.target)
        self.session.executor.approvals = self.approval_authority
        saved_lim = self.db.get_connector_limits(self.org_id, self.target)
        if saved_lim.get("updated_at") is not None:
            self.session.policy.max_writes_per_hour = int(saved_lim["max_writes_per_hour"])
            self.session.policy.kill_switch = bool(saved_lim["paused"])

    def connected_workspace_id(self) -> str:
        return str(self.session.connector.settings.get("team_id") or "")

    # ------------------------------------------------------------------ helpers
    def _tier_of(self, capability: str) -> str:
        spec = self.manifest.capabilities.get(capability)
        return self.session.policy.effective_tier(spec) if spec else "unknown"

    TERMINAL = {"read", "write_applied", "write_failed", "read_failed", "denied", "rejected", "rolled_back"}

    def _operations(self, terminal: bool = False) -> list[dict]:
        entries = self.session.audit.entries()
        who = {e["plan_hash"]: e["requester"] for e in entries if e.get("plan_hash") and e.get("requester")}
        summary = {e["plan_hash"]: e["summary"] for e in entries if e.get("plan_hash") and e.get("summary")}
        verified = {e["plan_hash"] for e in entries if e.get("event") == "verified" and e.get("plan_hash")}
        rows = []
        for e in entries:
            cap, ev = e.get("capability"), e.get("event")
            if not cap or (terminal and ev not in self.TERMINAL):
                continue
            ph = e.get("plan_hash")
            inputs = e.get("inputs")
            target = summary.get(ph) or (", ".join(f"{k}={v}" for k, v in inputs.items()) if inputs else "")
            result = (
                "success" if ev in ("read", "write_applied", "verified", "approved")
                else "denied" if ev in ("denied", "rejected")
                else "failed" if ev.endswith("failed") or ev == "rolled_back" else "pending"
            )
            rows.append({
                "id": "OP-" + str(e.get("hash", ""))[:12].upper(),
                "capability": cap,
                "tier": self._tier_of(cap),
                "risk": RISK_FROM_TIER.get(self._tier_of(cap), "high"),
                "status": ev,
                "result": result,
                "target": target,
                "verified": (ph in verified) if ev == "write_applied" else None,
                "requested_by": e.get("requester") or who.get(ph) or e.get("approver") or "",
                "created": e.get("time"),
            })
        rows.reverse()
        return rows

    @staticmethod
    def _age(ts: str | None) -> float | None:
        if not ts:
            return None
        return max(0.0, (datetime.now(timezone.utc) - datetime.fromisoformat(ts)).total_seconds())

    # ------------------------------------------------------------------ endpoints
    def status(self) -> dict:
        c = self.session.connector
        try:
            conn = {"ok": True, **c.check_connection()}
        except ACFError as exc:
            conn = {"ok": False, "error": str(exc), "code": getattr(exc, "code", "vendor_error")}
        ok, bad_line = self.session.audit.verify()
        ops = self._operations()
        by_status: dict[str, int] = {}
        for o in ops:
            by_status[o["status"]] = by_status.get(o["status"], 0) + 1
        return {
            "connector": {
                "id": self.manifest.id,
                "name": self.manifest.name,
                "version": self.manifest.version,
                "phase": self.manifest.phase,
                "capabilities": len(self.manifest.capabilities),
            },
            "target": self.target,
            "backend": "simulated" if c.settings.get("simulated") else "live",
            "policy_mode": getattr(self.session.policy, "mode", "unknown"),
            "connection": conn,
            "workspace": {"team_id": c.settings.get("team_id")},
            "pending_approvals": self.db.count_pending_approvals(self.org_id, target=self.target),
            "audit": {"verified": ok, "broken_at_line": bad_line},
            "operations": {"total": len(ops), "by_status": by_status},
        }

    def capabilities(self) -> list[dict]:
        out = []
        for spec in self.manifest.capabilities.values():
            tier = self._tier_of(spec.name)
            out.append({
                "name": spec.name,
                "description": " ".join(spec.description.split()),
                "kind": spec.kind,
                "tier": tier,
                "risk": RISK_FROM_TIER.get(tier, "high"),
                "approval_required": tier == "approval",
                "reversible": spec.reversible,
                "permissions": spec.permissions,
                "inputs": {n: {**i.json_schema(), "required": i.required} for n, i in spec.inputs.items()},
            })
        return out

    def run(self, body: dict, principal: dict[str, Any]) -> dict:
        cap = body.get("capability")
        if cap not in self.manifest.capabilities:
            raise ACFError(f"unknown capability '{cap}'", "invalid_input")
        tier = self._tier_of(cap)
        apply = bool(body.get("apply"))
        can = abilities(principal)

        key_cfg = validate_login_keys_from_env()
        has_env_approver = bool(key_cfg["owner_keys"])
        if tier == "read" or not apply:
            if not can["run_read"]:
                raise PolicyDenied("read permission required")
        elif tier == "operator":
            if not can["run_operator_tier"]:
                raise PolicyDenied("operator role or run:operator scope required")
        elif tier == "approval":
            if not can["request_approval_tier"]:
                raise PolicyDenied("operator role or request_approval scope required")
            if not has_env_approver and self.db.count_role_holders(self.org_id, "approver") == 0:
                raise PolicyDenied(
                    "No user holds the approver role. Ask an admin to assign an approver or configure ACF_OWNER_KEY."
                )

        spec = self.manifest.capabilities[cap]
        conn_cfg = self.db.get_connector_connection(self.org_id, self.target)
        if conn_cfg and conn_cfg.get("status") == "disconnected":
            raise PolicyDenied(
                "Slack connector is disconnected in App Pilot. An owner must reconnect it first."
            )

        saved_lim = self.db.get_connector_limits(self.org_id, self.target)
        if saved_lim.get("updated_at") is not None:
            self.session.policy.max_writes_per_hour = int(saved_lim["max_writes_per_hour"])
            self.session.policy.kill_switch = bool(saved_lim["paused"])
            if apply and spec.kind == "write" and saved_lim["ceiling"] == "Read only":
                raise PolicyDenied("connector ceiling is set to Read only")

        if conn_cfg and apply and spec.kind == "write":
            scopes = set(conn_cfg.get("scopes") or [])
            if cap in ("add_to_group", "remove_from_group") and "usergroups:write" not in scopes:
                raise PolicyDenied("usergroups:write permission is not enabled on this connector")
            if cap in ("deactivate_account", "reactivate_account") and not conn_cfg.get("deactivate_enabled"):
                raise PolicyDenied(
                    "deactivate_account is hidden and disabled by default; enable Admin SCIM permissions first"
                )

        requester_name = principal["name"]
        inputs = body.get("inputs") or {}
        res = self.session.executor.run(
            cap,
            inputs,
            requester=requester_name,
            apply=apply,
            approval_token=None,
            limit=int(body.get("limit") or 100),
        )
        out = res.to_dict()
        if out.get("approval_request"):
            rid = out["approval_request"]
            summary = (out.get("plan") or {}).get("summary") or cap
            plan_hash = (out.get("plan") or {}).get("hash") or ""
            self.db.create_approval_request(
                org_id=self.org_id,
                target=self.target,
                connector_id=self.manifest.id,
                capability=cap,
                plan_hash=plan_hash,
                requester_user_id=principal.get("user_id"),
                requester_name=requester_name,
                summary=summary,
                inputs=inputs,
                request_id=rid,
                allow_env_approver=has_env_approver,
            )
            self.db.record_audit_event(
                org_id=self.org_id,
                target=self.target,
                actor=requester_name,
                action="approval_requested",
                capability=cap,
                event_target=rid,
                result="pending",
                detail={"auth_type": principal["type"], "summary": summary},
            )
            if self.bridge:
                self.bridge.on_request(self, rid, requester_name, cap, summary)
        else:
            self.db.record_audit_event(
                org_id=self.org_id,
                target=self.target,
                actor=requester_name,
                action="run",
                capability=cap,
                event_target=self.target,
                result=out.get("status", "unknown"),
                detail={"auth_type": principal["type"], "apply": apply},
            )
        return out

    def approvals_view(self) -> dict[str, Any]:
        view: dict[str, Any] = {}
        rows = self.db.list_approval_requests(
            self.org_id,
            target=self.target,
            statuses=("pending", "approved", "denied"),
        )
        for rec in rows:
            state = "waiting" if rec["status"] == "pending" else rec["status"]
            view[rec["id"]] = {
                "capability": rec["capability"],
                "plan_hash": rec["plan_hash"],
                "requester": rec["requester_name"],
                "requester_user_id": rec["requester_user_id"],
                "required_role": rec["required_role"],
                "summary": rec["summary"],
                "created": rec["created_at"],
                "approvers": [rec["decided_by_name"]] if rec["status"] == "approved" and rec["decided_by_name"] else [],
                "used": rec["status"] == "executed",
                "state": state,
                "inputs": rec["inputs"],
                "migrated_from": rec["migrated_from"],
                "slack": self.bridge.info(self.target, rec["id"]) if self.bridge else {"enabled": False},
            }
        return view

    def _record_external_approval(self, request_id: str, approver_name: str, *, allow_self: bool = False) -> None:
        _ = allow_self
        self.session.audit.write("approved", connector=self.manifest.id, request_id=request_id, approver=approver_name)

    def _record_external_denial(self, request_id: str, actor_name: str, capability: str) -> None:
        self.session.audit.write(
            "rejected", connector=self.manifest.id, request_id=request_id, approver=actor_name, capability=capability
        )

    def approve(self, request_id: str, principal: dict[str, Any]) -> dict:
        if principal["type"] != "user":
            raise PolicyDenied("service tokens can never approve or deny requests")
        actor_name = principal["name"]
        decided = self.db.decide_approval_request(
            org_id=self.org_id,
            request_id=request_id,
            actor_user_id=principal.get("user_id"),
            actor_name=actor_name,
            actor_roles=principal.get("roles") or [],
            decision="approved",
            decided_via="key_session" if principal.get("key_session") else None,
        )
        self.session.audit.write("approved", connector=self.manifest.id, request_id=request_id, approver=actor_name)
        self.db.record_audit_event(
            org_id=self.org_id,
            target=self.target,
            actor=actor_name,
            action="approval_approved",
            capability=decided["capability"],
            event_target=request_id,
            result="ok",
        )
        who = decided["requester_name"]
        if self.bridge:
            self.bridge.on_decision(self, request_id, "approved", actor_name, who)
        return {
            "complete": True,
            "token": None,
            "requester": who,
            "message": f"approved; {who} can now run it" if who else "approved",
        }

    def deny(self, request_id: str, principal: dict[str, Any]) -> dict:
        if principal["type"] != "user":
            raise PolicyDenied("service tokens can never approve or deny requests")
        actor_name = principal["name"]
        decided = self.db.decide_approval_request(
            org_id=self.org_id,
            request_id=request_id,
            actor_user_id=principal.get("user_id"),
            actor_name=actor_name,
            actor_roles=principal.get("roles") or [],
            decision="denied",
            decided_via="key_session" if principal.get("key_session") else None,
        )
        self.session.audit.write(
            "rejected",
            connector=self.manifest.id,
            request_id=request_id,
            approver=actor_name,
            capability=decided["capability"],
        )
        self.db.record_audit_event(
            org_id=self.org_id,
            target=self.target,
            actor=actor_name,
            action="approval_denied",
            capability=decided["capability"],
            event_target=request_id,
            result="denied",
        )
        if self.bridge:
            self.bridge.on_decision(self, request_id, "denied", actor_name, decided["requester_name"])
        return {"denied": True, "requester": decided["requester_name"], "message": "denied; nothing was changed"}

    def execute(self, request_id: str, principal: dict[str, Any]) -> dict:
        if principal["type"] != "user" or not principal.get("user_id"):
            raise PolicyDenied("only an authenticated requesting human user may execute an approved request")
        actor_roles = list(principal.get("roles") or [])
        if "operator" not in set(actor_roles):
            raise PolicyDenied("operator role is required at execution time")
        req = self.db.verify_execution_eligible(
            org_id=self.org_id,
            request_id=request_id,
            actor_user_id=principal["user_id"],
            actor_roles=actor_roles,
        )
        if req["inputs"] is None:
            raise ACFError(
                "migrated pre-database request has no stored inputs; please submit a fresh request",
                "invalid_input",
            )
        exec_handle = self.approval_authority.issue_exec_handle(request_id, actor_roles)
        res = self.session.executor.run(
            req["capability"],
            req["inputs"],
            requester=principal["name"],
            apply=True,
            approval_token=exec_handle,
            limit=100,
        )
        out = res.to_dict()
        # Only record execution outcome if consume succeeded inside DbApprovalAuthority.
        latest = self.db.get_approval_request(self.org_id, request_id)
        if latest and latest["status"] == "executed":
            self.db.mark_approval_executed(self.org_id, request_id, out.get("status", ""), out.get("message", ""))
        self.db.record_audit_event(
            org_id=self.org_id,
            target=self.target,
            actor=principal["name"],
            action="approval_executed",
            capability=req["capability"],
            event_target=request_id,
            result=out.get("status", "unknown"),
        )
        if self.bridge:
            self.bridge.on_executed(self, request_id, out.get("status", ""), out.get("message", ""))
        return out

    # ---- grants / overview / pause -------------------------------------------------
    def required_scopes(self) -> list[str]:
        return sorted({p.split()[0] for spec in self.manifest.capabilities.values() for p in spec.permissions})

    def grants(self) -> dict:
        required, c = self.required_scopes(), self.session.connector
        if c.settings.get("simulated"):
            missing = set((c.settings.get("sim") or {}).get("missing_scopes") or [])
            return {
                "required": required,
                "granted": [r for r in required if r not in missing],
                "missing": [r for r in required if r in missing],
                "source": "simulator",
                "error": None,
            }
        try:
            resp = c.http.request("GET", "/api/auth.test")
            header = resp.headers.get("x-oauth-scopes")
        except ACFError as exc:
            return {"required": required, "granted": None, "missing": None, "source": "error", "error": str(exc)}
        if header is None:
            return {
                "required": required,
                "granted": None,
                "missing": None,
                "source": "unknown",
                "error": "Slack did not report the token's scopes",
            }
        have = {x.strip() for x in header.split(",") if x.strip()}
        return {
            "required": required,
            "granted": [r for r in required if r in have],
            "missing": [r for r in required if r not in have],
            "source": "slack",
            "error": None,
        }

    def ceiling(self) -> str:
        pol = self.session.policy
        return "Read and change" if pol.mode == "live" and not pol.kill_switch else "Read only"

    def overview(self) -> dict:
        c, pol = self.session.connector, self.session.policy
        entries = self.session.audit.entries()
        day = [e for e in entries if (self._age(e.get("time")) or 0) <= 86400]
        hour = [e for e in entries if (self._age(e.get("time")) or 0) <= 3600]
        reads = [e for e in entries if e.get("event") == "read"]
        errors = sum(1 for e in day if str(e.get("event", "")).endswith("failed"))
        latest_by_cap = {
            e["capability"]: e for e in day
            if e.get("capability") and str(e.get("event", "")) in self.TERMINAL
        }
        active_errors = sum(
            1 for e in latest_by_cap.values()
            if str(e.get("event", "")).endswith("failed")
        )
        writes = sum(1 for e in hour if e.get("event") == "write_applied")
        workspace, error = {"team_id": c.settings.get("team_id")}, None
        try:
            me = c._api("auth.test")
            workspace = {"team_id": me.get("team_id"), "name": me.get("team"), "url": me.get("url")}
        except ACFError as exc:
            error = str(exc)
        g = self.grants()
        caps = list(self.manifest.capabilities.values())
        health = "Unreachable" if error else ("Degraded" if active_errors else "Healthy")
        return {
            "target": self.target,
            "backend": "simulated" if c.settings.get("simulated") else "live",
            "title": f"{self.manifest.name} - {self.target}",
            "workspace": workspace,
            "connector": {
                "id": self.manifest.id,
                "name": self.manifest.name,
                "version": self.manifest.version,
                "phase": self.manifest.phase,
            },
            "health": {
                "status": health,
                "error": error,
                "last_read_at": reads[-1]["time"] if reads else None,
                "last_read_age_s": self._age(reads[-1]["time"]) if reads else None,
                "freshness": "live (every read goes to Slack; nothing is cached)",
                "errors_24h": errors,
            },
            "rate_budget": {
                "writes_last_hour": writes,
                "max_writes_per_hour": pol.max_writes_per_hour,
                "percent": round(100 * writes / pol.max_writes_per_hour) if pol.max_writes_per_hour else 0,
                "throttled_24h": None,
            },
            "effective_permission": {
                "read": [s.name for s in caps if s.kind == "read"],
                "change": [s.name for s in caps if s.kind == "write"],
                "ceiling": self.ceiling(),
                "policy_mode": pol.mode,
            },
            "grants": {
                **g,
                "required_count": len(g["required"]),
                "granted_count": None if g["granted"] is None else len(g["granted"]),
            },
            "paused": pol.kill_switch,
            "pending_approvals": self.db.count_pending_approvals(self.org_id, target=self.target),
            "scope": {k: list(v) if isinstance(v, (list, tuple)) else v for k, v in (c.scope or {}).items()},
            "config_file": str(self.config),
            "slack_approvals": self.bridge.public_status() if self.bridge else {"enabled": False},
        }

    def pause(self, paused: bool, actor: str) -> dict:
        self.session.policy.kill_switch = bool(paused)
        self.db.save_connector_limits(self.org_id, self.target, paused=bool(paused), updated_by=actor)
        self.session.audit.write("paused" if paused else "resumed", connector=self.manifest.id, requester=actor)
        self.db.record_audit_event(
            org_id=self.org_id,
            target=self.target,
            actor=actor,
            action="pause" if paused else "resume",
            capability=None,
            event_target=self.target,
            result="ok",
        )
        return {"paused": self.session.policy.kill_switch}

    def audit(self, tail: int) -> dict:
        ok, bad_line = self.session.audit.verify()
        entries = [{k: v for k, v in e.items() if k not in ("prev", "hash")}
                   for e in self.session.audit.entries()[-tail:]]
        entries.reverse()
        return {"verified": ok, "broken_at_line": bad_line, "entries": entries}


class Registry:
    """All Slack targets in targets.yaml, sharing one SQLite database."""

    def __init__(self, config: Path, default: str, *, db: AppDatabase | None = None, org_id: str = "default"):
        self.config, self.default, self.org_id = config, default, org_id
        self.raw_cfg = yaml.safe_load(self.config.read_text(encoding="utf-8")) or {}
        self.targets = self._read_targets()
        if default not in self.targets:
            raise ACFError(f"target '{default}' is not a Slack target in {config.name}", "invalid_input")
        state_dir = Path(self.raw_cfg.get("state_dir") or ".acf")
        if not state_dir.is_absolute():
            state_dir = self.config.resolve().parent / state_dir
        self.state_dir = state_dir
        self.db = db or AppDatabase(state_dir / "apppilot.sqlite")
        self._apis: dict[str, Api] = {}
        self.bridge: SlackBridge | None = None

    def _read_targets(self) -> dict:
        cfg = yaml.safe_load(self.config.read_text(encoding="utf-8")) or {}
        return {
            n: t for n, t in (cfg.get("targets") or {}).items()
            if str(t.get("connector", "")).rstrip("/").endswith("slack")
        }

    def get(self, name: str | None = None) -> Api:
        name = name or self.default
        if name not in self.targets:
            raise ACFError(f"unknown target '{name}'", "invalid_input")
        stamp = self.config.stat().st_mtime
        old = self._apis.get(name)
        if old is not None and stamp != old.loaded_mtime:
            fresh = Api(self.config, name, db=self.db, org_id=self.org_id)
            fresh.bridge = self.bridge
            fresh.session.policy.kill_switch = old.session.policy.kill_switch
            self._apis[name] = fresh
            self.targets = self._read_targets()
            print(f"reloaded {self.config.name} for target {name}", file=sys.stderr)
        elif old is None:
            self._apis[name] = Api(self.config, name, db=self.db, org_id=self.org_id)
            self._apis[name].bridge = self.bridge
        return self._apis[name]

    def listing(self) -> list[dict]:
        out = []
        for n, t in self.targets.items():
            st = t.get("settings") or {}
            out.append({
                "name": n,
                "backend": "simulated" if st.get("simulated") else "live",
                "team_id": st.get("team_id"),
                "active": n == self.default,
                "policy_mode": (t.get("policy") or {}).get("mode"),
            })
        return out

    def matrix(self) -> dict:
        rows = []
        for n in self.targets:
            try:
                api = self.get(n)
                g = api.grants()
                sim = api.session.connector.settings.get("simulated")
                try:
                    me = api.session.connector._api("auth.test")
                    ws = {"team_id": me.get("team_id"), "name": me.get("team"), "url": me.get("url")}
                except ACFError:
                    ws = {"team_id": (self.targets[n].get("settings") or {}).get("team_id"), "name": None, "url": None}
                rows.append({
                    "target": n,
                    "backend": "simulated" if sim else "live",
                    "workspace": ws,
                    "ok": g["error"] is None,
                    "error": g["error"],
                    "required": g["required"],
                    "granted": g["granted"],
                    "ceiling": api.ceiling(),
                    "paused": api.session.policy.kill_switch,
                })
            except Exception as exc:
                rows.append({
                    "target": n,
                    "ok": False,
                    "error": str(exc),
                    "workspace": None,
                    "required": [],
                    "granted": None,
                    "ceiling": None,
                    "paused": None,
                })
        return {"targets": rows}


def make_handler(reg: Registry, *, rate_limiter: _LoginRateLimiter | None = None, **_unused):
    limiter = rate_limiter or _LoginRateLimiter()

    class Handler(BaseHTTPRequestHandler):
        server_version = "AppPilotSlackAPI/0.2"

        def log_message(self, fmt, *args):
            sys.stderr.write("api: " + (fmt % args) + "\n")

        # -------------------------------------------------- plumbing
        @staticmethod
        def _is_allowed_origin(origin: str) -> bool:
            app_origin = (os.environ.get("APP_ORIGIN") or "").strip().rstrip("/")
            if app_origin and origin == app_origin:
                return True
            return bool(LOCAL_ORIGIN.match(origin))

        def _cors(self) -> None:
            origin = self.headers.get("Origin", "")
            if origin and self._is_allowed_origin(origin):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Credentials", "true")
                self.send_header("Vary", "Origin")
                self.send_header(
                    "Access-Control-Allow-Headers",
                    "Content-Type, Authorization, X-Service-Token, X-CSRF-Token",
                )
                self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")

        def _send(self, code: int, payload, *, cookies: list[str] | None = None) -> None:
            data = json.dumps(payload, default=str).encode("utf-8")
            self.send_response(code)
            self._cors()
            for c in cookies or ():
                self.send_header("Set-Cookie", c)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _redirect(self, location: str, *, cookies: list[str] | None = None) -> None:
            self.send_response(302)
            for c in cookies or ():
                self.send_header("Set-Cookie", c)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _cookie_value(self, name: str) -> str | None:
            cookie_hdr = self.headers.get("Cookie") or ""
            if not cookie_hdr:
                return None
            jar = SimpleCookie()
            jar.load(cookie_hdr)
            return jar[name].value if name in jar else None

        @staticmethod
        def _session_cookie_header(raw_session: str, max_age: int) -> str:
            return (
                f"{SESSION_COOKIE_NAME}={raw_session}; "
                f"HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age={max_age}"
            )

        def _authenticate(self) -> dict[str, Any] | None:
            """Authenticate via session cookie or named hashed service token. No open bypass."""
            auth_header = (self.headers.get("Authorization") or "").strip()
            svc_token = (self.headers.get("X-Service-Token") or "").strip()
            if auth_header.lower().startswith("bearer "):
                svc_token = auth_header[7:].strip()
            if svc_token:
                tok = reg.db.verify_service_token(svc_token)
                if not tok:
                    return None
                return {
                    "type": "service_token",
                    "auth_method": "service_token",
                    "org_id": tok["org_id"],
                    "user_id": None,
                    "token_id": tok["id"],
                    "name": tok["name"],
                    "email": None,
                    "display_name": tok["name"],
                    "roles": [],
                    "manual_roles": [],
                    "group_roles": [],
                    "scopes": tok["scopes"],
                    "csrf_token": "",
                }

            raw_session = self._cookie_value(SESSION_COOKIE_NAME)
            if raw_session:
                sess = reg.db.verify_session(raw_session)
                if sess:
                    return {
                        "type": "user",
                        "auth_method": "cookie",
                        "raw_session": raw_session,
                        "org_id": sess["org_id"],
                        "user_id": sess["user_id"],
                        "name": sess["email"],
                        "email": sess["email"],
                        "display_name": sess["display_name"],
                        "roles": sess["roles"],
                        "manual_roles": sess["manual_roles"],
                        "group_roles": sess["group_roles"],
                        "key_session": bool(sess.get("key_session")),
                        "scopes": [],
                        "csrf_token": sess["csrf_token"],
                    }
            return None

        def _verify_origin(self) -> bool:
            origin = (self.headers.get("Origin") or "").strip().rstrip("/")
            if origin:
                return self._is_allowed_origin(origin)
            referer = (self.headers.get("Referer") or "").strip()
            if referer:
                p = urlparse(referer)
                if p.scheme and p.netloc:
                    return self._is_allowed_origin(f"{p.scheme}://{p.netloc}")
            return False

        def _enforce_csrf(self, principal: dict[str, Any]) -> None:
            if principal.get("auth_method") != "cookie":
                return
            if not self._verify_origin():
                raise PolicyDenied("CSRF check failed: untrusted or missing Origin")
            presented = (self.headers.get("X-CSRF-Token") or "").strip()
            expected = str(principal.get("csrf_token") or "")
            if not presented or not expected or not hmac.compare_digest(presented, expected):
                raise PolicyDenied("CSRF check failed: invalid X-CSRF-Token")

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 1_000_000:
                raise ACFError("request body too large", "invalid_input")
            raw = self.rfile.read(n) if n else b"{}"
            try:
                data = json.loads(raw or b"{}")
            except json.JSONDecodeError as exc:
                raise ACFError("body is not valid JSON", "invalid_input") from exc
            if not isinstance(data, dict):
                raise ACFError("body must be a JSON object", "invalid_input")
            return data

        @staticmethod
        def _require_admin(principal: dict[str, Any]) -> None:
            if principal["type"] != "user" or "admin" not in set(principal.get("roles") or []):
                raise PolicyDenied("admin role is required")

        def _handle_public_auth(self, method: str, path: str, qs: dict[str, str]) -> bool:
            _ = qs
            if method == "GET" and path == "/api/auth/config":
                key_cfg = validate_login_keys_from_env()
                self._send(
                    200,
                    {
                        "mode": "key",
                        "sso_enabled": False,
                        "configured": key_cfg["configured"],
                        "missing": key_cfg["missing"],
                        "missing_named": key_cfg["missing_named"],
                        "error": key_cfg["conflict_error"],
                    },
                )
                return True

            if method == "POST" and path == "/api/auth/login":
                origin = (self.headers.get("Origin") or "").strip()
                if origin and not self._is_allowed_origin(origin.rstrip("/")):
                    self._send(403, {"error": "untrusted Origin", "code": "forbidden"})
                    return True

                key_cfg = validate_login_keys_from_env()
                if key_cfg["conflict_error"]:
                    self._send(500, {"error": key_cfg["conflict_error"], "code": "key_conflict"})
                    return True
                if key_cfg["missing"]:
                    missing_str = ", ".join(key_cfg["missing"])
                    self._send(
                        503,
                        {
                            "error": f"Missing required .env variable(s): {missing_str}",
                            "code": "keys_not_configured",
                            "missing": key_cfg["missing"],
                        },
                    )
                    return True

                body = self._body()
                raw_email = str(body.get("email") or "").strip().lower()
                presented_key = str(body.get("access_key") or "").strip()
                client_ip = self.client_address[0] if self.client_address else "127.0.0.1"

                retry_after = limiter.check_allowed(client_ip, raw_email)
                if retry_after is not None:
                    self.send_response(429)
                    self._cors()
                    self.send_header("Retry-After", str(retry_after))
                    data = json.dumps({
                        "error": f"Too many failed sign-in attempts. Try again in {retry_after}s.",
                        "code": "rate_limited",
                    }).encode("utf-8")
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return True

                session_roles: list[str] | None = None
                if presented_key and hmac.compare_digest(
                    presented_key.encode("utf-8"), key_cfg["operator_key"].encode("utf-8")
                ):
                    session_roles = ["operator", "viewer"]
                elif presented_key and any(
                    hmac.compare_digest(presented_key.encode("utf-8"), oval.encode("utf-8"))
                    for oval in key_cfg["owner_keys"]
                ):
                    session_roles = ["admin", "approver", "viewer"]

                if session_roles is None:
                    limiter.record_failure(client_ip, raw_email)
                    self._send(401, {"error": "Invalid work email or access key.", "code": "invalid_credentials"})
                    return True

                try:
                    member = verify_slack_member_email(reg, raw_email)
                except PolicyDenied as exc:
                    limiter.record_failure(client_ip, raw_email)
                    self._send(403, {"error": str(exc), "code": exc.code})
                    return True
                except ACFError as exc:
                    limiter.record_failure(client_ip, raw_email)
                    code = 401 if exc.code == "invalid_credentials" else 502
                    self._send(code, {"error": str(exc), "code": exc.code})
                    return True

                limiter.reset(client_ip, raw_email)
                old_sess = self._cookie_value(SESSION_COOKIE_NAME)
                if old_sess:
                    reg.db.revoke_session(old_sess)

                user = reg.db.upsert_verified_key_user(
                    reg.org_id, member["email"], member["display_name"]
                )
                raw_session = secrets.token_urlsafe(32)
                csrf_token = secrets.token_urlsafe(32)
                ttl = 8 * 3600
                reg.db.create_session(
                    reg.org_id,
                    user["id"],
                    hash_token(raw_session),
                    ttl_seconds=ttl,
                    csrf_token=csrf_token,
                    session_roles=session_roles,
                )
                reg.db.record_audit_event(
                    org_id=reg.org_id,
                    target="auth",
                    actor=member["email"],
                    action="key_login",
                    result="ok",
                    detail={"roles": session_roles, "slack_user_id": member["slack_user_id"]},
                )
                cookie = self._session_cookie_header(raw_session, ttl)
                self._send(
                    200,
                    {
                        "ok": True,
                        "email": member["email"],
                        "display_name": member["display_name"],
                        "roles": session_roles,
                        "csrf_token": csrf_token,
                    },
                    cookies=[cookie],
                )
                return True

            if method == "GET" and path in ("/api/auth/login", "/api/auth/callback"):
                self._send(404, {"error": "SSO login is disabled", "code": "sso_disabled"})
                return True

            return False

        def _dispatch(self, method: str) -> None:
            url = urlparse(self.path)
            qs = {k: v[0] for k, v in parse_qs(url.query).items()}
            path = url.path.rstrip("/")

            if self._handle_public_auth(method, path, qs):
                return

            principal = self._authenticate()
            if principal is None:
                return self._send(401, {"error": "authentication required", "code": "unauthenticated"})
            can = abilities(principal)
            org_id = principal["org_id"]
            try:
                if method in ("POST", "PUT", "PATCH", "DELETE"):
                    self._enforce_csrf(principal)

                if method == "POST" and path == "/api/auth/logout":
                    if principal.get("raw_session"):
                        reg.db.revoke_session(principal["raw_session"])
                    return self._send(
                        200,
                        {"ok": True, "logout_url": None, "redirect_to": "/login"},
                        cookies=[self._session_cookie_header("", 0)],
                    )

                with LOCK:
                    body = self._body() if method in ("POST", "PUT", "PATCH") else {}
                    target = qs.get("target") or body.get("target")

                    if method == "GET" and path == "/api/me":
                        return self._send(200, {
                            "type": principal["type"],
                            "user_id": principal.get("user_id"),
                            "name": principal["name"],
                            "email": principal["email"],
                            "display_name": _display_name_from_principal(principal),
                            "roles": principal["roles"],
                            "manual_roles": principal["manual_roles"],
                            "group_roles": principal["group_roles"],
                            "scopes": principal["scopes"],
                            "csrf_token": principal["csrf_token"],
                            "can": can,
                        })

                    if principal["type"] == "user" and not principal["roles"]:
                        raise PolicyDenied("No access yet, ask an admin")

                    # ---- Settings > Access (admin only) ----
                    if path.startswith("/api/settings/access"):
                        self._require_admin(principal)
                        if method == "GET" and path == "/api/settings/access":
                            return self._send(200, {
                                "org": reg.db.get_organization(org_id),
                                "users": reg.db.list_users(org_id),
                                "group_mappings": reg.db.list_group_mappings(org_id),
                                "service_tokens": reg.db.list_service_tokens(org_id),
                            })
                        if method == "PATCH" and path == "/api/settings/access":
                            updated = reg.db.update_org_settings(
                                org_id,
                                requester_cannot_approve_own=bool(body.get("requester_cannot_approve_own", True)),
                            )
                            reg.db.record_audit_event(
                                org_id=org_id, target="org", actor=principal["name"],
                                action="update_org_settings", result="ok",
                                detail={"requester_cannot_approve_own": updated["requester_cannot_approve_own"]},
                            )
                            return self._send(200, updated)
                        if method == "POST" and path == "/api/settings/access/users":
                            user = reg.db.create_or_update_user(
                                org_id,
                                str(body.get("email") or ""),
                                display_name=body.get("display_name"),
                                roles=body.get("roles"),
                                assigned_by=principal["name"],
                            )
                            reg.db.record_audit_event(
                                org_id=org_id, target="org", actor=principal["name"],
                                action="upsert_user", event_target=user["email"], result="ok",
                                detail={"roles": user["roles"]},
                            )
                            return self._send(200, user)
                        m = re.fullmatch(r"/api/settings/access/users/([\w-]+)/roles", path)
                        if method == "PUT" and m:
                            user = reg.db.set_user_roles(
                                org_id, m.group(1), list(body.get("roles") or []), assigned_by=principal["name"]
                            )
                            reg.db.record_audit_event(
                                org_id=org_id, target="org", actor=principal["name"],
                                action="set_user_roles", event_target=user["email"], result="ok",
                                detail={"roles": user["roles"]},
                            )
                            return self._send(200, user)
                        if method == "POST" and path == "/api/settings/access/groups":
                            grp = reg.db.add_group_mapping(
                                org_id, str(body.get("idp_group") or ""), str(body.get("role") or ""),
                                created_by=principal["name"],
                            )
                            reg.db.record_audit_event(
                                org_id=org_id, target="org", actor=principal["name"],
                                action="add_group_mapping", event_target=grp["idp_group"], result="ok",
                                detail={"role": grp["role"]},
                            )
                            return self._send(200, grp)
                        m = re.fullmatch(r"/api/settings/access/groups/([\w-]+)", path)
                        if method == "DELETE" and m:
                            reg.db.remove_group_mapping(org_id, m.group(1))
                            return self._send(200, {"deleted": True})
                        if method == "POST" and path == "/api/settings/access/tokens":
                            rec, raw = reg.db.create_service_token(
                                org_id, str(body.get("name") or ""), list(body.get("scopes") or []),
                                created_by=principal["name"],
                            )
                            reg.db.record_audit_event(
                                org_id=org_id, target="org", actor=principal["name"],
                                action="create_service_token", event_target=rec["name"], result="ok",
                                detail={"scopes": rec["scopes"]},
                            )
                            return self._send(200, {"token": raw, "record": rec})
                        m = re.fullmatch(r"/api/settings/access/tokens/([\w-]+)/revoke", path)
                        if method == "POST" and m:
                            rec = reg.db.revoke_service_token(org_id, m.group(1))
                            reg.db.record_audit_event(
                                org_id=org_id, target="org", actor=principal["name"],
                                action="revoke_service_token", event_target=rec["name"], result="ok",
                            )
                            return self._send(200, rec)
                        return self._send(404, {"error": "not found"})

                    # ---- Connector Catalog, State & Lifecycle Endpoints ----
                    if method == "GET" and path == "/api/connectors/slack/catalog":
                        if not can["run_read"]:
                            raise PolicyDenied("No access yet, ask an admin")
                        return self._send(200, {
                            "capabilities": SLACK_CAPABILITY_SCOPE_TABLE,
                            "permission_groups": SLACK_PERMISSION_GROUPS,
                            "default_read_scopes": DEFAULT_READ_SCOPES,
                        })

                    if method == "GET" and path == "/api/connectors/slack/state":
                        if not can["run_read"]:
                            raise PolicyDenied("No access yet, ask an admin")
                        tname = target or reg.default
                        api_t = reg.get(tname)
                        ov = api_t.overview()
                        grants_res = ov["grants"]
                        db_conn = reg.db.get_connector_connection(org_id, tname)
                        all_conns = reg.db.list_connector_connections(org_id)
                        lim = reg.db.get_connector_limits(org_id, tname)
                        reqs = [
                            r for r in reg.db.list_approval_requests(org_id, target=tname)
                            if r["capability"] == "connector.connect" and r["status"] in ("pending", "approved")
                        ]
                        token_ok = ov["health"]["status"] != "Unreachable"
                        if db_conn and db_conn.get("status") == "disconnected":
                            eff_status = "disconnected"
                        elif db_conn and db_conn.get("status") == "active":
                            eff_status = "active"
                        else:
                            eff_status = "pending"

                        effective_scopes = (
                            db_conn["scopes"]
                            if (db_conn and db_conn.get("scopes"))
                            else (grants_res.get("granted") or DEFAULT_READ_SCOPES)
                        )
                        conn_payload = {
                            "id": (db_conn or {}).get("id") or f"env_{tname}",
                            "org_id": org_id,
                            "app_type": "slack",
                            "target": tname,
                            "workspace_id": ov["workspace"].get("team_id"),
                            "workspace_name": ov["workspace"].get("name") or tname,
                            "workspace_url": ov["workspace"].get("url"),
                            "install_mode": (db_conn or {}).get("install_mode") or "consent_workspace",
                            "credential_storage": "env",
                            "status": eff_status,
                            "has_token": token_ok,
                            "token_expires_at": None,
                            "rotation_enabled": False,
                            "last_refreshed_at": None,
                            "reauth_days": (db_conn or {}).get("reauth_days", 180),
                            "notify_group": (db_conn or {}).get("notify_group", "IT Admins"),
                            "scopes": effective_scopes,
                            "alerts_channel_enabled": bool((db_conn or {}).get("alerts_channel_enabled", False)),
                            "deactivate_enabled": bool((db_conn or {}).get("deactivate_enabled", False)),
                            "test_summary": (db_conn or {}).get("test_summary"),
                            "connected_by_user_id": (db_conn or {}).get("connected_by_user_id"),
                            "created_at": (db_conn or {}).get("created_at") or time.time(),
                            "updated_at": (db_conn or {}).get("updated_at") or time.time(),
                        }
                        return self._send(200, {
                            "target": tname,
                            "env_slack_configured": token_ok,
                            "workspace": ov["workspace"],
                            "health": ov["health"],
                            "grants": grants_res,
                            "connection": conn_payload,
                            "all_connections": all_conns,
                            "limits": lim,
                            "catalog": SLACK_CAPABILITY_SCOPE_TABLE,
                            "permission_groups": SLACK_PERMISSION_GROUPS,
                            "default_read_scopes": DEFAULT_READ_SCOPES,
                            "pending_connector_requests": reqs,
                        })

                    if method == "POST" and path == "/api/connectors/slack/request":
                        if principal["type"] != "user" or not can["run_read"]:
                            raise PolicyDenied("signed-in access required to request a connector")
                        tname = str(body.get("target") or reg.default).strip()
                        note = str(body.get("reason") or "").strip()
                        summary = f"Connect Slack workspace ({tname})" + (f": {note}" if note else "")
                        has_env_appr = bool(validate_login_keys_from_env()["owner_keys"])
                        req = reg.db.create_approval_request(
                            org_id=org_id,
                            target=tname,
                            connector_id="slack",
                            capability="connector.connect",
                            plan_hash="connector-connect",
                            requester_user_id=principal.get("user_id"),
                            requester_name=principal["name"],
                            summary=summary,
                            inputs={"target": tname, "reason": note},
                            allow_env_approver=has_env_appr,
                        )
                        reg.db.record_audit_event(
                            org_id=org_id, target=tname, actor=principal["name"],
                            action="connector_requested", capability="connector.connect",
                            event_target=req["id"], result="pending",
                        )
                        return self._send(200, {"request": req, "message": "Request submitted to owner/approvers."})

                    if method == "POST" and path == "/api/connectors/slack/config":
                        self._require_admin(principal)
                        tname = str(body.get("target") or reg.default).strip()
                        install_mode = str(body.get("install_mode") or "consent_workspace")
                        scopes = list(body.get("scopes") or DEFAULT_READ_SCOPES)
                        alerts_on = bool(body.get("alerts_channel_enabled", False))
                        deact_on = bool(body.get("deactivate_enabled", False))
                        reauth_days = int(body.get("reauth_days", 180))
                        notify_group = str(body.get("notify_group") or "IT Admins")
                        conn = reg.db.save_connector_config(
                            org_id, tname,
                            install_mode=install_mode,
                            scopes=scopes,
                            alerts_channel_enabled=alerts_on,
                            deactivate_enabled=deact_on,
                            reauth_days=reauth_days,
                            notify_group=notify_group,
                        )
                        lim_in = body.get("limits")
                        lim = reg.db.get_connector_limits(org_id, tname)
                        if isinstance(lim_in, dict):
                            lim = reg.db.save_connector_limits(
                                org_id, tname,
                                max_writes_per_hour=lim_in.get("max_writes_per_hour"),
                                ceiling=lim_in.get("ceiling"),
                                paused=lim_in.get("paused"),
                                updated_by=principal["name"],
                            )
                            if tname in reg.targets:
                                api_t = reg.get(tname)
                                api_t.session.policy.max_writes_per_hour = int(lim["max_writes_per_hour"])
                                api_t.session.policy.kill_switch = bool(lim["paused"])
                        reg.db.record_audit_event(
                            org_id=org_id, target=tname, actor=principal["name"],
                            action="connector_config_saved", event_target=tname, result="ok",
                            detail={"install_mode": install_mode, "scopes": conn["scopes"]},
                        )
                        return self._send(200, {"connection": conn, "limits": lim})

                    if method == "POST" and path == "/api/connectors/slack/test":
                        self._require_admin(principal)
                        tname = str(body.get("target") or reg.default).strip()
                        api_t = reg.get(tname)
                        ov = api_t.overview()
                        grants_res = ov["grants"]
                        ws = ov["workspace"]
                        token_ok = ov["health"]["status"] != "Unreachable"
                        scopes_ok = grants_res.get("source") in ("slack", "simulator") and not grants_res.get("error")
                        steps = [
                            {
                                "id": "env_token",
                                "label": "Verify .env Slack token against workspace (auth.test)",
                                "ok": token_ok,
                                "detail": (
                                    f"Connected to {ws.get('name') or tname} ({ws.get('team_id') or '-'})"
                                    if token_ok
                                    else (ov["health"].get("error") or "Slack auth.test failed")
                                ),
                            },
                            {
                                "id": "scopes",
                                "label": "Check granted Slack token scopes",
                                "ok": bool(scopes_ok),
                                "detail": (
                                    f"{grants_res.get('granted_count') or 0} of "
                                    f"{grants_res.get('required_count') or 0} scopes granted"
                                    if grants_res.get("source") != "error"
                                    else (grants_res.get("error") or "Could not verify Slack scopes")
                                ),
                            },
                        ]
                        ok_all = all(s["ok"] for s in steps)
                        return self._send(200, {
                            "ok": ok_all,
                            "steps": steps,
                            "workspace": ws,
                            "grants": grants_res,
                        })

                    if method == "POST" and path == "/api/connectors/slack/activate":
                        self._require_admin(principal)
                        tname = str(body.get("target") or reg.default).strip()
                        api_t = reg.get(tname)
                        ov = api_t.overview()
                        if ov["health"]["status"] == "Unreachable":
                            raise ACFError(
                                ov["health"].get("error") or "Slack .env token failed auth.test",
                                "unauthenticated",
                            )
                        db_conn = reg.db.get_connector_connection(org_id, tname)
                        grants_res = ov["grants"]
                        scopes = (
                            db_conn["scopes"]
                            if (db_conn and db_conn.get("scopes"))
                            else (grants_res.get("granted") or DEFAULT_READ_SCOPES)
                        )
                        ws = ov["workspace"]
                        summary = {
                            "ok": True,
                            "steps": [
                                {
                                    "id": "env_token",
                                    "label": "Verified Slack token from .env",
                                    "ok": True,
                                    "detail": f"Workspace {ws.get('name') or tname} ({ws.get('team_id') or '-'})",
                                }
                            ],
                        }
                        activated = reg.db.mark_connector_activated(
                            org_id,
                            tname,
                            workspace_id=ws.get("team_id"),
                            workspace_name=ws.get("name") or tname,
                            workspace_url=ws.get("url"),
                            scopes=scopes,
                            test_summary=summary,
                            actor=principal["name"],
                            connected_by_user_id=principal.get("user_id"),
                        )
                        return self._send(200, {"activated": True, "connection": activated})

                    if method == "POST" and path == "/api/connectors/slack/disconnect":
                        self._require_admin(principal)
                        tname = str(body.get("target") or reg.default).strip()
                        res = reg.db.disconnect_connector(org_id, tname, actor=principal["name"])
                        return self._send(200, res)

                    # ---- Read routes ----
                    if method == "GET" and path in (
                        "/api/targets", "/api/matrix", "/api/status", "/api/overview",
                        "/api/grants", "/api/capabilities", "/api/operations", "/api/approvals", "/api/audit",
                    ):
                        if not can["run_read"]:
                            raise PolicyDenied("read access requires viewer, operator, approver, or admin role")
                        if path == "/api/targets":
                            return self._send(200, reg.listing())
                        if path == "/api/matrix":
                            return self._send(200, reg.matrix())
                        api = reg.get(target)
                        if path == "/api/status":
                            return self._send(200, api.status())
                        if path == "/api/overview":
                            return self._send(200, api.overview())
                        if path == "/api/grants":
                            return self._send(200, api.grants())
                        if path == "/api/capabilities":
                            return self._send(200, api.capabilities())
                        if path == "/api/operations":
                            rows = api._operations(terminal=qs.get("terminal") == "1")
                            if qs.get("status"):
                                rows = [r for r in rows if r["status"] == qs["status"]]
                            return self._send(200, rows[: int(qs.get("limit", 100))])
                        if path == "/api/approvals":
                            return self._send(200, api.approvals_view())
                        if path == "/api/audit":
                            return self._send(200, api.audit(int(qs.get("tail", 50))))

                    # ---- Write / approval routes ----
                    api = reg.get(target)
                    if method == "POST" and path == "/api/pause":
                        paused = bool(body.get("paused"))
                        if paused and not can["pause"]:
                            return self._send(
                                403, {"error": "operator, admin, or pause scope required", "code": "forbidden"}
                            )
                        if not paused and not can["resume"]:
                            return self._send(403, {"error": "approver or admin role required to resume writes",
                                                    "code": "forbidden"})
                        return self._send(200, api.pause(paused, principal["name"]))

                    if method == "POST" and path == "/api/run":
                        return self._send(200, api.run(body, principal))

                    m = re.fullmatch(r"/api/approvals/([\w-]+)/approve", path)
                    if method == "POST" and m:
                        if not can["approve"]:
                            return self._send(
                                403, {"error": "approver role is required to approve", "code": "forbidden"}
                            )
                        return self._send(200, api.approve(m.group(1), principal))

                    m = re.fullmatch(r"/api/approvals/([\w-]+)/deny", path)
                    if method == "POST" and m:
                        if not can["approve"]:
                            return self._send(403, {"error": "approver role is required to deny", "code": "forbidden"})
                        return self._send(200, api.deny(m.group(1), principal))

                    m = re.fullmatch(r"/api/approvals/([\w-]+)/execute", path)
                    if method == "POST" and m:
                        return self._send(200, api.execute(m.group(1), principal))

                return self._send(404, {"error": "not found"})
            except PolicyDenied as exc:
                self._send(403, {"error": str(exc), "code": exc.code})
            except ACFError as exc:
                self._send(400, {"error": str(exc), "code": getattr(exc, "code", "vendor_error")})
            except Exception:
                self.log_error("unexpected error")
                self._send(500, {"error": "internal error; see the server console"})

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors()
            self.end_headers()

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def do_PUT(self):
            self._dispatch("PUT")

        def do_PATCH(self):
            self._dispatch("PATCH")

        def do_DELETE(self):
            self._dispatch("DELETE")

    return Handler


def main() -> int:
    ap = argparse.ArgumentParser(description="App Pilot Slack connector - local API")
    ap.add_argument("--target", default="slack-lab", help="target in targets.yaml (default slack-lab)")
    ap.add_argument("--config", default=str(ROOT / "targets.yaml"))
    ap.add_argument("--host", default="127.0.0.1", help="loopback bind host (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()

    try:
        bind_host = ensure_localhost(args.host)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    load_dotenv(ROOT / ".env")
    key_cfg = validate_login_keys_from_env()
    if key_cfg["conflict_error"]:
        print(f"error: {key_cfg['conflict_error']}", file=sys.stderr)
        return 2
    if key_cfg["missing"]:
        print(
            f"warning: missing required login key variable(s) in .env: {', '.join(key_cfg['missing'])}",
            file=sys.stderr,
        )
    elif key_cfg["missing_named"]:
        print(
            f"note: .env uses ACF_APPROVER_KEY (missing variable: {', '.join(key_cfg['missing_named'])})",
            file=sys.stderr,
        )

    reg = Registry(Path(args.config), args.target)
    reg.db.migrate_legacy_open_approvals(reg.state_dir, list(reg.targets.keys()), org_id=reg.org_id)
    reg.bridge = SlackBridge(reg, LOCK)
    api = reg.get(args.target)
    reg.bridge.start()

    httpd = ThreadingHTTPServer((bind_host, args.port), make_handler(reg))
    mode = "simulated" if api.session.connector.settings.get("simulated") else "LIVE Slack"
    print(f"Slack connector API on http://{bind_host}:{args.port}  target={args.target} ({mode})")
    print(f"config file: {Path(args.config).resolve()}  db={reg.db.path}  pid={os.getpid()}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
