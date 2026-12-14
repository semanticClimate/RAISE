"""
RAISE Infrastructure — Multi-Backend Provider Base Interfaces & Health Contracts
Defines standard contracts for LLMs, Embedding engines, and Rerankers.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple


@dataclass
class ProviderHealth:
    """Standardized health state contract according to Section 8 of runtime specification."""
    provider: str
    configured: bool
    credential_valid: bool
    endpoint_reachable: bool
    model_available: bool
    functional_test: bool
    status: str  # READY, NOT_CONFIGURED, INVALID_CONFIGURATION, AUTH_FAILED, ENDPOINT_UNREACHABLE, MODEL_UNAVAILABLE, RATE_LIMITED, QUOTA_EXHAUSTED, BILLING_RESTRICTED, UNKNOWN
    latency_ms: float = 0.0
    error_message: Optional[str] = None
    cost_mode: str = "CLOUD / USER ACCOUNT"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def extract_token_usage(response_data: Any) -> Dict[str, int]:
    """Normalize provider token usage payloads (OpenAI/vLLM, Gemini native, Ollama) into standard counts."""
    if not isinstance(response_data, dict):
        return {}
    usage = response_data.get("usage")
    if isinstance(usage, dict):
        prompt_t = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
        comp_t = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
        total_t = int(usage.get("total_tokens") or (prompt_t + comp_t))
        if prompt_t or comp_t or total_t:
            return {"prompt_tokens": prompt_t, "completion_tokens": comp_t, "total_tokens": total_t}
    gemini_meta = response_data.get("usageMetadata")
    if isinstance(gemini_meta, dict):
        prompt_t = int(gemini_meta.get("promptTokenCount") or 0)
        comp_t = int(gemini_meta.get("candidatesTokenCount") or gemini_meta.get("outputTokenCount") or 0)
        total_t = int(gemini_meta.get("totalTokenCount") or (prompt_t + comp_t))
        if prompt_t or comp_t or total_t:
            return {"prompt_tokens": prompt_t, "completion_tokens": comp_t, "total_tokens": total_t}
    if "prompt_eval_count" in response_data or "eval_count" in response_data:
        prompt_t = int(response_data.get("prompt_eval_count") or 0)
        comp_t = int(response_data.get("eval_count") or 0)
        if prompt_t or comp_t:
            return {"prompt_tokens": prompt_t, "completion_tokens": comp_t, "total_tokens": prompt_t + comp_t}
    return {}


class LLMProvider:
    """Base abstract provider interface for all local and cloud generative models."""

    name: str = "base"
    cost_mode: str = "CLOUD / USER ACCOUNT"

    def get_last_usage(self) -> Dict[str, int]:
        """Return token counts captured during the most recent completion, if reported by provider."""
        usage = getattr(self, "_last_usage", None)
        return dict(usage) if isinstance(usage, dict) else {}

    def complete(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        max_tokens: int = 1024,
        temperature: float = 0.1,
        **kwargs: Any,
    ) -> str:
        """Execute synchronous completion."""
        raise NotImplementedError

    async def complete_stream(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        max_tokens: int = 1024,
        temperature: float = 0.1,
        **kwargs: Any,
    ) -> AsyncGenerator[str, None]:
        """Execute streaming completion yielding chunks."""
        raise NotImplementedError
        yield ""

    def health_check(self, timeout: float = 5.0) -> ProviderHealth:
        """Perform non-destructive configuration, connectivity, and auth check."""
        raise NotImplementedError


class EmbeddingProvider:
    """Base abstract interface for embedding providers."""

    name: str = "base_embedding"
    dimension: int = 1024
    cost_mode: str = "LOCAL / NO EXTERNAL API BILLING"

    def embed(self, text: str) -> List[float]:
        """Embed single text string into vector."""
        raise NotImplementedError

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        """Embed batch of texts into vector list."""
        raise NotImplementedError


class RerankerProvider:
    """Base abstract interface for cross-encoder and neural rerankers."""

    name: str = "base_reranker"
    cost_mode: str = "LOCAL / NO EXTERNAL API BILLING"

    def rerank(self, query: str, documents: List[str], top_n: int = 5) -> List[Tuple[int, float]]:
        """
        Rerank candidate documents against query.
        Returns list of tuples: (original_index, relevance_score).
        """
        raise NotImplementedError
