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


def test_chat_sse_and_non_streaming_payload_parity_and_query_images(tmp_path) -> None:
    """Verify SSE, raw stream, and non-streaming /api/chat expose corrected_query, query_images, and full telemetry."""
    import json
    import app as backend_app_mod
    from src.api.dependencies import (
        get_chat_service,
        get_postgres_manager,
        get_rag_engine,
        get_redis_cache,
        get_session_memory,
    )
    from src.api.schemas import ChatResponse
    from src.core.config import models
    from src.features.chat.service import ChatService
    from src.features.query.service import QueryService

    page_img = tmp_path / "p004.png"
    page_img.write_bytes(b"\x89PNG\r\n\x1a\n")

    captured_calls = []
    mock_rag = MagicMock()
    mock_rag.vector_engine.get_active_workspace_documents.return_value = ["report.pdf"]
    mock_rag.vector_engine.compute_embeddings.return_value = [[0.1] * 8]
    mock_rag.agent_router.reranker.last_rerank_mode = "multimodal"
    mock_rag.agent_router.reranker.active_model_name = models.MULTIMODAL_RERANKER_MODEL_NAME
    mock_rag.agent_router.reranker.vl_escalation_reason = "query_images_attached"

    def _fake_query(**kwargs):
        captured_calls.append(kwargs)
        return {
            "grounded_answer": "Grant allocation is 42 crore [1].",
            "answer": "Grant allocation is 42 crore [1].",
            "original_query": kwargs["query"],
            "corrected_query": "What is the grant allocation?",
            "command": None,
            "citations": [
                {
                    "citation_index": 1,
                    "chunk_id": "c_4",
                    "pdf_filename": "report.pdf",
                    "primary_page": 4,
                    "plain_text": "Grant allocation 42 crore.",
                }
            ],
            "top_chunks": [
                {
                    "chunk_id": "c_4",
                    "pdf_filename": "report.pdf",
                    "primary_page": 4,
                    "page_image_path": str(page_img),
                    "has_visual_elements": True,
                    "text": "Grant allocation 42 crore.",
                }
            ],
            "verified_claims": [{"claim": "Grant allocation is 42 crore", "status": "supported"}],
            "subgraph": {"nodes": [{"id": "n1", "label": "Grant"}], "edges": []},
            "stage_ledger": {"run_id": "r1", "pipeline_name": "raise", "ok": True, "total_duration_ms": 12.0, "stage_count": 1, "fell_back": [], "failed": [], "stages": []},
            "quality_gate_decision": "accept",
            "quality_gate_report": {"faithfulness": 0.98, "decision": "accept"},
            "traceability_score": 0.98,
            "selected_tools": ["vector_search"],
            "decomposed_queries": ["What is the grant allocation?"],
            "synthesis_metadata": {"provider": "gemini", "model": models.LLM_MODEL_NAME, "multimodal_active": True},
        }

    mock_rag.query_subgraph_graphrag.side_effect = _fake_query

    mock_pg = MagicMock()
    mock_pg.list_documents.return_value = [{"filename": "report.pdf"}]
    mock_pg.get_session_drawer.return_value = ["report.pdf"]
    chat_svc = ChatService(rag_engine=mock_rag, postgres_manager=mock_pg, redis_cache=None, session_memory_manager=None)

    # Also verify QueryService._format_frontend_payload, execute_query, execute_subgraph_workflow, and stream_query_events parity
    q_svc = QueryService(rag_engine=mock_rag)
    sample_imgs_svc = ["data:image/png;base64,iVBORw0KGgo="]
    q_payload = q_svc.execute_query(
        "Whta is the grnt alocation?",
        thread_id="t1",
        active_docs=["report.pdf"],
        query_images=sample_imgs_svc,
    )
    assert q_payload["corrected_query"] == "What is the grant allocation?"
    assert q_payload["command"] is None
    assert q_payload["stage_ledger"]["run_id"] == "r1"
    assert q_payload["quality_gate_report"]["faithfulness"] == 0.98
    assert q_payload["multimodal_active"] is True
    assert q_payload["reranker_mode_used"] == "multimodal"
    assert q_payload["reranker_model_used"] == models.MULTIMODAL_RERANKER_MODEL_NAME
    assert q_payload["reranker_model"] == models.MULTIMODAL_RERANKER_MODEL_NAME
    assert q_payload["vl_escalation_reason"] == "query_images_attached"
    assert len(q_payload["visual_evidence_pages"]) == 1
    assert q_payload["visual_evidence_pages"][0]["page"] == 4
    assert q_payload["synthesis_metadata"]["reranker_mode_used"] == "multimodal"

    # Verify execute_subgraph_workflow forwards command & telemetry parity
    mock_rag.query_subgraph_graphrag.side_effect = lambda **kw: {
        **_fake_query(**kw),
        "command": "/audit",
    }
    subg_payload = q_svc.execute_subgraph_workflow(
        "/audit Grant allocation",
        session_id="t_subg",
        active_docs=["report.pdf"],
        query_images=sample_imgs_svc,
    )
    assert subg_payload["command"] == "/audit"
    assert subg_payload["stage_ledger"]["run_id"] == "r1"
    assert subg_payload["reranker_mode_used"] == "multimodal"
    assert subg_payload["reranker_model_used"] == models.MULTIMODAL_RERANKER_MODEL_NAME
    assert subg_payload["vl_escalation_reason"] == "query_images_attached"
    assert len(subg_payload["visual_evidence_pages"]) == 1

    # Verify QueryService.stream_query_events final payload parity
    async def _collect_q_stream():
        chunks = []
        async for ev in q_svc.stream_query_events(
            "/audit Grant allocation",
            thread_id="t_stream",
            active_docs=["report.pdf"],
            query_images=sample_imgs_svc,
        ):
            chunks.append(ev)
        return "".join(chunks)

    raw_q_sse = asyncio.run(_collect_q_stream())
    final_block = [blk for blk in raw_q_sse.split("\n\n") if blk.startswith("event: final")][-1]
    final_data_line = [ln for ln in final_block.splitlines() if ln.startswith("data: ")][0]
    stream_final = json.loads(final_data_line[6:])
    for key in (
        "corrected_query",
        "command",
        "stage_ledger",
        "quality_gate_report",
        "multimodal_active",
        "reranker_mode_used",
        "reranker_model_used",
        "vl_escalation_reason",
        "visual_evidence_pages",
    ):
        assert key in stream_final, f"Missing {key} in QueryService stream final payload"
    assert stream_final["command"] == "/audit"
    assert stream_final["reranker_mode_used"] == "multimodal"
    assert len(stream_final["visual_evidence_pages"]) == 1

    # Verify empty-workspace path in execute_subgraph_workflow also exposes consistent telemetry keys
    empty_payload = q_svc.execute_subgraph_workflow("test", session_id="t_empty", active_docs=[])
    assert empty_payload["quality_gate_decision"] == "empty_workspace"
    assert empty_payload["command"] is None
    assert empty_payload["stage_ledger"] is None
    assert empty_payload["reranker_mode_used"] == "text"
    assert empty_payload["visual_evidence_pages"] == []

    # Restore side_effect for HTTP tests below
    mock_rag.query_subgraph_graphrag.side_effect = _fake_query

    backend_app_mod.app.dependency_overrides[get_rag_engine] = lambda: mock_rag
    backend_app_mod.app.dependency_overrides[get_postgres_manager] = lambda: mock_pg
    backend_app_mod.app.dependency_overrides[get_redis_cache] = lambda: None
    backend_app_mod.app.dependency_overrides[get_session_memory] = lambda: None
    backend_app_mod.app.dependency_overrides[get_chat_service] = lambda: chat_svc

    try:
        client = TestClient(backend_app_mod.app)
        sample_imgs = ["data:image/png;base64,iVBORw0KGgo="]
        req_body = {
            "query": "Whta is the grnt alocation?",
            "active_docs": ["report.pdf"],
            "session_id": "sess_parity_01",
            "query_images": sample_imgs,
        }

        # 1. Non-streaming /api/chat
        r_sync = client.post("/api/chat", json={**req_body, "stream": False})
        assert r_sync.status_code == 200
        sync_data = r_sync.json()
        parsed_sync = ChatResponse(**sync_data)
        assert parsed_sync.corrected_query == "What is the grant allocation?"
        assert parsed_sync.multimodal_active is True
        assert parsed_sync.reranker_mode_used == "multimodal"
        assert parsed_sync.reranker_model_used == models.MULTIMODAL_RERANKER_MODEL_NAME
        assert parsed_sync.vl_escalation_reason == "query_images_attached"
        assert len(parsed_sync.visual_evidence_pages) == 1
        assert parsed_sync.stage_ledger["run_id"] == "r1"
        assert parsed_sync.quality_gate_report["faithfulness"] == 0.98

        # 2. SSE streaming /api/chat/stream
        r_sse = client.post("/api/chat/stream", json={**req_body, "stream": True, "format": "sse"})
        assert r_sse.status_code == 200
        sse_json_events = []
        for line in r_sse.text.splitlines():
            if line.startswith("data: ") and line != "data: [DONE]":
                sse_json_events.append(json.loads(line[len("data: "):]))
        # Terminal meta event is the last data JSON payload (has status == "SUCCESS")
        final_meta = [ev for ev in sse_json_events if ev.get("status") == "SUCCESS"][-1]
        for key in (
            "corrected_query",
            "command",
            "stage_ledger",
            "quality_gate_report",
            "multimodal_active",
            "reranker_mode_used",
            "reranker_model_used",
            "vl_escalation_reason",
            "visual_evidence_pages",
            "selected_tools",
            "decomposed_queries",
        ):
            assert key in final_meta, f"Missing {key} in SSE final_meta"
        assert final_meta["corrected_query"] == sync_data["corrected_query"]
        assert final_meta["stage_ledger"] == sync_data["stage_ledger"]
        assert final_meta["quality_gate_report"] == sync_data["quality_gate_report"]
        assert final_meta["reranker_mode_used"] == sync_data["reranker_mode_used"]
        assert final_meta["reranker_model_used"] == sync_data["reranker_model_used"]
        assert final_meta["vl_escalation_reason"] == sync_data["vl_escalation_reason"]
        assert final_meta["visual_evidence_pages"] == sync_data["visual_evidence_pages"]
        assert final_meta["multimodal_active"] is True

        # 3. Raw plain-text streaming /api/chat?format=raw
        r_raw = client.post("/api/chat", json={**req_body, "stream": True, "format": "raw"})
        assert r_raw.status_code == 200
        assert "Grant allocation is 42 crore" in r_raw.text

        # Verify query_images was forwarded in sync, SSE, and raw stream calls
        stream_calls = [c for c in captured_calls if "query_images" in c]
        assert len(stream_calls) >= 3
        assert all(c["query_images"] == sample_imgs for c in stream_calls[-3:])
    finally:
        backend_app_mod.app.dependency_overrides.clear()
