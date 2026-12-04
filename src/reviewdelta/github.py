"""Preview GitHub PR reviews and explicitly create pending reviews via gh."""
import argparse
import json
import os
import re
import subprocess
from dataclasses import asdict
from pathlib import Path

from reviewdelta.diff import git
from reviewdelta.context import add_options, parse_options
from reviewdelta.llm import AnthropicProvider, MockProvider, OpenAIProvider, review_hybrid
from reviewdelta.static import review_static


class GitHubError(RuntimeError):
    pass


MAX_COMMENTS = 30
REPO = re.compile(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z')
SHA = re.compile(r'[a-f0-9]{40}\Z')
HUNK = re.compile(r'^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@')


def api(endpoint, *, payload=None, paginate=False):
    # Fixed host, no shell, no credentials in command arguments.
    args = ['gh', 'api', '--hostname', 'github.com', '-H',
            'Accept: application/vnd.github+json', '-H',
            'X-GitHub-Api-Version: 2022-11-28', endpoint]
    if paginate:
        args += ['--paginate', '--slurp']
    if payload is not None:
        args += ['--method', 'POST', '--input', '-']
    try:
        result = subprocess.run(args, input=json.dumps(payload) if payload is not None else None,
                                capture_output=True, text=True, timeout=60, check=False,
                                env={**os.environ, 'GH_PROMPT_DISABLED': '1'})
        if result.returncode:
            raise GitHubError('GitHub API failed; check gh auth status, access and PR state. No automatic retry.')
        return json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise GitHubError('GitHub API unavailable or invalid response; no automatic retry.') from exc


def endpoint(repo, number):
    if not isinstance(repo, str) or not REPO.fullmatch(repo) or any(x in {'.', '..'} for x in repo.split('/')):
        raise GitHubError('Use OWNER/REPO on github.com')
    if type(number) is not int or number < 1:
        raise GitHubError('PR number must be positive')
    return f'repos/{repo}/pulls/{number}'


def snapshot(repo, number, request=api):
    data = request(endpoint(repo, number))
    if data['state'] != 'open':
        raise GitHubError('PR must be open')
    base, head = data['base']['sha'], data['head']['sha']
    if not all(isinstance(x, str) and SHA.fullmatch(x) for x in (base, head)):
        raise GitHubError('Invalid commit IDs from GitHub')
    return base, head


def added_lines(patch):
    """Parse actual right-side additions, including hunk boundaries."""
    result = set()
    line = None
    for text in patch.split('\n'):
        match = HUNK.match(text)
        if match:
            line = int(match[1])
        elif line is not None:
            if text.startswith('+'):
                result.add(line)
                line += 1
            elif text.startswith(' '):
                line += 1
            elif text.startswith(('-', '\\')):
                continue
            else:
                line = None
    return result


def anchors(repo, number, request=api):
    pages = request(endpoint(repo, number) + '/files?per_page=100', paginate=True)
    return {item['filename']: added_lines(item['patch']) for page in pages for item in page
            if isinstance(item.get('patch'), str) and item.get('status') != 'removed'}


def make_preview(worktree, repo, number, provider=None, request=api, context=None):
    base, head = snapshot(repo, number, request)
    for sha in (base, head):
        try:
            git(worktree, 'cat-file', '-e', f'{sha}^{{commit}}')
        except subprocess.CalledProcessError as exc:
            raise GitHubError('PR commits missing locally. Fetch base branch and refs/pull/NUMBER/head from origin.') from exc
    if provider is None:
        report = review_static(worktree, base, head)
        findings, errors, skipped = report.findings, report.errors, report.skipped
        source = 'static'
    else:
        report = (review_hybrid(worktree, base, head, provider, context=context)
                  if context else review_hybrid(worktree, base, head, provider))
        findings = report.static.findings + report.llm_findings
        errors = report.static.errors + report.llm_errors
        skipped = report.static.skipped + report.llm_skipped
        source = provider.name
    allowed = anchors(repo, number, request)
    if snapshot(repo, number, request) != (base, head):
        raise GitHubError('PR changed during preview; fetch and regenerate')
    comments, omitted, seen = [], [], set()
    for f in sorted(findings, key=lambda f: ({'high':0, 'medium':1, 'low':2}.get(f.severity, 3), f.path, f.line_start)):
        candidates = [i for i in allowed.get(f.path, set()) if f.line_start <= i <= f.line_end]
        if not candidates:
            omitted.append({'path': f.path, 'rule': f.rule_id, 'reason': 'no GitHub diff anchor'})
            continue
        line = min(candidates)
        # Keep model/tool text plain; suppress mentions and markup.
        message = ' '.join(f.message.split()).replace('@', '@\u200b').replace('<', '‹').replace('>', '›')
        # Indented code block keeps model-generated Markdown/link text inert.
        body = f'ReviewDelta draft · {f.severity.upper()} · {f.source}/{f.rule_id}\n\n    {message[:1000]}'
        key = (f.path, line, body)
        if key in seen:
            continue
        seen.add(key)
        if len(comments) >= MAX_COMMENTS:
            omitted.append({'path': f.path, 'rule': f.rule_id, 'reason': 'comment limit'})
            continue
        comments.append({'path': f.path, 'line': line, 'side': 'RIGHT', 'body': body})
    return {'repository': repo, 'number': number, 'base': base, 'head': head,
            'provider': source, 'errors': errors, 'skipped': skipped, 'omitted': omitted,
            'comments': comments, 'report': asdict(report)}


def create_draft(preview, request=api):
    repo, number = preview['repository'], preview['number']
    target = endpoint(repo, number)
    if preview['provider'] not in {'static', 'anthropic', 'openai'}:
        raise GitHubError('Mock findings are for testing only; cannot create a GitHub draft')
    if preview['errors'] or (preview['provider'] != 'static' and preview['report']['llm_skipped']):
        raise GitHubError('Incomplete review; resolve analyzer or model errors/skips first')
    comments = preview['comments']
    if not isinstance(comments, list) or not 1 <= len(comments) <= MAX_COMMENTS:
        raise GitHubError('No publishable comments or comment budget exceeded')
    expected = (preview['base'], preview['head'])
    if snapshot(repo, number, request) != expected:
        raise GitHubError('PR changed since preview; regenerate')
    allowed = anchors(repo, number, request)
    for c in comments:
        if (set(c) != {'path','line','side','body'} or type(c['line']) is not int
                or c['side'] != 'RIGHT' or c['line'] not in allowed.get(c['path'], set())
                or not isinstance(c['body'], str) or not 1 <= len(c['body']) <= 1500):
            raise GitHubError('Invalid or stale comment anchor')
    if snapshot(repo, number, request) != expected:
        raise GitHubError('PR changed since preview; regenerate')
    # No event means PENDING, not COMMENT / APPROVE / REQUEST_CHANGES.
    result = request(target + '/reviews', payload={'commit_id': expected[1],
                     'body': 'Drafted by ReviewDelta. Advisory findings; verify before submission.',
                     'comments': comments})
    return {'id': result['id'], 'state': result['state'], 'url': result.get('html_url')}


def add_commands(commands):
    pr = commands.add_parser('pr', help='Preview a GitHub pull request review')
    pr.add_argument('--repo', required=True, help='OWNER/REPO')
    pr.add_argument('--number', required=True, type=int)
    pr.add_argument('--provider', choices=['static','mock','anthropic','openai'], default='static')
    pr.add_argument('--model')
    pr.add_argument('--allow-remote', action='store_true')
    add_options(pr)
    pr.add_argument('--output', type=Path, help='Save preview JSON (must not already exist)')
    draft = commands.add_parser('pr-draft', help='Create a pending review from an inspected preview')
    draft.add_argument('--preview', required=True, type=Path)
    draft.add_argument('--confirm', action='store_true', help='Explicitly authorize GitHub write')


def handle(args, parser):
    try:
        if args.command == 'pr-draft':
            if not args.confirm:
                parser.error('pr-draft requires --confirm after inspecting the preview')
            print(json.dumps(create_draft(json.loads(args.preview.read_text())), indent=2))
            return
        context = parse_options(args, parser)
        provider = None
        if args.provider == 'mock':
            provider = MockProvider()
        elif args.provider != 'static':
            if not args.allow_remote or not args.model:
                parser.error('remote review requires --allow-remote and --model')
            try:
                provider = (AnthropicProvider if args.provider == 'anthropic' else OpenAIProvider)(args.model)
            except Exception as exc:
                raise GitHubError(f'Provider initialization failed ({type(exc).__name__})') from exc
        preview = make_preview(Path.cwd(), args.repo, args.number, provider, context=context)
        output = json.dumps(preview, indent=2)
        if args.output:
            with args.output.open('x', encoding='utf-8') as stream:
                stream.write(output + '\n')
        print(output)
        if preview['errors'] or (provider and preview['report']['llm_skipped']):
            raise SystemExit(2)
    except GitHubError as exc:
        parser.exit(2, f'{exc}\n')
    except (KeyError, ValueError, TypeError, AttributeError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f'PR operation failed ({type(exc).__name__}); no automatic retry\n')
