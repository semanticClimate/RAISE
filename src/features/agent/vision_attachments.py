"""
RAISE Multimodal Query Image Attachment & Auto-Vision Trigger Helper
====================================================================
Handles base64 pasted images (`data:image/...;base64,...`) and local image file
references attached to queries, staging them cleanly under RUNTIME_DIR and
detecting when multimodal vision reranking/synthesis should engage.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.core.config import RUNTIME_DIR

_VALID_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
_DATA_URI_RE = re.compile(r"^data:image/(png|jpe?g|webp|gif|bmp);base64,([A-Za-z0-9+/=\s]+)$", re.IGNORECASE)
_LOCAL_IMG_RE = re.compile(
    r"(?:file://)?((?:[A-Za-z]:[\\/]|/)[^\r\n\"<>|*?]+?\.(?:png|jpe?g|webp|gif|bmp))(?=\s|$|[\"'])",
    re.IGNORECASE,
)
_VISUAL_INTENT_RE = re.compile(
    r"\b(image|figure|fig\.?|chart|graph|plot|diagram|screenshot|pasted|attached|photo|scan|table image|visual|exhibit)\b",
    re.IGNORECASE,
)

MAX_IMAGE_BYTES = 8 * 1024 * 1024  # 8 MB cap per pasted image


def extract_image_refs_from_text(text: str) -> Tuple[str, List[str]]:
    """
    Extract valid existing local image file paths from terminal/CLI query text,
    returning `(cleaned_query_or_original, image_paths)`.
    """
    if not text:
        return "", []
    found: List[str] = []
    seen = set()
    for m in _LOCAL_IMG_RE.finditer(text):
        raw_p = m.group(1)
        cand = Path(raw_p).expanduser()
        if cand.is_file() and cand.suffix.lower() in _VALID_IMAGE_EXTS:
            resolved = str(cand.resolve())
            if resolved not in seen:
                seen.add(resolved)
                found.append(resolved)
    return text.strip(), found


def materialize_query_images(
    raw_images: Optional[Sequence[str]],
    *,
    staging_dir: Optional[Path] = None,
    max_images: int = 4,
) -> List[str]:
    """
    Validate and materialize up to `max_images` query images (base64 data URIs or
    existing local paths) into a workspace runtime directory. Returns staged paths.
    """
    if not raw_images:
        return []
    out_dir = Path(staging_dir or (RUNTIME_DIR / "query_images")).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    staged: List[str] = []

    for item in list(raw_images)[: max(1, max_images)]:
        s = str(item or "").strip()
        if not s:
            continue
        m_data = _DATA_URI_RE.match(s)
        if m_data:
            ext = m_data.group(1).lower().replace("jpeg", "jpg")
            b64_payload = re.sub(r"\s+", "", m_data.group(2))
            try:
                raw_bytes = base64.b64decode(b64_payload, validate=True)
            except Exception:
                continue
            if not raw_bytes or len(raw_bytes) > MAX_IMAGE_BYTES:
                continue
            digest = hashlib.sha256(raw_bytes).hexdigest()[:16]
            dest = (out_dir / f"paste_{digest}.{ext}").resolve()
            dest.write_bytes(raw_bytes)
            staged.append(str(dest))
            continue

        # Local path lookup (never allowing directory traversal outside valid files)
        cand = Path(s.removeprefix("file://")).expanduser()
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved.is_file() and resolved.suffix.lower() in _VALID_IMAGE_EXTS:
            try:
                if resolved.stat().st_size <= MAX_IMAGE_BYTES:
                    staged.append(str(resolved))
            except OSError:
                continue

    return staged


def should_auto_engage_vision(
    query: str,
    query_images: Optional[Sequence[str]] = None,
    chunks: Optional[Sequence[Dict[str, Any]]] = None,
) -> bool:
    """
    Return True when multimodal vision-language reranking / vision synthesis
    should activate automatically (`policy == 'auto'`).
    """
    if query_images:
        return True
    if _VISUAL_INTENT_RE.search(query or ""):
        return True
    for ch in chunks or ():
        if not isinstance(ch, dict):
            continue
        meta = ch.get("metadata") if isinstance(ch.get("metadata"), dict) else {}
        if ch.get("page_image_path") or meta.get("page_image_path"):
            return True
    return False
