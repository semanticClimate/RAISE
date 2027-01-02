"""
RAISE Cross-Encoder Contextual Reranker Engine
==============================================
Component: `src.retrieval.reranker`
Architecture Layer: Retrieval / Cross-Attention Scoring & Multi-Query Max-Pooling

Overview:
---------
Performs high-precision cross-attention relevance scoring between incoming queries
(including decomposed sub-queries) and candidate text chunks.

Key Capabilities:
1. Lazy Singleton Model Loading:
   - Supports `BAAI/bge-reranker-large` (primary) and `cross-encoder/ms-marco-MiniLM-L-6-v2` (fallback).
   - Loads weights lazily into GPU/CPU memory once and caches across queries.
2. Context Window Extraction:
   - Scans text passages for query structural keywords (e.g. `balance sheet`, `schedule 3`, `table 4`)
     and semantic terms to center the 2,500-character CrossEncoder attention window on the densest information region.
3. Multi-Hop Subquery Max-Pooling:
   - Computes: `score(c) = max(CrossEncoder(Q_raw, c), max_i CrossEncoder(Q_sub_i, c))`
   - Prevents score dilution when candidate chunks answer an atomic leg of a complex decomposed question.
4. Institutional Boundary Enforcement:
   - Automatically prunes candidates from conflicting institutions before final ranking.
5. Prior Calibration Guardrails:
   - Preserves high-consensus Reciprocal Rank Fusion (RRF) candidates to maintain retrieval recall.
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import re
import math
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.retrieval.entity_filtering import filter_entity_mismatches
from src.core.config import models, AVAILABLE_RERANKER_MODELS, resolve_local_model_path

logger = logging.getLogger("raise.retrieval.reranker")

_CROSS_ENCODER_MODEL_CACHE: Dict[str, Any] = {}
_RERANKER_LOCK = threading.Lock()
_GLOBAL_FLASHRANKER: Optional[Any] = None

_VISUAL_QUERY_RE = re.compile(
    r"\b(figures?|figs?\.?|charts?|bar\s+charts?|pie\s+charts?|line\s+charts?|graphs?|plots?|diagrams?|images?|photos?|illustrations?|maps?|schematics?|visuals?|screenshots?|scanned|exhibits?|infographics?|panels?|dashboards?|readout)\b",
    re.IGNORECASE,
)
_TABLE_QUERY_RE = re.compile(
    r"\b(table|schedule|tabular|row|rows|column|columns|appendix|annexure|balance\s*sheet|income\s*(?:and|&)\s*expenditure)\b",
    re.IGNORECASE,
)


def _is_multimodal_vl_reranker(model_id_or_path: str) -> bool:
    """Detects Vision-Language multimodal rerankers (e.g. JinaVLForRanking / BGE-Visualized)."""
    low = str(model_id_or_path or "").lower()
    if models.MULTIMODAL_RERANKER_KEYWORD in low or "bge-visualized" in low:
        return True
    try:
        cfg_file = Path(model_id_or_path) / "config.json"
        if cfg_file.is_file():
            cfg = json.loads(cfg_file.read_text(encoding="utf-8", errors="ignore"))
            if "vision_config" in cfg or any("VL" in str(a) for a in cfg.get("architectures", [])):
                return True
    except Exception:
        pass
    return False


def _resolve_existing_image_path(cand: Any) -> Optional[str]:
    """Extracts an existing local page/figure image path from a candidate dict or Document."""
    raw_path = None
    if hasattr(cand, "metadata") and isinstance(cand.metadata, dict):
        raw_path = cand.metadata.get("page_image_path")
    elif isinstance(cand, dict):
        raw_path = cand.get("page_image_path") or (
            cand.get("metadata", {}).get("page_image_path") if isinstance(cand.get("metadata"), dict) else None
        )
    if not raw_path or not isinstance(raw_path, str):
        return None
    p = Path(raw_path.strip())
    if p.is_file():
        return str(p)
    if not p.is_absolute():
        from src.core.config import DATA_DIR, PROCESSED_DIR
        for base in (PROCESSED_DIR, DATA_DIR):
            cand_p = base / p
            if cand_p.is_file():
                return str(cand_p)
    return None


def _resolve_pdf_on_disk(pdf_filename: str, doc_id: str = "") -> Optional[Path]:
    """Locate a source PDF under configured DOCUMENTS_DIR without creating fake files."""
    from src.core.config import DATA_DIR, DOCUMENTS_DIR
    cand_names = [n for n in (pdf_filename, f"{doc_id}.pdf" if doc_id else "") if n]
    for base in (DOCUMENTS_DIR, DATA_DIR / "documents"):
        if not base.is_dir():
            continue
        for name in cand_names:
            p = base / Path(str(name)).name
            if p.is_file():
                return p
        # Normalized stem match (handles underscore/hyphen/space differences)
        norm_targets = {
            re.sub(r"[^a-z0-9]", "", Path(str(n)).stem.lower())
            for n in cand_names
            if Path(str(n)).stem
        }
        if norm_targets:
            for pdf_p in base.glob("*.pdf"):
                norm_p = re.sub(r"[^a-z0-9]", "", pdf_p.stem.lower())
                if norm_p in norm_targets or any(t in norm_p or norm_p in t for t in norm_targets if len(t) >= 6):
                    return pdf_p
    return None


def ensure_visual_page_images(
    candidates: List[Dict[str, Any]],
    query: str = "",
    policy: Optional[str] = None,
    max_render: int = 6,
) -> List[Dict[str, Any]]:
    """
    Ensure visual/chart/infographic/table candidate chunks have a valid `page_image_path`
    when the source PDF exists on disk and policy != 'text'.
    """
    pol = (policy or os.getenv("RAISE_RERANKER_POLICY", models.RERANKER_POLICY)).strip().lower()
    if pol == "text" or not candidates:
        return candidates

    is_visual_q = bool(_VISUAL_QUERY_RE.search(query or ""))
    is_table_q = bool(_TABLE_QUERY_RE.search(query or ""))

    from src.core.config import PAGE_IMAGES_DIR
    rendered_now = 0
    pdf_cache: Dict[str, Optional[Path]] = {}

    for cand in candidates:
        if not isinstance(cand, dict):
            continue
        existing = _resolve_existing_image_path(cand)
        if existing:
            cand["page_image_path"] = existing
            if isinstance(cand.get("metadata"), dict):
                cand["metadata"]["page_image_path"] = existing
            continue

        meta = cand.get("metadata") if isinstance(cand.get("metadata"), dict) else {}
        pdf_fn = str(cand.get("pdf_filename") or meta.get("pdf_filename") or "").strip()
        doc_id = str(cand.get("doc_id") or meta.get("doc_id") or meta.get("document_id") or "").strip()
        if not pdf_fn and not doc_id:
            continue

        txt = str(cand.get("plain_text") or cand.get("text") or "")
        has_vis_cue = (
            is_visual_q
            or bool(cand.get("has_visual_elements") or meta.get("has_visual_elements"))
            or bool(_VISUAL_QUERY_RE.search(txt))
            or len(txt.strip()) < 120
            or (is_table_q and is_table_candidate(cand))
        )
        if not has_vis_cue:
            continue

        raw_page = cand.get("primary_page") or meta.get("primary_page") or cand.get("page") or meta.get("page")
        if not raw_page or not str(raw_page).isdigit():
            cid = str(cand.get("chunk_id") or meta.get("chunk_id") or cand.get("id") or "")
            m_pg = re.search(r"_p0*(\d+)", cid)
            pno = int(m_pg.group(1)) if m_pg else 1
        else:
            pno = max(1, int(raw_page))

        cache_k = f"{pdf_fn}|{doc_id}"
        if cache_k not in pdf_cache:
            pdf_cache[cache_k] = _resolve_pdf_on_disk(pdf_fn, doc_id)
        pdf_path = pdf_cache[cache_k]
        if pdf_path is None:
            continue

        clean_doc_id = doc_id or re.sub(r"[^a-zA-Z0-9]", "_", pdf_path.stem)[:40]
        img_path = PAGE_IMAGES_DIR / clean_doc_id / f"p{pno:03d}.png"
        if not img_path.is_file():
            if rendered_now >= max_render:
                continue
            try:
                import pymupdf
                with pymupdf.open(str(pdf_path)) as pdf_doc:
                    if 1 <= pno <= len(pdf_doc):
                        page = pdf_doc[pno - 1]
                        has_pdf_vis = (
                            is_visual_q
                            or bool(page.get_images(full=False))
                            or len(page.get_drawings()) >= 12
                            or len(page.get_text("text").strip()) < 150
                        )
                        if not has_pdf_vis:
                            continue
                        img_path.parent.mkdir(parents=True, exist_ok=True)
                        pix = page.get_pixmap(dpi=180, alpha=False)
                        pix.save(str(img_path))
                        rendered_now += 1
            except Exception as exc:
                logger.debug("On-demand visual page render skipped (%s p.%d): %s", pdf_path.name, pno, exc)
                continue

        if img_path.is_file():
            img_str = str(img_path)
            cand["page_image_path"] = img_str
            cand["has_visual_elements"] = True
            if isinstance(cand.get("metadata"), dict):
                cand["metadata"]["page_image_path"] = img_str
                cand["metadata"]["has_visual_elements"] = True

    return candidates


def _normalize_score_output(raw_scores: Any) -> List[float]:
    """Normalizes scalar float or iterable model outputs into a clean List[float]."""
    if isinstance(raw_scores, (int, float)):
        return [float(raw_scores)]
    if hasattr(raw_scores, "tolist"):
        val = raw_scores.tolist()
        if isinstance(val, (int, float)):
            return [float(val)]
        return [float(s) for s in val]
    return [float(s) for s in raw_scores]


def _get_global_flashranker() -> Optional[Any]:
    global _GLOBAL_FLASHRANKER
    if _GLOBAL_FLASHRANKER is None:
        try:
            from flashrank import Ranker
            _GLOBAL_FLASHRANKER = Ranker()
        except Exception:
            _GLOBAL_FLASHRANKER = False
    return _GLOBAL_FLASHRANKER if _GLOBAL_FLASHRANKER is not False else None


def is_table_candidate(candidate: Dict[str, Any] | Any) -> bool:
    """Detects whether candidate contains tabular, markdown schedule, scientific data, or financial grid structure."""
    if hasattr(candidate, "page_content"):
        txt = str(candidate.page_content or "")
        meta = getattr(candidate, "metadata", {}) or {}
    else:
        txt = str(candidate.get("plain_text") or candidate.get("text") or "")
        meta = candidate.get("metadata") if isinstance(candidate.get("metadata"), dict) else candidate

    txt_lower = txt.lower()
    structural_keywords = (
        "balance sheet" in txt_lower
        or "income & expenditure" in txt_lower
        or "income and expenditure" in txt_lower
        or "schedule forming part" in txt_lower
        or "receipts and payments" in txt_lower
        or "corpus/capital fund" in txt_lower
        or "earmarked / endowment" in txt_lower
        or "establishment expenses" in txt_lower
        or "figure " in txt_lower
        or "fig. " in txt_lower
        or "appendix" in txt_lower
        or "exhibit" in txt_lower
        or "supplementary" in txt_lower
        or "dataset" in txt_lower
        or "benchmark" in txt_lower
        or "methodology" in txt_lower
        or "equation" in txt_lower
        or "theorem" in txt_lower
        or "algorithm" in txt_lower
    )

    pipe_numeric_rows = sum(
        1 for line in txt.splitlines()
        if " | " in line and re.search(r"\d", line)
    )
    return (
        "| --- |" in txt
        or "|:---" in txt
        or "| ---:" in txt
        or "### Extracted Table" in txt
        or pipe_numeric_rows >= 3
        or structural_keywords
        or bool(meta.get("has_table"))
        or bool(meta.get("is_table"))
        or int(meta.get("tables_count", 0) or 0) > 0
    )


def _remap_vl_state_dict(raw_sd: Dict[str, Any], target_state_keys: Sequence[str] | Any) -> Dict[str, Any]:
    """Remap Qwen2-VL checkpoint keys for transformers 5.x nested model.language_model layout."""
    if not any(k.startswith("model.language_model.") for k in target_state_keys):
        return raw_sd
    remapped_sd: Dict[str, Any] = {}
    for k, v in raw_sd.items():
        if k == "lm_head.weight":
            continue
        if k.startswith(("model.layers.", "model.embed_tokens.", "model.norm.")):
            remapped_sd["model.language_model." + k[len("model."):]] = v
        elif k.startswith("visual."):
            remapped_sd["model." + k] = v
        else:
            remapped_sd[k] = v
    return remapped_sd


class CrossEncoderReranker:
    """
    Cross-Encoder Contextual Reranking supporting BAAI/bge-reranker-large
    and cross-encoder/ms-marco-MiniLM-L-6-v2 with fallback token-level cross-attention heuristic scoring.
    Loads weights lazily on first rerank() call and caches as singleton in memory for instant reuse.
    """

    AVAILABLE_RERANKERS = AVAILABLE_RERANKER_MODELS
    LOW_CONFIDENCE_MARGIN_THRESHOLD: float = 0.08
    LOW_CONFIDENCE_SPREAD_THRESHOLD: float = 0.10
    LOW_CONFIDENCE_TOP1_THRESHOLD: float = 0.45

    def __init__(self, model_name: Optional[str] = None, device: Optional[str] = None):
        target_name = model_name or os.getenv("RERANKER_MODEL", models.RERANKER_MODEL_NAME)
        self.model_name = self.AVAILABLE_RERANKERS.get(target_name, target_name)
        self.device = device or os.getenv("RERANKER_DEVICE")
        self.model = _CROSS_ENCODER_MODEL_CACHE.get(self.model_name)
        self._loaded = self.model is not None
        self.active_model_name: str = self.model_name
        self.last_rerank_mode: str = "multimodal" if _is_multimodal_vl_reranker(self.model_name) else "text"
        self.vl_escalation_reason: Optional[str] = None

    def _resolve_target_device(self) -> str:
        import torch
        dev = self.device or os.getenv("RERANKER_DEVICE") or os.getenv("NEURAL_DEVICE")
        if dev:
            dev = str(dev).lower()
            if dev in ("auto", "none", "", "default"):
                return "cuda" if torch.cuda.is_available() else "cpu"
            if "cuda" in dev and not torch.cuda.is_available():
                logger.warning("CUDA requested for reranker (%s) but torch.cuda.is_available() is False. Using CPU.", self.model_name)
                return "cpu"
            return dev
        return "cuda" if torch.cuda.is_available() else "cpu"

    def _load_specific_model(self, requested_name: str) -> Tuple[Optional[Any], str]:
        """Thread-safe singleton loader supporting both CrossEncoder and Vision-Language AutoModel rerankers."""
        canonical = self.AVAILABLE_RERANKERS.get(requested_name, requested_name)
        if canonical in _CROSS_ENCODER_MODEL_CACHE:
            return _CROSS_ENCODER_MODEL_CACHE[canonical], canonical

        with _RERANKER_LOCK:
            if canonical in _CROSS_ENCODER_MODEL_CACHE:
                return _CROSS_ENCODER_MODEL_CACHE[canonical], canonical

            import torch
            dev = self._resolve_target_device()
            token = os.getenv("HF_TOKEN") or os.getenv("HUGGINGFACE_TOKEN") or os.getenv("HUGGING_FACE_HUB_TOKEN")
            target_model = resolve_local_model_path(canonical)
            if target_model in _CROSS_ENCODER_MODEL_CACHE:
                _CROSS_ENCODER_MODEL_CACHE[canonical] = _CROSS_ENCODER_MODEL_CACHE[target_model]
                return _CROSS_ENCODER_MODEL_CACHE[target_model], target_model

            target_dtype = (
                torch.bfloat16
                if ("cuda" in dev and torch.cuda.is_bf16_supported())
                else (torch.float16 if "cuda" in dev else torch.float32)
            )

            loaded_model = None
            if _is_multimodal_vl_reranker(target_model):
                from transformers import AutoConfig, AutoModel
                sf_path = Path(target_model) / "model.safetensors"
                if not sf_path.is_file() and not Path(target_model).is_dir():
                    try:
                        from huggingface_hub import hf_hub_download
                        sf_path = Path(hf_hub_download(repo_id=target_model, filename="model.safetensors", token=token))
                    except Exception as hub_dl_err:
                        logger.debug("HF Hub safetensors lookup skipped for %s (%s)", target_model, hub_dl_err)
                if sf_path.is_file():
                    try:
                        from safetensors.torch import load_file
                        cfg = AutoConfig.from_pretrained(target_model, trust_remote_code=True, token=token)
                        raw_sd = load_file(str(sf_path), device="cpu")
                        try:
                            loaded_model = AutoModel.from_config(cfg, trust_remote_code=True, dtype=target_dtype)
                        except TypeError:
                            loaded_model = AutoModel.from_config(cfg, trust_remote_code=True, torch_dtype=target_dtype)
                        remapped_sd = _remap_vl_state_dict(raw_sd, loaded_model.state_dict())
                        load_res = loaded_model.load_state_dict(remapped_sd, strict=False)
                        missing_keys = [k for k in getattr(load_res, "missing_keys", []) if k != "lm_head.weight"]
                        if missing_keys:
                            logger.warning("VL reranker (%s) missing %d keys after remap (first 3: %s)", target_model, len(missing_keys), missing_keys[:3])
                        del raw_sd, remapped_sd
                        loaded_model.name_or_path = target_model
                        loaded_model = loaded_model.to(dev)
                    except Exception as remap_err:
                        logger.debug("Direct safetensors VL load fallback (%s)", remap_err)
                        loaded_model = None

                if loaded_model is None:
                    try:
                        loaded_model = AutoModel.from_pretrained(
                            target_model,
                            trust_remote_code=True,
                            token=token,
                            dtype=target_dtype,
                        ).to(dev)
                    except TypeError:
                        loaded_model = AutoModel.from_pretrained(
                            target_model,
                            trust_remote_code=True,
                            token=token,
                            torch_dtype=target_dtype,
                        ).to(dev)
                if hasattr(loaded_model, "eval"):
                    loaded_model.eval()
            else:
                from sentence_transformers import CrossEncoder
                try:
                    loaded_model = CrossEncoder(
                        target_model,
                        device=dev,
                        token=token,
                        trust_remote_code=True,
                        model_kwargs={"dtype": target_dtype},
                    )
                except Exception:
                    try:
                        from transformers import AutoModel
                        loaded_model = AutoModel.from_pretrained(
                            target_model,
                            trust_remote_code=True,
                            token=token,
                            dtype=target_dtype,
                        ).to(dev)
                    except Exception:
                        loaded_model = CrossEncoder(
                            target_model,
                            device=dev,
                            token=token,
                            trust_remote_code=True,
                        )

            _CROSS_ENCODER_MODEL_CACHE[target_model] = loaded_model
            _CROSS_ENCODER_MODEL_CACHE[canonical] = loaded_model
            logger.info("Cross-Attention Reranker (%s) initialized successfully on %s.", target_model, dev)
            return loaded_model, target_model

    def _ensure_model_loaded(self):
        """Thread-safe lazy singleton loader for CrossEncoder / Jina Reranker."""
        if self.model is not None:
            return
        if self.model_name in _CROSS_ENCODER_MODEL_CACHE:
            self.model = _CROSS_ENCODER_MODEL_CACHE[self.model_name]
            self._loaded = True
            return
        if self._loaded and self.model is None:
            return
        self._loaded = True
        try:
            orig_requested_model = self.model_name
            try:
                loaded_model, target_model = self._load_specific_model(self.model_name)
                self.model = loaded_model
                self.model_name = target_model
                self.active_model_name = target_model
                _CROSS_ENCODER_MODEL_CACHE[orig_requested_model] = loaded_model
                _CROSS_ENCODER_MODEL_CACHE[models.RERANKER_MODEL_NAME] = loaded_model
                _CROSS_ENCODER_MODEL_CACHE["default"] = loaded_model
            except Exception as e:
                logger.warning("Could not load primary reranker (%s): %s. Attempting fallback.", self.model_name, e)
                try:
                    from sentence_transformers import CrossEncoder
                    dev = self._resolve_target_device()
                    token = os.getenv("HF_TOKEN") or os.getenv("HUGGINGFACE_TOKEN") or os.getenv("HUGGING_FACE_HUB_TOKEN")
                    fallback_name = models.RERANKER_FALLBACK_MODEL_NAME
                    if fallback_name in _CROSS_ENCODER_MODEL_CACHE:
                        self.model = _CROSS_ENCODER_MODEL_CACHE[fallback_name]
                        self.model_name = fallback_name
                    else:
                        loaded_model = CrossEncoder(
                            fallback_name,
                            device=dev,
                            token=token,
                        )
                        self.model = loaded_model
                        self.model_name = fallback_name
                        _CROSS_ENCODER_MODEL_CACHE[fallback_name] = loaded_model
                    _CROSS_ENCODER_MODEL_CACHE[orig_requested_model] = self.model
                    _CROSS_ENCODER_MODEL_CACHE["default"] = self.model
                    self.active_model_name = self.model_name
                    logger.info("CrossEncoder fallback reranker (%s) loaded.", fallback_name)
                except Exception as fe:
                    logger.warning("Could not load fallback reranker: %s. Using heuristic cross-scoring.", fe)
                    self.model = None
        except Exception as e:
            logger.warning("Reranker initialization exception: %s", e)
            self.model = None

    @staticmethod
    def _has_visual_elements_flag(candidate: Any) -> bool:
        """Returns True if candidate or its metadata marks visual elements."""
        if hasattr(candidate, "metadata") and isinstance(candidate.metadata, dict):
            return bool(candidate.metadata.get("has_visual_elements"))
        if isinstance(candidate, dict):
            meta = candidate.get("metadata") if isinstance(candidate.get("metadata"), dict) else {}
            return bool(candidate.get("has_visual_elements") or meta.get("has_visual_elements"))
        return False

    def _determine_escalation_reason(
        self,
        query: str,
        candidates: List[Dict[str, Any]],
        policy: Optional[str] = None,
        query_images: Optional[Sequence[str]] = None,
    ) -> Optional[str]:
        """Determines whether upfront VL reranking is required and returns the escalation reason."""
        pol = (policy or os.getenv("RAISE_RERANKER_POLICY", models.RERANKER_POLICY)).strip().lower()
        if pol == "text":
            return None
        if pol == "multimodal":
            return "policy_multimodal"

        # Auto policy:
        # (a) User attached query_images
        if query_images and any(str(img or "").strip() for img in query_images):
            return "query_images_attached"

        visual_cands = [c for c in candidates if _resolve_existing_image_path(c) is not None]
        if not visual_cands:
            return None

        # (b) Candidate chunks have existing page_image_path + visual/table cues
        if _VISUAL_QUERY_RE.search(query or ""):
            return "visual_query_with_page_images"
        if _TABLE_QUERY_RE.search(query or ""):
            return "table_cues_with_page_images"

        # Only escalate on passive visual metadata when top-ranked candidates are
        # genuinely chart/sparse-image pages (<150 chars) or explicit figure/chart pages.
        top_visual = [c for c in candidates[:3] if _resolve_existing_image_path(c) is not None]
        for c in top_visual:
            txt = (
                str(getattr(c, "page_content", "") or "")
                if hasattr(c, "page_content")
                else str(c.get("plain_text") or c.get("text") or "")
            )
            if self._has_visual_elements_flag(c) and (len(txt.strip()) < 150 or bool(_VISUAL_QUERY_RE.search(txt[:400]))):
                return "visual_elements_with_page_images"
        return None

    def should_use_multimodal_reranker(
        self,
        query: str,
        candidates: List[Dict[str, Any]],
        policy: Optional[str] = None,
        query_images: Optional[Sequence[str]] = None,
    ) -> bool:
        """Determines whether multimodal VL reranking should be used for the current query/candidates."""
        return (
            self._determine_escalation_reason(
                query=query,
                candidates=candidates,
                policy=policy,
                query_images=query_images,
            )
            is not None
        )

    def _resolve_active_model(
        self,
        query: str,
        candidates: List[Dict[str, Any]],
        policy: Optional[str] = None,
        query_images: Optional[Sequence[str]] = None,
    ) -> Tuple[Optional[Any], bool]:
        """Selects and lazily loads either the multimodal VL reranker or primary text reranker."""
        pol = (policy or os.getenv("RAISE_RERANKER_POLICY", models.RERANKER_POLICY)).strip().lower()
        reason = self._determine_escalation_reason(
            query=query,
            candidates=candidates,
            policy=pol,
            query_images=query_images,
        )
        if reason is not None:
            mm_target = os.getenv("RAISE_MULTIMODAL_RERANKER_MODEL", models.MULTIMODAL_RERANKER_MODEL_NAME)
            if _is_multimodal_vl_reranker(self.model_name) and self.model is not None:
                self.active_model_name = self.model_name
                self.last_rerank_mode = "multimodal"
                self.vl_escalation_reason = reason
                return self.model, True
            try:
                mm_model, mm_resolved = self._load_specific_model(mm_target)
                if mm_model is not None:
                    self.active_model_name = mm_resolved
                    self.last_rerank_mode = "multimodal"
                    self.vl_escalation_reason = reason
                    return mm_model, True
            except Exception as exc:
                logger.warning("Multimodal reranker (%s) unavailable (%s); falling back to %s.", mm_target, exc, self.model_name)

        if pol == "text" and _is_multimodal_vl_reranker(self.model_name):
            text_target = os.getenv("RERANKER_MODEL", models.RERANKER_MODEL_NAME)
            try:
                txt_model, txt_resolved = self._load_specific_model(text_target)
                if txt_model is not None:
                    self.active_model_name = txt_resolved
                    self.last_rerank_mode = "text"
                    self.vl_escalation_reason = None
                    return txt_model, False
            except Exception as exc:
                logger.warning("Text reranker (%s) unavailable under policy=text (%s).", text_target, exc)

        self._ensure_model_loaded()
        is_vl = _is_multimodal_vl_reranker(self.model_name) and pol != "text"
        self.active_model_name = self.model_name
        self.last_rerank_mode = "multimodal" if is_vl else "text"
        self.vl_escalation_reason = "configured_multimodal_model" if is_vl else None
        return self.model, is_vl

    @classmethod
    def _is_low_confidence_ambiguity(cls, prob_scores: List[float], top_n: int = 8) -> bool:
        """Detects low-confidence ambiguity from top-k score margin/spread or weak top-1 probability."""
        if not prob_scores:
            return False
        sorted_scores = sorted(prob_scores, reverse=True)
        if len(sorted_scores) == 1:
            return sorted_scores[0] < cls.LOW_CONFIDENCE_TOP1_THRESHOLD
        top1 = sorted_scores[0]
        if top1 >= 0.65:
            return False
        top2 = sorted_scores[1]
        k_idx = min(len(sorted_scores), max(2, top_n)) - 1
        topk_tail = sorted_scores[k_idx]
        margin = top1 - top2
        spread = top1 - topk_tail
        return (
            margin < cls.LOW_CONFIDENCE_MARGIN_THRESHOLD
            or spread < cls.LOW_CONFIDENCE_SPREAD_THRESHOLD
            or top1 < cls.LOW_CONFIDENCE_TOP1_THRESHOLD
        )

    def _score_pairs(
        self,
        active_model: Optional[Any],
        all_queries: List[str],
        all_pairs: List[Tuple[str, str]],
        pair_image_paths: List[Optional[str]],
        n_candidates: int,
    ) -> List[float]:
        """Scores (query, snippet/image) pairs via CrossEncoder, VL compute_score, or FlashRank/heuristic fallback."""
        all_scores: List[float] = []
        if active_model is not None:
            try:
                if hasattr(active_model, "predict"):
                    raw_scores = active_model.predict(all_pairs, batch_size=64, show_progress_bar=False)
                    cand_scores = _normalize_score_output(raw_scores)
                    if len(cand_scores) == len(all_pairs):
                        all_scores = cand_scores

                if not all_scores and hasattr(active_model, "compute_score"):
                    cs_sig = inspect.signature(active_model.compute_score)
                    supports_doc_type = "doc_type" in cs_sig.parameters and "query_type" in cs_sig.parameters
                    img_indices = [i for i, img_p in enumerate(pair_image_paths) if img_p]
                    txt_indices = [i for i, img_p in enumerate(pair_image_paths) if not img_p]

                    if supports_doc_type and img_indices:
                        merged = [0.0] * len(all_pairs)
                        try:
                            img_pairs = [(all_pairs[i][0], pair_image_paths[i]) for i in img_indices]
                            img_scores = _normalize_score_output(
                                active_model.compute_score(img_pairs, query_type="text", doc_type="image")
                            )
                            if len(img_scores) == len(img_indices):
                                for idx_pos, orig_i in enumerate(img_indices):
                                    merged[orig_i] = img_scores[idx_pos]
                            else:
                                txt_indices = list(range(len(all_pairs)))
                        except Exception as img_err:
                            logger.debug("Multimodal image scoring fallback to text (%s)", img_err)
                            txt_indices = list(range(len(all_pairs)))

                        if txt_indices:
                            txt_pairs = [[all_pairs[i][0], all_pairs[i][1]] for i in txt_indices]
                            txt_scores = _normalize_score_output(
                                active_model.compute_score(txt_pairs, query_type="text", doc_type="text")
                            )
                            if len(txt_scores) == len(txt_indices):
                                for idx_pos, orig_i in enumerate(txt_indices):
                                    merged[orig_i] = txt_scores[idx_pos]

                        # For image candidates that also carry rich OCR/table text (>= 80 chars),
                        # fuse image and text scores with max() so crisp text tables are never lost.
                        rich_img_indices = [
                            i for i in img_indices
                            if len(str(all_pairs[i][1] or "").strip()) >= 80
                        ]
                        if rich_img_indices:
                            try:
                                rich_txt_pairs = [[all_pairs[i][0], all_pairs[i][1]] for i in rich_img_indices]
                                rich_txt_scores = _normalize_score_output(
                                    active_model.compute_score(rich_txt_pairs, query_type="text", doc_type="text")
                                )
                                if len(rich_txt_scores) == len(rich_img_indices):
                                    for idx_pos, orig_i in enumerate(rich_img_indices):
                                        merged[orig_i] = max(merged[orig_i], rich_txt_scores[idx_pos])
                            except Exception:
                                pass
                        all_scores = merged
                    else:
                        pairs_list = [[p[0], p[1]] for p in all_pairs]
                        raw_scores = active_model.compute_score(pairs_list)
                        cand_scores = _normalize_score_output(raw_scores)
                        if len(cand_scores) == len(all_pairs):
                            all_scores = cand_scores

                if not all_scores and hasattr(active_model, "rerank"):
                    tmp_scores = []
                    for q in all_queries:
                        cand_texts = [p[1] for p in all_pairs if p[0] == q]
                        if cand_texts:
                            res = active_model.rerank(q, cand_texts, max_query_length=512, max_length=1024)
                            q_scores = [0.0] * len(cand_texts)
                            for r in res:
                                q_scores[int(r["index"])] = float(r["relevance_score"])
                            tmp_scores.extend(q_scores)
                        else:
                            tmp_scores.extend([0.0] * n_candidates)
                    if len(tmp_scores) == len(all_pairs):
                        all_scores = tmp_scores
            except Exception as score_err:
                logger.warning("Reranker scoring exception (%s); falling back to FlashRank/heuristic.", score_err)
                all_scores = []

        if len(all_scores) != len(all_pairs):
            all_scores = self._score_with_flashrank_or_heuristic(all_pairs)
        return all_scores

    async def arerank(
        self,
        query: str,
        candidates: List[Dict[str, Any]],
        text_key: str = "plain_text",
        top_n: int = 8,
        subqueries: Optional[List[str]] = None,
        query_images: Optional[Sequence[str]] = None,
        policy: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Asynchronously dispatches reranking to thread executor to keep event loop free."""
        import asyncio
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            None,
            lambda: self.rerank(
                query=query,
                candidates=candidates,
                text_key=text_key,
                top_n=top_n,
                subqueries=subqueries,
                query_images=query_images,
                policy=policy,
            ),
        )

    def rerank(
        self,
        query: str,
        candidates: List[Dict[str, Any]],
        text_key: str = "plain_text",
        top_n: int = 8,
        subqueries: Optional[List[str]] = None,
        query_images: Optional[Sequence[str]] = None,
        policy: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Computes query-candidate cross-attention relevance scores and filters peripheral neighbors.
        Supports multi-hop sub-query max-pooling:
        score(c) = max(CrossEncoder(Q_raw, c), max_i CrossEncoder(Q_sub_i, c))
        This eliminates score collapse for atomic multi-hop facts.
        """
        if not candidates:
            return []

        pol = (policy or os.getenv("RAISE_RERANKER_POLICY", models.RERANKER_POLICY)).strip().lower()
        if pol != "text":
            ensure_visual_page_images(candidates, query=query, policy=pol)
        active_model, use_multimodal = self._resolve_active_model(
            query,
            candidates,
            policy=pol,
            query_images=query_images,
        )

        all_queries = [query]
        if subqueries:
            for sq in subqueries:
                sq_clean = sq.strip()
                if sq_clean and sq_clean.lower() != query.strip().lower() and sq_clean not in all_queries:
                    all_queries.append(sq_clean)

        stop_words = {"what", "which", "where", "when", "that", "this", "from", "with", "have", "does", "about", "into", "the", "and", "for", "are", "was", "how", "who", "why"}
        structural_pattern = (
            r"(?:table\s*\d+(?:\.\d+)?|figure\s*\d+|fig\.\s*\d+|appendix\s*[a-z0-9]+|exhibit\s*[a-z0-9]+|"
            r"algorithm\s*\d+|schedule\s*\d+|section\s*\d+|equation\s*\d+|theorem\s*\d+|"
            r"supplementary|dataset|benchmark|methodology|"
            r"balance\s*sheet|income\s*(?:and|&)\s*expenditure|corpus|endowment|grants|signatories|establishment\s*expenses)"
        )
        global_structural_terms = re.findall(
            structural_pattern,
            query,
            re.IGNORECASE,
        )

        all_pairs: List[Tuple[str, str]] = []
        pair_image_paths: List[Optional[str]] = []
        cand_resolved_images = [_resolve_existing_image_path(c) for c in candidates]
        has_visual_candidates = any(p is not None for p in cand_resolved_images)

        for q in all_queries:
            q_structural = re.findall(
                structural_pattern,
                q,
                re.IGNORECASE,
            )
            q_words = [w for w in re.findall(r"\b[a-zA-Z0-9_\-]{3,}\b", q) if w.lower() not in stop_words]

            for c_idx, c in enumerate(candidates):
                if hasattr(c, "page_content"):
                    text = str(c.page_content or "")
                else:
                    text = str(c.get("enriched_text") or c.get(text_key) or c.get("text") or c.get("plain_text") or c.get("heading") or "")
                snippet = text[:3000]

                all_matches = []
                for qt in q_structural:
                    for m in re.finditer(re.escape(qt), text, re.IGNORECASE):
                        all_matches.append((m.start(), 5))
                for qw in q_words:
                    for m in re.finditer(r"\b" + re.escape(qw) + r"\b", text, re.IGNORECASE):
                        all_matches.append((m.start(), 1))

                if all_matches:
                    best_idx = all_matches[0][0]
                    best_score = -1
                    for idx, _ in all_matches:
                        window_score = sum(weight for m_pos, weight in all_matches if idx - 150 <= m_pos <= idx + 650)
                        if window_score > best_score:
                            best_score = window_score
                            best_idx = idx

                    start_idx = max(0, best_idx - 250)
                    snippet = text[start_idx : start_idx + 2500]

                all_pairs.append((q, snippet))
                pair_image_paths.append(cand_resolved_images[c_idx] if use_multimodal else None)

        n_candidates = len(candidates)
        all_scores = self._score_pairs(active_model, all_queries, all_pairs, pair_image_paths, n_candidates)

        # (c) Dynamic confidence-margin fallback in auto mode: if text scores show low-confidence ambiguity
        # and visual page candidates exist, escalate to the VL reranker.
        if pol != "text" and not use_multimodal and has_visual_candidates:
            prelim_probs: List[float] = []
            for idx in range(n_candidates):
                best_raw = max(all_scores[q_idx * n_candidates + idx] for q_idx in range(len(all_queries)))
                prob_val = (
                    1.0 / (1.0 + math.exp(-max(min(best_raw, 10.0), -10.0)))
                    if (best_raw < 0.0 or best_raw > 1.0)
                    else best_raw
                )
                prelim_probs.append(prob_val)
            if self._is_low_confidence_ambiguity(prelim_probs, top_n=top_n):
                mm_target = os.getenv("RAISE_MULTIMODAL_RERANKER_MODEL", models.MULTIMODAL_RERANKER_MODEL_NAME)
                try:
                    mm_model, mm_resolved = self._load_specific_model(mm_target)
                    if mm_model is not None:
                        mm_pair_images = [
                            cand_resolved_images[c_idx]
                            for _ in all_queries
                            for c_idx in range(n_candidates)
                        ]
                        mm_scores = self._score_pairs(mm_model, all_queries, all_pairs, mm_pair_images, n_candidates)
                        if len(mm_scores) == len(all_pairs):
                            all_scores = mm_scores
                            use_multimodal = True
                            self.active_model_name = mm_resolved
                            self.last_rerank_mode = "multimodal"
                            self.vl_escalation_reason = "low_confidence_score_margin"
                except Exception as exc:
                    logger.warning("Low-confidence VL escalation failed (%s); keeping text reranker scores.", exc)
        reranked = []
        for idx, c in enumerate(candidates):
            if hasattr(c, "page_content") and hasattr(c, "metadata"):
                entry = dict(c.metadata or {})
                entry["text"] = c.page_content
                entry["plain_text"] = c.page_content
                if "chunk_id" not in entry and "id" in entry:
                    entry["chunk_id"] = entry["id"]
            else:
                entry = dict(c)

            cand_raw = str(entry.get(text_key) or entry.get("text") or entry.get("plain_text") or entry.get("heading") or "")

            best_q_score = -999.0
            best_matched_q = query
            for q_idx, q_str in enumerate(all_queries):
                score_val = all_scores[q_idx * n_candidates + idx]
                if score_val > best_q_score:
                    best_q_score = score_val
                    best_matched_q = q_str

            # Normalize raw logit score to [0.0, 1.0] if model returned uncalibrated logits
            prob_score = (
                1.0 / (1.0 + math.exp(-max(min(best_q_score, 10.0), -10.0)))
                if (best_q_score < 0.0 or best_q_score > 1.0)
                else best_q_score
            )

            # Exact institutional role & modifier boost (e.g. 'nominees', 'appointed', 'positions', 'senate nominees')
            # Prevents generic large membership rosters from displacing targeted governance/administrative sections
            query_words = [w.lower() for w in re.findall(r"\b[a-zA-Z]{4,}\b", query) if w.lower() not in stop_words]
            target_keywords = [
                kw for kw in query_words
                if kw in {"nominee", "nominees", "appointed", "positions", "visitor", "governors",
                          "chairman", "chancellor", "director", "registrar", "scientific", "technical"}
            ]
            cand_lower = cand_raw.lower()
            if target_keywords:
                matched_kw = sum(1 for kw in target_keywords if kw in cand_lower)
                if matched_kw > 0:
                    prob_score = min(1.0, prob_score + 0.10 * (matched_kw / len(target_keywords)))

            # Convex monotonic table boost (preserves strict ordering in [0.0, 1.0])
            has_table_match = (
                any(re.search(re.escape(qt), cand_raw, re.IGNORECASE) for qt in global_structural_terms)
                or (is_table_candidate(entry) and bool(global_structural_terms))
            )
            calibrated_score = prob_score + (0.08 * (1.0 - prob_score) if has_table_match else 0.0)

            # Competing hyphenated sub-entity guard (e.g. PREFIX-TARGET in query vs PREFIX-OTHER in chunk header)
            q_hyphen_ents = [tok.upper() for tok in re.findall(r"\b[A-Z]{2,}(?:-[A-Z]{2,})+\b", query)]
            if q_hyphen_ents:
                full_norm = re.sub(r"([A-Za-z0-9])-\s+([A-Za-z0-9])", r"\1-\2", f"{entry.get('heading', '')} {cand_raw}").upper()
                has_target_ent = any(ent in full_norm for ent in q_hyphen_ents)
                if not has_target_ent:
                    lead_norm = full_norm[:400]
                    q_prefixes = {ent.split("-")[0] for ent in q_hyphen_ents}
                    lead_ents = re.findall(r"\b[A-Z]{2,}(?:-[A-Z]{2,})+\b", lead_norm)
                    if any(le.split("-")[0] in q_prefixes for le in lead_ents):
                        calibrated_score *= 0.45

            entry["cross_encoder_score"] = round(calibrated_score, 6)
            entry["raw_cross_encoder_score"] = round(prob_score, 6)
            entry["matched_subquery"] = best_matched_q
            reranked.append(entry)

        reranked = filter_entity_mismatches(query, reranked)
        reranked.sort(key=lambda x: x["cross_encoder_score"], reverse=True)

        if reranked:
            # All scores are now strictly calibrated in [0.0, 1.0]
            filtered_by_score = [c for c in reranked if c["cross_encoder_score"] >= 0.05]
            top_candidates = (filtered_by_score if filtered_by_score else reranked)[:top_n]

            top_rrf = sorted([c for c in reranked if c.get("rrf_rank", 99) <= 2], key=lambda x: x.get("rrf_rank", 99))
            protected_ids = {(rrf_c.get("chunk_id") or rrf_c.get("id")) for rrf_c in top_rrf}
            replace_idx = len(top_candidates) - 1
            for rrf_cand in top_rrf:
                cid = rrf_cand.get("chunk_id") or rrf_cand.get("id")
                if not any((tc.get("chunk_id") or tc.get("id")) == cid for tc in top_candidates):
                    if len(top_candidates) >= top_n:
                        while replace_idx >= 0 and (top_candidates[replace_idx].get("chunk_id") or top_candidates[replace_idx].get("id")) in protected_ids:
                            replace_idx -= 1
                        if replace_idx >= 0:
                            top_candidates[replace_idx] = rrf_cand
                            replace_idx -= 1
                    else:
                        top_candidates.append(rrf_cand)
        else:
            top_candidates = []

        expanded_results = []
        seen_ids = set()
        for cand in top_candidates:
            cid = cand.get("chunk_id") or cand.get("id") or (
                cand.get("metadata", {}).get("chunk_id") if isinstance(cand.get("metadata"), dict) else None
            )
            if not cid:
                cid = f"chk_anon_{len(seen_ids)}"
            if cid not in seen_ids:
                seen_ids.add(cid)
                expanded_results.append(cand)

        return expanded_results[:top_n]

    def _score_with_flashrank_or_heuristic(self, pairs: List[Tuple[str, str]]) -> List[float]:
        """
        Ultra-fast CPU transformer reranking using FlashRank (sub-query aware, zero-crash).
        Falls back to lexical cross-attention heuristic only if FlashRank is unavailable.
        """
        if not pairs:
            return []
        try:
            from flashrank import RerankRequest
            ranker = _get_global_flashranker()
            if ranker is not None:
                query_groups: Dict[str, List[Tuple[int, str]]] = {}
                for idx, (q, passage_text) in enumerate(pairs):
                    query_groups.setdefault(q, []).append((idx, passage_text))

                scores = [0.5] * len(pairs)
                for q_text, p_items in query_groups.items():
                    passages = [{"id": orig_idx, "text": txt} for orig_idx, txt in p_items]
                    req = RerankRequest(query=q_text, passages=passages)
                    results = ranker.rerank(req)
                    for item in results:
                        scores[item["id"]] = float(item["score"])
                return scores
        except Exception as e:
            logger.debug("FlashRank unavailable (%s); falling back to lexical heuristics.", e)

        all_scores = []
        for p_q, p_snip in pairs:
            all_scores.extend(self._heuristic_cross_attention_scores(p_q, [(p_q, p_snip)]))
        return all_scores

    def _heuristic_cross_attention_scores(
        self, query: str, pairs: List[Tuple[str, str]]
    ) -> List[float]:
        """High-precision lexical overlap & contextual co-occurrence fallback."""
        q_tokens = set(re.findall(r"\b[a-zA-Z0-9]{3,}\b", query.lower()))
        if not q_tokens:
            return [0.5] * len(pairs)

        scores = []
        for _, text in pairs:
            t_tokens = set(re.findall(r"\b[a-zA-Z0-9]{3,}\b", text.lower()))
            overlap = len(q_tokens.intersection(t_tokens))
            precision = overlap / len(q_tokens) if q_tokens else 0.0
            num_boost = 0.2 if re.search(r"\b(\d+|crore|lakh|inr|grant|patent)\b", text, re.IGNORECASE) else 0.0
            score = round(min(1.0, precision + num_boost), 4)
            scores.append(score)
        return scores


EvidenceReranker = CrossEncoderReranker


__all__ = ["CrossEncoderReranker", "EvidenceReranker", "is_table_candidate", "ensure_visual_page_images"]
