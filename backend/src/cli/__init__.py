"""
RAISE CLI & Decoupled Telemetry Module
Uses lazy attribute imports so lightweight supervisor/UI commands start
immediately without eagerly loading heavy ML/PyTorch weights.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS = {
    "MetricState": ("src.cli.models", "MetricState"),
    "MetricValue": ("src.cli.models", "MetricValue"),
    "IntentMetrics": ("src.cli.models", "IntentMetrics"),
    "RetrievalMetrics": ("src.cli.models", "RetrievalMetrics"),
    "VectorRetrievalMetrics": ("src.cli.models", "VectorRetrievalMetrics"),
    "BM25RetrievalMetrics": ("src.cli.models", "BM25RetrievalMetrics"),
    "GraphRetrievalMetrics": ("src.cli.models", "GraphRetrievalMetrics"),
    "RerankMetrics": ("src.cli.models", "RerankMetrics"),
    "SynthesisMetrics": ("src.cli.models", "SynthesisMetrics"),
    "QualityMetrics": ("src.cli.models", "QualityMetrics"),
    "ProvenanceItem": ("src.cli.models", "ProvenanceItem"),
    "ProvenanceData": ("src.cli.models", "ProvenanceData"),
    "PerformanceMetrics": ("src.cli.models", "PerformanceMetrics"),
    "TelemetryFrame": ("src.cli.models", "TelemetryFrame"),
    "TelemetryService": ("src.cli.telemetry_service", "TelemetryService"),
    "C": ("src.cli.renderer", "C"),
    "ObsMode": ("src.cli.renderer", "ObsMode"),
    "TelemetryRenderer": ("src.cli.renderer", "TelemetryRenderer"),
    "SessionTracker": ("src.cli.commands", "SessionTracker"),
    "print_dev_help_menu": ("src.cli.commands", "print_dev_help_menu"),
    "print_system_dashboard": ("src.cli.commands", "print_system_dashboard"),
    "execute_dev_purge_all": ("src.cli.commands", "execute_dev_purge_all"),
    "sanitize_path": ("src.cli.commands", "sanitize_path"),
}


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    mod = import_module(mod_name)
    val = getattr(mod, attr_name)
    globals()[name] = val
    return val


__all__ = list(_EXPORTS.keys())
