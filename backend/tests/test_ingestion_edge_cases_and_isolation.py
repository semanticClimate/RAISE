"""Group 2 High-Value Ingestion Tests: Cover Escalation, >40p Fast Path, Run-Mark Invalidation & Isolation."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import fitz

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.core import config as cfg_mod
from src.core.runmark import config_fingerprint, inputs_fingerprint, is_complete, mark_complete
from src.features.ingestion.auditor import should_ingest
from src.features.ingestion.pipeline import AcademicPipelineIngestor


def _make_pdf(path: Path, page_texts: list[str]) -> Path:
    doc = fitz.open()
    for txt in page_texts:
        page = doc.new_page()
        if txt:
            page.insert_text((72, 72), txt)
    doc.save(str(path))
    doc.close()
    return path


def test_corpus_isolation_fuzzing_should_ingest() -> None:
    """Evaluation, benchmark, and question suite filenames must always be excluded from ingestion."""
    blocked = [
        "EVALUATION_2026.PDF",
        "nested/sub/my_benchmark_qa.pdf",
        "folder\\question_suite_final.pdf",
        "Question Suite Results.pdf",
        "ground_truth_bench.pdf",
    ]
    for path in blocked:
        assert should_ingest(path) is False, f"Expected should_ingest({path!r}) to be False"

    allowed = [
        "Annual_Report_2024_25.pdf",
        "Financial_Audit_Statement.pdf",
        "Research_Compendium_2025.pdf",
    ]
    for path in allowed:
        assert should_ingest(path) is True, f"Expected should_ingest({path!r}) to be True"


def test_atomic_runmark_cache_invalidation_on_bytes_policy_and_embedder(tmp_path) -> None:
    """skip_if_complete must reuse matching fingerprints and invalidate when PDF, policy, or embedder changes."""
    pdf = _make_pdf(tmp_path / "sample.pdf", ["Sample report section 1 with Rs. 10 crore budget."])
    markers = tmp_path / "markers"

    fp_in_1 = inputs_fingerprint(pdf)
    fp_cfg_1 = config_fingerprint(
        embedding_model=cfg_mod.models.EMBEDDING_MODEL_NAME,
        engine="fast",
        full_potential=False,
        extract_tables=True,
    )
    mark_complete(markers, run_id="doc_1", inputs_fp=fp_in_1, config_fp=fp_cfg_1)

    assert is_complete(markers, run_id="doc_1", inputs_fp=fp_in_1, config_fp=fp_cfg_1) is True

    # 1. PDF bytes change -> invalidates
    _make_pdf(pdf, ["Modified report text on page 1."])
    fp_in_2 = inputs_fingerprint(pdf)
    assert is_complete(markers, run_id="doc_1", inputs_fp=fp_in_2, config_fp=fp_cfg_1) is False

    # 2. Chunk policy change -> invalidates
    fp_cfg_chunk = config_fingerprint(
        embedding_model=cfg_mod.models.EMBEDDING_MODEL_NAME,
        engine="fast",
        full_potential=True,
        extract_tables=True,
    )
    assert is_complete(markers, run_id="doc_1", inputs_fp=fp_in_1, config_fp=fp_cfg_chunk) is False

    # 3. Embedding model change -> invalidates
    fp_cfg_emb = config_fingerprint(
        embedding_model="alt-embedder-v2",
        engine="fast",
        full_potential=False,
        extract_tables=True,
    )
    assert is_complete(markers, run_id="doc_1", inputs_fp=fp_in_1, config_fp=fp_cfg_emb) is False


def test_image_only_zero_text_pdf_skips_empty_vectors_and_triggers_auto_escalation(tmp_path) -> None:
    """Zero-text image cover PDFs must not add empty vectors to ChromaDB and must escalate cleanly on engine='auto'."""
    blank_pdf = _make_pdf(tmp_path / "cover_only.pdf", ["", ""])
    mock_vec = MagicMock()
    mock_vec.ingest_chunks.return_value = 0

    with patch("src.features.ingestion.pipeline.LocalVectorEngine", return_value=mock_vec), \
         patch("src.features.ingestion.pipeline.AcademicDomainExtractor") as mock_ext, \
         patch("src.features.ingestion.pipeline.Neo4jDatabase") as mock_neo, \
         patch("src.features.ingestion.pipeline.PostgresManager") as mock_pg:
        mock_ext.return_value = MagicMock()
        mock_ext.return_value.extract_academic_knowledge.return_value = ([], [])
        mock_neo.return_value.connected = False
        mock_neo.return_value.sync_graph_data.return_value = {"synced": False}
        mock_pg.return_value = MagicMock()

        ing = AcademicPipelineIngestor(download_dir=tmp_path, processed_dir=tmp_path / "proc")
        ing.vector_engine = mock_vec
        ing.adaptive_chunker = MagicMock()
        ing.adaptive_chunker.config = MagicMock(enable_late_chunking=False)
        ing.adaptive_chunker.process_document.return_value = {
            "child_chunks": [],
            "parent_chunks": [],
            "legacy_chunks": [],
            "entities": [],
            "relations": [],
            "diagnostic_report": MagicMock(to_dict=lambda: {"status": "ok"}),
        }

        # Fast mode on empty cover pages: no empty chunks pushed to vector store
        with patch.object(ing.smart_parser._docling_engine, "parse", return_value=[]) as mock_docling:
            res_fast = ing.process_pdf(blank_pdf, engine="fast", skip_if_complete=False)
            assert res_fast["chunks_count"] == 0
            assert mock_vec.ingest_chunks.called
            assert mock_vec.ingest_chunks.call_args.args[0] == []
            assert not mock_docling.called

        # Auto mode on <=40p with Docling available: escalates to Docling parser cleanly
        with patch("src.parsers.document_parser.HAS_DOCLING", True), \
             patch.object(ing.smart_parser._docling_engine, "parse", return_value=[]) as mock_docling:
            res_auto = ing.process_pdf(blank_pdf, engine="auto", skip_if_complete=False)
            assert res_auto["document"] == "cover_only.pdf"
            assert mock_docling.called
        ing.close()


def test_large_document_fast_path_over_40_pages_skips_heavy_gliner_when_not_full_potential(tmp_path) -> None:
    """Docs > 40 pages with full_potential=False must select recursive strategy & disable GLiNER; full_potential=True keeps full path."""
    pages = [f"Page {i} annual financial metrics Rs. {10 + i} crore." for i in range(1, 46)]
    big_pdf = _make_pdf(tmp_path / "big_annual_report.pdf", pages)

    mock_vec = MagicMock()
    mock_vec.ingest_chunks.return_value = 1
    observed_gliner_flags: List[bool] = []
    mock_ext = MagicMock()
    mock_ext.enable_gliner = True

    def _capture_extract(**_kwargs):
        observed_gliner_flags.append(bool(mock_ext.enable_gliner))
        return [], []

    mock_ext.extract_academic_knowledge.side_effect = _capture_extract

    with patch("src.features.ingestion.pipeline.LocalVectorEngine", return_value=mock_vec), \
         patch("src.features.ingestion.pipeline.AcademicDomainExtractor", return_value=mock_ext), \
         patch("src.features.ingestion.pipeline.Neo4jDatabase") as mock_neo, \
         patch("src.features.ingestion.pipeline.PostgresManager") as mock_pg:
        mock_neo.return_value.connected = False
        mock_neo.return_value.sync_graph_data.return_value = {"synced": False}
        mock_pg.return_value = MagicMock()

        ing = AcademicPipelineIngestor(download_dir=tmp_path, processed_dir=tmp_path / "proc")
        ing.vector_engine = mock_vec
        ing.extractor = mock_ext
        ing.adaptive_chunker = MagicMock()
        ing.adaptive_chunker.config = MagicMock(enable_late_chunking=False)
        sample_chunk = {
            "chunk_id": "b1",
            "plain_text": pages[0],
            "text": pages[0],
            "heading": "Summary",
            "primary_page": 1,
            "metadata": {"primary_page": 1},
        }
        ing.adaptive_chunker.process_document.return_value = {
            "child_chunks": [sample_chunk],
            "parent_chunks": [],
            "legacy_chunks": [sample_chunk],
            "entities": [],
            "relations": [],
            "diagnostic_report": MagicMock(to_dict=lambda: {"status": "ok"}),
        }

        # full_potential=False on >40 pages -> recursive strategy_override + enable_gliner=False
        ing.process_pdf(big_pdf, max_pages=None, engine="auto", full_potential=False, skip_if_complete=False)
        call_fast = ing.adaptive_chunker.process_document.call_args.kwargs
        assert call_fast["strategy_override"] == "recursive"
        assert observed_gliner_flags == [False]

        # full_potential=True on >40 pages (with mocked Docling/SmartParser) -> strategy_override=None + enable_gliner=True
        observed_gliner_flags.clear()
        ing.adaptive_chunker.process_document.reset_mock()
        with patch.object(ing.smart_parser, "parse_pdf", return_value=[{"page_number": 1, "markdown": pages[0]}]):
            ing.process_pdf(big_pdf, max_pages=None, engine="auto", full_potential=True, skip_if_complete=False)
        call_full = ing.adaptive_chunker.process_document.call_args.kwargs
        assert call_full["strategy_override"] is None
        assert observed_gliner_flags == [True]
        ing.close()
