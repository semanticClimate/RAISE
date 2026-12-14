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
