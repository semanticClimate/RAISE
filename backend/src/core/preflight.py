"""
RAISE Production & Test Readiness Preflight Validator
===================================================
Verifies configuration integrity, writable storage directories, dependency
availability, and zero-hardcoding invariants before running ingestion,
inference, or automated test/evaluation pipelines.
"""

from __future__ import annotations

import importlib
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

from src.core import config

# Cloud API keys and sensitive runtime secrets that should be scrubbed before
# spawning unprivileged evaluation/sandbox subprocesses.
SCRUB_ENV: frozenset[str] = frozenset({
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENAI_API_KEY",
    "GROQ_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENROUTER_API_KEY",
    "ANTHROPIC_API_KEY",
    "COHERE_API_KEY",
    "MISTRAL_API_KEY",
    "NVIDIA_API_KEY",
    "HF_TOKEN",
    "HUGGINGFACEHUB_API_TOKEN",
    "NEO4J_PASSWORD",
    "POSTGRES_PASSWORD",
    "REDIS_PASSWORD",
    "SECRET_KEY",
    "JWT_SECRET_KEY",
})


def scrubbed_subprocess_env(
    extra_env: Optional[Mapping[str, str]] = None,
    *,
    base_env: Optional[Mapping[str, str]] = None,
    allow_keys: Optional[Iterable[str]] = None,
) -> Dict[str, str]:
    """
    Build a subprocess environment with sensitive cloud/database secrets stripped
    by default, preserving only explicitly allowed keys and explicit overrides.
    """
    allowed = set(allow_keys or ())
    source = base_env if base_env is not None else os.environ
    cleaned: Dict[str, str] = {
        k: str(v)
        for k, v in source.items()
        if (k not in SCRUB_ENV) or (k in allowed)
    }
    if extra_env:
        for k, v in extra_env.items():
            cleaned[str(k)] = str(v)
    return cleaned


class PreflightError(RuntimeError):
    """Raised when mandatory runtime or configuration prerequisites fail."""


@dataclass
class PreflightCheckItem:
    name: str
    status: str  # "pass" | "warn" | "fail"
    detail: str
    remediation: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "detail": self.detail,
            "remediation": self.remediation,
        }


@dataclass
class PreflightReport:
    checks: List[PreflightCheckItem] = field(default_factory=list)

    @property
    def errors(self) -> List[str]:
        return [
            f"{c.name}: {c.detail}" + (f" ({c.remediation})" if c.remediation else "")
            for c in self.checks
            if c.status == "fail"
        ]

    @property
    def warnings(self) -> List[str]:
        return [
            f"{c.name}: {c.detail}" + (f" ({c.remediation})" if c.remediation else "")
            for c in self.checks
            if c.status == "warn"
        ]

    @property
    def ok(self) -> bool:
        return not any(c.status == "fail" for c in self.checks)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "errors": self.errors,
            "warnings": self.warnings,
            "checks": [c.to_dict() for c in self.checks],
        }


def _check_writable_dir(path: Path) -> Optional[str]:
    """Ensure directory exists and is writable via an atomic probe file."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=str(path), prefix=".preflight_", delete=True) as tmp:
            tmp.write(b"ok")
            tmp.flush()
        return None
    except OSError as exc:
        return f"Directory '{path}' is not writable: {exc}"


def _probe_module(mod_name: str) -> bool:
    try:
        importlib.import_module(mod_name)
        return True
    except Exception:
        return False


def run_preflight(
    *,
    check_models: bool = True,
    check_storage: bool = True,
    check_dependencies: bool = True,
    check_corpus_dir: Optional[Path | str] = None,
) -> PreflightReport:
    """
    Execute fast, deterministic readiness checks for production and test runs.
    """
    report = PreflightReport()

    if check_models:
        m = config.models
        required_attrs = (
            ("LLM_PROVIDER", m.LLM_PROVIDER),
            ("LLM_MODEL_NAME", m.LLM_MODEL_NAME),
            ("EMBEDDING_MODEL_NAME", m.EMBEDDING_MODEL_NAME),
            ("RERANKER_MODEL_NAME", m.RERANKER_MODEL_NAME),
            ("NLI_MODEL_NAME", m.NLI_MODEL_NAME),
            ("GLINER_MODEL_NAME", m.GLINER_MODEL_NAME),
        )
        missing = [k for k, v in required_attrs if not str(v or "").strip()]
        if missing:
            report.checks.append(
                PreflightCheckItem(
                    name="model_config",
                    status="fail",
                    detail=f"Missing ModelConfig fields: {', '.join(missing)}",
                    remediation="Define defaults in src/core/config.py or environment variables.",
                )
            )
        else:
            local_emb = config.resolve_local_model_path(m.EMBEDDING_MODEL_NAME)
            is_local = Path(local_emb).is_dir()
            report.checks.append(
                PreflightCheckItem(
                    name="model_config",
                    status="pass",
                    detail=(
                        f"provider={m.LLM_PROVIDER}, embedder={m.EMBEDDING_MODEL_NAME} "
                        f"({'local_cached' if is_local else 'remote_or_lazy'}), "
                        f"reranker_policy={m.RERANKER_POLICY}"
                    ),
                )
            )

    if check_storage:
        storage_targets = {
            "data_dir": config.DATA_DIR,
            "documents_dir": config.DOCUMENTS_DIR,
            "processed_dir": config.PROCESSED_DIR,
            "chunks_dir": config.CHUNKS_DIR,
            "graph_dir": config.GRAPH_DIR,
            "runtime_dir": config.RUNTIME_DIR,
            "vector_db_dir": config.VECTOR_DB_DIR,
        }
        failures = []
        for label, p in storage_targets.items():
            err = _check_writable_dir(p)
            if err:
                failures.append(f"{label}: {err}")
        if failures:
            report.checks.append(
                PreflightCheckItem(
                    name="storage_paths",
                    status="fail",
                    detail="; ".join(failures),
                    remediation="Check filesystem permissions or RAISE_DATA_DIR.",
                )
            )
        else:
            report.checks.append(
                PreflightCheckItem(
                    name="storage_paths",
                    status="pass",
                    detail=f"All {len(storage_targets)} data/runtime directories writable under {config.DATA_DIR}",
                )
            )

    if check_dependencies:
        core_mods = {
            "pymupdf": True,
            "chromadb": True,
            "fastapi": True,
            "pydantic": True,
            "PIL": False,
            "sentence_transformers": False,
        }
        missing_required = []
        missing_optional = []
        for mod, required in core_mods.items():
            if not _probe_module(mod):
                (missing_required if required else missing_optional).append(mod)
        if missing_required:
            report.checks.append(
                PreflightCheckItem(
                    name="dependencies",
                    status="fail",
                    detail=f"Missing required modules: {', '.join(missing_required)}",
                    remediation="Install backend requirements into the active virtual environment.",
                )
            )
        elif missing_optional:
            report.checks.append(
                PreflightCheckItem(
                    name="dependencies",
                    status="warn",
                    detail=f"Optional modules absent: {', '.join(missing_optional)}",
                    remediation="Install optional packages (e.g. pillow) if running multimodal tests.",
                )
            )
        else:
            report.checks.append(
                PreflightCheckItem(
                    name="dependencies",
                    status="pass",
                    detail="All core and optional runtime packages available.",
                )
            )

    if check_corpus_dir is not None:
        cdir = Path(check_corpus_dir)
        if not cdir.is_dir():
            report.checks.append(
                PreflightCheckItem(
                    name="corpus_dir",
                    status="warn",
                    detail=f"Audit corpus directory not found: {cdir}",
                    remediation="Set RAISE_AUDIT_CORPUS_DIR to a directory containing PDF reports.",
                )
            )
        else:
            pdfs = list(cdir.glob("*.pdf"))
            status = "pass" if pdfs else "warn"
            report.checks.append(
                PreflightCheckItem(
                    name="corpus_dir",
                    status=status,
                    detail=f"Discovered {len(pdfs)} PDF report(s) in {cdir}",
                    remediation="" if pdfs else "Add PDF reports or check RAISE_AUDIT_CORPUS_DIR.",
                )
            )

    # Check active provider credentials / local endpoints without network calls
    has_cloud_key = any(
        bool(os.getenv(k, "").strip())
        for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "OPENROUTER_API_KEY")
    )
    has_local_cfg = bool(os.getenv("VLLM_BASE_URL", "").strip() or os.getenv("OLLAMA_BASE_URL", "").strip())
    if has_cloud_key or has_local_cfg:
        report.checks.append(
            PreflightCheckItem(
                name="inference_routing",
                status="pass",
                detail=f"Inference credentials/endpoints configured (cloud_key={has_cloud_key}, local_cfg={has_local_cfg})",
            )
        )
    else:
        report.checks.append(
            PreflightCheckItem(
                name="inference_routing",
                status="warn",
                detail="No cloud API key or explicit local inference URL detected in environment.",
                remediation="Set GEMINI_API_KEY/GROQ_API_KEY or configure local vLLM/Ollama before live synthesis.",
            )
        )

    return report


def require_preflight(**kwargs: Any) -> PreflightReport:
    """Run preflight checks and raise PreflightError if any mandatory check failed."""
    report = run_preflight(**kwargs)
    if not report.ok:
        raise PreflightError(
            "Preflight checks failed; aborting before execution:\n  - " + "\n  - ".join(report.errors)
        )
    return report
