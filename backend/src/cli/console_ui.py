"""
RAISE Minimal Terminal UI, Dynamic Command Registry & Interactive Runtime Controls
==================================================================================
Provides:
  - Dynamic slash-command registry (`COMMAND_SPECS`) driving help cards, completers,
    and contextual footer bars with zero hardcoded shortcut strings.
  - Inline arrow-key (`Up`/`Down`/`Enter`/`Esc`) interactive selectors for `/mode`,
    `/model`, `/reranker`, `/assets`, and `/sessions`.
  - Live Control-Center synchronization with running FastAPI endpoints (`/api/system/*`,
    `/api/preflight`, `/api/chat/sessions`) when available, plus clean local fallback.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from src.cli.renderer import C
from src.core.config import (
    AVAILABLE_RERANKER_MODELS,
    BACKEND_DIR,
    models,
    settings,
)
from src.infrastructure.provenance import invalidate_provenance_cache

B_DIM = "\033[38;5;240m"
CARD_W = 76

PROVIDER_KEY_MAP: Dict[str, str] = {
    "gemini": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "openai": "OPENAI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "cohere": "COHERE_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "nvidia": "NVIDIA_API_KEY",
}


def _build_dynamic_query_depth_options() -> List[Tuple[str, str]]:
    """Build query depth options dynamically from active LangGraphConfig bounds."""
    return [
        ("fast", f"fast — hops<=2, top_k={settings.langgraph.default_top_k} (low-latency)"),
        ("expert", f"expert — hops={max(3, settings.langgraph.max_hops)}, multi-probe contrastive verification"),
    ]


def _build_dynamic_substrate_options() -> List[Tuple[str, str]]:
    """
    Build substrate options dynamically by inspecting actually installed local libraries,
    configured remote URIs, and live TCP socket reachability (zero static hardcoded lists).
    """
    import importlib.util
    import socket

    def _port_up(host: str, port: int) -> bool:
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return True
        except OSError:
            return False

    local_parts = [
        label
        for mod, label in (
            ("fakeredis", "FakeRedis"),
            ("networkx", "NetworkX"),
            ("sqlite3", "SQLite"),
            ("chromadb", "ChromaDB"),
        )
        if importlib.util.find_spec(mod) is not None
    ]
    opts: List[Tuple[str, str]] = [
        ("fast", f"Local In-Process ({' · '.join(local_parts) or 'memory fallback'})"),
    ]

    docker_parts: List[str] = []
    if _port_up(settings.postgres.host, int(settings.postgres.port)):
        docker_parts.append(f"PostgreSQL:{settings.postgres.port} UP")
    if _port_up("127.0.0.1", 6379):
        docker_parts.append("Redis:6379 UP")
    if _port_up("127.0.0.1", 7687):
        docker_parts.append("Neo4j:7687 UP")
    docker_status = ", ".join(docker_parts) if docker_parts else "containers standby (ports 5432/6379/7687 offline)"
    opts.append(("docker", f"Local Service Stack ({docker_status})"))

    cloud_uris = [
        name
        for name, env_key in (("Neo4j", "NEO4J_URI"), ("Postgres", "POSTGRES_URL"), ("Redis", "REDIS_URL"))
        if os.getenv(env_key, "").strip()
    ]
    cloud_status = f"configured: {', '.join(cloud_uris)}" if cloud_uris else "no remote URIs configured in env"
    opts.append(("cloud", f"Remote / Cloud URIs ({cloud_status})"))
    return opts


@dataclass(frozen=True)
class SlashCommandSpec:
    name: str
    description: str
    arg_hint: str = ""
    aliases: Tuple[str, ...] = field(default_factory=tuple)
    show_in_bar: bool = False


COMMAND_SPECS: Tuple[SlashCommandSpec, ...] = (
    SlashCommandSpec("model", "Inspect or switch active LLM provider/model", "[provider] [model]", ("models",), show_in_bar=True),
    SlashCommandSpec("reranker", "Switch reranker policy (auto|text|multimodal) or checkpoint", "[policy] [model]", ("rerank",), show_in_bar=True),
    SlashCommandSpec("mode", "Switch reasoning depth (fast|expert) or substrate (docker|cloud)", "[mode]", ("substrate", "profile"), show_in_bar=True),
    SlashCommandSpec("keys", "Inspect masked provider keys or set an API key", "[provider] [key]", ("apikey", "api_key"), show_in_bar=True),
    SlashCommandSpec("assets", "Show downloaded & cached local neural model footprints", "", ("downloads", "cache"), show_in_bar=True),
    SlashCommandSpec("verify", "Run system preflight, health, and pipeline readiness checks", "", ("check",), show_in_bar=True),
    SlashCommandSpec("browser", "Launch or open Web UI on :5173", "", ("open-browser",), show_in_bar=True),
    SlashCommandSpec("no-browser", "Switch to headless terminal-only mode", "", ("nobrowser", "headless"), show_in_bar=True),
    SlashCommandSpec("sessions", "List persisted chat sessions or resume latest", "[latest|id]", ("session",)),
    SlashCommandSpec("docs", "List indexed documents in the workspace library", "", ("list", "documents")),
    SlashCommandSpec("attach", "Scope research queries to a specific document", "<index|name>", ()),
    SlashCommandSpec("detach", "Reset scope to all workspace documents", "", ("attach all",)),
    SlashCommandSpec("status", "Render full subsystem health & telemetry snapshot", "", ("health", "info")),
    SlashCommandSpec("doctor", "Probe all HTTP API and database endpoints", "", ("diag",)),
    SlashCommandSpec("clear", "Clear terminal output and redraw session card", "", ("cls",)),
    SlashCommandSpec("help", "Show all terminal commands and keyboard shortcuts", "", ("?", "commands"), show_in_bar=True),
    SlashCommandSpec("exit", "Gracefully shut down backend and frontend services", "", ("quit", "q")),
)


def format_dynamic_shortcut_bar(*, include_tui_keys: bool = False) -> str:
    """Build the footer shortcut strip dynamically from COMMAND_SPECS."""
    cmds = " · ".join(f"/{spec.name}" for spec in COMMAND_SPECS if spec.show_in_bar)
    if include_tui_keys:
        return f"i:Insert · {cmds} · 1-5:Tabs · b:Drawer · Ctrl+P:Palette"
    return f"Up/Down:History & Menu · /:{cmds}"


def filter_slash_commands(query_prefix: str) -> List[SlashCommandSpec]:
    """Filter and rank registered slash commands for interactive popup completion."""
    needle = query_prefix.strip().lstrip("/").lower()
    if not needle:
        return list(COMMAND_SPECS)

    scored: List[Tuple[int, int, SlashCommandSpec]] = []
    for idx, spec in enumerate(COMMAND_SPECS):
        keys = [spec.name, *spec.aliases]
        if any(k == needle for k in keys):
            scored.append((0, idx, spec))
        elif any(k.startswith(needle) for k in keys):
            scored.append((1, idx, spec))
        elif any(needle in k for k in keys) or needle in spec.description.lower():
            scored.append((2, idx, spec))
    scored.sort(key=lambda row: (row[0], row[1]))
    return [row[2] for row in scored]


def build_slash_completer() -> Any:
    """Construct a prompt_toolkit Completer with interactive command descriptions."""
    try:
        from prompt_toolkit.completion import Completer, Completion
    except Exception:
        return None

    class _RaiseSlashCompleter(Completer):
        def get_completions(self, document, complete_event):
            txt = document.text_before_cursor.lstrip()
            if not txt.startswith("/"):
                return
            token = txt.split()[0]
            if " " in txt:
                return
            for spec in filter_slash_commands(token):
                usage = f"/{spec.name}"
                meta = f"{spec.arg_hint + ' — ' if spec.arg_hint else ''}{spec.description}"
                yield Completion(
                    usage,
                    start_position=-len(token),
                    display=usage,
                    display_meta=meta,
                )

    return _RaiseSlashCompleter()


def _http_get_json(path: str, timeout: float = 1.5) -> Optional[Any]:
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:8000{path}",
            headers={"User-Agent": "RAISE-CLI"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def _http_post_json(path: str, payload: Dict[str, Any], timeout: float = 2.0) -> Optional[Dict[str, Any]]:
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:8000{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "RAISE-CLI"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def pick_option_with_arrows(
    title: str,
    options: Sequence[Tuple[str, str]],
    *,
    current_value: str = "",
) -> Optional[str]:
    """
    Interactive inline arrow-key selector (Up/Down/Enter/Esc/1-9).
    Returns selected option value, or None if cancelled or non-interactive.
    """
    if not options or not sys.stdin or not sys.stdin.isatty():
        return None

    idx = 0
    for i, (val, _) in enumerate(options):
        if val == current_value:
            idx = i
            break

    def _render(selected: int, first: bool = False) -> None:
        total_lines = len(options) + 3
        if not first:
            sys.stdout.write(f"\033[{total_lines}A")
        sys.stdout.write(f"\r\033[K  {B_DIM}╭─{C.RESET} {C.TITLE}{title}{C.RESET} {C.MUTED}(Up/Down · Enter · Esc){C.RESET}\n")
        for i, (val, desc) in enumerate(options):
            mark = f"{C.ACCENT}›{C.RESET}" if i == selected else " "
            active_tag = f" {C.SUCCESS}● ACTIVE{C.RESET}" if val == current_value else ""
            style = C.WHITE if i == selected else C.MUTED
            sys.stdout.write(f"\r\033[K  {B_DIM}│{C.RESET} {mark} {style}{desc}{C.RESET}{active_tag}\n")
        sys.stdout.write(f"\r\033[K  {B_DIM}╰{'─' * 58}{C.RESET}\n")
        sys.stdout.flush()

    try:
        if os.name == "nt":
            import msvcrt

            _render(idx, first=True)
            while True:
                ch = msvcrt.getwch()
                if ch in ("\r", "\n"):
                    return options[idx][0]
                if ch in ("\x1b", "\x03"):
                    return None
                if ch in ("\xe0", "\x00"):
                    ext = msvcrt.getwch()
                    if ext == "H":  # Up
                        idx = (idx - 1) % len(options)
                        _render(idx)
                    elif ext == "P":  # Down
                        idx = (idx + 1) % len(options)
                        _render(idx)
                elif ch.isdigit() and 1 <= int(ch) <= len(options):
                    return options[int(ch) - 1][0]
        else:
            import termios
            import tty

            fd = sys.stdin.fileno()
            old_attrs = termios.tcgetattr(fd)
            _render(idx, first=True)
            try:
                tty.setraw(fd)
                while True:
                    ch = sys.stdin.read(1)
                    if ch in ("\r", "\n"):
                        return options[idx][0]
                    if ch == "\x03":
                        return None
                    if ch == "\x1b":
                        nxt = sys.stdin.read(1)
                        if nxt == "[":
                            arrow = sys.stdin.read(1)
                            if arrow == "A":
                                idx = (idx - 1) % len(options)
                                _render(idx)
                            elif arrow == "B":
                                idx = (idx + 1) % len(options)
                                _render(idx)
                        else:
                            return None
            finally:
                termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)
    except Exception:
        return None


def mask_secret(val: str) -> str:
    s = str(val or "").strip()
    if not s:
        return "missing"
    if len(s) <= 6:
        return "configured (••••)"
    return f"configured (••••{s[-4:]})"


def get_active_runtime_summary() -> Dict[str, str]:
    provider = (
        os.getenv("LLM_BACKEND")
        or os.getenv("LLM_PROVIDER")
        or models.LLM_PROVIDER
    ).strip().lower()
    model_name = (
        os.getenv("LLM_MODEL")
        or os.getenv("VLLM_MODEL_NAME")
        or models.LLM_MODEL_NAME
    ).strip()
    if provider == "gemini":
        model_name = os.getenv("GEMINI_MODEL", models.GEMINI_MODEL_NAME)
    elif provider == "groq":
        model_name = os.getenv("GROQ_MODEL", models.GROQ_MODEL_NAME)
    elif provider == "openai":
        model_name = os.getenv("OPENAI_MODEL", models.OPENAI_MODEL_NAME)
    elif provider == "deepseek":
        model_name = os.getenv("DEEPSEEK_MODEL", models.DEEPSEEK_MODEL_NAME)

    reranker_policy = os.getenv("RAISE_RERANKER_POLICY", models.RERANKER_POLICY).strip().lower()
    reranker_model = (
        os.getenv("RAISE_MULTIMODAL_RERANKER_MODEL", models.MULTIMODAL_RERANKER_MODEL_NAME)
        if reranker_policy == "multimodal"
        else os.getenv("RERANKER_MODEL", models.RERANKER_MODEL_NAME)
    )
    embedder = os.getenv("RAISE_EMBEDDING_MODEL", os.getenv("EMBEDDING_MODEL", models.EMBEDDING_MODEL_NAME))
    return {
        "provider": provider,
        "model": model_name,
        "reranker_policy": reranker_policy,
        "reranker_model": reranker_model,
        "embedding_model": embedder,
        "nli_model": os.getenv("RAISE_NLI_MODEL", models.NLI_MODEL_NAME),
        "query_mode": os.getenv("RAISE_QUERY_MODE", "fast").strip().lower(),
        "storage_mode": os.getenv("RAISE_STORAGE_MODE", os.getenv("RAISE_SUBSTRATE_MODE", "fast")).strip().lower(),
    }


def _sanitize_cwd(cwd: Optional[Path] = None) -> str:
    work_dir = str(cwd or Path.cwd())
    try:
        home_str = str(Path.home())
        work_dir = work_dir.replace(home_str, "~").replace(home_str.replace("\\", "/"), "~")
    except Exception:
        pass
    if len(work_dir) > 54:
        work_dir = "..." + work_dir[-51:]
    return work_dir


def render_session_card(
    *,
    focused_doc: Optional[str] = None,
    browser_mode: str = "LIVE",
    docs_count: int = 0,
    cwd: Optional[Path] = None,
) -> str:
    """Render a compact rounded-border session overview card."""
    info = get_active_runtime_summary()
    work_dir = _sanitize_cwd(cwd)
    scope = focused_doc if focused_doc and focused_doc != "NONE" else (
        "EMPTY DRAWER" if focused_doc == "NONE" else f"ALL DOCUMENTS ({docs_count} indexed)"
    )
    keys_ready = sum(1 for env_k in PROVIDER_KEY_MAP.values() if os.getenv(env_k, "").strip())
    lines = [
        f"  {B_DIM}╭{'─' * CARD_W}╮{C.RESET}",
        f"  {B_DIM}│{C.RESET}  {C.TITLE}>_ RAISE Studio{C.RESET} {C.MUTED}(GraphRAG Terminal · depth: {info['query_mode']} · substrate: {info['storage_mode']}){C.RESET}",
        f"  {B_DIM}│{C.RESET}",
        f"  {B_DIM}│{C.RESET}  🤖 {C.MUTED}Model:{C.RESET}      {C.WHITE}{info['provider']}:{info['model']}{C.RESET}",
        f"  {B_DIM}│{C.RESET}  🎯 {C.MUTED}Reranker:{C.RESET}   {C.WHITE}{info['reranker_model']}{C.RESET} {C.ACCENT}[policy: {info['reranker_policy']}]{C.RESET}",
        f"  {B_DIM}│{C.RESET}  📐 {C.MUTED}Embedder:{C.RESET}   {C.WHITE}{info['embedding_model']}{C.RESET}",
        f"  {B_DIM}│{C.RESET}  🌐 {C.MUTED}Browser:{C.RESET}    {C.WHITE}{browser_mode}{C.RESET}  {B_DIM}·{C.RESET}  🔑 {C.MUTED}Cloud Keys:{C.RESET} {C.NUM}{keys_ready}/{len(PROVIDER_KEY_MAP)}{C.RESET}",
        f"  {B_DIM}│{C.RESET}  📚 {C.MUTED}Scope:{C.RESET}      {C.ACCENT}{scope}{C.RESET}",
        f"  {B_DIM}│{C.RESET}  📁 {C.MUTED}Directory:{C.RESET}  {C.MUTED}{work_dir}{C.RESET}",
        f"  {B_DIM}╰{'─' * CARD_W}╯{C.RESET}",
    ]
    return "\n".join(lines)


def render_bottom_toolbar(focused_doc: Optional[str] = None, browser_mode: str = "LIVE") -> str:
    """Render a clean pinned two-line toolbar derived from live config and COMMAND_SPECS."""
    info = get_active_runtime_summary()
    scope = focused_doc if focused_doc else "all-docs"
    shortcuts = format_dynamic_shortcut_bar(include_tui_keys=False)
    return (
        f"  {C.MUTED}🤖 {info['provider']}:{info['model']} · depth:{info['query_mode']} · "
        f"substrate:{info['storage_mode']} · 🎯 {info['reranker_policy']} · 🌐 {browser_mode.lower()} · 📚 {scope}{C.RESET}\n"
        f"  {C.MUTED}{shortcuts}{C.RESET}"
    )


def render_composer_footer(focused_doc: Optional[str] = None, browser_mode: str = "LIVE") -> str:
    """Render the single-block composer header + bordered prompt prefix."""
    return f"\n{render_bottom_toolbar(focused_doc=focused_doc, browser_mode=browser_mode)}\n  {C.ACCENT}›{C.RESET} "


def _fetch_available_llm_choices() -> List[Tuple[str, str]]:
    """Collect ONLY live discovered or configured active LLM choices (never static unconfigured placeholders)."""
    choices: List[Tuple[str, str]] = []
    seen = set()

    discovered = _http_get_json("/api/system/models/discovered")
    if isinstance(discovered, dict):
        for prov, model_list in discovered.items():
            for mid in (model_list or [])[:4]:
                key = f"{prov} {mid}"
                if key not in seen:
                    seen.add(key)
                    tag = "Installed Local" if prov in ("vllm", "ollama") else "Cloud Discovered"
                    choices.append((key, f"{prov}:{mid} ({tag})"))

    if not choices:
        try:
            from src.infrastructure.llm.model_discovery import ModelDiscoveryEngine
            disc = ModelDiscoveryEngine().discover_all()
            for prov, model_list in disc.items():
                for mid in (model_list or [])[:4]:
                    key = f"{prov} {mid}"
                    if key not in seen:
                        seen.add(key)
                        choices.append((key, f"{prov}:{mid} (Live Discovered)"))
        except Exception:
            pass

    # Include currently configured active model if it has a configured key or explicit local endpoint
    active = get_active_runtime_summary()
    active_key = f"{active['provider']} {active['model']}"
    has_creds = bool(os.getenv(PROVIDER_KEY_MAP.get(active["provider"], ""), "").strip())
    has_local = bool(
        active["provider"] in ("vllm", "ollama", "local")
        and (os.getenv("VLLM_BASE_URL", "").strip() or os.getenv("OLLAMA_BASE_URL", "").strip())
    )
    if (has_creds or has_local or not choices) and active_key not in seen:
        seen.add(active_key)
        choices.insert(0, (active_key, f"{active['provider']}:{active['model']} (Active Config)"))
    return choices


def handle_model_command(arg: str = "", *, interactive: bool = False) -> str:
    """Inspect or switch active LLM provider/model dynamically (with optional arrow selector)."""
    tokens = arg.strip().split(None, 1)
    if not tokens:
        if interactive:
            info = get_active_runtime_summary()
            choices = _fetch_available_llm_choices()
            picked = pick_option_with_arrows(
                "Select Active LLM Model",
                choices[:10],
                current_value=f"{info['provider']} {info['model']}",
            )
            if picked:
                tokens = picked.split(None, 1)
        if not tokens:
            info = get_active_runtime_summary()
            choices = _fetch_available_llm_choices()
            lines = [
                f"🤖 Active Provider : {info['provider']}",
                f"   Active Model    : {info['model']}",
                "   Discovered / Configured Models:",
            ]
            for val, desc in choices[:8]:
                marker = "●" if val == f"{info['provider']} {info['model']}" else "○"
                lines.append(f"     {marker} {desc}")
            lines.append("   Usage: /model <provider> [model_name]")
            return "\n".join(lines)

    provider = tokens[0].lower().strip()
    model_override = tokens[1].strip() if len(tokens) > 1 else ""
    os.environ["LLM_BACKEND"] = provider
    os.environ["LLM_PROVIDER"] = provider
    os.environ["RAISE_LLM_PROVIDER"] = provider
    if model_override:
        os.environ["LLM_MODEL"] = model_override
        os.environ["RAISE_LLM_MODEL"] = model_override
        if provider == "vllm":
            os.environ["VLLM_MODEL_NAME"] = model_override
        elif provider == "gemini":
            os.environ["GEMINI_MODEL"] = model_override
        elif provider == "groq":
            os.environ["GROQ_MODEL"] = model_override
        elif provider == "openai":
            os.environ["OPENAI_MODEL"] = model_override
        elif provider == "ollama":
            os.environ["OLLAMA_MODEL"] = model_override

    try:
        from src.infrastructure.providers.router import ExecutionMode, get_provider_router
        router = get_provider_router()
        if provider in ("vllm", "ollama", "local"):
            router.set_mode(ExecutionMode.LOCAL_ONLY, preferred_provider=provider)
        else:
            router.set_mode(ExecutionMode.CLOUD_ALLOWED, preferred_provider=provider)
    except Exception:
        pass

    _http_post_json(
        "/api/system/routing",
        {"primary_provider": provider},
    )
    invalidate_provenance_cache()
    info = get_active_runtime_summary()
    return f"✅ Switched LLM routing -> {info['provider']}:{info['model']}"


def _model_cache_status(repo_id: str) -> str:
    try:
        from src.features.system.preflight_service import format_byte_size, get_hf_model_disk_footprint
        sz = get_hf_model_disk_footprint(repo_id)
        if sz > 0:
            return f"Cached ({format_byte_size(sz)})"
    except Exception:
        pass
    return "Requires Download"


def handle_reranker_command(arg: str = "", *, interactive: bool = False) -> str:
    """Inspect or switch reranker policy (`auto|text|multimodal`) or checkpoint dynamically."""
    tokens = arg.strip().split()
    if not tokens:
        if interactive:
            info = get_active_runtime_summary()
            opts = [
                ("auto", f"auto — Text ({models.RERANKER_MODEL_NAME}) + Vision ({models.MULTIMODAL_RERANKER_MODEL_NAME}) when images/charts present"),
                ("text", f"text — Force text CrossEncoder ({models.RERANKER_MODEL_NAME})"),
                ("multimodal", f"multimodal — Force Vision-Language ({models.MULTIMODAL_RERANKER_MODEL_NAME})"),
            ]
            picked = pick_option_with_arrows("Select Reranker Policy", opts, current_value=info["reranker_policy"])
            if picked:
                tokens = [picked]
        if not tokens:
            info = get_active_runtime_summary()
            aliases = ", ".join(sorted(set(AVAILABLE_RERANKER_MODELS.keys()))[:6])
            return (
                f"🎯 Reranker Policy : {info['reranker_policy']} (auto switches to multimodal on visual/pasted-image queries)\n"
                f"   Active Model    : {info['reranker_model']}\n"
                f"   Text Default    : {models.RERANKER_MODEL_NAME} [{_model_cache_status(models.RERANKER_MODEL_NAME)}]\n"
                f"   Vision Default  : {models.MULTIMODAL_RERANKER_MODEL_NAME} [{_model_cache_status(models.MULTIMODAL_RERANKER_MODEL_NAME)}]\n"
                f"   Aliases         : {aliases}\n"
                f"   Usage           : /reranker <auto|text|multimodal> [model_alias_or_id]"
            )

    policy_or_model = tokens[0].strip()
    extra_model = tokens[1].strip() if len(tokens) > 1 else ""
    if policy_or_model.lower() in ("auto", "text", "multimodal"):
        os.environ["RAISE_RERANKER_POLICY"] = policy_or_model.lower()
        target_model = extra_model
    else:
        target_model = policy_or_model

    if target_model:
        resolved = AVAILABLE_RERANKER_MODELS.get(target_model, target_model)
        if os.getenv("RAISE_RERANKER_POLICY", models.RERANKER_POLICY).lower() == "multimodal" or models.MULTIMODAL_RERANKER_KEYWORD in resolved.lower():
            os.environ["RAISE_MULTIMODAL_RERANKER_MODEL"] = resolved
        else:
            os.environ["RERANKER_MODEL"] = resolved

    _http_post_json(
        "/api/system/config",
        {
            "reranker_policy": os.getenv("RAISE_RERANKER_POLICY", models.RERANKER_POLICY),
            "reranker_model": os.getenv("RERANKER_MODEL", models.RERANKER_MODEL_NAME),
        },
    )
    invalidate_provenance_cache()
    info = get_active_runtime_summary()
    return f"✅ Reranker updated -> policy={info['reranker_policy']}, model={info['reranker_model']}"


def handle_mode_command(arg: str = "", *, interactive: bool = False) -> str:
    """
    Inspect or switch BOTH Query Depth ('fast' | 'expert') and Infrastructure
    Substrate Profile ('fast' | 'docker' | 'cloud') detected dynamically from host state.
    """
    raw = arg.strip().lower()
    depth_opts = _build_dynamic_query_depth_options()
    sub_opts = _build_dynamic_substrate_options()

    if not raw and interactive:
        info = get_active_runtime_summary()
        combined = [
            (f"depth:{k}", f"[Depth]     {desc}") for k, desc in depth_opts
        ] + [
            (f"substrate:{k}", f"[Substrate] {k} — {desc}") for k, desc in sub_opts
        ]
        picked = pick_option_with_arrows(
            "Select Execution Depth or Storage Substrate",
            combined,
            current_value=f"depth:{info['query_mode']}",
        )
        if picked:
            raw = picked

    if not raw:
        info = get_active_runtime_summary()
        lines = [
            "⚡ RAISE Execution & Substrate Modes (Live Environment Inspection):",
            f"   Active Query Depth : {info['query_mode']}  (fast | expert)",
            f"   Active Substrate   : {info['storage_mode']}",
            "   Options:",
        ]
        for k, desc in depth_opts:
            m = "●" if info["query_mode"] == k else "○"
            lines.append(f"     {m} depth={desc}")
        for k, desc in sub_opts:
            m = "●" if info["storage_mode"] == k else "○"
            lines.append(f"     {m} sub={k:<7} {desc}")
        lines.append("   Usage: /mode <fast|expert> | /mode substrate <fast|docker|cloud>")
        return "\n".join(lines)

    # Parse direct inputs cleanly
    tokens = raw.replace(":", " ").split()
    if tokens[0] == "substrate" and len(tokens) > 1:
        sub_val = tokens[1]
        kind = "substrate"
    elif tokens[0] == "depth" and len(tokens) > 1:
        sub_val = tokens[1]
        kind = "depth"
    elif tokens[0] in ("docker", "cloud", "local"):
        sub_val = "fast" if tokens[0] == "local" else tokens[0]
        kind = "substrate"
    elif tokens[0] in ("fast", "expert", "balanced"):
        sub_val = "fast" if tokens[0] == "balanced" else tokens[0]
        kind = "depth"
    else:
        return "❌ Unknown mode. Use `/mode fast|expert` or `/mode substrate fast|docker|cloud`."

    if kind == "depth":
        if sub_val not in ("fast", "expert"):
            return "❌ Query depth must be `fast` or `expert`."
        os.environ["RAISE_QUERY_MODE"] = sub_val
        return f"✅ Query reasoning depth set to `{sub_val}`."

    if sub_val not in ("fast", "docker", "cloud"):
        return "❌ Substrate profile must be `fast`, `docker`, or `cloud`."
    os.environ["RAISE_STORAGE_MODE"] = sub_val
    os.environ["RAISE_SUBSTRATE_MODE"] = sub_val
    os.environ["USE_FAKEREDIS"] = "true" if sub_val == "fast" else "false"
    _http_post_json("/api/system/config", {"storage_mode": sub_val})
    return f"✅ Storage substrate switched to `{sub_val}` mode (synced with backend config)."


def handle_assets_command() -> str:
    """Report real cached vs missing neural model footprints dynamically."""
    live_assets = _http_get_json("/api/system/preflight-assets")
    lines = ["📦 Neural Pipeline Assets (Local Disk & Hugging Face Cache):"]
    if isinstance(live_assets, dict) and isinstance(live_assets.get("assets"), list):
        for item in live_assets["assets"]:
            cached = bool(item.get("cached"))
            badge = "✓ CACHED" if cached else "⬇ MISSING"
            fp = item.get("footprint") or item.get("size") or ""
            lines.append(f"   • {badge:<10} {item.get('name') or item.get('id')} ({item.get('id')}) {fp}")
        if live_assets.get("total_footprint"):
            lines.append(f"   Total Local Cache: {live_assets['total_footprint']}")
        return "\n".join(lines)

    tracked = [
        ("Dense Embedding", models.EMBEDDING_MODEL_NAME),
        ("Text Reranker", models.RERANKER_MODEL_NAME),
        ("Vision Reranker", models.MULTIMODAL_RERANKER_MODEL_NAME),
        ("NLI Verifier", models.NLI_MODEL_NAME),
        ("Entity NER", models.GLINER_MODEL_NAME),
    ]
    for role, repo in tracked:
        lines.append(f"   • {role:<16}: {repo} [{_model_cache_status(repo)}]")
    return "\n".join(lines)


def handle_verify_command() -> str:
    """Run RAISE preflight, health, and endpoint readiness checks."""
    from src.core.preflight import run_preflight

    report = run_preflight(check_models=True, check_storage=True, check_dependencies=True)
    lines = [f"🩺 RAISE Verification Summary (preflight ok={report.ok}):"]
    for chk in report.checks:
        icon = "✓" if chk.status == "pass" else ("▲" if chk.status == "warn" else "✕")
        lines.append(f"   {icon} {chk.name:<18}: {chk.detail}")
    live_pre = _http_get_json("/api/preflight")
    live_ready = _http_get_json("/api/ready")
    lines.append(f"   • API /api/preflight : {'HTTP 200 OK' if isinstance(live_pre, dict) and live_pre.get('ok') else 'Offline / Degraded'}")
    lines.append(f"   • API /api/ready     : {live_ready.get('status') if isinstance(live_ready, dict) else 'Offline / Warming'}")
    return "\n".join(lines)


def handle_keys_command(arg: str = "") -> str:
    """Display masked provider API key statuses or update a key for the session."""
    tokens = arg.strip().split(None, 2)
    if not tokens:
        lines = ["🔑 API Key Status (masked):"]
        for prov, env_var in PROVIDER_KEY_MAP.items():
            lines.append(f"   • {prov:<11} ({env_var:<20}) : {mask_secret(os.getenv(env_var, ''))}")
        lines.append("   Usage: /apikey <provider> <api_key> [--save]")
        return "\n".join(lines)

    prov = tokens[0].lower().strip()
    if prov not in PROVIDER_KEY_MAP:
        return f"❌ Unknown provider '{prov}'. Supported: {', '.join(sorted(PROVIDER_KEY_MAP.keys()))}"
    if len(tokens) < 2:
        env_var = PROVIDER_KEY_MAP[prov]
        return f"🔑 {prov} ({env_var}): {mask_secret(os.getenv(env_var, ''))}"

    key_val = tokens[1].strip()
    save_env = "--save" in tokens[2:] if len(tokens) > 2 else False
    env_var = PROVIDER_KEY_MAP[prov]
    os.environ[env_var] = key_val

    try:
        from src.infrastructure.providers.router import get_provider_router
        router = get_provider_router()
        if hasattr(router, "refresh_providers"):
            router.refresh_providers()
    except Exception:
        pass

    saved_note = ""
    if save_env:
        env_file = BACKEND_DIR.parent / ".env"
        if not env_file.exists():
            env_file = BACKEND_DIR / ".env"
        try:
            existing = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []
            updated = []
            replaced = False
            for line in existing:
                if line.strip().startswith(f"{env_var}="):
                    updated.append(f"{env_var}={key_val}")
                    replaced = True
                else:
                    updated.append(line)
            if not replaced:
                updated.append(f"{env_var}={key_val}")
            env_file.write_text("\n".join(updated) + "\n", encoding="utf-8")
            saved_note = f" (persisted to {env_file.name})"
        except Exception as exc:
            saved_note = f" (session only; .env write notice: {exc})"

    invalidate_provenance_cache()
    return f"✅ Updated {env_var}: {mask_secret(key_val)}{saved_note}"


def resolve_browser_flag(argv: Optional[List[str]] = None) -> bool:
    """
    Resolve `--browser` vs `--no-browser` CLI flags cleanly.
    Returns True when browser UI should launch, False when headless (`--no-browser`).
    """
    args = argv if argv is not None else sys.argv
    for tok in reversed(args):
        if tok in ("--no-browser", "-nb", "--nobrowser"):
            return False
        if tok in ("--browser", "-b"):
            return True
    return True


def render_slash_help() -> str:
    """Render dynamic slash-command help card directly from COMMAND_SPECS."""
    lines = [
        f"  {B_DIM}╭{'─' * CARD_W}╮{C.RESET}",
        f"  {B_DIM}│{C.RESET}  📖 {C.TITLE}RAISE Terminal Slash Commands{C.RESET}",
        f"  {B_DIM}├{'─' * CARD_W}┤{C.RESET}",
    ]
    for spec in COMMAND_SPECS:
        usage = f"/{spec.name}" + (f" {spec.arg_hint}" if spec.arg_hint else "")
        lines.append(f"  {B_DIM}│{C.RESET}  {C.ACCENT}{usage:<30}{C.RESET} {C.MUTED}{spec.description}{C.RESET}")
    lines.append(f"  {B_DIM}╰{'─' * CARD_W}╯{C.RESET}")
    return "\n".join(lines)
