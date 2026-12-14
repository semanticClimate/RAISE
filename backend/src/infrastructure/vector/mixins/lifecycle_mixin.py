"""
ChromaDB Document Vector Lifecycle & Deletion Mixin
===================================================
Manages document vector purging, collection reset, and lifecycle cleanup across ChromaDB.

Architectural Role & Guarantees:
--------------------------------
1. Granular Document Deletion (`delete_document`):
   - Multi-phase document vector removal:
     * Phase 1: Matches and deletes by `pdf_filename` metadata.
     * Phase 2: Matches and deletes by `doc_id` metadata.
     * Phase 3: Matches and deletes by chunk ID prefix.
   - Prevents stale or phantom vector chunks from lingering after document deletion.

2. Collection Reset (`reset_collection`):
   - Deletes and re-creates the collection with cosine similarity space (`metadata={"hnsw:space": "cosine"}`).

3. Interface Compliance (`purge_document_vectors`):
   - Directly satisfies the `IVectorStore` interface required by ingestion and lifecycle orchestrators.

How to Update or Tune:
----------------------
- To configure alternative distance spaces (e.g. l2, ip), modify the HNSW space in `reset_collection()`.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional


class VectorLifecycleMixin:
    """Provides document vector deletion, purge, and collection reset operations for ChromaDB."""

    def delete_document(self, pdf_filename: str, doc_id: Optional[str] = None) -> int:
        """
        Deletes all chunks and embeddings associated with a document from ChromaDB.
        Returns the count of purged vector items.
        """
        col = self._get_collection()
        if col is None:
            return 0
        deleted_count = 0
        target_doc_id = doc_id or re.sub(r"[^a-zA-Z0-9]", "_", Path(pdf_filename).stem)[:40]
        try:
            # 1. Check by pdf_filename metadata
            try:
                res1 = col.get(where={"pdf_filename": pdf_filename}, include=[])
                if res1 and res1.get("ids"):
                    col.delete(ids=res1["ids"])
                    deleted_count += len(res1["ids"])
            except Exception:
                pass

            # 2. Check by doc_id metadata
            try:
                res2 = col.get(where={"doc_id": target_doc_id}, include=[])
                if res2 and res2.get("ids"):
                    col.delete(ids=res2["ids"])
                    deleted_count += len(res2["ids"])
            except Exception:
                pass

            # 3. Check by chunk ID and metadata safeguards (safeguards against deleting sibling documents with overlapping stems)
            try:
                all_res = col.get(include=["metadatas"])
                all_ids = all_res.get("ids", [])
                all_metas = all_res.get("metadatas", []) or [{}] * len(all_ids)
                matching_ids = []
                chunk_suffix_pattern = re.compile(
                    rf"^{re.escape(target_doc_id)}_(chk_\d+|p\d+|parent_|child_|prop_|rec_\d+|sec_|section_|tbl_|fig_|fixed_\d+|roster_anchor_|parent_roster_anchor_)",
                    re.IGNORECASE,
                )

                for cid, meta in zip(all_ids, all_metas):
                    meta = meta or {}
                    m_doc = meta.get("doc_id")
                    m_pdf = meta.get("pdf_filename")

                    # If metadata explicitly belongs to a different document, protect it
                    if m_doc and m_doc != target_doc_id:
                        continue
                    if m_pdf and m_pdf != pdf_filename:
                        continue

                    # If metadata positively matches target, include it
                    if (m_doc and m_doc == target_doc_id) or (m_pdf and m_pdf == pdf_filename):
                        matching_ids.append(cid)
                    # If ID strictly matches target_doc_id or standard chunk naming pattern for target_doc_id
                    elif cid == target_doc_id or chunk_suffix_pattern.match(cid):
                        matching_ids.append(cid)

                if matching_ids:
                    col.delete(ids=list(set(matching_ids)))
                    deleted_count += len(set(matching_ids))
            except Exception:
                pass

        except Exception as e:
            print(f"Error deleting document from ChromaDB: {e}")

        try:
            from src.infrastructure.vector.mixins.search_mixin import invalidate_parent_cache
            invalidate_parent_cache(target_doc_id)
        except Exception:
            pass

        return deleted_count

    def reset_collection(self):
        """Clears and re-creates active ChromaDB collection with cosine HNSW space."""
        try:
            from src.infrastructure.vector.mixins.search_mixin import invalidate_parent_cache
            invalidate_parent_cache(None)
        except Exception:
            pass

        if getattr(self, "collection", None) is not None and getattr(self, "client", None) is not None:
            try:
                self.client.delete_collection(self.collection_name)
                self.collection = self.client.create_collection(
                    self.collection_name,
                    metadata={"hnsw:space": "cosine"},
                )
            except Exception:
                pass

    def purge_document_vectors(self, doc_id: str) -> int:
        """Satisfies IVectorStore interface by purging all vector representations for doc_id."""
        return self.delete_document(pdf_filename=doc_id, doc_id=doc_id)
