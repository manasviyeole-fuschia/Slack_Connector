"""Credential broker (the diagram's "Credential Broker").

Connectors never read secrets. The broker hands each target only the secrets its own
config names, per tenant, from a provider:
  env    POC / laptop: environment variables or a git-ignored .env
  vault  enterprise: HashiCorp Vault KV v2 at <mount>/data/<prefix>/<tenant>/<NAME>
         (Azure Key Vault / AWS Secrets Manager plug in with the same get(name) method)
Every access is audited by NAME only, values are cached briefly (TTL) and never logged.
"""
from __future__ import annotations

import os
import re
import time
from typing import Any

from .errors import ACFError
from .runtime.secrets import EnvSecrets, SecretProvider
from .transport.http import HttpClient, seg

NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,80}$")
TENANT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")


class VaultKVProvider(SecretProvider):
    """HashiCorp Vault KV v2. POC: token from an environment variable. Enterprise: issue
    that token via AppRole or Kubernetes auth and keep its policy read-only on the prefix."""

    def __init__(self, address: str, mount: str, path_prefix: str, token: str, transport=None):
        if not token:
            raise ACFError("vault token is not set", "unauthenticated")
        self.mount, self.prefix = mount.strip("/"), path_prefix.strip("/")
        self._http = HttpClient(address, transport=transport, default_headers={"X-Vault-Token": token})

    def get_for(self, tenant: str, name: str) -> str:
        prefix = "/".join(seg(p) for p in self.prefix.split("/"))
        path = f"/v1/{seg(self.mount)}/data/{prefix}/{seg(tenant)}/{seg(name)}"
        data = self._http.get_json(path) or {}
        value = ((data.get("data") or {}).get("data") or {}).get("value")
        if not value:
            raise ACFError(f"secret {name} has no 'value' in the vault", "not_found")
        return value

    def get(self, name: str) -> str:  # pragma: no cover - broker always passes the tenant
        raise ACFError("use get_for(tenant, name)", "internal")


class CredentialBroker(SecretProvider):
    def __init__(self, provider: SecretProvider, tenant: str, allowed: set[str],
                 audit=None, ttl_s: int = 300):
        if not TENANT_RE.match(tenant):
            raise ACFError("tenant names must be lowercase letters, digits, - or _", "invalid_input")
        self.provider, self.tenant, self.allowed = provider, tenant, set(allowed)
        self.audit, self.ttl = audit, ttl_s
        self._cache: dict[str, tuple[str, float]] = {}

    def get(self, name: str) -> str:
        if not NAME_RE.match(name):
            raise ACFError("secret names must be UPPER_SNAKE_CASE", "invalid_input")
        if name not in self.allowed:
            raise ACFError(f"target '{self.tenant}' is not allowed secret {name}", "permission_denied")
        cached = self._cache.get(name)
        if cached and cached[1] > time.time():
            return cached[0]
        if isinstance(self.provider, VaultKVProvider):
            value = self.provider.get_for(self.tenant, name)
        else:
            value = self.provider.get(name)
        self._cache[name] = (value, time.time() + self.ttl)
        if self.audit is not None:
            self.audit.write("secret_issued", tenant=self.tenant, credential=name,
                             provider=type(self.provider).__name__)
        return value


def secret_names(auth_spec: dict[str, Any], extra: list[str] | None = None) -> set[str]:
    """The only secrets a target may receive: those its own config names."""
    names = {v for k, v in auth_spec.items() if k.endswith("_secret") and isinstance(v, str)}
    names |= {v for v in (auth_spec.get("body_secrets") or {}).values()}
    return names | set(extra or [])


def build_provider(cfg: dict[str, Any] | None, root, transport=None) -> SecretProvider:
    cfg = cfg or {}
    kind = cfg.get("provider", "env")
    if kind == "env":
        return EnvSecrets(root / ".env")
    if kind == "vault":
        v = cfg.get("vault") or {}
        return VaultKVProvider(v["address"], v.get("mount", "secret"), v.get("path_prefix", "apppilot"),
                               os.environ.get(v.get("token_env", "VAULT_TOKEN"), ""), transport)
    raise ACFError(f"unknown credentials provider '{kind}'", "invalid_input")
