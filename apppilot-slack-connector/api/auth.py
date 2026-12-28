"""OpenID Connect (Authorization Code + PKCE) login and strict session/redirect handling."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx
import jwt

from acf.errors import ACFError, PolicyDenied

from .db import AppDatabase
from .security import generate_session_token

LOG = logging.getLogger(__name__)

REQUIRED_OIDC_ENV = ("OIDC_ISSUER", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET", "OIDC_REDIRECT_URI")


def sanitize_return_to(raw: str | None, *, strict: bool = False) -> str:
    """Allow ONLY relative in-app paths (never external URLs, //host, backslashes, or controls)."""
    val = (raw or "").strip()
    if not val:
        return "/"
    if any(ch in val for ch in ("\r", "\n", "\x00", "\\")):
        if strict:
            raise ACFError("return_to must be a clean relative path", "invalid_input")
        return "/"
    if not val.startswith("/") or val.startswith("//"):
        if strict:
            raise ACFError("return_to must be a relative path starting with '/'", "invalid_input")
        return "/"
    parsed = urlparse(val)
    if parsed.scheme or parsed.netloc:
        if strict:
            raise ACFError("return_to must not specify a scheme or host", "invalid_input")
        return "/"
    clean = parsed.path or "/"
    if parsed.query:
        clean = f"{clean}?{parsed.query}"
    return clean


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class OIDCConfig:
    """Reads OIDC provider settings strictly from environment variables (never hardcoded)."""

    def __init__(self) -> None:
        self.issuer = (os.environ.get("OIDC_ISSUER") or "").strip().rstrip("/")
        self.client_id = (os.environ.get("OIDC_CLIENT_ID") or "").strip()
        self.client_secret = (os.environ.get("OIDC_CLIENT_SECRET") or "").strip()
        self.redirect_uri = (os.environ.get("OIDC_REDIRECT_URI") or "").strip()
        self.post_logout_redirect_uri = (
            os.environ.get("OIDC_POST_LOGOUT_REDIRECT_URI") or "http://localhost:5173/login"
        ).strip()
        self.scopes = (os.environ.get("OIDC_SCOPES") or "openid profile email").strip()
        domains_raw = (os.environ.get("OIDC_ALLOWED_DOMAINS") or "").strip()
        self.allowed_domains = [d.strip().lower().lstrip("@") for d in domains_raw.split(",") if d.strip()]
        algs_raw = (os.environ.get("OIDC_ALLOWED_ALGS") or "RS256").strip()
        self.allowed_algs = [a.strip() for a in algs_raw.split(",") if a.strip()]
        if "none" in [a.lower() for a in self.allowed_algs] or not self.allowed_algs:
            raise ACFError("OIDC_ALLOWED_ALGS must specify explicit asymmetric signing algorithms", "invalid_input")
        self.org_name = (os.environ.get("ORG_NAME") or "Default Organization").strip()

    def missing_vars(self) -> list[str]:
        vals = {
            "OIDC_ISSUER": self.issuer,
            "OIDC_CLIENT_ID": self.client_id,
            "OIDC_CLIENT_SECRET": self.client_secret,
            "OIDC_REDIRECT_URI": self.redirect_uri,
        }
        return [k for k in REQUIRED_OIDC_ENV if not vals[k]]

    def public_status(self) -> dict[str, Any]:
        missing = self.missing_vars()
        return {
            "configured": len(missing) == 0,
            "missing": missing,
            "org_name": self.org_name,
        }


class OIDCClient:
    """Confidential OIDC Authorization Code + PKCE client supporting Okta and standard providers."""

    def __init__(self, *, http_client: httpx.Client | None = None):
        self._http = http_client

    def _client(self) -> tuple[httpx.Client, bool]:
        if self._http is not None:
            return self._http, False
        return httpx.Client(timeout=10.0), True

    def discover(self, cfg: OIDCConfig) -> dict[str, Any]:
        missing = cfg.missing_vars()
        if missing:
            raise ACFError(f"SSO is not configured; missing: {', '.join(missing)}", "unauthenticated")
        client, owns = self._client()
        try:
            resp = client.get(f"{cfg.issuer}/.well-known/openid-configuration")
            resp.raise_for_status()
            meta = resp.json()
        except Exception as exc:
            raise ACFError(f"could not fetch OIDC discovery document: {exc}", "unavailable") from exc
        finally:
            if owns:
                client.close()

        disc_issuer = str(meta.get("issuer") or "").rstrip("/")
        if disc_issuer != cfg.issuer:
            raise ACFError("OIDC discovery issuer mismatch", "unauthenticated")
        for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not meta.get(key):
                raise ACFError(f"OIDC discovery document missing '{key}'", "unavailable")
        return meta

    def start_login(
        self,
        db: AppDatabase,
        *,
        return_to: str | None = "/",
        login_hint: str | None = None,
        state_ttl_seconds: int = 300,
    ) -> dict[str, str]:
        cfg = OIDCConfig()
        meta = self.discover(cfg)
        clean_return_to = sanitize_return_to(return_to, strict=True)
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        db.create_oidc_state(
            state=state,
            nonce=nonce,
            code_verifier=verifier,
            return_to=clean_return_to,
            expected_issuer=cfg.issuer,
            ttl_seconds=state_ttl_seconds,
        )
        params: dict[str, str] = {
            "response_type": "code",
            "client_id": cfg.client_id,
            "redirect_uri": cfg.redirect_uri,
            "scope": cfg.scopes,
            "state": state,
            "nonce": nonce,
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "S256",
        }
        if login_hint and login_hint.strip():
            params["login_hint"] = login_hint.strip()
        sep = "&" if "?" in meta["authorization_endpoint"] else "?"
        return {
            "authorize_url": f"{meta['authorization_endpoint']}{sep}{urlencode(params)}",
            "state": state,
            "return_to": clean_return_to,
        }

    def _verify_id_token(
        self,
        id_token: str,
        *,
        cfg: OIDCConfig,
        jwks_uri: str,
        expected_issuer: str,
        expected_nonce: str,
    ) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(id_token)
        except Exception as exc:
            raise ACFError("invalid ID token header", "unauthenticated") from exc

        alg = str(header.get("alg") or "")
        if alg not in cfg.allowed_algs:
            raise ACFError(f"unsupported ID token signing algorithm '{alg}'", "unauthenticated")

        client, owns = self._client()
        try:
            resp = client.get(jwks_uri)
            resp.raise_for_status()
            jwks = resp.json()
        except Exception as exc:
            raise ACFError(f"could not fetch OIDC JWKS: {exc}", "unavailable") from exc
        finally:
            if owns:
                client.close()

        keys = jwks.get("keys") or []
        kid = header.get("kid")
        matched = [k for k in keys if (not kid or k.get("kid") == kid)]
        if not matched:
            raise ACFError("no matching signing key found in OIDC JWKS", "unauthenticated")

        public_key = jwt.algorithms.get_default_algorithms()[alg].from_jwk(json.dumps(matched[0]))
        try:
            claims = jwt.decode(
                id_token,
                key=public_key,
                algorithms=cfg.allowed_algs,
                audience=cfg.client_id,
                issuer=expected_issuer,
                leeway=30,
                options={"require": ["exp", "iat", "iss", "sub", "nonce"]},
            )
        except jwt.InvalidTokenError as exc:
            raise ACFError(f"ID token validation failed: {exc}", "unauthenticated") from exc

        tok_nonce = str(claims.get("nonce") or "")
        if not hmac.compare_digest(tok_nonce, expected_nonce):
            raise ACFError("ID token nonce mismatch", "unauthenticated")
        return dict(claims)

    def handle_callback(
        self,
        db: AppDatabase,
        *,
        code: str,
        state: str,
        org_id: str = "default",
        old_raw_session: str | None = None,
    ) -> dict[str, Any]:
        cfg = OIDCConfig()
        meta = self.discover(cfg)
        st = db.consume_oidc_state(state)
        if not st:
            raise ACFError("invalid, expired, or already used OIDC state", "unauthenticated")

        client, owns = self._client()
        try:
            tok_resp = client.post(
                meta["token_endpoint"],
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": cfg.redirect_uri,
                    "client_id": cfg.client_id,
                    "client_secret": cfg.client_secret,
                    "code_verifier": st["code_verifier"],
                },
            )
            if tok_resp.status_code >= 400:
                raise ACFError("OIDC token exchange failed", "unauthenticated")
            tok_data = tok_resp.json()
        except ACFError:
            raise
        except Exception as exc:
            raise ACFError(f"OIDC token exchange error: {exc}", "unavailable") from exc
        finally:
            if owns:
                client.close()

        id_token = str(tok_data.get("id_token") or "")
        if not id_token:
            raise ACFError("OIDC provider did not return an id_token", "unauthenticated")

        expected_issuer = str(st.get("expected_issuer") or cfg.issuer).rstrip("/")
        claims = self._verify_id_token(
            id_token,
            cfg=cfg,
            jwks_uri=meta["jwks_uri"],
            expected_issuer=expected_issuer,
            expected_nonce=st["nonce"],
        )

        # Fallback to userinfo if groups/email were not embedded in the ID token
        if (("groups" not in claims or "email" not in claims)
                and meta.get("userinfo_endpoint") and tok_data.get("access_token")):
            ui_client, owns = self._client()
            try:
                ui_resp = ui_client.get(
                    meta["userinfo_endpoint"],
                    headers={"Authorization": f"Bearer {tok_data['access_token']}"},
                )
                if ui_resp.status_code == 200:
                    ui_claims = ui_resp.json()
                    if isinstance(ui_claims, dict) and str(ui_claims.get("sub") or "") == str(claims["sub"]):
                        claims.setdefault("email", ui_claims.get("email"))
                        if "email_verified" not in claims and "email_verified" in ui_claims:
                            claims["email_verified"] = ui_claims["email_verified"]
                        if "groups" not in claims and "groups" in ui_claims:
                            claims["groups"] = ui_claims["groups"]
                        if not claims.get("name") and ui_claims.get("name"):
                            claims["name"] = ui_claims["name"]
            except Exception as exc:
                LOG.warning("OIDC userinfo lookup skipped: %s", exc)
            finally:
                if owns:
                    ui_client.close()

        email = str(claims.get("email") or "").strip().lower()
        if claims.get("email_verified") is not True:
            raise PolicyDenied("Identity provider did not verify this email address (email_verified=true is required).")
        if "@" not in email:
            raise ACFError("OIDC email claim is invalid or missing", "unauthenticated")

        iss_str = str(claims["iss"]).rstrip("/")
        if cfg.allowed_domains:
            email_domain = email.split("@", 1)[1].lower()
            if email_domain not in cfg.allowed_domains:
                raise PolicyDenied(f"Email domain '{email_domain}' is not allowed for this workspace.")
            is_google = "accounts.google.com" in iss_str.lower()
            if is_google or "hd" in claims:
                hd_val = str(claims.get("hd") or "").strip().lower()
                if not hd_val or hd_val not in cfg.allowed_domains:
                    raise PolicyDenied("Google Workspace hosted domain ('hd') claim is missing or not allowed.")

        email_verified = True
        display_name = str(claims.get("name") or claims.get("preferred_username") or email).strip()
        raw_groups = claims.get("groups") or []
        idp_groups = [str(g) for g in raw_groups] if isinstance(raw_groups, list) else [str(raw_groups)]

        user = db.upsert_oidc_user(
            org_id=org_id,
            issuer=str(claims["iss"]).rstrip("/"),
            subject=str(claims["sub"]),
            email=email,
            email_verified=email_verified,
            display_name=display_name,
        )
        db.sync_user_group_roles(org_id, user["id"], idp_groups)
        user = db.get_user(user["id"]) or user
        if user["status"] != "active":
            raise PolicyDenied("your user account is disabled; contact an admin")

        if old_raw_session:
            db.revoke_session(old_raw_session)

        raw_session, session_hash = generate_session_token()
        csrf_token = secrets.token_urlsafe(32)
        ttl_s = 8 * 3600
        db.create_session(org_id, user["id"], session_hash, ttl_seconds=ttl_s, csrf_token=csrf_token)

        db.record_audit_event(
            org_id=org_id,
            target="auth",
            actor=user["email"],
            action="oidc_login",
            event_target=user["id"],
            result="ok",
            detail={"groups": idp_groups, "roles": user["roles"]},
        )
        return {
            "user": user,
            "raw_session": raw_session,
            "csrf_token": csrf_token,
            "return_to": sanitize_return_to(st.get("return_to"), strict=False),
            "ttl_seconds": ttl_s,
            "end_session_endpoint": meta.get("end_session_endpoint"),
        }
