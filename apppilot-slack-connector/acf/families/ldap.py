"""LDAP family: shared client and base connector for Active Directory (and later other
LDAP directories such as AD LDS or OpenLDAP).

Modes (settings.mode):
  simulated  offline lab directory in memory (ldap3 MOCK_SYNC) seeded by the connector,
             optionally with N synthetic users; persisted to state_file between runs.
             For laptops, demos and CI. No network, no real credentials.
  ldaps      real directory over LDAPS (636), certificate validation required, a pool of
             domain controllers with failover, paged searches, ranged attribute reads.
  starttls   real directory on 389 upgraded with StartTLS before binding.
Plain unencrypted LDAP is refused. Binds use the credentials the broker issues to this
target (auth type ldap_simple); Kerberos/GSSAPI can be added as another auth type.
"""
from __future__ import annotations

import base64
import json
import ssl
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from ldap3 import (
    BASE,
    FIRST,
    MOCK_SYNC,
    MODIFY_ADD,
    MODIFY_DELETE,
    MODIFY_REPLACE,
    OFFLINE_AD_2012_R2,
    SIMPLE,
    SUBTREE,
    Connection,
    Server,
    ServerPool,
    Tls,
)
from ldap3.core import exceptions as ldap_exc
from ldap3.utils.conv import escape_filter_chars
from ldap3.utils.dn import escape_rdn

from ..connector import Connector
from ..errors import ACFError, ManifestError, ResultTruncated
from ..transport.auth import AuthStrategy

PAGE_SIZE = 500
MAX_ENTRIES = 250_000          # a listing larger than this fails loudly (ResultTruncated)
LDAP_CODES = {32: "not_found", 16: "not_found", 49: "unauthenticated", 50: "permission_denied",
              8: "permission_denied", 68: "conflict", 20: "conflict", 19: "invalid_input",
              21: "invalid_input", 34: "invalid_input", 65: "invalid_input", 53: "policy_violation",
              51: "unavailable", 52: "unavailable", 80: "unavailable", 81: "unavailable",
              4: "truncated", 3: "unavailable"}
SIM_BIND_DN = "CN=svc-apppilot-sim,CN=Users"
SIM_PASSWORD = "simulated-only"  # noqa: S105  # nosec B105 - offline mock directory, not a real credential

esc = escape_filter_chars                     # value inside a search filter
esc_rdn = escape_rdn                          # value inside a DN component


def norm_dn(dn: str) -> str:
    return ",".join(p.strip() for p in str(dn).split(",")).lower()


def under(dn: str, parent: str) -> bool:
    d, p = norm_dn(dn), norm_dn(parent)
    return d == p or d.endswith("," + p)


class LdapError(ACFError):
    def __init__(self, op: str, result: dict[str, Any]):
        self.ldap_code = int(result.get("result", -1))
        super().__init__(f"LDAP {op} failed ({self.ldap_code} {result.get('description', '')})",
                         LDAP_CODES.get(self.ldap_code, "vendor_error"))


class LdapCredentials(AuthStrategy):
    """Holds the bind identity; never logged or repr'd."""

    def __init__(self, user: str, password: str):
        if not user or not password:
            raise ACFError("LDAP bind needs a user and a password", "unauthenticated")
        self.user, self._password = user, password


class LdapClient:
    def __init__(self, settings: dict[str, Any], creds: LdapCredentials | None,
                 seed_entries: list[tuple[str, dict[str, Any]]] | None = None):
        self.base_dn = settings["base_dn"]
        self.mode = settings.get("mode", "simulated")
        self.state_file = Path(settings["state_file"]) if settings.get("state_file") else None
        self.page_size = int(settings.get("page_size", PAGE_SIZE))
        self._usn = 0
        if self.mode == "simulated":
            server = Server("lab-dc.simulated", get_info=OFFLINE_AD_2012_R2)
            bind_dn = f"{SIM_BIND_DN},{self.base_dn}"
            self.conn = Connection(server, user=bind_dn, password=SIM_PASSWORD,
                                   client_strategy=MOCK_SYNC, raise_exceptions=False)
            self.conn.strategy.add_entry(bind_dn, {"userPassword": SIM_PASSWORD, "objectClass": ["top", "person"]})
            self._load(seed_entries or [])
        elif self.mode in ("ldaps", "starttls"):
            if creds is None:
                raise ManifestError("ldaps/starttls mode needs auth type ldap_simple")
            tls = Tls(validate=ssl.CERT_REQUIRED, version=ssl.PROTOCOL_TLS_CLIENT,
                      ca_certs_file=settings.get("ca_file"))
            hosts = settings.get("hosts") or []
            if not hosts:
                raise ManifestError("ldaps/starttls mode needs settings.hosts (domain controllers)")
            use_ssl = self.mode == "ldaps"
            pool = ServerPool([Server(h, port=int(settings.get("port", 636 if use_ssl else 389)),
                                      use_ssl=use_ssl, tls=tls, get_info="ALL", connect_timeout=10)
                               for h in hosts], FIRST, active=True, exhaust=60)
            self.conn = Connection(pool, user=creds.user, password=creds._password, authentication=SIMPLE,
                                   receive_timeout=30, raise_exceptions=False, auto_range=True,
                                   read_only=bool(settings.get("read_only", False)))
        else:
            raise ManifestError("settings.mode must be simulated, ldaps or starttls (plain LDAP is refused)")
        self._bound = False

    # ------------------------------------------------------------ connection
    def _ensure(self) -> None:
        if self._bound:
            return
        try:
            if self.mode == "starttls" and not self.conn.start_tls():
                raise LdapError("starttls", self.conn.result)
            if not self.conn.bind():
                raise LdapError("bind", self.conn.result)
        except ldap_exc.LDAPException as exc:
            raise ACFError(f"cannot reach the directory ({type(exc).__name__})", "unavailable") from exc
        self._bound = True

    # ------------------------------------------------------------ simulated persistence
    def _load(self, seed: list[tuple[str, dict[str, Any]]]) -> None:
        if self.state_file and self.state_file.exists():
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            self._usn = data["usn"]
            for dn, attrs in data["entries"].items():
                values = {}
                for a, vals in attrs.items():
                    raw = [base64.b64decode(v) for v in vals]
                    try:                         # text attributes back to str; binary (objectGUID) stays bytes
                        values[a] = [r.decode("utf-8") for r in raw] if a != "objectGUID" else raw
                    except UnicodeDecodeError:
                        values[a] = raw
                if not self.conn.strategy.add_entry(dn, values):
                    raise ACFError(f"lab state file has an entry the directory refused: {dn}", "internal")
            return
        for dn, attrs in seed:
            self._usn = max(self._usn, int(attrs.get("uSNChanged", 0) or 0))
            self.conn.strategy.add_entry(dn, attrs)
        self._save()

    def _save(self) -> None:
        if not (self.mode == "simulated" and self.state_file):
            return
        skip = {"entryDN", "CN"}
        entries = {dn: {a: [base64.b64encode(v).decode() for v in vals] for a, vals in attrs.items() if a not in skip}
                   for dn, attrs in self.conn.server.dit.items()
                   if dn != "cn=schema" and not dn.startswith(SIM_BIND_DN)}
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps({"usn": self._usn, "entries": entries}), encoding="utf-8")

    def _touch(self, dn: str) -> None:
        """Simulated mode only: bump uSNChanged/whenChanged like a domain controller does."""
        if self.mode != "simulated":
            return
        self._usn += 1
        now = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S.0Z")
        self.conn.modify(dn, {"uSNChanged": [(MODIFY_REPLACE, [str(self._usn)])],
                              "whenChanged": [(MODIFY_REPLACE, [now])]})

    # ------------------------------------------------------------ reads
    def search(self, flt: str, attrs: list[str], base: str | None = None,
               limit: int | None = None) -> Iterator[dict[str, Any]]:
        """Paged subtree search. Yields {'dn': ..., <attr>: value-or-list}. Fails loudly past MAX_ENTRIES."""
        self._ensure()
        count = 0
        try:
            gen = self.conn.extend.standard.paged_search(base or self.base_dn, flt, SUBTREE, attributes=attrs,
                                                         paged_size=self.page_size, generator=True)
            for item in gen:
                if item.get("type") != "searchResEntry":
                    continue
                count += 1
                if count > MAX_ENTRIES:
                    raise ResultTruncated(f"search returned more than {MAX_ENTRIES} entries; narrow the base or filter")
                yield {"dn": item["dn"], **dict(item.get("attributes") or {})}
                if limit and count >= limit:
                    return
        except ldap_exc.LDAPException as exc:
            raise ACFError(f"directory search failed ({type(exc).__name__})", "unavailable") from exc
        if self.conn.result and self.conn.result.get("result") not in (0, None):
            raise LdapError("search", self.conn.result)

    def get(self, dn: str, attrs: list[str]) -> dict[str, Any] | None:
        self._ensure()
        ok = self.conn.search(dn, "(objectClass=*)", BASE, attributes=attrs)
        if not ok:
            if self.conn.result.get("result") == 32:
                return None
            raise LdapError("read", self.conn.result)
        entry = self.conn.response[0]
        return {"dn": entry["dn"], **dict(entry.get("attributes") or {})}

    def highest_usn(self) -> int:
        self._ensure()
        if self.mode == "simulated":
            return self._usn
        other = (self.conn.server.info.other if self.conn.server and self.conn.server.info else {}) or {}
        return int((other.get("highestCommittedUSN") or ["0"])[0])

    # ------------------------------------------------------------ writes
    def modify(self, dn: str, changes: dict[str, list[tuple[str, list[Any]]]]) -> None:
        self._ensure()
        if not self.conn.modify(dn, changes):
            raise LdapError("modify", self.conn.result)
        self._touch(dn)
        self._save()

    def add(self, dn: str, object_class: list[str], attrs: dict[str, Any]) -> None:
        self._ensure()
        if self.mode == "simulated":
            # A real DC generates these; the lab must too.
            self._usn += 1
            now = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S.0Z")
            attrs = {**attrs, "objectGUID": uuid.uuid4().bytes_le, "distinguishedName": dn,
                     "whenCreated": now, "whenChanged": now, "uSNChanged": str(self._usn)}
        if not self.conn.add(dn, object_class, attrs):
            raise LdapError("add", self.conn.result)
        self._save()

    def delete(self, dn: str) -> None:
        self._ensure()
        if not self.conn.delete(dn):
            raise LdapError("delete", self.conn.result)
        self._save()


ADD, DELETE, REPLACE = MODIFY_ADD, MODIFY_DELETE, MODIFY_REPLACE


class LdapConnector(Connector):
    """Base for LDAP connectors. self.ldap is the LdapClient."""

    @classmethod
    def simulated_entries(cls, settings: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
        return []

    @classmethod
    def build_client(cls, settings, auth, transport=None):
        if "base_dn" not in settings:
            raise ManifestError("LDAP connectors need settings.base_dn")
        seed = cls.simulated_entries(settings) if settings.get("mode", "simulated") == "simulated" else None
        return LdapClient(settings, auth if isinstance(auth, LdapCredentials) else None, seed)

    @property
    def ldap(self) -> LdapClient:
        return self.http

    def classify_error(self, exc: BaseException) -> ACFError:
        if isinstance(exc, ACFError):
            return exc
        if isinstance(exc, (ldap_exc.LDAPSocketOpenError, ldap_exc.LDAPSessionTerminatedByServerError,
                            ldap_exc.LDAPCommunicationError)):
            return ACFError("directory unreachable", "unavailable")
        if isinstance(exc, ldap_exc.LDAPBindError):
            return ACFError("directory bind failed", "unauthenticated")
        if isinstance(exc, (ldap_exc.LDAPAttributeError, ldap_exc.LDAPObjectClassError)):
            return ACFError("attribute not allowed by the directory schema", "invalid_input")
        return super().classify_error(exc)
