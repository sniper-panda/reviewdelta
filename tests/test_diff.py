import subprocess

from reviewdelta.diff import changed_lines, collect_changes


def test_replacement_and_insertion():
    patch = b"@@ -3 +3,2 @@\n-old\n+new\n+extra\n"
    assert changed_lines(patch) == [3, 4]


def test_deletion_only():
    assert changed_lines(
        b"@@ -2,2 +1,0 @@\n-a\n-b\n"
    ) == []


def test_multiple_hunks():
    patch = (
        b"@@ -1 +1 @@\n-a\n+b\n"
        b"@@ -9,0 +10,2 @@\n+x\n+y\n"
    )
    assert changed_lines(patch) == [1, 10, 11]


def test_real_git_repository(tmp_path):

    def run(*args):
        return subprocess.check_output(
            ["git", *args], cwd=tmp_path
        )

    run("init", "-b", "main")
    run("config", "user.name", "Test")
    run("config", "user.email", "test@example.invalid")

    file = tmp_path / "sample file.py"
    file.write_text("timeout = 30\n")

    run("add", ".")
    run("commit", "-m", "Initial")
    run("switch", "-c", "feature")

    file.write_text("timeout = 0\nretries = 5\n")
    (tmp_path / "image.bin").write_bytes(b"\x00\x01\x02")

    run("add", ".")
    run("commit", "-m", "Change")

    changes = {
        c.path: c
        for c in collect_changes(tmp_path, "main", "HEAD")
    }

    assert changes["sample file.py"].changed_lines == [1, 2]
    assert changes["sample file.py"].additions == 2
    assert changes["sample file.py"].deletions == 1
    assert changes["image.bin"].additions is None
    assert changes["image.bin"].changed_lines == []
