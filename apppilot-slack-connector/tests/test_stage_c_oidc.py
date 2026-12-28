"""Stage (c) tests: OIDC PKCE login, ID token validation, CSRF, group roles, return_to & zero-role view."""
from __future__ import annotations

import http.client
import json
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from acf.errors import ACFError
from api.auth import OIDCClient, sanitize_return_to
from api.server import Registry, make_handler

ROOT = Path(__file__).resolve().parents[1]


def _make_cfg(tmp_path: Path) -> Path:
    import yaml

    cfg = {
        "state_dir": str(tmp_path / "state"),
        "policy": {"mode": "live", "limits": {"max_writes_per_hour": 50, "max_targets_per_action": 10}},
        "targets": {
            "slack-test": {
                "connector": str(ROOT / "connectors" / "slack"),
                "settings": {
                    "team_id": "T0ACME",
                    "simulated": True,
                    "state_file": str(tmp_path / "sim.json"),
                },
                "auth": {"type": "none"},
                "scope": {"managed_groups": ["finance-team"], "account_domains": ["acme.example"]},
                "policy": {"mode": "live"},
            }
        },
    }
    p = tmp_path / "targets.yaml"
    p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return p


class _MockIdP:
    def __init__(self, issuer: str = "https://idp.example.test/oauth2/default"):
        self.issuer = issuer
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.public_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.private_key.public_key()))
        self.public_jwk["kid"] = "k1"
        self.public_jwk["use"] = "sig"
        self.next_claims: dict = {}
        self.override_alg: str | None = None
        self.last_token_req: dict[str, str] = {}

    def make_client(self) -> OIDCClient:
        def handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if u == f"{self.issuer}/.well-known/openid-configuration":
                return httpx.Response(200, json={
                    "issuer": self.issuer,
                    "authorization_endpoint": f"{self.issuer}/v1/authorize",
                    "token_endpoint": f"{self.issuer}/v1/token",
                    "jwks_uri": f"{self.issuer}/v1/keys",
                    "end_session_endpoint": f"{self.issuer}/v1/logout",
                })
            if u == f"{self.issuer}/v1/keys":
                return httpx.Response(200, json={"keys": [self.public_jwk]})
            if u == f"{self.issuer}/v1/token":
                body = parse_qs(request.content.decode("utf-8"))
                self.last_token_req = {k: v[0] for k, v in body.items()}
                now = int(time.time())
                claims = {
                    "iss": self.issuer,
                    "aud": "client-123",
                    "iat": now,
                    "exp": now + 300,
                    **self.next_claims,
                }
                if self.override_alg == "none":
                    import base64
                    hdr = base64.urlsafe_b64encode(json.dumps({"alg": "none"}).encode()).rstrip(b"=").decode()
                    pld = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
                    tok = f"{hdr}.{pld}."
                elif self.override_alg == "HS256":
                    tok = jwt.encode(claims, "secret", algorithm="HS256")
                else:
                    tok = jwt.encode(claims, self.private_key, algorithm="RS256", headers={"kid": "k1"})
                return httpx.Response(200, json={"access_token": "at-mock", "id_token": tok})
            return httpx.Response(404)

        return OIDCClient(http_client=httpx.Client(transport=httpx.MockTransport(handler)))


def _req(port: int, method: str, path: str, body: dict | None = None,
         headers: dict[str, str] | None = None) -> tuple[int, dict, http.client.HTTPMessage]:
    conn = http.client.HTTPConnection("localhost", port, timeout=5)
    hdrs = dict(headers or {})
    raw = None
    if body is not None:
        raw = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    conn.request(method, path, body=raw, headers=hdrs)
    resp = conn.getresponse()
    payload_raw = resp.read().decode("utf-8")
    conn.close()
    parsed = json.loads(payload_raw) if payload_raw else {}
    return resp.status, parsed, resp.headers


def test_sanitize_return_to_rejects_external_redirects():
    assert sanitize_return_to("/approvals?tab=1") == "/approvals?tab=1"
    assert sanitize_return_to("/") == "/"
    for bad in ("https://evil.test/cb", "//evil.test", "/\\evil.test", "javascript:alert(1)", "http://localhost:9999"):
        assert sanitize_return_to(bad, strict=False) == "/"
        with pytest.raises(ACFError):
            sanitize_return_to(bad, strict=True)


def test_sso_not_configured_reports_missing_vars(tmp_path, monkeypatch):
    for k in ("OIDC_ISSUER", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET", "OIDC_REDIRECT_URI"):
        monkeypatch.delenv(k, raising=False)
    cfg = _make_cfg(tmp_path)
    reg = Registry(cfg, "slack-test")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(reg))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        code, data, _ = _req(port, "GET", "/api/auth/config")
        assert code == 200 and data["configured"] is False
        assert set(data["missing"]) == {"OIDC_ISSUER", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET", "OIDC_REDIRECT_URI"}

        code, err, _ = _req(port, "POST", "/api/auth/login", {"return_to": "/"}, headers={"Origin": "http://localhost:5173"})
        assert code == 503 and err["code"] == "sso_not_configured"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_oidc_pkce_flow_algs_state_nonce_bootstrap_groups_csrf_and_zero_roles(tmp_path, monkeypatch):
    idp = _MockIdP()
    monkeypatch.setenv("OIDC_ISSUER", idp.issuer)
    monkeypatch.setenv("OIDC_CLIENT_ID", "client-123")
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "secret-xyz")
    monkeypatch.setenv("OIDC_REDIRECT_URI", "http://localhost:5173/api/auth/callback")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "admin@example.test")

    cfg = _make_cfg(tmp_path)
    reg = Registry(cfg, "slack-test")
    reg.db.add_group_mapping("default", "IT Admins", "operator")
    reg.db.add_group_mapping("default", "Reviewers", "approver")

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(reg, oidc_client=idp.make_client()))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        # 1. Start login with external return_to is rejected; valid relative path succeeds
        code, _, _ = _req(
            port, "POST", "/api/auth/login",
            {"return_to": "https://evil.test"},
            headers={"Origin": "http://localhost:5173"},
        )
        assert code == 400

        # 2. Bootstrap rejects unverified email
        code, start_data, _ = _req(
            port, "POST", "/api/auth/login",
            {"return_to": "/connectors"},
            headers={"Origin": "http://localhost:5173"},
        )
        assert code == 200
        auth_qs = {k: v[0] for k, v in parse_qs(urlparse(start_data["authorize_url"]).query).items()}
        assert auth_qs["code_challenge_method"] == "S256"
        assert auth_qs["scope"] == "openid profile email"

        idp.next_claims = {
            "sub": "sub-admin",
            "nonce": auth_qs["nonce"],
            "email": "admin@example.test",
            "email_verified": False,
            "name": "First Admin",
        }
        code, _, hdrs = _req(port, "GET", f"/api/auth/callback?code=c1&state={auth_qs['state']}")
        assert code == 302 and "verified" in hdrs["Location"].lower()

        # Replaying the consumed state fails immediately
        code, _, hdrs = _req(port, "GET", f"/api/auth/callback?code=c1&state={auth_qs['state']}")
        assert code == 302 and "error=" in hdrs["Location"]

        # 3. Unsupported signing algorithms (none, HS256) are refused
        for bad_alg in ("none", "HS256"):
            code, start_bad, _ = _req(port, "POST", "/api/auth/login", {}, headers={"Origin": "http://localhost:5173"})
            qs_bad = {k: v[0] for k, v in parse_qs(urlparse(start_bad["authorize_url"]).query).items()}
            idp.override_alg = bad_alg
            idp.next_claims = {
                "sub": "sub-admin",
                "nonce": qs_bad["nonce"],
                "email": "admin@example.test",
                "email_verified": True,
            }
            code, _, hdrs = _req(port, "GET", f"/api/auth/callback?code=c&state={qs_bad['state']}")
            assert code == 302 and "error=" in hdrs["Location"]
        idp.override_alg = None

        # 4. Successful verified bootstrap admin login sets HttpOnly/Secure/SameSite cookie + redirects cleanly
        code, s2, _ = _req(port, "POST", "/api/auth/login", {"return_to": "/approvals"}, headers={"Origin": "http://localhost:5173"})
        qs2 = {k: v[0] for k, v in parse_qs(urlparse(s2["authorize_url"]).query).items()}
        idp.next_claims = {
            "sub": "sub-admin",
            "nonce": qs2["nonce"],
            "email": "admin@example.test",
            "email_verified": True,
            "name": "First Admin",
            "groups": ["IT Admins"],
        }
        code, _, hdrs = _req(port, "GET", f"/api/auth/callback?code=ok&state={qs2['state']}")
        assert code == 302 and hdrs["Location"] == "/approvals"
        set_cookie = hdrs["Set-Cookie"]
        assert "HttpOnly" in set_cookie and "Secure" in set_cookie and "SameSite=Lax" in set_cookie
        session_cookie = set_cookie.split(";", 1)[0]

        code, me, _ = _req(port, "GET", "/api/me", headers={"Cookie": session_cookie})
        assert code == 200 and me["email"] == "admin@example.test"
        assert set(me["roles"]) == {"admin", "operator"}
        csrf = me["csrf_token"]

        # 5. CSRF enforcement on cookie sessions (missing Origin, evil Origin, bad X-CSRF-Token)
        code, _, _ = _req(
            port, "POST", "/api/settings/access/users", {"email": "x@example.test"},
            headers={"Cookie": session_cookie},
        )
        assert code == 403
        code, _, _ = _req(
            port, "POST", "/api/settings/access/users", {"email": "x@example.test"},
            headers={"Cookie": session_cookie, "Origin": "https://evil.test", "X-CSRF-Token": csrf},
        )
        assert code == 403
        code, _, _ = _req(
            port, "POST", "/api/settings/access/users", {"email": "x@example.test"},
            headers={"Cookie": session_cookie, "Origin": "http://localhost:5173", "X-CSRF-Token": "wrong"},
        )
        assert code == 403

        # 6. Group leaving removes group role on next login while manual roles remain; fresh session ID issued
        code, s3, _ = _req(port, "POST", "/api/auth/login", {"return_to": "/"}, headers={"Origin": "http://localhost:5173"})
        qs3 = {k: v[0] for k, v in parse_qs(urlparse(s3["authorize_url"]).query).items()}
        idp.next_claims = {
            "sub": "sub-admin",
            "nonce": qs3["nonce"],
            "email": "renamed-admin@example.test",  # identified by (iss, sub), not email
            "email_verified": True,
            "groups": [],  # left IT Admins!
        }
        code, _, hdrs3 = _req(
            port, "GET", f"/api/auth/callback?code=ok2&state={qs3['state']}", headers={"Cookie": session_cookie}
        )
        assert code == 302
        new_cookie = hdrs3["Set-Cookie"].split(";", 1)[0]
        assert new_cookie != session_cookie  # rotated session id
        # Old session was revoked
        code, _, _ = _req(port, "GET", "/api/me", headers={"Cookie": session_cookie})
        assert code == 401
        code, me3, _ = _req(port, "GET", "/api/me", headers={"Cookie": new_cookie})
        assert code == 200 and me3["roles"] == ["admin"] and me3["email"] == "renamed-admin@example.test"

        # 7. Zero-role user sees "No access yet, ask an admin" and receives 403 on all data routes
        code, s4, _ = _req(port, "POST", "/api/auth/login", {}, headers={"Origin": "http://localhost:5173"})
        qs4 = {k: v[0] for k, v in parse_qs(urlparse(s4["authorize_url"]).query).items()}
        idp.next_claims = {"sub": "sub-new", "nonce": qs4["nonce"], "email": "new@example.test", "email_verified": True}
        code, _, hdrs4 = _req(port, "GET", f"/api/auth/callback?code=ok3&state={qs4['state']}")
        u4_cookie = hdrs4["Set-Cookie"].split(";", 1)[0]
        code, me4, _ = _req(port, "GET", "/api/me", headers={"Cookie": u4_cookie})
        assert code == 200 and me4["roles"] == []
        code, err4, _ = _req(port, "GET", "/api/targets", headers={"Cookie": u4_cookie})
        assert code == 403 and "No access yet, ask an admin" in err4["error"]

        # 8. Logout without IdP end_session_endpoint ends session and returns redirect_to=/login
        code, logout_res, hdrs_out = _req(
            port, "POST", "/api/auth/logout", {},
            headers={"Cookie": new_cookie, "Origin": "http://localhost:5173", "X-CSRF-Token": me3["csrf_token"]},
        )
        assert code == 200 and "Max-Age=0" in hdrs_out["Set-Cookie"]
        assert logout_res["redirect_to"] == "/login"
        code, _, _ = _req(port, "GET", "/api/me", headers={"Cookie": new_cookie})
        assert code == 401
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_allowed_domains_email_verified_and_google_hd(tmp_path, monkeypatch):
    idp = _MockIdP(issuer="https://accounts.google.com")
    monkeypatch.setenv("OIDC_ISSUER", idp.issuer)
    monkeypatch.setenv("OIDC_CLIENT_ID", "client-123")
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "secret-xyz")
    monkeypatch.setenv("OIDC_REDIRECT_URI", "http://localhost:5173/api/auth/callback")
    monkeypatch.setenv("OIDC_ALLOWED_DOMAINS", "alias.id")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "admin@alias.id")

    cfg = _make_cfg(tmp_path)
    reg = Registry(cfg, "slack-test")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(reg, oidc_client=idp.make_client()))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        def _run_cb(claims: dict) -> tuple[int, http.client.HTTPMessage]:
            code, start, _ = _req(
                port, "POST", "/api/auth/login", {"return_to": "/"},
                headers={"Origin": "http://localhost:5173"},
            )
            assert code == 200
            qs = {k: v[0] for k, v in parse_qs(urlparse(start["authorize_url"]).query).items()}
            idp.next_claims = {**claims, "nonce": qs["nonce"]}
            c, _, h = _req(port, "GET", f"/api/auth/callback?code=c&state={qs['state']}")
            return c, h

        # Missing email_verified claim -> refused
        _, h1 = _run_cb({"sub": "g1", "email": "admin@alias.id", "hd": "alias.id"})
        assert "error=" in h1["Location"] and "verified" in h1["Location"].lower()

        # Disallowed email domain -> refused
        _, h2 = _run_cb({"sub": "g2", "email": "user@other.com", "email_verified": True, "hd": "other.com"})
        assert "error=" in h2["Location"] and "not+allowed" in h2["Location"].lower()

        # Google missing 'hd' claim (consumer account) -> refused even with verified email
        _, h3 = _run_cb({"sub": "g3", "email": "admin@alias.id", "email_verified": True})
        assert "error=" in h3["Location"] and "hd" in h3["Location"].lower()

        # Google wrong 'hd' -> refused
        _, h4 = _run_cb({"sub": "g4", "email": "admin@alias.id", "email_verified": True, "hd": "gmail.com"})
        assert "error=" in h4["Location"] and "hd" in h4["Location"].lower()

        # Verified + allowed domain + matching Google 'hd' -> succeeds and bootstraps admin
        c5, h5 = _run_cb({"sub": "g5", "email": "admin@alias.id", "email_verified": True, "hd": "alias.id"})
        assert c5 == 302 and h5["Location"] == "/"
        cookie = h5["Set-Cookie"].split(";", 1)[0]
        code, me, _ = _req(port, "GET", "/api/me", headers={"Cookie": cookie})
        assert code == 200 and me["roles"] == ["admin"]
    finally:
        httpd.shutdown()
        httpd.server_close()
