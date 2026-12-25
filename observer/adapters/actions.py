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


def click_at(pyautogui, value: Dict[str, Any]) -> Dict[str, Any]:
    """One coordinate click, with a bounds check.

    ``double`` is the request's word for a double click and maps to pyautogui's ``clicks=2``;
    ``button`` defaults to the left button and is validated.
    """
    try:
        x = int(value.get("x", 0))
        y = int(value.get("y", 0))
    except (TypeError, ValueError):
        return _action_error(Code.BAD_REQUEST, "click_at needs integer x and y")
    button = str(value.get("button") or "left").lower()
    if button not in VALID_BUTTONS:
        return _action_error(Code.BAD_REQUEST,
                             f"button must be one of {', '.join(VALID_BUTTONS)}")
    width, height = pyautogui.size()
    if not (0 <= x < width and 0 <= y < height):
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
    x = _optional_int(value.get("x"), "x")
    if isinstance(x, dict):
        return x
    y = _optional_int(value.get("y"), "y")
    if isinstance(y, dict):
        return y
    if clicks == 0:
        return _action_error(Code.BAD_REQUEST, "clicks must not be 0")
    if x is not None and y is not None:
        width, height = pyautogui.size()
        if not (0 <= x < width and 0 <= y < height):
            return _action_error(Code.BAD_REQUEST,
                                 f"scroll at ({x}, {y}) is outside the screen")
    pyautogui.scroll(clicks, x=x, y=y)
    return {"success": True, "action": "scroll", "clicks": clicks,
            "position": None if x is None or y is None else {"x": x, "y": y}}


def require_value(value) -> Optional[Dict[str, Any]]:
    """The refusal for a missing value, or None when there is one. ``type`` and ``key`` share it.

    An empty value is a BadRequest, not Unsupported: the adapter can do the action, the scene simply
    sent nothing to type.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return _action_error(Code.BAD_REQUEST, "value is required")
    return None


def _optional_int(raw, name: str) -> Optional[Any]:
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return _action_error(Code.BAD_REQUEST, f"{name} must be an integer")
