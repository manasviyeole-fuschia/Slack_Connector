"""Demo connector: the reference implementation every new connector copies.

Read top to bottom once. Every capability follows the same shape:
  read  -> one method, returns canonical objects
  write -> plan / precheck / apply / verify / rollback
The framework does everything else (inputs, policy, approvals, audit, retries).
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any, Iterator

from acf import Account, Connector, Event, Group, Plan, Ref
from acf.errors import ACFError, NotFound
from acf.transport import HttpClient, LinkHeader, seg

STATUS = {"STAGED": "pending", "PROVISIONED": "pending", "ACTIVE": "active",
          "LOCKED_OUT": "locked", "SUSPENDED": "suspended", "DEPROVISIONED": "disabled"}


class DemoConnector(Connector):
    pager = LinkHeader()

    @classmethod
    def build_http(cls, settings, auth, transport=None):
        if transport is None and settings.get("simulated"):
            transport = _fake_vendor_class()(settings.get("state_file"), rate_limit_every=7)
        return HttpClient(settings["base_url"], auth, transport=transport)

    # ------------------------------------------------------------ mapping
    def to_account(self, u: dict[str, Any]) -> Account:
        login = u.get("login", "")
        return Account(id=self.cid(u["id"]), username=login.lower() or None,
                       email=login.lower() or None, display_name=u.get("name"),
                       status=STATUS.get(u.get("status", ""), None),
                       kind="service" if login.startswith("svc-") else "human",
                       department=u.get("dept"), native=u)

    def to_group(self, g: dict[str, Any]) -> Group:
        return Group(id=self.cid(g["id"]), name=g["name"], kind="security",
                     membership_source="direct", native=g)

    # ------------------------------------------------------------ lookups
    def _find_user(self, account: str) -> dict[str, Any]:
        if "@" not in account:
            try:
                return self.http.get_json(f"/api/users/{seg(account)}")
            except NotFound:
                pass
        for u in self.pager.items(self.http, "/api/users", {"q": account.lower()}):
            if u["login"].lower() == account.lower():
                return u
        raise ACFError(f"account '{account}' not found")

    def _find_group(self, group: str) -> dict[str, Any]:
        for g in self.pager.items(self.http, "/api/groups"):
            if g["name"].lower() == group.lower() or g["id"] == group:
                return g
        raise ACFError(f"group '{group}' not found")

    def _member_ids(self, gid: str) -> set[str]:
        return {u["id"] for u in self.pager.items(self.http, f"/api/groups/{seg(gid)}/users")}

    def _managed(self) -> set[str]:
        return {n.lower() for n in self.scope.get("managed_groups", [])}

    # ------------------------------------------------------------ contract
    def check_connection(self) -> dict[str, Any]:
        users = list(self.pager.items(self.http, "/api/users", limit=1))
        return {"ok": True, "sample_accounts": len(users)}

    def in_scope(self, ref: Ref) -> bool:
        if ref.type == "Group":
            return (ref.name or "").lower() in self._managed()
        if ref.type == "Account":
            uid = ref.id.rsplit(":", 1)[-1]
            groups = self.http.get_json(f"/api/users/{seg(uid)}/groups") or []
            return any(g["name"].lower() in self._managed() for g in groups)
        return False

    # ------------------------------------------------------------ reads
    def list_accounts(self, query: str | None = None) -> Iterator[Account]:
        params = {"q": query.lower()} if query else {}
        for u in self.pager.items(self.http, "/api/users", params):
            yield self.to_account(u)

    def get_account(self, account: str) -> Account:
        return self.to_account(self._find_user(account))

    def list_groups(self) -> Iterator[dict[str, Any]]:
        managed = self._managed()
        for g in self.pager.items(self.http, "/api/groups"):
            yield {**self.to_group(g).to_dict(), "managed": g["name"].lower() in managed}

    def list_group_members(self, group: str) -> Iterator[Account]:
        g = self._find_group(group)
        for u in self.pager.items(self.http, f"/api/groups/{seg(g['id'])}/users"):
            yield self.to_account(u)

    def get_events(self, account: str | None = None, limit: int = 50) -> Iterator[Event]:
        uid = self._find_user(account)["id"] if account else None
        for e in self.pager.items(self.http, "/api/logs", limit=500):
            if uid and e.get("actor") != uid:
                continue
            yield Event(id=self.cid(e["id"]), time=e["time"],
                        actor=self.cid(e["actor"]) if e.get("actor") else None,
                        action=e["action"], target=e.get("target"), result=e["result"],
                        reason=e.get("reason"), native=e)
            limit -= 1
            if limit <= 0:
                return

    # ------------------------------------------------------------ add_to_group
    def _membership_plan(self, capability: str, account: str, group: str, add: bool) -> Plan:
        u, g = self._find_user(account), self._find_group(group)
        is_member = u["id"] in self._member_ids(g["id"])
        verb = "add" if add else "remove"
        return Plan(
            capability=capability, inputs={"account": account, "group": group},
            targets=[Ref("Account", self.cid(u["id"]), u["login"]),
                     Ref("Group", self.cid(g["id"]), g["name"])],
            summary=f"{verb} {u['login']} {'to' if add else 'from'} {g['name']}",
            before={"member": is_member}, after={"member": add},
            noop=(is_member == add), data={"uid": u["id"], "gid": g["id"]})

    def plan_add_to_group(self, account: str, group: str) -> Plan:
        return self._membership_plan("add_to_group", account, group, add=True)

    def precheck_add_to_group(self, plan: Plan) -> list[str]:
        u = self.http.get_json(f"/api/users/{seg(plan.data['uid'])}")
        return [] if u["status"] == "ACTIVE" else [f"account is {STATUS.get(u['status'], 'not active')}"]

    def apply_add_to_group(self, plan: Plan) -> dict[str, Any]:
        self.http.request("PUT", f"/api/groups/{seg(plan.data['gid'])}/users/{seg(plan.data['uid'])}")
        return {}

    def verify_add_to_group(self, plan: Plan, result: dict[str, Any]) -> bool:
        return plan.data["uid"] in self._member_ids(plan.data["gid"])

    def rollback_add_to_group(self, plan: Plan, result: dict[str, Any]) -> None:
        self.http.request("DELETE", f"/api/groups/{seg(plan.data['gid'])}/users/{seg(plan.data['uid'])}")

    # ------------------------------------------------------------ remove_from_group
    def plan_remove_from_group(self, account: str, group: str) -> Plan:
        return self._membership_plan("remove_from_group", account, group, add=False)

    def apply_remove_from_group(self, plan: Plan) -> dict[str, Any]:
        self.http.request("DELETE", f"/api/groups/{seg(plan.data['gid'])}/users/{seg(plan.data['uid'])}")
        return {}

    def verify_remove_from_group(self, plan: Plan, result: dict[str, Any]) -> bool:
        return plan.data["uid"] not in self._member_ids(plan.data["gid"])

    def rollback_remove_from_group(self, plan: Plan, result: dict[str, Any]) -> None:
        self.http.request("PUT", f"/api/groups/{seg(plan.data['gid'])}/users/{seg(plan.data['uid'])}")

    # ------------------------------------------------------------ disable_account
    def plan_disable_account(self, account: str) -> Plan:
        u = self._find_user(account)
        status = STATUS.get(u["status"])
        return Plan(capability="disable_account", inputs={"account": account},
                    targets=[Ref("Account", self.cid(u["id"]), u["login"])],
                    summary=f"disable {u['login']}", before={"status": status},
                    after={"status": "disabled"}, noop=(status == "disabled"),
                    data={"uid": u["id"]})

    def apply_disable_account(self, plan: Plan) -> dict[str, Any]:
        self.http.request("POST", f"/api/users/{seg(plan.data['uid'])}/lifecycle/deactivate")
        return {}

    def verify_disable_account(self, plan: Plan, result: dict[str, Any]) -> bool:
        return self.http.get_json(f"/api/users/{seg(plan.data['uid'])}")["status"] == "DEPROVISIONED"

    def rollback_disable_account(self, plan: Plan, result: dict[str, Any]) -> None:
        self.http.request("POST", f"/api/users/{seg(plan.data['uid'])}/lifecycle/activate")

    # ------------------------------------------------------------ bulk_add_to_group (async)
    def plan_bulk_add_to_group(self, group: str, accounts: str) -> Plan:
        g = self._find_group(group)
        users = [self._find_user(a.strip()) for a in accounts.split(",") if a.strip()]
        members = self._member_ids(g["id"])
        missing = [u for u in users if u["id"] not in members]
        return Plan(capability="bulk_add_to_group", inputs={"group": group, "accounts": accounts},
                    targets=[Ref("Group", self.cid(g["id"]), g["name"])]
                    + [Ref("Account", self.cid(u["id"]), u["login"]) for u in users],
                    summary=f"add {len(missing)} account(s) to {g['name']} (background job)",
                    before={"members_missing": len(missing)}, after={"members_missing": 0},
                    noop=not missing, data={"gid": g["id"], "uids": [u["id"] for u in missing]})


    def apply_bulk_add_to_group(self, plan: Plan) -> dict[str, Any]:
        started = self.http.send_json("POST", f"/api/jobs/groups/{seg(plan.data['gid'])}/members",
                                      {"user_ids": plan.data["uids"]})
        return {"job": started["job_id"]}


    def poll_bulk_add_to_group(self, plan: Plan, handle: str) -> dict[str, Any]:
        status = self.http.get_json(f"/api/jobs/{seg(handle)}")["status"]
        return {"state": {"RUNNING": "running", "COMPLETED": "succeeded"}.get(status, "failed"), "detail": status}


    def verify_bulk_add_to_group(self, plan: Plan, result: dict[str, Any]) -> bool:
        members = self._member_ids(plan.data["gid"])
        return all(uid in members for uid in plan.data["uids"])


    def rollback_bulk_add_to_group(self, plan: Plan, result: dict[str, Any]) -> None:
        for uid in plan.data["uids"]:
            self.http.request("DELETE", f"/api/groups/{seg(plan.data['gid'])}/users/{seg(uid)}")


def _fake_vendor_class():
    """Load fake_vendor.py from this folder (connectors are folders, not packages)."""
    path = Path(__file__).with_name("fake_vendor.py")
    spec = importlib.util.spec_from_file_location("acf_demo_fake_vendor", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.FakeVendor
