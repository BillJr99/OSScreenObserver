"""The service key gate and the browser checks that run before it (contract K).

Every route of the inspection server takes the same key as the other GUI
services: ``X-Service-Key``, compared as bytes with ``hmac.compare_digest``.  The
only open route is ``GET /api/healthz``, and without a key it answers just
``{"ok": true, "auth": "required"}``.

The browser checks run first, on every path including the open one, so a cross-site
request is refused even with the right key:

* ``Host`` must be a loopback name or one the config names (DNS rebinding);
* an ``Origin``, when sent, must be this server's own origin or in the CORS list;
* ``Sec-Fetch-Site: cross-site`` is refused.

The bundled inspector page cannot send the header, so the server also accepts a
session cookie this server issued: the start-up path prints a one-time code in the
URL fragment (which a browser does not send to the server), the page spends it on
``POST /api/session/redeem``, and the cookie that comes back is HttpOnly,
SameSite=Strict, in memory only.  The key itself never reaches the page.

``signin_link`` mints the code and ``startup_signin_notice`` prints the link on
stderr (stdout is the MCP channel).  The page is the only thing that spends it.

The key is never put in a response, a log line or a URL.
"""

from __future__ import annotations

import ipaddress
import logging
import secrets
import sys
import time
from typing import Dict, Optional

from flask import Flask, jsonify, request

import service_key

logger = logging.getLogger(__name__)

#: Paths that never need the key: the open health probe and the route that spends
#: a printed sign-in code.  The page itself is served at "/" and needs no key, but
#: every other route does, so a new endpoint cannot quietly skip the gate.
PUBLIC_PATHS = frozenset({"/api/healthz", "/api/session/redeem"})
ROOT_PATHS = frozenset({"/"})

SESSION_COOKIE = service_key.COOKIE_NAME
SESSION_TTL_S = service_key.COOKIE_TTL_S
#: At most this many live sessions; the oldest is dropped first.  A restart
#: prints a new link, so the table cannot be allowed to grow without bound.
MAX_SESSIONS = 20

#: value -> monotonic deadline.  Stored by the redeem route only, in memory.
_sessions: Dict[str, float] = {}
#: one-time code -> deadline.  Printed at start, spent once, five minutes.
_pending_codes: Dict[str, float] = {}
_CODE_TTL_S = 5 * 60


def unauthorized():
    return jsonify({"ok": False, "error": {"code": "Unauthorized"}}), 401


def forbidden(reason: str):
    logger.info("Refusing a request: %s", reason)
    return jsonify({"ok": False, "error": {"code": "Forbidden",
                                           "message": reason}}), 403


def new_session_value() -> str:
    """A fresh session value.  It means nothing until the redeem route stores it."""
    return secrets.token_urlsafe(24)


def session_accepted(value: Optional[str]) -> bool:
    """True when *value* is a cookie this server handed out and it has not expired."""
    if not value:
        return False
    deadline = _sessions.get(value)
    if deadline is None:
        return False
    if time.monotonic() > deadline:
        _sessions.pop(value, None)
        return False
    return True


def store_session(value: str) -> None:
    """Remember *value* as a live session, dropping the oldest past the cap."""
    now = time.monotonic()
    for stale in [v for v, at in _sessions.items() if now > at]:
        _sessions.pop(stale, None)
    while len(_sessions) >= MAX_SESSIONS:
        oldest = min(_sessions, key=lambda v: _sessions[v])
        _sessions.pop(oldest, None)
    _sessions[value] = now + SESSION_TTL_S


def set_session_cookie(response, value: Optional[str] = None):
    """Hand the browser its session cookie (HttpOnly, SameSite=Strict, 12 h).

    The value is stored as a live session, so the cookie is only accepted when
    this server issued that exact value.
    """
    from flask import make_response

    out = make_response(response)
    session = value if value is not None else new_session_value()
    store_session(session)
    out.set_cookie(SESSION_COOKIE, session, httponly=True,
                   samesite="Strict", max_age=SESSION_TTL_S)
    return out


def new_session_code() -> str:
    """Store a one-time code and return it.  Called at start-up and by the test route."""
    _prune_codes()
    code = secrets.token_urlsafe(24)
    _pending_codes[code] = time.monotonic() + _CODE_TTL_S
    return code


def redeem_session_code(code: str) -> bool:
    """Consume a one-time code.  One use, five minutes."""
    _prune_codes()
    deadline = _pending_codes.pop(code, None)
    return deadline is not None and time.monotonic() <= deadline


def _prune_codes() -> None:
    now = time.monotonic()
    for code in [c for c, at in _pending_codes.items() if now - at > _CODE_TTL_S]:
        _pending_codes.pop(code, None)


def signin_link(base_url: str) -> str:
    """The one sign-in link the start-up path prints, with a fresh code.

    The fragment is never sent to the server, so the code cannot leak through a
    log or a Referer.
    """
    return f"{base_url.rstrip('/')}#{new_session_code()}"


def startup_signin_notice(base_url: str) -> None:
    """Print the sign-in link on stderr: stdout is the MCP channel, and the link
    is a secret that belongs in a terminal, never in a log file."""
    link = signin_link(base_url)
    print(f"[screen_observer] Open the inspector: {link}", file=sys.stderr)
    logger.info("[main] inspector sign-in link printed on stderr")


def install(app: Flask, config: dict, server_key: bytes) -> None:
    """Register the gate on *app*.  Called from the app factory, so every route
    added by ``register_routes`` is covered, including one added later."""
    allowed_hosts = [str(h).strip().lower()
                     for h in ((config.get("web_ui") or {}).get("allowed_hosts") or [])]
    cors = [str(o) for o in ((config.get("web_ui") or {}).get("cors_origins") or [])]

    def _host_ok(host: str) -> bool:
        """A loopback name or address, or one the config names.  No Host at all is
        passed to the key: a test client and a healthcheck have no browser Host to
        trust.

        The test is ``ipaddress``, not a string prefix: ``127.evil.example``
        starts with ``127.`` and is not a loopback address.
        """
        if not host:
            return True
        name = host.strip().lower()
        if name.startswith("["):
            name = name[1:].split("]", 1)[0]
        elif name.count(":") == 1:
            name = name.rsplit(":", 1)[0]
        if name == "localhost":
            return True
        try:
            if ipaddress.ip_address(name).is_loopback:
                return True
        except ValueError:
            pass
        return name in allowed_hosts

    def _own_origin() -> str:
        scheme = request.headers.get("x-forwarded-proto") or request.scheme
        return f"{scheme}://{request.host}"

    def _origin_ok(origin: Optional[str]) -> bool:
        if not origin:
            return True
        own = _own_origin()
        if origin == own:
            return True
        return origin in cors

    def _own_page() -> bool:
        """True when the request carries this server's own Origin or Referer.

        A state change with neither header is refused rather than trusted: the
        cookie is HttpOnly and SameSite=Strict, so a browser on another site never
        sends it.
        """
        own = _own_origin().lower()
        for header in ("origin", "referer"):
            value = request.headers.get(header)
            if not value:
                continue
            base = _origin_of(value) if header == "referer" else value
            if own and base.lower() == own:
                return True
        return False

    def _origin_of(referer: str) -> str:
        """``scheme://host[:port]`` from a Referer, whose last segment is a path."""
        parts = referer.split("/", 3)
        return "/".join(parts[:3]) if len(parts) >= 3 else referer

    def _cookie_accepted() -> bool:
        return _own_page() and session_accepted(request.cookies.get(SESSION_COOKIE))

    def gate():
        # The browser checks, for every path including the open ones.
        if not _host_ok(request.headers.get("host", "")):
            return forbidden("host is not a loopback name or an allowed host")
        if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
            return forbidden("cross-site request")
        if not _origin_ok(request.headers.get("origin")):
            return forbidden("origin is not this server's own origin")

        path = request.path
        if path in PUBLIC_PATHS or path in ROOT_PATHS:
            return None

        provided = request.headers.get(service_key.HEADER, "").encode()
        if not provided and _cookie_accepted():
            provided = server_key
        if not service_key.key_matches(provided, server_key):
            return unauthorized()
        return None

    app.before_request(gate)

    # The one route a browser can call before it holds a session: it spends the
    # printed code and gets the cookie.  It is public, so it must do nothing but
    # that, and it must not reveal whether a code was real beyond the cookie it
    # sets: an unknown code and a spent one answer the same.
    @app.route("/api/session/redeem", methods=["POST"])
    def api_session_redeem():
        from flask import make_response

        body = request.get_json(silent=True) or {}
        code = str(body.get("code") or "") if isinstance(body, dict) else ""
        out = make_response(jsonify({"ok": True}))
        if redeem_session_code(code):
            set_session_cookie(out)
        return out

