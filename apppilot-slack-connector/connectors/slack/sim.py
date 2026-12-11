"""Slack simulator for the offline POC (settings.simulated: true).

Behaves like Slack where it matters for connector correctness:
  * Web API errors come back as HTTP 200 with {"ok": false, "error": "..."};
  * cursor paging via response_metadata.next_cursor (page size capped at 3 here, so
    paging always runs);
  * usergroups.users.update replaces the whole list, refuses an empty list, bots and
    guests; Slack-managed (auto_type) groups cannot be edited;
  * SCIM v2 PATCH active=false deactivates (deleted=true); the primary owner cannot be
    deactivated;
  * missing scopes can be simulated: settings.sim.missing_scopes: [users:read.email]
    hides emails and makes users.lookupByEmail fail with missing_scope.
"""
from __future__ import annotations

import base64
import time
from typing import Any

from acf.sim import SimRequest, SimTransport

PAGE = 3


def _cur(n: int) -> str:
    return base64.b64encode(f"offset:{n}".encode()).decode()


def _uncur(c: str) -> int:
    try:
        return int(base64.b64decode(c).decode().split(":")[1])
    except (ValueError, IndexError):
        return -1


class SlackSim(SimTransport):
    ROUTES = [
        ("GET", r"/api/(?P<method>[a-zA-Z.]+)", "web"),
        ("POST", r"/api/(?P<method>[a-zA-Z.]+)", "web"),
        ("GET", r"/scim/v2/Users/(?P<id>[A-Z0-9]+)", "scim_get"),
        ("PATCH", r"/scim/v2/Users/(?P<id>[A-Z0-9]+)", "scim_patch"),
    ]

    # ------------------------------------------------------------ helpers
    def _fail(self, error: str):
        return 200, {"ok": False, "error": error}

    def _missing(self, scope: str) -> bool:
        return scope in (self.options.get("missing_scopes") or [])

    def _user(self, uid: str) -> dict[str, Any] | None:
        return next((u for u in self.state["users"] if u.get("id") == uid), None)

    def _public(self, u: dict[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in u.items() if not k.startswith("_")}
        if self._missing("users:read.email") and "profile" in out:
            out["profile"] = {k: v for k, v in out["profile"].items() if k != "email"}
        return out

    def _group(self, gid: str) -> dict[str, Any] | None:
        return next((g for g in self.state["usergroups"] if g["id"] == gid), None)

    # ------------------------------------------------------------ Web API
    def web(self, req: SimRequest):
        args = {**req.query, **(req.body or {})}
        handler = getattr(self, "m_" + req.group("method").replace(".", "_"), None)
        if not handler:
            return self._fail("unknown_method")
        return handler(args)

    def m_auth_test(self, a):
        return 200, {"ok": True, "team_id": self.state["team_id"], "user_id": "UAPPPILOT", "team": "Acme"}

    def m_users_list(self, a):
        start = _uncur(a["cursor"]) if a.get("cursor") else 0
        if start < 0:
            return self._fail("invalid_cursor")
        size = min(int(a.get("limit") or PAGE), PAGE)
        page = self.state["users"][start:start + size]
        nxt = _cur(start + size) if start + size < len(self.state["users"]) else ""
        return 200, {"ok": True, "members": [self._public(u) for u in page],
                     "response_metadata": {"next_cursor": nxt}}

    def m_users_info(self, a):
        u = self._user(a.get("user", ""))
        return (200, {"ok": True, "user": self._public(u)}) if u else self._fail("user_not_found")

    def m_users_lookupByEmail(self, a):
        if self._missing("users:read.email"):
            return self._fail("missing_scope")
        email = (a.get("email") or "").lower()
        u = next((u for u in self.state["users"] if (u.get("profile") or {}).get("email", "").lower() == email), None)
        return (200, {"ok": True, "user": self._public(u)}) if u else self._fail("users_not_found")

    def m_usergroups_list(self, a):
        groups = [g for g in self.state["usergroups"]
                  if a.get("include_disabled") == "true" or not g.get("date_delete")]
        out = []
        for g in groups:
            item = {k: v for k, v in g.items() if k != "users"}
            item["user_count"] = len(g.get("users", []))
            if a.get("include_users") == "true":
                item["users"] = list(g.get("users", []))
            out.append(item)
        return 200, {"ok": True, "usergroups": out}

    def m_usergroups_users_list(self, a):
        g = self._group(a.get("usergroup", ""))
        return (200, {"ok": True, "users": list(g.get("users", []))}) if g else self._fail("no_such_subteam")

    def m_usergroups_users_update(self, a):
        g = self._group(a.get("usergroup", ""))
        if not g:
            return self._fail("no_such_subteam")
        if g.get("auto_type"):
            return self._fail("permission_denied")
        users = [u for u in str(a.get("users") or "").split(",") if u]
        if not users:
            return self._fail("invalid_users")
        for uid in users:
            u = self._user(uid)
            if not u or u.get("is_bot") or u.get("deleted"):
                return self._fail("invalid_users")
            if u.get("is_ultra_restricted") or u.get("is_restricted"):
                return self._fail("single_channel_guests_cannot_be_added")
        g["users"] = users
        g["date_update"] = int(time.time())
        return 200, {"ok": True, "usergroup": {k: v for k, v in g.items() if k != "users"}}

    # ------------------------------------------------------------ SCIM v2
    def scim_get(self, req):
        u = self._user(req.group("id"))
        if not u:
            return 404, {"schemas": ["urn:ietf:params:scim:api:messages:2.0:Error"], "status": "404"}
        return 200, {"id": u["id"], "userName": u.get("name"), "active": not u.get("deleted")}

    def scim_patch(self, req):
        if self._missing("admin"):
            return 403, {"schemas": ["urn:ietf:params:scim:api:messages:2.0:Error"], "status": "403"}
        u = self._user(req.group("id"))
        if not u:
            return 404, {"schemas": ["urn:ietf:params:scim:api:messages:2.0:Error"], "status": "404"}
        ops = (req.body or {}).get("Operations") or []
        for op in ops:
            if op.get("path") == "active":
                if not op.get("value") and u.get("is_primary_owner"):
                    return 403, {"schemas": ["urn:ietf:params:scim:api:messages:2.0:Error"], "status": "403"}
                u["deleted"] = not op.get("value")
                u["updated"] = int(time.time())
        return 200, {"id": u["id"], "userName": u.get("name"), "active": not u.get("deleted")}
