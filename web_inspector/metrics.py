"""Prometheus metrics text for the web inspector.

Split out of web_inspector/views.py (the module-size guard caps a module at
~600 lines); behavior is unchanged.
"""

from __future__ import annotations

from typing import Any


def render_metrics(session: Any) -> str:
    """The /api/metrics body: step counts, tree-cache effectiveness and the
    capture-latency summary, in Prometheus text format."""
    tc = session.tree_cache.counters()
    lines = [
        "# HELP oso_step_count Total tool calls processed",
        "# TYPE oso_step_count counter",
        f"oso_step_count {session.steps.count}",
        "# HELP oso_uptime_seconds Process uptime",
        "# TYPE oso_uptime_seconds gauge",
        f"oso_uptime_seconds {int(session.steps.uptime_s)}",
        # ── Tree-cache effectiveness (P2) ─────────────────────────────
        "# HELP oso_tree_cache_hits_total Tree-cache lookups served "
        "from a fresh cached capture",
        "# TYPE oso_tree_cache_hits_total counter",
        f"oso_tree_cache_hits_total {tc['hits']}",
        "# HELP oso_tree_cache_misses_total Tree-cache lookups that "
        "required a fresh accessibility-tree walk",
        "# TYPE oso_tree_cache_misses_total counter",
        f"oso_tree_cache_misses_total {tc['misses']}",
        "# HELP oso_tree_cache_entries Windows currently cached",
        "# TYPE oso_tree_cache_entries gauge",
        f"oso_tree_cache_entries {tc['entries']}",
        # ── Capture-latency summary (P2) ──────────────────────────────
        "# HELP oso_tree_capture_ms Accessibility-tree capture latency "
        "summary (milliseconds)",
        "# TYPE oso_tree_capture_ms summary",
        f"oso_tree_capture_ms_sum {tc['capture_ms_total']}",
        f"oso_tree_capture_ms_count {tc['capture_count']}",
        "# HELP oso_tree_capture_ms_max Slowest tree capture this "
        "session (milliseconds)",
        "# TYPE oso_tree_capture_ms_max gauge",
        f"oso_tree_capture_ms_max {tc['capture_ms_max']}",
    ]
    if session.budgets is not None:
        st = session.budgets.status()
        lines += [
            "# TYPE oso_actions_used counter",
            f"oso_actions_used {st['actions']['used']}",
            "# TYPE oso_screenshots_used counter",
            f"oso_screenshots_used {st['screenshots']['used']}",
        ]
    if session.active_trace is not None:
        lines.append("oso_active_trace 1")
    else:
        lines.append("oso_active_trace 0")
    return "\n".join(lines) + "\n"
