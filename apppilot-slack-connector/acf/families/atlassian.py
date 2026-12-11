"""Atlassian Cloud family: one base for Jira and Confluence (and later JSM, Bitbucket).

What the two products share, built once here:
  * site URL check - https://<site>.atlassian.net only (custom domains need
    `allow_custom_domain: true` in settings, so a typo can't send tokens elsewhere);
  * auth - Basic (account email + API token) for POV/POC; OAuth 2.0 3LO for apps;
  * accounts - Atlassian accountIds, the same across Jira and Confluence on one site;
    email is often hidden by the user's profile visibility, so it is never required;
  * account kinds - accountType atlassian (person) | app (bot) | customer (JSM portal);
  * errors - Atlassian 4xx bodies are not trusted for messages; status maps to codes.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from ..connector import Connector
from ..errors import ACFError, ManifestError, TransportError
from ..transport.http import HttpClient

ACCOUNT_KINDS = {"atlassian": "human", "app": "service", "customer": "guest"}


class AtlassianConnector(Connector):
    """Base for Atlassian Cloud products. Subclasses add capabilities only."""

    @classmethod
    def build_http(cls, settings: dict[str, Any], auth, transport=None) -> HttpClient:
        base = str(settings.get("base_url", "")).rstrip("/")
        host = urlparse(base).hostname or ""
        if urlparse(base).scheme != "https" or not host:
            raise ManifestError("base_url must be https://<site>.atlassian.net")
        if not host.endswith(".atlassian.net") and not settings.get("allow_custom_domain"):
            raise ManifestError("base_url must be an *.atlassian.net site "
                                "(set allow_custom_domain: true for a verified custom domain)")
        return HttpClient(base, auth, transport=transport)

    # ------------------------------------------------------------ shared transforms
    def transform_atl_kind(self, account_type, record) -> str:
        return ACCOUNT_KINDS.get(account_type or "", "human")

    def transform_atl_status(self, active, record) -> str | None:
        if active is None:          # Confluence user objects carry no 'active' flag
            return None
        return "active" if active else "disabled"

    # ------------------------------------------------------------ shared helpers
    def is_person(self, user: dict[str, Any]) -> bool:
        return user.get("accountType") == "atlassian"

    def managed_groups(self) -> set[str]:
        return {g.lower() for g in self.scope.get("managed_groups", [])}

    def classify_error(self, exc: BaseException) -> ACFError:
        if isinstance(exc, TransportError) and exc.status == 403:
            return ACFError("Atlassian refused the call: the API account lacks a site or product "
                            "admin permission for it", "permission_denied")
        return super().classify_error(exc)
