"""The adapter action rules: bounds over all monitors, required arguments, and
what ``ACTIONS`` claims.

H3: ``click_at`` and ``scroll`` check against ``pyautogui.size()``, which is the
primary monitor only.  A point on a second monitor, or on a monitor left of the
primary, must not be refused.  The bounds are the union of every monitor the
adapter can see; when the adapter cannot see them, do not refuse.

H4: ``click_at`` without both x and y, and ``scroll`` with only one of them, are
``BadRequest`` and nothing is done.

H5: ``type`` " ", "\\n" and "\\t" are real input.  Only ``None`` and ``""`` are
refused.

M1: no adapter writes to stdout; stdout is the MCP channel.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from observer.adapters import actions as a  # noqa: E402

#: A three-monitor desktop as mss reports it: index 0 is the union, then each
#: monitor.  The bounds check reads the union, so this is the shape it must see.
MSS_MONITORS = [
    {"left": -1280, "top": 0, "width": 4480, "height": 1080},
    {"left": 0, "top": 0, "width": 1920, "height": 1080},
    {"left": 1920, "top": 0, "width": 1280, "height": 1024},
    {"left": -1280, "top": 0, "width": 1280, "height": 1024},
]


class _FakeMSS:
    """The mss stand-in the bounds check reads.  ``monitors[0]`` is the union."""

    def __init__(self, monitors=None):
        self.monitors = MSS_MONITORS if monitors is None else monitors

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture()
def desktop(monkeypatch):
    """Every bounds check in this file reads the union through this stand-in."""
    monkeypatch.setattr(a, "_mss", lambda: _FakeMSS, raising=False)
    return _FakeMSS


ADAPTER_MODULES = [
    "observer/adapters/linux.py",
    "observer/adapters/macos.py",
    "observer/adapters/windows.py",
    "observer/adapters/wsl.py",
    "observer/adapters/mock.py",
]


class _Fake:
    """A fake pyautogui over a three-monitor desktop.

    ``size()`` is the primary monitor, as pyautogui reports it; ``monitors()``
    is the whole desktop, which is what the adapter must bound against.
    """

    def __init__(self, monitors=((0, 0, 1920, 1080), (1920, 0, 1280, 1024),
                                  (-1280, 0, 1280, 1024))):
        self._monitors = monitors
        self.did = []

    def size(self):
        return (self._monitors[0][2], self._monitors[0][3])

    def monitors(self):
        return list(self._monitors)

    def click(self, *args, **kwargs):
        self.did.append(("click", args, kwargs))

    def scroll(self, *args, **kwargs):
        self.did.append(("scroll", args, kwargs))


# ---------------------------------------------------------------------------
# H3: the bounds are the union of the monitors
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("point", [(2500, 300), (-400, 300), (1920, 0), (0, 0)])
def test_a_point_on_any_monitor_is_not_refused(point, desktop):
    py = _Fake()
    out = a.click_at(py, {"x": point[0], "y": point[1]})
    assert out["success"] is True, out
    assert py.did, "the click happened"


def test_a_point_outside_every_monitor_is_refused(desktop):
    py = _Fake()
    out = a.click_at(py, {"x": 99999, "y": 300})
    assert out["success"] is False
    assert out["error"]["code"] == "BadRequest"
    assert not py.did


def test_scroll_bounds_use_the_union_too(desktop):
    py = _Fake()
    assert a.scroll(py, {"clicks": 3, "x": 2500, "y": 300})["success"] is True
    assert a.scroll(py, {"clicks": 3, "x": 99999, "y": 300})["success"] is False


def test_an_adapter_that_cannot_report_monitors_is_not_refused(desktop):
    """No monitor information at all: the honest answer is to act, not to refuse."""

    class _NoMonitors:
        def __init__(self):
            self.did = []

        def size(self):
            raise RuntimeError("no display")

        def click(self, *args, **kwargs):
            self.did.append(("click", args, kwargs))

    py = _NoMonitors()
    out = a.click_at(py, {"x": 2500, "y": 300})
    assert out["success"] is True, out
    assert py.did


# ---------------------------------------------------------------------------
# H4: required arguments
# ---------------------------------------------------------------------------

def test_click_at_needs_both_x_and_y():
    for value in ({}, {"x": 5}, {"y": 6}, {"x": None, "y": None}):
        py = _Fake()
        out = a.click_at(py, value)
        assert out["success"] is False, value
        assert out["error"]["code"] == "BadRequest", value
        assert not py.did, value


def test_scroll_needs_both_x_and_y_when_it_names_either():
    for value in ({"x": 5}, {"y": 6}, {"clicks": 3, "x": 5}, {"clicks": 3, "y": 6}):
        py = _Fake()
        out = a.scroll(py, value)
        assert out["success"] is False, value
        assert out["error"]["code"] == "BadRequest", value
        assert not py.did, value


def test_scroll_at_the_pointer_is_still_allowed():
    py = _Fake()
    out = a.scroll(py, {"clicks": 3})
    assert out["success"] is True, out
    assert py.did


# ---------------------------------------------------------------------------
# H5: whitespace is real input
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value", [" ", "\n", "\t", "  \n\t ", 0])
def test_whitespace_is_not_a_missing_value(value):
    assert a.require_value(value) is None


@pytest.mark.parametrize("value", [None, ""])
def test_only_none_and_the_empty_string_are_refused(value):
    out = a.require_value(value)
    assert out is not None
    assert out["error"]["code"] == "BadRequest"


# ---------------------------------------------------------------------------
# M1: stdout is the MCP channel
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("rel", ADAPTER_MODULES)
def test_no_adapter_module_prints(rel):
    tree = ast.parse((ROOT / rel).read_text())
    printers = [n for n in ast.walk(tree)
                if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Name) and n.func.id == "print"]
    assert printers == [], f"{rel} still writes to stdout"


# ---------------------------------------------------------------------------
# M2: ACTIONS claims what perform_action does
# ---------------------------------------------------------------------------

def _adapter(name):
    mod = __import__(f"observer.adapters.{name}", fromlist=["*"])
    for attr in ("LinuxAdapter", "MacOSAdapter", "WindowsAdapter",
                 "WSLAdapter", "MockAdapter"):
        cls = getattr(mod, attr, None)
        if cls is not None:
            return cls() if attr == "MockAdapter" else cls({})
    raise AssertionError(name)


@pytest.mark.parametrize("name", ["linux", "macos", "wsl", "mock"])
def test_a_declared_action_is_not_answered_unsupported(name, monkeypatch):
    """Every action in ACTIONS must either work or be declared False."""
    import builtins

    real_import = builtins.__import__

    def no_pyautogui(mod_name, *args, **kwargs):
        if mod_name.startswith("pyautogui"):
            raise ImportError("no display in this test")
        return real_import(mod_name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_pyautogui)
    adapter = _adapter(name)
    declared = adapter.get_capabilities()["actions"]
    for action, claimed in declared.items():
        if not claimed:
            continue
        out = adapter.perform_action(action, None, {"x": 1, "y": 1, "clicks": 1,
                                                    "value": "x"})
        code = (out.get("error") or {}).get("code") if isinstance(out.get("error"), dict) else None
        assert code != "PlatformUnsupported", (name, action, out)
