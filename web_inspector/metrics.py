"""The /api/healthz detail body and the /api/metrics text.

Both live here so web_inspector/views.py stays under the 600-line module cap;
the behavior is unchanged.
"""

from __future__ import annotations

import logging
from typing import Any, Dict

logger = logging.getLogger(__name__)

_healthz_ocr_cache: Dict[str, Any] = {}


def render_healthz(session: Any, *, adapter_name: str, version: str,
                   config: dict) -> dict:
    """The full /api/healthz body, which needs the key: uptime, step count, the
    adapter and the tree-cache counters, plus the config and OCR diagnostics."""
    out = {
        "ok": True,
        "uptime_s": int(session.steps.uptime_s),
        "step_count": session.steps.count,
        "adapter": adapter_name,
        "version": version,
        # P2 telemetry: cache effectiveness + capture-latency summary.
        "tree_cache": session.tree_cache.counters(),
    }
    # Surface common misconfigurations.
    try:
        from main import config_load_status
        out.update(config_load_status())
    except Exception as e:
        logger.debug(f"healthz: config_load_status unavailable: {e}")
    try:
        if "ocr" not in _healthz_ocr_cache:
            from ocr_util import diagnose as _ocr_diag
            _healthz_ocr_cache["ocr"] = _ocr_diag(config)
        out["ocr"] = _healthz_ocr_cache["ocr"]
    except Exception as e:
        logger.debug(f"healthz: OCR diagnose failed: {e}")
    return out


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
