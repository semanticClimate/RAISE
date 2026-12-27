# RAISE — Backend Operational Guide (`TEMP_README.md`)

> **Research Assessment Intelligence & Semantic Extraction (RAISE)**  
> Multi-hop GraphRAG, layout-aware document ingestion, policy-driven text/VL reranking, and runtime LLM entailment verification engine maintained by [sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops).

---

## System Architecture

```text
Internet
    │  HTTPS :443 (REST, SSE Stream, WebSocket Telemetry)
    ▼
  Nginx / Reverse Proxy       TLS 1.2/1.3, tiered limit_req_zone (429 JSON), SSE buffering off
    │  HTTP (:8000)
    ▼
  Uvicorn / Gunicorn          Proxy-aware ASGI server (FORWARDED_ALLOW_IPS / RAISE_TRUSTED_PROXIES)
    │
  FastAPI Gateway             REST API (/api/*), SSE chat stream, WS telemetry, SPA mount
    │
    ├──► Preflight & Ledger   Config/storage checks (/api/preflight) + StageLedger request tracing
    │
    ├──► Background Ingest    Async PDF parsing, dynamic entity/period resolution, atomic run-marks
    │
    └──► LangGraph Workflow   18-node cyclical multi-hop orchestration & runtime quality gate
           │
           ├──► Retrieval & Fusion     Parallel Vector + BM25 Lexical + DuckDB SQL + Neo4j/NetworkX + RRF
           ├──► Neural Scoring Stack   Dense Embedding + Dynamic Text/VL Reranker (auto | text | multimodal)
           └──► Synthesis & Gate       ProviderRouter Failover + NLI Entailment & Numeric Verifier
```

---

## Local Development Setup

### Prerequisites
- **Python**: `3.11+` (CUDA PyTorch optional; CPU fallback is fully supported for API, tests, and CI)
- **Node.js**: `>=20.18.0`, **npm**: `>=10.0.0` (frontend runs React `19.3.1`, TypeScript `7.1.2`, Vite `8.4.4`, Tailwind CSS `4.3.5`)
- **Optional Local Services**: Neo4j (`bolt://localhost:7687`), Redis (`6379`), PostgreSQL (`5432`), or vLLM (`:8002`) / Ollama (`:11434`). With `RAISE_STORAGE_MODE=fast`, RAISE automatically operates with local ChromaDB, SQLite, FakeRedis, and NetworkX.

### 1. Configure Environment
Copy `.env.example` at the repository root to `.env` (or `backend/.env`) and set at least one configured inference provider (e.g., `GEMINI_API_KEY`, `GROQ_API_KEY`, or `VLLM_BASE_URL` / `OLLAMA_BASE_URL`):

```powershell
copy .env.example .env
```

### 2. Verify Readiness (Preflight)
Run the launcher dry-run check before starting services:

```powershell
.\START_RAISE.bat --check
```

Or run preflight directly in Python:

```powershell
python -c "import sys; sys.path.insert(0, 'backend'); from src.core.preflight import run_preflight; print(run_preflight().to_dict())"
```

### 3. Start Backend & Launcher Modes (`START_RAISE.bat` & `connector/helper.ps1`)
`START_RAISE.bat` forwards all CLI flags safely via `connector/helper.ps1` (supporting `$env:VIRTUAL_ENV`, `$env:CONDA_PREFIX`, `miniforge3`, `mambaforge`, `Python313`, and `$env:RAISE_DATA_DIR`, and deferring `Free-Port` cleanup until right before launching `service_runner.py` so diagnostic flags never kill active servers):

- **Interactive Browser + Live Stream (default)**: `.\START_RAISE.bat` (supports `--browser`, `--fast`, `--docker`, `--cloud`, `--cdp`; last-flag-wins precedence on `--no-browser --browser`).
- **Interactive 5-Tab TUI Workbench**: `.\START_RAISE.bat --tui` (or `--tui --no-browser`).
- **Headless / Terminal-First** (defers Vite until `/browser` or `:open-browser`): `.\START_RAISE.bat --no-browser` (aliases: `-nb`, `--nobrowser`).
- **Forensic Dev Studio**: `.\START_RAISE.bat --dev` (forwards arguments to `dev_main.py`).
- **Session LLM Override**: `.\START_RAISE.bat /model <provider> [model]` (or `/model` inside REPL/TUI).
- **Non-Destructive Diagnostics & One-Shot Query** (skip interactive prompts and `.env` / `docker compose` mutations): `--help` (`-h`, `/?`), `--check` (`--dry-run`), `--doctor`, `--status` (`-s`), `--verify`, `--prompt "<query>"` (`-p`).
- **Default Fast Substrate**: Sets `RAISE_SUBSTRATE_MODE=fast`, `RAISE_STORAGE_MODE=fast`, `USE_FAKEREDIS=true`, and `ENABLE_REDIS=false` in `fast` mode (`true` in `docker`/`cloud`), and reports all 5 neural models (`EMBEDDING`, `RERANKER`, `MULTIMODAL_RERANKER`, `GLINER`, `NLI`) as `[CACHED]` or `[ON-DEMAND]`.
- **Direct FastAPI Server** (from `backend/`):

```powershell
python -m uvicorn server:app --host 0.0.0.0 --port 8000 --reload
```

Operational probes (verified `200 OK` in isolated sandbox E2E smoke along with `GET /api/system/config`, `GET /api/documents/manifest`, and `POST /api/chat` grounded/`/audit`/`/compare`):
- `GET /api/health` — Subsystem connectivity, network LAN metadata, and hardware telemetry
- `GET /api/ready` — Neural inference warmup readiness (`200` ready / `503` warming up)
- `GET /api/preflight` — Configuration, writable volume, and dependency check (`200` / `503`)
- `GET /api/telemetry/stats` — Request counters, error rate, and WebSocket subscriber metrics

### 4. Run Automated Tests
From `backend/`:

```powershell
# Zero-hardcoding, ingestion isolation, and core contract checks
python -m pytest tests/test_no_hardcoded_models.py tests/test_ingestion_edge_cases_and_isolation.py tests/test_api_sse_lifecycle_and_concurrency.py -v

# Non-heavy local suite (212 passed at a088740; full 45/45 CI suite 7a..7e verified 254 passed at 606369c)
$env:ENABLE_REDIS="false"; python -m pytest tests/ --ignore=tests/test_nipgr_22_23_benchmarks.py --ignore=tests/test_nipgr_annual_report_benchmarks.py --ignore=tests/test_multimodal_encoder_and_reranker.py -q -ra
```

---

## Antigravity App / IDE / CLI & Workspace MCP Setup

The workspace ships a secret-free MCP manifest at [`.agents/mcp_config.json`](../.agents/mcp_config.json) using environment variable placeholders (`${RAISE_WORKSPACE_ROOT}`, `${RAISE_FRONTEND_URL}`, `${RAISE_API_URL}`).

1. **Antigravity IDE / App**:
   - Open the repository root (`raise/`) as the workspace.
   - Antigravity automatically discovers workspace MCP entries in `.agents/mcp_config.json` alongside user-level MCP settings (`~/.gemini/config/mcp_config.json`).
   - Verify no literal API keys exist in `.agents/mcp_config.json`; keep all provider credentials strictly in `.env`.
2. **Antigravity CLI (`agy`) & Live Browser Checks**:
   - Start Chrome with remote debugging or run `.\START_RAISE.bat --cdp` so the `chrome-devtools` MCP server (`npx -y chrome-devtools-mcp@latest --autoConnect`) attaches to the live `:5173` session.
   - Use `filesystem`, `git`, and `fetch` stdio MCP servers for workspace inspection and local REST probe checks (`http://localhost:8000/api/preflight`).

---

## Running NIPGR Ingestion

The active verified repository corpus resides strictly in `backend/data/documents/`:
- `NIPGR-22-23.pdf` (Constituent Institute Annual Report, 2022-23)
- `NIPGR_BRIC_Annual_Report_2025.pdf` (BRIC Apex Council Annual Report covering BRIC-NIPGR, 2025)

### Option A: Upload & Scan via API
- **Background upload**: `POST /api/upload?background=true` (returns `status="processing"`; stream progress via `GET /api/documents/{doc_id}/events`)
- **Directory rescan**: `POST /api/documents/scan`

### Option B: CLI / Python Pipeline Ingestion
From `backend/`:

```powershell
python -m src.features.ingestion.pipeline
```

Programmatic ingestion with atomic completion markers (`skip_if_complete=True`):

```python
from pathlib import Path
from src.features.ingestion.pipeline import AcademicPipelineIngestor

with AcademicPipelineIngestor(download_dir=Path("data/documents")) as ingestor:
    result = ingestor.process_pdf(
        pdf_path=Path("data/documents/NIPGR-22-23.pdf"),
        max_pages=None,          # None = parse all pages
        engine="fast",           # "fast" (PyMuPDF) | "docling" | "auto"
        full_potential=False,    # True enables late chunking & visual page PNGs
        skip_if_complete=True,   # Reuses cached artifacts when input + config digests match
    )
```

### Option C: Isolated Evaluation Corpus Harness
From the repository root (isolated from production ChromaDB and `backend/data/catalogs/`):

```powershell
python evaluation/run_audit_corpus_harness.py --corpus-dir backend/data/documents --max-pages 0 --persist-eval-dir evaluation/.eval_corpus_cache --with-qa
```

---

## Production Deployment (Nginx + FastAPI)

### 1. Multi-Stage Docker Build
`backend/Dockerfile` compiles the Rust acceleration crate (`rust/raise_engine`) via `maturin` and packages a slim Python runtime:

```bash
cd backend
docker build -t raise-backend:latest .
# CUDA build:
docker build --build-arg TORCH_INDEX_URL=https://download.pytorch.org/whl/cu124 -t raise-backend:gpu .
```

### 2. Reverse Proxy & ASGI Stack
Deploy with `backend/deploy/nginx/docker-compose.nginx.yml` and `backend/deploy/nginx/raise.conf`:
- **Nginx Edge (`:80 -> :443`)**: TLS 1.2/1.3 termination, HSTS/frame security headers, tiered `limit_req_zone` (`raise_api_limit` 20 r/s, `raise_chat_limit` 3 r/s, `raise_upload_limit` 2 r/s returning JSON `429`), WebSocket upgrade (`/ws/`), and **zero-buffering SSE** (`proxy_buffering off`, `proxy_cache off`, `chunked_transfer_encoding on`, `X-Accel-Buffering: no`) for `/api/chat` and `/api/documents/{id}/events`.
- **FastAPI ASGI Upstream**: Proxy-header aware (`--proxy-headers`, `FORWARDED_ALLOW_IPS`, `RAISE_TRUSTED_PROXIES`) with persistent volumes for `data/`, `models/`, and `.runtime/`.
- **Storage & Graph Substrates**: Set `RAISE_STORAGE_MODE=docker` to bind PostgreSQL, Redis, Neo4j (`:7687`), and ChromaDB (`RAISE_DATA_DIR`).

---

## Slash Commands Matrix

### Research & Chat API Commands (`src/features/commands`)

| Command | Syntax | Purpose | Key Output / Telemetry |
| :--- | :--- | :--- | :--- |
| **`/compare`** | `/compare [focus\|year]` | Multi-dimensional comparison across two attached PDFs (`research`, `academics`, `governance`, `finance`, `infrastructure`) | Scope-tagged factsheet (`apex_council` vs `constituent_institute`), `CONTEXT_ADJUSTED` badges, deterministic deltas, page image previews |
| **`/audit`** | `/audit [claim or section]` | Deep anti-hallucination factual & numerical verification against indexed chunks | `verified_claims`, NLI + numeric tolerance verdicts, chunk page citations, `traceability_score`, honest `INSUFFICIENT_EVIDENCE` fallback |
| **`/boost`** | `/boost [fast\|expert\|clear\|status]` | Hardware acceleration, Rust SIMD check, cache optimizer & dynamic provider chain | CPU/RAM/GPU telemetry, Rust/GGAHC tier, live `ProviderRouter` fallback chain |
| **`/browser`** | `/browser [url or query]` | Supplemental external web fetch with explicit provenance tagging | Citations labeled `EXTERNAL_SUPPLEMENTED` |
| **`/help`** | `/help` | Interactive slash command reference card | Command table & usage examples |

### Terminal Studio & TUI Commands (`src/cli/console_ui.py` & `src/cli/tui/commands.py`)

| Command / Key | Syntax | Action |
| :--- | :--- | :--- |
| **`/model`** | `/model [provider] [model]` | Inspect or switch active LLM provider/model and sync `/api/system/routing` |
| **`/reranker`** | `/reranker [auto\|text\|multimodal] [model]` | Switch reranker policy or checkpoint dynamically |
| **`/mode`** | `/mode [fast\|expert]` or `/mode substrate [fast\|docker\|cloud]` | Switch reasoning depth or storage substrate |
| **`/keys`** (`/apikey`) | `/keys [provider] [key] [--save]` | Inspect masked API keys or update runtime/`env` keys |
| **`/assets`** | `/assets` | Report cached vs missing Hugging Face model footprints via `/api/system/preflight-assets` |
| **`/verify`** | `/verify` | Run `run_preflight()` plus live `/api/preflight` and `/api/ready` checks |
| **`/browser` / `/no-browser`** | `/browser` \| `/no-browser` | Launch Web UI (`:5173`) or toggle headless terminal-only mode |
| **`/docs`, `/attach`, `/detach`** | `/attach <index\|name>` \| `/detach` | List indexed PDFs and scope queries to specific workspace documents |
| **`/status`, `/doctor`, `/sessions`** | `/status` \| `/doctor` \| `/sessions [latest\|id]` | Health snapshot, endpoint probe, and chat session resume |
| **TUI Ex Commands** | `:copy`, `:filter all\|warn\|err`, `:open-browser --cdp`, `:dump-debug`, `:q` | Clipboard diagnostic snapshot, log filtering, CDP browser launch, debug bundle, graceful shutdown |

---

## Known Constraints

1. **Scanned Image Tables & Cover-Only Pages**: Fast PyMuPDF extraction yields zero text on rasterized cover pages and can introduce OCR character noise on scanned financial schedules. Use `engine="docling"` or `full_potential=True` with visual page PNGs + VL reranking for table-heavy scanned pages.
2. **Windows ChromaDB Native Client Isolation**: Opening multiple distinct `chromadb.PersistentClient` paths inside one Windows Python process destabilizes native HNSW handles. Keep isolated evaluation corpora in separate processes using `RAISE_DATA_DIR` / `CHROMA_PERSIST_DIRECTORY`.
3. **Large-Document Fast Path (`> 40` pages)**: When `total_doc_pages > 40` and `full_potential=False`, the pipeline skips heavy per-chunk GLiNER passes to keep ingestion bounded.
4. **GPU VRAM Co-Location**: Hosting local vLLM alongside local dense embeddings, cross-encoder/VL reranking, and NLI verification requires tuning `--gpu-memory-utilization` or offloading auxiliary models to CPU/cloud providers.
5. **Corpus & Catalog Isolation Guards**: `should_ingest()` skips benchmark/evaluation filenames, and `_resolve_sandbox_dirs()` keeps test OKF catalog writes isolated from production `backend/data/catalogs/`.

---

## Contributors

- **Renu Kumari** — Program Manager
- **Siddharth Tripathi** — Full Stack & Principal GraphRAG Architect ([sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops))

---

## Configurable Models & Swappable Parameters (`ModelConfig`)

All defaults live strictly in `backend/src/core/config.py` (`ModelConfig`) and can be overridden via `.env` without modifying source code:

| Component | Default (`ModelConfig`) | Environment Override(s) | Swappable Alternatives / Notes |
| :--- | :--- | :--- | :--- |
| **Primary LLM Provider** | `gemini` | `RAISE_LLM_PROVIDER`, `LLM_PROVIDER` | `vllm`, `groq`, `openai`, `deepseek`, `openrouter`, `ollama`, `anthropic`, `mistral`, `cohere`, `nvidia` |
| **Primary LLM Model** | `gemini-2.5-flash` | `RAISE_LLM_MODEL`, `LLM_MODEL_NAME` | `VLLM_MODEL_NAME` defaults to `auto`; `GEMINI_FALLBACK_CANDIDATES` includes `gemini-flash-lite-latest`, `gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`, `gemini-flash-latest`, `gemini-3.8-flash`, `gemini-2.5-flash`, `gemini-2.5-flash-lite` |
| **Dense Embedding Model** | `google/embeddinggemma-2` | `RAISE_EMBEDDING_MODEL`, `EMBEDDING_MODEL` | `BAAI/bge-large-en-v1.5`, `BAAI/bge-base-en-v1.5`, `BAAI/bge-m3`, `sentence-transformers/all-MiniLM-L6-v2` |
| **Text Reranker Model** | `BAAI/bge-reranker-v2-m3` | `RAISE_RERANKER_MODEL`, `RERANKER_MODEL` | `cross-encoder/ms-marco-MiniLM-L-6-v2`, `BAAI/bge-reranker-large` |
| **Multimodal VL Reranker** | `jinaai/jina-reranker-m0` | `RAISE_MULTIMODAL_RERANKER_MODEL` | Vision-language page + text reranker (`BAAI/bge-visualized-m3`) |
| **Reranker Policy** | `auto` | `RAISE_RERANKER_POLICY` | `auto`, `text`, `multimodal` |
| **Multimodal Vision Embed** | `false` | `RAISE_EMBEDDING_MULTIMODAL_VISION` | `true` / `false` (enables visual page PNG indexing) |
| **Entity Extractor (NER)** | `urchade/gliner_medium-v2.1` | `RAISE_GLINER_MODEL`, `GLINER_MODEL` | Any compatible GLiNER checkpoint |
| **NLI Entailment Gate** | `dleemiller/finecat-nli-ultra-l` | `RAISE_NLI_MODEL`, `NLI_MODEL` | Any Hugging Face NLI cross-encoder |
| **Storage Mode** | `auto` | `RAISE_STORAGE_MODE` | `auto`, `fast` (SQLite/NetworkX/FakeRedis), `docker`, `cloud` |
| **Data & Vector Volume** | `backend/data` | `RAISE_DATA_DIR`, `CHROMA_PERSIST_DIRECTORY` | External mount path for isolated vector & page-image storage |
