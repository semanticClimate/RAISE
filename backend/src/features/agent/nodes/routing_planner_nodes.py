"""
Routing & Iterative Multi-Hop Reasoning Planner Nodes
======================================================
Orchestrates query classification, strategy routing, iterative multi-hop reasoning loops,
and atomic sub-query retrieval across multi-document repositories.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict
from ..state import GraphRAGState
from src.retrieval.fusion import filter_subgraph_entity_mismatches, hydrate_macro_chunks
from src.retrieval.reranker import ensure_visual_page_images
from .retrieval_nodes import _make_vector_search_fn, _rank_networkx_seeds

logger = logging.getLogger("raise.agent.routing_planner")


class RoutingPlannerNodesMixin:
    """Provides Classification, Routing, and Iterative Multi-Hop Reasoning Nodes."""

    # =========================================================================
    # NODE 2: Classification & Routing Node
    # =========================================================================
    def _classification_and_routing_node(self, state: GraphRAGState) -> Dict[str, Any]:
        query = state.get("query", "")
        active_docs = state.get("active_docs")
        plan = self.rag_engine.agent_router.analyze_query(query, active_docs=active_docs)
        
        q_lower = query.lower()
        if any(w in q_lower for w in ["overview", "summary", "ecosystem", "all domains", "thematic", "broad", "architecture"]):
            strategy = "GLOBAL_COMMUNITY"
        elif any(w in q_lower for w in ["who", "leads", "grant", "patent", "partner", "invested", "startup", "supervises", "collaborated"]):
            strategy = "LOCAL_GRAPH_CYPHER"
        else:
            strategy = "HYBRID_VECTOR"

        telemetry = state.get("telemetry")
        if telemetry:
            telemetry.start_stage("ROUTING")
            telemetry.complete_stage("ROUTING", f"Routed to {strategy} for query: '{query[:60]}'")

        # Dynamic Open Knowledge Format (OKF) document scoping: Resolves target report without hardcoding
        doc_filter = state.get("document_filter")
        if not doc_filter:
            try:
                from src.features.catalog.knowledge_catalog import KnowledgeCatalogRegistry
                doc_filter = KnowledgeCatalogRegistry.get_instance().match_document_for_query(query)
            except Exception as _cat_err:
                logger.debug("Knowledge catalog resolution fallback: %s", _cat_err)

        return {
            "routing_strategy": strategy,
            "query_intent": plan.query_type,
            "selected_tools": plan.selected_tools,
            "document_filter": doc_filter,
            "cypher_repair_count": 0,
            "path_critic_expanded": False,
        }

    def _route_query_strategy(self, state: GraphRAGState) -> str:
        strategy = state.get("routing_strategy", "HYBRID_VECTOR")
        mode = str(state.get("mode", "fast")).lower()
        hops = state.get("hops", 1)
        intent = str(state.get("query_intent", "")).upper()

        # Only activate cyclical multi-hop reasoning in expert mode with hops > 1 or explicit multi-hop intent.
        # Fast mode queries strictly bypass iterative sub-query decomposition for sub-second responses.
        if mode == "expert" and (hops > 1 or intent in ("MULTI_HOP", "COMPARATIVE", "BRIDGE", "MULTI_HOP_REASONING")):
            return "multi_hop_iterative"
        if strategy == "GLOBAL_COMMUNITY":
            return "global_community"
        elif strategy == "LOCAL_GRAPH_CYPHER":
            return "local_cypher"
        return "hybrid_vector"

    # =========================================================================
    # MULTI-HOP CYCLE: Iterative Planner & Sub-Query Retriever Nodes
    # =========================================================================
    def _iterative_planner_node(self, state: GraphRAGState) -> Dict[str, Any]:
        """
        Iterative Multi-Hop Query Planner.
        Evaluates current accumulated knowledge against the original query.
        Decides whether sufficient evidence is gathered (RESOLVED) or generates
        the next atomic sub-query to resolve missing entities across documents.
        """
        telemetry = state.get("telemetry")
        if telemetry:
            telemetry.start_stage("QUERY_PLANNING")

        original_query = state.get("original_query") or state.get("query", "")
        accumulated_context = list(state.get("accumulated_context") or [])
        current_hops = state.get("hop_count", 0)
        max_hops = state.get("max_hops") or state.get("hops") or 3

        # If we reached maximum hops, mark resolved to synthesize with available evidence
        if current_hops >= max_hops:
            if telemetry:
                telemetry.complete_stage("QUERY_PLANNING", f"Reached max hops ({max_hops}); proceeding to synthesis")
            return {
                "is_fully_resolved": True,
                "hop_count": current_hops,
            }

        # Format observations gathered so far
        if not accumulated_context:
            context_summary = "None yet. This is the initial reasoning hop."
        else:
            context_summary = "\n".join(f"- {c}" for c in accumulated_context[-6:])

        # Fast path for Hop 0:
        if current_hops == 0:
            next_query = original_query
            decomposed = state.get("decomposed_queries") or []
            if decomposed and len(decomposed) > 0 and decomposed[0].strip():
                next_query = decomposed[0].strip()

            if telemetry:
                telemetry.complete_stage("QUERY_PLANNING", f"Hop 1 planned sub-query: '{next_query[:60]}...'")
            return {
                "current_sub_query": next_query,
                "hop_count": 1,
                "is_fully_resolved": False,
                "accumulated_context": accumulated_context,
            }

        # For Hop >= 1: Prompt LLM via provider router to evaluate state
        from src.infrastructure.providers.router import get_provider_router, InferenceTask
        router = get_provider_router()
        prompt = (
            f"You are an iterative multi-hop reasoning query planner.\n"
            f"Original Question: {original_query}\n\n"
            f"Facts and observations accumulated so far across documents:\n{context_summary}\n\n"
            f"Task: Evaluate if the accumulated evidence is sufficient to conclusively and factually answer the Original Question.\n"
            f"- If SUFFICIENT: Output exactly 'STATUS: RESOLVED'\n"
            f"- If INSUFFICIENT: Output 'STATUS: SEARCH' followed by 'NEXT_QUERY: <exact atomic search question to find the missing bridge/entity>'\n\n"
            f"Output Format:\n"
            f"STATUS: [RESOLVED or SEARCH]\n"
            f"NEXT_QUERY: [Specific next search query]"
        )

        try:
            resp = router.complete(
                prompt=prompt,
                task=InferenceTask.REASONING,
                temperature=0.0,
                max_tokens=150,
            )
            raw_text = resp.strip() if isinstance(resp, str) else (resp.content.strip() if hasattr(resp, "content") else str(resp).strip())
            if "STATUS: RESOLVED" in raw_text.upper() or "STATUS:RESOLVED" in raw_text.upper():
                if telemetry:
                    telemetry.complete_stage("QUERY_PLANNING", f"Resolved at hop {current_hops}")
                return {
                    "is_fully_resolved": True,
                    "hop_count": current_hops,
                }

            match = re.search(r"NEXT_QUERY:\s*(.+)", raw_text, re.IGNORECASE)
            next_q = match.group(1).strip() if match else original_query
            if not next_q or len(next_q) < 5:
                next_q = original_query

            if telemetry:
                telemetry.complete_stage("QUERY_PLANNING", f"Hop {current_hops+1} planned: '{next_q[:60]}...'")

            return {
                "current_sub_query": next_q,
                "hop_count": current_hops + 1,
                "is_fully_resolved": False,
                "accumulated_context": accumulated_context,
            }
        except Exception as exc:
            if telemetry:
                telemetry.complete_stage("QUERY_PLANNING", f"Planner fallback: {exc}")
            return {
                "is_fully_resolved": True,
                "hop_count": current_hops,
            }

    def _sub_query_retriever_node(self, state: GraphRAGState) -> Dict[str, Any]:
        """
        Sub-Query Retrieval Executor.
        Executes hybrid vector + lexical search strictly for the active sub-query,
        hydrates macro-chunks, and appends observations to accumulated_context.
        """
        telemetry = state.get("telemetry")
        if telemetry:
            telemetry.start_stage("HYBRID_RETRIEVAL")

        sub_query = state.get("current_sub_query") or state.get("query", "")
        top_k = state.get("top_k", 4)
        doc_filter = state.get("document_filter")
        active_docs = state.get("active_docs")

        from src.retrieval.fusion import (
            balance_chunks_by_doc,
            expand_serial_list_tails,
            find_entity_header_chunks,
            reciprocal_rank_fusion,
            sanitize_retrieval_query,
            search_multi_doc_balanced,
        )

        clean_sub_q = sanitize_retrieval_query(sub_query)
        orig_q = sanitize_retrieval_query(state.get("standalone_query") or state.get("original_query") or clean_sub_q)
        stage1_k = max(int(top_k or 12) * 2, 24)
        dense_chunks = search_multi_doc_balanced(
            _make_vector_search_fn(self.rag_engine.vector_engine, clean_sub_q),
            query=clean_sub_q,
            top_k=stage1_k,
            doc_filter=doc_filter,
            active_docs=active_docs,
        )

        bm25_chunks = []
        if hasattr(self, "_get_bm25_index"):
            bm25_idx = self._get_bm25_index()
            if bm25_idx:
                raw_bm25 = search_multi_doc_balanced(
                    bm25_idx.search,
                    query=clean_sub_q,
                    top_k=stage1_k,
                    active_docs=active_docs,
                    doc_filter=doc_filter,
                )
                for b in raw_bm25:
                    b_meta = dict(b.get("metadata") or {})
                    b_meta.setdefault("pdf_filename", b.get("pdf_filename"))
                    b_meta.setdefault("primary_page", b.get("primary_page", 1))
                    b_meta.setdefault("heading", b.get("heading", ""))
                    b_meta.setdefault("chunk_id", b.get("chunk_id"))
                    b_plain = b.get("plain_text") or b.get("text") or ""
                    b_head = str(b_meta.get("heading") or "").strip()
                    b_entry = {
                        "id": b.get("chunk_id"),
                        "chunk_id": b.get("chunk_id"),
                        "text": b_plain,
                        "plain_text": b_plain,
                        "enriched_text": b.get("enriched_text") or (f"title: {b_head} | text: {b_plain}" if b_head else b_plain),
                        "similarity": round(float(b.get("bm25_score", 1.0)), 4),
                        "metadata": b_meta,
                    }
                    if b_meta.get("page_image_path"):
                        b_entry["page_image_path"] = b_meta["page_image_path"]
                    if b_meta.get("has_visual_elements"):
                        b_entry["has_visual_elements"] = bool(b_meta["has_visual_elements"])
                    bm25_chunks.append(b_entry)

        entity_chunks = find_entity_header_chunks(
            orig_q,
            vector_engine=getattr(self.rag_engine, "vector_engine", None),
            active_docs=active_docs,
            limit=8,
        )
        rrf_lists = [dense_chunks]
        rrf_weights = [1.0]
        if bm25_chunks:
            rrf_lists.append(bm25_chunks)
            rrf_weights.append(1.0)
        if entity_chunks:
            is_section_q = bool(re.search(r"\b(?:annexures?|publications?|chapters?|patents?|rosters?)\b", orig_q, re.IGNORECASE))
            rrf_lists.append(entity_chunks)
            rrf_weights.append(1.5 if is_section_q else 0.75)
        fused = reciprocal_rank_fusion(rrf_lists, k=60, weights=rrf_weights, table_boost=True, query=orig_q) if len(rrf_lists) > 1 else dense_chunks
        if len(fused) > 8:
            substantive = [c for c in fused if len(str(c.get("plain_text") or c.get("text") or "").split()) >= 12]
            if len(substantive) >= 4:
                fused = substantive

        reranked = fused
        if telemetry:
            telemetry.start_stage("RERANKING")
        if hasattr(self.rag_engine, "agent_router") and hasattr(self.rag_engine.agent_router, "reranker"):
            rerank_pool = fused[:48] if len(fused) > 48 else fused
            ensure_visual_page_images(rerank_pool, query=orig_q)
            reranked = self.rag_engine.agent_router.reranker.rerank(
                query=orig_q,
                candidates=rerank_pool,
                text_key="text",
                top_n=max(top_k, 14 if (active_docs and len(active_docs) >= 2) else 12),
                subqueries=[clean_sub_q],
            )
            reranked = balance_chunks_by_doc(reranked, fused, active_docs, top_n=len(reranked), min_per_doc=3)
        if telemetry:
            telemetry.complete_stage("RERANKING", f"Reranked top {len(reranked)} chunks for sub-query")

        hydrated = hydrate_macro_chunks(reranked, query=orig_q)
        hydrated = expand_serial_list_tails(
            hydrated,
            query=orig_q,
            vector_engine=getattr(self.rag_engine, "vector_engine", None),
            max_tails_per_doc=2,
        )
        ensure_visual_page_images(hydrated, query=orig_q)

        obs_snippets = []
        for c in hydrated[:2]:
            txt = (c.get("plain_text") or c.get("text") or "").strip()
            if txt:
                obs_snippets.append(txt[:300])

        new_obs = f"Observation for '{sub_query}': " + " | ".join(obs_snippets)
        accumulated = list(state.get("accumulated_context") or [])
        accumulated.append(new_obs)

        existing_chunks = list(state.get("relevant_chunks") or [])
        seen_ids = {c.get("chunk_id") or c.get("id") for c in existing_chunks}
        for c in hydrated:
            cid = c.get("chunk_id") or c.get("id")
            if cid not in seen_ids:
                seen_ids.add(cid)
                existing_chunks.append(c)

        # Query connected Neo4j subgraph for hybrid grounding
        existing_sub = state.get("subgraph") or {"nodes": [], "edges": []}
        nodes_map = {n.get("id"): n for n in existing_sub.get("nodes", []) if isinstance(n, dict)}
        edges_list = list(existing_sub.get("edges", []))
        if self.rag_engine.neo4j_db and self.rag_engine.neo4j_db.connected and hydrated:
            try:
                retrieved_chunk_ids = list({str(c.get("id") or c.get("chunk_id")).split("_prop_")[0] for c in hydrated if (c.get("id") or c.get("chunk_id"))})
                chunk_cypher = """
                    MATCH (c:Chunk)-[r:MENTIONS]-(e:Entity)
                    WHERE c.id IN $chunk_ids
                      AND NOT (e:Chunk) AND NOT (e:Section)
                    OPTIONAL MATCH (e)-[r2]-(m)
                    WHERE NOT (m:Chunk) AND NOT (m:Section)
                    RETURN DISTINCT coalesce(e.id, elementId(e)) AS id, coalesce(e.name, e.label, e.id) AS name, labels(e)[0] AS type,
                                    type(r2) AS rel_type, coalesce(m.name, m.label, m.id) AS target_name
                    LIMIT 40
                """
                raw_recs = self.rag_engine.neo4j_db.run_cypher(chunk_cypher, {"chunk_ids": retrieved_chunk_ids[:25]})
                for r in (raw_recs or []):
                    if not isinstance(r, dict) or "error" in r:
                        continue
                    nid = str(r.get("id"))
                    if nid not in nodes_map:
                        nodes_map[nid] = {"id": nid, "name": r.get("name"), "label": r.get("type", "Entity")}
                    if r.get("rel_type") and r.get("target_name"):
                        edges_list.append({"source": r.get("name"), "type": r.get("rel_type"), "target": r.get("target_name")})
            except Exception as _ge:
                logger.debug("Neo4j subgraph extraction in sub-query retriever: %s", _ge)
        updated_subgraph = {"nodes": list(nodes_map.values()), "edges": edges_list}

        # In-memory GraphRAG engine fallback (NetworkX with 2,750+ academic triples)
        if not updated_subgraph.get("nodes"):
            try:
                if hasattr(self.rag_engine, "graph_engine") and self.rag_engine.graph_engine and hasattr(self.rag_engine.graph_engine, "graph"):
                    g = self.rag_engine.graph_engine.graph
                    if g.number_of_nodes() > 0:
                        q_seed_txt = sub_query or state.get("query", "")
                        q_toks = [t for t in re.sub(r"[^a-zA-Z0-9\s]", " ", q_seed_txt.lower()).split() if len(t) >= 3][:10]
                        seed_candidates = _rank_networkx_seeds(
                            g,
                            query_text=q_seed_txt,
                            tokens=q_toks,
                            top_chunks=hydrated[:6],
                            limit=20,
                        )
                        eff_hops = min(3, max(2, int(state.get("hops") or 2)))
                        extracted = self.rag_engine.graph_engine.extract_subgraph(
                            seed_node_ids=seed_candidates,
                            hops=eff_hops,
                            max_nodes=45,
                        )
                        if extracted and (extracted.get("nodes") or extracted.get("edges")):
                            sub_nodes = []
                            for n in extracted.get("nodes", []):
                                sub_nodes.append({
                                    "id": str(n.get("id")),
                                    "name": str(n.get("label") or n.get("id")),
                                    "label": str(n.get("type", "Entity")),
                                })
                            sub_edges = []
                            for e in extracted.get("edges", []):
                                rel = e.get("type") or e.get("relation") or "RELATES_TO"
                                sub_edges.append({
                                    "source": str(e.get("source")),
                                    "type": rel,
                                    "relation": rel,
                                    "target": str(e.get("target")),
                                })
                            updated_subgraph = {"nodes": sub_nodes, "edges": sub_edges}
            except Exception as _nx_err:
                logger.debug("In-memory GraphRAG engine fallback skipped in sub-query retriever: %s", _nx_err)

        updated_subgraph = filter_subgraph_entity_mismatches(orig_q, updated_subgraph)

        if telemetry:
            telemetry.complete_stage("HYBRID_RETRIEVAL", f"Retrieved {len(hydrated)} chunks for sub-query: '{sub_query[:40]}'")

        return {
            "accumulated_context": accumulated,
            "relevant_chunks": existing_chunks,
            "top_chunks": existing_chunks,
            "subgraph": updated_subgraph,
            "vector_candidates_count": len(dense_chunks),
            "bm25_candidates_count": len(bm25_chunks),
            "fused_candidates_count": len(fused),
        }

    def _route_multi_hop(self, state: GraphRAGState) -> str:
        """Controls cyclical loop between iterative planner and sub-query retrieval."""
        if state.get("is_fully_resolved", False):
            return "fusion_and_response_synthesis"
        max_hops = state.get("max_hops") or state.get("hops") or 3
        if state.get("hop_count", 0) >= max_hops:
            return "fusion_and_response_synthesis"
        chunks = state.get("relevant_chunks") or []
        if state.get("hop_count", 0) > 1 and not chunks:
            return "unverified_responder"
        return "sub_query_retriever"
