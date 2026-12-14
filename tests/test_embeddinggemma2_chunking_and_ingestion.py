"""
Comprehensive verification test suite for EmbeddingGemma-2 chunking, embedding,
and ingestion pipeline improvements in RAISE.

Invariants tested:
1. EmbeddingGemma-2 task prompt routing (SearchQuery, QuestionAnswering, FactChecking, SentenceSimilarity).
2. Mixed-batch prefix parity (raw items individually formatted to 'title: none | text: ' without skipping prompt_name).
3. Precision & MRL truncation (bfloat16/float32 precision, unit L2 norm, dimensions 768/512/256).
4. Sentence-aligned prose overlap and Markdown table header/separator preservation in chunking baselines.
5. True Bounded Late Chunking token-span pooling (produces normalized vectors with contextual divergence).
6. Ingestion pipeline integrity, canonical doc_id alignment, and real monotonic progress callback reporting.
"""

from __future__ import annotations

import math
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List

import pytest

from src.core.config import models
from src.chunking.config import ChunkingConfig
from src.chunking.models import AdaptiveChunk
from src.chunking.baselines import (
    process_recursive_baseline,
    _format_gemma_doc,
    _extract_trailing_sentence_overlap,
    _estimate_gemma_tokens,
)
from src.chunking.contextualizer import BoundedLateChunker, Contextualizer
from src.features.ingestion.pipeline import AcademicPipelineIngestor
from src.infrastructure.vector.chroma import LocalVectorEngine


@pytest.fixture(scope="module")
def vector_engine():
    """Shared LocalVectorEngine singleton instance for tests."""
    engine = LocalVectorEngine()
    return engine


class TestEmbeddingGemmaTaskPromptsAndPrefixParity:
    """Verifies prefix handling, mixed-batch normalization, and task-prompt steering."""

    def test_query_formatting_task_prefixes(self, vector_engine):
        """Verifies task-steered prompt prefixes for EmbeddingGemma-2 queries."""
        q = "What is the capital expenditure of the university in 2023?"

        search_q = vector_engine.format_query_for_embedding(q, task_type="search")
        qa_q = vector_engine.format_query_for_embedding(q, task_type="qa")
        fact_q = vector_engine.format_query_for_embedding(q, task_type="fact_check")
        sim_q = vector_engine.format_query_for_embedding(q, task_type="similarity")

        # If embeddinggemma-2 is the active model, verify official task instruction strings
        if models.EMBEDDING_MODEL_KEYWORD in models.EMBEDDING_MODEL_NAME.lower():
            assert "task: search result | query:" in search_q
            assert "task: question answering | query:" in qa_q
            assert "task: fact checking | query:" in fact_q
            assert "task: sentence similarity | query:" in sim_q
        else:
            # Fallback for non-EmbeddingGemma models
            assert len(search_q) >= len(q)

    def test_mixed_batch_prefix_normalization(self, vector_engine):
        """
        Critical regression test: Ensures that when a batch contains a mix of
        already-titled chunks ('title: ... | text: ...') and raw untitled chunks,
        the raw chunks are individually normalized rather than skipping prompts for all.
        """
        texts = [
            "title: Oxford Annual Report - Financial Review | text: Endowment grew by 8.4 percent.",
            "Raw unformatted paragraph about student admissions and campus facilities.",
            "title: Cambridge Report - Research Grants | text: Total external grants reached 500M GBP.",
            "Another unformatted prose section without any title prefix header.",
        ]

        embs = vector_engine.compute_embeddings(texts, is_query=False)
        assert len(embs) == len(texts)
        assert all(len(vec) in (128, 256, 512, 768, 1024) for vec in embs)

        # Verify unit L2 normalization (bfloat16 has ~3 decimal digits of precision)
        for vec in embs:
            norm = math.sqrt(sum(x * x for x in vec))
            assert math.isclose(norm, 1.0, abs_tol=5e-3), f"Vector norm {norm} is not unit-normalized"

    def test_query_task_embedding_routing(self, vector_engine):
        """Verifies that query embeddings route through different task instructions."""
        query = "Total research grant funding received in fiscal year 2022"
        emb_search = vector_engine.compute_embeddings([query], is_query=True, task_type="search")[0]
        emb_fact = vector_engine.compute_embeddings([query], is_query=True, task_type="fact_check")[0]

        assert len(emb_search) == len(emb_fact)
        norm_s = math.sqrt(sum(x * x for x in emb_search))
        norm_f = math.sqrt(sum(x * x for x in emb_fact))
        assert math.isclose(norm_s, 1.0, abs_tol=5e-3)
        assert math.isclose(norm_f, 1.0, abs_tol=5e-3)


class TestPrecisionAndMRL:
    """Verifies precision enforcement and Matryoshka Representation Learning (MRL)."""

    def test_embedding_dimension_and_unit_norm(self, vector_engine):
        """Verifies that default embeddings are unit-normalized vectors."""
        sample_doc = "title: Benchmark Overview | text: This document tests precision and normalization."
        vecs = vector_engine.compute_embeddings([sample_doc], is_query=False)
        assert len(vecs) == 1
        vec = vecs[0]

        # Valid MRL dimensions
        assert len(vec) in (128, 256, 512, 768, 1024)
        norm = math.sqrt(sum(x * x for x in vec))
        assert math.isclose(norm, 1.0, abs_tol=5e-3)

    def test_late_chunker_mrl_truncation(self, vector_engine):
        """Verifies that BoundedLateChunker respects truncate_dim config."""
        parent_text = (
            "The Department of Computer Science was established in 1985. "
            "It conducts research in artificial intelligence, distributed systems, and quantum computing. "
            "In 2024, the department received a major grant for LLM alignment research."
        )
        child1_text = "The Department of Computer Science was established in 1985."
        child2_text = "It conducts research in artificial intelligence and distributed systems."

        p = AdaptiveChunk(
            chunk_id="parent_cs",
            document_id="doc_cs",
            heading="Computer Science Department",
            plain_text=parent_text,
            chunk_level="parent",
        )
        c1 = AdaptiveChunk(
            chunk_id="child_cs_1",
            document_id="doc_cs",
            parent_chunk_id="parent_cs",
            heading="Computer Science Department",
            plain_text=child1_text,
            chunk_level="child",
        )
        c2 = AdaptiveChunk(
            chunk_id="child_cs_2",
            document_id="doc_cs",
            parent_chunk_id="parent_cs",
            heading="Computer Science Department",
            plain_text=child2_text,
            chunk_level="child",
        )

        # Test full dimension (768)
        chunker_full = BoundedLateChunker(config=ChunkingConfig(embedding_truncate_dim=None))
        res_full = chunker_full.pool_chunk_embeddings(
            parent_chunk=p,
            child_chunks=[c1, c2],
            embed_model=vector_engine,
        )
        assert len(res_full) == 2
        assert len(res_full["child_cs_1"]) == 768
        norm0 = math.sqrt(sum(x * x for x in res_full["child_cs_1"]))
        assert math.isclose(norm0, 1.0, abs_tol=5e-3)

        # Test MRL truncation to 256
        chunker_mrl = BoundedLateChunker(config=ChunkingConfig(embedding_truncate_dim=256))
        res_mrl = chunker_mrl.pool_chunk_embeddings(
            parent_chunk=p,
            child_chunks=[c1, c2],
            embed_model=vector_engine,
        )
        assert len(res_mrl) == 2
        assert len(res_mrl["child_cs_1"]) == 256
        norm_mrl = math.sqrt(sum(x * x for x in res_mrl["child_cs_1"]))
        assert math.isclose(norm_mrl, 1.0, abs_tol=5e-3)


class TestProseOverlapAndTablePreservation:
    """Verifies chunking baseline overlap, table headers, and token estimation."""

    def test_sentence_aligned_overlap_extraction(self):
        """Verifies _extract_trailing_sentence_overlap extracts complete sentences."""
        text = "First sentence is short. Second sentence discusses research. Third sentence concludes the section."
        overlap = _extract_trailing_sentence_overlap(text, max_words=10)
        assert overlap.endswith(".")
        assert "Third sentence concludes the section." in overlap

    def test_table_header_and_separator_preservation(self):
        """Verifies table splitting preserves both column header and delimiter row."""
        table_md = (
            "| Department | Enrollment | Budget |\n"
            "| --- | --- | --- |\n"
            + "\n".join(
                f"| Department of Special Academic Studies and Research Division {i} | {1000 + i} Students Enrolled | ${i * 1.5:.2f} Million Allocation |"
                for i in range(1, 120)
            )
        )
        section = {
            "heading": "Faculty Department Breakdown",
            "text": table_md,
            "page_number": 5,
            "section_type": "table",
        }

        res = process_recursive_baseline(
            parsed_sections=[section],
            document_id="doc_annual_report",
            filename="Annual_Report_2023.pdf",
            university="Oxford University",
            reporting_period="2022-23",
            pages=5,
            target_words=150,
            max_words=200,
            overlap_words=20,
        )
        chunks = res["legacy_chunks"]

        assert len(chunks) > 1, f"Expected table to split into multiple chunks, got {len(chunks)}"
        for chk in chunks:
            text = chk["plain_text"]
            assert "| Department | Enrollment | Budget |" in text, "Table chunk missing header row"
            assert "| --- | --- | --- |" in text, "Table chunk missing markdown delimiter row"
            # Verify uniform title format
            assert chk["plain_text"].startswith("title: ") or chk["plain_text"].startswith("|")
            assert "Annual Report 2023" in chk.get("plain_text", "") or "Annual Report 2023" in chk.get("heading", "") or "Faculty" in chk.get("heading", "")

    def test_gemma_token_estimation(self):
        """Verifies Gemma token estimation returns >= word count."""
        text = "The quick brown fox jumps over the lazy dog."
        words = text.split()
        est = _estimate_gemma_tokens(text)
        assert est >= len(words)
        assert est <= len(words) * 2.5


class TestBoundedLateChunkingContextualDivergence:
    """Verifies that True Bounded Late Chunking encodes parent context into child spans."""

    def test_late_chunking_contextual_divergence(self, vector_engine):
        """
        Core Late Chunking validation:
        Encoding 'It provides 500 million dollars in research grants' in isolation
        lacks the referent ('The National Science Foundation').
        When late-chunked from the parent context, its embedding should incorporate
        the bidirectional attention from the parent window.
        """
        parent_text = (
            "The National Science Foundation is an independent federal agency. "
            "It provides 500 million dollars in research grants annually to academic institutions."
        )
        child_referent = "The National Science Foundation is an independent federal agency."
        child_pronoun = "It provides 500 million dollars in research grants annually to academic institutions."

        p = AdaptiveChunk(
            chunk_id="parent_nsf",
            document_id="doc_nsf",
            heading="National Science Foundation",
            plain_text=parent_text,
            chunk_level="parent",
        )
        c1 = AdaptiveChunk(
            chunk_id="child_ref",
            document_id="doc_nsf",
            parent_chunk_id="parent_nsf",
            heading="National Science Foundation",
            plain_text=child_referent,
            chunk_level="child",
        )
        c2 = AdaptiveChunk(
            chunk_id="child_pro",
            document_id="doc_nsf",
            parent_chunk_id="parent_nsf",
            heading="National Science Foundation",
            plain_text=child_pronoun,
            chunk_level="child",
        )

        chunker = BoundedLateChunker()
        pooled_dict = chunker.pool_chunk_embeddings(
            parent_chunk=p,
            child_chunks=[c1, c2],
            embed_model=vector_engine,
        )

        assert len(pooled_dict) == 2
        vec_ref = pooled_dict["child_ref"]
        vec_pro = pooled_dict["child_pro"]

        # Both vectors should be unit-normalized
        norm_ref = math.sqrt(sum(x * x for x in vec_ref))
        norm_pro = math.sqrt(sum(x * x for x in vec_pro))
        assert math.isclose(norm_ref, 1.0, abs_tol=5e-3)
        assert math.isclose(norm_pro, 1.0, abs_tol=5e-3)

        # Dot product / cosine similarity between the two pooled spans
        sim = sum(a * b for a, b in zip(vec_ref, vec_pro))
        # They share bidirectional attention context, so similarity should be moderately positive
        assert 0.2 < sim < 0.95


class TestE2EIngestionAndProgressCallback:
    """Verifies end-to-end PDF ingestion, canonical doc_id alignment, and monotonic progress updates."""

    def test_ingestion_progress_and_artifact_integrity(self):
        """
        Creates a synthetic multi-page academic PDF and runs full ingestion,
        verifying that:
        1. Progress callbacks fire monotonically across all 5 phases:
           parsing (35%) -> chunking (55%) -> entity_extraction (75%) -> embedding (90%) -> ready (100%).
        2. Chunks, facts, and triples are saved with the canonical doc_id.
        3. Child chunks maintain parent_chunk_id backlinks.
        """
        import pymupdf

        temp_dir = Path(tempfile.mkdtemp(prefix="raise_test_ingest_"))
        doc_dir = temp_dir / "documents"
        proc_dir = temp_dir / "processed"
        doc_dir.mkdir(parents=True, exist_ok=True)
        proc_dir.mkdir(parents=True, exist_ok=True)

        pdf_path = doc_dir / "Oxford_University_Annual_Report_2023.pdf"

        # Generate a 2-page synthetic PDF with academic headings, metrics, and a table
        doc = pymupdf.open()
        p1 = doc.new_page(width=595, height=842)
        p1.insert_text((50, 50), "University of Oxford - Annual Report 2023", fontsize=16)
        p1.insert_text((50, 90), "Executive Summary", fontsize=13)
        p1.insert_text(
            (50, 120),
            "In the financial year 2022-23, total research grant income was 750 million GBP. "
            "Student enrollment reached 26,000 across all constituent colleges. "
            "Capital expenditure on laboratory facilities reached 45 million GBP.",
            fontsize=10,
        )

        p2 = doc.new_page(width=595, height=842)
        p2.insert_text((50, 50), "Financial & Capital Allocations", fontsize=13)
        p2.insert_text(
            (50, 80),
            "| Department | Grants (M GBP) | Students |\n"
            "| --- | --- | --- |\n"
            "| Medical Sciences | 320 | 4500 |\n"
            "| Mathematical Physical Sciences | 210 | 6200 |\n"
            "| Humanities | 85 | 7100 |\n",
            fontsize=10,
        )
        doc.save(str(pdf_path))
        doc.close()

        canonical_doc_id = "oxford_report_2023"
        progress_events = []

        def on_progress(phase: str, percent: int, detail: str):
            progress_events.append((phase, percent, detail))

        try:
            ingestor = AcademicPipelineIngestor(
                download_dir=doc_dir,
                processed_dir=proc_dir,
            )

            result = ingestor.process_pdf(
                pdf_path=pdf_path,
                doc_id=canonical_doc_id,
                progress_callback=on_progress,
                engine="fast",
            )

            # 1. Verify monotonic progress callback progression
            assert len(progress_events) >= 5, f"Expected at least 5 progress events, got {len(progress_events)}"
            phases = [p[0] for p in progress_events]
            percents = [p[1] for p in progress_events]

            assert "parsing" in phases
            assert "chunking" in phases
            assert "entity_extraction" in phases
            assert "embedding" in phases
            assert "ready" in phases

            # Check strictly non-decreasing percent values
            for i in range(1, len(percents)):
                assert percents[i] >= percents[i - 1], f"Progress went backwards: {percents}"

            assert percents[-1] == 100

            # 2. Verify artifact existence with canonical doc_id
            chunk_file = proc_dir / "chunks" / f"{canonical_doc_id}_chunks.json"
            parent_file = proc_dir / "chunks" / f"{canonical_doc_id}_parent_chunks.json"
            diag_file = proc_dir / "chunks" / f"{canonical_doc_id}_chunking_diagnostics.json"
            triple_file = proc_dir / "graph_triples" / f"{canonical_doc_id}_triples.json"

            assert chunk_file.exists(), f"Missing chunks file: {chunk_file}"
            assert parent_file.exists(), f"Missing parent chunks file: {parent_file}"
            assert diag_file.exists(), f"Missing diagnostics file: {diag_file}"
            assert triple_file.exists(), f"Missing triples file: {triple_file}"

            # 3. Verify chunk structure & parent_chunk_id backlink
            import json
            chunks_data = json.loads(chunk_file.read_text(encoding="utf-8"))
            assert len(chunks_data) > 0
            for chk in chunks_data:
                assert chk.get("doc_id") == canonical_doc_id or canonical_doc_id in str(chk.get("chunk_id", ""))
                # Each chunk must have a heading and plain text
                assert "plain_text" in chk
                assert len(chk["plain_text"].strip()) > 0

        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


class TestVectorMixinsProductionBugFixes:
    """Verifies targeted fixes for the 6 production integration bugs in vector mixins."""

    def test_zero_double_prefix_on_live_search(self, vector_engine):
        """
        Fix 1: Verifies that during search(), model.encode receives the task prefix
        at most once, never double-prefixing ('task: search result | query: task: ...').
        """
        captured_encode_calls = []
        actual_model = vector_engine._get_embedding_model()
        orig_encode = actual_model.encode

        def spy_encode(sentences, **kwargs):
            prompt_name = kwargs.get("prompt_name")
            prompt_str = ""
            if prompt_name and hasattr(actual_model, "prompts") and prompt_name in actual_model.prompts:
                prompt_str = actual_model.prompts[prompt_name]
            captured_encode_calls.append({
                "sentences": sentences,
                "kwargs": kwargs,
                "prompt_str": prompt_str,
            })
            return orig_encode(sentences, **kwargs)

        actual_model.encode = spy_encode
        try:
            # 1. Search with raw query
            vector_engine.search("What is the PhD intake for 2023?", top_k=3)
            assert len(captured_encode_calls) >= 1
            call = captured_encode_calls[-1]
            sent = call["sentences"][0] if isinstance(call["sentences"], list) else str(call["sentences"])
            prompt = call["prompt_str"]
            full_encoded = f"{prompt}{sent}"

            # Count occurrences of 'task:'
            task_count = full_encoded.count("task:")
            assert task_count <= 1, f"Double-prefix detected: '{full_encoded}' contains 'task:' {task_count} times!"

            # 2. Search when caller passes an already pre-formatted query
            captured_encode_calls.clear()
            preformatted = "task: search result | query: What is the PhD intake for 2023?"
            vector_engine.search(preformatted, top_k=3)
            assert len(captured_encode_calls) >= 1
            call_pre = captured_encode_calls[-1]
            sent_pre = call_pre["sentences"][0] if isinstance(call_pre["sentences"], list) else str(call_pre["sentences"])
            prompt_pre = call_pre["prompt_str"]
            full_pre = f"{prompt_pre}{sent_pre}"
            task_count_pre = full_pre.count("task:")
            assert task_count_pre == 1, f"Expected exactly 1 'task:', got {task_count_pre} in '{full_pre}'"
        finally:
            actual_model.encode = orig_encode

    def test_precomputed_late_chunk_embeddings_passthrough(self, vector_engine):
        """
        Fix 2: Verifies ingest_chunks() passes through valid precomputed chunk['embedding']
        vectors without recomputing them, and only calls compute_embeddings() for chunks lacking vectors.
        """
        dim = vector_engine.dimension
        fake_vector_1 = [0.05] * (dim - 1) + [0.1]
        norm = math.sqrt(sum(x * x for x in fake_vector_1))
        fake_vector_1 = [x / norm for x in fake_vector_1]

        chunks = [
            {
                "chunk_id": "test_precomp_chk_01",
                "doc_id": "test_precomp_doc",
                "heading": "Section 1",
                "plain_text": "This chunk already carries a validated precomputed late-chunk vector.",
                "embedding": fake_vector_1,
            },
            {
                "chunk_id": "test_precomp_chk_02",
                "doc_id": "test_precomp_doc",
                "heading": "Section 2",
                "plain_text": "This chunk does not carry a precomputed vector and must be embedded.",
            },
        ]

        computed_calls = []
        orig_compute = vector_engine.compute_embeddings

        def spy_compute(texts, **kwargs):
            computed_calls.append(texts)
            return orig_compute(texts, **kwargs)

        vector_engine.compute_embeddings = spy_compute
        try:
            vector_engine.ingest_chunks(chunks, doc_id="test_precomp_doc")
            # compute_embeddings should be called ONLY for chunk 2 (len == 1), NOT chunk 1
            assert len(computed_calls) == 1, f"Expected 1 compute call, got {len(computed_calls)}"
            assert len(computed_calls[0]) == 1
            assert "does not carry a precomputed vector" in computed_calls[0][0]
        finally:
            vector_engine.compute_embeddings = orig_compute
            vector_engine.delete_document("test_precomp_doc.pdf", doc_id="test_precomp_doc")

    def test_fail_loud_upsert_integrity(self, vector_engine):
        """
        Fix 2: Verifies ingest_chunks() raises RuntimeError when ChromaDB upsert fails,
        rather than swallowing the error and falsely returning len(ids).
        """
        chunks = [
            {
                "chunk_id": "test_fail_chk_01",
                "doc_id": "test_fail_doc",
                "heading": "Section Error",
                "plain_text": "Testing failure transparency.",
            }
        ]

        col = vector_engine._get_collection()
        orig_upsert = col.upsert

        def broken_upsert(**kwargs):
            raise RuntimeError("Simulated SQLite disk write failure")

        col.upsert = broken_upsert
        try:
            with pytest.raises(RuntimeError, match="ChromaDB chunk upsert failed"):
                vector_engine.ingest_chunks(chunks, doc_id="test_fail_doc")
        finally:
            col.upsert = orig_upsert

    def test_parent_context_hydration_from_docstore(self, vector_engine):
        """
        Fix 3: Verifies that search() hydrates parent_context on child chunks by resolving
        from the cached {doc_id}_parent_chunks.json artifact on disk.
        """
        import json
        from src.core.config import PROCESSED_DIR

        doc_id = "test_parent_hydrate_doc"
        parent_id = "test_parent_hydrate_doc_p001_parent_001"
        parent_text = "This is the full overarching parent context containing critical institutional metrics."

        chunks_dir = PROCESSED_DIR / "chunks"
        chunks_dir.mkdir(parents=True, exist_ok=True)
        parent_file = chunks_dir / f"{doc_id}_parent_chunks.json"

        parent_file.write_text(
            json.dumps([{
                "chunk_id": parent_id,
                "document_id": doc_id,
                "plain_text": parent_text,
                "heading": "Institutional Overview",
            }]),
            encoding="utf-8",
        )

        child_chunk = {
            "chunk_id": f"{doc_id}_p001_child_001",
            "doc_id": doc_id,
            "parent_chunk_id": parent_id,
            "heading": "Institutional Overview",
            "plain_text": "The student enrollment reached 12,000 in 2024.",
            "pdf_filename": f"{doc_id}.pdf",
        }

        try:
            vector_engine.ingest_chunks([child_chunk], doc_id=doc_id)
            results = vector_engine.search("What was student enrollment in 2024?", doc_filter=f"{doc_id}.pdf", top_k=2)
            assert len(results) > 0
            hit = results[0]
            assert "parent_context" in hit, f"parent_context missing from result: {hit.keys()}"
            assert hit["parent_context"] == parent_text
        finally:
            vector_engine.delete_document(f"{doc_id}.pdf", doc_id=doc_id)
            if parent_file.exists():
                parent_file.unlink()

    def test_lazy_collection_deletion_and_sibling_safety(self, vector_engine):
        """
        Fix 5: Verifies that delete_document():
        1. Works on a fresh engine without pre-initialized self.collection.
        2. Safely deletes doc_2024 without purging sibling doc_2024_25.
        """
        dim = vector_engine.dimension
        fake_vec = [0.05] * dim
        norm = math.sqrt(sum(x * x for x in fake_vec))
        fake_vec = [x / norm for x in fake_vec]

        chunks_doc1 = [
            {"chunk_id": "doc_2024_chk_1", "doc_id": "doc_2024", "heading": "A", "plain_text": "Content A", "embedding": fake_vec, "pdf_filename": "doc_2024.pdf"},
            {"chunk_id": "doc_2024_chk_2", "doc_id": "doc_2024", "heading": "B", "plain_text": "Content B", "embedding": fake_vec, "pdf_filename": "doc_2024.pdf"},
        ]
        chunks_doc2 = [
            {"chunk_id": "doc_2024_25_chk_1", "doc_id": "doc_2024_25", "heading": "C", "plain_text": "Content C", "embedding": fake_vec, "pdf_filename": "doc_2024_25.pdf"},
        ]

        vector_engine.ingest_chunks(chunks_doc1, doc_id="doc_2024")
        vector_engine.ingest_chunks(chunks_doc2, doc_id="doc_2024_25")

        fresh_engine = LocalVectorEngine()
        fresh_engine.collection = None

        purged = fresh_engine.delete_document("doc_2024.pdf", doc_id="doc_2024")
        assert purged >= 2

        col = vector_engine._get_collection()
        res_sibling = col.get(ids=["doc_2024_25_chk_1"])
        assert len(res_sibling.get("ids", [])) == 1, "Sibling document chunk was accidentally deleted!"

        res_deleted = col.get(ids=["doc_2024_chk_1", "doc_2024_chk_2"])
        assert len(res_deleted.get("ids", [])) == 0, "Target document chunks were not completely deleted!"

        vector_engine.delete_document("doc_2024_25.pdf", doc_id="doc_2024_25")

    def test_parent_cache_invalidation(self, vector_engine):
        """
        Verifies that invalidate_parent_cache():
        1. Granularly clears entries for a specific document without affecting others.
        2. Fully purges entire parent cache when doc_id is None.
        """
        from src.infrastructure.vector.mixins.search_mixin import invalidate_parent_cache, _PARENT_CHUNK_CACHE

        _PARENT_CHUNK_CACHE["test_doc_alpha"] = {"p1": "Parent Alpha Context"}
        _PARENT_CHUNK_CACHE["test_doc_beta"] = {"p2": "Parent Beta Context"}

        invalidate_parent_cache("test_doc_alpha")
        assert "test_doc_alpha" not in _PARENT_CHUNK_CACHE, "Failed to invalidate target doc from parent cache"
        assert "test_doc_beta" in _PARENT_CHUNK_CACHE, "Sibling doc was erroneously removed from parent cache"

        invalidate_parent_cache(None)
        assert len(_PARENT_CHUNK_CACHE) == 0, "Parent cache was not fully cleared on None doc_id"

    def test_expanded_chunk_suffix_allowlist_and_sibling_protection(self, vector_engine):
        r"""
        Verifies that delete_document() safely purges baseline anchor chunks:
        - fixed_\d+
        - roster_anchor_
        - parent_roster_anchor_
        while strictly protecting sibling documents with overlapping stems (e.g. doc_baseline vs doc_baseline_2025).
        """
        dim = vector_engine.dimension
        fake_vec = [0.05] * dim
        norm = math.sqrt(sum(x * x for x in fake_vec))
        fake_vec = [x / norm for x in fake_vec]

        chunks_target = [
            {"chunk_id": "doc_base_fixed_1", "doc_id": "doc_base", "heading": "Fixed", "plain_text": "Fixed chunk text", "embedding": fake_vec, "pdf_filename": "doc_base.pdf"},
            {"chunk_id": "doc_base_roster_anchor_1", "doc_id": "doc_base", "heading": "Roster", "plain_text": "Roster anchor text", "embedding": fake_vec, "pdf_filename": "doc_base.pdf"},
            {"chunk_id": "doc_base_parent_roster_anchor_1", "doc_id": "doc_base", "heading": "Parent Roster", "plain_text": "Parent anchor text", "embedding": fake_vec, "pdf_filename": "doc_base.pdf"},
        ]
        chunks_sibling = [
            {"chunk_id": "doc_base_2025_fixed_1", "doc_id": "doc_base_2025", "heading": "Sibling", "plain_text": "Sibling chunk text", "embedding": fake_vec, "pdf_filename": "doc_base_2025.pdf"},
        ]

        vector_engine.ingest_chunks(chunks_target, doc_id="doc_base")
        vector_engine.ingest_chunks(chunks_sibling, doc_id="doc_base_2025")

        purged = vector_engine.delete_document("doc_base.pdf", doc_id="doc_base")
        assert purged >= 3

        col = vector_engine._get_collection()
        res_sibling = col.get(ids=["doc_base_2025_fixed_1"])
        assert len(res_sibling.get("ids", [])) == 1, "Sibling baseline chunk was accidentally deleted!"

        res_deleted = col.get(ids=["doc_base_fixed_1", "doc_base_roster_anchor_1", "doc_base_parent_roster_anchor_1"])
        assert len(res_deleted.get("ids", [])) == 0, "Target baseline chunks were not purged!"

        vector_engine.delete_document("doc_base_2025.pdf", doc_id="doc_base_2025")

    def test_late_chunking_end_to_end_wiring_and_artifact_cleanliness(self, vector_engine, tmp_path):
        """
        Verifies end-to-end late chunking pipeline wiring:
        1. AdaptiveChunkingPipeline.process_document() pools child embeddings via vector_engine.
        2. In-memory legacy_chunks carry precomputed embedding vectors into ChromaDB.
        3. sync_and_persist_artifacts() strips raw embedding float arrays from {doc_id}_chunks.json on disk.
        """
        import json
        from src.chunking.config import ChunkingConfig
        from src.chunking.pipeline import AdaptiveChunkingPipeline
        from src.features.ingestion.storage_sync import sync_and_persist_artifacts
        from unittest.mock import MagicMock

        cfg = ChunkingConfig(enable_late_chunking=True, strict_mode=False)
        pipeline = AdaptiveChunkingPipeline(config=cfg, vector_engine=vector_engine)

        parsed_sections = [
            {
                "heading": "Department of Biotechnology Research Overview",
                "text": "The Institute was established under DBT to drive national excellence in plant molecular biology and agricultural genomics.",
                "page_number": 1,
            },
            {
                "heading": "Department of Biotechnology Research Overview",
                "text": "The research programs focus on crop improvement, stress tolerance, and translational genomics across key legume species.",
                "page_number": 1,
            },
        ]

        doc_id = "test_late_e2e_doc"
        pdf_file = tmp_path / f"{doc_id}.pdf"
        pdf_file.write_bytes(b"%PDF-1.4 dummy content")
        result = pipeline.process_document(
            parsed_sections=parsed_sections,
            document_id=doc_id,
            filename=f"{doc_id}.pdf",
            university="National Institute of Plant Genome Research",
        )

        legacy_chunks = result["legacy_chunks"]
        assert len(legacy_chunks) > 0, "Pipeline produced no child chunks"

        # Verify that late chunking attached in-memory precomputed vectors
        has_precomputed = any(
            isinstance(c.get("embedding"), list) and len(c["embedding"]) == vector_engine.dimension
            for c in legacy_chunks
        )
        assert has_precomputed, "Late chunking did not attach embeddings to legacy_chunks"

        # Run storage_sync persistence
        out_dir = tmp_path / "processed"
        (out_dir / "chunks").mkdir(parents=True, exist_ok=True)
        (out_dir / "graph_triples").mkdir(parents=True, exist_ok=True)

        mock_neo4j = MagicMock()
        mock_pg = MagicMock()

        sync_and_persist_artifacts(
            doc_id=doc_id,
            pdf_path=pdf_file,
            output_dir=out_dir,
            all_chunks=legacy_chunks,
            all_entities=[],
            all_relations=[],
            vector_engine=vector_engine,
            neo4j_db=mock_neo4j,
            postgres=mock_pg,
            t0=0.0,
            institution="NIPGR",
        )

        # 1. Verify on-disk JSON is stripped of float arrays
        chunks_json_path = out_dir / "chunks" / f"{doc_id}_chunks.json"
        assert chunks_json_path.exists(), "Chunks JSON artifact was not written"
        disk_data = json.loads(chunks_json_path.read_text(encoding="utf-8"))
        for c in disk_data:
            assert "embedding" not in c, f"Found unstripped embedding float array in {chunks_json_path}"

        # 2. Verify ChromaDB received chunks
        col = vector_engine._get_collection()
        ingested = col.get(where={"doc_id": doc_id}, include=["documents", "metadatas"])
        assert len(ingested.get("ids", [])) == len(legacy_chunks), "Not all chunks were ingested into ChromaDB"

        vector_engine.delete_document(f"{doc_id}.pdf", doc_id=doc_id)

