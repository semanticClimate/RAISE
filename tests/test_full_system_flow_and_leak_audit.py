"""
Full System Flow, Anti-Leak Audit, Local LLM Hook & Launcher Verification Suite
=============================================================================
Covers every major layer and edge scenario in RAISE:
1. Prompt & Source Leak Audit (zero hardcoded NIPGR/BRIC facts or answers in prompts/src)
2. Compact SYSTEM_SYNTHESIS_PROMPT contract & mode selection
3. Dynamic /compare synthesizer & external fetcher anti-fabrication contracts
4. Row-grouped EasyOCR bounding-box sorting for multi-column scanned report figures
5. Optional local LLM (vLLM / Ollama) OKF catalog & query intake enrichment + fallbacks
6. Isolated full ingestion -> chunking -> ChromaDB -> OKF -> search flow
7. RigorousQualityGate & citation sanitizer checks
8. START_RAISE.bat and connector/helper.ps1 PowerShell AST & --check preflight execution
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from prompts.system_synthesis import (
    COMPACT_SYSTEM_SYNTHESIS_PROMPT,
    SYSTEM_SYNTHESIS_PROMPT,
    get_synthesis_system_prompt,
)
from src.features.agent.citation_sanitizer import renumber_and_sanitize_citations
from src.features.catalog.catalog_extractor import (
    _enrich_profile_with_local_llm,
    extract_okf_profile_from_pdf,
)
from src.features.catalog.knowledge_catalog import KnowledgeCatalogRegistry
from src.features.commands.baseline_fetcher import fetch_longitudinal_baseline_data
from src.features.commands.comparison_synthesizer import (
    build_infrastructure_evolution_table,
    build_patent_continuity_tracker,
    build_research_purpose_guide,
    build_scientific_evolution_table,
)
from src.features.commands.wikidata_fetcher import query_wikidata_entity_facts
from src.features.evaluation.quality_gate import RigorousQualityGate
from src.features.ingestion.pipeline import AcademicPipelineIngestor
from src.features.query.intake import QueryIntakeEngine
from src.parsers.pymupdf_engine import PyMuPDFParserEngine


LEAKED_LITERAL_ANSWERS = [
    "4 new Centres of Excellence",
    "IndRA 90K",
    "₹84.50 Cr",
    "32 scientists",
    "$300B",
    "miPEP398",
    "Dr. Deepika Sharma",
    "prof_a.get('phd_total', 108)",
    "is_institute_and_council_pair",
]


def test_zero_answer_leaks_across_prompts_and_production_src():
    """Verify no answer literals or hardcoded institution branches remain in prompts or src."""
    targets = []
    for folder in (BACKEND_DIR / "prompts", BACKEND_DIR / "src"):
        for path in folder.rglob("*"):
            if not path.is_file() or path.suffix not in (".py", ".md"):
                continue
            if "specifications" in path.parts:
                continue
            targets.append(path)

    violations = []
    for path in targets:
        text = path.read_text(encoding="utf-8", errors="ignore")
        for needle in LEAKED_LITERAL_ANSWERS:
            if needle in text:
                violations.append(f"{path.relative_to(BACKEND_DIR)} -> {needle}")

    assert not violations, f"Hardcoded domain/answer leaks detected: {violations}"


def test_compact_system_synthesis_prompt_contract():
    """Verify SYSTEM_SYNTHESIS_PROMPT is compact, machine-readable, and leak-free."""
    assert "SYS_CONTRACT:STRICT_GROUNDED_RAG" in SYSTEM_SYNTHESIS_PROMPT
    assert len(SYSTEM_SYNTHESIS_PROMPT.split()) <= 350
    assert len(COMPACT_SYSTEM_SYNTHESIS_PROMPT.split()) <= 350
    assert "5. ABSTENTION:" in SYSTEM_SYNTHESIS_PROMPT
    rule5_low = SYSTEM_SYNTHESIS_PROMPT.split("5. ABSTENTION:", 1)[1].lower()
    assert "broad/educational framing" in rule5_low
    assert "upfront" in rule5_low and "[n]" in rule5_low
    assert "missing" in rule5_low
    for forbidden in ("NIPGR", "BRIC", "ADVIKA", "SAATVIK", "108", "4 new Centres"):
        assert forbidden not in SYSTEM_SYNTHESIS_PROMPT
        assert forbidden not in COMPACT_SYSTEM_SYNTHESIS_PROMPT

    for mode in ("academic", "comparative", "conversational", "fast"):
        rendered = get_synthesis_system_prompt(mode=mode, compact=True)
        assert rendered and "SYS_CONTRACT" in rendered


def test_compare_synthesizer_and_fetchers_are_dynamic_and_non_fabricating():
    """Verify /compare synthesizers and external fetchers never emit hardcoded institution facts."""
    prof_a = {
        "filename": "Alpha_2023.pdf",
        "institution_name": "Alpha University",
        "reporting_year": "2022-23",
        "publications_count": 210,
        "publications_page": 14,
        "phd_enrolled": 45,
        "patents_filed": 8,
        "patents_granted": 3,
        "patents_page": 22,
        "director": "Dr. Alice Morgan",
        "mandate": "Basic Sciences Mandate",
        "facilities": "Cryo-EM Core",
        "technologies": "Biosensor Patch",
        "collaborations": "CERN Consortium",
        "financial_statement": "Audited Balance Sheet (p.88)",
        "transparency": "Annual RTI Disclosure",
    }
    prof_b = {
        "filename": "Beta_2025.pdf",
        "institution_name": "Beta Institute",
        "reporting_year": "2024-25",
        "publications_count": 340,
        "publications_page": 19,
        "phd_enrolled": 60,
        "patents_filed": 12,
        "patents_granted": 5,
        "patents_page": 31,
        "director": "Dr. Bob Iyer",
        "mandate": "Translational Engineering",
        "facilities": "National HPC Cluster",
        "technologies": "Quantum Edge Sensor",
        "collaborations": "Global CleanTech Hub",
        "financial_statement": None,
        "transparency": "Public Audit Charter",
    }

    with patch(
        "src.features.commands.comparison_synthesizer._try_local_llm_synthesis",
        return_value=None,
    ):
        sci = build_scientific_evolution_table(prof_a, prof_b)
        infra = build_infrastructure_evolution_table(prof_a, prof_b)
        pat = build_patent_continuity_tracker(prof_a, prof_b)
        guide = build_research_purpose_guide(prof_a, prof_b)

    combined = "\n".join([sci, infra, pat, guide])
    assert "Alpha University" in combined and "Beta Institute" in combined
    assert "210 (p.14)" in combined and "340 (p.19)" in combined
    assert "Cryo-EM Core" in combined and "National HPC Cluster" in combined
    for leaked in ("NIPGR", "BRIC", "ADVIKA", "SAATVIK", "IndRA", "84.50"):
        assert leaked not in combined

    # External longitudinal fetcher must return None when external snippet has no numbers
    ext = fetch_longitudinal_baseline_data("Some Institute", "2024-25", wiki_rec={"snippet": "General overview."})
    assert ext["publications_count"] is None
    assert ext["patents_filed"] is None
    assert ext["patents_granted"] is None

    # Wikidata fetcher must return None cleanly when network fails
    with patch("urllib.request.urlopen", side_effect=OSError("offline")):
        assert query_wikidata_entity_facts("National Institute of Plant Genome Research") is None


def test_pymupdf_row_grouped_ocr_alignment(tmp_path):
    """Verify sparse image PDF pages trigger EasyOCR with y-band row alignment and column pipes."""
    import fitz
    import numpy as np

    pdf_path = tmp_path / "scanned_table.pdf"
    doc = fitz.open()
    page = doc.new_page(width=400, height=400)
    # Draw small raster image onto blank page so page has >0 images and <80 raw chars
    pix = fitz.Pixmap(fitz.csRGB, (0, 0, 64, 64), 0)
    pix.clear_with(255)
    page.insert_image(fitz.Rect(20, 20, 380, 380), pixmap=pix)
    doc.save(str(pdf_path))
    doc.close()

    # Fake unordered EasyOCR detections representing a 2-row table
    fake_dets = [
        ([[200, 12], [250, 12], [250, 30], [200, 30]], "665", 0.98),
        ([[20, 10], [90, 10], [90, 30], [20, 30]], "Overall", 0.99),
        ([[300, 11], [330, 11], [330, 30], [300, 30]], "21", 0.97),
        ([[20, 50], [110, 50], [110, 70], [20, 70]], "Government", 0.95),
        ([[300, 51], [330, 51], [330, 70], [300, 70]], "66", 0.96),
    ]
    fake_reader = MagicMock()
    fake_reader.readtext.return_value = fake_dets

    engine = PyMuPDFParserEngine()
    with patch.object(engine, "_get_ocr_reader", return_value=fake_reader):
        records = engine.parse(pdf_path, max_pages=1, extract_tables=False, do_ocr=True)

    assert records
    raw_text = records[0].get("text") or records[0].get("raw_text") or ""
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    assert any("Overall | 665 | 21" in ln for ln in lines), f"Expected aligned row 1, got: {lines}"
    assert any("Government | 66" in ln for ln in lines), f"Expected aligned row 2, got: {lines}"


def test_local_llm_catalog_and_intake_hooks_and_fallbacks(tmp_path):
    """Verify local LLM (vLLM/Ollama) hooks parse <think>-wrapped JSON and handle errors safely."""
    fake_router = MagicMock()
    fake_router.active_provider = SimpleNamespace(provider_name="vllm", is_reasoning_model=True)
    fake_router.complete.return_value = (
        "<think>Analyzing cover page metadata...</think>\n"
        '{"institution_name": "Demo Photonics Institute", "short_name": "DPI", '
        '"reporting_period": "2024-25", "domains": ["Photonics & Laser Physics"], '
        '"key_acronyms": {"DPI": "Demo Photonics Institute"}}'
    )

    with patch("src.infrastructure.providers.router.get_provider_router", return_value=fake_router):
        meta = _enrich_profile_with_local_llm(
            "dpi_2025.pdf",
            "Demo Photonics Institute Annual Report 2024-25 covering optical cavities and lasers." * 3,
            use_llm=True,
        )
    assert meta["institution_name"] == "Demo Photonics Institute"
    assert meta["short_name"] == "DPI"
    assert meta["reporting_period"] == "2024-25"
    assert "Photonics & Laser Physics" in meta["domains"]

    # Error / unparseable response fallback
    fake_router.complete.return_value = "Inference execution error: connection refused"
    with patch("src.infrastructure.providers.router.get_provider_router", return_value=fake_router):
        assert _enrich_profile_with_local_llm("dpi.pdf", "x" * 120, use_llm=True) == {}

    # QueryIntakeEngine local typo normalization hook (phonetic & dyslexic typos preserving acronyms/IDs/years)
    intake = QueryIntakeEngine()
    captured_prompts = []

    def _fake_complete(*args, **kwargs):
        captured_prompts.append(kwargs.get("system_prompt", ""))
        return "<think>fixing typo</think>\nWho is the director of Demo Photonics Institute (DPI) in 2024-25 for REF/2025/01?"

    fake_router.complete.side_effect = _fake_complete
    with patch("src.infrastructure.providers.router.get_provider_router", return_value=fake_router):
        fixed = intake.correct_spelling_and_typos(
            "Who is the direkter of Demo Photonicss Institute (DPI) in 2024-25 for REF/2025/01?"
        )
    assert fixed == "Who is the director of Demo Photonics Institute (DPI) in 2024-25 for REF/2025/01?"
    assert captured_prompts and "phonetic" in captured_prompts[0].lower() and "dyslexic" in captured_prompts[0].lower()
    for preserved in ("DPI", "2024-25", "REF/2025/01"):
        assert preserved in fixed


def test_quality_gate_and_citation_sanitizer_scenarios():
    """Verify QualityGate anti-fabrication check and citation renumbering work across scenarios."""
    gate = RigorousQualityGate()
    fabricated = gate.verify_completeness_and_grounding(
        query="What grants did the institute receive?",
        response="Section 14 and Section 21 records are missing from the excerpt.",
        retrieved_contexts=["Alpha Grant awarded Rs. 50 Lakh in 2024."],
    )
    assert fabricated["decision"] == "REJECT"

    valid = gate.verify_completeness_and_grounding(
        query="What grant did Dr. Rao receive?",
        response="Dr. Rao received the National Photonics Grant of Rs. 50 Lakh [1].",
        retrieved_contexts=["Dr. Rao received the National Photonics Grant of Rs. 50 Lakh."],
    )
    assert valid["decision"] == "ACCEPT"

    chunks = [
        {"citation_index": 1, "chunk_id": "c1", "pdf_filename": "doc.pdf", "primary_page": 10, "plain_text": "Dr. Asha Rao leads the Cryo-EM facility."},
    ]
    cleaned, cits = renumber_and_sanitize_citations(
        "Dr. Asha Rao leads the Cryo-EM facility [1] and collaborates widely [99].",
        chunks,
        query="Who leads the Cryo-EM facility?",
    )
    assert "[1]" in cleaned
    assert "[99]" not in cleaned
    assert len(cits) == 1 and cits[0]["primary_page"] == 10


def test_isolated_full_ingestion_to_chroma_okf_and_search(tmp_path):
    """Verify full isolated flow: PDF -> PyMuPDF -> AdaptiveChunker -> ChromaDB -> OKF -> Vector Search."""
    import fitz

    pdf_dir = tmp_path / "docs"
    proc_dir = tmp_path / "processed"
    cat_dir = tmp_path / "catalogs"
    chroma_dir = tmp_path / "chroma_isolated"
    pdf_dir.mkdir(parents=True)

    pdf_path = pdf_dir / "Synth_University_2025.pdf"
    doc = fitz.open()
    p1 = doc.new_page()
    p1.insert_text(
        (50, 72),
        (
            "Synth University Annual Report 2024-25\n\n"
            "1. Executive Leadership & Governance\n"
            "Director: Prof. Meera Kulkarni leads Synth University (SU).\n"
            "2. Quantum Computing & Cryptography Research\n"
            "In 2024-25, SU commissioned the Helios Qubit Cluster (HQC) with 128 superconducting qubits.\n"
            "Funded Grant: DST Frontier Grant (SU-Q-2025) of Rs. 42 Crore for cryogenic microwave resonators.\n"
        ),
        fontsize=11,
    )
    doc.save(str(pdf_path))
    doc.close()

    orig_reg_inst = KnowledgeCatalogRegistry._instance
    iso_reg = KnowledgeCatalogRegistry(catalog_dir=cat_dir)
    KnowledgeCatalogRegistry._instance = iso_reg
    with patch("src.core.config.settings.processed_dir", proc_dir), \
         patch("src.core.config.settings.data_dir", tmp_path):
        ingestor = AcademicPipelineIngestor(download_dir=pdf_dir, processed_dir=proc_dir)
        # Swap isolated ChromaDB collection safely and restore singleton state afterwards
        import chromadb
        ve = ingestor.vector_engine
        orig_client = getattr(ve, "client", None)
        orig_collection = getattr(ve, "collection", None)
        orig_col_name = getattr(ve, "collection_name", None)
        orig_persist = getattr(ve, "persist_dir", None)
        client = chromadb.PersistentClient(path=str(chroma_dir))
        iso_col = client.get_or_create_collection(name="isolated_test_col", metadata={"hnsw:space": "cosine"})
        ve.client = client
        ve.collection = iso_col
        ve.collection_name = "isolated_test_col"
        if hasattr(ve, "persist_dir"):
            ve.persist_dir = str(chroma_dir)
        ingestor.neo4j_db = MagicMock()
        ingestor.neo4j_db.ingest_graph_data.return_value = {"status": "mocked", "nodes": 5, "edges": 4}
        ingestor.postgres = MagicMock()

        try:
            res = ingestor.process_pdf(pdf_path, engine="pymupdf", full_potential=True)
            assert res["chunks_count"] >= 1
            assert iso_col.count() >= 1

            # Verify OKF extraction works cleanly on generated artifacts
            profile = extract_okf_profile_from_pdf(pdf_path=pdf_path, registry=iso_reg, use_llm=False)
            assert (cat_dir / f"{profile.document_id}.okf.md").exists()

            # Search via vector_engine without double prefixing
            hits = ve.search("Who leads the Helios Qubit Cluster?", top_k=3)
            assert hits and any(
                "Meera Kulkarni" in (h.get("text") or h.get("document") or h.get("plain_text") or "")
                or "Helios Qubit Cluster" in (h.get("text") or h.get("document") or h.get("plain_text") or "")
                for h in hits
            )
        finally:
            KnowledgeCatalogRegistry._instance = orig_reg_inst
            ve.client = orig_client
            ve.collection = orig_collection
            if orig_col_name is not None:
                ve.collection_name = orig_col_name
            if orig_persist is not None:
                ve.persist_dir = orig_persist
            if hasattr(ve, "invalidate_parent_cache"):
                ve.invalidate_parent_cache()


def test_start_raise_bat_and_helper_ps1_preflight():
    """Verify START_RAISE.bat and connector/helper.ps1 pass PowerShell AST parsing and --check preflight in monorepo Windows env."""
    bat_path = REPO_ROOT / "START_RAISE.bat"
    helper_path = REPO_ROOT / "connector" / "helper.ps1"
    if not bat_path.exists() or not helper_path.exists():
        # Standalone origin/backend flat checkout does not ship monorepo START_RAISE.bat / connector/
        assert (BACKEND_DIR / "server.py").exists()
        return

    bat_txt = bat_path.read_text(encoding="utf-8", errors="ignore")
    helper_txt = helper_path.read_text(encoding="utf-8", errors="ignore")
    assert "helper.ps1" in bat_txt and "--check" in helper_txt and "[CHECK_OK]" in helper_txt

    if sys.platform != "win32":
        # Ubuntu CI verifies structural wiring above; live powershell/cmd execution runs on Windows
        return

    # 1. PowerShell AST Parse check
    ps_ast_cmd = (
        f"$t=$null;$e=$null;[System.Management.Automation.Language.Parser]::ParseFile("
        f"'{helper_path}',[ref]$t,[ref]$e)|Out-Null;"
        f"if($e.Count -gt 0){{exit 1}}else{{Write-Output 'AST_VALID'}}"
    )
    ast_proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_ast_cmd],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert ast_proc.returncode == 0, f"PowerShell AST check failed: {ast_proc.stderr}"
    assert "AST_VALID" in ast_proc.stdout

    # 2. Dry-run execution via START_RAISE.bat --check --no-browser
    bat_proc = subprocess.run(
        ["cmd", "/c", "START_RAISE.bat", "--check", "--no-browser"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert bat_proc.returncode == 0, f"START_RAISE.bat --check failed: {bat_proc.stdout}\n{bat_proc.stderr}"
    assert "[CHECK_OK]" in bat_proc.stdout
