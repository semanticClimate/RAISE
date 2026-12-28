"""
Atomic Completion Markers & Deterministic Input/Config Fingerprinting
=====================================================================
Guarantees idempotent, crash-safe ingestion and evaluation caching:
- Completion is recorded atomically (`.tmp` + `os.replace`) ONLY after normal return.
- Markers store both input content/metadata digests and active configuration digests,
  preventing stale or partial multi-hundred-page artifacts from being reused across
  model, chunking, or document changes.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

MARKER_SUFFIX = ".complete.json"
MARKER_VERSION = 1


def _hash_file_sample(path: Path) -> str:
    """
    Compute a fast, deterministic digest of a file using size, mtime_ns, and bounded
    head/mid/tail byte slices so 500+ page PDFs fingerprint in milliseconds.
    """
    st = path.stat()
    h = hashlib.sha256()
    h.update(f"{path.name}|{st.st_size}|{st.st_mtime_ns}\0".encode("utf-8"))
    sample_bytes = 65536
    try:
        with path.open("rb") as fh:
            h.update(fh.read(sample_bytes))
            if st.st_size > sample_bytes * 2:
                fh.seek(st.st_size // 2)
                h.update(fh.read(sample_bytes))
                fh.seek(max(0, st.st_size - sample_bytes))
                h.update(fh.read(sample_bytes))
    except OSError:
        h.update(b"<unreadable>")
    return h.hexdigest()[:20]


def inputs_fingerprint(file_path: Path | str, *, max_pages: Optional[int] = None) -> str:
    """Return a stable digest representing the input file and page cap."""
    p = Path(file_path)
    if not p.exists():
        return "missing"
    h = hashlib.sha256()
    h.update(_hash_file_sample(p).encode("utf-8"))
    h.update(f"|max_pages={max_pages}".encode("utf-8"))
    return h.hexdigest()[:20]


def config_fingerprint(
    *,
    embedding_model: str,
    engine: str,
    full_potential: bool,
    extract_tables: bool,
    multimodal_vision: bool = False,
    extra: Optional[Dict[str, Any]] = None,
) -> str:
    """Return a stable digest of the pipeline processing configuration."""
    payload = {
        "embedding_model": embedding_model,
        "engine": str(engine or "fast").lower(),
        "full_potential": bool(full_potential),
        "extract_tables": bool(extract_tables),
        "multimodal_vision": bool(multimodal_vision),
        "extra": extra or {},
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:20]


def marker_path(marker_dir: Path | str, run_id: str) -> Path:
    safe_id = "".join(c if (c.isalnum() or c in "-_.") else "_" for c in str(run_id))
    return Path(marker_dir) / f"{safe_id}{MARKER_SUFFIX}"


def mark_complete(
    marker_dir: Path | str,
    *,
    run_id: str,
    inputs_fp: str,
    config_fp: str,
    extra: Optional[Dict[str, Any]] = None,
) -> Path:
    """Atomically write a completion marker after a stage or ingestion completes."""
    target_dir = Path(marker_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    final_path = marker_path(target_dir, run_id)
    tmp_path = target_dir / f".{final_path.name}.{os.getpid()}.tmp"
    payload = {
        "version": MARKER_VERSION,
        "run_id": run_id,
        "inputs_fingerprint": inputs_fp,
        "config_fingerprint": config_fp,
        "completed_at": time.time(),
        **(extra or {}),
    }
    tmp_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(str(tmp_path), str(final_path))
    return final_path


def read_mark(marker_dir: Path | str, run_id: str) -> Optional[Dict[str, Any]]:
    """Read and parse an existing completion marker, returning None if missing or corrupt."""
    p = marker_path(marker_dir, run_id)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def is_complete(
    marker_dir: Path | str,
    *,
    run_id: str,
    inputs_fp: Optional[str] = None,
    config_fp: Optional[str] = None,
) -> bool:
    """
    Return True only when an intact marker exists and matches any supplied
    input and configuration fingerprints.
    """
    data = read_mark(marker_dir, run_id)
    if not data or data.get("version") != MARKER_VERSION:
        return False
    if inputs_fp is not None and data.get("inputs_fingerprint") != inputs_fp:
        return False
    if config_fp is not None and data.get("config_fingerprint") != config_fp:
        return False
    return True


def clear_mark(marker_dir: Path | str, run_id: str) -> bool:
    """Remove an existing completion marker if present."""
    p = marker_path(marker_dir, run_id)
    if p.exists():
        p.unlink()
        return True
    return False
