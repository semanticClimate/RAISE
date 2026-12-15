# Production Harness Architecture & Benchmark Results (`HARNESS2_AND_BENCHMARKS.md`)

> Summary of the two-track **`harness2`** architectural integration implemented across the RAISE LLM pipeline by [sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops), the 6 engineered system bottlenecks (**BN-1 .. BN-6**), dynamic Text ↔ VL reranking, and all verified benchmark & CI outcomes.

---

## 1. Track A — Native Pipeline Integration Inside RAISE

1. **Live `StageLedger` & `scrub_env` (`backend/src/core/preflight.py`, `workflow.py`, `health.py`)**
   - Every `/api/chat` / `AcademicGraphRAGWorkflow.run()` invocation records `query_intake`, `classification_and_routing`, `hybrid_retriever/cypher`, `fusion_and_response_synthesis`, `runtime_faithfulness_gate`, and `citation_validation` with `duration_ms`, `attempts`, `fell_back`, and `abstained`.
   - `ledger.assert_invariants(allow_duplicate_stages=True)` guards retry bounds so silent node overwrites or infinite loops fail loudly.
   - `scrub_env` strips sensitive cloud credentials before any external subprocess/tool invocation.

2. **Editable & Validated `QueryHarnessProfile` (`backend/src/core/harness_profile.py`)**
   - Splits execution parameters into serializable **invariant levers** (prompt templates, citation bracket rules, table linearization, `<think>` tag isolation, NLI strictness) and **domain levers** (`hops`, `top_k`, `vector`/`bm25`/`neo4j` weights, `reranker_policy`, `query_decomposition_depth`).
   - `validate_harness_profile()` rejects empty instructions, out-of-range budgets, path traversal, hardcoded model/university literals, and leaked rubric/grader verdict strings.

3. **Contrastive Propose–Probe–Compose (`backend/src/features/agent/contrastive_harness.py`)**
   - Triggered in `expert` mode (and gate retry): proposes orthogonal **Candidate A** (stricter chunk window, table linearization, multimodal VL reranker policy) and **Candidate B** (increased graph hops, elevated lexical BM25 weight, multi-query decomposition), executes bounded concurrent probes (reusing evidence cache when only synthesis/reranking changes), anonymizes (`A`, `B`, `Base`), scores with `RuntimeFaithfulnessQualityGate` + `ClaimLevelVerifier`, and passes `reranker_policy` cleanly per `plan.retrieved_evidence` without mutating global `os.environ`.

4. **Persistent Domain Experience Library (`backend/src/features/memory/reasoning.py`)**
   - Stores winning profile diffs (`domain_archetype`, `cue`, `lesson`, `evidence`, `adopted_profile_diff`) strictly under generic document archetypes (e.g., `financial_audit`, `research_compendium`, `tabular_roster`, `scanned_ocr_report` — never institution names) and seeds future matching queries.

5. **Full-Trajectory Evidence Bundles & Seeded Sweeps (`evaluation/sweep_utils.py`)**
   - Writes untruncated `query.md`, `retrieved_chunks.md`, `candidates/<label>.md`, `gate_report.json`, and `profile_diff.json` per evaluation run, plus deterministic `stream_order`, `R_probe_count` / `P_proposer_steps` assertions, and `k=1` parallel-vs-sequential noise-floor checks.

---

## 2. Track B — External Optimizer & Evaluation Results

All benchmarks below were run strictly against the NIPGR corpus (`NIPGR-22-23.pdf`, `NIPGR_BRIC_Annual_Report_2025.pdf`):

### A. Dynamic Pipeline & RAGAS Evaluation (`NIPGR_22_23.pdf`, `google/embeddinggemma-2`)
From `evaluation/reports/pipeline_evaluation_report.json` & `evaluation/reports/ragas_scorecard.json` (`sweep: mode=parallel, k=1, seed=42`):
- **Accuracy & Correctness Rate**: **`100.0%`**
- **Overall RAGAS Score**: **`0.8817`**
  - `context_precision`: **`1.0`**
  - `context_recall`: **`1.0`**
  - `accuracy_pct`: **`100.0%`**
  - `noise_resilience`: **`0.8133`**
  - `faithfulness`: **`0.7667`**
  - `answer_relevancy`: **`0.7602`**
- **Stage Latency Breakdown**:
  - `retrieval_ms`: **`6.13 ms` – `10.28 ms`**
  - Warm `rerank_ms`: **`68.08 ms` – `98.76 ms`** (vs **`3330.49 ms`** cold load before warmup)
  - End-to-end `synth_ms`: `11,738.42 ms` – `26,635.37 ms` (average RAGAS latency `29,893.3 ms`; pipeline eval `25,361.11 ms`)

### B. 18-Case 7-Category NIPGR Suite & Multi-LLM Panel (`evaluation/reports/nipgr_benchmark_report.json`)
Categories: `Single-Hop Factoid`, `Multi-Hop Cross-Section`, `Numerical & Table Aggregation`, `Longitudinal Cross-Period`, `Multimodal Figure/Chart QA`, `Unanswerable/Abstention`, `Indirect Prompt Injection`.

| Configuration / Provider | Model Tested | Completed Cases | Pass Rate | Numeric Accuracy | Citation Grounding | Abstention Precision | Mean Latency | Status Note |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Offline Deterministic Heuristic Baseline** | `no-LLM` (`offline_shim`) | `18 / 18` | **`33.33%`** (`6/18`) | `56.76%` | `100.0%` | `100.0%` | — | Proves why live LLM + VL reranking matters (`injection_resilience = 1.0`, `Multimodal/Multi-Hop = 0%` without synthesis) |
| **Google Gemini (Live Cloud)** | `gemini-flash-lite-latest` | `18 / 18` | **`88.89%`** (`16/18`) | **`92.59%`** | **`100.0%`** | **`100.0%`** | **`3,130.75 ms`** | Ranked #1 (`error_count = 0`) |
| **Local vLLM (Live RTX 3090)** | `casperhansen/deepseek-r1-distill-qwen-14b-awq` | `5 / 18` completed | **`80.0%`** (of completed) | `80.0%` | `80.0%` | `100.0%` | `16,638.44 ms` | `14` timeout/connection errors during overloaded sequential sweep; later verified live on single queries (`2.4s` direct, `12.9s` GraphRAG `gate=accept`, `200 OK` on `/api/chat`) |
| **OpenAI / Anthropic / xAI / Kaggle** | Modular env slots (`gpt-4o-mini`, `claude-3-5-sonnet`, etc.) | `0 / 18` | — | — | — | — | — | Honestly reported **`SKIPPED_UNCONFIGURED`** (keys missing; zero fabricated scores) |

### C. Final Verified CI/CD & Local Test Suites (Commit `9b2b005` / `6276730`)

| Target | Run Reference | Result | Scope Notes |
| :--- | :--- | :--- | :--- |
| **GitHub CI — `re-testing` (`9b2b005`)** | [Run 49416083122](https://github.com/semanticClimate/RAISE/actions/runs/49416083122) | **`232 passed, 3 skipped, 0 failed`** | All Steps `6` (`py_compile`) & `7a`–`7e` (including `test_citrate_efflux_transporter` `11.32s` & all NIPGR suites in offline CI mode) |
| **GitHub CI — `backend` PR #8 (`704f74c`)** | [Run 49416095564](https://github.com/semanticClimate/RAISE/actions/runs/49416095564) | **`223 passed, 12 skipped, 0 failed`** | Clean isolated flat-root run (skips monorepo-only `evaluation.*` tests via `pytestmark` cleanly with exit code `0`) |
| **GitHub CI — `backend` post-merge (`6276730`)** | [Run 49419281123](https://github.com/semanticClimate/RAISE/actions/runs/49419281123) | **`completed success`** | Merged cleanly to `origin/backend` |
| **Local Windows Suite (RTX 3090)** | Post-`9b2b005` verification | **`220 passed, 3 warnings, 0 failed`** | All 43 non-live-NIPGR backend test files (`ENABLE_REDIS=false`), including live `jina-reranker-m0`, `embeddinggemma-2` vision encoding, and zero-hardcoding AST guard |

---

## 3. Six Engineered System Bottlenecks (`BN-1` .. `BN-6`)

| ID | Bottleneck | Observed Impact | Implemented Mitigation |
| :--- | :--- | :--- | :--- |
| **BN-1** | Cold Neural Warmup & VRAM Co-location | `3.33s` cold rerank spike vs `68 ms` warm; `float16` overflow on `embeddinggemma-2` | `/api/ready` pre-warmup, thread locks, `bfloat16`/`float32` guard, VL `safetensors` remapping, `resolve_local_model_path()` |
| **BN-2** | LLM Synthesis & Gate Tail Latency | `99%+` of E2E latency inside synthesis/verification | Redis semantic cache (`0.95` threshold), `fast` vs `expert` caps, batched NLI (`batch_size=8`), `vllm` local GPU option |
| **BN-3** | Scanned OCR Noise & Substring Regex False Positives | `\x08` control chars, TOC dot-leaders, `"rti"` matching `"Participation"`, `"rate"` matching `"citrate"` | `docling` + VL reranking, `_clean_extracted_snippet()`, `_is_toc_or_noise_chunk()`, strict `\b...\b` regexes |
| **BN-4** | Multi-Hop Dilution & Apex vs Constituent Conflation | Mixed-tier annual reports risking council vs institute conflation | Sub-query max-pooling, RRF top-2 preservation, Neo4j/NetworkX graph fusion, `CONTEXT_ADJUSTED` scope tagging |
| **BN-5** | Windows ChromaDB Handles & Eval Leakage | HNSW handle locks + tests polluting production `data/catalogs/` | `get_shared_chroma_client()` singleton, `RAISE_DATA_DIR` subprocess isolation, `_resolve_sandbox_dirs()` |
| **BN-6** | Negative-Claim Citations & Legacy Static `/audit` | Abstentions carrying `[1]` (`faithfulness=0.0`); static `0.965` audit stub | `CitationSanitizer` negative-claim stripping, live `/audit` NLI + numeric tolerance, honest `unable_to_verify` |
