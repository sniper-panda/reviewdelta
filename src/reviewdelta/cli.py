"""Command-line entry point."""

import argparse
import json
import subprocess
from dataclasses import asdict
from pathlib import Path

from reviewdelta.diff import collect_changes
from reviewdelta.static import review_static


def main() -> None:
    parser = argparse.ArgumentParser(prog="reviewdelta")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("diff", "Inspect committed changes"),
        ("review", "Review changed Python lines with static analysis"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--base", default="main")
        command.add_argument("--head", default="HEAD")
    args = parser.parse_args()

    try:
        if args.command == "diff":
            changes = collect_changes(Path.cwd(), args.base, args.head)
            print(json.dumps([asdict(change) for change in changes], indent=2))
        else:
            report = review_static(Path.cwd(), args.base, args.head)
            print(json.dumps(asdict(report), indent=2))
            if report.errors:
                raise SystemExit(2)
    except (subprocess.CalledProcessError, OSError) as exc:
        parser.exit(1, f"Git or file operation failed: {exc}\n")
