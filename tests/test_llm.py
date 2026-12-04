import json
import subprocess
from types import SimpleNamespace as NS

import pytest
from reviewdelta import llm
from reviewdelta.static import StaticReport


def item(**overrides):
    return {'line': 2, 'severity': 'high', 'evidence': 'return 1 / 0',
            'message': 'Division by zero', **overrides}


def response(*items):
    return json.dumps({'findings': list(items)})


def test_validate_and_deduplicate():
    f, = llm.validate(response(item(), item()), 'a.py', {2: '    return 1 / 0'}, 'mock')
    assert (f.path, f.line_start, f.severity) == ('a.py', 2, 'high')


@pytest.mark.parametrize('bad', [item(line=3), item(line=True), item(evidence='made up'), item(severity='critical')])
def test_reject_invalid_finding(bad):
    with pytest.raises(ValueError):
        llm.validate(response(item(), bad), 'a.py', {2: 'return 1 / 0'}, 'mock')


def test_reject_invalid_json():
    with pytest.raises(ValueError):
        llm.validate('not JSON', 'a.py', {}, 'mock')


@pytest.fixture
def repo(tmp_path, monkeypatch):
    def run(*args):
        return subprocess.check_output(['git', *args], cwd=tmp_path)
    run('init', '-b', 'main')
    run('config', 'user.name', 'Test')
    run('config', 'user.email', 'test@example.invalid')
    file = tmp_path / 'example.py'
    file.write_text('def calculate():\n    return 1\n')
    run('add', '.')
    run('commit', '-m', 'Base')
    run('switch', '-c', 'feature')
    file.write_text('def calculate():\n    return 1 / 0\n')
    run('add', '.')
    run('commit', '-m', 'Change')
    file.write_text('def calculate():\n    return 42\n')
    monkeypatch.setattr(llm, 'review_static', lambda repo, base, head: StaticReport(head))
    return tmp_path


def test_mock_uses_committed_snapshot(repo):
    report = llm.review_hybrid(repo, 'main', 'HEAD', llm.MockProvider())
    assert report.llm_reviewed_files == ['example.py']
    assert report.llm_findings[0].line_start == 2
    assert report.usage[0]['input_tokens'] is None
    assert not report.llm_errors


def test_provider_error_is_redacted(repo):
    class Broken(llm.MockProvider):
        def complete(self, prompt):
            raise RuntimeError('sensitive test value')
    report = llm.review_hybrid(repo, 'main', 'HEAD', Broken())
    assert report.llm_errors and not report.llm_reviewed_files
    assert 'sensitive test value' not in str(report.llm_errors)


def test_prompt_budget(repo, monkeypatch):
    monkeypatch.setattr(llm, 'MAX_PROMPT_BYTES', 1)
    report = llm.review_hybrid(repo, 'main', 'HEAD', llm.MockProvider())
    assert report.llm_skipped and not report.usage


def test_truncated_output(repo):
    class Truncated(llm.MockProvider):
        def complete(self, prompt):
            return llm.Completion(response(item()), 12, 8, False)
    report = llm.review_hybrid(repo, 'main', 'HEAD', Truncated())
    assert not report.llm_findings and report.llm_errors
    assert report.usage[0]['output_tokens'] == 8


def test_anthropic_adapter():
    def create(**kwargs):
        assert kwargs['system'] == llm.SYSTEM
        assert kwargs['model'] == 'example'
        return NS(content=[NS(type='text', text=response())], usage=NS(input_tokens=10, output_tokens=5), stop_reason='end_turn')
    provider = llm.AnthropicProvider('example', NS(messages=NS(create=create)))
    assert provider.complete('input') == llm.Completion(response(), 10, 5)


def test_openai_adapter():
    def create(**kwargs):
        assert kwargs['store'] is False
        assert kwargs['instructions'] == llm.SYSTEM
        return NS(output_text=response(), usage=NS(input_tokens=10, output_tokens=5), status='completed')
    provider = llm.OpenAIProvider('example', NS(responses=NS(create=create)))
    assert provider.complete('input') == llm.Completion(response(), 10, 5)
