"""sim-win: does pywinauto's raw UIA3 client see real control types here?

System.Windows.Automation (.NET) degrades every control to ControlType.Pane on
some Windows 11 builds. This drives the exact code path
observer/adapters/windows.py uses: pywinauto.uia_defines.IUIA plus FindAll,
then the pywinauto wrapper walk as a second opinion. Evidence only.
"""

import subprocess
import sys
import time

UIA_CTRL_TYPE = 30003
UIA_NAME = 30005
UIA_AUTOMATION_ID = 30011


def find_notepad():
    import win32gui

    found = []

    def cb(hwnd, _):
        if win32gui.IsWindowVisible(hwnd):
            title = win32gui.GetWindowText(hwnd)
            if title and "Notepad" in title:
                found.append((hwnd, title))

    win32gui.EnumWindows(cb, None)
    return found[0] if found else (None, None)


def walk_raw(iuia, elem, depth=0, max_depth=4, out=None, prefix=""):
    if out is None:
        out = []
    if depth > max_depth:
        return out
    try:
        ctrl = elem.GetCurrentPropertyValue(UIA_CTRL_TYPE)
    except Exception:
        ctrl = -1
    try:
        name = elem.GetCurrentPropertyValue(UIA_NAME) or ""
    except Exception:
        name = ""
    try:
        aid = elem.GetCurrentPropertyValue(UIA_AUTOMATION_ID) or ""
    except Exception:
        aid = ""
    out.append(f"{prefix}type={ctrl} name={name!r} aid={aid!r}")
    try:
        kids = elem.FindAll(2, iuia.CreateTrueCondition())
        for i in range(kids.Length):
            walk_raw(iuia, kids.GetElement(i), depth + 1, max_depth, out,
                     prefix + "  ")
    except Exception as e:
        out.append(f"{prefix}<children failed: {e}>")
    return out


def main():
    print("=== sim-win raw UIA check ===", flush=True)
    try:
        import win32gui
        from pywinauto.uia_defines import IUIA
    except Exception as e:
        print(f"IMPORT FAIL: {type(e).__name__}: {e}", flush=True)
        return 0

    subprocess.Popen(["notepad.exe"])
    hwnd, title = None, None
    for _ in range(20):
        time.sleep(0.5)
        hwnd, title = find_notepad()
        if hwnd:
            break
    if not hwnd:
        print("NOTEPAD NOT FOUND", flush=True)
        return 0
    print(f"notepad hwnd={hwnd} title={title!r}", flush=True)

    raw = IUIA()
    iuia = getattr(raw, "iuia", raw)
    root = iuia.ElementFromHandle(hwnd)
    lines = walk_raw(iuia, root, max_depth=5)
    print(f"raw UIA nodes={len(lines)}", flush=True)
    for line in lines[:80]:
        print(line, flush=True)

    # Second opinion: the pywinauto wrapper walk used by get_element_tree().
    try:
        from pywinauto import Application

        app = Application(backend="uia").connect(handle=hwnd)
        window = app.window(handle=hwnd)
        wrapper = window.wrapper_object()
        info = wrapper.element_info
        print(f"pywinauto root: type={info.control_type!r} "
              f"name={info.name!r}", flush=True)
        kids = wrapper.children()
        print(f"pywinauto children={len(kids)}", flush=True)
        for k in kids[:20]:
            ki = k.element_info
            print(f"  child type={ki.control_type!r} name={ki.name!r}",
                  flush=True)
    except Exception as e:
        print(f"PYWINAUTO WALK FAIL: {type(e).__name__}: {e}", flush=True)

    print("=== done ===", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
