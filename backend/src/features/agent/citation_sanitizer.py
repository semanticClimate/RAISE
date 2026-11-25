"""
RAISE Citation Builder & Bracket Renumbering Sanitizer
======================================================
Purpose:
  Transforms raw chunk metadata into clean citation dictionaries and
  renumbers in-text bracket citations to strictly consecutive [1..N] order,
  filtering unreferenced source citations and stripping meta-commentary.

Author: RAISE Core Architecture Team
Maintainability: Keep under 140 lines with zero regex regressions.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from pydantic import BaseModel, Field

try:
    import instructor
    HAS_INSTRUCTOR = True
except ImportError:
    instructor = None
    HAS_INSTRUCTOR = False


class FactClaim(BaseModel):
    """Atomic factual claim bound to exact document citation provenance."""
    statement: str = Field(description="The atomic factual claim statement.")
    quote_from_document: str = Field(description="Verbatim excerpt supporting this claim.")
    source_chunk_id: str = Field(description="The exact chunk ID from which this fact was extracted.")
    page_number: int = Field(default=1, description="Primary source document page number.")


class GroundedResponse(BaseModel):
    """Guaranteed structured response contract with citation provenance."""
    answer: str = Field(description="The comprehensive grounded answer text.")
    verified_claims: List[FactClaim] = Field(default_factory=list, description="Verified claims with exact citations.")


def get_instructor_client(base_url: Optional[str] = None, api_key: str = "EMPTY") -> Optional[Any]:
    """Wraps OpenAI/vLLM client with Instructor for grammar-guided JSON decoding."""
    if not HAS_INSTRUCTOR:
        return None
    try:
        from openai import OpenAI
        url = base_url or os.getenv("VLLM_BASE_URL", "http://localhost:8002/v1")
        return instructor.from_openai(OpenAI(base_url=url, api_key=api_key))
    except Exception:
        return None


def deduplicate_citation_brackets(text: str) -> str:
    """
    Cleans and deduplicates inline citation brackets:
    - [1][1] -> [1]
    - [1] [1] -> [1]
    - [1], [1] -> [1]
    - [1][2] -> [1, 2]
    - [1] [2] -> [1, 2]
    - [1, 1] -> [1]
    - [1, 2, 1] -> [1, 2]
    - Fixes floating spaces before punctuation: "word . [1]" -> "word. [1]"
    """
    if not text:
        return ""

    result = text

    # 1. Deduplicate inside compound brackets: [1, 1] -> [1], [1, 2, 1] -> [1, 2]
    def _dedup_compound(m):
        raw = m.group(1)
        nums = [int(n) for n in re.findall(r"\d+", raw)]
        seen = set()
        unique = [n for n in nums if not (n in seen or seen.add(n))]
        return f"[{', '.join(str(n) for n in unique)}]"

    result = re.sub(r"\[([0-9\s,\-–]+)\]", _dedup_compound, result)

    # 2. Merge adjacent brackets: [1][2] or [1] [2] or [1], [2] or [1][1]
    adjacent_pattern = re.compile(r"\[([0-9\s,]+)\](?:[ \t]*,?[ \t]*|;[ \t]*)\[([0-9\s,]+)\]")
    prev = ""
    while prev != result:
        prev = result
        def _merge_adjacent(m):
            nums1 = [int(n) for n in re.findall(r"\d+", m.group(1))]
            nums2 = [int(n) for n in re.findall(r"\d+", m.group(2))]
            combined = nums1 + nums2
            seen = set()
            unique = [n for n in combined if not (n in seen or seen.add(n))]
            return f"[{', '.join(str(n) for n in unique)}]"
        result = adjacent_pattern.sub(_merge_adjacent, result)

    # 3. Clean floating spaces before punctuation: "word . [1]" -> "word. [1]"
    result = re.sub(r"\s+([.,;:!?])(\s*\[)", r"\1\2", result)
    result = re.sub(r"([A-Za-z0-9\)])\s+\.($|\s)", r"\1.\2", result)

    return result


def build_evidence_citations(
    ordered_chunks: List[Dict[str, Any]],
    active_doc_list: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Builds clean citation dictionaries from ordered evidence chunks, 1-to-1 with unique document pages."""
    citations: List[Dict[str, Any]] = []
    seen_cids = set()
    seen_page_cits: Dict[Tuple[str, int], int] = {}

    for idx, c in enumerate(ordered_chunks):
        meta = c.get("metadata", {})
        cid = str(meta.get("chunk_id") or c.get("id") or f"chk_{idx+1}")
        if cid in seen_cids:
            continue
        seen_cids.add(cid)

        raw_t = c.get("text", "") or c.get("plain_text", "")
        cleaned_excerpt = re.sub(r"^title:\s*[^|\n]+\|\s*(?:[^|\n]+\|\s*)*text:\s*", "", raw_t, flags=re.IGNORECASE)
        cleaned_excerpt = re.sub(r"\[Section Context:[^\]]{0,600}\]\s*", "", cleaned_excerpt, flags=re.IGNORECASE)
        cleaned_excerpt = re.sub(r"\[Section Context:[^\n]*\n?", "", cleaned_excerpt, flags=re.IGNORECASE)
        cleaned_excerpt = re.sub(
            r"Institution:.*?\n|Document:.*?\n|Period:.*?\n|Page:.*?\n|Heading:.*?\n|Content:\s*",
            "",
            cleaned_excerpt,
        ).strip()
        cleaned_excerpt = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]", "", cleaned_excerpt)
        cleaned_excerpt = re.sub(r"[ \t]+", " ", cleaned_excerpt)
        cleaned_excerpt = re.sub(r"\n{3,}", "\n\n", cleaned_excerpt).strip()

        p_page = meta.get("primary_page") or meta.get("physical_page") or meta.get("page")
        if not p_page or int(p_page) < 1:
            match = re.search(r"_p0*(\d+)", cid)
            p_page = int(match.group(1)) if match else 1
        p_page = int(p_page)

        raw_pdf_name = (
            meta.get("pdf_filename")
            or meta.get("filename")
            or (active_doc_list[0] if active_doc_list else "Document")
        )
        pdf_name = Path(raw_pdf_name).name
        d_page = meta.get("printed_page")

        # Deduplicate citations to the same physical page of the same document
        page_key = (pdf_name.lower(), p_page)
        if page_key in seen_page_cits:
            existing_cit = citations[seen_page_cits[page_key]]
            if cid not in existing_cit.get("chunk_ids", []):
                existing_cit.setdefault("chunk_ids", []).append(cid)
            if cleaned_excerpt and cleaned_excerpt not in existing_cit.get("plain_text", ""):
                existing_cit["plain_text"] = (existing_cit["plain_text"] + "\n\n" + cleaned_excerpt)[:16000]
            continue

        import urllib.parse
        encoded_name = urllib.parse.quote(pdf_name)
        page_url = f"/api/pdf/{encoded_name}/pages/{p_page}/pdf"
        page_image_url = f"/api/pdf/{encoded_name}/pages/{p_page}/image"
        page_view_url = f"/api/pdf/{encoded_name}/pages/{p_page}/view"

        source_pages = meta.get("source_pages") or [p_page]
        cit = {
            "citation_index": len(citations) + 1,
            "chunk_id": cid,
            "chunk_ids": [cid],
            "document_id": meta.get("doc_id") or meta.get("document_id") or Path(pdf_name).stem,
            "pdf_filename": pdf_name,
            "filename": pdf_name,
            "file_name": pdf_name,
            "primary_page": p_page,
            "page": p_page,
            "page_number": p_page,
            "source_pages": [int(sp) for sp in source_pages if str(sp).isdigit()],
            "printed_page": d_page if (d_page and str(d_page).strip() != "") else None,
            "heading": meta.get("heading") or f"Section (Page {p_page})",
            "plain_text": cleaned_excerpt[:16000],
            "university": meta.get("university", "Academic Institution"),
            "similarity": round(float(c.get("similarity", 0.88)), 3),
            "page_url": page_url,
            "page_image_url": page_image_url,
            "page_view_url": page_view_url,
        }
        seen_page_cits[page_key] = len(citations)
        citations.append(cit)

    return citations


def renumber_and_sanitize_citations(
    raw_answer: str,
    citations: List[Dict[str, Any]],
    query: str = "",
) -> Tuple[str, List[Dict[str, Any]]]:
    """
    Strips negative meta-commentary, renumbers bracket citations to consecutive 1..N order,
    enforces temporal document scoping, eliminates duplicate and adjacent citation markers,
    and returns sanitized answer text and aligned citations list.
    """
    # Strip negative meta-commentary explaining omitted/irrelevant passages
    cleaned_answer = re.sub(
        r'(?:(?:Excerpts?|Passages?|Sources?|References?)\s*(?:\[\d+\][,\s&and–-]*)+[^.\n]*(?:omitted|excluded|not\s+(?:used|relevant)|do\s+not\s+pertain|pertain\s+to|refer\s+to|irrelevant)[^.\n]*[.\n]?)',
        '',
        raw_answer,
        flags=re.IGNORECASE,
    ).strip()
    # Strip literal knowledge graph tags, reasoning model <think> traces (including unclosed blocks), and OCR anomalies early
    stripped_ans = re.sub(r'<think>[\s\S]*?(?:</think>|$)', '', cleaned_answer, flags=re.IGNORECASE).strip()
    if stripped_ans:
        cleaned_answer = stripped_ans
    else:
        # If the answer was exclusively inside <think>, rescue the conclusion or inner text
        think_inner = re.search(r'<think>([\s\S]*?)(?:</think>|$)', cleaned_answer, flags=re.IGNORECASE)
        inner_text = think_inner.group(1).strip() if think_inner else ""
        conclusion_match = re.search(
            r'(?:(?:###?\s*(?:Conclusion|Final Answer|Summary|Findings|Answer)|Therefore|In conclusion|In summary|To summarize|To conclude|Final Answer|The answer is|Hence)[:\s]+)([\s\S]+)$',
            inner_text,
            flags=re.IGNORECASE,
        )
        if conclusion_match and len(conclusion_match.group(1).strip()) > 20:
            cleaned_answer = conclusion_match.group(1).strip()
        elif inner_text:
            cleaned_answer = inner_text
    cleaned_answer = re.sub(r'\s*\[Verified Knowledge Graph[^\]]*\]', '', cleaned_answer)
    cleaned_answer = re.sub(r'\s*\[Knowledge Graph[^\]]*\]', '', cleaned_answer)
    cleaned_answer = re.sub(
        r'\s*\[(?!\d)[^\]]*(?:citation|source\b|excerpt|reference|insert citation|from the list)[^\]]*\]',
        '',
        cleaned_answer,
        flags=re.IGNORECASE,
    )
    cleaned_answer = re.sub(r'\s*\(\s*e\.g\.,\s*["\']inSTITUTE AFU L["\']\s*\)', '', cleaned_answer, flags=re.IGNORECASE)

    # First pass: Deduplicate compound and adjacent brackets
    cleaned_answer = deduplicate_citation_brackets(cleaned_answer)

    # Dynamic Open Knowledge Format (OKF) document scoping
    target_doc = None
    if query:
        try:
            from src.features.catalog.knowledge_catalog import KnowledgeCatalogRegistry
            target_doc = KnowledgeCatalogRegistry.get_instance().match_document_for_query(query)
        except Exception:
            target_doc = None

    scoped_citations = citations
    if target_doc:
        doc_matches = [c for c in citations if (c.get("pdf_filename") or c.get("document")) == target_doc]
        if doc_matches:
            scoped_citations = doc_matches

    valid_orig = {c.get("citation_index") for c in scoped_citations if c.get("citation_index") is not None}

    # Find all valid citation indices referenced in the text (strip phantom/dangling markers)
    found_indices: List[int] = []
    for m in re.finditer(r"\[([0-9\s,\-–]+)\]", cleaned_answer):
        for part in re.findall(r"\d+", m.group(1)):
            try:
                p_int = int(part)
                if (not valid_orig or p_int in valid_orig) and p_int not in found_indices:
                    found_indices.append(p_int)
            except ValueError:
                pass

    final_cits: List[Dict[str, Any]] = []

    if found_indices:
        index_mapping = {old_idx: new_idx for new_idx, old_idx in enumerate(found_indices, 1)}

        def _replace_cit(match):
            sub_parts = re.findall(r"\d+", match.group(1))
            new_parts = [
                str(index_mapping[int(sp)])
                for sp in sub_parts
                if sp.isdigit() and int(sp) in index_mapping
            ]
            seen_p = set()
            unique_parts = [sp for sp in new_parts if not (sp in seen_p or seen_p.add(sp))]
            return f"[{', '.join(unique_parts)}]" if unique_parts else ""

        cleaned_answer = re.sub(r"\[([0-9\s,\-–]+)\]", _replace_cit, cleaned_answer)
        cleaned_answer = re.sub(r"[ \t]+([.,;:])", r"\1", cleaned_answer)
        cleaned_answer = deduplicate_citation_brackets(cleaned_answer)

        # Strictly include only the explicitly referenced citations in 1..N order
        seen_cids = set()
        for old_idx in found_indices:
            new_idx = index_mapping.get(old_idx)
            matching = [c for c in scoped_citations if c.get("citation_index") == old_idx]
            if matching:
                cit_copy = dict(matching[0])
                cit_copy["citation_index"] = new_idx
                cid = cit_copy.get("chunk_id") or f"cit_{new_idx}"
                if cid not in seen_cids:
                    seen_cids.add(cid)
                    final_cits.append(cit_copy)
    else:
        # Grounding fallback: Score citations by token and number match against cleaned_answer
        ans_lower = cleaned_answer.lower()
        ans_words = set(re.findall(r"\b[a-z0-9]{4,}\b", ans_lower))
        ans_nums = set(re.findall(r"\b\d+(?:\.\d+)?\b", ans_lower))

        scored_cits = []
        for c in scoped_citations:
            txt = (c.get("plain_text") or c.get("text") or "").lower()
            w_score = sum(1 for w in ans_words if w in txt)
            n_score = sum(2 for n in ans_nums if n in txt)
            scored_cits.append((w_score + n_score, c))

        scored_cits.sort(key=lambda x: x[0], reverse=True)
        top_cits = [c for _, c in scored_cits] if scored_cits else scoped_citations
        for c in top_cits[:8]:
            final_cits.append(dict(c))

    # Re-index final citations to consecutive 1..N and ensure all page fields are populated
    import urllib.parse
    for i, c in enumerate(final_cits, 1):
        c["citation_index"] = i
        pdf_fn = c.get("pdf_filename") or c.get("filename") or "Document.pdf"
        p_page = c.get("primary_page") or c.get("physical_page") or c.get("page")
        if not p_page or int(p_page) < 1:
            match = re.search(r"_p0*(\d+)", str(c.get("chunk_id", "")))
            p_page = int(match.group(1)) if match else 1
        p_page = int(p_page)
        c["primary_page"] = p_page
        c["physical_page"] = p_page
        c["page"] = p_page
        c["page_number"] = p_page
        c["pdf_filename"] = pdf_fn
        c["filename"] = pdf_fn
        c["file_name"] = pdf_fn
        encoded_name = urllib.parse.quote(pdf_fn)
        c["page_url"] = f"/api/pdf/{encoded_name}/pages/{p_page}/pdf"
        c["page_image_url"] = f"/api/pdf/{encoded_name}/pages/{p_page}/image"
        c["page_view_url"] = f"/api/pdf/{encoded_name}/pages/{p_page}/view"

    # Grounding Alignment: If the LLM omitted inline citation markers [1], [2],
    # inject verified citations directly into matching lines
    if final_cits and not re.search(r"\[\d+\]", cleaned_answer):
        lines = cleaned_answer.split("\n")
        annotated_lines = []
        citations_injected = False

        for line in lines:
            l_strip = line.strip()
            if not l_strip:
                annotated_lines.append(line)
                continue

            l_lower = l_strip.lower()
            l_words = set(re.findall(r"\b[a-z0-9]{3,}\b", l_lower))
            matched_cit_idx = None
            best_match_count = 0

            for c in final_cits:
                c_idx = c.get("citation_index", 1)
                c_text = (c.get("plain_text") or c.get("text") or "").lower()
                overlap = sum(1 for w in l_words if w in c_text)
                min_thresh = 1 if len(l_words) <= 3 else 2
                if overlap > best_match_count and overlap >= min_thresh:
                    best_match_count = overlap
                    matched_cit_idx = c_idx

            if matched_cit_idx is not None and not l_strip.endswith(":"):
                annotated_lines.append(f"{line} [{matched_cit_idx}]")
                citations_injected = True
            else:
                annotated_lines.append(line)

        if citations_injected:
            cleaned_answer = "\n".join(annotated_lines)
        else:
            cit_tag = f" [{final_cits[0].get('citation_index', 1)}]"
            cleaned_answer = f"{cleaned_answer.rstrip()}{cit_tag}"

    if cleaned_answer:
        try:
            from prompts.system_synthesis import sanitize_rag_text, clean_repetitive_citations
        except ImportError:
            from RAG.prompts.system_synthesis import sanitize_rag_text, clean_repetitive_citations
        cleaned_answer = sanitize_rag_text(cleaned_answer)
        cleaned_answer = clean_repetitive_citations(cleaned_answer)

    # Final pass deduplication
    cleaned_answer = deduplicate_citation_brackets(cleaned_answer)

    return cleaned_answer, final_cits
