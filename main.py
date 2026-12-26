"""
main.py — Entry point for the OS Screen Observer.

Usage
─────
  # Auto — the default. Detects the launch environment:
  #   • TTY (interactive terminal) → runs as `inspect` so the VLM picker
  #     and Ollama auto-pull can prompt, and so the MCP server isn't left
  #     blocked reading from your keyboard.
  #   • Non-TTY (Claude Desktop pipes us, CI, headless service) → runs as
  #     `both`, exposing MCP on stdio and the web inspector at :5001.
  python main.py

  # Force a specific mode (overrides the auto detection)
  python main.py --mode both
  python main.py --mode inspect

  # MCP stdio only (useful when launched by Claude Desktop)
  python main.py --mode mcp

  # Force mock adapter (no OS access required; safe in any environment)
  python main.py --mock

  # Custom config and port
  python main.py --config /path/to/config.json --port 5002

Threading model
───────────────
  "both" mode:   Flask runs on a background daemon thread (port 5001).
                 The MCP server runs on the main thread reading stdin/stdout.
                 Both share the same ScreenObserver, ASCIIRenderer, and
                 DescriptionGenerator instances (the observer layer is
                 stateless between calls, so no locking is needed).

  "inspect" mode: Flask runs on the main thread; no MCP server.

  "mcp" mode:    MCP server runs on the main thread; no Flask server.

ALL logging is directed to stderr so that the MCP framing on stdout is
never polluted regardless of mode.
"""

import argparse
import json
import logging
import os
import sys
import threading
import traceback


# ─────────────────────────────────────────────────────────────────────────────
# Configuration
# ─────────────────────────────────────────────────────────────────────────────

_DEFAULT_CONFIG = {
    # Loopback by default: every route takes the service key, so it must not
    # be reachable from the network unless the operator explicitly opts in
    # via --host / web_ui.host (e.g. 0.0.0.0 for Docker deployments).
    "web_ui":  {"host": "127.0.0.1", "port": 5001, "debug": False,
                "cors_origins": []},
    "mcp":     {"server_name": "os-screen-observer", "version": "0.1.0"},
    "ocr":     {"enabled": True, "tesseract_cmd": None, "min_confidence": 30},
    "vlm":     {"enabled": False,
                "base_url": "http://localhost:3000",
                "api_key":  None,
                "model":    None,
                "max_tokens": 1500},
    "ascii_sketch": {"grid_width": 110, "grid_height": 38, "unicode_box": True},
    "tree":    {"max_depth": 8, "default_depth": 5, "cache_ttl_s": 2.0,
                "strategy": "merged", "sparse_threshold": 5},
    "logging": {"level": "INFO"},
    "mock":    False,
    "platform": "auto",
}


_CONFIG_LOAD_ERROR: str = ""
_CONFIG_PATH_USED: str = ""


def _bootstrap_config_from_example(path: str) -> None:
    """When *path* does not exist, copy the bundled config.json.example
    sibling into place so first-run users get a working file they can
    edit. config.json is gitignored; the example is the source of truth
    for keys & defaults. Silently no-ops if the example is missing too
    (load_config will then fall back to built-in defaults)."""
    if os.path.exists(path):
        return
    example = os.path.join(os.path.dirname(os.path.abspath(path)),
                           "config.json.example")
    if not os.path.exists(example):
        # Also try alongside this script — useful when --config points
        # somewhere outside the repo.
        example = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "config.json.example")
    if not os.path.exists(example):
        return
    try:
        import shutil
        shutil.copyfile(example, path)
        print(f"[main:load_config] {path!r} not found; seeded from "
              f"{example!r}.  Edit it to customize OCR/VLM/sketch settings.",
              file=sys.stderr)
    except Exception as e:
        print(f"[main:load_config] could not seed {path!r} from "
              f"{example!r}: {e}", file=sys.stderr)


def load_config(path: str) -> dict:
    global _CONFIG_LOAD_ERROR, _CONFIG_PATH_USED
    _CONFIG_LOAD_ERROR = ""
    _CONFIG_PATH_USED = path
    _bootstrap_config_from_example(path)
    try:
        # Pin UTF-8 — the bundled example contains non-ASCII (box-drawing
        # and role-glyph characters in inline doc strings) that would
        # otherwise fail to decode under Windows's cp1252 default.
        with open(path, encoding="utf-8") as f:
            raw = f.read()
        try:
            cfg = json.loads(raw)
        except json.JSONDecodeError as e:
            hint = ""
            if "Invalid \\escape" in str(e):
                hint = (
                    "  HINT: JSON requires backslashes inside strings to be "
                    "escaped.  On Windows, write the path with double "
                    "backslashes ('c:\\\\program files\\\\tesseract-ocr\\\\"
                    "tesseract.exe') or forward slashes "
                    "('c:/program files/tesseract-ocr/tesseract.exe')."
                )
            msg = f"config.json parse error: {e}.{hint}"
            _CONFIG_LOAD_ERROR = msg
            print(f"\n[main:load_config] {msg}\n", file=sys.stderr)
            return dict(_DEFAULT_CONFIG)
        # Deep-merge with defaults so missing keys are always present
        merged: dict = dict(_DEFAULT_CONFIG)
        for k, v in cfg.items():
            base = merged.get(k)
            if isinstance(v, dict) and isinstance(base, dict):
                merged[k] = {**base, **v}
            else:
                merged[k] = v
        return merged
    except FileNotFoundError:
        msg = f"Config not found at {path!r}; using built-in defaults"
        _CONFIG_LOAD_ERROR = msg
        print(f"[main:load_config] {msg}", file=sys.stderr)
        return dict(_DEFAULT_CONFIG)
    except Exception as e:
        _CONFIG_LOAD_ERROR = f"{type(e).__name__}: {e}"
        print(f"[main:load_config] {e}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        return dict(_DEFAULT_CONFIG)


def config_load_status() -> dict:
    """Reported by /api/healthz so misconfigurations are obvious."""
    return {"config_path": _CONFIG_PATH_USED,
            "config_error": _CONFIG_LOAD_ERROR or None}


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def bind_warning(host: str) -> "str | None":
    """Return a prominent warning banner when *host* exposes the HTTP API
    beyond loopback, or None for loopback binds.

    Every route takes the service key (README "Service key"), so this is not an
    unauthenticated surface; a non-loopback bind is still an explicit operator
    opt-in (Docker, isolated test VMs) and deserves a loud notice.
    """
    if (host or "").strip().lower() in _LOOPBACK_HOSTS:
        return None
    return (
        "╔══════════════════════════════════════════════════════════════════════╗\n"
        "║  SECURITY WARNING:                                                    ║\n"
        "║  action API exposed to the network (key still required)              ║\n"
        f"║  web_ui.host = {host!r:<54s} ║\n"
        "║  A caller who holds the service key and can reach this port can      ║\n"
        "║  observe the screen and inject clicks/keystrokes via /api/action.    ║\n"
        "║  Only use a non-loopback bind inside an isolated container/VM or     ║\n"
        "║  behind a firewall or authenticating reverse proxy.                  ║\n"
        "╚══════════════════════════════════════════════════════════════════════╝"
    )


def setup_logging(config: dict) -> None:
    level_name = config.get("logging", {}).get("level", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level   = level,
        format  = "%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt = "%H:%M:%S",
        stream  = sys.stderr,   # ← critical: never pollute MCP stdout
    )


# ─────────────────────────────────────────────────────────────────────────────
# Argument parsing
# ─────────────────────────────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog        = "screen_observer",
        description = "OS Screen Observer: MCP server + web inspection UI.",
        formatter_class = argparse.RawDescriptionHelpFormatter,
        epilog = """
examples:
  python main.py                          # auto-detect (TTY → inspect, pipe → both)
  python main.py --mode both              # MCP stdio + web UI
  python main.py --mode inspect           # web UI only
  python main.py --mode mcp               # MCP stdio only
  python main.py --mock                   # mock data (no OS access needed)
  python main.py --mock --port 8080
        """,
    )
    p.add_argument("--mode",
                   choices=["auto", "mcp", "inspect", "both"], default="auto",
                   help="Run mode (default: auto — picks 'inspect' when stdin is a "
                        "TTY so interactive VLM setup can run, else 'both' so "
                        "MCP framing works on stdio)")
    p.add_argument("--config", default="config.json",
                   help="Path to JSON config file (default: config.json)")
    p.add_argument("--mock",   action="store_true",
                   help="Force mock adapter — no real OS access required")
    p.add_argument("--port",   type=int,
                   help="Override web UI port from config")
    p.add_argument("--host",
                   help="Override web UI bind host from config")
    p.add_argument("--scenario",
                   help="Load a YAML scenario file (requires --mock)")
    p.add_argument("--max-actions", type=int,
                   help="Cap total input actions; further actions return BudgetExceeded")
    p.add_argument("--max-screenshots", type=int,
                   help="Cap total screenshot captures")
    p.add_argument("--max-vlm-tokens", type=int,
                   help="Cap total VLM tokens")
    p.add_argument("--max-session-seconds", type=int,
                   help="Cap session wall-clock seconds")
    p.add_argument("--actions-per-minute", type=int,
                   help="Sliding-window actions per minute limit")
    return p


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

def main() -> None:
    args   = build_parser().parse_args()
    config = load_config(args.config)

    # Command-line overrides
    if args.mock:
        config["mock"] = True
    if args.port:
        config["web_ui"]["port"] = args.port
    if args.host:
        config["web_ui"]["host"] = args.host

    setup_logging(config)
    logger = logging.getLogger("main")

    # ── Auto-mode resolution ────────────────────────────────────────────────
    # The legacy three modes (mcp/inspect/both) each have a failure mode if
    # run in the wrong environment:
    #
    #   • `both` from a TTY    → MCP server blocks reading framing bytes
    #                            from a keyboard nobody types on, and the
    #                            VLM picker is suppressed because stdin
    #                            "belongs" to MCP.
    #   • `inspect` from a pipe → an MCP client (Claude Desktop) waiting
    #                            on stdout never sees a framed message.
    #
    # `auto` notifies the user, picks the right concrete mode for the
    # actual launch environment, and stays out of the way for users who
    # passed --mode explicitly.
    if args.mode == "auto":
        if sys.stdin.isatty():
            args.mode = "inspect"
            print("[screen_observer] auto-mode → 'inspect' "
                  "(TTY detected; MCP needs a piped framing channel, "
                  "so it would block here — falling back gracefully)",
                  file=sys.stderr)
        else:
            args.mode = "both"
            print("[screen_observer] auto-mode → 'both' "
                  "(no TTY; assuming an MCP client is on stdio; "
                  "interactive VLM setup will be skipped)",
                  file=sys.stderr)

    # ── VLM model setup ──────────────────────────────────────────────────────
    # In `inspect` mode stdin is free, so we can prompt the operator to pick
    # a model and persist the choice. In `mcp`/`both` mode stdin is owned by
    # the MCP framing channel, so we must not prompt; VLM is silently
    # disabled for the run if no model is configured.
    try:
        from vlm_setup import ensure_vlm_model
        ensure_vlm_model(
            config, args.config,
            interactive_ok=(args.mode == "inspect"),
        )
    except Exception as e:
        logger.warning(f"[main] VLM setup skipped: {e}")

    # ── Ollama model pull ────────────────────────────────────────────────────
    # Only runs in inspect mode (where stdin is a TTY). Asks once how the
    # Ollama CLI should be invoked (native, Docker, custom), then checks
    # which configured model slots are locally available and pulls any that
    # are missing, streaming pull progress to stderr.
    try:
        from ollama_setup import ensure_models
        ensure_models(
            config, args.config,
            interactive_ok=(args.mode == "inspect"),
        )
    except Exception as e:
        logger.warning(f"[main] Ollama model setup skipped: {e}")

    # ── Lazy imports (so logging is configured before module-level init runs)
    try:
        from observer     import ScreenObserver
        from ascii_renderer import ASCIIRenderer
        from description  import DescriptionGenerator
    except Exception as e:
        print(f"[main] Fatal import error: {e}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)

    # ── Shared instances ─────────────────────────────────────────────────────
    try:
        observer  = ScreenObserver(config)
        renderer  = ASCIIRenderer(config)
        describer = DescriptionGenerator(config)
    except Exception as e:
        print(f"[main] Failed to initialize observer: {e}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)

    adapter_type = "MOCK" if observer.is_mock else "LIVE"
    logger.info(f"[main] Observer ready (adapter: {adapter_type})")

    # ── Scenario (mock-only) ────────────────────────────────────────────────
    if args.scenario:
        if not observer.is_mock:
            print("[main] --scenario requires --mock; ignoring", file=sys.stderr)
        else:
            try:
                import scenarios as _scn
                sc = _scn.load(args.scenario)
                _scn.attach_to_observer(sc, observer)
                logger.info(f"[main] Scenario loaded: {sc.name} (state={sc.current_state})")
            except Exception as e:
                print(f"[main] Failed to load scenario: {e}", file=sys.stderr)
                traceback.print_exc(file=sys.stderr)
                sys.exit(1)

    # ── Budget configuration (P5) ───────────────────────────────────────────
    try:
        from budgets import BudgetStore
        from session import get_session
        bs = BudgetStore.from_args(args)
        if bs is not None:
            get_session().budgets = bs
            logger.info(f"[main] Budgets configured: {bs.summary()}")
    except Exception as e:
        logger.warning(f"[main] Budget setup skipped: {e}")

    # ── Redaction (P5) ──────────────────────────────────────────────────────
    try:
        from redaction import Redactor
        from session import get_session as _gs
        red = Redactor(config)
        if red.is_active():
            _gs().redactor = red
            logger.info(f"[main] Redaction active: {red.status()}")
    except Exception as e:
        logger.warning(f"[main] Redaction setup skipped: {e}")

    # ── Audit log (P5) ──────────────────────────────────────────────────────
    try:
        from audit import AuditLogger
        from session import get_session as _gs2
        au = AuditLogger.from_config(config)
        if au is not None:
            _gs2().auditor = au
            logger.info(f"[main] Audit log → {au.path}")
    except Exception as e:
        logger.warning(f"[main] Audit setup skipped: {e}")

    # ── Web inspector ────────────────────────────────────────────────────────
    if args.mode in ("inspect", "both"):
        from web_inspector import create_web_app

        host = config["web_ui"]["host"]
        port = config["web_ui"]["port"]

        warning = bind_warning(host)
        if warning:
            print(warning, file=sys.stderr)
            logger.warning(
                "[main] action API exposed to the network (key still required) "
                f"(web_ui.host={host!r}); this is an explicit opt-in — see "
                "README 'Security & Network Bind Defaults'"
            )

        app  = create_web_app(observer, renderer, describer, config)

        def _run_flask():
            try:
                # use_reloader=False is essential — reloader spawns a child process
                # that would conflict with the MCP stdio setup on the main thread.
                app.run(host=host, port=port, debug=False, use_reloader=False)
            except Exception as e:
                print(f"[main:flask_thread] {e}", file=sys.stderr)
                traceback.print_exc(file=sys.stderr)

        flask_thread = threading.Thread(target=_run_flask, daemon=True, name="web-inspector")
        flask_thread.start()

        # The one-time sign-in link for the bundled page, on stderr: stdout is
        # the MCP channel, and the link is a secret that does not belong in a log.
        from web_inspector.auth import startup_signin_notice
        bind = str(host).strip("[]")
        hostpart = "localhost" if bind in ("127.0.0.1", "::1", "0.0.0.0") else bind
        startup_signin_notice(f"http://{hostpart}:{port}/")

        if args.mode == "inspect":
            # In inspect-only mode the Flask thread is all there is; join it
            # so the process doesn't exit immediately.
            try:
                flask_thread.join()
            except KeyboardInterrupt:
                print("\n[screen_observer] Shutting down.", file=sys.stderr)
            return

    # ── MCP stdio server (runs on main thread) ───────────────────────────────
    if args.mode in ("mcp", "both"):
        from mcp_server import MCPServer

        server = MCPServer(observer, renderer, describer, config)
        try:
            server.run()
        except KeyboardInterrupt:
            print("\n[screen_observer] MCP server stopped.", file=sys.stderr)
        except Exception as e:
            print(f"[main:mcp_server] {e}", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
            sys.exit(1)


if __name__ == "__main__":
    main()
