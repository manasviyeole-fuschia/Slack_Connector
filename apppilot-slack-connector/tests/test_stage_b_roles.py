"""Stage (b) tests: DB roles, bootstrap admin, service tokens, approvals, Slack handler, localhost auth."""
from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from acf.errors import ACFError, PolicyDenied
from api.db import AppDatabase
from api.security import (
    SESSION_COOKIE_NAME,
    TokenCipher,
    ensure_localhost,
    generate_session_token,
    verify_slack_signature,
)
from api.server import Registry, make_handler
from api.slack_approvals import handle_slack_approval_action

ROOT = Path(__file__).resolve().parents[1]


def _make_target_cfg(tmp_path: Path) -> Path:
    import yaml

    cfg = {
        "state_dir": str(tmp_path / "state"),
        "policy": {
            "mode": "live",
            "limits": {"max_writes_per_hour": 50, "max_targets_per_action": 10},
            "protected": {"names": ["admins"], "patterns": ["admin@*"]},
        },
        "targets": {
            "slack-test": {
                "connector": str(ROOT / "connectors" / "slack"),
                "settings": {
                    "team_id": "T0ACME",
                    "simulated": True,
                    "state_file": str(tmp_path / "sim.json"),
                },
                "auth": {"type": "none"},
                "scope": {
                    "managed_groups": ["finance-team", "oncall"],
                    "account_domains": ["acme.example"],
                },
                "policy": {"mode": "live"},
            }
        },
    }
    p = tmp_path / "targets.yaml"
    p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return p


def _start_test_server(cfg: Path) -> tuple[ThreadingHTTPServer, Registry, int]:
    reg = Registry(cfg, "slack-test")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(reg))
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, reg, httpd.server_address[1]


def _http(port: int, method: str, path: str, body: dict | None = None,
          headers: dict[str, str] | None = None) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    hdrs = dict(headers or {})
    raw = None
    if body is not None:
        raw = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    conn.request(method, path, body=raw, headers=hdrs)
    resp = conn.getresponse()
    data = json.loads(resp.read().decode("utf-8"))
    conn.close()
    return resp.status, data


def test_localhost_guard_rejects_external_hosts():
    assert ensure_localhost("127.0.0.1") == "127.0.0.1"
    assert ensure_localhost("localhost") == "localhost"
    assert ensure_localhost("::1") == "::1"
    with pytest.raises(ValueError, match="non-localhost"):
        ensure_localhost("0.0.0.0")  # noqa: S104
    with pytest.raises(ValueError, match="non-localhost"):
        ensure_localhost("192.168.1.50")


def test_bootstrap_admin_and_last_admin_protection(tmp_path):
    db = AppDatabase(tmp_path / "app.sqlite")
    # Non-matching email does not get admin
    u_other = db.bootstrap_first_admin_if_needed(
        "default", "user1@example.test", "User One", bootstrap_email="first-admin@example.test"
    )
    assert u_other["roles"] == []

    # Matching email gets admin when zero admins exist
    u_admin = db.bootstrap_first_admin_if_needed(
        "default", "first-admin@example.test", "First Admin", bootstrap_email="first-admin@example.test"
    )
    assert u_admin["roles"] == ["admin"]

    # Removing the last admin is refused
    with pytest.raises(PolicyDenied, match="last admin"):
        db.set_user_roles("default", u_admin["id"], ["operator"])

    # Another matching call after admin already exists will not auto-grant admin to a third party
    db.set_user_roles("default", u_other["id"], ["admin", "operator"])
    db.set_user_roles("default", u_admin["id"], ["viewer"])
    assert db.get_user(u_admin["id"])["roles"] == ["viewer"]


def test_service_tokens_hashed_scoped_revocable_and_cannot_approve(tmp_path):
    db = AppDatabase(tmp_path / "app.sqlite")
    with pytest.raises(PolicyDenied, match="may never hold scope"):
        db.create_service_token("default", "bad-bot", ["approve"])
    with pytest.raises(PolicyDenied, match="may never hold scope"):
        db.create_service_token("default", "bad-bot2", ["deny"])

    rec, raw = db.create_service_token("default", "ci-sync", ["read", "run:operator"])
    assert raw.startswith("ap_svc_")
    # Raw token is not stored in SQLite
    db_text = (tmp_path / "app.sqlite").read_bytes()
    assert raw.encode("utf-8") not in db_text

    verified = db.verify_service_token(raw)
    assert verified is not None and verified["name"] == "ci-sync"

    db.revoke_service_token("default", rec["id"])
    assert db.verify_service_token(raw) is None


def test_approval_lifecycle_roles_and_self_approval_toggle(tmp_path):
    cfg = _make_target_cfg(tmp_path)
    httpd, reg, port = _start_test_server(cfg)
    try:
        db = reg.db
        op_user = db.create_or_update_user("default", "op@example.test", "Operator User", roles=["operator"])
        ap_user = db.create_or_update_user("default", "ap@example.test", "Approver User", roles=["approver"])
        admin_user = db.create_or_update_user("default", "adm@example.test", "Admin User", roles=["admin"])

        op_raw, op_hash = generate_session_token()
        ap_raw, ap_hash = generate_session_token()
        adm_raw, adm_hash = generate_session_token()
        db.create_session("default", op_user["id"], op_hash, csrf_token="csrf-op")
        db.create_session("default", ap_user["id"], ap_hash, csrf_token="csrf-ap")
        db.create_session("default", admin_user["id"], adm_hash, csrf_token="csrf-adm")

        op_hdr = {
            "Cookie": f"{SESSION_COOKIE_NAME}={op_raw}",
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": "csrf-op",
        }
        ap_hdr = {
            "Cookie": f"{SESSION_COOKIE_NAME}={ap_raw}",
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": "csrf-ap",
        }
        adm_hdr = {
            "Cookie": f"{SESSION_COOKIE_NAME}={adm_raw}",
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": "csrf-adm",
        }

        # 1. Unauthenticated requests are rejected with 401
        code, payload = _http(port, "GET", "/api/me")
        assert code == 401 and payload["code"] == "unauthenticated"
        code, _ = _http(port, "POST", "/api/run", {"capability": "list_accounts", "apply": False})
        assert code == 401

        # 2. Legacy X-API-Key header is ignored / rejected
        code, _ = _http(port, "GET", "/api/me", headers={"X-API-Key": "anything"})
        assert code == 401

        # 3. Operator creates approval-tier request
        code, res = _http(
            port, "POST", "/api/run",
            {"capability": "deactivate_account", "inputs": {"account": "li.wei@acme.example"}, "apply": True},
            headers=op_hdr,
        )
        assert code == 200 and res["status"] == "needs_approval"
        rid = res["approval_request"]

        # 4. Operator cannot approve
        code, err = _http(port, "POST", f"/api/approvals/{rid}/approve", {}, headers=op_hdr)
        assert code == 403

        # 5. Service token cannot approve
        _, svc_raw = db.create_service_token("default", "automation-runner", ["read", "run:operator"])
        code, err = _http(
            port, "POST", f"/api/approvals/{rid}/approve", {},
            headers={"Authorization": f"Bearer {svc_raw}"},
        )
        assert code == 403

        # Service token runs under its own token name in audit
        code, run_res = _http(
            port, "POST", "/api/run",
            {
                "capability": "add_to_group",
                "inputs": {"account": "tom.ng@acme.example", "group": "finance-team"},
                "apply": True,
                "requester": "spoofed-name",
            },
            headers={"Authorization": f"Bearer {svc_raw}"},
        )
        assert code == 200 and run_res["status"] == "applied"
        events = db.list_audit_events("default", target="slack-test", limit=5)
        assert events[0]["actor"] == "automation-runner"

        # 6. Approver approves cleanly, token is NEVER returned to client
        code, ap_res = _http(port, "POST", f"/api/approvals/{rid}/approve", {}, headers=ap_hdr)
        assert code == 200 and ap_res["token"] is None and ap_res["complete"] is True

        # 7. Requester executes approved request
        code, exec_res = _http(port, "POST", f"/api/approvals/{rid}/execute", {}, headers=op_hdr)
        assert code == 200 and exec_res["status"] == "applied"

        # 8. Self-approval blocked when requester holds BOTH operator and approver and setting is ON
        both_user = db.create_or_update_user(
            "default", "both@example.test", "Both Roles", roles=["operator", "approver"]
        )
        both_raw, both_hash = generate_session_token()
        db.create_session("default", both_user["id"], both_hash, csrf_token="csrf-both")
        both_hdr = {
            "Cookie": f"{SESSION_COOKIE_NAME}={both_raw}",
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": "csrf-both",
        }

        code, res2 = _http(
            port, "POST", "/api/run",
            {"capability": "reactivate_account", "inputs": {"account": "li.wei@acme.example"}, "apply": True},
            headers=both_hdr,
        )
        assert code == 200 and res2["status"] == "needs_approval"
        rid2 = res2["approval_request"]

        code, err2 = _http(port, "POST", f"/api/approvals/{rid2}/approve", {}, headers=both_hdr)
        assert code == 403 and "own request" in err2["error"]

        # 9. Admin turns off requester_cannot_approve_own -> self-approval succeeds
        code, updated_org = _http(
            port, "PATCH", "/api/settings/access", {"requester_cannot_approve_own": False}, headers=adm_hdr
        )
        assert code == 200 and updated_org["requester_cannot_approve_own"] is False
        code, ap2 = _http(port, "POST", f"/api/approvals/{rid2}/approve", {}, headers=both_hdr)
        assert code == 200 and ap2["complete"] is True

        # 10. Non-approvers cannot leave an approval request queued when 0 approvers exist
        db.set_user_roles("default", ap_user["id"], ["viewer"])
        db.set_user_roles("default", both_user["id"], ["operator"])
        code, no_ap = _http(
            port, "POST", "/api/run",
            {"capability": "deactivate_account", "inputs": {"account": "tom.ng@acme.example"}, "apply": True},
            headers=op_hdr,
        )
        assert code == 403 and "approver role" in no_ap["error"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_legacy_open_approvals_migration_clears_old_decisions(tmp_path):
    state_dir = tmp_path / "state"
    tdir = state_dir / "slack-lab"
    tdir.mkdir(parents=True)
    legacy = {
        "open_with_old_decision": {
            "capability": "remove_from_group",
            "plan_hash": "hash1",
            "requester": "legacy.requester",
            "summary": "remove test user",
            "created": 1700000000.0,
            "approvers": ["legacy.approver"],
            "token_sha": "deadbeef" * 8,
            "used": False,
        },
        "already_used": {
            "capability": "deactivate_account",
            "plan_hash": "hash2",
            "requester": "legacy.requester",
            "summary": "already done",
            "created": 1699999000.0,
            "approvers": ["legacy.approver"],
            "token_sha": "cafebabe" * 8,
            "used": True,
        },
    }
    ap_file = tdir / "approvals.json"
    ap_file.write_text(json.dumps(legacy), encoding="utf-8")

    db = AppDatabase(state_dir / "apppilot.sqlite")
    migrated = db.migrate_legacy_open_approvals(state_dir, ["slack-lab"])
    assert len(migrated) == 1
    assert migrated[0]["id"] == "open_with_old_decision"

    rows = db.list_approval_requests("default", target="slack-lab")
    assert len(rows) == 1
    assert rows[0]["status"] == "expired"
    assert rows[0]["decided_by_name"] is None
    assert rows[0]["required_role"] == "approver"
    assert rows[0]["legacy_approvals_cleared"] is True

    audit = db.list_audit_events("default", target="slack-lab", limit=10)
    assert len(audit) == 1
    assert audit[0]["action"] == "approval_expired"
    assert audit[0]["event_target"] == "open_with_old_decision"

    rewritten = json.loads(ap_file.read_text(encoding="utf-8"))
    assert rewritten["open_with_old_decision"]["approvers"] == []
    assert rewritten["open_with_old_decision"]["token_sha"] is None
    assert rewritten["already_used"]["used"] is True


def test_approvals_json_tamper_runtime_role_recheck_and_single_use(tmp_path):
    cfg = _make_target_cfg(tmp_path)
    httpd, reg, port = _start_test_server(cfg)
    try:
        db = reg.db
        op_user = db.create_or_update_user("default", "op2@example.test", "Op 2", roles=["operator"])
        ap_user = db.create_or_update_user("default", "ap2@example.test", "Ap 2", roles=["approver"])
        op_raw, op_hash = generate_session_token()
        ap_raw, ap_hash = generate_session_token()
        db.create_session("default", op_user["id"], op_hash, csrf_token="csrf-op2")
        db.create_session("default", ap_user["id"], ap_hash, csrf_token="csrf-ap2")
        op_hdr = {
            "Cookie": f"{SESSION_COOKIE_NAME}={op_raw}",
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": "csrf-op2",
        }
        ap_hdr = {
            "Cookie": f"{SESSION_COOKIE_NAME}={ap_raw}",
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": "csrf-ap2",
        }

        # Create request
        code, res = _http(
            port, "POST", "/api/run",
            {"capability": "deactivate_account", "inputs": {"account": "li.wei@acme.example"}, "apply": True},
            headers=op_hdr,
        )
        assert code == 200 and res["status"] == "needs_approval"
        rid = res["approval_request"]

        # Tampering with approvals.json on disk cannot approve or execute the request
        ap_file = tmp_path / "state" / "slack-test" / "approvals.json"
        ap_file.parent.mkdir(parents=True, exist_ok=True)
        forged_token = f"{rid}.forged"
        ap_file.write_text(json.dumps({
            rid: {
                "capability": "deactivate_account",
                "plan_hash": "anything",
                "requester": "op2@example.test",
                "summary": "forged",
                "created": time.time(),
                "approvers": ["forged-approver"],
                "token_sha": hashlib.sha256(forged_token.encode()).hexdigest(),
                "used": False,
            }
        }), encoding="utf-8")

        # Cannot execute via API because apppilot.sqlite still says pending
        code, err = _http(port, "POST", f"/api/approvals/{rid}/execute", {}, headers=op_hdr)
        assert code == 403
        # Passing a token in /api/run body is ignored and still does not apply
        code, run_res = _http(
            port, "POST", "/api/run",
            {
                "capability": "deactivate_account",
                "inputs": {"account": "li.wei@acme.example"},
                "apply": True,
                "token": forged_token,
            },
            headers=op_hdr,
        )
        assert code == 200 and run_res["status"] == "needs_approval"

        # Real approver approves cleanly
        code, _ = _http(port, "POST", f"/api/approvals/{rid}/approve", {}, headers=ap_hdr)
        assert code == 200

        # Strip approver's role before execute -> execute must refuse
        db.set_user_roles("default", ap_user["id"], ["viewer"])
        code, err = _http(port, "POST", f"/api/approvals/{rid}/execute", {}, headers=op_hdr)
        assert code == 403 and "approver role" in err["error"]

        # Restore approver role, strip requester's operator role -> execute must refuse
        db.set_user_roles("default", ap_user["id"], ["approver"])
        db.set_user_roles("default", op_user["id"], ["viewer"])
        code, err = _http(port, "POST", f"/api/approvals/{rid}/execute", {}, headers=op_hdr)
        assert code == 403 and "operator role" in err["error"]

        # Restore operator role -> execute succeeds once, second attempt fails (single use)
        db.set_user_roles("default", op_user["id"], ["operator"])
        code, done = _http(port, "POST", f"/api/approvals/{rid}/execute", {}, headers=op_hdr)
        assert code == 200 and done["status"] == "applied"
        code, replay = _http(port, "POST", f"/api/approvals/{rid}/execute", {}, headers=op_hdr)
        assert code == 403
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_cli_blocks_typed_approver_and_token_on_real_targets(tmp_path):
    import yaml

    from acf.cli import main as cli_main

    cfg = {
        "state_dir": str(tmp_path / "state"),
        "targets": {
            "slack-real": {
                "connector": str(ROOT / "connectors" / "slack"),
                "settings": {"team_id": "T123REAL"},
                "auth": {"type": "bearer", "token_secret": "SLACK_USER_TOKEN"},
                "scope": {"managed_groups": ["g1"], "account_domains": ["example.test"]},
                "policy": {"mode": "live"},
            }
        },
    }
    cfg_path = tmp_path / "targets.yaml"
    cfg_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")

    # Non-simulated target refuses CLI approve, CLI --token run, AND non-approval --apply writes
    assert cli_main(["--config", str(cfg_path), "approve", "slack-real", "req123", "--as", "typed-name", "--mfa"]) == 2
    assert cli_main([
        "--config", str(cfg_path), "run", "slack-real", "add_to_group",
        "-i", "account=u@example.test", "-i", "group=g1", "--apply",
    ]) == 2
    assert cli_main([
        "--config", str(cfg_path), "run", "slack-real", "deactivate_account",
        "-i", "account=u@example.test", "--apply", "--token", "fake.tok",
    ]) == 2


def test_shared_slack_handler_mapping_roles_and_guardrails(tmp_path):
    db = AppDatabase(tmp_path / "app.sqlite")
    requester = db.create_or_update_user("default", "req@example.test", "Requester", roles=["operator"])
    approver = db.create_or_update_user("default", "rev@example.test", "Reviewer", roles=["approver"])
    db.create_or_update_user("default", "wsowner@example.test", "WS Owner", roles=["viewer"])

    req = db.create_approval_request(
        org_id="default",
        target="slack-sandbox",
        connector_id="slack",
        capability="remove_from_group",
        plan_hash="abc",
        requester_user_id=requester["id"],
        requester_name=requester["email"],
        summary="remove someone",
        inputs={"account": "u1", "group": "g1"},
    )

    profiles = {
        "UBOT1": {"id": "UBOT1", "team_id": "T123", "is_bot": True, "profile": {"email": "rev@example.test"}},
        "UGUEST1": {
            "id": "UGUEST1", "team_id": "T123", "is_restricted": True,
            "profile": {"email": "rev@example.test"},
        },
        "UEXT1": {"id": "UEXT1", "team_id": "T999", "profile": {"email": "rev@example.test"}},
        "UUNMATCHED": {"id": "UUNMATCHED", "team_id": "T123", "profile": {"email": "nobody@example.test"}},
        "UWSOWNER": {
            "id": "UWSOWNER", "team_id": "T123", "is_admin": True, "is_owner": True,
            "profile": {"email": "wsowner@example.test"},
        },
        "UREQ": {"id": "UREQ", "team_id": "T123", "profile": {"email": "req@example.test"}},
        "UAPPROVER": {"id": "UAPPROVER", "team_id": "T123", "profile": {"email": "rev@example.test"}},
    }

    for bad_uid in ("USLACKBOT", "UBOT1", "UGUEST1", "UEXT1", "UUNMATCHED"):
        with pytest.raises(PolicyDenied):
            handle_slack_approval_action(
                db=db,
                org_id="default",
                connected_workspace_id="T123",
                slack_user_id=bad_uid,
                request_id=req["id"],
                decision="approved",
                fetch_slack_user=lambda uid: profiles[uid],
            )

    # Slack workspace admin/owner without DB 'approver' role is refused
    with pytest.raises(PolicyDenied, match="approver role"):
        handle_slack_approval_action(
            db=db,
            org_id="default",
            connected_workspace_id="T123",
            slack_user_id="UWSOWNER",
            request_id=req["id"],
            decision="approved",
            fetch_slack_user=lambda uid: profiles[uid],
        )

    # Real approver gets linked by workspace+slack_user_id and approves
    out = handle_slack_approval_action(
        db=db,
        org_id="default",
        connected_workspace_id="T123",
        slack_user_id="UAPPROVER",
        request_id=req["id"],
        decision="approved",
        fetch_slack_user=lambda uid: profiles[uid],
    )
    assert out["request"]["status"] == "approved"
    assert db.get_slack_user_link("default", "T123", "UAPPROVER")["user_id"] == approver["id"]

    # Self-approval through Slack is blocked even if requester also holds approver role
    db.set_user_roles("default", requester["id"], ["operator", "approver"])
    req2 = db.create_approval_request(
        org_id="default",
        target="slack-sandbox",
        connector_id="slack",
        capability="remove_from_group",
        plan_hash="def",
        requester_user_id=requester["id"],
        requester_name=requester["email"],
        summary="self request",
        inputs={"account": "u1", "group": "g1"},
    )
    with pytest.raises(PolicyDenied, match="own request"):
        handle_slack_approval_action(
            db=db,
            org_id="default",
            connected_workspace_id="T123",
            slack_user_id="UREQ",
            request_id=req2["id"],
            decision="approved",
            fetch_slack_user=lambda uid: profiles[uid],
        )


def test_slack_signature_and_cipher():
    secret = "test-signing-secret"
    body = b'{"type":"block_actions"}'
    ts = str(int(time.time()))
    sig = "v0=" + hmac.new(secret.encode(), f"v0:{ts}:".encode() + body, hashlib.sha256).hexdigest()
    assert verify_slack_signature(secret, ts, sig, body) is True
    assert verify_slack_signature(secret, ts, "v0=bad", body) is False

    key = TokenCipher.generate_key()
    cipher = TokenCipher(key)
    ct = cipher.encrypt("xoxb-secret-token")
    assert "xoxb-secret-token" not in ct
    assert cipher.decrypt(ct) == "xoxb-secret-token"
    with pytest.raises(ACFError):
        TokenCipher("not-a-valid-key")
