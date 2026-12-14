"""Unit tests for Phase 5 untruncated evidence bundles and seeded sweep utilities."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    from evaluation.sweep_utils import (
        assert_sweep_ledger_invariants,
        execute_seeded_sweep,
        stream_order,
        write_untruncated_evidence_bundle,
    )
    _HAS_EVALUATION = True
except ImportError:
    _HAS_EVALUATION = False

pytestmark = pytest.mark.skipif(not _HAS_EVALUATION, reason="monorepo evaluation package not present")


def test_stream_order_and_untruncated_evidence_bundle(tmp_path) -> None:
    tasks = ["doc_a", "doc_b", "doc_c", "doc_d"]
    assert stream_order(tasks, seed=42) == stream_order(tasks, seed=42)

    long_chunk = "A" * 5000 + " unique_tail_marker"
    long_answer = "Answer body " + ("B" * 4000) + " [1]."
    bundle_dir = write_untruncated_evidence_bundle(
        tmp_path / "run_01",
        query="What is in the tail?",
        retrieved_chunks=[{"chunk_id": "c1", "pdf_filename": "report.pdf", "primary_page": 7, "text": long_chunk}],
        candidates={"base": long_answer, "A": "Alt answer [1]."},
        gate_report={"decision": "accept"},
        profile_diff={"domain": {"hops": {"from": 2, "to": 3}}},
    )

    assert "unique_tail_marker" in (bundle_dir / "retrieved_chunks.md").read_text(encoding="utf-8")
    assert long_answer in (bundle_dir / "candidates" / "base.md").read_text(encoding="utf-8")
    assert json.loads((bundle_dir / "gate_report.json").read_text(encoding="utf-8"))["decision"] == "accept"
    assert json.loads((bundle_dir / "profile_diff.json").read_text(encoding="utf-8"))["domain"]["hops"]["to"] == 3


def test_seeded_sweep_k1_parallel_vs_sequential_noise_floor_and_rp_assertions() -> None:
    def _worker(item: str, trial_idx: int):
        return {
            "task_id": item,
            "score": 0.9 if item == "t1" else 0.8,
            "proposer_steps": 1,
        }

    seq_res = execute_seeded_sweep(["t1", "t2", "t3"], _worker, mode="sequential", k=1, seed=42)
    par_res = execute_seeded_sweep(["t1", "t2", "t3"], _worker, mode="parallel", k=1, seed=42)
    assert seq_res["mean_best_score"] == par_res["mean_best_score"]

    k2_res = execute_seeded_sweep(["t1", "t2"], _worker, mode="sequential", k=2, seed=42)
    assert all(r["R_probe_count"] == 2 and r["P_proposer_steps"] >= 1 for r in k2_res["records"])

    with pytest.raises(AssertionError, match="R invariant"):
        assert_sweep_ledger_invariants([{"task_id": "bad", "R_probe_count": 1, "P_proposer_steps": 1}], k=2)
