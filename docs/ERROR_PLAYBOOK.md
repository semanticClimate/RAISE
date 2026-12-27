# RAISE Error & Incident Playbook (`ERROR_PLAYBOOK.md`)

> Every concrete failure mode diagnosed and resolved by [sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops) across Windows (RTX 3090), Linux/Docker, and Ubuntu 24.04 GitHub Actions CI for the RAISE LLM backend — with exact symptoms, root causes, code fixes, and verification commands.

---

## 1. Multi-Document Imbalance, Serial Roster Tail Truncation & Hyphenated Entity Mismatches (`a088740`)

### Symptoms
- Cross-period / multi-document queries over both `NIPGR-22-23.pdf` and `NIPGR_BRIC_Annual_Report_2025.pdf` skewed heavily toward one document, dropping required evidence from the second report.
- Queries asking for total counts of multi-page serial lists (publications, book chapters, rosters) missed the highest serial number or trailing sub-sections (e.g., `BOOK CHAPTERS` resetting back to `1.`) because only the opening chunk was retrieved.
- Hyphenated sub-entity queries (`BRIC-NIPGR`) occasionally matched competing hyphenated entities (`BRIC-IBSD`, `BRIC-THSTI`) or collapsed when `standalone_query` over-shortened long prompts, or set a single `document_filter` prematurely when multiple documents matched.

### Root Cause & Permanent Fix
1. **`search_multi_doc_balanced()` & `balance_chunks_by_doc()` (`backend/src/retrieval/fusion.py`)**: Runs balanced per-document dense/BM25 searches interleaved round-robin when `len(active_docs) >= 2` and enforces `min_per_doc=3` representation after reranking (`retrieval_nodes.py`, `routing_planner_nodes.py`, `router_executor.py`).
2. **`expand_serial_list_tails()` (`fusion.py`)**: Detects multi-page serial list seeds, traverses contiguous section pages while stopping at new top-level institute/Patents headings, handles mid-list serial resets (`1.`), attaches terminal tail chunks (`max_tails_per_doc=2`), and prepends `[Verified Contiguous Multi-Page Roster | ... | Combined Total across segments = N]`.
3. **`find_entity_header_chunks()` & Competing Entity Penalty (`fusion.py`, `reranker.py`)**: Scans chunk headers/text for hyphenated compound tokens (`[A-Z]{2,}(?:-[A-Z]{2,})+`) normalizing PDF hyphen-space breaks, and applies a `0.45x` penalty in `CrossEncoderReranker` when a competing entity sharing the prefix appears in lead text without the queried target entity.
4. **Intake & Filter Guards (`intake_nodes.py`, `router_analyzer.py`, `synthesis_nodes.py`)**: Falls back to `raw_query` if coreference rewrite shrinks a `>=24`-char query below `max(12, len//4)`; only sets `document_filter` when `len(matched_docs) == 1`; strips spurious `"only covers up to ..."` disclaimers from abstentions.
5. **Verified via**: `tests/test_accuracy_bottlenecks_and_workflow_fixes.py` (19 passed) and `18/18` (`100%`) on `evaluation/reports/nipgr_benchmark_report.json`.

---

## 2. Gemini 404 Error Masking, Thinking-Model Truncation & vLLM Decoding Loops (`a088740`)

### Symptoms
- Deprecated/unavailable candidate model IDs in `GEMINI_FALLBACK_CANDIDATES` returned HTTP `404` on every call; worse, a trailing `404` masked an earlier `429`/`503` quota/overload error, preventing proper `ProviderRouter` failover.
- Short rewrite/classification calls (`max_tokens < 512`) truncated mid-thought on thinking-capable Gemini models.
- Local vLLM (`temperature=0.0`) occasionally emitted repetitive token loops or timed out at `90s` under heavy prefill or parallel contrastive probing.

### Permanent Fix & Verification
- Added class-level `GeminiProvider._dead_models` set caching HTTP `404` model IDs, prioritized error propagation (`429/503 = 3 > timeout/other = 2 > 404 = 1`), enforced `eff_max_tokens >= 512`, and updated `ModelConfig.GEMINI_FALLBACK_CANDIDATES` (`config.py`, `gemini.py`).
- Clamped `temperature >= 0.05` and set `frequency_penalty = 0.05` in `LocalVLLMProvider` and `CloudOpenAICompatibleProvider` (`llm.py`), raised `LocalVLLMProvider` timeout to `180.0s`, and serialized contrastive probes (`probe_workers = 1`) for `vllm`/`local`/`ollama` (`contrastive_harness.py`).

---

## 3. Offline Extraction `"rate"` Substring Bug Failing Biological Queries (`test_citrate_efflux_transporter`)

### Symptom
- Under offline CI fallback (no LLM API keys configured), `query_subgraph_graphrag("what is citrate efflux transporter", ...)` returned irrelevant citations (`Agronomy 12`, `ANNEXUREZ4` financial table digits) instead of Page 22 (`OsCT1`), even though retrieval + `CrossEncoderReranker` scored Page 22 **`0.99`** at rank #1.

### Root Cause
- In `backend/src/features/agent/router_executor.py`, `is_numeric_query` checked `any(kw in q_lower for kw in [..., "rate", ...])` without word boundaries. `"rate"` matched inside **`"citrate"`**, adding `+3.0` to any sentence containing digits (`1 + 3.0 = 4.0 > 3`).

### Permanent Fix & Verification
- Replaced substring check with strict word-boundary regex `\b(?:how\s+many|...|rates?|...)\b`, added query-word coverage & chunk-rank tie-breakers, and gated `+3.0` on `overlap > 0`.
- Verified via `test_offline_extraction_does_not_misclassify_citrate_as_numeric_query` (`test_accuracy_bottlenecks_and_workflow_fixes.py`) and CI `7e` (`test_citrate_efflux_transporter PASSED`).

---

## 4. Ubuntu CI `Py_FinalizeEx` `SIGABRT` Crash (`terminate called without an active exception`, Exit Code `134`)

### Symptom
- Pytest printed **`102 passed`** or **`37 passed`**, and then Python aborted during interpreter shutdown with `Fatal Python error: Aborted` / `exit code 134` after hanging ~5 minutes writing a core dump.

### Root Cause
- Loading multiple heavy C++ extensions (`torch._C`, `sklearn`/`libgomp`, `grpc._cython.cygrpc`, `chromadb`/`hnswlib`) inside a single multi-file `pytest` process caused C++ static destructor vs background thread races during `Py_FinalizeEx()`.

### Permanent Fix & Verification
- Added ChromaDB `SharedSystemClient._identifier_to_system` `.stop()` + clearing alongside Torch/Chroma/NLI singleton clearing in `backend/tests/conftest.py`.
- Pinned `OPENBLAS_NUM_THREADS=1`, `OMP_WAIT_POLICY=PASSIVE`, and `TOKENIZERS_PARALLELISM=false` and ran Steps `7a`–`7e` with per-file Python process isolation in `.github/workflows/backend-ci.yml`.

---

## 5. Pytest `Exit Code 5` (`No Tests Run`) on Isolated `origin/backend` Runs

### Symptom
- Single-file CI execution of `test_eval_bundles_and_sweeps.py` and `test_kaggle_nipgr_benchmark.py` passed collection gracefully (`0 collected / 1 skipped`), yet bash `-e` failed the workflow with **`Process completed with exit code 5`**.

### Root Cause
- Module-level `pytest.importorskip("evaluation...")` skips the entire file before item collection, returning `0 collected items` (pytest exit status `5`) when `evaluation/` is absent on flat-root `origin/backend`.

### Permanent Fix & Verification
- Wrapped monorepo `evaluation.*` imports in `try ... except ImportError:` and applied `pytestmark = pytest.mark.skipif(not _HAS_EVALUATION, reason=...)` so pytest **collects** all test items, marks them `SKIPPED`, and returns **`exit code 0`**.

---

## 6. ThreadPool `os.environ` Race in Contrastive Propose–Probe–Compose

### Symptom
- `test_live_jina_reranker_m0_if_cached_locally` passed standalone (`1 passed`) but failed (`last_rerank_mode == 'text'`) when run after earlier tests in the full suite; concurrent probes risked overwriting `RAISE_RERANKER_POLICY`.

### Root Cause
- `contrastive_harness.py` previously mutated global `os.environ["RAISE_RERANKER_POLICY"]` inside `ThreadPoolExecutor` workers, and live tests relied on ambient env state; legacy test stubs (`lambda query, candidates, ...`) also rejected unexpected `policy` kwargs.

### Permanent Fix & Verification
- Passed `plan.retrieved_evidence["reranker_policy"]` per plan and forwarded `policy` cleanly from `router_executor.py` with a `TypeError` fallback for minimal test stubs.
- Explicitly pinned `monkeypatch.setenv("RAISE_RERANKER_POLICY", "auto")` and accepted both hub ID and local resolved path in `test_multimodal_encoder_and_reranker.py`.

---

## 7. Windows ChromaDB Native Handle Locks & Sandbox Catalog Leakage

### Symptom
- Multiple `PersistentClient` dirs in one Windows process destabilized HNSW/SQLite handles; test/eval runs polluted `backend/data/catalogs/`.

### Fix & Verification
- Singleton `get_shared_chroma_client()` (`chroma.py`), `RAISE_DATA_DIR` subprocess isolation (`run_audit_corpus_harness.py`), `_resolve_sandbox_dirs()` (`catalog_extractor.py`, `storage_sync.py`), and `should_ingest()` corpus filtering.
- Verify: `python -m pytest tests/test_ingestion_edge_cases_and_isolation.py tests/test_full_system_flow_and_leak_audit.py -v`

---

## 8. Torch / HF Cache, `float16` Overflow, `JinaVL` Batch-Size-1 & Missing `torchvision`

### Symptoms & Fixes
1. **`google/embeddinggemma-2` NaN/zero vectors in `float16`**: Forced `bfloat16` / `float32` in `embeddings_mixin.py`.
2. **Missing `torchvision` on CPU CI (`EmbeddingGemma2VideoProcessor`)**: Added CPU `torchvision` wheel in `backend-ci.yml` + `ve.supports_vision_modality()` guard in `test_multimodal_encoder_and_reranker.py` + `BAAI/bge-base-en-v1.5` 768-dim fallback when `HF_TOKEN` is unconfigured.
3. **`JinaVLForRanking.compute_score()` scalar return at `len(pairs) == 1`**: Normalized scalars via `_normalize_score_output()` in `reranker.py`.
4. **VL `safetensors` key mismatch (`model.layers.*` vs `model.language_model.layers.*`)**: Dynamic key remapping in `CrossEncoderReranker._load_specific_model()`.

---

## 9. `/audit` Static Stub, `/compare` TOC Dot-Leaders & `"rti"` in `"Participation"`

### Fixes (`pdf_metric_extractor.py`, `core_commands.py`, `compare_command.py`)
- Replaced `"rti" in lower_pt` (which matched `paRTIcipation` on p. 71!) with `\b(rti|right\s+to\s+information|grievances?)\b`.
- Added `_clean_extracted_snippet()` (`[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+` + `\.{4,}` dot-leader removal) and `_is_toc_or_noise_chunk()`.
- Parsed BRIC-2025 p. 130 RTI/Grievances table (`BRIC-NIPGR: 25 RTI / 2 grievances`) + `CONTEXT_ADJUSTED` scope disambiguation.
- Replaced static `0.965` `/audit` stub with live retrieval + `ClaimLevelVerifier` / NLI + deterministic numeric tolerance, plus backtick-wrapped `active_docs` and clean GFM table formatting in `core_commands.py`.

---

## 10. SSE Mid-Stream Abort, `<think>` Bleed, Nginx Buffering, `/api/ready` `503`, and Docker Hostnames

- **SSE & Abort (`chat.py`, `chat_streaming.py`, `raise.conf`)**: `clear_abort()` at turn start, `request.is_disconnected()` polling, Nginx `proxy_buffering off` + `X-Accel-Buffering "no"`.
- **Frontend `<think>` Bleed (`streamLineParser.ts`, `chatSubgraphQuery.ts`, `useChatStream.ts`)**: Prefer sanitized `grounded_answer` over raw `<think>` buffers when terminal metadata arrives.
- **`GET /api/ready -> 503`**: Intended behavior until background `is_neural_stack_ready()` finishes warmup; wait or poll `/api/ready == 200` before querying cold servers.
- **Windows Host Probing Docker Stack**: Docker `.env` uses `REDIS_HOST=redis` / `POSTGRES_HOST=postgres`; when probing from Windows host (outside Docker network), set `REDIS_HOST=127.0.0.1`, `POSTGRES_HOST=127.0.0.1`, `NEO4J_URI=bolt://127.0.0.1:7687`.

---

## 11. Gemini `HTTP 503` `ENDPOINT_UNREACHABLE` Short-Circuit, `StageLedger` Retry Budget (`3 > 2`), & Doc Alias Citation Rejection

### Symptoms & Root Causes
1. **Gemini 503 Short-Circuit (`backend/src/infrastructure/providers/gemini.py:103`)**: `http_client.py` classified `HTTP 503` as `ENDPOINT_UNREACHABLE`, causing `gemini.py:103` to abort `candidate_models` before reaching `gemini-flash-lite-latest` / `gemini-2.5-flash-lite`, forcing a 60s Gemini cooldown and sending 7k-token cloud prompts to 8k-ctx local vLLM (`HTTP 400` + `180s` timeout).
2. **`StageLedger` Retry Budget Mismatch (`backend/src/features/agent/workflow.py:306`)**: `StageLedger(..., max_retries_per_stage=2)` conflicted with `max_retries=2` (1 initial + 2 retries = 3 visits), raising `LedgerInvariantError: exceeded retry budget (3>2)`.
3. **Chunk Alias vs ChromaDB Filename Mismatch (`evaluation/kaggle_nipgr_benchmark.py`)**: `NIPGR_22_23_chunks.json` mapped to underscores (`NIPGR_22_23.pdf`) while ChromaDB & `backend/data/documents/` store hyphens (`NIPGR-22-23.pdf`), causing `CitationValidator` to reject valid citations (`cit=0.00`).

### Permanent Fixes & Verification
- Allowed `candidate_models` fallback on HTTP `500/502/503/504` in `gemini.py:103`, aligned `max_retries_per_stage = 1 + max_retries` in `workflow.py:306`, and added `resolve_local_doc_map()` + `reverse_doc_map` in `evaluation/kaggle_nipgr_benchmark.py`.
- Verified via `tests/test_no_hardcoded_models.py tests/test_kaggle_nipgr_benchmark.py tests/test_stage_ledger_and_scrub_env.py tests/test_provider_router_resilience.py` (`18 passed in 26.30s`) and `custom_qa_live_report.json` (`43/54`, citation grounding `0.982`).

---

## 12. PyMuPDF Orphan Continuation Loss (`Q11`), Offline `"subject"` Hijack on Ubuntu CI `7e`, Math-Operand False Positives (`Q37`/`Q52`), and SSE Parity (`606369c`)

### Symptoms & Root Causes
1. **Orphan Cross-Page Prose Swallowed by Pattern A (`backend/src/parsers/pymupdf_engine.py`)**: `len(pi_matches) >= 2` collapsed orphan cross-page continuation paragraphs (e.g., `NIPGR-22-23.pdf` p.19 `RG-II` / `boron-mediated dimerisation` / `mur1`) into `title_blocks` and truncated them to `[:65]`, causing `Q11` false abstention (`cit=0.0, abst=0.0`).
2. **Offline Course Fast-Path Hijacking Nature Index (`backend/src/features/agent/router_executor.py`)**: In Ubuntu CI `7e` (`NO_LLM_AVAILABLE`), `"subject"` inside `"subject areas"` triggered the offline course/degree fast-path on `test_nipgr_nature_index_rankings_table`, returning PhD pages (`p021`, `p016`) instead of Page 9.
3. **Contact-Query & Math-Operand False Positives (`search_mixin.py`, `router_analyzer.py`)**: Standalone `"number"`/`"cell"`/`"call"` in `is_contact_query` boosted contact chunks by `+0.20` on `Q10` (`"number of QTLs"`), while `_extract_math_operands()` generated bogus `[DETERMINISTIC VERIFIED CALCULATION]` blocks (`GROWTH_RATE = +0.00%` on `Q37`; `SUM 14+1+3=18` on `Q52` rupees).
4. **SSE `query_images` & Telemetry Parity (`chat_streaming.py`, `schemas.py`)**: Non-streaming `ChatResponse` emitted `stage_ledger`, `reranker_mode_used`, `visual_evidence_pages`, and forwarded `query_images`, whereas `create_chat_raw_stream` / `create_chat_sse_stream` omitted `query_images` and telemetry fields, and `corrected_query` was not yet exposed at the API layer.

### Permanent Fixes & Verification
- Emitted orphan leading continuations as `(Contd.)` sections (`last_meaningful_heading`), guarded `_format_ocr_markdown_tables` against chart y-axis tick grids, and enabled `_extract_visual_page_images()` (`dpi=180`) + `ensure_visual_page_images()` when `rerank_policy != "text"` (`pipeline.py`, `reranker.py`).
- Excluded `"subject area(s)"`, `"nature index"`, and `"rankings"` from the offline course fast-path (`router_executor.py`), tightened `_extract_math_operands()` with currency/unit/distinct-value checks, and added `metric_grounding.py` (`check_metric_specificity_and_units`, `sanitize_abstention_answer`).
- Exposed `corrected_query`, `command`, `stage_ledger`, `quality_gate_report`, `multimodal_active`, `reranker_*`, `visual_evidence_pages`, and `query_images` forwarding across `schemas.py`, `service.py`, `chat.py`, and `chat_streaming.py`.
- **Verified**: `re-testing` (`606369c`) GitHub Actions Run `52078161886` (**✓ `success` in `56m19s`**) and `origin/backend` (`c657fb2`) Run `52078178097` (**✓ `success` in `32m53s`**).
