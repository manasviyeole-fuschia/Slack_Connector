"""Slack connector tests against the offline Slack simulator (sim.py + seed/lab.json).

Same code path as a real workspace: Bearer token, cursor paging, ok:false error answers,
429 retries, SCIM PATCH, policy, approvals, audit. Only the network is fake.
"""
from pathlib import Path

import pytest

from acf.testing import lab_session, runtime_checks, static_checks
from acf.testing.chaos import crash_matrix, error_matrix
from acf.testing.golden import check_golden

HERE = Path(__file__).resolve().parents[1]
SCOPE = {"managed_groups": ["finance-team", "apppilot-managed", "oncall", "admins", "old-project"],
         "account_domains": ["acme.example"]}
AUTH = {"type": "bearer", "token_secret": "SLACK_USER_TOKEN"}
SECRETS = {"SLACK_USER_TOKEN": "xoxp-test"}


def lab(tmp_path, **settings):
    return lab_session(tmp_path, HERE, settings={"team_id": "T0ACME", "require_auth": True, **settings},
                       scope=SCOPE, auth=AUTH, secrets=SECRETS)


def test_accounts_kinds_and_statuses(tmp_path):
    s = lab(tmp_path, throttle_every=4)
    res = s.run("list_accounts", apply=False)
    by = {a["username"]: a for a in res.data}
    assert len(res.data) == 14 and res.extra.get("skipped")                 # record with no id skipped
    assert by["priya.shah"]["email"] == "priya.shah@acme.example" and by["priya.shah"]["kind"] == "human"
    assert by["old.leaver"]["status"] == "disabled" and by["new.joiner"]["status"] == "pending"
    assert by["contractor"]["kind"] == "guest" and by["auditor"]["kind"] == "guest"
    assert by["partner.dev"]["kind"] == "guest"                              # Slack Connect: other team
    assert by["jira-bot"]["kind"] == "service" and by["slackbot"]["kind"] == "service"
    assert by["new.joiner"]["display_name"] == "new.joiner"                  # empty real name falls back
    active = s.run("list_accounts", {"include_deactivated": False}, apply=False).data
    assert "old.leaver" not in {a["username"] for a in active}


def test_lookups_privileged_and_groups(tmp_path):
    s = lab(tmp_path)
    assert s.run("get_account", {"account": "tom.ng@acme.example"}, apply=False).data["username"] == "tom.ng"
    nobody = s.run("get_account", {"account": "nobody@acme.example"}, apply=False)
    assert nobody.status == "failed" and nobody.extra["error_code"] == "not_found"      # ok:false -> not_found
    priv = {a["username"]: a for a in s.run("list_privileged_accounts", apply=False).data}
    assert priv["ceo"]["role"] == "primary_owner" and priv["it.admin"]["role"] == "admin"
    groups = {g["handle"]: g for g in s.run("list_groups", apply=False).data}
    assert groups["admins"]["membership_source"] == "rule" and groups["old-project"]["disabled"]
    members = s.run("list_group_members", {"group": "@apppilot-managed"}, apply=False).data
    assert {m["username"]: m["status"] for m in members}["old.leaver"] == "disabled"   # stale member visible
    mine = s.run("list_account_groups", {"account": "li.wei@acme.example"}, apply=False).data
    assert {g["name"] for g in mine} == {"finance-team", "apppilot-managed"}


def test_missing_email_scope_is_a_clear_permission_error(tmp_path):
    s = lab(tmp_path, sim={"missing_scopes": ["users:read.email"]})
    res = s.run("get_account", {"account": "tom.ng@acme.example"}, apply=False)
    assert res.status == "failed" and res.extra["error_code"] == "permission_denied" and "missing_scope" in res.message
    accts = s.run("list_accounts", apply=False).data
    assert all(a["email"] is None for a in accts)                           # empty, never invented


def test_group_writes_are_read_modify_write(tmp_path):
    s = lab(tmp_path)
    added = s.run("add_to_group", {"account": "tom.ng@acme.example", "group": "finance-team"})
    assert added.status == "applied", added.message
    assert s.sim._group("SFIN")["users"] == ["UPRIYA", "ULI", "UTOM"]      # others kept
    assert s.run("add_to_group", {"account": "UTOM", "group": "finance-team"}).status == "noop"
    removed = s.approve_and_run("remove_from_group", {"account": "UTOM", "group": "finance-team"}, "test-approver")
    assert removed.status == "applied" and s.sim._group("SFIN")["users"] == ["UPRIYA", "ULI"]


def test_concurrent_change_is_not_lost(tmp_path):
    s = lab(tmp_path)
    conn = s.connector
    plan = conn.plan_add_to_group("UTOM", "finance-team")
    s.sim._group("SFIN")["users"].append("USEAN")            # someone else adds Seán after our plan
    conn.apply_add_to_group(plan)
    assert set(s.sim._group("SFIN")["users"]) == {"UPRIYA", "ULI", "USEAN", "UTOM"}


@pytest.mark.parametrize("account,group,expect", [
    ("UTOM", "admins", "managed by slack"),                  # Slack-managed group
    ("UTOM", "old-project", "noop"),                         # already a member of a disabled group
    ("USEAN", "old-project", "disabled"),
    ("UOLD", "finance-team", "deactivated"),
    ("UGUEST", "finance-team", "guest"),
    ("UBOT", "finance-team", "service accounts"),            # bots cannot join user groups
    ("UEXT", "finance-team", "guest accounts"),              # Slack Connect partner
    ("UTOM", "general", "not found"),
])
def test_group_guardrails(tmp_path, account, group, expect):
    res = lab(tmp_path).run("add_to_group", {"account": account, "group": group})
    if expect == "noop":
        assert res.status == "noop"
        return
    assert res.status in ("denied", "failed") and expect in res.message.lower(), res.message


def test_last_member_cannot_be_removed(tmp_path):
    res = lab(tmp_path).run("remove_from_group", {"account": "UANA", "group": "oncall"})
    assert res.status == "denied" and "last member" in res.message


def test_leaver_deactivation_and_reactivation(tmp_path):
    s = lab(tmp_path)
    assert s.run("deactivate_account", {"account": "li.wei@acme.example"}).status == "needs_approval"
    done = s.approve_and_run("deactivate_account", {"account": "li.wei@acme.example"}, "test-approver")
    assert done.status == "applied" and s.sim._user("ULI")["deleted"] is True
    assert s.run("deactivate_account", {"account": "ULI"}).status == "noop"
    back = s.approve_and_run("reactivate_account", {"account": "ULI"}, "test-approver")
    assert back.status == "applied" and s.sim._user("ULI")["deleted"] is False
    admin = s.run("deactivate_account", {"account": "it.admin@acme.example"})
    assert admin.status == "denied" and "admin or owner" in admin.message
    s.sim._user("UADMIN")["deleted"] = True
    try:
        admin_reactivate = s.run("reactivate_account", {"account": "it.admin@acme.example"})
        assert admin_reactivate.status == "denied" and "admin or owner" in admin_reactivate.message
    finally:
        s.sim._user("UADMIN")["deleted"] = False
    assert s.run("deactivate_account", {"account": "dev@partner.example"}).status == "denied"
    guest = s.approve_and_run("deactivate_account", {"account": "casey@acme.example"}, "test-approver")
    assert guest.status == "applied"


def test_scim_without_admin_scope(tmp_path):
    s = lab(tmp_path, sim={"missing_scopes": ["admin"]})
    res = s.approve_and_run("deactivate_account", {"account": "ULI"}, "test-approver")
    assert res.status == "failed" and res.extra["error_code"] == "permission_denied"
    assert s.sim._user("ULI")["deleted"] is False


def test_account_change_feed(tmp_path):
    s = lab(tmp_path)
    assert s.sources.poll("account_changes", reset=True)["data"] == []
    s.approve_and_run("deactivate_account", {"account": "ULI"}, "test-approver")
    events = s.sources.poll("account_changes")["data"]
    assert [e["action"] for e in events] == ["account_deactivated"] and events[0]["target"].endswith("ULI")


def test_crash_error_matrix_golden_conformance(tmp_path):
    s = lab(tmp_path)
    assert crash_matrix(s.session, "add_to_group", {"account": "UTOM", "group": "finance-team"}).passed
    assert error_matrix(s.session, "add_to_group", {"account": "USEAN", "group": "finance-team"}).passed
    assert check_golden(s.connector, HERE) == []
    assert static_checks(HERE).passed
    report = runtime_checks(s.session, {
        "list_accounts": {}, "get_account": {"account": "UTOM"}, "list_privileged_accounts": {},
        "list_groups": {}, "list_group_members": {"group": "finance-team"},
        "list_account_groups": {"account": "UPRIYA"},
        "add_to_group": {"account": "UTOM", "group": "finance-team"},
        "remove_from_group": {"account": "UPRIYA", "group": "finance-team"},
        "deactivate_account": {"account": "UTOM"}, "reactivate_account": {"account": "UOLD"}})
    assert report.passed, report.render()


def test_only_slack_dot_com(tmp_path):
    with pytest.raises(Exception, match="slack.com"):
        lab(tmp_path, base_url="https://evil.example")
