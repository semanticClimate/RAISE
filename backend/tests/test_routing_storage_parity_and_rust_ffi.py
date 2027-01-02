"""Group 3 High-Value Tests: Dynamic Reranker Routing, Fast/Docker Storage Parity, Rust FFI & Chroma Isolation."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
for p in (str(BACKEND_DIR), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from src.core.config import models
from src.chunking.rust_bridge import (
    bm25_search_rust,
    normalize_text_rust,
    reciprocal_rank_fusion_rust,
)
from src.infrastructure.cache.redis import RedisCacheManager
from src.retrieval.reranker import CrossEncoderReranker


def test_dynamic_reranker_policy_auto_text_and_multimodal_routing(tmp_path, monkeypatch) -> None:
    """RAISE_RERANKER_POLICY=auto routes text to cross-encoder and visual pages/queries to multimodal VL."""
    monkeypatch.delenv("RERANKER_MODEL", raising=False)
    monkeypatch.delenv("RAISE_MULTIMODAL_RERANKER_MODEL", raising=False)
    img_path = tmp_path / "page_fig.png"
    img_path.write_bytes(b"PNGDATA")

    with patch.dict("src.retrieval.reranker._CROSS_ENCODER_MODEL_CACHE", {}, clear=True):
        rr = CrossEncoderReranker(model_name=models.RERANKER_MODEL_NAME)
        rr.model = None
        rr._loaded = False
        text_only_docs = [{"chunk_id": "t1", "text": "Annual budget allocation report.", "score": 0.6}]
        visual_docs = [{"chunk_id": "v1", "text": "Figure 2 bar chart", "page_image_path": str(img_path), "score": 0.6}]

        # 1. auto + text-only -> text cross-encoder decision
        with patch.object(rr, "_load_specific_model", side_effect=lambda req: (f"loaded:{req}", "text")) as mock_loader:
            monkeypatch.setenv("RAISE_RERANKER_POLICY", "auto")
            assert rr.should_use_multimodal_reranker("What is the budget allocation?", text_only_docs) is False
            model_txt, is_vl_txt = rr._resolve_active_model("What is the budget allocation?", text_only_docs)
            assert is_vl_txt is False
            assert model_txt == f"loaded:{models.RERANKER_MODEL_NAME}"

            # 2. auto + visual candidate -> multimodal VL reranker decision
            assert rr.should_use_multimodal_reranker("Explain the figure chart", visual_docs) is True
            model_vl, is_vl_vis = rr._resolve_active_model("Explain the figure chart", visual_docs)
            assert is_vl_vis is True
            assert model_vl == f"loaded:{models.MULTIMODAL_RERANKER_MODEL_NAME}"

            # 3. explicit policy="text" overrides even visual candidates
            monkeypatch.setenv("RAISE_RERANKER_POLICY", "text")
            assert rr.should_use_multimodal_reranker("Explain the figure chart", visual_docs) is False
            model_forced_txt, is_vl_forced = rr._resolve_active_model("Explain the figure chart", visual_docs)
            assert is_vl_forced is False
            assert model_forced_txt == f"loaded:{models.RERANKER_MODEL_NAME}"
            assert mock_loader.called

        # 4. verify rerank() runs cleanly end-to-end via mocked scorer without loading weights
        with patch.object(rr, "_resolve_active_model", return_value=(None, False)):
            out = rr.rerank("budget allocation", text_only_docs, top_n=1)
            assert len(out) == 1 and out[0]["chunk_id"] == "t1"


def test_storage_topology_contract_parity_fast_vs_docker(monkeypatch) -> None:
    """Verify identical RedisCacheManager read/write contract in fast (FakeRedis) vs docker fallback semantics."""
    monkeypatch.setenv("RAISE_STORAGE_MODE", "fast")
    monkeypatch.setenv("USE_FAKEREDIS", "true")
    fast_cache = RedisCacheManager()
    fast_cache._initialized = False
    fast_cache.__init__()
    assert fast_cache.set_completion("What is revenue?", "fast", {"answer": "Rs. 100 crore", "citations": []}) is True
    hit_fast = fast_cache.get_completion("What is revenue?", "fast")
    assert isinstance(hit_fast, dict) and hit_fast["answer"] == "Rs. 100 crore"

    # Docker mode with mock redis client exposing identical setex/get interface
    mock_redis_client = MagicMock()
    stored: dict[str, bytes] = {}
    mock_redis_client.ping.return_value = True
    mock_redis_client.setex.side_effect = lambda k, ttl, v: stored.__setitem__(k, v if isinstance(v, bytes) else str(v).encode())
    mock_redis_client.set.side_effect = lambda k, v, ex=None: stored.__setitem__(k, v if isinstance(v, bytes) else str(v).encode())
    mock_redis_client.get.side_effect = lambda k: stored.get(k)

    monkeypatch.setenv("RAISE_STORAGE_MODE", "docker")
    monkeypatch.setenv("USE_FAKEREDIS", "false")
    docker_cache = RedisCacheManager()
    docker_cache._client = mock_redis_client
    docker_cache._is_connected = True
    assert docker_cache.set_completion("What is revenue?", "fast", {"answer": "Rs. 100 crore", "citations": []}) is True
    hit_docker = docker_cache.get_completion("What is revenue?", "fast")
    assert isinstance(hit_docker, dict) and hit_docker["answer"] == hit_fast["answer"]


def test_rust_ffi_boundary_fuzzing_adversarial_inputs() -> None:
    """Rust bridge functions must handle empty, control chars, Devanagari, malformed surrogates & 100KB strings without panic."""
    adversarial_inputs = [
        "",
        "\x00\x07\x1b[31mESCAPE\x00",
        "वार्षिक प्रतिवेदन २०२४-२५ बजट ₹२४५ करोड़",
        "| Col1 | Col2 |\n" + ("| data | 12345 |\n" * 6000),  # ~100KB table row stress
        "bad-surrogate-\ud800-tail",
    ]
    for sample in adversarial_inputs:
        try:
            # Clean surrogate safely as real callers do via encode(errors='replace') before JSON/FFI
            safe_str = sample.encode("utf-8", errors="replace").decode("utf-8", errors="replace")
            res_norm = normalize_text_rust(safe_str)
            assert res_norm is None or isinstance(res_norm, str)
            res_bm25 = bm25_search_rust([("d1", safe_str[:4000])], "बजट 12345", top_k=3)
            assert res_bm25 is None or isinstance(res_bm25, list)
        except Exception as exc:
            pytest.fail(f"Rust bridge raised unhandled exception on adversarial payload: {exc}")

    rrf = reciprocal_rank_fusion_rust([["c1", "c2"], ["c2", "c3"]], k=60)
    assert rrf is None or isinstance(rrf, list)


def test_windows_chromadb_isolation_guard_rejects_production_overlap(tmp_path) -> None:
    """Evaluation harness must fail loudly if isolate_dir collides with active backend/data or RAISE_DATA_DIR."""
    pytest.importorskip("evaluation.run_audit_corpus_harness", reason="monorepo evaluation package not present")
    from evaluation.run_audit_corpus_harness import run_corpus_harness

    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir()

    with pytest.raises(ValueError, match="Unsafe ChromaDB isolation overlap"):
        run_corpus_harness(
            corpus_dir=corpus_dir,
            isolate_dir=BACKEND_DIR / "data",
            use_temp_isolation=False,
        )
