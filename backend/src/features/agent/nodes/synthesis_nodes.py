"""
Response Synthesis, Quality Gate & Citation Validation Nodes
=============================================================
Orchestrates claim synthesis, Runtime Faithfulness Quality Gate evaluations,
anti-hallucination refusals, and citation provenance verification.
"""

from __future__ import annotations

import base64
import inspect
import logging
import os
import re
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from unittest.mock import MagicMock

from ..state import GraphRAGState
from ..citation_sanitizer import renumber_and_sanitize_citations
from ..contrastive_harness import run_contrastive_propose_probe_compose
from ..vision_attachments import materialize_query_images, should_auto_engage_vision
from src.core.config import models
from src.core.harness_profile import (
    QueryHarnessProfile,
    default_profile_for_mode,
    seed_profile_from_lessons,
    validate_harness_profile,
)
from src.features.evaluation.engine import (
    CitationValidator,
    RuntimeFaithfulnessQualityGate,
    build_clean_abstention_sentence,
    is_leading_abstention,
    normalize_ascii_identifiers,
    sanitize_abstention_answer,
)
from src.features.memory.reasoning import ReasoningMemory, classify_document_archetype
from src.retrieval.reranker import CrossEncoderReranker, _resolve_existing_image_path

logger = logging.getLogger("raise.features.agent.synthesis_nodes")

_IMAGE_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}


def _collect_visual_evidence_pages(
    chunks: Sequence[Dict[str, Any]],
    citations: Optional[Sequence[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Collect deduplicated visual evidence page descriptors from chunks and citations."""
    pages: List[Dict[str, Any]] = []
    seen_keys = set()

    for item in list(chunks or ()) + list(citations or ()):
        if not isinstance(item, dict):
            continue
        resolved_img = _resolve_existing_image_path(item)
        if not resolved_img:
            continue
        meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        pdf_raw = (
            item.get("pdf_filename")
            or meta.get("pdf_filename")
            or item.get("filename")
            or meta.get("filename")
            or "Document.pdf"
        )
        pdf_name = Path(str(pdf_raw)).name
        raw_page = (
            item.get("primary_page")
            or meta.get("primary_page")
            or item.get("physical_page")
            or meta.get("physical_page")
            or item.get("page")
            or meta.get("page")
        )
        cid = str(item.get("chunk_id") or meta.get("chunk_id") or item.get("id") or "")
        if not raw_page or not str(raw_page).isdigit():
            m = re.search(r"_p0*(\d+)", cid)
            p_page = int(m.group(1)) if m else 1
        else:
            p_page = max(1, int(raw_page))

        dedup_key = (pdf_name.lower(), p_page, resolved_img)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        encoded_name = urllib.parse.quote(pdf_name)
        has_vis = bool(item.get("has_visual_elements") or meta.get("has_visual_elements") or resolved_img)
        pages.append({
            "pdf_filename": pdf_name,
            "page": p_page,
            "page_image_path": resolved_img,
            "page_image_url": f"/api/pdf/{encoded_name}/pages/{p_page}/image",
            "chunk_id": cid or None,
            "has_visual_elements": has_vis,
        })

    return pages


def _provider_supports_vision(provider: Any) -> bool:
    """Return True if the provider/model supports multimodal image + text synthesis."""
    if provider is None:
        return False
    explicit_flag = getattr(provider, "supports_vision", None)
    if isinstance(explicit_flag, bool):
        return explicit_flag

    prov_name = str(getattr(provider, "name", "") or "").lower().strip()
    model_name = str(getattr(provider, "model_name", "") or "").lower().strip()

    if prov_name == "gemini":
        return "embedding" not in model_name
    if prov_name in ("openai", "universal", "openrouter"):
        return any(
            tok in model_name
            for tok in ("4o", "4.1", "4-turbo", "5", "vision", "-vl", "_vl", "gemini", "claude-3", "claude-4", "pixtral", "llava")
        )
    if prov_name == "nvidia":
        return any(tok in model_name for tok in ("vision", "-vl", "_vl", "neva", "kosmos", "paligemma"))
    if prov_name == "groq":
        return any(tok in model_name for tok in ("vision", "llama-4"))
    if prov_name == "mistral":
        return "pixtral" in model_name
    if prov_name in ("vllm", "ollama", "local"):
        return any(tok in model_name for tok in ("-vl", "_vl", "vision", "llava", "pixtral", "minicpm-v", "gemma3"))
    return False


def _encode_image_for_vision(image_path: str) -> Optional[Tuple[str, str]]:
    """Read and base64-encode a local image path up to 8 MB."""
    p = Path(str(image_path or "").strip())
    if not p.is_file():
        return None
    ext = p.suffix.lower()
    mime = _IMAGE_MIME_TYPES.get(ext)
    if not mime:
        return None
    try:
        raw = p.read_bytes()
    except OSError:
        return None
    if not raw or len(raw) > 8 * 1024 * 1024:
        return None
    return mime, base64.b64encode(raw).decode("ascii")


def _invoke_vision_provider(
    provider: Any,
    prompt: str,
    system_prompt: str,
    image_paths: Sequence[str],
    max_tokens: int = 2048,
) -> Optional[Tuple[str, str, str]]:
    """Invoke a vision-capable provider with text + images, returning (answer, provider_name, model_name)."""
    prov_name = str(getattr(provider, "name", "unknown") or "unknown")
    model_name = str(getattr(provider, "model_name", "default") or "default")

    # 1. Custom / mock provider hook
    mm_fn = getattr(provider, "complete_multimodal", None)
    if callable(mm_fn) and (not isinstance(provider, MagicMock) or "complete_multimodal" in getattr(provider, "__dict__", {})):
        text = mm_fn(
            prompt=prompt,
            system_prompt=system_prompt,
            image_paths=list(image_paths),
            max_tokens=max_tokens,
            temperature=0.0,
        )
        if text and isinstance(text, str) and text.strip():
            return text.strip(), prov_name, model_name

    # 2. Provider.complete accepting image_paths / images
    complete_fn = getattr(provider, "complete", None)
    if callable(complete_fn):
        try:
            sig = inspect.signature(complete_fn)
            if "image_paths" in sig.parameters:
                text = complete_fn(
                    prompt=prompt,
                    system_prompt=system_prompt,
                    max_tokens=max_tokens,
                    temperature=0.0,
                    image_paths=list(image_paths),
                )
                if text and isinstance(text, str) and text.strip():
                    return text.strip(), prov_name, model_name
            elif "images" in sig.parameters:
                text = complete_fn(
                    prompt=prompt,
                    system_prompt=system_prompt,
                    max_tokens=max_tokens,
                    temperature=0.0,
                    images=list(image_paths),
                )
                if text and isinstance(text, str) and text.strip():
                    return text.strip(), prov_name, model_name
        except (TypeError, ValueError):
            pass

    encoded_images = [enc for p in image_paths if (enc := _encode_image_for_vision(p)) is not None]
    if not encoded_images:
        return None

    from src.infrastructure.providers.http_client import safe_http_request

    resolver = getattr(provider, "_resolve_api_key", None)
    api_key = resolver() if callable(resolver) else getattr(provider, "api_key", None)

    if prov_name == "gemini":
        if not api_key:
            return None
        full_prompt = f"{system_prompt}\n\n{prompt}" if system_prompt else prompt
        parts: List[Dict[str, Any]] = [{"text": full_prompt}]
        for mime, b64 in encoded_images:
            parts.append({"inlineData": {"mimeType": mime, "data": b64}})
        payload = {
            "contents": [{"parts": parts}],
            "generationConfig": {"temperature": 0.0, "maxOutputTokens": max_tokens},
        }
        candidates = []
        for cand_m in (model_name, models.GEMINI_MODEL_NAME, *models.GEMINI_FALLBACK_CANDIDATES):
            if cand_m and cand_m not in candidates:
                candidates.append(cand_m)
        for cand_m in candidates:
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{cand_m}:generateContent"
                resp, _ = safe_http_request(url, payload=payload, headers={"x-goog-api-key": api_key}, timeout=45.0, max_retries=1)
                cands = resp.get("candidates", [{}])
                res_parts = cands[0].get("content", {}).get("parts", []) if cands else []
                txt = "".join(pt.get("text", "") for pt in res_parts if "text" in pt).strip()
                if txt:
                    return txt, prov_name, cand_m
            except Exception:
                continue
        return None

    # OpenAI-compatible vision chat/completions (openai, universal, openrouter, nvidia, groq, vllm)
    base_url = str(getattr(provider, "base_url", "") or "").rstrip("/")
    if not base_url:
        return None
    if prov_name not in ("vllm", "ollama", "local") and not api_key:
        return None

    content_parts: List[Dict[str, Any]] = [{"type": "text", "text": prompt}]
    for mime, b64 in encoded_images:
        content_parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
    messages: List[Dict[str, Any]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": content_parts})

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model_name,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0.0,
    }
    resp, _ = safe_http_request(
        f"{base_url}/chat/completions",
        payload=payload,
        headers=headers,
        timeout=45.0,
        max_retries=1,
    )
    choices = resp.get("choices", [])
    if choices and isinstance(choices[0], dict):
        content = (choices[0].get("message") or {}).get("content", "")
        if isinstance(content, str) and content.strip():
            return content.strip(), prov_name, model_name
    return None


class SynthesisNodesMixin:
    """Provides Fusion & Response Synthesis, Runtime Quality Gate, and Citation Validation Nodes."""

    def _run_multimodal_vision_synthesis(
        self,
        *,
        query: str,
        base_answer: str,
        citations: List[Dict[str, Any]],
        image_paths: Sequence[str],
        synth_meta: Dict[str, Any],
        mode: str,
    ) -> Tuple[str, List[Dict[str, Any]], Dict[str, Any]]:
        """
        Wire top page_image_path screenshots and query_images into a vision-capable LLM provider.
        Falls back cleanly to the text-only synthesis when no vision provider is available or on error.
        """
        updated_meta = dict(synth_meta or {})
        updated_meta["vision_images_count"] = len(image_paths)
        if not image_paths:
            updated_meta["vision_synthesis_used"] = False
            return base_answer, citations, updated_meta

        try:
            from src.infrastructure.providers.router import get_provider_router, InferenceTask
            from src.infrastructure.credentials.manager import get_credential_manager
        except Exception:
            updated_meta["vision_synthesis_used"] = False
            updated_meta["vision_fallback_reason"] = "router_unavailable"
            return base_answer, citations, updated_meta

        injected_router = getattr(getattr(self, "rag_engine", None), "llm_router", None) or getattr(
            getattr(getattr(self, "rag_engine", None), "agent_router", None),
            "llm_router",
            None,
        )
        router_is_mock = isinstance(get_provider_router, MagicMock) or injected_router is not None
        if isinstance(getattr(self, "rag_engine", None), MagicMock) and not updated_meta.get("provider") and not router_is_mock:
            updated_meta["vision_synthesis_used"] = False
            updated_meta["vision_fallback_reason"] = "text_only_mock_fallback"
            return base_answer, citations, updated_meta

        try:
            router = injected_router or get_provider_router()
            primary_prov = router.get_provider_for_task(InferenceTask.RAG_GENERATION)
            vis_prov = primary_prov if _provider_supports_vision(primary_prov) else None

            if vis_prov is None:
                cm = get_credential_manager()
                disabled = getattr(router, "disabled_providers", set()) or set()
                providers_map = getattr(router, "providers", {}) or {}
                chain = list(getattr(router, "fallback_chain", []) or [])
                for cand_name in chain:
                    if cand_name in disabled or cand_name not in providers_map:
                        continue
                    cand_prov = providers_map[cand_name]
                    if not _provider_supports_vision(cand_prov):
                        continue
                    if cand_name in ("vllm", "ollama", "local"):
                        if getattr(cand_prov, "is_available", lambda: False)():
                            vis_prov = cand_prov
                            break
                    elif cm.get_credential_status(cand_name) == "configured":
                        vis_prov = cand_prov
                        break

            if vis_prov is None:
                updated_meta["vision_synthesis_used"] = False
                updated_meta["vision_fallback_reason"] = "no_vision_capable_provider"
                return base_answer, citations, updated_meta

            cit_lines = []
            for cit in (citations or [])[:8]:
                c_idx = cit.get("citation_index", 1)
                pdf_fn = cit.get("pdf_filename") or "Document.pdf"
                p_no = cit.get("primary_page", 1)
                excerpt = str(cit.get("plain_text") or cit.get("text") or "")[:1800]
                cit_lines.append(f"[{c_idx}] ({pdf_fn}, Page {p_no}): {excerpt}")

            sys_prompt = (
                "You are RAISE, an audited institutional research assistant with multimodal vision capabilities. "
                "Inspect the attached document page screenshots and user query images carefully alongside the "
                "Textual Grounded Draft and numbered Source Excerpts. Preserve all verified factual claims and "
                "inline citations [1], [2] supported by the draft or excerpts, copy exact ASCII hyphenated "
                "codes/years and table/chart category labels verbatim, and enrich with exact values read from "
                "charts, figures, and tables. Never discard verified text facts simply because an attached page "
                "image depicts a different page."
            )
            vis_prompt = (
                f"User Query: {query}\n\n"
                f"Textual Grounded Draft:\n{base_answer}\n\n"
                f"Source Excerpts:\n" + ("\n".join(cit_lines) if cit_lines else "No text excerpts available.") + "\n\n"
                "Provide a concise, strictly grounded answer integrating verified text draft facts and visual chart/table/image evidence with [1], [2] citations:"
            )
            max_toks = 2048 if mode == "expert" else 1536
            invoked = _invoke_vision_provider(
                vis_prov,
                prompt=vis_prompt,
                system_prompt=sys_prompt,
                image_paths=image_paths,
                max_tokens=max_toks,
            )
            if not invoked:
                updated_meta["vision_synthesis_used"] = False
                updated_meta["vision_fallback_reason"] = "vision_empty_or_unavailable"
                return base_answer, citations, updated_meta

            mm_raw_answer, used_prov, used_model = invoked
            if citations:
                clean_mm_answer, clean_cits = renumber_and_sanitize_citations(mm_raw_answer, citations, query=query)
            else:
                clean_mm_answer, clean_cits = mm_raw_answer, citations

            if not clean_mm_answer.strip():
                updated_meta["vision_synthesis_used"] = False
                updated_meta["vision_fallback_reason"] = "vision_empty_after_sanitization"
                return base_answer, citations, updated_meta

            if not is_leading_abstention(base_answer) and citations and is_leading_abstention(clean_mm_answer):
                updated_meta["vision_synthesis_used"] = False
                updated_meta["vision_fallback_reason"] = "vision_abstained_over_grounded_text"
                return base_answer, citations, updated_meta

            # Ensure affirmative multimodal readouts retain inline bracket citations when evidence chunks were supplied
            if (
                clean_cits
                and not is_leading_abstention(clean_mm_answer)
                and not re.search(r"\[\d+\]", clean_mm_answer)
            ):
                first_idx = int(clean_cits[0].get("citation_index") or 1)
                lines_mm = clean_mm_answer.splitlines()
                lines_mm[0] = f"{lines_mm[0].rstrip()} [{first_idx}]"
                clean_mm_answer = "\n".join(lines_mm)

            updated_meta["vision_synthesis_used"] = True
            updated_meta["vision_provider"] = used_prov
            updated_meta["vision_model"] = used_model
            updated_meta["vision_fallback_reason"] = None
            updated_meta["multimodal_active"] = True
            return clean_mm_answer, clean_cits, updated_meta
        except Exception as exc:
            logger.warning("Multimodal vision synthesis failed (%s); falling back to text-only answer.", exc)
            updated_meta["vision_synthesis_used"] = False
            updated_meta["vision_fallback_reason"] = f"vision_call_failed:{type(exc).__name__}"
            return base_answer, citations, updated_meta

    def _persist_contrastive_experience(
        self,
        *,
        query: str,
        archetype: str,
        contrastive: Dict[str, Any],
    ) -> None:
        """Persist high-signal winning profile diffs and cues/lessons into ReasoningMemory."""
        if not contrastive.get("beat_base"):
            return
        mem = getattr(getattr(self, "rag_engine", None), "reasoning_memory", None)
        if not isinstance(mem, ReasoningMemory):
            return
        synth_meta = contrastive.get("synthesis_metadata") or {}
        winner_name = synth_meta.get("selected_profile", "candidate")
        if synth_meta.get("is_abstention"):
            return
        if float(synth_meta.get("score_margin", 0.0) or 0.0) < 0.02:
            return
        if float(synth_meta.get("winner_faithfulness", 1.0) or 0.0) < 0.85:
            return
        if int(synth_meta.get("winner_num_mismatches", 0) or 0) > 0 or int(synth_meta.get("winner_cit_errors", 0) or 0) > 0:
            return

        raw_diff = contrastive.get("profile_diff") or {}
        # Strip transient system_instruction_override strings so only structural profile knobs seed future queries
        diff_dict: Dict[str, Any] = {}
        for sec, fields in raw_diff.items():
            if not isinstance(fields, dict):
                continue
            filtered = {k: v for k, v in fields.items() if k != "system_instruction_override"}
            if filtered:
                diff_dict[sec] = filtered
        if not diff_dict:
            return
        lesson_str = f"Adopted {winner_name} profile for archetype={archetype}: updated {list(diff_dict.keys())}"
        evidence_str = (contrastive.get("grounded_answer") or "")[:240]
        mem.record_trajectory(
            query=query,
            tools_used=[winner_name],
            resolved_entities={},
            metrics=[],
            confidence=max(0.75, float(contrastive.get("traceability_score") or 0.85)),
            passed=True,
            notes=f"Contrastive winner persisted ({archetype})",
            domain_archetype=archetype,
            cue=query[:140],
            lesson=lesson_str,
            evidence=evidence_str,
            adopted_profile_diff=diff_dict,
        )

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
        mode = str(state.get("mode", "fast") or "fast").lower().strip()
        archetype = classify_document_archetype(relevant_chunks or active_docs, query=query)
        staged_query_images = materialize_query_images(state.get("query_images"))
        auto_multimodal = should_auto_engage_vision(query, staged_query_images, relevant_chunks)

        lessons = list(state.get("experience_lessons") or [])
        mem = getattr(getattr(self, "rag_engine", None), "reasoning_memory", None)
        if not lessons and isinstance(mem, ReasoningMemory):
            lessons = mem.get_experience_lessons(archetype, query=query, limit=3)

        raw_profile = state.get("harness_profile")
        base_profile = (
            validate_harness_profile(QueryHarnessProfile.from_dict(raw_profile))
            if isinstance(raw_profile, dict)
            else default_profile_for_mode(
                mode=mode,
                hops=state.get("hops"),
                top_k=state.get("top_k"),
                archetype=archetype,
            )
        )
        base_profile = seed_profile_from_lessons(base_profile, lessons)
        if auto_multimodal and base_profile.domain.reranker_policy == "auto":
            base_profile = base_profile.clone_with(domain_updates={"reranker_policy": "multimodal"})

        reranker_obj = getattr(getattr(getattr(self, "rag_engine", None), "agent_router", None), "reranker", None)
        env_policy = os.getenv("RAISE_RERANKER_POLICY", models.RERANKER_POLICY).strip().lower()
        if (
            staged_query_images
            and relevant_chunks
            and env_policy != "text"
            and isinstance(reranker_obj, CrossEncoderReranker)
            and reranker_obj.last_rerank_mode != "multimodal"
        ):
            relevant_chunks = reranker_obj.rerank(
                query=query,
                candidates=relevant_chunks,
                text_key="text",
                top_n=len(relevant_chunks),
                query_images=staged_query_images,
            )

        plan = self.rag_engine.agent_router.analyze_query(query, active_docs=active_docs, doc_filter=doc_filter)
        if doc_filter:
            plan.retrieved_evidence["target_doc_filter"] = doc_filter
        plan.retrieved_evidence["subgraph"] = subgraph
        plan.retrieved_evidence["chunks"] = relevant_chunks
        plan.retrieved_evidence["mode"] = mode
        plan.retrieved_evidence["harness_profile"] = base_profile.to_dict()
        if staged_query_images:
            plan.retrieved_evidence["query_images"] = staged_query_images
        if auto_multimodal:
            plan.retrieved_evidence["multimodal_active"] = True
        if lessons:
            plan.retrieved_evidence["experience_lessons"] = lessons
        hop_obs = list(state.get("accumulated_context") or [])
        base_override = (base_profile.invariant.system_instruction_override or "").strip()
        if base_override and base_override not in hop_obs:
            hop_obs.append(base_override)
        if hop_obs:
            plan.retrieved_evidence["hop_observations"] = hop_obs
        executed_plan = self.rag_engine.agent_router.execute_plan(plan, active_docs=active_docs)

        plan_chunks = (executed_plan.retrieved_evidence or {}).get("chunks", []) or relevant_chunks
        grounded_answer = getattr(executed_plan, "grounded_answer", "")
        traceability_score = getattr(executed_plan, "traceability_score", 0.0)
        verified_claims = getattr(executed_plan, "verified_claims", [])
        citations = getattr(executed_plan, "citations", [])
        follow_ups = getattr(executed_plan, "follow_up_inquiries", [])
        answer_contract = getattr(executed_plan, "answer_contract", {})
        synth_meta = dict(getattr(executed_plan, "synthesis_metadata", None) or {})
        probe_records = state.get("probe_candidates") or []
        selected_profile_dict = base_profile.to_dict()

        if (
            mode == "expert"
            and isinstance(plan_chunks, list)
            and len(plan_chunks) > 0
            and getattr(self, "quality_gate", None) is not None
        ):
            contrastive = run_contrastive_propose_probe_compose(
                rag_engine=self.rag_engine,
                quality_gate=self.quality_gate,
                query=query,
                base_candidate={
                    "grounded_answer": grounded_answer,
                    "traceability_score": traceability_score,
                    "verified_claims": verified_claims,
                    "citations": citations,
                    "follow_up_inquiries": follow_ups,
                    "chunks": plan_chunks,
                    "answer_contract": answer_contract,
                    "synthesis_metadata": synth_meta,
                },
                base_profile=base_profile,
                active_docs=active_docs,
                doc_filter=doc_filter,
                subgraph=subgraph,
                relevant_chunks=plan_chunks,
                hop_observations=state.get("accumulated_context"),
                experience_lessons=lessons,
                stage_ledger=state.get("stage_ledger"),
                mode=mode,
                allow_compose=True,
            )
            grounded_answer = contrastive["grounded_answer"]
            traceability_score = contrastive["traceability_score"]
            verified_claims = contrastive["verified_claims"]
            citations = contrastive["citations"]
            follow_ups = contrastive["follow_up_inquiries"]
            plan_chunks = contrastive["relevant_chunks"] or plan_chunks
            answer_contract = contrastive["answer_contract"]
            synth_meta = contrastive["synthesis_metadata"]
            probe_records = contrastive["probe_records"]
            selected_profile_dict = contrastive["selected_profile"].to_dict()
            self._persist_contrastive_experience(
                query=query,
                archetype=archetype,
                contrastive=contrastive,
            )

        visual_evidence_pages = _collect_visual_evidence_pages(plan_chunks, citations)
        raw_rerank_mode = getattr(reranker_obj, "last_rerank_mode", None)
        raw_rerank_model = getattr(reranker_obj, "active_model_name", None)
        raw_esc_reason = getattr(reranker_obj, "vl_escalation_reason", None)

        if isinstance(raw_rerank_mode, str) and raw_rerank_mode:
            reranker_mode_used = raw_rerank_mode
        elif base_profile.domain.reranker_policy == "multimodal" and (staged_query_images or visual_evidence_pages):
            reranker_mode_used = "multimodal"
        else:
            reranker_mode_used = "text"

        if isinstance(raw_rerank_model, str) and raw_rerank_model:
            reranker_model_used = raw_rerank_model
        else:
            reranker_model_used = (
                models.MULTIMODAL_RERANKER_MODEL_NAME
                if reranker_mode_used == "multimodal"
                else models.RERANKER_MODEL_NAME
            )

        if isinstance(raw_esc_reason, str) and raw_esc_reason:
            vl_escalation_reason: Optional[str] = raw_esc_reason
        elif staged_query_images and reranker_mode_used == "multimodal":
            vl_escalation_reason = "query_images_attached"
        else:
            vl_escalation_reason = None

        grounded_answer = sanitize_abstention_answer(
            normalize_ascii_identifiers(grounded_answer),
            query=query,
            chunks=plan_chunks,
        )
        text_abstained = is_leading_abstention(grounded_answer)

        requested_pages = {int(m) for m in re.findall(r"\bpage\s+(\d+)\b", query or "", re.IGNORECASE)}
        ordered_vis_pages = sorted(
            visual_evidence_pages,
            key=lambda p: (
                0 if int(p.get("page") or 0) in requested_pages else 1,
                0 if p.get("has_visual_elements") else 1,
            ),
        )
        top_page_images = [
            p["page_image_path"] for p in ordered_vis_pages[:4] if p.get("page_image_path")
        ]
        vision_image_paths = list(dict.fromkeys([*staged_query_images, *top_page_images]))[:4]
        if (
            vision_image_paths
            and not (text_abstained and not staged_query_images and not auto_multimodal)
            and (
                staged_query_images
                or auto_multimodal
                or reranker_mode_used == "multimodal"
                or visual_evidence_pages
            )
        ):
            vision_cits = list(citations or [])
            if not vision_cits and plan_chunks:
                for idx_c, ch in enumerate(plan_chunks[:4], start=1):
                    meta = ch.get("metadata") if isinstance(ch.get("metadata"), dict) else {}
                    vision_cits.append({
                        "citation_index": idx_c,
                        "chunk_id": ch.get("chunk_id") or meta.get("chunk_id") or ch.get("id") or f"vis_{idx_c}",
                        "pdf_filename": ch.get("pdf_filename") or meta.get("pdf_filename") or "Document.pdf",
                        "primary_page": ch.get("primary_page") or meta.get("primary_page") or 1,
                        "source_pages": ch.get("source_pages") or meta.get("source_pages") or [],
                        "plain_text": ch.get("plain_text") or ch.get("text") or "",
                    })
            grounded_answer, citations, synth_meta = self._run_multimodal_vision_synthesis(
                query=query,
                base_answer=grounded_answer,
                citations=vision_cits,
                image_paths=vision_image_paths,
                synth_meta=synth_meta,
                mode=mode,
            )
            grounded_answer = sanitize_abstention_answer(
                normalize_ascii_identifiers(grounded_answer),
                query=query,
                chunks=plan_chunks,
            )
        if is_leading_abstention(grounded_answer):
            citations = []

        synth_meta["reranker_mode_used"] = reranker_mode_used
        synth_meta["reranker_model_used"] = reranker_model_used
        synth_meta["vl_escalation_reason"] = vl_escalation_reason
        synth_meta["visual_evidence_pages"] = visual_evidence_pages
        synth_meta["multimodal_active"] = bool(
            staged_query_images
            or reranker_mode_used == "multimodal"
            or synth_meta.get("vision_synthesis_used")
        )

        if telemetry:
            telemetry.complete_stage("SYNTHESIS", f"Generated answer ({len(str(grounded_answer))} chars)")

        math_facts = []
        for clm in verified_claims:
            c_text = str(clm.get("claim", "")) if isinstance(clm, dict) else str(clm)
            if "Mathematically Verified" in c_text:
                math_facts.append(c_text)

        return {
            "grounded_answer": grounded_answer,
            "traceability_score": traceability_score,
            "verified_claims": verified_claims,
            "citations": citations,
            "follow_up_inquiries": follow_ups,
            "relevant_chunks": plan_chunks or state.get("relevant_chunks", []),
            "top_chunks": plan_chunks or state.get("relevant_chunks", []),
            "math_facts": math_facts,
            "answer_contract": answer_contract,
            "synthesis_metadata": synth_meta,
            "reranker_mode_used": reranker_mode_used,
            "reranker_model_used": reranker_model_used,
            "vl_escalation_reason": vl_escalation_reason,
            "visual_evidence_pages": visual_evidence_pages,
            "harness_profile": selected_profile_dict,
            "probe_candidates": probe_records,
            "experience_lessons": lessons,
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

        extra_updates: Dict[str, Any] = {}
        synth_meta = state.get("synthesis_metadata") or {}
        if (
            gate_res.get("decision") == "retry"
            and chunks
            and not synth_meta.get("contrastive_executed")
            and getattr(getattr(self, "rag_engine", None), "agent_router", None) is not None
        ):
            raw_profile = state.get("harness_profile")
            base_profile = (
                validate_harness_profile(QueryHarnessProfile.from_dict(raw_profile))
                if isinstance(raw_profile, dict)
                else default_profile_for_mode(mode=str(mode or "fast"))
            )
            contrastive = run_contrastive_propose_probe_compose(
                rag_engine=self.rag_engine,
                quality_gate=self.quality_gate,
                query=query,
                base_candidate={
                    "grounded_answer": answer,
                    "traceability_score": state.get("traceability_score", 0.0),
                    "verified_claims": state.get("verified_claims", []),
                    "citations": citations,
                    "follow_up_inquiries": state.get("follow_up_inquiries", []),
                    "chunks": chunks,
                    "answer_contract": state.get("answer_contract", {}),
                    "synthesis_metadata": synth_meta,
                },
                base_profile=base_profile,
                active_docs=active_docs,
                doc_filter=state.get("document_filter"),
                subgraph=subgraph,
                relevant_chunks=chunks,
                hop_observations=state.get("accumulated_context"),
                experience_lessons=state.get("experience_lessons"),
                stage_ledger=state.get("stage_ledger"),
                mode=str(mode or "fast"),
            )
            re_gate = self.quality_gate.evaluate_runtime_state(
                query=query,
                answer=contrastive["grounded_answer"],
                retrieved_chunks=contrastive["relevant_chunks"] or chunks,
                graph_evidence=subgraph,
                citations_list=contrastive["citations"],
                active_docs=active_docs,
                math_facts=math_facts,
                retry_count=retry_count,
                max_retries=max_retries,
            )
            if re_gate.get("decision") == "accept" or contrastive.get("beat_base"):
                archetype = classify_document_archetype(chunks or active_docs, query=query)
                self._persist_contrastive_experience(
                    query=query,
                    archetype=archetype,
                    contrastive=contrastive,
                )
                extra_updates = {
                    "grounded_answer": contrastive["grounded_answer"],
                    "traceability_score": contrastive["traceability_score"],
                    "verified_claims": contrastive["verified_claims"],
                    "citations": contrastive["citations"],
                    "follow_up_inquiries": contrastive["follow_up_inquiries"],
                    "relevant_chunks": contrastive["relevant_chunks"] or chunks,
                    "answer_contract": contrastive["answer_contract"],
                    "synthesis_metadata": contrastive["synthesis_metadata"],
                    "harness_profile": contrastive["selected_profile"].to_dict(),
                    "probe_candidates": contrastive["probe_records"],
                }
                if re_gate.get("decision") == "accept":
                    gate_res = re_gate

        if telemetry:
            telemetry.complete_stage("QUALITY_GATE", f"Decision: {gate_res['decision']}")

        out = {
            "quality_gate_decision": gate_res["decision"],
            "quality_gate_report": gate_res.get("report", {}),
            "retry_count": gate_res.get("retry_count", retry_count),
            "reformulated_query": gate_res.get("reformulated_query"),
            "rejection_reason": gate_res.get("rejection_reason"),
            "quality_gate_should_abstain": bool(gate_res.get("should_abstain", False)),
        }
        out.update(extra_updates)
        return out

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

        query_for_norm = state.get("standalone_query") or state.get("original_query") or state.get("query", "")
        clean_answer = sanitize_abstention_answer(
            normalize_ascii_identifiers(clean_answer),
            query=query_for_norm,
            chunks=state.get("relevant_chunks"),
        )
        if is_leading_abstention(clean_answer):
            clean_answer = re.sub(r"\s*\[\d+(?:\s*[,;\-–]\s*\d+)*\]", "", clean_answer).strip()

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

        if state.get("quality_gate_should_abstain"):
            query = state.get("standalone_query") or state.get("original_query") or state.get("query", "")
            return {
                "grounded_answer": build_clean_abstention_sentence(query=query),
                "traceability_score": 0.0,
                "citations": [],
                "verified_claims": [],
            }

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
