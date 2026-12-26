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


def test_abstention_forbid_numbers_and_metric_unit_specificity() -> None:
    from src.features.evaluation.engine import (
        ClaimLevelVerifier,
        RuntimeFaithfulnessQualityGate,
        StructuredEvidence,
        check_metric_specificity_and_units,
        normalize_ascii_identifiers,
        sanitize_abstention_answer,
    )

    assert normalize_ascii_identifiers("Code ORG\u2013LAB and FY 2022\u201323 \u2014 summary") == "Code ORG-LAB and FY 2022-23 \u2014 summary"

    # 1. Leading abstention + expert breakdown with trailing figures collapses cleanly without unrelated numbers
    dirty_abst = (
        "The provided documents do not contain information regarding how many individual farmers planted Variety X by the end of 2025.\n\n"
        "### Detailed Breakdown\n"
        "\u2022 Breeder-seed indents: 50 quintals reported in 2023 [1, 2]."
    )
    cleaned_abst = sanitize_abstention_answer(
        dirty_abst,
        query="How many individual farmers planted Variety X by the end of 2025?",
        chunks=[{"text": "Breeder-seed indents of 50 quintals were recorded in 2023."}],
    )
    assert cleaned_abst.startswith("The provided documents do not contain information")
    assert "50" not in cleaned_abst
    assert "2023" not in cleaned_abst
    assert "[1" not in cleaned_abst

    # 2. Self-contradictory +0.00% abstention collapses cleanly
    self_contra = (
        "Expression of GeneY produced an exact percentage increase in grain yield of +0.00% under drought conditions, "
        "as the provided documents do not report a specific numeric percentage increase for yield, though the calculated growth rate is +0.00% [1]."
    )
    cleaned_contra = sanitize_abstention_answer(
        self_contra,
        query="What exact percentage increase in grain yield did GeneY produce?",
        chunks=[{"text": "Drought stress can reduce grain yield by up to 90%. GeneY aids dehydration tolerance."}],
    )
    assert "0.00%" not in cleaned_contra
    assert cleaned_contra.startswith("The provided documents do not contain information")

    # 3. Partial multi-part affirmative answer keeps positive claims and [1] citations intact
    partial_ans = (
        "The application number is 202531031984 [1] and microwave yield is 72% [1]. "
        "The provided documents do not include IC50 values for this compound."
    )
    cleaned_partial = sanitize_abstention_answer(
        partial_ans,
        query="What are the application number, reaction yield, and IC50 values?",
        chunks=[{"text": "Patent 202531031984 achieved 72% yield."}],
    )
    assert "202531031984 [1]" in cleaned_partial
    assert "72% [1]" in cleaned_partial

    # 4. Unit mismatch: monetary expenditure derived from small non-currency counts
    non_fin_chunks = [
        {"chunk_id": "c1", "text": "Committee meetings reviewed progress across 14 programmes, 1 hub, and 3 panels."}
    ]
    bad_money = (
        "The total combined consolidated expenditure in rupees across all 13 centres for FY 2024-25 is **18 rupees**. [1]\n"
        "Calculation: 14 + 1 + 3 = 18."
    )
    unit_chk = check_metric_specificity_and_units(
        query="What was the total combined consolidated expenditure in rupees for FY 2024-25?",
        answer=bad_money,
        chunks=non_fin_chunks,
        math_facts=["Mathematically Verified (SUM): 14 + 1 + 3 = 18"],
    )
    assert unit_chk["is_grounded"] is False
    assert unit_chk["should_abstain"] is True

    gate = RuntimeFaithfulnessQualityGate(threshold=0.70, max_retries=1)
    gate_res = gate.evaluate_runtime_state(
        query="What was the total combined consolidated expenditure in rupees for FY 2024-25?",
        answer=bad_money,
        retrieved_chunks=non_fin_chunks,
        citations_list=[{"citation_index": 1, "chunk_id": "c1", "primary_page": 22, "pdf_filename": "R.pdf"}],
        active_docs=["R.pdf"],
        math_facts=["Mathematically Verified (SUM): 14 + 1 + 3 = 18"],
    )
    assert gate_res["decision"] == "retry"
    assert gate_res["should_abstain"] is True

    # 5. Opposite polarity: loss percentage reported as gain
    loss_chk = check_metric_specificity_and_units(
        query="What exact percentage increase in yield was observed?",
        answer="The observed percentage increase in yield was 90% [1].",
        chunks=[{"chunk_id": "c2", "text": "Severe stress can reduce crop yield by up to 90%."}],
    )
    assert loss_chk["is_grounded"] is False
    assert loss_chk["should_abstain"] is True

    # 6. Genuine currency budget and factual claims remain accepted (zero false refusals)
    real_chunks = [
        {"chunk_id": "c3", "text": "Audited revenue expenditure was Rs. 245 crore in 2024-25.", "pdf_filename": "Fin.pdf", "primary_page": 8}
    ]
    real_ans = "Audited revenue expenditure was Rs. 245 crore in 2024-25 [1]."
    real_chk = check_metric_specificity_and_units(
        query="What was the revenue expenditure in rupees in 2024-25?",
        answer=real_ans,
        chunks=real_chunks,
    )
    assert real_chk["is_grounded"] is True
    _, f_score, mm, ce = ClaimLevelVerifier.verify_claims(
        answer=real_ans,
        evidence=StructuredEvidence(vector_chunks=real_chunks, active_docs=["Fin.pdf"]),
        citations_list=[{"citation_index": 1, "chunk_id": "c3", "primary_page": 8, "pdf_filename": "Fin.pdf", "plain_text": real_chunks[0]["text"]}],
        enable_nli=False,
        query="What was the revenue expenditure in rupees in 2024-25?",
    )
    assert f_score == 1.0 and mm == 0 and ce == 0


def test_blind_scoring_prefers_clean_abstention_over_metric_unit_violation() -> None:
    from src.features.agent.contrastive_harness import _score_blind_candidate

    gate = RuntimeFaithfulnessQualityGate(threshold=0.70)
    prof = default_profile_for_mode("expert")
    chunks = [
        {
            "chunk_id": "c1",
            "id": "c1",
            "text": "The finance review covered 14 divisions, 1 secretariat, and 3 subcommittees.",
            "metadata": {"chunk_id": "c1", "pdf_filename": "Annual.pdf", "primary_page": 22},
        }
    ]
    cits = [
        {"citation_index": 1, "chunk_id": "c1", "primary_page": 22, "pdf_filename": "Annual.pdf", "plain_text": chunks[0]["text"]}
    ]
    bad_cand = {
        "profile": prof,
        "grounded_answer": "The combined consolidated expenditure in rupees is 18 rupees [1].",
        "traceability_score": 0.9,
        "citations": cits,
        "chunks": chunks,
        "synthesis_metadata": {},
    }
    clean_abst_cand = {
        "profile": prof,
        "grounded_answer": "The provided documents do not contain information regarding the combined consolidated expenditure in rupees.",
        "traceability_score": 0.9,
        "citations": [],
        "chunks": chunks,
        "synthesis_metadata": {},
    }

    q = "What was the combined consolidated expenditure in rupees across all 13 divisions?"
    s_bad = _score_blind_candidate(query=q, candidate=bad_cand, quality_gate=gate, subgraph={}, active_docs=["Annual.pdf"])
    s_abst = _score_blind_candidate(query=q, candidate=clean_abst_cand, quality_gate=gate, subgraph={}, active_docs=["Annual.pdf"])

    assert s_bad["metric_grounded"] is False
    assert s_bad["should_abstain"] is True
    assert s_abst["composite_score"] > s_bad["composite_score"]


def test_vision_synthesis_does_not_overwrite_grounded_text_with_abstention(tmp_path) -> None:
    from unittest.mock import patch
    from src.features.agent.workflow import AcademicGraphRAGWorkflow

    img_p = tmp_path / "p006.png"
    img_p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)

    class _FakeVisProv:
        name = "mock_vlm"
        model_name = "mock-vl"
        supports_vision = True

        def complete_multimodal(self, **kw):
            return "The provided documents do not contain information regarding the requested bioeconomy metric."

    class _FakeRouter:
        def get_provider_for_task(self, task):
            return _FakeVisProv()

    wf = AcademicGraphRAGWorkflow(rag_engine=SimpleNamespace(llm_router=_FakeRouter()))
    base_ans = "Bioeconomy grew from $10 billion in 2014 to $165.7 billion in 2024 [1]."
    cits = [{"citation_index": 1, "chunk_id": "c1", "pdf_filename": "Doc.pdf", "primary_page": 4, "plain_text": base_ans}]
    ans, out_cits, meta = wf._run_multimodal_vision_synthesis(
        query="How did bioeconomy change between 2014 and 2024?",
        base_answer=base_ans,
        citations=cits,
        image_paths=[str(img_p)],
        synth_meta={},
        mode="expert",
    )
    assert ans == base_ans
    assert out_cits == cits
    assert meta["vision_synthesis_used"] is False
    assert meta["vision_fallback_reason"] == "vision_abstained_over_grounded_text"


def test_abstention_not_specified_and_no_mention_collapses_cleanly_and_vlm_keeps_citations(tmp_path) -> None:
    from src.features.agent.workflow import AcademicGraphRAGWorkflow
    from src.features.evaluation.engine import sanitize_abstention_answer

    # Q36 pattern: "Based on the provided documents, the exact number ... (reported in December 2024) is not specified."
    q36_raw = (
        "Based on the provided documents, the exact number of human participants enrolled in "
        "India's first in-human gene therapy trial for Disease A (reported in December 2024) is not specified."
    )
    q36_clean = sanitize_abstention_answer(
        q36_raw,
        query="How many human patients were enrolled in the first in-human gene therapy trial for Disease A?",
    )
    assert "2024" not in q36_clean
    assert q36_clean.startswith("The provided documents do not contain information")

    # Q38 pattern: "Based on the provided documents, there is no mention of ... The documents only note ... 90K"
    q38_raw = (
        "Based on the provided documents, there is no mention of the specific amount of license revenue in rupees. "
        "The documents only note that Technology Transfer for the Array 90K assay was completed."
    )
    q38_clean = sanitize_abstention_answer(
        q38_raw,
        query="What exact license revenue in rupees was received from the Array assay?",
    )
    assert "90" not in q38_clean
    assert "no mention" in q38_clean.lower()

    # Q39 pattern: "Based on the provided documentation, there is no information..." followed by preclinical numbers
    q39_raw = (
        "Based on the provided documentation, there is no information regarding a specific percentage of efficacy in a human clinical trial.\n\n"
        "The documentation describes it as a preclinical candidate generating 230 nmol antibody titers across 6 groups in mice."
    )
    q39_clean = sanitize_abstention_answer(
        q39_raw,
        query="What percentage vaccine efficacy did Candidate V demonstrate in a human clinical trial?",
    )
    assert "230" not in q39_clean
    assert "6" not in q39_clean
    assert "no information" in q39_clean.lower()

    # Q51 pattern: affirmative VLM output without inline [n] gets [1] attached from valid citations
    img_p = tmp_path / "p066.png"
    img_p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)

    class _FakeVisProvNoBracket:
        name = "mock_vlm"
        model_name = "mock-vl"
        supports_vision = True

        def complete_multimodal(self, **kw):
            return "Based on page 66 chart:\n- Application Number: 202531031984\n- Yield: 72%"

    class _FakeRouter:
        def get_provider_for_task(self, task):
            return _FakeVisProvNoBracket()

    wf = AcademicGraphRAGWorkflow(rag_engine=SimpleNamespace(llm_router=_FakeRouter()))
    cits = [{"citation_index": 1, "chunk_id": "c66", "pdf_filename": "Doc.pdf", "primary_page": 66, "plain_text": "Patent 202531031984"}]
    ans, out_cits, meta = wf._run_multimodal_vision_synthesis(
        query="What is the application number and yield?",
        base_answer="Application number 202531031984 [1].",
        citations=cits,
        image_paths=[str(img_p)],
        synth_meta={},
        mode="expert",
    )
    assert meta["vision_synthesis_used"] is True
    assert "[1]" in ans
    assert len(out_cits) == 1
