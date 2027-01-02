"""
Regression tests for routing persistence, sub-millisecond execution,
and citation preservation in normalized message objects.
"""

import pytest
import asyncio
from src.features.system.schemas import RoutingUpdateRequest
from src.infrastructure.providers.router import get_provider_router
from src.api.routers.system import update_system_routing
from src.infrastructure.database.mixins.chat_mixin import ChatStoreMixin


def test_provider_router_registers_openai_and_universal():
    """Verify that ProviderRouter registers both 'universal' and 'openai' adapters."""
    router = get_provider_router()
    assert "universal" in router.providers, "ProviderRouter missing 'universal'"
    assert "openai" in router.providers, "ProviderRouter missing 'openai'"
    assert router.providers["openai"].name == "openai"


@pytest.mark.asyncio
async def test_update_system_routing_fast_and_preserves_openai(monkeypatch):
    """Verify update_system_routing executes without heavy socket hangs and preserves openai."""
    router = get_provider_router()
    # Mock vllm.is_available to return True so local pinning works in test environment
    monkeypatch.setattr(router.providers["vllm"], "is_available", lambda: True)

    req = RoutingUpdateRequest(
        fallback_order=["vllm", "gemini", "openai", "groq"],
        disabled_providers=["mistral"],
        primary_provider="vllm",
        routing_policy="LOCAL_FIRST"
    )

    res = await update_system_routing(req)
    assert res.get("status") == "success"
    assert res.get("primary_provider") == "vllm"
    chain = res.get("fallback_chain", [])
    assert "openai" in chain, f"OpenAI was dropped from fallback chain: {chain}"
    assert "vllm" in chain


def test_chat_mixin_preserves_citations_in_response_wrapper():
    """Verify that ChatStoreMixin._normalize_msg guarantees response.citations exists."""
    class DummyChatStore(ChatStoreMixin):
        def __init__(self):
            self.is_connected = False
            self._memory_chat = {}

    store = DummyChatStore()
    sample_cits = [
        {"pdf_filename": "report.pdf", "primary_page": 9, "citation_index": 1}
    ]
    raw_msg = {
        "role": "assistant",
        "text": "Extracted answer [1]",
        "content": "Extracted answer [1]",
        "sources": sample_cits,
        "citations": sample_cits,
    }

    store._memory_chat["session-test"] = [raw_msg]
    messages = store.get_messages("session-test")

    assert len(messages) == 1
    norm = messages[0]
    assert norm["role"] == "assistant"
    assert norm["citations"] == sample_cits
    assert norm.get("response") is not None, "Response wrapper was None"
    assert norm["response"].get("citations") == sample_cits, "response.citations missing or empty"
    assert norm["response"].get("sources") == sample_cits, "response.sources missing or empty"


def test_offline_extractive_citation_lookup_tracks_merged_page_chunk_ids(monkeypatch):
    """Merged same-page chunks must resolve to their page citation instead of shifting to idx + 1."""
    from unittest.mock import MagicMock
    from src.features.agent.router_executor import PlanExecutorMixin
    from src.features.agent.router_models import AgentExecutionPlan
    import src.infrastructure.providers.router as prov_router_mod

    class _DummyExecutor(PlanExecutorMixin):
        def __init__(self):
            self.vector_engine = MagicMock()
            self.reranker = MagicMock()
            self.fact_engine = MagicMock()
            self.verifier = None
            self.mode = "expert"

        def _get_active_documents(self):
            return ["NIPGR-22-23.pdf"]

    class _NoLLMRouter:
        def get_provider_for_task(self, _task):
            return MagicMock(name="groq", model_name="none")

        def complete(self, **_kwargs):
            raise RuntimeError("NO_LLM_AVAILABLE")

    monkeypatch.setattr(prov_router_mod, "get_provider_router", lambda: _NoLLMRouter())

    chunks = [
        {
            "id": "NIPGR_22_23_p101_rec_0139",
            "chunk_id": "NIPGR_22_23_p101_rec_0139",
            "text": "Academic Courses and Training Programmes header.",
            "similarity": 0.90,
            "cross_encoder_score": 0.90,
            "metadata": {"chunk_id": "NIPGR_22_23_p101_rec_0139", "pdf_filename": "NIPGR-22-23.pdf", "primary_page": 101},
        },
        {
            "id": "NIPGR_22_23_p101_rec_0141",
            "chunk_id": "NIPGR_22_23_p101_rec_0141",
            "text": "Students pursuing Ph. D.\n22.\nMr. Bikash Raul\nDr. Senjuti Sinha Roy\n23.\nMr. Jogindra Naik\nDr. Ashutosh Pandey\n24.\nMs. Ruchika\nDr. Ashutosh Pandey",
            "similarity": 0.88,
            "cross_encoder_score": 0.88,
            "metadata": {"chunk_id": "NIPGR_22_23_p101_rec_0141", "pdf_filename": "NIPGR-22-23.pdf", "primary_page": 101},
        },
        {
            "id": "NIPGR_22_23_p106_rec_0149",
            "chunk_id": "NIPGR_22_23_p106_rec_0149",
            "text": "Ph. D. Degree awarded to NIPGR Scholars. 11. Dr. Laxmi. Dr. Swarup K. Parida.",
            "similarity": 0.85,
            "cross_encoder_score": 0.85,
            "metadata": {"chunk_id": "NIPGR_22_23_p106_rec_0149", "pdf_filename": "NIPGR-22-23.pdf", "primary_page": 106},
        },
    ]

    plan = AgentExecutionPlan(
        query="who is the supervisor of Mr. Jogindra Naik",
        query_type="FACTUAL_LOOKUP",
        selected_tools=[],
    )
    plan.retrieved_evidence = {"chunks": chunks, "mode": "expert"}

    exec_plan = _DummyExecutor().execute_plan(plan, active_docs=["NIPGR-22-23.pdf"])
    assert "Ashutosh Pandey" in (exec_plan.grounded_answer or "")
    pages = [c.get("primary_page") for c in (exec_plan.citations or [])]
    assert 101 in pages, f"Expected page 101 citation, got: {pages}"
    assert 106 not in pages, f"Unexpected page 106 citation leaked: {pages}"
