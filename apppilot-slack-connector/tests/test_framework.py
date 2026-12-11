"""Framework tests: manifest, transport, policy, approvals, audit, executor, scaffold, CLI."""
import json
import time
from pathlib import Path

import httpx
import pytest

from acf.cli import main
from acf.errors import ACFError, AuthError, InputError, ManifestError, PolicyDenied, TransportError
from acf.manifest import parse_manifest
from acf.model import Plan, Ref
from acf.runtime import ApprovalService, AuditLog, Policy
from acf.scaffold import scaffold
from acf.testing import ReplayTransport, runtime_checks, static_checks
from acf.transport import HttpClient, NextLink, OAuth2ClientCredentials, StartAt

ROOT = Path(__file__).resolve().parents[1]
GOOD_DESC = "Does a clearly described thing and says when to use it for agents."


def manifest(caps, **extra):
    return parse_manifest({"id": "xc", "name": "X", "version": "0.1.0", "phase": "pov",
                           "capabilities": caps, **extra})


def cap(kind="read", tier="read", **kw):
    return {"kind": kind, "tier": tier, "description": GOOD_DESC, "permissions": ["p"], **kw}


# ------------------------------------------------------------------ manifest
class TestManifest:
    def test_valid_manifest_and_tool_schema(self):
        m = manifest({"get_account": cap(inputs={"account": {"type": "string", "required": True}})})
        tool = m.tools()[0]
        assert tool["name"] == "get_account"
        assert tool["input_schema"]["required"] == ["account"]
        assert tool["input_schema"]["additionalProperties"] is False

    @pytest.mark.parametrize("caps,msg", [
        ({"call_api": cap()}, "escape-hatch"),
        ({"Accounts": cap()}, "verb_noun"),
        ({"get_account": {**cap(), "description": "short"}}, "40+"),
        ({"get_account": cap(tier="operator")}, "tier 'read'"),
        ({"add_member": cap(kind="write", tier="read")}, "cannot use tier"),
        ({"disable_account": cap(kind="write", tier="operator")}, "high-risk"),
        ({"get_account": {**cap(), "permissions": []}}, "permissions"),
        ({"get_account": cap(returns="Banana")}, "canonical"),
    ])
    def test_rejects_unsafe_manifests(self, caps, msg):
        with pytest.raises(ManifestError, match=msg):
            manifest(caps)

    def test_bad_version_and_phase(self):
        with pytest.raises(ManifestError):
            parse_manifest({"id": "xc", "name": "X", "version": "1", "phase": "pov",
                            "capabilities": {"get_a": cap()}})
        with pytest.raises(ManifestError):
            parse_manifest({"id": "xc", "name": "X", "version": "1.0.0", "phase": "beta",
                            "capabilities": {"get_a": cap()}})

    def test_input_validation(self):
        m = manifest({"get_account": cap(inputs={
            "account": {"type": "string", "required": True, "pattern": "[a-z@.]+", "max_length": 20},
            "limit": {"type": "integer", "minimum": 1, "maximum": 5},
            "mode": {"type": "enum", "values": ["a", "b"]},
            "flag": {"type": "boolean"}})})
        spec = m.capability("get_account")
        assert spec.validate_inputs({"account": "a@b.c", "limit": "3", "flag": "true"}) == \
            {"account": "a@b.c", "limit": 3, "flag": True}
        for bad in [{}, {"account": "A B"}, {"account": "x" * 21}, {"account": "a\nb"},
                    {"account": "a", "limit": 9}, {"account": "a", "mode": "c"}, {"account": "a", "zzz": 1},
                    {"account": "a", "limit": True}]:
            with pytest.raises(InputError):
                spec.validate_inputs(bad)


# ------------------------------------------------------------------ transport
def client(handler, **kw):
    return HttpClient("https://api.vendor.example", transport=httpx.MockTransport(handler),
                      sleep=lambda s: None, **kw)


class TestTransport:
    def test_https_only_and_no_embedded_credentials(self):
        with pytest.raises(TransportError):
            HttpClient("http://api.vendor.example")
        with pytest.raises(TransportError):
            HttpClient("https://user:pw@api.vendor.example")

    def test_refuses_foreign_hosts_and_traversal(self):
        c = client(lambda r: httpx.Response(200, json={}))
        with pytest.raises(TransportError, match="allowlist"):
            c.get_json("https://evil.example/steal")
        with pytest.raises(TransportError, match="traversal"):
            c.get_json("/api/../admin")
        with pytest.raises(TransportError):
            c.get_json("relative/path")

    def test_next_link_to_other_host_is_refused(self):
        def handler(r):
            return httpx.Response(200, json={"value": [1], "@odata.nextLink": "https://evil.example/p2"})
        with pytest.raises(TransportError, match="allowlist"):
            list(NextLink().items(client(handler), "/v1.0/users"))

    def test_retries_429_using_retry_after(self):
        waits, calls = [], {"n": 0}

        def handler(r):
            calls["n"] += 1
            if calls["n"] < 3:
                return httpx.Response(429, headers={"Retry-After": "2"})
            return httpx.Response(200, json={"ok": True})
        c = HttpClient("https://api.vendor.example", transport=httpx.MockTransport(handler), sleep=waits.append)
        assert c.get_json("/x") == {"ok": True}
        assert waits == [2.0, 2.0]

    def test_wait_is_capped(self):
        waits = []
        responses = iter([httpx.Response(429, headers={"X-RateLimit-Reset": str(time.time() + 9999)}),
                          httpx.Response(200, json={})])
        c = HttpClient("https://api.vendor.example", transport=httpx.MockTransport(lambda r: next(responses)),
                       sleep=waits.append, max_wait=60)
        c.get_json("/x")
        assert waits == [60]

    def test_post_not_retried_on_500(self):
        calls = {"n": 0}

        def handler(r):
            calls["n"] += 1
            return httpx.Response(500)
        with pytest.raises(TransportError) as exc:
            client(handler).send_json("POST", "/x", {"a": 1})
        assert calls["n"] == 1 and exc.value.status == 500

    def test_errors_do_not_leak_bodies(self):
        c = client(lambda r: httpx.Response(400, json={"error": "user priya@example.com secret"}))
        with pytest.raises(TransportError) as exc:
            c.get_json("/users", params={"q": "priya"})
        assert "priya" not in str(exc.value) and "secret" not in str(exc.value)

    def test_redirects_not_followed(self):
        c = client(lambda r: httpx.Response(302, headers={"Location": "https://evil.example"}))
        with pytest.raises(TransportError, match="redirect"):
            c.get_json("/x")

    def test_client_credentials_cached_and_refreshed_after_401(self):
        tokens = {"issued": 0}
        seen = []

        def handler(r):
            if r.url.host == "login.example":
                tokens["issued"] += 1
                return httpx.Response(200, json={"access_token": f"t{tokens['issued']}", "expires_in": 3600})
            seen.append(r.headers["Authorization"])
            if len(seen) == 2:
                return httpx.Response(401)
            return httpx.Response(200, json={"ok": True})
        auth = OAuth2ClientCredentials("https://login.example/token", "id", "secret")
        assert "secret" not in repr(auth)
        c = HttpClient("https://api.vendor.example", auth, transport=httpx.MockTransport(handler), sleep=lambda s: None)
        c.get_json("/a")
        c.get_json("/b")
        assert seen == ["Bearer t1", "Bearer t1", "Bearer t2"] and tokens["issued"] == 2

    def test_token_endpoint_must_be_https(self):
        with pytest.raises(AuthError):
            OAuth2ClientCredentials("http://login.example/token", "id", "secret")

    def test_startat_pager_honours_islast(self):
        pages = {0: {"values": [1, 2], "isLast": False}, 2: {"values": [3], "isLast": True}}
        c = client(lambda r: httpx.Response(200, json=pages[int(r.url.params["startAt"])]))
        assert list(StartAt("values", page_size=2).items(c, "/g")) == [1, 2, 3]


# ------------------------------------------------------------------ audit, approvals, policy
def test_audit_chain_detects_tampering(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    log.write("read", capability="x", token="abc", nested={"password": "p"})
    log.write("read", capability="y")
    assert log.verify() == (True, None)
    entry = log.entries()[0]
    assert entry["token"] == "<redacted>" and entry["nested"]["password"] == "<redacted>"
    lines = (tmp_path / "a.jsonl").read_text().splitlines()
    lines[0] = lines[0].replace('"x"', '"z"')
    (tmp_path / "a.jsonl").write_text("\n".join(lines) + "\n")
    assert log.verify() == (False, 1)


class TestApprovals:
    def svc(self, tmp_path, **kw):
        return ApprovalService(tmp_path / "ap.json", "k" * 32, **kw)

    def test_rules(self, tmp_path):
        s = self.svc(tmp_path)
        rid = s.request("cap", "h1", "bhuvan", "do x")
        with pytest.raises(PolicyDenied, match="MFA"):
            s.approve(rid, "anil", mfa=False)
        with pytest.raises(PolicyDenied, match="own"):
            s.approve(rid, "Bhuvan", mfa=True)
        token = s.approve(rid, "anil", mfa=True)
        with pytest.raises(PolicyDenied, match="changed"):
            s.consume(token, "cap", "different-hash")
        assert s.consume(token, "cap", "h1") == ["anil"]
        with pytest.raises(PolicyDenied, match="already used"):
            s.consume(token, "cap", "h1")

    def test_two_person_and_expiry(self, tmp_path):
        s = self.svc(tmp_path, two_person=["cap"])
        rid = s.request("cap", "h", "a", "x")
        assert s.approve(rid, "b", True) is None
        with pytest.raises(PolicyDenied, match="already approved"):
            s.approve(rid, "b", True)
        assert s.approve(rid, "c", True)
        s2 = self.svc(tmp_path / "2", ttl_minutes=0)
        with pytest.raises(PolicyDenied, match="expired"):
            s2.approve(s2.request("cap", "h", "a", "x"), "b", True)

    def test_forged_token_rejected(self, tmp_path):
        s = self.svc(tmp_path)
        rid = s.request("cap", "h", "a", "x")
        s.approve(rid, "b", True)
        with pytest.raises(PolicyDenied):
            s.consume(f"{rid}.{'0' * 64}", "cap", "h")

    def test_short_key_refused(self, tmp_path):
        with pytest.raises(ValueError):
            ApprovalService(tmp_path / "a.json", "short")


def test_policy_overrides_only_stricter():
    m = manifest({"add_member": cap(kind="write", tier="approval")})
    with pytest.raises(ManifestError, match="stricter"):
        Policy.from_dict({"tier_overrides": {"add_member": "operator"}}).effective_tier(m.capability("add_member"))
    stricter = Policy.from_dict({"tier_overrides": {"add_member": "never"}})
    assert stricter.effective_tier(m.capability("add_member")) == "never"
    assert Policy(protected_patterns=["svc-*"]).is_protected("SVC-backup")


# ------------------------------------------------------------------ executor on the demo connector
class TestDemoFlows:
    def test_reads(self, demo_session):
        ex = demo_session.executor
        res = ex.run("list_accounts", {}, requester="t")
        assert res.status == "ok" and len(res.data) == 7 and res.data[0]["type"] == "Account"
        events = ex.run("get_events", {"account": "priya.shah@demo.example"}, requester="t").data
        assert {e["reason"] for e in events} >= {"invalid_credentials"}

    def test_dry_run_changes_nothing(self, demo_session):
        ex = demo_session.executor
        res = ex.run("add_to_group", {"account": "tom.ng@demo.example", "group": "Finance-Apps"}, requester="t")
        assert res.status == "dry_run" and res.plan["before"] == {"member": False}
        members = ex.run("list_group_members", {"group": "Finance-Apps"}, requester="t").data
        assert "tom.ng@demo.example" not in [m["email"] for m in members]

    def test_operator_write_applies_and_verifies(self, demo_session):
        ex = demo_session.executor
        res = ex.run("add_to_group", {"account": "tom.ng@demo.example", "group": "Finance-Apps"},
                     requester="t", apply=True)
        assert res.status == "applied"
        again = ex.run("add_to_group", {"account": "tom.ng@demo.example", "group": "Finance-Apps"},
                       requester="t", apply=True)
        assert again.status == "noop"

    @pytest.mark.parametrize("inputs,reason", [
        ({"account": "tom.ng@demo.example", "group": "Super-Admins"}, "protected"),
        ({"account": "tom.ng@demo.example", "group": "Engineering"}, "outside the managed scope"),
        ({"account": "ana.ruiz@demo.example", "group": "Finance-Apps"}, "outside the managed scope"),
        ({"account": "li.wei@demo.example", "group": "Finance-Apps"}, "suspended"),
        ({"account": "nobody@demo.example", "group": "Finance-Apps"}, "not found"),
    ])
    def test_denials(self, demo_session, inputs, reason):
        res = demo_session.executor.run("add_to_group", inputs, requester="t", apply=True)
        assert res.status in ("denied", "failed") and reason in res.message

    def test_approval_flow_and_replan(self, demo_session):
        ex, ap = demo_session.executor, demo_session.approvals
        args = {"account": "priya.shah@demo.example", "group": "Finance-Apps"}
        res = ex.run("remove_from_group", args, requester="bhuvan", apply=True)
        assert res.status == "needs_approval"
        token = ap.approve(res.extra["approval_request"], "anil", mfa=True)
        # world changes after approval: someone else removes her first -> plan becomes a no-op
        demo_session.connector.http.request("DELETE", "/api/groups/g2/users/u100")
        stale = ex.run("remove_from_group", args, requester="bhuvan", apply=True, approval_token=token)
        assert stale.status == "noop"

    def test_approval_then_apply(self, demo_session):
        ex, ap = demo_session.executor, demo_session.approvals
        args = {"account": "priya.shah@demo.example", "group": "Finance-Apps"}
        res = ex.run("remove_from_group", args, requester="bhuvan", apply=True)
        token = ap.approve(res.extra["approval_request"], "anil", mfa=True)
        done = ex.run("remove_from_group", args, requester="bhuvan", apply=True, approval_token=token)
        assert done.status == "applied" and done.extra["approvers"] == ["anil"]
        reuse = ex.run("add_to_group", args, requester="bhuvan", apply=True)
        assert reuse.status == "applied"
        replay = ex.run("remove_from_group", args, requester="bhuvan", apply=True, approval_token=token)
        assert replay.status == "denied"

    def test_rollback_when_verify_fails(self, demo_session, monkeypatch):
        conn = demo_session.connector
        monkeypatch.setattr(conn, "verify_add_to_group", lambda plan, result: False)
        res = demo_session.executor.run("add_to_group", {"account": "tom.ng@demo.example", "group": "Finance-Apps"},
                                        requester="t", apply=True)
        assert res.status == "rolled_back"
        members = demo_session.executor.run("list_group_members", {"group": "Finance-Apps"}, requester="t").data
        assert "tom.ng@demo.example" not in [m["email"] for m in members]

    def test_kill_switch_and_limits(self, demo_session):
        demo_session.policy.kill_switch = True
        args = {"account": "tom.ng@demo.example", "group": "Finance-Apps"}
        assert "kill switch" in demo_session.executor.run("add_to_group", args, requester="t", apply=True).message
        demo_session.policy.kill_switch = False
        demo_session.policy.max_writes_per_hour = 0
        assert "hourly" in demo_session.executor.run("add_to_group", args, requester="t", apply=True).message

    def test_dry_run_only_mode(self, demo_session):
        demo_session.policy.mode = "dry_run_only"
        res = demo_session.executor.run("add_to_group", {"account": "tom.ng@demo.example", "group": "Finance-Apps"},
                                        requester="t", apply=True)
        assert res.status == "dry_run"

    def test_audit_records_everything(self, demo_session):
        demo_session.executor.run("add_to_group", {"account": "tom.ng@demo.example", "group": "Super-Admins"},
                                  requester="t", apply=True)
        events = [e["event"] for e in demo_session.audit.entries()]
        assert "planned" in events and "denied" in events
        assert demo_session.audit.verify()[0]


# ------------------------------------------------------------------ conformance + scaffold + CLI
@pytest.mark.parametrize("name", sorted(p.name for p in (ROOT / "connectors").iterdir()
                                        if (p / "connector.yaml").is_file()))
def test_reference_connectors_pass_static_conformance(name):     # every connector in this repo or bundle
    report = static_checks(ROOT / "connectors" / name)
    assert report.passed, report.render()


def test_demo_runtime_conformance(demo_session):
    report = runtime_checks(demo_session, samples={
        "list_accounts": {}, "get_account": {"account": "priya.shah@demo.example"}, "list_groups": {},
        "list_group_members": {"group": "Finance-Apps"}, "get_events": {"limit": 5},
        "add_to_group": {"account": "tom.ng@demo.example", "group": "Finance-Apps"},
        "remove_from_group": {"account": "priya.shah@demo.example", "group": "Finance-Apps"},
        "disable_account": {"account": "tom.ng@demo.example"},
        "bulk_add_to_group": {"group": "Finance-Apps", "accounts": "tom.ng@demo.example"}},
        out_of_scope={"add_to_group": {"account": "tom.ng@demo.example", "group": "Super-Admins"},
                      "disable_account": {"account": "admin@demo.example"}})
    assert report.passed, report.render()


def test_static_checks_catch_bad_code(tmp_path):
    folder = scaffold(tmp_path, "badconn", "Bad")
    (folder / "connector.py").write_text((folder / "connector.py").read_text() +
                                         '\nAPI_KEY = "abcdefghijkl"\n\n\ndef _bad():\n    import requests\n    requests.get("https://x")\n')
    report = static_checks(folder)
    failed = {c.name for c in report.checks if not c.ok}
    assert "no hard-coded secrets" in failed and any("direct HTTP" in n for n in failed)


def test_scaffold_passes_static_checks(tmp_path):
    for family in ("generic", "msgraph"):
        folder = scaffold(tmp_path, f"slack_{family}", "Slack", family)
        report = static_checks(folder)
        assert report.passed, report.render()
    with pytest.raises(ACFError, match="already exists"):
        scaffold(tmp_path, "slack_generic", "Slack")


def test_cli_end_to_end(make_config, tmp_path, capsys):
    cfg = make_config({"demo": {
        "connector": str(ROOT / "connectors" / "demo"),
        "settings": {"base_url": "https://demo.vendor.example", "simulated": True,
                     "state_file": str(tmp_path / "vendor.json")},
        "auth": {"type": "none"}, "scope": {"managed_groups": ["Finance-Apps", "AppPilot-Managed"]}}})
    base = ["--config", str(cfg)]
    assert main(base + ["run", "demo", "remove_from_group", "-i", "account=priya.shah@demo.example",
                        "-i", "group=Finance-Apps", "--apply", "--as", "bhuvan"]) == 0
    rid = json.loads(capsys.readouterr().out)["approval_request"]
    assert main(base + ["approve", "demo", rid, "--as", "anil", "--mfa"]) == 0
    token = capsys.readouterr().out.strip().split(": ")[1]
    assert main(base + ["run", "demo", "remove_from_group", "-i", "account=priya.shah@demo.example",
                        "-i", "group=Finance-Apps", "--apply", "--as", "bhuvan", "--token", token]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "applied"
    assert main(base + ["audit", "demo", "--verify"]) == 0
    assert main(base + ["tools", str(ROOT / "connectors" / "demo")]) == 0
    assert "add_to_group" in capsys.readouterr().out
    assert main(base + ["run", "demo", "get_account", "-i", "bad"]) == 2


def test_plan_hash_changes_with_content():
    a = Plan("c", {"x": 1}, [Ref("Account", "a:b:c")], "s", before={"m": False})
    b = Plan("c", {"x": 1}, [Ref("Account", "a:b:c")], "s", before={"m": True})
    assert a.hash != b.hash


def test_replay_transport_fails_on_unrecorded_call():
    t = ReplayTransport([{"method": "GET", "path": "/a", "body": {}}])
    c = HttpClient("https://api.vendor.example", transport=t)
    c.get_json("/a")
    with pytest.raises(AssertionError):
        c.get_json("/b")


# ------------------------------------------------------------------ auth builders, secrets, more pagers
def test_build_auth_and_login_exchange(monkeypatch, tmp_path):
    from acf.errors import ACFError
    from acf.runtime import EnvSecrets, StaticSecrets
    from acf.transport import build_auth
    from acf.transport.auth import ApiKeyHeader, BasicAuth, BearerToken, LoginExchange, NoAuth
    sec = StaticSecrets({"U": "u", "P": "p", "T": "t", "K": "k"})
    assert isinstance(build_auth({"type": "none"}, sec), NoAuth)
    assert isinstance(build_auth({"type": "basic", "username_secret": "U", "password_secret": "P"}, sec), BasicAuth)
    assert isinstance(build_auth({"type": "bearer", "token_secret": "T"}, sec), BearerToken)
    assert isinstance(build_auth({"type": "api_key", "header": "X-Key", "value_secret": "K"}, sec), ApiKeyHeader)
    login = build_auth({"type": "login_exchange", "login_url": "https://eic.example/ECM/api/login",
                        "body_secrets": {"username": "U", "password": "P"}}, sec)
    assert isinstance(login, LoginExchange)
    with pytest.raises(AuthError):
        build_auth({"type": "magic"}, sec)

    def handler(r):
        if r.url.path == "/ECM/api/login":
            assert json.loads(r.content) == {"username": "u", "password": "p"}
            return httpx.Response(200, json={"access_token": "jwt", "expires_in": 1800})
        assert r.headers["Authorization"] == "Bearer jwt"
        return httpx.Response(200, json={"ok": 1})
    c = HttpClient("https://eic.example", login, transport=httpx.MockTransport(handler))
    assert c.get_json("/ECM/api/v5/getUser") == {"ok": 1}

    (tmp_path / ".env").write_text("# comment\nMY_SECRET='from-dotenv'\n")
    env = EnvSecrets(tmp_path / ".env")
    assert env.get("MY_SECRET") == "from-dotenv"
    monkeypatch.setenv("MY_SECRET", "from-env")
    assert env.get("MY_SECRET") == "from-env"
    with pytest.raises(ACFError):
        env.get("lowercase")
    with pytest.raises(ACFError):
        env.get("MISSING_ONE")


def test_cursor_and_offset_pagers():
    from acf.transport import Cursor, Offset
    pages = {None: {"members": [1, 2], "response_metadata": {"next_cursor": "c2"}},
             "c2": {"members": [3], "response_metadata": {"next_cursor": ""}}}
    c = client(lambda r: httpx.Response(200, json=pages[r.url.params.get("cursor")]))
    assert list(Cursor("members").items(c, "/api/users.list")) == [1, 2, 3]
    rows = list(range(5))

    def sn(r):
        off, lim = int(r.url.params["sysparm_offset"]), int(r.url.params["sysparm_limit"])
        return httpx.Response(200, json={"result": rows[off:off + lim]})
    pager = Offset("result", "sysparm_offset", "sysparm_limit", page_size=2)
    assert list(pager.items(client(sn), "/api/now/table/sys_user")) == rows
    assert list(pager.items(client(sn), "/api/now/table/sys_user", limit=3)) == [0, 1, 2]
