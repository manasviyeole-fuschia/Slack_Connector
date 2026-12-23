"""Slack approval bridge for the App Pilot API.

What it does
    1. When an operator requests an approval-tier change, it posts a message to the owner in Slack
       ("parth wants to remove X from @group") with Approve / Deny buttons.
    2. When the owner clicks a button, Slack tells this process (over Socket Mode, so no public URL is
       needed). The click is authenticated by Slack, so the Slack user id of the clicker is trusted:
       only ACF_OWNER_SLACK_ID may approve or deny.
    3. Approvals made on the dashboard also update the Slack message, and when the operator finally runs
       the change, the message shows the result.

It never changes Slack groups itself. The connector does that, after the normal approval rules.

Settings (all in .env; the bridge is OFF unless the first two are set):
    SLACK_BOT_TOKEN        xoxb-... bot token of the App Pilot Slack app (scope: chat:write)
    ACF_APPROVAL_CHANNEL   where requests are posted: the owner's Slack member id (U...) for a DM
                           from the bot, or a channel id (C...) the bot has been invited to
    SLACK_APP_TOKEN        xapp-... app-level token (scope: connections:write) - enables the buttons
    ACF_OWNER_SLACK_ID     the owner's Slack member id - the only person whose click counts
    ACF_DASHBOARD_URL      link shown in the message (default http://localhost:5173)
    ACF_SLACK_NOTIFY_LAB   set to 1 to also notify for the simulated slack-lab target (safe testing)
    SLACK_API_BASE         override the Slack API base URL (tests only)

Buttons need the optional package:  pip install websockets
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from typing import Any

import httpx

SLACK_API = os.environ.get("SLACK_API_BASE", "https://slack.com/api").rstrip("/")
APPROVE, DENY = "apppilot_approve", "apppilot_deny"


def _log(msg: str) -> None:
    print(f"slack-bridge: {msg}", file=sys.stderr, flush=True)


def esc(text: object) -> str:
    """Escape the three characters Slack treats as markup."""
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class SlackBridge:
    def __init__(self, registry: Any, lock: threading.Lock, owner_name: str):
        self.registry, self.lock, self.owner_name = registry, lock, owner_name
        self.bot_token = os.environ.get("SLACK_BOT_TOKEN") or ""
        self.app_token = os.environ.get("SLACK_APP_TOKEN") or ""
        self.channel = os.environ.get("ACF_APPROVAL_CHANNEL") or ""
        self.owner_slack_id = os.environ.get("ACF_OWNER_SLACK_ID") or ""
        self.dashboard = os.environ.get("ACF_DASHBOARD_URL", "http://localhost:5173").rstrip("/")
        self.notify_lab = os.environ.get("ACF_SLACK_NOTIFY_LAB") == "1"
        self.enabled = bool(self.bot_token and self.channel)
        self.interactive = False                     # True while the Socket Mode connection is up
        self._posts: dict[tuple[str, str], dict] = {}   # (target, request id) -> {channel, ts, error}
        self._mu = threading.Lock()
        self._http = httpx.Client(timeout=8.0)

    # ------------------------------------------------------------------ public status
    def public_status(self) -> dict:
        return {"enabled": self.enabled, "interactive": self.interactive,
                "buttons_configured": bool(self.app_token and self.owner_slack_id),
                "notifies_lab": self.notify_lab}

    def info(self, target: str, rid: str) -> dict:
        if not self.enabled:
            return {"enabled": False, "notified": False, "error": None}
        with self._mu:
            p = self._posts.get((target, rid))
        if not p:
            return {"enabled": True, "notified": False, "error": None}
        return {"enabled": True, "notified": p.get("ts") is not None, "error": p.get("error")}

    # ------------------------------------------------------------------ Slack calls
    def _call(self, method: str, payload: dict, token: str | None = None) -> dict:
        resp = self._http.post(f"{SLACK_API}/{method}", json=payload,
                               headers={"Authorization": f"Bearer {token or self.bot_token}"})
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(f"Slack {method} failed: {data.get('error', resp.status_code)}")
        return data

    def _applies(self, api: Any) -> bool:
        if not self.enabled:
            return False
        simulated = bool(api.session.connector.settings.get("simulated"))
        return self.notify_lab or not simulated

    # ------------------------------------------------------------------ messages
    def _request_blocks(self, api: Any, rid: str, requester: str, capability: str, summary: str,
                        tier: str) -> list[dict]:
        blocks: list[dict] = [
            {"type": "header", "text": {"type": "plain_text", "text": "Approval needed"}},
            {"type": "section", "text": {"type": "mrkdwn", "text": f"*{esc(requester)}* wants to {esc(summary)}."}},
            {"type": "section", "fields": [
                {"type": "mrkdwn", "text": f"*Action*\n`{esc(capability)}`"},
                {"type": "mrkdwn", "text": f"*Risk*\n{esc(tier)}"},
                {"type": "mrkdwn", "text": f"*Workspace*\n{esc(api.target)}"},
                {"type": "mrkdwn", "text": f"*Request*\n`{esc(rid)}`"},
            ]},
        ]
        if self.interactive and self.owner_slack_id:
            value = f"{api.target}|{rid}"
            blocks.append({"type": "actions", "elements": [
                {"type": "button", "style": "primary", "action_id": APPROVE, "value": value,
                 "text": {"type": "plain_text", "text": "Approve"}},
                {"type": "button", "style": "danger", "action_id": DENY, "value": value,
                 "text": {"type": "plain_text", "text": "Deny"}},
            ]})
            who = f"Only <@{self.owner_slack_id}> can decide here."
        else:
            who = "Open the dashboard to approve or deny."
        blocks.append({"type": "context", "elements": [
            {"type": "mrkdwn", "text": f"{who} {self.dashboard}/approvals"}]})
        return blocks

    @staticmethod
    def _outcome_blocks(title: str, detail: str) -> list[dict]:
        return [{"type": "header", "text": {"type": "plain_text", "text": title}},
                {"type": "section", "text": {"type": "mrkdwn", "text": detail}}]

    # ------------------------------------------------------------------ hooks called by the API
    def on_request(self, api: Any, rid: str, requester: str, capability: str, summary: str) -> None:
        """Post the approval request. Runs in a thread so the dashboard never waits on Slack."""
        if not self._applies(api):
            return
        tier = api._tier_of(capability)

        def work() -> None:
            key = (api.target, rid)
            try:
                data = self._call("chat.postMessage", {
                    "channel": self.channel,
                    "text": f"Approval needed: {requester} wants to {summary}",
                    "blocks": self._request_blocks(api, rid, requester, capability, summary, tier)})
                with self._mu:
                    self._posts[key] = {"channel": data.get("channel", self.channel), "ts": data.get("ts")}
            except Exception as exc:                 # Slack being unreachable must never break the request
                _log(f"could not post request {rid}: {exc}")
                with self._mu:
                    self._posts[key] = {"ts": None, "error": str(exc)}
        threading.Thread(target=work, daemon=True).start()

    def on_decision(self, api: Any, rid: str, decision: str, by: str, requester: str | None) -> None:
        """Replace the buttons with the outcome, whoever decided (Slack click or dashboard)."""
        who = f"<@{self.owner_slack_id}>" if self.owner_slack_id and by == self.owner_name else esc(by)
        if decision == "approved":
            self._update(api, rid, "Approved",
                         f"Approved by {who}. " + (f"*{esc(requester)}* can now run it from the dashboard."
                                                   if requester else ""))
        else:
            self._update(api, rid, "Denied", f"Denied by {who}. Nothing was changed.")

    def on_executed(self, api: Any, rid: str, status: str, message: str) -> None:
        title = "Applied" if status in ("applied", "noop") else "Did not apply"
        self._update(api, rid, title, esc(message))

    def _update(self, api: Any, rid: str, title: str, detail: str) -> None:
        with self._mu:
            p = dict(self._posts.get((api.target, rid)) or {})
        if not p.get("ts"):
            return

        def work() -> None:
            try:
                self._call("chat.update", {"channel": p["channel"], "ts": p["ts"], "text": f"{title}: {detail}",
                                           "blocks": self._outcome_blocks(title, detail)})
            except Exception as exc:
                _log(f"could not update message for {rid}: {exc}")
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ button clicks
    def _respond(self, url: str | None, text: str, replace: bool = False, blocks: list | None = None) -> None:
        if not url:
            return
        body: dict[str, Any] = {"text": text}
        if replace:
            body.update({"replace_original": True, "blocks": blocks or []})
        else:
            body["response_type"] = "ephemeral"          # only the clicker sees it
        try:
            self._http.post(url, json=body)
        except Exception as exc:
            _log(f"could not answer Slack: {exc}")

    def handle_interaction(self, payload: dict) -> str:
        """Process one Slack interaction. Returns a short result word (used by tests and logs)."""
        if payload.get("type") != "block_actions" or not payload.get("actions"):
            return "ignored"
        action = payload["actions"][0]
        if action.get("action_id") not in (APPROVE, DENY):
            return "ignored"
        url = payload.get("response_url")
        clicker = (payload.get("user") or {}).get("id", "")
        if not self.owner_slack_id or clicker != self.owner_slack_id:
            self._respond(url, f"Only <@{self.owner_slack_id}> can approve or deny this request.")
            return "not_owner"
        try:
            target, rid = str(action.get("value", "")).split("|", 1)
        except ValueError:
            return "bad_value"
        try:
            with self.lock:
                api = self.registry.get(target)
                if action["action_id"] == APPROVE:
                    out = api.approve(rid, {"approver": self.owner_name, "mfa": True}, reveal_token=False)
                    who = out.get("requester")
                    tail = f"*{esc(who)}* can now run it from the dashboard." if who else ""
                    done = ("Approved", f"Approved by <@{clicker}>. {tail}")
                else:
                    api.deny(rid, self.owner_name)
                    done = ("Denied", f"Denied by <@{clicker}>. Nothing was changed.")
        except Exception as exc:                     # expired, already handled, unknown id, not allowed
            self._respond(url, f"Could not complete that: {exc}")
            return "error"
        self._respond(url, done[0], replace=True, blocks=self._outcome_blocks(*done))
        return "approved" if action["action_id"] == APPROVE else "denied"

    # ------------------------------------------------------------------ Socket Mode
    def start(self) -> None:
        if not self.enabled:
            _log("off (set SLACK_BOT_TOKEN and ACF_APPROVAL_CHANNEL to turn it on)")
            return
        if not (self.app_token and self.owner_slack_id):
            _log("notifications only: set SLACK_APP_TOKEN and ACF_OWNER_SLACK_ID for Approve/Deny buttons")
            return
        try:
            import websockets  # noqa: F401
        except ImportError:
            _log("notifications only: run 'pip install websockets' to enable the Approve/Deny buttons")
            return
        threading.Thread(target=lambda: asyncio.run(self._socket_loop()), daemon=True).start()

    async def _socket_loop(self) -> None:
        import websockets
        delay = 1.0
        while True:
            try:
                data = await asyncio.to_thread(self._call, "apps.connections.open", {}, self.app_token)
                async with websockets.connect(data["url"]) as ws:
                    delay = 1.0
                    async for raw in ws:
                        msg = json.loads(raw)
                        kind = msg.get("type")
                        if kind == "hello":
                            self.interactive = True
                            _log("connected: Approve/Deny buttons are live")
                        elif kind == "disconnect":
                            break                    # Slack asks us to reconnect
                        if msg.get("envelope_id"):
                            await ws.send(json.dumps({"envelope_id": msg["envelope_id"]}))   # ack within 3 s
                        if kind == "interactive":
                            await asyncio.to_thread(self.handle_interaction, msg.get("payload") or {})
            except Exception as exc:
                _log(f"socket connection problem: {exc}")
            self.interactive = False
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30.0)