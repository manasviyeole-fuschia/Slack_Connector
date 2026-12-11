"""Canonical model: the one shape every connector returns.

Core objects (every connector that manages access): Account, Group, Membership,
Entitlement, Application, Event.
Domain packs (only connectors in that domain): Device, WorkItem, ContentItem,
Vault, PrivilegedAccount.
Change objects (written by the runtime): Ref, Plan.

Rules:
- ids are "<connector>:<instance>:<native id>" so two tenants never collide.
- anything the model does not cover stays in `native` (never lost, never trusted).
- unknown or unsupported values are None, never invented.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

MODEL_VERSION = "1.0"

ACCOUNT_STATUSES = {"pending", "active", "locked", "suspended", "disabled", "deleted"}


def make_id(connector: str, instance: str, native_id: str) -> str:
    return f"{connector}:{instance}:{native_id}"


def native_id(canonical_id: str) -> str:
    return canonical_id.split(":", 2)[2]


def utc(value: str | datetime | None) -> str | None:
    """Normalise timestamps to ISO-8601 UTC."""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def lower(value: str | None) -> str | None:
    return value.strip().lower() if isinstance(value, str) and value.strip() else None


@dataclass
class Base:
    id: str
    native: dict[str, Any] = field(default_factory=dict, repr=False)

    def to_dict(self, include_native: bool = False) -> dict[str, Any]:
        data = asdict(self)
        if not include_native:
            data.pop("native", None)
        data["type"] = type(self).__name__
        return data


# ---------------------------------------------------------------- core
@dataclass
class Account(Base):
    """A person or service identity inside one system."""
    username: str | None = None
    email: str | None = None
    display_name: str | None = None
    status: str | None = None          # one of ACCOUNT_STATUSES
    kind: str = "human"                # human | service | guest
    department: str | None = None
    last_login: str | None = None


@dataclass
class Group(Base):
    name: str | None = None
    description: str | None = None
    kind: str | None = None            # security | distribution | role | team
    membership_source: str = "direct"  # direct | rule | synced  (only direct is writable)


@dataclass
class Membership(Base):
    account_id: str = ""
    group_id: str = ""
    source: str = "direct"


@dataclass
class Entitlement(Base):
    """A permission an account holds: an app role, a license, a project role."""
    account_id: str = ""
    resource: str = ""
    role: str | None = None


@dataclass
class Application(Base):
    name: str | None = None
    sign_on: str | None = None         # saml | oidc | password | none


@dataclass
class Event(Base):
    """A sign-in, change or error from any system's logs."""
    time: str | None = None
    actor: str | None = None
    action: str = ""                   # e.g. sign_in, account_disabled, group_member_added
    target: str | None = None
    result: str = "success"            # success | failure
    reason: str | None = None          # canonical reason, e.g. invalid_credentials


# ---------------------------------------------------------------- domain packs
@dataclass
class Device(Base):
    name: str | None = None
    os: str | None = None
    os_version: str | None = None
    owner_id: str | None = None
    compliant: bool | None = None
    last_seen: str | None = None


@dataclass
class WorkItem(Base):
    key: str | None = None
    title: str | None = None
    status: str | None = None
    assignee_id: str | None = None
    project: str | None = None


@dataclass
class ContentItem(Base):
    """A file, page, message or site."""
    name: str | None = None
    kind: str | None = None            # file | page | message | site | channel
    container: str | None = None
    owner_id: str | None = None
    shared_externally: bool | None = None


@dataclass
class Vault(Base):
    name: str | None = None


@dataclass
class PrivilegedAccount(Base):
    vault_id: str | None = None
    username: str | None = None
    address: str | None = None
    platform: str | None = None


# ---------------------------------------------------------------- change objects
@dataclass
class Ref:
    """A pointer to an object a plan touches. Policy checks every Ref."""
    type: str          # Account | Group | WorkItem | Device | ...
    id: str            # canonical id
    name: str | None = None


@dataclass
class Plan:
    capability: str
    inputs: dict[str, Any]
    targets: list[Ref]
    summary: str
    before: dict[str, Any] = field(default_factory=dict)
    after: dict[str, Any] = field(default_factory=dict)
    noop: bool = False                 # already in the desired state
    data: dict[str, Any] = field(default_factory=dict)   # adapter-private (ids, urls)

    @property
    def hash(self) -> str:
        body = json.dumps(
            {"capability": self.capability, "inputs": self.inputs,
             "targets": [asdict(t) for t in self.targets],
             "before": self.before, "after": self.after},
            sort_keys=True, default=str,
        )
        return hashlib.sha256(body.encode()).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {"capability": self.capability, "summary": self.summary, "inputs": self.inputs,
                "targets": [asdict(t) for t in self.targets], "before": self.before,
                "after": self.after, "noop": self.noop, "hash": self.hash}


MODEL_TYPES = {cls.__name__: cls for cls in
               (Account, Group, Membership, Entitlement, Application, Event,
                Device, WorkItem, ContentItem, Vault, PrivilegedAccount)}
