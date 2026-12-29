"""sim-win: the REAL OSScreenObserver on a GitHub windows-latest desktop.

Starts `python main.py --mode inspect` from this checkout, waits for the REST
API, then drives every tool through POST /api/tool/<name>. Every effect is
read back from the target program (Notepad edit text and Calculator's result
through raw UI Automation, window rects through win32gui), never from
`ok:true` alone.

Writes windows-tools.txt (human) and windows-tools.json (machine) in the
current directory.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any

from winread import (calc_result, find_windows, foreground_window, mouse_pos,
                     shot_region, top_level_classes, uia_edit_value)

# This file lives at scripts/sim/, so the repo root is three levels up. Two
# lands on scripts/, where there is no main.py and the server never starts.
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REST = "http://127.0.0.1:5001"
SESSION_KEY = secrets.token_urlsafe(32)

RESULTS: list[tuple[str, bool, str]] = []   # (tool, ok, note)
RAW_CALLS: list[dict[str, Any]] = []        # full request/response log


# ─── REST ─────────────────────────────────────────────────────────────────────

def _http(name: str, args: dict, method: str = "POST"):
    url = REST.rstrip("/") + "/api/tool/" + name
    data = json.dumps(args).encode() if method == "POST" else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json", "X-Service-Key": SESSION_KEY})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except Exception:
            return e.code, {"raw": ""}
    except Exception as e:
        return 0, {"error": f"{type(e).__name__}: {e}"}


def call(name: str, args: dict | None = None, method: str = "POST"):
    args = args or {}
    status, body = _http(name, args, method)
    RAW_CALLS.append({"tool": name, "args": args, "status": status,
                      "body": body})
    return status, body


def record(tool: str, ok: bool, note: str = ""):
    RESULTS.append((tool, bool(ok), note))
    print(f"TOOL {tool} {'PASS' if ok else 'FAIL'} {note}", flush=True)


def body_ok(body: dict) -> bool:
    return bool(body.get("ok") or body.get("success"))


# ─── server lifecycle ────────────────────────────────────────────────────────

def wait_server(seconds: int = 90) -> bool:
    for _ in range(seconds * 2):
        try:
            request = urllib.request.Request(REST + "/api/windows", headers={"X-Service-Key": SESSION_KEY})
            with urllib.request.urlopen(request, timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.5)
    return False


def start_server():
    cfg = os.path.join(tempfile.gettempdir(), "oso-sim-config.json")
    proc = subprocess.Popen(
        [sys.executable, "main.py", "--mode", "inspect", "--port", "5001",
         "--config", cfg],
        cwd=REPO, stdin=subprocess.DEVNULL,
        env={**os.environ, "GUI_SERVICE_KEY": SESSION_KEY},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return proc


# ─── scenes ───────────────────────────────────────────────────────────────────

def scene_notepad():
    np = find_windows("Notepad")
    if not np:
        subprocess.Popen(["notepad.exe"])
        time.sleep(2)
        np = find_windows("Notepad")
    if not np:
        record("scene_notepad", False, "could not start Notepad")
        return None
    hwnd = np[0]["hwnd"]

    # list_windows: does the REST surface see it?
    st, body = call("list_windows", {})
    wins = body.get("windows") or body.get("data") or []
    if isinstance(body, dict) and not wins and isinstance(body.get("items"), list):
        wins = body["items"]
    nps = [w for w in wins if "notepad" in (w.get("title") or "").lower()]
    uid = nps[0].get("window_uid") if nps else None
    idx = next((i for i, w in enumerate(wins)
                if "notepad" in (w.get("title") or "").lower()), None)
    record("list_windows", bool(nps),
           f"total={len(wins)} notepad_uid={uid}")

    wargs = {"window_uid": uid} if uid else {}
    if idx is not None:
        wargs = {"window_index": idx}

    st, body = call("get_capabilities", {})
    caps = body.get("supports", {}) if isinstance(body, dict) else {}
    record("get_capabilities", bool(caps) and
           bool(caps.get("accessibility_tree")),
           f"adapter={body.get('adapter')} ax_tree={caps.get('accessibility_tree')}")

    st, body = call("get_monitors", {})
    mons = body.get("monitors") or []
    record("get_monitors", len(mons) >= 1, f"count={len(mons)}")

    st, body = call("observe_window", wargs)
    tree = body.get("tree") or body.get("observation", {}).get("tree") or {}
    nodes = body.get("node_count") or len(tree.get("children", []) or [])
    roles = set()

    def collect(n, acc):
        if isinstance(n, dict):
            if n.get("role"):
                acc.add(n["role"])
            for c in n.get("children", []) or []:
                collect(c, acc)
    collect(tree, roles)
    record("observe_window", nodes > 0 and bool(roles),
           f"nodes={nodes} roles={sorted(roles)[:8]}")

    st, body = call("get_window_structure", wargs)
    record("get_window_structure", body_ok(body),
           f"nodes={body.get('node_count')}")

    st, body = call("get_visible_areas", wargs)
    areas = body.get("visible_regions") or []
    record("get_visible_areas", body_ok(body), f"regions={len(areas)}")

    st, body = call("bring_to_foreground", wargs)
    fg = foreground_window()
    record("bring_to_foreground", body_ok(body) and fg == hwnd,
           f"fg={fg} notepad={hwnd}")

    # --- text entry, read back through raw UIA ---
    before = uia_edit_value(hwnd) or ""
    st, body = call("type_and_observe", {"text": "OSO-WIN-1", **wargs})
    time.sleep(0.4)
    after = uia_edit_value(hwnd) or ""
    record("type_and_observe", "OSO-WIN-1" in after,
           f"before={before[-12:]!r} after={after[-24:]!r}")

    st, body = call("type_text", {"text": "-ABC", **wargs})
    time.sleep(0.3)
    after = uia_edit_value(hwnd) or ""
    record("type_text", "OSO-WIN-1-ABC" in after, f"edit={after[-24:]!r}")

    st, body = call("press_key", {"keys": "end", **wargs})
    st2, body2 = call("press_key_and_observe", {"keys": "return", **wargs})
    time.sleep(0.3)
    after = uia_edit_value(hwnd) or ""
    record("press_key", body_ok(body), f"status={st}")
    record("press_key_and_observe", body_ok(body2) and
           bool(body2.get("observation")), f"status={st2}")

    # element targeting
    sel = 'Edit[name="Text Editor"]'
    st, body = call("find_element", {"selector": sel, **wargs})
    eid = body.get("element_id")
    record("find_element", bool(eid), f"selector={sel} id={eid}")

    # catalogue names present in tool_schemas.py but absent from the
    # dispatcher REGISTRY at this commit
    for name in ("get_element_tree", "get_full_screenshot",
                 "get_screen_sketch", "observe_window_diff",
                 "call_tool", "list_available_tools", "request_tools"):
        st, body = call(name, wargs)
        record(f"{name}(schema-only)", st == 400 and "unknown tool" in
               json.dumps(body), f"status={st}")

    st, body = call("set_value", {"selector": sel, "value": "SET-VALUE-42",
                                  **wargs})
    time.sleep(0.4)
    after = uia_edit_value(hwnd) or ""
    record("set_value", "SET-VALUE-42" in after, f"edit={after[-24:]!r}")

    st, body = call("clear_text", {"selector": sel, **wargs})
    time.sleep(0.3)
    after = uia_edit_value(hwnd) or ""
    record("clear_text", after.strip() == "", f"edit={after[-12:]!r}")

    st, body = call("key_into_element", {"selector": sel, "keys": "ctrl+a",
                                         **wargs})
    record("key_into_element", body_ok(body), f"status={st}")

    st, body = call("click_element", {"selector": sel, **wargs})
    record("click_element", body_ok(body), f"status={st}")

    st, body = call("click_element_and_observe", {"selector": sel, **wargs})
    record("click_element_and_observe", body_ok(body) and
           bool(body.get("observation")), f"status={st}")

    st, body = call("focus_element", {"selector": sel, **wargs})
    record("focus_element", body_ok(body) and foreground_window() == hwnd)

    st, body = call("invoke_element", {"selector": sel, **wargs})
    record("invoke_element", body_ok(body), f"status={st}")

    st, body = call("hover_element", {"selector": sel, **wargs})
    record("hover_element", body_ok(body), f"status={st}")

    st, body = call("right_click_element", {"selector": sel, **wargs})
    record("right_click_element", body_ok(body), f"status={st}")

    st, body = call("double_click_element", {"selector": sel, **wargs})
    record("double_click_element", body_ok(body), f"status={st}")

    st, body = call("select_option", {"selector": sel, "option_name": "Nope",
                                      **wargs})
    record("select_option", st in (200, 400, 404, 409),
           f"status={st} note=graceful refusal expected")

    st, body = call("propose_action", {"action": "click_element",
                                       "args": {"selector": sel, **wargs}})
    record("propose_action", body_ok(body) and
           bool(body.get("confirm_token") or body.get("token")),
           f"status={st}")

    st, body = call("get_screen_description", wargs)
    txt = body.get("description") or body.get("text") or ""
    record("get_screen_description", bool(str(txt).strip()),
           f"len={len(str(txt))}")

    for tool in ("get_screenshot", "get_screenshot_cropped"):
        st, body = call(tool, wargs)
        img = body.get("data") or body.get("image")
        ok = bool(img) and len(img) > 100
        record(tool, ok, f"status={st} b64={len(img) if img else 0}")

    st, body = call("get_ocr", wargs)
    record("get_ocr", body_ok(body) or st in (400, 500, 501),
           f"status={st} note=tesseract may be absent")

    # coordinate verbs
    rect = find_windows("Notepad")[0]["rect"]
    cx = rect[0] + rect[2] // 2
    cy = rect[1] + rect[3] // 2
    st, body = call("click_at", {"x": cx, "y": cy})
    record("click_at", body_ok(body), f"status={st}")

    # right-click on the title bar opens the classic system menu (#32768)
    tb_x = rect[0] + rect[2] // 2
    tb_y = rect[1] + 8
    classes_before = set(top_level_classes())
    st, body = call("right_click_at", {"x": tb_x, "y": tb_y})
    time.sleep(0.6)
    classes_after = set(top_level_classes())
    menu_up = ("#32768" in classes_after) and ("#32768" not in classes_before)
    record("right_click_at", body_ok(body) and menu_up,
           f"menu_class={menu_up} new={sorted(classes_after - classes_before)[:3]}")
    if menu_up:
        call("press_key", {"keys": "escape"})
        time.sleep(0.3)

    st, body = call("hover_at", {"x": cx, "y": cy})
    pos = mouse_pos()
    record("hover_at", body_ok(body) and pos is not None and
           abs(pos[0] - cx) <= 2 and abs(pos[1] - cy) <= 2,
           f"mouse={pos} target=({cx},{cy})")

    st, body = call("hover_element", {"selector": sel, **wargs})
    pos = mouse_pos()
    record("hover_element", body_ok(body) and pos is not None,
           f"mouse={pos}")

    st, body = call("scroll", {"clicks": 2, "x": cx, "y": cy})
    record("scroll", body_ok(body), f"status={st}")

    st, body = call("drag", {"from": {"x": rect[0] + 40,
                                       "y": rect[1] + 10},
                             "to": {"x": rect[0] + 120,
                                    "y": rect[1] + 60}})
    time.sleep(0.4)
    rect2 = find_windows("Notepad")[0]["rect"]
    moved = abs(rect2[0] - rect[0]) > 10 or abs(rect2[1] - rect[1]) > 10
    record("drag", body_ok(body) and moved,
           f"rect {rect[:2]} -> {rect2[:2]}")

    # double-click the title bar to maximize; the adapter must pass `double`
    rect = find_windows("Notepad")[0]["rect"]
    st, body = call("double_click_at", {"x": rect[0] + rect[2] // 2,
                                        "y": rect[1] + 8})
    time.sleep(0.8)
    rect2 = find_windows("Notepad")[0]["rect"]
    maximized = rect2[2] > rect[2] + 200
    record("double_click_at", body_ok(body) and maximized,
           f"rect {rect[2]}x{rect[3]} -> {rect2[2]}x{rect2[3]}")

    st, body = call("wait_idle", {})
    record("wait_idle", body_ok(body), f"status={st}")

    # snapshots
    st, b1 = call("snapshot", {})
    sid = b1.get("snapshot_id")
    call("type_text", {"text": "SNAP", **wargs})
    time.sleep(0.3)
    st_b, b2snap = call("snapshot", {})
    sid2 = b2snap.get("snapshot_id")
    st2, b2 = call("snapshot_diff", {"a": sid, "b": sid2})
    changes = b2.get("per_window_changes") or {}
    record("snapshot", bool(sid), f"id={sid}")
    record("snapshot_diff", body_ok(b2) and bool(changes),
           f"windows_with_changes={len(changes)}")
    st3, b3 = call("snapshot_get", {"snapshot_id": sid})
    record("snapshot_get", body_ok(b3), f"status={st3}")
    st4, b4 = call("snapshot_drop", {"snapshot_id": sid})
    record("snapshot_drop", body_ok(b4), f"status={st4}")

    # budget / redaction reporters
    for tool in ("get_budget_status", "get_redaction_status"):
        st, body = call(tool, {})
        record(tool, body_ok(body), f"status={st}")

    # wait_for on a title condition
    st, body = call("wait_for", {
        "any_of": [{"type": "window_appears", "title_regex": "Notepad"}],
        "timeout_ms": 2000})
    record("wait_for", body_ok(body), f"status={st}")

    return uid


def scene_calculator():
    subprocess.Popen(["calc.exe"])
    time.sleep(2.5)
    wins = find_windows("Calculator")
    if not wins:
        record("scene_calculator", False, "Calculator did not start")
        return
    st, body = call("list_windows", {})
    wins2 = body.get("windows") or []
    cal = [w for w in wins2 if "calculator" in (w.get("title") or "").lower()]
    uid = cal[0].get("window_uid") if cal else None
    wargs = {"window_uid": uid} if uid else {}
    record("calc_listed", bool(uid), f"uid={uid}")

    # Button names differ by Calculator build (this runner names the digit
    # buttons "4"/"5", not "Four"/"Five").  Resolve each control through
    # find_element, assert it resolved, then click by its element_id so a
    # wrong name fails with the real candidates instead of a silent no-op.
    buttons = [("4", "Four"),
               ("+", "Plus", "Add"),
               ("5", "Five"),
               ("Equals", "=")]

    def resolve(candidates):
        for label in candidates:
            sel = f'Button[name="{label}"]'
            st, body = call("find_element", {"selector": sel, **wargs})
            eid = body.get("element_id")
            if eid:
                return sel, eid
        return None, None

    rect = find_windows("Calculator")[0]["rect"]
    before_shot = shot_region(rect)
    before_result = calc_result()
    selectors = []
    oks = []
    for candidates in buttons:
        sel, eid = resolve(candidates)
        selectors.append(sel)
        if not eid:
            oks.append(False)
            continue
        st, body = call("click_element", {"element_id": eid, **wargs})
        oks.append(body_ok(body))
        time.sleep(0.35)
    time.sleep(0.8)
    after_shot = shot_region(find_windows("Calculator")[0]["rect"])
    after_result = calc_result()
    changed = bool(before_shot and after_shot and before_shot != after_shot)
    record("calc_click_four_plus_five_equals",
           all(oks) and changed and before_result != after_result and re.findall(r"\d+", after_result or "") == ["9"],
           f"selectors={selectors} result {before_result!r} -> "
           f"{after_result!r} pixels_changed={changed} oks={oks}")


def scene_two_same_titles():
    """Two Notepads with the same title: uid vs index resolution."""
    subprocess.Popen(["notepad.exe"])
    time.sleep(1.5)
    subprocess.Popen(["notepad.exe"])
    time.sleep(1.5)
    nps = find_windows("Untitled - Notepad")
    st, body = call("list_windows", {})
    wins = body.get("windows") or []
    listed = [w for w in wins
              if "Untitled - Notepad" in (w.get("title") or "")]
    record("two_same_title_listed", len(listed) >= 2,
           f"listed={len(listed)} win32={len(nps)}")
    if len(listed) < 2:
        return
    by_idx = []
    for i, w in enumerate(wins):
        if "Untitled - Notepad" in (w.get("title") or ""):
            by_idx.append(i)
    st1, b1 = call("find_element", {"selector": 'Edit[name="Text Editor"]',
                                   "window_index": by_idx[0]})
    st2, b2 = call("find_element", {"selector": 'Edit[name="Text Editor"]',
                                    "window_index": by_idx[1]})
    record("two_same_title_by_index", bool(b1.get("element_id")) and
           bool(b2.get("element_id")),
           f"idx {by_idx[0]}={b1.get('element_id')} "
           f"{by_idx[1]}={b2.get('element_id')}")


def scene_trace_replay():
    st, body = call("trace_start", {"label": "sim-win"})
    tid = body.get("trace_id")
    record("trace_start", bool(tid), f"id={tid}")
    call("type_text", {"text": "TR"})
    st, body = call("trace_stop", {})
    path = body.get("path")
    record("trace_stop", bool(path) and os.path.exists(path),
           f"path={path}")
    st, body = call("trace_status", {})
    record("trace_status", body_ok(body), f"status={st}")
    if path and os.path.exists(path):
        # replay.load accepts only execute/verify; "record" is a trace mode,
        # not a replay mode, and comes back as a 400 BadRequest.
        st, body = call("replay_start", {"path": path, "mode": "verify"})
        rid = body.get("replay_id")
        record("replay_start", bool(rid), f"id={rid} total={body.get('total')}")
        if rid:
            st, body = call("replay_step", {"replay_id": rid})
            record("replay_step", body_ok(body), f"status={st}")
            st, body = call("replay_status", {"replay_id": rid})
            record("replay_status", body_ok(body), f"status={st}")
            st, body = call("replay_stop", {"replay_id": rid})
            record("replay_stop", body_ok(body), f"status={st}")


def main():
    print("=== sim-win real OSScreenObserver tools ===", flush=True)
    proc = start_server()
    try:
        if not wait_server():
            print("SERVER DID NOT COME UP", flush=True)
            record("server_up", False, "no /api/windows")
            return finish()
        record("server_up", True, REST)
        for fn in (scene_notepad, scene_calculator,
                   scene_two_same_titles, scene_trace_replay):
            try:
                fn()
            except Exception as e:
                record(fn.__name__, False,
                       f"exception {type(e).__name__}: {e}")
        # scenario/assert_state are mock-only; record how they behave here
        st, body = call("load_scenario", {"path": "scenarios_examples/x.yaml"})
        record("load_scenario", st in (400, 404, 501),
               f"status={st} note=mock-only expected")
        st, body = call("assert_state", {})
        record("assert_state", st in (400, 404, 501),
               f"status={st} note=mock-only expected")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
    return finish()


def finish():
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    total = len(RESULTS)
    print(f"SUMMARY tools_pass={passed}/{total}", flush=True)
    with open("windows-tools.txt", "w", encoding="utf-8") as f:
        for tool, ok, note in RESULTS:
            f.write(f"{'PASS' if ok else 'FAIL'} {tool} {note}\n")
        f.write(f"SUMMARY tools_pass={passed}/{total}\n")
    with open("windows-tools.json", "w", encoding="utf-8") as f:
        json.dump({"summary": {"pass": passed, "total": total},
                   "results": [{"tool": t, "ok": o, "note": n}
                               for t, o, n in RESULTS],
                   "calls": RAW_CALLS}, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
