"""sim-win: independent Windows readback helpers.

Nothing here talks to OSScreenObserver. Every function reads the target
program directly (Win32, raw UI Automation, mss) so the tool run can be
checked against the program rather than against its own `ok:true`.
"""

from __future__ import annotations

import re

# Raw UIA property IDs (UIAutomationClient.h).  Same values the observer's
# own walker uses, kept local so this file stays independent of the server.
UIA_CONTROL_TYPE = 30003
UIA_NAME = 30005
UIA_AUTOMATION_ID = 30011
UIA_VALUE = 30045
# ControlType.Edit (50004) and ControlType.Document (50030): Notepad's text
# surface is a Document on some builds and an Edit on others.  50003 is
# ComboBox, not the edit surface.
TEXT_CONTROL_TYPES = (50004, 50030)


def _win32():
    import win32con
    import win32gui
    return win32con, win32gui


def find_windows(title_sub: str | None = None):
    _, gui = _win32()
    out = []

    def cb(hwnd, _):
        if not gui.IsWindowVisible(hwnd):
            return
        title = gui.GetWindowText(hwnd)
        if not title:
            return
        if title_sub and title_sub.lower() not in title.lower():
            return
        rect = gui.GetWindowRect(hwnd)
        out.append({"hwnd": hwnd, "title": title,
                    "rect": [rect[0], rect[1], rect[2] - rect[0],
                             rect[3] - rect[1]]})

    gui.EnumWindows(cb, None)
    return out


def top_level_classes():
    _, gui = _win32()
    out = []

    def cb(hwnd, _):
        if gui.IsWindowVisible(hwnd):
            try:
                out.append(gui.GetClassName(hwnd))
            except Exception:
                pass

    gui.EnumWindows(cb, None)
    return out


def mouse_pos():
    try:
        import pyautogui
        return pyautogui.position()
    except Exception:
        return None


def foreground_window():
    _, gui = _win32()
    return gui.GetForegroundWindow()


def edit_text(hwnd) -> str | None:
    """Read Notepad's edit control text through Win32, not through OSO."""
    _, gui = _win32()
    kids = []
    gui.EnumChildWindows(hwnd, lambda h, _: kids.append(h), None)
    for h in kids:
        try:
            if gui.GetClassName(h) == "Edit":
                return gui.GetWindowText(h)
        except Exception:
            pass
    return None


def uia_nodes(hwnd, max_depth: int = 6):
    """Raw UIA3 walk (the observer's own path) for independent checks."""
    from pywinauto.uia_defines import IUIA
    raw = IUIA()
    iuia = getattr(raw, "iuia", raw)
    root = iuia.ElementFromHandle(hwnd)
    true = iuia.CreateTrueCondition()
    out = []

    def walk(elem, depth, prefix):
        if depth > max_depth:
            return
        try:
            ctrl = elem.GetCurrentPropertyValue(UIA_CONTROL_TYPE)
            name = elem.GetCurrentPropertyValue(UIA_NAME) or ""
            aid = elem.GetCurrentPropertyValue(UIA_AUTOMATION_ID) or ""
        except Exception:
            ctrl, name, aid = -1, "", ""
        # The Value pattern is absent on most controls; read it separately
        # so its failure does not discard the other three properties.
        try:
            value = elem.GetCurrentPropertyValue(UIA_VALUE)
        except Exception:
            value = None
        out.append({"depth": depth, "type": ctrl, "name": name,
                    "aid": aid, "value": value})
        try:
            kids = elem.FindAll(2, true)
            for i in range(kids.Length):
                walk(kids.GetElement(i), depth + 1, prefix + "  ")
        except Exception:
            pass

    walk(root, 0, "")
    return out


def uia_edit_value(hwnd) -> str | None:
    """Read Notepad's text through raw UIA, not through OSO.

    Windows 11 Notepad exposes no Win32 ``Edit`` child HWND, so
    :func:`edit_text` returns ``None`` even after a successful type.  Walk
    the same raw UIA tree the observer uses and return the first text
    control's ValuePattern value; fall back to its Name only when the
    control exposes no value at all (an empty string is a real value).
    """
    nodes = uia_nodes(hwnd)
    for ctrl_type in TEXT_CONTROL_TYPES:
        typed = [n for n in nodes if n.get("type") == ctrl_type]
        for node in typed:
            if node.get("value") is not None:
                return str(node["value"])
        for node in typed:
            if node.get("name"):
                return str(node["name"])
    return None


def calc_display() -> str | None:
    """Every digit-bearing UIA name in the Calculator window, joined.

    Calculator names its result display "Display is 9" (localised), so a
    strict numeric match is too brittle; any change in this string is the
    signal that the clicks landed.
    """
    wins = find_windows("Calculator")
    if not wins:
        return None
    names = [n["name"] for n in uia_nodes(wins[0]["hwnd"])
             if re.search(r"\d", n["name"] or "")]
    return " | ".join(names)


def calc_result() -> str | None:
    """Calculator's result readout through its CalculatorResults control.

    The AutomationId is stable across builds while the Name is localised,
    so read that control directly instead of scanning for digit-bearing
    names (which also match every button on the number pad).
    """
    wins = find_windows("Calculator")
    if not wins:
        return None
    nodes = uia_nodes(wins[0]["hwnd"], max_depth=8)
    for node in nodes:
        if node.get("aid") == "CalculatorResults":
            name = node.get("name")
            if name:
                return str(name)
            value = node.get("value")
            if value is not None:
                return str(value)
    # The hosted Windows image uses classic win32calc. Its display is
    # a numeric text control, without the modern CalculatorResults ID.
    # Exclude every button, including the one labelled 9.
    numbers = {
        value.strip()
        for node in nodes if node["type"] in (50004, 50020, 50030)
        for value in (node.get("name"), node.get("value"))
        if isinstance(value, str) and re.fullmatch(r"\s*-?\d+[.,]?\s*", value)
    }
    if len(numbers) == 1:
        return numbers.pop()
    return None


def shot_region(rect) -> bytes | None:
    try:
        import io

        import mss
        from PIL import Image
        with mss.MSS() as sct:
            raw = sct.grab({"left": rect[0], "top": rect[1],
                            "width": min(rect[2], 400),
                            "height": min(rect[3], 200)})
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            buf = io.BytesIO()
            img.save(buf, "PNG")
            return buf.getvalue()
    except Exception:
        return None
