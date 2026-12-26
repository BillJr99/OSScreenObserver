"""The service key gate (contract K) and the generator's two refusal rules.

H1: every route of the Flask app needs the key, or a session cookie, or a
one-time code.  A route registered later must fail this file, so the gate is
not something a new endpoint can quietly skip.

H2: this repository's own .gitignore names /local-keys/, and the generator
agrees on the real root, not only on a temp one.

M3: the generator refuses when git says a key is NOT ignored, and writes
through a fresh 0600 temporary file so an old 0644 file or a symlink never
holds the new key.
"""
from __future__ import annotations

import importlib.util
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

GENERATOR = ROOT / "scripts" / "generate_service_key.py"


def _load_generator():
    spec = importlib.util.spec_from_file_location("generate_service_key", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# H1: the gate
# ---------------------------------------------------------------------------

TEST_KEY = "test-key-not-a-real-one"


@pytest.fixture()
def app_and_key(tmp_path, monkeypatch):
    """A real app with a key in the environment, so no key file is read or made."""
    monkeypatch.setenv("GUI_SERVICE_KEY", TEST_KEY)
    from web_inspector import create_web_app
    from observer import ScreenObserver
    from ascii_renderer import ASCIIRenderer
    from description import DescriptionGenerator
    from main import _DEFAULT_CONFIG

    config = dict(_DEFAULT_CONFIG)
    observer = ScreenObserver(config)
    app = create_web_app(observer, ASCIIRenderer(config),
                         DescriptionGenerator(config), config)
    return app, TEST_KEY


def _routes(app):
    """Every (rule, method) the app serves, as the gate must see them."""
    out = []
    for rule in app.url_map.iter_rules():
        for method in rule.methods:
            if method in ("HEAD", "OPTIONS"):
                continue
            out.append((rule.rule, method))
    return sorted(set(out))





def test_every_route_needs_the_key(app_and_key):
    app, key = app_and_key
    client = app.test_client()
    walked = []
    for rule, method in _routes(app):
        # The public ones: the inspector page (the browser has no key) and the
        # one route that spends a printed sign-in code.
        if rule in ("/", "/index.html") or rule.startswith("/static/"):
            continue
        if rule == "/api/healthz":
            continue
        if rule == "/api/session/redeem":
            continue
        response = client.open(rule, method=method)
        walked.append((rule, method, response.status_code))
        assert response.status_code == 401, (rule, method, response.status_code)
        assert response.get_json()["error"]["code"] == "Unauthorized"
    assert len(walked) > 30, walked


def test_a_wrong_key_is_refused_and_runs_nothing(app_and_key):
    app, key = app_and_key
    client = app.test_client()
    response = client.get("/api/windows", headers={"X-Service-Key": "wrong"})
    assert response.status_code == 401
    # The handler must not have run: no window count in the answer.
    assert "count" not in response.get_json()


def test_the_right_key_reaches_the_handler(app_and_key):
    app, key = app_and_key
    client = app.test_client()
    response = client.get("/api/windows", headers={"X-Service-Key": key})
    assert response.status_code == 200
    assert response.get_json()["ok"] is True


def test_healthz_is_open_and_says_so(app_and_key):
    app, _ = app_and_key
    client = app.test_client()
    bare = client.get("/api/healthz")
    assert bare.status_code == 200
    assert bare.get_json() == {"ok": True, "auth": "required"}
    # A wrong key does not buy the detail either: it gets the same bare answer.
    wrong = client.get("/api/healthz", headers={"X-Service-Key": "wrong"})
    assert wrong.status_code == 200
    assert wrong.get_json() == {"ok": True, "auth": "required"}
    # The right key gets the detail.
    full = client.get("/api/healthz", headers={"X-Service-Key": "test-key-not-a-real-one"})
    assert full.status_code == 200
    assert full.get_json()["ok"] is True
    assert "uptime_s" in full.get_json()


def test_a_new_route_cannot_skip_the_gate(app_and_key):
    """Register a route after the app exists; the gate still catches it."""
    app, key = app_and_key

    @app.route("/api/late_route")
    def late():
        return {"ok": True, "reached": True}

    client = app.test_client()
    assert client.get("/api/late_route").status_code == 401
    assert client.get("/api/late_route",
                      headers={"X-Service-Key": key}).status_code == 200


# ---------------------------------------------------------------------------
# H2: this repository ignores its key
# ---------------------------------------------------------------------------

def test_this_repository_ignores_its_key():
    gen = _load_generator()
    root = gen.repo_root()
    assert (root / ".gitignore").exists(), root
    assert gen.gitignore_has_local_keys(root), "this repo's .gitignore must name /local-keys/"
    assert gen.is_ignored(gen.key_path(root), root) is True, (
        "the real repository root must be one the generator would write to")


# ---------------------------------------------------------------------------
# M3: the generator's refusal and its write
# ---------------------------------------------------------------------------

def test_generator_refuses_when_git_says_not_ignored(tmp_path):
    """git check-ignore rc 1 means tracked: refuse, do not fall back to a text search."""
    gen = _load_generator()
    root = tmp_path / "repo"
    _git_repo(root)
    (root / ".gitignore").write_text("/local-keys/\n")
    key_path = gen.key_path(root)
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_text("tracked-key-material-long-enough\n")
    # The key file is already tracked, so it is not ignored no matter what the
    # .gitignore text says.
    subprocess.run(["git", "add", "-f", str(key_path)], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "key"], cwd=root, check=True)


    assert gen.gitignore_has_local_keys(root) is True         # the text names the rule
    assert gen.is_ignored(key_path, root) is False            # git says: tracked
    with pytest.raises(SystemExit):
        gen.main(["--root", str(root)])
    assert key_path.read_text() == "tracked-key-material-long-enough\n"


def _git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)





def test_generator_writes_through_a_temp_file_so_mode_is_0600(tmp_path):
    gen = _load_generator()
    root = tmp_path / "repo"
    _git_repo(root)
    (root / ".gitignore").write_text("/local-keys/\n")
    subprocess.run(["git", "add", ".gitignore"], cwd=root, check=True)

    # A pre-existing 0644 key must not survive as a 0644 file.
    path = gen.key_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("old-key-material-long-enough-to-be-a-key\n")
    path.chmod(0o644)

    # --rotate is the path that replaces an existing key; the plain form leaves
    # an existing one alone by design.
    gen.main(["--root", str(root), "--rotate"])
    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode == 0o600, oct(mode)
    assert not path.is_symlink()
    assert path.read_text() != "old-key-material-long-enough-to-be-a-key\n"


def test_generator_refuses_to_follow_a_symlink(tmp_path):
    gen = _load_generator()
    root = tmp_path / "repo"
    _git_repo(root)
    (root / ".gitignore").write_text("/local-keys/\n")
    subprocess.run(["git", "add", ".gitignore"], cwd=root, check=True)

    path = gen.key_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside.key"
    outside.write_text("x" * 43 + "\n")
    path.symlink_to(outside)

    with pytest.raises(SystemExit):
        gen.main(["--root", str(root), "--rotate"])
    assert outside.read_text().startswith("x" * 43), "the key was written through the symlink"
