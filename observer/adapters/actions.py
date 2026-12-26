"""
adapter_actions — the coordinate actions shared by every pyautogui-based adapter.

``click_at`` and ``scroll`` are the same on Linux and macOS (and on the WSL bridge), so their bounds
check, their result shape and their refusal codes live here once. ``type`` and ``key`` get their
"value is required" refusal here too, so an empty value is a BadRequest everywhere and not a
PlatformUnsupported that makes a working adapter look broken.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from errors import Code

VALID_BUTTONS = ("left", "right", "middle")


def _action_error(code: str, message: str) -> Dict[str, Any]:
    """An adapter refusal in the same shape errors.error_dict gives a tool."""
    return {
        "success": False,
        "ok": False,
        "error": {
            "code": code,
            "message": message,
            "recoverable": False,
            "suggested_next_tool": None,
            "context": {},
        },
    }


def _point(pyautogui) -> Optional[tuple]:
    """The whole desktop as a (left, top, right, bottom) box, or None.

    ``pyautogui.size()`` is the primary monitor only, so a point on a second
    monitor would look outside it.  The union of every monitor is the real
    desktop; when the platform cannot report one, None means "do not refuse".
    """
    monitors = None
    for name in ("monitors", "getMonitors"):
        fn = getattr(pyautogui, name, None)
        if callable(fn):
            try:
                monitors = fn()
            except Exception:
                monitors = None
            if monitors:
                break
            monitors = None
    if not monitors:
        return None
    try:
        left = min(int(m[0]) for m in monitors)
        top = min(int(m[1]) for m in monitors)
        right = max(int(m[0]) + int(m[2]) for m in monitors)
        bottom = max(int(m[1]) + int(m[3]) for m in monitors)
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    return left, top, right, bottom


def _inside(box: Optional[tuple], x: int, y: int) -> bool:
    if box is None:
        return True
    left, top, right, bottom = box
    return left <= x < right and top <= y < bottom


def click_at(pyautogui, value: Dict[str, Any]) -> Dict[str, Any]:
    """One coordinate click, with a bounds check over the whole desktop.

    Both ``x`` and ``y`` are required: a click with neither would land at (0, 0),
    which is never what a caller meant.  ``double`` is the request's word for a
    double click and maps to pyautogui's ``clicks=2``; ``button`` defaults to the
    left button and is validated.
    """
    x = _required_int(value, "x")
    if isinstance(x, dict):
        return x
    y = _required_int(value, "y")
    if isinstance(y, dict):
        return y
    button = str(value.get("button") or "left").lower()
    if button not in VALID_BUTTONS:
        return _action_error(Code.BAD_REQUEST,
                             f"button must be one of {', '.join(VALID_BUTTONS)}")
    if not _inside(_point(pyautogui), x, y):
        return _action_error(Code.BAD_REQUEST,
                             f"click at ({x}, {y}) is outside the screen")
    pyautogui.click(x, y, button=button, clicks=2 if value.get("double") else 1)
    return {"success": True, "action": "click_at", "position": {"x": x, "y": y},
            "button": button, "double": bool(value.get("double"))}


def scroll(pyautogui, value: Dict[str, Any]) -> Dict[str, Any]:
    """Scroll at a position, ``clicks`` defaulting to 3.

    A positive ``clicks`` scrolls up, a negative one down, matching pyautogui's ``scroll``. ``x`` and
    ``y`` are optional: without them the scroll happens at the pointer's position.
    """
    try:
        clicks = int(value.get("clicks", 3))
    except (TypeError, ValueError):
        return _action_error(Code.BAD_REQUEST, "clicks must be an integer")
    if clicks == 0:
        return _action_error(Code.BAD_REQUEST, "clicks must not be 0")
    # A position is all or nothing: one of x and y alone is a caller error, and
    # scrolling at a half a point is never what was meant.
    named = [k for k in ("x", "y") if value.get(k) is not None]
    if named and len(named) != 2:
        return _action_error(Code.BAD_REQUEST,
                             "scroll needs both x and y, or neither")
    x = _optional_int(value.get("x"), "x")
    if isinstance(x, dict):
        return x
    y = _optional_int(value.get("y"), "y")
    if isinstance(y, dict):
        return y
    if x is not None and y is not None and not _inside(_point(pyautogui), x, y):
        return _action_error(Code.BAD_REQUEST,
                             f"scroll at ({x}, {y}) is outside the screen")
    pyautogui.scroll(clicks, x=x, y=y)
    return {"success": True, "action": "scroll", "clicks": clicks,
            "position": None if x is None or y is None else {"x": x, "y": y}}


def require_value(value) -> Optional[Dict[str, Any]]:
    """The refusal for a missing value, or None when there is one. ``type`` and ``key`` share it.

    Only ``None`` and the empty string are missing.  ``" "``, ``"\\n"`` and ``"\\t"`` are real input:
    a caller that sends a blank line means it.
    """
    if value is None or value == "":
        return _action_error(Code.BAD_REQUEST, "value is required")
    return None


def _required_int(value: Dict[str, Any], name: str) -> Any:
    """An integer a caller must name, or the refusal.  ``None`` means absent."""
    raw = value.get(name)
    if raw is None:
        return _action_error(Code.BAD_REQUEST, f"{name} is required")
    try:
        return int(raw)
    except (TypeError, ValueError):
        return _action_error(Code.BAD_REQUEST, f"{name} must be an integer")


def _optional_int(raw, name: str) -> Optional[Any]:
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return _action_error(Code.BAD_REQUEST, f"{name} must be an integer")
