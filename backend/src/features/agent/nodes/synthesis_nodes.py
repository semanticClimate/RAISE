"""
Response Synthesis, Quality Gate & Citation Validation Nodes
=============================================================
Orchestrates claim synthesis, Runtime Faithfulness Quality Gate evaluations,
anti-hallucination refusals, and citation provenance verification.
"""

from __future__ import annotations

import re
from typing import Any, Dict

from ..state import GraphRAGState
from src.features.evaluation.engine import RuntimeFaithfulnessQualityGate, CitationValidator


class SynthesisNodesMixin:
    """Provides Fusion & Response Synthesis, Runtime Quality Gate, and Citation Validation Nodes."""

    # =========================================================================
    # NODE 9: Fusion & Response Synthesis Node
    # =========================================================================
    def _fusion_and_response_synthesis_node(self, state: GraphRAGState) -> Dict[str, Any]:
        telemetry = state.get("telemetry")
        if telemetry:
            telemetry.start_stage("SYNTHESIS")

        # Always synthesize against the user's resolved standalone/original question, NOT the keyword-stuffed search string
        query = state.get("standalone_query") or state.get("original_query") or state.get("query", "")
        active_docs = state.get("active_docs")
        doc_filter = state.get("document_filter")
        subgraph = state.get("subgraph", {})
        relevant_chunks = list(state.get("relevant_chunks", []))

        plan = self.rag_engine.agent_router.analyze_query(query, active_docs=active_docs, doc_filter=doc_filter)
        if doc_filter:
            plan.retrieved_evidence["target_doc_filter"] = doc_filter
        plan.retrieved_evidence["subgraph"] = subgraph
        plan.retrieved_evidence["chunks"] = relevant_chunks
        plan.retrieved_evidence["mode"] = state.get("mode", "fast")
        if state.get("accumulated_context"):
            plan.retrieved_evidence["hop_observations"] = state.get("accumulated_context")
        executed_plan = self.rag_engine.agent_router.execute_plan(plan, active_docs=active_docs)

        plan_chunks = executed_plan.retrieved_evidence.get("chunks", [])

        if telemetry:
            telemetry.complete_stage("SYNTHESIS", f"Generated answer ({len(executed_plan.grounded_answer)} chars)")

        math_facts = []
        for clm in executed_plan.verified_claims:
            c_text = str(clm.get("claim", "")) if isinstance(clm, dict) else str(clm)
            if "Mathematically Verified" in c_text:
                math_facts.append(c_text)

        return {
            "grounded_answer": executed_plan.grounded_answer,
            "traceability_score": executed_plan.traceability_score,
            "verified_claims": executed_plan.verified_claims,
            "citations": executed_plan.citations,
            "follow_up_inquiries": getattr(executed_plan, "follow_up_inquiries", []),
            "relevant_chunks": plan_chunks or state.get("relevant_chunks", []),
            "top_chunks": plan_chunks or state.get("relevant_chunks", []),
            "math_facts": math_facts,
            "answer_contract": executed_plan.answer_contract,
            "synthesis_metadata": getattr(executed_plan, "synthesis_metadata", None),
        }

    # =========================================================================
    # NODE 10: Runtime Faithfulness Quality Gate Node
    # =========================================================================
    def _runtime_faithfulness_gate_node(self, state: GraphRAGState) -> Dict[str, Any]:
        telemetry = state.get("telemetry")
        if telemetry:
            telemetry.start_stage("QUALITY_GATE")

        query = state.get("standalone_query") or state.get("original_query") or state.get("query", "")
        answer = state.get("grounded_answer", "")
        chunks = state.get("relevant_chunks", []) or state.get("citations", [])
        subgraph = state.get("subgraph", {})
        citations = state.get("citations", [])
        active_docs = state.get("active_docs")
        math_facts = state.get("math_facts", [])
        retry_count = state.get("retry_count", 0)
        mode = state.get("mode", "fast")
        max_retries = 1 if mode == "fast" else 2

        gate_res = self.quality_gate.evaluate_runtime_state(
            query=query,
            answer=answer,
            retrieved_chunks=chunks,
            graph_evidence=subgraph,
            citations_list=citations,
            active_docs=active_docs,
            math_facts=math_facts,
            retry_count=retry_count,
            max_retries=max_retries,
        )

        if telemetry:
            telemetry.complete_stage("QUALITY_GATE", f"Decision: {gate_res['decision']}")

        return {
            "quality_gate_decision": gate_res["decision"],
            "quality_gate_report": gate_res.get("report", {}),
            "retry_count": gate_res.get("retry_count", retry_count),
            "reformulated_query": gate_res.get("reformulated_query"),
            "rejection_reason": gate_res.get("rejection_reason"),
        }

    def _evaluate_gate_decision(self, state: GraphRAGState) -> str:
        decision = state.get("quality_gate_decision", "accept")
        if decision == "accept":
            return "accept"
        elif decision == "retry":
            return "retry"
        return "unable_to_verify"

    # =========================================================================
    # NODE 13: Citation Validation Node
    # =========================================================================
    def _citation_validation_node(self, state: GraphRAGState) -> Dict[str, Any]:
        telemetry = state.get("telemetry")
        if telemetry:
            telemetry.complete_stage("COMPLETED", "Pipeline workflow completed successfully")

        answer = state.get("grounded_answer", "")
        citations = state.get("citations", [])
        active_docs = state.get("active_docs")

        clean_answer = answer
        negative_cit_pat = re.compile(
            r"(\b(?:do(?:es)?\s+not\s+(?:contain|mention|state|provide|include|win|have|specify|give|detail|list|report)|"
            r"did\s+not\s+(?:win|receive|award|mention|contain)|"
            r"no\s+(?:mention|information|data|details|record|reference|evidence|indication|nobel|prizes?)|"
            r"not\s+(?:found|mentioned|provided|available|present|contained|won|specified|detailed))\b[^.\n]*?[.!?]?)\s*\[\d+(?:\s*,\s*\d+)*\]",
            re.IGNORECASE
        )
        if negative_cit_pat.search(clean_answer):
            clean_answer = negative_cit_pat.sub(r"\1", clean_answer)

        clean_answer = re.sub(
            r'(?:(?:Excerpts?|Passages?|Sources?|References?)\s*(?:\[\d+\][,\s&and–-]*)+[^.\n]*(?:omitted|excluded|not\s+(?:used|relevant)|do\s+not\s+pertain|pertain\s+to|refer\s+to|irrelevant)[^.\n]*[.\n]?)',
            '',
            clean_answer,
            flags=re.IGNORECASE,
        ).strip()

        from src.features.agent.citation_sanitizer import deduplicate_citation_brackets
        clean_answer = deduplicate_citation_brackets(clean_answer)

        _, issues, _ = CitationValidator.validate_citations(clean_answer, citations, active_docs)
        cited_indices = [int(n) for m in re.findall(r"\[([0-9\s,\-–]+)\]", clean_answer) for n in re.findall(r"\d+", m)]
        seen_cids = set()
        ordered_citations = []
        if cited_indices:
            for c_idx in cited_indices:
                matching = [c for c in citations if isinstance(c, dict) and c.get("citation_index") == c_idx]
                if matching:
                    cid = matching[0].get("chunk_id") or f"cit_{c_idx}"
                    if cid not in seen_cids:
                        seen_cids.add(cid)
                        ordered_citations.append(matching[0])

        # Append remaining valid evidence citations from citations list so the Sources drawer
        # preserves all supporting evidence chunks
        for c in citations:
            if isinstance(c, dict):
                cid = c.get("chunk_id") or f"chk_{len(ordered_citations) + 1}"
                if cid not in seen_cids:
                    seen_cids.add(cid)
                    c_copy = dict(c)
                    c_copy["citation_index"] = len(ordered_citations) + 1
                    ordered_citations.append(c_copy)
                    if len(ordered_citations) >= 8:
                        break

        final_citations = ordered_citations if ordered_citations else (list(citations) if citations else [])
        return {
            "grounded_answer": clean_answer,
            "citations": final_citations,
        }

    # =========================================================================
    # NODE 14: Unverified Responder Node (Graduated Response & Controlled Refusal)
    # =========================================================================
    def _unverified_responder_node(self, state: GraphRAGState) -> Dict[str, Any]:
        telemetry = state.get("telemetry")
        if telemetry:
            telemetry.complete_stage("COMPLETED", "Delivering response via graduated quality gate")

        draft_answer = (
            state.get("grounded_answer")
            or state.get("answer")
            or state.get("draft_answer")
            or ""
        )
        citations = state.get("citations") or []
        verified_claims = state.get("verified_claims") or []
        gate_report = state.get("quality_gate_report") or {}
        faithfulness_score = gate_report.get("faithfulness_score", 0.0)

        # Graduated Warning instead of Total Refusal:
        # If there is substantive answer text with partial/moderate grounding (f_score >= 0.40 or valid citations),
        # return the synthesized answer with an explicit inline disclaimer rather than wiping out citations and response.
        if draft_answer and draft_answer != RuntimeFaithfulnessQualityGate.UNVERIFIED_REFUSAL_MESSAGE and (
            faithfulness_score >= 0.40 or len(citations) > 0 or len(verified_claims) > 0
        ):
            disclaimer = (
                "> ⚠️ **Advisory Notice:** Some claims in the summary below could not be strictly verified "
                "with full confidence against the source excerpts. Please review the cited source passages.\n\n"
            )
            graduated_answer = disclaimer + draft_answer
            return {
                "grounded_answer": graduated_answer,
                "traceability_score": max(0.50, faithfulness_score),
                "citations": citations,
                "verified_claims": verified_claims,
            }

        return {
            "grounded_answer": RuntimeFaithfulnessQualityGate.UNVERIFIED_REFUSAL_MESSAGE,
            "traceability_score": 0.0,
            "citations": [],
            "verified_claims": [],
        }
