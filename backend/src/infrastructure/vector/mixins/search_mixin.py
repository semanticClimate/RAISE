"""
ChromaDB Dense Similarity Search & Contextual Boosting Mixin
============================================================
Executes dense vector cosine similarity search with active workspace scoping,
target page resolution, and heuristic intent-based candidate boosting.

Architectural Role & Search Pipeline:
-------------------------------------
1. Strict Workspace Scoping:
   - If `active_docs` is explicitly empty (`[]`), returns 0 candidates to guarantee zero
     unauthorized retrieval when no documents are active in the session drawer.

2. Document Name Normalization:
   - Canonical filename mapping resolves discrepancies between user references, filesystem names,
     and database slugs (e.g. "Annual Report 2021-22.pdf" vs "annual_report_2021_22").

3. Query-Aware Heuristic Boosting:
   - Contact Info Boost: Phone numbers and email regex matches boosted (+0.20 to +0.40).
   - Author / Title Page Boost: Page 1 and title sections boosted (+0.35) for identity queries.
   - Tabular / Financial Schedule Boost: Markdown table pipes and schedule tokens boosted (+0.30 to +0.50).
   - Explicit Page Retrieval: Direct page queries ("page 131") trigger targeted direct metadata lookups
     guaranteeing 100% recall for physical and printed page targets.

4. Multi-Resolution Macro Hydration Backlinks:
   - For child chunks containing `parent_chunk_id`, fetches and attaches parent section context
     for downstream cross-encoder reranking.

How to Update or Tune:
----------------------
- To add a new intent boosting rule, add regex patterns in `search()`.
- To adjust the baseline fetch multiplier, modify `n_fetch = min(max(top_k * 6, 35), total_items)`.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("raise.vector.search")

_PARENT_CHUNK_CACHE: Dict[str, Dict[str, str]] = {}


def invalidate_parent_cache(doc_id: Optional[str] = None) -> None:
    """
    Invalidates in-memory parent chunk cache.
    If doc_id is provided, invalidates entries matching doc_id or its normalized stem.
    If doc_id is None, clears the entire parent cache.
    """
    global _PARENT_CHUNK_CACHE
    if doc_id is None:
        _PARENT_CHUNK_CACHE.clear()
        logger.debug("Cleared entire _PARENT_CHUNK_CACHE.")
    else:
        clean_stem = re.sub(r"[^a-zA-Z0-9]", "_", Path(doc_id).stem)[:40]
        keys_to_remove = [
            k for k in _PARENT_CHUNK_CACHE
            if k == doc_id or k == clean_stem or k.startswith(f"{clean_stem}_") or clean_stem in k
        ]
        for k in keys_to_remove:
            _PARENT_CHUNK_CACHE.pop(k, None)
        logger.debug("Invalidated parent cache keys for %s: %s", doc_id, keys_to_remove)


def _hydrate_parent_context(
    col: Any,
    candidates: List[Dict[str, Any]],
) -> None:
    """
    Multi-Resolution Parent-Child Resolution:
    1. Queries ChromaDB for proposition -> child chunk backlinks or any parents indexed in vector store.
    2. Falls back to cached {processed_dir}/chunks/{doc_id}_parent_chunks.json for child -> parent links.
    """
    needed_pairs = [
        (c, c.get("metadata", {}).get("parent_chunk_id"))
        for c in candidates
        if c.get("metadata", {}).get("parent_chunk_id")
    ]
    if not needed_pairs:
        return

    all_pids = list({pid for _, pid in needed_pairs if pid})
    p_map: Dict[str, str] = {}

    # 1. Check ChromaDB collection
    if col is not None:
        try:
            parent_res = col.get(ids=all_pids, include=["documents"])
            if parent_res and parent_res.get("ids"):
                for pid, pdoc in zip(parent_res["ids"], parent_res["documents"]):
                    if pdoc:
                        p_map[pid] = pdoc
        except Exception:
            pass

    # 2. Check disk-cached {doc_id}_parent_chunks.json for unresolved parent IDs
    unresolved = [pid for pid in all_pids if pid not in p_map]
    if unresolved:
        from src.core.config import PROCESSED_DIR

        chunks_dir = PROCESSED_DIR / "chunks"
        if chunks_dir.exists():
            for c, pid in needed_pairs:
                if pid not in unresolved or pid in p_map:
                    continue
                meta = c.get("metadata", {})
                doc_id = meta.get("doc_id") or ""
                pdf_fn = meta.get("pdf_filename") or ""
                doc_stems = [
                    doc_id,
                    re.sub(r"[^a-zA-Z0-9]", "_", doc_id)[:40],
                    Path(pdf_fn).stem if pdf_fn else "",
                    re.sub(r"[^a-zA-Z0-9]", "_", Path(pdf_fn).stem)[:40] if pdf_fn else "",
                ]
                doc_stems = [s for s in dict.fromkeys(doc_stems) if s]

                # Check if already in cache
                found_in_cache = False
                for stem in doc_stems:
                    if stem in _PARENT_CHUNK_CACHE:
                        if pid in _PARENT_CHUNK_CACHE[stem]:
                            p_map[pid] = _PARENT_CHUNK_CACHE[stem][pid]
                            found_in_cache = True
                            break

                if found_in_cache:
                    continue

                # Locate parent chunks JSON file
                parent_file = None
                for stem in doc_stems:
                    cand = chunks_dir / f"{stem}_parent_chunks.json"
                    if cand.exists() and cand.is_file():
                        parent_file = cand
                        break

                if not parent_file:
                    for stem in doc_stems:
                        matches = list(chunks_dir.glob(f"*{stem}*parent_chunks.json"))
                        if matches:
                            parent_file = matches[0]
                            break

                if parent_file:
                    try:
                        p_data = json.loads(parent_file.read_text(encoding="utf-8"))
                        file_cache: Dict[str, str] = {}
                        for p_item in p_data:
                            cid = p_item.get("chunk_id")
                            ctxt = p_item.get("plain_text") or p_item.get("contextualized_content") or p_item.get("text") or ""
                            if cid and ctxt:
                                file_cache[cid] = ctxt
                        for stem in doc_stems:
                            _PARENT_CHUNK_CACHE[stem] = file_cache
                        if pid in file_cache:
                            p_map[pid] = file_cache[pid]
                    except Exception as e:
                        logger.debug("Failed reading parent chunks file %s: %s", parent_file, e)

    # Attach parent_context to candidates
    for c, pid in needed_pairs:
        if pid and pid in p_map and p_map[pid]:
            c["parent_context"] = p_map[pid]


class VectorSearchMixin:
    """Provides dense similarity search and intent-aware boosting for ChromaDB."""

    def invalidate_parent_cache(self, doc_id: Optional[str] = None) -> None:
        """Expose parent cache invalidation on VectorSearchMixin."""
        invalidate_parent_cache(doc_id)

    def search(
        self,
        query: str,
        top_k: int = 5,
        university_filter: Optional[str] = None,
        doc_filter: Optional[str] = None,
        active_docs: Optional[List[str]] = None,
        task_type: str = "search",
    ) -> List[Dict[str, Any]]:
        """
        Perform dense vector cosine similarity search with active document workspace scoping.
        """
        if not query.strip():
            return []

        # Strict drawer isolation: If active_docs is explicitly empty, return zero hits
        if active_docs is not None and len(active_docs) == 0:
            return []

        # Pass raw query directly to compute_embeddings; fall back cleanly if custom subclass omits task_type
        try:
            query_emb = self.compute_embeddings([query], is_query=True, task_type=task_type)[0]
        except TypeError:
            query_emb = self.compute_embeddings([query], is_query=True)[0]
        results = []

        col = self._get_collection()
        total_items = self.count()

        if col is not None and total_items > 0:
            try:
                # Dynamic canonical mapping for document filenames across formats via Knowledge Catalog
                doc_name_map = {}
                try:
                    from src.features.catalog.knowledge_catalog import KnowledgeCatalogRegistry
                    for prof in KnowledgeCatalogRegistry.get_instance().get_all_profiles():
                        c_key = re.sub(r"[^a-zA-Z0-9]", "", prof.filename.lower())
                        doc_name_map[c_key] = prof.filename
                        if prof.document_id:
                            doc_name_map[re.sub(r"[^a-zA-Z0-9]", "", prof.document_id.lower())] = prof.filename
                except Exception:
                    pass

                def _canonical_names(val: str) -> List[str]:
                    c_clean = re.sub(r"[^a-zA-Z0-9]", "", str(val).lower())
                    names = [val, val.replace(" ", "_"), val.replace("_", " ")]
                    for k, mapped in doc_name_map.items():
                        if k in c_clean or c_clean in k:
                            names.append(mapped)
                    return list(dict.fromkeys(names))

                where_clause = None
                if doc_filter and doc_filter != "ALL":
                    norm_filter = _canonical_names(doc_filter)
                    if len(norm_filter) == 1:
                        where_clause = {"pdf_filename": norm_filter[0]}
                    else:
                        where_clause = {"pdf_filename": {"$in": norm_filter}}
                elif active_docs and len(active_docs) > 0:
                    active_candidates = []
                    for ad in active_docs:
                        active_candidates.extend(_canonical_names(ad))
                    active_list = list(dict.fromkeys(active_candidates))
                    if len(active_list) == 1:
                        where_clause = {"pdf_filename": active_list[0]}
                    else:
                        where_clause = {"pdf_filename": {"$in": active_list}}

                # Expand candidate fetch size to avoid dense starvation on specific keywords/contact info
                n_fetch = min(max(top_k * 6, 35), total_items)
                chroma_res = None
                if where_clause:
                    try:
                        chroma_res = col.query(
                            query_embeddings=[query_emb],
                            n_results=min(n_fetch, total_items),
                            where=where_clause,
                            include=["documents", "metadatas", "distances"],
                        )
                    except Exception:
                        chroma_res = None

                # Fallback search across collection ONLY if NO active_docs or doc_filter was specified
                if not where_clause and (not chroma_res or not chroma_res.get("ids") or len(chroma_res["ids"][0]) == 0):
                    chroma_res = col.query(
                        query_embeddings=[query_emb],
                        n_results=n_fetch,
                        include=["documents", "metadatas", "distances"],
                    )

                if chroma_res and chroma_res.get("ids") and len(chroma_res["ids"][0]) > 0:
                    ret_ids = chroma_res["ids"][0]
                    ret_docs = chroma_res["documents"][0]
                    ret_meta = chroma_res["metadatas"][0]
                    ret_dists = chroma_res["distances"][0] if "distances" in chroma_res else [0.2] * len(ret_ids)

                    # Intent detection for hybrid keyword/entity boosting
                    q_lower = query.lower()
                    is_contact_query = bool(
                        re.search(
                            r"\b(phone(?:\s*number)?|mobile(?:\s*number)?|contact(?:\s*(?:info|information|details|number|no\.?))?|email|e-mail|telephone|tel\.?\s*no\.?|helpline)\b",
                            q_lower,
                        )
                    )
                    is_author_query = bool(
                        re.search(
                            r"\b(author|who is|whose|candidate(?:\s+name)?|(?:full|applicant)\s+name|profile|bio|cv|resume)\b",
                            q_lower,
                        )
                    )
                    is_structure_query = bool(re.search(r"\b(layer|layers|architecture|checklist|overview)\b", q_lower))
                    is_table_query = bool(re.search(r"\b(table|schedule|figure|tabular|counts|enrolled|enrollment|admitted|outlay|publications|subcategories)\b", q_lower))

                    candidates = []
                    for cid, doc, meta, dist in zip(ret_ids, ret_docs, ret_meta, ret_dists):
                        meta_pdf = str(meta.get("pdf_filename", ""))
                        meta_doc_id = str(meta.get("doc_id", ""))
                        meta_uni = str(meta.get("university", ""))

                        # Active document filter
                        if active_docs and len(active_docs) > 0:
                            clean_pdf = re.sub(r"[^a-zA-Z0-9]", "", meta_pdf.lower())
                            clean_doc = re.sub(r"[^a-zA-Z0-9]", "", meta_doc_id.lower())
                            matched_active = False
                            for ad in active_docs:
                                clean_ad = re.sub(r"[^a-zA-Z0-9]", "", str(ad).lower())
                                clean_stem = re.sub(r"[^a-zA-Z0-9]", "", Path(ad).stem.lower())
                                if clean_ad in clean_pdf or clean_pdf in clean_ad or clean_stem in clean_doc or clean_doc in clean_stem:
                                    matched_active = True
                                    break
                            if not matched_active:
                                continue

                        # Single document filter
                        if doc_filter and doc_filter != "ALL":
                            clean_df = re.sub(r"[^a-zA-Z0-9]", "", str(doc_filter).lower())
                            clean_pdf = re.sub(r"[^a-zA-Z0-9]", "", meta_pdf.lower())
                            clean_doc = re.sub(r"[^a-zA-Z0-9]", "", meta_doc_id.lower())
                            if clean_df not in clean_pdf and clean_pdf not in clean_df and clean_df not in clean_doc and clean_doc not in clean_df:
                                continue

                        # University filter
                        if university_filter and university_filter.lower() not in meta_uni.lower():
                            continue

                        # ChromaDB cosine distance: dist = 1.0 - cos_sim
                        base_sim = max(0.0, min(1.0, 1.0 - dist))
                        boost = 0.0
                        doc_lower = doc.lower()

                        # Contact information boost
                        if is_contact_query:
                            if re.search(r"(?i)\b(?:phone|tel|mobile|call|contact)[\s:]*(\+?\d[\d\s\-\(\)]{7,}\d)\b", doc) or re.search(r"\b(?:\+91[\-\s]?)?[6789]\d{9}\b", doc):
                                boost += 0.40
                            if re.search(r"[\w\.-]+@[\w\.-]+\.\w+", doc):
                                boost += 0.25
                            if any(k in doc_lower for k in ["phone", "mobile", "contact", "tel"]):
                                boost += 0.20

                        # Author / candidate identity boost
                        if is_author_query:
                            pno = int(meta.get("primary_page", 1))
                            if pno == 1 or "p001" in cid:
                                boost += 0.35

                        # Structural / Checklist / Layers boost
                        if is_structure_query:
                            if "checklist" in q_lower and ("checklist" in doc_lower or "### extracted table" in doc_lower):
                                boost += 0.35
                            if ("layer" in q_lower or "architecture" in q_lower) and ("layer" in doc_lower or "architecture" in doc_lower):
                                boost += 0.30

                        # Tabular & Schedule Data boost
                        if is_table_query:
                            if "### extracted table data" in doc_lower or "| --- |" in doc:
                                boost += 0.30
                            t_num_match = re.search(r"(table\s*\d+(?:\.\d+)?|schedule\s*\d+(?:\.\d+)?)", q_lower)
                            if t_num_match and t_num_match.group(1) in doc_lower:
                                boost += 0.50

                        # Target Page Boost (supports both PDF physical page and document printed page)
                        page_match = re.search(r"\bpage\s*(?:no\.?|number|#)?\s*(\d+)\b", q_lower)
                        if page_match:
                            target_page_num = int(page_match.group(1))
                            p_page = int(meta.get("primary_page", 1))
                            d_page = str(meta.get("printed_page", "")).strip()
                            if p_page == target_page_num or d_page == str(target_page_num):
                                boost += 0.85

                        final_score = round(base_sim + boost, 4)
                        cand_entry: Dict[str, Any] = {
                            "id": cid,
                            "chunk_id": cid,
                            "text": doc,
                            "similarity": round(base_sim, 4),
                            "boosted_score": final_score,
                            "metadata": meta,
                        }
                        if meta.get("page_image_path"):
                            cand_entry["page_image_path"] = meta["page_image_path"]
                        if meta.get("has_visual_elements"):
                            cand_entry["has_visual_elements"] = bool(meta["has_visual_elements"])
                        candidates.append(cand_entry)

                    # Direct target page retrieval guarantees 100% recall for explicit page requests (PDF or Doc page)
                    page_query_match = re.search(r"\bpage\s*(?:no\.?|number|#)?\s*(\d+)\b", q_lower)
                    if page_query_match:
                        target_p = int(page_query_match.group(1))
                        for target_cond in [{"primary_page": target_p}, {"printed_page": str(target_p)}]:
                            try:
                                p_filter = dict(target_cond)
                                if doc_filter and doc_filter != "ALL":
                                    p_filter = {"$and": [{"pdf_filename": doc_filter}, target_cond]}
                                elif active_docs and len(active_docs) == 1:
                                    p_filter = {"$and": [{"pdf_filename": active_docs[0]}, target_cond]}
                                elif active_docs and len(active_docs) > 1:
                                    p_filter = {"$and": [{"pdf_filename": {"$in": active_docs}}, target_cond]}
                                
                                direct_page_res = col.get(where=p_filter, include=["documents", "metadatas"])
                                if direct_page_res and direct_page_res.get("ids"):
                                    existing_ids = {c["id"] for c in candidates}
                                    for d_id, d_doc, d_meta in zip(direct_page_res["ids"], direct_page_res["documents"], direct_page_res["metadatas"]):
                                        if d_id not in existing_ids:
                                            direct_entry: Dict[str, Any] = {
                                                "id": d_id,
                                                "chunk_id": d_id,
                                                "text": d_doc,
                                                "similarity": 0.95,
                                                "boosted_score": 1.95,
                                                "metadata": d_meta,
                                            }
                                            if isinstance(d_meta, dict) and d_meta.get("page_image_path"):
                                                direct_entry["page_image_path"] = d_meta["page_image_path"]
                                            if isinstance(d_meta, dict) and d_meta.get("has_visual_elements"):
                                                direct_entry["has_visual_elements"] = bool(d_meta["has_visual_elements"])
                                            candidates.append(direct_entry)
                            except Exception:
                                pass

                    # Sort by boosted score descending
                    candidates.sort(key=lambda x: x["boosted_score"], reverse=True)

                    # Return top-k (expanded for table queries or small doc filter)
                    effective_k = min(len(candidates), max(top_k, 12) if (is_table_query or (doc_filter and len(candidates) <= 20)) else top_k)
                    top_candidates = candidates[:effective_k]

                    # Multi-Resolution Parent-Child Resolution: attach parent context if present
                    _hydrate_parent_context(col, top_candidates)

                    return top_candidates

            except Exception as e:
                print(f"ChromaDB search notice: {e}")

        return results

    def get_active_workspace_documents(self) -> List[str]:
        """
        Returns the list of active documents registered in the system manifest.
        Excludes synthetic test artifacts (e.g. test_sample.pdf).
        """
        try:
            from src.api.context import is_test_document
            from src.core.config import settings
            manifest_file = settings.processed_dir / "ingested_manifest.json"
            if manifest_file.exists():
                import json
                data = json.loads(manifest_file.read_text(encoding="utf-8"))
                docs = data.get("ready_documents", [])
                return [
                    d.get("filename", "")
                    for d in docs
                    if isinstance(d, dict) and d.get("filename") and not is_test_document(d.get("filename", ""))
                ]
        except Exception:
            pass
        return []
