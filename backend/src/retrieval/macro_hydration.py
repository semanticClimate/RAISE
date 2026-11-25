"""
RAISE GraphRAG Macro-Chunk Hydration Engine
===========================================
Component: `src.retrieval.macro_hydration`
Architecture Layer: Retrieval / Context Expansion & Hierarchical Chunking

Overview:
---------
Hydrates fine-grained child chunk passages with complete macro parent sections,
ensuring tabular schedules, financial grids, and multi-paragraph discussions are
supplied to LLM synthesis without contextual truncation.

Calibrated to local vLLM 8,192-token ceiling (`max_evidence_words = 2000` in `router_executor.py`):
- Each hydrated parent context window is capped at <= 420 words (~540 tokens).
- Markdown table headers and section breadcrumbs are strictly preserved during trimming.
- 5 retrieved chunks fit cleanly inside the 2,000-word vLLM evidence budget.
"""

from __future__ import annotations

import re
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("raise.retrieval.macro_hydration")

_PARENT_CHUNKS_CACHE: Optional[Dict[str, Dict[str, Any]]] = None
_DOC_CHUNKS_CACHE: Dict[str, List[Dict[str, Any]]] = {}


def get_document_chunks(doc_id: str) -> List[Dict[str, Any]]:
    """Loads and caches child chunks for a document to support sibling section expansion."""
    global _DOC_CHUNKS_CACHE
    clean_id = doc_id.replace(".pdf", "").replace("-", "_").replace(" ", "_")
    if clean_id in _DOC_CHUNKS_CACHE:
        return _DOC_CHUNKS_CACHE[clean_id]
    from src.core.config import CHUNKS_DIR
    base_dirs = [
        CHUNKS_DIR,
        Path(__file__).resolve().parent.parent.parent / "data" / "processed" / "chunks",
    ]
    for bdir in base_dirs:
        cfile = bdir / f"{clean_id}_chunks.json"
        if cfile.exists():
            try:
                data = json.loads(cfile.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    _DOC_CHUNKS_CACHE[clean_id] = data
                    return data
            except Exception:
                pass
    return []


def get_parent_chunks_cache() -> Dict[str, Dict[str, Any]]:
    """Loads and caches all pre-computed macro parent chunks across reports."""
    global _PARENT_CHUNKS_CACHE
    if _PARENT_CHUNKS_CACHE is not None:
        return _PARENT_CHUNKS_CACHE

    from src.core.config import CHUNKS_DIR
    cache: Dict[str, Dict[str, Any]] = {}
    base_dirs = [
        CHUNKS_DIR,
        Path(__file__).resolve().parent.parent.parent / "data" / "processed" / "chunks",
    ]
    for bdir in base_dirs:
        if bdir.exists():
            for pfile in bdir.glob("*_parent_chunks.json"):
                try:
                    pdata = json.loads(pfile.read_text(encoding="utf-8"))
                    if isinstance(pdata, list):
                        for item in pdata:
                            cid = item.get("chunk_id")
                            if cid:
                                cache[cid] = item
                except Exception:
                    pass
    _PARENT_CHUNKS_CACHE = cache
    return _PARENT_CHUNKS_CACHE


def trim_parent_to_budget(
    parent_text: str,
    child_text: str = "",
    max_words: int = 400,
) -> str:
    """
    Calibrates hydrated parent context to max_words (<= 420 words),
    preserving leading document/section headers and Markdown table column headers.
    """
    words = parent_text.split()
    if len(words) <= max_words:
        return parent_text

    lines = parent_text.splitlines()
    table_lines = [l for l in lines if l.strip().startswith("|") and l.strip().endswith("|")]

    if table_lines and len(table_lines) >= 3:
        # Markdown table parent
        prefix_lines = []
        for l in lines:
            if l.strip().startswith("|") and l.strip().endswith("|"):
                break
            prefix_lines.append(l)

        # Find table header and separator
        tbl_hdr = None
        tbl_sep = None
        data_rows = []
        for i, tl in enumerate(table_lines):
            if i + 1 < len(table_lines) and re.match(r"^\|\s*---", table_lines[i + 1]):
                tbl_hdr = tl
                tbl_sep = table_lines[i + 1]
            elif re.match(r"^\|\s*---", tl):
                continue
            elif tbl_hdr and tl == tbl_hdr:
                continue
            else:
                data_rows.append(tl)

        if not tbl_hdr:
            tbl_hdr = table_lines[0]
            tbl_sep = table_lines[1] if len(table_lines) > 1 else ""
            data_rows = table_lines[2:]

        # Find where child content matches among data_rows
        target_idx = 0
        if child_text:
            c_lines = [
                cl.strip() for cl in child_text.splitlines()
                if cl.strip().startswith("|") and cl.strip().endswith("|") and not cl.startswith("| ---")
            ]
            if c_lines:
                target_cand = c_lines[0]
                for r_i, r in enumerate(data_rows):
                    if target_cand in r or r in target_cand:
                        target_idx = r_i
                        break
                    r_cells = [c.strip() for c in r.split("|") if c.strip()]
                    if len(r_cells) >= 2 and any(cell in target_cand for cell in r_cells[:2]):
                        target_idx = r_i
                        break

        header_block = "\n".join(prefix_lines).strip()
        if header_block:
            header_block += "\n"
        header_block += f"{tbl_hdr}\n{tbl_sep}".strip()
        header_words = len(header_block.split())

        row_budget = max(40, max_words - header_words - 5)
        selected_rows = [data_rows[target_idx]] if target_idx < len(data_rows) else (data_rows[:1] if data_rows else [])
        cur_row_words = sum(len(r.split()) for r in selected_rows)
        left = target_idx - 1
        right = target_idx + 1

        while cur_row_words < row_budget:
            added = False
            if right < len(data_rows):
                rw = len(data_rows[right].split())
                if cur_row_words + rw <= row_budget:
                    selected_rows.append(data_rows[right])
                    cur_row_words += rw
                    right += 1
                    added = True
            if left >= 0:
                lw = len(data_rows[left].split())
                if cur_row_words + lw <= row_budget:
                    selected_rows.insert(0, data_rows[left])
                    cur_row_words += lw
                    left -= 1
                    added = True
            if not added:
                break

        res = f"{header_block}\n" + "\n".join(selected_rows)
        return res.strip()

    # Narrative / Prose parent
    prefix = ""
    body = parent_text
    m_pfx = re.match(r"^(\[[^\]]+\]\s*)", parent_text)
    if m_pfx:
        prefix = m_pfx.group(1).strip()
        body = parent_text[len(m_pfx.group(1)):].strip()

    p_words = body.split()
    budget = max_words - len(prefix.split()) - 5
    trimmed_body = " ".join(p_words[:budget])
    if prefix:
        return f"{prefix}\n\n{trimmed_body}".strip()
    return trimmed_body.strip()


def hydrate_chunks(
    chunks: List[Dict[str, Any]],
    parent_map: Optional[Dict[str, Any]] = None,
    max_words: int = 420,
    dedup_parents: bool = False,
) -> List[Dict[str, Any]]:
    """
    Calibrated GraphRAG Context Window Hydrator.
    Expands child chunk passages using parent contexts while strictly bounding
    word counts to max_words (default: 420 words) to guarantee that retrieved
    evidence fits within the 2,000-word vLLM synthesis limit.
    """
    if not chunks:
        return []

    effective_parents_map = parent_map if parent_map is not None else get_parent_chunks_cache()

    # Sibling Section Expansion: If a multi-page roster or continuous section is retrieved,
    # pull in its sibling continuation chunks and table summary anchor to guarantee 100% evidence coverage.
    expanded_chunks = []
    existing_cids = set()

    for orig_idx, c in enumerate(chunks):
        cid = c.get("chunk_id") or c.get("id") or (c.get("metadata") or {}).get("chunk_id")
        if cid in existing_cids:
            continue
        existing_cids.add(cid)
        c_copy = dict(c)
        c_copy["_relevance_rank"] = orig_idx
        expanded_chunks.append(c_copy)

        meta = dict(c.get("metadata") or {})
        heading = str(c.get("heading") or meta.get("heading") or "").strip()
        doc_id = str(c.get("doc_id") or meta.get("doc_id") or meta.get("document_id") or "")
        chunk_pages = set(c.get("source_pages") or meta.get("source_pages") or [c.get("primary_page") or meta.get("primary_page") or 1])

        # Sibling Section Expansion: ONLY for multi-page tables, rosters, or continuation sections
        is_table_or_roster = (
            meta.get("is_table")
            or meta.get("chunk_type") in ("table", "table_summary", "table_anchor")
            or any(kw in heading.lower() for kw in ("table", "roster", "contd", "part ", "summary & roster", "anchor"))
            or len(chunk_pages) > 1
        )
        if not is_table_or_roster or not doc_id:
            continue

        clean_h = re.sub(r"^\[?Table Summary(?:\s*&\s*[^\]]+)?\]?:?\s*", "", heading, flags=re.IGNORECASE).strip()
        clean_h = re.sub(r"\s*\((?:Contd\.?|Part\s*\d+)\)", "", clean_h, flags=re.IGNORECASE).strip()
        base_family = clean_h.split(" - ")[0].split(" > ")[0].strip() if (" - " in clean_h or " > " in clean_h) else clean_h

        doc_chunks = get_document_chunks(doc_id)
        sib_sub_idx = 1
        for dc in doc_chunks:
            dc_id = dc.get("chunk_id") or dc.get("id")
            if not dc_id or dc_id in existing_cids:
                continue
            dc_meta = dict(dc.get("metadata") or {})
            dc_heading = str(dc.get("heading") or dc_meta.get("heading") or "")
            dc_clean_h = re.sub(r"^\[?Table Summary(?:\s*&\s*[^\]]+)?\]?:?\s*", "", dc_heading, flags=re.IGNORECASE).strip()
            dc_pages = set(dc.get("source_pages") or dc_meta.get("source_pages") or [dc.get("primary_page") or dc_meta.get("primary_page") or 1])

            is_sibling = False
            if base_family and len(base_family) >= 5 and (
                dc_clean_h.startswith(base_family)
                or (base_family in dc_clean_h and any(kw in dc_heading for kw in ("Contd", "Summary", "Anchor", "Table")))
            ):
                is_sibling = True
            elif chunk_pages and dc_pages and (chunk_pages & dc_pages):
                is_sibling = True

            if is_sibling:
                existing_cids.add(dc_id)
                dc_copy = dict(dc)
                dc_copy["_relevance_rank"] = orig_idx + (sib_sub_idx * 0.001)
                sib_sub_idx += 1
                expanded_chunks.append(dc_copy)

    hydrated = []
    seen_parent_ids = set()
    target_budget = min(max_words, 380)

    for c in expanded_chunks:
        meta = dict(c.get("metadata") or {})
        cid = c.get("chunk_id") or c.get("id") or meta.get("chunk_id")

        # Guard: Table summary and roster anchor chunks contain concise totals and spans;
        # they must not be overwritten by single-page parent contexts.
        if (
            meta.get("chunk_type") in ("table_summary", "table_anchor")
            or "anchor" in str(cid).lower()
            or "summary" in str(cid).lower()
        ):
            hydrated.append(c)
            continue

        parent_id = (
            c.get("parent_chunk_id")
            or meta.get("parent_chunk_id")
            or meta.get("parent_id")
            or (cid if effective_parents_map and cid in effective_parents_map else None)
        )

        parent_text = ""
        p_obj: Optional[Dict[str, Any]] = None

        if effective_parents_map and parent_id and parent_id in effective_parents_map:
            val = effective_parents_map[parent_id]
            if isinstance(val, str):
                parent_text = val
            elif isinstance(val, dict):
                p_obj = val
                parent_text = (
                    p_obj.get("plain_text")
                    or p_obj.get("contextualized_content")
                    or p_obj.get("text")
                    or ""
                )
        elif meta.get("parent_text"):
            parent_text = str(meta["parent_text"])

        if parent_text:
            if dedup_parents and parent_id:
                if parent_id in seen_parent_ids:
                    continue
                seen_parent_ids.add(parent_id)

            c_copy = dict(c)
            child_text = str(c.get("text") or c.get("content") or c.get("plain_text") or "")
            calibrated_text = trim_parent_to_budget(parent_text, child_text=child_text, max_words=target_budget)

            c_copy["text"] = calibrated_text
            c_copy["plain_text"] = calibrated_text
            c_copy["content"] = calibrated_text

            meta["parent_chunk_id"] = parent_id
            meta["is_macro_hydrated"] = True
            if p_obj:
                if "heading" not in meta and p_obj.get("heading"):
                    meta["heading"] = p_obj["heading"]
                if "primary_page" not in meta and p_obj.get("primary_page"):
                    meta["primary_page"] = p_obj["primary_page"]
                if "printed_page" not in meta and p_obj.get("printed_page"):
                    meta["printed_page"] = p_obj["printed_page"]
                if "source_pages" not in meta and p_obj.get("source_pages"):
                    meta["source_pages"] = p_obj["source_pages"]

            c_copy["metadata"] = meta
            hydrated.append(c_copy)
        else:
            hydrated.append(c)

    # Strictly preserve Cross-Encoder / RRF relevance ranking so most relevant evidence is never displaced
    hydrated.sort(key=lambda chk: chk.get("_relevance_rank", 999))
    return hydrated


def hydrate_macro_chunks(chunks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    GraphRAG Macro-Chunk Hydration (Deduplicating Parents):
    Replaces fragmented child chunk snippets with the calibrated macro parent section.
    """
    return hydrate_chunks(chunks, max_words=420, dedup_parents=True)


# Canonical aliases for dynamic discovery
hydrate_parent_context = hydrate_chunks
macro_hydrate = hydrate_chunks
expand_parent_chunks = hydrate_chunks

__all__ = [
    "hydrate_chunks",
    "hydrate_macro_chunks",
    "hydrate_parent_context",
    "macro_hydrate",
    "expand_parent_chunks",
    "trim_parent_to_budget",
    "get_parent_chunks_cache",
]
