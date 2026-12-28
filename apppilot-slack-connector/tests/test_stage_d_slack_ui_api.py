"""Stage (d) tests: Slack catalog, OAuth config gates, role enforcement, limits & scope guards."""
from __future__ import annotations

import http.client
import json
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import httpx
import jwt
import yaml
from cryptography.hazmat.primitives.asymmetric import rsa

from api.auth import OIDCClient
from api.server import Registry, make_handler

ROOT = Path(__file__).resolve().parents[1]


def _make_cfg(tmp_path: Path) -> Path:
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


_SHARED_RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class _StubIdP:
    def __init__(self, issuer: str = "https://idp.example.test/oauth2/default"):
        self.issuer = issuer
        self.private_key = _SHARED_RSA_KEY
        self.public_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.private_key.public_key()))
        self.public_jwk["kid"] = "k1"
        self.public_jwk["use"] = "sig"
        self.next_claims: dict = {}

    def make_client(self) -> OIDCClient:
        def handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if u == f"{self.issuer}/.well-known/openid-configuration":
                return httpx.Response(200, json={
                    "issuer": self.issuer,
                    "authorization_endpoint": f"{self.issuer}/v1/authorize",
                    "token_endpoint": f"{self.issuer}/v1/token",
                    "jwks_uri": f"{self.issuer}/v1/keys",
                })
            if u == f"{self.issuer}/v1/keys":
                return httpx.Response(200, json={"keys": [self.public_jwk]})
            if u == f"{self.issuer}/v1/token":
                now = int(time.time())
                claims = {
                    "iss": self.issuer,
                    "aud": "client-123",
                    "iat": now,
                    "exp": now + 300,
                    **self.next_claims,
                }
                tok = jwt.encode(claims, self.private_key, algorithm="RS256", headers={"kid": "k1"})
                return httpx.Response(200, json={"access_token": "at-mock", "id_token": tok})
            return httpx.Response(404)

        return OIDCClient(http_client=httpx.Client(transport=httpx.MockTransport(handler)))


def _req(
    port: int,
    method: str,
    path: str,
    body: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict, http.client.HTTPMessage]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    conn.request(method, path, body=data, headers=hdrs)
    resp = conn.getresponse()
    raw = resp.read().decode("utf-8")
    conn.close()
    return resp.status, (json.loads(raw) if raw else {}), resp.headers


def _login_user(port: int, idp: _StubIdP, sub: str, email: str, name: str) -> tuple[str, str]:
    idp.next_claims = {
        "sub": sub,
        "email": email,
        "email_verified": True,
        "name": name,
        "nonce": "",
    }
    st, data, _ = _req(
        port,
        "POST",
        "/api/auth/login",
        {"return_to": "/"},
        headers={"Origin": "http://localhost:5173"},
    )
    assert st == 200
    auth_url = urlparse(data["authorize_url"])
    from urllib.parse import parse_qs

    q = parse_qs(auth_url.query)
    state = q["state"][0]
    idp.next_claims["nonce"] = q["nonce"][0]

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", f"/api/auth/callback?code=code-{sub}&state={state}")
    resp = conn.getresponse()
    resp.read()
    conn.close()
    assert resp.status == 302
    cookies: dict[str, str] = {}
    for hdr_val in resp.headers.get_all("Set-Cookie") or []:
        pair = hdr_val.split(";", 1)[0]
        if "=" in pair:
            k, v = pair.split("=", 1)
            cookies[k.strip()] = v.strip()
    cookie_hdr = f"apppilot_session={cookies['apppilot_session']}"
    _st_me, me_data, _ = _req(port, "GET", "/api/me", headers={"Cookie": cookie_hdr})
    return cookie_hdr, me_data["csrf_token"]


def _start_test_server(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OIDC_ISSUER", "https://idp.example.test/oauth2/default")
    monkeypatch.setenv("OIDC_CLIENT_ID", "client-123")
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "sec-123")
    monkeypatch.setenv("OIDC_REDIRECT_URI", "http://localhost:5173/api/auth/callback")
    monkeypatch.setenv("OIDC_ALLOWED_DOMAINS", "acme.example")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "admin@acme.example")
    monkeypatch.delenv("SLACK_CLIENT_ID", raising=False)
    monkeypatch.delenv("SLACK_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("SLACK_REDIRECT_URI", raising=False)
    monkeypatch.setenv("SLACK_USER_TOKEN", "xoxp-should-not-count-as-oauth")
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-should-not-count-as-oauth")

    idp = _StubIdP()
    reg = Registry(_make_cfg(tmp_path), "slack-test")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(reg, oidc_client=idp.make_client()))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, reg, idp, srv.server_address[1]


def test_slack_catalog_and_unconfigured_oauth_ignores_env_tokens(tmp_path, monkeypatch):
    srv, _reg, idp, port = _start_test_server(tmp_path, monkeypatch)
    try:
        cookie, csrf = _login_user(port, idp, "sub-admin", "admin@acme.example", "Alice Admin")
        hdrs = {"Cookie": cookie, "X-CSRF-Token": csrf, "Origin": "http://localhost:5173"}

        st, cat, _ = _req(port, "GET", "/api/connectors/slack/catalog", headers=hdrs)
        assert st == 200
        cap_names = [c["capability"] for c in cat["capabilities"]]
        assert len(cap_names) == 10
        assert set(cap_names) == {
            "list_accounts",
            "get_account",
            "list_privileged_accounts",
            "list_groups",
            "list_group_members",
            "list_account_groups",
            "add_to_group",
            "remove_from_group",
            "deactivate_account",
            "reactivate_account",
        }

        st, state_res, _ = _req(port, "GET", "/api/connectors/slack/state?target=slack-test", headers=hdrs)
        assert st == 200
        assert state_res["oauth_config"]["configured"] is False
        assert state_res["oauth_config"]["missing"] == [
            "SLACK_CLIENT_ID",
            "SLACK_CLIENT_SECRET",
            "SLACK_REDIRECT_URI",
        ]
        # Env SLACK_USER_TOKEN / SLACK_BOT_TOKEN must NEVER count as an OAuth connection
        assert state_res["connection"] is None
    finally:
        srv.shutdown()


def test_non_admin_cannot_configure_test_activate_or_disconnect_but_can_request(tmp_path, monkeypatch):
    srv, reg, idp, port = _start_test_server(tmp_path, monkeypatch)
    try:
        admin_cookie, admin_csrf = _login_user(port, idp, "sub-admin", "admin@acme.example", "Alice Admin")
        op_cookie, op_csrf = _login_user(port, idp, "sub-op", "op@acme.example", "Sam Operator")
        op_user = next((u for u in reg.db.list_users("default") if u["email"] == "op@acme.example"), None)
        assert op_user is not None
        reg.db.set_user_roles("default", op_user["id"], ["operator", "viewer"], assigned_by="admin@acme.example")

        op_hdrs = {"Cookie": op_cookie, "X-CSRF-Token": op_csrf, "Origin": "http://localhost:5173"}
        admin_hdrs = {"Cookie": admin_cookie, "X-CSRF-Token": admin_csrf, "Origin": "http://localhost:5173"}

        for ep, payload in (
            ("/api/connectors/slack/config", {"target": "slack-test", "install_mode": "consent_workspace"}),
            ("/api/connectors/slack/test", {"target": "slack-test"}),
            ("/api/connectors/slack/activate", {"target": "slack-test"}),
            ("/api/connectors/slack/disconnect", {"target": "slack-test"}),
        ):
            st, body, _ = _req(port, "POST", ep, payload, headers=op_hdrs)
            assert st == 403, f"expected 403 for operator on {ep}, got {st}: {body}"

        # When zero approvers exist, connector request is refused with clear guidance
        st, no_appr_res, _ = _req(
            port,
            "POST",
            "/api/connectors/slack/request",
            {"target": "slack-test", "reason": "Need channel & group automation"},
            headers=op_hdrs,
        )
        assert st == 403
        assert "approver" in no_appr_res["error"].lower()

        # Assign approver role to admin, then operator's connector request succeeds
        admin_user = next((u for u in reg.db.list_users("default") if u["email"] == "admin@acme.example"), None)
        assert admin_user is not None
        reg.db.set_user_roles("default", admin_user["id"], ["admin", "approver"], assigned_by="admin@acme.example")

        st, req_res, _ = _req(
            port,
            "POST",
            "/api/connectors/slack/request",
            {"target": "slack-test", "reason": "Need channel & group automation"},
            headers=op_hdrs,
        )
        assert st == 200
        assert req_res["request"]["capability"] == "connector.connect"
        assert req_res["request"]["status"] == "pending"

        st, state_res, _ = _req(port, "GET", "/api/connectors/slack/state?target=slack-test", headers=admin_hdrs)
        assert st == 200
        assert len(state_res["pending_connector_requests"]) == 1
    finally:
        srv.shutdown()


def test_saved_limits_ceiling_and_scopes_enforced_by_backend(tmp_path, monkeypatch):
    srv, reg, idp, port = _start_test_server(tmp_path, monkeypatch)
    try:
        admin_cookie, admin_csrf = _login_user(port, idp, "sub-admin", "admin@acme.example", "Alice Admin")
        op_cookie, op_csrf = _login_user(port, idp, "sub-op", "op@acme.example", "Sam Operator")
        op_user = next((u for u in reg.db.list_users("default") if u["email"] == "op@acme.example"), None)
        assert op_user is not None
        reg.db.set_user_roles("default", op_user["id"], ["operator", "viewer"], assigned_by="admin@acme.example")
        admin_user = next((u for u in reg.db.list_users("default") if u["email"] == "admin@acme.example"), None)
        assert admin_user is not None
        reg.db.set_user_roles("default", admin_user["id"], ["admin", "approver"], assigned_by="admin@acme.example")

        admin_hdrs = {"Cookie": admin_cookie, "X-CSRF-Token": admin_csrf, "Origin": "http://localhost:5173"}
        op_hdrs = {"Cookie": op_cookie, "X-CSRF-Token": op_csrf, "Origin": "http://localhost:5173"}

        # 1) Save Read only ceiling -> write apply must be refused with 403
        st, cfg_res, _ = _req(
            port,
            "POST",
            "/api/connectors/slack/config",
            {
                "target": "slack-test",
                "install_mode": "consent_workspace",
                "scopes": ["users:read", "users:read.email", "usergroups:read", "usergroups:write"],
                "alerts_channel_enabled": False,
                "deactivate_enabled": False,
                "reauth_days": 90,
                "notify_group": "SecOps",
                "limits": {"max_writes_per_hour": 12, "ceiling": "Read only", "paused": False},
            },
            headers=admin_hdrs,
        )
        assert st == 200
        assert cfg_res["limits"]["ceiling"] == "Read only"
        assert cfg_res["limits"]["max_writes_per_hour"] == 12
        assert cfg_res["connection"]["reauth_days"] == 90
        assert cfg_res["connection"]["notify_group"] == "SecOps"

        st, denied_res, _ = _req(
            port,
            "POST",
            "/api/run",
            {
                "target": "slack-test",
                "capability": "add_to_group",
                "inputs": {"account": "tom.ng@acme.example", "group": "finance-team"},
                "apply": True,
            },
            headers=op_hdrs,
        )
        assert st == 403
        assert "Read only" in denied_res["error"]

        # 2) Raise ceiling to Read and change, but omit usergroups:write scope -> blocked with 403
        st, _cfg2, _ = _req(
            port,
            "POST",
            "/api/connectors/slack/config",
            {
                "target": "slack-test",
                "install_mode": "consent_workspace",
                "scopes": ["users:read", "users:read.email", "usergroups:read"],
                "alerts_channel_enabled": False,
                "deactivate_enabled": False,
                "limits": {"max_writes_per_hour": 12, "ceiling": "Read and change", "paused": False},
            },
            headers=admin_hdrs,
        )
        assert st == 200

        st, scope_denied, _ = _req(
            port,
            "POST",
            "/api/run",
            {
                "target": "slack-test",
                "capability": "add_to_group",
                "inputs": {"account": "tom.ng@acme.example", "group": "finance-team"},
                "apply": True,
            },
            headers=op_hdrs,
        )
        assert st == 403
        assert "usergroups:write" in scope_denied["error"]

        # 3) deactivate_account disabled when deactivate_enabled=False -> blocked with 403
        st, deact_denied, _ = _req(
            port,
            "POST",
            "/api/run",
            {
                "target": "slack-test",
                "capability": "deactivate_account",
                "inputs": {"account": "li.wei@acme.example"},
                "apply": True,
            },
            headers=op_hdrs,
        )
        assert st == 403
        assert "deactivate_account" in deact_denied["error"]

        # 4) Activate fails with unauthenticated when no OAuth token is saved; Test reports missing oauth_config & token
        st, test_res, _ = _req(port, "POST", "/api/connectors/slack/test", {"target": "slack-test"}, headers=admin_hdrs)
        assert st == 200
        assert test_res["ok"] is False
        assert len(test_res["steps"]) == 2

        st, act_res, _ = _req(
            port,
            "POST",
            "/api/connectors/slack/activate",
            {"target": "slack-test"},
            headers=admin_hdrs,
        )
        assert st == 400
        assert act_res["code"] == "unauthenticated"

        # 5) Disconnect marks disconnected and writes audit event
        st, disc_res, _ = _req(
            port,
            "POST",
            "/api/connectors/slack/disconnect",
            {"target": "slack-test"},
            headers=admin_hdrs,
        )
        assert st == 200
        assert disc_res["disconnected"] is True
    finally:
        srv.shutdown()
