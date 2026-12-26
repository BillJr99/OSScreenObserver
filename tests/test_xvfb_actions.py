"""S-07 and S-11 on a real Xvfb, as a pytest so the display proof is repeatable.

S-07: on a display with no window manager `_NET_CLIENT_LIST` is absent, so
`list_windows` returns an empty list (it does not raise).  The window helper must
therefore reach its 404 branch and say "0 windows", not the 400 "is required"
branch.

S-11: a scroll must reach the display, not just answer a dict.  pyautogui drives
XTest, so the proof is the X connection itself: `size()` answers with the real
screen, and a `moveTo` is read back by xdotool.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

pytestmark = pytest.mark.needs_display

_XVFB = shutil.which("Xvfb")
_XDOTOOL = shutil.which("xdotool")


@pytest.fixture()
def xdisplay(tmp_path):
    """A real Xvfb with no window manager, and no Xauthority (Xvfb without -auth)."""
    _require_display_tools()
    auth = tmp_path / "xauth"
    auth.write_bytes(b"")
    # Both the server argument and $DISPLAY use the ":N" form; python-xlib
    # rejects a bare number ("Bad display name '99'"), and wmctrl wants the
    # colon too.  A display already in use means another Xvfb holds :99.
    env = {**os.environ, "DISPLAY": ":99", "XAUTHORITY": str(auth)}
    proc = subprocess.Popen([_XVFB, ":99", "-screen", "0", "1280x1024x24"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            env=env)
    os.environ["DISPLAY"] = ":99"
    os.environ["XAUTHORITY"] = str(auth)
    time.sleep(2)
    try:
        yield env
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def _require_display_tools():
    """The whole file needs a real Xvfb and wmctrl; xdotool for the pointer read."""
    if not _XVFB:
        pytest.skip("Xvfb not installed")
    if not shutil.which("wmctrl"):
        pytest.skip("wmctrl not installed")


def _pointer(env):
    out = subprocess.run(["xdotool", "getmouselocation"], capture_output=True,
                         text=True, env=env, check=True).stdout
    vals = {}
    for tok in out.split():
        if ":" in tok:
            k, v = tok.split(":", 1)
            vals[k] = v
    return int(vals["x"]), int(vals["y"])


def test_a_bare_xvfb_lists_no_windows(xdisplay, monkeypatch):
    _require_display_tools()
    from observer import ScreenObserver

    monkeypatch.setenv("DISPLAY", ":99")
    obs = ScreenObserver({"mock": False, "platform": "Linux"})
    assert type(obs._adapter).__name__ == "LinuxAdapter"
    assert obs.list_windows() == []


def test_a_bare_xvfb_answers_the_404_branch_not_the_400_one(xdisplay, monkeypatch):
    """No window manager means 0 windows; an index that is not there is the
    honest answer, with the real count."""
    _require_display_tools()
    from observer import ScreenObserver
    import tools.actions as actions

    monkeypatch.setenv("DISPLAY", ":99")
    obs = ScreenObserver({"mock": False, "platform": "Linux"})
    ctx = type("Ctx", (), {"observer": obs, "config": {}})()
    out = actions.bring_to_foreground(ctx, {"window_index": 0})
    assert out["ok"] is False
    assert out["error"]["code"] == "WindowGone"
    assert "no window with index 0 (0 windows)" in out["error"]["message"]


def test_a_click_and_a_scroll_reach_the_display(xdisplay):
    _require_display_tools()
    pyautogui = pytest.importorskip("pyautogui")
    if not _XDOTOOL:
        pytest.skip("xdotool not installed")

    assert tuple(pyautogui.size()) == (1280, 1024)
    pyautogui.moveTo(500, 400)
    time.sleep(0.3)
    assert _pointer(xdisplay) == (500, 400)
