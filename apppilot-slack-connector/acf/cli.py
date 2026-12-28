"""acf - the one command the team uses for every connector.

  acf new <id> --name "Slack" [--family generic|msgraph]   scaffold a connector
  acf validate <folder>                                    static conformance checks
  acf catalog <folder>                                     capability table (markdown)
  acf tools <folder>                                       agent tool schemas (JSON)
  acf check <target>                                       test the connection
  acf run <target> <capability> [-i key=value ...] [--apply] [--as NAME] [--token T]
  acf approvals <target>                                   list open approval requests
  acf approve <target> <request_id> --as NAME --mfa        approve (prints token when complete)
  acf audit <target> [--verify]                            show / verify the audit log
  v2:
  acf registry list|lock|verify                            connector registry (registry.lock.json)
  acf jobs <target> / acf poll <target> <job_id>           async vendor jobs
  acf source <target> <name> [--reset]                     pull an event feed since its cursor
  acf golden <folder> --target T [--update]                mapping golden files
"""
from __future__ import annotations

import argparse
import getpass
import json
import sys

from .config import open_target
from .errors import ACFError, PolicyDenied
from .manifest import load_manifest
from .scaffold import scaffold
from .testing.conformance import static_checks


def _inputs(pairs: list[str]) -> dict[str, str]:
    out = {}
    for pair in pairs or []:
        if "=" not in pair:
            raise ACFError(f"input '{pair}' must be key=value")
        k, v = pair.split("=", 1)
        out[k.strip()] = v
    return out


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="acf", description="App Pilot Connector Framework")
    ap.add_argument("--config", default="targets.yaml", help="targets file (default targets.yaml)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("new")
    p.add_argument("id")
    p.add_argument("--name", required=True)
    p.add_argument("--family", default="generic", choices=["generic", "msgraph"])
    p.add_argument("--root", default=".")
    p = sub.add_parser("validate")
    p.add_argument("folder")
    p = sub.add_parser("catalog")
    p.add_argument("folder")
    p = sub.add_parser("tools")
    p.add_argument("folder")
    p.add_argument("--prefix", default="")
    p = sub.add_parser("check")
    p.add_argument("target")
    p = sub.add_parser("run")
    p.add_argument("target")
    p.add_argument("capability")
    p.add_argument("-i", "--input", action="append", default=[])
    p.add_argument("--apply", action="store_true", help="really make the change (default: dry run)")
    p.add_argument("--as", dest="who", default=None)
    p.add_argument("--token", default=None)
    p.add_argument("--limit", type=int, default=200)
    p = sub.add_parser("approvals")
    p.add_argument("target")
    p = sub.add_parser("approve")
    p.add_argument("target")
    p.add_argument("request_id")
    p.add_argument("--as", dest="who", required=True)
    p.add_argument("--mfa", action="store_true", help="approver confirms MFA was completed")
    p = sub.add_parser("registry")
    p.add_argument("action", choices=["list", "lock", "verify"])
    p = sub.add_parser("jobs")
    p.add_argument("target")
    p = sub.add_parser("poll")
    p.add_argument("target")
    p.add_argument("job_id")
    p = sub.add_parser("source")
    p.add_argument("target")
    p.add_argument("name")
    p.add_argument("--reset", action="store_true")
    p = sub.add_parser("golden")
    p.add_argument("folder")
    p.add_argument("--target", required=True)
    p.add_argument("--update", action="store_true")
    p = sub.add_parser("audit")
    p.add_argument("target")
    p.add_argument("--verify", action="store_true")
    p.add_argument("--tail", type=int, default=20)

    args = ap.parse_args(argv)
    try:
        if args.cmd == "new":
            folder = scaffold(args.root, args.id, args.name, args.family)
            print(f"created {folder}\nnext: fill the TODOs, then `acf validate {folder}`")
            return 0
        if args.cmd == "validate":
            report = static_checks(args.folder)
            print(report.render())
            return 0 if report.passed else 1
        if args.cmd == "catalog":
            m = load_manifest(args.folder)
            print(f"### {m.name} v{m.version} (phase: {m.phase})\n")
            print("| Capability | Kind | Tier | Permissions |\n|---|---|---|---|")
            for c in m.capabilities.values():
                print(f"| `{c.name}` | {c.kind} | {c.tier} | {'; '.join(c.permissions)} |")
            return 0
        if args.cmd == "tools":
            _print(load_manifest(args.folder).tools(args.prefix))
            return 0

        if args.cmd == "registry":
            from pathlib import Path as _P

            from .registry import Registry
            reg = Registry(_P(args.config).resolve().parent)
            if args.action == "lock":
                _print(reg.lock())
            elif args.action == "list":
                _print(reg.discover())
            else:
                bad = []
                for entry in reg.discover().values():
                    try:
                        reg.verify(reg.root / entry["folder"])
                    except ACFError as exc:
                        bad.append(str(exc))
                print("\n".join(bad) or "all connectors match registry.lock.json")
                return 1 if bad else 0
            return 0

        session = open_target(args.config, args.target)
        is_simulated = bool(session.connector.settings.get("simulated"))
        if args.cmd == "check":
            _print(session.connector.check_connection())
        elif args.cmd == "run":
            spec = session.connector.manifest.capabilities.get(args.capability)
            if args.apply and not is_simulated and (spec is None or spec.kind == "write"):
                raise PolicyDenied(
                    "CLI write actions on real targets are blocked without an authenticated user; "
                    "sign in to the web app to run writes via the API (reads and dry runs remain allowed)"
                )
            if args.token and not is_simulated:
                raise PolicyDenied(
                    "CLI --token execution is allowed only on simulated lab targets; "
                    "real targets must execute through apppilot.sqlite via the API"
                )
            who = args.who or getpass.getuser()
            res = session.executor.run(args.capability, _inputs(args.input), requester=who,
                                       apply=args.apply, approval_token=args.token, limit=args.limit)
            _print(res.to_dict())
            return 0 if res.status in ("ok", "noop", "dry_run", "needs_approval", "applied") else 2
        elif args.cmd == "approvals":
            if not is_simulated:
                raise PolicyDenied("real target approvals live in apppilot.sqlite; use the API/UI instead of CLI")
            _print(session.approvals.pending())
        elif args.cmd == "approve":
            if not is_simulated:
                raise PolicyDenied(
                    "CLI approval with a typed name is allowed only on simulated lab targets; "
                    "real targets require an authenticated DB user with the approver role"
                )
            token = session.approvals.approve(args.request_id, args.who, mfa=args.mfa)
            session.audit.write("approved", connector=session.connector.manifest.id,
                                request_id=args.request_id, approver=args.who)
            print(f"approval token (single use): {token}" if token else
                  "recorded; another approver is still needed")
        elif args.cmd == "jobs":
            _print(session.jobs.list())
        elif args.cmd == "poll":
            res = session.executor.poll(args.job_id)
            _print(res.to_dict())
        elif args.cmd == "source":
            _print(session.sources.poll(args.name, reset=args.reset))
        elif args.cmd == "golden":
            from .testing.golden import check_golden
            diffs = check_golden(session.connector, args.folder, update=args.update)
            print("golden files updated" if args.update else ("\n".join(diffs) or "mappings match golden files"))
            return 1 if diffs else 0
        elif args.cmd == "audit":
            if args.verify:
                ok, bad = session.audit.verify()
                print("audit chain OK" if ok else f"audit chain BROKEN at line {bad}")
                return 0 if ok else 3
            for e in session.audit.entries()[-args.tail:]:
                print(json.dumps({k: v for k, v in e.items() if k not in ("prev", "hash")}, default=str))
        return 0
    except ACFError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
