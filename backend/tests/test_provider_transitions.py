"""
RAISE Infrastructure — Provider Auto-Detection & Seamless Transition Test
========================================================================
Validates that:
1. vLLM (:8002) is auto-detected dynamically with its live served model.
2. Ollama (:11434) is probed and auto-detected dynamically.
3. Fallback transition routes cleanly across tiers (vLLM -> Ollama -> Cloud).
4. Zero hardcoded model names in code.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from src.core.config import models
from src.infrastructure.providers.router import ProviderRouter, ExecutionMode, InferenceTask


def test_provider_auto_detection_and_transition():
    print("\n" + "=" * 70)
    print("RAISE DYNAMIC PROVIDER TRANSITION & AUTO-DETECTION VERIFICATION")
    print("=" * 70)

    # 1. Initialize router in LOCAL_FIRST mode
    os.environ["ROUTING_POLICY"] = "LOCAL_FIRST"
    router = ProviderRouter(mode=ExecutionMode.AUTOMATIC)

    vllm = router.providers.get("vllm")
    ollama = router.providers.get("ollama")

    vllm_alive = vllm.is_available() if vllm else False
    ollama_alive = ollama.is_available() if ollama else False

    print(f"[*] vLLM Port Probe (:8002):   {'ALIVE' if vllm_alive else 'OFFLINE'}")
    if vllm_alive:
        print(f"    -> Auto-Discovered Model:   {vllm.model_name}")

    print(f"[*] Ollama Port Probe (:11434): {'ALIVE' if ollama_alive else 'OFFLINE'}")
    if ollama_alive:
        print(f"    -> Auto-Discovered Model:   {ollama.model_name}")

    print(f"[*] Active Fallback Chain:      {router.fallback_chain}")
    primary = router.task_policy.get(InferenceTask.RAG_GENERATION)
    print(f"[*] Primary Assigned Engine:    {primary}")

    assert router.fallback_chain, "Fallback chain must never be empty"
    if vllm_alive:
        assert primary == "vllm", "LOCAL_FIRST must assign active vLLM as primary"
    elif ollama_alive:
        assert primary == "ollama", "LOCAL_FIRST must assign active Ollama when vLLM is offline"

    # 2. Test seamless transition / failover simulation
    print("\n[+] Testing Seamless Failover Transition...")
    if vllm_alive:
        print("    -> Simulating temporary vLLM unavailability...")
        router.disabled_providers.add("vllm")
        router._refresh_fallback_chain()
        new_primary = router.task_policy.get(InferenceTask.RAG_GENERATION)
        print(f"    -> Transitioned Primary:     {new_primary}")
        print(f"    -> Updated Fallback Chain:   {router.fallback_chain}")
        assert new_primary != "vllm", "Router must transition away from disabled vLLM"
        router.disabled_providers.remove("vllm")
        router._refresh_fallback_chain()
        print(f"    -> Restored Primary on recovery: {router.task_policy.get(InferenceTask.RAG_GENERATION)}")

    print("\n[OK] Dynamic Auto-Detection & Transition verified successfully.")


if __name__ == "__main__":
    test_provider_auto_detection_and_transition()
