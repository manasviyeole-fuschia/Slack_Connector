"""Local HTTP API for the App Pilot Slack connector.

The UI never talks to Slack. It talks to this server, and this server talks to the
framework (acf), which applies policy, approvals and audit exactly as the CLI does.

Run (from the project root, venv active):
    python api/server.py --target slack-lab        # offline simulator (safe default)
    python api/server.py --target slack-sandbox    # real Slack, token read from .env

Endpoints (all JSON, all under /api):
    GET  /api/status                      dashboard cards: connector, connection, identity, counts
    GET  /api/capabilities                every capability of the Slack manifest
    POST /api/run                         {capability, inputs, apply, requester, token}
    GET  /api/operations?status=&limit=   recent actions, built from the audit log
    GET  /api/approvals                   open approval requests
    POST /api/approvals/<id>/approve      {approver, mfa}
    GET  /api/audit?tail=50               audit entries + hash-chain verification

    GET  /api/me                          who the API key says you are: {name, role}
    GET  /api/targets                     every Slack target in targets.yaml (estate list)
    GET  /api/overview                    connector overview: health, rate budget, permission, grants
    GET  /api/grants                      required vs granted Slack scopes for one target
    GET  /api/matrix                      grants + ceiling for ALL targets (permission comparison)
    POST /api/pause                       {paused: bool} - the policy kill switch (in memory)

Every endpoint takes an optional ?target=<name> (POST: "target" in the body). Default is the
target given with --target.

Security: binds to 127.0.0.1 only. CORS is limited to localhost origins.
Two named people, each with a personal key in .env (set BOTH or NEITHER):
    ACF_OWNER_KEY      the owner (default name "manasvi", change with ACF_OWNER_NAME)
    ACF_OPERATOR_KEY   an operator (default name "parth", change with ACF_OPERATOR_NAME)
    (ACF_APPROVER_KEY is still accepted as an alias for ACF_OWNER_KEY)
Strict model: everyone can read everything. Operators run read and operator-tier actions and
REQUEST approval-tier ones; they cannot approve. The owner runs read and operator-tier actions
and APPROVES other people's requests; she cannot run an approval-tier change herself, because
nobody may approve their own request. After approval the requester runs it with
POST /api/approvals/<id>/execute, so no token ever has to be handed over.
Send the key as the header "X-API-Key". The server decides who you are from the key. With
neither key set the API is open (development only) and the caller supplies the names.

    POST /api/approvals/<id>/execute      run an approved request (requester only)
    POST /api/approvals/<id>/deny         deny a request (owner only); recorded in the audit log

Slack approvals (optional, see api/slack_bridge.py): requests are posted to the owner in Slack with
Approve / Deny buttons; clicks are trusted because Slack authenticates the clicker.
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import yaml
from slack_bridge import SlackBridge  # api/ is on sys.path when run as: python api/server.py

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from acf.config import open_target  # noqa: E402
from acf.errors import ACFError, PolicyDenied  # noqa: E402

LOCAL_ORIGIN = re.compile(r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$")
LOCK = threading.Lock()          # one request at a time: the audit file and sim state are not thread-safe


def load_dotenv(path: Path) -> None:
    """Same convention as the CLI: KEY=value lines in .env, real environment wins."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


# The framework has no separate risk rating; the tier (how much oversight an action needs) is what
# it enforces. We derive a plain Low / Medium / High label from it so the UI can show both.
RISK_FROM_TIER = {"read": "low", "operator": "medium", "approval": "high", "never": "high"}

OWNER, OPERATOR = "owner", "operator"


def role_names() -> dict[str, str]:
    return {OWNER: (os.environ.get("ACF_OWNER_NAME") or "manasvi").strip().lower(),
            OPERATOR: (os.environ.get("ACF_OPERATOR_NAME") or "parth").strip().lower()}


def identify(provided: str, keys: dict[str, str], names: dict[str, str]) -> tuple[str, str] | None:
    """Match a presented key to a person in constant time. Returns (name, role) or None."""
    for role, key in keys.items():
        if provided and hmac.compare_digest(provided.encode(), key.encode()):
            return names[role], role
    return None


def abilities(role: str) -> dict:
    """What the UI may offer this role. The server enforces the same rules; this only drives buttons."""
    if role == OWNER:
        return {"run_read": True, "run_operator_tier": True, "request_approval_tier": False,
                "approve": True, "pause": True, "resume": True}
    if role == OPERATOR:
        return {"run_read": True, "run_operator_tier": True, "request_approval_tier": True,
                "approve": False, "pause": True, "resume": False}
    return {"run_read": True, "run_operator_tier": True, "request_approval_tier": True,
            "approve": True, "pause": True, "resume": True}      # open mode (development)


class Api:
    def __init__(self, config: Path, target: str):
        self.target = target
        self.config = Path(config).resolve()
        self.loaded_mtime = self.config.stat().st_mtime
        self.bridge = None                     # SlackBridge, attached by the Registry (optional)
        self._requests: dict[str, dict] = {}   # approval id -> {capability, inputs, requester} (memory only)
        self._tokens: dict[str, str] = {}      # approval id -> single-use token, kept server side
        self.session = open_target(config, target)
        self.manifest = self.session.connector.manifest

    # ------------------------------------------------------------------ helpers
    def _tier_of(self, capability: str) -> str:
        """The tier that actually applies: the manifest's, unless targets.yaml made it stricter."""
        spec = self.manifest.capabilities.get(capability)
        return self.session.policy.effective_tier(spec) if spec else "unknown"

    TERMINAL = {"read", "write_applied", "write_failed", "read_failed", "denied", "rejected", "rolled_back"}

    def _operations(self, terminal: bool = False) -> list[dict]:
        """One row per audited event. The framework has no separate operation table; the
        hash-chained audit log is the source of truth, so we present that.
        terminal=True keeps only the final outcome of each action (what a person calls 'an operation')."""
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
            result = ("success" if ev in ("read", "write_applied", "verified", "approved")
                      else "denied" if ev in ("denied", "rejected")
                      else "failed" if ev.endswith("failed") or ev == "rolled_back" else "pending")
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
            "connector": {"id": self.manifest.id, "name": self.manifest.name,
                          "version": self.manifest.version, "phase": self.manifest.phase,
                          "capabilities": len(self.manifest.capabilities)},
            "target": self.target,
            "backend": "simulated" if c.settings.get("simulated") else "live",
            "policy_mode": getattr(self.session.policy, "mode", "unknown"),
            "connection": conn,
            "workspace": {"team_id": c.settings.get("team_id")},
            "pending_approvals": len(self.session.approvals.pending()),
            "audit": {"verified": ok, "broken_at_line": bad_line},
            "operations": {"total": len(ops), "by_status": by_status},
        }

    def capabilities(self) -> list[dict]:
        out = []
        for spec in self.manifest.capabilities.values():
            out.append({
                "name": spec.name,
                "description": " ".join(spec.description.split()),
                "kind": spec.kind,
                "tier": self._tier_of(spec.name),
                "risk": RISK_FROM_TIER.get(self._tier_of(spec.name), "high"),
                "approval_required": self._tier_of(spec.name) == "approval",
                "reversible": spec.reversible,
                "permissions": spec.permissions,
                "inputs": {n: {**i.json_schema(), "required": i.required} for n, i in spec.inputs.items()},
            })
        return out

    def run(self, body: dict) -> dict:
        cap = body.get("capability")
        if cap not in self.manifest.capabilities:
            raise ACFError(f"unknown capability '{cap}'", "invalid_input")
        res = self.session.executor.run(
            cap, body.get("inputs") or {}, requester=str(body.get("requester") or "ui.user"),
            apply=bool(body.get("apply")), approval_token=body.get("token"),
            limit=int(body.get("limit") or 100))
        out = res.to_dict()
        if out.get("approval_request"):
            self._requests[out["approval_request"]] = {
                "capability": cap, "inputs": body.get("inputs") or {},
                "requester": str(body.get("requester") or "ui.user")}
            if self.bridge:
                self.bridge.on_request(self, out["approval_request"], str(body.get("requester") or "ui.user"),
                                       cap, (out.get("plan") or {}).get("summary") or cap)
        return out

    def _denied_ids(self) -> set[str]:
        """Denials live in the audit log, so they survive a restart."""
        return {e["request_id"] for e in self.session.audit.entries()
                if e.get("event") == "rejected" and e.get("request_id")}

    def approvals_view(self) -> dict:
        view, denied = {}, self._denied_ids()
        for rid, rec in self.session.approvals.pending().items():
            req = self._requests.get(rid)
            state = "denied" if rid in denied else ("approved" if rid in self._tokens else "waiting")
            view[rid] = {**rec, "state": state, "inputs": req["inputs"] if req else None,
                         "slack": self.bridge.info(self.target, rid) if self.bridge else {"enabled": False}}
        return view

    def execute(self, request_id: str, caller: str) -> dict:
        """Run an approved request with the token the server kept. Only the requester may do this."""
        req = self._requests.get(request_id)
        if not req:
            raise ACFError("this request is not known to the running API (it may predate a restart); "
                           "submit it again", "not_found")
        if req["requester"] != caller:
            raise PolicyDenied("only the person who requested this change can run it")
        token = self._tokens.get(request_id)
        if not token:
            raise ACFError("this request has not been approved yet", "invalid_input")
        self._tokens.pop(request_id, None)           # single use, whatever happens next
        self._requests.pop(request_id, None)
        res = self.session.executor.run(req["capability"], req["inputs"], requester=caller,
                                        apply=True, approval_token=token, limit=100)
        out = res.to_dict()
        if self.bridge:
            self.bridge.on_executed(self, request_id, out.get("status", ""), out.get("message", ""))
        return out

    def approve(self, request_id: str, body: dict, reveal_token: bool = True) -> dict:
        approver = str(body.get("approver") or "").strip()
        if not approver:
            raise ACFError("approver is required", "invalid_input")
        if request_id in self._denied_ids():
            raise ACFError("this request was denied", "invalid_input")
        token = self.session.approvals.approve(request_id, approver, mfa=bool(body.get("mfa")))
        self.session.audit.write("approved", connector=self.manifest.id,
                                 request_id=request_id, approver=approver)
        if token:
            self._tokens[request_id] = token
        who = (self._requests.get(request_id) or {}).get("requester")
        if token and self.bridge:
            self.bridge.on_decision(self, request_id, "approved", approver, who)
        message = ("approved" + (f"; {who} can now run it" if who else "")) if token \
            else "recorded; another approver is still needed"
        return {"complete": token is not None, "token": token if reveal_token else None,
                "requester": who, "message": message}

    def deny(self, request_id: str, by: str) -> dict:
        """The framework has no 'deny'; we record it in the audit log and refuse to approve it afterwards."""
        pending = self.session.approvals.pending()
        if request_id not in pending:
            raise ACFError("unknown or expired approval request", "not_found")
        if request_id in self._denied_ids():
            raise ACFError("this request was already denied", "invalid_input")
        req = self._requests.pop(request_id, None)
        self._tokens.pop(request_id, None)
        self.session.audit.write("rejected", connector=self.manifest.id, request_id=request_id, approver=by,
                                 capability=(req or {}).get("capability") or pending[request_id].get("capability"))
        if self.bridge:
            self.bridge.on_decision(self, request_id, "denied", by, (req or {}).get("requester"))
        return {"denied": True, "requester": (req or {}).get("requester"), "message": "denied; nothing was changed"}

    # ---- grants / overview / pause -------------------------------------------------
    def required_scopes(self) -> list[str]:
        return sorted({p.split()[0] for spec in self.manifest.capabilities.values() for p in spec.permissions})

    def grants(self) -> dict:
        """Required scopes (from the manifest) against the scopes Slack says the token holds."""
        required, c = self.required_scopes(), self.session.connector
        if c.settings.get("simulated"):
            missing = set((c.settings.get("sim") or {}).get("missing_scopes") or [])
            return {"required": required, "granted": [r for r in required if r not in missing],
                    "missing": [r for r in required if r in missing], "source": "simulator", "error": None}
        try:
            resp = c.http.request("GET", "/api/auth.test")
            header = resp.headers.get("x-oauth-scopes")
        except ACFError as exc:
            return {"required": required, "granted": None, "missing": None, "source": "error", "error": str(exc)}
        if header is None:
            return {"required": required, "granted": None, "missing": None, "source": "unknown",
                    "error": "Slack did not report the token's scopes"}
        have = {x.strip() for x in header.split(",") if x.strip()}
        return {"required": required, "granted": [r for r in required if r in have],
                "missing": [r for r in required if r not in have], "source": "slack", "error": None}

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
        writes = sum(1 for e in hour if e.get("event") == "write_applied")
        workspace, error = {"team_id": c.settings.get("team_id")}, None
        try:
            me = c._api("auth.test")
            workspace = {"team_id": me.get("team_id"), "name": me.get("team"), "url": me.get("url")}
        except ACFError as exc:
            error = str(exc)
        g = self.grants()
        caps = list(self.manifest.capabilities.values())
        health = "Unreachable" if error else ("Degraded" if errors else "Healthy")
        return {
            "target": self.target,
            "backend": "simulated" if c.settings.get("simulated") else "live",
            "title": f"{self.manifest.name} - {self.target}",
            "workspace": workspace,
            "connector": {"id": self.manifest.id, "name": self.manifest.name,
                          "version": self.manifest.version, "phase": self.manifest.phase},
            "health": {"status": health, "error": error,
                       "last_read_at": reads[-1]["time"] if reads else None,
                       "last_read_age_s": self._age(reads[-1]["time"]) if reads else None,
                       "freshness": "live (every read goes to Slack; nothing is cached)",
                       "errors_24h": errors},
            "rate_budget": {"writes_last_hour": writes, "max_writes_per_hour": pol.max_writes_per_hour,
                            "percent": round(100 * writes / pol.max_writes_per_hour) if pol.max_writes_per_hour else 0,
                            "throttled_24h": None},        # the HTTP client waits on 429s silently; not counted yet
            "effective_permission": {"read": [s.name for s in caps if s.kind == "read"],
                                     "change": [s.name for s in caps if s.kind == "write"],
                                     "ceiling": self.ceiling(), "policy_mode": pol.mode},
            "grants": {**g, "required_count": len(g["required"]),
                       "granted_count": None if g["granted"] is None else len(g["granted"])},
            "paused": pol.kill_switch,
            "pending_approvals": len(self.session.approvals.pending()),
            "scope": {k: list(v) if isinstance(v, (list, tuple)) else v for k, v in (c.scope or {}).items()},
            "config_file": str(self.config),
            "slack_approvals": self.bridge.public_status() if self.bridge else {"enabled": False},
        }

    def pause(self, paused: bool) -> dict:
        self.session.policy.kill_switch = bool(paused)
        self.session.audit.write("paused" if paused else "resumed", connector=self.manifest.id)
        return {"paused": self.session.policy.kill_switch}

    def audit(self, tail: int) -> dict:
        ok, bad_line = self.session.audit.verify()
        entries = [{k: v for k, v in e.items() if k not in ("prev", "hash")}
                   for e in self.session.audit.entries()[-tail:]]
        entries.reverse()
        return {"verified": ok, "broken_at_line": bad_line, "entries": entries}


class Registry:
    """All Slack targets in targets.yaml. A target's session is opened the first time it is asked for."""

    def __init__(self, config: Path, default: str):
        self.config, self.default = config, default
        self.targets = self._read_targets()
        if default not in self.targets:
            raise ACFError(f"target '{default}' is not a Slack target in {config.name}", "invalid_input")
        self._apis: dict[str, Api] = {}
        self.bridge = None

    def _read_targets(self) -> dict:
        cfg = yaml.safe_load(self.config.read_text(encoding="utf-8")) or {}
        return {n: t for n, t in (cfg.get("targets") or {}).items()
                if str(t.get("connector", "")).rstrip("/").endswith("slack")}

    def get(self, name: str | None = None) -> Api:
        name = name or self.default
        if name not in self.targets:
            raise ACFError(f"unknown target '{name}'", "invalid_input")
        stamp = self.config.stat().st_mtime
        old = self._apis.get(name)
        if old is not None and stamp != old.loaded_mtime:
            # targets.yaml was edited while the server ran: reopen so the new scope and policy apply,
            # keeping in-flight approvals and the pause switch.
            fresh = Api(self.config, name)
            fresh._requests, fresh._tokens, fresh.bridge = old._requests, old._tokens, self.bridge
            fresh.session.policy.kill_switch = old.session.policy.kill_switch
            self._apis[name] = fresh
            self.targets = self._read_targets()
            print(f"reloaded {self.config.name} for target {name}", file=sys.stderr)
        elif old is None:
            self._apis[name] = Api(self.config, name)
            self._apis[name].bridge = self.bridge
        return self._apis[name]

    def listing(self) -> list[dict]:
        out = []
        for n, t in self.targets.items():
            st = t.get("settings") or {}
            out.append({"name": n, "backend": "simulated" if st.get("simulated") else "live",
                        "team_id": st.get("team_id"), "active": n == self.default,
                        "policy_mode": (t.get("policy") or {}).get("mode")})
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
                rows.append({"target": n, "backend": "simulated" if sim else "live", "workspace": ws,
                             "ok": g["error"] is None, "error": g["error"], "required": g["required"],
                             "granted": g["granted"], "ceiling": api.ceiling(),
                             "paused": api.session.policy.kill_switch})
            except Exception as exc:        # a target that cannot even open (no token, bad config)
                rows.append({"target": n, "ok": False, "error": str(exc), "workspace": None,
                             "required": [], "granted": None, "ceiling": None, "paused": None})
        return {"targets": rows}


def make_handler(reg: Registry, keys: dict[str, str], names: dict[str, str]):
    class Handler(BaseHTTPRequestHandler):
        server_version = "AppPilotSlackAPI/0.1"

        def log_message(self, fmt, *args):      # one quiet line per request
            sys.stderr.write("api: " + (fmt % args) + "\n")

        # -------------------------------------------------- plumbing
        def _cors(self) -> None:
            origin = self.headers.get("Origin", "")
            if LOCAL_ORIGIN.match(origin):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-API-Key")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

        def _send(self, code: int, payload) -> None:
            data = json.dumps(payload, default=str).encode("utf-8")
            self.send_response(code)
            self._cors()
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _who(self):
            """(name, role) for the caller; ('', 'open') when keys are not configured."""
            if not keys:
                return "", "open"
            return identify(self.headers.get("X-API-Key", ""), keys, names)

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

        def _dispatch(self, method: str) -> None:
            url = urlparse(self.path)
            qs = {k: v[0] for k, v in parse_qs(url.query).items()}
            path = url.path.rstrip("/")
            who = self._who()
            if who is None:
                return self._send(401, {"error": "missing or wrong X-API-Key"})
            name, role = who
            try:
                with LOCK:
                    body = self._body() if method == "POST" else {}
                    target = qs.get("target") or body.get("target")
                    if method == "GET" and path == "/api/targets":
                        return self._send(200, reg.listing())
                    if method == "GET" and path == "/api/matrix":
                        return self._send(200, reg.matrix())
                    if method == "GET" and path == "/api/me":
                        return self._send(200, {"name": name or None, "display_name": name.title() if name else None,
                                                "role": role, "can": abilities(role)})
                    api = reg.get(target)
                    if method == "GET" and path == "/api/status":
                        return self._send(200, api.status())
                    if method == "GET" and path == "/api/overview":
                        return self._send(200, api.overview())
                    if method == "GET" and path == "/api/grants":
                        return self._send(200, api.grants())
                    if method == "GET" and path == "/api/capabilities":
                        return self._send(200, api.capabilities())
                    if method == "GET" and path == "/api/operations":
                        rows = api._operations(terminal=qs.get("terminal") == "1")
                        if qs.get("status"):
                            rows = [r for r in rows if r["status"] == qs["status"]]
                        return self._send(200, rows[: int(qs.get("limit", 100))])
                    if method == "GET" and path == "/api/approvals":
                        return self._send(200, api.approvals_view())
                    if method == "GET" and path == "/api/audit":
                        return self._send(200, api.audit(int(qs.get("tail", 50))))
                    if method == "POST" and path == "/api/pause":
                        paused = bool(body.get("paused"))
                        if role == OPERATOR and not paused:
                            return self._send(403, {"error": "only the owner can resume writes",
                                                    "code": "forbidden"})
                        return self._send(200, api.pause(paused))
                    if method == "POST" and path == "/api/run":
                        if (role == OWNER and body.get("apply")
                                and api._tier_of(body.get("capability")) == "approval"):
                            return self._send(403, {"error": "approval-tier changes are requested by an operator "
                                                    "and approved by the owner (nobody approves their own request)",
                                                    "code": "forbidden"})
                        if name:
                            body["requester"] = name          # identity comes from the key
                        return self._send(200, api.run(body))
                    m = re.fullmatch(r"/api/approvals/([\w-]+)/approve", path)
                    if method == "POST" and m:
                        if role == OPERATOR:
                            return self._send(403, {"error": "only the owner can approve", "code": "forbidden"})
                        if name:
                            body["approver"] = name
                            body["mfa"] = True                # holding the owner key stands in for MFA in this POC
                        return self._send(200, api.approve(m.group(1), body, reveal_token=not keys))
                    m = re.fullmatch(r"/api/approvals/([\w-]+)/deny", path)
                    if method == "POST" and m:
                        if role == OPERATOR:
                            return self._send(403, {"error": "only the owner can deny", "code": "forbidden"})
                        return self._send(200, api.deny(m.group(1), name or str(body.get("approver") or "ui.user")))
                    m = re.fullmatch(r"/api/approvals/([\w-]+)/execute", path)
                    if method == "POST" and m:
                        return self._send(200, api.execute(m.group(1), name or str(body.get("requester") or "ui.user")))
                return self._send(404, {"error": "not found"})
            except PolicyDenied as exc:
                self._send(403, {"error": str(exc), "code": exc.code})
            except ACFError as exc:
                self._send(400, {"error": str(exc), "code": getattr(exc, "code", "vendor_error")})
            except Exception:                    # never leak internals to the browser
                self.log_error("unexpected error", )
                self._send(500, {"error": "internal error; see the server console"})

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors()
            self.end_headers()

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

    return Handler


def main() -> int:
    ap = argparse.ArgumentParser(description="App Pilot Slack connector - local API for the UI")
    ap.add_argument("--target", default="slack-lab", help="target in targets.yaml (default slack-lab)")
    ap.add_argument("--config", default=str(ROOT / "targets.yaml"))
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()

    load_dotenv(ROOT / ".env")
    reg = Registry(Path(args.config), args.target)
    reg.bridge = SlackBridge(reg, LOCK, role_names()[OWNER])
    api = reg.get(args.target)
    reg.bridge.start()
    owner_key = os.environ.get("ACF_OWNER_KEY") or os.environ.get("ACF_APPROVER_KEY")
    op_key = os.environ.get("ACF_OPERATOR_KEY")
    names = role_names()
    if bool(owner_key) != bool(op_key):
        print("error: set BOTH ACF_OWNER_KEY and ACF_OPERATOR_KEY, or neither", file=sys.stderr)
        return 2
    if owner_key and owner_key == op_key:
        print("error: the owner and operator keys must be different", file=sys.stderr)
        return 2
    if names[OWNER] == names[OPERATOR]:
        print("error: the owner and operator must have different names", file=sys.stderr)
        return 2
    keys = {OWNER: owner_key, OPERATOR: op_key} if owner_key and op_key else {}
    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(reg, keys, names))
    mode = "simulated" if api.session.connector.settings.get("simulated") else "LIVE Slack"
    who = f"{names[OWNER]}(owner)+{names[OPERATOR]}(operator)" if keys else "NOT SET (open, dev only)"
    print(f"Slack connector API on http://127.0.0.1:{args.port}  target={args.target} ({mode})  users={who}")
    print(f"config file: {Path(args.config).resolve()}  (edits are picked up automatically)  pid={os.getpid()}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())