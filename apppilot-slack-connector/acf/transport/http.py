"""The only HTTP client connectors may use.

Guarantees, so no connector has to remember them:
- HTTPS only, and only to the hosts the target allows (base URL host + auth hosts).
  A next-page link pointing anywhere else is refused (stops token leakage / SSRF).
- No redirects followed; timeouts on every call.
- 429 / 503 wait for Retry-After or X-RateLimit-Reset (capped), then retry.
- Other 5xx retried with backoff only for idempotent methods.
- One fresh-token retry after a 401.
- Errors carry status + method + path only, never bodies, headers or secrets.
"""
from __future__ import annotations

import email.utils
import random
import time
from typing import Any, Callable
from urllib.parse import quote, urljoin, urlparse

import httpx

from ..errors import AuthError, NotFound, TransportError
from .auth import AuthStrategy, NoAuth

IDEMPOTENT = {"GET", "HEAD", "PUT", "DELETE", "OPTIONS"}
USER_AGENT = "AppPilot-ACF/1.0"


def seg(value: str) -> str:
    """Quote a value for use as ONE path segment ('a/b' -> 'a%2Fb'). Always use this
    when putting an id or name into a URL path."""
    return quote(str(value), safe="")


class HttpClient:
    def __init__(self, base_url: str, auth: AuthStrategy | None = None, *,
                 extra_hosts: tuple[str, ...] = (), transport: httpx.BaseTransport | None = None,
                 timeout: float = 20.0, max_retries: int = 4, max_wait: float = 60.0,
                 sleep: Callable[[float], None] = time.sleep,
                 default_headers: dict[str, str] | None = None):
        parsed = urlparse(base_url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise TransportError("base_url must be an https URL")
        if parsed.username or parsed.password:
            raise TransportError("credentials must not be embedded in base_url")
        self.base_url = base_url.rstrip("/") + "/"
        self.auth = auth or NoAuth()
        self.allowed_hosts = {parsed.hostname.lower(), *[h.lower() for h in extra_hosts],
                              *[h.lower() for h in self.auth.hosts]}
        self.max_retries, self.max_wait, self._sleep = max_retries, max_wait, sleep
        self._client = httpx.Client(transport=transport, timeout=timeout, follow_redirects=False,
                                    headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                                             **(default_headers or {})})
        self.calls = 0

    # ------------------------------------------------------------ url safety
    def _url(self, path_or_url: str) -> str:
        raw_path = urlparse(path_or_url).path if "://" in path_or_url else path_or_url.split("?", 1)[0]
        if ".." in raw_path.split("/") or "%2e%2e" in raw_path.lower():
            raise TransportError("refusing path traversal")
        if path_or_url.startswith(("http://", "https://")):
            url = path_or_url
        else:
            if not path_or_url.startswith("/"):
                raise TransportError("paths must start with '/'")
            url = urljoin(self.base_url, path_or_url.lstrip("/"))
        parsed = urlparse(url)
        if parsed.scheme != "https":
            raise TransportError("refusing non-https URL")
        if (parsed.hostname or "").lower() not in self.allowed_hosts:
            raise TransportError("refusing request to a host outside the allowlist")
        if ".." in parsed.path.split("/"):
            raise TransportError("refusing path traversal")
        return url

    # ------------------------------------------------------------ retries
    def _wait_for(self, resp: httpx.Response, attempt: int) -> float:
        retry_after = resp.headers.get("Retry-After")
        if retry_after:
            try:
                wait = float(retry_after)
            except ValueError:
                when = email.utils.parsedate_to_datetime(retry_after)
                wait = when.timestamp() - time.time() if when else 1.0
        elif resp.headers.get("X-RateLimit-Reset") or resp.headers.get("X-Rate-Limit-Reset"):
            reset = float(resp.headers.get("X-RateLimit-Reset") or resp.headers["X-Rate-Limit-Reset"])
            wait = reset - time.time() if reset > 1e9 else reset
        else:
            wait = min(2 ** attempt, 30) + random.uniform(0, 0.5)  # noqa: S311  # nosec B311
        return max(0.0, min(wait, self.max_wait))

    @staticmethod
    def _safe_where(method: str, url: str) -> str:
        return f"{method} {urlparse(url).path}"

    def request(self, method: str, path_or_url: str, *, params: dict[str, Any] | None = None,
                json: Any = None, headers: dict[str, str] | None = None,
                allow_404: bool = False) -> httpx.Response:
        method = method.upper()
        url = self._url(path_or_url)
        if params:   # merge, never replace, a query already on the URL (next-page links)
            url = str(httpx.URL(url).copy_merge_params(
                {k: v for k, v in params.items() if v is not None}))
        refreshed = challenged = False
        attempt = 0
        while True:
            hdrs = {**(headers or {}), **self.auth.request_headers(self, method, url)}
            self.calls += 1
            try:
                resp = self._client.request(method, url, json=json, headers=hdrs)
            except httpx.TimeoutException as exc:
                if method in IDEMPOTENT and attempt < self.max_retries:
                    attempt += 1
                    self._sleep(min(2 ** attempt, 30))
                    continue
                raise TransportError(f"timeout: {self._safe_where(method, url)}") from exc
            except httpx.HTTPError as exc:
                raise TransportError(f"network error: {self._safe_where(method, url)}") from exc

            status = resp.status_code
            if status == 401 and not challenged and self.auth.handle_challenge(resp):
                challenged = True
                continue
            if status == 401 and not refreshed:
                refreshed = True
                self.auth.invalidate()
                continue
            if status in (429, 503) and attempt < self.max_retries:
                attempt += 1
                self._sleep(self._wait_for(resp, attempt))
                continue
            if status in (500, 502, 504) and method in IDEMPOTENT and attempt < self.max_retries:
                attempt += 1
                self._sleep(self._wait_for(resp, attempt))
                continue
            if 300 <= status < 400:
                raise TransportError(f"unexpected redirect: {self._safe_where(method, url)}", status)
            if status == 404:
                if allow_404:
                    return resp
                raise NotFound(f"not found: {self._safe_where(method, url)}", status)
            if status in (401, 403):
                raise AuthError(f"not authorised ({status}): {self._safe_where(method, url)}", status)
            if status >= 400:
                raise TransportError(f"HTTP {status}: {self._safe_where(method, url)}", status)
            return resp

    def get_json(self, path_or_url: str, params: dict[str, Any] | None = None) -> Any:
        resp = self.request("GET", path_or_url, params=params)
        return resp.json() if resp.content else None

    def send_json(self, method: str, path_or_url: str, body: Any = None,
                  params: dict[str, Any] | None = None) -> Any:
        resp = self.request(method, path_or_url, json=body, params=params)
        return resp.json() if resp.content else None

    def post_form_raw(self, url: str, form: dict[str, str],
                      headers: dict[str, str] | None = None) -> httpx.Response:
        """Used only by auth strategies that must inspect the token response (DPoP nonce)."""
        url = self._url(url)
        self.calls += 1
        try:
            return self._client.request("POST", url, data=form, headers=headers or {})
        except httpx.HTTPError as exc:
            raise AuthError("token endpoint unreachable") from exc

    def send_unauthenticated(self, method: str, url: str, *, form: dict[str, str] | None = None,
                             json: Any = None) -> Any:
        """Used only by auth strategies to fetch tokens."""
        url = self._url(url)
        resp = self._client.request(method, url, data=form, json=json)
        self.calls += 1
        if resp.status_code >= 400:
            raise AuthError(f"token request failed ({resp.status_code})", resp.status_code)
        return resp.json()

    def close(self) -> None:
        self._client.close()
