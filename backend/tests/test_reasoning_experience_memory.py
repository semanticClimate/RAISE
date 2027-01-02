"""Tests for Phase 4 generic-archetype ReasoningMemory experience library & seeding."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.core.harness_profile import default_profile_for_mode, seed_profile_from_lessons
from src.features.agent.workflow import AcademicGraphRAGWorkflow
from src.features.memory.reasoning import (
    GENERIC_DOCUMENT_ARCHETYPES,
    ReasoningMemory,
    classify_document_archetype,
)


def test_classify_document_archetype_and_experience_persistence(tmp_path) -> None:
    chunks_fin = [{"text": "Audited Balance Sheet showing expenditure of Rs. 120 crore"}]
    chunks_roster = [{"text": "Sl. No. | Name | Fellows list Total Count: 42"}]
    chunks_ocr = [{"text": "Scanned image_page OCR extracted text"}]

    assert classify_document_archetype(chunks_fin) == "financial_audit"
    assert classify_document_archetype(chunks_roster) == "tabular_roster"
    assert classify_document_archetype(chunks_ocr) == "scanned_ocr_report"

    mem = ReasoningMemory(storage_path=tmp_path / "reasoning_memory.json")
    assert mem.has_experience("financial_audit") is False

    mem.record_trajectory(
        query="What is the capital expenditure?",
        tools_used=["candidate_grounding"],
        resolved_entities={},
        metrics=["Rs. 120 crore"],
        confidence=0.92,
        passed=True,
        domain_archetype="financial_audit",
        cue="capital expenditure balance sheet",
        lesson="Use multimodal reranker for financial audit schedules.",
        evidence="Total capital expenditure stood at Rs. 120 crore [1].",
        adopted_profile_diff={"domain": {"reranker_policy": {"from": "auto", "to": "multimodal"}}},
    )

    reloaded = ReasoningMemory(storage_path=tmp_path / "reasoning_memory.json")
    assert reloaded.has_experience("financial_audit") is True
    lessons = reloaded.get_experience_lessons("financial_audit", query="expenditure balance sheet")
    assert len(lessons) == 1
    assert lessons[0]["domain_archetype"] in GENERIC_DOCUMENT_ARCHETYPES

    seeded = seed_profile_from_lessons(default_profile_for_mode("fast"), lessons)
    assert seeded.domain.reranker_policy == "multimodal"


def test_synthesis_node_injects_archetype_lessons_into_plan(tmp_path) -> None:
    mem = ReasoningMemory(storage_path=tmp_path / "reasoning_memory.json")
    mem.record_trajectory(
        query="Audited revenue total",
        tools_used=["candidate_grounding"],
        resolved_entities={},
        metrics=["Rs. 245 crore"],
        confidence=0.95,
        passed=True,
        domain_archetype="financial_audit",
        cue="revenue audit expenditure",
        lesson="Use multimodal reranker on financial audit tables.",
        evidence="Revenue Rs. 245 crore [1].",
        adopted_profile_diff={"domain": {"reranker_policy": {"from": "auto", "to": "multimodal"}}},
    )

    captured_evidence = {}
    rag_engine = MagicMock()
    rag_engine.reasoning_memory = mem
    rag_engine.session_manager = None

    def _analyze_query(query, active_docs=None, doc_filter=None):
        return SimpleNamespace(retrieved_evidence={})

    def _execute_plan(plan, active_docs=None):
        captured_evidence.update(plan.retrieved_evidence)
        return SimpleNamespace(
            grounded_answer="Audited revenue was Rs. 245 crore [1].",
            traceability_score=0.95,
            verified_claims=[],
            citations=[{"citation_index": 1, "chunk_id": "c1", "text": "Audited revenue was Rs. 245 crore."}],
            follow_up_inquiries=[],
            retrieved_evidence=plan.retrieved_evidence,
            answer_contract={},
            synthesis_metadata={},
        )

    rag_engine.agent_router.analyze_query.side_effect = _analyze_query
    rag_engine.agent_router.execute_plan.side_effect = _execute_plan

    wf = AcademicGraphRAGWorkflow(rag_engine=rag_engine)
    out = wf._fusion_and_response_synthesis_node({
        "query": "What was the audited revenue?",
        "relevant_chunks": [{"chunk_id": "c1", "text": "Audited revenue balance sheet Rs. 245 crore."}],
        "active_docs": ["audit.pdf"],
        "mode": "fast",
    })

    assert "experience_lessons" in captured_evidence
    assert len(captured_evidence["experience_lessons"]) == 1
    assert out["harness_profile"]["domain"]["reranker_policy"] == "multimodal"
