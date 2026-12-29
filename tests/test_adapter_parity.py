"""
test_adapter_parity.py — every registered tool against every adapter, and the action paths.

Three contracts, all table-driven so a new tool or adapter cannot drift:

* every adapter declares, in ``get_capabilities()["actions"]``, each action the
  registry needs, with the truth about whether it can perform it;
* an adapter that cannot perform a declared action answers
  ``PlatformUnsupported``, never ``Internal``;
* ``click_at`` and ``scroll`` take the same arguments on every adapter and
  answer the same shape.

The tests use a recording ``pyautogui`` stand-in, so nothing is really typed,
clicked or scrolled.  ``windows`` needs ``win32gui`` and is only run when the
flag below is given; its declarations are still read from source.
"""

from __future__ import annotations

import ast
import builtins
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tools as _tools
from errors import Code

# module → adapter class name.  ``mock`` is the adapter itself.
_ADAPTERS = {
    "linux":   ("observer.adapters.linux",   "LinuxAdapter"),
    "macos":   ("observer.adapters.macos",   "MacOSAdapter"),
    "windows": ("observer.adapters.windows", "WindowsAdapter"),
    "wsl":     ("observer.adapters.wsl",     "WSLAdapter"),
    "mock":    ("observer.adapters.mock",    "MockAdapter"),
}

# The action each registry tool maps to.  A tool with no entry is read-only or
# does its own input (hover_at, drag, the element verbs that call click_at).
_TOOL_ACTION = {
    # The element verbs resolve an element and then call a coordinate action or
    # type, so the adapter's name for them is the one they end in.
    "click_element": "click_at", "focus_element": "click_at",
    "set_value": "type", "invoke_element": "click_at",
    "select_option": "click_at",
    "click_at": "click_at", "type_text": "type", "press_key": "key",
    "scroll": "scroll", "bring_to_foreground": "click_at",
    "click_element_and_observe": "click_at",
    "type_and_observe": "type",
    "press_key_and_observe": "key",
}

# The action names every adapter must declare, whether or not it can do them.
_REQUIRED_ACTIONS = set(_TOOL_ACTION.values())


# ---------------------------------------------------------------------------
# Reading the declarations
# ---------------------------------------------------------------------------

def _module(adapter_name):
    name, _ = _ADAPTERS[adapter_name]
    return __import__(name, fromlist=["*"])


def _class(adapter_name):
    _, cls = _ADAPTERS[adapter_name]
    return getattr(_module(adapter_name), cls)


def _new(adapter_name):
    """An adapter instance.  MockAdapter takes no config."""
    cls = _class(adapter_name)
    return cls() if adapter_name == "mock" else cls({})


def _runtime_adapters():
    """Adapters whose real code can run here and is driven through pyautogui.

    ``mock`` is excluded: it records the call instead of moving the pointer, and
    must never import pyautogui (it needs a DISPLAY and would write to stdout,
    which the MCP channel shares).
    """
    return [a for a in _ADAPTERS
            if a != "mock" and (a != "windows" or _WINDOWS_OK)]


def _caps(adapter_name):
    """Capabilities from source, so no platform SDK is imported.

    Every adapter declares its actions in an ``ACTIONS`` class dict; reading it
    statically keeps this test runnable on a host that cannot import the
    adapter's own platform module.
    """
    module_name, _ = _ADAPTERS[adapter_name]
    tree = ast.parse((ROOT / (module_name.replace(".", "/") + ".py")).read_text())
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        for stmt in node.body:
            if not (isinstance(stmt, ast.Assign)
                    and any(getattr(t, "id", None) == "ACTIONS" for t in stmt.targets)):
                continue
            return {"actions": {
                k.value: getattr(v, "value", None)
                for k, v in zip(stmt.value.keys, stmt.value.values)}}
    raise AssertionError(f"{adapter_name} declares no ACTIONS")


def _windows_supported():
    try:
        import win32gui  # noqa: F401
        import pywinauto  # noqa: F401
    except Exception:
        return False
    return True


_WINDOWS_OK = _windows_supported()


# ---------------------------------------------------------------------------
# The declarations
# ---------------------------------------------------------------------------

def test_every_registry_tool_has_a_capable_adapter():
    for tool, action in sorted(_TOOL_ACTION.items()):
        able = [a for a in _ADAPTERS if _caps(a)["actions"].get(action) is True]
        assert able, f"{tool} (action {action}) is in the registry but no adapter can do it"


def test_each_adapter_declares_every_action_the_registry_needs():
    for adapter_name in sorted(_ADAPTERS):
        actions = _caps(adapter_name)["actions"]
        missing = _REQUIRED_ACTIONS - set(actions)
        assert missing == set(), f"{adapter_name} does not declare {sorted(missing)}"


def test_capabilities_actions_are_booleans_and_the_coordinate_actions_are_true():
    for adapter_name in sorted(_ADAPTERS):
        actions = _caps(adapter_name)["actions"]
        assert all(isinstance(v, bool) for v in actions.values()), adapter_name
        assert actions["click_at"] is True, adapter_name
        assert actions["scroll"] is True, adapter_name


def test_get_capabilities_lists_the_actions_and_their_truth():
    caps = _new("linux").get_capabilities()
    actions = caps["actions"]
    assert actions, "get_capabilities must list the actions"
    assert all(isinstance(v, bool) for v in actions.values())
    assert actions["click_at"] is True
    assert actions["scroll"] is True


def test_observer_capabilities_carries_the_adapter_actions(client):
    """The tool surface a caller reads at session start must say what the
    adapter can do, not only what the platform supports."""
    caps = client.get("/api/capabilities").get_json()
    assert caps["actions"]["click_at"] is True
    assert caps["actions"]["scroll"] is True
    assert caps["actions"]["type"] is True


def test_an_action_the_adapter_cannot_do_says_platform_unsupported():
    """A verb the adapter does not declare is PlatformUnsupported, not a bare
    'Unsupported' string that annotates as Internal."""
    adapter = _new("linux")
    with _patched_pyautogui(_FakePyautogui({})):
        out = adapter.perform_action("hover", None, {"x": 1, "y": 1})
    assert out["success"] is False
    assert out["error"]["code"] == Code.PLATFORM_UNSUPPORTED, out





# ---------------------------------------------------------------------------
# click_at and scroll on every adapter that can run here
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("adapter_name", _runtime_adapters())
def test_click_at_answers_the_same_shape(adapter_name):
    calls = {}
    with _patched_pyautogui(_FakePyautogui(calls)):
        out = _new(adapter_name).perform_action(
            "click_at", None, {"x": 10, "y": 20})
    assert out.get("success") is True, (adapter_name, out)
    assert calls["click"] == (10, 20, "left", 1), (adapter_name, calls)


@pytest.mark.parametrize("adapter_name", _runtime_adapters())
def test_scroll_answers_the_same_shape(adapter_name):
    calls = {}
    with _patched_pyautogui(_FakePyautogui(calls)):
        out = _new(adapter_name).perform_action(
            "scroll", None, {"clicks": 3, "x": 100, "y": 100})
    assert out.get("success") is True, (adapter_name, out)
    assert calls["scroll"] == (3, 100, 100), (adapter_name, calls)


def test_the_mock_never_writes_to_stdout(monkeypatch, capsys):
    """The mock is the MCP server's adapter; a diagnostic on stdout would break
    the JSON-RPC framing, and importing pyautogui needs a DISPLAY it may not
    have.  A click must answer cleanly with neither."""
    import builtins

    real_import = builtins.__import__

    def no_pyautogui(name, *args, **kwargs):
        if name == "pyautogui" or name.startswith("pyautogui."):
            raise ImportError("no DISPLAY here")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_pyautogui)
    out = _new("mock").perform_action("click_at", None, {"x": 10, "y": 20})
    captured = capsys.readouterr()
    assert out["success"] is True, out
    assert captured.out == "", captured.out


def test_scroll_defaults_to_three_clicks_without_a_position():
    """The same arguments as the other adapters: clicks defaults to 3, x and y optional."""
    calls = {}
    with _patched_pyautogui(_FakePyautogui(calls)):
        out = _new("linux").perform_action("scroll", None, {})
    assert out["success"] is True
    assert calls["scroll"] == (3, None, None)


def test_click_at_uses_the_button_and_double_flag():
    calls = {}
    with _patched_pyautogui(_FakePyautogui(calls)):
        out = _new("linux").perform_action(
            "click_at", None, {"x": 5, "y": 6, "button": "right", "double": True})
    assert out["success"] is True
    assert calls["click"] == (5, 6, "right", 2)


def test_click_at_checks_the_bounds(monkeypatch):
    """Outside the union of every monitor: refused.  (-1, 0) is on the left
    monitor in the fake desktop, so it must be accepted instead."""
    # The bounds come from mss, whose index 0 is the union of every monitor.
    from observer.adapters import actions as _actions

    class _MSS:
        def __init__(self):
            self.monitors = [{"left": -1280, "top": 0, "width": 4480,
                              "height": 1080}]

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(_actions, "_mss", lambda: _MSS)
    with _patched_pyautogui(_FakePyautogui({})):
        on_left = _new("linux").perform_action("click_at", None, {"x": -1, "y": 0})
        off_screen = _new("linux").perform_action("click_at", None,
                                                  {"x": 99999, "y": 0})
    assert on_left["success"] is True, on_left
    assert off_screen["success"] is False
    assert off_screen["error"]["code"] == Code.BAD_REQUEST


def test_an_empty_type_or_key_value_is_a_bad_request_not_unsupported():
    """A scene that sends an empty value gets BadRequest 'value is required'."""
    adapter = _new("linux")
    with _patched_pyautogui(_FakePyautogui({})):
        out = adapter.perform_action("type", None, "")
    assert out["success"] is False
    assert out["error"]["code"] == Code.BAD_REQUEST, out
    assert "value is required" in out["error"]["message"]


# ---------------------------------------------------------------------------
# The REST /api/action aliases
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("action,tool,extra", [
    ("click_element", "click_element", {}),
    ("focus_element", "focus_element", {}),
    ("set_value", "set_value", {"value": "x"}),
    ("invoke_element", "invoke_element", {}),
    ("select_option", "select_option", {"option_name": "Edit"}),
])
def test_api_action_forwards_the_element_verbs(client, action, tool, extra):
    body = {"action": action, "window_index": 0,
            "selector": 'Window/MenuBar/MenuItem[name="Edit"]'}
    if action == "select_option":
        body["selector"] = "Window/MenuBar"
    body.update(extra)
    r = client.post("/api/action", json=body)
    body_out = r.get_json()
    assert body_out["ok"] is True, body_out
    assert body_out["action"] == tool


def test_api_action_unknown_action_names_the_known_ones(client):
    r = client.post("/api/action", json={"action": "does_not_exist"})
    assert r.status_code == 400
    body = r.get_json()
    assert body["ok"] is False
    for known in ("click_at", "type", "key", "scroll", "click_element"):
        assert known in body["error"]


# ---------------------------------------------------------------------------
# The tool-level window answers (tools/actions.bring_to_foreground)
# ---------------------------------------------------------------------------

def _tool_ctx(observer, config):
    import tools as _tools

    return _tools.ToolContext(observer=observer, renderer=None, describer=None,
                              config=config)


def test_bring_to_foreground_without_a_window_argument_is_400(config, observer):
    import tools.actions as actions

    out = actions.bring_to_foreground(_tool_ctx(observer, config), {})
    assert out["ok"] is False
    assert out["error"]["code"] == Code.BAD_REQUEST
    assert "window_uid or window_index is required" in out["error"]["message"]


def test_bring_to_foreground_with_an_absent_window_is_window_gone(config, observer):
    import tools.actions as actions

    out = actions.bring_to_foreground(_tool_ctx(observer, config), {"window_index": 99})
    assert out["ok"] is False
    assert out["error"]["code"] == Code.WINDOW_GONE
    assert "no window with index 99" in out["error"]["message"]
    assert "(3 windows)" in out["error"]["message"]


# ---------------------------------------------------------------------------
# S-09: /api/action is not a way around the confirmation gate
# ---------------------------------------------------------------------------

# Each element verb and the dedicated route that owns it.  A rule that names
# "File" requires a confirm_token; both surfaces must answer the same.
_VERB_ROUTES = {
    "click_element": "/api/element/click",
    "focus_element": "/api/element/focus",
    "set_value": "/api/element/set_value",
    "invoke_element": "/api/element/invoke",
    "select_option": "/api/element/select",
}


@pytest.fixture()
def confirming_app(app, config):
    config["confirmation_required"] = [{"name_regex": "(?i)file"}]
    return app


@pytest.mark.parametrize("verb", sorted(_VERB_ROUTES))
def test_api_action_and_the_element_route_agree_behind_the_gate(
        confirming_app, verb):
    client = confirming_app.test_client()
    body = {"window_index": 0, "selector": 'Window/MenuBar/MenuItem[name="File"]',
            "value": "x", "option_name": "File"}
    headers = {"X-Service-Key": "test-key-not-a-real-one"}

    via_action = client.post("/api/action", json={"action": verb, **body},
                             headers=headers)
    via_route = client.post(_VERB_ROUTES[verb], json=body, headers=headers)

    assert via_action.status_code == via_route.status_code, (verb, via_action.status_code,
                                                             via_route.status_code)
    left, right = via_action.get_json(), via_route.get_json()
    assert left["ok"] is False and right["ok"] is False, verb
    assert left["error"]["code"] == right["error"]["code"] == Code.CONFIRMATION_REQUIRED


# ---------------------------------------------------------------------------
# The recording stand-in
# ---------------------------------------------------------------------------

class _FakePyautogui:
    """Records the calls the adapter would make. Nothing is typed, clicked or scrolled."""

    def __init__(self, calls):
        self.calls = calls

    def position(self):
        return (10, 10)

    def size(self):
        return (1920, 1080)

    def monitors(self):
        """A second monitor to the right and one to the left, as mss reports them."""
        return [(0, 0, 1920, 1080), (1920, 0, 1280, 1024), (-1280, 0, 1280, 1024)]

    def click(self, x, y, button="left", clicks=1):
        self.calls["click"] = (x, y, button, clicks)

    def scroll(self, clicks, x=None, y=None):
        self.calls["scroll"] = (clicks, x, y)

    def write(self, text, interval=0.0):
        self.calls["write"] = (text,)

    def hotkey(self, *keys):
        self.calls["hotkey"] = keys


class _patched_pyautogui:
    """The adapters import pyautogui inside the call; the stand-in answers that
    import and is put back afterwards."""

    def __init__(self, fake):
        self._fake = fake
        self._real_import = None

    def __enter__(self):
        self._real_import = builtins.__import__
        real_import = self._real_import

        def fake_import(name, *args, **kwargs):
            if name == "pyautogui" or name.startswith("pyautogui."):
                return self._fake
            return real_import(name, *args, **kwargs)

        builtins.__import__ = fake_import
        return self._fake

    def __exit__(self, *exc):
        builtins.__import__ = self._real_import
        return False
