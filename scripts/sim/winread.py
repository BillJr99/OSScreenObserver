"""sim-win: independent Windows readback helpers.

Nothing here talks to OSScreenObserver. Every function reads the target
program directly (Win32, raw UI Automation, mss) so the tool run can be
checked against the program rather than against its own `ok:true`.
"""

from __future__ import annotations

import re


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
            ctrl = elem.GetCurrentPropertyValue(30003)
            name = elem.GetCurrentPropertyValue(30005) or ""
            aid = elem.GetCurrentPropertyValue(30011) or ""
        except Exception:
            ctrl, name, aid = -1, "", ""
        out.append({"depth": depth, "type": ctrl, "name": name, "aid": aid})
        try:
            kids = elem.FindAll(2, true)
            for i in range(kids.Length):
                walk(kids.GetElement(i), depth + 1, prefix + "  ")
        except Exception:
            pass

    walk(root, 0, "")
    return out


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
