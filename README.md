
# ReviewDelta
[![CI](https://github.com/sniper-panda/reviewdelta/actions/workflows/ci.yml/badge.svg)](https://github.com/sniper-panda/reviewdelta/actions/workflows/ci.yml)


An open-source, incremental AI code review agent designed to make
pull request reviews more accurate, contextual, and actionable.

## Overview

ReviewDelta aims to combine deterministic static analysis,
repository context, and large language model reasoning to help
developers identify bugs, security vulnerabilities, code quality
issues, and potential regressions.

Unlike approaches that repeatedly review an entire pull request,
ReviewDelta focuses on incremental changes, finding deduplication,
and reducing unnecessary review noise.

## Project Status

Early development — working review engine.

### Implemented

- Merge-base-aware Git diff extraction.
- Structured review findings.
- Ruff and Bandit static analysis.
- Changed-line filtering.
- Provider-independent LLM review engine.
- Anthropic and OpenAI API adapters.
- Offline mock provider.
- Source evidence and response validation.
- Token usage tracking and request budgets.
- GitHub pull request review previews.
- Human-controlled pending review creation.
- Read-only automated PR review workflow.
- 66 automated tests.

Live model API calls, authenticated draft creation,
and automated PR workflow verification are pending.

## Design Goals

- Incremental, diff-aware code reviews.
- Evidence-backed and actionable review comments.
- Integration with existing static analysis tools.
- Context-aware reasoning using repository documentation.
- Support for multiple LLM providers.
- Human-in-the-loop review and feedback.
- Transparent evaluation of review quality and cost.

## Proposed Architecture

```mermaid
flowchart TD
    A[Git Diff / Pull Request] --> B[Change Detection Engine]
    B --> C[Static Analysis]
    B --> D[Context Retrieval]
    C --> E[LLM Review Engine]
    D --> E
    E --> F[Finding Validation]
    F --> G[Deduplication]
    G --> H[Review Output]
    H --> I[Human Feedback]
```


## Getting Started

### Requirements

- Python 3.11 or higher
- Git

### Installation

Clone the repository and install ReviewDelta:

```bash
git clone https://github.com/sniper-panda/reviewdelta.git
cd reviewdelta
python -m pip install -e ".[dev]"
```

### Inspect committed changes

From a Git repository, run:

```bash
reviewdelta diff --base main --head HEAD
```

The command returns JSON containing changed file paths,
addition and deletion counts, and new-side line numbers.

### Run tests

```bash
python -m pytest -v
```

### Current Limitations

- Only committed changes are inspected.
- Renames are represented as deletions and additions.
- AI-powered review generation is not yet available.
- Previous review state is not yet persisted.
```


## Roadmap

### Phase 1 - Local Review Engine

- [x] Git diff extraction and parsing
- [x] Structured review findings
- [x] Python static analysis integration
- [x] Command-line interface
- [x] Unit tests

### Phase 2 - GitHub Integration

- [x] Pull request ingestion
- [x] GitHub Actions integration
- [x] Inline review comments
- [x] Draft pull request reviews

### Phase 3 - Incremental Review

- [x] Commit-level change tracking
- [x] Finding fingerprints
- [ ] Duplicate comment detection
- [ ] Stale finding identification

### Phase 4 - Context and Intelligence

- [x] Repository-aware context retrieval
- [ ] Issue tracker integration
- [x] MCP-based context providers
- [ ] Reviewer feedback collection
- [ ] Review quality evaluation

## Technology Stack

- Python
- Git and GitHub REST API
- Ruff and Bandit (planned)
- Pydantic (planned)
- pytest
- GitHub Actions
- Provider-independent LLM integrations

## Project Philosophy

AI should assist human reviewers, not replace them.

ReviewDelta prioritizes review quality, explainability,
developer control, and minimal review noise over the
number of comments generated.

## Contributing

ReviewDelta is in its early stages of development.

Ideas, feature suggestions, bug reports, and constructive
feedback are welcome through GitHub Issues.

Contribution guidelines will be added as the project evolves.

## GitHub Pull Request Reviews

ReviewDelta uses GitHub CLI for authenticated API access.

### Generate a review preview

```bash
gh auth status

git fetch origin main
git fetch origin refs/pull/NUMBER/head

reviewdelta pr \
  --repo OWNER/REPOSITORY \
  --number NUMBER \
  --provider static \
  --output /tmp/reviewdelta-preview.json
```

The output file must not already exist.

### Create a pending review

After inspecting the generated preview:

```bash
reviewdelta pr-draft \
  --preview /tmp/reviewdelta-preview.json \
  --confirm
```

A human must inspect and submit the pending review.

### Automated Reviews

GitHub Actions runs static reviews when pull requests
are opened, reopened or updated.

The workflow uses read-only permissions and the base
revision's reviewer implementation. Reports are uploaded
as JSON artifacts. No review comments are posted
automatically, and no LLM API keys are required.

### Current Limitations

- Python-only analysis.
- GitHub.com integration.
- Automated workflow targets public repositories.
- Live LLM APIs require separate credentials.
- No persistent review state or cross-commit deduplication.
- Evidence validation does not guarantee semantic correctness.

## Incremental Pull Request Reviews

ReviewDelta maintains local SQLite checkpoints to avoid
re-analyzing unchanged Python files across pull request commits.

### Usage

```bash
reviewdelta pr-incremental \
  --repo OWNER/REPOSITORY \
  --number NUMBER \
  --state "$(git rev-parse --git-path reviewdelta.sqlite3)"
```

Fetch the relevant base and head commits before running.

### Review Modes

| Mode | Behaviour |
|---|---|
| baseline | Establish a fresh review checkpoint |
| incremental | Analyze affected Python files |
| unchanged | Reuse the previous checkpoint |

### Finding Lifecycle

- New: A finding not present in the previous active state.
- Recurring: A previously observed finding remains present.
- Carried forward: A finding belongs to an unaffected file.
- No longer observed: A previous finding is absent from the new analysis.

### State Management

ReviewDelta uses transactional SQLite updates and
SHA-256 finding fingerprints.

Base changes, rewritten history and analyzer version
changes trigger a fresh baseline.

Failed or stale reviews do not advance the checkpoint.

### Limitations

- Incremental analysis currently supports static tools only.
- SQLite state is local to the execution environment.
- Finding identity is heuristic rather than semantic.
- Previously observed findings are not necessarily
  previously published GitHub comments.
- Absence of a finding does not guarantee a bug was fixed.

## Context-Aware Code Reviews

ReviewDelta optionally enriches LLM review prompts with
repository documentation and related source files.

Context is retrieved from the committed base revision
rather than mutable working-tree files.

### Supported Context Sources

- Repository README files.
- Directory-level AGENTS.md instructions.
- CONTRIBUTING.md.
- Architecture documentation.
- Explicitly selected related source files.
- MCP text resources.

### Repository Context

```bash
reviewdelta review \
  --base main \
  --head HEAD \
  --provider mock \
  --context
```

Additional source files can be selected using
the --context-file option.

## Model Context Protocol (MCP)

ReviewDelta supports explicit, read-only MCP resource
retrieval through the official MCP Python SDK.

### Installation

```bash
python -m pip install -e ".[dev,static,mcp]"
```

### Local MCP Demonstration

```bash
MCP_COMMAND=$(python -c 'import sys,json; print(json.dumps([sys.executable,"-m","reviewdelta.demo_mcp"]))')

reviewdelta review \
  --base main \
  --head HEAD \
  --provider mock \
  --context \
  --allow-mcp \
  --mcp-command-json "$MCP_COMMAND" \
  --mcp-resource "reviewdelta://guidance"
```

The mock provider exercises the context pipeline without
requiring paid model API access.

### Context Security

- Repository context is explicitly enabled.
- MCP server execution requires explicit authorization.
- MCP resource URIs are explicitly selected.
- Context size and request size are bounded.
- Repository documents and MCP responses are untrusted data.
- Model-controlled tool execution is not supported.
- Only trusted MCP server commands should be configured.
- Remote model providers may receive retrieved context.

### Current Limitations

- MCP resource retrieval only.
- No autonomous MCP tool execution.
- No semantic vector search.
- Jira and Confluence adapters are planned.
- Live LLM reasoning with retrieved context remains unverified.

## Configurable Review Policies

ReviewDelta supports repository-specific static analysis
policies through `.reviewdelta.toml`.

Supported capabilities include:

- Minimum severity thresholds.
- Analyzer enable/disable settings.
- Path-specific rule overrides.
- Strict configuration validation.
- Policy-aware incremental checkpoint invalidation.

Normal PR reviews retrieve the policy from the committed
base revision to prevent proposed changes from weakening
their own review configuration.

## Benchmarks

### Context-Aware Review Noise Reduction

A reproducible benchmark against ReviewDelta's historical
PR #5 produced the following results:

| Metric | Result |
|---|---:|
| Default findings | 43 |
| Context-aware findings | 7 |
| Suppressed findings | 36 |
| Finding volume reduction | 83.72% |

All suppressed findings were Bandit B101 warnings in
test code. Other findings were retained.

These results apply to the evaluated Git snapshot and
do not establish a general improvement in precision
or recall.

See [Benchmark methodology](docs/benchmarks/review-noise.md)
and [Raw benchmark results](docs/benchmarks/review-noise.json).

## License

This project is licensed under the MIT License.
See the LICENSE file for details.
