from types import SimpleNamespace
import pytest
from reviewdelta import github
from reviewdelta.models import ReviewFinding
from reviewdelta.static import StaticReport

BASE, HEAD = 'a'*40, 'b'*40

class Fake:
    def __init__(self):
        self.head = HEAD
        self.posts = []
    def __call__(self, path, *, payload=None, paginate=False):
        if payload is not None:
            self.posts.append(payload)
            return {'id': 12, 'state': 'PENDING'}
        if paginate:
            return [[{'filename':'a.py', 'patch':'@@ -1 +1,2 @@\n-old\n+new\n+next', 'status':'modified'}]]
        return {'state':'open', 'base':{'sha':BASE}, 'head':{'sha':self.head}}


def preview(monkeypatch, fake):
    monkeypatch.setattr(github, 'git', lambda *a: b'')
    findings = [ReviewFinding('ruff','F821','medium','a.py',1,1,'bad name'),
                ReviewFinding('ruff','F401','low','a.py',9,9,'old issue')]
    monkeypatch.setattr(github, 'review_static', lambda *a: StaticReport(HEAD, findings=findings))
    return github.make_preview('.', 'owner/repo', 1, request=fake)


def test_patch_lines():
    assert github.added_lines('@@ -1,2 +1,3 @@\n keep\n-old\n+++literal\n+new\n@@ -9 +10 @@\n-x\n+y') == {2,3,10}


def test_preview_is_read_only(monkeypatch):
    f = Fake()
    p = preview(monkeypatch, f)
    assert not f.posts and len(p['comments']) == 1 and len(p['omitted']) == 1
    assert p['comments'][0]['line'] == 1 and p['head'] == HEAD


def test_pending_payload(monkeypatch):
    f = Fake()
    p = preview(monkeypatch, f)
    assert github.create_draft(p, f)['state'] == 'PENDING'
    assert 'event' not in f.posts[0] and f.posts[0]['commit_id'] == HEAD


def test_stale_preview(monkeypatch):
    f = Fake()
    p = preview(monkeypatch, f)
    f.head = 'c'*40
    with pytest.raises(github.GitHubError, match='changed'):
        github.create_draft(p, f)
    assert not f.posts


def test_mock_cannot_post(monkeypatch):
    f = Fake()
    p = preview(monkeypatch, f)
    p['provider'] = 'mock'
    with pytest.raises(github.GitHubError, match='Mock'):
        github.create_draft(p, f)
    assert not f.posts


def test_incomplete_review(monkeypatch):
    f = Fake()
    p = preview(monkeypatch, f)
    p['errors'] = ['tool failed']
    with pytest.raises(github.GitHubError, match='Incomplete'):
        github.create_draft(p, f)
    assert not f.posts


def test_invalid_anchor(monkeypatch):
    f = Fake()
    p = preview(monkeypatch, f)
    p['comments'][0]['line'] = 99
    with pytest.raises(github.GitHubError, match='anchor'):
        github.create_draft(p, f)
    assert not f.posts


def test_invalid_repository():
    with pytest.raises(github.GitHubError):
        github.endpoint('../repo', 1)
