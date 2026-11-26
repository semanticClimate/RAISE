# Frontend Integration & Fix Handoff Specification (`re-testing` / `origin/frontend`)

> **From:** RAISE Backend Team  
> **To:** RAISE Frontend Engineering Team (`origin/frontend` / `re-testing:frontend/`)  
> **Date:** November 26, 2026  
> **Scope:** UI Fixes (`Reasoning Chain` Blank Answer Bug, Duplicate Header), New Live Backend Endpoints, SSE/Error Contracts, and Verified QA Status.

---

## 1. Critical Issue to Fix in Frontend: `"Reasoning Chain (click to expand)"` Shown Without Answer

### Symptom Observed
On reasoning models (`DeepSeek-R1` / local vLLM), the UI intermittently displays only the collapsed **`Reasoning Chain (click to expand)`** accordion with an **empty answer body** underneath.

### Exact Root Cause & Line Numbers
Backend already strips `<think>...</think>` blocks into `plan.retrieved_evidence["reasoning_trace"]` before returning `grounded_answer` (`backend/src/features/agent/router_executor.py:463-467`). However, four frontend sites preserve the raw streamed `<think>...` buffer instead of the backend's final sanitized `grounded_answer`:

1. **`frontend/src/api/streamLineParser.ts` (Lines 152–163):**
   ```ts
   // CURRENT BUG: Compares character length!
   if (answerInMeta && (!state.fullText.trim() || answerInMeta.length > state.fullText.length)) {
     state.fullText = sanitizeStreamText(answerInMeta);
     ctx.onChunk?.(state.fullText, state.fullText);
   }
   ```
   - **Why it fails:** A streamed `<think>...</think>` trace is commonly `1,500–3,000` chars long, whereas the sanitized `meta.grounded_answer` (with `<think>` stripped) may be `50–250` chars (e.g., `• **Total Count**: 108 [1]`). Because `120 > 1800` is **`false`**, `streamLineParser.ts` refuses to overwrite `state.fullText` with the clean `meta.grounded_answer`!
   - **Suggestive Fix:** On a terminal metadata payload (`grounded_answer` / `answer` present), **always** replace `state.fullText` with sanitized `answerInMeta` (or compare lengths **after** stripping `<think>[\s\S]*?(?:<\/think>|$)`):
     ```ts
     const cleanFullWithoutThink = state.fullText.replace(/<think>[\s\S]*?(?:<\/think>|$)/gi, '').trim();
     if (answerInMeta && (!cleanFullWithoutThink || answerInMeta.trim().length > 0)) {
       state.fullText = sanitizeStreamText(answerInMeta);
       ctx.onChunk?.(state.fullText, state.fullText);
     }
     ```

2. **`frontend/src/services/chat/chatSubgraphQuery.ts` (Lines 99–106):**
   - **Current Code:** Checks `streamRes.text || accumulatedStreamText` **before** `meta.grounded_answer` / `meta.answer`.
   - **Why it fails:** If `streamRes.text` contains only raw `<think>...` or unclosed `<think>`, it wins over `meta.grounded_answer`.
   - **Suggestive Fix:** Prefer sanitized `meta.grounded_answer` / `meta.answer` first whenever non-empty:
     ```ts
     const metaAns =
       (typeof meta.grounded_answer === 'string' && meta.grounded_answer.trim()) ||
       (typeof meta.answer === 'string' && meta.answer.trim()) ||
       (typeof meta.reply === 'string' && meta.reply.trim()) ||
       '';
     const resolvedStreamText = metaAns || streamRes.text || accumulatedStreamText || '';
     ```

3. **`frontend/src/features/raise/hooks/useChatStream.ts` (Lines 293–302):**
   - **Current Code:** Checks `if (!resolvedText.trim())` before stripping `<think>...</think>`. A raw `<think>`-only string is treated as valid non-empty answer text.
   - **Suggestive Fix:** Check `resolvedText.replace(/<think>[\s\S]*?(?:<\/think>|$)/gi, '').trim()` before accepting it as rendered answer text; if empty, display the retry/empty fallback notice cleanly.

4. **`frontend/src/components/chat/AnswerMarkdown.tsx` (Lines 62–114):**
   - **Current Code:** Extracts `<think>` into `thoughtText` and strips it into `parsedContent`. When `thoughtText` is present and `parsedContent` is `""`, `<details>Reasoning Chain</details>` renders alone with zero answer blocks (`blocks = []`) and zero error/fallback notice.
   - **Suggestive Fix:** If `thoughtText && !parsedContent.trim()`, render an inline status note below `<details>` indicating synthesis is still completing (while streaming) or did not produce a final grounded answer after `<think>` (when complete).

---

## 2. Duplicate Case-Variant Request Header Bug (`frontend/src/api/client.ts`)

- **Affected File:** `frontend/src/api/client.ts` (Lines 137–146)
- **Current Issue:** Both `'X-Request-Id'` and `'X-Request-ID'` are inserted into the `headers` object literal:
  ```ts
  const headers: Record<string, string> = {
    'X-Request-Id': incomingReqId,
    'X-Request-ID': incomingReqId,
    ...
  };
  ```
  HTTP Fetch treats these as two separate keys in JS and can serialize a comma-joined header value (`"req-123, req-123"`).
- **Suggestive Fix:** Remove `'X-Request-ID'` and keep only `'X-Request-Id': incomingReqId`. The FastAPI backend middleware (`telemetry_http_middleware` in `backend/server.py`) now reads `x-request-id` case-insensitively and binds it via `ContextVar` end-to-end into `TelemetryBus` and `AcademicGraphRAGWorkflow.run()`.

---

## 3. Neutral Provider Fallback Labels (`frontend/src/services/chat/chatResponseSynthesizer.ts`)

- **Affected File:** `frontend/src/services/chat/chatResponseSynthesizer.ts` (Lines 123–158)
- **Current Issue:** When `pipeline_info` is absent on partial payloads, fallback strings default to hardcoded `'gemini'`, `'gemini-2.5-flash'`, and `'Heuristic Lexical Reranker'`.
- **Suggestive Fix:** Backend `chat_streaming.py` (Lines 447–485) already populates `pipeline_info`, `llm_provider`, `llm_model`, `encoder_model`, `reranker_model`, and `nli_verifier_model` on every live SSE completion payload. Use neutral UI fallbacks (e.g. `'Active Provider'`, `'Configured Model'`) if missing instead of hardcoded model names.

---

## 4. New Live Backend Contracts Ready for Frontend Consumption (`endpoints.ts`)

All 6 backend recommendations requested earlier are **implemented and verified live** on FastAPI `:8000`. Update `frontend/src/api/endpoints.ts` cleanly to wire them:

| Feature | Endpoint / Event | Verified Payload Contract |
|---|---|---|
| **OKF Knowledge Catalog Viz** | `GET /catalogs/viz`<br>`GET /catalogs`<br>`GET /catalogs/{filename}` | Serves interactive OKF HTML (`viz.html` / `index.html`) directly before SPA fallback; auto-regenerates when `.okf.md` is newer. Path-traversal guarded. |
| **Live Telemetry Snapshot** | `GET /api/telemetry/stats` | Returns `{"uptime_sec", "warn_count", "err_count", "http_req_count", "query_count", "recent_traces_count", "total_events_buffered", "active_ws_subscribers", "timestamp"}`. |
| **Request-ID Correlation** | `X-Request-Id` header | Case-insensitive `x-request-id` echoed in response headers and attached to all `TelemetryBus` pipeline stages via `ContextVar`. |
| **Normalized SSE Subgraph** | `POST /api/chat` (`final_meta`) | Every terminal SSE `data:` frame (`empty_drawer`, `cached`, and live `create_chat_sse_stream`) guarantees `subgraph: {"nodes": [...], "edges": [...]}` + `request_id` + `synthesis_metadata`. |
| **Real Token & Speed Telemetry** | WS `/ws/telemetry` (`llm_synthesis`) & `synthesis_metadata` | Captures real provider usage counts (`provider`, `model`, `prompt_tokens`, `completion_tokens`, `tokens_per_sec`). |
| **Unified JSON Error Envelope** | HTTP 4xx/5xx & SSE `event: error` | `{"success": false, "error": {"code": "<CODE>", "message": "...", "details": ...}}` (with `"detail"` preserved on HTTP JSON responses for backward compatibility). |

> **Frontend Endpoint Constants to Add to `frontend/src/api/endpoints.ts`:**
> ```ts
> TELEMETRY_STATS: '/api/telemetry/stats',
> CATALOGS_LIST: '/catalogs',
> CATALOGS_VIZ: '/catalogs/viz',
> CATALOG_FILE: (filename: string) => `/catalogs/${encodeURIComponent(filename)}`,
> ```

---

## 5. Backend Accuracy & Corpus Verification Summary (Nov 26, 2026)

- **Ingested Corpus Substrates:**
  - `NIPGR-22-23.pdf` (`335` Chroma vectors) + `NIPGR_BRIC_Annual_Report_2025.pdf` (`334` Chroma vectors) = **`669`** vectors (`google/embeddinggemma-2`, 768-dim).
  - Neo4j knowledge graph: **`2,332` nodes / `5,495` relationships**.
- **Recent Backend Improvements Verified:**
  - Markdown pipe-table inline column-header linearization (`Global` vs `India` column binding, eliminating transposed table reads like `54` vs `1893` and `#21`).
  - Rank-order & cohort-exclusion recency grounding (`Biological sciences` rank `#1`, Ph.D. cohort `108` excluding 2022–23 without double-subtraction).
  - Math operand metadata guard (prevents `Pages: 108–110` / `22-23` from triggering bogus deterministic sums).
  - Single-digit EasyOCR table recovery + `<think>` isolation into `reasoning_trace` + `Pages 100-101` `[Doc: ...]` sanitizer cleanup + stray unmatched `]` bracket cleanup.
  - DeepSeek-R1/QwQ `BaseLLMProvider._build_messages()` chat formatting + `temperature=0.0` deterministic synthesis.
