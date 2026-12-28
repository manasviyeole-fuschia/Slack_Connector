"""SQLite persistence layer: orgs, users, roles, service tokens, approvals, OAuth state & audit."""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from acf.errors import ACFError, PolicyDenied

from .security import generate_service_token, hash_token

VALID_ROLES = ("admin", "operator", "approver", "viewer")
ALLOWED_SERVICE_TOKEN_SCOPES = ("read", "run:read", "run:operator", "request_approval", "pause")
FORBIDDEN_SERVICE_TOKEN_SCOPES = {"approve", "deny", "admin", "approver", "execute"}


def _now() -> float:
    return time.time()


def _new_id(prefix: str = "") -> str:
    tok = secrets.token_hex(8)
    return f"{prefix}{tok}" if prefix else tok


class AppDatabase:
    """Thread-safe SQLite store with schema migrations, role checks, service tokens & approvals."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._migrate()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _migrate(self) -> None:
        with self._lock, self._connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute(
                """CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at REAL NOT NULL
                )"""
            )
            done = {
                r["version"]
                for r in db.execute("SELECT version FROM schema_migrations").fetchall()
            }
            if 1 not in done:
                self._apply_migration_v1(db)
            if 2 not in done:
                self._apply_migration_v2(db)
            if 3 not in done:
                self._apply_migration_v3(db)
            if 4 not in done:
                self._apply_migration_v4(db)
            if 5 not in done:
                self._apply_migration_v5(db)

    def _apply_migration_v1(self, db: sqlite3.Connection) -> None:
        now = _now()
        ddl_statements = [
            """CREATE TABLE IF NOT EXISTS organizations (
                id TEXT PRIMARY KEY,
                slug TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                domain TEXT,
                created_at REAL NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS org_settings (
                org_id TEXT PRIMARY KEY REFERENCES organizations(id) ON DELETE CASCADE,
                requester_cannot_approve_own INTEGER NOT NULL DEFAULT 1,
                updated_at REAL NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                email TEXT NOT NULL,
                display_name TEXT NOT NULL,
                subject TEXT,
                status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'disabled')),
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                UNIQUE(org_id, email)
            )""",
            """CREATE TABLE IF NOT EXISTS user_roles (
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                role TEXT NOT NULL CHECK(role IN ('admin', 'operator', 'approver', 'viewer')),
                assigned_by TEXT,
                assigned_at REAL NOT NULL,
                PRIMARY KEY(user_id, role)
            )""",
            """CREATE TABLE IF NOT EXISTS group_role_mappings (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                idp_group TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('admin', 'operator', 'approver', 'viewer')),
                created_by TEXT,
                created_at REAL NOT NULL,
                UNIQUE(org_id, idp_group, role)
            )""",
            """CREATE TABLE IF NOT EXISTS slack_user_links (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                workspace_id TEXT NOT NULL,
                slack_user_id TEXT NOT NULL,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                linked_via TEXT NOT NULL,
                created_at REAL NOT NULL,
                UNIQUE(org_id, workspace_id, slack_user_id)
            )""",
            """CREATE TABLE IF NOT EXISTS service_tokens (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                scopes_json TEXT NOT NULL,
                created_by TEXT,
                created_at REAL NOT NULL,
                revoked_at REAL,
                last_used_at REAL,
                UNIQUE(org_id, name)
            )""",
            """CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                session_hash TEXT NOT NULL UNIQUE,
                expires_at REAL NOT NULL,
                created_at REAL NOT NULL,
                revoked_at REAL
            )""",
            """CREATE TABLE IF NOT EXISTS oidc_auth_states (
                state TEXT PRIMARY KEY,
                nonce TEXT NOT NULL,
                code_verifier TEXT NOT NULL,
                return_to TEXT NOT NULL,
                expires_at REAL NOT NULL,
                created_at REAL NOT NULL,
                used_at REAL
            )""",
            """CREATE TABLE IF NOT EXISTS connector_connections (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                app_type TEXT NOT NULL DEFAULT 'slack',
                target TEXT NOT NULL,
                workspace_id TEXT,
                workspace_name TEXT,
                workspace_url TEXT,
                install_mode TEXT,
                credential_storage TEXT NOT NULL DEFAULT 'encrypted_db',
                status TEXT NOT NULL DEFAULT 'pending',
                token_ciphertext TEXT,
                refresh_token_ciphertext TEXT,
                token_expires_at REAL,
                rotation_enabled INTEGER NOT NULL DEFAULT 0,
                last_refreshed_at REAL,
                scopes_json TEXT NOT NULL DEFAULT '[]',
                alerts_channel_enabled INTEGER NOT NULL DEFAULT 0,
                deactivate_enabled INTEGER NOT NULL DEFAULT 0,
                refresh_lease_owner TEXT,
                refresh_lease_until REAL,
                connected_by_user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                UNIQUE(org_id, app_type, target)
            )""",
            """CREATE TABLE IF NOT EXISTS connector_limits (
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                target TEXT NOT NULL,
                max_writes_per_hour INTEGER NOT NULL DEFAULT 20,
                ceiling TEXT NOT NULL DEFAULT 'Read and change',
                updated_by TEXT,
                updated_at REAL NOT NULL,
                PRIMARY KEY(org_id, target)
            )""",
            """CREATE TABLE IF NOT EXISTS connector_agent_access (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                target TEXT NOT NULL,
                agent_name TEXT NOT NULL,
                access_level TEXT NOT NULL DEFAULT 'read_only',
                enabled INTEGER NOT NULL DEFAULT 1,
                updated_by TEXT,
                updated_at REAL NOT NULL,
                UNIQUE(org_id, target, agent_name)
            )""",
            """CREATE TABLE IF NOT EXISTS approval_requests (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                app_type TEXT NOT NULL DEFAULT 'slack',
                target TEXT NOT NULL,
                connector_id TEXT NOT NULL,
                capability TEXT NOT NULL,
                plan_hash TEXT NOT NULL,
                requester_user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
                requester_name TEXT NOT NULL,
                summary TEXT NOT NULL,
                inputs_json TEXT,
                required_role TEXT NOT NULL DEFAULT 'approver',
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'approved', 'denied', 'executed', 'expired')),
                decided_by_user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
                decided_by_name TEXT,
                decided_at REAL,
                execution_status TEXT,
                execution_message TEXT,
                acf_token_ciphertext TEXT,
                created_at REAL NOT NULL,
                expires_at REAL,
                migrated_from TEXT,
                legacy_approvals_cleared INTEGER NOT NULL DEFAULT 0
            )""",
            """CREATE TABLE IF NOT EXISTS connector_audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                app_type TEXT NOT NULL DEFAULT 'slack',
                target TEXT NOT NULL,
                actor TEXT NOT NULL,
                action TEXT NOT NULL,
                capability TEXT,
                event_target TEXT,
                result TEXT NOT NULL,
                detail_json TEXT,
                created_at REAL NOT NULL
            )""",
        ]
        db.execute("BEGIN IMMEDIATE")
        try:
            for stmt in ddl_statements:
                db.execute(stmt)
            org_name = (os.environ.get("ORG_NAME") or "Default Organization").strip()
            org_domain = (os.environ.get("ORG_DOMAIN") or "").strip() or None
            db.execute(
                "INSERT OR IGNORE INTO organizations (id, slug, name, domain, created_at) VALUES (?, ?, ?, ?, ?)",
                ("default", "default", org_name, org_domain, now),
            )
            db.execute(
                "INSERT OR IGNORE INTO org_settings (org_id, requester_cannot_approve_own, updated_at) "
                "VALUES (?, 1, ?)",
                ("default", now),
            )
            db.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (1, ?)", (now,))
            db.execute("COMMIT")
        except Exception:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise

    def _apply_migration_v2(self, db: sqlite3.Connection) -> None:
        now = _now()
        user_cols = {r["name"] for r in db.execute("PRAGMA table_info(users)").fetchall()}
        oidc_cols = {r["name"] for r in db.execute("PRAGMA table_info(oidc_auth_states)").fetchall()}
        db.execute("BEGIN IMMEDIATE")
        try:
            if "issuer" not in user_cols:
                db.execute("ALTER TABLE users ADD COLUMN issuer TEXT")
            db.execute(
                """CREATE UNIQUE INDEX IF NOT EXISTS idx_users_issuer_subject
                   ON users(org_id, issuer, subject)
                   WHERE issuer IS NOT NULL AND subject IS NOT NULL"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS user_group_roles (
                       user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                       role TEXT NOT NULL CHECK(role IN ('admin', 'operator', 'approver', 'viewer')),
                       idp_group TEXT NOT NULL,
                       synced_at REAL NOT NULL,
                       PRIMARY KEY(user_id, role, idp_group)
                   )"""
            )
            if "expected_issuer" not in oidc_cols:
                db.execute("ALTER TABLE oidc_auth_states ADD COLUMN expected_issuer TEXT")

            # Mark any previously migrated legacy open requests as expired with an audit entry (keep rows).
            migrated_rows = db.execute(
                "SELECT * FROM approval_requests WHERE migrated_from IS NOT NULL AND status != 'expired'"
            ).fetchall()
            for row in migrated_rows:
                db.execute("UPDATE approval_requests SET status = 'expired' WHERE id = ?", (row["id"],))
                db.execute(
                    """INSERT INTO connector_audit_events (
                           org_id, app_type, target, actor, action, capability,
                           event_target, result, detail_json, created_at
                       ) VALUES (?, ?, ?, 'system:migration', 'approval_expired', ?, ?, 'expired', ?, ?)""",
                    (
                        row["org_id"],
                        row["app_type"],
                        row["target"],
                        row["capability"],
                        row["id"],
                        json.dumps({
                            "reason": "legacy migrated request expired; requester not mapped to app user",
                            "migrated_from": row["migrated_from"],
                            "requester_name": row["requester_name"],
                        }, sort_keys=True),
                        now,
                    ),
                )
            db.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (2, ?)", (now,))
            db.execute("COMMIT")
        except Exception:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise

    def _apply_migration_v3(self, db: sqlite3.Connection) -> None:
        now = _now()
        sess_cols = {r["name"] for r in db.execute("PRAGMA table_info(sessions)").fetchall()}
        db.execute("BEGIN IMMEDIATE")
        try:
            if "csrf_token" not in sess_cols:
                db.execute("ALTER TABLE sessions ADD COLUMN csrf_token TEXT")
            db.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (3, ?)", (now,))
            db.execute("COMMIT")
        except Exception:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise

    def _apply_migration_v4(self, db: sqlite3.Connection) -> None:
        now = _now()
        conn_cols = {r["name"] for r in db.execute("PRAGMA table_info(connector_connections)").fetchall()}
        lim_cols = {r["name"] for r in db.execute("PRAGMA table_info(connector_limits)").fetchall()}
        db.execute("BEGIN IMMEDIATE")
        try:
            if "reauth_days" not in conn_cols:
                db.execute("ALTER TABLE connector_connections ADD COLUMN reauth_days INTEGER NOT NULL DEFAULT 180")
            if "notify_group" not in conn_cols:
                db.execute(
                    "ALTER TABLE connector_connections ADD COLUMN notify_group TEXT NOT NULL DEFAULT 'IT Admins'"
                )
            if "test_summary_json" not in conn_cols:
                db.execute("ALTER TABLE connector_connections ADD COLUMN test_summary_json TEXT")
            if "paused" not in lim_cols:
                db.execute("ALTER TABLE connector_limits ADD COLUMN paused INTEGER NOT NULL DEFAULT 0")
            db.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (4, ?)", (now,))
            db.execute("COMMIT")
        except Exception:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise

    def _apply_migration_v5(self, db: sqlite3.Connection) -> None:
        now = _now()
        sess_cols = {r["name"] for r in db.execute("PRAGMA table_info(sessions)").fetchall()}
        ap_cols = {r["name"] for r in db.execute("PRAGMA table_info(approval_requests)").fetchall()}
        db.execute("BEGIN IMMEDIATE")
        try:
            if "session_roles_json" not in sess_cols:
                db.execute("ALTER TABLE sessions ADD COLUMN session_roles_json TEXT")
            if "decided_via" not in ap_cols:
                db.execute("ALTER TABLE approval_requests ADD COLUMN decided_via TEXT")
            db.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (5, ?)", (now,))
            db.execute("COMMIT")
        except Exception:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise

    # ---- Organizations & Settings -------------------------------------------------

    def get_organization(self, org_id: str = "default") -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
            if not row:
                raise ACFError(f"unknown organization '{org_id}'", "not_found")
            settings = db.execute("SELECT * FROM org_settings WHERE org_id = ?", (org_id,)).fetchone()
            out = dict(row)
            out["requester_cannot_approve_own"] = bool(
                settings["requester_cannot_approve_own"] if settings else 1
            )
            return out

    def update_org_settings(self, org_id: str, *, requester_cannot_approve_own: bool) -> dict[str, Any]:
        now = _now()
        with self._lock, self._connect() as db:
            db.execute(
                """INSERT INTO org_settings (org_id, requester_cannot_approve_own, updated_at)
                   VALUES (?, ?, ?)
                   ON CONFLICT(org_id) DO UPDATE SET
                       requester_cannot_approve_own = excluded.requester_cannot_approve_own,
                       updated_at = excluded.updated_at""",
                (org_id, 1 if requester_cannot_approve_own else 0, now),
            )
        return self.get_organization(org_id)

    # ---- Users & Roles ------------------------------------------------------------

    @staticmethod
    def _validate_roles(roles: list[str] | set[str] | tuple[str, ...]) -> list[str]:
        cleaned = sorted({str(r).strip().lower() for r in roles if str(r).strip()})
        bad = [r for r in cleaned if r not in VALID_ROLES]
        if bad:
            raise ACFError(f"invalid role(s): {', '.join(bad)}; must be in {VALID_ROLES}", "invalid_input")
        return cleaned

    def count_role_holders(self, org_id: str, role: str) -> int:
        with self._connect() as db:
            row = db.execute(
                """SELECT COUNT(DISTINCT uid) AS n FROM (
                       SELECT u.id AS uid FROM users u
                       JOIN user_roles ur ON ur.user_id = u.id
                       WHERE u.org_id = ? AND u.status = 'active' AND ur.role = ?
                       UNION
                       SELECT u.id AS uid FROM users u
                       JOIN user_group_roles ugr ON ugr.user_id = u.id
                       WHERE u.org_id = ? AND u.status = 'active' AND ugr.role = ?
                   )""",
                (org_id, role, org_id, role),
            ).fetchone()
            return int(row["n"]) if row else 0

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                return None
            return self._hydrate_user(db, row)

    def get_user_by_email(self, org_id: str, email: str) -> dict[str, Any] | None:
        norm = email.strip().lower()
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM users WHERE org_id = ? AND lower(email) = ?",
                (org_id, norm),
            ).fetchone()
            if not row:
                return None
            return self._hydrate_user(db, row)

    def _hydrate_user(self, db: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        out = dict(row)
        manual_roles = [
            r["role"]
            for r in db.execute(
                "SELECT role FROM user_roles WHERE user_id = ? ORDER BY role",
                (out["id"],),
            ).fetchall()
        ]
        group_rows = db.execute(
            "SELECT role, idp_group FROM user_group_roles WHERE user_id = ? ORDER BY role, idp_group",
            (out["id"],),
        ).fetchall()
        group_roles = sorted({r["role"] for r in group_rows})
        out["manual_roles"] = manual_roles
        out["group_roles"] = group_roles
        out["roles"] = sorted(set(manual_roles) | set(group_roles))
        return out

    def list_users(self, org_id: str = "default") -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM users WHERE org_id = ? ORDER BY lower(email)",
                (org_id,),
            ).fetchall()
            return [self._hydrate_user(db, r) for r in rows]

    def create_or_update_user(self, org_id: str, email: str, display_name: str | None = None,
                              *, subject: str | None = None, roles: list[str] | None = None,
                              assigned_by: str | None = None, status: str = "active") -> dict[str, Any]:
        norm_email = email.strip().lower()
        if not norm_email or "@" not in norm_email:
            raise ACFError("a valid email address is required", "invalid_input")
        if status not in ("active", "disabled"):
            raise ACFError("status must be 'active' or 'disabled'", "invalid_input")
        name = (display_name or norm_email.split("@", 1)[0]).strip()
        now = _now()
        with self._lock, self._connect() as db:
            existing = db.execute(
                "SELECT * FROM users WHERE org_id = ? AND lower(email) = ?",
                (org_id, norm_email),
            ).fetchone()
            if existing:
                uid = existing["id"]
                db.execute(
                    """UPDATE users SET display_name = ?, subject = COALESCE(?, subject),
                                        status = ?, updated_at = ?
                       WHERE id = ?""",
                    (name, subject, status, now, uid),
                )
            else:
                uid = _new_id("usr_")
                db.execute(
                    """INSERT INTO users (id, org_id, email, display_name, subject, status, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (uid, org_id, norm_email, name, subject, status, now, now),
                )
        if roles is not None:
            self.set_user_roles(org_id, uid, roles, assigned_by=assigned_by)
        return self.get_user(uid)  # type: ignore[return-value]

    def set_user_roles(self, org_id: str, user_id: str, roles: list[str],
                       *, assigned_by: str | None = None) -> dict[str, Any]:
        cleaned = self._validate_roles(roles)
        now = _now()
        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                user = db.execute(
                    "SELECT * FROM users WHERE id = ? AND org_id = ?",
                    (user_id, org_id),
                ).fetchone()
                if not user:
                    raise ACFError(f"user '{user_id}' not found", "not_found")
                current = {
                    r["role"]
                    for r in db.execute("SELECT role FROM user_roles WHERE user_id = ?", (user_id,)).fetchall()
                }
                if "admin" in current and "admin" not in cleaned:
                    other_admins = db.execute(
                        """SELECT COUNT(DISTINCT u.id) AS n
                           FROM users u
                           JOIN user_roles ur ON ur.user_id = u.id
                           WHERE u.org_id = ? AND u.status = 'active' AND ur.role = 'admin' AND u.id != ?""",
                        (org_id, user_id),
                    ).fetchone()["n"]
                    if other_admins == 0:
                        raise PolicyDenied("cannot remove the last admin from the organization")

                db.execute("DELETE FROM user_roles WHERE user_id = ?", (user_id,))
                for role in cleaned:
                    db.execute(
                        "INSERT INTO user_roles (user_id, role, assigned_by, assigned_at) VALUES (?, ?, ?, ?)",
                        (user_id, role, assigned_by, now),
                    )
                db.execute("COMMIT")
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
        return self.get_user(user_id)  # type: ignore[return-value]

    def upsert_verified_key_user(
        self,
        org_id: str,
        email: str,
        display_name: str,
    ) -> dict[str, Any]:
        """Upsert an active Slack-verified workspace user without storing session-specific key roles."""
        norm_email = email.strip().lower()
        name = (display_name or norm_email.split("@", 1)[0]).strip()
        now = _now()
        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT * FROM users WHERE org_id = ? AND lower(email) = ?",
                    (org_id, norm_email),
                ).fetchone()
                if row:
                    if row["status"] != "active":
                        raise PolicyDenied("your user account is disabled; contact an admin")
                    uid = row["id"]
                    db.execute(
                        "UPDATE users SET display_name = ?, updated_at = ? WHERE id = ?",
                        (name, now, uid),
                    )
                else:
                    uid = _new_id("usr_")
                    db.execute(
                        """INSERT INTO users (id, org_id, email, display_name, status, created_at, updated_at)
                           VALUES (?, ?, ?, ?, 'active', ?, ?)""",
                        (uid, org_id, norm_email, name, now, now),
                    )
                db.execute("COMMIT")
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
        return self.get_user(uid)  # type: ignore[return-value]

    def upsert_oidc_user(
        self,
        *,
        org_id: str,
        issuer: str,
        subject: str,
        email: str,
        email_verified: bool,
        display_name: str | None = None,
        bootstrap_email: str | None = None,
    ) -> dict[str, Any]:
        """Identify user by (org_id, issuer, subject); bind pre-provisioned user ONLY if email is verified.

        BOOTSTRAP_ADMIN_EMAIL only applies when zero active admins exist AND email_verified is True.
        """
        iss = issuer.strip()
        sub = subject.strip()
        norm_email = email.strip().lower()
        if not iss or not sub:
            raise ACFError("OIDC issuer and subject are required", "unauthenticated")
        if not norm_email or "@" not in norm_email:
            raise ACFError("OIDC email claim is required", "unauthenticated")
        name = (display_name or norm_email.split("@", 1)[0]).strip()
        target_bootstrap = (
            bootstrap_email if bootstrap_email is not None else os.environ.get("BOOTSTRAP_ADMIN_EMAIL", "")
        ).strip().lower()
        now = _now()

        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                by_sub = db.execute(
                    "SELECT * FROM users WHERE org_id = ? AND issuer = ? AND subject = ?",
                    (org_id, iss, sub),
                ).fetchone()
                if by_sub:
                    uid = by_sub["id"]
                    if by_sub["status"] != "active":
                        raise PolicyDenied("your user account is disabled; contact an admin")
                    db.execute(
                        "UPDATE users SET email = ?, display_name = ?, updated_at = ? WHERE id = ?",
                        (norm_email, name, now, uid),
                    )
                else:
                    by_email = db.execute(
                        "SELECT * FROM users WHERE org_id = ? AND lower(email) = ?",
                        (org_id, norm_email),
                    ).fetchone()
                    if by_email:
                        if by_email["issuer"] is not None or by_email["subject"] is not None:
                            raise PolicyDenied(
                                "this email is already linked to a different identity provider subject"
                            )
                        if not email_verified:
                            raise PolicyDenied(
                                "cannot link pre-provisioned account because email is not marked verified by the IdP"
                            )
                        if by_email["status"] != "active":
                            raise PolicyDenied("your user account is disabled; contact an admin")
                        uid = by_email["id"]
                        db.execute(
                            "UPDATE users SET issuer = ?, subject = ?, display_name = ?, updated_at = ? WHERE id = ?",
                            (iss, sub, name, now, uid),
                        )
                    else:
                        uid = _new_id("usr_")
                        db.execute(
                            """INSERT INTO users (
                                   id, org_id, email, display_name, issuer, subject, status, created_at, updated_at
                               ) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?)""",
                            (uid, org_id, norm_email, name, iss, sub, now, now),
                        )

                admin_count = db.execute(
                    """SELECT COUNT(DISTINCT uid) AS n FROM (
                           SELECT u.id AS uid FROM users u
                           JOIN user_roles ur ON ur.user_id = u.id
                           WHERE u.org_id = ? AND u.status = 'active' AND ur.role = 'admin'
                           UNION
                           SELECT u.id AS uid FROM users u
                           JOIN user_group_roles ugr ON ugr.user_id = u.id
                           WHERE u.org_id = ? AND u.status = 'active' AND ugr.role = 'admin'
                       )""",
                    (org_id, org_id),
                ).fetchone()["n"]
                if admin_count == 0 and target_bootstrap and norm_email == target_bootstrap:
                    if not email_verified:
                        raise PolicyDenied(
                            "BOOTSTRAP_ADMIN_EMAIL requires the identity provider to mark the email as verified."
                        )
                    db.execute(
                        "INSERT OR IGNORE INTO user_roles (user_id, role, assigned_by, assigned_at) "
                        "VALUES (?, 'admin', 'bootstrap', ?)",
                        (uid, now),
                    )
                db.execute("COMMIT")
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
        return self.get_user(uid)  # type: ignore[return-value]

    def sync_user_group_roles(self, org_id: str, user_id: str, idp_groups: list[str]) -> list[str]:
        """Recalculate group-based roles at login, leaving manual user_roles untouched."""
        now = _now()
        norm_groups = {str(g).strip().lower(): str(g).strip() for g in idp_groups if str(g).strip()}
        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute("DELETE FROM user_group_roles WHERE user_id = ?", (user_id,))
                mappings = db.execute(
                    "SELECT idp_group, role FROM group_role_mappings WHERE org_id = ?",
                    (org_id,),
                ).fetchall()
                granted: list[str] = []
                for m in mappings:
                    key = m["idp_group"].strip().lower()
                    if key in norm_groups:
                        db.execute(
                            "INSERT OR IGNORE INTO user_group_roles (user_id, role, idp_group, synced_at) "
                            "VALUES (?, ?, ?, ?)",
                            (user_id, m["role"], norm_groups[key], now),
                        )
                        granted.append(m["role"])
                db.execute("COMMIT")
                return sorted(set(granted))
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

    def create_oidc_state(
        self,
        *,
        state: str,
        nonce: str,
        code_verifier: str,
        return_to: str,
        expected_issuer: str,
        ttl_seconds: int = 300,
    ) -> None:
        now = _now()
        with self._lock, self._connect() as db:
            db.execute(
                """INSERT INTO oidc_auth_states (
                       state, nonce, code_verifier, return_to, expected_issuer, expires_at, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (state, nonce, code_verifier, return_to, expected_issuer, now + ttl_seconds, now),
            )

    def consume_oidc_state(self, state: str) -> dict[str, Any] | None:
        """Atomically consume a single-use short-lived OIDC state."""
        if not state:
            return None
        now = _now()
        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                cur = db.execute(
                    """UPDATE oidc_auth_states
                       SET used_at = ?
                       WHERE state = ? AND used_at IS NULL AND expires_at > ?""",
                    (now, state, now),
                )
                if cur.rowcount != 1:
                    db.execute("COMMIT")
                    return None
                row = db.execute("SELECT * FROM oidc_auth_states WHERE state = ?", (state,)).fetchone()
                db.execute("COMMIT")
                return dict(row) if row else None
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

    def bootstrap_first_admin_if_needed(self, org_id: str, email: str, display_name: str | None = None,
                                        *, subject: str | None = None,
                                        bootstrap_email: str | None = None) -> dict[str, Any]:
        """Ensure user exists; grant 'admin' ONLY when zero admins exist AND email matches BOOTSTRAP_ADMIN_EMAIL."""
        target_bootstrap = (
            bootstrap_email if bootstrap_email is not None else os.environ.get("BOOTSTRAP_ADMIN_EMAIL", "")
        ).strip().lower()
        user = self.create_or_update_user(org_id, email, display_name=display_name, subject=subject)
        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                admin_count = db.execute(
                    """SELECT COUNT(DISTINCT u.id) AS n
                       FROM users u
                       JOIN user_roles ur ON ur.user_id = u.id
                       WHERE u.org_id = ? AND u.status = 'active' AND ur.role = 'admin'""",
                    (org_id,),
                ).fetchone()["n"]
                if admin_count == 0 and target_bootstrap and user["email"].lower() == target_bootstrap:
                    db.execute(
                        "INSERT OR IGNORE INTO user_roles (user_id, role, assigned_by, assigned_at) "
                        "VALUES (?, 'admin', 'bootstrap', ?)",
                        (user["id"], _now()),
                    )
                db.execute("COMMIT")
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
        return self.get_user(user["id"])  # type: ignore[return-value]

    # ---- IdP Group Role Mappings --------------------------------------------------

    def list_group_mappings(self, org_id: str = "default") -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM group_role_mappings WHERE org_id = ? ORDER BY lower(idp_group), role",
                (org_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def add_group_mapping(self, org_id: str, idp_group: str, role: str,
                          *, created_by: str | None = None) -> dict[str, Any]:
        grp = idp_group.strip()
        if not grp:
            raise ACFError("idp_group is required", "invalid_input")
        cleaned_role = self._validate_roles([role])[0]
        now = _now()
        mid = _new_id("grp_")
        with self._lock, self._connect() as db:
            existing = db.execute(
                "SELECT * FROM group_role_mappings WHERE org_id = ? AND lower(idp_group) = ? AND role = ?",
                (org_id, grp.lower(), cleaned_role),
            ).fetchone()
            if existing:
                return dict(existing)
            db.execute(
                """INSERT INTO group_role_mappings (id, org_id, idp_group, role, created_by, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (mid, org_id, grp, cleaned_role, created_by, now),
            )
            row = db.execute("SELECT * FROM group_role_mappings WHERE id = ?", (mid,)).fetchone()
            return dict(row)

    def remove_group_mapping(self, org_id: str, mapping_id: str) -> None:
        with self._lock, self._connect() as db:
            cur = db.execute(
                "DELETE FROM group_role_mappings WHERE id = ? AND org_id = ?",
                (mapping_id, org_id),
            )
            if cur.rowcount == 0:
                raise ACFError("group mapping not found", "not_found")

    def resolve_effective_roles(self, org_id: str, user_id: str,
                                idp_groups: list[str] | None = None) -> list[str]:
        user = self.get_user(user_id)
        if not user or user["status"] != "active":
            return []
        roles = set(user["roles"])
        if idp_groups:
            norm_groups = {g.strip().lower() for g in idp_groups if str(g).strip()}
            for m in self.list_group_mappings(org_id):
                if m["idp_group"].strip().lower() in norm_groups:
                    roles.add(m["role"])
        return sorted(roles)

    # ---- Slack User Links ---------------------------------------------------------

    def get_slack_user_link(self, org_id: str, workspace_id: str, slack_user_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                """SELECT * FROM slack_user_links
                   WHERE org_id = ? AND workspace_id = ? AND slack_user_id = ?""",
                (org_id, workspace_id, slack_user_id),
            ).fetchone()
            return dict(row) if row else None

    def link_slack_user(self, org_id: str, workspace_id: str, slack_user_id: str, user_id: str,
                        *, linked_via: str = "email_first_link") -> dict[str, Any]:
        lid = _new_id("slk_")
        now = _now()
        with self._lock, self._connect() as db:
            db.execute(
                """INSERT INTO slack_user_links (
                       id, org_id, workspace_id, slack_user_id, user_id, linked_via, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(org_id, workspace_id, slack_user_id) DO UPDATE SET user_id = excluded.user_id""",
                (lid, org_id, workspace_id, slack_user_id, user_id, linked_via, now),
            )
            row = db.execute(
                """SELECT * FROM slack_user_links
                   WHERE org_id = ? AND workspace_id = ? AND slack_user_id = ?""",
                (org_id, workspace_id, slack_user_id),
            ).fetchone()
            return dict(row)

    # ---- Service Tokens (hashed, named, revocable, scoped, never approve) ---------

    @staticmethod
    def validate_service_token_scopes(scopes: list[str]) -> list[str]:
        cleaned = sorted({str(s).strip() for s in scopes if str(s).strip()})
        if not cleaned:
            raise ACFError("at least one scope is required for a service token", "invalid_input")
        for s in cleaned:
            if s.lower() in FORBIDDEN_SERVICE_TOKEN_SCOPES:
                raise PolicyDenied(f"service tokens may never hold scope '{s}'")
            if s not in ALLOWED_SERVICE_TOKEN_SCOPES:
                raise ACFError(
                    f"invalid service token scope '{s}'; allowed: {', '.join(ALLOWED_SERVICE_TOKEN_SCOPES)}",
                    "invalid_input",
                )
        return cleaned

    def create_service_token(self, org_id: str, name: str, scopes: list[str],
                             *, created_by: str | None = None) -> tuple[dict[str, Any], str]:
        clean_name = name.strip()
        if not clean_name:
            raise ACFError("service token name is required", "invalid_input")
        clean_scopes = self.validate_service_token_scopes(scopes)
        raw, token_hash = generate_service_token()
        tid = _new_id("tok_")
        now = _now()
        with self._lock, self._connect() as db:
            existing = db.execute(
                "SELECT id FROM service_tokens WHERE org_id = ? AND lower(name) = ? AND revoked_at IS NULL",
                (org_id, clean_name.lower()),
            ).fetchone()
            if existing:
                raise ACFError(f"an active service token named '{clean_name}' already exists", "conflict")
            db.execute(
                """INSERT INTO service_tokens (id, org_id, name, token_hash, scopes_json, created_by, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (tid, org_id, clean_name, token_hash, json.dumps(clean_scopes), created_by, now),
            )
            row = db.execute("SELECT * FROM service_tokens WHERE id = ?", (tid,)).fetchone()
        return self._format_token_row(row), raw

    def _format_token_row(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "org_id": row["org_id"],
            "name": row["name"],
            "scopes": json.loads(row["scopes_json"]),
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "revoked_at": row["revoked_at"],
            "last_used_at": row["last_used_at"],
        }

    def list_service_tokens(self, org_id: str = "default") -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM service_tokens WHERE org_id = ? ORDER BY created_at DESC",
                (org_id,),
            ).fetchall()
            return [self._format_token_row(r) for r in rows]

    def verify_service_token(self, raw_token: str) -> dict[str, Any] | None:
        if not raw_token:
            return None
        thash = hash_token(raw_token)
        now = _now()
        with self._lock, self._connect() as db:
            row = db.execute(
                "SELECT * FROM service_tokens WHERE token_hash = ?",
                (thash,),
            ).fetchone()
            if not row or row["revoked_at"] is not None:
                return None
            db.execute("UPDATE service_tokens SET last_used_at = ? WHERE id = ?", (now, row["id"]))
            return self._format_token_row(row)

    def revoke_service_token(self, org_id: str, token_id: str) -> dict[str, Any]:
        now = _now()
        with self._lock, self._connect() as db:
            cur = db.execute(
                "UPDATE service_tokens SET revoked_at = COALESCE(revoked_at, ?) WHERE id = ? AND org_id = ?",
                (now, token_id, org_id),
            )
            if cur.rowcount == 0:
                raise ACFError("service token not found", "not_found")
            row = db.execute("SELECT * FROM service_tokens WHERE id = ?", (token_id,)).fetchone()
            return self._format_token_row(row)

    # ---- Sessions -----------------------------------------------------------------

    def create_session(
        self,
        org_id: str,
        user_id: str,
        session_hash: str,
        ttl_seconds: int = 8 * 3600,
        *,
        csrf_token: str | None = None,
        session_roles: list[str] | None = None,
    ) -> str:
        sid = _new_id("ses_")
        now = _now()
        csrf = csrf_token or secrets.token_urlsafe(32)
        roles_json = json.dumps(self._validate_roles(session_roles)) if session_roles is not None else None
        with self._lock, self._connect() as db:
            db.execute(
                """INSERT INTO sessions (
                       id, org_id, user_id, session_hash, csrf_token, session_roles_json, expires_at, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (sid, org_id, user_id, session_hash, csrf, roles_json, now + ttl_seconds, now),
            )
        return sid

    def verify_session(self, raw_session: str) -> dict[str, Any] | None:
        if not raw_session:
            return None
        shash = hash_token(raw_session)
        now = _now()
        with self._connect() as db:
            row = db.execute(
                """SELECT s.*, u.email, u.display_name, u.status AS user_status
                   FROM sessions s
                   JOIN users u ON u.id = s.user_id
                   WHERE s.session_hash = ? AND s.revoked_at IS NULL AND s.expires_at > ? AND u.status = 'active'""",
                (shash, now),
            ).fetchone()
            if not row:
                return None
            if row["session_roles_json"] is not None:
                roles = sorted(set(json.loads(row["session_roles_json"] or "[]")))
                manual_roles = roles
                group_roles: list[str] = []
            else:
                manual_roles = [
                    r["role"]
                    for r in db.execute(
                        "SELECT role FROM user_roles WHERE user_id = ? ORDER BY role",
                        (row["user_id"],),
                    ).fetchall()
                ]
                group_roles = sorted(
                    {
                        r["role"]
                        for r in db.execute(
                            "SELECT role FROM user_group_roles WHERE user_id = ?",
                            (row["user_id"],),
                        ).fetchall()
                    }
                )
                roles = sorted(set(manual_roles) | set(group_roles))
            return {
                "session_id": row["id"],
                "org_id": row["org_id"],
                "user_id": row["user_id"],
                "email": row["email"],
                "display_name": row["display_name"],
                "manual_roles": manual_roles,
                "group_roles": group_roles,
                "roles": roles,
                "key_session": row["session_roles_json"] is not None,
                "csrf_token": row["csrf_token"] or "",
                "expires_at": row["expires_at"],
            }

    def revoke_session(self, raw_session: str) -> None:
        if not raw_session:
            return
        shash = hash_token(raw_session)
        with self._lock, self._connect() as db:
            db.execute(
                "UPDATE sessions SET revoked_at = COALESCE(revoked_at, ?) WHERE session_hash = ?",
                (_now(), shash),
            )

    # ---- Approvals (role-based, no fixed people, no self-approval) ---------------

    def create_approval_request(
        self,
        *,
        org_id: str = "default",
        target: str,
        connector_id: str,
        capability: str,
        plan_hash: str,
        requester_user_id: str | None,
        requester_name: str,
        summary: str,
        inputs: dict[str, Any] | None,
        ttl_minutes: int = 30,
        request_id: str | None = None,
        app_type: str = "slack",
        allow_env_approver: bool = False,
    ) -> dict[str, Any]:
        if not allow_env_approver and self.count_role_holders(org_id, "approver") == 0:
            raise PolicyDenied(
                "No user holds the approver role. Ask an admin to assign an approver in Settings > Access."
            )
        rid = request_id or secrets.token_hex(8)
        now = _now()
        exp = now + ttl_minutes * 60 if ttl_minutes else None
        with self._lock, self._connect() as db:
            db.execute(
                """INSERT INTO approval_requests (
                       id, org_id, app_type, target, connector_id, capability, plan_hash,
                       requester_user_id, requester_name, summary, inputs_json,
                       required_role, status, created_at, expires_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'approver', 'pending', ?, ?)""",
                (
                    rid, org_id, app_type, target, connector_id, capability, plan_hash,
                    requester_user_id, requester_name, summary,
                    json.dumps(inputs) if inputs is not None else None,
                    now, exp,
                ),
            )
            row = db.execute("SELECT * FROM approval_requests WHERE id = ?", (rid,)).fetchone()
        return self._format_approval(row)

    def get_approval_request(self, org_id: str, request_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM approval_requests WHERE id = ? AND org_id = ?",
                (request_id, org_id),
            ).fetchone()
            return self._format_approval(row) if row else None

    def list_approval_requests(self, org_id: str = "default", *, target: str | None = None,
                               statuses: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
        allowed_statuses = {"pending", "approved", "denied", "executed", "expired"}
        status_filter = set(statuses) & allowed_statuses if statuses else None
        with self._connect() as db:
            if target is not None:
                rows = db.execute(
                    "SELECT * FROM approval_requests WHERE org_id = ? AND target = ? ORDER BY created_at DESC",
                    (org_id, target),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM approval_requests WHERE org_id = ? ORDER BY created_at DESC",
                    (org_id,),
                ).fetchall()
            items = [self._format_approval(r) for r in rows]
            if status_filter is not None:
                return [item for item in items if item["status"] in status_filter]
            return items

    @staticmethod
    def _format_approval(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "org_id": row["org_id"],
            "app_type": row["app_type"],
            "target": row["target"],
            "connector_id": row["connector_id"],
            "capability": row["capability"],
            "plan_hash": row["plan_hash"],
            "requester_user_id": row["requester_user_id"],
            "requester_name": row["requester_name"],
            "summary": row["summary"],
            "inputs": json.loads(row["inputs_json"]) if row["inputs_json"] else None,
            "required_role": row["required_role"],
            "status": row["status"],
            "decided_by_user_id": row["decided_by_user_id"],
            "decided_by_name": row["decided_by_name"],
            "decided_at": row["decided_at"],
            "execution_status": row["execution_status"],
            "execution_message": row["execution_message"],
            "created_at": row["created_at"],
            "expires_at": row["expires_at"],
            "migrated_from": row["migrated_from"],
            "legacy_approvals_cleared": bool(row["legacy_approvals_cleared"]),
        }

    def decide_approval_request(
        self,
        *,
        org_id: str = "default",
        request_id: str,
        actor_user_id: str | None,
        actor_name: str,
        actor_roles: list[str] | set[str],
        decision: str,
        acf_token_ciphertext: str | None = None,
        decided_via: str | None = None,
    ) -> dict[str, Any]:
        if decision not in ("approved", "denied"):
            raise ACFError("decision must be 'approved' or 'denied'", "invalid_input")
        if "approver" not in set(actor_roles):
            raise PolicyDenied("approver role is required to decide approval requests")

        now = _now()
        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT * FROM approval_requests WHERE id = ? AND org_id = ?",
                    (request_id, org_id),
                ).fetchone()
                if not row:
                    raise ACFError("unknown approval request", "not_found")
                if row["status"] != "pending":
                    raise PolicyDenied(f"approval request is already {row['status']}")
                if row["expires_at"] is not None and now >= row["expires_at"]:
                    db.execute(
                        "UPDATE approval_requests SET status = 'expired' WHERE id = ?",
                        (request_id,),
                    )
                    db.execute("COMMIT")
                    raise PolicyDenied("approval request expired")

                settings = db.execute(
                    "SELECT requester_cannot_approve_own FROM org_settings WHERE org_id = ?",
                    (org_id,),
                ).fetchone()
                block_self = bool(settings["requester_cannot_approve_own"] if settings else 1)
                same_uid = bool(
                    actor_user_id and row["requester_user_id"] and actor_user_id == row["requester_user_id"]
                )
                same_name = bool(
                    actor_name
                    and row["requester_name"]
                    and actor_name.strip().lower() == row["requester_name"].strip().lower()
                )
                if block_self and (same_user_id := (same_uid or same_name)):
                    _ = same_user_id
                    raise PolicyDenied("requester cannot approve their own request")

                db.execute(
                    """UPDATE approval_requests
                       SET status = ?, decided_by_user_id = ?, decided_by_name = ?, decided_at = ?,
                           acf_token_ciphertext = COALESCE(?, acf_token_ciphertext),
                           decided_via = COALESCE(?, decided_via)
                       WHERE id = ?""",
                    (decision, actor_user_id, actor_name, now, acf_token_ciphertext, decided_via, request_id),
                )
                updated = db.execute("SELECT * FROM approval_requests WHERE id = ?", (request_id,)).fetchone()
                db.execute("COMMIT")
                return self._format_approval(updated)
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

    def mark_approval_executed(self, org_id: str, request_id: str, status: str, message: str) -> None:
        with self._lock, self._connect() as db:
            db.execute(
                """UPDATE approval_requests
                   SET status = 'executed', execution_status = ?, execution_message = ?, acf_token_ciphertext = NULL
                   WHERE id = ? AND org_id = ?""",
                (status, message, request_id, org_id),
            )

    @staticmethod
    def _live_roles_in_tx(db: sqlite3.Connection, user_id: str) -> set[str]:
        return {
            r["role"]
            for r in db.execute(
                """SELECT role FROM user_roles WHERE user_id = ?
                   UNION
                   SELECT role FROM user_group_roles WHERE user_id = ?""",
                (user_id, user_id),
            ).fetchall()
        }

    def verify_execution_eligible(
        self,
        *,
        org_id: str,
        request_id: str,
        actor_user_id: str,
        actor_roles: list[str] | set[str] | None = None,
    ) -> dict[str, Any]:
        """Pre-check runtime roles of both requester and approver before execution planning."""
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM approval_requests WHERE id = ? AND org_id = ?",
                (request_id, org_id),
            ).fetchone()
            if not row:
                raise ACFError("unknown approval request", "not_found")
            if row["status"] != "approved":
                raise PolicyDenied(f"approval request cannot execute while status is '{row['status']}'")
            if not row["requester_user_id"] or row["requester_user_id"] != actor_user_id:
                raise PolicyDenied("only the requesting user may execute this approved request")
            req_user = db.execute("SELECT * FROM users WHERE id = ?", (row["requester_user_id"],)).fetchone()
            if not req_user or req_user["status"] != "active":
                raise PolicyDenied("requester account is inactive")
            req_roles = set(actor_roles or ()) | self._live_roles_in_tx(db, req_user["id"])
            if "operator" not in req_roles:
                raise PolicyDenied("requester no longer holds the operator role")

            if not row["decided_by_user_id"]:
                raise PolicyDenied("approval lacks an authenticated approver user")
            app_user = db.execute("SELECT * FROM users WHERE id = ?", (row["decided_by_user_id"],)).fetchone()
            if not app_user or app_user["status"] != "active":
                raise PolicyDenied("approver account is inactive")
            if row["decided_via"] != "key_session" and "approver" not in self._live_roles_in_tx(db, app_user["id"]):
                raise PolicyDenied("approver no longer holds the approver role")

            settings = db.execute(
                "SELECT requester_cannot_approve_own FROM org_settings WHERE org_id = ?",
                (org_id,),
            ).fetchone()
            block_self = bool(settings["requester_cannot_approve_own"] if settings else 1)
            if block_self and (
                req_user["id"] == app_user["id"]
                or req_user["email"].strip().lower() == app_user["email"].strip().lower()
            ):
                raise PolicyDenied("requester cannot approve their own request")
            return self._format_approval(row)

    def consume_approved_execution(
        self,
        *,
        org_id: str,
        request_id: str,
        capability: str,
        plan_hash: str,
        actor_roles: list[str] | set[str] | None = None,
    ) -> tuple[dict[str, Any], list[str]]:
        """Atomically re-verify requester/approver roles, plan hash, and burn the single-use approval."""
        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT * FROM approval_requests WHERE id = ? AND org_id = ?",
                    (request_id, org_id),
                ).fetchone()
                if not row:
                    raise PolicyDenied("unknown approval request")
                if row["status"] != "approved":
                    raise PolicyDenied(f"approval request is already {row['status']}")
                if row["capability"] != capability or row["plan_hash"] != plan_hash:
                    raise PolicyDenied("the plan changed after approval; approval is void")

                req_uid = row["requester_user_id"]
                req_user = db.execute("SELECT * FROM users WHERE id = ?", (req_uid,)).fetchone() if req_uid else None
                if not req_user or req_user["status"] != "active":
                    raise PolicyDenied("requester account is inactive")
                req_roles = set(actor_roles or ()) | self._live_roles_in_tx(db, req_user["id"])
                if "operator" not in req_roles:
                    raise PolicyDenied("requester no longer holds the operator role")

                app_uid = row["decided_by_user_id"]
                app_user = db.execute("SELECT * FROM users WHERE id = ?", (app_uid,)).fetchone() if app_uid else None
                if not app_user or app_user["status"] != "active":
                    raise PolicyDenied("approver account is inactive")
                if row["decided_via"] != "key_session" and "approver" not in self._live_roles_in_tx(db, app_user["id"]):
                    raise PolicyDenied("approver no longer holds the approver role")

                settings = db.execute(
                    "SELECT requester_cannot_approve_own FROM org_settings WHERE org_id = ?",
                    (org_id,),
                ).fetchone()
                block_self = bool(settings["requester_cannot_approve_own"] if settings else 1)
                if block_self and (
                    req_user["id"] == app_user["id"]
                    or req_user["email"].strip().lower() == app_user["email"].strip().lower()
                ):
                    raise PolicyDenied("requester cannot approve their own request")

                cur = db.execute(
                    """UPDATE approval_requests
                       SET status = 'executed', acf_token_ciphertext = NULL
                       WHERE id = ? AND org_id = ? AND status = 'approved'""",
                    (request_id, org_id),
                )
                if cur.rowcount != 1:
                    raise PolicyDenied("approval already consumed")
                updated = db.execute("SELECT * FROM approval_requests WHERE id = ?", (request_id,)).fetchone()
                db.execute("COMMIT")
                approver_label = updated["decided_by_name"] or app_user["email"]
                return self._format_approval(updated), [approver_label]
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

    def count_pending_approvals(self, org_id: str = "default", *, target: str | None = None) -> int:
        now = _now()
        with self._connect() as db:
            if target:
                row = db.execute(
                    "SELECT COUNT(*) AS n FROM approval_requests "
                    "WHERE org_id = ? AND status = 'pending' AND (expires_at IS NULL OR expires_at > ?) AND target = ?",
                    (org_id, now, target),
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT COUNT(*) AS n FROM approval_requests "
                    "WHERE org_id = ? AND status = 'pending' AND (expires_at IS NULL OR expires_at > ?)",
                    (org_id, now),
                ).fetchone()
            return int(row["n"]) if row else 0

    def get_internal_token_ciphertext(self, org_id: str, request_id: str) -> str | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT acf_token_ciphertext FROM approval_requests WHERE id = ? AND org_id = ?",
                (request_id, org_id),
            ).fetchone()
            return row["acf_token_ciphertext"] if row else None

    # ---- Append-only DB Audit Events ----------------------------------------------

    def record_audit_event(
        self,
        *,
        org_id: str = "default",
        app_type: str = "slack",
        target: str,
        actor: str,
        action: str,
        result: str,
        capability: str | None = None,
        event_target: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> int:
        now = _now()
        with self._lock, self._connect() as db:
            cur = db.execute(
                """INSERT INTO connector_audit_events (
                       org_id, app_type, target, actor, action, capability,
                       event_target, result, detail_json, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    org_id, app_type, target, actor, action, capability, event_target,
                    result, json.dumps(detail or {}, sort_keys=True), now,
                ),
            )
            return int(cur.lastrowid)

    def list_audit_events(self, org_id: str = "default", *, target: str | None = None,
                          limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as db:
            if target:
                rows = db.execute(
                    "SELECT * FROM connector_audit_events WHERE org_id = ? AND target = ? ORDER BY id DESC LIMIT ?",
                    (org_id, target, limit),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM connector_audit_events WHERE org_id = ? ORDER BY id DESC LIMIT ?",
                    (org_id, limit),
                ).fetchall()
            out = []
            for r in rows:
                item = dict(r)
                item["detail"] = json.loads(item.pop("detail_json") or "{}")
                out.append(item)
            return out

    # ---- Legacy Open Approvals Migration ------------------------------------------

    def migrate_legacy_open_approvals(self, state_dir: str | Path, targets: list[str] | None = None,
                                      *, org_id: str = "default") -> list[dict[str, Any]]:
        """Migrate un-used open requests from .acf/<target>/approvals.json as pending with zero approvals.

        Clears any prior approvers[] and token_sha from approvals.json so none of those legacy
        approvals can ever execute, while leaving audit.jsonl untouched.
        """
        base = Path(state_dir)
        migrated: list[dict[str, Any]] = []
        if not base.exists():
            return migrated

        target_dirs = sorted(p for p in base.iterdir() if p.is_dir())
        if targets is not None:
            allowed = set(targets)
            target_dirs = [p for p in target_dirs if p.name in allowed]

        for tdir in target_dirs:
            ap_file = tdir / "approvals.json"
            if not ap_file.is_file():
                continue
            raw_data = json.loads(ap_file.read_text(encoding="utf-8"))
            changed_json = False
            for rid, rec in raw_data.items():
                if rec.get("used"):
                    continue
                prior_approvers = list(rec.get("approvers") or [])
                had_token = bool(rec.get("token_sha"))
                with self._lock, self._connect() as db:
                    exists = db.execute(
                        "SELECT id FROM approval_requests WHERE id = ?",
                        (rid,),
                    ).fetchone()
                    if not exists:
                        now = _now()
                        db.execute(
                            """INSERT INTO approval_requests (
                                   id, org_id, app_type, target, connector_id, capability, plan_hash,
                                   requester_user_id, requester_name, summary, inputs_json,
                                   required_role, status, decided_by_user_id, decided_by_name, decided_at,
                                   acf_token_ciphertext, created_at, expires_at, migrated_from, legacy_approvals_cleared
                               ) VALUES (?, ?, 'slack', ?, 'slack', ?, ?, NULL, ?, ?, NULL,
                                         'approver', 'expired', NULL, NULL, NULL, NULL, ?, NULL, ?, 1)""",
                            (
                                rid, org_id, tdir.name,
                                rec.get("capability") or "",
                                rec.get("plan_hash") or "",
                                rec.get("requester") or "unknown",
                                rec.get("summary") or "",
                                float(rec.get("created") or now),
                                f".acf/{tdir.name}/approvals.json",
                            ),
                        )
                        db.execute(
                            """INSERT INTO connector_audit_events (
                                   org_id, app_type, target, actor, action, capability,
                                   event_target, result, detail_json, created_at
                               ) VALUES (
                                   ?, 'slack', ?, 'system:migration', 'approval_expired', ?, ?, 'expired', ?, ?
                               )""",
                            (
                                org_id,
                                tdir.name,
                                rec.get("capability") or "",
                                rid,
                                json.dumps({
                                    "reason": "legacy migrated request expired; requester not mapped to app user",
                                    "migrated_from": f".acf/{tdir.name}/approvals.json",
                                    "requester_name": rec.get("requester") or "unknown",
                                }, sort_keys=True),
                                now,
                            ),
                        )
                        migrated.append({
                            "id": rid,
                            "target": tdir.name,
                            "capability": rec.get("capability"),
                            "requester": rec.get("requester"),
                            "prior_approvers_cleared": prior_approvers,
                            "had_token_cleared": had_token,
                        })
                if prior_approvers or had_token:
                    rec["approvers"] = []
                    rec["token_sha"] = None
                    rec["migrated"] = True
                    changed_json = True
            if changed_json:
                tmp = ap_file.with_suffix(".tmp")
                tmp.write_text(json.dumps(raw_data, indent=1), encoding="utf-8")
                tmp.replace(ap_file)
        return migrated

    # ---- Connector Config, Limits & OAuth Connection State ------------------------

    @staticmethod
    def _format_connection(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "org_id": row["org_id"],
            "app_type": row["app_type"],
            "target": row["target"],
            "workspace_id": row["workspace_id"],
            "workspace_name": row["workspace_name"],
            "workspace_url": row["workspace_url"],
            "install_mode": row["install_mode"] or "consent_workspace",
            "credential_storage": row["credential_storage"],
            "status": row["status"],
            "has_token": bool(row["token_ciphertext"]),
            "token_expires_at": row["token_expires_at"],
            "rotation_enabled": bool(row["rotation_enabled"]),
            "last_refreshed_at": row["last_refreshed_at"],
            "reauth_days": row["reauth_days"],
            "notify_group": row["notify_group"],
            "scopes": json.loads(row["scopes_json"] or "[]"),
            "alerts_channel_enabled": bool(row["alerts_channel_enabled"]),
            "deactivate_enabled": bool(row["deactivate_enabled"]),
            "test_summary": json.loads(row["test_summary_json"]) if row["test_summary_json"] else None,
            "connected_by_user_id": row["connected_by_user_id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def get_connector_connection(self, org_id: str, target: str, *, app_type: str = "slack") -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM connector_connections WHERE org_id = ? AND app_type = ? AND target = ?",
                (org_id, app_type, target),
            ).fetchone()
            return self._format_connection(row) if row else None

    def list_connector_connections(self, org_id: str = "default", *, app_type: str = "slack") -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM connector_connections WHERE org_id = ? AND app_type = ? ORDER BY updated_at DESC",
                (org_id, app_type),
            ).fetchall()
            return [self._format_connection(r) for r in rows]

    def get_connector_limits(self, org_id: str, target: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM connector_limits WHERE org_id = ? AND target = ?",
                (org_id, target),
            ).fetchone()
            if not row:
                return {
                    "org_id": org_id,
                    "target": target,
                    "max_writes_per_hour": 20,
                    "ceiling": "Read and change",
                    "paused": False,
                    "updated_by": None,
                    "updated_at": None,
                }
            out = dict(row)
            out["paused"] = bool(out["paused"])
            return out

    def save_connector_limits(
        self,
        org_id: str,
        target: str,
        *,
        max_writes_per_hour: int | None = None,
        ceiling: str | None = None,
        paused: bool | None = None,
        updated_by: str,
    ) -> dict[str, Any]:
        cur = self.get_connector_limits(org_id, target)
        writes_val = max(0, int(cur["max_writes_per_hour"] if max_writes_per_hour is None else max_writes_per_hour))
        ceil_val = ceiling if ceiling is not None else cur["ceiling"]
        if ceil_val not in ("Read only", "Read and change"):
            raise ACFError("ceiling must be 'Read only' or 'Read and change'", "invalid_input")
        pause_val = cur["paused"] if paused is None else bool(paused)
        now = _now()
        with self._lock, self._connect() as db:
            db.execute(
                """INSERT INTO connector_limits (
                       org_id, target, max_writes_per_hour, ceiling, paused, updated_by, updated_at
                   )
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(org_id, target) DO UPDATE SET
                       max_writes_per_hour = excluded.max_writes_per_hour,
                       ceiling = excluded.ceiling,
                       paused = excluded.paused,
                       updated_by = excluded.updated_by,
                       updated_at = excluded.updated_at""",
                (org_id, target, writes_val, ceil_val, 1 if pause_val else 0, updated_by, now),
            )
        return self.get_connector_limits(org_id, target)

    def save_connector_config(
        self,
        org_id: str,
        target: str,
        *,
        install_mode: str,
        scopes: list[str],
        alerts_channel_enabled: bool,
        deactivate_enabled: bool,
        reauth_days: int = 180,
        notify_group: str = "IT Admins",
        app_type: str = "slack",
    ) -> dict[str, Any]:
        if install_mode not in ("consent_workspace", "consent_org"):
            raise ACFError("install_mode must be 'consent_workspace' or 'consent_org'", "invalid_input")
        clean_scopes = sorted({str(s).strip() for s in scopes if str(s).strip()})
        now = _now()
        with self._lock, self._connect() as db:
            existing = db.execute(
                "SELECT * FROM connector_connections WHERE org_id = ? AND app_type = ? AND target = ?",
                (org_id, app_type, target),
            ).fetchone()
            if existing:
                db.execute(
                    """UPDATE connector_connections
                       SET install_mode = ?, scopes_json = ?, alerts_channel_enabled = ?,
                           deactivate_enabled = ?, reauth_days = ?, notify_group = ?, updated_at = ?
                       WHERE id = ?""",
                    (
                        install_mode,
                        json.dumps(clean_scopes),
                        1 if alerts_channel_enabled else 0,
                        1 if deactivate_enabled else 0,
                        int(reauth_days),
                        notify_group.strip() or "IT Admins",
                        now,
                        existing["id"],
                    ),
                )
                cid = existing["id"]
            else:
                cid = _new_id("con_")
                db.execute(
                    """INSERT INTO connector_connections (
                           id, org_id, app_type, target, install_mode, credential_storage, status,
                           scopes_json, alerts_channel_enabled, deactivate_enabled,
                           reauth_days, notify_group, created_at, updated_at
                       ) VALUES (?, ?, ?, ?, ?, 'encrypted_db', 'pending', ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        cid, org_id, app_type, target, install_mode,
                        json.dumps(clean_scopes),
                        1 if alerts_channel_enabled else 0,
                        1 if deactivate_enabled else 0,
                        int(reauth_days),
                        notify_group.strip() or "IT Admins",
                        now, now,
                    ),
                )
        return self.get_connector_connection(org_id, target, app_type=app_type)  # type: ignore[return-value]

    def mark_connector_activated(
        self,
        org_id: str,
        target: str,
        *,
        workspace_id: str | None,
        workspace_name: str | None,
        workspace_url: str | None,
        scopes: list[str],
        test_summary: dict[str, Any] | None,
        actor: str,
        connected_by_user_id: str | None = None,
        app_type: str = "slack",
    ) -> dict[str, Any]:
        clean_scopes = sorted({str(s).strip() for s in scopes if str(s).strip()})
        summary_json = json.dumps(test_summary) if test_summary is not None else None
        now = _now()
        with self._lock, self._connect() as db:
            existing = db.execute(
                "SELECT * FROM connector_connections WHERE org_id = ? AND app_type = ? AND target = ?",
                (org_id, app_type, target),
            ).fetchone()
            if existing:
                db.execute(
                    """UPDATE connector_connections
                       SET workspace_id = ?, workspace_name = ?, workspace_url = ?,
                           credential_storage = 'env', status = 'active',
                           scopes_json = ?, test_summary_json = ?, connected_by_user_id = ?, updated_at = ?
                       WHERE id = ?""",
                    (
                        workspace_id,
                        workspace_name,
                        workspace_url,
                        json.dumps(clean_scopes),
                        summary_json,
                        connected_by_user_id,
                        now,
                        existing["id"],
                    ),
                )
            else:
                cid = _new_id("con_")
                db.execute(
                    """INSERT INTO connector_connections (
                           id, org_id, app_type, target, workspace_id, workspace_name, workspace_url,
                           install_mode, credential_storage, status, scopes_json, test_summary_json,
                           connected_by_user_id, created_at, updated_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, 'consent_workspace', 'env', 'active', ?, ?, ?, ?, ?)""",
                    (
                        cid, org_id, app_type, target, workspace_id, workspace_name, workspace_url,
                        json.dumps(clean_scopes), summary_json, connected_by_user_id, now, now,
                    ),
                )
        self.record_audit_event(
            org_id=org_id,
            app_type=app_type,
            target=target,
            actor=actor,
            action="connector_activated",
            event_target=target,
            result="active",
        )
        return self.get_connector_connection(org_id, target, app_type=app_type)  # type: ignore[return-value]

    def disconnect_connector(self, org_id: str, target: str, *, actor: str, app_type: str = "slack") -> dict[str, Any]:
        now = _now()
        with self._lock, self._connect() as db:
            existing = db.execute(
                "SELECT * FROM connector_connections WHERE org_id = ? AND app_type = ? AND target = ?",
                (org_id, app_type, target),
            ).fetchone()
            if existing:
                db.execute(
                    """UPDATE connector_connections
                       SET status = 'disconnected', token_ciphertext = NULL,
                           refresh_token_ciphertext = NULL, token_expires_at = NULL, updated_at = ?
                       WHERE id = ?""",
                    (now, existing["id"]),
                )
            else:
                cid = _new_id("con_")
                db.execute(
                    """INSERT INTO connector_connections (
                           id, org_id, app_type, target, install_mode, credential_storage, status,
                           scopes_json, alerts_channel_enabled, deactivate_enabled,
                           reauth_days, notify_group, created_at, updated_at
                       ) VALUES (
                           ?, ?, ?, ?, 'consent_workspace', 'env', 'disconnected',
                           '[]', 0, 0, 180, 'IT Admins', ?, ?
                       )""",
                    (cid, org_id, app_type, target, now, now),
                )
        self.record_audit_event(
            org_id=org_id,
            app_type=app_type,
            target=target,
            actor=actor,
            action="connector_disconnected",
            event_target=target,
            result="ok",
        )
        return {"disconnected": True, "target": target}
