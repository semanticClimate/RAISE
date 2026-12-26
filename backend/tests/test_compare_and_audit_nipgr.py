"""
NIPGR Comprehensive Regression Suite for /compare, /audit, /boost & PDF Metric Extraction
===========================================================================================
Validates:
1. All 6 NIPGR PDF metric extractor fixes against NIPGR-22-23.pdf & NIPGR_BRIC_Annual_Report_2025.pdf.
2. Apex Council vs Constituent Institute (BRIC-NIPGR vs BRIC Total) scope tagging with CONTEXT_ADJUSTED notes.
3. Real /audit retrieval + ClaimLevelVerifier/NLI + numeric tolerance + honest INSUFFICIENT_EVIDENCE fallback.
4. Dynamic /boost inference chain with zero hardcoded fallback provider chain.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.features.commands.compare_command import handle_compare_command
from src.features.commands.comparison_synthesizer import (
    build_patent_continuity_tracker,
    build_scientific_evolution_table,
    build_scope_reconciliation_note,
)
from src.features.commands.core_commands import handle_audit_command, handle_boost_command
from src.features.commands.pdf_metric_extractor import extract_pdf_institutional_profile
from src.features.commands.types import CommandContext

DOC_22_23 = "NIPGR-22-23.pdf"
DOC_BRIC_25 = "NIPGR_BRIC_Annual_Report_2025.pdf"

_TEXT_FIELDS = (
    "institution_name",
    "director",
    "phd_text",
    "mandate",
    "facilities",
    "collaborations",
    "technologies",
    "transparency",
)


def test_nipgr_extractor_sanitization_and_regex_fixes():
    """Verify word-boundary RTI, TOC/control-char stripping, RTI table parsing, and section filters."""
    prof_a = extract_pdf_institutional_profile(DOC_22_23)
    prof_b = extract_pdf_institutional_profile(DOC_BRIC_25)

    # 1. Zero control chars (\x00-\x1f), zero TOC dot-leaders (....), zero TOC table headers
    for prof in (prof_a, prof_b):
        for field in _TEXT_FIELDS:
            val = str(prof.get(field) or "")
            assert not re.search(r"[\x00-\x1f]", val), f"Control char leaked in {prof['filename']}.{field}: {val!r}"
            assert not re.search(r"\.{4,}", val), f"TOC dot-leader leaked in {prof['filename']}.{field}: {val!r}"
            assert "sl. no." not in val.lower(), f"TOC header leaked in {prof['filename']}.{field}: {val!r}"

    # 2. Strict word-boundary RTI: NIPGR-22-23 must NOT match 'Participation' on p.71
    assert prof_a["transparency_page"] != 71
    assert "participation" not in prof_a["transparency"].lower()
    assert prof_a["rti_received"] is None

    # 3. RTI & Grievances table parsed across annexures (BRIC-2025 p.130 BRIC-NIPGR row)
    assert prof_b["transparency_page"] == 130
    assert len(prof_b["rti_grievances_rows"]) == 13
    assert prof_b["rti_grievances_rows"]["BRIC-NIPGR"] == {
        "rti_received": 25,
        "rti_disposed": 25,
        "grievances_received": 2,
        "grievances_disposed": 2,
    }
    assert prof_b["rti_received"] == 25
    assert prof_b["rti_disposed"] == 25
    assert prof_b["grievances_received"] == 2
    assert prof_b["grievances_disposed"] == 2
    assert "BRIC-NIPGR" in prof_b["transparency"]
    assert "25 RTI" in prof_b["transparency"]
    assert "2 grievances" in prof_b["transparency"]

    # 4. Tightened facilities / collaborations / technologies / mandate / financial filtering
    assert prof_a["mandate_page"] == 9
    assert prof_a["facilities_page"] == 93
    assert "prot" in prof_a["facilities"].lower() or "genom" in prof_a["facilities"].lower()
    assert prof_a["collaborations_page"] == 123
    assert "interacting" in prof_a["collaborations"].lower()
    assert prof_a["technologies_page"] != 9
    assert prof_a["financial_page"] == 143

    assert prof_b["mandate_page"] == 10
    assert prof_b["facilities_page"] in (53, 55)
    assert prof_b["collaborations_page"] == 93
    assert prof_b["technologies_page"] == 62
    assert "technologies developed" in prof_b["technologies"].lower()

    # 5. Constituent annexure slice extracted inside Apex Council report
    cm = prof_b["constituent_metrics"]
    assert cm.get("label") == "BRIC-NIPGR"
    assert cm.get("publications_count") == 96
    assert cm.get("publications_page") == 188
    assert cm.get("patents_filed") == 3
    assert cm.get("patents_granted") == 4
    assert cm.get("patents_page") == 215


def test_compare_apex_council_vs_constituent_scope_tagging():
    """Verify CONTEXT_ADJUSTED scope tagging between Constituent NIPGR and Apex BRIC Council."""
    prof_a = extract_pdf_institutional_profile(DOC_22_23)
    prof_b = extract_pdf_institutional_profile(DOC_BRIC_25)

    assert prof_a["scope_level"] == "constituent_institute"
    assert prof_b["scope_level"] == "apex_council"

    note = build_scope_reconciliation_note(prof_a, prof_b)
    assert "CONTEXT_ADJUSTED" in note
    assert "BRIC-NIPGR" in note
    assert "96 publications" in note

    sci_tbl = build_scientific_evolution_table(prof_a, prof_b)
    assert "Institutional Scope Tier" in sci_tbl
    assert "Constituent Autonomous Institute" in sci_tbl
    assert "Apex Council (Consolidated Multi-Institute)" in sci_tbl

    pat_txt = build_patent_continuity_tracker(prof_a, prof_b)
    assert "CONTEXT_ADJUSTED" in pat_txt
    assert "3 filed, 4 granted" in pat_txt

    res = handle_compare_command(
        CommandContext(query="/compare", command_name="compare", raw_args="", active_docs=[DOC_22_23, DOC_BRIC_25])
    )
    assert res.status == "SUCCESS"
    assert res.meta.get("scope_reconciled") is True
    assert "CONTEXT_ADJUSTED" in res.answer
    assert "Scope Tier" in res.answer
    assert "BRIC-NIPGR" in res.answer
    assert "25 RTI" in res.answer


def test_audit_real_verification_and_numeric_tolerance():
    """Verify /audit performs real retrieval, ClaimLevelVerifier/NLI, and numeric tolerance checks."""
    # Valid grounded claim with real non-1 page citations
    res_ok = handle_audit_command(
        CommandContext(
            query="/audit NIPGR published 147 research papers and filed 2 patents in 2022-23",
            command_name="audit",
            raw_args="NIPGR published 147 research papers and filed 2 patents in 2022-23",
            active_docs=[DOC_22_23],
        )
    )
    assert res_ok.status == "SUCCESS"
    assert res_ok.quality_gate_decision == "accept"
    assert res_ok.traceability_score == 1.0
    assert len(res_ok.verified_claims) == 1
    assert res_ok.verified_claims[0]["is_supported"] is True
    assert res_ok.verified_claims[0]["primary_page"] in (11, 12, 48)
    assert any(c["primary_page"] in (11, 12, 48) for c in res_ok.citations)

    # Numeric tolerance check (149 vs 147 = 1.36% < 3% tolerance)
    res_tol = handle_audit_command(
        CommandContext(
            query="/audit NIPGR published 149 research papers in 2022-23",
            command_name="audit",
            raw_args="NIPGR published 149 research papers in 2022-23",
            active_docs=[DOC_22_23],
        )
    )
    assert res_tol.status == "SUCCESS"
    assert res_tol.verified_claims[0]["numeric_tolerance_passed"] is True

    # False numeric claim must be rejected as NUMERICAL_MISMATCH
    res_bad = handle_audit_command(
        CommandContext(
            query="/audit NIPGR published 999 research papers in 2022-23",
            command_name="audit",
            raw_args="NIPGR published 999 research papers in 2022-23",
            active_docs=[DOC_22_23],
        )
    )
    assert res_bad.status == "UNVERIFIED"
    assert res_bad.quality_gate_decision == "unable_to_verify"
    assert res_bad.traceability_score == 0.0
    assert res_bad.verified_claims[0]["is_supported"] is False
    assert res_bad.verified_claims[0]["status"] == "NUMERICAL_MISMATCH"

    # BRIC-2025 RTI & Grievances audit retrieves real page 130 (and excludes TOC p.4)
    res_rti = handle_audit_command(
        CommandContext(
            query="/audit BRIC-NIPGR received 25 RTI applications and 2 grievances",
            command_name="audit",
            raw_args="BRIC-NIPGR received 25 RTI applications and 2 grievances",
            active_docs=[DOC_BRIC_25],
        )
    )
    assert res_rti.status == "SUCCESS"
    assert res_rti.verified_claims[0]["primary_page"] == 130
    assert all(c["primary_page"] != 4 for c in res_rti.citations)


def test_audit_bare_workspace_and_offline_insufficient_evidence():
    """Verify bare /audit uses real claims/pages and offline missing corpus returns INSUFFICIENT_EVIDENCE."""
    res_bare = handle_audit_command(
        CommandContext(query="/audit", command_name="audit", raw_args="", active_docs=[DOC_22_23, DOC_BRIC_25])
    )
    assert res_bare.status == "SUCCESS"
    assert len(res_bare.verified_claims) >= 4
    assert any(c["primary_page"] > 1 for c in res_bare.citations)
    assert "96.5%" not in res_bare.answer

    # Offline / unavailable evidence fallback
    res_offline = handle_audit_command(
        CommandContext(
            query="/audit Verify metrics",
            command_name="audit",
            raw_args="Verify metrics",
            active_docs=["nonexistent_offline_report.pdf"],
            rag_engine=None,
        )
    )
    assert res_offline.status == "INSUFFICIENT_EVIDENCE"
    assert res_offline.quality_gate_decision == "unable_to_verify"
    assert res_offline.traceability_score == 0.0
    assert res_offline.citations == []
    assert res_offline.verified_claims == []

    res_empty = handle_audit_command(
        CommandContext(query="/audit", command_name="audit", raw_args="", active_docs=[], rag_engine=None)
    )
    assert res_empty.status == "INSUFFICIENT_EVIDENCE"
    assert res_empty.traceability_score == 0.0


def test_boost_no_hardcoded_provider_chain_fallback():
    """Verify /boost does not fall back to a hardcoded 'Cohere -> Mistral -> NVIDIA NIM -> Gemini -> Groq' chain."""
    with patch("src.infrastructure.providers.router.get_provider_router", side_effect=RuntimeError("offline")):
        res = handle_boost_command(CommandContext(query="/boost", command_name="boost", raw_args=""))
    assert res.status == "SUCCESS"
    assert "Cohere -> Mistral -> NVIDIA NIM -> Gemini -> Groq" not in res.answer
    assert "Offline / No Active Providers" in res.answer
