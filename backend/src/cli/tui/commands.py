"""
RAISE TUI — Command Palette Provider & Ex/Slash Command Engine
=============================================================
Dispatches Ex-style commands (:), Antigravity slash commands (/),
and powers Textual's fuzzy Command Palette (Ctrl+P).
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from textual.command import CommandPalette, Hit, Hits, Provider

from src.cli.console_ui import (
    handle_assets_command,
    handle_keys_command,
    handle_mode_command,
    handle_model_command,
    handle_reranker_command,
    handle_verify_command,
    render_slash_help,
)
from src.core.telemetry_bus import get_telemetry_bus


class RaiseCommandProvider(Provider):
    """Fuzzy command provider for Textual's Ctrl+P command palette."""

    async def search(self, query: str) -> Hits:
        app = self.app
        matcher = self.matcher(query)

        commands = [
            ("Switch to Tab 1: BOOT", lambda: app.switch_tab("tab-boot"), "View boot diagnostics and pre-flight logs"),
            ("Switch to Tab 2: QUERY", lambda: app.switch_tab("tab-query"), "Interactive research query workbench"),
            ("Switch to Tab 3: DATA FLOW", lambda: app.switch_tab("tab-data-flow"), "Real-time pipeline stage waterfall"),
            ("Switch to Tab 4: BACKEND", lambda: app.switch_tab("tab-backend"), "Live FastAPI/Python unbuffered logs"),
            ("Switch to Tab 5: BROWSER", lambda: app.switch_tab("tab-browser"), "Live browser & CDP DevTools stream"),
            ("Copy Full Diagnostic Snapshot (:copy)", lambda: app.action_yank_clipboard(), "Copy forensic system debug snapshot to clipboard"),
            ("Set Mode: EXPERT (Exhaustive & Graph-Rich)", lambda: app.set_query_mode("expert"), "Set research depth to Expert"),
            ("Set Mode: FAST (Sub-second)", lambda: app.set_query_mode("fast"), "Set research depth to Fast"),
            ("Toggle Inspector Drawer (b)", lambda: app.toggle_inspector(), "Show/hide right inspection drawer"),
            ("Open Browser UI (:open-browser)", lambda: app.open_browser_action(cdp=False), "Start Vite and launch browser"),
            ("Switch to Headless Mode (/no-browser)", lambda: app.stop_frontend(), "Stop Vite and run terminal-first"),
            ("Show Active Model (/model)", lambda: app.notify(handle_model_command("")), "Inspect LLM provider and model"),
            ("Show Reranker Policy (/reranker)", lambda: app.notify(handle_reranker_command("")), "Inspect reranker policy and checkpoint"),
            ("Show Masked API Keys (/keys)", lambda: app.notify(handle_keys_command("")), "Inspect configured cloud provider keys"),
            ("Open Browser with CDP (:open-browser --cdp)", lambda: app.open_browser_action(cdp=True), "Start browser with Chrome DevTools Protocol"),
            ("Filter Logs: ALL", lambda: app.set_log_filter("ALL"), "Show all backend logs"),
            ("Filter Logs: WARN+", lambda: app.set_log_filter("WARN"), "Show warnings and errors only"),
            ("Filter Logs: ERR", lambda: app.set_log_filter("ERR"), "Show errors only"),
            ("Dump Diagnostic Bundle (:dump-debug)", lambda: app.dump_debug_bundle(), "Write debug bundle JSON"),
            ("Quit RAISE (:q)", lambda: app.exit_application(), "Graceful shutdown of all services"),
        ]

        for title, action, desc in commands:
            score = matcher.match(f"{title} {desc}")
            if score > 0:
                yield Hit(
                    score=score,
                    match_style="bold #5fd7ff",
                    title=title,
                    text=desc,
                    command=action,
                )


def parse_and_dispatch_command(
    raw_cmd: str,
    app: Any,
    on_output: Callable[[str], None],
) -> None:
    """Parses Ex commands (leading :) or slash commands (leading /)."""
    cmd = raw_cmd.strip()
    bus = get_telemetry_bus()

    # Ex-style commands
    if cmd.startswith(":"):
        action = cmd[1:].strip().lower()
        if action in ("q", "qa", "quit", "exit"):
            on_output("Initiating clean graceful shutdown...")
            app.exit_application()
        elif action == "open-browser":
            on_output("Starting Vite and launching browser...")
            app.open_browser_action(cdp=False)
        elif action in ("open-browser --cdp", "cdp"):
            on_output("Starting Vite and launching browser with CDP attached...")
            app.open_browser_action(cdp=True)
        elif action == "restart backend":
            on_output("Restarting backend service...")
            app.restart_backend()
        elif action == "restart frontend":
            on_output("Restarting frontend service...")
            app.restart_frontend()
        elif action == "stop-frontend":
            on_output("Stopping frontend service...")
            app.stop_frontend()
        elif action.startswith("filter "):
            flt = action.split(" ", 1)[1].strip().upper()
            if flt in ("ALL", "WARN", "ERR"):
                app.set_log_filter(flt)
                on_output(f"Log filter set to: {flt}")
            else:
                on_output("Usage: :filter all|warn|err")
        elif action in ("copy", "yank", "debug", "copy-debug", "dump", "diag", "snapshot"):
            from src.cli.tui.modal_engine import copy_to_clipboard
            summary = app.get_system_debug_summary()
            copy_to_clipboard(summary)
            on_output("Copied full forensic system diagnostic snapshot to clipboard! (Paste with Ctrl+V)")
        elif action.startswith("mode ") or action.startswith("set mode "):
            new_m = action.replace("set ", "").split("mode", 1)[1].strip().lower()
            if new_m in ("fast", "expert"):
                app.set_query_mode(new_m)
                on_output(f"Research query mode set to: {new_m.upper()}")
            else:
                on_output("Usage: :mode fast | :mode expert")
        elif action in ("status", "health"):
            summary = app.get_system_debug_summary()
            app.show_inspector("System Status & Diagnostics", summary)
            on_output("Displayed system status snapshot in right drawer.")
        elif action in ("docs", "list"):
            from src.cli.service_runner import get_active_documents_list
            docs = get_active_documents_list()
            doc_lines = [f"• {d.get('filename')} ({d.get('pages', 0)}p, {d.get('chunks_count', 0)} chunks)" for d in docs]
            app.show_inspector(f"Active Document Catalog ({len(docs)} files)", "\n".join(doc_lines) if doc_lines else "No documents found.")
            on_output(f"Listed {len(docs)} active documents in right drawer.")
        elif action.startswith("attach "):
            target = action.split("attach", 1)[1].strip()
            from src.cli.service_runner import get_active_documents_list
            docs = get_active_documents_list()
            matched = None
            if target.isdigit():
                idx = int(target) - 1
                if 0 <= idx < len(docs):
                    matched = docs[idx].get("filename")
            else:
                for d in docs:
                    if target.lower() in d.get("filename", "").lower():
                        matched = d.get("filename")
                        break
            if matched:
                app.focused_doc = matched
                on_output(f"Attached research focus target: '{matched}'")
            else:
                on_output(f"Document matching '{target}' not found.")
        elif action in ("detach", "attach all", "clear focus"):
            app.focused_doc = None
            on_output("Research focus target reset to ALL DOCUMENTS.")
        elif action in ("dump-debug", "export-debug"):
            bundle_path = bus.dump_debug_bundle()
            on_output(f"Diagnostic bundle written: {bundle_path}")
        elif action == "clear":
            app.clear_active_tab()
            on_output("Cleared active tab view.")
        else:
            on_output(f"Unknown command: :{action}. Press '?' or Ctrl+P for help.")
        return

    # Slash commands
    if cmd.startswith("/"):
        parts = cmd[1:].strip().split(" ", 1)
        sub = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if sub in ("help", "?"):
            on_output(render_slash_help())
        elif sub == "model":
            msg = handle_model_command(arg)
            if hasattr(app, "header") and hasattr(app.header, "refresh_status"):
                app.header.refresh_status()
            on_output(msg)
        elif sub == "reranker":
            msg = handle_reranker_command(arg)
            if hasattr(app, "header") and hasattr(app.header, "refresh_status"):
                app.header.refresh_status()
            on_output(msg)
        elif sub in ("keys", "apikey", "api_key"):
            on_output(handle_keys_command(arg))
        elif sub in ("assets", "downloads", "cache"):
            on_output(handle_assets_command())
        elif sub in ("verify", "check"):
            on_output(handle_verify_command())
        elif sub in ("no-browser", "nobrowser", "headless"):
            app.stop_frontend()
            if hasattr(app, "header"):
                app.header.browser_mode = "HEADLESS"
                app.header.refresh_status()
            on_output("🖥️  Switched to Terminal-First (--no-browser) mode.")
        elif sub in ("mode", "substrate", "profile"):
            m_val = arg.strip().lower()
            if m_val in ("fast", "expert"):
                app.set_query_mode(m_val)
            on_output(handle_mode_command(m_val, interactive=False))
        elif sub == "query":
            if arg:
                app.run_query_action(arg)
            else:
                on_output("Usage: /query <your question>")
        elif sub == "browser":
            app.open_browser_action(cdp=False)
            if hasattr(app, "header"):
                app.header.browser_mode = "LIVE"
                app.header.refresh_status()
        elif sub == "cdp":
            app.open_browser_action(cdp=True)
        elif sub in ("export-debug", "dump-debug"):
            bundle_path = bus.dump_debug_bundle()
            on_output(f"Diagnostic bundle written: {bundle_path}")
        elif sub == "clear":
            app.clear_active_tab()
        else:
            on_output(f"Unknown slash command: /{sub}. Type /help for assistance.")
        return
