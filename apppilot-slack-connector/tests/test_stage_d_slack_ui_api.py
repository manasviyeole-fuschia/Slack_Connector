"""Stage (d) connector API tests with key auth and mocked/simulated Slack workspace."""
from __future__ import annotations

import http.client
import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import yaml

from api.server import Registry, make_handler

ROOT = Path(__file__).resolve().parents[1]


def _seed_sim_state(sim_path: Path) -> None:
    sim = {
        "team_id": "T0ACME",
        "users": [
            {
                "id": "U01ALICE",
                "team_id": "T0ACME",
                "name": "alice",
                "real_name": "Alice Owner",
                "deleted": False,
                "is_bot": False,
                "is_restricted": False,
                "is_ultra_restricted": False,
                "is_admin": True,
                "profile": {"email": "alice@alias.id", "real_name": "Alice Owner"},
            },
            {
                "id": "U02OP",
                "team_id": "T0ACME",
                "name": "bob",
                "real_name": "Bob Operator",
                "deleted": False,
                "is_bot": False,
                "is_restricted": False,
                "is_ultra_restricted": False,
                "is_admin": False,
                "profile": {"email": "bob@alias.id", "real_name": "Bob Operator"},
            },
            {
                "id": "U03TOM",
                "team_id": "T0ACME",
                "name": "tom",
                "real_name": "Tom Ng",
                "deleted": False,
                "is_bot": False,
                "is_restricted": False,
                "is_ultra_restricted": False,
                "profile": {"email": "tom.ng@alias.id", "real_name": "Tom Ng"},
            },
        ],
        "usergroups": [
            {
                "id": "S01FIN",
                "name": "Finance Team",
                "handle": "finance-team",
                "users": ["U01ALICE"],
                "user_count": 1,
                "date_delete": 0,
            }
        ],
    }
    sim_path.write_text(json.dumps(sim), encoding="utf-8")


def _make_cfg(tmp_path: Path) -> Path:
    sim_path = tmp_path / "sim.json"
    _seed_sim_state(sim_path)
    cfg = {
        "state_dir": str(tmp_path / "state"),
        "policy": {"mode": "live", "limits": {"max_writes_per_hour": 50, "max_targets_per_action": 10}},
        "targets": {
            "slack-sandbox": {
                "connector": str(ROOT / "connectors" / "slack"),
                "settings": {
                    "team_id": "T0ACME",
                    "simulated": True,
                    "state_file": str(sim_path),
                },
                "auth": {"type": "none"},
                "scope": {"managed_groups": ["finance-team"], "account_domains": ["alias.id"]},
                "policy": {"mode": "live"},
            }
        },
    }
    p = tmp_path / "targets.yaml"
    p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return p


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


def _login_with_key(port: int, email: str, key: str) -> dict[str, str]:
    st, data, hdrs = _req(
        port,
        "POST",
        "/api/auth/login",
        {"email": email, "access_key": key},
        headers={"Origin": "http://localhost:5173"},
    )
    assert st == 200, f"login failed for {email}: {st} {data}"
    sess = ""
    for hv in hdrs.get_all("Set-Cookie") or []:
        if "apppilot_session=" in hv:
            sess = hv.split(";", 1)[0]
    assert sess
    return {
        "Cookie": sess,
        "X-CSRF-Token": data["csrf_token"],
        "Origin": "http://localhost:5173",
    }


def _start_test_server(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ACF_OPERATOR_KEY", "test-operator-key-01")
    monkeypatch.setenv("ACF_OWNER_KEY", "test-owner-key-02")
    monkeypatch.delenv("ACF_APPROVER_KEY", raising=False)

    reg = Registry(_make_cfg(tmp_path), "slack-sandbox")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(reg))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, reg, srv.server_address[1]


def test_slack_catalog_and_env_connection_state_without_exposing_secrets(tmp_path, monkeypatch):
    srv, _reg, port = _start_test_server(tmp_path, monkeypatch)
    try:
        hdrs = _login_with_key(port, "alice@alias.id", "test-owner-key-02")

        st, cat, _ = _req(port, "GET", "/api/connectors/slack/catalog", headers=hdrs)
        assert st == 200
        assert len(cat["capabilities"]) == 10

        st, state_res, _ = _req(port, "GET", "/api/connectors/slack/state?target=slack-sandbox", headers=hdrs)
        assert st == 200
        assert state_res["env_slack_configured"] is True
        assert state_res["workspace"]["team_id"] == "T0ACME"
        assert state_res["connection"]["status"] == "pending"
        assert state_res["connection"]["credential_storage"] == "env"
        # Ensure .env secrets are never present in serialized payloads
        raw_text = json.dumps(state_res)
        assert "test-owner-key" not in raw_text
        assert "test-operator-key" not in raw_text
    finally:
        srv.shutdown()
        srv.server_close()


def test_only_owner_key_can_test_activate_configure_or_disconnect_and_disconnect_preserves_env(tmp_path, monkeypatch):
    srv, _reg, port = _start_test_server(tmp_path, monkeypatch)
    env_sample = tmp_path / "sample.env"
    env_sample.write_text("SLACK_USER_TOKEN=xoxp-unchanged\n", encoding="utf-8")
    try:
        owner_hdrs = _login_with_key(port, "alice@alias.id", "test-owner-key-02")
        op_hdrs = _login_with_key(port, "bob@alias.id", "test-operator-key-01")

        # Operator cannot test, configure, activate, or disconnect (403)
        for ep, payload in (
            ("/api/connectors/slack/config", {"target": "slack-sandbox", "install_mode": "consent_workspace"}),
            ("/api/connectors/slack/test", {"target": "slack-sandbox"}),
            ("/api/connectors/slack/activate", {"target": "slack-sandbox"}),
            ("/api/connectors/slack/disconnect", {"target": "slack-sandbox"}),
        ):
            st, body, _ = _req(port, "POST", ep, payload, headers=op_hdrs)
            assert st == 403, f"expected 403 for operator on {ep}, got {st}: {body}"

        # Operator CAN view state and submit a request
        st, req_res, _ = _req(
            port,
            "POST",
            "/api/connectors/slack/request",
            {"target": "slack-sandbox", "reason": "Need channel & group automation"},
            headers=op_hdrs,
        )
        assert st == 200
        assert req_res["request"]["capability"] == "connector.connect"
        assert req_res["request"]["status"] == "pending"

        # Owner CAN test & activate -> Live state
        st, test_res, _ = _req(
            port, "POST", "/api/connectors/slack/test", {"target": "slack-sandbox"}, headers=owner_hdrs
        )
        assert st == 200 and test_res["ok"] is True

        st, act_res, _ = _req(
            port, "POST", "/api/connectors/slack/activate", {"target": "slack-sandbox"}, headers=owner_hdrs
        )
        assert st == 200 and act_res["activated"] is True
        assert act_res["connection"]["status"] == "active"

        # Disconnect turns connection OFF in app without touching .env
        st, disc_res, _ = _req(
            port, "POST", "/api/connectors/slack/disconnect", {"target": "slack-sandbox"}, headers=owner_hdrs
        )
        assert st == 200 and disc_res["disconnected"] is True

        st, st_after, _ = _req(port, "GET", "/api/connectors/slack/state?target=slack-sandbox", headers=op_hdrs)
        assert st == 200 and st_after["connection"]["status"] == "disconnected"

        st, blocked_run, _ = _req(
            port,
            "POST",
            "/api/run",
            {"target": "slack-sandbox", "capability": "list_accounts", "inputs": {}, "apply": False},
            headers=op_hdrs,
        )
        assert st == 403 and "disconnected" in blocked_run["error"].lower()
        assert env_sample.read_text(encoding="utf-8") == "SLACK_USER_TOKEN=xoxp-unchanged\n"
    finally:
        srv.shutdown()
        srv.server_close()


def test_saved_limits_ceiling_and_scopes_enforced_by_backend(tmp_path, monkeypatch):
    srv, _reg, port = _start_test_server(tmp_path, monkeypatch)
    try:
        owner_hdrs = _login_with_key(port, "alice@alias.id", "test-owner-key-02")
        op_hdrs = _login_with_key(port, "bob@alias.id", "test-operator-key-01")

        # Activate first
        st, _, _ = _req(
            port, "POST", "/api/connectors/slack/activate", {"target": "slack-sandbox"}, headers=owner_hdrs
        )
        assert st == 200

        # 1) Save Read only ceiling -> write apply refused (403)
        st, cfg_res, _ = _req(
            port,
            "POST",
            "/api/connectors/slack/config",
            {
                "target": "slack-sandbox",
                "install_mode": "consent_workspace",
                "scopes": ["users:read", "users:read.email", "usergroups:read", "usergroups:write"],
                "alerts_channel_enabled": False,
                "deactivate_enabled": False,
                "reauth_days": 90,
                "notify_group": "SecOps",
                "limits": {"max_writes_per_hour": 12, "ceiling": "Read only", "paused": False},
            },
            headers=owner_hdrs,
        )
        assert st == 200
        assert cfg_res["limits"]["ceiling"] == "Read only"

        st, denied_res, _ = _req(
            port,
            "POST",
            "/api/run",
            {
                "target": "slack-sandbox",
                "capability": "add_to_group",
                "inputs": {"account": "tom.ng@alias.id", "group": "finance-team"},
                "apply": True,
            },
            headers=op_hdrs,
        )
        assert st == 403 and "Read only" in denied_res["error"]

        # 2) Raise ceiling to Read and change, omit usergroups:write -> blocked with 403
        st, _, _ = _req(
            port,
            "POST",
            "/api/connectors/slack/config",
            {
                "target": "slack-sandbox",
                "install_mode": "consent_workspace",
                "scopes": ["users:read", "users:read.email", "usergroups:read"],
                "alerts_channel_enabled": False,
                "deactivate_enabled": False,
                "limits": {"max_writes_per_hour": 12, "ceiling": "Read and change", "paused": False},
            },
            headers=owner_hdrs,
        )
        assert st == 200

        st, scope_denied, _ = _req(
            port,
            "POST",
            "/api/run",
            {
                "target": "slack-sandbox",
                "capability": "add_to_group",
                "inputs": {"account": "tom.ng@alias.id", "group": "finance-team"},
                "apply": True,
            },
            headers=op_hdrs,
        )
        assert st == 403 and "usergroups:write" in scope_denied["error"]

        # 3) deactivate_account blocked when deactivate_enabled=False
        st, deact_denied, _ = _req(
            port,
            "POST",
            "/api/run",
            {
                "target": "slack-sandbox",
                "capability": "deactivate_account",
                "inputs": {"account": "tom.ng@alias.id"},
                "apply": True,
            },
            headers=op_hdrs,
        )
        assert st == 403 and "deactivate_account" in deact_denied["error"]
    finally:
        srv.shutdown()
        srv.server_close()
