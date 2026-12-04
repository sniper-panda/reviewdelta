"""Bounded, opt-in context from committed base files and explicit MCP resources."""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable

from reviewdelta.diff import git

MAX_ITEM_BYTES = 4000
MAX_CONTEXT_BYTES = 8000
MAX_ITEMS = 6
MAX_BLOB_BYTES = 128_000
GUIDES = ('AGENTS.md', 'CONTRIBUTING.md', 'README.md', 'docs/architecture.md')


@dataclass(frozen=True)
class ContextItem:
    source: str
    text: str
    revision: str | None = None


@dataclass(frozen=True)
class ContextOptions:
    repository: bool = False
    paths: tuple[str, ...] = ()
    mcp_command: tuple[str, ...] = ()
    mcp_uri: str | None = None


def safe_path(path: str) -> bool:
    p = PurePosixPath(path)
    return (not p.is_absolute() and str(p) == path and '..' not in p.parts
            and all(not part.startswith('.') for part in p.parts)
            and p.suffix.lower() in {'.md', '.py', '.rst'}
            and '\\' not in path and '\x00' not in path)


def bounded(text: str) -> str:
    return text.encode('utf-8')[:MAX_ITEM_BYTES].decode('utf-8', errors='ignore')


def read_blob(repo: Path, revision: str, path: str) -> ContextItem | None:
    if not safe_path(path):
        return None
    mode = git(repo, 'ls-tree', '--format=%(objectmode)', revision, '--', path).strip()
    if mode not in {b'100644', b'100755'}:
        return None
    ref = f'{revision}:{path}'
    if int(git(repo, 'cat-file', '-s', ref)) > MAX_BLOB_BYTES:
        return None
    try:
        text = git(repo, 'cat-file', 'blob', ref).decode('utf-8')
    except UnicodeError:
        return None
    if '\x00' in text or not text.strip():
        return None
    return ContextItem(path, bounded(text), revision)


def repository_context(repo: Path, revision: str, changed: str, options: ContextOptions):
    """Prefer explicit context, nearest directory guidance, then root guidance."""
    paths = list(options.paths)
    if options.repository:
        parent = PurePosixPath(changed).parent
        for directory in (parent, *parent.parents):
            if str(directory) != '.':
                paths.extend(str(directory / f) for f in ('AGENTS.md', 'README.md'))
        paths.extend(GUIDES)
    items = []
    for path in dict.fromkeys(paths):
        if len(items) >= MAX_ITEMS:
            break
        item = read_blob(repo, revision, path)
        if item is not None:
            items.append(item)
        elif path in options.paths:
            raise ValueError('explicit context file missing, oversized, or unsupported at base commit')
    return items


async def _read_mcp(command: tuple[str, ...], uri: str) -> str:
    # Use the maintained v1 SDK interface; no tool calls or model sampling.
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.types import TextResourceContents
    from pydantic import AnyUrl
    import anyio
    import os

    params = StdioServerParameters(command=command[0], args=list(command[1:]))
    # SDK defaults may pass a small set of environment variables. This is not a sandbox.
    with open(os.devnull, 'w') as log:
        with anyio.fail_after(15):
            async with stdio_client(params, errlog=log) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    result = await session.read_resource(AnyUrl(uri))
                    if not result.contents or any(not isinstance(c, TextResourceContents)
                                                  for c in result.contents):
                        raise ValueError('expected text MCP resource')
                    parts = []
                    remaining = MAX_ITEM_BYTES
                    for c in result.contents:
                        if str(c.uri) != str(AnyUrl(uri)):
                            raise ValueError('unexpected resource URI')
                        if remaining > 0:
                            part = c.text.encode('utf-8')[:remaining].decode('utf-8', errors='ignore')
                            parts.append(part)
                            remaining -= len(part.encode('utf-8')) + 1
                    return '\n'.join(parts)


def mcp_context(options: ContextOptions, reader: Callable | None = None) -> ContextItem | None:
    if not options.mcp_command:
        return None
    uri = options.mcp_uri
    if not uri:
        raise ValueError('MCP URI required')
    text = (reader or (lambda command, uri: asyncio.run(_read_mcp(command, uri))))(options.mcp_command, uri)
    if not isinstance(text, str) or not text.strip() or '\x00' in text:
        raise ValueError('invalid MCP text')
    # Do not persist URIs, which may contain sensitive identifiers.
    return ContextItem('mcp-resource', bounded(text))


def enrich(payload: dict, items: list[ContextItem], max_prompt_bytes: int) -> tuple[str, list[dict]]:
    """Keep the existing source/diff intact; only add context within both budgets."""
    base = json.dumps(payload, ensure_ascii=True)
    accepted: list[dict] = []
    for item in items[:MAX_ITEMS]:
        candidate = {'source': item.source, 'revision': item.revision, 'text': item.text}
        proposed = accepted + [candidate]
        if len(json.dumps(proposed, ensure_ascii=True).encode()) > MAX_CONTEXT_BYTES:
            continue
        prompt = json.dumps({**payload, 'context': proposed}, ensure_ascii=True)
        if len(prompt.encode()) <= max_prompt_bytes:
            accepted = proposed
    if not accepted:
        return base, []
    return json.dumps({**payload, 'context': accepted}, ensure_ascii=True), [
        {'source': x['source'], 'revision': x['revision'], 'bytes': len(x['text'].encode())}
        for x in accepted]


def add_options(parser):
    parser.add_argument('--context', action='store_true', help='Include committed base documentation in model prompts')
    parser.add_argument('--context-file', action='append', default=[], help='Explicit base .md/.rst/.py path (repeatable, max 4)')
    parser.add_argument('--allow-mcp', action='store_true', help='Authorize execution of a trusted local MCP server')
    parser.add_argument('--mcp-command-json', help='JSON array of executable and arguments; never sourced from repository')
    parser.add_argument('--mcp-resource', help='Explicit text resource URI to read once')


def parse_options(args, parser) -> ContextOptions | None:
    if not (args.context or args.context_file or args.allow_mcp or args.mcp_command_json or args.mcp_resource):
        return None
    if args.provider == 'static':
        parser.error('context requires a model provider (mock, anthropic, or openai)')
    if len(args.context_file) > 4 or any(not safe_path(p) for p in args.context_file):
        parser.error('context-file requires up to four repository-relative .md/.rst/.py paths')
    command = ()
    if args.allow_mcp or args.mcp_command_json or args.mcp_resource:
        if not (args.allow_mcp and args.mcp_command_json and args.mcp_resource):
            parser.error('MCP requires --allow-mcp, --mcp-command-json and --mcp-resource')
        try:
            value = json.loads(args.mcp_command_json)
            if (not isinstance(value, list) or not 1 <= len(value) <= 20
                    or any(not isinstance(x, str) or not x or '\x00' in x for x in value)):
                raise ValueError
            command = tuple(value)
        except (ValueError, TypeError):
            parser.error('MCP command must be a JSON array of nonempty strings')
        if len(args.mcp_resource) > 1000 or '://' not in args.mcp_resource:
            parser.error('MCP requires a valid resource URI')
    return ContextOptions(args.context, tuple(args.context_file), command, args.mcp_resource)
