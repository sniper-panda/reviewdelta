"""Strict, base-revision static review policy."""
from dataclasses import asdict, dataclass
from fnmatch import fnmatchcase
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
import tomllib

from reviewdelta.diff import git

NAME = '.reviewdelta.toml'
MAX_BYTES = 65536
RANK = {'low': 0, 'medium': 1, 'high': 2}
TOOLS = ('ruff', 'bandit')


class PolicyError(ValueError):
    """Invalid or unsupported review policy."""


@dataclass(frozen=True)
class Override:
    paths: tuple[str, ...]
    ignore: tuple[str, ...]


@lru_cache(maxsize=4096)
def matches(pattern: str, path: str) -> bool:
    """Match root-relative path segments; ** matches zero or more directories."""
    parts, names = pattern.split('/'), path.split('/')
    # Iterative matching avoids recursion on long Git paths.
    positions = {0}
    for part in parts:
        if part == '**':
            positions = set(range(min(positions), len(names) + 1)) if positions else set()
        else:
            positions = {i + 1 for i in positions if i < len(names) and fnmatchcase(names[i], part)}
    return len(names) in positions


@dataclass(frozen=True)
class Policy:
    minimum_severity: str = 'low'
    enabled: tuple[str, ...] = TOOLS
    overrides: tuple[Override, ...] = ()

    @property
    def fingerprint(self) -> str:
        return sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()

    def suppression(self, finding) -> str | None:
        if finding.source not in self.enabled:
            return 'analyzer_disabled'
        if RANK[finding.severity] < RANK[self.minimum_severity]:
            return 'minimum_severity'
        rule = f'{finding.source}:{finding.rule_id}'
        for override in self.overrides:
            if rule in override.ignore and any(matches(p, finding.path) for p in override.paths):
                return 'path_override'
        return None


def table(value, allowed, label):
    if not isinstance(value, dict) or set(value) - set(allowed):
        raise PolicyError(f'Invalid or unknown setting in {label}')
    return value


def strings(value, label):
    if not isinstance(value, list) or not value or len(value) > 64 or any(
        not isinstance(v, str) or not v or len(v) > 256 for v in value
    ):
        raise PolicyError(f'{label} must be a nonempty bounded list of strings')
    return tuple(sorted(set(value)))


def parse_policy(data: bytes) -> Policy:
    if len(data) > MAX_BYTES:
        raise PolicyError('Policy exceeds 64 KiB')
    try:
        doc = tomllib.loads(data.decode('utf-8'))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise PolicyError('Invalid UTF-8 or TOML policy') from exc
    table(doc, ('review', 'analyzers', 'policy'), 'root')
    review = table(doc.get('review', {}), ('minimum_severity',), 'review')
    severity = review.get('minimum_severity', 'low')
    if not isinstance(severity, str) or severity not in RANK:
        raise PolicyError('minimum_severity must be low, medium or high')
    tools = table(doc.get('analyzers', {}), TOOLS, 'analyzers')
    enabled = []
    for name in TOOLS:
        config = table(tools.get(name, {}), ('enabled',), name)
        flag = config.get('enabled', True)
        if type(flag) is not bool:
            raise PolicyError('Analyzer enabled must be a boolean')
        if flag:
            enabled.append(name)
    if not enabled:
        raise PolicyError('At least one analyzer must be enabled')
    overrides = table(doc.get('policy', {}), ('overrides',), 'policy').get('overrides', [])
    if not isinstance(overrides, list) or len(overrides) > 64:
        raise PolicyError('Expected at most 64 policy overrides')
    result = []
    for override in overrides:
        table(override, ('paths', 'ignore'), 'override')
        paths = strings(override.get('paths'), 'paths')
        rules = strings(override.get('ignore'), 'ignore')
        for p in paths:
            if '\\' in p or any(s in ('', '.', '..') for s in p.split('/')) or any('**' in s and s != '**' for s in p.split('/')):
                raise PolicyError('Paths must be root-relative POSIX globs; ** must be a whole segment')
        for r in rules:
            if not re.fullmatch(r'(?:ruff:(?:[A-Z]+[0-9]+|invalid-syntax)|bandit:B[0-9]{3})', r):
                raise PolicyError('Ignore rules must be exact analyzer-qualified IDs')
        result.append(Override(paths, rules))
    return Policy(severity, tuple(enabled), tuple(sorted(set(result), key=lambda o: (o.paths, o.ignore))))


def read_policy(repo: Path, base: str) -> Policy:
    entry = git(repo, 'ls-tree', '--full-tree', '-z', base, '--', NAME)
    if not entry:
        return Policy()
    metadata, _, path = entry.rstrip(b'\0').partition(b'\t')
    mode, kind, oid = metadata.split()
    if path != NAME.encode() or mode not in {b'100644', b'100755'} or kind != b'blob':
        raise PolicyError('Policy must be a regular committed file')
    oid = oid.decode('ascii')
    if int(git(repo, 'cat-file', '-s', oid)) > MAX_BYTES:
        raise PolicyError('Policy exceeds 64 KiB')
    return parse_policy(git(repo, 'cat-file', 'blob', oid))


def read_candidate(path: Path) -> Policy:
    with path.open('rb') as stream:
        return parse_policy(stream.read(MAX_BYTES + 1))
