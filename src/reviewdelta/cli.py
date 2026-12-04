"""Command-line entry point."""

import argparse
import json
import subprocess
from dataclasses import asdict
from pathlib import Path

from reviewdelta.diff import collect_changes


def main() -> None:
    parser = argparse.ArgumentParser(prog="reviewdelta")
    commands = parser.add_subparsers(
        dest="command", required=True
    )

    diff = commands.add_parser(
        "diff", help="Inspect committed changes"
    )
    diff.add_argument("--base", default="main")
    diff.add_argument("--head", default="HEAD")

    args = parser.parse_args()

    try:
        changes = collect_changes(
            Path.cwd(), args.base, args.head
        )
    except (subprocess.CalledProcessError, OSError) as exc:
        parser.exit(1, f"Git diff failed: {exc}\n")

    print(json.dumps(
        [asdict(change) for change in changes],
        indent=2,
    ))
