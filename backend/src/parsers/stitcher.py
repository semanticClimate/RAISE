"""
RAISE Cross-Page Document Stitcher & Calibrated Table Chunker
=============================================================
Component: `src.parsers.stitcher`
Architecture Layer: Parsers / Ingestion / Cross-Page Structural Continuity

Solves the 4 root structural failure modes of page-isolated PDF parsing:
1. Multi-Page Rosters & Catalogs (e.g. Ph.D. students, publications, faculty).
2. Statutory Audit & Financial Schedules (e.g. Balance Sheet, Schedules 1-15).
3. Multi-Column Research Highlights & Mid-Page Captions.
4. Running Headers & Footers across page boundaries.

Key Invariants:
- Preserves verified 1-indexed physical PDF pages (`physical_page`, `page_span`).
- Calibrated to `google/embeddinggemma-2` sweet spot: child chunks ~220–300 words (300–400 tokens).
- Never truncates mid-row in Markdown tables.
- Re-injects active section breadcrumbs, currency multipliers (`₹ in Lakhs`), and
  Markdown table column headers into every row-group chunk of multi-page tables.
- Emits compact Table Summary & Total Anchor chunks for multi-page tables.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set, Tuple


def strip_running_headers_footers(
    pages: List[Dict[str, Any]],
    min_page_threshold: int = 3,
) -> List[Dict[str, Any]]:
    """
    Identifies and strips repeated running headers and footers that appear across
    three or more pages (e.g., 'Annual Report 2022-23 | National Institute of Plant Genome Research').
    """
    if len(pages) < min_page_threshold:
        return pages

    # Count occurrences of candidate lines in the first 3 or last 3 lines of each page
    header_cand_counts: Dict[str, int] = {}
    footer_cand_counts: Dict[str, int] = {}

    for page in pages:
        raw_text = str(page.get("text") or page.get("content") or "")
        lines = [l.strip() for l in raw_text.splitlines() if l.strip()]
        if not lines:
            continue

        # Check top 3 lines
        for l in lines[:3]:
            # Ignore markdown headings, table lines, or lines with numbers only
            if l.startswith(("#", "|")) or re.match(r"^\d{1,4}$", l):
                continue
            if 10 <= len(l) <= 120:
                header_cand_counts[l] = header_cand_counts.get(l, 0) + 1

        # Check bottom 3 lines
        for l in lines[-3:]:
            if l.startswith(("#", "|")) or re.match(r"^\d{1,4}$", l):
                continue
            if 10 <= len(l) <= 120:
                footer_cand_counts[l] = footer_cand_counts.get(l, 0) + 1

    repeated_headers: Set[str] = {
        l for l, count in header_cand_counts.items() if count >= min_page_threshold
    }
    repeated_footers: Set[str] = {
        l for l, count in footer_cand_counts.items() if count >= min_page_threshold
    }

    if not repeated_headers and not repeated_footers:
        return pages

    cleaned_pages: List[Dict[str, Any]] = []
    for page in pages:
        p_copy = dict(page)
        raw_text = str(page.get("text") or page.get("content") or "")
        lines = raw_text.splitlines()
        filtered_lines = [
            l for l in lines
            if l.strip() not in repeated_headers and l.strip() not in repeated_footers
        ]
        p_copy["text"] = "\n".join(filtered_lines).strip()
        cleaned_pages.append(p_copy)

    return cleaned_pages


def stitch_and_chunk_sections(
    pages: List[Dict[str, Any]],
    doc_name: str = "Document",
    target_words: int = 260,
    max_words: int = 320,
    min_words: int = 40,
) -> List[Dict[str, Any]]:
    """
    Master Cross-Page Document Stitcher and Calibrated Table Chunker.

    Args:
        pages: List of parsed page dictionaries (with keys: text, page/physical_page, section_path, etc.)
        doc_name: Name of the source document for context tags.
        target_words: Target word count per child chunk (~220-300 words).
        max_words: Strict ceiling for child chunk before splitting.
        min_words: Minimum word count threshold for standalone chunk.

    Returns:
        List of structured chunk dictionaries ready for embedding and vector persistence.
    """
    if not pages:
        return []

    # Step 1: Strip running headers and footers
    cleaned_pages = strip_running_headers_footers(pages)

    chunks: List[Dict[str, Any]] = []
    active_section_path: str = ""
    active_unit_scale: str = ""
    active_tbl_header: str = ""
    active_tbl_sep: str = ""
    active_tbl_pages: List[int] = []
    active_tbl_all_rows: List[str] = []
    active_parent_id: Optional[str] = None

    c_global_idx = 0

    for p_idx, page in enumerate(cleaned_pages):
        p_num = int(page.get("physical_page") or page.get("page") or page.get("page_number") or (p_idx + 1))
        sec_path = str(page.get("section_path") or "").strip()
        raw_text = str(page.get("text") or page.get("content") or "").strip()

        if not raw_text:
            continue

        # -------------------------------------------------------------
        # 1. Stateful Heading Breadcrumb Stack (H1 > H2 > H3)
        # -------------------------------------------------------------
        if sec_path:
            active_section_path = sec_path
        else:
            found_headers = re.findall(r"^(#{1,4})\s+(.+)$", raw_text, re.MULTILINE)
            if found_headers:
                active_section_path = " > ".join(h[1].strip() for h in found_headers)

        if not active_section_path:
            active_section_path = f"Section (Page {p_num})"

        # -------------------------------------------------------------
        # 2. Financial Currency Multiplier & Unit Scale Detection
        # -------------------------------------------------------------
        unit_m = re.search(
            r"(\*{0,2}\(?Amount\s+in\s+[^)]+\)?\*{0,2}|\(₹\s+in\s+Lakhs\)|\(Amount\s+in\s+₹\s+in\s+Lakhs\)|\(₹\s+in\s+Crores\))",
            raw_text,
            re.IGNORECASE,
        )
        if unit_m:
            active_unit_scale = unit_m.group(1).strip()

        # -------------------------------------------------------------
        # 3. Separate Table Lines vs. Narrative / Prose Lines
        # -------------------------------------------------------------
        lines = [l.strip() for l in raw_text.splitlines() if l.strip()]
        tbl_lines: List[str] = []
        prose_lines: List[str] = []

        for line in lines:
            if line.startswith("|") and line.endswith("|"):
                tbl_lines.append(line)
            else:
                # Exclude standalone markdown headings from narrative body (they are in section_path)
                if not line.startswith("#"):
                    prose_lines.append(line)

        # -------------------------------------------------------------
        # 4. Process Narrative Prose (if present)
        # -------------------------------------------------------------
        prose_text = "\n\n".join(prose_lines).strip()
        if prose_text and len(prose_text.split()) >= min_words:
            prose_words = prose_text.split()
            # If prose is within budget, emit as a single chunk
            if len(prose_words) <= max_words:
                c_global_idx += 1
                c_id = f"{doc_name}_p{p_num:03d}_prose_{c_global_idx:04d}"
                context_tag = f"[Doc: {doc_name} | Page: {p_num} | Section: {active_section_path}]"
                full_c_text = f"{context_tag}\n\n{prose_text}"
                chunks.append({
                    "id": c_id,
                    "chunk_id": c_id,
                    "text": full_c_text,
                    "content": full_c_text,
                    "metadata": {
                        "document_id": doc_name,
                        "pdf_filename": doc_name,
                        "page": p_num,
                        "physical_page": p_num,
                        "page_number": p_num,
                        "page_span": [p_num],
                        "source_pages": [p_num],
                        "section_path": active_section_path,
                        "chunk_type": "prose",
                        "token_estimate": len(full_c_text.split()),
                    },
                })
            else:
                # Group paragraphs into ~target_words slices
                paras = [p.strip() for p in prose_text.split("\n\n") if p.strip()]
                cur_p_group: List[str] = []
                cur_p_words = 0
                for p in paras:
                    pw = len(p.split())
                    if cur_p_words + pw > target_words and cur_p_words >= min_words:
                        c_global_idx += 1
                        c_id = f"{doc_name}_p{p_num:03d}_prose_{c_global_idx:04d}"
                        context_tag = f"[Doc: {doc_name} | Page: {p_num} | Section: {active_section_path}]"
                        body = "\n\n".join(cur_p_group)
                        full_c_text = f"{context_tag}\n\n{body}"
                        chunks.append({
                            "id": c_id,
                            "chunk_id": c_id,
                            "text": full_c_text,
                            "content": full_c_text,
                            "metadata": {
                                "document_id": doc_name,
                                "pdf_filename": doc_name,
                                "page": p_num,
                                "physical_page": p_num,
                                "page_number": p_num,
                                "source_pages": [p_num],
                                "section_path": active_section_path,
                                "chunk_type": "prose",
                                "token_estimate": len(full_c_text.split()),
                            },
                        })
                        cur_p_group = [p]
                        cur_p_words = pw
                    else:
                        cur_p_group.append(p)
                        cur_p_words += pw

                if cur_p_group:
                    c_global_idx += 1
                    c_id = f"{doc_name}_p{p_num:03d}_prose_{c_global_idx:04d}"
                    context_tag = f"[Doc: {doc_name} | Page: {p_num} | Section: {active_section_path}]"
                    body = "\n\n".join(cur_p_group)
                    full_c_text = f"{context_tag}\n\n{body}"
                    chunks.append({
                        "id": c_id,
                        "chunk_id": c_id,
                        "text": full_c_text,
                        "content": full_c_text,
                        "metadata": {
                            "document_id": doc_name,
                            "pdf_filename": doc_name,
                            "page": p_num,
                            "physical_page": p_num,
                            "page_number": p_num,
                            "source_pages": [p_num],
                            "section_path": active_section_path,
                            "chunk_type": "prose",
                            "token_estimate": len(full_c_text.split()),
                        },
                    })

        # -------------------------------------------------------------
        # 5. Process Tabular Data & Multi-Page Rosters / Schedules
        # -------------------------------------------------------------
        if tbl_lines:
            hdr: Optional[str] = None
            sep: Optional[str] = None
            data_rows: List[str] = []

            for i, tl in enumerate(tbl_lines):
                # Detect Markdown header followed immediately by separator row
                if i + 1 < len(tbl_lines) and re.match(r"^\|\s*---", tbl_lines[i + 1]):
                    hdr = tl
                    sep = tbl_lines[i + 1]
                elif re.match(r"^\|\s*---", tl):
                    continue
                elif active_tbl_header and tl == active_tbl_header:
                    # Deduplicate repeated header rows appearing mid-table on continuation pages
                    continue
                else:
                    data_rows.append(tl)

            if hdr and sep:
                # New table initiated on this page
                active_tbl_header = hdr
                active_tbl_sep = sep
                active_tbl_pages = [p_num]
                active_tbl_all_rows = list(data_rows)
            else:
                # Continuation of previous table across page break
                if p_num not in active_tbl_pages:
                    active_tbl_pages.append(p_num)
                active_tbl_all_rows.extend(data_rows)

            # Split data_rows into row-groups of ~target_words (never splitting mid-row)
            # Each row-group retains header, separator, unit scale, and section breadcrumb
            cur_row_group: List[str] = []
            cur_row_words = 0
            base_header_words = len(
                f"[Doc: {doc_name} | Page: {p_num} | Section: {active_section_path}]\n"
                f"{active_unit_scale}\n{active_tbl_header}\n{active_tbl_sep}".split()
            )

            for row in data_rows:
                rw = len(row.split())
                # If adding this row exceeds max_words (or target_words once threshold met), flush chunk
                if (cur_row_words + rw + base_header_words > max_words) and cur_row_group:
                    c_global_idx += 1
                    c_id = f"{doc_name}_p{p_num:03d}_tbl_{c_global_idx:04d}"
                    chunk_lines = [
                        f"[Doc: {doc_name} | Page: {p_num} | Section: {active_section_path}]"
                    ]
                    if active_unit_scale:
                        chunk_lines.append(active_unit_scale)
                    if active_tbl_header:
                        chunk_lines.append(active_tbl_header)
                    if active_tbl_sep:
                        chunk_lines.append(active_tbl_sep)
                    chunk_lines.extend(cur_row_group)

                    c_text = "\n".join(chunk_lines)
                    chunks.append({
                        "id": c_id,
                        "chunk_id": c_id,
                        "text": c_text,
                        "content": c_text,
                        "metadata": {
                            "document_id": doc_name,
                            "pdf_filename": doc_name,
                            "page": p_num,
                            "physical_page": p_num,
                            "page_number": p_num,
                            "source_pages": list(active_tbl_pages),
                            "section_path": active_section_path,
                            "chunk_type": "table_row_group",
                            "token_estimate": len(c_text.split()),
                        },
                    })
                    cur_row_group = [row]
                    cur_row_words = rw
                else:
                    cur_row_group.append(row)
                    cur_row_words += rw

            if cur_row_group:
                c_global_idx += 1
                c_id = f"{doc_name}_p{p_num:03d}_tbl_{c_global_idx:04d}"
                chunk_lines = [
                    f"[Doc: {doc_name} | Page: {p_num} | Section: {active_section_path}]"
                ]
                if active_unit_scale:
                    chunk_lines.append(active_unit_scale)
                if active_tbl_header:
                    chunk_lines.append(active_tbl_header)
                if active_tbl_sep:
                    chunk_lines.append(active_tbl_sep)
                chunk_lines.extend(cur_row_group)

                c_text = "\n".join(chunk_lines)
                chunks.append({
                    "id": c_id,
                    "chunk_id": c_id,
                    "text": c_text,
                    "content": c_text,
                    "metadata": {
                        "document_id": doc_name,
                        "pdf_filename": doc_name,
                        "page": p_num,
                        "physical_page": p_num,
                        "page_number": p_num,
                        "source_pages": list(active_tbl_pages),
                        "section_path": active_section_path,
                        "chunk_type": "table_row_group",
                        "token_estimate": len(c_text.split()),
                    },
                })

            # Check if this table has a Total / Grand Total / Closing Balance row
            total_rows = [
                r for r in data_rows
                if any(kw in r.lower() for kw in ("total", "grand total", "net closing balance"))
            ]
            if total_rows and len(active_tbl_pages) >= 2:
                # Emit compact Table Summary & Total Anchor chunk
                min_p, max_p = active_tbl_pages[0], active_tbl_pages[-1]
                c_global_idx += 1
                anchor_id = f"{doc_name}_tbl_anchor_{min_p}_{max_p}"
                anchor_lines = [
                    f"[Table Summary & Total Anchor | Page Span: {min_p}–{max_p} | Section: {active_section_path}]",
                    f"Summary: Multi-page table in section '{active_section_path}' spanning Pages {min_p}–{max_p} with {len(active_tbl_all_rows)} total rows.",
                ]
                if active_unit_scale:
                    anchor_lines.append(active_unit_scale)
                if active_tbl_header:
                    anchor_lines.append(active_tbl_header)
                if active_tbl_sep:
                    anchor_lines.append(active_tbl_sep)
                anchor_lines.extend(total_rows)

                anchor_text = "\n".join(anchor_lines)
                chunks.append({
                    "id": anchor_id,
                    "chunk_id": anchor_id,
                    "text": anchor_text,
                    "content": anchor_text,
                    "metadata": {
                        "document_id": doc_name,
                        "pdf_filename": doc_name,
                        "page": max_p,
                        "physical_page": max_p,
                        "page_number": max_p,
                        "page_span": list(active_tbl_pages),
                        "source_pages": list(active_tbl_pages),
                        "section_path": active_section_path,
                        "chunk_type": "table_summary",
                        "token_estimate": len(anchor_text.split()),
                    },
                })

    return chunks


# Expose canonical aliases for dynamic test discovery
chunk_parsed_sections = stitch_and_chunk_sections
chunk_sections = stitch_and_chunk_sections
build_stitched_chunks = stitch_and_chunk_sections
