"""Unit tests for multimodal pasted-image query attachments & auto-vision policy trigger."""

from __future__ import annotations

import base64
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.api.schemas import ChatMessageRequest, QueryRequest
from src.features.agent.vision_attachments import (
    extract_image_refs_from_text,
    materialize_query_images,
    should_auto_engage_vision,
)
from src.features.agent.workflow import AcademicGraphRAGWorkflow

# Valid 1x1 PNG bytes
_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2ZkAAAAASUVORK5CYII="
)


def test_materialize_and_extract_query_images(tmp_path) -> None:
    b64 = base64.b64encode(_TINY_PNG).decode("ascii")
    data_uri = f"data:image/png;base64,{b64}"

    staged = materialize_query_images([data_uri], staging_dir=tmp_path)
    assert len(staged) == 1
    assert Path(staged[0]).is_file()
    assert Path(staged[0]).read_bytes() == _TINY_PNG

    img_file = tmp_path / "chart_snap.png"
    img_file.write_bytes(_TINY_PNG)
    q_txt, refs = extract_image_refs_from_text(f"{img_file} Explain the revenue bar chart")
    assert len(refs) == 1
    assert Path(refs[0]) == img_file.resolve()
    assert "Explain the revenue" in q_txt

    req = ChatMessageRequest(query="Explain", query_images=[data_uri])
    qreq = QueryRequest(query="Explain", query_images=[data_uri])
    assert req.query_images == [data_uri]
    assert qreq.query_images == [data_uri]


def test_auto_vision_triggers_multimodal_reranker_policy(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("RAISE_RERANKER_POLICY", "auto")
    img_file = tmp_path / "pasted_table.png"
    img_file.write_bytes(_TINY_PNG)

    assert should_auto_engage_vision("Read this table", [str(img_file)], []) is True
    assert should_auto_engage_vision("Show figure 3", [], []) is True
    assert should_auto_engage_vision("Simple text lookup", [], [{"text": "plain"}]) is False

    captured_evidence = {}
    rag_engine = MagicMock()
    rag_engine.reasoning_memory = None
    rag_engine.session_manager = None

    def _analyze_query(query, active_docs=None, doc_filter=None):
        return SimpleNamespace(retrieved_evidence={})

    def _execute_plan(plan, active_docs=None):
        captured_evidence.update(plan.retrieved_evidence)
        return SimpleNamespace(
            grounded_answer="The table shows revenue of Rs. 245 crore [1].",
            traceability_score=0.95,
            verified_claims=[],
            citations=[{"citation_index": 1, "chunk_id": "c1", "text": "Revenue Rs. 245 crore."}],
            follow_up_inquiries=[],
            retrieved_evidence=plan.retrieved_evidence,
            answer_contract={},
            synthesis_metadata={},
        )

    rag_engine.agent_router.analyze_query.side_effect = _analyze_query
    rag_engine.agent_router.execute_plan.side_effect = _execute_plan

    wf = AcademicGraphRAGWorkflow(rag_engine=rag_engine)
    out = wf._fusion_and_response_synthesis_node({
        "query": "Extract the figure from the attached image",
        "relevant_chunks": [{"chunk_id": "c1", "text": "Revenue Rs. 245 crore."}],
        "active_docs": ["audit.pdf"],
        "mode": "fast",
        "query_images": [str(img_file)],
    })

    assert captured_evidence["multimodal_active"] is True
    assert len(captured_evidence["query_images"]) == 1
    assert out["harness_profile"]["domain"]["reranker_policy"] == "multimodal"


def test_sse_chat_forwards_query_images_and_emits_telemetry(tmp_path) -> None:
    import json
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    import app as backend_app_mod
    from src.api.dependencies import (
        get_chat_service,
        get_postgres_manager,
        get_rag_engine,
        get_redis_cache,
        get_session_memory,
    )
    from src.core.config import models
    from src.features.chat.service import ChatService

    b64 = base64.b64encode(_TINY_PNG).decode("ascii")
    data_uri = f"data:image/png;base64,{b64}"
    page_img = tmp_path / "p003.png"
    page_img.write_bytes(_TINY_PNG)

    mock_rag = MagicMock()
    mock_rag.vector_engine.get_active_workspace_documents.return_value = ["audit.pdf"]
    mock_rag.vector_engine.compute_embeddings.return_value = [[0.1] * 8]
    mock_rag.agent_router.reranker.last_rerank_mode = "multimodal"
    mock_rag.agent_router.reranker.active_model_name = models.MULTIMODAL_RERANKER_MODEL_NAME
    mock_rag.agent_router.reranker.vl_escalation_reason = "query_images_attached"
    mock_rag.query_subgraph_graphrag.return_value = {
        "grounded_answer": "Chart shows 245 crore [1].",
        "corrected_query": "Extract revenue from the pasted chart",
        "citations": [{"citation_index": 1, "chunk_id": "c1", "pdf_filename": "audit.pdf", "primary_page": 3}],
        "top_chunks": [{"chunk_id": "c1", "pdf_filename": "audit.pdf", "primary_page": 3, "page_image_path": str(page_img), "has_visual_elements": True, "text": "245 crore."}],
        "stage_ledger": {"run_id": "sse_vis", "pipeline_name": "raise", "ok": True, "total_duration_ms": 5.0, "stage_count": 1, "fell_back": [], "failed": [], "stages": []},
        "quality_gate_decision": "accept",
        "quality_gate_report": {"faithfulness": 1.0, "decision": "accept"},
        "synthesis_metadata": {"multimodal_active": True},
    }

    mock_pg = MagicMock()
    mock_pg.list_documents.return_value = [{"filename": "audit.pdf"}]
    mock_pg.get_session_drawer.return_value = ["audit.pdf"]
    chat_svc = ChatService(rag_engine=mock_rag, postgres_manager=mock_pg, redis_cache=None, session_memory_manager=None)

    backend_app_mod.app.dependency_overrides[get_rag_engine] = lambda: mock_rag
    backend_app_mod.app.dependency_overrides[get_postgres_manager] = lambda: mock_pg
    backend_app_mod.app.dependency_overrides[get_redis_cache] = lambda: None
    backend_app_mod.app.dependency_overrides[get_session_memory] = lambda: None
    backend_app_mod.app.dependency_overrides[get_chat_service] = lambda: chat_svc

    try:
        client = TestClient(backend_app_mod.app)
        resp = client.post(
            "/api/chat/stream",
            json={
                "query": "Extrct revenue from the pasted chrt",
                "active_docs": ["audit.pdf"],
                "session_id": "sess_vis_sse",
                "stream": True,
                "query_images": [data_uri],
            },
        )
        assert resp.status_code == 200
        _, call_kwargs = mock_rag.query_subgraph_graphrag.call_args
        assert call_kwargs["query_images"] == [data_uri]

        final_events = [
            json.loads(ln[6:])
            for ln in resp.text.splitlines()
            if ln.startswith("data: ") and ln != "data: [DONE]"
        ]
        meta = [ev for ev in final_events if ev.get("status") == "SUCCESS"][-1]
        assert meta["multimodal_active"] is True
        assert meta["reranker_mode_used"] == "multimodal"
        assert meta["vl_escalation_reason"] == "query_images_attached"
        assert meta["corrected_query"] == "Extract revenue from the pasted chart"
        assert meta["stage_ledger"]["run_id"] == "sse_vis"
        assert len(meta["visual_evidence_pages"]) == 1
    finally:
        backend_app_mod.app.dependency_overrides.clear()
