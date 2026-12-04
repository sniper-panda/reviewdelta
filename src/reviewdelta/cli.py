"""Command-line entry point."""
import argparse
import json
import subprocess
from dataclasses import asdict
from pathlib import Path

from reviewdelta import github, incremental, benchmark
from reviewdelta.context import add_options, parse_options
from reviewdelta.diff import collect_changes
from reviewdelta.static import review_static
from reviewdelta.llm import AnthropicProvider, MockProvider, OpenAIProvider, review_hybrid


def main() -> None:
    parser = argparse.ArgumentParser(prog='reviewdelta')
    commands = parser.add_subparsers(dest='command', required=True)
    for name, help_text in (('diff', 'Inspect committed changes'),
                            ('review', 'Review changed Python lines')):
        command = commands.add_parser(name, help=help_text)
        command.add_argument('--base', default='main')
        command.add_argument('--head', default='HEAD')
        if name == 'review':
            command.add_argument('--provider', choices=['static', 'mock', 'anthropic', 'openai'], default='static')
            command.add_argument('--model')
            command.add_argument('--allow-remote', action='store_true', help='Allow sending source code to the selected API')
            add_options(command)
    github.add_commands(commands)
    incremental.add_commands(commands)
    benchmark.add_commands(commands)
    args = parser.parse_args()
    if args.command == 'benchmark':
        benchmark.handle(args, parser)
        return
    if args.command == 'pr-incremental':
        incremental.handle(args, parser)
        return
    if args.command in {'pr', 'pr-draft'}:
        github.handle(args, parser)
        return
    try:
        if args.command == 'diff':
            print(json.dumps([asdict(c) for c in collect_changes(Path.cwd(), args.base, args.head)], indent=2))
            return
        context = parse_options(args, parser)
        if args.provider == 'static':
            report = review_static(Path.cwd(), args.base, args.head)
            print(json.dumps(asdict(report), indent=2))
            if report.errors:
                raise SystemExit(2)
            return
        if args.provider == 'mock':
            provider = MockProvider()
        else:
            if not args.allow_remote or not args.model:
                parser.error('remote review requires --allow-remote and --model')
            try:
                provider = (AnthropicProvider if args.provider == 'anthropic' else OpenAIProvider)(args.model)
            except ImportError:
                parser.error('install the llm extra: pip install -e ".[llm]"')
            except Exception as exc:
                parser.exit(2, f'Provider initialization failed ({type(exc).__name__})\n')
        hybrid = review_hybrid(Path.cwd(), args.base, args.head, provider, context=context)
        print(json.dumps(asdict(hybrid), indent=2))
        if hybrid.static.errors or hybrid.llm_errors or hybrid.llm_skipped:
            raise SystemExit(2)
    except (subprocess.CalledProcessError, OSError) as exc:
        parser.exit(1, f'Git or file operation failed: {type(exc).__name__}\n')
