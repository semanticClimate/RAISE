"""Unit tests for Phase 3 Contrastive Propose-Probe-Compose execution."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.core.harness_profile import default_profile_for_mode
from src.core.stage_ledger import StageLedger
from src.features.agent.contrastive_harness import (
    assign_blind_ids,
    propose_orthogonal_candidates,
    run_contrastive_propose_probe_compose,
    strip_debug_metadata,
)
from src.features.evaluation.engine import RuntimeFaithfulnessQualityGate


def test_propose_orthogonal_candidates_and_blind_id_determinism() -> None:
    base = default_profile_for_mode("expert")
    cand_a, cand_b = propose_orthogonal_candidates(base)

    assert cand_a.profile_id == "candidate_grounding"
    assert cand_a.domain.reranker_policy == "multimodal"
    assert cand_a.invariant.chunk_window_chars < base.invariant.chunk_window_chars

    assert cand_b.profile_id == "candidate_retrieval"
    assert cand_b.domain.hops == base.domain.hops + 1
    assert cand_b.domain.bm25_weight > base.domain.bm25_weight

    m1 = assign_blind_ids(["base", "candidate_grounding", "candidate_retrieval"], seed=42)
    m2 = assign_blind_ids(["base", "candidate_grounding", "candidate_retrieval"], seed=42)
    assert m1 == m2
    assert set(m1.values()) == {"Base", "A", "B"}
    assert "<think>" not in strip_debug_metadata("<think>internal</think>Final verified fact [1].")


def test_contrastive_propose_probe_compose_selects_higher_grounded_candidate() -> None:
    chunks = [
        {
            "chunk_id": "c1",
            "text": "The institute recorded revenue of Rs. 245 crore in 2024-25.",
            "pdf_filename": "audit.pdf",
            "primary_page": 4,
            "citation_index": 1,
        }
    ]

    rag_engine = MagicMock()

    def _analyze_query(query, active_docs=None, doc_filter=None):
        return SimpleNamespace(retrieved_evidence={})

    def _execute_plan(plan, active_docs=None):
        prof = (plan.retrieved_evidence or {}).get("harness_profile") or {}
        pid = prof.get("profile_id", "base")
        if pid == "candidate_grounding":
            ans = "<think>prune unsupported numbers</think>The institute recorded revenue of Rs. 245 crore in 2024-25 [1]."
            trace = 0.95
            cits = [{"citation_index": 1, "chunk_id": "c1", "text": chunks[0]["text"], "pdf_filename": "audit.pdf", "primary_page": 4}]
        else:
            ans = "Revenue rose sharply to Rs. 999 crore with zero evidence [99]."
            trace = 0.10
            cits = []
        return SimpleNamespace(
            grounded_answer=ans,
            traceability_score=trace,
            verified_claims=[],
            citations=cits,
            follow_up_inquiries=["Next check?"],
            retrieved_evidence={"chunks": plan.retrieved_evidence.get("chunks", chunks)},
            answer_contract={},
            synthesis_metadata={},
        )

    rag_engine.agent_router.analyze_query.side_effect = _analyze_query
    rag_engine.agent_router.execute_plan.side_effect = _execute_plan

    ledger = StageLedger(run_id="req_probe_01", pipeline_name="graphrag_query", max_retries_per_stage=3)
    gate = RuntimeFaithfulnessQualityGate(threshold=0.70, max_retries=1)

    result = run_contrastive_propose_probe_compose(
        rag_engine=rag_engine,
        quality_gate=gate,
        query="What was the revenue in 2024-25?",
        base_candidate={
            "grounded_answer": "Revenue rose sharply to Rs. 999 crore [99].",
            "traceability_score": 0.1,
            "verified_claims": [],
            "citations": [],
            "chunks": chunks,
        },
        relevant_chunks=chunks,
        stage_ledger=ledger,
        mode="expert",
        seed=42,
    )

    assert "Rs. 245 crore" in result["grounded_answer"]
    assert "<think>" not in result["grounded_answer"]
    assert result["beat_base"] is True
    assert result["synthesis_metadata"]["selected_profile"] == "candidate_grounding"
    assert any(e.stage == "probe_candidate_grounding" and e.cached is True for e in ledger.entries)
    assert any(e.stage == "probe_candidate_retrieval" and e.cached is False for e in ledger.entries)
    assert any(e.stage == "contrastive_compose" for e in ledger.entries)


def test_harness_levers_control_chunk_window_linearization_and_fresh_retrieval() -> None:
    from unittest.mock import patch
    from src.features.agent.router_analyzer import QueryAnalyzerMixin
    from src.features.agent.router_executor import PlanExecutorMixin
    from src.features.agent.router_models import AgentExecutionPlan

    class _DummyAgent(PlanExecutorMixin, QueryAnalyzerMixin):
        def __init__(self):
            self.vector_engine = MagicMock()
            self.vector_engine.search.return_value = [
                {
                    "id": "v1",
                    "chunk_id": "v1",
                    "text": "| Metric | Value |\n| Revenue | 245 crore |",
                    "plain_text": "| Metric | Value |\n| Revenue | 245 crore |",
                    "metadata": {"chunk_id": "v1", "pdf_filename": "Doc.pdf", "primary_page": 5},
                }
            ]
            self.reranker = MagicMock()
            self.reranker.rerank.side_effect = lambda query, candidates, text_key="text", top_n=8, **kw: candidates[:top_n]
            self.verifier = MagicMock()
            contract = MagicMock(grounding_score=1.0, claims=[])
            contract.to_dict.return_value = {"grounding_score": 1.0, "claims": []}
            self.verifier.create_answer_contract.return_value = contract

    agent = _DummyAgent()
    captured_prompts = []

    class _FakeRouter:
        def get_provider_for_task(self, task):
            return SimpleNamespace(name="vllm", model_name="local-test", is_reasoning_model=False)

        def complete(self, prompt, task=None, system_prompt="", max_tokens=1024, temperature=0.0):
            captured_prompts.append(prompt)
            return "Revenue was 245 crore [1]."

        def get_last_completion_info(self):
            return {"provider": "vllm", "model": "local-test"}

    plan = AgentExecutionPlan(
        query="What is revenue?",
        query_type="SIMPLE_FACT",
        selected_tools=[],
        retrieved_evidence={
            "chunks": [],
            "top_k": 24,
            "fusion_weights": {"vector": 0.35, "bm25": 0.45, "neo4j": 0.20},
            "chunk_window_chars": 260,
            "table_column_linearization": False,
        },
    )
    with patch("src.infrastructure.providers.router.get_provider_router", return_value=_FakeRouter()), \
         patch("src.features.agent.router_executor.generate_follow_up_inquiries", return_value=[]):
        out = agent.execute_plan(plan, active_docs=["Doc.pdf"])

    agent.vector_engine.search.assert_called_once()
    assert agent.vector_engine.search.call_args.kwargs["top_k"] == 24
    assert captured_prompts
    assert "| Metric | Value |" in captured_prompts[-1]
    assert "245 crore" in out.grounded_answer
