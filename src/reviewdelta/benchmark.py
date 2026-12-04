"""Compare static finding volume on one immutable Git snapshot."""
from collections import Counter
from importlib.metadata import version, PackageNotFoundError
import json
from pathlib import Path
import subprocess
from time import perf_counter

from reviewdelta.diff import git
from reviewdelta.policy import Policy, PolicyError, read_candidate
from reviewdelta.static import review_static


def compare(findings, candidate):
    suppressed = Counter()
    reasons = Counter()
    for finding in findings:
        reason = candidate.suppression(finding)
        if reason:
            suppressed[f'{finding.source}:{finding.rule_id}'] += 1
            reasons[reason] += 1
    before = len(findings)
    removed = sum(suppressed.values())
    return {'before': before, 'after': before - removed, 'suppressed': removed,
            'reduction_percent': round(100 * removed / before, 2) if before else 0.0,
            'suppressed_by_rule': dict(sorted(suppressed.items())),
            'suppressed_by_reason': dict(sorted(reasons.items()))}


def benchmark(repo, base, head, candidate):
    def resolve(ref):
        return git(repo, 'rev-parse', '--verify', '--end-of-options', f'{ref}^{{commit}}').decode().strip()
    base, head = resolve(base), resolve(head)
    started = perf_counter()
    # One default-policy scan: both policies see exactly the same raw findings.
    report = review_static(repo, base, head, policy=Policy())
    elapsed = perf_counter() - started
    if report.errors or any(not s.endswith(': no added lines') for s in report.skipped):
        raise PolicyError('Incomplete benchmark scan; inspect the static review before comparing')
    return {'base': base, 'head': head, 'analyzer_versions': {x: version(x) for x in ('ruff', 'bandit')},
            'candidate_policy': candidate.fingerprint, 'reviewed_files': report.reviewed_files,
            'skipped': report.skipped, 'scan_seconds': round(elapsed, 3), **compare(report.findings, candidate)}


def add_commands(commands):
    p = commands.add_parser('benchmark', help='Compare default vs candidate static finding volume')
    p.add_argument('--base', default='main')
    p.add_argument('--head', default='HEAD')
    p.add_argument('--policy-file', type=Path, required=True)


def handle(args, parser):
    try:
        result = benchmark(Path.cwd(), args.base, args.head, read_candidate(args.policy_file))
        print(json.dumps(result, indent=2))
    except (PolicyError, OSError, subprocess.CalledProcessError, PackageNotFoundError) as exc:
        detail = str(exc) if isinstance(exc, PolicyError) else type(exc).__name__
        parser.exit(2, f'Benchmark failed: {detail}\n')
