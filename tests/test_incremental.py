import sqlite3
import subprocess

import pytest

from reviewdelta import incremental, static
from reviewdelta.models import ReviewFinding


class Repo:
    def __init__(self, path, monkeypatch):
        self.path = path
        self.db = path.parent / 'review-state.sqlite3'
        path.mkdir()
        self.git('init', '-b', 'main')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.commit('a.py', 'value = 1\n')
        self.base = self.head()
        self.git('switch', '-c', 'feature')
        self.commit('a.py', 'value = 1\nprint(missing)\n')
        self.calls = []
        def analyze(file, path):
            self.calls.append(path)
            return [ReviewFinding('ruff', 'F821', 'medium', path, i, i, 'Undefined name')
                    for i, line in enumerate(file.read_text().splitlines(), 1) if 'print(missing)' in line]
        monkeypatch.setattr(static, 'ruff_findings', analyze)
        monkeypatch.setattr(static, 'bandit_findings', lambda *args: [])

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.path, stderr=subprocess.DEVNULL).decode().strip()

    def head(self):
        return self.git('rev-parse', 'HEAD')

    def commit(self, name, text):
        (self.path / name).write_text(text)
        self.git('add', name)
        self.git('commit', '-m', 'test change')

    def api(self, endpoint):
        return {'state': 'open', 'base': {'sha': self.base}, 'head': {'sha': self.head()}}

    def run(self, **kwargs):
        return incremental.review_incremental(self.path, 'owner/repo', 1, self.db,
                                              request=self.api, policy='test', **kwargs)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    return Repo(tmp_path / 'repo', monkeypatch)


def test_baseline_and_idempotent_repeat(repo):
    report = repo.run()
    assert report['mode'] == 'baseline' and len(report['new']) == 1
    assert repo.run()['mode'] == 'unchanged'
    assert repo.calls == ['a.py']
    with sqlite3.connect(repo.db) as db:
        state = db.execute('SELECT active FROM incremental_v1').fetchone()[0]
    assert 'Undefined name' not in state and 'print(missing)' not in state


def test_shifted_line_recurs_and_new_file_reviewed(repo):
    initial = repo.run()['new'][0]
    repo.commit('a.py', '# note\nvalue = 1\nprint(missing)\n')
    repo.commit('b.py', 'print(missing)\n')
    report = repo.run()
    assert report['mode'] == 'incremental'
    assert report['affected_files'] == ['a.py', 'b.py']
    assert report['recurring'][0]['fingerprint'] == initial['fingerprint']
    assert report['recurring'][0]['line_start'] == 3
    assert [x['path'] for x in report['new']] == ['b.py']


def test_unaffected_files_carried_without_rescan(repo):
    repo.run()
    repo.commit('README.md', 'docs\n')
    report = repo.run()
    assert report['affected_files'] == [] and report['reviewed_files'] == []
    assert len(report['carried_forward']) == 1 and repo.calls == ['a.py']


def test_fix_and_reappearance(repo):
    repo.run()
    repo.commit('a.py', 'value = 2\n')
    report = repo.run()
    assert report['active_count'] == 0 and len(report['no_longer_observed']) == 1
    repo.commit('a.py', 'value = 2\nprint(missing)\n')
    assert len(repo.run()['new']) == 1


def test_multiple_identical_findings_not_collapsed(repo):
    repo.run()
    repo.commit('a.py', 'value = 1\nprint(missing)\nprint(missing)\n')
    report = repo.run()
    assert len(report['new']) == len(report['recurring']) == 1
    assert report['active_count'] == 2


def test_force_push_rebaseline(repo):
    repo.run()
    repo.git('reset', '--hard', repo.base)
    repo.commit('a.py', '# changed history\nprint(missing)\n')
    report = repo.run()
    assert report['mode'] == 'baseline' and 'history rewritten' in report['reason']
    assert len(report['new']) == 1 and not report['no_longer_observed']


def test_base_change_rebaseline(repo):
    repo.run()
    repo.git('switch', 'main')
    repo.commit('base.txt', 'base updated')
    repo.base = repo.head()
    repo.git('switch', 'feature')
    assert repo.run()['reason'] == 'base or merge base changed'


def test_failure_preserves_checkpoint(repo, monkeypatch):
    first = repo.run()['head']
    repo.commit('a.py', 'print(missing)\nprint(missing)\n')
    with monkeypatch.context() as patch:
        def fail(*args):
            raise static.AnalyzerError('tool unavailable')
        patch.setattr(static, 'ruff_findings', fail)
        with pytest.raises(incremental.StateError, match='state not advanced'):
            repo.run()
    assert repo.run()['previous_head'] == first


def test_pr_changes_during_scan_rolls_back(repo):
    initial = repo.run()['head']
    repo.commit('a.py', 'value = 2\nprint(missing)\n')
    def racing(*args, **kwargs):
        result = static.review_static(*args, **kwargs)
        repo.commit('extra.py', 'x = 1\n')
        return result
    with pytest.raises(incremental.StateError, match='changed during analysis'):
        repo.run(analyze=racing)
    assert repo.run()['previous_head'] == initial


def test_explicit_rebaseline(repo):
    repo.run()
    assert repo.run(rebaseline=True)['reason'] == 'requested rebaseline'


def test_real_analyzers_across_commits(tmp_path, monkeypatch):
    """Verify recurring, carried and absent real findings."""

    # Initialize the test repository, then restore real analyzers.
    with monkeypatch.context() as patch:
        demo = Repo(tmp_path / "repo", patch)

    demo.commit("b.py", "print(other_missing)\n")

    baseline = demo.run()

    assert baseline["mode"] == "baseline"
    assert baseline["active_count"] == 2

    original = next(
        f for f in baseline["new"]
        if f["path"] == "a.py" and f["rule_id"] == "F821"
    )

    # Shift the original finding without changing its identity.
    demo.commit(
        "a.py",
        "# Additional context\nvalue = 1\nprint(missing)\n",
    )

    result = demo.run()

    assert result["mode"] == "incremental"
    assert result["affected_files"] == ["a.py"]
    assert result["reviewed_files"] == ["a.py"]
    assert result["new"] == []
    assert len(result["recurring"]) == 1
    assert len(result["carried_forward"]) == 1

    recurring = result["recurring"][0]

    assert recurring["fingerprint"] == original["fingerprint"]
    assert recurring["line_start"] == 3
    assert result["carried_forward"][0]["path"] == "b.py"

    # Fix the original finding; leave the other file untouched.
    demo.commit("a.py", "value = 1\nprint(value)\n")

    result = demo.run()

    assert result["active_count"] == 1
    assert len(result["no_longer_observed"]) == 1
    assert result["no_longer_observed"][0]["path"] == "a.py"
    assert result["carried_forward"][0]["path"] == "b.py"
