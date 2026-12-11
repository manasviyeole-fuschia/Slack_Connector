"""`acf new` - generate a connector skeleton that already passes static checks."""
from __future__ import annotations

import re
from pathlib import Path

from ..errors import ACFError

MANIFEST = '''# {name} connector. Fill in every TODO, then run: acf validate connectors/{cid}
id: {cid}
name: {name}
version: 0.1.0
family: {family}
phase: pov                     # pov -> poc -> enterprise (see the handbook exit criteria)
auth: [TODO_auth_method]

settings:
{settings}
scope:
  managed_groups: {{description: "Groups App Pilot may change (by name)"}}

capabilities:
  list_accounts:
    kind: read
    tier: read
    returns: Account
    description: >
      List {name} accounts. TODO: say what the agent should use this for and any limits.
    permissions: ["TODO: exact {name} permission or scope for reading users"]

  get_account:
    kind: read
    tier: read
    returns: Account
    description: >
      Get one {name} account by id or email. Use first when a ticket names a person.
    inputs:
      account: {{type: string, required: true, max_length: 254, pattern: "[A-Za-z0-9:._@+-]+"}}
    permissions: ["TODO: exact {name} permission or scope for reading users"]

  add_to_group:
    kind: write
    tier: operator
    reversible: true
    description: >
      Add an account to a managed {name} group. Does not create accounts or groups.
    inputs:
      account: {{type: string, required: true, max_length: 254, pattern: "[A-Za-z0-9:._@+-]+"}}
      group: {{type: string, required: true, max_length: 255}}
    permissions: ["TODO: exact {name} permission or scope for group membership"]
'''

GENERIC_SETTINGS = '  base_url: {required: true, description: "https URL of the {name} API"}\n'
GRAPH_SETTINGS = '  tenant_id: {required: true, description: "Entra directory (tenant) GUID"}\n'

CONNECTOR = '''"""{name} connector. Copy patterns from connectors/demo/connector.py.

TODO before Phase 1 demo:
  1. Pick the pager that matches the API (acf.transport: NextLink, LinkHeader, Cursor, Offset, StartAt).
  2. Fill the mapping functions (vendor JSON -> canonical model).
  3. Implement each capability; keep every vendor URL in this file.
"""
from __future__ import annotations

from typing import Any, Iterator

from acf import Account, Plan, Ref
{base_import}
from acf.errors import ACFError
from acf.transport import LinkHeader, seg


class {cls}({base}):
    pager = LinkHeader()          # TODO: choose the right pager

    # ------------------------------------------------------------ mapping
    def to_account(self, u: dict[str, Any]) -> Account:
        return Account(id=self.cid(u["id"]), username=u.get("TODO_login"), email=u.get("TODO_email"),
                       display_name=u.get("TODO_name"), status="active", native=u)

    # ------------------------------------------------------------ contract
    def check_connection(self) -> dict[str, Any]:
        raise ACFError("TODO: call a cheap read endpoint and return {{'ok': True}}")

    def in_scope(self, ref: Ref) -> bool:
        if ref.type == "Group":
            return (ref.name or "").lower() in {{g.lower() for g in self.scope.get("managed_groups", [])}}
        return ref.type == "Account"   # TODO: tighten (active humans only? managed OU?)

    # ------------------------------------------------------------ reads
    def list_accounts(self) -> Iterator[Account]:
        raise ACFError("TODO: GET the users endpoint with self.pager.items(...)")

    def get_account(self, account: str) -> Account:
        raise ACFError("TODO: GET one user; use seg() for ids in paths")

    # ------------------------------------------------------------ add_to_group
    def plan_add_to_group(self, account: str, group: str) -> Plan:
        raise ACFError("TODO: resolve both, check current membership, return a Plan with targets")

    def apply_add_to_group(self, plan: Plan) -> dict[str, Any]:
        raise ACFError("TODO: one write call")

    def verify_add_to_group(self, plan: Plan, result: dict[str, Any]) -> bool:
        raise ACFError("TODO: read back and confirm")

    def rollback_add_to_group(self, plan: Plan, result: dict[str, Any]) -> None:
        raise ACFError("TODO: undo the write")
'''

TEST = '''"""Replay tests for {name}. Record fixtures from a SANDBOX, scrub names, then fill these in."""
from pathlib import Path

import pytest

from acf.testing import static_checks

HERE = Path(__file__).resolve().parents[1]


def test_static_conformance():
    report = static_checks(HERE)
    assert report.passed, report.render()


@pytest.mark.skip(reason="TODO: add fixtures/*.json and replay tests (see connectors/jira tests)")
def test_reads_against_fixtures():
    pass
'''

README = '''# {name} connector

| | |
|---|---|
| Phase | POV |
| Owner | TODO |
| Sandbox | TODO (never production) |
| Auth | TODO |

## Capabilities
Run `acf catalog connectors/{cid}` to print the current list.

## Least-privilege setup
TODO: the exact permissions/scopes to grant, and how to create the service identity.

## Known limits
TODO: rate limits, plan/licence requirements, fields hidden by privacy settings.
'''


def scaffold(root: str | Path, cid: str, name: str, family: str = "generic") -> Path:
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,40}", cid):
        raise ACFError("connector id must be lowercase letters, digits or _")
    if family not in ("generic", "msgraph"):
        raise ACFError("family must be generic or msgraph")
    folder = Path(root) / "connectors" / cid
    if folder.exists():
        raise ACFError(f"{folder} already exists")
    cls = "".join(p.capitalize() for p in cid.split("_")) + "Connector"
    graph = family == "msgraph"
    (folder / "fixtures").mkdir(parents=True)
    (folder / "tests").mkdir()
    (folder / "fixtures" / ".gitkeep").write_text("", encoding="utf-8")
    (folder / "connector.yaml").write_text(MANIFEST.format(
        cid=cid, name=name, family=family,
        settings=(GRAPH_SETTINGS if graph else GENERIC_SETTINGS.replace("{name}", name))),
        encoding="utf-8")
    (folder / "connector.py").write_text(CONNECTOR.format(
        name=name, cls=cls, base="GraphConnector" if graph else "Connector",
        base_import=("from acf.families.msgraph import GraphConnector" if graph
                     else "from acf import Connector")), encoding="utf-8")
    (folder / "tests" / f"test_{cid}.py").write_text(TEST.format(name=name), encoding="utf-8")
    (folder / "README.md").write_text(README.format(name=name, cid=cid), encoding="utf-8")
    return folder
