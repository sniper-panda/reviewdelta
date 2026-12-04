"""Local transactional state for commit-aware static PR analysis."""
import argparse
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
import sqlite3
import subprocess

from reviewdelta import github
from reviewdelta.diff import collect_changes, git
from reviewdelta.static import review_static
from reviewdelta.policy import read_policy, PolicyError


class StateError(RuntimeError):
    pass


def fingerprint(repo, head, finding):
    # Exact source span, not absolute line number; content and message are hashed.
    data = git(repo, 'cat-file', 'blob', f'{head}:{finding.path}')
    lines = data.splitlines()
    if not 1 <= finding.line_start <= finding.line_end <= len(lines):
        raise StateError('Finding outside committed source')
    evidence = b'\n'.join(lines[finding.line_start - 1:finding.line_end])
    identity = json.dumps([finding.source, finding.rule_id, finding.path,
                           finding.severity, finding.message], ensure_ascii=True).encode()
    return sha256(identity + b'\x00' + evidence).hexdigest()


def policy_key():
    return f'v2:ruff={version("ruff")}:bandit={version("bandit")}'


def open_state(path):
    # Do not silently place sensitive state in a repository or create parents.
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(fd)
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    return db


def merge_base(repo, base, head):
    return git(repo, 'merge-base', base, head).decode().strip()


def ancestor(repo, old, new):
    proc = subprocess.run(['git', 'merge-base', '--is-ancestor', old, new],
                          cwd=repo, capture_output=True, check=False)
    if proc.returncode == 1:
        return False
    if proc.returncode != 0:
        return False  # e.g. prior object no longer present after force push
    return True


def review_incremental(repo, repository, number, state_path, *,
                       request=github.api, analyze=review_static, policy=None,
                       rebaseline=False):
    github.endpoint(repository, number)
    repository = repository.lower()
    policy = policy if policy is not None else policy_key()
    base, head = github.snapshot(repository, number, request)
    for sha in (base, head):
        git(repo, 'cat-file', '-e', f'{sha}^{{commit}}')
    try:
        config = read_policy(repo, base)
    except PolicyError as exc:
        raise StateError(f"Invalid review policy: {exc}") from exc
    policy = f"{policy}:config={config.fingerprint}"
    common = merge_base(repo, base, head)
    db = open_state(state_path)
    try:
        db.execute('BEGIN IMMEDIATE')
        db.execute('''CREATE TABLE IF NOT EXISTS incremental_v1 (
            repository TEXT NOT NULL, number INTEGER NOT NULL,
            base TEXT NOT NULL, head TEXT NOT NULL, common TEXT NOT NULL,
            policy TEXT NOT NULL, active TEXT NOT NULL,
            PRIMARY KEY(repository, number))''')
        row = db.execute('SELECT base, head, common, policy, active FROM incremental_v1 '
                         'WHERE repository=? AND number=?', (repository, number)).fetchone()
        old = json.loads(row[4]) if row else []
        reason = None
        if not row:
            reason = 'first review'
        elif rebaseline:
            reason = 'requested rebaseline'
        elif row[3] != policy:
            reason = 'analysis policy changed'
        elif row[0] != base or row[2] != common:
            reason = 'base or merge base changed'
        elif not ancestor(repo, row[1], head):
            reason = 'history rewritten or prior commit unavailable'
        if github.snapshot(repository, number, request) != (base, head):
            raise StateError('PR changed; fetch and retry')
        if reason is None and row[1] == head:
            db.commit()
            return {'repository': repository, 'number': number, 'base': base,
                    'head': head, 'previous_head': row[1], 'mode': 'unchanged',
                    'reason': None, 'affected_files': [], 'reviewed_files': [],
                    'new': [], 'recurring': [], 'carried_forward': old,
                    'no_longer_observed': [], 'active_count': len(old), 'skipped': []}
        paths = None if reason else {c.path for c in collect_changes(repo, row[1], head)
                                     if c.path.endswith('.py')}
        report = analyze(repo, base, head, paths=paths)
        if report.head != head or report.errors:
            raise StateError('Incomplete analysis; state not advanced. Run a full static review for diagnostics.')
        if any(not s.endswith(': no added lines') for s in report.skipped):
            raise StateError('Unsupported Python input; state not advanced. Inspect full static review.')
        # Reconcile only affected files; all other files are unchanged with the same base.
        carried = [] if reason else [f for f in old if f['path'] not in paths]
        prior = [] if reason else [f for f in old if f['path'] in paths]
        counts = Counter(f['fingerprint'] for f in prior)
        current, new, recurring = [], [], []
        for f in report.findings:
            key = fingerprint(repo, head, f)
            meta = {'fingerprint': key, 'path': f.path, 'source': f.source,
                    'rule_id': f.rule_id, 'line_start': f.line_start,
                    'line_end': f.line_end, 'severity': f.severity}
            current.append(meta)
            item = {**asdict(f), 'fingerprint': key}
            if counts[key]:
                recurring.append(item)
                counts[key] -= 1
            else:
                new.append(item)
        absent = []
        # Use counts so two identical occurrences do not collapse to one finding.
        for f in prior:
            key = f['fingerprint']
            if counts[key]:
                absent.append(f)
                counts[key] -= 1
        active = carried + current
        if github.snapshot(repository, number, request) != (base, head):
            raise StateError('PR changed during analysis; state not advanced')
        db.execute('INSERT OR REPLACE INTO incremental_v1 VALUES (?,?,?,?,?,?,?)',
                   (repository, number, base, head, common, policy, json.dumps(active)))
        db.commit()
        return {'repository': repository, 'number': number, 'base': base,
                'head': head, 'previous_head': row[1] if row else None,
                'mode': 'baseline' if reason else 'incremental', 'reason': reason,
                'affected_files': sorted(paths) if paths is not None else None,
                'reviewed_files': report.reviewed_files, 'new': new,
                'recurring': recurring, 'carried_forward': carried,
                'no_longer_observed': absent, 'active_count': len(active),
                'skipped': report.skipped}
    finally:
        db.close()  # Any uncommitted transaction is rolled back.


def add_commands(commands):
    p = commands.add_parser('pr-incremental', help='Track static PR findings across commits locally')
    p.add_argument('--repo', required=True)
    p.add_argument('--number', required=True, type=int)
    p.add_argument('--state', required=True, type=Path, help='Local SQLite file; keep outside tracked files')
    p.add_argument('--rebaseline', action='store_true', help='Replace prior observation state with a fresh scan')


def handle(args, parser):
    try:
        result = review_incremental(Path.cwd(), args.repo, args.number, args.state,
                                    rebaseline=args.rebaseline)
        print(json.dumps(result, indent=2))
    except (StateError, github.GitHubError) as exc:
        parser.exit(2, f'{exc}\n')
    except (OSError, PackageNotFoundError, sqlite3.Error, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f'Incremental review failed ({type(exc).__name__}); verify commits, analyzers and state path\n')
