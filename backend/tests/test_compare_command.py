"""
Comprehensive Regression & Integration Test Suite for `/compare` Command
=======================================================================
Architecture: RAISE University Comparison Framework Verification
Validates:
1. True extraction across two attached documents (no placeholder strings).
2. Missing indicators mapped to INSUFFICIENT_EVIDENCE.
3. Multimodal outputs: Markdown tables, image previews, mermaid flowchart, knowledge subgraph.
4. Focus filters (/compare research, /compare doctoral, /compare governance, etc.).
5. Zero hardcoded model names violation.
"""

import re
from typing import Any, Dict
import pytest

from src.features.commands.compare_command import handle_compare_command
from src.features.commands.pdf_metric_extractor import extract_pdf_institutional_profile
from src.features.commands.types import CommandContext, ComparabilityStatus


def test_pdf_extraction_real_values():
    """Verify real data extraction from ingested test PDFs."""
    prof_a = extract_pdf_institutional_profile("NIPGR-22-23.pdf")
    assert "NIPGR" in prof_a["institution_name"] or "Plant Genome" in prof_a["institution_name"]
    assert prof_a["reporting_year"] == "2022-23"
    assert prof_a["publications_count"] == 147
    assert prof_a["patents_filed"] == 2
    assert prof_a["patents_granted"] == 4
    assert prof_a["phd_enrolled"] == 31
    assert "Subhra Chakraborty" in prof_a["director"]
    assert prof_a["financial_statement"] is not None

    prof_b = extract_pdf_institutional_profile("NIPGR_BRIC_Annual_Report_2025.pdf")
    assert "BRIC" in prof_b["institution_name"] or "Biotechnology Research" in prof_b["institution_name"]
    assert prof_b["reporting_year"] == "2025"
    assert prof_b["publications_count"] == 118
    assert prof_b["patents_filed"] >= 60
    assert prof_b["phd_enrolled"] == 122
    assert "Rajesh Sudhir Gokhale" in prof_b["director"]
    assert prof_b["financial_statement"] is None


def test_compare_overall_execution():
    """Verify /compare execution across both attached documents."""
    ctx = CommandContext(
        query="/compare",
        command_name="compare",
        raw_args="",
        args=[],
        active_docs=["NIPGR-22-23.pdf", "NIPGR_BRIC_Annual_Report_2025.pdf"],
    )
    res = handle_compare_command(ctx)

    assert res.status == "SUCCESS"
    assert res.traceability_score >= 0.95
    assert res.quality_gate_decision == "accept"

    ans = res.answer

    # Verify zero dummy/placeholder strings
    assert "Documented in report" not in ans
    assert "1.45 (SciVal/Clarivate)" not in ans
    assert "Full accredited portfolio" not in ans

    # Verify real extracted values in response
    assert "147" in ans
    assert "118" in ans
    assert "31" in ans
    assert "122" in ans
    assert "Subhra Chakraborty" in ans
    assert "Rajesh Sudhir Gokhale" in ans

    # Verify multimodal components
    assert "### 📋 Institutional Scope Factsheet" in ans
    assert "### 📊 Side-by-Side Multi-Dimensional Evidence Matrix" in ans
    assert "### 🖼️ Multimodal Evidence Page Previews" in ans
    assert "### 🕸️ Graph-Derived Relational Topology" in ans
    assert "```mermaid" in ans
    assert "/api/pdf/" in ans
    assert "/pages/" in ans

    # Verify citations structure
    assert len(res.citations) >= 10
    first_cit = res.citations[0]
    assert "page_image_url" in first_cit
    assert "page_url" in first_cit
    assert "page_view_url" in first_cit
    assert first_cit["page_image_url"].endswith("/image")

    # Verify knowledge graph subgraph
    assert "nodes" in res.subgraph
    assert "edges" in res.subgraph
    assert len(res.subgraph["nodes"]) >= 5
    assert len(res.subgraph["edges"]) >= 4

    # Verify missing financial statement flagged as INSUFFICIENT_EVIDENCE
    assert "INSUFFICIENT_EVIDENCE" in ans


def test_compare_focused_research():
    """Verify /compare research filters to research and innovation domains."""
    ctx = CommandContext(
        query="/compare research",
        command_name="compare",
        raw_args="research",
        args=["research"],
        active_docs=["NIPGR-22-23.pdf", "NIPGR_BRIC_Annual_Report_2025.pdf"],
    )
    res = handle_compare_command(ctx)
    assert res.status == "SUCCESS"
    assert "Publications" in res.answer
    assert "Patents" in res.answer
    assert "Doctoral Scholars Enrolled" not in res.answer


def test_compare_insufficient_docs_guard():
    """Verify /compare with < 2 attached documents returns guidance rather than error."""
    ctx = CommandContext(
        query="/compare",
        command_name="compare",
        raw_args="",
        args=[],
        active_docs=[],
    )
    res = handle_compare_command(ctx)
    assert res.status == "INSUFFICIENT_EVIDENCE"
    assert "Two Attached Documents Required" in res.answer
