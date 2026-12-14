"""
Production Harness, Atomic Run-Mark, Stage Ledger, and Multi-Report Corpus Tests
================================================================================
Verifies:
1. Preflight readiness validation and /api/preflight endpoint contract.
2. Atomic completion markers (runmark) with deterministic input/config fingerprinting.
3. StageLedger uniqueness/budget invariants and PipelineResult error propagation.
4. Generic institution resolution across varied synthetic institutional layouts.
5. Dynamic multi-report audit corpus discovery & isolated end-to-end ingestion
   on external report directories when available (zero hardcoded institution or model names).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.core.config import models
from src.core.preflight import PreflightError, require_preflight, run_preflight
from src.core.runmark import (
    clear_mark,
    config_fingerprint,
    inputs_fingerprint,
    is_complete,
    mark_complete,
    read_mark,
)
from src.core.stage_ledger import LedgerInvariantError, PipelineResult, StageLedger
from src.features.ingestion.institution_resolver import identify_institution


def test_preflight_checks_and_api_endpoint(tmp_path, monkeypatch):
    """Verify offline preflight diagnostics and FastAPI /api/preflight contract."""
    from dataclasses import replace
    import src.core.config as cfg_mod

    report = run_preflight(
        check_models=True,
        check_storage=True,
        check_dependencies=True,
        check_corpus_dir=tmp_path,
    )
    assert report.ok is True
    assert report.errors == []
    d = report.to_dict()
    assert d["ok"] is True
    assert any(c["name"] == "model_config" and cfg_mod.models.EMBEDDING_MODEL_NAME in c["detail"] for c in d["checks"])

    # Missing required model fails loudly via PreflightError
    monkeypatch.setattr(cfg_mod, "models", replace(cfg_mod.models, EMBEDDING_MODEL_NAME=""))
    with pytest.raises(PreflightError):
        require_preflight(check_models=True, check_storage=False, check_dependencies=False)
    monkeypatch.undo()

    from fastapi import FastAPI
    from src.api.routers.health import router as health_router

    mini_app = FastAPI()
    mini_app.include_router(health_router)
    client = TestClient(mini_app, raise_server_exceptions=False)
    resp = client.get("/api/preflight")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


def test_atomic_runmark_fingerprinting_and_invalidation(tmp_path):
    """Verify atomic completion markers invalidate automatically when input or config changes."""
    sample_pdf = tmp_path / "sample_audit.pdf"
    sample_pdf.write_bytes(b"%PDF-1.4\nSample synthetic report content\n%%EOF")
    markers_dir = tmp_path / "markers"

    in_fp = inputs_fingerprint(sample_pdf, max_pages=10)
    cfg_fp = config_fingerprint(
        embedding_model=models.EMBEDDING_MODEL_NAME,
        engine="fast",
        full_potential=False,
        extract_tables=True,
    )

    assert is_complete(markers_dir, run_id="doc_a", inputs_fp=in_fp, config_fp=cfg_fp) is False

    mark_path = mark_complete(
        markers_dir,
        run_id="doc_a",
        inputs_fp=in_fp,
        config_fp=cfg_fp,
        extra={"chunks_count": 42},
    )
    assert mark_path.is_file()
    assert is_complete(markers_dir, run_id="doc_a", inputs_fp=in_fp, config_fp=cfg_fp) is True
    assert read_mark(markers_dir, "doc_a")["chunks_count"] == 42

    # Config change invalidates completion marker
    changed_cfg = config_fingerprint(
        embedding_model=models.EMBEDDING_MODEL_NAME,
        engine="docling",
        full_potential=True,
        extract_tables=True,
    )
    assert is_complete(markers_dir, run_id="doc_a", inputs_fp=in_fp, config_fp=changed_cfg) is False

    # Input file mutation invalidates completion marker
    sample_pdf.write_bytes(b"%PDF-1.4\nUpdated synthetic report content\n%%EOF")
    new_in_fp = inputs_fingerprint(sample_pdf, max_pages=10)
    assert is_complete(markers_dir, run_id="doc_a", inputs_fp=new_in_fp, config_fp=cfg_fp) is False

    # Corrupt marker safely evaluates as incomplete
    mark_path.write_text("{corrupt json", encoding="utf-8")
    assert is_complete(markers_dir, run_id="doc_a", inputs_fp=in_fp, config_fp=cfg_fp) is False

    assert clear_mark(markers_dir, "doc_a") is True


def test_stage_ledger_invariants_and_pipeline_result():
    """Verify StageLedger catches duplicate stages and retry overflows, and PipelineResult propagates failures."""
    res_ok = PipelineResult.success({"chunks": 10})
    assert res_ok.ok is True
    assert res_ok.unwrap_or({}) == {"chunks": 10}

    res_fail = PipelineResult.failure("INGEST_FAIL", "Corrupt PDF header", "Re-upload valid PDF")
    assert res_fail.ok is False
    assert res_fail.unwrap_or({"fallback": True}) == {"fallback": True}
    assert res_fail.to_dict()["error_code"] == "INGEST_FAIL"

    ledger = StageLedger(run_id="run_1", pipeline_name="ingestion", max_retries_per_stage=2)
    ledger.record("parsing", duration_ms=12.5, metrics={"pages": 5})
    ledger.record("chunking", duration_ms=8.1, metrics={"chunks": 15})
    ledger.assert_invariants()
    assert ledger.ok is True

    # Duplicate stage violates invariant
    ledger.record("parsing", duration_ms=4.0)
    with pytest.raises(LedgerInvariantError):
        ledger.assert_invariants(allow_duplicate_stages=False)

    # Exceeding retry budget violates invariant
    over_ledger = StageLedger(run_id="run_2", pipeline_name="retrieval", max_retries_per_stage=2)
    over_ledger.record("synthesis", status="fell_back", attempts=3)
    with pytest.raises(LedgerInvariantError):
        over_ledger.assert_invariants()


def test_generic_institution_resolver_zero_hardcoding():
    """Verify dynamic institution and reporting period parsing across synthetic layouts."""
    uni1, yr1 = identify_institution(
        Path("Annual_Report_2024-25.pdf"),
        "NATIONAL INSTITUTE OF APPLIED GENOMICS\nANNUAL REPORT 2024- 2025\n",
    )
    assert "National Institute of Applied Genomics" in uni1
    assert yr1 == "2024-25"

    uni2, yr2 = identify_institution(
        Path("AR_2023-24_Combined.pdf"),
        "Published in 2024\nCENTRAL INSTITUTE OF ENGINEERING (SCHOOL OF COMPUTING), PUNE 411001",
    )
    assert "Central Institute of Engineering" in uni2
    assert yr2 == "2023-24"


def test_dynamic_audit_corpus_discovery_and_isolated_ingestion(tmp_path):
    """
    When an external multi-report audit corpus folder exists on disk, run bounded
    preflight + dynamic discovery + isolated ingestion + probe evaluation in a clean
    subprocess without touching production ChromaDB or hardcoding any institution names.
    """
    import json
    import subprocess

    env_dir = os.getenv("RAISE_AUDIT_CORPUS_DIR", "").strip()
    corpus_dir = Path(env_dir) if env_dir else (Path.home() / "OneDrive" / "Desktop" / "Download")
    if not corpus_dir.is_dir() or not list(corpus_dir.glob("*.pdf")):
        pytest.skip("External multi-report audit corpus directory not present on this host")

    pytest.importorskip("evaluation.run_audit_corpus_harness", reason="monorepo evaluation package not present")
    from evaluation.run_audit_corpus_harness import discover_audit_reports

    reports = discover_audit_reports(corpus_dir)
    assert len(reports) >= 1

    isolated_dir = tmp_path / "isolated_eval_data"
    env = os.environ.copy()
    env["RAISE_DATA_DIR"] = str(isolated_dir)
    env["CHROMA_PERSIST_DIRECTORY"] = str(isolated_dir / ".chromadb_eval")
    env["RAISE_STORAGE_MODE"] = "fast"

    harness_script = REPO_ROOT / "evaluation" / "run_audit_corpus_harness.py"
    report_file = tmp_path / "audit_corpus_report.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(harness_script),
            "--corpus-dir",
            str(corpus_dir),
            "--max-pages",
            "3",
            "--persist-eval-dir",
            str(isolated_dir),
            "--output-report",
            str(report_file),
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
    )
    assert proc.returncode == 0, f"Corpus harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"

    assert report_file.is_file()
    summary = json.loads(report_file.read_text(encoding="utf-8"))
    assert summary["preflight_ok"] is True
    assert summary["documents_discovered"] >= 1
    assert summary["fell_back_or_failed_docs"] == 0
    assert (isolated_dir / "processed" / "markers").is_dir()
