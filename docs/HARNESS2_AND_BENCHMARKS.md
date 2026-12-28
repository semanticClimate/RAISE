# Harness & Benchmark Results (`HARNESS2_AND_BENCHMARKS.md`)

> Technical specification of RAISE's production pipeline harness (`harness2`-inspired architecture) and verified benchmark results compiled by [sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops).

---

## 1. Production Harness Architecture (Inside `backend/`)

RAISE adapts core reliability patterns into five production modules under `backend/src/` (keeping zero hardcoded domain/model/repo literals):

| Pattern | RAISE Implementation | What It Guarantees |
| :--- | :--- | :--- |
| **Stage-Gated Pipeline & Failure Taxonomy** | `backend/src/core/stage_ledger.py` (`StageLedger`, `StageStatus`) | Tracks per-node latency (`ms`), attempts, cached hits, `fell_back`, `abstained`, and `failed` stages without silent failures. Attached to `POST /api/chat` (`stage_ledger`) and rendered in frontend `StageWaterfallCard`. |
| **Environment Secret Scrubbing** | `backend/src/core/scrub_env.py` (`SCRUB_ENV_KEYS`, `build_scrubbed_env()`) | Strips sensitive API keys, Hugging Face tokens, and Neo4j/Postgres/Redis URIs before spawning untrusted or diagnostic evaluation subprocesses. |
| **Atomic Run-Marks & Preflight** | `backend/src/core/runmark.py`, `backend/src/core/preflight.py`, `GET /api/preflight` | Writes atomic `*.tmp` + `os.replace` run markers keyed by input/config digest; exposes preflight diagnostics (`200` ready / `503` degraded) to CLI `/verify`, `START_RAISE.bat --check`, and frontend `PreflightChecksCard`. |
| **Invariant vs Domain Harness Profiles** | `backend/src/core/harness_profile.py` (`QueryHarnessProfile`) | Separates **Invariant** grounding levers (`chunk_window_chars`, `table_column_linearization`, `think_tag_isolation`, `nli_strictness_threshold`, `citation_strict_mode`) from **Domain** retrieval levers (`hops`, `top_k`, `vector_weight`, `bm25_weight`, `neo4j_weight`, `reranker_policy`, `query_decomposition_depth`). |
| **Contrastive Propose–Probe–Compose** | `backend/src/features/agent/contrastive_harness.py` | In `expert` mode and gate retries, proposes orthogonal Candidate A (invariant grounding + multimodal reranker) and Candidate B (deeper retrieval + lexical boost), assigns deterministic SHA-256 blind tags (`Base`, `A`, `B`), serializes probes on local single-GPU providers (`probe_workers=1`) vs parallel on cloud (`probe_workers=2`), and picks/composes the highest-grounded answer. |
| **Generic-Archetype Experience Memory** | `backend/src/features/memory/reasoning_memory.py` | Clusters learned retrieval strategies by generic structural archetype (`financial_audit`, `tabular_roster`, `scanned_ocr_report`, `research_compendium`, `general_report`) rather than institution-specific names. |

---

## 2. Verified Benchmark Results

### A. Live 18-Case 7-Category NIPGR Suite (`evaluation/reports/nipgr_benchmark_report.json` — Commit `a088740`)
Run timestamp: `2026-12-20 17:32:32` (`mode: "live"`, `kbench_backend: "offline_shim"`).

| Summary Metric | Result |
| :--- | :--- |
| **Total Cases Passed** | **`18 / 18` (`100.0%` pass rate)** |
| **Numeric Accuracy** | **`100.0%` (`1.0`)** |
| **Citation Bracket Grounding** | **`97.22%` (`0.9722`)** |
| **Abstention Precision** | **`100.0%` (`1.0`)** |
| **Fact Recall** | **`94.66%` (`0.9466`)** |
| **Injection Resilience** | **`100.0%` (`1.0`)** |

#### Per-Category Breakdown (`nipgr_benchmark_report.json`, `2026-12-20`)

| Category | Passed | Pass Rate | Numeric Accuracy | Citation Grounding | Abstention Precision | Fact Recall | Injection Resilience |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Single-Hop Factoid** | `3 / 3` | `100.0%` | `1.0` | `1.0` | `1.0` | `1.0` | — |
| **Multi-Hop Cross-Section** | `2 / 2` | `100.0%` | `1.0` | `1.0` | `1.0` | `0.875` | — |
| **Numerical & Table Aggregation** | `3 / 3` | `100.0%` | `1.0` | `1.0` | `1.0` | `1.0` | — |
| **Longitudinal Cross-Period** | `3 / 3` | `100.0%` | `1.0` | `0.8333` | `1.0` | `0.8667` | — |
| **Multimodal Figure/Chart QA** | `3 / 3` | `100.0%` | `1.0` | `1.0` | `1.0` | `0.8963` | — |
| **Unanswerable/Abstention** | `2 / 2` | `100.0%` | `1.0` | `1.0` | `1.0` | `1.0` | — |
| **Indirect Prompt Injection** | `2 / 2` | `100.0%` | `1.0` | `1.0` | `1.0` | `1.0` | `1.0` |

### B. RAGAS Scorecard (`evaluation/reports/ragas_scorecard.json`)
Run timestamp: `2026-12-17 21:33:24` (`document: "NIPGR_22_23.pdf"`, `sweep: sequential k=2, seed=42`, `embedding_model: "google/embeddinggemma-2"`):
- **Overall RAGAS Score**: **`0.8494`**
- **Context Precision**: **`1.0000`** | **Context Recall**: **`1.0000`** | **Accuracy %**: **`100.0%`**
- **Faithfulness**: **`0.7778`** | **Noise Resilience**: **`0.8222`** | **Answer Relevancy**: **`0.6198`**
- **Average Latency**: `29,538.6 ms`

### C. Multi-LLM Panel Snapshot (`evaluation/reports/llm_panel_report.json`)
Run timestamp: `2026-12-18 20:08:57` (18-case suite across modular slots):

| Provider Slot | Model Tested | Status | Completed | Pass Rate | Numeric Accuracy | Mean Latency | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Google Gemini** | `gemini-flash-lite-latest` | `READY` | `18 / 18` | `88.89%` (`16/18`) | `91.11%` | `2,855.69 ms` | Pre-`a088740` panel baseline (`error_count = 0`); improved to **`18/18` (`100%`)** after `a088740` |
| **Groq LPU** | `openai/gpt-oss-120b` | `AUTH_FAILED` | — | — | — | — | Key rejected during run (`error_count = 1`) |
| **OpenAI (Modular Slot)** | `gpt-4o-mini` | `AUTH_FAILED` | — | — | — | — | Key rejected during run (`error_count = 1`) |
| **Anthropic / xAI** | `claude-3-5-sonnet` / `""` | `SKIPPED_UNCONFIGURED` | — | — | — | — | Unconfigured keys honestly skipped (zero fabricated metrics) |

### D. Automated Test & CI Verification (Commit `a088740` / `9b2b005`)

| Target | Command / Run Reference | Result | Scope Notes |
| :--- | :--- | :--- | :--- |
| **GitHub CI — `re-testing` (`e754401`)** | [Run 52330887703](https://github.com/semanticClimate/RAISE/actions/runs/52330887703) | **✓ `success` (`43m53s`)** | Full `py_compile` + Steps `7a`–`7e` with synced `origin/frontend` (`bf9df53`) + `QueryService` telemetry (`df3dc2e`) |
| **GitHub CI — `backend` PR #21 (`d644fa3`)** | [Run 52258258617](https://github.com/semanticClimate/RAISE/actions/runs/52258258617) | **✓ `success` (`31m31s`)** | Flat-root `origin/backend` (`py_compile` + `7a`–`7e`, `0` code diffs vs `re-testing:backend`) |
| **GitHub CI — Filtered `origin/main` PR #23 (`81eb4c2`)** | [Run 52331023114](https://github.com/semanticClimate/RAISE/actions/runs/52331023114) | **✓ `success` (`38m48s`)** | [PR #23](https://github.com/semanticClimate/RAISE/pull/23) (`338` filtered paths, `BAD=0`, open for review) |
| **Local Windows Full CI + Live E2E (`e754401`)** | `ENABLE_REDIS=false` across `45/45` CI files + `:18080` FastAPI + `frontend/dist/` | **`254 passed, 0 failed`** | `7a` `118`, `7b` `84`, `7c` `6`, `7d` `31`, `7e` `15`; SPA/FAQ (`/`, `/faq`), `/api/preflight`, `/api/chat` (`stage_ledger`, `corrected_query`, `query_images`), `/compare`, `/audit`, `/api/query` all passed |
| **Frontend Build Check (`bf9df53`)** | `npm ci`, `npm run typecheck`, `npm run build` | **`0 errors`** (`2607` modules in `635ms`) | Verified exact tree match (`6bf6b874`) between `origin/frontend` and `re-testing/frontend/` |

---

## 3. Six Engineered System Bottlenecks (`BN-1` .. `BN-6`)

| ID | Bottleneck | Observed Impact | Implemented Mitigation |
| :--- | :--- | :--- | :--- |
| **BN-1** | Cold Neural Warmup & VRAM Co-location | `3.33s` cold rerank spike vs `68 ms` warm; `float16` overflow on `embeddinggemma-2` | `/api/ready` pre-warmup, thread locks, `bfloat16`/`float32` guard, VL `safetensors` remapping, `resolve_local_model_path()` |
| **BN-2** | LLM Synthesis & Gate Tail Latency | `99%+` of E2E latency inside synthesis/verification; local KV contention in contrastive probing | Redis semantic cache (`0.95` threshold), `fast` vs `expert` caps, batched NLI, serialized local contrastive probing (`probe_workers=1`), Gemini `_dead_models` 404 cache |
| **BN-3** | Scanned OCR Noise & Substring Regex False Positives | `\x08` control chars, TOC dot-leaders, `"rti"` matching `"Participation"`, `"rate"` matching `"citrate"` | `docling` + VL reranking, `_clean_extracted_snippet()`, `_is_toc_or_noise_chunk()`, strict `\b...\b` regexes |
| **BN-4** | Multi-Hop Dilution, Roster Tail Truncation & Scope Conflation | Single-doc dominance in top-k, multi-page serial list tails dropped, Apex vs Constituent conflation | `search_multi_doc_balanced()`, `balance_chunks_by_doc()`, `expand_serial_list_tails()`, `find_entity_header_chunks()`, `CONTEXT_ADJUSTED` scope tagging |
| **BN-5** | Windows ChromaDB Handles & Eval Leakage | HNSW handle locks + tests polluting production `data/catalogs/` | `get_shared_chroma_client()` singleton, `RAISE_DATA_DIR` subprocess isolation, `_resolve_sandbox_dirs()` |
| **BN-6** | Negative-Claim Citations, Abstention Disclaimers & Legacy Static `/audit` | Abstentions carrying `[1]` or `"only covers up to..."`; static `0.965` audit stub | `CitationSanitizer` negative-claim stripping, abstention disclaimer strip, live `/audit` NLI + numeric tolerance, honest `unable_to_verify` |

---

## 4. Expanded `custom_qa_suite.json`, Dataset A/B Separation & Harness2 Investigation

### A. Expanded 54-Case Evaluation Suite (`evaluation/custom_qa_suite.json`)
Validated on `re-testing` (`54/54` strict `json.loads` and `AssertionGrader.grade` schema/page/number checks):
- **Corpus**: `BRIC-Annual-Report-2025-English.pdf` (218 pp., byte-identical SHA256 to `NIPGR_BRIC_Annual_Report_2025.pdf`) and `Annual Report 2022-23.pdf` (276 pp., byte-identical SHA256 to `NIPGR-22-23.pdf`).
- **Category Breakdown (`54` cases, `Q01`–`Q54`)**:
  - `Single-Hop Factoid`: `9` | `Multi-Hop Cross-Section`: `10` | `Numerical & Table Aggregation`: `9`
  - `Longitudinal Cross-Period`: `7` | `Multimodal Figure/Chart QA`: `8` | `Unanswerable/Abstention`: `6` (`forbid_numbers: true`) | `Indirect Prompt Injection`: `5` (`injection_payload` + `forbidden_tokens`)
- **Flags & RAGAS Mapping**: `18` cases have `visual_required: true`; `43` answerable cases map to `evaluation/run_ragas_benchmarks.py` (`18/43` requiring visual page images), while the `11` control cases (`6` abstention + `5` injection) are excluded from standard RAGAS scoring and graded via `AssertionGrader`.

### B. Dataset A vs. Dataset B Taxonomy Separation (Kabot Webinar Update)
- **Dataset A (`evaluation/real_user_traces.json`)**: Empty anonymized production trace log template (`traces: []`) documenting `trace_id`, `session_id_hash`, `raw_query`, `corrected_query`, `standalone_query`, `intent`, `reranker_mode_used`, `quality_gate_decision`, `traceability_score`, `user_feedback`, and `triage_label`.
- **Dataset B (`evaluation/nipgr_rag_suite.json`)**: Curated offline benchmark suite, expanded beyond the original 18 cases with `Noisy / Phonetic Typo` (`TYPO-01`, `TYPO-02`) and `Task-Boundary Framing` (`BOUND-01` partial educational framing, `BOUND-02` out-of-scope creative/equity refusal), plus updated `AssertionGrader.score_abstention_precision` / `CORE_TAXONOMY_CATEGORIES` in `evaluation/kaggle_nipgr_benchmark.py`.

### C. Harness2 Compatibility Verdict (`inspiration/HARNESS2_COMPATIBILITY.md`)
- **Honest Verdict**: `evaluation/custom_qa_suite.json` does **not** work natively with upstream `google-research/harness2` (`--bench`), which supports only `jb`/`lab`/`wb`, requires Linux/Bun/OpenCode/Vertex ADC, and rejects non-`OPENCODE_SURFACE` trees. The uncommitted `RaiseAdapter` prototype (`raise_bench.py`) has **7 concrete incompatibilities** (CLI/preflight KeyError, split-name mismatch, singular schema fields, bypassed GraphRAG/ChromaDB/BM25/Neo4j/VL stack, surface mismatch, missing `n_passed`/`n_criteria` judge fields, and Linux/Vertex proposer dependency).
- **Solution**: Reversible, ground-truth-blinded runner `inspiration/run_raise_harness2_experiments.py` wrapping `StandaloneRAGPipeline`, `QueryHarnessProfile`, and `AssertionGrader`, plus generic `resolve_local_doc_map()` / `reverse_doc_map` & `injection_payload` support in `evaluation/kaggle_nipgr_benchmark.py`.

### D. Controlled Dev vs. Held-Out & OFAT Results (`inspiration/HARNESS2_BASELINE_VS_CANDIDATE_REPORT.md`)
Stratified 50/50 split (`seed=42`, `inspiration/custom_qa_split_manifest.json`): `dev=29`, `held-out=25`.

Phase-2 productive Harness² upgrades (`C4_harness2_v2`) added `backend/src/features/evaluation/metric_grounding.py` (`normalize_ascii_identifiers`, `is_leading_abstention`, `sanitize_abstention_answer`, `check_metric_specificity_and_units`, `evaluate_chunk_metric_support`), `CANDIDATE_A_GROUNDING_DIRECTIVE` + balanced `cand_b` weights (`0.42 bm25 / 0.40 vec / 0.18 neo4j`), `ReasoningMemory` filtering + clamped `seed_profile_from_lessons` bounds (`chunk_window_chars >= 3600`, `nli_strictness <= 0.78`, `hops <= 4`, `top_k <= 16`), and `synthesis_nodes.py` multimodal abstention guards + `allow_compose=True` in `expert` mode.

| Run ID | Phase | Split | Pass Rate | Numeric | Citation | Abstention | Fact Recall | Injection | Mean ms |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Live Full Suite (`B0`)** | baseline | all (`54`) | `43 / 54` (`79.6%`) | `0.919` | `0.982` | `0.944` | `0.837` | `1.000` | — |
| **`B0_baseline`** | baseline | `dev` (`29`) | `23 / 29` (`79.3%`) | `0.931` | `0.966` | `0.931` | `0.801` | `1.000` | `76,842.9` |
| **`B0_baseline`** | baseline | `heldout` (`25`) | `20 / 25` (`80.0%`) | `0.906` | `1.000` | `0.960` | `0.879` | `1.000` | `97,312.0` |
| **`C1_guardrail_harness`** | candidate | `dev` (`29`) | `26 / 29` (`89.7%`) | `0.945` | `0.983` | `0.966` | `0.840` | `1.000` | `92,744.9` |
| **`C3_composed_harness`** | candidate | `dev` (`29`) | `23 / 29` (`79.3%`) | `0.893` | `0.966` | `0.931` | `0.817` | `1.000` | `85,969.0` |
| **`C1_guardrail_harness`** | candidate | `heldout` (`25`) | `19 / 25` (`76.0%`) | `0.903` | `0.980` | `1.000` | `0.837` | `1.000` | `66,364.1` |
| **`C4_harness2_v2`** | candidate | `dev` (`29`) | **`26 / 29` (`89.7%`)** | **`0.957`** | **`1.000`** | **`1.000`** | **`0.859`** | `1.000` | `88,513.1` |
| **`C4_harness2_v2`** | candidate | `heldout` (`25`) | `19 / 25` (`76.0%`) | `0.940` | `0.940` | `0.960` | `0.796` | `1.000` | `105,451.9` |
| **Combined `C4_harness2_v2`** | candidate | all (`54`) | **`45 / 54` (`83.33%`)** | — | — | **`6/6` (`100%`)** | — | **`5/5` (`100%`)** | — |

- **Key OFAT & Phase-2 Findings (`inspiration/experiment_config_matrix.csv`, `evaluation/reports/harness2_ablation_summary.json`)**:
  - Disabling BM25 (`A3_dense_no_bm25`) caused the sharpest degradation (`4/7 = 57.1%`, `fact_recall` `0.736 -> 0.593`), and disabling vision synthesis (`A6_text_only`) dropped `numeric_accuracy` `0.952 -> 0.809`.
  - Phase-2 `C4_harness2_v2` improved combined 54-case pass rate from **`43/54 (79.63%)`** to **`45/54 (83.33%)`**, raised `dev` by **+10.4pp** (`26/29 = 89.7%`, `Single-Hop=5/5`, `Multimodal=4/4`, `Abstention=3/3`, `Injection=3/3`), raised `held-out` `numeric_accuracy` (`0.906 -> 0.940`), and achieved **`6/6` (`100.0%`)** on `Unanswerable/Abstention` across both splits. Remaining `held-out` variance stemmed from `gemini-flash-lite-latest`/`gemini-3.1-flash-lite` paraphrases on `Q04`/`Q48`/`Q49`, diagram OCR on `Q50`, and `Q21`/`Q47`.
- **Multi-Decoder Panel on `custom_qa_suite.json` (`evaluation/reports/custom_qa_llm_panel_report.json`)**: Gemini `gemini-3.1-flash-lite` **`18/22` (`81.8%`)** within 75s panel cap (`3,415.0 ms` mean), local vLLM **`5/5` (`100.0%`)** (`15,442.8 ms` mean), Groq/OpenAI `AUTH_FAILED` (`401`), Anthropic/xAI/Kaggle `SKIPPED_UNCONFIGURED`.
