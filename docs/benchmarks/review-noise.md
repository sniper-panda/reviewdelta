# Context-Aware Review Noise Benchmark

## Objective

Evaluate whether path-specific review policies can reduce
unnecessary static analysis findings while retaining
unrelated analyzer findings.

## Background

During ReviewDelta's self-review of PR #5, Bandit
reported numerous B101 warnings for assertions in
pytest test files.

Assertions are expected in pytest tests, although
they may be unsuitable for production security checks.

## Methodology

The same committed Git snapshot was analyzed using
Ruff and Bandit.

The default and candidate policies were evaluated
against the same raw analyzer findings.

Only Bandit B101 findings in matching test paths
were suppressed by the candidate policy.

## Environment

- Execution environment: GitHub Codespaces
- Ruff: 0.17.6
- Bandit: 1.9.4
- Python files reviewed: 4
- Files skipped: 0

## Results

| Metric | Result |
|---|---:|
| Default policy findings | 43 |
| Context-aware policy findings | 7 |
| Suppressed findings | 36 |
| Finding volume reduction | 83.72% |
| Static analysis duration | 1.251 seconds |
| Automated tests passed | 66 |

All 36 suppressed findings were Bandit B101
warnings removed through path-specific overrides.

The remaining seven findings were retained.

## Candidate Policy

```toml
[review]
minimum_severity = "low"

[analyzers.ruff]
enabled = true

[analyzers.bandit]
enabled = true

[[policy.overrides]]
paths = ["tests/**/*.py"]
ignore = ["bandit:B101"]
```

## Reproduction

```bash
reviewdelta benchmark \
  --base a459c8283b8baa8b4172280137ce6ccb682e2509 \
  --head c757ab9e311eff1ad16f7fc43c25fafd9068d27a \
  --policy-file .reviewdelta.toml
```

Policy fingerprint:

```text
02d783cdfe8229d43752c2482307a16513176c81adc2438a5293b6987fb1dcb8
```

## Interpretation

The benchmark demonstrates targeted finding volume
reduction on a specific historical pull request.

It does not establish a general improvement in
precision, recall, execution latency or developer
productivity.

Additional repositories, labeled datasets and
human evaluation are required to establish
generalizable review quality improvements.
