"""
macOS adapter (screenshot works; AX tree is a stub
pending pyobjc work — upgraded at runtime by top-level mac_adapter.py).

Split out of observer.py (P3); behavior is unchanged.
"""

import io
import logging
from typing import Any, Dict, List, Optional

from errors import Code
from observer.adapters.actions import (
    _action_error,
    click_at as _click_at_impl,
    require_value,
    scroll as _scroll_impl,
)
from observer.models import Bounds, UIElement, WindowInfo

logger = logging.getLogger(__name__)


class MacOSAdapter:
    def __init__(self, config: dict):
        self.config = config
        logger.info("[MacOSAdapter:__init__] macOS adapter loaded (AX tree is stub)")

    def get_windows_above_bounds(self, hwnd) -> List[Bounds]:
        return []  # Z-order unavailable without Quartz CGWindowList

    def list_windows(self) -> List[WindowInfo]:
        try:
            import subprocess
            script = ('tell application "System Events" to get name of every '
                      'process whose background only is false')
            r = subprocess.run(["osascript", "-e", script],
                               capture_output=True, text=True, timeout=5)
            apps = [a.strip() for a in r.stdout.split(",") if a.strip()]
            return [WindowInfo(i, a, a, 0, Bounds(0, 0, 1920, 1080), i == 0,
                               window_uid=f"mac:{i}")
                    for i, a in enumerate(apps)]
        except Exception as e:
            logger.warning("[MacOSAdapter:list_windows] %s", e)
            return []

    def get_element_tree(self, hwnd=None) -> Optional[UIElement]:
        logger.warning("[MacOSAdapter:get_element_tree] Full AX tree requires pyobjc; returning stub")
        return UIElement("root", "macOS Application (AX tree stub)", "Window",
                         bounds=Bounds(0, 0, 1920, 1080))

    def get_screenshot(self, hwnd=None) -> Optional[bytes]:
        try:
            import mss
            from PIL import Image
            with mss.MSS() as sct:
                raw = sct.grab(sct.monitors[1])
                img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
                buf = io.BytesIO()
                img.save(buf, "PNG")
                return buf.getvalue()
        except Exception as e:
            logger.warning("[MacOSAdapter:get_screenshot] %s", e)
            return None

    # The actions this adapter can perform.  get_capabilities publishes it so a
    # caller can see what a click here is worth before making it.
    ACTIONS = {
        "type": True, "key": True, "click_at": True, "scroll": True,
        # click, focus and invoke are element verbs: tools/actions.py resolves
        # the element and then calls click_at or type here, so the adapter never
        # sees them by name.
        "click": False, "focus": False, "invoke": False,
    }

    def get_capabilities(self) -> Dict[str, Any]:
        return {"actions": dict(self.ACTIONS)}

    def perform_action(self, action: str, element_id=None,
                       value: Any = None, hwnd=None) -> Dict[str, Any]:
        try:
            import pyautogui
            if action == "type":
                refusal = require_value(value)
                if refusal:
                    return refusal
                pyautogui.write(str(value), interval=0.02)
                return {"success": True, "action": "type"}
            if action == "key":
                refusal = require_value(value)
                if refusal:
                    return refusal
                pyautogui.hotkey(*str(value).lower().split("+"))
                return {"success": True, "action": "key"}
            if action == "click_at":
                if not isinstance(value, dict):
                    return _action_error(Code.BAD_REQUEST, "click_at needs x and y")
                return _click_at_impl(pyautogui, value)
            if action == "scroll":
                if not isinstance(value, dict):
                    return _action_error(Code.BAD_REQUEST, "scroll needs clicks")
                return _scroll_impl(pyautogui, value)
            if not self.ACTIONS.get(action, False):
                return _action_error(Code.PLATFORM_UNSUPPORTED,
                                     f"action not supported here: {action}")
            return {"success": False, "error": f"Unsupported: {action}"}
        except Exception as e:
            return {"success": False, "error": str(e)}
