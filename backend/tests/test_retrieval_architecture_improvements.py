"""
Unit tests for Retrieval Stack & Architecture Improvements:
1. Reranker thread lock & calibrated [0.0, 1.0] scoring with bounded table boost.
2. Parallel retriever BM25 O(1) signature cache.
3. ChainCompletenessGate hop 2 verification fallback to seed terms.
4. RRF with intent-based weight redistribution.
5. Purger PostgresManager connection reuse.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import pytest
from src.retrieval.reranker import CrossEncoderReranker, _RERANKER_LOCK
from src.retrieval.chain_gate import ChainCompletenessGate
from src.retrieval.fusion import reciprocal_rank_fusion
from src.retrieval.purger import purge_document


def test_reranker_thread_lock_and_score_calibration():
    """Verify that _RERANKER_LOCK exists and cross_encoder_score stays in [0.0, 1.0]."""
    assert _RERANKER_LOCK is not None

    reranker = CrossEncoderReranker()
    # Mock model prediction returning uncalibrated logits e.g. 8.5
    mock_model = MagicMock()
    mock_model.predict.return_value = [8.5]
    reranker.model = mock_model
    reranker._loaded = True

    candidates = [
        {
            "chunk_id": "c1",
            "text": "Balance sheet schedule 3 shows capital expenditure of 50 Lakhs.",
            "is_table": True,
        }
    ]

    reranked = reranker.rerank(
        query="What is the balance sheet capital expenditure?",
        candidates=candidates,
        top_n=5,
    )

    assert len(reranked) == 1
    score = reranked[0]["cross_encoder_score"]
    # Score must be bounded in [0.0, 1.0] and not explode into 3.5+
    assert 0.0 <= score <= 1.0
    assert "raw_cross_encoder_score" in reranked[0]
    assert 0.0 <= reranked[0]["raw_cross_encoder_score"] <= 1.0


def test_chain_gate_hop2_fallback_without_hardcoded_category():
    """Verify that ChainCompletenessGate doesn't falsely abstain when target_attr is None."""
    gate = ChainCompletenessGate()

    query = "What laboratory equipment is installed in the facility managed by Prof. Sharma?"
    retrieved_chunks = [
        {
            "chunk_id": "chk_01",
            "text": "Prof. Sharma is the principal investigator of the Nanotech Laboratory.",
        },
        {
            "chunk_id": "chk_02",
            "text": "The Nanotech Laboratory is equipped with a high-resolution Transmission Electron Microscope.",
        },
    ]

    with patch("src.infrastructure.providers.router.ProviderRouter.complete", return_value="Deterministic offline gate check"):
        decision = gate.evaluate_chain(query, retrieved_chunks)
    assert decision.is_complete is True
    assert decision.status in ["PASSED", "VERIFIED", "PARTIALLY_GROUNDED", "TRIGGER_RECOVERY"]


def test_rrf_with_intent_redistribution():
    """Verify that reciprocal_rank_fusion properly redistributes weights with intent."""
    list1 = [{"chunk_id": "c1", "text": "Dense passage 1"}]
    list2 = [{"chunk_id": "c2", "text": "Sparse passage 2"}]

    fused = reciprocal_rank_fusion(
        [list1, list2],
        k=60,
        intent="financial",
    )
    assert len(fused) == 2
    assert all("rrf_score" in doc for doc in fused)


def test_purger_reuses_postgres_manager():
    """Verify that purge_document reuses provided postgres_manager without instantiating new one."""
    mock_pipeline = MagicMock()
    mock_pm = MagicMock()

    with patch("pathlib.Path.exists", return_value=False):
        res = purge_document(
            pipeline=mock_pipeline,
            doc_identifier="test_doc.pdf",
            postgres_manager=mock_pm,
        )
        assert res.get("status") in ["success", "PURGED", "NOT_FOUND"]
        mock_pm.delete_document.assert_called()


def test_pymupdf_pattern_a_preserves_orphan_continuation_and_next_title(tmp_path):
    """Ensure multi-PI research pages preserve cross-page orphan continuations without 65-char truncation."""
    import pymupdf
    from src.parsers.pymupdf_engine import PyMuPDFParserEngine

    pdf_path = tmp_path / "pattern_a_contd.pdf"
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "B. Development and signalling\nProject Alpha\n(PI: Researcher One)\nFirst project body text.", fontsize=11)
    p1.insert_text((72, 180), "Molecular mechanism of apical hook development\n(PI: Researcher Two)\nPectin includes RG-I and RG-II. We discovered", fontsize=11)

    p2 = doc.new_page()
    p2.insert_text(
        (72, 72),
        "a role for RG-II in regulating differential cell elongation during apical hook development.\n"
        "The mur1 mutant reduces boron-mediated dimerization of RG-II and disrupts polar auxin transport in Arabidopsis.",
        fontsize=11,
    )
    p2.insert_text((72, 180), "Nitric oxide regulates mitochondrial biogenesis", fontsize=11)
    p2.insert_text((72, 205), "(PI: Researcher Three)\nMitochondrial biogenesis depends on NO signaling.", fontsize=11)
    p2.insert_text((72, 280), "TOR kinase regulates phosphate response", fontsize=11)
    p2.insert_text((72, 305), "(PI: Researcher Four)\nTOR kinase coordinates nutrient growth.", fontsize=11)
    doc.save(str(pdf_path))
    doc.close()

    parsed = PyMuPDFParserEngine().parse(pdf_path, extract_tables=False, do_ocr=False)
    p2_secs = [s for s in parsed if s["page_number"] == 2]
    joined_p2 = "\n".join(s["text"] for s in p2_secs)
    assert "boron-mediated dimerization" in joined_p2
    assert "polar auxin transport" in joined_p2
    assert "Nitric oxide regulates mitochondrial biogenesis" in joined_p2
    assert any("(Contd.)" in s["heading"] for s in p2_secs)


def test_format_ocr_markdown_tables_guards_against_chart_yaxis_ticks():
    """Side-by-side chart titles with descending y-axis ticks must not become synthetic pipe tables."""
    from src.parsers.pymupdf_engine import _format_ocr_markdown_tables

    chart_rows = [
        "Number of Publications | IP/Patents at iBRIC | Number of Extramural projects",
        "1074 | 500 | 411",
        "1100 | 1055 | 450",
        "1050 | 1018 | 400",
        "1000 | 350 | 300",
        "950 | 250 | 200",
        "900 | 150 | 100",
    ]
    out_chart = _format_ocr_markdown_tables(chart_rows)
    joined_chart = "\n".join(out_chart)
    assert "| --- |" not in joined_chart
    assert "Visual Chart OCR Excerpt" in joined_chart

    real_table_rows = [
        "Category | Global | India",
        "Overall | 665 | 21",
        "Biological sciences | 227 | 1",
    ]
    out_table = _format_ocr_markdown_tables(real_table_rows)
    assert "| --- | --- | --- |" in "\n".join(out_table)


def test_search_contact_guard_and_reranker_top_rrf_multi_slot_preservation():
    """
    1. 'number of QTLs' and 'cell elongation' must NOT trigger contact-info boosting (+0.20).
    2. Multiple top_rrf (rank <= 2) items outside CrossEncoder top-N must not overwrite one another.
    """
    from src.infrastructure.vector.chroma import LocalVectorEngine

    ve = LocalVectorEngine.__new__(LocalVectorEngine)
    ve.compute_embeddings = MagicMock(return_value=[[0.1] * 8])
    ve.count = MagicMock(return_value=2)
    fake_col = MagicMock()
    fake_col.query.return_value = {
        "ids": [["c_qtl", "c_contact"]],
        "documents": [[
            "CaWIP2 maps four major QTLs for lateral root cell elongation.",
            "For administrative inquiries, phone and contact email info is listed here.",
        ]],
        "metadatas": [[
            {"chunk_id": "c_qtl", "pdf_filename": "Doc.pdf", "primary_page": 18},
            {"chunk_id": "c_contact", "pdf_filename": "Doc.pdf", "primary_page": 93},
        ]],
        "distances": [[0.18, 0.32]],
    }
    ve._get_collection = MagicMock(return_value=fake_col)

    hits = ve.search("Include the number of QTLs and cell elongation", top_k=2, active_docs=["Doc.pdf"])
    assert hits[0]["chunk_id"] == "c_qtl"
    assert hits[1]["boosted_score"] == hits[1]["similarity"]

    # Verify top_rrf preserves BOTH rank-1 and rank-2 without overwriting top_candidates[-1]
    reranker = CrossEncoderReranker()
    mock_model = MagicMock()
    mock_model.predict.return_value = [0.95, 0.90, 0.85, 0.15, 0.10]
    reranker.model = mock_model
    reranker._loaded = True
    reranker.active_model_name = reranker.model_name

    cands = [
        {"chunk_id": "ce_1", "text": "alpha", "rrf_rank": 3},
        {"chunk_id": "ce_2", "text": "beta", "rrf_rank": 4},
        {"chunk_id": "ce_3", "text": "gamma", "rrf_rank": 5},
        {"chunk_id": "rrf_1", "text": "delta", "rrf_rank": 1},
        {"chunk_id": "rrf_2", "text": "epsilon", "rrf_rank": 2},
    ]
    out = reranker.rerank("test query", cands, top_n=3, policy="text")
    out_ids = {c["chunk_id"] for c in out}
    assert "rrf_1" in out_ids
    assert "rrf_2" in out_ids
    assert "ce_1" in out_ids


def test_reranker_vl_max_fuses_rich_text_and_skips_high_confidence_escalation(tmp_path):
    """
    1. _is_low_confidence_ambiguity must return False when top1 >= 0.65 (no spurious CPU VL escalation).
    2. VL compute_score must fuse image + text via max() for image candidates with >= 80 chars of text.
    """
    assert CrossEncoderReranker._is_low_confidence_ambiguity([0.976, 0.961, 0.84], top_n=3) is False
    assert CrossEncoderReranker._is_low_confidence_ambiguity([0.42, 0.40, 0.39], top_n=3) is True

    img_file = tmp_path / "p9.png"
    img_file.write_bytes(b"fake_png")

    class HybridFakeVL:
        def compute_score(self, pairs, query_type="text", doc_type="text"):
            if doc_type == "image":
                return [0.30 for _ in pairs]
            return [0.95 for _ in pairs]

    from src.core.config import models
    reranker = CrossEncoderReranker(model_name=models.MULTIMODAL_RERANKER_MODEL_NAME)
    reranker.model = HybridFakeVL()
    reranker._loaded = True
    rich_text = "Nature index IBRIC+ India rankings table: Overall Global 665, India 21, Biological sciences Global 227, India 1."
    out = reranker.rerank(
        "What does Figure 1 show?",
        [{"chunk_id": "p9", "text": rich_text, "page_image_path": str(img_file), "has_visual_elements": True}],
        top_n=1,
        policy="multimodal",
    )
    assert out[0]["raw_cross_encoder_score"] == 0.95
