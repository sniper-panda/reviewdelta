"""Run static analysis against committed Python files, not the worktree."""

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, cast

from reviewdelta.diff import collect_changes, git
from reviewdelta.models import ReviewFinding, Severity
from reviewdelta.policy import Policy, PolicyError, read_policy


class AnalyzerError(RuntimeError):
    pass


@dataclass
class StaticReport:
    head: str
    reviewed_files: list[str] = field(default_factory=list)
    findings: list[ReviewFinding] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    policy_fingerprint: str | None = None
    suppressed_by_rule: dict[str, int] = field(default_factory=dict)


def run_json(tool: str, args: list[str], cwd: Path) -> Any:
    executable = shutil.which(tool)
    if not executable:
        raise AnalyzerError(f"{tool} is missing; install the static extra")
    try:
        result = subprocess.run(
            [str(Path(executable).absolute()), *args], cwd=cwd,
            capture_output=True, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AnalyzerError(f"{tool} could not complete: {type(exc).__name__}") from exc
    if result.returncode not in (0, 1):
        raise AnalyzerError(f"{tool} exited with code {result.returncode}")
    try:
        return json.loads(result.stdout)
    except (ValueError, UnicodeError) as exc:
        raise AnalyzerError(f"{tool} returned invalid JSON") from exc


def ruff_findings(file: Path, path: str) -> list[ReviewFinding]:
    items = run_json("ruff", [
        "check", "--isolated", "--no-cache", "--output-format=json",
        "--select=E4,E7,E9,F,B", "--target-version=py311", str(file),
    ], file.parent)
    if not isinstance(items, list):
        raise AnalyzerError("Ruff returned an unexpected report")
    findings = []
    for item in items:
        start = item["location"]["row"]
        end = item["end_location"]["row"]
        if item["end_location"]["column"] == 1 and end > start:
            end -= 1
        rule = item["code"] or "invalid-syntax"
        severity: Severity = "low"
        if rule in {"F821", "F823"}:
            severity = "medium"
        elif rule == "invalid-syntax":
            severity = "high"
        findings.append(ReviewFinding(
            "ruff", rule, severity, path, start, end, item["message"],
        ))
    return findings


def bandit_findings(file: Path, path: str) -> list[ReviewFinding]:
    report = run_json("bandit", ["-q", "-f", "json", str(file)], file.parent)
    if not isinstance(report, dict) or not isinstance(report.get("results"), list):
        raise AnalyzerError("Bandit returned an unexpected report")
    if report.get("errors"):
        raise AnalyzerError("Bandit could not analyze all input")
    findings = []
    for item in report["results"]:
        start = item["line_number"]
        lines = item.get("line_range") or [start]
        rule = item["test_id"]
        severity = item["issue_severity"].lower()
        if severity not in {"low", "medium", "high"}:
            raise AnalyzerError("Bandit returned an unknown severity")
        # These rules can include the suspected password in their message.
        message = ("Possible hardcoded password (value omitted)"
                   if rule in {"B105", "B106", "B107"}
                   else item["issue_text"])
        findings.append(ReviewFinding(
            "bandit", rule, cast(Severity, severity), path,
            min(start, *lines), max(start, *lines), message,
            item["issue_confidence"].lower(),
        ))
    return findings


def review_static(repo: Path, base: str, head: str, *, paths: set[str] | None = None,
                  policy: Policy | None = None) -> StaticReport:
    repo = Path(git(repo, "rev-parse", "--show-toplevel").decode().rstrip("\n"))
    head_sha = git(repo, "rev-parse", "--verify", "--end-of-options",
                   f"{head}^{{commit}}").decode().strip()
    report = StaticReport(head_sha)
    base_sha = git(repo, "rev-parse", "--verify", "--end-of-options",
                   f"{base}^{{commit}}").decode().strip()
    try:
        policy = read_policy(repo, base_sha) if policy is None else policy
    except PolicyError as exc:
        report.errors.append(f"Invalid review policy: {exc}")
        return report
    report.policy_fingerprint = policy.fingerprint
    for change in collect_changes(repo, base_sha, head_sha):
        if paths is not None and change.path not in paths:
            continue
        if not change.path.endswith(".py"):
            continue
        if change.additions is None:
            report.skipped.append(f"{change.path}: binary")
            continue
        if not change.changed_lines:
            report.skipped.append(f"{change.path}: no added lines")
            continue
        mode = git(repo, "ls-tree", "--format=%(objectmode)",
                   head_sha, "--", change.path).strip()
        if mode not in {b"100644", b"100755"}:
            report.skipped.append(f"{change.path}: not a regular file")
            continue
        content = git(repo, "cat-file", "blob", f"{head_sha}:{change.path}")
        changed = set(change.changed_lines)
        complete = True
        with TemporaryDirectory(prefix="reviewdelta-") as temp:
            file = Path(temp) / Path(change.path).name
            file.write_bytes(content)
            for name, analyze in (("ruff", ruff_findings), ("bandit", bandit_findings)):
                if name not in policy.enabled:
                    continue
                try:
                    for f in analyze(file, change.path):
                        if not f.overlaps(changed):
                            continue
                        if policy.suppression(f) is None:
                            report.findings.append(f)
                        else:
                            key = f"{f.source}:{f.rule_id}"
                            report.suppressed_by_rule[key] = report.suppressed_by_rule.get(key, 0) + 1
                except (AnalyzerError, KeyError, TypeError, ValueError) as exc:
                    complete = False
                    # Avoid logging raw tool output or source code.
                    detail = str(exc) if isinstance(exc, AnalyzerError) else "invalid report schema"
                    report.errors.append(f"{change.path}: {analyze.__name__}: {detail}")
        if complete:
            report.reviewed_files.append(change.path)
    report.findings.sort(key=lambda f: (f.path, f.line_start, f.source, f.rule_id))
    return report
