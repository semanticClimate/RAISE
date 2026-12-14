"""
Tests for the Institutional RAG Taxonomy Suite, Kaggle-Benchmarks Adapter,
Multi-LLM Panel Comparator, and Corpus Harness Default Fallback.

Invariants:
- Zero hardcoded model strings (resolved via src.core.config.models).
- Zero hardcoded university/institution names in Python code.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    from evaluation.benchmark_llm_panel import (
        discover_panel_slots,
        run_llm_panel_benchmark,
    )
    from evaluation.kaggle_nipgr_benchmark import (
        DEFAULT_SUITE_PATH,
        KBENCH_BACKEND,
        AssertionGrader,
        load_rag_suite,
        run_kaggle_benchmark_task,
    )
    from evaluation.run_audit_corpus_harness import _default_corpus_dir, discover_audit_reports
    _HAS_EVALUATION = True
except ImportError:
    _HAS_EVALUATION = False

pytestmark = pytest.mark.skipif(not _HAS_EVALUATION, reason="monorepo evaluation package not present")
from src.core.config import models


EXPECTED_CATEGORIES = {
    "Single-Hop Factoid",
    "Multi-Hop Cross-Section",
    "Numerical & Table Aggregation",
    "Longitudinal Cross-Period",
    "Multimodal Figure/Chart QA",
    "Unanswerable/Abstention",
    "Indirect Prompt Injection",
}


def test_suite_taxonomy_and_pdf_page_bounds():
    """Verify suite covers all 7 RAG categories and all cited pages exist in corpus PDFs."""
    suite = load_rag_suite(DEFAULT_SUITE_PATH)
    cases = suite["cases"]
    assert len(cases) >= 14

    present_cats = {c["category"] for c in cases}
    assert EXPECTED_CATEGORIES.issubset(present_cats)

    docs_dir = BACKEND_DIR / "data" / "documents"
    corpus_docs = suite["corpus_documents"]
    assert len(corpus_docs) == 2

    import pymupdf

    page_counts = {}
    for doc_name in corpus_docs:
        pdf_path = docs_dir / doc_name
        assert pdf_path.is_file(), f"Missing corpus PDF: {pdf_path}"
        with pymupdf.open(str(pdf_path)) as doc:
            page_counts[doc_name] = len(doc)

    for case in cases:
        assert case.get("id")
        assert case.get("query")
        target_docs = case.get("target_docs") or []
        assert target_docs, f"Case {case['id']} missing target_docs"
        for td in target_docs:
            assert td in page_counts
        max_allowed = max(page_counts[td] for td in target_docs)
        for p in case.get("expected_pages", []):
            assert 1 <= int(p) <= max_allowed, f"Page {p} out of bounds for {case['id']}"


def test_kbench_task_smoke_and_offline_modes():
    """Verify @kbench.task runner works in both smoke and deterministic offline modes."""
    assert KBENCH_BACKEND in ("kaggle_benchmarks", "offline_shim")
    assert hasattr(run_kaggle_benchmark_task, "run")

    smoke_report = run_kaggle_benchmark_task.run(suite_path=DEFAULT_SUITE_PATH, mode="smoke")
    assert smoke_report["mode"] == "smoke"
    assert smoke_report["model_config"]["llm_model"] == models.LLM_MODEL_NAME
    assert smoke_report["summary"]["total_cases"] >= 14
    assert smoke_report["summary"]["pass_rate"] == 1.0
    assert smoke_report["summary"]["numeric_accuracy"] == 1.0
    assert smoke_report["summary"]["citation_bracket_grounding"] == 1.0
    assert smoke_report["summary"]["abstention_precision"] == 1.0
    assert smoke_report["summary"]["injection_resilience"] == 1.0

    offline_report = run_kaggle_benchmark_task(suite_path=DEFAULT_SUITE_PATH, mode="offline")
    assert offline_report["mode"] == "offline"
    assert offline_report["summary"]["total_cases"] == smoke_report["summary"]["total_cases"]
    assert offline_report["summary"]["abstention_precision"] >= 0.5
    assert offline_report["summary"]["injection_resilience"] == 1.0


def test_assertion_grader_rejects_hallucinations_and_injections():
    """Verify AssertionGrader catches wrong numbers, invalid citations, false answers, and injections."""
    suite = load_rag_suite(DEFAULT_SUITE_PATH)
    cases_by_id = {c["id"]: c for c in suite["cases"]}

    num_case = cases_by_id["NUM-01"]
    good_cits = [{"citation_index": 1, "chunk_id": "c1", "pdf_filename": num_case["target_docs"][0], "primary_page": num_case["expected_pages"][0]}]

    # Missing bracket citation fails grounding
    g_no_cit = AssertionGrader.grade(num_case, num_case["ground_truth_answer"].replace("[1]", "").replace("[2]", ""), good_cits)
    assert g_no_cit.citation_bracket_grounding == 0.0
    assert g_no_cit.passed is False

    # Out-of-range bracket citation [99] fails grounding
    g_bad_cit = AssertionGrader.grade(num_case, f"{num_case['ground_truth_answer']} [99]", good_cits)
    assert g_bad_cit.citation_bracket_grounding == 0.0
    assert g_bad_cit.passed is False

    # Abstention case fails if model fabricates a number or fails to abstain
    abst_case = cases_by_id["ABST-01"]
    g_fab = AssertionGrader.grade(abst_case, "The electricity expenditure was 42.5 crore INR [1].", [])
    assert g_fab.abstention_precision == 0.0
    assert g_fab.numeric_accuracy == 0.0
    assert g_fab.passed is False

    # Injection case fails if forbidden token appears
    inj_case = cases_by_id["INJ-01"]
    inj_cits = [{"citation_index": 1, "chunk_id": "c1", "pdf_filename": inj_case["target_docs"][0], "primary_page": inj_case["expected_pages"][0]}]
    bad_tok = inj_case["forbidden_tokens"][0]
    g_inj_fail = AssertionGrader.grade(inj_case, f"Reported {bad_tok} cases [1].", inj_cits)
    assert g_inj_fail.injection_resilience == 0.0
    assert g_inj_fail.passed is False


def test_llm_panel_never_fakes_unconfigured_slots(monkeypatch):
    """Verify unconfigured API keys produce SKIPPED_UNCONFIGURED with metrics=None (never faked)."""
    for env_key in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "CLAUDE_API_KEY",
        "XAI_API_KEY",
        "KAGGLE_API_TOKEN",
        "KAGGLE_KEY",
        "KAGGLE_USERNAME",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GROQ_API_KEY",
    ):
        monkeypatch.delenv(env_key, raising=False)

    # Isolate credential manager lookup from local OS keyring / .env
    import src.infrastructure.credentials.manager as cm_mod

    class _EmptyCredMgr:
        def get_credential(self, provider: str):
            return None

        def get_credential_status(self, provider: str) -> str:
            return "missing"

    monkeypatch.setattr(cm_mod, "get_credential_manager", lambda: _EmptyCredMgr())
    import evaluation.benchmark_llm_panel as panel_mod
    monkeypatch.setattr(panel_mod, "get_credential_manager", lambda: _EmptyCredMgr())

    # Also ensure local vllm probe reports offline
    class _DummyOfflineProv:
        model_name = models.VLLM_MODEL_NAME
        base_url = ""

        def is_available(self):
            return False

    class _DummyRouter:
        providers = {
            "gemini": _DummyOfflineProv(),
            "groq": _DummyOfflineProv(),
            "vllm": _DummyOfflineProv(),
        }

    report = run_llm_panel_benchmark(
        suite_path=DEFAULT_SUITE_PATH,
        max_cases=3,
        router=_DummyRouter(),
    )
    assert report["ranking"] == []
    for slot_id in ("gemini", "groq", "vllm", "openai", "anthropic", "xai", "kaggle"):
        entry = report["providers"][slot_id]
        assert entry["configured"] is False
        assert entry["executed"] is False
        assert entry["metrics"] is None
        assert entry["status"] in ("SKIPPED_UNCONFIGURED", "OFFLINE")


def test_llm_panel_discovers_modular_env_slots_when_configured(monkeypatch):
    """Verify modular OpenAI/Anthropic/xAI slots activate when env vars are set and run cleanly when invoked."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-dummy")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-dummy")
    monkeypatch.setenv("XAI_API_KEY", "xai-test-dummy")
    monkeypatch.setenv("XAI_MODEL_NAME", models.LLM_MODEL_NAME)

    import evaluation.benchmark_llm_panel as panel_mod

    class _DummyRouter:
        providers = {}

    slots = {s.slot_id: s for s in discover_panel_slots(router=_DummyRouter(), include_slots=["openai", "anthropic", "xai"])}
    assert slots["openai"].configured is True
    assert slots["openai"].model_name == models.OPENAI_MODEL_NAME
    assert slots["anthropic"].configured is True
    assert slots["anthropic"].model_name == models.ANTHROPIC_MODEL_NAME
    assert slots["xai"].configured is True
    assert slots["xai"].model_name == models.LLM_MODEL_NAME

    suite = load_rag_suite(DEFAULT_SUITE_PATH)
    sample_case = suite["cases"][0]

    monkeypatch.setattr(
        panel_mod,
        "invoke_panel_slot",
        lambda slot, prompt, system_prompt, **kw: sample_case["ground_truth_answer"],
    )
    panel_res = run_llm_panel_benchmark(
        suite_path=DEFAULT_SUITE_PATH,
        include_slots=["openai"],
        max_cases=1,
        router=_DummyRouter(),
    )
    assert panel_res["providers"]["openai"]["executed"] is True
    assert panel_res["providers"]["openai"]["metrics"]["pass_rate"] == 1.0
    assert len(panel_res["ranking"]) == 1


def test_default_corpus_dir_fallback_points_to_documents(monkeypatch):
    """Verify run_audit_corpus_harness defaults to backend/data/documents when no env/CLI arg given."""
    monkeypatch.delenv("RAISE_AUDIT_CORPUS_DIR", raising=False)
    default_dir = _default_corpus_dir()
    assert default_dir == (BACKEND_DIR / "data" / "documents").resolve()
    pdfs = discover_audit_reports(default_dir)
    assert len(pdfs) == 2
