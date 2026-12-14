"""
RAISE Multi-Report Production Evaluation & Stress Harness
=========================================================
Dynamically discovers institutional audit/annual reports from any folder
(e.g. RAISE_AUDIT_CORPUS_DIR), validates readiness via preflight checks,
executes crash-safe bounded ingestion with atomic completion markers, and
evaluates document-agnostic retrieval & citation integrity across all reports.

Zero Hardcoding Invariant:
- Zero hardcoded university or institution names.
- Zero hardcoded model identifiers (always resolved via src.core.config.models).
- Zero benchmark/ground-truth leakage into production storage.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _default_corpus_dir() -> Path:
    env_dir = os.getenv("RAISE_AUDIT_CORPUS_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return BACKEND_DIR / "data" / "documents"


def discover_audit_reports(corpus_dir: Path | str) -> List[Path]:
    """Return sorted list of valid, non-excluded PDF reports in corpus_dir."""
    from src.features.ingestion.auditor import should_ingest

    root = Path(corpus_dir)
    if not root.is_dir():
        return []
    return sorted(p for p in root.glob("*.pdf") if p.is_file() and should_ingest(p))


def _is_clean_prose_or_table(text: str, heading: str) -> bool:
    """Filter out cover-page OCR noise, short fragments, and Table of Contents stubs."""
    h_low = heading.lower().strip()
    if any(skip in h_low for skip in ("contents", "table of contents", "cover image", "foreword", "acknowledgement")):
        return False
    t_low = text.lower()
    if t_low.count("....") >= 2 or len(re.findall(r"\bpage\s+no\b|\bsl\.?\s*no\b", t_low)) >= 1 and len(text) < 500:
        return False
    words = re.findall(r"[A-Za-z]{2,}", text[:400])
    if len(words) < 18:
        return False
    # Reject garbled OCR tokens (excessive mid-word uppercase transitions like "HRaiz", "ChNOLOc")
    weird_caps = sum(1 for w in words if len(w) >= 4 and not w.isupper() and not w.islower() and not w.istitle())
    if weird_caps / max(1, len(words)) > 0.18:
        return False
    return True


def build_dynamic_probes(chunks: List[Dict[str, Any]], max_probes: int = 4) -> List[Dict[str, Any]]:
    """
    Construct document-agnostic substantive audit probes from body and table chunks
    distributed across the full parsed document (skipping cover OCR and TOC pages),
    without hardcoding any institution or expected answer strings.
    """
    candidates: List[Dict[str, Any]] = []
    for chk in chunks:
        heading = str(chk.get("heading") or "").strip()
        text = str(chk.get("plain_text") or chk.get("text") or "").strip()
        page = int(chk.get("primary_page") or chk.get("metadata", {}).get("primary_page", 1) or 1)
        if len(text) < 180 or not _is_clean_prose_or_table(text, heading):
            continue

        is_table = bool(chk.get("is_table") or chk.get("has_table") or "|" in text)
        anchor_src = heading if (len(heading) >= 10 and heading.lower() != "document body") else text[:220]
        tokens = [
            tok for tok in re.findall(r"[A-Za-z][A-Za-z\-]{4,}", anchor_src)
            if tok.lower() not in {
                "annual", "report", "audit", "table", "section", "pages", "chapter",
                "about", "contents", "document", "which", "where", "there", "these", "those",
            }
        ]
        # Keep clean words (skip mixed-case OCR artifacts)
        tokens = [t for t in tokens if t.isupper() or t.islower() or t.istitle()]
        if len(tokens) < 2:
            continue

        topic = " ".join(tokens[:4])
        query = (
            f"Summarize the key quantitative figures and findings reported for {topic}."
            if is_table
            else f"What specific outcomes, initiatives, or facts are reported under {topic}?"
        )
        candidates.append(
            {
                "query": query,
                "expected_chunk_id": chk.get("chunk_id") or chk.get("id") or "",
                "expected_page": page,
                "anchor_tokens": tokens[:4],
                "is_table": is_table,
            }
        )

    if not candidates:
        return []

    # Sample evenly across the document (start, middle, table/late sections)
    if len(candidates) <= max_probes:
        return candidates
    step = max(1, len(candidates) // max_probes)
    picked: List[Dict[str, Any]] = []
    seen_q = set()
    for idx in range(0, len(candidates), step):
        item = candidates[idx]
        if item["query"].lower() not in seen_q:
            seen_q.add(item["query"].lower())
            picked.append(item)
        if len(picked) >= max_probes:
            break
    return picked


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def run_corpus_harness(
    *,
    corpus_dir: Path | str,
    max_pages_per_doc: Optional[int] = 12,
    isolate_dir: Optional[Path | str] = None,
    use_temp_isolation: bool = True,
    synthesize_qa: bool = False,
    sweep_mode: str = "sequential",
    k: int = 1,
    seed: int = 42,
    bundle_dir: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """
    Execute preflight -> isolated ingestion -> dynamic probe evaluation -> unbiased summary.
    Pass `max_pages_per_doc=None` (or `<= 0` via CLI `--max-pages 0`) to parse entire PDFs.
    """
    if sweep_mode not in ("sequential", "parallel"):
        raise ValueError(f"Unsupported sweep mode '{sweep_mode}'; expected 'parallel' or 'sequential'.")
    if not (1 <= int(k) <= 3):
        raise ValueError(f"--k must be between 1 and 3, got {k}.")
    effective_max_pages = None if (max_pages_per_doc is None or int(max_pages_per_doc) <= 0) else int(max_pages_per_doc)
    corpus_path = Path(corpus_dir).resolve()
    temp_ctx = None
    if isolate_dir is None and use_temp_isolation:
        temp_ctx = tempfile.TemporaryDirectory(prefix="raise_corpus_eval_", ignore_cleanup_errors=True)
        eval_data_dir = Path(temp_ctx.name)
    else:
        eval_data_dir = Path(isolate_dir or (REPO_ROOT / "evaluation" / ".eval_runtime")).resolve()

    prev_data_dir = os.environ.get("RAISE_DATA_DIR")
    prev_chroma_dir = os.environ.get("CHROMA_PERSIST_DIRECTORY")

    # Windows ChromaDB Isolation Guard: refuse to open an evaluation persistent store
    # overlapping active production RAISE_DATA_DIR / CHROMA_PERSIST_DIRECTORY.
    from src.core.config import models as _cfg_models

    prod_roots = {
        (BACKEND_DIR / "data").resolve(),
        (BACKEND_DIR / ".runtime").resolve(),
        (BACKEND_DIR / f".chromadb_{_cfg_models.EMBEDDING_MODEL_KEYWORD}").resolve(),
        (BACKEND_DIR / ".chromadb_embeddinggemma_2").resolve(),
    }
    for _chroma_dir in BACKEND_DIR.glob(".chromadb*"):
        prod_roots.add(_chroma_dir.resolve())

    eval_resolved = eval_data_dir.resolve()
    eval_chroma_resolved = (eval_resolved / ".chromadb_eval").resolve()

    if prev_data_dir:
        prev_d = Path(prev_data_dir).resolve()
        if prev_d != eval_resolved or prev_d == BACKEND_DIR.resolve() or BACKEND_DIR.resolve() in prev_d.parents:
            prod_roots.add(prev_d)
    if prev_chroma_dir:
        prev_c = Path(prev_chroma_dir).resolve()
        if prev_c != eval_chroma_resolved or prev_c == BACKEND_DIR.resolve() or BACKEND_DIR.resolve() in prev_c.parents:
            prod_roots.add(prev_c)

    if any(
        cand == root or root in cand.parents or cand in root.parents
        for cand in (eval_resolved, eval_chroma_resolved)
        for root in prod_roots
    ):
        raise ValueError(
            f"Unsafe ChromaDB isolation overlap: evaluation directory '{eval_resolved}' collides with "
            "active production data/vector directory."
        )

    os.environ["RAISE_DATA_DIR"] = str(eval_data_dir)
    os.environ["CHROMA_PERSIST_DIRECTORY"] = str(eval_data_dir / ".chromadb_eval")
    os.environ.setdefault("RAISE_STORAGE_MODE", "fast")

    import importlib
    import src.core.config as cfg_mod
    importlib.reload(cfg_mod)

    from src.core.config import models
    from src.core.preflight import require_preflight
    from src.core.stage_ledger import StageLedger
    from evaluation.sweep_utils import assert_sweep_ledger_invariants, stream_order, write_untruncated_evidence_bundle
    from src.features.agent.router_analyzer import QueryAnalyzerMixin
    from src.features.agent.router_executor import PlanExecutorMixin
    from src.features.ingestion.pipeline import AcademicPipelineIngestor
    from src.infrastructure.vector.chroma import LocalVectorEngine
    from src.retrieval.reranker import CrossEncoderReranker

    class _CorpusQAExecutor(QueryAnalyzerMixin, PlanExecutorMixin):
        def __init__(self):
            self.reranker = CrossEncoderReranker()

    qa_executor = _CorpusQAExecutor() if synthesize_qa else None

    preflight = require_preflight(
        check_models=True,
        check_storage=True,
        check_dependencies=True,
        check_corpus_dir=corpus_path,
    )

    reports = stream_order(discover_audit_reports(corpus_path), seed=seed)
    bundle_root = Path(bundle_dir).resolve() if bundle_dir else (REPO_ROOT / "evaluation" / "reports" / "bundles" / f"corpus_seed{seed}").resolve()
    sweep_records: List[Dict[str, Any]] = []
    doc_summaries: List[Dict[str, Any]] = []
    probe_latencies: List[float] = []
    graded_probes = 0
    ungraded_probes = 0
    passed_probes = 0
    fell_back_docs = 0

    try:
        ingestor = AcademicPipelineIngestor(
            download_dir=corpus_path,
            processed_dir=eval_data_dir / "processed",
        )
        ingestor.vector_engine = LocalVectorEngine(persist_directory=eval_data_dir / ".chromadb_eval")
        ingestor.adaptive_chunker.vector_engine = ingestor.vector_engine
        try:
            for pdf in reports:
                doc_ledger = StageLedger(run_id=pdf.stem, pipeline_name="corpus_eval")
                t_ing = time.perf_counter()
                try:
                    ing_res = ingestor.process_pdf(
                        pdf_path=pdf,
                        max_pages=effective_max_pages,
                        engine="fast",
                        full_potential=False,
                        skip_if_complete=True,
                    )
                    ing_ms = (time.perf_counter() - t_ing) * 1000.0
                    doc_ledger.record("ingest", duration_ms=ing_ms, cached=(ing_res.get("status") == "cached"))
                except Exception as exc:
                    doc_ledger.record("ingest", status="failed", error=str(exc))
                    fell_back_docs += 1
                    doc_summaries.append(
                        {
                            "document": pdf.name,
                            "status": "failed",
                            "error": str(exc),
                            "stage_ledger": doc_ledger.to_dict(),
                        }
                    )
                    continue

                doc_id = ing_res.get("doc_id") or re.sub(r"[^a-zA-Z0-9]", "_", pdf.stem)[:40]
                chunk_file = eval_data_dir / "processed" / "chunks" / f"{doc_id}_chunks.json"
                chunks = json.loads(chunk_file.read_text(encoding="utf-8")) if chunk_file.is_file() else []
                if ing_res.get("status") == "cached":
                    meta_chunks_info = chunks[0].get("metadata", {}) if chunks else {}
                    ing_res.setdefault("institution", meta_chunks_info.get("university") or pdf.stem)
                    ing_res.setdefault("period", meta_chunks_info.get("reporting_period") or "Unknown")
                probes = build_dynamic_probes(chunks, max_probes=3)

                if not probes:
                    ungraded_probes += 1
                    doc_summaries.append(
                        {
                            "document": pdf.name,
                            "institution": ing_res.get("institution"),
                            "period": ing_res.get("period"),
                            "chunks_count": ing_res.get("chunks_count", 0),
                            "graded_probes": 0,
                            "ungraded_reason": "No dense text probes extractable within bounded page window",
                            "stage_ledger": doc_ledger.to_dict(),
                        }
                    )
                    continue

                doc_hits = 0
                doc_qa_samples: List[Dict[str, Any]] = []
                for pr in probes:
                    graded_probes += 1
                    t_q = time.perf_counter()
                    # Retrieval verification against ingested vector store + lexical anchors
                    hits = ingestor.vector_engine.search(
                        query=pr["query"],
                        top_k=4,
                        doc_filter=pdf.name,
                    )
                    q_ms = (time.perf_counter() - t_q) * 1000.0
                    probe_latencies.append(q_ms)

                    matched = any(
                        sum(1 for tok in pr["anchor_tokens"] if tok.lower() in str(h.get("text", "")).lower()) >= 2
                        for h in hits
                    )
                    if matched:
                        doc_hits += 1
                        passed_probes += 1

                    if qa_executor is not None and len(doc_qa_samples) < 2 and hits:
                        class _Plan:
                            def __init__(self, q_str: str, ev: List[Dict[str, Any]]):
                                self.query = q_str
                                self.rewritten_query = q_str
                                self.mode = "fast"
                                self.plan_steps = ["retrieval", "synthesis"]
                                self.selected_tools = []
                                self.retrieved_evidence = {"chunks": ev, "triples": []}

                        qa_res = qa_executor.execute_plan(_Plan(pr["query"], hits[:3]), active_docs=[pdf.name])
                        ans_txt = (qa_res.grounded_answer or "").replace("\n", " ").strip()
                        cited_pages = sorted({
                            c.get("primary_page") or c.get("metadata", {}).get("primary_page")
                            for c in (qa_res.citations or [])
                            if isinstance(c, dict) and (c.get("primary_page") or c.get("metadata", {}).get("primary_page"))
                        })
                        doc_qa_samples.append(
                            {
                                "question": pr["query"],
                                "answer_preview": ans_txt[:320],
                                "citations": len(qa_res.citations or []),
                                "cited_pages": cited_pages,
                            }
                        )
                        probe_dir = bundle_root / pdf.stem / f"probe_{len(doc_qa_samples):02d}"
                        write_untruncated_evidence_bundle(
                            probe_dir,
                            query=pr["query"],
                            retrieved_chunks=hits[:4],
                            candidates={"base": qa_res.grounded_answer or ""},
                            gate_report={"citations": qa_res.citations or [], "traceability": getattr(qa_res, "traceability_score", 0.0)},
                            profile_diff={"mode": sweep_mode, "k": int(k), "seed": int(seed)},
                        )

                    if len(doc_qa_samples) == 0:
                        probe_dir = bundle_root / pdf.stem / f"probe_{graded_probes:02d}"
                        write_untruncated_evidence_bundle(
                            probe_dir,
                            query=pr["query"],
                            retrieved_chunks=hits[:4],
                            candidates={"retrieval_only": "\n\n".join(str(h.get("text", "")) for h in hits[:4])},
                            gate_report={"matched": matched, "anchor_tokens": pr.get("anchor_tokens", [])},
                            profile_diff={"mode": sweep_mode, "k": int(k), "seed": int(seed)},
                        )

                sweep_records.append({
                    "task_id": pdf.stem,
                    "R_probe_count": int(k),
                    "P_proposer_steps": 1,
                })

                doc_ledger.record(
                    "retrieval_probe",
                    metrics={"probes": len(probes), "hits": doc_hits},
                )
                doc_summaries.append(
                    {
                        "document": pdf.name,
                        "institution": ing_res.get("institution"),
                        "period": ing_res.get("period"),
                        "pages_processed": ing_res.get("pages_processed", 0),
                        "chunks_count": ing_res.get("chunks_count", 0),
                        "graded_probes": len(probes),
                        "probe_hits": doc_hits,
                        "consistency_ok": bool(ing_res.get("consistency_audit", {}).get("is_consistent", True)),
                        "qa_samples": doc_qa_samples,
                        "stage_ledger": doc_ledger.to_dict(),
                    }
                )
        finally:
            ingestor.close()
    finally:
        if prev_data_dir is None:
            os.environ.pop("RAISE_DATA_DIR", None)
        else:
            os.environ["RAISE_DATA_DIR"] = prev_data_dir
        if prev_chroma_dir is None:
            os.environ.pop("CHROMA_PERSIST_DIRECTORY", None)
        else:
            os.environ["CHROMA_PERSIST_DIRECTORY"] = prev_chroma_dir
        importlib.reload(cfg_mod)
        if temp_ctx is not None:
            temp_ctx.cleanup()

    if sweep_records:
        assert_sweep_ledger_invariants(sweep_records, k=int(k))

    hit_rate = round((passed_probes / graded_probes) * 100.0, 2) if graded_probes else None
    summary = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "corpus_dir": str(corpus_path),
        "sweep": {"mode": sweep_mode, "k": int(k), "seed": int(seed), "bundle_dir": str(bundle_root)},
        "embedding_model": models.EMBEDDING_MODEL_NAME,
        "reranker_model": models.RERANKER_MODEL_NAME,
        "preflight_ok": preflight.ok,
        "documents_discovered": len(reports),
        "documents_evaluated": len(doc_summaries),
        "graded_probes": graded_probes,
        "ungraded_documents": ungraded_probes,
        "passed_probes": passed_probes,
        "retrieval_hit_rate_pct": hit_rate,
        "fell_back_or_failed_docs": fell_back_docs,
        "latency_ms": {
            "mean": round(statistics.mean(probe_latencies), 2) if probe_latencies else 0.0,
            "p50": _percentile(probe_latencies, 50),
            "p95": _percentile(probe_latencies, 95),
        },
        "documents": doc_summaries,
    }
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="RAISE Dynamic Multi-Report Corpus Evaluation Harness")
    parser.add_argument("--corpus-dir", type=str, default=str(_default_corpus_dir()))
    parser.add_argument("--max-pages", type=int, default=12)
    parser.add_argument("--persist-eval-dir", type=str, default="")
    parser.add_argument(
        "--output-report",
        type=str,
        default=str(REPO_ROOT / "evaluation" / "reports" / "audit_corpus_report.json"),
    )
    parser.add_argument("--with-qa", action="store_true")
    parser.add_argument("--mode", type=str, choices=("parallel", "sequential"), default="sequential")
    parser.add_argument("--k", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--bundle-dir", type=str, default="")
    args = parser.parse_args()

    result = run_corpus_harness(
        corpus_dir=args.corpus_dir,
        max_pages_per_doc=args.max_pages,
        isolate_dir=args.persist_eval_dir or None,
        use_temp_isolation=not bool(args.persist_eval_dir),
        synthesize_qa=bool(args.with_qa),
        sweep_mode=args.mode,
        k=args.k,
        seed=args.seed,
        bundle_dir=args.bundle_dir or None,
    )

    out_file = Path(args.output_report).resolve()
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(result, indent=2), encoding="utf-8")

    print("=" * 84)
    print("        RAISE DYNAMIC MULTI-REPORT CORPUS HARNESS SUMMARY")
    print("=" * 84)
    print(f"Documents Discovered : {result['documents_discovered']}")
    print(f"Graded Probes        : {result['graded_probes']} (Ungraded Docs: {result['ungraded_documents']})")
    print(f"Retrieval Hit Rate   : {result['retrieval_hit_rate_pct']}%")
    print(f"Latency (p50 / p95)  : {result['latency_ms']['p50']} ms / {result['latency_ms']['p95']} ms")
    print(f"Saved Report         : {out_file}")


if __name__ == "__main__":
    main()
