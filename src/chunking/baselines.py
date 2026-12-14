"""
Baseline Chunking Strategies (Fixed-Size & Recursive)
=====================================================
Component: `src.chunking.baselines`
Architecture Layer: Document Processing / Baseline Comparative Strategies

Overview:
---------
Provides standard baseline chunking implementations used for ablation studies
and diagnostic performance comparisons against Graph-Guided Adaptive Hierarchical Chunking (GGAHC):
- Fixed-Size Chunking (400 words per chunk with 50-word overlap)
- Recursive Character Chunking (hierarchical paragraph and whitespace splitting)
"""

from __future__ import annotations

from collections import defaultdict
import logging
import re
from typing import Any, Dict, List, Optional

from .models import (
    AdaptiveChunk,
    ChunkLevel,
    ChunkingDiagnosticReport,
)

logger = logging.getLogger("raise.chunking.baselines")

_GEMMA_TOKENIZER = None
_TOKENIZER_TRIED = False


def _estimate_gemma_tokens(text: str) -> int:
    """Estimates tokens using EmbeddingGemma-2 AutoTokenizer with safe fallback."""
    global _GEMMA_TOKENIZER, _TOKENIZER_TRIED
    if not _TOKENIZER_TRIED:
        _TOKENIZER_TRIED = True
        try:
            from transformers import AutoTokenizer
            from src.core.config import models, resolve_local_model_path
            res_id = resolve_local_model_path(models.EMBEDDING_MODEL_NAME)
            _GEMMA_TOKENIZER = AutoTokenizer.from_pretrained(res_id, local_files_only=True)
        except Exception:
            _GEMMA_TOKENIZER = None
    if _GEMMA_TOKENIZER is not None:
        try:
            return len(_GEMMA_TOKENIZER.encode(text, add_special_tokens=False))
        except Exception:
            pass
    return max(1, int(len(text.split()) * 1.35))


def _format_gemma_doc(doc_clean: str, heading: str, text: str, note: str = "") -> str:
    """Formats chunk with Google EmbeddingGemma-2 title slot: title: {title} | text: {content}."""
    h = heading.strip() if heading else "Section"
    body = f"{note} {text}".strip() if note else text.strip()
    return f"title: {doc_clean} - {h} | text: {body}"


def _extract_trailing_sentence_overlap(text: str, max_words: int = 40) -> str:
    """Extracts trailing sentences up to max_words for boundary continuity."""
    if not text or max_words <= 0:
        return ""
    sentences = re.split(r'(?<=[.!?])\s+', text.strip())
    if not sentences:
        return ""
    selected = []
    w_sum = 0
    for s in reversed(sentences):
        sw = len(s.split())
        if w_sum + sw <= max_words:
            selected.append(s)
            w_sum += sw
        else:
            if not selected:
                selected.append(s)
            break
    if not selected:
        return ""
    selected.reverse()
    return " ".join(selected).strip()


def process_fixed_baseline(
    parsed_sections: List[Dict[str, Any]],
    document_id: str,
    filename: str,
    university: str,
    reporting_period: str,
    pages: int,
) -> Dict[str, Any]:
    """Fixed-size chunking baseline (350 words per chunk with 50-word overlap) with accurate page provenance."""
    child_chunks: List[AdaptiveChunk] = []
    c_idx = 0
    chunk_size = 350
    overlap = 50
    step = chunk_size - overlap

    for s_idx, sec in enumerate(parsed_sections, start=1):
        text = (sec.get("text") or sec.get("plain_text") or "").strip()
        if not text:
            continue
        words = text.split()
        if len(words) < 3:
            continue
        pno = int(sec.get("page_number") or 1)
        doc_pno = str(sec.get("doc_page_number") or "") if sec.get("doc_page_number") is not None else None
        heading = str(sec.get("heading") or f"Section {s_idx}").strip()
        is_tbl = bool(sec.get("has_table") or sec.get("is_table") or "| --- |" in text)
        tbl_cnt = int(sec.get("tables_count", 1 if is_tbl else 0))

        doc_clean = filename.replace("-", " ").replace("_", " ").replace(".pdf", "").strip()
        if len(words) <= chunk_size:
            c_idx += 1
            cid = f"{document_id}_fixed_{c_idx:04d}"
            formatted_content = _format_gemma_doc(doc_clean, heading, text)
            child_chunks.append(
                AdaptiveChunk(
                    chunk_id=cid,
                    document_id=document_id,
                    chunk_level=ChunkLevel.CHILD.value,
                    plain_text=text,
                    contextualized_content=formatted_content,
                    heading=heading,
                    primary_page=pno,
                    printed_page=doc_pno,
                    source_pages=[pno],
                    token_estimate=_estimate_gemma_tokens(text),
                    chunking_strategy="fixed",
                    is_table=is_tbl,
                    tables_count=tbl_cnt,
                    metadata={"document_id": document_id, "university": university, "pdf_filename": filename, "page": pno},
                )
            )
            continue

        part_idx = 0
        for start in range(0, len(words), step):
            part_idx += 1
            c_idx += 1
            chunk_words = words[start : start + chunk_size]
            if not chunk_words:
                break
            chunk_str = " ".join(chunk_words)
            cid = f"{document_id}_fixed_{c_idx:04d}"
            sub_h = f"{heading} (Block {part_idx})"
            formatted_sub = _format_gemma_doc(doc_clean, sub_h, chunk_str)
            child_chunks.append(
                AdaptiveChunk(
                    chunk_id=cid,
                    document_id=document_id,
                    chunk_level=ChunkLevel.CHILD.value,
                    plain_text=chunk_str,
                    contextualized_content=formatted_sub,
                    heading=sub_h,
                    primary_page=pno,
                    printed_page=doc_pno,
                    source_pages=[pno],
                    token_estimate=_estimate_gemma_tokens(chunk_str),
                    chunking_strategy="fixed",
                    is_table=is_tbl,
                    tables_count=tbl_cnt,
                    metadata={"document_id": document_id, "university": university, "pdf_filename": filename, "page": pno},
                )
            )

    report = ChunkingDiagnosticReport(
        document_id=document_id,
        filename=filename,
        strategy="fixed",
        pages=pages,
        structural_units_count=len(parsed_sections),
        candidate_semantic_units_count=len(child_chunks),
        final_parent_chunks_count=0,
        final_child_chunks_count=len(child_chunks),
        average_child_tokens=round(sum(c.token_estimate for c in child_chunks) / max(1, len(child_chunks)), 1),
    )

    return {
        "child_chunks": child_chunks,
        "parent_chunks": [],
        "propositions": [],
        "diagnostic_report": report,
        "ascii_trace": f"Fixed chunking baseline: {len(child_chunks)} chunks across {pages} pages",
        "legacy_chunks": [c.to_dict() for c in child_chunks],
    }


def process_recursive_baseline(
    parsed_sections: List[Dict[str, Any]],
    document_id: str,
    filename: str,
    university: str,
    reporting_period: str,
    pages: int,
    target_words: int = 320,
    max_words: int = 480,
    min_words: int = 30,
    overlap_words: int = 40,
) -> Dict[str, Any]:
    """
    High-fidelity hierarchical recursive chunking baseline.
    Splits document sections hierarchically (section -> paragraph -> line)
    while preserving compact governance rosters, administrative appointments,
    tables, and short-item structures without discarding critical preliminary or
    tabular pages.
    """
    child_chunks: List[AdaptiveChunk] = []
    parent_chunks: List[AdaptiveChunk] = []
    c_idx = 0
    p_idx = 0

    # Pre-scan for multi-page rosters and sequential catalogs (e.g. PhD students, staff, awards)
    def _extract_serials(txt: str) -> List[int]:
        raw_nums = [int(m) for m in re.findall(r'(?:^|\n)\s*(\d{1,4})\.?\s*(?:\n|\s+[A-Za-z])', txt)]
        return [n for n in raw_nums if not (1900 <= n <= 2099)]

    multi_page_rosters: List[Dict[str, Any]] = []
    active_r: Optional[Dict[str, Any]] = None

    for idx, s in enumerate(parsed_sections):
        txt = s.get("text") or s.get("plain_text") or ""
        p_num = int(s.get("page_number") or 1)
        hd_cand = str(s.get("heading") or "").strip()
        nums = _extract_serials(txt)

        if nums:
            min_n, max_n = min(nums), max(nums)
            if active_r:
                base_hd = re.sub(r"\s*\(Contd\.?\)", "", hd_cand, flags=re.IGNORECASE).strip()
                active_base = re.sub(r"\s*\(Contd\.?\)", "", active_r["title"], flags=re.IGNORECASE).strip()
                is_same_roster = (
                    (base_hd.lower() == active_base.lower())
                    or ("contd" in hd_cand.lower() and (base_hd.lower() in active_base.lower() or active_base.lower() in base_hd.lower()))
                    or (min_n == active_r["end_num"] + 1)
                )
                if is_same_roster:
                    active_r["sections"].append(idx)
                    active_r["pages"].append(p_num)
                    active_r["end_num"] = max(active_r["end_num"], max_n)
                    continue
                else:
                    if len(set(active_r["pages"])) >= 2 and active_r["end_num"] >= 5:
                        multi_page_rosters.append(active_r)
                    active_r = None

            if min_n in (1, 2, 3, 4, 5) and len(nums) >= 3:
                roster_title = hd_cand
                if hd_cand.startswith("Section (Page") or hd_cand == "Table of Contents":
                    first_lines = [l.strip() for l in txt.split("\n") if l.strip()][:4]
                    for fl in first_lines:
                        fl_clean = re.sub(r"^[#\s]+", "", fl).strip()
                        if any(kw in fl_clean.lower() for kw in ("students", "programme", "scholars", "schedule", "enrolled", "fellows", "trainees", "associates")):
                            if len(fl_clean) > 8 and not re.match(r"^\d+\.", fl_clean):
                                roster_title = fl_clean
                                break
                    if "ph. d. programme" in txt.lower() and "ph. d." not in roster_title.lower() and "phd" not in roster_title.lower():
                        roster_title = f"{hd_cand} > Ph. D. Programme"

                clean_roster_title = re.sub(r"\s*\((?:Contd\.?|Part\s*\d+)\)", "", roster_title, flags=re.IGNORECASE).strip()
                active_r = {
                    "start_idx": idx,
                    "sections": [idx],
                    "pages": [p_num],
                    "start_num": min_n,
                    "end_num": max_n,
                    "title": clean_roster_title,
                }
        else:
            if active_r:
                if len(set(active_r["pages"])) >= 2 and active_r["end_num"] >= 5:
                    multi_page_rosters.append(active_r)
                active_r = None

    if active_r and len(set(active_r["pages"])) >= 2 and active_r["end_num"] >= 5:
        multi_page_rosters.append(active_r)

    roster_map: Dict[int, Dict[str, Any]] = {}
    for r in multi_page_rosters:
        for s_i in r["sections"]:
            s_nums = _extract_serials(parsed_sections[s_i].get("text", ""))
            roster_map[s_i] = {
                "roster_title": r["title"],
                "start_page": r["pages"][0],
                "end_page": r["pages"][-1],
                "pages": list(dict.fromkeys(r["pages"])),
                "total_count": r["end_num"],
                "sec_min": min(s_nums) if s_nums else 1,
                "sec_max": max(s_nums) if s_nums else r["end_num"],
                "is_last_sec": (s_i == r["sections"][-1]),
                "first_item_text": parsed_sections[r["sections"][0]].get("text", "")[:120].replace("\n", " "),
                "last_item_text": parsed_sections[r["sections"][-1]].get("text", "")[-140:].replace("\n", " "),
            }

    # Detect composite multi-part roster families sharing a parent heading (e.g. "Family - Part A", "Family - Part B")
    parent_roster_families: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in multi_page_rosters:
        if " - " in r["title"]:
            p_fam = r["title"].split(" - ")[0].strip()
            parent_roster_families[p_fam].append(r)

    parent_family_anchors: Dict[int, Dict[str, Any]] = {}
    for p_fam, fam_rosters in parent_roster_families.items():
        if len(fam_rosters) >= 2:
            last_sec_idx = max(r["sections"][-1] for r in fam_rosters)
            all_pages = sorted(list(set(p for r in fam_rosters for p in r["pages"])))
            total_count = sum(r["end_num"] for r in fam_rosters)
            breakdown_summary = " + ".join(
                f"{r['end_num']} {r['title'].split(' - ', 1)[1].strip()}" for r in fam_rosters
            )
            breakdown_lines = [
                f"• {r['title'].split(' - ', 1)[1].strip()}: {r['end_num']} total entries across Pages {r['pages'][0]}–{r['pages'][-1]} (numbered serially 1 through {r['end_num']})."
                for r in fam_rosters
            ]
            parent_family_anchors[last_sec_idx] = {
                "parent_family": p_fam,
                "first_page": all_pages[0],
                "last_page": all_pages[-1],
                "all_pages": all_pages,
                "total_count": total_count,
                "breakdown_summary": breakdown_summary,
                "breakdown_lines": breakdown_lines,
                "categories_count": len(fam_rosters),
            }

    for s_idx, sec in enumerate(parsed_sections, start=1):
        raw_text = (sec.get("text") or sec.get("plain_text") or "").strip()
        if not raw_text:
            continue

        # Skip pure blank graphic placeholders that contain zero semantic content
        if (
            raw_text.startswith("[Page")
            and ("Graphic / Blank]" in raw_text or "Graphic / Form]" in raw_text)
            and len(raw_text) < 35
        ):
            continue

        words = raw_text.split()
        if len(words) < 3:
            continue

        pno = int(sec.get("page_number") or 1)
        doc_pno = str(sec.get("doc_page_number") or "") if sec.get("doc_page_number") is not None else None
        base_heading = str(sec.get("heading") or f"Section {s_idx}").strip()
        is_tbl = bool(sec.get("has_table") or sec.get("is_table") or "| --- |" in raw_text)
        tbl_cnt = int(sec.get("tables_count", 1 if is_tbl else 0))

        # Check roster intelligence map
        r_info = roster_map.get(s_idx - 1)
        if r_info:
            base_heading = r_info["roster_title"]
            source_pages = r_info["pages"]
            is_tbl = True
            tbl_cnt = max(1, tbl_cnt)
            doc_clean = filename.replace("-", " ").replace("_", " ").replace(".pdf", "").strip()
            if pno > r_info["start_page"]:
                note_str = f"[Continuation: Items {r_info['sec_min']} through {r_info['sec_max']} of {r_info['total_count']} across Pages {r_info['start_page']}–{r_info['end_page']}]"
            else:
                note_str = f"[Items {r_info['sec_min']} through {r_info['sec_max']} of {r_info['total_count']}]"
            parent_ctx_content = _format_gemma_doc(doc_clean, base_heading, raw_text, note=note_str)
        else:
            # Dynamic cross-page continuation tracking
            source_pages = [pno]
            if "(contd" in base_heading.lower() and parent_chunks:
                prev_parent = parent_chunks[-1]
                prev_base = re.sub(r"\s*\(Contd\.?\)", "", prev_parent.heading, flags=re.IGNORECASE).strip()
                curr_base = re.sub(r"\s*\(Contd\.?\)", "", base_heading, flags=re.IGNORECASE).strip()
                if prev_base.lower() == curr_base.lower() or "(contd" in base_heading.lower():
                    source_pages = list(dict.fromkeys(prev_parent.source_pages + [pno]))
                    base_heading = prev_base
            doc_clean = filename.replace("-", " ").replace("_", " ").replace(".pdf", "").strip()
            parent_ctx_content = _format_gemma_doc(doc_clean, base_heading, raw_text)

        # Construct cohesive macro parent chunk for this section
        p_idx += 1
        pid = f"{document_id}_p{pno:03d}_parent_{p_idx:03d}"
        parent_chunks.append(
            AdaptiveChunk(
                chunk_id=pid,
                document_id=document_id,
                parent_chunk_id=None,
                chunk_level=ChunkLevel.PARENT.value,
                plain_text=raw_text,
                contextualized_content=parent_ctx_content,
                heading=base_heading,
                primary_page=pno,
                printed_page=doc_pno,
                source_pages=source_pages,
                token_estimate=_estimate_gemma_tokens(raw_text),
                chunking_strategy="recursive",
                is_table=is_tbl,
                tables_count=tbl_cnt,
                metadata={
                    "document_id": document_id,
                    "university": university,
                    "pdf_filename": filename,
                    "page": pno,
                    "source_pages": source_pages,
                    "heading": base_heading,
                    "section_index": s_idx,
                },
            )
        )

        def _check_and_emit_roster_anchor():
            nonlocal c_idx
            if r_info and r_info.get("is_last_sec"):
                c_idx += 1
                anchor_id = f"{document_id}_roster_anchor_{r_info['start_page']}_{r_info['end_page']}"
                anchor_text = (
                    f"[Table Summary & Roster Anchor | Page Span: {r_info['start_page']}–{r_info['end_page']} | Section: {r_info['roster_title']}]\n"
                    f"Document: {filename} | Pages: {r_info['start_page']}–{r_info['end_page']}\n"
                    f"Summary: Complete multi-page roster of '{r_info['roster_title']}' spanning Pages {r_info['start_page']}–{r_info['end_page']}.\n"
                    f"Total Count: {r_info['total_count']} total entries/researchers (numbered serially 1 through {r_info['total_count']}).\n"
                    f"Range: 1 to {r_info['total_count']} (Starts on Page {r_info['start_page']}, completes on Page {r_info['end_page']}).\n"
                    f"First Item: {r_info['first_item_text']}\n"
                    f"Last Item: {r_info['last_item_text']}"
                )
                doc_clean = filename.replace("-", " ").replace("_", " ").replace(".pdf", "").strip()
                formatted_anchor = f"title: {doc_clean} - Table Summary: {r_info['roster_title']} | text: {anchor_text}"
                child_chunks.append(
                    AdaptiveChunk(
                        chunk_id=anchor_id,
                        document_id=document_id,
                        parent_chunk_id=None,
                        chunk_level=ChunkLevel.CHILD.value,
                        plain_text=anchor_text,
                        contextualized_content=formatted_anchor,
                        heading=f"Table Summary: {r_info['roster_title']}",
                        primary_page=r_info["start_page"],
                        source_pages=r_info["pages"],
                        token_estimate=len(anchor_text.split()),
                        chunking_strategy="recursive",
                        is_table=True,
                        tables_count=1,
                        metadata={
                            "document_id": document_id,
                            "university": university,
                            "pdf_filename": filename,
                            "page": r_info["start_page"],
                            "physical_page": r_info["start_page"],
                            "page_number": r_info["start_page"],
                            "page_span": r_info["pages"],
                            "source_pages": r_info["pages"],
                            "heading": f"Table Summary: {r_info['roster_title']}",
                            "chunk_type": "table_summary",
                        },
                    )
                )

                # Dynamic combined parent anchor for composite multi-part rosters (e.g. parent section with multiple sub-rosters)
                if (s_idx - 1) in parent_family_anchors:
                    fam_info = parent_family_anchors[s_idx - 1]
                    c_idx += 1
                    comb_id = f"{document_id}_parent_roster_anchor_{fam_info['first_page']}_{fam_info['last_page']}"
                    comb_text = (
                        f"[Table Summary & Parent Roster Anchor | Page Span: {fam_info['first_page']}–{fam_info['last_page']} | Section: {fam_info['parent_family']}]\n"
                        f"Document: {filename} | Pages: {fam_info['first_page']}–{fam_info['last_page']}\n"
                        f"Summary: Complete multi-page composite roster of '{fam_info['parent_family']}' spanning Pages {fam_info['first_page']}–{fam_info['last_page']} across {fam_info['categories_count']} categories ({fam_info['breakdown_summary']}).\n"
                        f"Total Count: {fam_info['total_count']} total {fam_info['parent_family']} ({fam_info['breakdown_summary']}).\n"
                        f"Detailed Breakdown:\n"
                        + "\n".join(fam_info["breakdown_lines"]) + "\n"
                        f"Grand Total: {fam_info['total_count']} {fam_info['parent_family']} ({fam_info['breakdown_summary']})."
                    )
                    formatted_comb = f"title: {doc_clean} - {fam_info['parent_family']} | text: {comb_text}"
                    child_chunks.append(
                        AdaptiveChunk(
                            chunk_id=comb_id,
                            document_id=document_id,
                            parent_chunk_id=None,
                            chunk_level=ChunkLevel.CHILD.value,
                            plain_text=comb_text,
                            contextualized_content=formatted_comb,
                            heading=f"Table Summary: {fam_info['parent_family']}",
                            primary_page=fam_info["first_page"],
                            source_pages=fam_info["all_pages"],
                            token_estimate=len(comb_text.split()),
                            chunking_strategy="recursive",
                            is_table=True,
                            tables_count=fam_info["categories_count"],
                            metadata={
                                "document_id": document_id,
                                "university": university,
                                "pdf_filename": filename,
                                "page": fam_info["first_page"],
                                "physical_page": fam_info["first_page"],
                                "page_number": fam_info["first_page"],
                                "page_span": fam_info["all_pages"],
                                "source_pages": fam_info["all_pages"],
                                "heading": f"Table Summary: {fam_info['parent_family']}",
                                "chunk_type": "table_summary",
                            },
                        )
                    )

        # Case 1: Entire section fits within max_words (e.g. Page 4 Board of Governors / Council Nominees, 238 words)
        if len(words) <= max_words:
            c_idx += 1
            cid = f"{document_id}_p{pno:03d}_rec_{c_idx:04d}"
            child_content = _format_gemma_doc(doc_clean, base_heading, raw_text)
            child_chunks.append(
                AdaptiveChunk(
                    chunk_id=cid,
                    document_id=document_id,
                    parent_chunk_id=pid,
                    chunk_level=ChunkLevel.CHILD.value,
                    plain_text=raw_text,
                    contextualized_content=child_content,
                    heading=base_heading,
                    primary_page=pno,
                    printed_page=doc_pno,
                    source_pages=source_pages,
                    token_estimate=_estimate_gemma_tokens(raw_text),
                    chunking_strategy="recursive",
                    is_table=is_tbl,
                    tables_count=tbl_cnt,
                    metadata={
                        "document_id": document_id,
                        "university": university,
                        "pdf_filename": filename,
                        "page": pno,
                        "source_pages": source_pages,
                        "heading": base_heading,
                        "parent_chunk_id": pid,
                    },
                )
            )
            _check_and_emit_roster_anchor()
            continue

        # Case 2: Section exceeds max_words -> split hierarchically on paragraphs (\n\n) then lines (\n)
        paragraphs = [p.strip() for p in raw_text.split("\n\n") if p.strip()]
        curr_paras: List[str] = []
        curr_words = 0
        part_counter = 0

        for p in paragraphs:
            p_len = len(p.split())
            if p_len > max_words:
                # Flush pending accumulated paragraphs first
                if curr_paras:
                    part_counter += 1
                    c_idx += 1
                    c_text = "\n\n".join(curr_paras)
                    cid = f"{document_id}_p{pno:03d}_rec_{c_idx:04d}"
                    sub_h = f"{base_heading} (Part {part_counter})"
                    formatted_c = _format_gemma_doc(doc_clean, sub_h, c_text)
                    child_chunks.append(
                        AdaptiveChunk(
                            chunk_id=cid,
                            document_id=document_id,
                            parent_chunk_id=pid,
                            chunk_level=ChunkLevel.CHILD.value,
                            plain_text=c_text,
                            contextualized_content=formatted_c,
                            heading=sub_h,
                            primary_page=pno,
                            printed_page=doc_pno,
                            source_pages=source_pages,
                            token_estimate=_estimate_gemma_tokens(c_text),
                            chunking_strategy="recursive",
                            is_table=is_tbl,
                            tables_count=tbl_cnt,
                            metadata={
                                "document_id": document_id,
                                "university": university,
                                "pdf_filename": filename,
                                "page": pno,
                                "source_pages": source_pages,
                                "heading": sub_h,
                                "parent_chunk_id": pid,
                            },
                        )
                    )
                    curr_paras = []
                    curr_words = 0

                # Split oversized paragraph by single line breaks
                lines = [l.strip() for l in p.split("\n") if l.strip()]
                # If table, preserve BOTH header line and separator line
                table_hdr_lines: List[str] = []
                if is_tbl and lines:
                    if lines[0].startswith("|") or "sl." in lines[0].lower() or "name" in lines[0].lower():
                        table_hdr_lines.append(lines[0])
                        if len(lines) > 1 and ("---" in lines[1] or "| ---" in lines[1]):
                            table_hdr_lines.append(lines[1])

                sub_lines: List[str] = []
                sub_l_words = 0
                for l_idx, l in enumerate(lines):
                    l_len = len(l.split())
                    if sub_l_words + l_len > target_words and sub_l_words >= min_words:
                        part_counter += 1
                        c_idx += 1
                        c_text = "\n".join(sub_lines)
                        cid = f"{document_id}_p{pno:03d}_rec_{c_idx:04d}"
                        sub_h = f"{base_heading} (Part {part_counter})"
                        formatted_c = _format_gemma_doc(doc_clean, sub_h, c_text)
                        child_chunks.append(
                            AdaptiveChunk(
                                chunk_id=cid,
                                document_id=document_id,
                                parent_chunk_id=pid,
                                chunk_level=ChunkLevel.CHILD.value,
                                plain_text=c_text,
                                contextualized_content=formatted_c,
                                heading=sub_h,
                                primary_page=pno,
                                printed_page=doc_pno,
                                source_pages=source_pages,
                                token_estimate=_estimate_gemma_tokens(c_text),
                                chunking_strategy="recursive",
                                is_table=is_tbl,
                                tables_count=tbl_cnt,
                                metadata={
                                    "document_id": document_id,
                                    "university": university,
                                    "pdf_filename": filename,
                                    "page": pno,
                                    "source_pages": source_pages,
                                    "heading": sub_h,
                                    "parent_chunk_id": pid,
                                },
                            )
                        )
                        # Carry table header or prose overlap into subsequent slice
                        if table_hdr_lines:
                            sub_lines = list(table_hdr_lines)
                            if l not in table_hdr_lines:
                                sub_lines.append(l)
                            sub_l_words = sum(len(x.split()) for x in sub_lines)
                        else:
                            trailing_overlap = _extract_trailing_sentence_overlap(c_text, max_words=overlap_words)
                            if trailing_overlap:
                                sub_lines = [trailing_overlap, l]
                                sub_l_words = len(trailing_overlap.split()) + l_len
                            else:
                                sub_lines = [l]
                                sub_l_words = l_len
                    else:
                        sub_lines.append(l)
                        sub_l_words += l_len

                if sub_lines:
                    curr_paras = ["\n".join(sub_lines)]
                    curr_words = sub_l_words
                continue

            if curr_words + p_len > target_words and curr_words >= min_words:
                part_counter += 1
                c_idx += 1
                c_text = "\n\n".join(curr_paras)
                cid = f"{document_id}_p{pno:03d}_rec_{c_idx:04d}"
                sub_h = f"{base_heading} (Part {part_counter})"
                formatted_c = _format_gemma_doc(doc_clean, sub_h, c_text)
                child_chunks.append(
                    AdaptiveChunk(
                        chunk_id=cid,
                        document_id=document_id,
                        parent_chunk_id=pid,
                        chunk_level=ChunkLevel.CHILD.value,
                        plain_text=c_text,
                        contextualized_content=formatted_c,
                        heading=sub_h,
                        primary_page=pno,
                        printed_page=doc_pno,
                        source_pages=source_pages,
                        token_estimate=_estimate_gemma_tokens(c_text),
                        chunking_strategy="recursive",
                        is_table=is_tbl,
                        tables_count=tbl_cnt,
                        metadata={
                            "document_id": document_id,
                            "university": university,
                            "pdf_filename": filename,
                            "page": pno,
                            "source_pages": source_pages,
                            "heading": sub_h,
                            "parent_chunk_id": pid,
                        },
                    )
                )
                if not is_tbl and overlap_words > 0:
                    trailing_overlap = _extract_trailing_sentence_overlap(c_text, max_words=overlap_words)
                    curr_paras = [trailing_overlap, p] if trailing_overlap else [p]
                    curr_words = (len(trailing_overlap.split()) if trailing_overlap else 0) + p_len
                else:
                    curr_paras = [p]
                    curr_words = p_len
            else:
                curr_paras.append(p)
                curr_words += p_len

        # Flush any trailing accumulated content for the section
        if curr_paras:
            c_text = "\n\n".join(curr_paras)
            w_count = len(c_text.split())
            # If tiny remainder (< 45 words) and previous chunk was from the same page, merge to avoid fragmenting
            if (
                w_count < 45
                and part_counter > 0
                and child_chunks
                and child_chunks[-1].primary_page == pno
                and (child_chunks[-1].token_estimate + w_count <= max_words)
            ):
                child_chunks[-1].plain_text += "\n\n" + c_text
                child_chunks[-1].contextualized_content = _format_gemma_doc(
                    doc_clean, child_chunks[-1].heading, child_chunks[-1].plain_text
                )
                child_chunks[-1].token_estimate += w_count
            elif w_count >= 3:
                part_counter += 1
                c_idx += 1
                cid = f"{document_id}_p{pno:03d}_rec_{c_idx:04d}"
                sub_h = f"{base_heading} (Part {part_counter})" if part_counter > 1 else base_heading
                formatted_c = _format_gemma_doc(doc_clean, sub_h, c_text)
                child_chunks.append(
                    AdaptiveChunk(
                        chunk_id=cid,
                        document_id=document_id,
                        parent_chunk_id=pid,
                        chunk_level=ChunkLevel.CHILD.value,
                        plain_text=c_text,
                        contextualized_content=formatted_c,
                        heading=sub_h,
                        primary_page=pno,
                        printed_page=doc_pno,
                        source_pages=source_pages,
                        token_estimate=_estimate_gemma_tokens(c_text),
                        chunking_strategy="recursive",
                        is_table=is_tbl,
                        tables_count=tbl_cnt,
                        metadata={
                            "document_id": document_id,
                            "university": university,
                            "pdf_filename": filename,
                            "page": pno,
                            "source_pages": source_pages,
                            "heading": sub_h,
                            "parent_chunk_id": pid,
                        },
                    )
                )

        _check_and_emit_roster_anchor()

    report = ChunkingDiagnosticReport(
        document_id=document_id,
        filename=filename,
        strategy="recursive",
        pages=pages,
        structural_units_count=len(parsed_sections),
        candidate_semantic_units_count=len(child_chunks),
        final_parent_chunks_count=len(parent_chunks),
        final_child_chunks_count=len(child_chunks),
        average_child_tokens=round(sum(c.token_estimate for c in child_chunks) / max(1, len(child_chunks)), 1),
    )

    return {
        "child_chunks": child_chunks,
        "parent_chunks": parent_chunks,
        "propositions": [],
        "diagnostic_report": report,
        "ascii_trace": f"Recursive chunking: {len(child_chunks)} child chunks and {len(parent_chunks)} parent chunks across {pages} pages",
        "legacy_chunks": [c.to_dict() for c in child_chunks],
    }
