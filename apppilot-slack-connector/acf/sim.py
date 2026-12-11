"""Simulators: run a connector's POC on a laptop with no vendor account.

A simulator is a small, stateful fake of the vendor API, plugged in as an httpx
transport. The connector's real code path runs unchanged - HttpClient, auth headers,
paging, retries, error mapping - only the network is replaced. That is what makes a
POC demo honest: the same connector.py later talks to the real sandbox.

Each connector folder may hold:
    sim.py           one SimTransport subclass with ROUTES
    seed/lab.json    starting data (small, includes deliberately messy records)

Turn it on per target with `settings: {simulated: true, state_file: ...}`. Writes are
kept in the state file so a demo survives restarts; delete the file to reset.

Simulators are for POC and tests only. open_target refuses `simulated` on any target
that enforces the registry (i.e. enterprise targets).
"""
from __future__ import annotations

import copy
import importlib.util
import inspect
import json
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx

from .errors import ManifestError

Reply = tuple[int, Any] | tuple[int, Any, dict[str, str]]


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def new_id(prefix: str = "") -> str:
    return prefix + uuid.uuid4().hex[:16]


class SimRequest:
    """What a route handler sees: method, path, match groups, query, JSON body, headers."""

    def __init__(self, request: httpx.Request, match: re.Match[str]):
        self.method = request.method
        self.path = request.url.path
        self.match = match
        self.headers = request.headers
        self.query = {k: v[-1] for k, v in parse_qs(request.url.query.decode(), keep_blank_values=True).items()}
        raw = request.content or b""
        self.body: Any = None
        if raw:
            try:
                self.body = json.loads(raw)
            except ValueError:
                self.body = {k: v[-1] for k, v in parse_qs(raw.decode()).items()}

    def group(self, name: str) -> str:
        return self.match.group(name)

    def int_q(self, name: str, default: int) -> int:
        try:
            return int(self.query.get(name, default))
        except ValueError:
            return default


class SimTransport(httpx.BaseTransport):
    """Base class. Subclasses set ROUTES = [(METHOD, regex, handler_method_name), ...].

    Built-in behaviour every simulator gets:
      * auth check - a request without an Authorization header gets 401 when
        `require_auth` is true (tests turn it on to prove the connector sends one);
      * throttling - every Nth request returns 429 with Retry-After: 0, so the
        retry logic runs in every demo;
      * persistence - state is saved to `state_file` after each non-GET call;
      * unknown routes return 404, like a real API.
    """

    ROUTES: list[tuple[str, str, str]] = []
    PUBLIC: tuple[str, ...] = ()          # path regexes that need no Authorization (token endpoints)

    def __init__(self, seed: dict[str, Any], state_file: str | Path | None = None,
                 throttle_every: int = 0, require_auth: bool = False,
                 options: dict[str, Any] | None = None):
        self.options = dict(options or {})        # simulator-specific knobs, e.g. synthetic_users
        self.state_file = Path(state_file) if state_file else None
        self.throttle_every = throttle_every
        self.require_auth = require_auth
        self.requests = 0
        self.log: list[tuple[str, str]] = []          # (method, path) - for tests
        self._routes = [(m, re.compile(p + r"\Z"), getattr(self, h)) for m, p, h in self.ROUTES]
        if self.state_file and self.state_file.exists():
            self.state = json.loads(self.state_file.read_text(encoding="utf-8"))
        else:
            self.state = copy.deepcopy(seed)
            self.on_seed()

    def on_seed(self) -> None:
        """Called once on a fresh lab (no state file yet). Override to add synthetic data."""

    # ---------------------------------------------------------------- transport
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        self.log.append((request.method, request.url.path))
        if self.throttle_every and self.requests % self.throttle_every == 0:
            return self._reply(request, 429, {"error": "rate limited"}, {"Retry-After": "0"})
        public = any(re.fullmatch(p, request.url.path) for p in self.PUBLIC)
        if self.require_auth and not public and "authorization" not in request.headers:
            return self._reply(request, 401, {"error": "unauthenticated"})
        for method, pattern, handler in self._routes:
            if method != request.method:
                continue
            match = pattern.match(request.url.path)
            if match:
                out = handler(SimRequest(request, match))
                status, body = out[0], out[1]
                headers = out[2] if len(out) > 2 else {}
                if request.method != "GET" and status < 400:
                    self.save()
                return self._reply(request, status, body, headers)
        return self._reply(request, 404, {"error": f"no route for {request.method} {request.url.path}"})

    @staticmethod
    def _reply(request: httpx.Request, status: int, body: Any,
               headers: dict[str, str] | None = None) -> httpx.Response:
        if body is None or status == 204:
            return httpx.Response(status, headers=headers or {}, request=request)
        return httpx.Response(status, json=body, headers=headers or {}, request=request)

    def save(self) -> None:
        if self.state_file:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(json.dumps(self.state, indent=1, ensure_ascii=False), encoding="utf-8")

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def window(items: list[Any], start: int, limit: int, cap: int = 1000) -> list[Any]:
        limit = max(1, min(limit, cap))
        return items[max(0, start):max(0, start) + limit]


def load_simulator(folder: str | Path, settings: dict[str, Any]) -> SimTransport:
    """Import <folder>/sim.py and build its SimTransport with the folder's seed data."""
    folder = Path(folder)
    source = folder / "sim.py"
    if not source.is_file():
        raise ManifestError(f"{folder.name}: 'simulated: true' but there is no sim.py")
    mod_name = f"acf_sim_{folder.name}"
    spec = importlib.util.spec_from_file_location(mod_name, source)
    if spec is None or spec.loader is None:  # pragma: no cover
        raise ManifestError(f"cannot import {source}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    classes = [c for c in vars(module).values() if inspect.isclass(c) and issubclass(c, SimTransport)
               and c is not SimTransport and c.__module__ == mod_name]
    if len(classes) != 1:
        raise ManifestError(f"{source}: define exactly one SimTransport subclass")
    seed_path = Path(settings.get("seed_file") or folder / "seed" / "lab.json")
    seed = json.loads(seed_path.read_text(encoding="utf-8")) if seed_path.is_file() else {}
    return classes[0](seed, state_file=settings.get("state_file"),
                      throttle_every=int(settings.get("throttle_every", 0)),
                      require_auth=bool(settings.get("require_auth", False)),
                      options=settings.get("sim") or {})


def sim_class_file(cls: type) -> Path:
    return Path(inspect.getfile(cls)).resolve().parent


__all__ = ["SimTransport", "SimRequest", "load_simulator", "now_iso", "new_id", "sim_class_file"]
