"""Auth strategies. A connector picks one; it never handles tokens itself.

Covers the targets in the handbook:
  OAuth2ClientCredentials  Microsoft Graph (Entra, Outlook, Teams, SharePoint, OneDrive,
                           Intune), Azure DevOps via Entra, Salesforce, ServiceNow,
                           Jamf Pro API clients, CrowdStrike, CyberArk Privilege Cloud
  BasicAuth                Jira / Confluence Cloud (email + API token)
  BearerToken              Slack bot / SCIM tokens, pre-issued tokens
  LoginExchange            Saviynt (/ECM/api/login), CyberArk self-hosted PVWA logon
  ApiKeyHeader             vendors that use a static key header (Okta SSWS token: POV only)
  PrivateKeyJwt            Okta service apps (private_key_jwt + DPoP), any RFC 7523 server
Google (Gmail) needs a signed JWT for domain-wide delegation; add it as a new
strategy in Phase 2 (see handbook) rather than in a connector.
"""
from __future__ import annotations

import base64
import hashlib
import time
import uuid
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from ..errors import AuthError

if TYPE_CHECKING:  # pragma: no cover
    from .http import HttpClient

REFRESH_MARGIN_S = 60


class AuthStrategy:
    """Returns headers for one request. Never logs or reprs a secret."""

    hosts: tuple[str, ...] = ()

    def headers(self, http: "HttpClient") -> dict[str, str]:
        return {}

    def invalidate(self) -> None:
        """Called once after a 401 so the next attempt fetches a fresh token."""

    def request_headers(self, http: "HttpClient", method: str, url: str) -> dict[str, str]:
        """Per-request headers. Strategies that sign each request (DPoP) override this."""
        return self.headers(http)

    def handle_challenge(self, response) -> bool:
        """Return True if a 401 challenge was absorbed (e.g. a new DPoP nonce) and the
        request should simply be retried with fresh headers."""
        return False

    def __repr__(self) -> str:
        return f"{type(self).__name__}(<redacted>)"


class NoAuth(AuthStrategy):
    pass


class BearerToken(AuthStrategy):
    def __init__(self, token: str):
        if not token:
            raise AuthError("empty bearer token")
        self._token = token

    def headers(self, http):
        return {"Authorization": f"Bearer {self._token}"}


class BasicAuth(AuthStrategy):
    def __init__(self, username: str, password: str):
        if not username or not password:
            raise AuthError("basic auth needs a username and a token/password")
        raw = f"{username}:{password}".encode()
        self._value = "Basic " + base64.b64encode(raw).decode()

    def headers(self, http):
        return {"Authorization": self._value}


class ApiKeyHeader(AuthStrategy):
    def __init__(self, header: str, value: str):
        if not header or not value:
            raise AuthError("api key header needs a name and a value")
        self._header, self._value = header, value

    def headers(self, http):
        return {self._header: self._value}


def _https_host(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise AuthError("token endpoints must be https")
    return parsed.hostname


class _CachedToken(AuthStrategy):
    def __init__(self):
        self._token: str | None = None
        self._expires_at = 0.0

    def _fetch(self, http) -> tuple[str, int]:  # pragma: no cover - abstract
        raise NotImplementedError

    def headers(self, http):
        if not self._token or time.time() >= self._expires_at - REFRESH_MARGIN_S:
            token, lifetime = self._fetch(http)
            self._token, self._expires_at = token, time.time() + max(lifetime, 0)
        return {"Authorization": f"Bearer {self._token}"}

    def invalidate(self):
        self._token, self._expires_at = None, 0.0


class OAuth2ClientCredentials(_CachedToken):
    def __init__(self, token_url: str, client_id: str, client_secret: str,
                 scope: str | None = None, extra: dict[str, str] | None = None):
        super().__init__()
        if not client_id or not client_secret:
            raise AuthError("client credentials need an id and a secret")
        self.token_url = token_url
        self.hosts = (_https_host(token_url),)
        self._form = {"grant_type": "client_credentials", "client_id": client_id,
                      "client_secret": client_secret, **(extra or {})}
        if scope:
            self._form["scope"] = scope

    def _fetch(self, http):
        data = http.send_unauthenticated("POST", self.token_url, form=self._form)
        token = data.get("access_token") if isinstance(data, dict) else None
        if not token:
            raise AuthError("token endpoint returned no access_token")
        return token, int(data.get("expires_in", 3600))


class LoginExchange(_CachedToken):
    """POST credentials as JSON, read a token from the response."""

    def __init__(self, login_url: str, body: dict[str, Any], token_field: str = "access_token",  # noqa: S107  # nosec B107
                 expires_field: str | None = "expires_in", default_lifetime: int = 900,
                 scheme: str = "Bearer"):
        super().__init__()
        self.login_url = login_url
        self.hosts = (_https_host(login_url),)
        self._body, self._token_field = body, token_field
        self._expires_field, self._default = expires_field, default_lifetime
        self._scheme = scheme

    def _fetch(self, http):
        data = http.send_unauthenticated("POST", self.login_url, json=self._body)
        token = data.get(self._token_field) if isinstance(data, dict) else data
        if not token or not isinstance(token, str):
            raise AuthError("login endpoint returned no token")
        lifetime = self._default
        if self._expires_field and isinstance(data, dict) and data.get(self._expires_field):
            lifetime = int(data[self._expires_field])
        return token, lifetime

    def headers(self, http):
        hdrs = super().headers(http)
        if self._scheme != "Bearer":
            hdrs["Authorization"] = f"{self._scheme} {self._token}".strip()
        return hdrs


def build_auth(spec: dict[str, Any], secrets) -> AuthStrategy:
    """Build an auth strategy from target config. Secrets come from the provider by name;
    the config file only ever holds the *names* of secrets, never their values."""
    kind = spec.get("type", "none")
    if kind == "none":
        return NoAuth()
    if kind == "bearer":
        return BearerToken(secrets.get(spec["token_secret"]))
    if kind == "basic":
        return BasicAuth(secrets.get(spec["username_secret"]), secrets.get(spec["password_secret"]))
    if kind == "api_key":   # e.g. Okta SSWS: {header: Authorization, prefix: "SSWS ", value_secret: OKTA_API_TOKEN}
        return ApiKeyHeader(spec["header"], spec.get("prefix", "") + secrets.get(spec["value_secret"]))
    if kind == "oauth2_client_credentials":
        return OAuth2ClientCredentials(spec["token_url"], secrets.get(spec["client_id_secret"]),
                                       secrets.get(spec["client_secret_secret"]), spec.get("scope"))
    if kind == "ldap_simple":   # LDAP family: bind identity for LDAPS/StartTLS only
        from ..families.ldap import LdapCredentials
        return LdapCredentials(secrets.get(spec["username_secret"]), secrets.get(spec["password_secret"]))
    if kind == "private_key_jwt":
        return PrivateKeyJwt(spec["token_url"], secrets.get(spec["client_id_secret"]),
                             secrets.get(spec["private_key_secret"]), spec["key_id"],
                             spec["scope"], bool(spec.get("dpop", True)))
    if kind == "login_exchange":
        body = {k: secrets.get(v) for k, v in spec["body_secrets"].items()}
        return LoginExchange(spec["login_url"], body, spec.get("token_field", "access_token"),
                             spec.get("expires_field", "expires_in"))
    raise AuthError(f"unknown auth type: {kind}")


# --------------------------------------------------------------------------- private_key_jwt + DPoP
def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class PrivateKeyJwt(_CachedToken):
    """OAuth 2.0 client credentials with private_key_jwt client authentication (RFC 7523),
    optionally bound with DPoP (RFC 9449).

    Okta: the only supported way for a service app to get Okta API scopes; new service
    apps require DPoP by default, so dpop=True is the default here.
    - client assertion: RS256, signed with the app's private key, kid = registered key id
    - DPoP: a fresh P-256 key per process; each request carries a proof bound to the
      method, URL (no query) and, for API calls, a hash of the access token (ath)
    - nonces: a `use_dpop_nonce` response is answered once with the server's DPoP-Nonce
    """

    def __init__(self, token_url: str, client_id: str, private_key_pem: str, key_id: str,
                 scopes: str, dpop: bool = True):
        super().__init__()
        import jwt  # PyJWT
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        if not client_id or not private_key_pem or not key_id or not scopes:
            raise AuthError("private_key_jwt needs client id, private key, key id and scopes")
        self._jwt = jwt
        self.token_url = token_url
        self.hosts = (_https_host(token_url),)
        self._client_id, self._kid, self._scopes = client_id, key_id, scopes
        try:
            self._signing_key = serialization.load_pem_private_key(private_key_pem.encode(), None)
        except ValueError as exc:
            raise AuthError("private key is not a valid PEM key") from exc
        self.dpop = dpop
        self._token_type = "Bearer"  # noqa: S105  # nosec B105
        self._nonce: str | None = None
        if dpop:
            self._dpop_key = ec.generate_private_key(ec.SECP256R1())
            nums = self._dpop_key.public_key().public_numbers()
            self._dpop_jwk = {"kty": "EC", "crv": "P-256",
                              "x": _b64url(nums.x.to_bytes(32, "big")),
                              "y": _b64url(nums.y.to_bytes(32, "big"))}

    # -- building blocks
    def _client_assertion(self) -> str:
        now = int(time.time())
        claims = {"iss": self._client_id, "sub": self._client_id, "aud": self.token_url,
                  "iat": now, "exp": now + 300, "jti": uuid.uuid4().hex}
        return self._jwt.encode(claims, self._signing_key, algorithm="RS256", headers={"kid": self._kid})

    def _proof(self, method: str, url: str, access_token: str | None = None) -> str:
        parsed = urlparse(url)
        claims: dict[str, Any] = {"jti": uuid.uuid4().hex, "htm": method.upper(),
                                  "htu": f"{parsed.scheme}://{parsed.netloc}{parsed.path}",
                                  "iat": int(time.time())}
        if self._nonce:
            claims["nonce"] = self._nonce
        if access_token:
            claims["ath"] = _b64url(hashlib.sha256(access_token.encode()).digest())
        return self._jwt.encode(claims, self._dpop_key, algorithm="ES256",
                                headers={"typ": "dpop+jwt", "jwk": self._dpop_jwk})

    # -- token
    def _fetch(self, http):
        form = {"grant_type": "client_credentials", "scope": self._scopes,
                "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"}
        for _ in range(2):                                   # second try only for a nonce
            form["client_assertion"] = self._client_assertion()
            hdrs = {"DPoP": self._proof("POST", self.token_url)} if self.dpop else {}
            resp = http.post_form_raw(self.token_url, form, hdrs)
            if resp.headers.get("DPoP-Nonce"):
                self._nonce = resp.headers["DPoP-Nonce"]
            if resp.status_code == 400 and self.dpop and _error_code(resp) == "use_dpop_nonce":
                continue
            if resp.status_code >= 400:
                raise AuthError(f"token request failed ({resp.status_code}, {_error_code(resp) or 'no code'})",
                                resp.status_code)
            data = resp.json()
            if not data.get("access_token"):
                raise AuthError("token endpoint returned no access_token")
            self._token_type = data.get("token_type", "Bearer")
            return data["access_token"], int(data.get("expires_in", 3600))
        raise AuthError("token endpoint kept asking for a new DPoP nonce")

    # -- per request
    def request_headers(self, http, method, url):
        auth = super().headers(http)                       # fetches/refreshes the token
        if self.dpop and self._token_type.lower() == "dpop":
            return {"Authorization": f"DPoP {self._token}",
                    "DPoP": self._proof(method, url, self._token)}
        return auth

    def handle_challenge(self, response) -> bool:
        if not self.dpop:
            return False
        nonce = response.headers.get("DPoP-Nonce")
        if nonce and "use_dpop_nonce" in response.headers.get("WWW-Authenticate", ""):
            self._nonce = nonce
            return True
        return False


def _error_code(resp) -> str | None:
    try:
        body = resp.json()
    except ValueError:
        return None
    return body.get("error") if isinstance(body, dict) else None
