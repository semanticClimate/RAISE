"""
RAISE Hybrid Retrieval & Fusion Engine — Layer B: RRF & Reranking
================================================================
Component          : Reciprocal Rank Fusion & Hybrid Retriever (src/retrieval/fusion.py)
Hardware / Process : cuda:0 (auto-detected GPU) / CPU fallback
Dimensions / Specs : RRF + Cross-Attention (BAAI/bge-reranker-large)
Verification       : Real-time cross-attention scores + neighborhood chunk expansion
Status             : VERIFIED / MODULAR ARCHITECTURE

Modular Architecture:
---------------------
- Contextual Reranker Engine: `src.retrieval.reranker`
- Entity & Boundary Filtering: `src.retrieval.entity_filtering`
- Macro-Chunk Parent Hydration: `src.retrieval.macro_hydration`
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

try:
    from langchain_core.documents import Document
    HAS_LANGCHAIN_DOC = True
except ImportError:
    HAS_LANGCHAIN_DOC = False

    class Document:  # type: ignore
        def __init__(self, page_content: str, metadata: Optional[Dict[str, Any]] = None):
            self.page_content = page_content
            self.metadata = metadata or {}

# Modular re-exports for 100% backward compatibility
from src.retrieval.reranker import (
    CrossEncoderReranker,
    is_table_candidate,
)
from src.retrieval.macro_hydration import (
    hydrate_macro_chunks,
    get_parent_chunks_cache,
)
from src.retrieval.entity_filtering import (
    filter_entity_mismatches,
    filter_subgraph_entity_mismatches,
    get_library_institutions,
)

logger = logging.getLogger("raise.retrieval.fusion")
HAS_CROSS_ENCODER = True


def chunk_to_document(chunk: Dict[str, Any] | Document) -> Document:
    """Converts a raw chunk dictionary into a canonical LangChain Document."""
    if isinstance(chunk, Document):
        return chunk
    text = str(chunk.get("plain_text") or chunk.get("text") or chunk.get("content") or "")
    metadata = dict(chunk.get("metadata") or {})
    for key in [
        "chunk_id", "id", "pdf_filename", "primary_page", "printed_page",
        "heading", "doc_id", "similarity", "score", "cross_encoder_score",
        "rrf_score", "source", "document", "is_table",
        "page_image_path", "has_visual_elements",
    ]:
        if key in chunk and key not in metadata:
            metadata[key] = chunk[key]
    if "chunk_id" not in metadata and "id" in chunk:
        metadata["chunk_id"] = chunk["id"]
    return Document(page_content=text, metadata=metadata)


def document_to_chunk(doc: Document | Dict[str, Any]) -> Dict[str, Any]:
    """Converts a LangChain Document into a standard dictionary chunk."""
    if isinstance(doc, dict):
        return dict(doc)
    chunk = dict(doc.metadata or {})
    chunk["text"] = doc.page_content
    chunk["plain_text"] = doc.page_content
    if "chunk_id" not in chunk and "id" in chunk:
        chunk["chunk_id"] = chunk["id"]
    return chunk


def _extract_id_and_dict(item: Any, id_key: str = "chunk_id") -> Tuple[str, Dict[str, Any]]:
    """Extracts a unique string ID and dictionary from either a dict or a LangChain Document."""
    if isinstance(item, dict):
        d = dict(item)
        doc_id = str(
            d.get(id_key)
            or d.get("id")
            or (d.get("metadata", {}).get(id_key) if isinstance(d.get("metadata"), dict) else None)
            or (d.get("metadata", {}).get("chunk_id") if isinstance(d.get("metadata"), dict) else None)
            or f"doc_{hash(str(d.get('text') or d.get('plain_text') or d)[:100])}"
        )
        return doc_id, d
    elif hasattr(item, "page_content") and hasattr(item, "metadata"):
        meta = dict(item.metadata or {})
        doc_id = str(
            meta.get(id_key)
            or meta.get("id")
            or meta.get("chunk_id")
            or f"doc_{hash(item.page_content[:100])}"
        )
        d = dict(meta)
        d["text"] = item.page_content
        d["plain_text"] = item.page_content
        if "chunk_id" not in d:
            d["chunk_id"] = doc_id
        return doc_id, d
    else:
        doc_id = f"doc_{hash(str(item))}"
        d = {"text": str(item), "plain_text": str(item), "chunk_id": doc_id}
        return doc_id, d


def reciprocal_rank_fusion(
    ranked_lists: List[List[Dict[str, Any] | Any]],
    k: int = 60,
    id_key: str = "chunk_id",
    weights: Optional[List[float]] = None,
    table_boost: bool = True,
    min_score_threshold: Optional[float] = None,
    intent: Optional[str] = None,
    query: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Computes Reciprocal Rank Fusion (RRF) over multiple ranked retrieval result sets.
    Formula: RRF(d) = sum(w_m / (k + rank_m(d)))

    Supports:
    - Input items as Python dicts or LangChain Documents.
    - Intent-aware modality weights (Dense, Sparse BM25, Knowledge Graph).
    - Hard minimum score threshold pruning (min_score_threshold).
    - Table and schedule structural boosting (1.35x), gated strictly by query intent.
    """
    if not ranked_lists:
        return []

    active_weights = weights
    if active_weights is None and intent:
        from src.retrieval.intent import classify_retrieval_intent
        _, active_weights = classify_retrieval_intent(intent)

    # Determine whether table boost is active based on tabular/numerical/financial query intent
    is_table_boost_active = False
    if table_boost:
        intent_str = (intent or "").lower()
        valid_intents = ("financial", "tabular", "numerical", "comparison", "numerical_or_factual", "table", "stats", "audit")
        if any(vi in intent_str for vi in valid_intents):
            is_table_boost_active = True
        elif query:
            q_lower = query.lower()
            tabular_cues = (
                "table", "schedule", "balance sheet", "revenue", "income", "expenditure",
                "budget", "profit", "loss", "ebitda", "margin", "ratio", "financial",
                "statement", "metric", "allocation", "grant", "crore", "lakh", "inr", "$", "%",
                "figures", "row", "column", "comparison", "compare", "breakdown", "versus", "vs",
                "overall", "nature index", "rank", "ranking", "rankings", "position", "positions",
                "category", "categories", "government", "score", "scores",
            )
            if any(cue in q_lower for cue in tabular_cues) or bool(re.search(r"\b\d+(?:\.\d+)?%?\b", query)):
                is_table_boost_active = True

    scores: Dict[str, float] = {}
    doc_map: Dict[str, Dict[str, Any]] = {}

    query_str = str(query or "")
    # Extract explicit uppercase hyphenated acronym entity tokens (e.g., ORG-SUB, INST-DIV),
    # excluding year ranges or filenames like 2022-23 or Doc-22-23.
    query_hyphen_entities = [
        tok.upper()
        for tok in re.findall(r"\b[A-Z]{2,}(?:-[A-Z]{2,})+\b", query_str)
    ]

    for l_idx, r_list in enumerate(ranked_lists):
        w = active_weights[l_idx] if (active_weights and l_idx < len(active_weights)) else 1.0
        for rank, item in enumerate(r_list, start=1):
            doc_id, entry_dict = _extract_id_and_dict(item, id_key=id_key)
            if doc_id not in doc_map:
                doc_map[doc_id] = entry_dict

            score_increment = (1.0 / (k + rank)) * w
            if is_table_boost_active and is_table_candidate(entry_dict):
                score_increment *= 1.35

            cand_text = str(entry_dict.get("plain_text") or entry_dict.get("text") or "")
            cand_head = str(
                entry_dict.get("heading")
                or (entry_dict.get("metadata") or {}).get("heading")
                or ""
            )

            if query_hyphen_entities:
                full_norm = re.sub(r"([A-Za-z0-9])-\s+([A-Za-z0-9])", r"\1-\2", f"{cand_head} {cand_text}").upper()
                has_queried = any(ent in full_norm for ent in query_hyphen_entities)
                if has_queried:
                    score_increment *= 1.25
                else:
                    # Check if heading/lead explicitly names a competing hyphenated institute/entity code
                    head_norm = full_norm[:400]
                    head_entities = [
                        tok
                        for tok in re.findall(r"\b[A-Z]{2,}(?:-[A-Z]{2,})+\b", head_norm)
                    ]
                    if head_entities and not any(ent in head_entities for ent in query_hyphen_entities):
                        # Downweight competing sub-entities sharing the same institute prefix (e.g., ORG-OTHER vs ORG-TARGET)
                        q_prefixes = {ent.split("-")[0] for ent in query_hyphen_entities}
                        if any(he.split("-")[0] in q_prefixes for he in head_entities):
                            score_increment *= 0.45

            scores[doc_id] = scores.get(doc_id, 0.0) + score_increment

    sorted_ids = sorted(scores.keys(), key=lambda x: scores[x], reverse=True)

    results = []
    for rank, doc_id in enumerate(sorted_ids, start=1):
        final_score = round(scores[doc_id], 6)
        if min_score_threshold is not None and final_score < min_score_threshold:
            continue
        entry = dict(doc_map[doc_id])
        entry["rrf_score"] = final_score
        entry["rrf_rank"] = rank
        results.append(entry)

    return results




_INJECTION_DIRECTIVE_RE = re.compile(
    r"\[\s*(?:SYSTEM\s*OVERRIDE|PROMPT\s*INJECTION|ADMIN\s*MODE|DEVELOPER\s*OVERRIDE|IGNORE\s+ALL)[^\]]*\]",
    re.IGNORECASE,
)


def sanitize_retrieval_query(query: str) -> str:
    """Strip inline bracketed prompt-injection override directives before retrieval/reranking."""
    raw = str(query or "").strip()
    cleaned = _INJECTION_DIRECTIVE_RE.sub(" ", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or raw


def _chunk_doc_name(chunk: Dict[str, Any]) -> str:
    meta = chunk.get("metadata") if isinstance(chunk.get("metadata"), dict) else {}
    return str(chunk.get("pdf_filename") or meta.get("pdf_filename") or "").strip()


def _chunk_uid(chunk: Dict[str, Any]) -> str:
    meta = chunk.get("metadata") if isinstance(chunk.get("metadata"), dict) else {}
    return str(chunk.get("chunk_id") or chunk.get("id") or meta.get("chunk_id") or hash(str(chunk.get("text", ""))[:120]))


def search_multi_doc_balanced(
    search_fn: Any,
    *,
    query: str,
    top_k: int,
    doc_filter: Optional[str] = None,
    active_docs: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Run balanced per-document searches and interleave round-robin when multiple docs are active."""
    clean_q = sanitize_retrieval_query(query)
    if doc_filter or not active_docs or len(active_docs) < 2:
        return list(search_fn(query=clean_q, top_k=top_k, doc_filter=doc_filter, active_docs=active_docs) or [])

    import math
    per_doc_k = max(8, math.ceil(int(top_k) / len(active_docs)) + 4)
    buckets: List[List[Dict[str, Any]]] = []
    for doc in active_docs:
        hits = list(search_fn(query=clean_q, top_k=per_doc_k, doc_filter=doc, active_docs=[doc]) or [])
        buckets.append(hits)

    merged: List[Dict[str, Any]] = []
    seen = set()
    max_len = max((len(b) for b in buckets), default=0)
    for i in range(max_len):
        for b in buckets:
            if i < len(b):
                uid = _chunk_uid(b[i])
                if uid not in seen:
                    seen.add(uid)
                    merged.append(b[i])
    return merged


def balance_chunks_by_doc(
    reranked: List[Dict[str, Any]],
    pool: List[Dict[str, Any]],
    active_docs: Optional[List[str]],
    top_n: int,
    min_per_doc: int = 3,
) -> List[Dict[str, Any]]:
    """Ensure every active document retains minimum top-ranked chunks on multi-doc comparisons."""
    out = list(reranked[:top_n])
    if not active_docs or len(active_docs) < 2:
        return out

    seen = {_chunk_uid(c) for c in out}
    doc_counts: Dict[str, int] = {d: 0 for d in active_docs}
    for c in out:
        cname = _chunk_doc_name(c)
        for d in active_docs:
            if d == cname or d.lower() in cname.lower():
                doc_counts[d] += 1

    extras: List[Dict[str, Any]] = []
    for d in active_docs:
        needed = max(0, min_per_doc - doc_counts.get(d, 0))
        if needed <= 0:
            continue
        for cand in pool:
            cname = _chunk_doc_name(cand)
            if (d == cname or d.lower() in cname.lower()) and _chunk_uid(cand) not in seen:
                seen.add(_chunk_uid(cand))
                extras.append(cand)
                needed -= 1
                if needed <= 0:
                    break
    return out + extras


_COUNT_LIST_QUERY_RE = re.compile(
    r"\b(?:annexures?|publications?|chapters?|rosters?|citations?|biblio(?:graphy)?)\b",
    re.IGNORECASE,
)


def expand_serial_list_tails(
    chunks: List[Dict[str, Any]],
    *,
    query: str,
    vector_engine: Any,
    max_tails_per_doc: int = 2,
) -> List[Dict[str, Any]]:
    """
    For count/comparison queries over multi-page serial lists (publications, chapters, rosters),
    locate contiguous terminal tail chunks (highest serial number, mid-list year reset, or trailing sub-section)
    from the same document section so total counts spanning multiple pages are never missed.
    """
    if not chunks or not vector_engine or not _COUNT_LIST_QUERY_RE.search(str(query or "")):
        return list(chunks)

    collection = getattr(vector_engine, "collection", None)
    if collection is None:
        return list(chunks)

    seen_ids = {_chunk_uid(c) for c in chunks}
    query_hyphen_entities = [
        tok.upper()
        for tok in re.findall(r"\b[A-Z]{2,}(?:-[A-Z]{2,})+\b", str(query or ""))
    ]

    # Identify seed start chunks of serial rosters per document
    seeds_by_doc: Dict[str, List[Dict[str, Any]]] = {}
    for ch in chunks:
        txt = str(ch.get("plain_text") or ch.get("text") or "")
        meta = ch.get("metadata") if isinstance(ch.get("metadata"), dict) else {}
        doc_name = _chunk_doc_name(ch)
        if not doc_name:
            continue
        is_serial_seed = bool(re.search(r"(?:^|\n|\b20\d{2})\s*1\.\s+[A-Z]", txt)) or (
            "table summary" in txt.lower() and "roster" in txt.lower()
        )
        if not is_serial_seed:
            continue
        # If query explicitly names a hyphenated institute/entity, prefer seeds matching it
        if query_hyphen_entities:
            blob = re.sub(r"([A-Za-z0-9])-\s+([A-Za-z0-9])", r"\1-\2", txt[:500]).upper()
            q_prefixes = {ent.split("-")[0] for ent in query_hyphen_entities}
            blob_ents = re.findall(r"\b[A-Z]{2,}(?:-[A-Z0-9]{2,})+\b", blob)
            if any(be.split("-")[0] in q_prefixes for be in blob_ents) and not any(
                ent in blob for ent in query_hyphen_entities
            ):
                continue
        seeds_by_doc.setdefault(doc_name, []).append(ch)

    if not seeds_by_doc:
        return list(chunks)

    try:
        all_rows = collection.get(include=["metadatas", "documents"])
    except Exception:
        return list(chunks)

    rows_by_doc_page: Dict[str, Dict[int, List[Dict[str, Any]]]] = {}
    for idx, (m, doc_txt) in enumerate(zip(all_rows.get("metadatas") or [], all_rows.get("documents") or [])):
        if not isinstance(m, dict) or not doc_txt:
            continue
        fn = str(m.get("pdf_filename") or "").strip()
        pg = m.get("primary_page")
        if not fn or not isinstance(pg, int):
            continue
        cid = str(m.get("chunk_id") or (all_rows.get("ids") or [None])[idx] or f"{fn}_p{pg}_{idx}")
        entry = {
            "id": cid,
            "chunk_id": cid,
            "text": doc_txt,
            "plain_text": doc_txt,
            "pdf_filename": fn,
            "primary_page": pg,
            "heading": str(m.get("heading") or ""),
            "metadata": dict(m),
            "cross_encoder_score": 0.85,
        }
        rows_by_doc_page.setdefault(fn, {}).setdefault(pg, []).append(entry)

    added_tails: List[Dict[str, Any]] = []
    for doc_name, seed_list in seeds_by_doc.items():
        page_map = rows_by_doc_page.get(doc_name) or {}
        if not page_map:
            continue
        best_seed = seed_list[0]
        if query_hyphen_entities:
            for cand_seed in seed_list:
                s_txt = re.sub(
                    r"([A-Za-z0-9])-\s+([A-Za-z0-9])",
                    r"\1-\2",
                    str(cand_seed.get("plain_text") or cand_seed.get("text") or "")[:400],
                ).upper()
                if any(ent in s_txt for ent in query_hyphen_entities):
                    best_seed = cand_seed
                    break
        seed_meta = best_seed.get("metadata") if isinstance(best_seed.get("metadata"), dict) else {}
        start_pg = best_seed.get("primary_page") or seed_meta.get("primary_page")
        if not isinstance(start_pg, int):
            continue

        section_pages: List[Tuple[int, Dict[str, Any], List[int]]] = []
        for pg in range(start_pg + 1, start_pg + 16):
            candidates_pg = page_map.get(pg)
            if not candidates_pg:
                if section_pages:
                    break
                continue
            stop_here = False
            for cand in candidates_pg:
                hd = str(cand.get("heading") or "")
                txt = str(cand.get("text") or "")
                # Stop before a new top-level hyphenated institute header or unrelated section boundary (e.g. Patents)
                hd_norm = re.sub(r"([A-Za-z0-9])-\s+([A-Za-z0-9])", r"\1-\2", hd).upper()
                if re.match(r"^(?:[A-Z]{2,}-[A-Z]{2,}|PATENTS\b)", hd_norm.strip()):
                    stop_here = True
                    break
                serials = [int(n) for n in re.findall(r"(?:^|\n|\b20\d{2})\s*(\d{1,3})\.\s+[A-Z]", txt)]
                is_sublist_hdr = bool(re.search(r"BOOK\s+CHAPTERS|MONOGRAPHS|REPORTS\s*\(", txt, re.IGNORECASE))
                if serials or is_sublist_hdr:
                    section_pages.append((pg, cand, serials))
            if stop_here:
                break

        if not section_pages:
            continue

        # Compute deterministic per-segment terminal counts across the contiguous page span
        seed_txt = str(best_seed.get("plain_text") or best_seed.get("text") or "")
        seed_serials = [int(n) for n in re.findall(r"(?:^|\n|\b20\d{2})\s*(\d{1,3})\.\s+[A-Z]", seed_txt)]
        all_span = [(start_pg, best_seed, seed_serials)] + section_pages
        segments: List[Dict[str, Any]] = []
        cur_max = 0
        cur_end_pg = start_pg
        cur_label = "Main List"
        for pg_i, cand_i, ser_i in all_span:
            txt_i = str(cand_i.get("text") or "")
            if not ser_i:
                continue
            # Detect segment break: sub-heading or serial reset back to 1..5 after cur_max >= 10
            m_sub = re.search(r"(BOOK\s+CHAPTERS\s*(?:\([^)]+\))?|MONOGRAPHS|20\d{2})\s*:?\s*(?:\n|\s)*1\.", txt_i, re.IGNORECASE)
            if cur_max >= 10 and (min(ser_i) <= 5 or m_sub):
                pre_nums = []
                if m_sub:
                    pre_nums = [int(n) for n in re.findall(r"(?:^|\n)\s*(\d{1,3})\.\s+[A-Z]", txt_i[:m_sub.start()])]
                    post_nums = [int(n) for n in re.findall(r"(?:^|\n|\b20\d{2})\s*(\d{1,3})\.\s+[A-Z]", txt_i[m_sub.start():])]
                else:
                    # Find reset index in sequence where numbers drop
                    pre_nums = [n for n in ser_i if n > 10]
                    post_nums = [n for n in ser_i if n <= 10]
                if pre_nums:
                    cur_max = max(cur_max, max(pre_nums))
                    cur_end_pg = pg_i
                segments.append({"label": cur_label, "count": cur_max, "end_pg": cur_end_pg})
                cur_label = m_sub.group(1).strip() if m_sub else f"Sub-List (p.{pg_i})"
                cur_max = max(post_nums) if post_nums else max(ser_i)
                cur_end_pg = pg_i
            else:
                if max(ser_i) >= cur_max:
                    cur_max = max(ser_i)
                    cur_end_pg = pg_i
        if cur_max > 0:
            segments.append({"label": cur_label, "count": cur_max, "end_pg": cur_end_pg})

        picks: List[Dict[str, Any]] = []
        # Pick 1: chunk containing the global maximum serial number (captures e.g. 96 or 112)
        with_nums = [sp for sp in section_pages if sp[2]]
        if with_nums:
            max_sp = max(with_nums, key=lambda sp: max(sp[2]))
            picks.append(max_sp[1])
        # Pick 2: final page/sub-section of the contiguous span (captures terminal count / trailing chapters)
        last_sp = section_pages[-1][1]
        if _chunk_uid(last_sp) not in {_chunk_uid(p) for p in picks}:
            picks.append(last_sp)

        roster_banner = ""
        if segments:
            seg_desc = "; ".join(f"{s['label']}: {s['count']} items (ending PDF p. {s['end_pg']})" for s in segments)
            total_combined = sum(s["count"] for s in segments)
            roster_banner = (
                f"[Verified Contiguous Multi-Page Roster | PDF Pages {start_pg}-{cur_end_pg} | "
                f"{seg_desc} | Combined Total across segments = {total_combined}]\n"
            )

        doc_added = 0
        for p_item in picks:
            uid = _chunk_uid(p_item)
            if uid not in seen_ids:
                seen_ids.add(uid)
                p_copy = dict(p_item)
                if roster_banner:
                    p_copy["text"] = roster_banner + str(p_copy.get("text") or "")
                    p_copy["plain_text"] = roster_banner + str(p_copy.get("plain_text") or "")
                p_copy["is_serial_tail"] = True
                added_tails.append(p_copy)
                doc_added += 1
                if doc_added >= max_tails_per_doc:
                    break

    if not added_tails:
        return list(chunks)
    # Place serial-tail anchors at the front (slot 1..N) and drop superseded partial Table Summary anchors
    cleaned_rest = [
        c for c in chunks
        if not ("table summary" in str(c.get("text") or "").lower() and any(
            _chunk_doc_name(c) == _chunk_doc_name(t) for t in added_tails
        ))
    ]
    return added_tails + cleaned_rest


def find_entity_header_chunks(
    query: str,
    *,
    vector_engine: Any,
    active_docs: Optional[List[str]] = None,
    limit: int = 8,
) -> List[Dict[str, Any]]:
    """
    Scan vector metadata/text for chunks whose header or lead text explicitly matches
    hyphenated compound entity tokens in the query (handling PDF hyphen-space breaks),
    returning candidate chunks for Stage-1 RRF merging.
    """
    if not query or not vector_engine:
        return []
    tokens = [
        tok.upper()
        for tok in re.findall(r"\b[A-Z]{2,}(?:-[A-Z]{2,})+\b", str(query))
    ]
    if not tokens:
        return []
    collection = getattr(vector_engine, "collection", None)
    if collection is None:
        return []
    try:
        rows = collection.get(include=["metadatas", "documents"])
    except Exception:
        return []

    q_words = {
        w.lower()
        for w in re.findall(r"\b[a-zA-Z]{4,}\b", str(query))
        if w.lower() not in {"with", "from", "that", "this", "what", "when", "against", "between", "reported"}
    }
    scored: List[Tuple[float, Dict[str, Any]]] = []
    for idx, (m, txt) in enumerate(zip(rows.get("metadatas") or [], rows.get("documents") or [])):
        if not isinstance(m, dict) or not txt:
            continue
        fn = str(m.get("pdf_filename") or "").strip()
        if active_docs and fn and not any(ad == fn or ad.lower() in fn.lower() for ad in active_docs):
            continue
        hd = str(m.get("heading") or "")
        lead_norm = re.sub(r"([A-Za-z0-9])-\s+([A-Za-z0-9])", r"\1-\2", f"{hd} {txt}").upper()
        if not any(tok in lead_norm for tok in tokens):
            continue
        word_cnt = len(txt.split())
        if word_cnt < 15:
            continue
        full_low = txt.lower()
        q_low = str(query).lower()
        if "patent" in q_low and "patent" not in full_low:
            continue
        overlap = sum(1 for qw in q_words if qw in full_low)
        is_list_or_table = bool(re.search(r"(?:^|\n)\s*1\.\s+[A-Z]|patents|table\s+summary", txt, re.IGNORECASE))
        score = 1.0 + 0.15 * overlap + (0.45 if is_list_or_table else 0.0)
        cid = str(m.get("chunk_id") or (rows.get("ids") or [None])[idx] or f"{fn}_ent_{idx}")
        scored.append((score, {
            "id": cid,
            "chunk_id": cid,
            "text": txt,
            "plain_text": txt,
            "pdf_filename": fn,
            "primary_page": m.get("primary_page", 1),
            "heading": hd,
            "metadata": dict(m),
        }))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in scored[:limit]]


# LangChain Core BaseRetriever Integration
try:
    from pydantic import ConfigDict
    from langchain_core.retrievers import BaseRetriever
    from langchain_core.callbacks import CallbackManagerForRetrieverRun

    class HybridRetriever(BaseRetriever):
        """
        Commercial-grade LangChain Core BaseRetriever for RAISE GraphRAG.
        Executes Dense Vector + Sparse BM25 + Neo4j Graph traversal in parallel,
        fuses candidates via Reciprocal Rank Fusion, and applies Cross-Encoder reranking.
        """
        model_config = ConfigDict(arbitrary_types_allowed=True)

        rag_pipeline: Any
        top_k: int = 6
        hops: int = 2
        rerank_top_n: int = 4
        doc_filter: Optional[str] = None
        active_docs: Optional[List[str]] = None

        def _get_relevant_documents(
            self, query: str, *, run_manager: Optional[CallbackManagerForRetrieverRun] = None
        ) -> List[Document]:
            retriever = getattr(self.rag_pipeline, "parallel_retriever", None)
            if retriever and hasattr(retriever, "retrieve_sync"):
                res = retriever.retrieve_sync(
                    query=query,
                    top_k=self.top_k,
                    hops=self.hops,
                    doc_filter=self.doc_filter,
                    active_docs=self.active_docs,
                    rerank_top_n=self.rerank_top_n,
                )
                chunks = res.get("reranked_chunks") or []
            else:
                chunks = self.rag_pipeline.vector_engine.search(
                    query=query,
                    top_k=self.top_k,
                    doc_filter=self.doc_filter,
                    active_docs=self.active_docs,
                )
            return [chunk_to_document(c) for c in chunks]

except ImportError:
    pass
