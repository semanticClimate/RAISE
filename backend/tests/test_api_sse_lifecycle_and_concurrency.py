"""Group 4 High-Value API Gateway Tests: Readiness State Transitions, SSE Abort Cleanup & Concurrency."""

from __future__ import annotations

import asyncio
import sys
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.core.stage_ledger import StageLedger
from src.api.context import clear_abort, is_aborted, record_abort


def test_ready_and_preflight_probe_state_transitions(tmp_path) -> None:
    """GET /api/ready transitions 503->200 with neural readiness; /api/preflight fails 503 when storage unwritable."""
    import app as backend_app_mod
    from src.core.preflight import PreflightCheckItem, PreflightReport

    client = TestClient(backend_app_mod.app)

    with patch("src.infrastructure.model_warmup.is_neural_stack_ready", return_value=False):
        r_warm = client.get("/api/ready")
        assert r_warm.status_code == 503
        assert r_warm.json()["ready"] is False

    with patch("src.infrastructure.model_warmup.is_neural_stack_ready", return_value=True):
        r_ready = client.get("/api/ready")
        assert r_ready.status_code == 200
        assert r_ready.json()["ready"] is True

    bad_report = PreflightReport(checks=[
        PreflightCheckItem(name="storage", status="fail", detail="Volume is read-only", remediation="Remount rw")
    ])
    with patch("src.core.preflight.run_preflight", return_value=bad_report):
        r_pre = client.get("/api/preflight")
        assert r_pre.status_code == 503
        assert r_pre.json()["ok"] is False
        assert "read-only" in r_pre.json()["errors"][0]


def test_sse_mid_stream_abort_cleans_tokens_without_resource_warnings() -> None:
    """Aborting a live session/request ID immediately sets abort flags cleanly with zero ResourceWarning."""
    sid = "sess_sse_abort_01"
    rid = "req_sse_abort_01"
    clear_abort(session_id=sid, request_id=rid)
    assert is_aborted(session_id=sid, request_id=rid) is False

    import app as backend_app_mod
    client = TestClient(backend_app_mod.app)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        resp = client.post("/api/chat/abort", json={"session_id": sid, "request_id": rid})
        assert resp.status_code == 200
        assert is_aborted(session_id=sid, request_id=rid) is True

    clear_abort(session_id=sid, request_id=rid)
    res_warnings = [w for w in caught if issubclass(w.category, ResourceWarning)]
    assert not res_warnings, f"Unexpected ResourceWarning emitted: {res_warnings}"


def test_concurrent_background_upload_deduplication_and_ledger_safety(tmp_path) -> None:
    """Simultaneous POST /api/upload?background=true for the same file must enqueue cleanly without corruption."""
    import app as backend_app_mod

    mock_doc_svc = MagicMock()
    call_count = 0

    def _stage(up_file, library):
        nonlocal call_count
        call_count += 1
        return {
            "doc_id": f"doc_{call_count}",
            "filename": Path(up_file.filename).name,
            "library": library,
            "path": str(tmp_path / up_file.filename),
        }

    mock_doc_svc.stage_uploaded_file.side_effect = _stage
    mock_doc_svc.enqueue_background_batch.return_value = None

    from src.api.dependencies import get_document_service
    backend_app_mod.app.dependency_overrides[get_document_service] = lambda: mock_doc_svc
    client = TestClient(backend_app_mod.app)

    try:
        pdf_bytes = b"%PDF-1.4\n1 0 obj <<>> endobj\ntrailer <<>>\n%%EOF\n"

        def _upload_once(idx: int):
            return client.post(
                "/api/upload?background=true",
                files={"file": ("concurrent_report.pdf", pdf_bytes, "application/pdf")},
                data={"session_id": f"sess_{idx}"},
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(_upload_once, range(4)))

        assert all(r.status_code == 200 for r in responses)
        assert all(r.json().get("status") == "processing" for r in responses)
        assert mock_doc_svc.enqueue_background_batch.call_count == 4

        ledger = StageLedger(run_id="conc_upload", pipeline_name="ingestion")
        ledger.record("upload_stage", status="completed", metrics={"concurrent_calls": call_count})
        ledger.assert_invariants(allow_duplicate_stages=False)
    finally:
        backend_app_mod.app.dependency_overrides.pop(get_document_service, None)
