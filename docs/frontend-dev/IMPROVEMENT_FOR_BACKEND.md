# 📬 RAISE Frontend Engineering Handover & Improvement Recommendations for Backend Team

**Document Version:** 3.0 (Consolidated — Synced with `origin/frontend` `b4edd7e` & Audited against `origin/backend` `aa4dc5b` / `origin/re-testing` `48ce2ae`)  
**Date:** November 25, 2026  
**From:** RAISE Frontend Engineering Team  
**To:** RAISE Backend Engineering Team  
**Target Repository / Branches:** `origin/backend`, `origin/frontend`, `origin/re-testing`  
**Status:** Frontend Pushed (`b4edd7e` -> `origin/frontend`), Zero Hardcoded Models, Verified (`tsc --noEmit`: 0 errors, `vite build`: 201ms, 13/13 Parser/Streaming/SSR checks)  

---

## 1. Executive Summary & Audit of Recent Backend Improvements (`aa4dc5b`)

The Frontend Engineering team has fetched, audited, and synchronized with the latest backend improvements committed to `origin/backend` (specifically commit `aa4dc5b`: *feat(backend): hierarchical adaptive re-chunking, OKF v0.3 visualizer, and NIPGR 2022-23 benchmark artifacts*).

### Highlights of Backend Advances We Commend:
1. **Central Telemetry Event Bus (`src/core/telemetry_bus.py`):** The non-blocking in-memory ring buffer (up to 2,000 events) and async subscriber queues provide a rock-solid foundation for Zero-Silence Developer Observability.
2. **Antigravity Developer TUI Workbench (`src/cli/tui/*`):** The Textual + Rich interactive terminal interface (Tab 3 `[3] DATA FLOW`, Tab 5 `[5] BROWSER`, Inspector drawer) solves live observability during benchmark evaluation.
3. **Local Dev Handshake Fallback (`server.py`):** The addition of `is_local` fallback in `/ws/telemetry` allowing tokenless connections from `127.0.0.1` eliminated unnecessary authentication handshakes during rapid local iteration.
4. **OKF v0.3 Visualizer & Benchmarks:** The Cytoscape-based interactive visualizer (`data/catalogs/viz.html`) and NIPGR 2022-23 benchmark facts demonstrate significant rigor in academic fact verification.

---

## 2. Frontend Upgrades Implemented in Response to `FRONTEND_TELEMETRY_HANDOFF.md`

Every recommendation and requirement specified in the backend engineer's handoff document has been implemented, tested, and verified:

| Step | File | Implementation Details | Status |
| :--- | :--- | :--- | :--- |
| **Step 1** | `src/types/telemetry.ts` | Defined `BrowserTelemetryPayload`, `NetworkTelemetryMetadata`, `BackendPipelineStageEvent`, `TelemetryBusSnapshot`, `BackendLogEvent`, `ConnectionReadyPayload`. | ✅ Verified |
| **Step 2** | `src/services/telemetryBridge.ts` | Central singleton managing `/ws/telemetry`, offline backlog buffer (up to 150 items), `console.error`/`warn` interception with feedback loop suppression, `window.onerror` & `unhandledrejection`, Vite HMR event forwarding, and `navigator.sendBeacon` fallback to `/api/telemetry/browser`. | ✅ Verified |
| **Step 3** | `src/main.tsx` | Invoked `telemetryBridge.init()` on startup right after `cleanseLegacyStorage()`. | ✅ Verified |
| **Step 4** | `src/utils/terminalLogger.ts` | Piped `logToTerminal()` (`REQ`, `RES`, `ERR`, `SYSTEM`) into `telemetryBridge.send()`. | ✅ Verified |
| **Step 5** | `src/api/streamClient.ts` & `src/api/client.ts` | Injected `X-Request-Id` into all SSE and HTTP fetch requests to correlate frontend queries with backend pipeline execution waterfalls in Tab 3 `[3] DATA FLOW`. | ✅ Verified |
| **Step 6** | `src/services/chat/chatSubgraphQuery.ts` | Propagated `effectiveRequestId` in both request headers (`X-Request-Id`) and JSON body. | ✅ Verified |
| **Step 7** | `src/hooks/useBackendConnection.ts` | Enhanced WebSocket message receiver to parse `pipeline_stage`, `connection_ready`, `backend_log`, and dispatch custom DOM events (`raise:pipeline_stage`). | ✅ Verified |

### Major New Workstation UI Features Added:
1. **Interactive Real-Time Pipeline Waterfall Tracker (`PipelineExecutionWaterfall.tsx`):**
   - Displays real-time status (`running`, `completed`, `failed`), duration in milliseconds, and expandable metrics/payloads for each LangGraph stage: `cache_probe` ──► `gliner_ner` ──► `vector_retrieval` ──► `bm25_retrieval` ──► `graph_retrieval` ──► `rerank` ──► `llm_synthesis` ──► `quality_gate`.
   - Wired directly into `QueryLifecycleTracker` and `AssistantTurnItem` via a `[Trace ▾]` / `[Live Stages ▾]` toggle.
2. **Antigravity Developer Telemetry Workbench (`TelemetryDrawer.tsx`):**
   - Live telemetry status drawer accessible from the top navigation header (`Activity` icon) or via keyboard shortcut (`Cmd+Shift+T` / `Ctrl+Shift+T`).
   - Displays real-time WebSocket connection state, live throughput counters (Requests, Queries, Warnings, Errors), filterable event stream (`ALL`, `STAGE`, `BACKEND_LOG`, `SYSTEM`), manual test ping, and JSON diagnostics export.

---

## 3. High-Value Improvement Recommendations for Backend Engineering

Based on our testing and integration with the backend telemetry bus and GraphRAG pipelines, we propose the following 6 high-value enhancements for the backend team:

### 💡 Recommendation 1: Mount Static Endpoint for OKF Visualizer (`GET /catalogs/viz`)
* **Current State:** `data/catalogs/viz.html` and `data/catalogs/index.html` exist in the repository, but are not exposed over HTTP by `server.py`.
* **Proposed Solution:** In `server.py`, mount the catalogs directory or serve `viz.html` via a dedicated route:
  ```python
  from fastapi.responses import HTMLResponse

  @app.get("/catalogs/viz", response_class=HTMLResponse, tags=["Catalog"])
  async def serve_okf_visualizer():
      viz_path = BASE_DIR / "data" / "catalogs" / "viz.html"
      if viz_path.is_file():
          return HTMLResponse(content=viz_path.read_text(encoding="utf-8"))
      return HTMLResponse("<h3>Visualizer catalog not found</h3>", status_code=404)
  ```
* **Frontend Benefit:** Allows the frontend workstation to embed the Cytoscape OKF graph directly inside an iframe or modal tab without needing local filesystem access.

---

### 💡 Recommendation 2: Dedicated REST Telemetry Stats Endpoint (`GET /api/telemetry/stats`)
* **Current State:** Telemetry counters (`TelemetryBus.get_snapshot()`) are currently only delivered in the initial WebSocket welcome frame (`connection_ready`). If a WebSocket disconnects or if a lightweight script wants to poll health, counters cannot be read.
* **Proposed Solution:** Add a lightweight GET endpoint in `server.py`:
  ```python
  @app.get("/api/telemetry/stats", tags=["Telemetry"])
  async def get_telemetry_snapshot():
      bus = get_telemetry_bus()
      return {
          "status": "success",
          "stats": bus.get_snapshot(),
          "active_ws_subscribers": len(active_ws_subscribers),
      }
  ```
* **Frontend Benefit:** Allows the frontend Telemetry Workbench to poll stats reliably even during WebSocket reconnection intervals.

---

### 💡 Recommendation 3: Case-Insensitive Header Extraction for `X-Request-Id`
* **Current State:** In `server.py` line 777 (`telemetry_http_middleware`):
  ```python
  req_id = request.headers.get("X-Request-Id") or str(uuid.uuid4())[:8]
  ```
  While Starlette headers are case-insensitive internally, some proxy gateways or HTTP/2 client stacks normalize headers to lower-case (`x-request-id`).
* **Proposed Solution:**
  ```python
  req_id = (
      request.headers.get("x-request-id")
      or request.headers.get("X-Request-Id")
      or request.headers.get("X-Request-ID")
      or str(uuid.uuid4())[:8]
  )
  ```
  Ensure the outgoing response header sets both or standardizes on `X-Request-Id`.

---

### 💡 Recommendation 4: Include Subgraph Triples in SSE Stream Completion Payload
* **Current State:** When SSE streaming finishes, the client receives tokens and citations, but the knowledge graph subgraph nodes and edges extracted during `graph_retrieval` are not always attached to the final SSE event.
* **Proposed Solution:** In `src/features/agent/workflow.py` or `src/api/routers/chat_streaming.py`, in the final `[DONE]` metadata event, include:
  ```json
  {
    "type": "metadata",
    "subgraph": {
      "nodes": [ ... ],
      "edges": [ ... ]
    }
  }
  ```
* **Frontend Benefit:** Automatically populates the interactive 2D Knowledge Graph viewer modal without requiring an extra `/api/graph/subgraph` round-trip.

---

### 💡 Recommendation 5: Attach Token Metrics to `llm_synthesis` Pipeline Stage
* **Current State:** The `llm_synthesis` stage emits duration and status, but token metrics (`prompt_tokens`, `completion_tokens`, `model`) are not bundled into `metrics`.
* **Proposed Solution:** When emitting `emit_pipeline_stage("llm_synthesis", ...)`:
  ```python
  bus.emit_pipeline_stage(
      request_id=req_id,
      stage="llm_synthesis",
      status="completed",
      duration_ms=duration,
      metrics={
          "model": active_model_name,
          "prompt_tokens": usage.prompt_tokens,
          "completion_tokens": usage.completion_tokens,
          "tokens_per_sec": round(tokens / max(0.01, duration_sec), 1),
      }
  )
  ```
* **Frontend Benefit:** Displays live generation speed (tokens/sec) directly in both terminal TUI Tab 3 and frontend Waterfall tracker.

---

### 💡 Recommendation 6: Unify Backend JSON Error Envelopes
* **Current State:** Some backend routers return `{ "detail": "..." }` (FastAPI default), while others return `{ "error": "..." }` or `{ "status": "error", "message": "..." }`.
* **Proposed Solution:** Adopt a unified standard error shape across all endpoints:
  ```json
  {
    "error": {
      "code": "ENTITY_NOT_FOUND",
      "message": "Human-readable explanation",
      "details": { ... }
    }
  }
  ```
* **Frontend Benefit:** Enhances error mapping in `BackendErrorCard.tsx` and allows automatic user troubleshooting suggestions.

---

## 4. Verification & Testing Confirmation

All frontend changes have been tested against the production build toolchain:
- **`npm run typecheck` (`tsc --noEmit`):** 0 errors.
- **`npm run build` (`tsc -b && vite build`):** 0 errors, production bundle compiled cleanly in **201ms** (2,483 modules).
- **Parser, Streaming & React SSR Checks (`verify_frontend.ts`):** 13/13 checks passing (closed/unclosed/orphan `<think>` rescue, Markdown table preservation across bullet sanitization, SSE `delta.reasoning_content` & `event: error` frames, zero hardcoded models in schemas/detectors, React 19 `renderToStaticMarkup` verification).
- **Historical obsolete markdown documents cleaned:** Removed outdated handovers from October/early November (`docs/MESSAGE_FOR_BACKEND_DEV.md`, `docs/BACKEND_COORDINATION_HANDOVER.md`, `docs/HANDOVER_PIPELINE_PROVENANCE_AND_EXPORTS.md`, `docs/FRONTEND_TESTING_AND_BACKEND_CONNECTION_GUIDE.md`, `docs/RAISE_ARCHITECTURE_GUIDE.md`, and root `report.md`).

---

## 5. Session Update (Nov 21): Modern Web & Motion Design System

1. **Automated Two-Step Telemetry Handshake:** `telemetryBridge.ts` requests `/api/v1/auth/handshake` to obtain an ephemeral token before establishing WebSocket connectivity (`/ws/traffic?token=...`), preventing 403 handshake rejections.
2. **WCAG 2.1 Reduced Motion Support:** Global reduced-motion rules in `globals.css` dampen vestibular-triggering animations while preserving state and color transitions.
3. **CSS-First Scroll Containment & Zero-CLS Modals:** Scroll containment and scrollbar-gutter compensation in `useScrollLock.ts` prevent Cumulative Layout Shifts when opening modals.
4. **Centralized Motion Tokens:** Unified animation curves and duration budgets in `globals.css`.

---

## 6. Nov 25, 2026 Audit: `<think>` Reasoning Rescue, Token Headroom & Zero-Hardcoded Dynamic Models

### A. What Was Fixed & Pushed on `origin/frontend` (`b4edd7e`)
1. **Frontend `<think>` Rescue & Live Streaming Fallback (`src/utils/reasoningParser.ts`, `src/components/chat/AnswerMarkdown.tsx`, `src/features/raise/components/AssistantTurnItem.tsx`):**
   - Extracts `<think>`, `<thought>`, and `<reasoning>` blocks (closed, unclosed during live streaming, and orphan `</think>`) **before** `cleanRagResponseText` runs, preventing `<think>` prose mutation or blank/citation-only (`[1]`) answer bodies.
   - Moves React `useMemo` hooks before empty checks (fixing Rules of Hooks crashes when transitioning from empty to streamed tokens) and in `ControlCenterModal.tsx`.
   - When external text has no meaningful content, rescues explicit conclusions (`Final Answer:`, `Conclusion:`, `The answer is:`, `Therefore`, `In conclusion`, etc.) while protecting upstream Markdown tables, or promotes the full reasoning trace to structured Markdown with the provenance badge (`Synthesized from model reasoning chain:`).
   - While `<think>` is actively streaming (`isStreaming && isStreamingThought`), displays live tokens in real time instead of a collapsed `<details>` accordion.
   - Strips raw `<think>` tags safely from Clipboard Copy, Read Aloud (`speechUtils.ts`), and Markdown/PDF Exports (`cleanRagResponseText`).
2. **Markdown Table Preservation & SSE Streaming Compatibility (`src/utils/sanitizeStreamText.ts`, `src/utils/citationParser.ts`, `src/api/streamLineParser.ts`):**
   - Added shared `preserveMarkdownTables` helper so bullet-expansion regexes (`•`, `- **`) never split pipe-delimited table rows across newlines.
   - Added OpenAI/DeepSeek/vLLM `choices[0].delta.content`, `choices[0].message.content`, and `reasoning_content`/`reasoning` wrapping into `<think>...</think>`, plus handling for bare `event: error` frames with `message`/`detail`.
3. **Zero Hardcoded Model Names (`frontend/src/`):**
   - Removed hardcoded model slugs across `schemas/system.ts`, `useControlCenterStore.ts`, `useControlCenterSave.ts`, `keyDetector.ts`, `CloudKeysSection.tsx`, `OverviewStep.tsx`, `NeuralStep.tsx`, `LocalModelSection.tsx`, `LLMRoutingOrchestrator.tsx`, `chatResponseSynthesizer.ts`, and `exportFormats.ts` (and purged 14 unimported dead `frontend/src/` files + stale `docs/`).
   - All LLM, embedding, reranker, and NLI models now resolve dynamically from `/api/system/config`, `/api/system/models`, `/api/system/models/discovered`, `/api/system/provenance`, and `/api/system/hardware`.
4. **Control Center, Dependencies & CI Alignment:**
   - Fixed `CloudKeysSection.tsx` / `useControlCenterStore.ts` `addApiKey` ID mismatch during live key verification, fixed `START_RAISE_FRONTEND.sh` missing `fi`, updated outdated npm packages in `package.json`, and synced `package-lock.json` for `.github/workflows/frontend-ci.yml` (`npm ci`).

### B. Required Backend Changes Still Pending on `origin/backend` (`aa4dc5b`)

Read-only inspection of `origin/backend` (`aa4dc5b`) shows the backend-side reasoning fixes and dynamic fields below are **not yet committed on `origin/backend`**:

1. **Protect & Rescue `<think>` in Sanitization (`prompts/system_synthesis.py`, `src/features/agent/citation_sanitizer.py`, `src/features/agent/router_executor.py`):**
   - Currently, only `src/infrastructure/providers/deepseek.py:78-80` wraps `reasoning_content` in `<think>...</think>`.
   - `sanitize_rag_text()` (`prompts/system_synthesis.py:104`) runs bullet conversion (`re.sub(r"(^|\n)\s*[\-\*\+]\s+", r"\1• ", cleaned)` at line 168) and structural cleanup without isolating `<think>...</think>`.
   - `renumber_and_sanitize_citations()` (`src/features/agent/citation_sanitizer.py:128, 278-286`) appends `[1]` at the end of `cleaned_answer` and passes it through `sanitize_rag_text()`. If a model placed its answer exclusively inside `<think>...</think>`, stripping `<think>` later leaves an empty string or stray `[1]`.
   - **Action:** Extract `<think>...</think>` prior to sanitization/citation injection, keep reasoning intact or rescue concluding findings when external text is empty, and avoid injecting `[1]` outside a closed `</think>` with no answer text before it.
2. **Increase Reasoning Token Allocation Headroom (`src/features/agent/router_executor.py:290-291`):**
   - Currently lines 290–291 compute:
     `target_cap = 2560 if is_listing_query else 1280`
     `safe_max_tokens = min(target_cap, max(384, 7600 - est_prompt_tokens))`
   - **Action:** Increase headroom for reasoning models / multi-page synthesis up to `4096` tokens (`max(2048, min(4096, 8192 - est_prompt_tokens))`) so long table queries do not truncate before `</think>` closes.
3. **Wrap Raw Reasoning Across Providers (`src/infrastructure/providers/groq.py`, `openrouter.py`, `nvidia.py`, `src/api/routers/chat_streaming.py`):**
   - `groq.py:98, 193-194` currently assigns `msg.get("reasoning") or msg.get("reasoning_content")` directly to `content` / `reasoning_chunks` without `<think>...</think>` delimiters, while `openrouter.py` and `nvidia.py` do not read `reasoning_content` when `content` is `None`/empty.
   - **Action:** Match `deepseek.py:78-80` by wrapping fallback reasoning traces in `<think>\n{reasoning}\n</think>\n{content}` and ensure `chat_streaming.py` includes `llm_provider`, `llm_model`, and `pipeline_info` on completion events so frontend exports and provenance badges always display authoritative backend metadata.
4. **Ensure `/api/system/config` Exposes Active Local & Neural Models Dynamically (`src/features/system/config_service.py`):**
   - Since frontend no longer hardcodes any model defaults or context compatibility copy, ensure `get_current_configuration()` returns `ollama_model` / `selected_local_model` (when local engine is active) alongside `llm_model_name`, `embedding_model`, `reranker_model`, `nli_verifier_model`, and `neural_registry[].specifications`.
5. **Note on Recommendations 1–6 Above (Section 3):**
   - Checked against `aa4dc5b`: `/catalogs/viz`, `/api/telemetry/stats`, `X-Request-Id` lowercase header fallback in `server.py`, and consistent SSE `subgraph` / error envelopes are also still open for backend implementation (`origin/re-testing` `48ce2ae` connector scripts align cleanly on port `8000` `/api` & `/ws`).

The frontend (`origin/frontend` @ `b4edd7e`) is synchronized, zero-hardcoded, and ready for joint end-to-end testing with `origin/backend`!
