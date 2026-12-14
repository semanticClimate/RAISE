"""
Regression and invariant tests for cross-page academic/audit PDF chunking,
physical page tracking, financial unit preservation, and hydrated word budgets.

Run:
    PYTHONPATH=backend pytest backend/tests/test_cross_page_chunking_and_budget.py -v
"""

from __future__ import annotations

import inspect
import re
from typing import Any, Callable, Dict, List, Optional

import pytest


# ---------------------------------------------------------------------------
# Realistic Academic Roster & Statutory Audit Fixtures
# ---------------------------------------------------------------------------

PHD_ROSTER_PAGES: List[Dict[str, Any]] = [
    {
        "page": 100,
        "physical_page": 100,
        "section_path": "Human Resource Development > Ph.D. Programme > Enrolled Students (2022-23)",
        "text": (
            "## Human Resource Development\n"
            "### Ph.D. Programme\n"
            "#### Enrolled Students (2022-23)\n\n"
            "| S.No. | Student Name | Supervisor | Research Area |\n"
            "| --- | --- | --- | --- |\n"
            "| 1 | Aarav Sharma | Dr. R. K. Verma | Plant Stress Genomics and Drought Tolerance |\n"
            "| 2 | Ananya Nair | Dr. S. Banerjee | Rice Blast Resistance Signaling Pathways |\n"
            "| 3 | Rohan Kulkarni | Dr. M. Deshmukh | Chickpea Seed Development Transcriptomics |\n"
            "| 4 | Priya Patel | Dr. N. Chakraborty | Cell Wall Proteomics in Solanaceae |\n"
            "| 5 | Vikram Singh | Dr. A. K. Sinha | MAP Kinase Cascades in Arabidopsis |\n"
            "| 6 | Sneha Reddy | Dr. P. Chattopadhyay | Chloroplast Biogenesis and Photomorphogenesis |\n"
            "| 7 | Karthik Iyer | Dr. G. Yadav | Comparative Plant Epigenomics and Chromatin |\n"
            "| 8 | Meera Joshi | Dr. S. K. Jha | Nutrient Use Efficiency in Cereal Crops |\n"
            "| 9 | Aditya Verma | Dr. R. K. Verma | Heat Shock Transcription Factor Networks |\n"
            "| 10 | Divya Menon | Dr. M. Deshmukh | Legume Root Nodule Symbiosis Genomics |\n"
        ),
    },
    {
        "page": 101,
        "physical_page": 101,
        "section_path": "",  # Intentionally blank to test cross-page breadcrumb inheritance
        "text": (
            "| 11 | Siddharth Rao | Dr. N. Chakraborty | Subcellular Organelle Proteome Dynamics |\n"
            "| 12 | Neha Gupta | Dr. A. K. Sinha | Ethylene and Jasmonate Crosstalk in Defense |\n"
            "| 13 | Pranav Deshpande | Dr. P. Chattopadhyay | Light-Regulated Gene Expression in Seedlings |\n"
            "| 14 | Kavya Krishnan | Dr. G. Yadav | Non-Coding RNA Regulation in Crop Domestication |\n"
            "| 15 | Harshvardhan Tiwari | Dr. S. K. Jha | Phosphate Starvation Response in Rice |\n"
            "| 16 | Ishita Chatterjee | Dr. S. Banerjee | Fungal Effector Recognition Mechanisms |\n"
            "| 17 | Manish Tiwari | Dr. R. K. Verma | Abiotic Stress Memory in Brassica juncea |\n"
            "| 18 | Pooja Hegde | Dr. M. Deshmukh | Seed Storage Protein Biofortification |\n"
            "| 19 | Nikhil Bansal | Dr. N. Chakraborty | Extracellular Matrix Remodeling Under Salinity |\n"
            "| 20 | Swati Mishra | Dr. A. K. Sinha | Stomatal Guard Cell Signaling Networks |\n"
            "| 21 | Varun Malhotra | Dr. P. Chattopadhyay | Plastid-to-Nucleus Retrograde Signaling |\n"
            "| 22 | Shruti Kulkarni | Dr. G. Yadav | Genome-Wide Association Mapping in Foxtail Millet |\n"
        ),
    },
    {
        "page": 102,
        "physical_page": 102,
        "section_path": "",
        "text": (
            "| 23 | Abhinav Saxena | Dr. S. K. Jha | Iron Homeostasis and Bioavailability in Wheat |\n"
            "| 24 | Ritika Sen | Dr. S. Banerjee | Broad-Spectrum Bacterial Blight Resistance |\n"
            "| 25 | Tanmay Joshi | Dr. R. K. Verma | Cold Acclimation Regulatory Circuits |\n"
            "| 26 | Nandini Bose | Dr. M. Deshmukh | Hormone Transport in Developing Embryos |\n"
            "| 27 | Deepak Yadav | Dr. N. Chakraborty | Pathogen-Triggered Protease Cascades |\n"
            "| 28 | Ayesha Khan | Dr. A. K. Sinha | Mitogen-Activated Protein Phosphatases |\n"
            "| 29 | Gaurav Chauhan | Dr. P. Chattopadhyay | UV-B Photoreceptor Signaling in Crops |\n"
            "| 30 | Pallavi Nair | Dr. G. Yadav | Polyploid Genome Evolution in Brassicas |\n"
            "| 31 | Suraj Das | Dr. S. K. Jha | Nitrogen Assimilation Efficiency in Indica Rice |\n"
            "| Total | 31 Ph.D. Scholars | All Faculty Groups | Academic Year 2022-23 |\n"
        ),
    },
]

AUDIT_SCHEDULE_PAGES: List[Dict[str, Any]] = [
    {
        "page": 142,
        "physical_page": 142,
        "section_path": "Annual Accounts 2022-23 > Schedule 4: Earmarked / Endowment Funds",
        "text": (
            "## Annual Accounts 2022-23\n"
            "### Schedule 4: Earmarked / Endowment Funds\n"
            "**(Amount in ₹ in Lakhs)**\n\n"
            "| Particulars | 2022-23 (₹ in Lakhs) | 2021-22 (₹ in Lakhs) |\n"
            "| --- | --- | --- |\n"
            "| a) Opening Balance of the Funds | 1,482.65 | 1,310.40 |\n"
            "| b) Additions to the Funds during the year | 645.20 | 512.85 |\n"
            "| c) Income from Investments made on account of Funds | 94.15 | 81.30 |\n"
            "| d) Accrued Interest on Investments of Funds | 28.40 | 24.10 |\n"
        ),
    },
    {
        "page": 143,
        "physical_page": 143,
        "section_path": "",
        "text": (
            "| e) Other Additions (Sponsored Extramural Grants) | 312.50 | 265.00 |\n"
            "| Total Available Earmarked Funds (a+b+c+d+e) | 2,562.90 | 2,193.65 |\n"
            "| Less: Utilization / Expenditure towards Objectives | 1,124.80 | 986.45 |\n"
            "| Net Closing Balance at Year End (₹ in Lakhs) | 1,438.10 | 1,207.20 |\n"
        ),
    },
]


# ---------------------------------------------------------------------------
# Dynamic Project Entrypoint Discovery (Adapts to Your Parser / Hydrator)
# ---------------------------------------------------------------------------

def _resolve_chunker_callable() -> Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]:
    """
    Locate the project's cross-page section/table chunker in `src.parsers` or
    `scripts.rechunk_pipeline`. Raises an explicit assertion if not wired yet.
    """
    candidate_locations = [
        ("src.parsers.document_parser", ["stitch_and_chunk_sections", "chunk_parsed_sections", "chunk_sections"]),
        ("src.parsers.pymupdf_engine", ["stitch_and_chunk_sections", "chunk_sections"]),
        ("src.parsers.docling_engine", ["stitch_and_chunk_sections", "chunk_sections"]),
        ("scripts.rechunk_pipeline", ["build_stitched_chunks", "chunk_document_sections", "create_chunks"]),
    ]
    for module_name, func_names in candidate_locations:
        try:
            mod = __import__(module_name, fromlist=func_names)
        except ImportError:
            continue
        for fn_name in func_names:
            fn = getattr(mod, fn_name, None)
            if callable(fn):
                return fn

    pytest.fail(
        "Could not locate a cross-page section chunker callable in "
        "`src.parsers.{document_parser,pymupdf_engine,docling_engine}` or "
        "`scripts.rechunk_pipeline`. Expose `stitch_and_chunk_sections(pages)` "
        "returning chunk dicts with `text`/`content` and `metadata`."
    )


def _resolve_hydrator_callable() -> Callable[..., Any]:
    """Locate the parent window hydrator in `src.retrieval.macro_hydration`."""
    try:
        mod = __import__("src.retrieval.macro_hydration", fromlist=["*"])
    except ImportError as exc:
        pytest.fail(f"Could not import `src.retrieval.macro_hydration`: {exc}")

    preferred = [
        "hydrate_chunks",
        "hydrate_parent_context",
        "macro_hydrate",
        "expand_parent_chunks",
    ]
    for name in preferred:
        fn = getattr(mod, name, None)
        if callable(fn):
            return fn

    for name, obj in inspect.getmembers(mod, inspect.isfunction):
        if "hydrat" in name.lower() and not name.startswith("_"):
            return obj

    pytest.fail(
        "No public hydration function found in `src.retrieval.macro_hydration`. "
        "Expected e.g. `hydrate_chunks` or `hydrate_parent_context`."
    )


def _extract_text(chunk: Any) -> str:
    if isinstance(chunk, dict):
        return str(chunk.get("text") or chunk.get("content") or chunk.get("page_content") or "")
    return str(getattr(chunk, "page_content", None) or getattr(chunk, "text", ""))


def _extract_meta(chunk: Any) -> Dict[str, Any]:
    if isinstance(chunk, dict):
        meta = dict(chunk.get("metadata") or {})
        for k in ("page", "physical_page", "page_number", "page_span", "section_path", "chunk_type"):
            if k in chunk and k not in meta:
                meta[k] = chunk[k]
        return meta
    return dict(getattr(chunk, "metadata", {}) or {})


def _word_count(text: str) -> int:
    return len(text.split())


# ---------------------------------------------------------------------------
# 1. Cross-Page Table Header Injection & Row Integrity
# ---------------------------------------------------------------------------

def test_cross_page_table_header_and_breadcrumb_injection() -> None:
    """
    Continuation pages (Pages 101 and 102) of a multi-page table must inherit
    both the Markdown column header row + separator and the active section
    breadcrumb from Page 100, without splitting any row mid-line.
    """
    chunker = _resolve_chunker_callable()
    chunks = chunker(PHD_ROSTER_PAGES)
    assert len(chunks) >= 3, f"Expected >= 3 chunks across 3 pages, got {len(chunks)}"

    expected_header = "| S.No. | Student Name | Supervisor | Research Area |"
    expected_sep = "| --- | --- | --- | --- |"

    continuation_chunks = [
        c for c in chunks
        if any(name in _extract_text(c) for name in ("Siddharth Rao", "Abhinav Saxena", "Suraj Das"))
    ]
    assert continuation_chunks, "Expected chunks covering continuation rows on Pages 101–102."

    for chunk in continuation_chunks:
        text = _extract_text(chunk)
        assert expected_header in text, (
            f"Missing injected Markdown table header in continuation chunk:\n{text}"
        )
        assert expected_sep in text, (
            f"Missing Markdown table separator row in continuation chunk:\n{text}"
        )
        assert "Ph.D." in text, (
            f"Missing inherited section breadcrumb ('Ph.D. Programme') in continuation chunk:\n{text}"
        )

        # Verify no table row was truncated mid-row (every data row starts and ends with '|')
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("|"):
                assert stripped.endswith("|"), f"Truncated table row detected: {stripped!r}"


# ---------------------------------------------------------------------------
# 2. Physical Page Tracking Across Multi-Page Tables
# ---------------------------------------------------------------------------

def test_physical_page_tracking_across_multipage_table() -> None:
    """
    Rows on Page 101 must retain physical_page=101 (not collapse to Page 100 or 1),
    rows on Page 102 must retain physical_page=102, and any table summary/total
    anchor chunk must record page_span covering [100, 101, 102].
    """
    chunker = _resolve_chunker_callable()
    chunks = chunker(PHD_ROSTER_PAGES)

    page_101_chunks = [c for c in chunks if "Siddharth Rao" in _extract_text(c)]
    page_102_chunks = [c for c in chunks if "Abhinav Saxena" in _extract_text(c)]

    assert page_101_chunks, "No chunk found containing Page 101 row ('Siddharth Rao')."
    assert page_102_chunks, "No chunk found containing Page 102 row ('Abhinav Saxena')."

    for c in page_101_chunks:
        meta = _extract_meta(c)
        page_val = meta.get("physical_page") or meta.get("page") or meta.get("page_number")
        assert int(page_val) == 101, f"Expected physical_page=101 for Page 101 row, got {meta}"

    for c in page_102_chunks:
        meta = _extract_meta(c)
        page_val = meta.get("physical_page") or meta.get("page") or meta.get("page_number")
        assert int(page_val) == 102, f"Expected physical_page=102 for Page 102 row, got {meta}"

    # Verify table summary/total anchor records multi-page span if emitted
    anchor_chunks = [
        c for c in chunks
        if _extract_meta(c).get("chunk_type") in ("table_summary", "table_anchor")
        or "page_span" in _extract_meta(c)
    ]
    if anchor_chunks:
        span = _extract_meta(anchor_chunks[0]).get("page_span")
        assert span == [100, 101, 102] or (100 in span and 102 in span), (
            f"Expected page_span covering 100..102, got {span}"
        )


def test_citation_sanitizer_preserves_multipage_physical_anchors() -> None:
    """
    Verify end-to-end compatibility with `renumber_and_sanitize_citations` so
    multi-page table chunks produce distinct `#page=100`, `#page=101`, `#page=102`
    provenance instead of collapsing to `#page=1`.
    """
    from src.features.agent.citation_sanitizer import renumber_and_sanitize_citations

    raw_citations = [
        {
            "citation_index": 1,
            "pdf_name": "NIPGR-22-23.pdf",
            "chunk_id": "NIPGR_22_23_p100_tbl_001",
            "page": 100,
            "snippet": "| 1 | Aarav Sharma | Dr. R. K. Verma | Plant Stress Genomics |",
        },
        {
            "citation_index": 2,
            "pdf_name": "NIPGR-22-23.pdf",
            "chunk_id": "NIPGR_22_23_p101_tbl_002",
            "page": 101,
            "snippet": "| 11 | Siddharth Rao | Dr. N. Chakraborty | Subcellular Organelle Proteome |",
        },
        {
            "citation_index": 3,
            "pdf_name": "NIPGR-22-23.pdf",
            "chunk_id": "NIPGR_22_23_p102_tbl_003",
            "page": 102,
            "snippet": "| Total | 31 Ph.D. Scholars | All Faculty Groups | Academic Year 2022-23 |",
        },
    ]

    answer = "A total of 31 Ph.D. scholars were enrolled in 2022-23 [1][1], including Siddharth Rao [2] [3]."
    cleaned_answer, final_cits = renumber_and_sanitize_citations(answer, raw_citations)

    assert "[1][1]" not in cleaned_answer
    assert "[2, 3]" in cleaned_answer
    assert [c["physical_page"] for c in final_cits] == [100, 101, 102]


# ---------------------------------------------------------------------------
# 3. Financial Unit & Total Row Preservation Across Audit Schedules
# ---------------------------------------------------------------------------

def test_financial_unit_and_total_preservation_across_pages() -> None:
    """
    Statutory audit schedules spanning Pages 142–143 must keep the currency unit
    (`₹ in Lakhs`), fiscal year columns (`2022-23`, `2021-22`), and Schedule 4
    heading attached to Page 143 continuation rows and Total figures.
    """
    chunker = _resolve_chunker_callable()
    chunks = chunker(AUDIT_SCHEDULE_PAGES)
    assert len(chunks) >= 2, f"Expected >= 2 chunks for 2-page audit schedule, got {len(chunks)}"

    page_143_chunks = [
        c for c in chunks
        if "2,562.90" in _extract_text(c) or "1,438.10" in _extract_text(c)
    ]
    assert page_143_chunks, "Expected chunk containing Page 143 Total / Net Closing Balance rows."

    for chunk in page_143_chunks:
        text = _extract_text(chunk)
        meta = _extract_meta(chunk)
        assert "Lakhs" in text, f"Currency multiplier ('₹ in Lakhs') dropped on Page 143:\n{text}"
        assert "2022-23" in text and "2021-22" in text, (
            f"Fiscal year column headers dropped on Page 143:\n{text}"
        )
        assert "Schedule 4" in text, f"Schedule heading breadcrumb dropped on Page 143:\n{text}"
        assert int(meta.get("physical_page") or meta.get("page")) == 143


# ---------------------------------------------------------------------------
# 4. Hydrated Chunk Word Budget (<= 420 Words per Chunk / <= 2,000 Words Total)
# ---------------------------------------------------------------------------

def test_hydrated_chunk_word_budget_under_420_words() -> None:
    """
    Calibrated against local vLLM 8,192-token limit (`max_evidence_words = 2000`
    in `router_executor.py`): each hydrated parent window must stay <= 420 words
    while preserving its Markdown table header, so 5 retrieved chunks fit cleanly
    within 2,000 words.
    """
    hydrator = _resolve_hydrator_callable()

    # Build an oversized 950-word parent table document that would blow up vLLM if un-capped
    header = (
        "[Doc: NIPGR-22-23.pdf | Page: 101 | Section: Human Resource Development > Ph.D. Programme]\n"
        "| S.No. | Student Name | Supervisor | Detailed Thesis Title & Fellowship Project |\n"
        "| --- | --- | --- | --- |\n"
    )
    rows = [
        f"| {i} | Scholar Name {i} | Dr. Faculty Supervisor {i} | "
        f"Functional genomics and molecular characterization of stress-responsive transcription factor family {i} in Oryza sativa |"
        for i in range(1, 55)
    ]
    oversized_parent_text = header + "\n".join(rows)
    assert _word_count(oversized_parent_text) > 900

    # Construct 5 candidate child chunks referencing the oversized parent
    child_chunks = []
    for idx in range(5):
        target_row = rows[idx * 10]
        child_chunks.append(
            {
                "id": f"NIPGR_22_23_p101_rec_00{idx}",
                "chunk_id": f"NIPGR_22_23_p101_rec_00{idx}",
                "text": header + target_row,
                "content": header + target_row,
                "metadata": {
                    "pdf_name": "NIPGR-22-23.pdf",
                    "page": 101,
                    "physical_page": 101,
                    "parent_id": "NIPGR_22_23_p101_parent_001",
                    "parent_text": oversized_parent_text,
                },
            }
        )

    # Call the project hydrator flexibly based on its signature
    sig = inspect.signature(hydrator)
    kwargs: Dict[str, Any] = {}
    if "parent_map" in sig.parameters:
        kwargs["parent_map"] = {"NIPGR_22_23_p101_parent_001": oversized_parent_text}
    if "max_words" in sig.parameters:
        kwargs["max_words"] = 420

    hydrated = hydrator(child_chunks, **kwargs)
    assert len(hydrated) == 5

    total_words = 0
    for h_chunk in hydrated:
        h_text = _extract_text(h_chunk)
        wc = _word_count(h_text)
        total_words += wc
        assert wc <= 420, f"Hydrated chunk exceeded 420-word cap ({wc} words):\n{h_text[:300]}..."
        assert "| S.No. | Student Name |" in h_text, (
            "Hydration trimming stripped the Markdown table header row."
        )

    assert total_words <= 2000, (
        f"5 hydrated chunks totaled {total_words} words, exceeding vLLM max_evidence_words=2000."
    )
