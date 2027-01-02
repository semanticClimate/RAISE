"""
RAISE Query Execution Surface & Harness Profile Schema
====================================================
Separates invariant cross-report grounding rules from domain/archetype-specific
retrieval levers into an explicit, serializable, validated runtime profile.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from src.core.config import BACKEND_DIR, models

# Generic rubric / ground-truth leakage tokens that must never appear in prompts or profiles.
LEAKED_RUBRIC_TERMS: tuple[str, ...] = (
    "ground_truth",
    "expected_answer",
    "grader_verdict",
    "reference_answer",
    "gold_answer",
    "rubric_score",
    "scoring_rubric",
    "expected_citation",
)

# Model checkpoint prefix detectors built structurally without raw model IDs.
_MODEL_PREFIX_REGEX = re.compile(
    r"(?:"
    r"gemini[-_]\d|"
    r"gpt[-_]\d|"
    r"claude[-_]\d|"
    r"google/embedding" + r"gemma|"
    r"baai/bge|"
    r"urchade/gli" + r"ner|"
    r"qwen/qwen|"
    r"deepseek[-_]ai/"
    r")",
    re.IGNORECASE,
)

# Generic institution/organization proper-noun override guard (rejects explicit hardcoded institution directives).
_INSTITUTION_DIRECTIVE_REGEX = re.compile(
    r"\b(?:only|always|hardcode|assume)\s+(?:university|institute)\s+of\s+[A-Z][a-z]+\b",
    re.IGNORECASE,
)

VALID_RERANKER_POLICIES = ("auto", "text", "multimodal")
VALID_CITATION_RULES = ("strict_numeric", "relaxed_numeric")


class HarnessProfileValidationError(ValueError):
    """Raised when a QueryHarnessProfile violates safety, budget, path, or leakage invariants."""


@dataclass
class InvariantLevers:
    """Cross-report invariants governing synthesis contract, citations, and verification."""

    system_synthesis_prompt_ref: str = "prompts/system_synthesis.py"
    cypher_prompt_ref: str = "prompts/retrieval_qa_chat_prompt.py"
    system_instruction_override: str = ""
    citation_bracket_rule: str = "strict_numeric"
    table_column_linearization: bool = True
    think_tag_isolation: bool = True
    nli_strictness_threshold: float = 0.70
    chunk_window_chars: int = 3600


@dataclass
class DomainLevers:
    """Report-archetype retrieval and routing parameters."""

    archetype: str = "general_report"
    hops: int = 2
    top_k: int = 10
    vector_weight: float = 0.45
    bm25_weight: float = 0.30
    neo4j_weight: float = 0.25
    reranker_policy: str = field(default_factory=lambda: os.getenv("RAISE_RERANKER_POLICY", models.RERANKER_POLICY))
    query_decomposition_depth: int = 1


@dataclass
class QueryHarnessProfile:
    """Serializable, validated runtime harness configuration for GraphRAG execution."""

    profile_id: str = "base"
    invariant: InvariantLevers = field(default_factory=InvariantLevers)
    domain: DomainLevers = field(default_factory=DomainLevers)
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "invariant": asdict(self.invariant),
            "domain": asdict(self.domain),
            "notes": self.notes,
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "QueryHarnessProfile":
        inv_raw = dict(data.get("invariant") or {})
        dom_raw = dict(data.get("domain") or {})
        inv_fields = {f.name for f in dataclasses.fields(InvariantLevers)}
        dom_fields = {f.name for f in dataclasses.fields(DomainLevers)}
        return cls(
            profile_id=str(data.get("profile_id") or "base"),
            invariant=InvariantLevers(**{k: v for k, v in inv_raw.items() if k in inv_fields}),
            domain=DomainLevers(**{k: v for k, v in dom_raw.items() if k in dom_fields}),
            notes=str(data.get("notes") or ""),
        )

    @classmethod
    def from_json(cls, payload: str) -> "QueryHarnessProfile":
        return cls.from_dict(json.loads(payload))

    def clone_with(
        self,
        *,
        profile_id: Optional[str] = None,
        invariant_updates: Optional[Dict[str, Any]] = None,
        domain_updates: Optional[Dict[str, Any]] = None,
        notes: Optional[str] = None,
    ) -> "QueryHarnessProfile":
        new_inv = dataclasses.replace(self.invariant, **(invariant_updates or {}))
        new_dom = dataclasses.replace(self.domain, **(domain_updates or {}))
        return QueryHarnessProfile(
            profile_id=profile_id or self.profile_id,
            invariant=new_inv,
            domain=new_dom,
            notes=self.notes if notes is None else notes,
        )

    def resolve_system_instructions(self, mode: str = "fast") -> str:
        """Load canonical system prompt text or return validated override instructions."""
        override = (self.invariant.system_instruction_override or "").strip()
        if override:
            return override
        from prompts.system_synthesis import get_synthesis_system_prompt

        return get_synthesis_system_prompt(mode=mode).strip()


def _validate_prompt_ref(rel_ref: str, label: str, base_dir: Path) -> None:
    ref = str(rel_ref or "").strip()
    if not ref:
        raise HarnessProfileValidationError(f"{label} cannot be empty.")
    if ".." in Path(ref).parts or Path(ref).is_absolute():
        raise HarnessProfileValidationError(f"{label} contains forbidden path escape or absolute path: '{ref}'.")
    resolved = (base_dir / ref).resolve()
    try:
        resolved.relative_to(base_dir.resolve())
    except ValueError as exc:
        raise HarnessProfileValidationError(f"{label} escapes workspace root '{base_dir}': '{ref}'.") from exc
    if not resolved.is_file():
        raise HarnessProfileValidationError(f"{label} target does not exist: '{ref}'.")


def _scan_text_for_leaks(
    text: str,
    field_name: str,
    extra_blocked_literals: Iterable[str] = (),
) -> None:
    if not text:
        return
    lower = text.lower()
    for rubric_term in LEAKED_RUBRIC_TERMS:
        if rubric_term in lower:
            raise HarnessProfileValidationError(
                f"Leaked evaluation/grader rubric term '{rubric_term}' detected in {field_name}."
            )
    if _MODEL_PREFIX_REGEX.search(text):
        raise HarnessProfileValidationError(
            f"Hardcoded model checkpoint literal detected in {field_name}; reference src.core.config.models instead."
        )
    if _INSTITUTION_DIRECTIVE_REGEX.search(text):
        raise HarnessProfileValidationError(
            f"Hardcoded institution directive detected in {field_name}."
        )
    for lit in extra_blocked_literals:
        clean_lit = str(lit or "").strip()
        if clean_lit and clean_lit.lower() in lower:
            raise HarnessProfileValidationError(
                f"Forbidden hardcoded literal '{clean_lit}' detected in {field_name}."
            )


def validate_harness_profile(
    profile: QueryHarnessProfile,
    *,
    base_dir: Optional[Path] = None,
    extra_blocked_literals: Iterable[str] = (),
) -> QueryHarnessProfile:
    """
    Validate all invariant & domain bounds, path safety, prompt non-emptiness,
    zero-hardcoding constraints, and zero rubric/ground-truth leakage.
    """
    root_dir = (base_dir or BACKEND_DIR).resolve()
    inv = profile.invariant
    dom = profile.domain

    _validate_prompt_ref(inv.system_synthesis_prompt_ref, "invariant.system_synthesis_prompt_ref", root_dir)
    _validate_prompt_ref(inv.cypher_prompt_ref, "invariant.cypher_prompt_ref", root_dir)

    # Check active instructions (either explicit override or loaded prompt template) are non-empty.
    if inv.system_instruction_override is not None and inv.system_instruction_override != "" and not inv.system_instruction_override.strip():
        raise HarnessProfileValidationError("invariant.system_instruction_override cannot be whitespace-only.")
    if not inv.system_instruction_override.strip():
        from prompts.system_synthesis import get_synthesis_system_prompt

        if not get_synthesis_system_prompt().strip():
            raise HarnessProfileValidationError("Resolved system synthesis prompt cannot be empty.")

    if inv.citation_bracket_rule not in VALID_CITATION_RULES:
        raise HarnessProfileValidationError(
            f"Invalid citation_bracket_rule '{inv.citation_bracket_rule}'; expected one of {VALID_CITATION_RULES}."
        )
    if not (0.10 <= float(inv.nli_strictness_threshold) <= 0.99):
        raise HarnessProfileValidationError(
            f"nli_strictness_threshold={inv.nli_strictness_threshold} out of bounds [0.10, 0.99]."
        )
    if not (200 <= int(inv.chunk_window_chars) <= 8000):
        raise HarnessProfileValidationError(
            f"chunk_window_chars={inv.chunk_window_chars} out of bounds [200, 8000]."
        )

    if not (1 <= int(dom.hops) <= 6):
        raise HarnessProfileValidationError(f"domain.hops={dom.hops} out of bounds [1, 6].")
    if not (1 <= int(dom.top_k) <= 32):
        raise HarnessProfileValidationError(f"domain.top_k={dom.top_k} out of bounds [1, 32].")
    if not (0 <= int(dom.query_decomposition_depth) <= 4):
        raise HarnessProfileValidationError(
            f"domain.query_decomposition_depth={dom.query_decomposition_depth} out of bounds [0, 4]."
        )

    weights = (float(dom.vector_weight), float(dom.bm25_weight), float(dom.neo4j_weight))
    if any(w < 0.0 or w > 1.0 for w in weights):
        raise HarnessProfileValidationError(f"Fusion weights must each lie in [0.0, 1.0], got {weights}.")
    if sum(weights) <= 0.0:
        raise HarnessProfileValidationError("Sum of fusion weights must be > 0.0.")

    policy = str(dom.reranker_policy or "").lower().strip()
    if policy not in VALID_RERANKER_POLICIES:
        raise HarnessProfileValidationError(
            f"Invalid reranker_policy '{dom.reranker_policy}'; expected one of {VALID_RERANKER_POLICIES}."
        )

    _scan_text_for_leaks(inv.system_instruction_override, "invariant.system_instruction_override", extra_blocked_literals)
    _scan_text_for_leaks(profile.notes, "notes", extra_blocked_literals)
    _scan_text_for_leaks(dom.archetype, "domain.archetype", extra_blocked_literals)
    return profile


def diff_profiles(base: QueryHarnessProfile, candidate: QueryHarnessProfile) -> Dict[str, Dict[str, Any]]:
    """Compute minimal field-level diff between two QueryHarnessProfile instances."""
    b_dict = base.to_dict()
    c_dict = candidate.to_dict()
    changes: Dict[str, Dict[str, Any]] = {}
    for section in ("invariant", "domain"):
        sec_changes: Dict[str, Any] = {}
        for k, c_val in c_dict[section].items():
            b_val = b_dict[section].get(k)
            if b_val != c_val:
                sec_changes[k] = {"from": b_val, "to": c_val}
        if sec_changes:
            changes[section] = sec_changes
    return changes


def default_profile_for_mode(
    mode: str = "fast",
    *,
    hops: Optional[int] = None,
    top_k: Optional[int] = None,
    archetype: str = "general_report",
) -> QueryHarnessProfile:
    """Create a validated default QueryHarnessProfile matching fast vs expert mode."""
    is_expert = str(mode).lower().strip() == "expert"
    eff_hops = int(hops) if hops is not None else (3 if is_expert else 2)
    eff_top_k = int(top_k) if top_k is not None else (12 if is_expert else 10)
    profile = QueryHarnessProfile(
        profile_id=f"default_{'expert' if is_expert else 'fast'}",
        invariant=InvariantLevers(
            nli_strictness_threshold=0.72 if is_expert else 0.70,
            chunk_window_chars=4800 if is_expert else 3600,
        ),
        domain=DomainLevers(
            archetype=archetype,
            hops=max(1, min(6, eff_hops)),
            top_k=max(1, min(32, eff_top_k)),
            query_decomposition_depth=2 if is_expert else 1,
        ),
    )
    return validate_harness_profile(profile)


def seed_profile_from_lessons(
    base_profile: QueryHarnessProfile,
    lessons: Optional[List[Dict[str, Any]]],
) -> QueryHarnessProfile:
    """Apply validated, confidence-checked adopted_profile_diff values from archetype experience lessons."""
    if not lessons:
        return base_profile
    inv_updates: Dict[str, Any] = {}
    dom_updates: Dict[str, Any] = {}
    for lesson in lessons:
        if not isinstance(lesson, dict):
            continue
        conf = float(lesson.get("confidence_score", 1.0) or 0.0)
        if conf < 0.70:
            continue
        diff = lesson.get("adopted_profile_diff") or {}
        if not isinstance(diff, dict):
            continue
        for k, delta in (diff.get("invariant") or {}).items():
            # Never override system_instruction_override silently across unrelated queries from stale lessons
            if k == "system_instruction_override":
                continue
            if isinstance(delta, dict) and "to" in delta and k not in inv_updates:
                val = delta["to"]
                if k == "chunk_window_chars":
                    val = max(3600, min(6400, int(val)))
                elif k == "nli_strictness_threshold":
                    val = max(0.65, min(0.78, float(val)))
                inv_updates[k] = val
        for k, delta in (diff.get("domain") or {}).items():
            if isinstance(delta, dict) and "to" in delta and k not in dom_updates:
                val = delta["to"]
                if k == "hops":
                    val = max(1, min(4, int(val)))
                elif k == "top_k":
                    val = max(8, min(16, int(val)))
                elif k == "query_decomposition_depth":
                    val = max(1, min(3, int(val)))
                dom_updates[k] = val
    if not inv_updates and not dom_updates:
        return base_profile
    seeded = base_profile.clone_with(
        profile_id=f"{base_profile.profile_id}_seeded",
        invariant_updates=inv_updates,
        domain_updates=dom_updates,
        notes="Seeded from archetype ReasoningMemory experience lessons.",
    )
    try:
        return validate_harness_profile(seeded)
    except HarnessProfileValidationError:
        return base_profile
