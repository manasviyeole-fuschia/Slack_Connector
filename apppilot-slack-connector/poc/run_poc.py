"""Scripted POC demos, one per connector, fully offline.

    python poc/run_poc.py jira          # or confluence | servicenow | intune | all

Each scenario is a real IAM story (access request, leaver, lost device) run step by step
through the full framework - policy, approvals, audit, provenance - against the
connector's simulator, starting from a fresh lab every time. Output is a readable log of
each step's outcome, the same thing you would show a customer.

The lab settings and scope come from the '<name>-lab' targets in targets.yaml, so what
you demo is what is configured.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from acf.testing.lab import lab_session  # noqa: E402

ICON = {"ok": "read ", "applied": "DONE ", "noop": "same ", "denied": "STOP ", "needs_approval": "WAIT ",
        "running": "JOB  ", "failed": "FAIL ", "dry_run": "plan "}


class Demo:
    def __init__(self, name: str):
        cfg = yaml.safe_load((ROOT / "targets.yaml").read_text(encoding="utf-8"))
        t = cfg["targets"][f"{name}-lab"]
        settings = {k: v for k, v in t["settings"].items() if k not in ("state_file", "simulated")}
        self.s = lab_session(tempfile.mkdtemp(prefix=f"poc-{name}-"), ROOT / t["connector"], settings=settings,
                             scope=t["scope"], policy=t.get("policy"), target=f"{name}-lab")
        self.failures = 0

    def say(self, text: str) -> None:
        print(f"\n## {text}")

    def show(self, res, expect: str | tuple[str, ...]) -> object:
        expected = (expect,) if isinstance(expect, str) else expect
        mark = "" if res.status in expected else f"   <-- expected {'/'.join(expected)}"
        self.failures += bool(mark)
        what = res.message if res.status != "ok" else f"{len(res.data) if isinstance(res.data, list) else 1} item(s)"
        print(f"  [{ICON.get(res.status, res.status)}] {res.capability}: {what}{mark}")
        return res

    def read(self, cap: str, inputs: dict | None = None, show=None):
        res = self.show(self.s.run(cap, inputs or {}, apply=False), "ok")
        rows = res.data if isinstance(res.data, list) else [res.data] if res.data else []
        for row in rows[:8]:
            if show:
                print("        - " + show(row))
        return rows

    def write(self, cap: str, inputs: dict, expect="applied"):
        return self.show(self.s.run(cap, inputs, apply=True), expect)

    def approved(self, cap: str, inputs: dict, approver: str):
        pending = self.show(self.s.run(cap, inputs, apply=True), "needs_approval")
        if pending.status != "needs_approval":
            return pending
        print(f"        {approver} approves with MFA (plan-bound, single use)")
        token = self.s.approvals.approve(pending.extra["approval_request"], approver, mfa=True)
        return self.show(self.s.executor.run(cap, inputs, requester="bhuvan", apply=True,
                                             approval_token=token), ("applied", "running"))

    def finish(self) -> int:
        check = self.s.audit.verify()
        ok = check[0] if isinstance(check, tuple) else bool(check)
        print(f"\nAudit chain intact: {ok}.  Unexpected outcomes: {self.failures}")
        return 0 if self.failures == 0 and ok else 1


def jira() -> int:
    d = Demo("jira")
    d.say("Ticket POC-1: 'Grant Tom access to finance-jira'")
    d.read("get_work_item", {"key": "POC-1"}, lambda i: f"{i['key']} {i['status']}: {i['title']}")
    d.read("get_account", {"account": "tom.ng@acme.example"}, lambda a: f"{a['display_name']} ({a['username']})")
    d.read("list_account_groups", {"account": "acc-tom"}, lambda g: f"{g['name']} managed={g['managed']}")
    d.show(d.s.run("add_to_group", {"account": "acc-tom", "group": "finance-jira"}, apply=False), "dry_run")
    d.write("add_to_group", {"account": "acc-tom", "group": "finance-jira"})
    d.write("add_to_group", {"account": "acc-tom", "group": "finance-jira"}, "noop")
    d.write("comment_on_work_item", {"key": "POC-1", "text": "App Pilot added Tom Ng to finance-jira."})
    d.write("transition_work_item", {"key": "POC-1", "to_status": "In Progress"})
    d.write("transition_work_item", {"key": "POC-1", "to_status": "Done"})
    d.say("Guardrails")
    d.write("add_to_group", {"account": "acc-tom", "group": "site-admins"}, "denied")
    d.write("add_to_group", {"account": "acc-bot", "group": "finance-jira"}, "denied")
    d.write("comment_on_work_item", {"key": "OPS-9", "text": "x"}, "denied")
    d.say("Ticket POC-2: leaver Li Wei (already deactivated)")
    d.read("list_account_groups", {"account": "acc-li"}, lambda g: f"{g['name']} managed={g['managed']}")
    d.write("add_to_group", {"account": "acc-li", "group": "finance-jira"}, "denied")
    d.approved("remove_from_group", {"account": "acc-li", "group": "apppilot-managed"}, "lab-reviewer")
    d.say("Change feed: Jira audit log since the last poll")
    res = d.s.sources.poll("audit_events", reset=True)
    for e in res["data"]:
        print(f"        - {e['time']} {e['action']} {e['target']}")
    return d.finish()


def confluence() -> int:
    d = Demo("confluence")
    d.say("Leaver Li Wei: what can she still reach in Confluence?")
    show = lambda a: f"{a['space']:<8} via {', '.join(a['via'])}  ({', '.join(a['operations'])})"  # noqa: E731
    d.read("list_account_space_access", {"account": "acc-li"}, show)
    d.say("Remove her from the managed groups (each needs approval)")
    for group in ("finance-wiki", "apppilot-managed"):
        d.approved("remove_from_group", {"account": "acc-li", "group": group}, "lab-reviewer")
    d.say("Re-check: what is left is outside App Pilot's scope - hand to a human")
    d.read("list_account_space_access", {"account": "acc-li"}, show)
    d.say("Access request: add Tom to finance-wiki; space permissions show what that grants")
    d.write("add_to_group", {"account": "acc-tom", "group": "finance-wiki"})
    d.read("list_space_permissions", {"space": "FIN"}, lambda p: f"{p['role']:<14} {p['account_id']}")
    d.say("Guardrails")
    d.write("add_to_group", {"account": "acc-tom", "group": "confluence-admins"}, "denied")
    d.show(d.s.run("get_account", {"account": "tom.ng@acme.example"}, apply=False), "failed")
    return d.finish()


def servicenow() -> int:
    d = Demo("servicenow")
    d.say("Queue: open requests in 'IAM Access Requests'")
    d.read("list_open_requests", {"assignment_group": "IAM Access Requests"},
           lambda i: f"{i['key']} {i['status']}: {i['title']}")
    d.say("RITM0010001: Tom Ng needs Finance Approvers")
    d.write("assign_work_item", {"number": "RITM0010001", "assignee": "priya.shah"})
    d.write("add_to_group", {"account": "tom.ng", "group": "Finance Approvers"})
    d.read("list_account_roles", {"account": "tom.ng"},
           lambda r: f"{r['role']} via {r['via_group'] or 'direct'} privileged={r['privileged']}")
    d.write("add_work_note", {"number": "RITM0010001", "text": "App Pilot added tom.ng to Finance Approvers."})
    d.say("RITM0010002: leaver Li Wei (inactive, duplicate membership rows)")
    d.read("list_account_groups", {"account": "li.wei"}, lambda g: f"{g['name']} managed={g['managed']}")
    d.approved("remove_from_group", {"account": "li.wei", "group": "Finance Approvers"}, "lab-reviewer")
    d.approved("remove_from_group", {"account": "li.wei", "group": "AppPilot-Managed"}, "lab-reviewer")
    d.write("add_work_note", {"number": "RITM0010002", "text": "Removed li.wei from managed groups."})
    d.say("Guardrails")
    d.write("add_to_group", {"account": "priya.shah", "group": "Service Desk"}, "denied")
    d.write("add_to_group", {"account": "priya.shah", "group": "ServiceNow Admins"}, "denied")
    d.write("add_to_group", {"account": "svc.apppilot", "group": "AppPilot-Managed"}, "denied")
    d.show(d.s.run("get_account", {"account": "sam.cole@acme.example"}, apply=False), "failed")
    return d.finish()


def intune() -> int:
    d = Demo("intune")
    d.say("Which in-scope devices are non-compliant?")
    d.read("list_devices", {"compliance": "noncompliant", "name_prefix": "POC-"},
           lambda x: f"{x['name']} {x['os']} last seen {x['last_seen']}")
    d.write("sync_device", {"device_id": "5d6f0a3e-1111-4a2b-9c3d-000000000002"})
    d.say("Lost iPhone: lock it (approval)")
    d.approved("remote_lock_device", {"device_id": "5d6f0a3e-1111-4a2b-9c3d-000000000002"}, "lab-reviewer")
    d.say("Leaver Li Wei: find and retire her devices (approval, tracked job)")
    devices = d.read("list_user_devices", {"user": "li.wei@acme.example"}, lambda x: f"{x['name']} {x['os']}")
    mac = next(x for x in devices if x["name"] == "POC-MBP-LI")
    raw_id = mac["id"].rsplit(":", 1)[-1]
    started = d.approved("retire_device", {"device_id": raw_id}, "lab-reviewer")
    if started.status == "running":
        for _ in range(3):
            res = d.show(d.s.executor.poll(started.extra["job_id"]), ("running", "applied"))
            if res.status != "running":
                break
    d.say("Guardrails")
    d.write("sync_device", {"device_id": "5d6f0a3e-1111-4a2b-9c3d-000000000006"}, "denied")
    d.write("remote_lock_device", {"device_id": "5d6f0a3e-1111-4a2b-9c3d-000000000005"}, "denied")
    return d.finish()


def slack() -> int:
    d = Demo("slack")
    d.say("Who holds admin rights in Slack, and do they use 2FA?")
    d.read("list_privileged_accounts", show=lambda a: f"{a['display_name']:<16} {a['role']:<14} 2FA={a['has_2fa']}")
    d.say("Access request: add Tom to @finance-team")
    d.read("get_account", {"account": "tom.ng@acme.example"}, lambda a: f"{a['display_name']} ({a['kind']})")
    d.write("add_to_group", {"account": "tom.ng@acme.example", "group": "finance-team"})
    d.read("list_group_members", {"group": "finance-team"}, lambda a: f"{a['display_name']} {a['status']}")
    d.say("Leaver Li Wei: groups, then deactivate (approval)")
    d.s.sources.poll("account_changes", reset=True)          # change feed starts watching from now
    d.read("list_account_groups", {"account": "li.wei@acme.example"}, lambda g: f"@{g['name']} managed={g['managed']}")
    d.approved("remove_from_group", {"account": "li.wei@acme.example", "group": "finance-team"}, "lab-reviewer")
    d.approved("deactivate_account", {"account": "li.wei@acme.example"}, "lab-reviewer")
    d.say("Change feed picks up the deactivation")
    for e in d.s.sources.poll("account_changes")["data"]:
        print(f"        - {e['action']} {e['target']}")
    d.say("Guardrails")
    d.write("add_to_group", {"account": "UBOT", "group": "finance-team"}, "denied")
    d.write("add_to_group", {"account": "tom.ng@acme.example", "group": "admins"}, "denied")
    d.write("remove_from_group", {"account": "ana.ruiz@acme.example", "group": "oncall"}, "denied")
    d.write("deactivate_account", {"account": "it.admin@acme.example"}, "denied")
    d.write("deactivate_account", {"account": "dev@partner.example"}, "denied")
    return d.finish()


ALL_SCENARIOS = {"jira": jira, "confluence": confluence, "servicenow": servicenow, "intune": intune, "slack": slack}
# A per-app bundle ships one connector: only offer the scenarios whose connector is present.
SCENARIOS = {name: fn for name, fn in ALL_SCENARIOS.items() if (ROOT / "connectors" / name).is_dir()}

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("connector", choices=[*SCENARIOS, "all"])
    name = ap.parse_args().connector
    codes = [SCENARIOS[n]() for n in (SCENARIOS if name == "all" else [name])]
    sys.exit(max(codes))
