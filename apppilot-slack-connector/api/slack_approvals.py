"""Shared Slack approval handler for Socket Mode and future signed HTTP interactivity.

Mapping rules:
- Map Slack user to an app user by (org_id, connected_workspace_id, slack_user_id).
- Email is used ONLY for the first link, and ONLY for an active full member of the
  connected Slack workspace (refuse guests, external users, bots, deleted users, unmatched).
- Slack workspace roles (Admin, Owner, Primary Owner) never grant app roles automatically.
- Approval decision checks DB 'approver' role and org 'requester_cannot_approve_own' rule.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from acf.errors import ACFError, PolicyDenied

from .db import AppDatabase


def _validate_slack_member(slack_user: dict[str, Any], connected_workspace_id: str) -> str:
    """Validate that Slack user is an active full workspace member; return normalized email."""
    uid = str(slack_user.get("id") or "").strip()
    if not uid or uid == "USLACKBOT":
        raise PolicyDenied("bots cannot decide approval requests")
    if slack_user.get("is_bot") or slack_user.get("is_app_user"):
        raise PolicyDenied("bots and app users cannot decide approval requests")
    if slack_user.get("deleted"):
        raise PolicyDenied("deactivated Slack users cannot decide approval requests")
    if slack_user.get("is_restricted") or slack_user.get("is_ultra_restricted"):
        raise PolicyDenied("guest Slack users cannot decide approval requests")
    if slack_user.get("is_stranger"):
        raise PolicyDenied("external Slack users cannot decide approval requests")

    user_team = str(slack_user.get("team_id") or "").strip()
    if connected_workspace_id and user_team and user_team != connected_workspace_id:
        raise PolicyDenied("Slack user does not belong to the connected workspace")

    profile = slack_user.get("profile") or {}
    if profile.get("email_verified") is False:
        raise PolicyDenied("Slack user email is not verified")
    email = str(profile.get("email") or "").strip().lower()
    if not email or "@" not in email:
        raise PolicyDenied("unmatched Slack user: email address is missing")
    return email


def resolve_slack_approver_user(
    db: AppDatabase,
    *,
    org_id: str,
    connected_workspace_id: str,
    slack_user_id: str,
    payload_team_id: str | None = None,
    fetch_slack_user: Callable[[str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resolve and validate a Slack actor against app users by workspace_id + slack_user_id."""
    if not connected_workspace_id:
        raise PolicyDenied("connected workspace ID is required to map Slack approvers")
    if payload_team_id and payload_team_id != connected_workspace_id:
        raise PolicyDenied("Slack interaction workspace does not match the connected workspace")
    if not slack_user_id or slack_user_id == "USLACKBOT":
        raise PolicyDenied("bots cannot decide approval requests")

    slack_profile: dict[str, Any] | None = None
    if fetch_slack_user is not None:
        slack_profile = fetch_slack_user(slack_user_id)
        if not isinstance(slack_profile, dict) or not slack_profile.get("id"):
            raise PolicyDenied("unmatched Slack user")
        # Always enforce member eligibility checks even after linking.
        _validate_slack_member(slack_profile, connected_workspace_id)

    link = db.get_slack_user_link(org_id, connected_workspace_id, slack_user_id)
    if link:
        user = db.get_user(link["user_id"])
        if not user or user["status"] != "active":
            raise PolicyDenied("linked app user is missing or disabled")
        return user

    if slack_profile is None:
        raise PolicyDenied("unmatched Slack user (profile lookup unavailable)")

    email = _validate_slack_member(slack_profile, connected_workspace_id)
    user = db.get_user_by_email(org_id, email)
    if not user or user["status"] != "active":
        raise PolicyDenied("unmatched Slack user: no active app account matches this email")

    db.link_slack_user(org_id, connected_workspace_id, slack_user_id, user["id"], linked_via="email_first_link")
    return user


def handle_slack_approval_action(
    *,
    db: AppDatabase,
    org_id: str,
    connected_workspace_id: str,
    slack_user_id: str,
    request_id: str,
    decision: str,
    payload_team_id: str | None = None,
    fetch_slack_user: Callable[[str], dict[str, Any]] | None = None,
    on_approved: Callable[[dict[str, Any], dict[str, Any]], str | None] | None = None,
    on_denied: Callable[[dict[str, Any], dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Shared handler: maps Slack user, enforces DB 'approver' role and self-approval policy."""
    if decision not in ("approved", "denied"):
        raise ACFError("decision must be 'approved' or 'denied'", "invalid_input")

    user = resolve_slack_approver_user(
        db,
        org_id=org_id,
        connected_workspace_id=connected_workspace_id,
        slack_user_id=slack_user_id,
        payload_team_id=payload_team_id,
        fetch_slack_user=fetch_slack_user,
    )
    if "approver" not in set(user["roles"]):
        raise PolicyDenied(f"app user '{user['email']}' does not hold the approver role")

    token_cipher: str | None = None
    if decision == "approved" and on_approved is not None:
        req = db.get_approval_request(org_id, request_id)
        if not req:
            raise ACFError("unknown approval request", "not_found")
        if req["status"] != "pending":
            raise PolicyDenied(f"approval request is already {req['status']}")
        org = db.get_organization(org_id)
        same_uid = bool(req["requester_user_id"] and user["id"] == req["requester_user_id"])
        same_name = bool(req["requester_name"] and user["email"].lower() == req["requester_name"].lower())
        if org["requester_cannot_approve_own"] and (same_uid or same_name):
            raise PolicyDenied("requester cannot approve their own request")
        token_cipher = on_approved(req, user)

    updated = db.decide_approval_request(
        org_id=org_id,
        request_id=request_id,
        actor_user_id=user["id"],
        actor_name=user["email"],
        actor_roles=user["roles"],
        decision=decision,
        acf_token_ciphertext=token_cipher,
    )
    if decision == "denied" and on_denied is not None:
        on_denied(updated, user)

    db.record_audit_event(
        org_id=org_id,
        target=updated["target"],
        actor=user["email"],
        action=f"approval_{decision}",
        capability=updated["capability"],
        event_target=request_id,
        result="ok",
        detail={"via": "slack", "slack_user_id": slack_user_id},
    )
    return {"request": updated, "actor": user}
