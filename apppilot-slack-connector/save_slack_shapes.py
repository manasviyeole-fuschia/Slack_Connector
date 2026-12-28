import argparse
from pathlib import Path

from acf.config import open_target
from acf.testing.contract import record_shapes


def main() -> int:
    ap = argparse.ArgumentParser(description="Record contract shapes for slack-sandbox.")
    ap.add_argument("--account", required=True, help="Slack user ID or email to use as a read-only sample")
    args = ap.parse_args()

    session = open_target("targets.yaml", "slack-sandbox")
    samples = {"get_account": {"account": args.account}}
    shapes = record_shapes(session, samples, Path.cwd())

    print("\nRecord shapes saved successfully!")
    print(shapes)
    print("\nFile: fixtures/contract_shapes.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
