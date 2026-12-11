"""Connector base class and loader.

A connector is a folder:
    connector.yaml   what it can do (capabilities, tiers, permissions, inputs)
    connector.py     a subclass of Connector with one method per step
    fixtures/        recorded vendor responses for tests
    tests/           connector-specific tests

Method naming convention (checked by the conformance suite):
    read capability  list_accounts      ->  def list_accounts(self, **inputs) -> iterable of model objects
    write capability add_to_group       ->  def plan_add_to_group(self, **inputs) -> Plan
                                            def apply_add_to_group(self, plan) -> dict
                                            def verify_add_to_group(self, plan, result) -> bool
                                            def rollback_add_to_group(self, plan, result)   (if reversible)
                                            def precheck_add_to_group(self, plan) -> list[str] (optional)
    every connector with writes             def in_scope(self, ref) -> bool
    every connector                         def check_connection(self) -> dict
    async write (async: true)               apply_<cap> returns {"job": handle};
                                            def poll_<cap>(self, plan, handle) -> {"state": running|succeeded|failed}
    event source <name>                     def source_<name>(self, cursor) -> (events, next_cursor)
Optional:
    mappings.yaml                           declarative vendor -> canonical field mapping (self.mapper)
    def classify_error(self, exc)           per-vendor error override -> canonical ACFError codes
"""
from __future__ import annotations

import importlib.util
import inspect
import sys
from pathlib import Path
from typing import Any, Callable

import httpx

from .errors import ACFError, ManifestError
from .manifest import Manifest, load_manifest
from .mapping import Mapper
from .model import Ref, make_id
from .transport.auth import AuthStrategy
from .transport.http import HttpClient


class Connector:
    manifest: Manifest

    def __init__(self, manifest: Manifest, settings: dict[str, Any], scope: dict[str, Any],
                 http: HttpClient | None, instance: str = "default"):
        self.manifest = manifest
        self.settings = settings
        self.scope = scope or {}
        self.http = http
        self.instance = instance
        self.skipped: list[str] = []   # malformed vendor records skipped during the current call
        mapping_file = manifest.path.parent / "mappings.yaml" if manifest.path else None
        self.mapper = Mapper.load(mapping_file, self) if mapping_file and mapping_file.exists() else None
        missing = [k for k, v in manifest.settings.items() if v.get("required") and k not in settings]
        if missing:
            raise ManifestError(f"{manifest.id}: missing settings {', '.join(missing)}")

    # ---------------------------------------------------------------- helpers
    def cid(self, native: str) -> str:
        """Canonical id for a vendor object."""
        return make_id(self.manifest.id, self.instance, str(native))

    def map_each(self, items, fn, kind: str = "record"):
        """Map vendor records one by one. A malformed record (missing id, wrong type) is
        skipped and counted instead of stopping the whole listing. Only the record's
        position and the error type are kept - never its contents (may hold PII)."""
        for n, item in enumerate(items):
            try:
                yield fn(item)
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                self.skipped.append(f"{kind} #{n + 1}: {type(exc).__name__}")

    def classify_error(self, exc: BaseException) -> ACFError:
        """Per-vendor error override. Default: framework errors pass through; anything
        else becomes 'internal' with only the exception type (never its text, which may
        carry vendor data). Connectors override this to map vendor codes."""
        if isinstance(exc, ACFError):
            return exc
        return ACFError(f"unexpected {type(exc).__name__}", "internal")

    def source_handler(self, name: str):
        fn = getattr(self, f"source_{name}", None)
        if not callable(fn):
            raise ManifestError(f"{self.manifest.id}: no method source_{name}")
        return fn

    @classmethod
    def build_client(cls, settings, auth, transport=None):
        """Builds whatever this connector talks through (HTTP by default, LDAP for the
        LDAP family). Stored as self.http for HTTP connectors. With
        `settings.simulated` the connector folder's sim.py replaces the network."""
        if transport is None and settings.get("simulated"):
            from .sim import load_simulator, sim_class_file
            folder = sim_class_file(cls)
            if (folder / "sim.py").is_file():          # the demo connector carries its own fake
                transport = load_simulator(folder, settings)
        return cls.build_http(settings, auth, transport)

    @classmethod
    def build_http(cls, settings: dict[str, Any], auth: AuthStrategy,
                   transport: httpx.BaseTransport | None = None) -> HttpClient | None:
        """Families override this (e.g. Microsoft Graph fixes the base URL)."""
        if "base_url" not in settings:
            return None
        return HttpClient(settings["base_url"], auth, transport=transport,
                          extra_hosts=tuple(settings.get("extra_hosts", ())))

    # ---------------------------------------------------------------- contract
    def check_connection(self) -> dict[str, Any]:
        raise NotImplementedError

    def in_scope(self, ref: Ref) -> bool:
        """Deny by default. Connectors with write capabilities must override."""
        return False

    def read_handler(self, name: str) -> Callable[..., Any]:
        fn = getattr(self, name, None)
        if not callable(fn):
            raise ManifestError(f"{self.manifest.id}: no method for read capability '{name}'")
        return fn

    def write_handlers(self, name: str) -> dict[str, Callable[..., Any] | None]:
        handlers = {step: getattr(self, f"{step}_{name}", None)
                    for step in ("plan", "precheck", "apply", "verify", "rollback")}
        for step in ("plan", "apply", "verify"):
            if not callable(handlers[step]):
                raise ManifestError(f"{self.manifest.id}: '{name}' needs a {step}_{name} method")
        return handlers


def _import_connector_class(folder: Path) -> type[Connector]:
    source = folder / "connector.py"
    if not source.is_file():
        raise ManifestError(f"{folder}: connector.py not found")
    mod_name = f"acf_connector_{folder.name}"
    spec = importlib.util.spec_from_file_location(mod_name, source)
    if spec is None or spec.loader is None:  # pragma: no cover
        raise ManifestError(f"cannot import {source}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    classes = [obj for obj in vars(module).values()
               if inspect.isclass(obj) and issubclass(obj, Connector)
               and obj.__module__ == mod_name]
    if len(classes) != 1:
        raise ManifestError(f"{source}: define exactly one Connector subclass")
    return classes[0]


def load_connector(folder: str | Path, settings: dict[str, Any], scope: dict[str, Any],
                   auth: AuthStrategy, instance: str = "default",
                   transport: httpx.BaseTransport | None = None) -> Connector:
    folder = Path(folder)
    manifest = load_manifest(folder)
    cls = _import_connector_class(folder)
    client = cls.build_client(settings, auth, transport)
    return cls(manifest, settings, scope, client, instance)
