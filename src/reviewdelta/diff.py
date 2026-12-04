"""Extract changed files and new-side line numbers from Git."""

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class FileChange:
    path: str
    additions: int | None
    deletions: int | None
    changed_lines: list[int]


HUNK = re.compile(
    rb"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@",
    re.M,
)


def changed_lines(patch: bytes) -> list[int]:
    """Read new-side line ranges from a zero-context unified diff."""
    lines = []

    for match in HUNK.finditer(patch):
        start = int(match[1])
        count = int(match[2]) if match[2] is not None else 1
        lines.extend(range(start, start + count))

    return lines


def git(repo: Path, *args: str) -> bytes:
    return subprocess.check_output(
        ["git", "--literal-pathspecs", *args],
        cwd=repo,
    )


def collect_changes(
    repo: Path, base: str, head: str
) -> list[FileChange]:

    base_sha = git(
        repo, "rev-parse", "--verify",
        "--end-of-options", f"{base}^{{commit}}"
    ).decode().strip()

    head_sha = git(
        repo, "rev-parse", "--verify",
        "--end-of-options", f"{head}^{{commit}}"
    ).decode().strip()

    ancestor = git(
        repo, "merge-base", base_sha, head_sha
    ).decode().strip()

    options = (
        "diff",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
    )

    stats = git(
        repo, *options, "--numstat", "-z",
        ancestor, head_sha, "--"
    )

    changes = []

    for record in stats.split(b"\0"):
        if not record:
            continue

        added, removed, raw_path = record.split(b"\t", 2)
        path = os.fsdecode(raw_path)

        if added == b"-":
            changes.append(FileChange(path, None, None, []))
            continue

        patch = git(
            repo, *options, "--unified=0", "--inter-hunk-context=0",
            ancestor, head_sha, "--", path
        )

        changes.append(
            FileChange(
                path,
                int(added),
                int(removed),
                changed_lines(patch),
            )
        )

    return changes
