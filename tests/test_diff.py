"""Tests for diff (custom and JSON Patch)."""
from __future__ import annotations

import copy
import itertools

import pytest

from diff import apply_custom, diff_custom, diff_json_patch


def _n(role, name="", **kw):
    return {
        "id": kw.get("id", role.lower()),
        "name": name, "role": role,
        "value": kw.get("value"),
        "bounds": kw.get("bounds", {"x": 0, "y": 0, "width": 0, "height": 0}),
        "enabled": kw.get("enabled", True),
        "focused": False,
        "keyboard_shortcut": None, "description": None,
        "children": kw.get("children", []),
    }


def test_no_changes():
    a = _n("Window", "x", children=[_n("Button", "OK")])
    b = _n("Window", "x", children=[_n("Button", "OK")])
    assert diff_custom(a, b) == []


def test_replace_field():
    a = _n("Window", "x", children=[_n("Button", "OK")])
    b = _n("Window", "x", children=[_n("Button", "OK", value="clicked")])
    changes = diff_custom(a, b)
    assert any(c["op"] == "replace" for c in changes)


def test_add_remove_child():
    a = _n("Window", "x", children=[_n("Button", "OK")])
    b = _n("Window", "x", children=[_n("Button", "OK"), _n("Button", "Cancel")])
    changes = diff_custom(a, b)
    assert any(c["op"] == "add" and c["node"].get("name") == "Cancel"
               for c in changes)


def test_move_detection():
    a = _n("Window", "x", children=[_n("Button", "OK"), _n("Button", "Cancel")])
    b = _n("Window", "x", children=[_n("Button", "Cancel"), _n("Button", "OK")])
    changes = diff_custom(a, b)
    assert any(c["op"] == "move" for c in changes)


def test_apply_custom_round_trip_field():
    a = _n("Window", "x", children=[_n("Button", "OK")])
    b = _n("Window", "x", children=[_n("Button", "OK", value="clicked")])
    changes = diff_custom(a, b)
    out = apply_custom(a, changes)
    # The replace touched the button's 'value'
    assert out["children"][0]["value"] == "clicked"


def test_json_patch_replace():
    a = _n("Window", "x", children=[_n("Button", "OK")])
    b = _n("Window", "x", children=[_n("Button", "OK", value="hello")])
    p = diff_json_patch(a, b)
    assert any(op["op"] == "replace" and op["path"].endswith("/value")
               for op in p)


def test_json_patch_add_remove():
    a = _n("Window", "x", children=[_n("Button", "OK")])
    b = _n("Window", "x", children=[])
    p = diff_json_patch(a, b)
    assert any(op["op"] == "remove" for op in p)


def test_duplicate_identity_siblings_not_silently_moved():
    """Two siblings with the same (role, name) on either side must NOT be
    matched as moves — the setdefault collapse would have picked the
    first occurrence and silently mapped it across the lists, producing
    a misleading move op instead of clean add/remove pairs."""
    # Two anonymous Buttons in different orders.  Without de-dup, the
    # diff would call this a no-op or a single move; the correct answer
    # is to treat them as ambiguous and emit removes + adds.
    a = _n("Window", "w", children=[_n("Button", ""), _n("Button", "")])
    b = _n("Window", "w", children=[_n("Button", ""), _n("Button", "")])
    changes = diff_custom(a, b)
    # When duplicates are excluded from move detection, identical lists
    # produce add+remove pairs for every duplicated child.
    moves = [c for c in changes if c["op"] == "move"]
    assert moves == [], f"unexpected moves on duplicate identities: {moves}"


def test_unique_siblings_still_matched_as_move():
    """The duplicate-skip must not break clean reorderings of distinct
    siblings."""
    a = _n("Window", "w", children=[_n("Button", "OK"), _n("Button", "Cancel")])
    b = _n("Window", "w", children=[_n("Button", "Cancel"), _n("Button", "OK")])
    changes = diff_custom(a, b)
    assert any(c["op"] == "move" for c in changes)


# ─── Round trips ──────────────────────────────────────────────────────────────

def _tree(names, value=None):
    return _n("Window", "w", children=[
        _n("Button", x, value=value) for x in names])


def _apply_json_patch(doc, patch):
    """Apply the four RFC 6902 ops that diff_json_patch emits, in order."""
    doc = copy.deepcopy(doc)

    def locate(pointer):
        cur = doc
        *parents, last = pointer.split("/")[1:]
        for part in parents:
            cur = cur[int(part)] if isinstance(cur, list) else cur[part]
        return cur, int(last) if isinstance(cur, list) else last

    def insert(pointer, value):
        siblings, idx = locate(pointer)
        assert idx <= len(siblings)
        siblings.insert(idx, value)

    for op in patch:
        if op["op"] == "add":
            insert(op["path"], copy.deepcopy(op["value"]))
        elif op["op"] == "move":
            siblings, idx = locate(op["from"])
            insert(op["path"], siblings.pop(idx))
        else:
            parent, key = locate(op["path"])
            if op["op"] == "remove":
                del parent[key]
            else:
                assert op["op"] == "replace" and key in parent
                parent[key] = op["value"]
    return doc


def _assert_round_trip(a, b):
    a0, b0 = copy.deepcopy(a), copy.deepcopy(b)
    assert apply_custom(a, diff_custom(a, b)) == b0
    assert _apply_json_patch(a, diff_json_patch(a, b)) == b0
    assert (a, b) == (a0, b0), "the inputs must not change"


@pytest.mark.parametrize("before,after", [
    ("AB", "BA"), ("ABC", ""), ("ABC", "C"), ("ABC", "BC"), ("AB", "BC"),
    ("AAB", "BA"), ("", "AB"),
])
def test_round_trip_named_cases(before, after):
    _assert_round_trip(_tree(before), _tree(after, value="new"))


def test_swap_is_one_move():
    assert diff_custom(_tree("AB"), _tree("BA")) == [
        {"op": "move", "from": "1", "to": "0"}]


def test_round_trip_all_short_sibling_lists():
    """Every pair of lists of up to three siblings, duplicates included."""
    lists = [p for n in range(4) for p in itertools.product("ABC", repeat=n)]
    for before, after in itertools.product(lists, repeat=2):
        _assert_round_trip(_tree(before), _tree(after, value="new"))


def test_round_trip_nested_reorder():
    lists = ["", "A", "AB", "BA", "AA", "BC"]
    for w, x, y, z in itertools.product(lists, repeat=4):
        def group(name, names, value=None):
            return _n("Group", name, value=value, children=[
                _n("Button", c, value=value) for c in names])
        a = _n("Window", "w", children=[group("P", w), group("Q", x)])
        b = _n("Window", "w", children=[
            group("Q", y, "new"), _n("Edit", "E"), group("P", z, "new")])
        _assert_round_trip(a, b)


def test_apply_custom_does_not_share_nodes_with_the_changes():
    changes = diff_custom(_tree(""), _tree("A"))
    out = apply_custom(_tree(""), changes)
    out["children"][0]["value"] = "edited"
    assert changes[0]["node"]["value"] is None


@pytest.mark.parametrize("change", [
    {"op": "remove", "path": "1"},
    {"op": "add", "path": "2", "node": {}},
    {"op": "move", "from": "0", "to": "1"},
])
def test_apply_custom_refuses_paths_out_of_range(change):
    with pytest.raises(IndexError):
        apply_custom(_tree("A"), [change])
