"""
RAISE Master Academic Ingestion Pipeline
========================================
Component: `src.features.ingestion.pipeline`
Architecture Layer: Ingestion / Master Ingestion Orchestrator

Processes university and academic PDFs from data/documents/.
Builds structure-aware chunks, extracts academic entities/relationships, populates Neo4j and ChromaDB.
Stores structured JSON artifacts in data/processed/.

Modular Architecture:
---------------------
- Isolation Guard & Consistency Auditor: `src.features.ingestion.auditor`
- Institution & Year Resolver: `src.features.ingestion.institution_resolver`
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import pymupdf
except ImportError:
    pymupdf = None

# Auto-load .env variables if not already loaded
try:
    from dotenv import load_dotenv
    for _candidate in (
        Path(__file__).resolve().parents[3] / ".env",
        Path(__file__).resolve().parents[3] / "backend" / ".env",
        Path(__file__).resolve().parent.parent / ".env",
    ):
        if _candidate.exists():
            load_dotenv(dotenv_path=_candidate, override=False)
    load_dotenv()
except Exception:
    pass

os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
os.environ["TOKENIZERS_PARALLELISM"] = "false"
os.environ["HF_HUB_VERBOSITY"] = "error"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.core.config import PROCESSED_DIR, models
from src.core.runmark import config_fingerprint, inputs_fingerprint, is_complete, mark_complete
from src.core.stage_ledger import StageLedger
from .academic_extractor import AcademicDomainExtractor, AcademicEntity, AcademicRelation
from src.infrastructure.graph.neo4j import Neo4jDatabase
from src.infrastructure.vector.chroma import LocalVectorEngine
from src.parsers.document_parser import SmartDocumentParser
from src.features.verification.fact_engine import FactEngine
from src.chunking.pipeline import AdaptiveChunkingPipeline
from src.infrastructure.database.postgres import PostgresManager

# Modular re-exports for 100% backward compatibility
from .auditor import should_ingest
from .institution_resolver import identify_institution
from .manifest_manager import update_manifest_entry
from .storage_sync import sync_and_persist_artifacts
from .fact_linking import load_cached_pdf_data, extract_and_link_facts


logger = logging.getLogger("raise.ingestion.pipeline")


class AcademicPipelineIngestor:
    """
    End-to-end academic report processing and Neo4j graph population.
    """

    def __init__(
        self,
        download_dir: Optional[Path | str] = None,
        processed_dir: Optional[Path | str] = None,
    ):
        from src.core.config import DOCUMENTS_DIR, PROCESSED_DIR
        self.download_dir = Path(download_dir or DOCUMENTS_DIR).resolve()
        self.output_dir = Path(processed_dir or PROCESSED_DIR).resolve()

        # Create output directories
        (self.output_dir / "chunks").mkdir(parents=True, exist_ok=True)
        (self.output_dir / "facts").mkdir(parents=True, exist_ok=True)
        (self.output_dir / "graph_triples").mkdir(parents=True, exist_ok=True)
        (self.output_dir / "neo4j").mkdir(parents=True, exist_ok=True)
        (self.output_dir / "page_images").mkdir(parents=True, exist_ok=True)
        (self.output_dir / "markers").mkdir(parents=True, exist_ok=True)

        self.extractor = AcademicDomainExtractor()
        self.fact_engine = FactEngine()
        self.neo4j_db = Neo4jDatabase()
        self.vector_engine = LocalVectorEngine()
        self.smart_parser = SmartDocumentParser()
        self.adaptive_chunker = AdaptiveChunkingPipeline(vector_engine=self.vector_engine)
        self.postgres = PostgresManager()

    def close(self):
        """Cleanly releases underlying database connections."""
        if hasattr(self, "neo4j_db") and self.neo4j_db is not None:
            try:
                self.neo4j_db.close()
            except Exception:
                pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def __del__(self):
        self.close()

    def _extract_visual_page_images(
        self,
        pdf_path: Path,
        doc_id: str,
        chunks: List[Dict[str, Any]],
        max_pages: int,
    ) -> int:
        """
        Renders visual/chart/figure/table PDF pages to PNG under page_images/<doc_id>/
        and attaches `page_image_path` & `has_visual_elements` to matching chunks.
        """
        if pymupdf is None or not chunks or not pdf_path.exists():
            return 0

        visual_kw = re.compile(
            r"\b(figures?|figs?\.?|charts?|bar\s+charts?|pie\s+charts?|graphs?|diagrams?|plots?|images?|exhibits?|illustrations?|infographics?|panels?|highlights|achievements|tables?)\b|\|\s*---\s*\|",
            re.IGNORECASE,
        )
        candidate_pages: set[int] = set()
        for chk in chunks:
            pno = int(chk.get("primary_page") or 1)
            if pno < 1 or pno > max_pages:
                continue
            txt = str(chk.get("plain_text") or "")
            if visual_kw.search(txt) or chk.get("has_table") or chk.get("is_table") or len(txt.strip()) < 120:
                candidate_pages.add(pno)

        rendered = 0
        out_dir = self.output_dir / "page_images" / doc_id
        try:
            pdf_doc = pymupdf.open(str(pdf_path))
        except Exception as exc:
            logger.debug("Could not open PDF for visual page rendering: %s", exc)
            return 0

        page_img_map: Dict[int, str] = {}
        try:
            for pno in range(1, min(len(pdf_doc), max_pages) + 1):
                page = pdf_doc[pno - 1]
                has_embedded_vis = False
                try:
                    has_embedded_vis = len(page.get_images(full=False)) >= 2 or len(page.get_drawings()) >= 25
                except Exception:
                    pass
                if pno not in candidate_pages and not has_embedded_vis:
                    continue
                out_dir.mkdir(parents=True, exist_ok=True)
                img_path = out_dir / f"p{pno:03d}.png"
                if not img_path.exists():
                    pix = page.get_pixmap(dpi=180, alpha=False)
                    pix.save(str(img_path))
                    rendered += 1
                default_processed = Path(PROCESSED_DIR).resolve()
                if self.output_dir == default_processed:
                    try:
                        rel_img = img_path.relative_to(default_processed).as_posix()
                    except ValueError:
                        rel_img = str(img_path)
                else:
                    rel_img = str(img_path)
                page_img_map[pno] = rel_img
        except Exception as exc:
            logger.warning("Visual page image rendering notice for %s: %s", pdf_path.name, exc)
        finally:
            pdf_doc.close()

        for chk in chunks:
            pno = int(chk.get("primary_page") or 1)
            if pno in page_img_map:
                chk["page_image_path"] = page_img_map[pno]
                chk["has_visual_elements"] = True

        return rendered

    def identify_institution(self, pdf_path: Path, first_page_text: str) -> Tuple[str, str]:
        """Determine canonical institution name and academic/reporting year."""
        return identify_institution(pdf_path, first_page_text)

    def process_pdf(
        self,
        pdf_path: Path | str,
        max_pages: Optional[int] = None,
        engine: str = "fast",
        full_potential: bool = False,
        extract_tables: bool = True,
        doc_id: Optional[str] = None,
        progress_callback: Optional[Any] = None,
        skip_if_complete: bool = False,
    ) -> Dict[str, Any]:
        """
        Process a single academic PDF into chunks, entities, and Neo4j nodes.
        - engine: 'fast' (PyMuPDF, 2-3s) | 'deep' | 'docling' (Docling TableFormer) | 'auto'
        Allows processing without arbitrary max caps when max_pages is None.
        """
        pdf_path = Path(pdf_path)
        if not should_ingest(pdf_path):
            print(f"⛔ [Isolation Guard] Skipping excluded evaluation/benchmark file: {pdf_path.name}")
            return {
                "document": pdf_path.name,
                "status": "excluded",
                "reason": "File matches excluded evaluation/benchmark patterns",
                "pages_processed": 0,
                "chunks_count": 0,
                "entities_count": 0,
                "relations_count": 0,
                "facts_count": 0,
            }

        doc_id = doc_id or re.sub(r"[^a-zA-Z0-9]", "_", pdf_path.stem)[:40]
        chunk_file = self.output_dir / "chunks" / f"{doc_id}_chunks.json"
        triple_file = self.output_dir / "graph_triples" / f"{doc_id}_triples.json"
        markers_dir = self.output_dir / "markers"
        mm_vision_on = os.getenv("RAISE_EMBEDDING_MULTIMODAL_VISION", "false").lower() in ("1", "true", "yes")
        in_fp = inputs_fingerprint(pdf_path, max_pages=max_pages)
        cfg_fp = config_fingerprint(
            embedding_model=models.EMBEDDING_MODEL_NAME,
            engine=engine,
            full_potential=full_potential,
            extract_tables=extract_tables,
            multimodal_vision=mm_vision_on,
        )
        ledger = StageLedger(run_id=doc_id, pipeline_name="ingestion")

        if skip_if_complete and chunk_file.is_file() and is_complete(
            markers_dir, run_id=doc_id, inputs_fp=in_fp, config_fp=cfg_fp
        ):
            cached_chunks = json.loads(chunk_file.read_text(encoding="utf-8"))
            ledger.record("cache_reuse", status="completed", cached=True, metrics={"chunks": len(cached_chunks)})
            return {
                "document": pdf_path.name,
                "doc_id": doc_id,
                "status": "cached",
                "pages_processed": max_pages or 0,
                "chunks_count": len(cached_chunks),
                "entities_count": 0,
                "relations_count": 0,
                "facts_extracted": 0,
                "stage_ledger": ledger.to_dict(),
            }

        def _report_progress(phase: str, percent: int, detail: str):
            if progress_callback:
                try:
                    progress_callback(phase, percent, detail)
                except Exception as cb_err:
                    logger.debug(f"[AcademicPipelineIngestor] Progress callback notice: {cb_err}")

        # If PDF is 0 bytes but cached chunks exist, load from disk cache
        if pdf_path.stat().st_size == 0:
            return load_cached_pdf_data(
                pdf_path=pdf_path,
                doc_id=doc_id,
                output_dir=self.output_dir,
                vector_engine=self.vector_engine,
                neo4j_db=self.neo4j_db,
            )

        if pymupdf is None:
            raise RuntimeError(
                "PyMuPDF (pymupdf) is required for PDF ingestion. Please run: pip install pymupdf"
            )
        doc = pymupdf.open(str(pdf_path))
        total_doc_pages = len(doc)
        if max_pages is not None and int(max_pages) > 0:
            pages_to_process = min(total_doc_pages, int(max_pages))
            page_desc = f"first {pages_to_process} of {total_doc_pages}"
        else:
            pages_to_process = total_doc_pages
            page_desc = f"all {total_doc_pages} pages (no cap)"

        first_p_txt = doc[0].get_text("text") if total_doc_pages > 0 else ""
        institution_name, reporting_period = self.identify_institution(pdf_path, first_p_txt)

        print("\n======================================================================")
        print(f" [INGESTING] {pdf_path.name}")
        print(f"   Institution: {institution_name} | Period: {reporting_period}")
        print(f"   Pages: Processing {page_desc} (Engine: {engine.upper()})")
        print("======================================================================")

        all_chunks: List[Dict[str, Any]] = []
        all_entities: List[AcademicEntity] = []
        all_relations: List[AcademicRelation] = []

        t0 = time.time()

        _report_progress("parsing", 35, f"Extracting document structures with {engine.upper()} parser")
        t_parse = time.perf_counter()
        parsed_sections = self.smart_parser.parse_pdf(
            pdf_path,
            max_pages=pages_to_process,
            engine=engine,
            full_potential=full_potential,
            extract_tables=extract_tables,
        )
        doc.close()
        ledger.record("parsing", duration_ms=(time.perf_counter() - t_parse) * 1000.0, metrics={"sections": len(parsed_sections), "pages": pages_to_process})

        # Determine optimal chunking strategy: if document is large (> 40 pages) and not full_potential,
        # use recursive character chunking to ensure rapid, responsive ingestion without HTTP timeouts
        strat_override = "recursive" if ((total_doc_pages > 40 and not full_potential) or engine.lower() == "fast") else None

        # Run Graph-Guided Adaptive Hierarchical Chunking (GGAHC)
        _report_progress("chunking", 55, "Context-enriched semantic chunking & hierarchy generation")
        t_chunk = time.perf_counter()
        orig_late = getattr(self.adaptive_chunker.config, "enable_late_chunking", False)
        if full_potential:
            self.adaptive_chunker.config.enable_late_chunking = True
        if getattr(self.adaptive_chunker, "vector_engine", None) is None and getattr(self, "vector_engine", None) is not None:
            self.adaptive_chunker.vector_engine = self.vector_engine
        try:
            adaptive_result = self.adaptive_chunker.process_document(
                parsed_sections=parsed_sections,
                document_id=doc_id,
                filename=pdf_path.name,
                university=institution_name,
                reporting_period=reporting_period,
                total_pages=total_doc_pages,
                strategy_override=strat_override,
            )
        finally:
            self.adaptive_chunker.config.enable_late_chunking = orig_late
        child_chunks = adaptive_result["child_chunks"]
        parent_chunks = adaptive_result["parent_chunks"]
        all_chunks = adaptive_result["legacy_chunks"]
        ledger.record("chunking", duration_ms=(time.perf_counter() - t_chunk) * 1000.0, metrics={"chunks": len(all_chunks), "parents": len(parent_chunks)})

        # Extract visual page PNGs for multimodal encoding & VL reranking/VLM synthesis whenever policy != "text"
        rerank_policy = os.getenv("RAISE_RERANKER_POLICY", models.RERANKER_POLICY).strip().lower()
        if full_potential or mm_vision_on or rerank_policy != "text":
            t_vis = time.perf_counter()
            vis_count = self._extract_visual_page_images(
                pdf_path=pdf_path,
                doc_id=doc_id,
                chunks=all_chunks,
                max_pages=pages_to_process,
            )
            ledger.record("visual_rendering", duration_ms=(time.perf_counter() - t_vis) * 1000.0, metrics={"images_rendered": vis_count})

        # Save Parent Chunks and Diagnostic Report for inspection
        (self.output_dir / "chunks" / f"{doc_id}_parent_chunks.json").write_text(
            json.dumps([p.to_dict() for p in parent_chunks], indent=2), encoding="utf-8"
        )
        (self.output_dir / "chunks" / f"{doc_id}_chunking_diagnostics.json").write_text(
            json.dumps(adaptive_result["diagnostic_report"].to_dict(), indent=2), encoding="utf-8"
        )

        orig_gliner = getattr(self.extractor, "enable_gliner", True)
        if (total_doc_pages > 40 and not full_potential) or engine.lower() == "fast":
            self.extractor.enable_gliner = False

        _report_progress("entity_extraction", 75, "Extracting academic knowledge and metric facts")
        t_ent = time.perf_counter()
        try:
            for chunk_record in all_chunks:
                pno = chunk_record.get("primary_page", 1)
                doc_pno = chunk_record.get("printed_page")
                cleaned_text = chunk_record.get("plain_text", "")
                heading = chunk_record.get("heading", "")
                chunk_id = chunk_record["chunk_id"]

                # Register Chunk entity in Knowledge Graph for Dynamic Neighborhood Cypher Traversal
                chunk_ent = AcademicEntity(
                    entity_id=chunk_id,
                    label="Chunk",
                    name=f"Chunk {chunk_id}",
                    properties={
                        "document_id": doc_id,
                        "primary_page": pno,
                        "printed_page": doc_pno,
                        "heading": heading,
                        "pdf_filename": pdf_path.name,
                        "parent_chunk_id": chunk_record.get("parent_chunk_id"),
                    },
                    provenance={"pdf_filename": pdf_path.name, "page_number": pno, "printed_page": doc_pno, "chunk_id": chunk_id},
                )
                all_entities.append(chunk_ent)

                # Extract Academic Entities & Relations
                ents, rels = self.extractor.extract_academic_knowledge(
                    text=cleaned_text,
                    pdf_filename=pdf_path.name,
                    page_number=pno,
                    section_heading=heading,
                    chunk_id=chunk_id,
                    university_name=institution_name,
                )
                all_entities.extend(ents)
                all_relations.extend(rels)

                # Link Chunk to extracted Academic Entities
                for e in ents:
                    all_relations.append(AcademicRelation(
                        relation_id=f"rel_{chunk_id}_{e.entity_id}_mentions",
                        source_id=chunk_id,
                        source_label="Chunk",
                        relation_type="MENTIONS",
                        target_id=e.entity_id,
                        target_label=e.label,
                        provenance={"pdf_filename": pdf_path.name, "page_number": pno, "chunk_id": chunk_id},
                    ))

                # Extract Quantitative Facts via FactEngine
                extract_and_link_facts(
                    fact_engine=self.fact_engine,
                    cleaned_text=cleaned_text,
                    doc_id=doc_id,
                    institution_name=institution_name,
                    pno=pno,
                    doc_pno=doc_pno,
                    chunk_id=chunk_id,
                    pdf_filename=pdf_path.name,
                    all_entities=all_entities,
                    all_relations=all_relations,
                )
        finally:
            self.extractor.enable_gliner = orig_gliner
        ledger.record("entity_extraction", duration_ms=(time.perf_counter() - t_ent) * 1000.0, metrics={"entities": len(all_entities), "relations": len(all_relations)})

        # Persist artifacts and sync ChromaDB, Neo4j, and Postgres
        _report_progress("embedding", 90, f"{models.EMBEDDING_MODEL_NAME} dense vector indexing and Neo4j graph synchronization")
        t_sync = time.perf_counter()
        (
            unique_entities,
            unique_relations,
            vector_count,
            neo4j_res,
            consistency_audit,
        ) = sync_and_persist_artifacts(
            doc_id=doc_id,
            pdf_path=pdf_path,
            output_dir=self.output_dir,
            all_chunks=all_chunks,
            all_entities=all_entities,
            all_relations=all_relations,
            vector_engine=self.vector_engine,
            neo4j_db=self.neo4j_db,
            postgres=self.postgres,
            t0=t0,
            institution=institution_name,
            reporting_period=reporting_period,
        )
        facts_count = len([e for e in unique_entities.values() if e.label == "MetricFact"])
        ledger.record("storage_sync", duration_ms=(time.perf_counter() - t_sync) * 1000.0, metrics={"vectors": vector_count, "neo4j_synced": bool(neo4j_res.get("synced", False))})
        ledger.assert_invariants()

        # Update persistent manifest and write atomic completion marker
        update_manifest_entry(
            output_dir=self.output_dir,
            pdf_path=pdf_path,
            pages_processed=pages_to_process,
            chunks_count=len(all_chunks),
        )
        mark_complete(
            markers_dir,
            run_id=doc_id,
            inputs_fp=in_fp,
            config_fp=cfg_fp,
            extra={
                "document": pdf_path.name,
                "institution": institution_name,
                "period": reporting_period,
                "chunks_count": len(all_chunks),
                "vector_count": vector_count,
            },
        )

        _report_progress("ready", 100, f"Ingested {len(all_chunks)} chunks, {len(unique_entities)} entities")

        return {
            "document": pdf_path.name,
            "doc_id": doc_id,
            "institution": institution_name,
            "period": reporting_period,
            "pages_processed": pages_to_process,
            "total_pages": total_doc_pages,
            "chunks_count": len(all_chunks),
            "entities_count": len(unique_entities),
            "relations_count": len(unique_relations),
            "facts_extracted": facts_count,
            "triples_extracted": len(unique_relations),
            "entities": [e.to_dict() for e in unique_entities.values()],
            "relationships": [r.to_dict() for r in unique_relations.values()],
            "facts": [e.to_dict() for e in unique_entities.values()],
            "triples": [r.to_dict() for r in unique_relations.values()],
            "neo4j_synced": neo4j_res.get("synced", False),
            "consistency_audit": consistency_audit,
            "stage_ledger": ledger.to_dict(),
        }

    def process_all_downloads(self, max_pages_per_doc: Optional[int] = None, engine: str = "fast") -> Dict[str, Any]:
        """
        Process every PDF report in the Download folder into the live Neo4j database.
        """
        pdfs = sorted([p for p in self.download_dir.glob("*.pdf") if should_ingest(p)])
        print("\n======================================================================")
        print(f" 🚀 STARTING FULL ACADEMIC GRAPHRAG INGESTION ({len(pdfs)} PDFS)")
        print(f" Source: {self.download_dir}")
        print(" Target: Neo4j (bolt://localhost:7687) & ChromaDB")
        print("======================================================================")

        results = []
        tot_chunks = 0
        tot_entities = 0
        tot_relations = 0

        for pdf in pdfs:
            res = self.process_pdf(pdf, max_pages=max_pages_per_doc, engine=engine)
            results.append(res)
            tot_chunks += res["chunks_count"]
            tot_entities += res["entities_count"]
            tot_relations += res["relations_count"]

        # Global summary
        print("\n======================================================================")
        print(" 📊 [ACADEMIC INGESTION COMPLETED SUCCESSFULLY]")
        print(f" Total PDF Documents Ingested: {len(results)}")
        print(f" Total Semantic Context Chunks: {tot_chunks}")
        print(f" Total Academic Entities in Neo4j: {tot_entities}")
        print(f" Total Academic Relationships in Neo4j: {tot_relations}")
        print(f" Artifacts Stored in: {self.output_dir}")
        print("======================================================================\n")

        return {
            "status": "success",
            "total_documents": len(results),
            "total_chunks": tot_chunks,
            "total_entities": tot_entities,
            "total_relations": tot_relations,
            "documents": results,
        }


if __name__ == "__main__":
    pipeline = AcademicPipelineIngestor()
    pipeline.process_all_downloads(max_pages_per_doc=25)
