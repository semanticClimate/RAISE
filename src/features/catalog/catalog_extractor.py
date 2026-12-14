"""
RAISE OKF Catalog Extractor & Ingestion Profiler
================================================
Based on the Google Cloud Open Knowledge Format (OKF) specification:
https://cloud.google.com/blog/products/data-analytics/how-the-open-knowledge-format-can-improve-data-sharing/

Automatically generates Open Knowledge Format (OKF) document profiles (.okf.md)
for any PDF ingested at runtime, while chunks and entities are being created.

How OKF Increases AI Response Accuracy:
----------------------------------------
1. Zero-Hardcoding Dynamic Routing:
   Resolves user query constraints against the registered OKF metadata (institution aliases,
   acronyms, fiscal years) without requiring any hardcoded document lookup tables in code.
2. Temporal Disambiguation:
   Enforces exact reporting periods (e.g., 2022-23 vs 2023-24 vs 2025) and standalone year
   negative lookarounds, preventing cross-annual retrieval mixing and hallucinated year comparisons.
3. Acronym & Entity Expansion:
   Disambiguates domain-specific acronyms (e.g., E3a -> Early Flowering 3a, AI -> Artificial
   Intelligence) directly from document headers, allowing dense and BM25 retrievers to retrieve relevant
   chunks even when query terminology differs from the document text.
4. Grounded Citation Provenance:
   Maps every chunk to verified cataloged document metadata, ensuring that LLM generation cites
   genuine document and page provenance without inventing references.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from src.features.catalog.knowledge_catalog import (
    DocumentKnowledgeProfile,
    KnowledgeCatalogRegistry,
)

logger = logging.getLogger("raise.features.catalog.extractor")


def _enrich_profile_with_local_llm(
    pdf_filename: str,
    header_text: str,
    use_llm: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Uses the configured local-capable LLM router (vLLM/Ollama) to extract structured
    document metadata (institution name, short name, reporting period, domains, key acronyms)
    from document front-matter without hardcoding institutional knowledge.
    """
    is_test_env = "pytest" in sys.modules or os.environ.get("TESTING", "").lower() in ("1", "true")
    if use_llm is False or (use_llm is None and is_test_env):
        return {}
    if use_llm is None and os.environ.get("RAISE_ENABLE_OKF_LLM", "1").lower() in ("0", "false"):
        return {}
    clean_header = (header_text or "").strip()[:3500]
    if len(clean_header) < 80:
        return {}

    try:
        from src.infrastructure.providers.router import InferenceTask, get_provider_router

        router = get_provider_router()
        if getattr(router, "active_provider", None) is None:
            return {}

        prompt = (
            f"Document filename: {pdf_filename}\n"
            f"Front-matter excerpt:\n{clean_header}\n\n"
            "Extract strictly what appears in the excerpt above and return ONE JSON object with keys:\n"
            '{"institution_name": string|null, "short_name": string|null, '
            '"reporting_period": string|null, "domains": [string], "key_acronyms": {abbr: expansion}}.'
        )
        raw = router.complete(
            prompt=prompt,
            task=InferenceTask.STRUCTURED_EXTRACTION,
            system_prompt=(
                "You are a strict metadata extractor. Output ONLY valid JSON. "
                "Do not guess facts absent from the excerpt."
            ),
            max_tokens=450,
            temperature=0.0,
        )
        if not raw or raw.startswith(("Inference execution error", "Error executing", "Cloud LLM", "Ollama error")):
            return {}
        cleaned = re.sub(r"<think>[\s\S]*?(?:</think>|$)", "", raw, flags=re.IGNORECASE).strip()
        m = re.search(r"\{[\s\S]*\}", cleaned)
        if not m:
            return {}
        parsed = json.loads(m.group(0))
        return parsed if isinstance(parsed, dict) else {}
    except Exception as exc:
        logger.debug("Optional local LLM catalog enrichment skipped for %s: %s", pdf_filename, exc)
        return {}


def _resolve_sandbox_dirs(
    output_dir: Optional[Path] = None,
    catalog_dir: Optional[Path] = None,
) -> Tuple[Optional[Path], Optional[Path]]:
    """Derive sandbox catalogs/ and library/ directories from output_dir.parent when provided."""
    resolved_cat: Optional[Path] = Path(catalog_dir) if catalog_dir is not None else None
    resolved_lib: Optional[Path] = None
    if output_dir is not None:
        base_parent = Path(output_dir).parent
        if resolved_cat is None:
            resolved_cat = base_parent / "catalogs"
        resolved_lib = base_parent / "library"
    return resolved_cat, resolved_lib


def extract_okf_profile_from_pdf(
    pdf_path: Path,
    chunks: Optional[List[Dict[str, Any]]] = None,
    entities: Optional[List[Any]] = None,
    facts: Optional[List[Dict[str, Any]]] = None,
    institution_name: Optional[str] = None,
    reporting_period: Optional[str] = None,
    registry: Optional[KnowledgeCatalogRegistry] = None,
    use_llm: Optional[bool] = None,
    output_dir: Optional[Path] = None,
    catalog_dir: Optional[Path] = None,
) -> DocumentKnowledgeProfile:
    """
    Analyzes an uploaded PDF document and generates an agent-ready OKF profile (.okf.md).
    Extracts institution identity, temporal periods, domain taxonomy, key entities,
    section outlines, and financial/statistical summaries while chunks are created.
    When output_dir (or catalog_dir) is provided for a custom/test sandbox, catalogs/ and
    library/ are derived from output_dir.parent so tests never pollute backend/data/.
    """
    resolved_catalog_dir, resolved_library_dir = _resolve_sandbox_dirs(
        output_dir=output_dir,
        catalog_dir=catalog_dir,
    )
    if resolved_library_dir is not None:
        resolved_library_dir.mkdir(parents=True, exist_ok=True)

    if registry is None:
        if resolved_catalog_dir is not None:
            from src.core.config import CATALOGS_DIR

            resolved_catalog_dir.mkdir(parents=True, exist_ok=True)
            existing_inst = KnowledgeCatalogRegistry._instance
            if (
                existing_inst is not None
                and Path(existing_inst.catalog_dir).resolve() == resolved_catalog_dir.resolve()
            ):
                registry = existing_inst
            elif (
                existing_inst is None
                and resolved_catalog_dir.resolve() == Path(CATALOGS_DIR).resolve()
            ):
                registry = KnowledgeCatalogRegistry.get_instance(catalog_dir=resolved_catalog_dir)
            else:
                registry = KnowledgeCatalogRegistry(catalog_dir=resolved_catalog_dir)
        else:
            registry = KnowledgeCatalogRegistry.get_instance()

    pdf_filename = pdf_path.name
    doc_stem = pdf_path.stem

    # 1. Read first few pages text if available
    header_text = ""
    total_pages = 0
    try:
        import pymupdf
        doc = pymupdf.open(str(pdf_path))
        total_pages = len(doc)
        sample_pages = min(15, total_pages)
        for i in range(sample_pages):
            header_text += doc[i].get_text("text") + "\n"
        doc.close()
    except Exception as e:
        logger.warning("PyMuPDF extraction notice for %s: %s", pdf_filename, e)
        if chunks:
            header_text = "\n".join([(c.get("plain_text") or c.get("text") or "") for c in chunks[:12]])
            total_pages = max([c.get("primary_page", 1) for c in chunks] or [1])

    # 2. Extract Reporting Period & Fiscal Years
    extracted_period = reporting_period or ""
    fiscal_years: Set[str] = set()

    if not extracted_period:
        fy_match = re.search(r"\b(20\d{2}[-–/]\d{2})\b", header_text)
        if fy_match:
            extracted_period = fy_match.group(1).replace("–", "-").replace("/", "-")

    # Also check filename for explicit fiscal ranges before falling back to single year
    fn_fy = re.search(r"\b(20\d{2}[-–/]\d{2})\b", doc_stem)
    fn_short_fy = re.search(r"\b([12]\d[-–/]\d{2})\b", doc_stem)
    if fn_fy:
        rp = fn_fy.group(1).replace("–", "-").replace("/", "-")
        if not extracted_period:
            extracted_period = rp
        fiscal_years.update([rp, rp[:4], "20" + rp[-2:]])
    elif fn_short_fy:
        rp = f"20{fn_short_fy.group(1).replace('–', '-').replace('/', '-')}"
        if not extracted_period:
            extracted_period = rp
        fiscal_years.update([rp, rp[:4], "20" + rp[-2:]])
    elif re.search(r"\b(20\d{2})\b", doc_stem):
        sy = re.search(r"\b(20\d{2})\b", doc_stem).group(1)
        if not extracted_period:
            extracted_period = sy
        fiscal_years.add(sy)

    if not extracted_period:
        single_yr = re.search(r"\b(20\d{2})\b", header_text)
        if single_yr:
            extracted_period = single_yr.group(1)

    if extracted_period:
        fiscal_years.add(extracted_period)
        if "-" in extracted_period and len(extracted_period) == 7:
            start_yr = extracted_period[:4]
            end_yr = "20" + extracted_period[-2:]
            fiscal_years.update([start_yr, end_yr])

    combined_search = header_text + " " + " ".join([(c.get("plain_text") or c.get("text") or "")[:300] for c in (chunks or [])[:25]])
    llm_meta = _enrich_profile_with_local_llm(pdf_filename, combined_search or header_text, use_llm=use_llm)

    # 3. Extract Institution Name & Aliases
    stem_clean_lower = re.sub(r"\s+", " ", doc_stem.replace("_", " ").replace("-", " ")).strip().lower()
    inst_in_lower = re.sub(r"\s+", " ", (institution_name or "")).strip().lower()
    is_weak_name = (not institution_name) or (inst_in_lower == stem_clean_lower)

    llm_inst = str(llm_meta.get("institution_name") or "").strip()
    final_institution = "" if is_weak_name else institution_name.strip()
    if not final_institution and llm_inst:
        final_institution = llm_inst
    short_name = str(llm_meta.get("short_name") or "").strip()
    aliases: List[str] = []

    if not extracted_period and llm_meta.get("reporting_period"):
        extracted_period = str(llm_meta["reporting_period"]).strip()
    if not final_institution:
        inst_match = re.search(
            r"((?:National|Indian|Central|State|Federal)\s+(?:Institute|Centre|Center|Council|University|Academy|Laboratory)\s+of\s+[A-Za-z][A-Za-z\s&,]{3,80}|"
            r"[A-Z][a-zA-Z\s&]{2,60}(?:Research\s+and\s+Innovation\s+Council|University|Institute\s+of\s+[A-Za-z\s]{3,50}))",
            combined_search,
        )
        if inst_match:
            final_institution = re.sub(r"\s+", " ", inst_match.group(1)).strip()
        else:
            final_institution = doc_stem.replace("_", " ").replace("-", " ").strip()

    # Short name / Acronym extraction
    if not short_name:
        acronym_match = re.search(r"\b([A-Z]{2,8})\b", final_institution)
        if acronym_match:
            short_name = acronym_match.group(1)
        else:
            # Dynamically discover primary uppercase acronym from header or document title
            cands = re.findall(r"\b([A-Z]{2,8})\b", f"{doc_stem} {header_text[:2500]}")
            filtered_cands = [c for c in cands if c not in {"PDF", "DOC", "THE", "FOR", "AND", "PAGE", "VOL", "YEAR", "HTTP", "WWW"}]
            short_name = filtered_cands[0] if filtered_cands else ""

    if short_name and short_name not in aliases:
        aliases.append(short_name)
    if final_institution and final_institution not in aliases:
        aliases.append(final_institution)

    # 4. Extract Key Entities from Entities argument and text chunks
    key_entities: Set[str] = set()
    key_acronyms: Dict[str, str] = {}
    section_map: Dict[str, int] = {}
    table_map: Dict[str, int] = {}

    if entities:
        for ent in entities:
            e_name = getattr(ent, "name", "") if hasattr(ent, "name") else ent.get("name", "")
            if e_name and len(e_name) > 3 and not e_name.startswith("Chunk "):
                key_entities.add(e_name)

    text_to_mine = header_text
    if chunks:
        for c in chunks:
            c_text = c.get("plain_text") or c.get("text") or ""
            p_no = c.get("primary_page") or c.get("page") or 1
            sec_heading = c.get("heading") or c.get("section") or ""
            if sec_heading and len(sec_heading) > 4 and sec_heading not in section_map:
                section_map[sec_heading] = int(p_no)

            if c.get("is_table") or "|" in c_text:
                tbl_title = sec_heading or f"Table (Page {p_no})"
                if tbl_title not in table_map:
                    table_map[tbl_title] = int(p_no)

        text_to_mine += "\n" + "\n".join([(c.get("plain_text") or c.get("text") or "")[:400] for c in chunks[:50]])

    # Alphanumeric / Technical Markers (e.g. BRCA1, TP53, GeneA1)
    gene_matches = re.findall(r"\b([A-Z][a-z]{1,2}[A-Z0-9_\-]{2,12})\b", text_to_mine)
    for g in gene_matches:
        if len(g) >= 4 and not g.startswith("HTTP") and not g.startswith("ISBN") and not g.isdigit():
            key_entities.add(g)

    # PIs and Researchers
    pi_matches = re.findall(r"(?:PI|Principal Investigator|Director|Head|Lead)[:\s]+([A-Z][a-zA-Z\s\.]+)", text_to_mine)
    for pi in pi_matches:
        pi_clean = pi.split("\n")[0].split(";")[0].split(",")[0].strip()
        if 4 < len(pi_clean) < 40 and not any(w in pi_clean.lower() for w in ["annual", "report", "table", "section"]):
            key_entities.add(pi_clean)

    # Acronym definitions (e.g. "Early Flowering 3a (E3a)")
    pair_matches = re.findall(r"([A-Z][a-zA-Z0-9\s\-]{3,35})\s*\(([A-Z0-9]{2,8})\)", text_to_mine)
    for exp, acr in pair_matches:
        if len(acr) >= 2 and acr.isupper() and acr not in ("THE", "AND", "FOR", "NOT"):
            key_acronyms[acr] = exp.strip()
            key_entities.add(exp.strip())

    filtered_entities = []
    for e in key_entities:
        e_clean = re.sub(r"\s+", " ", str(e)).strip()
        if not e_clean or len(e_clean) < 4:
            continue
        if any(sym in e_clean for sym in ("|", "[", "]", "#", "!", "%", "$")):
            continue
        if re.match(r"^\d", e_clean):
            continue
        alpha_ratio = sum(1 for ch in e_clean if ch.isalpha() or ch == " ") / max(1, len(e_clean))
        if alpha_ratio < 0.65:
            continue
        e_low = e_clean.lower()
        if re.search(r"\b(?:january|february|march|april|may|june|july|august|september|october|november|december)\s+\d{1,2}", e_low):
            continue
        if any(bad in e_low for bad in ["http://", "https://", "isbn", "page ", "poge", "table ", "(part ", "annexure", "anexure", "amnexure", "administra"]):
            continue
        filtered_entities.append(e_clean)

    sorted_entities = sorted(list(set(filtered_entities)))[:35]

    # Merge optional local LLM-discovered acronyms without clobbering regex matches
    llm_acronyms = llm_meta.get("key_acronyms") if isinstance(llm_meta.get("key_acronyms"), dict) else {}
    for acr, exp in llm_acronyms.items():
        if isinstance(acr, str) and isinstance(exp, str) and acr.strip() and exp.strip():
            key_acronyms.setdefault(acr.strip(), exp.strip())

    # 5. Extract Domains (dynamic text signals + local LLM extraction)
    domains: List[str] = []
    if isinstance(llm_meta.get("domains"), list):
        for d in llm_meta["domains"]:
            if isinstance(d, str) and d.strip() and d.strip() not in domains:
                domains.append(d.strip())
    t_lower = text_to_mine.lower()
    domain_signals = (
        ("Life Sciences & Biotechnology", ("biotech", "genomic", "molecular", "biology", "cellular")),
        ("Plant Genomics & Agriculture", ("plant", "genome", "crop", "agriculture", "botanical")),
        ("Neuroscience & Cognitive Science", ("brain", "neuro", "cognitive", "synapse")),
        ("Translational Health & Medicine", ("vaccine", "infectious", "pathogen", "clinical", "medical")),
        ("Bio-Manufacturing & Bioeconomy", ("bio-manufacturing", "bioeconomy", "fermentation", "enzymes")),
        ("Computer Science & Engineering", ("algorithm", "computing", "software", "neural network", "artificial intelligence")),
        ("Physics, Chemistry & Materials", ("quantum", "photonics", "catalyst", "polymer", "spectroscopy")),
    )
    for label, kws in domain_signals:
        if any(k in t_lower for k in kws) and label not in domains:
            domains.append(label)
    if not domains:
        domains.append("Academic Research & Institutional Operations")

    # 6. Extract Statistical Footprint
    stat_lines: List[str] = []
    if facts:
        for f in facts[:8]:
            m_name = getattr(f, "metric_name", "") or getattr(f, "name", "") or (f.get("metric_name", "") if isinstance(f, dict) else "")
            raw_v = getattr(f, "raw_value", "") or (getattr(f, "properties", {}).get("raw_value") if hasattr(f, "properties") else "") or (f.get("raw_value", "") if isinstance(f, dict) else "")
            if m_name and raw_v:
                stat_lines.append(f"- **{str(m_name).replace('_', ' ').title()}:** {raw_v}")

    # Section index lines
    section_lines = [f"- `{heading}` (Page {page})" for heading, page in list(section_map.items())[:10]]
    table_lines = [f"- `{title}` (Page {page})" for title, page in list(table_map.items())[:8]]

    # 7. Build OKF Markdown Content with complete documentation
    safe_id = re.sub(r"[^a-zA-Z0-9_]", "_", doc_stem)
    body_md = f"""# {final_institution} ({extracted_period})

## 1. Institutional Identity & Context
The **{final_institution}** ({short_name or 'N/A'}) is an autonomous scientific institution reported under document `{pdf_filename}`.
This Open Knowledge Format (OKF) profile provides agent-ready metadata for zero-hardcoding dynamic routing, temporal disambiguation, and verified citation provenance.

## 2. Research Domains & Academic Scope
- **Primary Domains:** {', '.join(domains)}
- **Total Monitored Pages:** {total_pages}
- **Document Scope:** {extracted_period} (Fiscal Years: {', '.join(sorted(list(fiscal_years)))})

## 3. Key Entities & Scientific Assets
{chr(10).join([f"- `{e}`" for e in sorted_entities[:20]])}

## 4. Key Acronyms & Expanded Nomenclature
{chr(10).join([f"- **{acr}:** {exp}" for acr, exp in list(key_acronyms.items())[:12]])}

## 5. Major Report Sections & Page Index
{chr(10).join(section_lines) if section_lines else "- General Technical & Research Report"}

## 6. Financial & Tabular Schedules
{chr(10).join(table_lines) if table_lines else "- Schedules and tabular data indexed in context chunks"}

## 7. Operational & Quantitative Indicators
{chr(10).join(stat_lines) if stat_lines else f"- Total Pages: {total_pages}"}
"""

    profile = DocumentKnowledgeProfile(
        document_id=safe_id,
        filename=pdf_filename,
        institution_name=final_institution,
        short_name=short_name,
        aliases=aliases,
        reporting_period=extracted_period,
        fiscal_years=sorted(list(fiscal_years)),
        document_type="annual_report",
        total_pages=total_pages,
        primary_domains=domains,
        key_entities=sorted_entities,
        key_acronyms=key_acronyms,
        overview_text=body_md.strip(),
    )

    registry.register_profile(profile, persist=True)
    logger.info("Persisted dynamic OKF profile for %s (%s)", pdf_filename, extracted_period)
    return profile


def auto_ensure_okf_catalogs(
    upload_dir: Optional[Path] = None,
    processed_dir: Optional[Path] = None,
    registry: Optional[KnowledgeCatalogRegistry] = None,
) -> int:
    """
    Automated pipeline self-healing:
    Scans the uploaded PDFs directory and processed chunks directory.
    If any document is missing its corresponding .okf.md file, the pipeline
    automatically extracts and persists the OKF profile on the fly.
    Returns the number of freshly generated OKF profiles.
    """
    from src.core.config import DOCUMENTS_DIR, PROCESSED_DIR

    proc_dir = Path(processed_dir) if processed_dir is not None else PROCESSED_DIR
    if registry is None:
        if processed_dir is not None and proc_dir.resolve() != Path(PROCESSED_DIR).resolve():
            sandbox_cat_dir, sandbox_lib_dir = _resolve_sandbox_dirs(output_dir=proc_dir)
            assert sandbox_cat_dir is not None and sandbox_lib_dir is not None
            sandbox_cat_dir.mkdir(parents=True, exist_ok=True)
            sandbox_lib_dir.mkdir(parents=True, exist_ok=True)
            registry = KnowledgeCatalogRegistry(catalog_dir=sandbox_cat_dir)
        else:
            registry = KnowledgeCatalogRegistry.get_instance()

    catalog_dir = registry.catalog_dir
    catalog_dir.mkdir(parents=True, exist_ok=True)

    candidate_doc_dirs = [
        upload_dir if upload_dir else None,
        DOCUMENTS_DIR,
    ]
    chunks_dir = proc_dir / "chunks"

    generated_count = 0

    all_pdf_files: List[Path] = []
    for d in candidate_doc_dirs:
        if d and d.exists():
            all_pdf_files.extend(list(d.glob("*.pdf")))

    import json
    for pdf_file in all_pdf_files:
        safe_stem = pdf_file.stem.replace(" ", "_").replace("-", "_")
        okf_file = catalog_dir / f"{safe_stem}.okf.md"

        if not okf_file.exists():
            matches = list(catalog_dir.glob(f"*{safe_stem}*.okf.md"))
            if not matches:
                chunks = None
                chunk_candidates = [
                    chunks_dir / f"{pdf_file.name}_chunks.json",
                    chunks_dir / f"{pdf_file.stem}_chunks.json",
                    chunks_dir / f"{safe_stem}_chunks.json",
                ]
                for cc in chunk_candidates:
                    if cc.exists():
                        try:
                            chunks = json.loads(cc.read_text(encoding="utf-8"))
                            break
                        except Exception:
                            pass

                try:
                    logger.info("Pipeline auto-generating missing OKF profile for: %s", pdf_file.name)
                    extract_okf_profile_from_pdf(
                        pdf_path=pdf_file,
                        chunks=chunks,
                        registry=registry,
                        output_dir=proc_dir,
                    )
                    generated_count += 1
                except Exception as ex:
                    logger.warning("Pipeline auto OKF generation failed for %s: %s", pdf_file.name, ex)

    registry.reload_catalogs()
    return generated_count

