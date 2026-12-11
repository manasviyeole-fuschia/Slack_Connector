"""Replay transport: serve recorded vendor responses to the real HttpClient.

Fixture file (JSON list), matched top to bottom:
  {"method": "GET", "path": "/rest/api/3/user", "query": {"accountId": "abc"},
   "status": 200, "body": {...}, "headers": {...}, "times": 1}
- "query" is optional and matches as a subset.
- "times": how often an entry may be used (default unlimited). Use it to model
  state changing after a write: first entry (times 1) = before, next = after.
Unmatched requests fail the test loudly, so a connector can't call something
nobody recorded.

Record fixtures from a SANDBOX only, and scrub names/emails before committing.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl

import httpx


class UnexpectedRequest(AssertionError):
    pass


class ReplayTransport(httpx.BaseTransport):
    def __init__(self, entries: list[dict[str, Any]]):
        self.entries = [dict(e) for e in entries]
        self.log: list[tuple[str, str, dict[str, str], Any]] = []

    @classmethod
    def from_file(cls, path: str | Path) -> "ReplayTransport":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        query = dict(parse_qsl(request.url.query.decode()))
        body: Any = None
        if request.content:
            try:
                body = json.loads(request.content)
            except ValueError:
                body = dict(parse_qsl(request.content.decode()))   # form-encoded (token calls)
        self.log.append((request.method, request.url.path, query, body))
        for entry in self.entries:
            if entry.get("method", "GET") != request.method or entry["path"] != request.url.path:
                continue
            if any(str(query.get(k)) != str(v) for k, v in (entry.get("query") or {}).items()):
                continue
            if entry.get("times") is not None:
                if entry["times"] <= 0:
                    continue
                entry["times"] -= 1
            status = entry.get("status", 200)
            if "body" in entry and entry["body"] is not None:
                return httpx.Response(status, json=entry["body"], headers=entry.get("headers"))
            return httpx.Response(status, headers=entry.get("headers"))
        raise UnexpectedRequest(f"no fixture for {request.method} {request.url.path} {query}")

    def calls(self, method: str, path: str) -> list[tuple[str, str, dict[str, str], Any]]:
        return [c for c in self.log if c[0] == method and c[1] == path]
