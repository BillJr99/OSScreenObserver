"""Service key generation: the file, its permissions, and the refusal to write when git would track it.

The key is a secret, so these tests use made-up keys in a temporary directory and never read a real one.
"""
from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "generate_service_key.py"


@pytest.fixture
def repo(tmp_path):
    """A throwaway repository holding this script, with nothing ignored and no key yet."""
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "generate_service_key.py").write_text(SCRIPT.read_text(), encoding="utf-8")
    (tmp_path / ".gitignore").write_text("# nothing ignored\n", encoding="utf-8")
    for argv in (["add", "-A"], ["commit", "-q", "-m", "start"]):
        subprocess.run(["git", "-C", str(tmp_path), "-c", "user.email=t@t", "-c", "user.name=t", *argv],
                       check=True)
    return tmp_path


def run(repo, *args):
    return subprocess.run([os.sys.executable, str(repo / "scripts" / "generate_service_key.py"), *args],
                          capture_output=True, text=True, cwd=repo)


def key_file(repo) -> Path:
    return repo / "local-keys" / "service.key"


def test_the_script_is_standard_library_only():
    text = SCRIPT.read_text(encoding="utf-8")
    imported = [line.split()[1] for line in text.splitlines()
                if line.startswith("import ") or (line.startswith("from ") and " import " in line)]
    assert set(imported) <= {"argparse", "os", "secrets", "stat", "subprocess", "sys", "pathlib", "__future__", "annotations"}
    assert "requests" not in imported


def ignore_local_keys(repo):
    """Put the contract's rule in .gitignore and commit it, as a repository using the script would."""
    (repo / ".gitignore").write_text("/local-keys/\n", encoding="utf-8")
    for argv in (["add", "-A"], ["commit", "-q", "-m", "ignore keys"]):
        subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *argv], check=True)


def test_it_makes_a_43_character_one_line_key_with_owner_permissions(repo):
    ignore_local_keys(repo)
    result = run(repo)
    assert result.returncode == 0, result.stderr
    raw = key_file(repo).read_bytes()
    assert len(raw.splitlines()) == 1
    key = raw.decode("ascii").strip("\n")
    assert len(key) >= 43
    assert "\r" not in key
    mode = stat.S_IMODE(key_file(repo).stat().st_mode)
    assert mode & 0o077 == 0, f"group or others can read the key: {mode:04o}"


def test_the_output_never_contains_the_key(repo):
    ignore_local_keys(repo)
    run(repo)
    result = run(repo, "--check")
    assert result.returncode == 0
    raw = key_file(repo).read_bytes().decode("ascii").strip()
    assert raw not in result.stdout
    assert raw not in result.stderr


def test_gitignore_gains_local_keys_and_git_agrees(repo):
    ignore_local_keys(repo)
    run(repo)
    assert "/local-keys/" in (repo / ".gitignore").read_text(encoding="utf-8")
    assert subprocess.run(["git", "-C", str(repo), "check-ignore", "local-keys/service.key"],
                          capture_output=True).returncode == 0


def test_an_existing_key_stays_unless_rotated(repo):
    ignore_local_keys(repo)
    first = run(repo)
    before = key_file(repo).read_bytes()
    assert "present" in first.stdout
    again = run(repo)
    assert key_file(repo).read_bytes() == before
    assert "present" in again.stdout
    rotated = run(repo, "--rotate")
    assert key_file(repo).read_bytes() != before
    assert "present" in rotated.stdout


def test_copy_from_takes_over_another_repositorys_key(repo, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    theirs = b"0123456789012345678901234567890123456789012\n"
    (other / "their.key").write_bytes(theirs)
    result = run(repo, "--copy-from", str(other / "their.key"))
    assert result.returncode == 0, result.stderr
    assert key_file(repo).read_bytes() == theirs
    assert theirs.decode().strip() not in result.stdout


def test_copy_from_rejects_a_file_that_is_not_one_key(repo, tmp_path):
    other = tmp_path / "bad"
    other.mkdir()
    (other / "two.txt").write_bytes(b"short\nlines\nhere\n")
    result = run(repo, "--copy-from", str(other / "two.txt"))
    assert result.returncode != 0
    assert not key_file(repo).exists()


def test_it_refuses_to_write_when_git_would_track_the_file(repo):
    # the fixture committed an ignoring .gitignore; replace it with one that does not ignore, as a repo would be
    (repo / ".gitignore").write_text("# nothing ignored\n", encoding="utf-8")
    result = run(repo)
    assert result.returncode != 0
    assert "does not name" in result.stderr or "git does not ignore" in result.stderr
    assert not key_file(repo).exists()


def test_check_reports_missing_without_creating_anything(repo):
    result = run(repo, "--check")
    assert result.returncode == 0
    assert "missing" in result.stdout
    assert not key_file(repo).exists()


def test_a_whitespace_only_env_key_is_ignored(monkeypatch, repo):
    """GUI_SERVICE_KEY='   ' is an unset variable someone padded, not a key.

    The key file is written directly rather than through the generator: this test is about how load_key
    reads the environment, and the script resolves its own root.
    """
    key_file(repo).parent.mkdir(parents=True, exist_ok=True)
    key_file(repo).write_bytes(b"ab" * 21 + b"c" + b"\n")
    monkeypatch.setenv("GUI_SERVICE_KEY", "   ")
    monkeypatch.delenv("GUI_SERVICE_KEY_FILE", raising=False)
    import service_key
    assert service_key.load_key(repo) == key_file(repo).read_bytes().strip()


def test_key_matches_refuses_an_all_whitespace_pair():
    """A blank value must not match a blank key: trim before testing emptiness."""
    import service_key
    assert service_key.key_matches(b" ", b" ") is False
    assert service_key.key_matches(b"\n", b"\t") is False
    assert service_key.key_matches(None, b" ") is False


def test_the_two_copies_of_the_script_are_identical():
    """OSScreenObserver is the original; AG and BWU copy this exact file."""
    here = SCRIPT.resolve()
    for sibling in ("../AutoGUI/scripts/generate_service_key.py",
                    "../BetterWebUI/scripts/generate_service_key.py"):
        other = (here.parent.parent.parent / sibling).resolve()
        if other.exists():
            assert other.read_bytes() == here.read_bytes(), f"{other} differs"
