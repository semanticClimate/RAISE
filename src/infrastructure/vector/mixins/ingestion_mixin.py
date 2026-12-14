"""
ChromaDB Chunk Ingestion & Corpus Isolation Mixin
=================================================
Manages context-enriched chunk ingestion, proposition indexing, metadata attachment,
and strict database isolation between production corpora and benchmark evaluations.

Architectural Role & Guarantees:
--------------------------------
1. Database Isolation Boundary (`should_ingest`):
   - Rejects evaluation datasets, benchmark question suites, and synthetic testing files
     from being indexed into the production collection.
   - Prevents benchmark contamination and test-set leakage.

2. Production Chunk Ingestion (`ingest_chunks`):
   - Attaches complete provenance metadata: `doc_id`, `pdf_filename`, `primary_page`,
     `printed_page`, `heading`, `token_estimate`, `chunk_level`.
   - Supports proposition and atomic fact indexing with parent chunk backlinks for compact reports.

3. Benchmark Ingestion Pathway (`ingest_evaluation_chunks`):
   - Ingests external benchmark passages into dedicated isolated collections (e.g. `eval_qna_bge_large`)
     without corrupting the production academic knowledge base.

4. SQLite Batch Limiter:
   - Batches upserts in chunks of 2,000 items to respect ChromaDB's SQLite maximum parameter limit
     (`max_batch_size = 5,461`), preventing `ValueError` on large document batches.

How to Update or Tune:
----------------------
- To add a new excluded test pattern, add it to `should_ingest()`.
- To tune the upsert batch size, adjust `batch_size = 2000` in `ingest_chunks()`.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Dict, List
from src.core.config import models

logger = logging.getLogger("raise.vector.ingestion")


def should_ingest(file_path: str | Path) -> bool:
    """Enforces strict database isolation: ignores test suites, benchmarks, and evaluation files."""
    path_str = str(file_path).lower().replace("\\", "/")
    excluded_patterns = [
        "evaluation",
        "benchmark",
        "question_suite",
        "question suite",
        "raise-bench",
        f"{models.LLM_PROVIDER}-notebook",
        "benchmark_qa",
    ]
    return not any(pattern in path_str for pattern in excluded_patterns)


class VectorIngestionMixin:
    """Provides document chunk ingestion and benchmark isolation for ChromaDB."""

    def ingest_evaluation_chunks(
        self,
        chunks: List[Dict[str, Any]],
        collection_name: str,
        doc_id: str = "eval_corpus",
    ) -> int:
        """
        Securely ingests benchmark/evaluation passages into an isolated ChromaDB collection.
        Bypasses standard production doc_id rejection while strictly isolating from the
        production academic corpus.
        """
        if not chunks:
            return 0

        self.switch_collection(collection_name)
        col = self._get_collection()
        if col is None:
            return 0

        ids = []
        documents = []
        metadatas = []

        for idx, chunk in enumerate(chunks):
            cid = str(chunk.get("chunk_id") or f"{doc_id}_chk_{idx}")
            plain_text = chunk.get("plain_text") or chunk.get("text") or chunk.get("content") or ""
            if not plain_text.strip():
                continue

            heading_val = str(chunk.get("heading") or chunk.get("title") or "").strip()
            if heading_val:
                doc_text = f"title: {heading_val} | text: {plain_text}"
            else:
                doc_text = f"title: none | text: {plain_text}"

            ids.append(cid)
            documents.append(doc_text)
            meta = dict(chunk.get("metadata") or {})
            meta.update({
                "chunk_id": cid,
                "doc_id": str(chunk.get("doc_id") or doc_id),
                "pdf_filename": str(chunk.get("pdf_filename") or doc_id),
                "heading": heading_val or "Section",
                "primary_page": int(chunk.get("primary_page") or 1),
                "token_estimate": int(chunk.get("token_estimate") or len(plain_text.split())),
            })
            metadatas.append(meta)

        if not ids:
            return 0

        # Fast path: check existing IDs
        try:
            all_existing = set()
            chk_batch = 2000
            for i in range(0, len(ids), chk_batch):
                batch_res = col.get(ids=ids[i:i+chk_batch])
                if batch_res and "ids" in batch_res:
                    all_existing.update(batch_res["ids"])
            missing_indices = [i for i, c_id in enumerate(ids) if c_id not in all_existing]
            if not missing_indices:
                return len(ids)
            ids = [ids[i] for i in missing_indices]
            documents = [documents[i] for i in missing_indices]
            metadatas = [metadatas[i] for i in missing_indices]
        except Exception:
            pass

        embeddings = self.compute_embeddings(documents, is_query=False)

        batch_size = 2000
        total_inserted = 0
        for i in range(0, len(ids), batch_size):
            b_ids = ids[i:i+batch_size]
            b_docs = documents[i:i+batch_size]
            b_metas = metadatas[i:i+batch_size]
            b_embs = embeddings[i:i+batch_size]
            try:
                col.upsert(
                    ids=b_ids,
                    documents=b_docs,
                    embeddings=b_embs,
                    metadatas=b_metas,
                )
                total_inserted += len(b_ids)
            except Exception as e:
                logger.error("ChromaDB evaluation upsert failed for batch: %s", e, exc_info=True)
                raise RuntimeError(f"ChromaDB evaluation upsert failed: {e}") from e

        return total_inserted

    def ingest_chunks(
        self,
        chunks: List[Dict[str, Any]],
        doc_id: str = "default",
        index_propositions: bool = False,
    ) -> int:
        """
        Add context-enriched document chunks into ChromaDB collection with full provenance metadata.
        Strictly rejects evaluation / benchmark files to prevent test contamination.
        Reuses precomputed late-chunked embeddings when present on chunks without recomputing.
        """
        if not chunks:
            return 0

        if not should_ingest(doc_id):
            print(f"⛔ [ChromaDB Isolation] Ingestion rejected for excluded evaluation doc_id: '{doc_id}'")
            return 0

        # Invalidate in-memory parent cache for doc_id before ingesting new/updated chunks
        try:
            from src.infrastructure.vector.mixins.search_mixin import invalidate_parent_cache
            invalidate_parent_cache(doc_id)
        except Exception:
            pass

        ids = []
        documents = []
        metadatas = []
        provided_embeddings: List[Optional[List[float]]] = []
        index_props = index_propositions or os.getenv("RAISE_INDEX_PROPOSITIONS", "0").lower() in ("1", "true")

        for idx, chunk in enumerate(chunks):
            pdf_fname = str(chunk.get("pdf_filename", doc_id))
            if not should_ingest(pdf_fname):
                continue
            cid = str(chunk.get("chunk_id") or f"{doc_id}_chk_{idx}")
            plain_text = chunk.get("plain_text") or chunk.get("text") or ""
            heading_val = (chunk.get("heading") or "").strip()
            enriched_text = chunk.get("contextualized_content") or chunk.get("enriched_text") or plain_text
            doc_title_clean = pdf_fname.replace("-", " ").replace("_", " ").replace(".pdf", "").strip()

            if heading_val and not enriched_text.startswith("title:"):
                enriched_text = f"title: {doc_title_clean} - {heading_val} | text: {plain_text}"
            
            if not plain_text.strip():
                continue

            ids.append(cid)
            documents.append(enriched_text)
            metadatas.append({
                "chunk_id": cid,
                "doc_id": doc_id,
                "parent_chunk_id": str(chunk.get("parent_chunk_id") or ""),
                "chunk_level": str(chunk.get("chunk_level") or "child"),
                "chunking_strategy": str(chunk.get("chunking_strategy") or "gga_hybrid"),
                "pdf_filename": str(chunk.get("pdf_filename", doc_id)),
                "university": str(chunk.get("university", "Institution")),
                "heading": str(chunk.get("heading", f"Section {idx+1}")),
                "primary_page": int(chunk.get("primary_page", chunk.get("source_pages", [1])[0] if chunk.get("source_pages") else 1)),
                "printed_page": str(chunk.get("printed_page") or ""),
                "token_estimate": int(chunk.get("token_estimate", len(plain_text.split()))),
                "recommended_task": str(chunk.get("recommended_task", "general")),
                "page_image_path": str(chunk.get("page_image_path") or ""),
                "has_visual_elements": bool(chunk.get("has_visual_elements", False)),
            })

            # Check for valid precomputed late-chunk embedding
            pre_emb = chunk.get("embedding")
            if pre_emb and self.validate_embedding_vector(pre_emb, self.dimension):
                provided_embeddings.append(list(pre_emb))
            else:
                provided_embeddings.append(None)

            # Optional fine-grained proposition/atomic fact indexing with parent backlinks (applied when enabled for compact reports <= 400 chunks)
            props = chunk.get("propositions") or chunk.get("atomic_facts") or []
            if index_props and isinstance(props, list) and len(chunks) <= 400:
                for p_idx, p_item in enumerate(props):
                    p_str = (p_item.get("text") or p_item.get("plain_text") or "") if isinstance(p_item, dict) else str(p_item)
                    p_str = p_str.strip()
                    if p_str and p_str != plain_text.strip():
                        p_id = f"{cid}_prop_{p_idx}"
                        ids.append(p_id)
                        documents.append(f"title: {doc_title_clean} - {heading_val} | text: {p_str}")
                        metadatas.append({
                            "chunk_id": p_id,
                            "doc_id": doc_id,
                            "parent_chunk_id": cid,
                            "chunk_level": "proposition",
                            "chunking_strategy": str(chunk.get("chunking_strategy") or "gga_hybrid"),
                            "pdf_filename": str(chunk.get("pdf_filename", doc_id)),
                            "university": str(chunk.get("university", "Institution")),
                            "heading": str(chunk.get("heading", f"Section {idx+1}")),
                            "primary_page": int(chunk.get("primary_page", chunk.get("source_pages", [1])[0] if chunk.get("source_pages") else 1)),
                            "printed_page": str(chunk.get("printed_page") or ""),
                            "token_estimate": len(p_str.split()),
                            "recommended_task": "fact_lookup",
                        })
                        provided_embeddings.append(None)

        if not ids:
            return 0

        # Fast path: check if chunks are already indexed in persistent ChromaDB collection
        col = self._get_collection()
        total_items = self.count()
        if col is not None and total_items > 0:
            try:
                all_existing = set()
                chk_batch = 2000
                for i in range(0, len(ids), chk_batch):
                    batch_res = col.get(ids=ids[i:i+chk_batch])
                    if batch_res and "ids" in batch_res:
                        all_existing.update(batch_res["ids"])
                missing_indices = [i for i, cid in enumerate(ids) if cid not in all_existing]
                if not missing_indices:
                    return len(ids)
                ids = [ids[i] for i in missing_indices]
                documents = [documents[i] for i in missing_indices]
                metadatas = [metadatas[i] for i in missing_indices]
                provided_embeddings = [provided_embeddings[i] for i in missing_indices]
            except Exception as ex:
                logger.debug("ChromaDB ID lookup notice: %s", ex)

        # Batch-compute embeddings only for items lacking valid precomputed vectors
        to_compute_indices = [i for i, emb in enumerate(provided_embeddings) if emb is None]
        if to_compute_indices:
            to_compute_docs = [documents[i] for i in to_compute_indices]
            to_compute_metas = [metadatas[i] for i in to_compute_indices]
            if hasattr(self, "compute_chunk_embeddings"):
                computed_vectors = self.compute_chunk_embeddings(to_compute_docs, metadatas=to_compute_metas)
            else:
                computed_vectors = self.compute_embeddings(to_compute_docs, is_query=False)
            for idx_comp, orig_idx in enumerate(to_compute_indices):
                provided_embeddings[orig_idx] = computed_vectors[idx_comp]

        embeddings = provided_embeddings

        if col is not None:
            batch_size = 512
            total_inserted = 0
            for b_start in range(0, len(ids), batch_size):
                b_end = b_start + batch_size
                b_ids = ids[b_start:b_end]
                b_docs = documents[b_start:b_end]
                b_metas = metadatas[b_start:b_end]
                b_embs = embeddings[b_start:b_end]
                try:
                    col.upsert(
                        ids=b_ids,
                        documents=b_docs,
                        embeddings=b_embs,
                        metadatas=b_metas,
                    )
                    total_inserted += len(b_ids)
                except Exception as e:
                    logger.error("ChromaDB upsert failed for batch %d-%d: %s", b_start, b_end, e, exc_info=True)
                    raise RuntimeError(f"ChromaDB chunk upsert failed: {e}") from e

            # Refresh parent cache after successful upsert
            try:
                from src.infrastructure.vector.mixins.search_mixin import invalidate_parent_cache
                invalidate_parent_cache(doc_id)
            except Exception:
                pass

            return total_inserted

        # Refresh parent cache after successful ingestion
        try:
            from src.infrastructure.vector.mixins.search_mixin import invalidate_parent_cache
            invalidate_parent_cache(doc_id)
        except Exception:
            pass

        return len(ids)
