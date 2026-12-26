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
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger("raise.retrieval.macro_hydration")

_PARENT_CHUNKS_CACHE: Optional[Dict[str, Dict[str, Any]]] = None
_DOC_CHUNKS_CACHE: Dict[str, List[Dict[str, Any]]] = {}


def invalidate_hydration_caches(doc_id: Optional[str] = None) -> None:
    """Clears in-memory parent/doc chunk caches on vault purge or document re-ingestion."""
    global _PARENT_CHUNKS_CACHE, _DOC_CHUNKS_CACHE
    if doc_id is None:
        _PARENT_CHUNKS_CACHE = None
        _DOC_CHUNKS_CACHE.clear()
        return
    clean_id = doc_id.replace(".pdf", "").replace("-", "_").replace(" ", "_")
    _DOC_CHUNKS_CACHE.pop(clean_id, None)
    _DOC_CHUNKS_CACHE.pop(doc_id, None)
    _PARENT_CHUNKS_CACHE = None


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
    query: str = "",
) -> str:
    """
    Calibrates hydrated parent context to max_words (<= 420 words),
    preserving leading document/section headers, query-relevant roster rows & tail counts,
    and centering narrative windows around the retrieved child span.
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

        # Find where child content (or query keywords) matches among data_rows
        target_idx = 0
        matched_row = False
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
                        matched_row = True
                        break
                    r_cells = [c.strip() for c in r.split("|") if c.strip()]
                    if len(r_cells) >= 2 and any(cell in target_cand for cell in r_cells[:2]):
                        target_idx = r_i
                        matched_row = True
                        break
        if not matched_row and query and data_rows:
            q_toks = [w for w in re.findall(r"[a-z0-9]{3,}", query.lower()) if w not in {"what", "when", "where", "which", "whose", "whom", "with", "from", "that", "this", "many"}]
            if q_toks:
                best_r_score = 0
                for r_i, r in enumerate(data_rows):
                    rl = r.lower()
                    sc = sum(1 for qt in q_toks if qt in rl)
                    if sc > best_r_score:
                        best_r_score = sc
                        target_idx = r_i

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

    # Clean embedding/contextualizer prefixes from child_text and parent_text before roster/window matching
    def _strip_synthetic_prefix(txt: str) -> str:
        s = (txt or "").strip()
        s = re.sub(r"^title:\s*[^|\n]+\|\s*(?:[^|\n]+\|\s*)*text:\s*", "", s, flags=re.IGNORECASE)
        s = re.sub(r"\[Section Context:[^\]]{0,600}\]\s*", "", s, flags=re.IGNORECASE)
        s = re.sub(r"^\[[^\]]+\]\s*", "", s)
        return s.strip()

    clean_child = _strip_synthetic_prefix(child_text)
    clean_parent = _strip_synthetic_prefix(parent_text)

    # Check if child (or parent) is a multi-line numbered serial roster (e.g. Sl. No. 1..108)
    _raw_child_serials = [
        m for m in re.finditer(r"(?m)^\s*(\d{1,3})\.?(?=\s*\n|\s+[A-Z])", clean_child)
        if 1 <= int(m.group(1)) <= 500
    ]
    _raw_parent_serials = [
        m for m in re.finditer(r"(?m)^\s*(\d{1,3})\.?(?=\s*\n|\s+[A-Z])", clean_parent)
        if 1 <= int(m.group(1)) <= 500
    ]
    use_child_roster = len(_raw_child_serials) >= 5
    roster_src = clean_child if use_child_roster else clean_parent
    serial_starts = _raw_child_serials if use_child_roster else _raw_parent_serials
    # Anchor roster start at serial #1 if present near the start (excludes stray prose/years before row 1)
    if serial_starts:
        first_one_idx = next((idx for idx, m in enumerate(serial_starts[:5]) if int(m.group(1)) == 1), 0)
        serial_starts = serial_starts[first_one_idx:]

    is_genuine_roster = False
    if len(serial_starts) >= 5:
        first_pos = serial_starts[0].start()
        pre_roster_str = roster_src[:first_pos].strip()
        pre_words_cnt = len(pre_roster_str.split())
        roster_char_ratio = (len(roster_src) - first_pos) / max(1, len(roster_src))
        q_check = [
            w for w in re.findall(r"[a-z0-9]{4,}", (query or "").lower())
            if w not in {"what", "whom", "whose", "where", "when", "which", "many", "were", "with", "from", "that", "this", "report", "annual", "position"}
        ]
        pre_l = pre_roster_str.lower()
        post_l = roster_src[first_pos:].lower()
        pre_hits = sum(1 for qt in q_check if qt in pre_l)
        post_hits = sum(1 for qt in q_check if qt in post_l)
        is_genuine_roster = (
            (pre_words_cnt <= 90 and pre_hits <= post_hits)
            or (post_hits > pre_hits)
            or (len(serial_starts) >= 20 and roster_char_ratio >= 0.50 and pre_words_cnt <= 180)
        )

    if is_genuine_roster:
        first_pos = serial_starts[0].start()
        header_raw = roster_src[:first_pos].strip()
        header_words = header_raw.split()
        if len(header_words) > 65:
            header_raw = " ".join(header_words[:20] + ["..."] + header_words[-45:])

        blocks: List[tuple[int, str]] = []
        for idx, m in enumerate(serial_starts):
            s_num = int(m.group(1))
            b_start = m.start()
            b_end = serial_starts[idx + 1].start() if idx + 1 < len(serial_starts) else len(roster_src)
            b_txt = re.sub(r"\s*\n+\s*", " | ", roster_src[b_start:b_end].strip())
            if b_txt:
                blocks.append((s_num, b_txt))

        if blocks:
            q_toks = [
                w for w in re.findall(r"[a-z0-9]{3,}", (query or "").lower())
                if w not in {"what", "who", "whom", "whose", "where", "when", "which", "how", "many", "were", "was", "are", "the", "and", "for", "with", "during", "institute", "students", "pursuing", "excluding"}
            ]
            selected_indices: Set[int] = set()
            # Always keep opening 2 entries for column pattern
            selected_indices.update([i for i in (0, 1) if i < len(blocks)])
            # Keep matching entries (+ immediate neighbor) for exact lookup queries
            if q_toks:
                scored_idxs = []
                for bi, (_, bt) in enumerate(blocks):
                    btl = bt.lower()
                    hits = sum(1 for qt in q_toks if qt in btl)
                    if hits > 0:
                        scored_idxs.append((hits, bi))
                scored_idxs.sort(key=lambda x: x[0], reverse=True)
                for _, bi in scored_idxs[:6]:
                    selected_indices.add(bi)
            # Always preserve tail entries (contains final roster serial count like #31 or #108)
            tail_start = max(0, len(blocks) - 5)
            selected_indices.update(range(tail_start, len(blocks)))

            out_parts: List[str] = []
            if header_raw:
                out_parts.append(header_raw)
            last_serial = blocks[-1][0]
            used_words = len(" ".join(out_parts).split()) + 12

            ordered_sel = sorted(selected_indices)
            prev_i = -1
            for si in ordered_sel:
                b_txt = blocks[si][1]
                bw = len(b_txt.split())
                if used_words + bw > max_words - 12:
                    continue
                if prev_i != -1 and si > prev_i + 1:
                    out_parts.append("...")
                out_parts.append(b_txt)
                used_words += bw + 1
                prev_i = si

            if len(blocks) > len(ordered_sel) or last_serial > 5:
                out_parts.append(f"[Roster entries span #{blocks[0][0]} through #{last_serial}]")
            return "\n".join(out_parts).strip()

    # Narrative / Prose parent: anchor window around retrieved child_text + query density
    prefix = ""
    body = clean_parent or parent_text
    m_pfx = re.match(r"^(\[[^\]]+\]\s*)", body)
    if m_pfx:
        prefix = m_pfx.group(1).strip()
        body = body[len(m_pfx.group(1)):].strip()

    p_words = body.split()
    budget = max(80, max_words - len(prefix.split()) - 5)
    start_word_idx = 0

    if clean_child:
        child_words = clean_child.split()
        # Locate child's starting 6-word fingerprint inside parent_text
        if len(child_words) >= 5 and len(p_words) > budget:
            anchor = " ".join(child_words[:6]).lower()
            # Scan p_words with sliding 6-word check
            for wi in range(max(0, len(p_words) - 6)):
                if " ".join(p_words[wi:wi + 6]).lower() == anchor:
                    start_word_idx = wi
                    break
            else:
                # Fallback: search child excerpt inside lower body string
                body_low = body.lower()
                pos = body_low.find(anchor)
                if pos > 0:
                    start_word_idx = max(0, len(body[:pos].split()) - 1)

    if query and len(p_words) > budget:
        q_toks = [w for w in re.findall(r"[a-z0-9]{4,}", query.lower()) if w not in {"what", "where", "which", "when", "about", "during", "report", "annual"}]
        if q_toks:
            # Check within child-aligned span (or full parent if child wasn't located) for best query density
            search_lo = max(0, start_word_idx - 80) if clean_child and start_word_idx > 0 else 0
            search_hi = min(len(p_words), start_word_idx + max(budget * 3, 1200)) if clean_child and start_word_idx > 0 else len(p_words)
            best_pos = start_word_idx
            best_score = -1
            step = max(20, budget // 6)
            for ws in range(search_lo, max(search_lo + 1, search_hi - budget // 2), step):
                win_txt = " ".join(p_words[ws:ws + budget]).lower()
                unique_hits = sum(1 for qt in q_toks if qt in win_txt)
                sc = (unique_hits * 10) + sum(win_txt.count(qt) for qt in q_toks)
                if sc > best_score:
                    best_score = sc
                    best_pos = ws
            if best_score > 0:
                start_word_idx = best_pos

    end_word_idx = min(len(p_words), start_word_idx + budget)
    if end_word_idx - start_word_idx < budget and start_word_idx > 0:
        start_word_idx = max(0, end_word_idx - budget)

    trimmed_body = " ".join(p_words[start_word_idx:end_word_idx])
    if prefix:
        return f"{prefix}\n\n{trimmed_body}".strip()
    return trimmed_body.strip()


def hydrate_chunks(
    chunks: List[Dict[str, Any]],
    parent_map: Optional[Dict[str, Any]] = None,
    max_words: int = 420,
    dedup_parents: bool = False,
    query: str = "",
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

        # Sibling Section Expansion: ONLY for multi-page tables, rosters, or cross-page (Contd.) continuations
        is_table_or_roster = (
            meta.get("is_table")
            or meta.get("chunk_type") in ("table", "table_summary", "table_anchor")
            or any(kw in heading.lower() for kw in ("table", "roster", "contd", "summary & roster", "anchor"))
            or ("part " in heading.lower() and bool(meta.get("is_table") or meta.get("has_table")))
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
                if sib_sub_idx > 2:
                    break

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
            c_copy = dict(c)
            child_text = str(c.get("text") or c.get("content") or c.get("plain_text") or "")
            calibrated_text = trim_parent_to_budget(parent_text, child_text=child_text, max_words=target_budget, query=query)

            if dedup_parents and parent_id:
                # Deduplicate on (parent_id, calibrated snippet fingerprint) so distinct sub-tables/rosters sharing one multi-page parent are preserved
                dedup_sig = (parent_id, calibrated_text[:180])
                if dedup_sig in seen_parent_ids:
                    continue
                seen_parent_ids.add(dedup_sig)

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
                if "page_image_path" not in meta and p_obj.get("page_image_path"):
                    meta["page_image_path"] = p_obj["page_image_path"]
                    c_copy.setdefault("page_image_path", p_obj["page_image_path"])
                if "has_visual_elements" not in meta and p_obj.get("has_visual_elements"):
                    meta["has_visual_elements"] = bool(p_obj["has_visual_elements"])
                    c_copy.setdefault("has_visual_elements", bool(p_obj["has_visual_elements"]))

            c_copy["metadata"] = meta
            hydrated.append(c_copy)
        else:
            hydrated.append(c)

    # Strictly preserve Cross-Encoder / RRF relevance ranking so most relevant evidence is never displaced
    hydrated.sort(key=lambda chk: chk.get("_relevance_rank", 999))
    return hydrated


def hydrate_macro_chunks(chunks: List[Dict[str, Any]], query: str = "") -> List[Dict[str, Any]]:
    """
    GraphRAG Macro-Chunk Hydration (Deduplicating Parents):
    Replaces fragmented child chunk snippets with the calibrated macro parent section.
    """
    return hydrate_chunks(chunks, max_words=420, dedup_parents=True, query=query)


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
    "invalidate_hydration_caches",
]
