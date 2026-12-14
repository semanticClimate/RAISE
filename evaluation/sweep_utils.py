"""
RAISE Evaluation Trajectory Bundles & Seeded Sweep Utilities
============================================================
Provides untruncated per-run evidence bundle serialization, deterministic
seeded task ordering, and R/P sweep ledger invariant verification.
"""

from __future__ import annotations

import json
import random
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, TypeVar

T = TypeVar("T")


def stream_order(tasks: Sequence[T], seed: int = 42) -> List[T]:
    """Deterministically order tasks using a fixed PRNG seed."""
    ordered = list(tasks)
    rng = random.Random(int(seed))
    rng.shuffle(ordered)
    return ordered


def write_untruncated_evidence_bundle(
    run_dir: Path | str,
    *,
    query: str,
    retrieved_chunks: Sequence[Dict[str, Any]],
    candidates: Optional[Dict[str, str]] = None,
    gate_report: Optional[Dict[str, Any]] = None,
    profile_diff: Optional[Dict[str, Any]] = None,
) -> Path:
    """
    Write full, untruncated per-run evaluation artifacts for offline inspection:
      - query.md
      - retrieved_chunks.md
      - candidates/<label>.md
      - gate_report.json
      - profile_diff.json
    """
    root = Path(run_dir).resolve()
    cand_dir = root / "candidates"
    cand_dir.mkdir(parents=True, exist_ok=True)

    (root / "query.md").write_text(f"# Evaluation Query\n\n{query}\n", encoding="utf-8")

    chunk_lines: List[str] = ["# Retrieved Chunks (Untruncated)\n"]
    for idx, ch in enumerate(retrieved_chunks, 1):
        meta = ch.get("metadata", {}) if isinstance(ch, dict) else {}
        pdf = ch.get("pdf_filename") or meta.get("pdf_filename") or "unknown"
        page = ch.get("primary_page") or meta.get("primary_page") or "?"
        cid = ch.get("chunk_id") or meta.get("chunk_id") or f"chunk_{idx}"
        body = str(ch.get("plain_text") or ch.get("text") or "")
        chunk_lines.append(f"## [{idx}] {cid} ({pdf}, p.{page})\n\n{body}\n")
    (root / "retrieved_chunks.md").write_text("\n".join(chunk_lines), encoding="utf-8")

    for label, ans_text in (candidates or {}).items():
        safe_label = "".join(c if (c.isalnum() or c in "-_") else "_" for c in str(label))
        (cand_dir / f"{safe_label}.md").write_text(f"# Candidate {label}\n\n{ans_text}\n", encoding="utf-8")

    (root / "gate_report.json").write_text(
        json.dumps(gate_report or {}, indent=2),
        encoding="utf-8",
    )
    (root / "profile_diff.json").write_text(
        json.dumps(profile_diff or {}, indent=2),
        encoding="utf-8",
    )
    return root


def assert_sweep_ledger_invariants(
    sweep_records: Sequence[Dict[str, Any]],
    *,
    k: int,
) -> None:
    """
    Verify R (probe count) == k and P (proposer step count) >= 1 per evaluated task.
    Raises AssertionError loudly on invariant violations.
    """
    if not (1 <= int(k) <= 3):
        raise ValueError(f"Sweep k must lie in [1, 3], got {k}.")
    for rec in sweep_records:
        tid = rec.get("task_id", "unknown")
        r_cnt = int(rec.get("R_probe_count", 0))
        p_cnt = int(rec.get("P_proposer_steps", 0))
        if r_cnt != int(k):
            raise AssertionError(f"Task '{tid}' violated R invariant: expected {k}, got {r_cnt}.")
        if p_cnt < 1:
            raise AssertionError(f"Task '{tid}' violated P invariant: expected >= 1, got {p_cnt}.")


def execute_seeded_sweep(
    tasks: Sequence[T],
    worker_fn: Callable[[T, int], Dict[str, Any]],
    *,
    mode: str = "sequential",
    k: int = 1,
    seed: int = 42,
    max_workers: int = 2,
) -> Dict[str, Any]:
    """
    Execute a seeded sweep over tasks for k in [1..3] in 'sequential' or 'parallel' mode,
    enforcing R/P ledger assertions and recording deterministic task ordering.
    """
    if mode not in ("sequential", "parallel"):
        raise ValueError(f"Sweep mode must be 'sequential' or 'parallel', got '{mode}'.")
    if not (1 <= int(k) <= 3):
        raise ValueError(f"Sweep k must lie in [1, 3], got {k}.")

    ordered_tasks = stream_order(tasks, seed=seed)
    records: List[Dict[str, Any]] = []

    def _run_task_k(item: T) -> Dict[str, Any]:
        probes = [worker_fn(item, trial_idx) for trial_idx in range(1, int(k) + 1)]
        best = max(probes, key=lambda r: float(r.get("score", 0.0)))
        return {
            "task_id": best.get("task_id", str(item)),
            "R_probe_count": len(probes),
            "P_proposer_steps": max(1, int(best.get("proposer_steps", 1))),
            "best_score": float(best.get("score", 0.0)),
            "trials": probes,
        }

    if mode == "parallel" and len(ordered_tasks) > 1:
        with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(ordered_tasks)))) as pool:
            futs = [pool.submit(_run_task_k, t) for t in ordered_tasks]
            for fut in as_completed(futs):
                records.append(fut.result())
    else:
        for t in ordered_tasks:
            records.append(_run_task_k(t))

    assert_sweep_ledger_invariants(records, k=int(k))
    scores = [r["best_score"] for r in records]
    return {
        "mode": mode,
        "k": int(k),
        "seed": int(seed),
        "task_count": len(records),
        "mean_best_score": round(sum(scores) / len(scores), 4) if scores else 0.0,
        "records": records,
    }
