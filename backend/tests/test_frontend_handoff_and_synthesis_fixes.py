"""Tests for frontend handoff backend endpoints, telemetry correlation, SSE subgraphs, and synthesis/OCR fixes."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from src.api.routers.chat_streaming import _normalize_subgraph
from src.core.config import models
from src.core.telemetry_bus import (
    get_current_request_id,
    get_telemetry_bus,
    reset_current_request_id,
    set_current_request_id,
)
from src.features.agent.nodes.synthesis_nodes import SynthesisNodesMixin
from src.features.evaluation.claim_verifier import ClaimLevelVerifier
from src.features.verification.claim_verifier import ClaimVerifier
from src.infrastructure.providers.base import extract_token_usage
from src.infrastructure.providers.router import ProviderRouter
from src.parsers.pymupdf_engine import _format_ocr_markdown_tables
from src.retrieval.reranker import is_table_candidate


def test_server_catalogs_telemetry_stats_req_id_and_error_envelopes(monkeypatch, tmp_path):
    """Verify /catalogs/viz, /api/telemetry/stats, lowercase x-request-id, and unified error envelopes."""
    import server

    fake_cat_dir = tmp_path / "catalogs"
    fake_cat_dir.mkdir(parents=True, exist_ok=True)
    (fake_cat_dir / "viz.html").write_text("<html><body>OKF Viz</body></html>", encoding="utf-8")

    monkeypatch.setattr("src.core.config.CATALOGS_DIR", fake_cat_dir, raising=False)
    client = TestClient(server.app, raise_server_exceptions=False)

    # Rec 1: /catalogs/viz serves HTML
    r_viz = client.get("/catalogs/viz")
    assert r_viz.status_code == 200
    assert "OKF Viz" in r_viz.text

    # Rec 2: /api/telemetry/stats exposes snapshot + active_ws_subscribers
    r_stats = client.get("/api/telemetry/stats")
    assert r_stats.status_code == 200
    stats_data = r_stats.json()
    for field in ("uptime_sec", "http_req_count", "query_count", "total_events_buffered", "active_ws_subscribers"):
        assert field in stats_data

    # Rec 3: Case-insensitive x-request-id extraction + response echo + telemetry bus correlation
    r_id = client.get("/api/telemetry/stats", headers={"x-request-id": "fe-corr-4242"})
    assert r_id.status_code == 200
    assert r_id.headers.get("X-Request-Id") == "fe-corr-4242"
    recent_evs = get_telemetry_bus().get_recent_events(50)
    assert any(
        ev.get("event_type") == "http_response" and ev.get("data", {}).get("request_id") == "fe-corr-4242"
        for ev in recent_evs
    )

    # Rec 6: Unified error envelopes on 404 and 422
    r_404 = client.get("/api/nonexistent_endpoint_check_xyz", headers={"x-request-id": "err-404-id"})
    assert r_404.status_code == 404
    err_body = r_404.json()
    assert err_body.get("success") is False
    assert isinstance(err_body.get("error"), dict)
    assert err_body["error"].get("code") == "NOT_FOUND"
    assert "message" in err_body["error"]
    assert "details" in err_body["error"]
    assert r_404.headers.get("X-Request-Id") == "err-404-id"

    r_400 = client.post("/api/chat", json={"invalid_payload_only": 123})
    assert r_400.status_code == 400
    bad_body = r_400.json()
    assert isinstance(bad_body.get("error"), dict)
    assert bad_body["error"].get("code") == "BAD_REQUEST"

    r_422 = client.post("/api/chat", json={"query": "hello", "hops": "not_an_int"})
    assert r_422.status_code == 422
    val_body = r_422.json()
    assert isinstance(val_body.get("error"), dict)
    assert val_body["error"].get("code") == "VALIDATION_ERROR"


def test_normalize_subgraph_and_token_usage_extraction():
    """Verify SSE subgraph normalization and multi-provider token usage extraction (Rec 4 & Rec 5)."""
    assert _normalize_subgraph(None) == {"nodes": [], "edges": []}
    norm = _normalize_subgraph({"subgraph_nodes": [{"id": "n1"}], "subgraph_edges": [{"source": "n1", "target": "n2"}]})
    assert len(norm["nodes"]) == 1
    assert len(norm["edges"]) == 1

    openai_u = extract_token_usage({"usage": {"prompt_tokens": 120, "completion_tokens": 45, "total_tokens": 165}})
    assert openai_u == {"prompt_tokens": 120, "completion_tokens": 45, "total_tokens": 165}

    gem_u = extract_token_usage({"usageMetadata": {"promptTokenCount": 80, "candidatesTokenCount": 25}})
    assert gem_u == {"prompt_tokens": 80, "completion_tokens": 25, "total_tokens": 105}

    from src.infrastructure.providers.router import InferenceTask
    router = ProviderRouter()
    mock_prov = MagicMock()
    mock_prov.name = models.LLM_PROVIDER
    mock_prov.model_name = models.LLM_MODEL_NAME
    mock_prov.complete.return_value = "Verified summary."
    mock_prov.get_last_usage.return_value = {"prompt_tokens": 300, "completion_tokens": 50, "total_tokens": 350}
    router.providers[mock_prov.name] = mock_prov
    router.disabled_providers.discard(mock_prov.name)
    router.primary_provider = mock_prov.name
    if hasattr(router, "pinned_provider"):
        router.pinned_provider = mock_prov.name
    router.fallback_chain = [mock_prov.name]
    router.task_policy[InferenceTask.RAG_GENERATION] = mock_prov.name

    out = router.complete("Summarize the Nature Index 2025 biological sciences ranking table.", task=InferenceTask.RAG_GENERATION)
    assert out == "Verified summary."
    info = router.get_last_completion_info()
    assert info["prompt_tokens"] == 300
    assert info["completion_tokens"] == 50
    assert info["total_tokens"] == 350


def test_request_id_contextvar_propagation():
    """Verify TelemetryBus request_id ContextVar cleanly binds and restores state."""
    tok = set_current_request_id("req-ctx-777")
    try:
        assert get_current_request_id() == "req-ctx-777"
    finally:
        reset_current_request_id(tok)
    assert get_current_request_id() is None


def test_synthesis_think_isolation_citation_brackets_and_ocr_markdown_tables():
    """Verify <think> stripping in claim verification, [1] bracket ignore, OCR table formatting, and negative cit cleanup."""
    raw_with_think = (
        "<think>Let me analyze this carefully.\n"
        "I should check claim 999 and use citation [1].</think>\n"
        "Overall Global rank is 665 [1]."
    )
    claims = ClaimLevelVerifier.extract_claims(raw_with_think)
    assert all("999" not in c and "analyze this carefully" not in c for c in claims)
    assert any("665" in c for c in claims)

    verifier = ClaimVerifier()
    vc = verifier.verify_claim(
        claim_id="claim_001",
        claim_text="NIPGR Annual Report: Overall rank is high [12].",
        query="What is the overall rank?",
        retrieved_facts=[],
        retrieved_chunks=[{"id": "c1", "text": "The overall rank of the institute is high among biotech centers."}],
    )
    assert vc.status == "VERIFIED"

    raw_ocr_rows = [
        "Position by Research Output Share",
        "Global | India",
        "Overall | 665 | 21",
        "Government | 66 | 4",
        "Biological sciences | 227 | 1",
    ]
    md_rows = _format_ocr_markdown_tables(raw_ocr_rows)
    assert "| Category | Global | India |" in md_rows
    assert "| --- | --- | --- |" in md_rows
    assert "| Government | 66 | 4 |" in md_rows

    joined_md = "\n".join(md_rows)
    assert is_table_candidate({"text": joined_md}) is True
    assert is_table_candidate({"text": "Overall | 665 | 21\nGovernment | 66 | 4\nBiological sciences | 227 | 1"}) is True

    # Negative claim with compound citations [1, 2, 3] should strip cleanly
    fake_mixin = SynthesisNodesMixin()
    state = {
        "grounded_answer": "NIPGR did not win a Nobel Prize in 2022-23. [1, 2, 3, 4]",
        "citations": [{"citation_index": 1, "chunk_id": "c1", "pdf_filename": "doc.pdf"}],
        "active_docs": ["doc.pdf"],
        "telemetry": None,
    }
    cleaned = fake_mixin._citation_validation_node(state)
    assert "[1, 2, 3, 4]" not in cleaned["grounded_answer"]
