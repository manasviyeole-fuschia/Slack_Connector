"""Key + Slack workspace email sign-in tests (mocked Slack only, zero writes to real workspace)."""
from __future__ import annotations

import http.client
import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import yaml

from api.server import Registry, _LoginRateLimiter, make_handler, validate_login_keys_from_env

ROOT = Path(__file__).resolve().parents[1]


def _seed_sim(sim_path: Path) -> None:
    sim = {
        "team_id": "T0SANDBOX",
        "users": [
            {
                "id": "U01OP",
                "team_id": "T0SANDBOX",
                "name": "sam",
                "real_name": "Sam Sandbox",
                "deleted": False,
                "is_bot": False,
                "is_restricted": False,
                "is_ultra_restricted": False,
                "profile": {"email": "sam@alias.id", "real_name": "Sam Sandbox"},
            },
            {
                "id": "U02OWN",
                "team_id": "T0SANDBOX",
                "name": "priya",
                "real_name": "Priya Owner",
                "deleted": False,
                "is_bot": False,
                "is_restricted": False,
                "is_ultra_restricted": False,
                "is_admin": True,
                "profile": {"email": "priya@alias.id", "real_name": "Priya Owner"},
            },
            {
                "id": "U03DEL",
                "team_id": "T0SANDBOX",
                "name": "gone",
                "real_name": "Deactivated User",
                "deleted": True,
                "is_bot": False,
                "is_restricted": False,
                "profile": {"email": "gone@alias.id", "real_name": "Deactivated User"},
            },
            {
                "id": "U04GUEST",
                "team_id": "T0SANDBOX",
                "name": "guest",
                "real_name": "Restricted Guest",
                "deleted": False,
                "is_bot": False,
                "is_restricted": True,
                "profile": {"email": "guest@alias.id", "real_name": "Restricted Guest"},
            },
            {
                "id": "U05BOT",
                "team_id": "T0SANDBOX",
                "name": "bot",
                "real_name": "Helper Bot",
                "deleted": False,
                "is_bot": True,
                "is_restricted": False,
                "profile": {"email": "bot@alias.id", "real_name": "Helper Bot"},
            },
            {
                "id": "U06EXT",
                "team_id": "T0SANDBOX",
                "name": "outsider",
                "real_name": "Outside Person",
                "deleted": False,
                "is_bot": False,
                "is_restricted": False,
                "profile": {"email": "outsider@gmail.com", "real_name": "Outside Person"},
            },
        ],
        "usergroups": [
            {
                "id": "S01FIN",
                "name": "Finance",
                "handle": "finance-team",
                "users": ["U01OP", "U02OWN"],
                "user_count": 2,
                "date_delete": 0,
            }
        ],
    }
    sim_path.write_text(json.dumps(sim), encoding="utf-8")


def _make_cfg(tmp_path: Path) -> Path:
    sim_path = tmp_path / "sim.json"
    _seed_sim(sim_path)
    cfg = {
        "state_dir": str(tmp_path / "state"),
        "policy": {"mode": "live", "limits": {"max_writes_per_hour": 50, "max_targets_per_action": 10}},
        "targets": {
            "slack-sandbox": {
                "connector": str(ROOT / "connectors" / "slack"),
                "settings": {
                    "team_id": "T0SANDBOX",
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


def test_equal_keys_conflict_and_missing_key_reporting(monkeypatch):
    monkeypatch.setenv("ACF_OPERATOR_KEY", "same-secret-123")
    monkeypatch.setenv("ACF_OWNER_KEY", "same-secret-123")
    monkeypatch.delenv("ACF_APPROVER_KEY", raising=False)
    res = validate_login_keys_from_env()
    assert res["conflict_error"] is not None
    assert "ACF_OPERATOR_KEY" in res["conflict_error"]

    monkeypatch.delenv("ACF_OWNER_KEY", raising=False)
    monkeypatch.setenv("ACF_APPROVER_KEY", "same-secret-123")
    res2 = validate_login_keys_from_env()
    assert res2["conflict_error"] is not None
    assert "ACF_APPROVER_KEY" in res2["conflict_error"]


def test_slack_member_lookup_role_from_key_rate_limit_and_no_self_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("ACF_OPERATOR_KEY", "op-key-alpha")
    monkeypatch.delenv("ACF_OWNER_KEY", raising=False)
    monkeypatch.setenv("ACF_APPROVER_KEY", "owner-key-beta")

    reg = Registry(_make_cfg(tmp_path), "slack-sandbox")
    limiter = _LoginRateLimiter(max_attempts=3, max_ip_attempts=10, window_seconds=120)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(reg, rate_limiter=limiter))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    origin_hdr = {"Origin": "http://localhost:5173"}
    try:
        # Reject non-@alias.id, missing, deleted, guest, bot accounts
        for bad_email, expected_status in (
            ("outsider@gmail.com", 403),
            ("missing@alias.id", 403),
            ("gone@alias.id", 403),
            ("guest@alias.id", 403),
            ("bot@alias.id", 403),
        ):
            st, _data, _ = _req(
                port,
                "POST",
                "/api/auth/login",
                {"email": bad_email, "access_key": "op-key-alpha"},
                headers=origin_hdr,
            )
            assert st == expected_status

        # Rate limit repeated bad keys for the same email
        for _ in range(3):
            st, _, _ = _req(
                port,
                "POST",
                "/api/auth/login",
                {"email": "sam@alias.id", "access_key": "wrong-key"},
                headers=origin_hdr,
            )
            assert st == 401
        st_lim, lim_data, lim_hdrs = _req(
            port,
            "POST",
            "/api/auth/login",
            {"email": "sam@alias.id", "access_key": "op-key-alpha"},
            headers=origin_hdr,
        )
        assert st_lim == 429
        assert lim_data["code"] == "rate_limited"
        assert lim_hdrs.get("Retry-After") is not None

        # Clear limiter directly and sign in as Sam (operator key) -> gets Slack display name + operator role
        limiter.reset("127.0.0.1", "sam@alias.id")
        st, d_op, h_op = _req(
            port,
            "POST",
            "/api/auth/login",
            {"email": "sam@alias.id", "access_key": "op-key-alpha"},
            headers=origin_hdr,
        )
        assert st == 200
        assert d_op["display_name"] == "Sam Sandbox"
        assert d_op["roles"] == ["operator", "viewer"]
        set_cookie = next(v for v in (h_op.get_all("Set-Cookie") or []) if "apppilot_session=" in v)
        assert "HttpOnly" in set_cookie and "SameSite=Lax" in set_cookie
        op_cookie = set_cookie.split(";", 1)[0]
        op_hdrs = {"Cookie": op_cookie, "X-CSRF-Token": d_op["csrf_token"], **origin_hdr}

        # Sam submits an approval-tier request as operator
        st, req_run, _ = _req(
            port,
            "POST",
            "/api/run",
            {
                "target": "slack-sandbox",
                "capability": "remove_from_group",
                "inputs": {"account": "priya@alias.id", "group": "finance-team"},
                "apply": True,
            },
            headers=op_hdrs,
        )
        assert st == 200 and req_run["status"] == "needs_approval"
        rid = req_run["approval_request"]

        # Same email (sam@alias.id) signs in again using the owner/approver key -> session has admin+approver...
        st, d_sam_owner, h_sam_owner = _req(
            port,
            "POST",
            "/api/auth/login",
            {"email": "sam@alias.id", "access_key": "owner-key-beta"},
            headers=origin_hdr,
        )
        assert st == 200
        assert set(d_sam_owner["roles"]) == {"admin", "approver", "viewer"}
        sam_owner_cookie = next(
            v.split(";", 1)[0] for v in (h_sam_owner.get_all("Set-Cookie") or []) if "apppilot_session=" in v
        )
        sam_owner_hdrs = {
            "Cookie": sam_owner_cookie,
            "X-CSRF-Token": d_sam_owner["csrf_token"],
            **origin_hdr,
        }

        # ...but Sam CANNOT approve his own request even in an owner-key session!
        st, self_app_err, _ = _req(port, "POST", f"/api/approvals/{rid}/approve", {}, headers=sam_owner_hdrs)
        assert st == 403 and "own request" in self_app_err["error"].lower()

        # Different person (priya@alias.id) signs in with owner key and approves -> succeeds, then Sam executes!
        st, d_priya, h_priya = _req(
            port,
            "POST",
            "/api/auth/login",
            {"email": "priya@alias.id", "access_key": "owner-key-beta"},
            headers=origin_hdr,
        )
        assert st == 200 and d_priya["display_name"] == "Priya Owner"
        priya_cookie = next(
            v.split(";", 1)[0] for v in (h_priya.get_all("Set-Cookie") or []) if "apppilot_session=" in v
        )
        priya_hdrs = {"Cookie": priya_cookie, "X-CSRF-Token": d_priya["csrf_token"], **origin_hdr}

        st, app_ok, _ = _req(port, "POST", f"/api/approvals/{rid}/approve", {}, headers=priya_hdrs)
        assert st == 200 and app_ok["complete"] is True

        # Re-login as Sam with operator key to execute
        st, d_op2, h_op2 = _req(
            port,
            "POST",
            "/api/auth/login",
            {"email": "sam@alias.id", "access_key": "op-key-alpha"},
            headers=origin_hdr,
        )
        assert st == 200
        op2_cookie = next(
            v.split(";", 1)[0] for v in (h_op2.get_all("Set-Cookie") or []) if "apppilot_session=" in v
        )
        op2_hdrs = {"Cookie": op2_cookie, "X-CSRF-Token": d_op2["csrf_token"], **origin_hdr}

        st, exec_ok, _ = _req(port, "POST", f"/api/approvals/{rid}/execute", {}, headers=op2_hdrs)
        assert st == 200 and exec_ok["status"] == "applied"
    finally:
        srv.shutdown()
        srv.server_close()
