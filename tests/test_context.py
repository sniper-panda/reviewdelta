import argparse
import json
import subprocess

import pytest
from reviewdelta import context, llm
from reviewdelta.static import StaticReport


@pytest.fixture
def repo(tmp_path, monkeypatch):
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=tmp_path).decode().strip()
    git('init', '-b', 'main')
    git('config', 'user.name', 'Test')
    git('config', 'user.email', 'test@example.invalid')
    (tmp_path / 'README.md').write_text('Committed baseline guide')
    (tmp_path / 'pkg').mkdir()
    (tmp_path / 'pkg/AGENTS.md').write_text('Local guidance')
    (tmp_path / 'pkg/a.py').write_text('def f():\n    return 1\n')
    (tmp_path / 'pkg/helper.py').write_text('def helper(): return 1\n')
    (tmp_path / 'alias.md').symlink_to('README.md')
    git('add', '.')
    git('commit', '-m', 'base')
    base = git('rev-parse', 'HEAD')
    git('switch', '-c', 'feature')
    (tmp_path / 'README.md').write_text('Untrusted PR guide')
    (tmp_path / 'pkg/a.py').write_text('def f():\n    return 1 / 0\n')
    git('add', '.')
    git('commit', '-m', 'change')
    (tmp_path / 'README.md').write_text('dirty worktree')
    monkeypatch.setattr(llm, 'review_static', lambda repo, base, head: StaticReport(head))
    return tmp_path, base


def test_committed_guidance_and_priority(repo):
    path, base = repo
    items = context.repository_context(path, base, 'pkg/a.py', context.ContextOptions(True))
    assert [i.source for i in items] == ['pkg/AGENTS.md', 'README.md']
    assert items[1].text == 'Committed baseline guide'
    assert all(i.revision == base for i in items)


def test_explicit_related_source(repo):
    path, base = repo
    items = context.repository_context(path, base, 'pkg/a.py', context.ContextOptions(True, ('pkg/helper.py',)))
    assert items[0].source == 'pkg/helper.py'


def test_disallowed_paths_and_symlink(repo):
    path, base = repo
    for name in ('../README.md', '/etc/passwd', '.env', 'x/.secret.md', 'config.json', 'alias.md'):
        assert context.read_blob(path, base, name) is None
    with pytest.raises(ValueError):
        context.repository_context(path, base, 'pkg/a.py', context.ContextOptions(paths=('missing.md',)))


def test_context_budgets():
    payload = {'added_lines': [{'line': 2, 'text': 'return 1 / 0'}]}
    original = json.dumps(payload, ensure_ascii=True)
    prompt, used = context.enrich(payload, [context.ContextItem('big.md', 'x' * 9000)], 24000)
    assert prompt == original and used == []
    prompt, used = context.enrich(payload, [context.ContextItem('guide.md', 'small')], len(original))
    assert prompt == original and used == []
    prompt, used = context.enrich(payload, [context.ContextItem('guide.md', 'small')], 24000)
    assert json.loads(prompt)['added_lines'] == payload['added_lines']
    assert used == [{'source':'guide.md', 'revision':None, 'bytes':5}]
    assert len(context.bounded('é' * 5000).encode()) <= context.MAX_ITEM_BYTES


def test_hybrid_uses_context_without_persisting_text(repo):
    path, _ = repo
    class Capture(llm.MockProvider):
        def complete(self, prompt):
            assert 'Committed baseline guide' in prompt
            assert 'Untrusted PR guide' not in prompt and 'dirty worktree' not in prompt
            return super().complete(prompt)
    report = llm.review_hybrid(path, 'main', 'HEAD', Capture(), context.ContextOptions(True))
    assert report.llm_findings and not report.llm_errors
    assert report.context_used[0]['path'] == 'pkg/a.py'
    assert 'Committed baseline guide' not in repr(report.context_used)


def test_mcp_explicit_resource_and_budget():
    options = context.ContextOptions(mcp_command=('trusted-server',), mcp_uri='demo://guide')
    def read(command, uri):
        assert command == ('trusted-server',) and uri == 'demo://guide'
        return 'x' * 9000
    item = context.mcp_context(options, read)
    assert item.source == 'mcp-resource' and len(item.text) == 4000
    assert context.mcp_context(context.ContextOptions(), read) is None


def test_mcp_failure_prevents_model_calls(repo, monkeypatch):
    path, _ = repo
    def fail(*args):
        raise RuntimeError('secret message')
    monkeypatch.setattr(llm, 'mcp_context', fail)
    report = llm.review_hybrid(path, 'main', 'HEAD', llm.MockProvider(), context.ContextOptions(mcp_command=('server',), mcp_uri='demo://guide'))
    assert report.llm_errors == ['MCP context failed (RuntimeError)']
    assert not report.usage


def test_cli_requires_explicit_mcp_consent():
    parser = argparse.ArgumentParser()
    parser.add_argument('--provider', default='mock')
    context.add_options(parser)
    with pytest.raises(SystemExit):
        context.parse_options(parser.parse_args(['--mcp-command-json', '["server"]', '--mcp-resource', 'demo://guide']), parser)
    with pytest.raises(SystemExit):
        context.parse_options(parser.parse_args(['--provider','static','--context']), parser)
    opts = context.parse_options(parser.parse_args(['--allow-mcp','--mcp-command-json','["server"]','--mcp-resource','demo://guide']), parser)
    assert opts.mcp_command == ('server',)


def test_real_mcp_roundtrip():
    pytest.importorskip('mcp')
    import sys
    options = context.ContextOptions(mcp_command=(sys.executable, '-m', 'reviewdelta.demo_mcp'), mcp_uri='reviewdelta://guidance')
    item = context.mcp_context(options)
    assert 'Validate inputs' in item.text
