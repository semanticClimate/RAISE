"""Tests for Phase 1 StageLedger runtime instrumentation and SCRUB_ENV helper."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.core.preflight import SCRUB_ENV, scrubbed_subprocess_env
from src.core.stage_ledger import LedgerInvariantError, StageLedger
from src.features.agent.workflow import AcademicGraphRAGWorkflow


def test_scrubbed_subprocess_env_removes_cloud_and_db_secrets(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "secret-gemini-123")
    monkeypatch.setenv("OPENAI_API_KEY", "secret-openai-456")
    monkeypatch.setenv("NEO4J_PASSWORD", "secret-neo4j")
    monkeypatch.setenv("RAISE_PUBLIC_FLAG", "visible")

    cleaned = scrubbed_subprocess_env({"CUSTOM_VAR": "abc"})
    assert "GEMINI_API_KEY" not in cleaned
    assert "OPENAI_API_KEY" not in cleaned
    assert "NEO4J_PASSWORD" not in cleaned
    assert cleaned["RAISE_PUBLIC_FLAG"] == "visible"
    assert cleaned["CUSTOM_VAR"] == "abc"
    assert "GEMINI_API_KEY" in SCRUB_ENV

    allowed = scrubbed_subprocess_env(allow_keys=["GEMINI_API_KEY"])
    assert allowed["GEMINI_API_KEY"] == "secret-gemini-123"
    assert "OPENAI_API_KEY" not in allowed


def test_stage_ledger_rejects_excessive_retries_and_duplicate_strict_stages() -> None:
    ledger = StageLedger(run_id="req_loop", pipeline_name="graphrag_query", max_retries_per_stage=2)
    ledger.record("query_intake", status="completed", attempts=1)
    ledger.record("fusion_and_response_synthesis", status="fell_back", attempts=3)

    with pytest.raises(LedgerInvariantError, match="exceeded retry budget"):
        ledger.assert_invariants(allow_duplicate_stages=True)


def test_workflow_attaches_stage_ledger_on_empty_workspace() -> None:
    rag_engine = MagicMock()
    rag_engine.get_active_documents.return_value = []
    rag_engine.list_documents.return_value = []
    rag_engine.session_manager = None

    workflow = AcademicGraphRAGWorkflow(rag_engine=rag_engine)
    result = workflow.run("Summarize the audit findings", active_docs=[], request_id="req_test_01")

    assert result["request_id"] == "req_test_01"
    ledger = result.get("stage_ledger") or result["telemetry"].get("stage_ledger")
    assert ledger is not None
    assert ledger["run_id"] == "req_test_01"
    assert ledger["pipeline_name"] == "graphrag_query"
    stage_names = [s["stage"] for s in ledger["stages"]]
    assert "query_intake" in stage_names
    assert any(s["metrics"].get("abstained") for s in ledger["stages"])
