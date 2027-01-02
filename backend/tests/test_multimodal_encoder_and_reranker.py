"""
Multimodal Encoder (EmbeddingGemma-2 Vision) & Dynamic Multimodal Reranker (Jina-Reranker-M0) Tests
==================================================================================================
Verifies:
1. RAISE_DATA_DIR clean external database/storage path separation.
2. google/embeddinggemma-2 multimodal vision encoding (image + text -> 768-dim unit vector) & chunk routing.
3. AcademicPipelineIngestor visual page PNG extraction + ChromaDB metadata propagation + purge cleanup.
4. Cured JinaVLForRanking compute_score() handling (scalar float for len==1, text + image batch scoring).
5. Dynamic reranker switching (text reranker <-> multimodal VL reranker) under RAISE_RERANKER_POLICY.
6. System config & provenance endpoints exposing multimodal switches without hardcoding model names.
"""

from __future__ import annotations

import importlib
import math
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image, ImageDraw

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.core.config import models, resolve_local_model_path
from src.infrastructure.vector.chroma import LocalVectorEngine
from src.retrieval.reranker import (
    CrossEncoderReranker,
    _is_multimodal_vl_reranker,
    _normalize_score_output,
)


def _create_chart_png(path: Path) -> Path:
    img = Image.new("RGB", (480, 320), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([40, 80, 110, 240], fill=(30, 110, 210))
    draw.rectangle([150, 40, 220, 240], fill=(220, 70, 50))
    draw.rectangle([260, 140, 330, 240], fill=(40, 170, 90))
    draw.line([(30, 245), (420, 245)], fill=(0, 0, 0), width=3)
    img.save(str(path))
    return path


def test_raise_data_dir_isolates_all_database_paths(tmp_path, monkeypatch):
    """Verify RAISE_DATA_DIR routes DATA_DIR, PAGE_IMAGES_DIR, and VectorConfig outside backend/."""
    import src.core.config as cfg_mod

    ext_db = tmp_path / "database_volume"
    monkeypatch.setenv("RAISE_DATA_DIR", str(ext_db))
    monkeypatch.delenv("CHROMA_PERSIST_DIRECTORY", raising=False)
    try:
        reloaded = importlib.reload(cfg_mod)
        assert reloaded.DATA_DIR == ext_db.resolve()
        assert reloaded.PAGE_IMAGES_DIR == ext_db.resolve() / "processed" / "page_images"
        assert reloaded.PAGE_IMAGES_DIR.is_dir()
        vec_cfg = reloaded.VectorConfig()
        assert vec_cfg.persist_directory == ext_db.resolve() / ".chromadb_embeddinggemma_2"
    finally:
        monkeypatch.delenv("RAISE_DATA_DIR", raising=False)
        importlib.reload(cfg_mod)


def test_normalize_score_output_cures_scalar_and_iterables():
    """Verify _normalize_score_output handles scalar float returned by JinaVLForRanking on len==1."""
    assert _normalize_score_output(0.734) == [0.734]
    assert _normalize_score_output(1) == [1.0]
    assert _normalize_score_output([0.2, 0.8]) == [0.2, 0.8]


def test_multimodal_reranker_detection_and_dynamic_policy(tmp_path):
    """Verify VL reranker detection and policy switching across text, auto, and multimodal."""
    assert _is_multimodal_vl_reranker(models.MULTIMODAL_RERANKER_MODEL_NAME) is True
    assert _is_multimodal_vl_reranker(models.RERANKER_MODEL_NAME) is False

    img_file = _create_chart_png(tmp_path / "fig1.png")
    reranker = CrossEncoderReranker(model_name=models.RERANKER_MODEL_NAME)

    text_cand = [{"chunk_id": "c1", "text": "Executive governance summary."}]
    vis_cand = [{"chunk_id": "c2", "text": "Figure 1: Annual grant growth bar chart.", "page_image_path": str(img_file), "has_visual_elements": True}]

    assert reranker.should_use_multimodal_reranker("Who is the director?", text_cand, policy="auto") is False
    assert reranker.should_use_multimodal_reranker("What does Figure 1 chart show?", vis_cand, policy="auto") is True
    assert reranker.should_use_multimodal_reranker("What does Figure 1 chart show?", vis_cand, policy="text") is False
    assert reranker.should_use_multimodal_reranker("Who is the director?", text_cand, policy="multimodal") is True


def test_reranker_dynamic_switch_mixed_text_and_image_scoring(tmp_path, monkeypatch):
    """Verify CrossEncoderReranker dynamically switches to multimodal model and handles len==1 + image/text batches."""
    img_file = _create_chart_png(tmp_path / "chart_p1.png")
    mock_text_model = MagicMock()
    mock_text_model.predict.return_value = [0.61]

    class FakeVLModel:
        def compute_score(self, pairs, query_type="text", doc_type="text"):
            if len(pairs) == 1:
                # Replicate real JinaVLForRanking scalar return when batch has 1 item
                return 0.91 if doc_type == "image" else 0.42
            return [0.85 if doc_type == "image" else 0.35 for _ in pairs]

    fake_vl = FakeVLModel()
    reranker = CrossEncoderReranker(model_name=models.RERANKER_MODEL_NAME)
    reranker.model = mock_text_model

    with patch.object(reranker, "_load_specific_model", return_value=(fake_vl, models.MULTIMODAL_RERANKER_MODEL_NAME)):
        monkeypatch.setenv("RAISE_RERANKER_POLICY", "auto")

        # 1. Pure text query -> uses primary text reranker
        out_txt = reranker.rerank(
            "Summarize executive governance",
            [{"chunk_id": "t1", "text": "Governance overview text"}],
            top_n=2,
        )
        assert len(out_txt) == 1
        assert reranker.last_rerank_mode == "text"

        # 2. Visual query with 1 image candidate + 1 text candidate -> switches to multimodal VL reranker & handles scalar return
        out_mm = reranker.rerank(
            "What does Figure 1 chart show?",
            [
                {"chunk_id": "v1", "text": "Figure 1 revenue bar chart", "page_image_path": str(img_file), "has_visual_elements": True},
                {"chunk_id": "t2", "text": "Appendix prose notes"},
            ],
            top_n=2,
        )
        assert reranker.last_rerank_mode == "multimodal"
        assert reranker.active_model_name in {
            models.MULTIMODAL_RERANKER_MODEL_NAME,
            str(resolve_local_model_path(models.MULTIMODAL_RERANKER_MODEL_NAME)),
        }
        assert out_mm[0]["chunk_id"] == "v1"
        assert out_mm[0]["cross_encoder_score"] > out_mm[1]["cross_encoder_score"]


def test_live_jina_reranker_m0_if_cached_locally(tmp_path, monkeypatch):
    """Run live JinaVLForRanking inference when local weights exist (curing len==1 scalar & image+text)."""
    local_m0 = resolve_local_model_path(models.MULTIMODAL_RERANKER_MODEL_NAME)
    if not Path(local_m0).is_dir():
        pytest.skip("Local jina-reranker-m0 weights not cached on disk")

    monkeypatch.setenv("RAISE_RERANKER_POLICY", "auto")

    img_file = _create_chart_png(tmp_path / "live_chart.png")
    reranker = CrossEncoderReranker(model_name=models.MULTIMODAL_RERANKER_MODEL_NAME)
    candidates = [
        {"chunk_id": "img_1", "text": "Figure 1: Research grant bar chart", "page_image_path": str(img_file), "has_visual_elements": True},
        {"chunk_id": "txt_2", "text": "Figure 1 revenue bar chart summary: research grant funding increased across departments."},
    ]
    ranked = reranker.rerank("What does Figure 1 bar chart show?", candidates, top_n=2)
    assert len(ranked) == 2
    assert reranker.last_rerank_mode == "multimodal"
    assert all(0.0 <= c["cross_encoder_score"] <= 1.0 for c in ranked)
    assert ranked[0]["cross_encoder_score"] >= ranked[1]["cross_encoder_score"] > 0.15


def test_live_embeddinggemma2_multimodal_vision_encode_and_ingestion(tmp_path, monkeypatch):
    """Verify live google/embeddinggemma-2 vision encoding (768-dim) and PDF visual ingestion + purge."""
    import pymupdf

    local_gemma = resolve_local_model_path(models.EMBEDDING_MODEL_NAME)
    if not Path(local_gemma).is_dir():
        pytest.skip("Local embeddinggemma-2 weights not cached on disk")

    img_file = _create_chart_png(tmp_path / "embedded_fig.png")
    monkeypatch.setenv("RAISE_EMBEDDING_MULTIMODAL_VISION", "true")

    ve = LocalVectorEngine(persist_directory=tmp_path / "chroma_mm", collection_name="test_mm_collection")
    # Force fresh load with vision_config active
    ve.embed_model = None
    loaded_model = ve._get_embedding_model()
    if loaded_model is None or not ve.supports_vision_modality():
        pytest.skip("Loaded embedding model does not support image/vision modality (e.g. text-only fallback or missing torchvision)")
    vec = ve.encode_multimodal_item(
        text="Figure 1: Annual research funding chart across three departments.",
        image_path=img_file,
    )
    assert len(vec) == 768
    norm = math.sqrt(sum(x * x for x in vec))
    assert math.isclose(norm, 1.0, abs_tol=1e-2)

    # Create synthetic PDF with embedded chart image on Page 1
    pdf_path = tmp_path / "mm_visual_sample.pdf"
    doc = pymupdf.open()
    page1 = doc.new_page()
    page1.insert_textbox(
        pymupdf.Rect(50, 40, 540, 120),
        "Annual Visual Metrics Report\nFigure 1: Departmental Research Grant Allocation Chart.",
        fontsize=12,
    )
    page1.insert_image(pymupdf.Rect(50, 140, 420, 380), filename=str(img_file))
    doc.save(str(pdf_path))
    doc.close()

    from src.features.ingestion.pipeline import AcademicPipelineIngestor
    from src.core.config import CATALOGS_DIR

    ingestor = AcademicPipelineIngestor(download_dir=tmp_path, processed_dir=tmp_path / "processed")
    ingestor.vector_engine = ve
    ingestor.neo4j_db = MagicMock()
    ingestor.neo4j_db.ingest_graph_data.return_value = {"status": "mocked", "nodes": 1, "edges": 0}
    ingestor.postgres = MagicMock()

    try:
        rep = ingestor.process_pdf(pdf_path=pdf_path, engine="fast", full_potential=True)
        assert rep["chunks_count"] >= 1
        page_img_dir = tmp_path / "processed" / "page_images" / "mm_visual_sample"
        assert (page_img_dir / "p001.png").is_file()

        hits = ve.search("What does Figure 1 research grant chart show?", top_k=3, active_docs=["mm_visual_sample.pdf"])
        assert hits
        assert any(h.get("page_image_path") for h in hits)

        # Dynamically switch reranker to multimodal jina-reranker-m0 for the visual hits
        reranker = CrossEncoderReranker(model_name=models.RERANKER_MODEL_NAME)
        monkeypatch.setenv("RAISE_RERANKER_POLICY", "auto")
        ranked = reranker.rerank("What does Figure 1 research grant chart show?", hits, text_key="text", top_n=2)
        assert ranked
        assert reranker.last_rerank_mode == "multimodal"
        assert reranker.active_model_name in {
            models.MULTIMODAL_RERANKER_MODEL_NAME,
            str(resolve_local_model_path(models.MULTIMODAL_RERANKER_MODEL_NAME)),
        }
    finally:
        cat_okf = CATALOGS_DIR / "mm_visual_sample.okf.md"
        if cat_okf.exists():
            cat_okf.unlink()


def test_system_config_and_provenance_expose_multimodal_fields(tmp_path, monkeypatch):
    """Verify /api/system/config and /api/provenance expose multimodal switches and data_dir."""
    from fastapi.testclient import TestClient
    import src.features.system.config_service as cs
    from app import app

    test_env = tmp_path / ".env"
    test_root_env = tmp_path / "root.env"
    test_env.write_text("# test\n", encoding="utf-8")
    test_root_env.write_text("# test\n", encoding="utf-8")
    monkeypatch.setattr(cs, "ENV_FILE_PATH", test_env)
    monkeypatch.setattr(cs, "ROOT_ENV_FILE_PATH", test_root_env)

    client = TestClient(app)
    # Prime provenance cache in text mode first, then switch to multimodal and verify immediate invalidation
    client.post("/api/system/config", json={"reranker_policy": "text", "multimodal_vision_enabled": False})
    prov_text = client.get("/api/system/provenance").json()
    assert prov_text["reranker_policy"] == "text"

    post_res = client.post(
        "/api/system/config",
        json={
            "reranker_policy": "multimodal",
            "multimodal_vision_enabled": True,
            "multimodal_reranker_model": models.MULTIMODAL_RERANKER_MODEL_NAME,
        },
    )
    assert post_res.status_code == 200

    cfg = client.get("/api/system/config").json()
    assert cfg["reranker_policy"] == "multimodal"
    assert cfg["multimodal_vision_enabled"] is True
    assert cfg["multimodal_reranker_model"] == models.MULTIMODAL_RERANKER_MODEL_NAME
    assert "data_dir" in cfg

    prov = client.get("/api/system/provenance").json()
    assert prov["reranker_policy"] == "multimodal"
    assert prov["multimodal_vision_enabled"] == "true"
    assert prov["reranker_model"] == models.MULTIMODAL_RERANKER_MODEL_NAME


def test_auto_escalation_triggers_query_images_and_table_cues(tmp_path, monkeypatch):
    """Verify auto mode triggers (a) query_images and (b) table+page_image_path, while policy=text blocks escalation."""
    img_file = _create_chart_png(tmp_path / "table_page.png")
    mock_text_model = MagicMock()
    mock_text_model.predict.return_value = [0.81, 0.25]

    class FakeVLModel:
        def compute_score(self, pairs, query_type="text", doc_type="text"):
            if len(pairs) == 1:
                return 0.89 if doc_type == "image" else 0.31
            return [0.89 if doc_type == "image" else 0.31 for _ in pairs]

    fake_vl = FakeVLModel()
    reranker = CrossEncoderReranker(model_name=models.RERANKER_MODEL_NAME)
    reranker.model = mock_text_model

    monkeypatch.setenv("RAISE_RERANKER_POLICY", "auto")
    with patch.object(reranker, "_load_specific_model", return_value=(fake_vl, models.MULTIMODAL_RERANKER_MODEL_NAME)):
        # Pure text -> stays text mode, no escalation reason
        out_txt = reranker.rerank(
            "Summarize executive leadership",
            [
                {"chunk_id": "t1", "text": "Leadership and governance overview."},
                {"chunk_id": "t2", "text": "Campus infrastructure notes."},
            ],
            top_n=2,
        )
        assert len(out_txt) == 2
        assert reranker.last_rerank_mode == "text"
        assert reranker.active_model_name == models.RERANKER_MODEL_NAME
        assert reranker.vl_escalation_reason is None

        # Trigger (a): user attached query_images even on textual candidates
        out_qimg = reranker.rerank(
            "Compare these metrics",
            [
                {"chunk_id": "t1", "text": "Annual budget allocation summary."},
                {"chunk_id": "t2", "text": "Staff directory overview."},
            ],
            top_n=2,
            query_images=[str(img_file)],
        )
        assert len(out_qimg) == 2
        assert reranker.last_rerank_mode == "multimodal"
        assert reranker.active_model_name in {
            models.MULTIMODAL_RERANKER_MODEL_NAME,
            str(resolve_local_model_path(models.MULTIMODAL_RERANKER_MODEL_NAME)),
        }
        assert reranker.vl_escalation_reason == "query_images_attached"

        # Trigger (b): existing page_image_path + table cues (without explicit visual query words)
        out_tbl = reranker.rerank(
            "What values are in the annual schedule?",
            [
                {
                    "chunk_id": "tbl_1",
                    "text": "| Category | 2024 | 2025 |\n| --- | --- | --- |\n| Grants | 120 | 145 |\n| Patents | 14 | 19 |",
                    "page_image_path": str(img_file),
                    "has_table": True,
                },
                {"chunk_id": "txt_2", "text": "General acknowledgements section."},
            ],
            top_n=2,
        )
        assert reranker.last_rerank_mode == "multimodal"
        assert reranker.active_model_name in {
            models.MULTIMODAL_RERANKER_MODEL_NAME,
            str(resolve_local_model_path(models.MULTIMODAL_RERANKER_MODEL_NAME)),
        }
        assert reranker.vl_escalation_reason == "table_cues_with_page_images"
        assert out_tbl[0]["chunk_id"] == "tbl_1"

        # Policy=text overrides query_images & visual/table cues
        monkeypatch.setenv("RAISE_RERANKER_POLICY", "text")
        reranker.rerank(
            "What values are in the annual schedule?",
            [
                {"chunk_id": "tbl_1", "text": "Grants | 120 | 145", "page_image_path": str(img_file), "has_table": True},
                {"chunk_id": "txt_2", "text": "General acknowledgements section."},
            ],
            top_n=2,
            query_images=[str(img_file)],
        )
        assert reranker.last_rerank_mode == "text"
        assert reranker.active_model_name == models.RERANKER_MODEL_NAME
        assert reranker.vl_escalation_reason is None


def test_confidence_margin_fallback_escalates_only_on_ambiguity(tmp_path, monkeypatch):
    """Verify trigger (c): low-confidence text score margin/spread escalates to VL when visual pages exist."""
    img1 = _create_chart_png(tmp_path / "p1.png")
    img2 = _create_chart_png(tmp_path / "p2.png")

    class FakeVLModel:
        def compute_score(self, pairs, query_type="text", doc_type="text"):
            if doc_type == "image":
                return [0.35, 0.94][: len(pairs)]
            return [0.40 for _ in pairs]

    mock_text_model = MagicMock()
    reranker = CrossEncoderReranker(model_name=models.RERANKER_MODEL_NAME)
    reranker.model = mock_text_model
    monkeypatch.setenv("RAISE_RERANKER_POLICY", "auto")

    # Plain prose chunks with page_image_path (no visual/table cues upfront)
    cands = [
        {"chunk_id": "p1", "text": "Administrative overview and section notes.", "page_image_path": str(img1)},
        {"chunk_id": "p2", "text": "Annual research division highlights.", "page_image_path": str(img2)},
    ]

    with patch.object(reranker, "_load_specific_model", return_value=(FakeVLModel(), models.MULTIMODAL_RERANKER_MODEL_NAME)):
        # 1. High-confidence text margin -> stays in text mode
        mock_text_model.predict.return_value = [0.91, 0.24]
        out_clear = reranker.rerank("Summarize administrative overview", cands, top_n=2)
        assert reranker.last_rerank_mode == "text"
        assert reranker.active_model_name == models.RERANKER_MODEL_NAME
        assert reranker.vl_escalation_reason is None
        assert out_clear[0]["chunk_id"] == "p1"

        # 2. Low-confidence ambiguity (0.53 vs 0.50 -> margin 0.03 < 0.08) -> escalates to VL
        mock_text_model.predict.return_value = [0.53, 0.50]
        out_ambig = reranker.rerank("Summarize division highlights", cands, top_n=2)
        assert reranker.last_rerank_mode == "multimodal"
        assert reranker.active_model_name in {
            models.MULTIMODAL_RERANKER_MODEL_NAME,
            str(resolve_local_model_path(models.MULTIMODAL_RERANKER_MODEL_NAME)),
        }
        assert reranker.vl_escalation_reason == "low_confidence_score_margin"
        assert out_ambig[0]["chunk_id"] == "p2"

    # 3. If VL model fails to load during low-confidence fallback, retain text scores cleanly
    with patch.object(reranker, "_load_specific_model", side_effect=RuntimeError("VL offline")):
        mock_text_model.predict.return_value = [0.52, 0.49]
        out_fb = reranker.rerank("Summarize division highlights", cands, top_n=2)
        assert len(out_fb) == 2
        assert reranker.last_rerank_mode == "text"
        assert reranker.active_model_name == models.RERANKER_MODEL_NAME
        assert reranker.vl_escalation_reason is None


def test_multimodal_vision_synthesis_wiring_and_text_fallback(tmp_path, monkeypatch):
    """Verify synthesis_nodes wires page_image_path + query_images to vision provider and falls back cleanly."""
    from types import SimpleNamespace
    from src.features.agent.nodes.synthesis_nodes import SynthesisNodesMixin

    page_img = _create_chart_png(tmp_path / "page_3.png")
    query_img = _create_chart_png(tmp_path / "user_paste.png")

    class DummyReranker(CrossEncoderReranker):
        pass

    reranker = DummyReranker(model_name=models.RERANKER_MODEL_NAME)
    reranker.last_rerank_mode = "multimodal"
    reranker.active_model_name = models.MULTIMODAL_RERANKER_MODEL_NAME
    reranker.vl_escalation_reason = "visual_query_with_page_images"

    class FakeVisionProvider:
        name = "fake_vision"
        model_name = "vision-test-model"
        supports_vision = True

        def __init__(self):
            self.received_images = []

        def complete_multimodal(self, prompt, system_prompt=None, image_paths=None, max_tokens=1536, temperature=0.0):
            self.received_images = list(image_paths or [])
            return "Chart shows 145 grants in 2025 [1]."

    class FakeTextOnlyProvider:
        name = "groq"
        model_name = "text-only-test-model"
        supports_vision = False

    def _make_mixin(provider_obj):
        fake_router = MagicMock()
        fake_router.get_provider_for_task.return_value = provider_obj
        fake_router.fallback_chain = [provider_obj.name]
        fake_router.providers = {provider_obj.name: provider_obj}
        fake_router.disabled_providers = set()

        rag_engine = MagicMock()
        rag_engine.reasoning_memory = None
        rag_engine.llm_router = fake_router
        rag_engine.agent_router.reranker = reranker
        rag_engine.agent_router.analyze_query.side_effect = lambda q, active_docs=None, doc_filter=None: SimpleNamespace(
            retrieved_evidence={}
        )
        rag_engine.agent_router.execute_plan.side_effect = lambda plan, active_docs=None: SimpleNamespace(
            grounded_answer="Text draft grants figure [1].",
            traceability_score=0.92,
            verified_claims=[],
            citations=[
                {
                    "citation_index": 1,
                    "chunk_id": "c_vis",
                    "pdf_filename": "report.pdf",
                    "primary_page": 3,
                    "plain_text": "Figure 2: Grants chart.",
                }
            ],
            follow_up_inquiries=[],
            retrieved_evidence=plan.retrieved_evidence,
            answer_contract={},
            synthesis_metadata={"provider": "text_base", "model": "base"},
        )

        class Harness(SynthesisNodesMixin):
            def __init__(self, eng):
                self.rag_engine = eng
                self.quality_gate = None

        return Harness(rag_engine)

    state = {
        "query": "What does Figure 2 chart show?",
        "relevant_chunks": [
            {
                "chunk_id": "c_vis",
                "text": "Figure 2: Grants chart.",
                "pdf_filename": "report.pdf",
                "primary_page": 3,
                "page_image_path": str(page_img),
                "has_visual_elements": True,
            }
        ],
        "active_docs": ["report.pdf"],
        "mode": "fast",
        "query_images": [str(query_img)],
    }

    # 1. Vision-capable provider receives both query_images and top page_image_path
    vis_prov = FakeVisionProvider()
    out_vis = _make_mixin(vis_prov)._fusion_and_response_synthesis_node(state)
    assert len(vis_prov.received_images) == 2
    assert str(page_img) in vis_prov.received_images
    assert out_vis["synthesis_metadata"]["vision_synthesis_used"] is True
    assert "145 grants" in out_vis["grounded_answer"]
    assert out_vis["reranker_mode_used"] == "multimodal"
    assert out_vis["reranker_model_used"] == models.MULTIMODAL_RERANKER_MODEL_NAME
    assert out_vis["vl_escalation_reason"] == "visual_query_with_page_images"
    assert len(out_vis["visual_evidence_pages"]) == 1
    assert out_vis["visual_evidence_pages"][0]["page"] == 3

    # 2. Text-only provider cleanly falls back to text draft
    txt_prov = FakeTextOnlyProvider()
    out_txt = _make_mixin(txt_prov)._fusion_and_response_synthesis_node(state)
    assert out_txt["grounded_answer"] == "Text draft grants figure [1]."
    assert out_txt["synthesis_metadata"]["vision_synthesis_used"] is False
    assert out_txt["synthesis_metadata"]["vision_fallback_reason"] == "no_vision_capable_provider"
    assert len(out_txt["visual_evidence_pages"]) == 1


def test_api_chat_and_service_telemetry_fields(tmp_path):
    """Verify /api/chat and ChatService surface reranker_mode_used, reranker_model_used, vl_escalation_reason, visual_evidence_pages."""
    from fastapi.testclient import TestClient
    from app import app
    from src.api.dependencies import (
        get_chat_service,
        get_postgres_manager,
        get_rag_engine,
        get_redis_cache,
        get_session_memory,
    )
    from src.api.schemas import ChatResponse
    from src.features.chat.service import ChatService

    page_img = _create_chart_png(tmp_path / "p007.png")

    mock_rag = MagicMock()
    mock_rag.vector_engine.get_active_workspace_documents.return_value = ["annual_report.pdf"]
    mock_rag.vector_engine.compute_embeddings.return_value = [[0.1] * 8]
    mock_rag.agent_router.reranker.last_rerank_mode = "multimodal"
    mock_rag.agent_router.reranker.active_model_name = models.MULTIMODAL_RERANKER_MODEL_NAME
    mock_rag.agent_router.reranker.vl_escalation_reason = "low_confidence_score_margin"
    mock_rag.query_subgraph_graphrag.return_value = {
        "grounded_answer": "Total revenue reached 412 crore [1].",
        "answer": "Total revenue reached 412 crore [1].",
        "citations": [
            {
                "citation_index": 1,
                "chunk_id": "chk_7",
                "pdf_filename": "annual_report.pdf",
                "primary_page": 7,
                "plain_text": "Revenue table summary.",
            }
        ],
        "top_chunks": [
            {
                "chunk_id": "chk_7",
                "pdf_filename": "annual_report.pdf",
                "primary_page": 7,
                "page_image_path": str(page_img),
                "has_visual_elements": True,
                "text": "Revenue table summary.",
            }
        ],
        "verified_claims": [],
        "subgraph": {"nodes": [], "edges": []},
        "quality_gate_decision": "accept",
        "traceability_score": 0.96,
        "synthesis_metadata": {
            "provider": "gemini",
            "model": models.LLM_MODEL_NAME,
            "multimodal_active": True,
        },
    }

    mock_pg = MagicMock()
    mock_pg.list_documents.return_value = [{"filename": "annual_report.pdf"}]
    mock_pg.get_session_drawer.return_value = ["annual_report.pdf"]

    chat_svc = ChatService(rag_engine=mock_rag, postgres_manager=mock_pg, redis_cache=None, session_memory_manager=None)

    app.dependency_overrides[get_rag_engine] = lambda: mock_rag
    app.dependency_overrides[get_postgres_manager] = lambda: mock_pg
    app.dependency_overrides[get_redis_cache] = lambda: None
    app.dependency_overrides[get_session_memory] = lambda: None
    app.dependency_overrides[get_chat_service] = lambda: chat_svc

    try:
        client = TestClient(app)
        resp = client.post(
            "/api/chat",
            json={
                "query": "Summarize the revenue table",
                "active_docs": ["annual_report.pdf"],
                "session_id": "sess_mm_test",
                "stream": False,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        parsed = ChatResponse(**data)

        assert parsed.reranker_mode_used == "multimodal"
        assert parsed.reranker_model_used == models.MULTIMODAL_RERANKER_MODEL_NAME
        assert parsed.vl_escalation_reason == "low_confidence_score_margin"
        assert len(parsed.visual_evidence_pages) == 1
        assert parsed.visual_evidence_pages[0].pdf_filename == "annual_report.pdf"
        assert parsed.visual_evidence_pages[0].page == 7
        assert parsed.visual_evidence_pages[0].page_image_path == str(page_img)
        assert parsed.visual_evidence_pages[0].page_image_url == "/api/pdf/annual_report.pdf/pages/7/image"
        assert data["synthesis_metadata"]["reranker_mode_used"] == "multimodal"
        assert data["synthesis_metadata"]["reranker_model_used"] == models.MULTIMODAL_RERANKER_MODEL_NAME
        assert data["synthesis_metadata"]["vl_escalation_reason"] == "low_confidence_score_margin"
        assert data["multimodal_active"] is True

        # Pure text query telemetry check
        mock_rag.agent_router.reranker.last_rerank_mode = "text"
        mock_rag.agent_router.reranker.active_model_name = models.RERANKER_MODEL_NAME
        mock_rag.agent_router.reranker.vl_escalation_reason = None
        mock_rag.query_subgraph_graphrag.return_value = {
            "grounded_answer": "Director is Dr. A [1].",
            "citations": [{"citation_index": 1, "chunk_id": "chk_1", "pdf_filename": "annual_report.pdf", "primary_page": 1}],
            "top_chunks": [{"chunk_id": "chk_1", "pdf_filename": "annual_report.pdf", "primary_page": 1, "text": "Director text."}],
            "synthesis_metadata": {"multimodal_active": False},
        }
        resp_txt = client.post(
            "/api/chat",
            json={
                "query": "Who is the director?",
                "active_docs": ["annual_report.pdf"],
                "session_id": "sess_txt_test",
                "stream": False,
            },
        )
        assert resp_txt.status_code == 200
        txt_data = resp_txt.json()
        assert txt_data["reranker_mode_used"] == "text"
        assert txt_data["reranker_model_used"] == models.RERANKER_MODEL_NAME
        assert txt_data["vl_escalation_reason"] is None
        assert txt_data["visual_evidence_pages"] == []
    finally:
        app.dependency_overrides.clear()


def test_encode_multimodal_item_falls_back_to_text_on_unsupported_modality(tmp_path, monkeypatch):
    """Verify encode_multimodal_item falls back cleanly to text embedding when model rejects image+text modality."""
    img_file = _create_chart_png(tmp_path / "fallback_chart.png")
    monkeypatch.setenv("RAISE_EMBEDDING_MULTIMODAL_VISION", "true")

    ve = LocalVectorEngine(persist_directory=tmp_path / "chroma_fb", collection_name="test_fb_collection")

    class TextOnlyFallbackModel:
        modalities = ["text"]

        def get_sentence_embedding_dimension(self):
            return 768

        def encode(self, inputs, **kwargs):
            if isinstance(inputs, list) and inputs and isinstance(inputs[0], dict):
                raise ValueError("Modality 'image+text' is not supported by this model.")
            return [[0.1] * 768]

    ve.embed_model = TextOnlyFallbackModel()
    assert ve.supports_vision_modality() is False
    expected_vec = [0.25] + [0.0] * 767
    with patch.object(ve, "compute_embeddings", return_value=[expected_vec]) as mock_compute:
        out = ve.encode_multimodal_item(
            text="Figure 1: Research funding breakdown.",
            image_path=img_file,
        )
    mock_compute.assert_called_once_with(["Figure 1: Research funding breakdown."], is_query=False)
    assert out == expected_vec


def test_visual_query_plurals_and_on_demand_page_image_resolution(tmp_path, monkeypatch):
    """Verify plural/infographic/panel visual queries escalate and resolve missing PDF page PNGs on demand."""
    import pymupdf
    import src.core.config as cfg_mod
    from src.retrieval.reranker import ensure_visual_page_images

    docs_dir = tmp_path / "data" / "documents"
    imgs_dir = tmp_path / "data" / "processed" / "page_images"
    docs_dir.mkdir(parents=True, exist_ok=True)
    imgs_dir.mkdir(parents=True, exist_ok=True)

    pdf_path = docs_dir / "Sample_Visual_Report.pdf"
    pdf_doc = pymupdf.open()
    page = pdf_doc.new_page()
    page.insert_text((72, 72), "iBRIC Highlights Infographic\nBar Charts", fontsize=12)
    page.draw_rect(pymupdf.Rect(72, 110, 240, 220), color=(0, 0, 1), fill=(0.2, 0.5, 0.8))
    pdf_doc.save(str(pdf_path))
    pdf_doc.close()

    monkeypatch.setattr(cfg_mod, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(cfg_mod, "DOCUMENTS_DIR", docs_dir)
    monkeypatch.setattr(cfg_mod, "PAGE_IMAGES_DIR", imgs_dir)

    cand = {
        "chunk_id": "Sample_Visual_Report_p001_rec_0001",
        "text": "iBRIC Highlights",
        "metadata": {
            "chunk_id": "Sample_Visual_Report_p001_rec_0001",
            "pdf_filename": "Sample_Visual_Report.pdf",
            "doc_id": "Sample_Visual_Report",
            "primary_page": 1,
        },
    }
    ensure_visual_page_images([cand], query="Read the three 5-year bar charts and infographic panel", policy="auto")
    assert cand.get("page_image_path") and Path(cand["page_image_path"]).is_file()
    assert cand.get("has_visual_elements") is True

    reranker = CrossEncoderReranker(model_name=models.RERANKER_MODEL_NAME)
    assert reranker.should_use_multimodal_reranker("Read the three 5-year bar charts", [cand], policy="auto") is True
    assert reranker.should_use_multimodal_reranker("Read the infographic panels", [cand], policy="auto") is True

    # Pure prose biology query with a peripheral rank-4 prose+photo candidate must NOT falsely escalate
    prose_cands = [
        {"chunk_id": "p1", "text": "CaWIP2 maps major QTLs for lateral root development in chickpea."},
        {"chunk_id": "p2", "text": "RG-II dimerization regulates polar auxin transport."},
        {"chunk_id": "p3", "text": "CaMYB39 regulates flavonol biosynthesis in trichomes."},
        {
            "chunk_id": "p4",
            "text": " ".join(["Overview prose paragraph without chart keywords."] * 30),
            "page_image_path": cand["page_image_path"],
            "has_visual_elements": True,
        },
    ]
    assert reranker.should_use_multimodal_reranker("Explain how CaWIP2 connects QTL mapping to chickpea", prose_cands, policy="auto") is False


def test_vl_state_dict_remap_for_transformers_v5_and_legacy():
    """Verify Qwen2-VL checkpoint key remapping handles nested transformers 5.x and legacy layouts."""
    from src.retrieval.reranker import _remap_vl_state_dict

    raw_sd = {
        "lm_head.weight": "drop_me",
        "model.embed_tokens.weight": "tok",
        "model.layers.0.mlp.down_proj.weight": "layer0",
        "model.norm.weight": "norm",
        "visual.patch_embed.proj.weight": "vis",
        "score.weight": "score",
    }

    nested_keys = [
        "model.language_model.embed_tokens.weight",
        "model.language_model.layers.0.mlp.down_proj.weight",
        "model.language_model.norm.weight",
        "model.visual.patch_embed.proj.weight",
        "score.weight",
    ]
    remapped = _remap_vl_state_dict(raw_sd, nested_keys)
    assert "lm_head.weight" not in remapped
    assert remapped["model.language_model.embed_tokens.weight"] == "tok"
    assert remapped["model.language_model.layers.0.mlp.down_proj.weight"] == "layer0"
    assert remapped["model.language_model.norm.weight"] == "norm"
    assert remapped["model.visual.patch_embed.proj.weight"] == "vis"
    assert remapped["score.weight"] == "score"

    legacy_keys = ["model.layers.0.mlp.down_proj.weight", "visual.patch_embed.proj.weight"]
    assert _remap_vl_state_dict(raw_sd, legacy_keys) is raw_sd
