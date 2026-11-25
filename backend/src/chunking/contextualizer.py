"""
Contextualization & Bounded Late Chunking Engine (Stage 18, 19 of GGAHC).
Generates context-enriched representations for chunks without losing raw text:
  - Document Title & Reporting Period
  - Section hierarchy path / breadcrumb
  - Page provenance
  - Surrounding parent summary context
Supports optional Bounded Late Chunking (token-level contextual pooling) within GPU/CPU limits.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from .config import ChunkingConfig
from .models import AdaptiveChunk

logger = logging.getLogger("raise.chunking.contextualizer")


class Contextualizer:
    """
    Enriches chunks with hierarchical document metadata and context prefixes,
    enabling high-precision vector search while preserving raw content separately.
    """

    def __init__(self, config: Optional[ChunkingConfig] = None):
        self.config = config or ChunkingConfig()

    def contextualize_chunk(
        self,
        chunk: AdaptiveChunk,
        parent_chunk: Optional[AdaptiveChunk] = None,
        document_title: str = "",
        university: str = "Institution",
        reporting_period: str = "2024-25",
    ) -> AdaptiveChunk:
        """
        Builds `contextualized_content` field on the chunk.
        """
        if self.config.ablation_disable_contextualization or not self.config.enable_contextualization:
            chunk.contextualized_content = chunk.plain_text
            return chunk

        doc_name = document_title or chunk.metadata.get("pdf_filename", f"{chunk.document_id}.pdf")
        heading = chunk.heading
        page = chunk.primary_page
        printed = chunk.printed_page
        page_str = f"{page} (Doc Page: {printed})" if printed and str(printed) != str(page) else str(page)

        # Parent summary if available
        parent_ctx = ""
        if parent_chunk and parent_chunk.chunk_id != chunk.chunk_id:
            parent_words = parent_chunk.plain_text.split()
            if len(parent_words) > 40:
                summary_excerpt = " ".join(parent_words[:40]) + "..."
                parent_ctx = f"[Section Context: {summary_excerpt}] "

        title_slot = f"{doc_name} | {university} ({reporting_period}) | {heading} | Page {page_str}"
        chunk.contextualized_content = f"title: {title_slot} | text: {parent_ctx}{chunk.plain_text}"
        if chunk.metadata is None:
            chunk.metadata = {}
        chunk.metadata["parent_chunk_id"] = chunk.parent_chunk_id
        chunk.metadata["section_path"] = heading
        chunk.metadata["doc_title"] = doc_name
        chunk.metadata["page_no"] = page
        return chunk

    def contextualize_batch(
        self,
        child_chunks: List[AdaptiveChunk],
        parent_chunks: List[AdaptiveChunk],
        document_title: str = "",
        university: str = "Institution",
        reporting_period: str = "2024-25",
    ) -> List[AdaptiveChunk]:
        """Contextualizes all child chunks linking them to their corresponding parent chunk."""
        parent_map = {p.chunk_id: p for p in parent_chunks}

        for c in child_chunks:
            p_chunk = parent_map.get(c.parent_chunk_id) if c.parent_chunk_id else None
            self.contextualize_chunk(
                chunk=c,
                parent_chunk=p_chunk,
                document_title=document_title,
                university=university,
                reporting_period=reporting_period,
            )

        # Also contextualize parent chunks themselves
        for p in parent_chunks:
            self.contextualize_chunk(
                chunk=p,
                parent_chunk=None,
                document_title=document_title,
                university=university,
                reporting_period=reporting_period,
            )

        return child_chunks


class BoundedLateChunker:
    """
    True Bounded Late Chunking: Context-Preserving Embedding Stage (Section 19).
    Encodes full section window with transformer model, then pools token embeddings
    corresponding to each chunk span to produce context-sensitive chunk embeddings.
    Adheres strictly to configured GPU / CPU memory limits (bounded max tokens).
    """

    def __init__(self, config: Optional[ChunkingConfig] = None):
        self.config = config or ChunkingConfig()

    def pool_chunk_embeddings(
        self,
        parent_chunk: AdaptiveChunk,
        child_chunks: List[AdaptiveChunk],
        embed_model: Any = None,
    ) -> Dict[str, List[float]]:
        """
        Computes true late-chunked embeddings for child chunks over the parent window.
        - Assembles the parent context window with children.
        - Tokenizes once with return_offsets_mapping=True up to max_late_chunk_tokens.
        - Runs one forward pass through module[0] under torch.inference_mode().
        - Mean-pools token spans for each child chunk.
        - Passes through post-pooling SentenceTransformer modules + L2 normalization.
        - Falls back safely to standard contextualized single-chunk encoding if limits are exceeded.
        """
        results: Dict[str, List[float]] = {}
        if not child_chunks or not embed_model:
            return results

        actual_model = embed_model
        if hasattr(embed_model, "_get_embedding_model"):
            actual_model = embed_model._get_embedding_model() or embed_model
        elif hasattr(embed_model, "embed_model") and embed_model.embed_model is not None:
            actual_model = embed_model.embed_model

        if not hasattr(actual_model, "encode"):
            return results

        tokenizer = getattr(actual_model, "tokenizer", None)
        if tokenizer is None and hasattr(actual_model, "_modules") and "0" in actual_model._modules:
            tokenizer = getattr(actual_model._modules["0"], "tokenizer", None)

        if tokenizer is None:
            logger.info("Tokenizer not exposed on embed_model; falling back to contextualized single-chunk encoding.")
            return self._fallback_encode(child_chunks, actual_model)

        import torch
        import torch.nn.functional as F

        title_pfx = f"title: {parent_chunk.heading} | text: "
        child_spans: List[Tuple[AdaptiveChunk, int, int]] = []
        full_parts = [title_pfx]
        cur_pos = len(title_pfx)

        for idx, child in enumerate(child_chunks):
            c_text = child.plain_text.strip()
            if not c_text:
                continue
            if idx > 0:
                full_parts.append("\n\n")
                cur_pos += 2
            start_pos = cur_pos
            full_parts.append(c_text)
            cur_pos += len(c_text)
            end_pos = cur_pos
            child_spans.append((child, start_pos, end_pos))

        if not child_spans:
            return results

        full_text = "".join(full_parts)
        max_tokens = getattr(self.config, "max_late_chunk_tokens", 6144)

        try:
            device = getattr(actual_model, "device", "cuda" if torch.cuda.is_available() else "cpu")
            inputs = tokenizer(
                full_text,
                return_offsets_mapping=True,
                truncation=True,
                max_length=max_tokens,
                return_tensors="pt",
            ).to(device)

            offset_mapping = inputs.pop("offset_mapping")[0]
            seq_len = inputs["input_ids"].shape[1]

            if seq_len >= max_tokens:
                logger.info(
                    "Parent window exceeds max_late_chunk_tokens (%d); falling back to contextualized single-chunk encoding.",
                    max_tokens,
                )
                return self._fallback_encode(child_chunks, actual_model)

            transformer_module = actual_model[0] if hasattr(actual_model, "__getitem__") else None
            if transformer_module is None or not hasattr(transformer_module, "auto_model"):
                return self._fallback_encode(child_chunks, actual_model)

            with torch.inference_mode():
                out = transformer_module(inputs)
                token_embeddings = out["token_embeddings"]

                post_modules = []
                found_pooling = False
                for mod in actual_model:
                    if found_pooling:
                        post_modules.append(mod)
                    elif "pooling" in type(mod).__name__.lower():
                        found_pooling = True

                truncate_dim = getattr(self.config, "embedding_truncate_dim", None)

                for child, c_start, c_end in child_spans:
                    tok_indices = [
                        t_idx for t_idx, (s, e) in enumerate(offset_mapping)
                        if e > c_start and s < c_end and (e - s > 0)
                    ]
                    if not tok_indices:
                        emb = actual_model.encode([child.contextualized_content or child.plain_text], normalize_embeddings=True)
                        results[child.chunk_id] = emb[0].tolist() if hasattr(emb[0], "tolist") else list(emb[0])
                        continue

                    span_tokens = token_embeddings[0, tok_indices, :]
                    pooled = span_tokens.mean(dim=0, keepdim=True)
                    features = {"sentence_embedding": pooled}
                    for p_mod in post_modules:
                        features = p_mod(features)
                    final_tensor = features["sentence_embedding"]

                    if truncate_dim is not None and final_tensor.shape[-1] >= truncate_dim:
                        final_tensor = final_tensor[:, :truncate_dim]

                    final_tensor = F.normalize(final_tensor, p=2, dim=-1)
                    results[child.chunk_id] = final_tensor[0].cpu().float().tolist()

        except Exception as e:
            logger.info("Late chunking forward pass exception (%s); falling back to single-chunk encoding.", e)
            return self._fallback_encode(child_chunks, actual_model)

        return results

    def _fallback_encode(self, child_chunks: List[AdaptiveChunk], embed_model: Any) -> Dict[str, List[float]]:
        results: Dict[str, List[float]] = {}
        child_texts = [c.contextualized_content or c.plain_text for c in child_chunks]
        embeddings = embed_model.encode(child_texts, normalize_embeddings=True)
        for c, emb in zip(child_chunks, embeddings):
            results[c.chunk_id] = emb.tolist() if hasattr(emb, "tolist") else list(emb)
        return results
