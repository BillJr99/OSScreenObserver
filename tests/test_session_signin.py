"""The inspector page's sign-in chain, end to end (contract K, review H1).

The chain: the start-up path prints a URL whose fragment carries a one-time
code; the page reads that fragment, posts it to ``/api/session/redeem``, and
the cookie that comes back opens the rest of the site.  These tests walk the
whole chain and each way it can fail.

The browser half (fragment read, POST, ``history.replaceState``) is asserted
against the served HTML: it is the half a test client cannot exercise.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from web_inspector import auth  # noqa: E402
from web_inspector.assets import _HTML  # noqa: E402

TEST_KEY = "test-key-not-a-real-one"
OWN = {"Host": "localhost", "Origin": "http://localhost"}
COOKIE = auth.SESSION_COOKIE


@pytest.fixture()
def app(monkeypatch):
    """The app under test: the auth gate alone, so a session cookie is the only
    way in.  A tiny protected route stands in for the real API."""
    from flask import Flask

    monkeypatch.delenv("GUI_SERVICE_KEY", raising=False)
    app = Flask("session-signin-test")
    auth.install(app, {}, TEST_KEY.encode())

    @app.route("/api/protected")
    def protected():
        return {"ok": True, "reached": True}

    return app


def _issued(client):
    """The session value the server handed this client, or None."""
    raw = client.get_cookie(COOKIE)
    return raw.value if raw is not None else None


# ---------------------------------------------------------------------------
# The chain, end to end
# ---------------------------------------------------------------------------

def test_a_printed_link_opens_the_page_and_the_api(app):
    client = app.test_client()
    link = auth.signin_link("http://localhost:5001/")
    assert link is not None
    code = link.split("#", 1)[1]
    assert code

    redeem = client.post("/api/session/redeem", json={"code": code}, headers=OWN)
    assert redeem.status_code == 200
    assert _issued(client), "redeem handed back no session cookie"
    assert client.get("/api/protected", headers=OWN).status_code == 200


def test_the_page_script_spends_the_fragment_it_was_given():
    """The browser half: read location.hash, POST it, clear it, then load."""
    script = re.search(r"<script>(.*)</script>", _HTML, re.S)
    assert script, "the inspector page has no script block"
    body = script.group(1)
    assert "location.hash" in body, "the page never reads the code from the URL"
    assert "/api/session/redeem" in body, "the page never spends the code"
    assert "replaceState" in body, "the page leaves the code in the address bar"


def test_a_reload_without_the_fragment_still_uses_the_cookie():
    """A reload or a second tab has no fragment; the 12 h cookie must be the
    session, or every reload would send the user back to a restart."""
    sign_in = _js_functions(_script())["signIn"]
    assert "hasSession" in sign_in, "the page never asks the API whether the cookie is good"
    assert "fetch('/api/windows')" in _js_functions(_script())["hasSession"], \
        "the session probe is not a keyed GET"
    # A reload with no fragment reaches the windows load only through the probe.
    gated = re.search(r"if\s*\(!session\)\s*\{\s*showNoSession\(\);\s*return;\s*\}", sign_in)
    assert gated, "a no-fragment reload does not gate on the session probe"


def _script() -> str:
    return re.search(r"<script>(.*)</script>", _HTML, re.S).group(1)


def _js_functions(body: str) -> dict[str, str]:
    """Every top-level JS function in the page, by name.

    A crude brace counter rather than a parser: the page's script is plain ES2017
    with no nested braces inside strings or regexes in the functions tested here.
    """
    out = {}
    for match in re.finditer(r"(?:async\s+)?function\s+(\w+)\s*\(", body):
        name = match.group(1)
        depth = 0
        start = body.index("{", match.end() - 1)
        at = start
        while at < len(body):
            if body[at] == "{":
                depth += 1
            elif body[at] == "}":
                depth -= 1
                if depth == 0:
                    break
            at += 1
        out[name] = body[start:at + 1]
    return out


def test_has_session_tells_a_401_from_a_failed_request():
    """Three answers, not two.  A live cookie is true, a 401 is false (a spent
    code leaves no cookie), and a request that never arrived returns null.  The
    third must be distinct, or the page says NO SESSION when nothing answered."""
    probe = _js_functions(_script())["hasSession"]
    assert "fetch('/api/windows')" in probe, "the probe is not the keyed GET"
    assert "r.status === 401" in probe, "the 401 case is not named"
    assert "return null" in probe, "a failed request is not told apart from a 401"


def test_sign_in_stops_after_no_session_in_both_branches():
    """A missing or spent code lands on NO SESSION and loads no windows.  Before
    this fix the fragment branch called showNoSession() and still ran
    loadWindows(), whose own 401 painted ERROR over it: a spent link showed
    ERROR instead of NO SESSION."""
    functions = _js_functions(_script())
    sign_in = functions["signIn"]

    def stops(report: str) -> bool:
        # The report call and its return sit together, so reporting cannot fall
        # through to the load below.
        return re.search(re.escape(report) + r"[^;]*;\s*return;", sign_in) is not None

    assert stops("showNoSession()"), "the NO SESSION branch keeps loading"
    assert stops("showError("), "the unreachable-server branch keeps loading"

    assert "loadWindows(true);" in sign_in, "a signed-in page never loads windows"
    # Every decision that is not a live session returns before the load.
    for marker in ("showNoSession()", "showError("):
        assert sign_in.index(marker) < sign_in.rindex("loadWindows(true);")
    # The only path past the branches reaches the load, and it is a real call.
    assert sign_in.count("await hasSession()") >= 2, "each branch must ask the API"


# ---------------------------------------------------------------------------
# The code
# ---------------------------------------------------------------------------

def test_a_code_is_one_use_only(app):
    client = app.test_client()
    code = auth.new_session_code()
    assert client.post("/api/session/redeem", json={"code": code},
                       headers=OWN).status_code == 200
    issued = _issued(client)

    # The same code again: no second session.
    client.set_cookie(COOKIE, "")
    second = client.post("/api/session/redeem", json={"code": code}, headers=OWN)
    assert second.status_code == 200
    assert _issued(client) in (None, ""), "a spent code minted a second session"
    assert issued not in (None, "")


def test_an_unknown_code_gets_no_cookie(app):
    client = app.test_client()
    client.set_cookie(COOKIE, "")
    out = client.post("/api/session/redeem", json={"code": "not-a-code"},
                      headers=OWN)
    assert out.status_code == 200
    assert _issued(client) in (None, "")


def test_a_code_expires(app, monkeypatch):
    """Five minutes, then the code is gone."""
    client = app.test_client()
    code = auth.new_session_code()
    auth._pending_codes[code] = 0.0
    client.set_cookie(COOKIE, "")
    client.post("/api/session/redeem", json={"code": code}, headers=OWN)
    assert _issued(client) in (None, ""), "an expired code minted a session"


# ---------------------------------------------------------------------------
# The cookie
# ---------------------------------------------------------------------------

def test_a_made_up_cookie_is_refused(app):
    client = app.test_client()
    client.set_cookie(COOKIE, "made-up-session-value")
    assert client.get("/api/protected", headers=OWN).status_code == 401


def test_an_expired_cookie_is_refused(app):
    client = app.test_client()
    code = auth.new_session_code()
    client.post("/api/session/redeem", json={"code": code}, headers=OWN)
    issued = _issued(client)
    # Move past the 12 hour lifetime without waiting for it.
    auth._sessions[issued] = 0.0
    assert client.get("/api/protected", headers=OWN).status_code == 401


def test_sessions_are_capped_at_twenty(app):
    """A code printed by every restart must not grow the table without bound."""
    for _ in range(25):
        code = auth.new_session_code()
        client = app.test_client()
        client.post("/api/session/redeem", json={"code": code}, headers=OWN)
    assert len(auth._sessions) <= auth.MAX_SESSIONS, len(auth._sessions)


# ---------------------------------------------------------------------------
# The cookie only counts for this server's own page
# ---------------------------------------------------------------------------

def test_the_cookie_alone_is_not_enough_from_another_origin(app):
    client = app.test_client()
    code = auth.new_session_code()
    client.post("/api/session/redeem", json={"code": code}, headers=OWN)
    # A caller with the cookie but no own Origin or Referer: refused.
    assert client.get("/api/protected", headers={"Host": "localhost"}).status_code == 401


def test_the_cookie_is_bound_to_the_own_referer(app):
    client = app.test_client()
    code = auth.new_session_code()
    client.post("/api/session/redeem", json={"code": code}, headers=OWN)
    r = client.get("/api/protected",
                   headers={"Host": "localhost",
                            "Referer": "http://localhost/index.html"})
    assert r.status_code == 200


# ---------------------------------------------------------------------------
# The link the operator reads
# ---------------------------------------------------------------------------

def test_the_startup_notice_goes_to_stderr_not_stdout(capsys):
    """stdout is the MCP channel; the link must never go into a log file either."""
    auth.startup_signin_notice("http://127.0.0.1:5099/")
    captured = capsys.readouterr()
    assert captured.out == "", captured.out
    assert "http://127.0.0.1:5099#" in captured.err


def test_no_route_mints_a_code(app):
    """Only the start-up path and the explicit test hook make a code."""
    before = set(auth._pending_codes)
    client = app.test_client()
    client.get("/", headers=OWN)
    client.get("/api/healthz")
    client.post("/api/session/redeem", json={"code": ""}, headers=OWN)
    assert set(auth._pending_codes) == before
