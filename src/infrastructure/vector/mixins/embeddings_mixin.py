"""

ChromaDB Dense Vector Embeddings & Model Management Mixin

=========================================================

Manages embedding models (BGE-Large, BGE-M3, MiniLM, Qwen), local CUDA/CPU device assignment,

offline fallback vectors, embedding vector validation, and query instruction formatting.



Architectural Role & Guarantees:

--------------------------------

1. Supported Embedding Models:

   - `BAAI/bge-large-en-v1.5` (1024-dim, default SOTA academic dense representation)

   - `BAAI/bge-m3` (1024-dim, multilingual + multi-granularity)

   - `sentence-transformers/all-MiniLM-L6-v2` (384-dim, ultra-fast lightweight CPU benchmark model)

   - `Qwen/Qwen3-Embedding-4B` (4096-dim high-capacity instruction-tuned model)



2. Hardware Selection:

   - Auto-detects CUDA GPU availability with graceful fallback to CPU.

   - Respects `RAISE_EMBEDDING_DEVICE` environment variable override.



3. Asymmetric Query Prefixes:

   - BGE models require: `"Represent this sentence for searching relevant passages: {query}"`

   - E5 models require: `"query: {query}"`

   - Qwen models require: `"Instruct: Retrieve relevant academic passages for research question\nQuery: {query}"`

   - MiniLM requires no prefix.



4. Vector Integrity Validation (`validate_embedding_vector`):

   - Confirms length matches expected dimension (e.g. 1024).

   - Rejects NaN, Inf, nulls, and all-zero degenerate vectors.



How to Extend or Tune:

----------------------

- To add a new embedding model, register its HuggingFace identifier in `AVAILABLE_MODELS`.

- To update query instruction prompts, adjust `format_query_for_embedding()`.

"""



from __future__ import annotations

import os
import logging
import math
import warnings
from pathlib import Path
from typing import List, Optional, Dict, Tuple, Any
import threading

logger = logging.getLogger("raise.vector.embeddings")

from src.core.config import (
    models,
    AVAILABLE_EMBEDDING_MODELS,
    EMBEDDING_FALLBACKS_768,
    EMBEDDING_FALLBACKS_1024,
)

_EMBEDDING_MODEL_CACHE: Dict[Tuple[str, str], Any] = {}
_EMBEDDING_LOCK = threading.Lock()


class VectorEmbeddingsMixin:
    """Provides dense embedding computation, model loading, and vector validation."""

    AVAILABLE_MODELS = AVAILABLE_EMBEDDING_MODELS



    @property
    def dimension(self) -> int:
        """Returns embedding vector dimension, detected dynamically from model, MRL config, or defaults."""
        mrl_dim_env = os.getenv("RAISE_EMBEDDING_TRUNCATE_DIM")
        if mrl_dim_env:
            try:
                val = int(mrl_dim_env)
                if val in (128, 256, 512, 768):
                    return val
            except ValueError:
                pass

        if getattr(self, "embed_model", None) is not None:
            try:
                fn = getattr(self.embed_model, "get_embedding_dimension", getattr(self.embed_model, "get_sentence_embedding_dimension", None))
                if callable(fn):
                    dim = fn()
                    if dim and int(dim) > 0:
                        return int(dim)
                elif hasattr(self.embed_model, "dimension"):
                    return int(self.embed_model.dimension)
            except Exception:
                pass

        env_dim = os.getenv("EMBEDDING_DIMENSION")
        if env_dim:
            try:
                return int(env_dim)
            except ValueError:
                pass

        model_name = getattr(self, "model_key", "").lower()
        if "minilm" in model_name:
            return 384
        if models.EMBEDDING_MODEL_KEYWORD in model_name or models.GEMMA_KEYWORD in model_name or "bge-base" in model_name or "mpnet" in model_name:
            return 768
        if "qwen" in model_name and "4b" in model_name:
            return 4096
        return 1024



    def _get_embedding_model(self):

        """

        Thread-safe singleton loader for SentenceTransformer embedding model into target device.

        Guarantees exact singleton caching across all threads and instances.

        """

        if getattr(self, "embed_model", None) is not None:

            return self.embed_model



        with _EMBEDDING_LOCK:

            if getattr(self, "embed_model", None) is not None:
                return self.embed_model

            # 1. Initialize identifiers outside the try block to avoid UnboundLocalError
            model_id = getattr(self, "model_path", None) or os.getenv("EMBEDDING_MODEL", models.EMBEDDING_MODEL_NAME)
            raw_id = getattr(self, "AVAILABLE_MODELS", {}).get(model_id, model_id) if hasattr(self, "AVAILABLE_MODELS") else model_id
            resolved_id = str(raw_id)
            dev = "cpu"
            cache_key = None

            try:
                import torch
                try:
                    from sentence_transformers import SentenceTransformer
                except ImportError:
                    logger.warning("sentence_transformers missing from environment. Attempting dynamic self-healing install...")
                    try:
                        import sys
                        import subprocess
                        subprocess.run(
                            [sys.executable, "-m", "pip", "install", "sentence-transformers>=6.1.0", "transformers>=5.22.0"],
                            check=True,
                            timeout=180,
                            capture_output=True,
                        )
                        from sentence_transformers import SentenceTransformer
                    except Exception as _pip_e:
                        logger.error(f"Dynamic install of sentence-transformers failed: {_pip_e}")
                        raise
                from src.core.config import resolve_local_model_path

                cache_folder = os.getenv("HF_HOME", str(Path.home() / ".cache" / "huggingface" / "hub"))
                if getattr(self, "device_override", None):
                    dev = str(self.device_override).lower()
                else:
                    env_dev = os.getenv("EMBEDDING_DEVICE") or os.getenv("RAISE_EMBEDDING_DEVICE") or os.getenv("NEURAL_DEVICE")
                    dev = env_dev.lower() if env_dev else ("cuda" if torch.cuda.is_available() else "cpu")
                if dev in ("auto", "none", "", "default") or ("cuda" in dev and not torch.cuda.is_available()):
                    dev = "cuda" if torch.cuda.is_available() else "cpu"

                resolved_id = resolve_local_model_path(raw_id)
                is_embeddinggemma = (
                    models.EMBEDDING_MODEL_KEYWORD in str(raw_id).lower()
                    or models.GEMMA_KEYWORD in str(raw_id).lower()
                )
                enable_vision = os.getenv("RAISE_EMBEDDING_MULTIMODAL_VISION", "false").lower() in ("1", "true", "yes")
                embed_cfg = (
                    {"audio_config": None} if enable_vision else {"audio_config": None, "vision_config": None}
                ) if is_embeddinggemma else None
                mrl_dim_env = os.getenv("RAISE_EMBEDDING_TRUNCATE_DIM")
                truncate_dim = int(mrl_dim_env) if (mrl_dim_env and int(mrl_dim_env) in (128, 256, 512, 768)) else None

                cache_key = (str(resolved_id), str(dev), bool(enable_vision), truncate_dim)

                if cache_key in _EMBEDDING_MODEL_CACHE:
                    self.embed_model = _EMBEDDING_MODEL_CACHE[cache_key]
                    return self.embed_model

                token = os.getenv("HF_TOKEN") or os.getenv("HUGGINGFACE_TOKEN") or os.getenv("HUGGING_FACE_HUB_TOKEN")

                # google/embeddinggemma-2 exceeds dynamic range of float16 -> bfloat16 or float32 only!
                if is_embeddinggemma:
                    if torch.cuda.is_available() and torch.cuda.is_bf16_supported() and "cuda" in dev:
                        dtype_val = torch.bfloat16
                    else:
                        dtype_val = torch.float32
                else:
                    dtype_val = (
                        torch.bfloat16
                        if (torch.cuda.is_available() and torch.cuda.is_bf16_supported() and "cuda" in dev)
                        else (torch.float16 if (torch.cuda.is_available() and "cuda" in dev) else torch.float32)
                    )

                for local_only in (True, False):
                    try:
                        try:
                            self.embed_model = SentenceTransformer(
                                resolved_id,
                                cache_folder=cache_folder,
                                local_files_only=local_only,
                                device=dev,
                                token=token,
                                trust_remote_code=True,
                                config_kwargs=embed_cfg,
                                truncate_dim=truncate_dim,
                                model_kwargs={"dtype": dtype_val},
                            )
                        except TypeError:
                            self.embed_model = SentenceTransformer(
                                resolved_id,
                                cache_folder=cache_folder,
                                local_files_only=local_only,
                                device=dev,
                                token=token,
                                trust_remote_code=True,
                                config_kwargs=embed_cfg,
                                truncate_dim=truncate_dim,
                                model_kwargs={"torch_dtype": dtype_val},
                            )
                        if is_embeddinggemma:
                            try:
                                first_p = next(self.embed_model.parameters(), None)
                                if first_p is not None and first_p.dtype == torch.float16:
                                    self.embed_model = self.embed_model.to(dtype=dtype_val)
                            except Exception:
                                pass
                        break
                    except Exception:
                        if not local_only:
                            raise

                if self.embed_model is not None:
                    _EMBEDDING_MODEL_CACHE[cache_key] = self.embed_model

            except Exception as e:
                target_dim = getattr(self, "dimension", 768)
                raw_id_str = str(raw_id).lower() if raw_id else ""
                gemma_kw = str(models.GEMMA_KEYWORD).lower()
                if target_dim == 768 or gemma_kw in raw_id_str:
                    fallback_candidates = list(EMBEDDING_FALLBACKS_768)
                elif target_dim == 1024:
                    fallback_candidates = list(EMBEDDING_FALLBACKS_1024)
                else:
                    fallback_candidates = list(EMBEDDING_FALLBACKS_768)

                print(f"SentenceTransformer load error ({raw_id}): {e}. Attempting dimension-compatible fallback ({target_dim}-dim) to {fallback_candidates[0]}.")

                fallback_loaded = False
                for fb_id in fallback_candidates:
                    try:
                        from sentence_transformers import SentenceTransformer
                        self.embed_model = SentenceTransformer(fb_id, device=dev)
                        _EMBEDDING_MODEL_CACHE[(str(fb_id), str(dev))] = self.embed_model
                        if cache_key is not None:
                            _EMBEDDING_MODEL_CACHE[cache_key] = self.embed_model
                        if raw_id:
                            _EMBEDDING_MODEL_CACHE[(str(raw_id), str(dev))] = self.embed_model
                        fallback_loaded = True
                        print(f"Embedding fallback ({fb_id}) loaded successfully ({target_dim}-dim compatible with ChromaDB).")
                        break
                    except Exception as fb_err:
                        print(f"Fallback {fb_id} failed: {fb_err}")

                if not fallback_loaded:
                    try:
                        import torch
                        from transformers import AutoModel, AutoTokenizer
                        from src.core.config import resolve_local_model_path
                        res_model_id = resolve_local_model_path(raw_id)
                        token_hf = os.getenv("HF_TOKEN") or os.getenv("HUGGING_FACE_HUB_TOKEN")

                        tok = AutoTokenizer.from_pretrained(res_model_id, token=token_hf)
                        try:
                            mod = AutoModel.from_pretrained(res_model_id, token=token_hf, dtype=dtype_val).to(dev).eval()
                        except TypeError:
                            mod = AutoModel.from_pretrained(res_model_id, token=token_hf, torch_dtype=dtype_val).to(dev).eval()

                        class PureTransformersEmbeddingWrapper:
                            def __init__(self, tokenizer, model, device, truncate_dim=None):
                                self.tokenizer = tokenizer
                                self.model = model
                                self.device = device
                                self.truncate_dim = truncate_dim

                            def get_sentence_embedding_dimension(self) -> int:
                                if self.truncate_dim is not None:
                                    return self.truncate_dim
                                return getattr(self.model.config, "hidden_size", 768)

                            @property
                            def dimension(self) -> int:
                                return self.get_sentence_embedding_dimension()

                            def encode(self, texts, **kwargs):
                                if isinstance(texts, str):
                                    texts = [texts]
                                inputs = self.tokenizer(texts, padding=True, truncation=True, max_length=4096, return_tensors="pt").to(self.device)
                                with torch.inference_mode():
                                    outputs = self.model(**inputs)
                                    attention_mask = inputs["attention_mask"].unsqueeze(-1)
                                    token_embeddings = outputs[0]
                                    sum_embeddings = torch.sum(token_embeddings * attention_mask, dim=1)
                                    sum_mask = torch.clamp(attention_mask.sum(dim=1), min=1e-9)
                                    pooled = sum_embeddings / sum_mask
                                    if self.truncate_dim is not None and pooled.shape[-1] >= self.truncate_dim:
                                        pooled = pooled[:, :self.truncate_dim]
                                    normalized = torch.nn.functional.normalize(pooled, p=2, dim=1)
                                return normalized.cpu().numpy()

                        self.embed_model = PureTransformersEmbeddingWrapper(tok, mod, dev, truncate_dim=truncate_dim)
                        fallback_loaded = True
                        print(f"Embedding fallback: initialized pure transformers mean-pooling model on {dev}.")
                    except Exception as tf_err:
                        print(f"Pure transformers fallback failed: {tf_err}")
                        self.embed_model = None



        return getattr(self, "embed_model", None)



    def validate_embedding_vector(self, vec: List[float], expected_dim: Optional[int] = None) -> bool:

        """

        Validates embedding vector integrity:

          - Non-empty list/array of floats

          - Exact expected dimension match (e.g. 1024 or 384)

          - No NaN, Inf, or null values

          - Non-degenerate (not all zeros)

        """

        if not vec or not isinstance(vec, (list, tuple)):

            return False

        dim = expected_dim or self.dimension

        if len(vec) != dim:

            return False

        has_nonzero = False

        for val in vec:

            if val is None or math.isnan(val) or math.isinf(val):

                return False

            if abs(val) > 1e-9:

                has_nonzero = True

        return has_nonzero



    def compute_embeddings(
        self,
        texts: List[str],
        is_query: bool = False,
        task_type: str = "search",  # 'search' | 'qa' | 'fact_check' | 'similarity' | 'clustering'
    ) -> List[List[float]]:
        """
        Computes normalized dense vector embeddings under torch.inference_mode().
        Uses native task prompt templates for EmbeddingGemma-2 if available.
        Never falls back to random noise: raises on failure to protect database integrity.
        """
        if not texts:
            return []

        dim = self.dimension
        model = self._get_embedding_model()

        if model is None:
            raise RuntimeError(
                f"Embedding model '{getattr(self, 'model_key', 'embedding')}' is not available. "
                f"Please ensure 'sentence-transformers>=6.1.0' and 'transformers>=5.22.0' are installed in the active environment "
                f"(run: pip install 'sentence-transformers>=6.1.0' 'transformers>=5.22.0')."
            )

        import torch

        encode_kwargs: Dict[str, Any] = {
            "convert_to_numpy": True,
            "normalize_embeddings": True,
            "batch_size": 64,
            "show_progress_bar": False,
        }

        # Use native SentenceTransformers prompt templates for EmbeddingGemma-2 if registered
        prompts = getattr(model, "prompts", {}) or {}
        model_name = getattr(self, "model_key", str(models.EMBEDDING_MODEL_NAME)).lower()
        is_gemma = models.EMBEDDING_MODEL_KEYWORD in model_name or models.GEMMA_KEYWORD in model_name

        if is_gemma:
            if is_query:
                # Guard against double-prefixing: if any query already starts with "task:", do NOT pass prompt_name
                any_preformatted = any(isinstance(t, str) and t.strip().startswith("task:") for t in texts)
                if any_preformatted:
                    texts = [
                        t if (isinstance(t, str) and t.strip().startswith("task:"))
                        else self.format_query_for_embedding(t, task_type=task_type)
                        for t in texts
                    ]
                else:
                    task_prompt_candidates = {
                        "search": ("SearchQuery", "Retrieval-query", "query"),
                        "qa": ("QuestionAnswering", "SearchQuery", "Retrieval-query"),
                        "fact_check": ("FactChecking", "SearchQuery", "Retrieval-query"),
                        "similarity": ("SentenceSimilarity", "STS"),
                        "clustering": ("Clustering",),
                    }.get(task_type, ("SearchQuery", "Retrieval-query"))
                    chosen = next((p for p in task_prompt_candidates if p in prompts), None)
                    if chosen:
                        encode_kwargs["prompt_name"] = chosen
                    else:
                        texts = [self.format_query_for_embedding(t, task_type=task_type) for t in texts]
            else:
                # Normalize EVERY document per-item so mixed batches never lose prefixes
                texts = [
                    t if (isinstance(t, str) and t.startswith("title:") and "| text:" in t)
                    else f"title: none | text: {t}"
                    for t in texts
                ]
        else:
            if is_query and "Retrieval-query" in prompts:
                encode_kwargs["prompt_name"] = "Retrieval-query"
            elif (not is_query) and "Retrieval-document" in prompts:
                encode_kwargs["prompt_name"] = "Retrieval-document"

        with torch.inference_mode():
            embeddings = model.encode(texts, **encode_kwargs)

        vec_list = embeddings.tolist()

        if vec_list and all(self.validate_embedding_vector(v, dim) for v in vec_list):
            return vec_list

        raise ValueError("Generated embeddings failed dimension or NaN/zero validation.")

    def format_query_for_embedding(self, query: str, task_type: str = "search") -> str:
        """
        Applies asymmetric task instruction prefixes for modern SOTA retrieval models (EmbeddingGemma-2, BGE, E5, Qwen).
        Leaves SBERT (all-MiniLM-L6-v2) unmodified.
        """
        model_name = self.model_key.lower()
        if models.EMBEDDING_MODEL_KEYWORD in model_name or models.GEMMA_KEYWORD in model_name:
            prefix_map = {
                "search": "task: search result | query: ",
                "qa": "task: question answering | query: ",
                "fact_check": "task: fact checking | query: ",
                "similarity": "task: sentence similarity | query: ",
                "clustering": "task: clustering | query: ",
            }
            pfx = prefix_map.get(task_type, "task: search result | query: ")
            return query if query.startswith("task:") else f"{pfx}{query}"
        elif "bge" in model_name:
            return f"Represent this sentence for searching relevant passages: {query}"
        elif "e5" in model_name:
            return f"query: {query}"
        elif "qwen" in model_name:
            return f"Instruct: Retrieve relevant academic passages for research question\nQuery: {query}"
        return query

    def supports_vision_modality(self) -> bool:
        """Return True when the active embedding model supports image/multimodal inputs."""
        model = self._get_embedding_model()
        if model is None:
            return False
        modalities = getattr(model, "modalities", None)
        if isinstance(modalities, (list, tuple, set)):
            return "image" in modalities or "image+text" in modalities
        try:
            first_mod = model[0]
            mod_modalities = getattr(first_mod, "modalities", None)
            if isinstance(mod_modalities, (list, tuple, set)):
                return "image" in mod_modalities or "image+text" in mod_modalities
            cfg = getattr(getattr(first_mod, "auto_model", None), "config", None)
            if cfg is not None and getattr(cfg, "vision_config", None) is not None:
                return True
        except Exception:
            pass
        return False

    def encode_multimodal_item(
        self,
        text: Optional[str] = None,
        image_path: Optional[str | Path] = None,
        max_soft_tokens: int = 280,
    ) -> List[float]:
        """
        Encodes multimodal content (text + chart/figure image or pure image) into 768-dim vector.
        Passes images without text prefix; interleaves <|image|> when combined with text caption.
        Falls back gracefully to text-only embedding if active model does not support image modality.
        """
        model = self._get_embedding_model()
        if model is None:
            raise RuntimeError("Embedding model is unavailable for multimodal encoding.")

        import torch
        encode_input: Dict[str, Any] = {}
        processing_kwargs: Dict[str, Any] = {}
        enable_vision = os.getenv("RAISE_EMBEDDING_MULTIMODAL_VISION", "false").lower() in ("1", "true", "yes")

        if image_path:
            if not enable_vision:
                raise RuntimeError(
                    "Multimodal vision encoding is disabled. Set RAISE_EMBEDDING_MULTIMODAL_VISION=true in your environment to enable the vision encoder."
                )
            img_p = Path(image_path)
            if not img_p.exists() and not img_p.is_absolute():
                from src.core.config import DATA_DIR, PROCESSED_DIR
                for base in (PROCESSED_DIR, DATA_DIR):
                    cand = base / img_p
                    if cand.exists():
                        img_p = cand
                        break
            if not img_p.exists():
                raise FileNotFoundError(f"Multimodal image file does not exist: {image_path}")
            try:
                from PIL import Image
                img = Image.open(str(img_p)).convert("RGB")
            except Exception:
                img = str(img_p)
            encode_input["image"] = img
            processing_kwargs["image"] = {"max_soft_tokens": max_soft_tokens}

        raw_text_for_fallback = text.strip() if text else None
        if text:
            cleaned_text = raw_text_for_fallback
            if image_path:
                if "<|image|>" not in cleaned_text:
                    cleaned_text = f"{cleaned_text} <|image|>"
                encode_input["text"] = cleaned_text
            else:
                return self.compute_embeddings([cleaned_text], is_query=False)[0]
        elif not image_path:
            raise ValueError("Must provide at least text or image_path.")

        try:
            with torch.inference_mode():
                if hasattr(model, "encode"):
                    if processing_kwargs:
                        vec = model.encode([encode_input], normalize_embeddings=True, processing_kwargs=processing_kwargs)
                    else:
                        vec = model.encode([encode_input if isinstance(encode_input, dict) else (text or "")], normalize_embeddings=True)
                else:
                    raise RuntimeError("Underlying model wrapper does not support multimodal encode.")
        except (ValueError, TypeError) as enc_err:
            err_lower = str(enc_err).lower()
            if raw_text_for_fallback and (
                "modality" in err_lower
                or "not supported" in err_lower
                or "processing_kwargs" in err_lower
            ):
                logger.warning("Multimodal encoding unsupported by active model (%s); falling back to text embedding.", enc_err)
                return self.compute_embeddings([raw_text_for_fallback], is_query=False)[0]
            raise

        vec_list = vec[0].tolist() if hasattr(vec[0], "tolist") else list(vec[0])
        if self.validate_embedding_vector(vec_list, self.dimension):
            return vec_list
        raise ValueError("Generated multimodal embedding failed dimension or NaN/zero validation.")

    def compute_chunk_embeddings(
        self,
        documents: List[str],
        metadatas: Optional[List[Dict[str, Any]]] = None,
    ) -> List[List[float]]:
        """
        Computes embeddings for document chunks.
        When RAISE_EMBEDDING_MULTIMODAL_VISION=true and a chunk's metadata includes a valid
        `page_image_path`, encodes text + page image jointly via `encode_multimodal_item()`,
        falling back safely to batched text embeddings if vision encoding fails.
        """
        if not documents:
            return []

        enable_vision = os.getenv("RAISE_EMBEDDING_MULTIMODAL_VISION", "false").lower() in ("1", "true", "yes")
        if not enable_vision or not metadatas or len(metadatas) != len(documents):
            return self.compute_embeddings(documents, is_query=False)

        text_indices: List[int] = []
        results: List[Optional[List[float]]] = [None] * len(documents)

        for idx, (doc_text, meta) in enumerate(zip(documents, metadatas)):
            img_path = (meta or {}).get("page_image_path") if isinstance(meta, dict) else None
            if img_path and Path(str(img_path)).exists():
                try:
                    results[idx] = self.encode_multimodal_item(text=doc_text, image_path=img_path)
                    continue
                except Exception as exc:
                    logger.debug("Multimodal vision encode fallback to text for chunk %d: %s", idx, exc)
            text_indices.append(idx)

        if text_indices:
            text_batch = [documents[i] for i in text_indices]
            text_embs = self.compute_embeddings(text_batch, is_query=False)
            for out_i, orig_i in enumerate(text_indices):
                results[orig_i] = text_embs[out_i]

        return [r for r in results if r is not None]

