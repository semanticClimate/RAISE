# RAISE Project Handover Master Guide

> Complete operational guide for engineers and LLM coding agents continuing work on **RAISE (Research Assessment Intelligence & Semantic Extraction)**.

---

## 1. Mission & Core Goal

RAISE is a **zero-hallucination, citation-grounded institutional GraphRAG intelligence platform** engineered across its backend and LLM orchestration pipeline by [sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops) to ingest complex multi-hundred-page annual reports, financial schedules, research publications, and scanned tables into synchronized **Dense Vector (ChromaDB)** + **Knowledge Graph (Neo4j / NetworkX)** + **Structured Facts (SQLite / PostgreSQL)** stores, and synthesize strictly traceable `[1]`, `[2]` answers verified by NLI claim entailment (`FineCat-NLI`) and deterministic arithmetic validation.

### Active Objectives Achieved
1. **Strict Zero-Hardcoding Policy**: Zero hardcoded LLM/embedding/reranker/NER names, zero hardcoded university/institution strings, and zero leaked test datasets anywhere in `backend/src/`, `backend/tests/`, or `evaluation/`.
2. **Production Harness Architecture (`harness2`-Inspired)**:
   - Live `StageLedger` execution tracing & `scrub_env` subprocess isolation.
   - Serializable, strictly validated `QueryHarnessProfile` (invariant vs domain levers).
   - Bounded parallel Contrastive Propose–Probe–Compose in `expert` mode and gate retries.
   - Generic-archetype `ReasoningMemory` experience library.
   - Untruncated evidence bundle diagnostics & `k=1` parallel-vs-sequential noise-floor sweeps.
3. **Multimodal Vision-Language Reranking & Synthesis**:
   - Automatic escalation (`RAISE_RERANKER_POLICY=auto`) from fast text cross-encoding (`BAAI/bge-reranker-v2-m3`) to Vision-Language reranking (`jinaai/jina-reranker-m0`) when queries attach `query_images`, contain figure/chart/table cues with rendered `page_image_path` PNGs, or show low-confidence text score ambiguity.
4. **NIPGR Multi-Period Corpus Focus**:
   - Clean workspace containing strictly `NIPGR-22-23.pdf` and `NIPGR_BRIC_Annual_Report_2025.pdf`.
   - Verified `/compare` (`Apex Council` vs `Constituent Institute` `CONTEXT_ADJUSTED` scope disambiguation), `/audit` (real claim retrieval + NLI + numeric tolerance), and live GraphRAG Q&A.
5. **100% Green Ubuntu CI + Clean Branch Topology**:
   - `re-testing` squashed to single clean commit (`9b2b005`, CI [Run 49416083122](https://github.com/semanticClimate/RAISE/actions/runs/49416083122)).
   - `origin/backend` updated via [PR #8](https://github.com/semanticClimate/RAISE/pull/8) (`6276730`, CI [Run 49419281123](https://github.com/semanticClimate/RAISE/actions/runs/49419281123)).

---

## 2. Mandatory Branch Topology & Rules (`AGENTS.md` / `GEMINI.md`)

| Branch | Layout | Purpose & Strict Rules |
| :--- | :--- | :--- |
| **`origin/backend`** | **Flat root layout** (`src/`, `prompts/`, `tests/`, `app.py`, `server.py`, `requirements*.txt`, `.github/workflows/`) | Isolated backend development. **NO** `backend/` wrapper subfolder, **NO** `evaluation/` directory, **NO** frontend files, **NO** extra `*.md` files (`README.md` only). |
| **`origin/frontend`** | **Flat root layout** (`src/`, `public/`, `package.json`, `index.html`, `vite.config.ts`) | Isolated React/Vite UI development. **Backend devs/agents must NEVER edit or push to `origin/frontend`.** |
| **`re-testing`** | **Monorepo integration workbench** (`backend/`, `frontend/`, `evaluation/`, `START_RAISE.bat`) | Combines backend + frontend + evaluation suites for regression testing & benchmarking. **Zero** loose backend files (`src/`, `server.py`) at root; **zero** clutter `.md` files. |
| **`main`** | **Clean production monorepo** | Updated **only** after 100% pass verification on `re-testing`. Zero exploratory `.md` or scratch artifacts. |
| **`handover`** | **Documentation & handover archive** | Dedicated home for extended guides, playbooks, frontend handoff docs, and benchmark reports. |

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
   - When bugfixes originate inside `re-testing/backend/`, sync only clean backend files (`src/`, `prompts/`, `tests/`, `.github/workflows/backend-ci.yml`) back to `origin/backend` in flat-root layout via PR (never pushing `evaluation/` or `frontend/` into `origin/backend`), and guard any monorepo-only `evaluation.*` tests with `pytest.importorskip` / `pytest.mark.skipif` so isolated CI exits `0`.
   - Verify `git diff --stat origin/frontend HEAD:frontend` remains empty during backend-only iterations.
3. **Stage 3 — Mandatory Quality Gate on `re-testing` (Before `origin/main`)**:
   - Zero loose duplicate backend files (`src/`, `server.py`, `main.py`) at `re-testing` root; zero extra exploratory `*.md` files outside canonical `README.md` (place extended docs on `handover`).
   - Strictly target the canonical NIPGR corpus (`NIPGR-22-23.pdf`, `NIPGR_BRIC_Annual_Report_2025.pdf`) — zero non-NIPGR PDFs or legacy benchmark JSONs.
   - Pass `python -m py_compile`, `pytest tests/test_no_hardcoded_models.py`, full GitHub Actions CI (`7a`–`7e`), live `/compare` + `/audit` + GraphRAG Q&A, RAGAS evaluation, and live browser smoke checks (`:5173` → `:8000`) with zero broken citations or 5xx errors.
4. **Stage 4 — Promotion to `origin/main` (Production Release)**:
   - Only after 100% Stage 3 pass on `re-testing`, promote the clean monorepo tree (`backend/`, `frontend/`, `START_RAISE.bat`, `README.md`, `.gitignore`, `.env.example`, `.github/workflows/`) to `origin/main`, stripping transient evaluation dumps, scratch logs, and debug artifacts.

---

## Contributors

- **Renu Kumari** — Program Manager (`@rkclimate20`)
- **Siddharth Tripathi** — Full Stack Developer & Principal GraphRAG Architect ([sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops))

---

## 3. Zero-Hardcoding Model & Corpus Rules

All models resolve strictly via `from src.core.config import models` (`ModelConfig` frozen dataclass in `backend/src/core/config.py`):

| Config Constant | Default Value | Purpose |
| :--- | :--- | :--- |
| `models.LLM_PROVIDER` | `gemini` (env-overridable) | Active primary provider |
| `models.LLM_MODEL_NAME` | `Qwen/Qwen2.5-14B-Instruct-GPTQ-Int4` | Local vLLM default model ID |
| `models.GEMINI_MODEL_NAME` | `gemini-2.5-flash` | Cloud Gemini synthesis default |
| `models.EMBEDDING_MODEL_NAME` | `google/embeddinggemma-2` | 768-dim dense embedder (falls back to `BAAI/bge-base-en-v1.5` when HF auth missing) |
| `models.RERANKER_MODEL_NAME` | `BAAI/bge-reranker-v2-m3` | Primary 8192-ctx text cross-encoder |
| `models.MULTIMODAL_RERANKER_MODEL_NAME` | `jinaai/jina-reranker-m0` | Vision-Language fallback/escalated reranker |
| `models.GLINER_MODEL_NAME` | `urchade/gliner_medium-v2.1` | Zero-shot NER entity extractor |
| `models.NLI_MODEL_NAME` | `dleemiller/finecat-nli-ultra-l` | Claim-level NLI verification gate |

Automated guard: run `python -m pytest tests/test_no_hardcoded_models.py -v` inside `backend/`.

---

## 4. Hybrid Cloud + Local vLLM Configuration

Docker on the host workstation runs the full local stack:
- **`raise-vllm-prod`**: `http://127.0.0.1:8002/v1` serving `casperhansen/deepseek-r1-distill-qwen-14b-awq` on **NVIDIA GeForce RTX 3090 (24 GB VRAM)** (~2.4s direct latency; ~12.9s end-to-end GraphRAG query with `<think>` isolation).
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

Without those secrets, CI tests run deterministically in offline fallback mode (passing `232` tests on `re-testing` / `223` on `backend` with `0` failures).
