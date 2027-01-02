"""Unit tests for the minimal terminal UI and dynamic runtime slash commands."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.cli import console_ui
from src.core.config import models


def test_mask_secret_never_exposes_full_key() -> None:
    assert console_ui.mask_secret("") == "missing"
    assert console_ui.mask_secret("short") == "configured (••••)"
    masked = console_ui.mask_secret("sk-proj-secret123456abcd")
    assert "abcd" in masked
    assert "secret123456" not in masked


def test_render_session_card_and_footer_use_rounded_card_without_hardcoding(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_BACKEND", models.LLM_PROVIDER)
    monkeypatch.setenv("GEMINI_MODEL", models.LLM_MODEL_NAME)
    monkeypatch.setenv("RAISE_RERANKER_POLICY", "auto")
    card = console_ui.render_session_card(
        focused_doc="report.pdf",
        browser_mode="HEADLESS",
        docs_count=6,
        cwd=tmp_path,
    )
    assert "╭" in card and "╰" in card
    assert ">_ RAISE Studio" in card
    assert models.LLM_MODEL_NAME in card
    assert "HEADLESS" in card
    assert "report.pdf" in card

    footer = console_ui.render_composer_footer(focused_doc="report.pdf", browser_mode="LIVE")
    assert "›" in footer
    assert "live" in footer


def test_handle_model_and_reranker_and_keys_commands(monkeypatch) -> None:
    monkeypatch.setenv("LLM_BACKEND", models.LLM_PROVIDER)
    monkeypatch.setenv("LLM_PROVIDER", models.LLM_PROVIDER)
    monkeypatch.setenv("RAISE_RERANKER_POLICY", "auto")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    info_out = console_ui.handle_model_command("")
    assert "Active Provider" in info_out
    expected_active_model = console_ui.get_active_runtime_summary()["model"]
    assert expected_active_model in info_out

    switch_out = console_ui.handle_model_command(f"gemini {models.GEMINI_MODEL_NAME}")
    assert f"gemini:{models.GEMINI_MODEL_NAME}" in switch_out
    assert os.getenv("LLM_BACKEND") == "gemini"

    rerank_out = console_ui.handle_reranker_command("multimodal")
    assert "policy=multimodal" in rerank_out
    assert os.getenv("RAISE_RERANKER_POLICY") == "multimodal"
    assert models.MULTIMODAL_RERANKER_MODEL_NAME in rerank_out

    key_status = console_ui.handle_keys_command("")
    assert "API Key Status" in key_status

    key_set = console_ui.handle_keys_command("openai sk-test-987654wxyz")
    assert "Updated OPENAI_API_KEY" in key_set
    assert "wxyz" in key_set
    assert "987654" not in key_set
    assert os.getenv("OPENAI_API_KEY") == "sk-test-987654wxyz"


def test_resolve_browser_flag_precedence() -> None:
    assert console_ui.resolve_browser_flag(["server.py"]) is True
    assert console_ui.resolve_browser_flag(["server.py", "--no-browser"]) is False
    assert console_ui.resolve_browser_flag(["server.py", "--no-browser", "--browser"]) is True
    assert console_ui.resolve_browser_flag(["server.py", "--browser", "--no-browser"]) is False


def test_tui_commands_dispatch_runtime_controls(monkeypatch) -> None:
    from src.cli.tui.commands import parse_and_dispatch_command

    app = MagicMock()
    app.header = MagicMock()
    outputs = []

    parse_and_dispatch_command("/keys", app, outputs.append)
    assert any("API Key Status" in msg for msg in outputs)

    parse_and_dispatch_command("/reranker text", app, outputs.append)
    assert any("policy=text" in msg for msg in outputs)
    assert app.header.refresh_status.called

    parse_and_dispatch_command("/no-browser", app, outputs.append)
    app.stop_frontend.assert_called_once()
    assert app.header.browser_mode == "HEADLESS"

    parse_and_dispatch_command("/browser", app, outputs.append)
    app.open_browser_action.assert_called_once_with(cdp=False)
    assert app.header.browser_mode == "LIVE"

    parse_and_dispatch_command("/mode expert", app, outputs.append)
    app.set_query_mode.assert_called_once_with("expert")
    assert "RAISE Terminal Slash Commands" in console_ui.render_slash_help()


def test_server_edge_preview_redacts_passwords_and_keys() -> None:
    import server

    redacted = server._redact_preview(
        "/api/system/test-connections",
        '{"neo4j_mode":"local","neo4j_password":"super-secret-pw"}',
    )
    assert redacted == "[REDACTED_SENSITIVE_PAYLOAD]"
    assert "super-secret-pw" not in redacted

    generic_secret = server._redact_preview("/api/chat", '{"api_key":"sk-live-secret"}')
    assert generic_secret == "[REDACTED_SENSITIVE_PAYLOAD]"

    normal = server._redact_preview("/api/chat", '{"query":"What is the budget?"}')
    assert normal == '{"query":"What is the budget?"}'


def test_cli_service_runner_import_is_lightweight_without_torch() -> None:
    import subprocess

    code = (
        "import sys; sys.path.insert(0, 'backend'); "
        "import src.cli.service_runner; "
        "assert 'torch' not in sys.modules and 'gliner' not in sys.modules, 'heavy ML imported eagerly'; "
        "print('LIGHTWEIGHT_OK')"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, proc.stderr
    assert "LIGHTWEIGHT_OK" in proc.stdout


def test_dynamic_command_registry_mode_assets_verify_and_bare_mode_dispatch(monkeypatch) -> None:
    from src.cli.service_runner import dispatch_repl_command
    from unittest.mock import patch

    bar = console_ui.format_dynamic_shortcut_bar()
    for spec in console_ui.COMMAND_SPECS:
        if spec.show_in_bar:
            assert f"/{spec.name}" in bar

    filtered = console_ui.filter_slash_commands("/mo")
    assert [s.name for s in filtered[:2]] == ["model", "mode"]

    # Control-center aligned /mode switches (both depth and infrastructure substrates)
    res_depth = console_ui.handle_mode_command("expert", interactive=False)
    assert "expert" in res_depth and os.getenv("RAISE_QUERY_MODE") == "expert"

    res_docker = console_ui.handle_mode_command("docker", interactive=False)
    assert "docker" in res_docker and os.getenv("RAISE_STORAGE_MODE") == "docker"
    assert os.getenv("USE_FAKEREDIS") == "false"

    res_fast_sub = console_ui.handle_mode_command("substrate fast", interactive=False)
    assert "fast" in res_fast_sub and os.getenv("USE_FAKEREDIS") == "true"

    # Bare `/mode` NEVER triggers execute_terminal_query (no HTTP WinError 10061 bug!)
    sup = MagicMock()
    with patch("src.cli.service_runner.execute_terminal_query") as mock_q, \
         patch("src.cli.console_ui.pick_option_with_arrows", return_value=None):
        should_exit, _ = dispatch_repl_command("/mode", None, sup)
        assert should_exit is False
        mock_q.assert_not_called()

    assets_out = console_ui.handle_assets_command()
    assert "Neural Pipeline Assets" in assets_out
    assert models.RERANKER_MODEL_NAME in assets_out

    verify_out = console_ui.handle_verify_command()
    assert "RAISE Verification Summary" in verify_out
