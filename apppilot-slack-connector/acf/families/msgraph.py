"""Microsoft Graph family: one base for Entra, Outlook, Teams, SharePoint, OneDrive, Intune.

Build Graph auth, base URL, paging and throttling once; each product connector
then only adds its capabilities. Least-privilege notes per product live in the
handbook (Sites.Selected for SharePoint, Exchange RBAC for Applications for mail).
"""
from __future__ import annotations

import re
from typing import Any, Iterator

from ..connector import Connector
from ..errors import ManifestError
from ..model import utc
from ..transport.auth import AuthStrategy, OAuth2ClientCredentials
from ..transport.http import HttpClient
from ..transport.paging import NextLink

GRAPH = "https://graph.microsoft.com"
LOGIN_HOST = "login.microsoftonline.com"
GUID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")


class GraphConnector(Connector):
    api_version = "v1.0"
    pager = NextLink("value", "@odata.nextLink")

    @classmethod
    def build_http(cls, settings: dict[str, Any], auth: AuthStrategy, transport=None) -> HttpClient:
        tenant = settings.get("tenant_id", "")
        if not GUID_RE.match(tenant):
            raise ManifestError("tenant_id must be the directory (tenant) GUID")
        if isinstance(auth, OAuth2ClientCredentials):
            expected = f"https://{LOGIN_HOST}/{tenant}/oauth2/v2.0/token"
            if auth.token_url != expected:
                raise ManifestError("Graph token_url must be the tenant's v2.0 token endpoint")
        return HttpClient(settings.get("graph_base", GRAPH), auth, transport=transport,
                          extra_hosts=(LOGIN_HOST,))

    def transform_graph_time(self, value, record) -> str | None:
        """Graph uses 0001-01-01T00:00:00Z for 'never' (e.g. a device that never synced)."""
        if not value or str(value).startswith("0001-01-01"):
            return None
        return utc(value)

    def g(self, path: str) -> str:
        return f"/{self.api_version}{path}"

    def list_all(self, path: str, params: dict[str, Any] | None = None,
                 limit: int | None = None) -> Iterator[dict[str, Any]]:
        yield from self.pager.items(self.http, self.g(path), params, limit)
