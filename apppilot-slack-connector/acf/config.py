"""targets.yaml -> a ready-to-use Session (connector + executor + audit + approvals + jobs
+ sources), with secrets from the credential broker and, when enforced, only connectors
that are in the registry lock.

The same connector code runs on a laptop, in the lab or in the customer's estate: only
targets.yaml, the credentials provider and the secrets change.
"""
from __future__ import annotations

import os
import secrets as pysecrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import yaml

from .connector import Connector, load_connector
from .credentials import CredentialBroker, build_provider, secret_names
from .errors import ManifestError
from .registry import Registry
from .runtime import ApprovalService, AuditLog, Executor, Policy, PolicyEngine
from .runtime.jobs import JobStore
from .runtime.secrets import SecretProvider
from .runtime.sources import SourceRunner
from .transport.auth import build_auth


@dataclass
class Session:
    name: str
    connector: Connector
    executor: Executor
    audit: AuditLog
    approvals: ApprovalService
    policy: Policy
    jobs: JobStore
    sources: SourceRunner
    broker: SecretProvider


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _approval_key(state_dir: Path, secrets: SecretProvider, name: str | None) -> str:
    if name:
        return secrets.get(name)
    key_file = state_dir / "approval.key"     # local POC only; enterprise sets approval_key_secret
    if not key_file.exists():
        key_file.write_text(pysecrets.token_hex(32), encoding="utf-8")
        os.chmod(key_file, 0o600)
    return key_file.read_text(encoding="utf-8").strip()


def load_config(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if "targets" not in data or not isinstance(data["targets"], dict):
        raise ManifestError(f"{path}: needs a 'targets' mapping")
    data["_root"] = path.parent.resolve()
    return data


def open_target(config_path: str | Path, name: str, *, secrets: SecretProvider | None = None,
                transport: httpx.BaseTransport | None = None,
                state_dir: str | Path | None = None) -> Session:
    cfg = load_config(config_path)
    root: Path = cfg["_root"]
    if name not in cfg["targets"]:
        raise ManifestError(f"unknown target '{name}'. Known: {', '.join(cfg['targets'])}")
    target = cfg["targets"][name]
    folder = root / target["connector"]
    if cfg.get("enforce_registry") or target.get("enforce_registry"):
        Registry(root).verify(folder)
        if (target.get("settings") or {}).get("simulated") and (folder / "sim.py").is_file():
            raise ManifestError(f"target '{name}': simulators are for POC only, not registry-enforced targets")

    state = Path(state_dir or root / cfg.get("state_dir", ".acf")) / name
    state.mkdir(parents=True, exist_ok=True)
    audit = AuditLog(state / "audit.jsonl")
    auth_spec = target.get("auth") or {"type": "none"}
    approval_secret = cfg.get("approval_key_secret")
    provider = secrets or build_provider(cfg.get("credentials"), root)
    broker = CredentialBroker(provider, target.get("tenant", name).lower(),
                              secret_names(auth_spec, [approval_secret] if approval_secret else []),
                              audit=audit)

    policy = Policy.from_dict(_merge(cfg.get("policy") or {}, target.get("policy") or {}))
    auth = build_auth(auth_spec, broker)
    connector = load_connector(folder, dict(target.get("settings") or {}), dict(target.get("scope") or {}),
                               auth, instance=target.get("instance", name), transport=transport)
    for cap in policy.tier_overrides:          # fail fast on a looser override
        policy.effective_tier(connector.manifest.capability(cap))
    approvals = ApprovalService(state / "approvals.json", _approval_key(state, broker, approval_secret),
                                policy.approval_ttl_minutes, policy.two_person)
    jobs = JobStore(state / "jobs.sqlite")
    executor = Executor(connector, PolicyEngine(policy, audit), audit, approvals, jobs)
    return Session(name, connector, executor, audit, approvals, policy, jobs,
                   SourceRunner(connector, audit, state), broker)
