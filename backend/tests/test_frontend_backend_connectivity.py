"""
Automated Frontend-Backend Connectivity & Schema Compliance Tests
================================================================
Verifies that all HTTP endpoints called by the React frontend
(services/SystemService, platformAdapter, useBackendConnection, useDocumentLibrary)
exist, return valid JSON, and accept the exact payloads sent by the frontend.
"""

import os
import pytest
from fastapi.testclient import TestClient
from app import app
from src.core.config import models


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def test_health_and_readiness_endpoints(client):
    """Verify health and readiness endpoints called by useBackendConnection and systemService."""
    res_api_health = client.get("/api/health")
    assert res_api_health.status_code == 200
    assert "status" in res_api_health.json()

    res_health = client.get("/health")
    assert res_health.status_code == 200

    res_api_ready = client.get("/api/ready")
    assert res_api_ready.status_code in (200, 503)
    assert "status" in res_api_ready.json()

    res_ready = client.get("/ready")
    assert res_ready.status_code in (200, 503)


def test_hardware_telemetry_endpoints(client):
    """Verify hardware telemetry endpoints called by platformAdapter and useBackendTelemetry."""
    res_hw = client.get("/api/hardware-telemetry")
    assert res_hw.status_code == 200
    data_hw = res_hw.json()
    assert "vram_used_gb" in data_hw or "ram_total_gb" in data_hw or "hardware" in data_hw or "status" in data_hw

    res_sys_hw = client.get("/api/system/hardware")
    assert res_sys_hw.status_code == 200
    data_sys = res_sys_hw.json()
    assert isinstance(data_sys, dict)


def test_system_config_lifecycle(client, tmp_path, monkeypatch):
    """Verify GET and POST /api/system/config called by platformAdapter and ControlCenter."""
    import src.features.system.config_service as cs
    test_env = tmp_path / ".env"
    test_root_env = tmp_path / "root.env"
    test_env.write_text("# Test env\n", encoding="utf-8")
    test_root_env.write_text("# Test root env\n", encoding="utf-8")

    monkeypatch.setattr(cs, "ENV_FILE_PATH", test_env)
    monkeypatch.setattr(cs, "ROOT_ENV_FILE_PATH", test_root_env)
    monkeypatch.setattr("src.infrastructure.credentials.manager.CredentialManager.set_credential", lambda self, p, s: True)
    for k in ("LLM_BACKEND", "LLM_PROVIDER", "RAISE_LLM_PROVIDER", "GROQ_API_KEY", "LLM_MODE", "EMBEDDING_DEVICE", "NEURAL_DEVICE"):
        monkeypatch.setenv(k, os.environ.get(k, "")) if k in os.environ else monkeypatch.delenv(k, raising=False)

    # 1. GET /api/system/config
    get_res = client.get("/api/system/config")
    assert get_res.status_code == 200
    cfg_data = get_res.json()
    assert "llm_backend" in cfg_data or "active_models" in cfg_data

    # 2. POST /api/system/config with frontend ControlCenter payload format
    payload = {
        "llm_backend": "groq",
        "llm_mode": "cloud_groq",
        "llm_model": models.GROQ_MODEL_NAME,
        "embedding_model": models.EMBEDDING_MODEL_NAME,
        "reranker_model": models.RERANKER_MODEL_NAME,
        "nli_verifier_model": models.NLI_MODEL_NAME,
        "embedding_device": "cpu",
        "neural_device": "cpu",
        "groq_api_key": "gsk_test_key_placeholder_for_unit_tests",
        "neo4j_mode": "embedded",
        "redis_mode": "in_memory",
        "postgres_mode": "in_memory",
    }
    post_res = client.post("/api/system/config", json=payload)
    assert post_res.status_code == 200
    assert post_res.json().get("status") == "success"


def test_dynamic_routing_orchestrator_endpoints(client):
    """Verify GET and POST /api/system/routing called by LLMRoutingOrchestrator."""
    # 1. GET dynamic-llms
    dyn_res = client.get("/api/system/dynamic-llms")
    assert dyn_res.status_code == 200
    assert isinstance(dyn_res.json(), list)

    # 2. GET routing status
    route_res = client.get("/api/system/routing")
    assert route_res.status_code == 200
    route_data = route_res.json()
    assert "fallback_chain" in route_data or "fallback_order" in route_data

    # 3. POST routing priority update
    update_payload = {
        "fallback_order": ["vllm", "groq", "gemini", "ollama", "local"],
        "disabled_providers": ["mistral"],
        "primary_provider": "vllm",
        "routing_policy": "priority_fallback",
    }
    post_route = client.post("/api/system/routing", json=update_payload)
    assert post_route.status_code == 200
    assert post_route.json().get("status") == "success"

    # 4. Restore standard cloud routing configuration for test suite isolation
    restore_payload = {
        "fallback_order": ["gemini", "groq", "mistral", "nvidia", "cohere", "vllm", "ollama", "local"],
        "disabled_providers": [],
        "primary_provider": "gemini",
        "routing_policy": "CLOUD_FIRST",
    }
    client.post("/api/system/routing", json=restore_payload)


def test_models_catalog_and_preflight_endpoints(client):
    """Verify /api/system/models/catalog and /api/system/preflight-assets called by ControlCenter."""
    cat_res = client.get("/api/system/models/catalog")
    assert cat_res.status_code == 200
    assert isinstance(cat_res.json(), list)

    pre_res = client.get("/api/system/preflight-assets")
    assert pre_res.status_code == 200
    pre_data = pre_res.json()
    assert isinstance(pre_data, dict)
    assert "assets" in pre_data
    assert isinstance(pre_data["assets"], list)


def test_provider_verification_endpoints(client):
    """Verify /api/system/providers/verify and /api/system/test-llm-key called by platformAdapter."""
    # 1. Providers verify endpoint
    ver_payload = {
        "provider": "custom",
        "api_key": "test_dummy_key_12345",
    }
    ver_res = client.post("/api/system/providers/verify", json=ver_payload)
    assert ver_res.status_code == 200
    assert "online" in ver_res.json()

    # 2. Fallback test-llm-key endpoint
    test_key_payload = {
        "llm_mode": "cloud_groq",
        "groq_api_key": "test_dummy_key_12345",
    }
    key_res = client.post("/api/system/test-llm-key", json=test_key_payload)
    assert key_res.status_code == 200
    assert "llm" in key_res.json()


def test_models_load_endpoint(client, monkeypatch):
    """Verify POST /api/system/models/load builds ModelConfigRequest and invokes prewarm contract."""
    import core_registry

    captured = {}

    def _mock_prewarm(cfg):
        captured["embedder_id"] = cfg.embedder_id
        captured["reranker_id"] = cfg.reranker_id
        captured["verifier_id"] = cfg.verifier_id
        return {"status": "ready", "loaded": [cfg.embedder_id, cfg.reranker_id, cfg.verifier_id]}

    monkeypatch.setattr(core_registry, "load_and_prewarm_models", _mock_prewarm)

    load_payload = {
        "embedding_model": models.EMBEDDING_MODEL_NAME,
        "reranker_model": models.RERANKER_MODEL_NAME,
        "nli_verifier_model": models.NLI_MODEL_NAME,
    }
    load_res = client.post("/api/system/models/load", json=load_payload)
    assert load_res.status_code == 200
    body = load_res.json()
    assert body.get("status") == "success"
    assert captured["embedder_id"] == models.EMBEDDING_MODEL_NAME
    assert captured["reranker_id"] == models.RERANKER_MODEL_NAME
    assert captured["verifier_id"] == models.NLI_MODEL_NAME


def test_auth_handshake_endpoints(client):
    """Verify POST /api/v1/auth/handshake and /session/handshake called by WebSocket connection."""
    res1 = client.post("/api/v1/auth/handshake")
    assert res1.status_code == 200
    assert "token" in res1.json()

    res2 = client.post("/session/handshake")
    assert res2.status_code == 200
    assert "token" in res2.json()


def test_document_library_endpoints(client):
    """Verify /api/documents and /api/documents/manifest called by useDocumentLibrary."""
    res_docs = client.get("/api/documents")
    assert res_docs.status_code == 200
    docs_data = res_docs.json()
    assert isinstance(docs_data, (list, dict))

    res_man = client.get("/api/documents/manifest")
    assert res_man.status_code == 200
    man_data = res_man.json()
    assert isinstance(man_data, (list, dict))


def test_background_upload_visibility_and_status_lifecycle(client, tmp_path, monkeypatch):
    """Verify background=true upload returns immediately and GET /api/documents exposes processing status live."""
    import json
    from unittest.mock import patch
    from src.api import context as ctx
    from src.api.dependencies import get_document_service

    doc_svc = get_document_service()
    orig_pg = getattr(doc_svc, "postgres_manager", None)
    orig_mem_status = dict(getattr(orig_pg, "_memory_doc_status", {})) if orig_pg else {}
    orig_mem_docs = dict(getattr(orig_pg, "_memory_docs", {})) if orig_pg else {}

    docs_dir = tmp_path / "documents"
    chunks_dir = tmp_path / "processed" / "chunks"
    lib_dir = tmp_path / "library"
    cat_dir = tmp_path / "catalogs"
    graph_dir = tmp_path / "processed" / "graph_triples"
    for d in (docs_dir, chunks_dir, lib_dir, cat_dir, graph_dir):
        d.mkdir(parents=True, exist_ok=True)
    manifest_file = tmp_path / "processed" / "ingested_manifest.json"
    manifest_file.write_text('{"ready_documents": [], "deleted_documents": []}', encoding="utf-8")

    monkeypatch.setattr(ctx, "DOCUMENTS_DIR", docs_dir)
    monkeypatch.setattr(ctx, "CHUNKS_DIR", chunks_dir)
    monkeypatch.setattr(ctx, "LIBRARY_DIR", lib_dir)
    monkeypatch.setattr(ctx, "CATALOGS_DIR", cat_dir)
    monkeypatch.setattr(ctx, "GRAPH_DIR", graph_dir)
    monkeypatch.setattr(ctx, "MANIFEST_FILE", manifest_file)
    monkeypatch.setattr(doc_svc, "documents_dir", docs_dir)
    monkeypatch.setattr(ctx, "_PDF_METADATA_CACHE", {})
    monkeypatch.setattr(ctx, "_JSON_COUNT_CACHE", {})
    ctx.invalidate_documents_cache()

    if orig_pg:
        orig_pg._memory_doc_status.clear()
        orig_pg._memory_docs.clear()

    enqueued_batches = []

    def fake_enqueue(staged_items, **kwargs):
        enqueued_batches.append((staged_items, kwargs))
        return None

    try:
        with patch.object(doc_svc, "enqueue_background_batch", side_effect=fake_enqueue):
            res_up = client.post(
                "/api/upload?background=true",
                files={"files": ("bg_live_sample.pdf", b"%PDF-1.4\n%fake pdf payload\n", "application/pdf")},
            )
        assert res_up.status_code == 200
        up_json = res_up.json()
        assert up_json["status"] == "processing"
        assert up_json["accepted"] is True
        assert up_json["background"] is True
        assert up_json["uploaded_count"] == 1
        assert up_json["reports"][0]["filename"] == "bg_live_sample.pdf"
        assert up_json["reports"][0]["status"] == "processing"
        doc_id = up_json["reports"][0]["doc_id"]
        assert len(enqueued_batches) == 1

        # Immediately verify GET /api/documents surfaces the processing row before completion
        res_list = client.get("/api/documents")
        assert res_list.status_code == 200
        docs = res_list.json()["documents"]
        assert len(docs) == 1
        assert docs[0]["filename"] == "bg_live_sample.pdf"
        assert docs[0]["status"] == "processing"
        assert docs[0]["is_ingesting"] is True
        assert docs[0]["percent"] == 15

        # Both doc_id and doc_-prefixed IDs must resolve via /status
        assert client.get(f"/api/documents/{doc_id}/status").status_code == 200
        assert client.get(f"/api/documents/doc_{doc_id}/status").status_code == 200

        # Simulate completion of background ingestion and confirm immediate ready visibility + SSE DONE
        with patch.object(
            doc_svc.academic_pipeline,
            "process_pdf",
            return_value={
                "pages_processed": 4,
                "chunks_count": 12,
                "facts_extracted": 3,
                "triples_extracted": 5,
            },
        ):
            staged_item = enqueued_batches[0][0][0]
            rep = doc_svc.ingest_staged_file(staged_item, engine="fast")
        assert rep["status"] == "ready"
        assert rep["chunks_extracted"] == 12

        res_ready = client.get("/api/documents")
        assert res_ready.status_code == 200
        ready_docs = res_ready.json()["documents"]
        assert ready_docs[0]["status"] == "ready"
        assert ready_docs[0]["is_ingesting"] is False
        assert ready_docs[0]["chunks_count"] == 12

        res_ev = client.get(f"/api/documents/{doc_id}/events")
        assert res_ev.status_code == 200
        assert '"ready"' in res_ev.text and "data: [DONE]" in res_ev.text
    finally:
        ctx.invalidate_documents_cache()
        if orig_pg:
            orig_pg._memory_doc_status.clear()
            orig_pg._memory_doc_status.update(orig_mem_status)
            orig_pg._memory_docs.clear()
            orig_pg._memory_docs.update(orig_mem_docs)


def test_scan_cache_invalidation_and_json_parse_cache(client, tmp_path, monkeypatch):
    """Verify /api/documents/scan invalidates TTL cache and JSON/manifest counts skip redundant json.loads()."""
    import json
    from unittest.mock import patch
    from src.api import context as ctx
    from src.api.dependencies import get_document_service

    doc_svc = get_document_service()
    orig_pg = getattr(doc_svc, "postgres_manager", None)
    orig_mem_status = dict(getattr(orig_pg, "_memory_doc_status", {})) if orig_pg else {}
    orig_mem_docs = dict(getattr(orig_pg, "_memory_docs", {})) if orig_pg else {}
    if orig_pg:
        orig_pg._memory_doc_status.clear()
        orig_pg._memory_docs.clear()

    docs_dir = tmp_path / "documents"
    chunks_dir = tmp_path / "processed" / "chunks"
    lib_dir = tmp_path / "library"
    cat_dir = tmp_path / "catalogs"
    graph_dir = tmp_path / "processed" / "graph_triples"
    for d in (docs_dir, chunks_dir, lib_dir, cat_dir, graph_dir):
        d.mkdir(parents=True, exist_ok=True)
    manifest_file = tmp_path / "processed" / "ingested_manifest.json"
    manifest_file.write_text('{"ready_documents": [], "deleted_documents": []}', encoding="utf-8")

    (docs_dir / "Sample_Report_2025.pdf").write_bytes(b"%PDF-1.4\n")
    (chunks_dir / "Sample_Report_2025_chunks.json").write_text('[{"id": "1"}, {"id": "2"}, {"id": "3"}]', encoding="utf-8")
    (graph_dir / "Sample_Report_2025_triples.json").write_text('[{"s": "A"}, {"s": "B"}]', encoding="utf-8")

    monkeypatch.setattr(ctx, "DOCUMENTS_DIR", docs_dir)
    monkeypatch.setattr(ctx, "CHUNKS_DIR", chunks_dir)
    monkeypatch.setattr(ctx, "LIBRARY_DIR", lib_dir)
    monkeypatch.setattr(ctx, "CATALOGS_DIR", cat_dir)
    monkeypatch.setattr(ctx, "GRAPH_DIR", graph_dir)
    monkeypatch.setattr(ctx, "MANIFEST_FILE", manifest_file)
    monkeypatch.setattr(ctx, "_PDF_METADATA_CACHE", {})
    monkeypatch.setattr(ctx, "_JSON_COUNT_CACHE", {})
    ctx.invalidate_documents_cache()

    try:
        # Warm TTL cache while only 1 doc is registered (or empty), then add a new file on disk
        res_scan1 = client.post("/api/documents/scan")
        assert res_scan1.status_code == 200
        assert res_scan1.json()["total_count"] == 1
        assert res_scan1.json()["documents"][0]["chunks_count"] == 3

        # Add a second PDF + chunks while 20s TTL cache is still fresh; /scan must invalidate cache immediately
        (docs_dir / "Second_Report_2025.pdf").write_bytes(b"%PDF-1.4\n")
        (chunks_dir / "Second_Report_2025_chunks.json").write_text('[{"id": "1"}]', encoding="utf-8")

        # Subsequent uncached calls should NOT call json.loads() again on already-cached Sample_Report_2025 JSONs
        real_loads = json.loads
        parsed_payloads = []

        def tracking_loads(s, *args, **kwargs):
            parsed_payloads.append(len(s))
            return real_loads(s, *args, **kwargs)

        with patch("src.api.context.json.loads", side_effect=tracking_loads):
            res_scan2 = client.post("/api/documents/scan")
        assert res_scan2.status_code == 200
        assert res_scan2.json()["total_count"] == 2
        ctx.invalidate_documents_cache()
        parsed_payloads.clear()
        manifest_len = len(manifest_file.read_text(encoding="utf-8"))
        with patch("src.api.context.json.loads", side_effect=tracking_loads):
            res_after = client.get("/api/documents")
        assert res_after.status_code == 200
        # Only ingested_manifest.json is read; zero chunk/triple JSON re-parses when (mtime, size) unchanged
        assert all(sz == manifest_len for sz in parsed_payloads)
    finally:
        ctx.invalidate_documents_cache()
        if orig_pg:
            orig_pg._memory_doc_status.clear()
            orig_pg._memory_doc_status.update(orig_mem_status)
            orig_pg._memory_docs.clear()
            orig_pg._memory_docs.update(orig_mem_docs)


def test_server_startup_schedules_sync_before_warmup():
    """Verify server.py runs auto_synchronize_pending_documents before warmup_all_neural_models."""
    from pathlib import Path
    server_src = (Path(__file__).resolve().parent.parent / "server.py").read_text(encoding="utf-8")
    sync_pos = server_src.find("auto_synchronize_pending_documents")
    warmup_pos = server_src.find("warmup_all_neural_models")
    assert sync_pos != -1 and warmup_pos != -1
    assert sync_pos < warmup_pos
