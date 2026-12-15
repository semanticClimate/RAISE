# RAISE Error & Incident Playbook (`ERROR_PLAYBOOK.md`)

> Every concrete failure mode diagnosed and resolved by [sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops) across Windows (RTX 3090), Linux/Docker, and Ubuntu 24.04 GitHub Actions CI for the RAISE LLM backend — with exact symptoms, root causes, code fixes, and verification commands.

---

## 1. Offline Extraction `"rate"` Substring Bug Failing Biological Queries (`test_citrate_efflux_transporter`)

### Symptom
- Under offline CI fallback (no LLM API keys configured), `query_subgraph_graphrag("what is citrate efflux transporter", ...)` returned irrelevant citations (`Agronomy 12`, `ANNEXUREZ4` financial table digits) instead of Page 22 (`OsCT1`), even though retrieval + `CrossEncoderReranker` scored Page 22 **`0.99`** at rank #1.

### Root Cause
- In `backend/src/features/agent/router_executor.py`, `is_numeric_query` checked `any(kw in q_lower for kw in [..., "rate", ...])` without word boundaries. `"rate"` matched inside **`"citrate"`**, adding `+3.0` to any sentence containing digits (`1 + 3.0 = 4.0 > 3`).

### Permanent Fix & Verification
- Replaced substring check with strict word-boundary regex `\b(?:how\s+many|...|rates?|...)\b`, added query-word coverage & chunk-rank tie-breakers, and gated `+3.0` on `overlap > 0`.
- Verified via `test_offline_extraction_does_not_misclassify_citrate_as_numeric_query` (`test_accuracy_bottlenecks_and_workflow_fixes.py`) and CI `7e` (`test_citrate_efflux_transporter PASSED` in `11.32s`).

---

## 2. Ubuntu CI `Py_FinalizeEx` `SIGABRT` Crash (`terminate called without an active exception`, Exit Code `134`)

### Symptom
- Pytest printed **`102 passed`** or **`37 passed`**, and then Python aborted during interpreter shutdown with `Fatal Python error: Aborted` / `exit code 134` after hanging ~5 minutes writing a core dump.

### Root Cause
- Loading multiple heavy C++ extensions (`torch._C`, `sklearn`/`libgomp`, `grpc._cython.cygrpc`, `chromadb`/`hnswlib`) inside a single multi-file `pytest` process caused C++ static destructor vs background thread races during `Py_FinalizeEx()`.

### Permanent Fix & Verification
- Added ChromaDB `SharedSystemClient._identifier_to_system` `.stop()` + clearing alongside Torch/Chroma/NLI singleton clearing in `backend/tests/conftest.py`.
- Pinned `OPENBLAS_NUM_THREADS=1`, `OMP_WAIT_POLICY=PASSIVE`, and `TOKENIZERS_PARALLELISM=false` and ran Steps `7a`–`7e` with per-file Python process isolation in `.github/workflows/backend-ci.yml`.

---

## 3. Pytest `Exit Code 5` (`No Tests Run`) on Isolated `origin/backend` Runs

### Symptom
- Single-file CI execution of `test_eval_bundles_and_sweeps.py` and `test_kaggle_nipgr_benchmark.py` passed collection gracefully (`0 collected / 1 skipped`), yet bash `-e` failed the workflow with **`Process completed with exit code 5`**.

### Root Cause
- Module-level `pytest.importorskip("evaluation...")` skips the entire file before item collection, returning `0 collected items` (pytest exit status `5`) when `evaluation/` is absent on flat-root `origin/backend`.

### Permanent Fix & Verification
- Wrapped monorepo `evaluation.*` imports in `try ... except ImportError:` and applied `pytestmark = pytest.mark.skipif(not _HAS_EVALUATION, reason=...)` so pytest **collects** all test items, marks them `SKIPPED`, and returns **`exit code 0`**.

---

## 4. ThreadPool `os.environ` Race in Contrastive Propose–Probe–Compose

### Symptom
- `test_live_jina_reranker_m0_if_cached_locally` passed standalone (`1 passed`) but failed (`last_rerank_mode == 'text'`) when run after earlier tests in the full suite; concurrent probes risked overwriting `RAISE_RERANKER_POLICY`.

### Root Cause
- `contrastive_harness.py` previously mutated global `os.environ["RAISE_RERANKER_POLICY"]` inside `ThreadPoolExecutor` workers, and live tests relied on ambient env state; legacy test stubs (`lambda query, candidates, ...`) also rejected unexpected `policy` kwargs.

### Permanent Fix & Verification
- Passed `plan.retrieved_evidence["reranker_policy"]` per plan and forwarded `policy` cleanly from `router_executor.py` with a `TypeError` fallback for minimal test stubs.
- Explicitly pinned `monkeypatch.setenv("RAISE_RERANKER_POLICY", "auto")` and accepted both hub ID and local resolved path in `test_multimodal_encoder_and_reranker.py`.

---

## 5. Windows ChromaDB Native Handle Locks & Sandbox Catalog Leakage

### Symptom
- Multiple `PersistentClient` dirs in one Windows process destabilized HNSW/SQLite handles; test/eval runs polluted `backend/data/catalogs/`.

### Fix & Verification
- Singleton `get_shared_chroma_client()` (`chroma.py`), `RAISE_DATA_DIR` subprocess isolation (`run_audit_corpus_harness.py`), `_resolve_sandbox_dirs()` (`catalog_extractor.py`, `storage_sync.py`), and `should_ingest()` corpus filtering.
- Verify: `python -m pytest tests/test_ingestion_edge_cases_and_isolation.py tests/test_full_system_flow_and_leak_audit.py -v`

---

## 6. Torch / HF Cache, `float16` Overflow, `JinaVL` Batch-Size-1 & Missing `torchvision`

### Symptoms & Fixes
1. **`google/embeddinggemma-2` NaN/zero vectors in `float16`**: Forced `bfloat16` / `float32` in `embeddings_mixin.py`.
2. **Missing `torchvision` on CPU CI (`EmbeddingGemma2VideoProcessor`)**: Added CPU `torchvision` wheel in `backend-ci.yml` + `ve.supports_vision_modality()` guard in `test_multimodal_encoder_and_reranker.py` + `BAAI/bge-base-en-v1.5` 768-dim fallback when `HF_TOKEN` is unconfigured.
3. **`JinaVLForRanking.compute_score()` scalar return at `len(pairs) == 1`**: Normalized scalars via `_normalize_score_output()` in `reranker.py`.
4. **VL `safetensors` key mismatch (`model.layers.*` vs `model.language_model.layers.*`)**: Dynamic key remapping in `CrossEncoderReranker._load_specific_model()`.

---

## 7. `/audit` Static Stub, `/compare` TOC Dot-Leaders & `"rti"` in `"Participation"`

### Fixes (`pdf_metric_extractor.py`, `core_commands.py`, `compare_command.py`)
- Replaced `"rti" in lower_pt` (which matched `paRTIcipation` on p. 71!) with `\b(rti|right\s+to\s+information|grievances?)\b`.
- Added `_clean_extracted_snippet()` (`[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+` + `\.{4,}` dot-leader removal) and `_is_toc_or_noise_chunk()`.
- Parsed BRIC-2025 p. 130 RTI/Grievances table (`BRIC-NIPGR: 25 RTI / 2 grievances`) + `CONTEXT_ADJUSTED` scope disambiguation.
- Replaced static `0.965` `/audit` stub with live retrieval + `ClaimLevelVerifier` / NLI + deterministic numeric tolerance.

---

## 8. SSE Mid-Stream Abort, Nginx Buffering, `/api/ready` `503`, and Docker Hostnames

- **SSE & Abort (`chat.py`, `chat_streaming.py`, `raise.conf`)**: `clear_abort()` at turn start, `request.is_disconnected()` polling, Nginx `proxy_buffering off` + `X-Accel-Buffering "no"`.
- **`GET /api/ready -> 503`**: Intended behavior until background `is_neural_stack_ready()` finishes warmup; wait or poll `/api/ready == 200` before querying cold servers.
- **Windows Host Probing Docker Stack**: Docker `.env` uses `REDIS_HOST=redis` / `POSTGRES_HOST=postgres`; when probing from Windows host (outside Docker network), set `REDIS_HOST=127.0.0.1`, `POSTGRES_HOST=127.0.0.1`, `NEO4J_URI=bolt://127.0.0.1:7687`.
