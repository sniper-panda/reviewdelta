import subprocess

import pytest

from reviewdelta import benchmark, incremental, static
from reviewdelta.models import ReviewFinding
from reviewdelta.policy import Policy, PolicyError, matches, parse_policy, read_policy

CANDIDATE = b'''[[policy.overrides]]
paths = ["tests/**/*.py"]
ignore = ["bandit:B101"]
'''


def finding(path='tests/test_a.py', source='bandit', rule='B101', severity='low'):
    return ReviewFinding(source, rule, severity, path, 1, 1, 'test finding')


def test_glob_and_narrow_suppression():
    policy = parse_policy(CANDIDATE)
    assert matches('tests/**/*.py', 'tests/test_a.py')
    assert matches('tests/**/*.py', 'tests/nested/test_a.py')
    assert not matches('tests/*.py', 'tests/nested/test_a.py')
    assert not matches('tests/**/*.py', 'src/tests/test_a.py')
    assert policy.suppression(finding()) == 'path_override'
    assert policy.suppression(finding('tests/nested/a.py')) == 'path_override'
    assert policy.suppression(finding('src/a.py')) is None
    assert policy.suppression(finding(rule='B603')) is None
    assert policy.suppression(finding(source='ruff', rule='B101')) is None


def test_severity_and_analyzer_switches():
    policy = parse_policy(b'[review]\nminimum_severity="medium"\n[analyzers.bandit]\nenabled=false\n')
    assert policy.suppression(finding()) == 'analyzer_disabled'
    assert policy.suppression(finding(source='ruff', rule='F401')) == 'minimum_severity'
    assert policy.suppression(finding(source='ruff', rule='F821', severity='medium')) is None


@pytest.mark.parametrize('data', [b'[review]\nmin_severity="low"', b'[review]\nminimum_severity=[]',
    b'[analyzers.ruff]\nenabled="false"', b'[analyzers.ruff]\nenabled=false\n[analyzers.bandit]\nenabled=false',
    b'[[policy.overrides]]\npaths=["../*.py"]\nignore=["bandit:B101"]',
    b'[[policy.overrides]]\npaths=["tests/*.py"]\nignore=["B101"]', b'x' * 65537])
def test_invalid_policy(data):
    with pytest.raises(PolicyError):
        parse_policy(data)


def test_fingerprint_canonical():
    assert parse_policy(b'').fingerprint == Policy().fingerprint
    assert parse_policy(b'# comment\n' + CANDIDATE).fingerprint == parse_policy(CANDIDATE).fingerprint
    assert parse_policy(CANDIDATE).fingerprint != Policy().fingerprint


@pytest.fixture
def repo(tmp_path):
    def run(*args):
        return subprocess.check_output(['git', *args], cwd=tmp_path).decode().strip()
    def commit(name, text):
        f = tmp_path / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
        run('add', name)
        run('commit', '-m', 'fixture')
    run('init', '-b', 'main')
    run('config', 'user.name', 'Test')
    run('config', 'user.email', 'test@example.invalid')
    commit('README.md', 'base')
    commit('.reviewdelta.toml', CANDIDATE.decode())
    run('switch', '-c', 'feature')
    commit('tests/test_a.py', 'assert True\n')
    commit('src/a.py', 'assert True\n')
    return tmp_path, run, commit


def test_base_policy_not_head_or_worktree(repo, monkeypatch):
    path, run, commit = repo
    commit('.reviewdelta.toml', '[analyzers.bandit]\nenabled=false\n')
    (path / '.reviewdelta.toml').write_text('invalid working tree')
    monkeypatch.setattr(static, 'ruff_findings', lambda *a: [])
    monkeypatch.setattr(static, 'bandit_findings', lambda file, p: [finding(p)])
    report = static.review_static(path, 'main', 'HEAD')
    assert not report.errors
    assert [f.path for f in report.findings] == ['src/a.py']
    assert read_policy(path, 'main') == parse_policy(CANDIDATE)
    assert report.suppressed_by_rule == {'bandit:B101': 1}
    assert report.policy_fingerprint == parse_policy(CANDIDATE).fingerprint


def test_disabled_analyzer_not_executed(repo, monkeypatch):
    path, _, _ = repo
    monkeypatch.setattr(static, 'ruff_findings', lambda *a: [])
    def unexpected(*args):
        pytest.fail('disabled analyzer called')
    monkeypatch.setattr(static, 'bandit_findings', unexpected)
    policy = parse_policy(b'[analyzers.bandit]\nenabled=false')
    report = static.review_static(path, 'main', 'HEAD', policy=policy)
    assert not report.errors and len(report.reviewed_files) == 2


def test_invalid_base_fails_closed(repo, monkeypatch):
    path, run, commit = repo
    run('switch', 'main')
    commit('.reviewdelta.toml', '[review]\nunknown=true')
    run('switch', 'feature')
    monkeypatch.setattr(static, 'ruff_findings', lambda *a: pytest.fail('unexpected scan'))
    assert static.review_static(path, 'main', 'HEAD').errors
    def api(endpoint):
        return {'state':'open', 'base':{'sha':run('rev-parse','main')}, 'head':{'sha':run('rev-parse','HEAD')}}
    state = path / 'state.sqlite3'
    with pytest.raises(incremental.StateError, match='Invalid review policy'):
        incremental.review_incremental(path, 'owner/repo', 1, state, request=api, policy='test')
    assert not state.exists()


def test_policy_change_rebaselines(repo, monkeypatch):
    path, run, commit = repo
    monkeypatch.setattr(static, 'ruff_findings', lambda *a: [])
    monkeypatch.setattr(static, 'bandit_findings', lambda file, p: [finding(p)])
    def api(endpoint):
        return {'state':'open', 'base':{'sha':run('rev-parse','main')}, 'head':{'sha':run('rev-parse','HEAD')}}
    def review():
        return incremental.review_incremental(path, 'owner/repo', 1, path/'state.sqlite3', request=api, policy='test')
    assert review()['active_count'] == 1
    assert review()['mode'] == 'unchanged'
    run('switch', 'main')
    commit('.reviewdelta.toml', '# no suppression')
    run('switch', 'feature')
    result = review()
    assert result['mode'] == 'baseline' and result['reason'] == 'analysis policy changed'
    assert result['active_count'] == 2


def test_benchmark_same_scan_and_counts(repo, monkeypatch):
    path, _, _ = repo
    calls = []
    def analyze(file, p):
        calls.append(p)
        return [finding(p)]
    monkeypatch.setattr(static, 'bandit_findings', analyze)
    monkeypatch.setattr(static, 'ruff_findings', lambda *a: [])
    monkeypatch.setattr(benchmark, 'version', lambda x: 'fixture')
    result = benchmark.benchmark(path, 'main', 'HEAD', parse_policy(CANDIDATE))
    assert result['before'] == 2 and result['after'] == 1
    assert result['reduction_percent'] == 50
    assert result['suppressed_by_rule'] == {'bandit:B101': 1}
    assert len(calls) == 2
    assert benchmark.compare([], Policy())['reduction_percent'] == 0


def test_real_policy_benchmark(repo):
    path, _, _ = repo
    result = benchmark.benchmark(path, 'main', 'HEAD', parse_policy(CANDIDATE))
    assert result['before'] == 2 and result['after'] == 1
    assert result['suppressed_by_rule'] == {'bandit:B101': 1}
    report = static.review_static(path, 'main', 'HEAD')
    assert not report.errors and [f.path for f in report.findings] == ['src/a.py']
