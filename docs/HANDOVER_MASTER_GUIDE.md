# RAISE Project Handover Master Guide

> Complete operational guide for engineers and LLM coding agents continuing work on **RAISE (Research Assessment Intelligence & Semantic Extraction)**.

---

## 1. Mission & Core Goal

RAISE is a **zero-hallucination, citation-grounded institutional GraphRAG intelligence platform** engineered across its backend and LLM orchestration pipeline by [sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops) to ingest complex multi-hundred-page annual reports, financial schedules, research publications, and scanned tables into synchronized **Dense Vector (ChromaDB)** + **Knowledge Graph (Neo4j / NetworkX)** + **Structured Facts (SQLite / PostgreSQL)** stores, and synthesize strictly traceable `[1]`, `[2]` answers verified by NLI claim entailment (`FineCat-NLI`) and deterministic arithmetic validation.

### Active Objectives Achieved
1. **Strict Zero-Hardcoding Policy (`AGENTS.md` / `GEMINI.md`)**: Zero hardcoded LLM/embedding/reranker/NER names, zero hardcoded university/institution strings, and zero leaked test datasets anywhere in `backend/src/`, `backend/tests/`, or `evaluation/*.py`. Enforced by `backend/tests/test_no_hardcoded_models.py`.
2. **Production Harness Architecture (`StageLedger`, `QueryHarnessProfile`, Contrastive Probing)**:
   - Live `StageLedger` execution tracing & `scrub_env` subprocess isolation.
   - Serializable, strictly validated `QueryHarnessProfile` (invariant vs domain levers).
   - Bounded Contrastive Propose–Probe–Compose in `expert` mode and faithfulness gate retries—automatically serialized (`probe_workers = 1`) on single-GPU local providers (`vllm`, `local`, `ollama`) to prevent KV-cache contention, while staying parallel (`probe_workers = 2`) on cloud providers.
   - Generic-archetype `ReasoningMemory` experience library.
3. **18/18 Live NIPGR Accuracy (`a088740`) — Multi-Doc Routing & Serial Roster Fixes**:
   - `search_multi_doc_balanced()` and `balance_chunks_by_doc()` (`backend/src/retrieval/fusion.py`) interleave per-document hits round-robin and guarantee minimum top-ranked representation (`min_per_doc=3`) across active documents on comparative/longitudinal queries.
   - `expand_serial_list_tails()` locates contiguous terminal tail chunks across multi-page serial lists (publications, chapters, rosters, mid-list year resets) and injects verified `[Verified Contiguous Multi-Page Roster | ...]` banners so total counts spanning multiple pages are never missed.
   - `find_entity_header_chunks()` + competing hyphenated sub-entity guard in `CrossEncoderReranker` (`0.45x` penalty when a competing hyphenated entity appears in lead text without the queried target entity).
   - Multi-doc `target_doc` safety in `router_analyzer.py` (sets `document_filter` only when `len(matched_docs) == 1`) and `intake_nodes.py` short-rewrite guard (`safe_sq` falls back to `raw_query` if coreference rewrite collapses a long query).
   - Grounding prompt & abstention hardening (`system_synthesis.py`, `synthesis_nodes.py`): strict Global-vs-domestic column binding, unique received-case summing, and stripping unrequested trailing coverage disclaimers on abstentions.
4. **Hardened Gemini & Local vLLM Routing (`a088740`)**:
   - `GeminiProvider._dead_models` caches HTTP `404` model IDs across calls, preserves error priority (`429`/`503` > timeout > `404`) so rate-limit/overload errors are never masked by a trailing 404, allows fallback across `candidate_models` on HTTP `500/502/503/504` (`gemini.py:103`), enforces a `>= 512` `maxOutputTokens` floor for thinking-capable models, and respects updated `ModelConfig.GEMINI_FALLBACK_CANDIDATES`.
   - `StageLedger` (`workflow.py:306`) aligns `max_retries_per_stage = 1 + max_retries` so full 2-retry runs never trip `LedgerInvariantError`.
   - `LocalVLLMProvider` and `CloudOpenAICompatibleProvider` enforce `temperature >= 0.05` and `frequency_penalty = 0.05` to eliminate repetitive decoding loops; `LocalVLLMProvider` defaults to `180.0s` timeout for heavy local prefill.
   - `QueryIntakeEngine.correct_spelling_and_typos` (`backend/src/features/query/intake.py`) normalizes phonetic/dyslexic typos while preserving uppercase acronyms, IDs, filenames, numbers, ranges, and years verbatim (`QueryIntakeResult.corrected_query`), and `SYSTEM_SYNTHESIS_PROMPT` rule 5 (`270` words `<= 350`) handles broad/educational framing with upfront `[n]` facts.
   - **Backend SSE & API Parity (`606369c`)**: `ChatResponse` (`schemas.py`), `query/service.py`, `chat.py`, and `chat_streaming.py` (`create_chat_raw_stream` & `create_chat_sse_stream`) now expose `corrected_query`, `command`, `stage_ledger`, `quality_gate_report`, `multimodal_active`, `reranker_mode_used`, `reranker_model_used`, `vl_escalation_reason`, `visual_evidence_pages`, and forward `req.query_images`.
   - **Parser, Retrieval, Multimodal & Math-Guard Hardening (`606369c`)**: Fixed PyMuPDF Pattern A orphan cross-page continuations (`(Contd.)` solving `Q11` RG-II/boron false abstention), `_format_ocr_markdown_tables` chart y-axis guard, `auto` visual page image extraction (`dpi=180`) + `ensure_visual_page_images()`, `is_contact_query` / `top_rrf` fixes, `task_type="qa"`, scored NetworkX seeds, unit/currency/distinct-value `_extract_math_operands` guards, offline course fast-path exclusions (`"subject area(s)"`, `"nature index"`, `"rankings"` fixing Ubuntu CI `7e`), and `metric_grounding.py` (`normalize_ascii_identifiers`, `sanitize_abstention_answer`, `check_metric_specificity_and_units`).
   - **Launcher & Sandbox Hardening (`START_RAISE.bat`, `connector/helper.ps1`)**: Removed hardcoded username, deferred `Free-Port` until actual service launch, fixed quoted `--prompt` & `--dev` arg forwarding, added `--help`/`/model` support, verified all 5 neural models in local cache, and verified sandbox E2E HTTP/chat (`200 OK`).
5. **Multimodal Vision-Language Reranking & Synthesis**:
   - Automatic escalation (`RAISE_RERANKER_POLICY=auto`) from fast text cross-encoding (`BAAI/bge-reranker-v2-m3`) to Vision-Language reranking (`jinaai/jina-reranker-m0`) when queries attach `query_images`, contain figure/chart/table cues with rendered `page_image_path` PNGs, or show low-confidence text score ambiguity.
6. **Latest `origin/frontend` Feature Sync (`c90cca8` + `bf9df53` / `90a6549`)**:
   - Synced cleanly into `re-testing/frontend/` (228 tracked files, React `19.3.1`, TypeScript `7.1.2`, Vite `8.4.6`, `npm ci` 0 vulns, `npm run typecheck` & `npm run build` `2,607` modules in `635ms` exit `0`).
   - Phase-1 (`c90cca8`): Settings FAQ modal & page (`src/features/faq/`), `PreflightChecksCard`, `StageWaterfallCard`, `AuditVerifiedClaimsCard`, `CompareScopeHeader`, `QualityGateAbstentionBanner`, `RerankerTelemetryBar`, `mermaidParser.ts`, and `imageAttachmentUtils.ts` (`MAX_QUERY_IMAGES = 4`).
   - Phase-2 (`90a6549` + PR #22 -> `bf9df53`): `corrected_query` normalization chip (`AssistantTurnItem.tsx`, `schemas/chat.ts`), updated FAQ #4 & #8 copy (`faqContent.ts`), Voice / STT / TTS `Coming Soon` badging (`VoiceInputButton.tsx`, `AssistantActionToolbar.tsx`, `VoiceTab.tsx`), and persisted client-side Dyslexia / Readability toggle (`ThemeTab.tsx`, `readabilityPreference.ts`, `globals.css`), paired with full `QueryService` telemetry parity (`df3dc2e` / PR #21 `d644fa3`).

---

## 2. Mandatory Branch Topology & Rules (`AGENTS.md` / `GEMINI.md`)

| Branch | Layout | Purpose & Strict Rules |
| :--- | :--- | :--- |
| **`origin/backend`** | **Flat root layout** (`src/`, `prompts/`, `tests/`, `app.py`, `server.py`, `requirements*.txt`, `.github/workflows/`) | Isolated backend development. **NO** `backend/` wrapper subfolder, **NO** `evaluation/` directory, **NO** frontend files, **NO** extra `*.md` files (`README.md` only). |
| **`origin/frontend`** | **Flat root layout** (`src/`, `public/`, `package.json`, `index.html`, `vite.config.ts`) | Isolated React/Vite UI development. **Backend devs/agents must NEVER edit or push to `origin/frontend`.** |
| **`re-testing`** | **Monorepo integration workbench** (`backend/`, `frontend/`, `evaluation/`, `START_RAISE.bat`) | Combines backend + frontend + evaluation suites for regression testing & benchmarking. **Zero** loose backend files (`src/`, `server.py`) at root; **zero** clutter `.md` files. Never place dual-directory mirrors at root. |
| **`main`** | **Clean production monorepo** | Updated **only** after 100% pass verification on `re-testing`. Zero exploratory `.md`, `evaluation/`, or scratch artifacts. |
| **`documents` / `handover`** | **Documentation & handover archive** | Dedicated home for extended guides, playbooks, frontend handoff docs, and benchmark reports. |

### 2.1 Code Transfer & Promotion Protocol (`origin/frontend` + `origin/backend` → `re-testing` → `origin/main`)

```text
origin/frontend (root React/Vite) ──[directory map]──► re-testing/frontend/  ──┐
                                                                               ├──► [100% Release Gate] ──► origin/main
origin/backend  (root FastAPI/RAG) ─[directory map]──► re-testing/backend/   ──┘
```

1. **Stage 1 — Isolated Workstation Development (`origin/frontend` & `origin/backend`)**:
   - **Frontend engineers** develop strictly at the root of `origin/frontend` (`src/`, `public/`, `package.json`, `vite.config.ts`). Backend developers and automation must **never** commit or open edits directly into `origin/frontend`.
   - **Backend engineers** develop at the root of `origin/backend` (`src/`, `prompts/`, `tests/`, `app.py`, `server.py`, `requirements*.txt`, `.github/workflows/`), keeping `evaluation/` and `frontend/` strictly excluded.
2. **Stage 2 — Monorepo Integration on `re-testing`**:
   - Directory-map `origin/frontend` → `re-testing/frontend/` and `origin/backend` → `re-testing/backend/` while keeping `evaluation/` and root launcher `START_RAISE.bat` at the `re-testing` monorepo root.
   - When bugfixes originate inside `re-testing/backend/`, sync only clean backend files (`src/`, `prompts/`, `tests/`, `.github/workflows/backend-ci.yml`) back to `origin/backend` in flat-root layout via PR (never pushing `evaluation/` or `frontend/` into `origin/backend`), and guard any monorepo-only `evaluation.*` tests with `try ... except ImportError:` + `pytest.mark.skipif(...)` so isolated CI exits `0`.
   - Verify `git diff --stat origin/frontend HEAD:frontend` remains empty during backend-only iterations.
3. **Stage 3 — Mandatory Quality Gate on `re-testing` (Before `origin/main`)**:
   - Zero loose duplicate backend files (`src/`, `server.py`, `main.py`) at `re-testing` root; zero extra exploratory `*.md` files outside canonical `README.md` (place extended docs on `documents` / `handover`).
   - Strictly target the canonical NIPGR corpus (`NIPGR-22-23.pdf`, `NIPGR_BRIC_Annual_Report_2025.pdf`) — zero non-NIPGR PDFs or legacy benchmark JSONs.
   - Pass `python -m py_compile`, `pytest tests/test_no_hardcoded_models.py`, GitHub Actions CI (`7a`–`7e`), live `/compare` + `/audit` + GraphRAG Q&A, RAGAS & 18/18 NIPGR benchmarks, and frontend build (`npx tsc --noEmit`, `npm run build`).
4. **Stage 4 — Promotion to `origin/main` (Production Release)**:
   - Only after 100% Stage 3 pass on `re-testing` (and verified `origin/frontend` + `origin/backend` parity), open a strictly filtered PR to `origin/main` (`.env.example`, `.gitattributes`, `.github/`, `.gitignore`, `LICENSE`, `README.md`, `START_RAISE.bat`, `backend/`, `connector/`, `frontend/` — excluding `AGENTS.md`, `GEMINI.md`, `evaluation/`, `inspiration/`, `.agents/`, `backend/evaluation/`, and scratch logs). Filtered **PR #23** ([`semanticClimate/RAISE#23`](https://github.com/semanticClimate/RAISE/pull/23), `release/main-promotion` `81eb4c2`, `338` changed files, `BAD=0`) is open for review with CI [Run 52331023114](https://github.com/semanticClimate/RAISE/actions/runs/52331023114) **✓ `success` (`38m48s`)**.

---

## Contributors

- **Renu Kumari** — Program Manager (`@rkclimate20`)
- **Siddharth Tripathi** — Full Stack Developer & Principal GraphRAG Architect ([sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops))

---

## 3. Zero-Hardcoding Model & Corpus Rules

All models resolve strictly via `from src.core.config import models` (`ModelConfig` frozen dataclass in `backend/src/core/config.py`):

| Config Constant | Default Value | Purpose |
| :--- | :--- | :--- |
| `models.LLM_PROVIDER` | `gemini` (env: `RAISE_LLM_PROVIDER` / `LLM_PROVIDER`) | Active primary provider |
| `models.LLM_MODEL_NAME` | `gemini-2.5-flash` (env: `RAISE_LLM_MODEL` / `LLM_MODEL_NAME`) | Primary LLM synthesis model default |
| `models.GEMINI_MODEL_NAME` | `gemini-2.5-flash` | Cloud Gemini synthesis default |
| `models.GEMINI_FALLBACK_CANDIDATES` | `("gemini-flash-lite-latest", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-flash-latest", "gemini-3.8-flash", "gemini-2.5-flash", "gemini-2.5-flash-lite")` | Ordered Gemini fallback list (cached against 404 via `_dead_models`) |
| `models.VLLM_MODEL_NAME` | `auto` (env: `VLLM_MODEL_NAME` / `LOCAL_LLM_MODEL`) | Auto-discovers served local vLLM model ID |
| `models.EMBEDDING_MODEL_NAME` | `google/embeddinggemma-2` | 768-dim dense embedder (falls back to `BAAI/bge-base-en-v1.5` when HF auth missing) |
| `models.RERANKER_MODEL_NAME` | `BAAI/bge-reranker-v2-m3` | Primary 8192-ctx text cross-encoder |
| `models.MULTIMODAL_RERANKER_MODEL_NAME` | `jinaai/jina-reranker-m0` | Vision-Language fallback/escalated reranker |
| `models.GLINER_MODEL_NAME` | `urchade/gliner_medium-v2.1` | Zero-shot NER entity extractor |
| `models.NLI_MODEL_NAME` | `dleemiller/finecat-nli-ultra-l` | Claim-level NLI verification gate |

Automated guard inside `backend/`:
- `python -m pytest tests/test_no_hardcoded_models.py -v`

---

## 4. Hybrid Cloud + Local vLLM Configuration

Docker on the host workstation runs the full local stack:
- **`raise-vllm-prod`**: `http://127.0.0.1:8002/v1` serving local quantized models on **NVIDIA GeForce RTX 3090 (24 GB VRAM)** (`180.0s` default timeout, `temperature >= 0.05`, `frequency_penalty = 0.05`, serialized contrastive probing).
- **`raise-redis`** (`:6379`), **`raise-postgres`** (`:5432`), **`raise-neo4j-prod`** (`:7474`/`:7687`), **`raise-cloudflared`**.

Recommended `.env` hybrid configuration to use local vLLM for internal utility tasks (saving Gemini quota/cost) while keeping Gemini available for primary synthesis or cloud failover:

```env
ALLOW_LOCAL_SOCKET_PROBES=1
RAISE_STORAGE_MODE=fast        # or 'docker' with 127.0.0.1 host overrides on Windows
TASK_POLICY_QUERY_REWRITE=vllm
TASK_POLICY_STRUCTURED_EXTRACTION=vllm
TASK_POLICY_REASONING=vllm
RAISE_RERANKER_POLICY=auto
```

Switch at runtime via CLI (`/model vllm`, `/model gemini`, `/reranker auto|text|multimodal`) or `POST /api/system/routing`.

---

## 5. GitHub Actions CI & Repository Secrets

Workflow file: `.github/workflows/backend-ci.yml` (`ubuntu-24.04`, Python `3.11`, CPU-only `torch` + `torchvision`, per-file process isolation across Steps `7a`–`7e`).

Required GitHub Repository Secrets (`Settings → Secrets and variables → Actions` on `semanticClimate/RAISE`):
- `GEMINI_API_KEY` (also wired to `GOOGLE_API_KEY` inside CI)
- `OPENAI_API_KEY`
- `GROQ_API_KEY`
- `HF_TOKEN` (unlocks gated `google/embeddinggemma-2` downloads on CI)

Without those secrets, CI tests run deterministically in offline fallback mode (`re-testing` `e754401` CI [Run 52330887703](https://github.com/semanticClimate/RAISE/actions/runs/52330887703) `success` in `43m53s`; `origin/backend` `d644fa3` CI [Run 52258258617](https://github.com/semanticClimate/RAISE/actions/runs/52258258617) `success` in `31m31s`; filtered `origin/main` PR #23 CI [Run 52331023114](https://github.com/semanticClimate/RAISE/actions/runs/52331023114) `success` in `38m48s`; local full `45/45` CI files `254 passed, 0 failed`).
