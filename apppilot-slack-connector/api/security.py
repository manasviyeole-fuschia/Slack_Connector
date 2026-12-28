"""Security utilities: token hashing, encryption at rest, Slack signatures, localhost guard."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import secrets
import time

from cryptography.fernet import Fernet, InvalidToken

from acf.errors import ACFError

SERVICE_TOKEN_PREFIX = "ap_svc_"  # noqa: S105
SESSION_COOKIE_NAME = "apppilot_session"
LOCALHOST_HOSTS = {"127.0.0.1", "localhost", "::1"}


def ensure_localhost(host: str) -> str:
    """Require binding strictly to a loopback interface."""
    normalized = (host or "").strip().lower()
    if normalized in LOCALHOST_HOSTS:
        return normalized
    try:
        addr = ipaddress.ip_address(normalized)
        if addr.is_loopback:
            return normalized
    except ValueError:
        pass
    raise ValueError(f"Refusing to bind API server to non-localhost host: {host!r}")


def hash_token(raw_token: str) -> str:
    """Return SHA-256 hex digest for bearer/session tokens stored in the database."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_service_token() -> tuple[str, str]:
    """Generate a prefixed service token and its SHA-256 hash."""
    raw = f"{SERVICE_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
    return raw, hash_token(raw)


def generate_session_token() -> tuple[str, str]:
    """Generate a random session cookie secret and its SHA-256 hash."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_token(raw)


class TokenCipher:
    """Symmetric authenticated encryption (Fernet) using TOKEN_ENCRYPTION_KEY."""

    def __init__(self, key: str | bytes):
        raw_key = key.encode("utf-8") if isinstance(key, str) else key
        try:
            self._fernet = Fernet(raw_key)
        except Exception as exc:
            raise ACFError("invalid TOKEN_ENCRYPTION_KEY (expected a 32-byte urlsafe base64 Fernet key)",
                           "unauthenticated") from exc

    @classmethod
    def from_env(cls, env_var: str = "TOKEN_ENCRYPTION_KEY") -> TokenCipher:
        val = (os.environ.get(env_var) or "").strip()
        if not val:
            raise ACFError(f"{env_var} is not set; refusing to store or read encrypted credentials",
                           "unauthenticated")
        return cls(val)

    @classmethod
    def generate_key(cls) -> str:
        return Fernet.generate_key().decode("ascii")

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        try:
            return self._fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise ACFError("failed to decrypt stored credential with configured key", "unauthenticated") from exc


def verify_slack_signature(signing_secret: str, timestamp_header: str | None,
                           signature_header: str | None, raw_body: bytes,
                           *, now: float | None = None, max_skew_seconds: int = 300) -> bool:
    """Verify Slack HTTP request signature (v0=HMAC-SHA256) with replay-window check."""
    if not signing_secret or not timestamp_header or not signature_header:
        return False
    try:
        ts = int(timestamp_header)
    except ValueError:
        return False
    current = time.time() if now is None else now
    if abs(current - ts) > max_skew_seconds:
        return False
    basestring = f"v0:{ts}:".encode("utf-8") + raw_body
    expected = "v0=" + hmac.new(signing_secret.encode("utf-8"), basestring, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())
