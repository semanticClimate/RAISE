# Frontend Integration & Fix Handoff Specification (`re-testing` / `origin/frontend`)

> **From:** RAISE Backend Team  
> **To:** RAISE Frontend Engineering Team (`origin/frontend` / `re-testing:frontend/`)  
> **Date:** November 27, 2026  
> **Scope:** UI Fixes (`Reasoning Chain` Blank Answer Bug, Duplicate Header), New Live Backend Endpoints, SSE/Error Contracts, Background Upload & Instant Library Visibility Fixes, and Verified QA Status.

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

---

## 6. Urgent UI Fixes: Screenshot Markdown Splitting, Bullet Merging & `1.` List Numbering Reset

The following 3 UI rendering defects were observed verbatim in the live chat screenshot alongside `22:24` testing on `NIPGR-22-23.pdf`:

### 6.1 Heading Split Inside `"Ph. D."` (`markdownParser.ts`)
- **Symptom:** `### Students Enrolled for Ph. D. Programme (2022-23)` renders as bold heading **`Students Enrolled for Ph`** followed by separate body text **`D. Programme (2022-23)`**.
- **Root Cause (`frontend/src/components/chat/markdown/markdownParser.ts`, Lines 110–129):**
  `sentenceSplit` matches the `(?:\.\s+)` alternation directly at `Ph.` followed by space + `D.`, splitting the academic degree mid-phrase.
- **Suggestive Fix:** Guard `(?:\.\s+)` with a negative lookbehind so academic/title abbreviations never split heading lines:
  ```ts
  // Guard common academic and honorific abbreviations (Ph. D., M. Sc., Dr., Mr., No., Fig., Vol.)
  // Replace `(?:\.\s+)` inside `sentenceSplit` with:
  (?<!\b(?:Ph|Dr|Mr|Mrs|Ms|Prof|No|Fig|Vol|Eq|St|Sr|Jr|M|B))\.\s+
  ```

### 6.2 `• Selected Students:` Swallows `1. Amrutha Laie` Inline (`citationParser.ts` + `markdownParser.ts`)
- **Symptom:** Renders **`• Selected Students: 1. Amrutha Laie: Dr. Jyothilakshmi Vadassery [1]`** on a single unordered bullet line instead of keeping `1. Amrutha Laie` as item #1 of the numbered list below `Selected Students:`.
- **Root Causes:**
  1. **`frontend/src/utils/citationParser.ts` (Lines 348–353):**
     ```ts
     /([•-])\s*(\*\*[^*]+\*\*)\s*(\[\d+\])?\s*[:—–-]?\s+/g
     ```
     The trailing `\s+` consumes `\n` / `\n\n` after `• **Selected Students**:` and replaces it with `\n  ` (2-space indent), indenting `1. Amrutha Laie...` underneath the unordered bullet.
  2. **`frontend/src/components/chat/markdown/markdownParser.ts` (Lines 263–269):**
     The `unordered-list` continuation check treats any indented line (`^\s{2,}\S`) as body continuation without excluding ordered-list items (`!/^\s*\d+\.\s+/.test(currentLine)`).
- **Suggestive Fix:**
  1. In `citationParser.ts` (Line 349), restrict trailing whitespace match to horizontal spaces (`[ \t]+`) and skip lines whose continuation starts a numbered item (`(?!\s*\d+\.\s+)`):
     ```ts
     text = text.replace(
       /([•-])\s*(\*\*[^*]+\*\*)\s*(\[\d+\])?\s*[:—–-]?[ \t]+(?!\s*(?:\n|\d+\.\s+))/g,
       '$1 $2$3:\n  '
     );
     ```
  2. In `markdownParser.ts` (Line 265), guard `unordered-list` continuation so numbered list items always start an `ordered-list` block:
     ```ts
     // Exclude numbered items like `  1. Name` from unordered continuation:
     !/^\s*\d+\.\s+/.test(currentLine)
     ```

### 6.3 Remaining List Items `2..11` All Restarted at `1.` (`citationParser.ts` + `markdownParser.ts` + `MemoizedMarkdownBlock.tsx`)
- **Symptom:** Items `2` through `11` (`Anjala K.`, `Atul Bahukhandi`, ..., `Himani Chhatwal`) all display **`1.`** in the UI instead of **`2.`, `3.`, ..., `11.`**.
- **Root Causes:**
  1. **`frontend/src/utils/citationParser.ts` (Line 357):**
     `text = text.replace(/([^\n])\n(\d+\.\s+\*\*)/g, '$1\n\n$2');` inserts blank `\n\n` lines between consecutive numbered list items.
  2. **`frontend/src/components/chat/markdown/markdownParser.ts` (Lines 219–247):**
     The `ordered-list` block parser breaks on every blank line, emitting separate single-item `ordered-list` blocks (`[{ num: '2', ... }]`, `[{ num: '3', ... }]`, etc.).
  3. **`frontend/src/components/chat/markdown/MemoizedMarkdownBlock.tsx` (Lines 52–65):**
     `<ol className="my-3 pl-6 list-decimal ...">` renders without `start={Number(block.items[0]?.num) || 1}` or `value={Number(item.num) || undefined}`, so HTML resets every `<ol>` back to `1.`.
- **Suggestive Fixes:**
  1. In `MemoizedMarkdownBlock.tsx` (Lines 52–65), preserve the parsed item number on `<ol>` and `<li>`:
     ```tsx
     <ol
       start={Number(block.items[0]?.num) || 1}
       className="my-3 pl-6 list-decimal ..."
     >
       {block.items.map((item, idx) => (
         <li key={idx} value={Number(item.num) || undefined}>
           ...
         </li>
       ))}
     </ol>
     ```
  2. In `citationParser.ts` (Line 357), avoid inserting `\n\n` when the preceding line is already a numbered item:
     ```ts
     // Keep consecutive numbered list items together (only separate prose -> first list item)
     text = text.replace(/([^\n])\n(\d+\.\s+\*\*)/g, (m, prev, next, offset, full) => {
       const lineStart = full.lastIndexOf('\n', offset) + 1;
       const prevLine = full.slice(lineStart, offset + 1);
       return /^\s*\d+\.\s+/.test(prevLine) ? `${prev}\n${next}` : `${prev}\n\n${next}`;
     });
     ```

---

## 7. Backend Runtime Fixes Completed & Re-Verified (Nov 26 Evening)

All three backend issues surfaced alongside this screenshot have been resolved and verified on `re-testing`:

1. **Cloud `expert` Mode Mid-Word Truncation (`backend/src/features/agent/router_executor.py`, Lines 405–418 & `gemini.py`, Lines 85–92):**
   - Separated local 8k context clamping (`7600 - est_prompt_tokens` when `is_local_8k`) from cloud providers (`is_expert -> 4096`, `is_listing_query -> 3072`, standard -> `2048`), and added `MAX_TOKENS` finish-reason logging in `GeminiProvider.complete()`.
   - **Live Gemini Verification:** Full 31-row Ph.D. table in `expert` mode produced **`2,501` chars (`938` completion tokens, `RETRIES: 0`)** with all `1..31` rows complete.
2. **Spurious Double Synthesis on `"2001-2002"` (`backend/src/features/evaluation/numerical_verifier.py`, Line 87):**
   - Removed `-`, `_`, `/` from the OCR digit-fusion regex so hyphenated year ranges (`2001-2002`, `2022-23`) extract individual years instead of fake composite integers (`20012002`).
   - **Live Gemini Verification:** `"Academic Courses and Training Programmes\nPh. D. Programme"` in `fast` mode completed in **1 synthesis pass (`RETRIES: 0`)** without `RuntimeFaithfulnessQualityGate` false retry.
3. **CLI Banner ChromaDB Probe (`backend/src/cli/service_runner.py`, Lines 50 & 222–249):**
   - Imported `settings` and probed `.chromadb*` / `raise_docling*` directories for non-empty vector collections. `_render_status_dashboard()` now reports `Vector Store (ChromaDB)  ✓ ACTIVE    (669 chunks | google/embeddinggemma-2)`.
4. **Full Regression & Hygiene Gate:**
   - Full `pytest` (`python -u -W default -m pytest -v -W default`): **`164 passed, 19 warnings in 500.88s`**.
   - Active ChromaDB count verified exact at **`669`** vectors (`NIPGR-22-23.pdf` `335` + `NIPGR_BRIC_Annual_Report_2025.pdf` `334`); `START_RAISE.bat --check` returned **`[CHECK_OK]`**.

---

## 8. Document Upload Visibility, Startup Latency & Library Listing Fixes (Nov 27, 2026)

### 8.1 Frontend Optimizations Implemented (Live on `origin/frontend`)

All client-side upload visibility, mount-only fetch, and startup probe bottlenecks have been implemented and verified on `frontend/`:

1. **Non-Blocking Background Upload Opt-In & 2xx Compatibility (`frontend/src/services/SourceService.ts`, `src/app/config.ts`, `src/schemas/sources.ts`):**
   - `SourceService.uploadPdfs()` now passes `background=true` (both query param and `FormData`, configurable via `options.background`) so backends supporting async ingestion return `200` (`status: "processing"`) immediately without waiting on full parsing/embedding.
   - Accepts all `2xx` responses (`uploadRes.status >= 200 && uploadRes.status < 300`) instead of `=== 200` (preventing duplicate fallback uploads to `/api/upload-academic-pdfs`), raises `config.uploadTimeoutMs` to `300000 ms` for synchronous fallback compatibility, and fixes `watchDocumentIngestionEvents()` to terminate on `'failed'`/`'error'` plus adds `trackIngestionToCompletion()` with automatic `GET /api/documents/{id}/status` polling fallback.
   - `documentsQueryOptions()` (`frontend/src/api/queryOptions.ts`) automatically polls every `2500 ms` only when any document has `status === 'processing'` or `is_ingesting === true` (`false` when idle).

2. **Show In-Progress Documents in `LibraryPickerModal.tsx`:**
   - Displays `status === 'processing'` items returned by `/api/documents` alongside ready items (sorted first with accessible `role="progressbar"` stage/percent readout and disabled `Indexing...` attach button until indexed), tracks background upload reports via `trackIngestionToCompletion()`, and gates `useQuery` on `isOpen && isConnected` so late backend startup automatically populates the modal.

3. **Eliminated Mount-Only Fetch Traps in `SettingsLibraryTab.tsx` & `useSessionSources.ts`:**
   - `SettingsLibraryTab.tsx` now subscribes directly to `useQuery(documentsQueryOptions())` gated on `isConnected`, merges optimistic/background uploads seamlessly, maps `'failed'`/`'error'` explicitly to `'error'` instead of `'ready'`, and invalidates/tracks uploads in `handleUploadFiles()`.
   - `useSessionSources.ts` now syncs `apiReadyDocs` / `apiReadyFilenames` reactively via `useQuery(documentsQueryOptions())` whenever `isConnected` becomes `true` or `['documents']` updates, and tracks background uploads to completion before marking attached sources `'ready'`.

4. **Decoupled `appMode = 'connected'` From Secondary Capability Probes (`modeStore.ts` & `SystemService.ts`):**
   - `SystemService.probeCapabilities(onReachable)` invokes `onReachable` immediately after `/api/health` (or `/health`) returns HTTP `200`, allowing `modeStore` to flip `appMode = 'connected'` and unlock `useDocumentLibrary` / `SettingsLibraryTab` / `useSessionSources` immediately in parallel with `/openapi.json`, `/api/hardware-telemetry`, and `/api/system/neo4j-status`.
   - `scheduleOfflineRetry()` now uses fast startup backoff (`800ms`, `1200ms`, `2000ms`, `3000ms`) during initial `:8000` boot.

---

### 8.2 Pending Backend Actions Required (For Backend Team on `origin/backend`)

Note: The frontend changes above are 100% backward-compatible with current synchronous `origin/backend` (`aa4dc5b`), and will unlock sub-second upload acceptance and sub-millisecond library refreshes as soon as these 4 backend bottlenecks are resolved on `origin/backend`:

1. **Immediately Show In-Progress Documents in `GET /api/documents`:**
   - `get_library_documents()` (`backend/src/api/context.py`) currently reads only `ready_documents` (`ingested_manifest.json`) and `document_metadata`, ignoring in-progress rows in `document_status` (`documents` table). Merge active `"processing"` rows (`status`, `phase`, `percent`, `progress_percent`, `progress_detail`, `is_ingesting: true`) and emit real phase updates from `AcademicPipelineIngestor.process_pdf()`.
2. **Support Optional Background Ingestion on `POST /api/upload` (`?background=true`):**
   - Save uploaded files to `data/documents/`, upsert `status: "processing"` (`phase: "uploading"`, `percent: 15`) + invalidate the documents cache, enqueue `ingest_saved_file` + `sync_rag_and_graph()` onto `DocumentService._executor`, and return HTTP `200` immediately with `status: "processing"`, `background: true`, and `reports: [{doc_id, filename, status: "processing", ...}]`.
3. **Call `invalidate_documents_cache()` in `/api/documents/scan`, `auto_synchronize_pending_documents()`, and `DocumentStoreMixin` Writes:**
   - Ensure `GET/POST /api/documents/scan` (`documents.py`), `auto_synchronize_pending_documents()` (`audit_service.py`), and DB status/metadata updates clear `_CACHED_DOCS_PAYLOAD` immediately instead of serving up to 20s stale data.
   - Sequence `auto_synchronize_pending_documents()` **before** `warmup_all_neural_models()` in `server.py:_startup_background_tasks()` so existing disk files sync immediately on boot.
4. **Remove Redundant Multi-MB `json.loads()` Calls in `get_library_documents()` & `auto_scan_and_reconcile_documents()`:**
   - Skip already-registered PDFs in `auto_scan_and_reconcile_documents()`, trust `ingested_manifest.json` `chunks_count`, and remove redundant multi-MB `*_chunks.json` / `*_triples.json` `json.loads()` loops (or cache counts by `(mtime, st_size)`).
