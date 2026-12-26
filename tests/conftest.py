"""Shared test fixtures."""
from __future__ import annotations

import pytest

from main import _DEFAULT_CONFIG
from observer import ScreenObserver
from ascii_renderer import ASCIIRenderer
from description import DescriptionGenerator
from session import reset_session_for_tests


@pytest.fixture()
def config(monkeypatch):
    # The inspection server takes the GUI service key on every route but
    # /api/healthz, so the tests supply one made-up key, never a real file.
    monkeypatch.setenv("GUI_SERVICE_KEY", "test-key-not-a-real-one")
    cfg = dict(_DEFAULT_CONFIG)
    cfg["mock"] = True
    return cfg


@pytest.fixture()
def auth_headers():
    return {"X-Service-Key": "test-key-not-a-real-one"}


@pytest.fixture()
def fresh_session():
    yield reset_session_for_tests()
    reset_session_for_tests()


@pytest.fixture()
def observer(config, fresh_session):
    return ScreenObserver(config)


@pytest.fixture()
def renderer(config):
    return ASCIIRenderer(config)


@pytest.fixture()
def describer(config):
    return DescriptionGenerator(config)


@pytest.fixture()
def app(config, observer, renderer, describer):
    from web_inspector import create_web_app
    return create_web_app(observer, renderer, describer, config)


@pytest.fixture()
def client(app, auth_headers):
    client = app.test_client()
    base_get, base_post, base_open = client.get, client.post, client.open

    def get(path, *args, **kwargs):
        kwargs.setdefault("headers", {}).update(auth_headers)
        return base_get(path, *args, **kwargs)

    def post(path, *args, **kwargs):
        kwargs.setdefault("headers", {}).update(auth_headers)
        return base_post(path, *args, **kwargs)

    def open(path, *args, **kwargs):
        kwargs.setdefault("headers", {}).update(auth_headers)
        return base_open(path, *args, **kwargs)

    client.get, client.post, client.open = get, post, open
    return client
