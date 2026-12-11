"""Secret providers. Config files hold secret NAMES; values come from here.

POC: environment variables, optionally loaded from a local .env (git-ignored).
Phase 3: add a vault provider (Azure Key Vault / AWS Secrets Manager / HashiCorp)
with the same get(name) interface, per tenant.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from ..errors import ACFError

NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,80}$")


class SecretProvider:
    def get(self, name: str) -> str:  # pragma: no cover - interface
        raise NotImplementedError


class EnvSecrets(SecretProvider):
    def __init__(self, dotenv: str | Path | None = None):
        self._values: dict[str, str] = {}
        if dotenv and Path(dotenv).is_file():
            for line in Path(dotenv).read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                self._values[key.strip()] = value.strip().strip('"').strip("'")

    def get(self, name: str) -> str:
        if not NAME_RE.match(name):
            raise ACFError("secret names must be UPPER_SNAKE_CASE")
        value = os.environ.get(name) or self._values.get(name)
        if not value:
            raise ACFError(f"secret {name} is not set (environment or .env)")
        return value


class StaticSecrets(SecretProvider):
    """For tests only."""

    def __init__(self, values: dict[str, str]):
        self._values = values

    def get(self, name: str) -> str:
        if name not in self._values:
            raise ACFError(f"secret {name} is not set")
        return self._values[name]
