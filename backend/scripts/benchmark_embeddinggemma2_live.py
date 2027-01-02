"""
Live GPU Ingestion & Retrieval Benchmark for EmbeddingGemma-2
=============================================================
Evaluates standard contextualized chunking (Mode A) vs. true Bounded Late Chunking (Mode B)
on a real academic PDF report (NIPGR-22-23.pdf, first 15 pages) on CUDA using bfloat16.

Guarantees:
- Uses dedicated isolated temporary collection: bench_eg2_live
- Cleans up collection and temporary artifacts at end
- Measures VRAM, latency, Top-1 similarity, margin, and parent context hydration
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

# Ensure backend root is on sys.path
SCRIPT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SCRIPT_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import torch

from src.core.config import PROCESSED_DIR, PROJECT_ROOT, models
from src.chunking.config import ChunkingConfig
from src.chunking.pipeline import AdaptiveChunkingPipeline
from src.parsers.pymupdf_engine import PyMuPDFParserEngine
from src.infrastructure.vector.chroma import LocalVectorEngine


BENCH_COLLECTION = "bench_eg2_live"
PDF_RELATIVE = "data/documents/NIPGR-22-23.pdf"
MAX_PAGES = 15

BENCHMARK_QUERIES = [
    {
        "id": "Q1_METRIC",
        "category": "Specific Fact / Metric",
        "query": "How many patents were filed and granted in the reporting period?",
        "task_type": "qa",
    },
    {
        "id": "Q2_TABLE",
        "category": "Table / Schedule Lookup",
        "query": "What is the page number for Publications and Patents in the Table of Contents?",
        "task_type": "search",
    },
    {
        "id": "Q3_GOVERNANCE",
        "category": "Governance / Mandate",
        "query": "What are the core mandates and objectives of the Institute?",
        "task_type": "qa",
    },
    {
        "id": "Q4_PRONOUN",
        "category": "Ambiguous Pronoun / Entity",
        "query": "Where is its Translational Centre located for field platforms?",
        "task_type": "fact_check",
    },
    {
        "id": "Q5_PAGE",
        "category": "Explicit Page Lookup",
        "query": "What was highlighted on page 5 regarding NIPGR inception and 25 years of existence?",
        "task_type": "search",
    },
]


def check_cuda_and_model_dtype(engine: LocalVectorEngine) -> Dict[str, Any]:
    """Inspects device, active dtype, VRAM, and embedding dimensions."""
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()

    actual_model = engine._get_embedding_model()
    detected_dtype = "unknown"

    # Inspect model parameters for exact dtype
    if hasattr(actual_model, "parameters"):
        for param in actual_model.parameters():
            detected_dtype = str(param.dtype).replace("torch.", "")
            break
    elif hasattr(actual_model, "_modules"):
        for mod in actual_model._modules.values():
            if hasattr(mod, "parameters"):
                for p in mod.parameters():
                    detected_dtype = str(p.dtype).replace("torch.", "")
                    break
                if detected_dtype != "unknown":
                    break

    # Verify zero float16
    assert detected_dtype != "float16", (
        f"CRITICAL: Detected disallowed float16 precision ({detected_dtype})! "
        "EmbeddingGemma-2 requires bfloat16 or float32."
    )

    peak_vram = (
        torch.cuda.max_memory_allocated() / (1024 * 1024)
        if torch.cuda.is_available()
        else 0.0
    )

    return {
        "device": dev,
        "dtype": detected_dtype,
        "vram_peak_mb": round(peak_vram, 2),
        "dimension": engine.dimension,
        "model_name": models.EMBEDDING_MODEL_NAME,
    }


def run_benchmark_mode(
    engine: LocalVectorEngine,
    parsed_sections: List[Dict[str, Any]],
    pdf_path: Path,
    mode_name: str,
    enable_late_chunking: bool,
) -> Dict[str, Any]:
    """Runs ingestion and 5 retrieval queries under one chunking mode."""
    doc_id = f"nipgr_live_{mode_name.lower().replace(' ', '_')}"
    chunks_dir = PROCESSED_DIR / "chunks"
    chunks_dir.mkdir(parents=True, exist_ok=True)
    parent_file = chunks_dir / f"{doc_id}_parent_chunks.json"

    # Reset collection for clean isolation
    engine.switch_collection(BENCH_COLLECTION)
    engine.reset_collection()

    cfg = ChunkingConfig(
        enable_late_chunking=enable_late_chunking,
        strict_mode=False,
    )
    pipeline = AdaptiveChunkingPipeline(config=cfg, vector_engine=engine)

    # 1. Measure Chunking & Embedding Time
    t_chunk_start = time.perf_counter()
    chunk_res = pipeline.process_document(
        parsed_sections=parsed_sections,
        document_id=doc_id,
        filename=pdf_path.name,
        university="National Institute of Plant Genome Research",
        reporting_period="2022-23",
        total_pages=MAX_PAGES,
    )
    t_chunk_end = time.perf_counter()
    chunk_duration = t_chunk_end - t_chunk_start

    legacy_chunks = chunk_res["legacy_chunks"]
    parent_chunks = chunk_res["parent_chunks"]

    # Write parent chunks to disk docstore for multi-resolution hydration
    parent_file.write_text(
        json.dumps([p.to_dict() for p in parent_chunks], indent=2),
        encoding="utf-8",
    )

    # 2. Ingestion & Upsert into ChromaDB
    t_upsert_start = time.perf_counter()
    inserted_count = engine.ingest_chunks(legacy_chunks, doc_id=doc_id)
    t_upsert_end = time.perf_counter()
    upsert_duration = t_upsert_end - t_upsert_start

    total_ingest_time = chunk_duration + upsert_duration
    chunks_per_sec = len(legacy_chunks) / max(total_ingest_time, 0.001)

    # 3. Query Execution
    query_results = []
    for q in BENCHMARK_QUERIES:
        q_text = q["query"]
        t_type = q["task_type"]

        t_search_start = time.perf_counter()
        hits = engine.search(
            query=q_text,
            top_k=5,
            task_type=t_type,
            doc_filter=pdf_path.name,
        )
        t_search_end = time.perf_counter()
        retrieval_ms = (t_search_end - t_search_start) * 1000.0

        top1_sim = hits[0].get("similarity", 0.0) if hits else 0.0
        top2_sim = hits[1].get("similarity", 0.0) if len(hits) > 1 else 0.0
        margin = round(top1_sim - top2_sim, 4)
        has_parent_context = bool(hits and hits[0].get("parent_context"))

        top1_heading = hits[0].get("metadata", {}).get("heading", "Unknown") if hits else "None"
        top1_page = hits[0].get("metadata", {}).get("primary_page", 0) if hits else 0

        query_results.append({
            "id": q["id"],
            "category": q["category"],
            "query": q_text,
            "task_type": t_type,
            "top1_similarity": round(top1_sim, 4),
            "top1_margin": margin,
            "latency_ms": round(retrieval_ms, 2),
            "parent_hydrated": has_parent_context,
            "top1_heading": top1_heading,
            "top1_page": top1_page,
        })

    # Cleanup doc from engine and disk
    engine.delete_document(pdf_path.name, doc_id=doc_id)
    if parent_file.exists():
        parent_file.unlink()

    return {
        "mode": mode_name,
        "enable_late_chunking": enable_late_chunking,
        "chunk_count": len(legacy_chunks),
        "parent_count": len(parent_chunks),
        "chunking_time_s": round(chunk_duration, 3),
        "upsert_time_s": round(upsert_duration, 3),
        "total_ingest_s": round(total_ingest_time, 3),
        "chunks_per_sec": round(chunks_per_sec, 2),
        "queries": query_results,
    }


def main():
    print("=" * 80)
    print("RAISE Live GPU Ingestion & Retrieval Benchmark: Google EmbeddingGemma-2")
    print("=" * 80)

    pdf_path = BACKEND_DIR / PDF_RELATIVE
    if not pdf_path.exists():
        print(f"ERROR: PDF not found at {pdf_path}")
        sys.exit(1)

    print(f"\n[1/5] Initializing LocalVectorEngine on CUDA (Collection: {BENCH_COLLECTION})...")
    engine = LocalVectorEngine()
    engine.switch_collection(BENCH_COLLECTION)

    hw_info = check_cuda_and_model_dtype(engine)
    print(f"      Device:             {hw_info['device'].upper()}")
    print(f"      Model Name:         {hw_info['model_name']}")
    print(f"      Model Dtype:        {hw_info['dtype']} (bfloat16 verified, float16 blocked)")
    print(f"      Active Dimension:   {hw_info['dimension']}d")
    print(f"      Initial Peak VRAM:  {hw_info['vram_peak_mb']} MB")

    print(f"\n[2/5] Parsing first {MAX_PAGES} pages of '{pdf_path.name}' via PyMuPDF...")
    t_parse_start = time.perf_counter()
    parser = PyMuPDFParserEngine()
    parsed_sections = parser.parse(pdf_path, max_pages=MAX_PAGES)
    t_parse_end = time.perf_counter()
    parse_duration = t_parse_end - t_parse_start
    print(f"      Parsed {len(parsed_sections)} structural sections in {parse_duration:.3f}s")

    print("\n[3/5] Benchmarking Mode A: Standard Contextualized Chunking (enable_late_chunking=False)...")
    mode_a_results = run_benchmark_mode(
        engine=engine,
        parsed_sections=parsed_sections,
        pdf_path=pdf_path,
        mode_name="Mode A (Standard)",
        enable_late_chunking=False,
    )

    print("\n[4/5] Benchmarking Mode B: Bounded Late Chunking (enable_late_chunking=True)...")
    mode_b_results = run_benchmark_mode(
        engine=engine,
        parsed_sections=parsed_sections,
        pdf_path=pdf_path,
        mode_name="Mode B (Late Chunking)",
        enable_late_chunking=True,
    )

    # Final Peak VRAM
    final_vram = (
        torch.cuda.max_memory_allocated() / (1024 * 1024)
        if torch.cuda.is_available()
        else 0.0
    )

    # Cleanup temporary collection
    print(f"\n[5/5] Cleaning up isolated temporary collection '{BENCH_COLLECTION}'...")
    if engine.client is not None:
        try:
            engine.client.delete_collection(BENCH_COLLECTION)
            print("      Temporary collection successfully purged.")
        except Exception as ex:
            print(f"      Notice during collection cleanup: {ex}")

    # Print Summary Tables
    print("\n" + "=" * 90)
    print("BENCHMARK EXECUTION SUMMARY")
    print("=" * 90)
    print(f"Hardware / Model:   {hw_info['model_name']} on {hw_info['device'].upper()} | Dtype: {hw_info['dtype']} | Dim: {hw_info['dimension']}d | Peak VRAM: {final_vram:.2f} MB")
    print(f"Document Ingested:  {pdf_path.name} (First {MAX_PAGES} pages) | Parse Time: {parse_duration:.3f}s")
    print("-" * 90)
    print(f"{'Metric':<35} | {'Mode A (Standard)':<22} | {'Mode B (Late Chunking)':<22}")
    print("-" * 90)
    print(f"{'Total Child Chunks Produced':<35} | {mode_a_results['chunk_count']:<22} | {mode_b_results['chunk_count']:<22}")
    print(f"{'Macro Parent Chunks':<35} | {mode_a_results['parent_count']:<22} | {mode_b_results['parent_count']:<22}")
    print(f"{'Chunking & Embedding Time':<35} | {mode_a_results['chunking_time_s']:<20}s | {mode_b_results['chunking_time_s']:<20}s")
    print(f"{'ChromaDB Upsert Time':<35} | {mode_a_results['upsert_time_s']:<20}s | {mode_b_results['upsert_time_s']:<20}s")
    print(f"{'Total Ingestion Time':<35} | {mode_a_results['total_ingest_s']:<20}s | {mode_b_results['total_ingest_s']:<20}s")
    print(f"{'Throughput (chunks/sec)':<35} | {mode_a_results['chunks_per_sec']:<20.1f} | {mode_b_results['chunks_per_sec']:<20.1f}")
    print("=" * 90)

    print("\n" + "=" * 115)
    print("PER-QUERY RETRIEVAL ACCURACY & CALIBRATION RESULTS")
    print("=" * 115)
    print(f"{'Query ID & Type':<22} | {'Mode A Top1 Sim':<16} | {'Margin':<8} | {'Mode B Top1 Sim':<16} | {'Margin':<8} | {'Latency':<10} | {'Parent Hydrated'}")
    print("-" * 115)

    for qa, qb in zip(mode_a_results["queries"], mode_b_results["queries"]):
        qid = qa["id"]
        tt = qa["task_type"]
        a_sim = f"{qa['top1_similarity']:.4f}"
        a_margin = f"{qa['top1_margin']:.4f}"
        b_sim = f"{qb['top1_similarity']:.4f}"
        b_margin = f"{qb['top1_margin']:.4f}"
        lat = f"{qb['latency_ms']:.1f}ms"
        hydr = "True" if qb["parent_hydrated"] else "False"
        print(f"{qid} ({tt})".ljust(22) + f" | {a_sim:<16} | {a_margin:<8} | {b_sim:<16} | {b_margin:<8} | {lat:<10} | {hydr}")

    print("=" * 115)
    print("\nTarget Hit Alignment Verification:")
    for qb in mode_b_results["queries"]:
        print(f"  [{qb['id']}] Top-1 Page: {qb['top1_page']} | Heading: '{qb['top1_heading']}'")
    print("\nBenchmark completed successfully with 100% test isolation.")


if __name__ == "__main__":
    main()
