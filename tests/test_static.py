import subprocess

from reviewdelta.models import ReviewFinding
from reviewdelta import static


def test_finding_overlap():
    finding = ReviewFinding("ruff", "F821", "medium", "a.py", 3, 5, "Undefined")
    assert finding.overlaps({5, 10})
    assert not finding.overlaps({1, 6})


def test_normalize_ruff(monkeypatch, tmp_path):
    monkeypatch.setattr(static, "run_json", lambda *args: [{
        "code": "F821", "message": "Undefined name",
        "location": {"row": 3, "column": 1},
        "end_location": {"row": 4, "column": 1},
    }])
    finding, = static.ruff_findings(tmp_path / "a.py", "src/a.py")
    assert (finding.path, finding.line_start, finding.line_end) == ("src/a.py", 3, 3)
    assert finding.severity == "medium"


def test_normalize_bandit(monkeypatch, tmp_path):
    monkeypatch.setattr(static, "run_json", lambda *args: {"errors": [], "results": [{
        "test_id": "B105", "issue_severity": "LOW", "issue_confidence": "MEDIUM",
        "issue_text": "example-password", "line_number": 3, "line_range": [3, 4],
    }]})
    finding, = static.bandit_findings(tmp_path / "a.py", "src/a.py")
    assert finding.line_end == 4
    assert finding.confidence == "medium"
    assert "example-password" not in finding.message


def make_repo(tmp_path):
    def run(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path)
    run("init", "-b", "main")
    run("config", "user.name", "Test")
    run("config", "user.email", "test@example.invalid")
    file = tmp_path / "example.py"
    file.write_text("import os\n\nvalue = 1\n")
    run("add", ".")
    run("commit", "-m", "Base")
    run("switch", "-c", "feature")
    file.write_text('import os\n\nvalue = eval("1 + 1")\nprint(missing_name)\n')
    run("add", ".")
    run("commit", "-m", "Change")
    # This must not be analyzed: it is not part of HEAD.
    file.write_text("value = 42\n")
    return tmp_path


def test_snapshot_and_filter(monkeypatch, tmp_path):
    repo = make_repo(tmp_path)
    def fake(file, path):
        assert 'eval("1 + 1")' in file.read_text()
        return [ReviewFinding("ruff", "F401", "low", path, 1, 1, "Unused"),
                ReviewFinding("ruff", "F821", "medium", path, 4, 4, "Undefined")]
    monkeypatch.setattr(static, "ruff_findings", fake)
    monkeypatch.setattr(static, "bandit_findings", lambda *args: [])
    report = static.review_static(repo, "main", "HEAD")
    assert not report.errors
    assert report.reviewed_files == ["example.py"]
    assert [f.rule_id for f in report.findings] == ["F821"]


def test_analyzer_failure(monkeypatch, tmp_path):
    repo = make_repo(tmp_path)
    def fail(*args):
        raise static.AnalyzerError("tool unavailable")
    monkeypatch.setattr(static, "ruff_findings", fail)
    monkeypatch.setattr(static, "bandit_findings", lambda *args: [])
    report = static.review_static(repo, "main", "HEAD")
    assert report.errors and not report.reviewed_files


def test_real_analyzers(tmp_path):
    report = static.review_static(make_repo(tmp_path), "main", "HEAD")
    assert not report.errors
    rules = {(f.source, f.rule_id) for f in report.findings}
    assert ("ruff", "F821") in rules
    assert ("bandit", "B307") in rules
    assert ("ruff", "F401") not in rules
