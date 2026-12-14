"""Shared pytest cleanup hooks to release C++/PyTorch/Chroma handles cleanly before interpreter exit."""

from __future__ import annotations

import gc
import sys


def pytest_sessionfinish(session, exitstatus) -> None:
    """Release module-level C++/torch/Chroma singletons before Py_FinalizeEx to avoid Linux SIGABRT."""
    mod_ve = sys.modules.get("src.infrastructure.vector.mixins.embeddings_mixin")
    if mod_ve is not None and hasattr(mod_ve, "_EMBEDDING_MODEL_CACHE"):
        mod_ve._EMBEDDING_MODEL_CACHE.clear()

    mod_rr = sys.modules.get("src.retrieval.reranker")
    if mod_rr is not None and hasattr(mod_rr, "_CROSS_ENCODER_MODEL_CACHE"):
        mod_rr._CROSS_ENCODER_MODEL_CACHE.clear()

    mod_nli = sys.modules.get("src.features.evaluation.nli_verifier")
    if mod_nli is not None:
        mod_nli._CACHED_MODEL = None
        mod_nli._CACHED_TOKENIZER = None

    mod_ch = sys.modules.get("src.infrastructure.vector.chroma")
    if mod_ch is not None and hasattr(mod_ch, "_GLOBAL_CHROMA_CLIENTS"):
        mod_ch._GLOBAL_CHROMA_CLIENTS.clear()

    gc.collect()
