"""connector.yaml: the single source of truth for what a connector can do.

The agent's tool list, the policy tiers, the permission check and the docs are
all generated from this file, so they can never disagree.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .errors import InputError, ManifestError
from .model import MODEL_TYPES

TIERS = ("read", "operator", "approval", "never")
TIER_RANK = {t: i for i, t in enumerate(TIERS)}
PHASES = ("pov", "poc", "enterprise")
INPUT_TYPES = ("string", "integer", "boolean", "enum")
NAME_RE = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)+$")          # verb_noun
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
# Escape hatches are banned: one generic tool would bypass every rule.
FORBIDDEN_NAMES = {"call_api", "raw_request", "execute", "run_query", "http_request", "invoke"}
# Verbs that can lock people out or destroy data never run below "approval".
HIGH_RISK_PREFIXES = ("delete_", "disable_", "remove_", "revoke_", "reset_", "wipe_",
                      "retire_", "rotate_", "suspend_", "deactivate_", "transfer_")
DEFAULT_MAX_STRING = 256


@dataclass
class InputSpec:
    name: str
    type: str
    required: bool = False
    description: str = ""
    pattern: str | None = None
    max_length: int = DEFAULT_MAX_STRING
    values: list[str] = field(default_factory=list)
    minimum: int | None = None
    maximum: int | None = None

    def validate(self, value: Any) -> Any:
        if self.type == "string":
            if not isinstance(value, str):
                raise InputError(f"{self.name}: expected text")
            value = value.strip()
            if not value:
                raise InputError(f"{self.name}: must not be empty")
            if len(value) > self.max_length:
                raise InputError(f"{self.name}: longer than {self.max_length} characters")
            if any(ord(c) < 32 for c in value):
                raise InputError(f"{self.name}: control characters are not allowed")
            if self.pattern and not re.fullmatch(self.pattern, value):
                raise InputError(f"{self.name}: does not match the allowed format")
            return value
        if self.type == "integer":
            if isinstance(value, bool):
                raise InputError(f"{self.name}: expected a whole number")
            try:
                value = int(value)
            except (TypeError, ValueError) as exc:
                raise InputError(f"{self.name}: expected a whole number") from exc
            if self.minimum is not None and value < self.minimum:
                raise InputError(f"{self.name}: below {self.minimum}")
            if self.maximum is not None and value > self.maximum:
                raise InputError(f"{self.name}: above {self.maximum}")
            return value
        if self.type == "boolean":
            if isinstance(value, bool):
                return value
            if isinstance(value, str) and value.lower() in ("true", "false"):
                return value.lower() == "true"
            raise InputError(f"{self.name}: expected true or false")
        if self.type == "enum":
            if value not in self.values:
                raise InputError(f"{self.name}: must be one of {', '.join(self.values)}")
            return value
        raise InputError(f"{self.name}: unknown type")  # pragma: no cover

    def json_schema(self) -> dict[str, Any]:
        if self.type == "enum":
            schema: dict[str, Any] = {"type": "string", "enum": list(self.values)}
        else:
            schema = {"type": self.type}
        if self.type == "string":
            schema["maxLength"] = self.max_length
            if self.pattern:
                schema["pattern"] = self.pattern
        if self.description:
            schema["description"] = self.description
        return schema


@dataclass
class CapabilitySpec:
    name: str
    description: str
    kind: str                      # read | write
    tier: str
    inputs: dict[str, InputSpec]
    permissions: list[str]
    returns: str | None = None
    reversible: bool = True
    version: int = 1
    deprecated: bool = False
    is_async: bool = False          # apply starts a vendor job; executor polls it
    timeout_s: int | None = None    # async job deadline

    def validate_inputs(self, raw: dict[str, Any]) -> dict[str, Any]:
        unknown = set(raw) - set(self.inputs)
        if unknown:
            raise InputError(f"unknown inputs: {', '.join(sorted(unknown))}")
        clean: dict[str, Any] = {}
        for name, spec in self.inputs.items():
            if name not in raw or raw[name] is None:
                if spec.required:
                    raise InputError(f"{name}: required")
                continue
            clean[name] = spec.validate(raw[name])
        return clean

    def tool_schema(self, prefix: str = "") -> dict[str, Any]:
        """Tool definition an agent (e.g. Claude tool use) can be given."""
        return {
            "name": f"{prefix}{self.name}",
            "description": f"{self.description.strip()} [risk tier: {self.tier}]",
            "input_schema": {
                "type": "object",
                "properties": {n: s.json_schema() for n, s in self.inputs.items()},
                "required": [n for n, s in self.inputs.items() if s.required],
                "additionalProperties": False,
            },
        }


@dataclass
class SourceSpec:
    """An event feed (the diagram's "sources"): changes the connector can report since a cursor."""
    name: str
    description: str
    returns: str
    permissions: list[str]


@dataclass
class Manifest:
    id: str
    name: str
    version: str
    family: str
    phase: str
    settings: dict[str, dict[str, Any]]
    scope: dict[str, dict[str, Any]]
    auth: list[str]
    capabilities: dict[str, CapabilitySpec]
    sources: dict[str, "SourceSpec"] = field(default_factory=dict)
    path: Path | None = None

    def capability(self, name: str) -> CapabilitySpec:
        try:
            return self.capabilities[name]
        except KeyError as exc:
            raise ManifestError(f"unknown capability: {name}") from exc

    def tools(self, prefix: str = "") -> list[dict[str, Any]]:
        return [c.tool_schema(prefix) for c in self.capabilities.values()
                if c.tier != "never" and not c.deprecated]


def _require(data: dict, key: str, where: str) -> Any:
    if key not in data or data[key] in (None, ""):
        raise ManifestError(f"{where}: missing '{key}'")
    return data[key]


def parse_manifest(data: dict[str, Any], path: Path | None = None) -> Manifest:
    if not isinstance(data, dict):
        raise ManifestError("manifest must be a mapping")
    cid = _require(data, "id", "manifest")
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,40}", cid):
        raise ManifestError("id must be lowercase letters, digits or _")
    version = str(_require(data, "version", "manifest"))
    if not SEMVER_RE.match(version):
        raise ManifestError("version must be semantic, e.g. 0.1.0")
    phase = _require(data, "phase", "manifest")
    if phase not in PHASES:
        raise ManifestError(f"phase must be one of {PHASES}")

    caps: dict[str, CapabilitySpec] = {}
    raw_caps = _require(data, "capabilities", "manifest")
    if not isinstance(raw_caps, dict) or not raw_caps:
        raise ManifestError("capabilities must be a non-empty mapping")
    for name, raw in raw_caps.items():
        where = f"capability {name}"
        if name in FORBIDDEN_NAMES:
            raise ManifestError(f"{where}: generic escape-hatch capabilities are not allowed")
        if not NAME_RE.match(name):
            raise ManifestError(f"{where}: name must be verb_noun in snake_case")
        desc = str(_require(raw, "description", where))
        if len(desc.strip()) < 40:
            raise ManifestError(f"{where}: description must say what it does and when to use it (40+ chars)")
        kind = _require(raw, "kind", where)
        if kind not in ("read", "write"):
            raise ManifestError(f"{where}: kind must be read or write")
        tier = _require(raw, "tier", where)
        if tier not in TIERS:
            raise ManifestError(f"{where}: tier must be one of {TIERS}")
        if kind == "read" and tier != "read":
            raise ManifestError(f"{where}: read capabilities use tier 'read'")
        if kind == "write" and tier == "read":
            raise ManifestError(f"{where}: write capabilities cannot use tier 'read'")
        if kind == "write" and name.startswith(HIGH_RISK_PREFIXES) and TIER_RANK[tier] < TIER_RANK["approval"]:
            raise ManifestError(f"{where}: high-risk action must be tier 'approval' or 'never'")
        perms = raw.get("permissions")
        if not perms or not isinstance(perms, list):
            raise ManifestError(f"{where}: list the exact vendor permissions it needs")
        returns = raw.get("returns")
        if returns and returns not in MODEL_TYPES and returns != "Plan":
            raise ManifestError(f"{where}: returns must be a canonical model type")
        inputs: dict[str, InputSpec] = {}
        for iname, ispec in (raw.get("inputs") or {}).items():
            itype = ispec.get("type", "string")
            if itype not in INPUT_TYPES:
                raise ManifestError(f"{where}.{iname}: type must be one of {INPUT_TYPES}")
            if itype == "enum" and not ispec.get("values"):
                raise ManifestError(f"{where}.{iname}: enum needs values")
            if ispec.get("pattern"):
                re.compile(ispec["pattern"])
            inputs[iname] = InputSpec(
                name=iname, type=itype, required=bool(ispec.get("required", False)),
                description=str(ispec.get("description", "")), pattern=ispec.get("pattern"),
                max_length=int(ispec.get("max_length", DEFAULT_MAX_STRING)),
                values=list(ispec.get("values", [])), minimum=ispec.get("minimum"),
                maximum=ispec.get("maximum"))
        caps[name] = CapabilitySpec(
            name=name, description=desc, kind=kind, tier=tier, inputs=inputs,
            permissions=[str(p) for p in perms], returns=returns,
            reversible=bool(raw.get("reversible", kind == "write")),
            version=int(raw.get("version", 1)), deprecated=bool(raw.get("deprecated", False)),
            is_async=bool(raw.get("async", False)), timeout_s=raw.get("timeout_s"))
        if caps[name].is_async and kind != "write":
            raise ManifestError(f"{where}: only write capabilities can be async")

    sources: dict[str, SourceSpec] = {}
    for sname, raw in (data.get("sources") or {}).items():
        where = f"source {sname}"
        if not re.fullmatch(r"[a-z][a-z0-9_]{2,40}", sname):
            raise ManifestError(f"{where}: name must be snake_case")
        desc = str(_require(raw, "description", where))
        perms = raw.get("permissions")
        if not perms or not isinstance(perms, list):
            raise ManifestError(f"{where}: list the exact vendor permissions it needs")
        returns = raw.get("returns", "Event")
        if returns not in MODEL_TYPES:
            raise ManifestError(f"{where}: returns must be a canonical model type")
        sources[sname] = SourceSpec(sname, desc, returns, [str(p) for p in perms])

    return Manifest(
        id=cid, name=str(_require(data, "name", "manifest")), version=version,
        family=str(data.get("family", "generic")), phase=phase,
        settings=data.get("settings") or {}, scope=data.get("scope") or {},
        auth=list(data.get("auth") or []), capabilities=caps, sources=sources, path=path)


def load_manifest(path: str | Path) -> Manifest:
    path = Path(path)
    if path.is_dir():
        path = path / "connector.yaml"
    with path.open(encoding="utf-8") as fh:
        return parse_manifest(yaml.safe_load(fh), path)
