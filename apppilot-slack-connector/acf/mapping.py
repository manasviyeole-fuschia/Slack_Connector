"""mappings.yaml: declarative vendor -> canonical mapping (the diagram's "Mappings" +
"Result Mapper Helper"), kept out of connector code so reviewers and golden-file tests
can see exactly how each field is produced.

    Account:
      id:           {from: objectGUID, transform: guid, required: true}
      username:     {from: sAMAccountName, transform: lower}
      email:        {from: [mail, userPrincipalName], transform: lower}   # first non-empty
      display_name: {from: [givenName, sn], join: " "}                    # all non-empty, joined
      status:       {from: userAccountControl, transform: ad_status}      # connector transform
      last_login:   {from: lastLogonTimestamp, transform: filetime}

Nested vendor fields use dotted paths: {from: fields.status.name}.
Rules: a missing source value becomes None (never invented); a `required` field that is
missing raises KeyError, so map_each() skips and counts that record; transforms are
built-in or a connector method named transform_<name>(value, record).
"""
from __future__ import annotations

import uuid
from dataclasses import fields as dc_fields
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import yaml

from .errors import ManifestError
from .model import MODEL_TYPES, utc

FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)
FILETIME_NEVER = {0, 9223372036854775807}


def _first(value: Any) -> Any:
    if isinstance(value, (list, tuple)):
        return value[0] if value else None
    return value


def _filetime(value: Any, record=None) -> str | None:
    """Windows FILETIME (100-ns ticks since 1601) -> ISO UTC; 0 and 'never' -> None."""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return utc(value)
    ticks = int(value)
    if ticks in FILETIME_NEVER or ticks < 0:
        return None
    return utc(FILETIME_EPOCH + timedelta(microseconds=ticks // 10))


def _generalized_time(value: Any, record=None) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return utc(value)
    text = str(value).split(".")[0].rstrip("Z")
    return utc(datetime.strptime(text[:14], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc))


def _guid(value: Any, record=None) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, (bytes, bytearray)):
        return str(uuid.UUID(bytes_le=bytes(value)))
    return str(value).strip("{}").lower()


def _rdn(value: Any, record=None) -> str | None:
    """'CN=Priya Shah,OU=Staff,DC=corp' -> 'Priya Shah'."""
    if not value:
        return None
    first = str(value).split(",", 1)[0]
    return first.split("=", 1)[1] if "=" in first else first


BUILTIN: dict[str, Callable[[Any, Any], Any]] = {
    "lower": lambda v, r: str(v).strip().lower() if v not in (None, "") else None,
    "upper": lambda v, r: str(v).strip().upper() if v not in (None, "") else None,
    "strip": lambda v, r: str(v).strip() if v not in (None, "") else None,
    "str": lambda v, r: str(v) if v is not None else None,
    "int": lambda v, r: int(v) if v not in (None, "") else None,
    "bool": lambda v, r: (str(v).lower() in ("true", "1", "yes")) if v not in (None, "") else None,
    "utc": lambda v, r: utc(v) if v not in (None, "") else None,
    "filetime": _filetime,
    "generalized_time": _generalized_time,
    "guid": _guid,
    "rdn": _rdn,
}


def _get(record: dict[str, Any], path: str) -> Any:
    """'fields.status.name' digs into nested objects (Jira, ServiceNow, Graph). A key that
    itself contains dots is found first, so '@odata.type' still works."""
    if path in record or "." not in path:
        return record.get(path)
    value: Any = record
    for part in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


class FieldRule:
    def __init__(self, model: str, name: str, spec: dict[str, Any], resolve):
        self.name = name
        src = spec.get("from")
        if not src:
            raise ManifestError(f"mappings.{model}.{name}: needs 'from'")
        self.sources = [src] if isinstance(src, str) else list(src)
        self.join = spec.get("join")
        self.many = bool(spec.get("many", False))
        self.required = bool(spec.get("required", False))
        names = spec.get("transform") or []
        self.transforms = [resolve(t, f"mappings.{model}.{name}")
                           for t in ([names] if isinstance(names, str) else names)]

    def apply(self, record: dict[str, Any]) -> Any:
        values = []
        for src in self.sources:
            v = _get(record, src)
            if v in (None, "", []):
                continue
            values.append(v if self.many else _first(v))
            if self.join is None:
                break
        if not values:
            if self.required:
                raise KeyError(self.name)
            return None
        value = self.join.join(str(v) for v in values) if self.join is not None else values[0]
        for fn in self.transforms:
            value = fn(value, record)
        if value is None and self.required:
            raise KeyError(self.name)
        return value


class Mapper:
    def __init__(self, rules: dict[str, dict[str, FieldRule]], connector):
        self.rules, self.connector = rules, connector

    @classmethod
    def load(cls, path: Path, connector) -> "Mapper":
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}

        def resolve(name: str, where: str):
            if name in BUILTIN:
                return BUILTIN[name]
            if name == "cid":            # a vendor id that points at another object -> canonical id
                return lambda v, r: connector.cid(v) if v not in (None, "") else None
            fn = getattr(connector, f"transform_{name}", None)
            if not callable(fn):
                raise ManifestError(f"{where}: unknown transform '{name}'")
            return fn

        rules: dict[str, dict[str, FieldRule]] = {}
        for model, field_specs in data.items():
            if model not in MODEL_TYPES:
                raise ManifestError(f"mappings: '{model}' is not a canonical model type")
            allowed = {f.name for f in dc_fields(MODEL_TYPES[model])} - {"native"}
            if "id" not in field_specs:
                raise ManifestError(f"mappings.{model}: must map 'id'")
            for fname in field_specs:
                if fname not in allowed:
                    raise ManifestError(f"mappings.{model}.{fname}: not a field of {model}")
            rules[model] = {f: FieldRule(model, f, s, resolve) for f, s in field_specs.items()}
        return cls(rules, connector)

    def map(self, model: str, record: dict[str, Any]):
        values = {name: rule.apply(record) for name, rule in self.rules[model].items()}
        values["id"] = self.connector.cid(values["id"])
        return MODEL_TYPES[model](native=record, **values)

    def to_dicts(self, model: str, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [self.map(model, r).to_dict() for r in records]
