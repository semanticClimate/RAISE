"""Unit tests for Phase 2 QueryHarnessProfile and validate_harness_profile."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.core.harness_profile import (
    DomainLevers,
    HarnessProfileValidationError,
    InvariantLevers,
    QueryHarnessProfile,
    default_profile_for_mode,
    diff_profiles,
    validate_harness_profile,
)


def test_default_profile_serialization_and_diff() -> None:
    fast = default_profile_for_mode("fast")
    expert = default_profile_for_mode("expert")

    roundtrip = QueryHarnessProfile.from_json(expert.to_json())
    assert validate_harness_profile(roundtrip) == expert
    assert roundtrip.resolve_system_instructions("expert")

    delta = diff_profiles(fast, expert)
    assert "domain" in delta
    assert delta["domain"]["hops"] == {"from": 2, "to": 3}


def test_validate_harness_profile_rejects_bad_paths_budgets_and_leaks() -> None:
    base = default_profile_for_mode("fast")

    bad_path = base.clone_with(invariant_updates={"system_synthesis_prompt_ref": "../secret.py"})
    with pytest.raises(HarnessProfileValidationError, match="path escape"):
        validate_harness_profile(bad_path)

    bad_budget = base.clone_with(domain_updates={"hops": 99})
    with pytest.raises(HarnessProfileValidationError, match="out of bounds"):
        validate_harness_profile(bad_budget)

    bad_reranker = base.clone_with(domain_updates={"reranker_policy": "invalid_mode"})
    with pytest.raises(HarnessProfileValidationError, match="reranker_policy"):
        validate_harness_profile(bad_reranker)

    leaked_rubric = base.clone_with(
        invariant_updates={"system_instruction_override": "Check expected_answer and grader_verdict before replying."}
    )
    with pytest.raises(HarnessProfileValidationError, match="Leaked"):
        validate_harness_profile(leaked_rubric)

    hardcoded_model = base.clone_with(
        invariant_updates={"system_instruction_override": "Route directly to gpt" + "-4o"}
    )
    with pytest.raises(HarnessProfileValidationError, match="Hardcoded model"):
        validate_harness_profile(hardcoded_model)

    empty_ref = base.clone_with(invariant_updates={"system_synthesis_prompt_ref": ""})
    with pytest.raises(HarnessProfileValidationError, match="cannot be empty"):
        validate_harness_profile(empty_ref)

    whitespace_override = base.clone_with(invariant_updates={"system_instruction_override": "   "})
    with pytest.raises(HarnessProfileValidationError, match="whitespace-only"):
        validate_harness_profile(whitespace_override)
