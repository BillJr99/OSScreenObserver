"""Synthetic tests for the Windows click_at fix and the select_option error.

No desktop is involved: pyautogui is replaced with a recorder and the observer
is a fake, so the assertions are about the arguments the product actually
passes and the state a failure leaves behind.
"""
from __future__ import annotations

import sys
import types

import pytest

from errors import Code, http_status_for
from observer.adapters.windows import WindowsAdapter
from observer.models import Bounds, UIElement, WindowInfo, WindowResolution
from session import reset_session_for_tests
from tools import dispatch
from tools.context import ToolContext


class ClickRecorder:
    def __init__(self):
        self.calls = []
        self.raise_on = None

    def __call__(self, x, y, button="left", clicks=1, interval=0.0, **_):
        if self.raise_on is not None:
            raise self.raise_on
        self.calls.append({"x": x, "y": y, "button": button,
                           "clicks": clicks, "interval": interval})


@pytest.fixture()
def recorder(monkeypatch):
    monkeypatch.setattr("observer.adapters.actions._desktop_box", lambda *_: (0, 0, 500, 500))
    rec = ClickRecorder()
    monkeypatch.setitem(sys.modules, "pyautogui", types.SimpleNamespace(click=rec))
    return rec


def _adapter():
    # The real __init__ imports win32gui/pywinauto; bypass it for a synthetic test.
    adapter = WindowsAdapter.__new__(WindowsAdapter)
    adapter.config = {}
    return adapter


def test_click_at_forwards_the_right_button(recorder):
    result = _adapter().perform_action(
        "click_at", value={"x": 12, "y": 34, "button": "right", "double": False})
    assert result["success"] is True
    assert recorder.calls == [
        {"x": 12, "y": 34, "button": "right", "clicks": 1, "interval": 0.0}]


def test_click_at_forwards_double_as_two_clicks(recorder):
    _adapter().perform_action(
        "click_at", value={"x": 1, "y": 2, "button": "left", "double": True})
    assert recorder.calls == [
        {"x": 1, "y": 2, "button": "left", "clicks": 2, "interval": 0.0}]


def test_click_at_defaults_to_a_left_single_click(recorder):
    _adapter().perform_action("click_at", value={"x": 5, "y": 6})
    assert recorder.calls == [
        {"x": 5, "y": 6, "button": "left", "clicks": 1, "interval": 0.0}]


def test_a_failed_click_reports_and_clicks_nothing(recorder):
    recorder.raise_on = RuntimeError("no desktop")
    result = _adapter().perform_action(
        "click_at", value={"x": 0, "y": 0, "button": "right"})
    assert result["success"] is False
    assert recorder.calls == []


# ---- select_option ---------------------------------------------------------

class FakeObserver:
    def __init__(self, tree, tree_after_open):
        self.tree = tree
        self.tree_after_open = tree_after_open
        self.actions = []
        self._reads = 0

    def list_windows(self):
        return [WindowInfo(handle=1, title="Form", process_name="form.exe", pid=7,
                           bounds=Bounds(0, 0, 100, 100), is_focused=True,
                           window_uid="win-1")]

    def resolve_window(self, windows, window_uid=None, window_index=None,
                       window_title=None):
        return WindowResolution(info=windows[0], warning=None,
                                used_uid=window_uid is not None,
                                requested_uid=window_uid)

    def window_by_uid(self, windows, uid):
        return next((w for w in windows if w.window_uid == uid), None)

    def get_element_tree(self, handle, window_uid=None, use_cache=True):
        self._reads += 1
        return self.tree if self._reads == 1 else self.tree_after_open

    def is_element_occluded(self, bounds, handle, windows):
        return False

    def perform_action(self, action, element_id=None, value=None, hwnd=None):
        self.actions.append({"action": action, "value": value})
        return {"success": True, "action": action, **(value or {})}


def _combo(children):
    return UIElement(
        element_id="root", name="Form", role="Window",
        children=[UIElement(element_id="sel", name="Combo", role="ComboBox",
                            bounds=Bounds(10, 10, 80, 20), children=children)])


def _ctx(observer):
    return ToolContext(observer=observer, renderer=None, describer=None, config={})


def test_select_option_missing_option_is_element_not_found_and_clicks_no_target():
    reset_session_for_tests()
    opened = _combo([])          # the menu opened, but "Nope" is not there
    observer = FakeObserver(tree=opened, tree_after_open=opened)
    result = dispatch(_ctx(observer), "select_option",
                      {"element_id": "sel", "option_name": "Nope"})
    assert result["ok"] is False
    assert result["error"]["code"] == Code.ELEMENT_NOT_FOUND
    assert result["error"]["recoverable"] is True
    assert result["error"]["suggested_next_tool"] == "find_element"
    assert http_status_for(result["error"]["code"]) == 404
    # Only the opening click ran; no click was aimed at the missing option, so
    # the failure left the state as it was.
    assert [a["value"] for a in observer.actions] == [
        {"x": 50, "y": 20, "button": "left", "double": False}]
    assert result["changed"] is False


def test_select_option_found_clicks_the_option():
    reset_session_for_tests()
    observer = FakeObserver(
        tree=_combo([]),
        tree_after_open=_combo([UIElement(element_id="opt-cut", name="Cut",
                                         role="MenuItem",
                                         bounds=Bounds(10, 40, 80, 20))]))
    result = dispatch(_ctx(observer), "select_option",
                      {"element_id": "sel", "option_name": "Cut"})
    assert result["ok"] is True
    assert [a["value"] for a in observer.actions] == [
        {"x": 50, "y": 20, "button": "left", "double": False},
        {"x": 50, "y": 50, "button": "left", "double": False}]
    assert result["changed"] is True


def test_right_and_double_click_at_reach_the_adapter():
    reset_session_for_tests()
    observer = FakeObserver(tree=_combo([]), tree_after_open=_combo([]))
    ctx = _ctx(observer)
    dispatch(ctx, "right_click_at", {"x": 7, "y": 8})
    dispatch(ctx, "double_click_at", {"x": 9, "y": 10})
    assert [a["value"] for a in observer.actions] == [
        {"x": 7, "y": 8, "button": "right", "double": False},
        {"x": 9, "y": 10, "button": "left", "double": True},
    ]


def test_select_index_uses_new_geometry():
    reset_session_for_tests()
    item = UIElement(element_id="opt", name="Cut", role="MenuItem",
                     bounds=Bounds(10, 40, 80, 20))
    observer = FakeObserver(_combo([]), _combo([item]))
    result = dispatch(_ctx(observer), "select_option", {"element_id": "sel", "option_index": 0})
    assert result["ok"]
    assert observer.actions[1]["value"]["y"] == 50


def test_open_refusal_stops_selection():
    reset_session_for_tests()
    observer = FakeObserver(_combo([]), _combo([]))

    def refuse(*args, **kwargs):
        observer.actions.append(args)
        return {"success": False, "error_code": Code.WINDOW_OCCLUDED, "error": "hidden"}

    observer.perform_action = refuse
    result = dispatch(_ctx(observer), "select_option", {"element_id": "sel", "option_index": 0})
    assert result["error"]["code"] == Code.WINDOW_OCCLUDED
    assert len(observer.actions) == 1


def test_named_option_does_not_click_unrelated_control():
    reset_session_for_tests()
    opened = _combo([])
    opened.children.append(UIElement(element_id="other", name="Cut", role="Button"))
    observer = FakeObserver(_combo([]), opened)
    result = dispatch(_ctx(observer), "select_option", {"element_id": "sel", "option_name": "Cut"})
    assert result["error"]["code"] == Code.ELEMENT_NOT_FOUND
    assert len(observer.actions) == 1


@pytest.mark.parametrize("disabled", [False, True])
def test_unavailable_option_suggests_recovery(disabled):
    reset_session_for_tests()
    item = UIElement(element_id="opt", name="Cut", role="MenuItem", enabled=not disabled,
                     bounds=Bounds(10, 40, 80, 20))
    observer = FakeObserver(_combo([]), _combo([item]))
    observer.is_element_occluded = lambda bounds, *_: bounds.center_y == 50
    result = dispatch(_ctx(observer), "select_option", {"element_id": "sel", "option_index": 0})
    assert result["error"]["recoverable"]
    assert result["error"]["suggested_next_tool"] == ("wait_for" if disabled else "bring_to_foreground")
    assert len(observer.actions) == 1


def test_targeted_drag_stops_on_focus_loss(monkeypatch):
    reset_session_for_tests()
    observer = FakeObserver(_combo([]), _combo([]))
    focused = observer.list_windows()
    background = observer.list_windows()
    background[0].is_focused = False
    listings = iter([focused, background])
    observer.list_windows = lambda: next(listings, background)
    calls = []
    monkeypatch.setitem(sys.modules, "pyautogui", types.SimpleNamespace(
        moveTo=lambda *a: calls.append(a), dragTo=lambda *a, **kw: calls.append(a)))
    result = dispatch(_ctx(observer), "drag", {
        "window_uid": "win-1", "from": {"element_id": "sel"}, "to": {"x": 50, "y": 80}})
    assert calls == []
    assert result["error"]["code"] == Code.WINDOW_OCCLUDED
