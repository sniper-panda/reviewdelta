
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


Early development.

### Implemented

- Git merge-base-aware diff extraction.
- Changed file identification.
- Addition and deletion counts.
- New-side changed line detection.
- Binary file handling.
- JSON-based command-line output.
- Automated unit and Git integration tests.

AI-powered reviews and GitHub review publishing
are not implemented yet.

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
- [ ] Structured review findings
- [ ] Python static analysis integration
- [ ] Pluggable LLM provider interface
- [ ] Command-line interface
- [ ] Unit tests

### Phase 2 - GitHub Integration

- [ ] Pull request ingestion
- [ ] GitHub Actions integration
- [ ] Inline review comments
- [ ] Draft pull request reviews

### Phase 3 - Incremental Review

- [ ] Commit-level change tracking
- [ ] Finding fingerprints
- [ ] Duplicate comment detection
- [ ] Stale finding identification

### Phase 4 - Context and Intelligence

- [ ] Repository-aware context retrieval
- [ ] Issue tracker integration
- [ ] MCP-based context providers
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

## License

This project is licensed under the MIT License.
See the LICENSE file for details.
