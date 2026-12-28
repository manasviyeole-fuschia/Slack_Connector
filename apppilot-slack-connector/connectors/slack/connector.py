"""Slack connector: Web API for reads and user groups, SCIM v2 for (de)activation.

Endpoints:
  Web API  https://slack.com/api/<method>
    auth.test                 connection check
    users.list                accounts (cursor paging; includes deactivated, bots, guests)
    users.info, users.lookupByEmail
    usergroups.list           user groups (include_users, include_disabled)
    usergroups.users.list     members of one user group
    usergroups.users.update   REPLACES the whole member list (no add/remove-one call)
  SCIM v2  https://api.slack.com/scim/v2/Users/{id}
    GET / PATCH active        deactivate and reactivate (Business+ or Enterprise Grid)

Slack-specific rules built in:
  * The Web API answers HTTP 200 even for errors, with {"ok": false, "error": "..."}.
    Every call goes through _api(), which checks `ok` and maps Slack's error string to a
    canonical code - so an error page can never be mistaken for an empty result.
  * Paging follows response_metadata.next_cursor until it is empty; never "page smaller
    than limit" (Slack's own guidance).
  * usergroups.users.update is read-modify-write: the plan records the current list,
    the apply re-reads it, and verify checks the result. A user group cannot be emptied
    this way, and Slack-managed groups (admins/owners) are refused.
  * Account kinds: bots, app and workflow users and Slackbot are services; guests
    (is_restricted / is_ultra_restricted) and people from another team (Slack Connect)
    are guests; deactivated users are disabled and invited users pending.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterator

from acf import Account, Event, Group, Plan, Ref
from acf.connector import Connector
from acf.errors import ACFError, ManifestError, ResultTruncated
from acf.transport import HttpClient

WEB = "https://slack.com"
SCIM = "https://api.slack.com/scim/v2"
SCIM_PATCH = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
ERRORS = {
    "unauthenticated": {"invalid_auth", "not_authed", "token_revoked", "token_expired", "account_inactive"},
    "permission_denied": {"missing_scope", "not_allowed_token_type", "no_permission", "permission_denied",
                          "paid_teams_only", "plan_upgrade_required", "team_access_not_granted"},
    "not_found": {"user_not_found", "users_not_found", "no_such_subteam", "subteam_not_found"},
    "throttled": {"ratelimited", "rate_limited"},
    "invalid_input": {"invalid_cursor", "invalid_arguments", "invalid_users", "invalid_user",
                      "invalid_array_arg", "single_channel_guests_cannot_be_added"},
    "unavailable": {"fatal_error", "internal_error", "service_unavailable", "request_timeout"},
}
CODE_FOR = {err: code for code, errs in ERRORS.items() for err in errs}


class SlackError(ACFError):
    """A Web API answer with ok=false. Carries Slack's error string (never message text)."""

    def __init__(self, method: str, error: str):
        super().__init__(f"Slack {method} failed: {error}", CODE_FOR.get(error, "vendor_error"))
        self.error = error


class SlackConnector(Connector):

    @classmethod
    def build_http(cls, settings: dict[str, Any], auth, transport=None) -> HttpClient:
        if settings.get("base_url", WEB) != WEB:
            raise ManifestError("Slack connector talks to https://slack.com only")
        return HttpClient(WEB, auth, transport=transport, extra_hosts=("api.slack.com",))

    # ------------------------------------------------------------ Web API helpers
    def _api(self, method: str, params: dict[str, Any] | None = None, body: dict[str, Any] | None = None):
        if body is None:
            data = self.http.get_json(f"/api/{method}", params=params) or {}
        else:
            data = self.http.send_json("POST", f"/api/{method}", body) or {}
        if not data.get("ok"):
            raise SlackError(method, str(data.get("error") or "unknown_error"))
        return data

    def _paged(self, method: str, key: str, params: dict[str, Any] | None = None,
               limit: int | None = None) -> Iterator[dict[str, Any]]:
        params, count = {**(params or {}), "limit": 200}, 0
        for _ in range(2000):                                    # page budget: 400k records
            data = self._api(method, params)
            for item in data.get(key) or []:
                yield item
                count += 1
                if limit is not None and count >= limit:
                    return
            cursor = (data.get("response_metadata") or {}).get("next_cursor")
            if not cursor:
                return
            params = {**params, "cursor": cursor}
        raise ResultTruncated(f"{method}: page budget reached")

    # ------------------------------------------------------------ mapping
    def transform_slack_status(self, deleted, record) -> str:
        if deleted:
            return "disabled"
        return "pending" if record.get("is_invited_user") else "active"

    def transform_slack_kind(self, user_id, record) -> str:
        if record.get("is_bot") or record.get("is_app_user") or record.get("is_workflow_bot") \
                or user_id == "USLACKBOT":
            return "service"
        home = self.settings.get("team_id")
        if record.get("is_restricted") or record.get("is_ultra_restricted") \
                or (home and record.get("team_id") and record["team_id"] != home):
            return "guest"
        return "human"

    def transform_slack_time(self, value, record) -> str | None:
        if not value:
            return None
        return datetime.fromtimestamp(int(value), tz=timezone.utc).isoformat().replace("+00:00", "Z")

    def transform_slack_group_source(self, _id, record) -> str:
        return "rule" if record.get("auto_type") else "direct"

    def to_account(self, u: dict[str, Any]) -> Account:
        return self.mapper.map("Account", u)

    def to_group(self, g: dict[str, Any]) -> Group:
        return self.mapper.map("Group", g)

    # ------------------------------------------------------------ lookups (exact only)
    def _user(self, account: str) -> dict[str, Any]:
        if "@" in account:
            return self._api("users.lookupByEmail", {"email": account})["user"]
        return self._api("users.info", {"user": account})["user"]

    def _groups(self, with_users: bool = False) -> list[dict[str, Any]]:
        params = {"include_disabled": "true", "include_count": "true"}
        if with_users:
            params["include_users"] = "true"
        return self._api("usergroups.list", params).get("usergroups") or []

    def _group(self, handle: str) -> dict[str, Any]:
        h = handle.lstrip("@").lower()
        hits = [g for g in self._groups() if h in ((g.get("handle") or "").lower(), (g.get("name") or "").lower())]
        if len(hits) != 1:
            raise ACFError(f"Slack user group '{handle}' not found", "not_found")
        return hits[0]

    def _members(self, group_id: str) -> list[str]:
        return list(self._api("usergroups.users.list", {"usergroup": group_id, "include_disabled": "true"})
                    .get("users") or [])

    def _managed(self) -> set[str]:
        return {g.lstrip("@").lower() for g in self.scope.get("managed_groups", [])}

    def _domains(self) -> tuple[str, ...]:
        return tuple("@" + d.lower().lstrip("@") for d in self.scope.get("account_domains", []))

    # ------------------------------------------------------------ contract
    def check_connection(self) -> dict[str, Any]:
        me = self._api("auth.test")
        return {"ok": True, "team": me.get("team_id"), "as": me.get("user_id")}

    def in_scope(self, ref: Ref) -> bool:
        if ref.type == "Group":
            return (ref.name or "").lstrip("@").lower() in self._managed()
        if ref.type == "Account":
            uid = ref.id.rsplit(":", 1)[-1]
            u = self._user(uid)
            # Only human and guest accounts can be managed.
            if self.transform_slack_kind(u.get("id"), u) not in ("human", "guest"):
                return False
            # Allow explicitly listed Slack user IDs.
            allowed_accounts = {
                str(account).lower()
                for account in self.scope.get("managed_accounts", [])
            }
            if uid.lower() in allowed_accounts:
                return True
            # Otherwise, use the email-domain restriction.
            email = ((u.get("profile") or {}).get("email") or "").lower()
            return bool(self._domains()) and email.endswith(self._domains())
        return False

    # ------------------------------------------------------------ reads
    def list_accounts(self, include_deactivated: bool = True, limit: int = 100_000) -> Iterator[Account]:
        users = self._paged("users.list", "members", limit=limit)
        if not include_deactivated:
            users = (u for u in users if not u.get("deleted"))
        yield from self.map_each(users, self.to_account, "account")

    def get_account(self, account: str) -> dict[str, Any]:
        u = self._user(account)
        return {**self.to_account(u).to_dict(), "is_admin": bool(u.get("is_admin")),
                "is_owner": bool(u.get("is_owner")), "has_2fa": u.get("has_2fa"), "team_id": u.get("team_id")}

    def list_privileged_accounts(self) -> Iterator[dict[str, Any]]:
        for u in self._paged("users.list", "members"):
            if u.get("deleted") or not (u.get("is_admin") or u.get("is_owner")):
                continue
            role = "primary_owner" if u.get("is_primary_owner") else "owner" if u.get("is_owner") else "admin"
            yield {**self.to_account(u).to_dict(), "role": role, "has_2fa": u.get("has_2fa")}

    def list_groups(self) -> Iterator[dict[str, Any]]:
        managed = self._managed()
        for raw in self._groups():
            for g in self.map_each([raw], self.to_group, "user group"):
                yield {**g.to_dict(), "handle": raw.get("handle"), "user_count": raw.get("user_count"),
                       "disabled": bool(raw.get("date_delete")),
                       "managed": (raw.get("handle") or "").lower() in managed}

    def list_group_members(self, group: str) -> Iterator[Account]:
        g = self._group(group)
        for uid in self._members(g["id"]):
            yield from self.map_each([self._api("users.info", {"user": uid})["user"]], self.to_account, "account")

    def list_account_groups(self, account: str) -> Iterator[dict[str, Any]]:
        u = self._user(account)
        managed = self._managed()
        for raw in self._groups(with_users=True):
            if u["id"] in (raw.get("users") or []):
                yield {**self.to_group(raw).to_dict(), "handle": raw.get("handle"),
                       "managed": (raw.get("handle") or "").lower() in managed}

    # ------------------------------------------------------------ event source
    def source_account_changes(self, cursor: str | None) -> tuple[list[Event], str | None]:
        """Users whose profile or status changed since the cursor (users.list 'updated',
        unix seconds). Walks the whole user list each poll - fine for POC-sized
        workspaces; Enterprise Grid should use the Audit Logs API instead."""
        users = list(self._paged("users.list", "members"))
        newest = max([int(u.get("updated") or 0) for u in users] + [int(cursor or 0)])
        if cursor is None:
            return [], str(newest)
        events = [Event(id=self.cid(f"{u['id']}@{u.get('updated')}"),
                        time=self.transform_slack_time(u.get("updated"), u),
                        action="account_deactivated" if u.get("deleted") else "account_changed",
                        target=self.cid(u["id"]))
                  for u in users if u.get("id") and int(u.get("updated") or 0) > int(cursor)]
        return events, str(newest)

    # ------------------------------------------------------------ user group membership
    def _membership_plan(self, capability: str, account: str, group: str, add: bool) -> Plan:
        u, g = self._user(account), self._group(group)
        members = self._members(g["id"])
        member = u["id"] in members
        name = (u.get("profile") or {}).get("real_name") or u.get("real_name") or u.get("name")
        return Plan(capability=capability, inputs={"account": account, "group": group},
                    targets=[Ref("Account", self.cid(u["id"]), name), Ref("Group", self.cid(g["id"]), g.get("handle"))],
                    summary=f"{'add' if add else 'remove'} {name} {'to' if add else 'from'} Slack user group "
                            f"@{g.get('handle')}",
                    before={"member": member, "member_count": len(members)}, after={"member": add},
                    noop=(member == add),
                    data={"user": u["id"], "group": g["id"], "kind": self.transform_slack_kind(u["id"], u),
                          "deleted": bool(u.get("deleted")), "auto_type": g.get("auto_type"),
                          "disabled": bool(g.get("date_delete"))})

    def _write_members(self, plan: Plan, add: bool) -> dict[str, Any]:
        current = self._members(plan.data["group"])          # re-read right before writing
        if add:
            wanted = current + [plan.data["user"]] if plan.data["user"] not in current else current
        else:
            wanted = [m for m in current if m != plan.data["user"]]
        if not wanted:
            raise ACFError("Slack cannot empty a user group this way (it would need usergroups.disable)",
                           "conflict")
        self._api("usergroups.users.update", body={"usergroup": plan.data["group"], "users": ",".join(wanted)})
        return {"previous": current}

    def _common_prechecks(self, plan: Plan) -> list[str]:
        problems = []
        if plan.data["auto_type"]:
            problems.append("this user group is managed by Slack (admins/owners) and cannot be edited")
        if plan.data["disabled"]:
            problems.append("this user group is disabled")
        return problems

    def plan_add_to_group(self, account: str, group: str) -> Plan:
        return self._membership_plan("add_to_group", account, group, True)

    def precheck_add_to_group(self, plan: Plan) -> list[str]:
        problems = self._common_prechecks(plan)
        if plan.data["deleted"]:
            problems.append("account is deactivated; access is only added to active people")
        if plan.data["kind"] != "human":
            problems.append(f"Slack does not allow {plan.data['kind']} accounts in user groups")
        return problems

    def apply_add_to_group(self, plan: Plan) -> dict[str, Any]:
        return self._write_members(plan, True)

    def verify_add_to_group(self, plan: Plan, result: dict[str, Any]) -> bool:
        return plan.data["user"] in self._members(plan.data["group"])

    def rollback_add_to_group(self, plan: Plan, result: dict[str, Any]) -> None:
        self._write_members(plan, False)

    def plan_remove_from_group(self, account: str, group: str) -> Plan:
        return self._membership_plan("remove_from_group", account, group, False)

    def precheck_remove_from_group(self, plan: Plan) -> list[str]:
        problems = self._common_prechecks(plan)
        if plan.before.get("member_count") == 1 and plan.before.get("member"):
            problems.append("this is the group's last member; Slack cannot empty a user group")
        return problems

    def apply_remove_from_group(self, plan: Plan) -> dict[str, Any]:
        return self._write_members(plan, False)

    def verify_remove_from_group(self, plan: Plan, result: dict[str, Any]) -> bool:
        return plan.data["user"] not in self._members(plan.data["group"])

    def rollback_remove_from_group(self, plan: Plan, result: dict[str, Any]) -> None:
        self._write_members(plan, True)

    # ------------------------------------------------------------ deactivate / reactivate (SCIM)
    def _scim_active(self, user_id: str) -> bool:
        return bool(self.http.get_json(f"{SCIM}/Users/{user_id}").get("active"))

    def _set_active(self, user_id: str, active: bool) -> None:
        self.http.send_json("PATCH", f"{SCIM}/Users/{user_id}", {
            "schemas": [SCIM_PATCH], "Operations": [{"op": "replace", "path": "active", "value": active}]})

    def _activation_plan(self, capability: str, account: str, active: bool) -> Plan:
        u = self._user(account)
        name = (u.get("profile") or {}).get("real_name") or u.get("name")
        is_active = not u.get("deleted")
        return Plan(capability=capability, inputs={"account": account},
                    targets=[Ref("Account", self.cid(u["id"]), name)],
                    summary=f"{'reactivate' if active else 'deactivate'} Slack account {name} "
                            f"({(u.get('profile') or {}).get('email') or u['id']})",
                    before={"active": is_active}, after={"active": active}, noop=(is_active == active),
                    data={"user": u["id"], "privileged": bool(u.get("is_admin") or u.get("is_owner"))})

    def plan_deactivate_account(self, account: str) -> Plan:
        return self._activation_plan("deactivate_account", account, False)

    def precheck_deactivate_account(self, plan: Plan) -> list[str]:
        return ["account is a workspace admin or owner; deactivate it outside App Pilot"] \
            if plan.data["privileged"] else []

    def apply_deactivate_account(self, plan: Plan) -> dict[str, Any]:
        self._set_active(plan.data["user"], False)
        return {}

    def verify_deactivate_account(self, plan: Plan, result: dict[str, Any]) -> bool:
        return not self._scim_active(plan.data["user"])

    def rollback_deactivate_account(self, plan: Plan, result: dict[str, Any]) -> None:
        self._set_active(plan.data["user"], True)

    def plan_reactivate_account(self, account: str) -> Plan:
        return self._activation_plan("reactivate_account", account, True)

    def precheck_reactivate_account(self, plan: Plan) -> list[str]:
        return ["account is a workspace admin or owner; reactivate it outside App Pilot"] \
            if plan.data["privileged"] else []

    def apply_reactivate_account(self, plan: Plan) -> dict[str, Any]:
        self._set_active(plan.data["user"], True)
        return {}

    def verify_reactivate_account(self, plan: Plan, result: dict[str, Any]) -> bool:
        return self._scim_active(plan.data["user"])

    def rollback_reactivate_account(self, plan: Plan, result: dict[str, Any]) -> None:
        self._set_active(plan.data["user"], False)
