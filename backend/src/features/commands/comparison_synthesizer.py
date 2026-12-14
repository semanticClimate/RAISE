"""
Deep Research Evolution & Comparative Synthesis Module
====================================================
Component: `src.features.commands.comparison_synthesizer`
Architecture: Dynamic profile-driven synthesis for /compare (zero hardcoded facts).
Max Lines: Strictly < 300 lines
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Any, Dict, List, Optional

logger = logging.getLogger("raise.commands.comparison_synthesizer")


def _fmt_val(value: Any, default: str = "Not disclosed in document") -> str:
    """Formats an extracted profile value without fabricating numbers."""
    if value is None or value == "":
        return default
    return str(value).strip()


def format_scope_label(prof: Dict[str, Any]) -> str:
    """Returns human-readable institutional scope tier for a parsed profile."""
    if prof.get("scope_level") == "apex_council":
        return "Apex Council (Consolidated Multi-Institute)"
    return "Constituent Autonomous Institute"


def build_scope_reconciliation_note(prof_a: Dict[str, Any], prof_b: Dict[str, Any]) -> str:
    """Builds a CONTEXT_ADJUSTED scope reconciliation note when comparing institute vs apex council."""
    scope_a = prof_a.get("scope_level", "constituent_institute")
    scope_b = prof_b.get("scope_level", "constituent_institute")
    if scope_a == scope_b:
        return ""

    apex_prof = prof_b if scope_b == "apex_council" else prof_a
    inst_prof = prof_a if scope_b == "apex_council" else prof_b
    cm = apex_prof.get("constituent_metrics") or {}
    parts = [
        f"`CONTEXT_ADJUSTED`: `{inst_prof.get('institution_name', 'Document A')}` is a **Constituent Institute** "
        f"standalone report whereas `{apex_prof.get('institution_name', 'Document B')}` is an **Apex Council** "
        f"consolidated multi-institute report."
    ]
    if cm.get("label"):
        sub_bits = []
        if cm.get("publications_count") is not None:
            sub_bits.append(f"{cm['publications_count']} publications (p.{cm.get('publications_page', '?')})")
        if cm.get("patents_filed") is not None:
            sub_bits.append(f"{cm['patents_filed']} patents filed / {cm.get('patents_granted', 0)} granted (p.{cm.get('patents_page', '?')})")
        if cm.get("rti_received") is not None:
            sub_bits.append(f"{cm['rti_received']} RTI / {cm.get('grievances_received', 0)} grievances (p.{cm.get('rti_page', '?')})")
        if sub_bits:
            parts.append(f"Constituent annexure slice extracted for `{cm['label']}`: " + "; ".join(sub_bits) + ".")
    return " ".join(parts)


def _try_local_llm_synthesis(prompt: str) -> Optional[str]:
    """Optionally refines comparative narrative via configured ProviderRouter."""
    if "pytest" in sys.modules or os.environ.get("TESTING", "").lower() in ("1", "true"):
        return None
    if os.environ.get("RAISE_ENABLE_COMPARE_LLM", "1").lower() in ("0", "false"):
        return None

    try:
        from src.infrastructure.providers.router import InferenceTask, get_provider_router

        router = get_provider_router()
        active = getattr(router, "active_provider", None)
        if active is None:
            return None
        resp = router.complete(
            prompt=prompt,
            task=InferenceTask.RAG_GENERATION,
            system_prompt=(
                "Summarize strictly from the provided two JSON institutional profiles. "
                "Do not add external facts, numbers, or claims not present in input."
            ),
            max_tokens=220,
            temperature=0.0,
        )
        if resp and not resp.startswith(("Inference execution error", "Error executing", "Cloud LLM", "Ollama error")):
            return resp.strip()
    except Exception as exc:
        logger.debug("Optional local LLM comparison synthesis skipped: %s", exc)
    return None


def _fmt_pub_cell(prof: Dict[str, Any]) -> str:
    if prof.get("publications_count") is None:
        return "Not disclosed"
    base = f"{prof['publications_count']} (p.{prof.get('publications_page', 1)})"
    cm = prof.get("constituent_metrics") or {}
    if prof.get("scope_level") == "apex_council" and cm.get("publications_count") is not None:
        base += f" [Constituent `{cm.get('label', 'Subset')}`: {cm['publications_count']}, p.{cm.get('publications_page', '?')}]"
    return base


def build_scientific_evolution_table(prof_a: Dict[str, Any], prof_b: Dict[str, Any]) -> str:
    """Generates comparative research domain evolution dynamically from document profiles."""
    name_a = f"{prof_a.get('institution_name', 'Document A')} ({prof_a.get('reporting_year', 'Period A')})"
    name_b = f"{prof_b.get('institution_name', 'Document B')} ({prof_b.get('reporting_year', 'Period B')})"

    rows = [
        ("Institutional Scope Tier", format_scope_label(prof_a), format_scope_label(prof_b)),
        ("Reporting Focus & Mandate", _fmt_val(prof_a.get("mandate")), _fmt_val(prof_b.get("mandate"))),
        ("Publications Reported", _fmt_pub_cell(prof_a), _fmt_pub_cell(prof_b)),
        ("Doctoral Scholars", _fmt_val(prof_a.get("phd_enrolled"), "Not disclosed"), _fmt_val(prof_b.get("phd_enrolled"), "Not disclosed")),
        ("Research Collaborations", _fmt_val(prof_a.get("collaborations")), _fmt_val(prof_b.get("collaborations"))),
    ]

    lines = [
        f"| Scientific Dimension | {name_a} | {name_b} |",
        "|---|---|---|",
    ]
    for dim, val_a, val_b in rows:
        lines.append(f"| **{dim}** | {val_a} | {val_b} |")
    return "\n".join(lines)


def build_infrastructure_evolution_table(prof_a: Dict[str, Any], prof_b: Dict[str, Any]) -> str:
    """Generates comparative infrastructure table strictly from extracted profile fields."""
    name_a = f"{prof_a.get('institution_name', 'Document A')} ({prof_a.get('reporting_year', 'Period A')})"
    name_b = f"{prof_b.get('institution_name', 'Document B')} ({prof_b.get('reporting_year', 'Period B')})"

    return "\n".join(
        [
            f"| Infrastructure & Governance Dimension | {name_a} | {name_b} |",
            "|---|---|---|",
            f"| **Facilities & Core Instrumentation** | {_fmt_val(prof_a.get('facilities'))} | {_fmt_val(prof_b.get('facilities'))} |",
            f"| **Audited Financials / Budget** | {_fmt_val(prof_a.get('financial_statement'))} | {_fmt_val(prof_b.get('financial_statement'))} |",
            f"| **Governance & Transparency** | {_fmt_val(prof_a.get('transparency'))} | {_fmt_val(prof_b.get('transparency'))} |",
        ]
    )


def build_patent_continuity_tracker(prof_a: Dict[str, Any], prof_b: Dict[str, Any]) -> str:
    """Builds dynamically grounded patent and technology transfer continuity block."""
    name_a, name_b = prof_a.get("institution_name", "Document A"), prof_b.get("institution_name", "Document B")
    yr_a, yr_b = prof_a.get("reporting_year", "Period A"), prof_b.get("reporting_year", "Period B")
    pf_a, pg_a = prof_a.get("patents_filed"), prof_a.get("patents_granted")
    pf_b, pg_b = prof_b.get("patents_filed"), prof_b.get("patents_granted")

    def _cm_pat(prof: Dict[str, Any]) -> str:
        cm = prof.get("constituent_metrics") or {}
        if prof.get("scope_level") == "apex_council" and cm.get("patents_filed") is not None:
            return f" (Constituent `{cm.get('label', 'Subset')}` annexure: {cm['patents_filed']} filed, {cm.get('patents_granted', 0)} granted, p.{cm.get('patents_page', '?')})"
        return ""

    bullets: List[str] = [
        f"* **{name_a} ({yr_a}) [{format_scope_label(prof_a)}]**: Filed={pf_a if pf_a is not None else 'Not disclosed'}, "
        f"Granted={pg_a if pg_a is not None else 'Not disclosed'} (p.{prof_a.get('patents_page', 1)}){_cm_pat(prof_a)}. "
        f"Technologies: {_fmt_val(prof_a.get('technologies'))}.",
        f"* **{name_b} ({yr_b}) [{format_scope_label(prof_b)}]**: Filed={pf_b if pf_b is not None else 'Not disclosed'}, "
        f"Granted={pg_b if pg_b is not None else 'Not disclosed'} (p.{prof_b.get('patents_page', 1)}){_cm_pat(prof_b)}. "
        f"Technologies: {_fmt_val(prof_b.get('technologies'))}.",
    ]
    scope_note = build_scope_reconciliation_note(prof_a, prof_b)
    if scope_note:
        bullets.append(f"* **Scope Reconciliation**: {scope_note}")
    llm_note = _try_local_llm_synthesis(
        f"Write 1 concise factual sentence comparing IPR/technologies between: {bullets[0]} AND {bullets[1]}"
    )
    if llm_note:
        bullets.append(f"* **Synthesis Note**: {llm_note}")
    return "\n".join(bullets)


def build_research_purpose_guide(prof_a: Dict[str, Any], prof_b: Dict[str, Any]) -> str:
    """Builds document-selection guidance strictly from each document's extracted filename and strengths."""
    doc_a, doc_b = prof_a.get("filename", "Document_A.pdf"), prof_b.get("filename", "Document_B.pdf")
    yr_a, yr_b = prof_a.get("reporting_year", "Period A"), prof_b.get("reporting_year", "Period B")

    return "\n".join(
        [
            "| Analytical Objective | Recommended Primary Source | Grounded Basis |",
            "|---|---|---|",
            f"| **Baseline Metrics & Institutional Inventory ({yr_a})** | `{doc_a}` | Scope={format_scope_label(prof_a)}, Publications={_fmt_val(prof_a.get('publications_count'), 'N/A')}, Director={_fmt_val(prof_a.get('director'), 'N/A')} |",
            f"| **Comparative Period Outputs & Network Scope ({yr_b})** | `{doc_b}` | Scope={format_scope_label(prof_b)}, Publications={_fmt_val(prof_b.get('publications_count'), 'N/A')}, Leadership={_fmt_val(prof_b.get('director'), 'N/A')} |",
            f"| **Joint Facility & Collaborations Audit** | `{doc_a}` + `{doc_b}` | Cross-checks infrastructure and partner listings across both attached PDFs |",
        ]
    )
