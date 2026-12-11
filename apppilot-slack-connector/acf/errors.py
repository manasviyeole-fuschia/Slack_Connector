"""Errors. Every error carries a canonical `code`, so policy, retries, dashboards and
agents handle "not found" or "permission denied" the same way for every vendor.

Canonical codes:
  invalid_input, not_found, conflict, permission_denied, unauthenticated, throttled,
  unavailable, policy_violation, vendor_error, truncated, internal
Connectors map vendor-specific failures onto these in `classify_error` (the
per-vendor error override); the framework handles everything else centrally.
"""

CODES = {"invalid_input", "not_found", "conflict", "permission_denied", "unauthenticated",
         "throttled", "unavailable", "policy_violation", "vendor_error", "truncated", "internal"}


class ACFError(Exception):
    """Base error. Messages must never contain secrets or vendor response bodies."""
    code = "vendor_error"

    def __init__(self, message: str = "", code: str | None = None):
        super().__init__(message)
        if code:
            self.code = code if code in CODES else "vendor_error"


class ManifestError(ACFError):
    code = "invalid_input"


class InputError(ACFError):
    code = "invalid_input"


class PolicyDenied(ACFError):
    code = "policy_violation"

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class TransportError(ACFError):
    code = "unavailable"

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status
        if status is not None:
            self.code = {400: "invalid_input", 404: "not_found", 409: "conflict",
                         429: "throttled"}.get(status, "unavailable" if status >= 500 else "vendor_error")


class NotFound(TransportError):
    code = "not_found"

    def __init__(self, message: str, status: int | None = 404):
        super().__init__(message, status)
        self.code = "not_found"


class AuthError(TransportError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message, status)
        self.code = "unauthenticated" if status == 401 else "permission_denied"


class ResultTruncated(ACFError):
    """A listing hit the page safety cap. Never return a silently partial list."""
    code = "truncated"
