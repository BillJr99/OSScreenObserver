"""
diff.py — Tree diff (custom default + RFC 6902 JSON Patch).

Per design doc §13:
  - Custom format emits {op: add|remove|replace|move, path, ...} ops with
    slash-delimited child-index paths.
  - JSON Patch format emits RFC 6902 ops over the serialized tree dict
    (key '/children/N/...').

Both operate on the dict form returned by UIElement.to_dict().  A node's
identity for the purpose of detecting 'move' is (role, name).  When
identities are ambiguous we emit add+remove pairs instead.

Ops are sequential in both formats: every path refers to the tree as left by
the ops before it, as RFC 6902 section 4 requires.  Apply them in list order.
"""

from __future__ import annotations

import copy
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple


# ─── Custom format ────────────────────────────────────────────────────────────

def diff_custom(before: Dict[str, Any], after: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Compare two serialized trees.  Returns a list of changes:
        {op:"add",     path, node}
        {op:"remove",  path}
        {op:"replace", path, fields}        # only fields that changed
        {op:"move",    from, to}
    Apply the changes in list order; see the module docstring.
    """
    changes: List[Dict[str, Any]] = []
    _diff_node("", before, after, changes)
    return changes


def _diff_node(path: str, a: Dict, b: Dict, out: List[Dict[str, Any]]) -> None:
    field_changes: Dict[str, Any] = {}
    for key in ("name", "role", "value", "enabled", "keyboard_shortcut",
                "description"):
        if a.get(key) != b.get(key):
            field_changes[key] = b.get(key)
    if a.get("bounds") != b.get("bounds"):
        field_changes["bounds"] = b.get("bounds")
    if field_changes:
        # path="" addresses the root; descendants use slash-delimited indices.
        out.append({"op": "replace", "path": path,
                    "fields": field_changes})

    a_children = a.get("children", []) or []
    b_children = b.get("children", []) or []

    # A sibling is matched across the two lists only when its (role, name)
    # is unique on BOTH sides.  Every other child is removed and added.
    a_ids = [_identity(n) for n in a_children]
    b_ids = [_identity(n) for n in b_children]
    a_counts, b_counts = Counter(a_ids), Counter(b_ids)
    matched = {i for i in a_counts if a_counts[i] == 1 and b_counts[i] == 1}

    def child(idx: int) -> str:
        return f"{path}/{idx}" if path else str(idx)

    # Removed: last to first, so the indices still to come stay valid.
    for idx in range(len(a_ids) - 1, -1, -1):
        if a_ids[idx] not in matched:
            out.append({"op": "remove", "path": child(idx)})

    # Added and moved: left to right over a live copy of the sibling list.
    # After step idx, live[:idx + 1] equals the target's first children.
    live = [i for i in a_ids if i in matched]
    for idx, ident in enumerate(b_ids):
        if ident not in matched:
            out.append({"op": "add", "path": child(idx),
                        "node": b_children[idx]})
            live.insert(idx, ident)
        elif live[idx] != ident:
            src = live.index(ident, idx)
            out.append({"op": "move", "from": child(src), "to": child(idx)})
            live.insert(idx, live.pop(src))

    # Descend last, when every child sits at its final index.
    a_by_id = dict(zip(a_ids, a_children))
    for idx, ident in enumerate(b_ids):
        if ident in matched:
            _diff_node(child(idx), a_by_id[ident], b_children[idx], out)


def _identity(node: Dict) -> Tuple[str, str]:
    return (node.get("role") or "", node.get("name") or "")


# ─── RFC 6902 JSON Patch ─────────────────────────────────────────────────────

def diff_json_patch(before: Dict[str, Any], after: Dict[str, Any]
                    ) -> List[Dict[str, Any]]:
    """Convert a custom diff into RFC 6902 ops over the serialized tree."""
    custom = diff_custom(before, after)
    patch: List[Dict[str, Any]] = []
    for c in custom:
        if c["op"] == "replace":
            for field, value in c["fields"].items():
                patch.append({
                    "op": "replace",
                    "path": _to_pointer(c["path"], field),
                    "value": value,
                })
        elif c["op"] == "add":
            patch.append({"op": "add",
                          "path": _to_pointer(c["path"]),
                          "value": c["node"]})
        elif c["op"] == "remove":
            patch.append({"op": "remove", "path": _to_pointer(c["path"])})
        elif c["op"] == "move":
            patch.append({"op": "move",
                          "from": _to_pointer(c["from"]),
                          "path": _to_pointer(c["to"])})
    return patch


def _to_pointer(child_path: str, field: Optional[str] = None) -> str:
    """Convert '0/2/3' to '/children/0/children/2/children/3' (root-relative)."""
    parts = [p for p in (child_path or "").split("/") if p != ""]
    pointer = "".join(f"/children/{p}" for p in parts)
    if field is not None:
        pointer += f"/{field}"
    return pointer or ""


# ─── Apply ────────────────────────────────────────────────────────────────────

def apply_custom(before: Dict[str, Any],
                 changes: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Apply a custom diff to a copy of *before*, in list order."""
    after = copy.deepcopy(before)
    for c in changes:
        op = c["op"]
        if op == "replace":
            _resolve(after, c["path"]).update(copy.deepcopy(c["fields"]))
        elif op == "remove":
            siblings, idx = _locate(after, c["path"])
            del siblings[idx]
        elif op == "add":
            _insert(after, c["path"], copy.deepcopy(c["node"]))
        elif op == "move":
            siblings, idx = _locate(after, c["from"])
            _insert(after, c["to"], siblings.pop(idx))
        else:
            raise ValueError(f"unknown op {op!r}")
    return after


def _locate(tree: Dict, path: str) -> Tuple[List[Dict[str, Any]], int]:
    """Return the sibling list that *path* points into, and the index."""
    parent_path, idx = _split_last(path)
    return _resolve(tree, parent_path).setdefault("children", []), idx


def _insert(tree: Dict, path: str, node: Dict[str, Any]) -> None:
    siblings, idx = _locate(tree, path)
    if idx > len(siblings):
        raise IndexError(f"add or move target out of range: {path}")
    siblings.insert(idx, node)


def _resolve(tree: Dict, path: str) -> Dict:
    parts = [p for p in path.split("/") if p != ""]
    cur = tree
    for p in parts:
        cur = cur["children"][int(p)]
    return cur


def _split_last(path: str) -> Tuple[str, int]:
    parts = [p for p in path.split("/") if p != ""]
    if len(parts) <= 1:
        return ("", int(parts[-1]) if parts else 0)
    return ("/".join(parts[:-1]), int(parts[-1]))
