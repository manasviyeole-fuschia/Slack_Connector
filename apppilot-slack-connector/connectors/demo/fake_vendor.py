"""A small fake SaaS API so the whole framework runs offline.

It behaves like a typical identity API (Okta-style): Link-header paging,
lifecycle endpoints, group membership, an audit log, and an occasional 429 so
you can watch the retry logic work. Plugged in as an httpx transport, so the
connector exercises the real HttpClient, auth, paging and retry code.
"""
from __future__ import annotations

import copy
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode

import httpx

SEED: dict[str, Any] = {
    "users": [
        {"id": "u100", "login": "priya.shah@demo.example", "name": "Priya Shah", "status": "ACTIVE", "dept": "Finance"},
        {"id": "u101", "login": "tom.ng@demo.example", "name": "Tom Ng", "status": "ACTIVE", "dept": "Sales"},
        {"id": "u102", "login": "ana.ruiz@demo.example", "name": "Ana Ruiz", "status": "ACTIVE", "dept": "Engineering"},
        {"id": "u103", "login": "li.wei@demo.example", "name": "Li Wei", "status": "SUSPENDED", "dept": "Finance"},
        {"id": "u104", "login": "sam.cole@demo.example", "name": "Sam Cole", "status": "ACTIVE", "dept": "Support"},
        {"id": "u105", "login": "admin@demo.example", "name": "Tenant Admin", "status": "ACTIVE", "dept": "IT"},
        {"id": "u106", "login": "svc-backup@demo.example", "name": "Backup Service", "status": "ACTIVE", "dept": "IT"},
    ],
    "groups": [
        {"id": "g1", "name": "AppPilot-Managed"},
        {"id": "g2", "name": "Finance-Apps"},
        {"id": "g3", "name": "Super-Admins"},
        {"id": "g4", "name": "Engineering"},
    ],
    "members": {"g1": ["u100", "u101", "u103", "u104"], "g2": ["u100"], "g3": ["u105"], "g4": ["u102"]},
    "logs": [],
}
ID_RE = re.compile(r"^[a-z0-9]{1,20}$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class FakeVendor(httpx.BaseTransport):
    def __init__(self, state_file: str | Path | None = None, rate_limit_every: int = 0,
                 page_size: int = 3):
        self.state_file = Path(state_file) if state_file else None
        self.rate_limit_every = rate_limit_every
        self.page_size = page_size
        self.requests = 0
        self.state = self._load()

    # ------------------------------------------------------------ state
    def _load(self) -> dict[str, Any]:
        if self.state_file and self.state_file.exists():
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        state = copy.deepcopy(SEED)
        state["logs"] = [
            {"id": "e1", "time": "2026-11-30T08:01:00Z", "actor": "u103", "action": "sign_in",
             "result": "failure", "reason": "account_suspended"},
            {"id": "e2", "time": "2026-11-30T08:05:00Z", "actor": "u100", "action": "sign_in",
             "result": "failure", "reason": "invalid_credentials"},
            {"id": "e3", "time": "2026-11-30T08:06:00Z", "actor": "u100", "action": "sign_in",
             "result": "success", "reason": None},
        ]
        return state

    def _save(self) -> None:
        if self.state_file:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(json.dumps(self.state, indent=1), encoding="utf-8")

    def _log(self, action: str, target: str) -> None:
        self.state["logs"].append({"id": f"e{len(self.state['logs']) + 1}", "time": _now(),
                                   "actor": "apppilot", "action": action, "target": target,
                                   "result": "success", "reason": None})

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _json(status: int, body: Any = None, headers: dict[str, str] | None = None) -> httpx.Response:
        if body is None:
            return httpx.Response(status, headers=headers)
        return httpx.Response(status, json=body, headers=headers)

    def _page(self, request: httpx.Request, items: list[dict[str, Any]]) -> httpx.Response:
        q = parse_qs(request.url.query.decode())
        after = int(q.get("after", ["0"])[0])
        limit = min(int(q.get("limit", [str(self.page_size)])[0]), 200)
        chunk = items[after:after + limit]
        headers = {}
        if after + limit < len(items):
            rest = {k: v[0] for k, v in q.items() if k not in ("after",)}
            rest["after"] = str(after + limit)
            nxt = request.url.copy_with(query=urlencode(rest).encode())
            headers["Link"] = f'<{nxt}>; rel="next"'
        return self._json(200, chunk, headers)

    def _user(self, uid: str) -> dict[str, Any] | None:
        return next((u for u in self.state["users"] if u["id"] == uid), None)

    def _group(self, gid: str) -> dict[str, Any] | None:
        return next((g for g in self.state["groups"] if g["id"] == gid), None)

    # ------------------------------------------------------------ routing
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        if self.rate_limit_every and self.requests % self.rate_limit_every == 0:
            return self._json(429, {"error": "rate_limited"}, {"Retry-After": "0"})
        parts = [p for p in request.url.path.split("/") if p]
        if len(parts) < 2 or parts[0] != "api" or any(not ID_RE.match(p) for p in parts[2:3]):
            return self._json(404, {"error": "not_found"})
        m, res = request.method, parts[1]

        if res == "users":
            if len(parts) == 2 and m == "GET":
                q = parse_qs(request.url.query.decode()).get("q", [""])[0].lower()
                users = [u for u in self.state["users"]
                         if not q or u["login"].startswith(q) or q in u["name"].lower()]
                return self._page(request, users)
            user = self._user(parts[2]) if len(parts) >= 3 else None
            if not user:
                return self._json(404, {"error": "not_found"})
            if len(parts) == 3 and m == "GET":
                return self._json(200, user)
            if len(parts) == 5 and parts[3] == "lifecycle" and m == "POST":
                if parts[4] == "deactivate":
                    user["status"] = "DEPROVISIONED"
                elif parts[4] == "activate":
                    user["status"] = "ACTIVE"
                else:
                    return self._json(404, {"error": "not_found"})
                self._log(f"user_{parts[4]}d", user["id"])
                self._save()
                return self._json(200, user)
            if len(parts) == 4 and parts[3] == "groups" and m == "GET":
                gids = [g for g, us in self.state["members"].items() if user["id"] in us]
                return self._json(200, [self._group(g) for g in gids])

        if res == "groups":
            if len(parts) == 2 and m == "GET":
                return self._page(request, self.state["groups"])
            group = self._group(parts[2]) if len(parts) >= 3 else None
            if not group:
                return self._json(404, {"error": "not_found"})
            members = self.state["members"].setdefault(group["id"], [])
            if len(parts) == 3 and m == "GET":
                return self._json(200, group)
            if len(parts) == 4 and parts[3] == "users" and m == "GET":
                return self._page(request, [self._user(u) for u in members])
            if len(parts) == 5 and parts[3] == "users":
                uid = parts[4]
                if not self._user(uid):
                    return self._json(404, {"error": "not_found"})
                if m == "PUT":
                    if uid not in members:
                        members.append(uid)
                        self._log("group_member_added", f"{group['id']}/{uid}")
                        self._save()
                    return self._json(204)
                if m == "DELETE":
                    if uid in members:
                        members.remove(uid)
                        self._log("group_member_removed", f"{group['id']}/{uid}")
                        self._save()
                    return self._json(204)

        if res == "jobs":                      # async bulk membership job (like vendor bulk APIs)
            jobs = self.state.setdefault("jobs", {})
            if len(parts) == 5 and parts[2] == "groups" and parts[4] == "members" and m == "POST":
                if not self._group(parts[3]):
                    return self._json(404, {"error": "not_found"})
                job_id = f"j{len(jobs) + 1}"
                jobs[job_id] = {"group": parts[3], "users": json.loads(request.content)["user_ids"],
                                "status": "RUNNING", "polls": 0}
                self._save()
                return self._json(202, {"job_id": job_id})
            if len(parts) == 3 and m == "GET":
                job = jobs.get(parts[2])
                if not job:
                    return self._json(404, {"error": "not_found"})
                job["polls"] += 1
                if job["status"] == "RUNNING" and job["polls"] >= 2:
                    members = self.state["members"].setdefault(job["group"], [])
                    for uid in job["users"]:
                        if uid not in members:
                            members.append(uid)
                    job["status"] = "COMPLETED"
                self._save()
                return self._json(200, {"job_id": parts[2], "status": job["status"]})

        if res == "logs" and m == "GET":
            return self._page(request, list(reversed(self.state["logs"])))
        return self._json(404, {"error": "not_found"})
