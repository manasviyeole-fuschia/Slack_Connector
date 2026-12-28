"""Approvals bound to the exact plan.

- The token covers the plan hash: if the plan changes, the approval is void.
- Single use, short-lived, MFA required, no self-approval, optional two-person rule.
- Only a SHA-256 of the token is stored.

POC store is a JSON file. Phase 3 moves it to the App Pilot database and the
approver identity comes from validated IdP tokens (see the App Pilot POC).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets as pysecrets
import threading
import time
from pathlib import Path
from typing import Any

from ..errors import PolicyDenied


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class ApprovalService:
    def __init__(self, store_path: str | Path, signing_key: str, ttl_minutes: int = 30,
                 two_person: list[str] | None = None):
        if len(signing_key) < 32:
            raise ValueError("approval signing key must be at least 32 characters")
        self.path = Path(store_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._key = signing_key.encode()
        self.ttl = ttl_minutes * 60
        self.two_person = set(two_person or [])
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _save(self, data: dict[str, Any]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def request(self, capability: str, plan_hash: str, requester: str, summary: str) -> str:
        with self._lock:
            data = self._load()
            rid = pysecrets.token_hex(8)    # hex: safe on any command line
            data[rid] = {"capability": capability, "plan_hash": plan_hash, "requester": requester,
                         "summary": summary, "created": time.time(), "approvers": [],
                         "token_sha": None, "used": False}  # nosec B105
            self._save(data)
            return rid

    def pending(self) -> dict[str, Any]:
        now = time.time()
        return {k: {kk: vv for kk, vv in v.items() if kk != "token_sha"}
                for k, v in self._load().items()
                if not v["used"] and now - v["created"] < self.ttl}

    def approve(self, request_id: str, approver: str, mfa: bool, *, allow_self: bool = False) -> str | None:
        """Returns a token once enough approvers have approved, else None."""
        with self._lock:
            data = self._load()
            req = data.get(request_id)
            if not req or req["used"]:
                raise PolicyDenied("no such open approval request")
            if time.time() - req["created"] >= self.ttl:
                raise PolicyDenied("approval request expired")
            if not mfa:
                raise PolicyDenied("approver must have completed MFA")
            if not allow_self and approver.lower() == req["requester"].lower():
                raise PolicyDenied("requester cannot approve their own change")
            if approver.lower() in (a.lower() for a in req["approvers"]):
                raise PolicyDenied("this approver already approved")
            req["approvers"].append(approver)
            needed = 2 if req["capability"] in self.two_person else 1
            token = None
            if len(req["approvers"]) >= needed:
                mac = hmac.new(self._key, f"{request_id}|{req['plan_hash']}".encode(),
                               hashlib.sha256).hexdigest()
                token = f"{request_id}.{mac}"
                req["token_sha"] = _sha(token)
            self._save(data)
            return token

    def consume(self, token: str, capability: str, plan_hash: str) -> list[str]:
        """Validates and burns a token. Returns the approvers."""
        with self._lock:
            data = self._load()
            rid = token.split(".", 1)[0]
            req = data.get(rid)
            if (not req or req["used"] or not req["token_sha"]
                    or not hmac.compare_digest(req["token_sha"], _sha(token))):
                raise PolicyDenied("approval token is invalid or already used")
            if time.time() - req["created"] >= self.ttl:
                raise PolicyDenied("approval expired")
            if req["capability"] != capability or req["plan_hash"] != plan_hash:
                raise PolicyDenied("the plan changed after approval; approval is void")
            req["used"] = True
            self._save(data)
            return list(req["approvers"])
