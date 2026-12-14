"""
Structured Pipeline Stage Ledger & Explicit Result Contracts
============================================================
Provides fallible result wrappers (preventing silent exception swallowing)
and per-run stage accounting for ingestion, retrieval, verification, and
evaluation pipelines.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, Generic, List, Optional, TypeVar

T = TypeVar("T")


class LedgerInvariantError(AssertionError):
    """Raised when recorded execution stages violate uniqueness or retry invariants."""


@dataclass
class PipelineResult(Generic[T]):
    """Explicit fallible return container carrying either a value or structured failure."""

    ok: bool
    value: Optional[T] = None
    error_code: str = ""
    error_message: str = ""
    remediation: str = ""

    @classmethod
    def success(cls, value: T) -> "PipelineResult[T]":
        return cls(ok=True, value=value)

    @classmethod
    def failure(
        cls,
        error_code: str,
        error_message: str,
        remediation: str = "",
    ) -> "PipelineResult[T]":
        return cls(
            ok=False,
            value=None,
            error_code=error_code,
            error_message=error_message,
            remediation=remediation,
        )

    def unwrap_or(self, default: T) -> T:
        return self.value if self.ok and self.value is not None else default

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "remediation": self.remediation,
        }


@dataclass
class StageEntry:
    stage: str
    status: str  # "completed" | "fell_back" | "abstained" | "failed" | "skipped"
    duration_ms: float = 0.0
    attempts: int = 1
    cached: bool = False
    error: str = ""
    metrics: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "stage": self.stage,
            "status": self.status,
            "duration_ms": round(self.duration_ms, 2),
            "attempts": self.attempts,
            "cached": self.cached,
            "error": self.error[:400] if self.error else "",
            "metrics": self.metrics,
        }


@dataclass
class StageLedger:
    """Tracks every stage executed within a single ingestion, query, or eval run."""

    run_id: str
    pipeline_name: str
    max_retries_per_stage: int = 3
    started_at: float = field(default_factory=time.perf_counter)
    entries: List[StageEntry] = field(default_factory=list)

    def record(
        self,
        stage: str,
        *,
        status: str = "completed",
        duration_ms: float = 0.0,
        attempts: int = 1,
        cached: bool = False,
        error: str = "",
        metrics: Optional[Dict[str, Any]] = None,
    ) -> StageEntry:
        entry = StageEntry(
            stage=stage,
            status=status,
            duration_ms=float(duration_ms),
            attempts=int(attempts),
            cached=bool(cached),
            error=str(error or ""),
            metrics=dict(metrics or {}),
        )
        self.entries.append(entry)
        return entry

    @property
    def total_duration_ms(self) -> float:
        return round((time.perf_counter() - self.started_at) * 1000.0, 2)

    @property
    def fell_back_stages(self) -> List[str]:
        return [e.stage for e in self.entries if e.status == "fell_back"]

    @property
    def failed_stages(self) -> List[str]:
        return [e.stage for e in self.entries if e.status == "failed"]

    @property
    def ok(self) -> bool:
        return len(self.failed_stages) == 0

    def assert_invariants(self, *, allow_duplicate_stages: bool = False) -> None:
        """Verify stage uniqueness and bounded retry budget."""
        names = [e.stage for e in self.entries]
        if not allow_duplicate_stages:
            dupes = sorted({n for n in names if names.count(n) > 1})
            if dupes:
                raise LedgerInvariantError(
                    f"Run '{self.run_id}' recorded duplicate stage(s): {dupes}"
                )
        over_budget = [
            f"{e.stage} ({e.attempts}>{self.max_retries_per_stage})"
            for e in self.entries
            if e.attempts > self.max_retries_per_stage
        ]
        if over_budget:
            raise LedgerInvariantError(
                f"Run '{self.run_id}' exceeded retry budget: {', '.join(over_budget)}"
            )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "pipeline_name": self.pipeline_name,
            "ok": self.ok,
            "total_duration_ms": self.total_duration_ms,
            "stage_count": len(self.entries),
            "fell_back": self.fell_back_stages,
            "failed": self.failed_stages,
            "stages": [e.to_dict() for e in self.entries],
        }
