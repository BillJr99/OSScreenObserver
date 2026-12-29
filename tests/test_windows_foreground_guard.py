"""Synthetic tests for the Windows foreground-window guard.

No desktop is involved: ``win32gui`` and ``pyautogui`` are replaced with fakes,
so the assertions are about the refusal and about no pointer input reaching the
desktop when the target window is in the background.
"""
from __future__ import annotations

import sys
import types

import pytest

from errors import Code
from observer.adapters.windows import WindowsAdapter


class _FakeWin32Gui:
    """A win32gui stand-in with a settable foreground window."""

    foreground = 1
    answers = True

    @staticmethod
    def GetForegroundWindow():
        if not _FakeWin32Gui.answers:
            raise RuntimeError("no foreground")
        return _FakeWin32Gui.foreground


class _Recorder:
    def __init__(self):
        self.calls = []

    def click(self, x, y, button="left", clicks=1, interval=0.0):
        self.calls.append({"action": "click", "x": x, "y": y,
                           "button": button, "clicks": clicks})

    def scroll(self, clicks, x=None, y=None):
        self.calls.append({"action": "scroll", "clicks": clicks, "x": x, "y": y})


@pytest.fixture()
def env(monkeypatch):
    _FakeWin32Gui.foreground = 1
    _FakeWin32Gui.answers = True
    monkeypatch.setattr("observer.adapters.actions._desktop_box", lambda *_: (0, 0, 500, 500))
    rec = _Recorder()
    monkeypatch.setitem(sys.modules, "win32gui", _FakeWin32Gui)
    monkeypatch.setitem(sys.modules, "pyautogui",
                        types.SimpleNamespace(click=rec.click, scroll=rec.scroll))
    adapter = WindowsAdapter.__new__(WindowsAdapter)   # __init__ imports pywinauto
    adapter.config = {}
    return adapter, rec


def test_a_foreground_target_is_clicked(env):
    adapter, rec = env
    out = adapter.perform_action(
        "click_at", value={"x": 5, "y": 6, "button": "right"}, hwnd=1)
    assert out["success"] is True, out
    assert rec.calls == [
        {"action": "click", "x": 5, "y": 6, "button": "right", "clicks": 1}]


def test_a_background_target_is_refused_with_no_input(env):
    adapter, rec = env
    _FakeWin32Gui.foreground = 99
    out = adapter.perform_action("click_at", value={"x": 5, "y": 6}, hwnd=1)
    assert out["success"] is False
    assert out["error"]["code"] == Code.WINDOW_OCCLUDED
    assert out["error"]["recoverable"] is True
    assert out["error"]["suggested_next_tool"] == "bring_to_foreground"
    # The refusal carries the code at the top level so _do_element_action keeps it.
    assert out["error_code"] == Code.WINDOW_OCCLUDED
    assert out["error_recoverable"] is True
    assert rec.calls == []


def test_a_background_scroll_is_refused_with_no_input(env):
    adapter, rec = env
    _FakeWin32Gui.foreground = 99
    out = adapter.perform_action(
        "scroll", value={"clicks": 3, "x": 5, "y": 6}, hwnd=1)
    assert out["success"] is False
    assert out["error"]["code"] == Code.WINDOW_OCCLUDED
    assert rec.calls == []


def test_a_raw_coordinate_click_is_not_guarded(env):
    adapter, rec = env
    _FakeWin32Gui.foreground = 99
    out = adapter.perform_action("click_at", value={"x": 5, "y": 6})
    assert out["success"] is True, out
    assert rec.calls == [
        {"action": "click", "x": 5, "y": 6, "button": "left", "clicks": 1}]


def test_unknown_foreground_refuses_targeted_click(env):
    adapter, rec = env
    _FakeWin32Gui.answers = False
    out = adapter.perform_action("click_at", value={"x": 5, "y": 6}, hwnd=1)
    assert out["success"] is False, out
    assert rec.calls == []
