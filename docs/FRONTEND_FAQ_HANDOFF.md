# Frontend Handoff: FAQ Section Spec & Backend API Sync Guide

> **Status — IMPLEMENTED (`origin/frontend` `c90cca8`, synced into `re-testing/frontend/`):** Originally prepared on the backend & LLM engineering side by [sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops). All FAQ, telemetry waterfall, preflight, `/audit`, `/compare`, and pasted-image multimodal features below are now live on `origin/frontend` (`c90cca8`).
>
> **Status — Phase-2 Frontend Follow-Up (`origin/frontend` `90a6549` + latest dep upgrades)**:
> 1. **`corrected_query` normalization chip**: Added across `SubgraphQueryResponseSchema`, `AgentQueryResponseSchema` (`src/schemas/chat.ts`), `streamLineParser.ts`, `chatResponseSynthesizer.ts`, `sessionStorageUtils.ts`, and `AssistantTurnItem.tsx`.
> 2. **FAQ #4 copy** (`src/features/faq/faqContent.ts`): Distinguishes out-of-corpus abstention (`unable_to_verify` / `empty_workspace`) from task-boundary limits; broad/educational queries provide verified excerpts upfront.
> 3. **FAQ #8 copy** (`src/features/faq/faqContent.ts`): Documents `QueryIntakeEngine.correct_spelling_and_typos`, Text + pasted/uploaded images only, STT/TTS Coming Soon, and dyslexia/readability roadmap.
> 4. **Voice / STT / TTS controls**: Badged and disabled as `Coming Soon` in `VoiceInputButton.tsx`, `AssistantActionToolbar.tsx`, and `VoiceTab.tsx`.
> 5. **Client-side Dyslexia / Readability toggle**: Added in Settings (`ThemeTab.tsx`), `src/utils/readabilityPreference.ts`, `localStorage` key `raise_readability_mode`, and `data-readability="dyslexia"` styling in `src/styles/globals.css`.
> - **Backend Contract Note (`origin/backend` `c657fb2` -> RESOLVED in `df3dc2e` / PR #21 `d644fa3`)**: `src/features/query/service.py` (`_format_frontend_payload`, `execute_query`, `stream_query_events`, `execute_subgraph_workflow`) now forwards `command`, `stage_ledger`, `reranker_mode_used`, `reranker_model_used`, `vl_escalation_reason`, `visual_evidence_pages`, `synthesis_metadata`, `multimodal_active`, `corrected_query`, and `quality_gate_report` (verified in `test_api_sse_lifecycle_and_concurrency.py`).
> - **Final E2E Parity (`re-testing` `e754401`, `origin/frontend` `bf9df53`)**: All Phase-1 and Phase-2 frontend & backend contract items are synced, `frontend/dist/` rebuilt (`vite v8.4.6`, 2,607 modules, 635ms), isolated FastAPI `:18080` + SPA E2E verified, CI `52330887703` & `52331023114` green, and filtered `origin/main` **PR #23** opened (`https://github.com/semanticClimate/RAISE/pull/23`).

---

## Part 1 — Ready-to-Use FAQ Section Specification & Content

### Recommended Placement in `frontend/`
- **Navigation / Trigger**: Add a `? FAQ` / `Help & Trust` button in `frontend/src/features/header/` or `frontend/src/features/sidebar/settings/`, opening either a clean tabbed modal/drawer or dedicated route view (`Router.tsx`).
- **Component Structure**: `frontend/src/features/faq/` (`FaqModal.tsx` or `FaqPage.tsx`, `faqContent.ts` typed data array).
- **Dynamic Knowledge-Base Wire-Up**: For FAQ #2 (*"Where does RAISE get its information from?"*), fetch live indexed documents from `ENDPOINTS.DOCUMENTS_MANIFEST` (`GET /api/documents/manifest`) instead of hardcoding institution names in UI copy.

---

### FAQ Content (3 Categories · 10 Questions)

#### Category 1: Trust, Accuracy & Guardrails (`"trust"`)

1. **Q: What makes RAISE a "responsible" LLM system?**
   - **A:** RAISE enforces **strict source traceability and multi-stage runtime verification** on every answer rather than relying on unverified LLM recall. Each positive claim must tie back to indexed passages with clickable numeric bracket citations (`[1]`, `[2]`), undergoes deterministic numerical/date matching plus neural NLI entailment verification (configurable via `ModelConfig.NLI_MODEL_NAME`, default `dleemiller/finecat-nli-ultra-l`), and passes a `RuntimeFaithfulnessQualityGate` before delivery. In addition, internal reasoning traces (`<think>` blocks) are isolated cleanly, and subprocess diagnostics scrub sensitive API/database environment secrets automatically (`SCRUB_ENV`).

2. **Q: Where does RAISE get its information from?**
   - **A:** RAISE answers exclusively from **curated PDF documents ingested into your active workspace vault** (uploaded via `/api/upload` or loaded from the local document store—such as institutional annual reports, financial statements, governance rosters, and research compendiums).
   - **Frontend Dynamic Binding Tip**: Render a compact live badge/drawer inside this FAQ accordion calling `GET /api/documents/manifest` (`ENDPOINTS.DOCUMENTS_MANIFEST`) to list the exact currently active PDFs, resolved document metadata, page counts, and chunk counts in real time.

3. **Q: How does RAISE prevent hallucinations?**
   - **A:** RAISE applies a defense-in-depth grounding pipeline instead of open-web generation:
     1. **Closed-Book Evidence Boundary**: Prompts (`SYS_CONTRACT:STRICT_GROUNDED_RAG`) restrict generation strictly to retrieved chunks `[1]..[N]` and graph triples.
     2. **4-Tier Claim & Numerical Verification**: `ClaimLevelVerifier` checks numeric figures, units, dates, percentages, citation bracket provenance, and NLI entailment.
     3. **Contrastive Propose–Probe–Compose (Expert Mode & Retries)**: When confidence drops or `expert` mode is active, RAISE probes orthogonal grounding/retrieval strategies in parallel, anonymizes candidate outputs (`Base`, `A`, `B`), and selects only the highest-grounded answer.
     4. **Citation Sanitizer**: Strips invalid/non-numeric placeholders and detaches accidental citations from negative claims.

4. **Q: What happens if I ask a question outside RAISE’s scope?**
   - **A:** RAISE distinguishes clearly between **out-of-corpus abstention** and **task-boundary limits** instead of guessing:
     - **Out-of-Corpus Abstention (Topic Absent from Workspace PDFs)**: When active documents contain zero matching evidence—or when claims fail faithfulness thresholds after bounded retries—the `RuntimeFaithfulnessQualityGate` transitions to `unable_to_verify` or `empty_workspace` (`unverified_responder` / `empty_workspace_responder`) rather than fabricating citations. For broad or educational-framing queries that partially touch uploaded documents, RAISE presents verified excerpt facts upfront with `[n]` citations and explicitly scopes only the missing aspects (`SYSTEM_SYNTHESIS_PROMPT` rule 5, `270` words `<= 350` budget).
     - **Task-Boundary Limits (Grounded Institutional Scope)**: RAISE is built specifically for **grounded institutional document Q&A, `/audit` claim verification, and `/compare` cross-document comparison**—not open-ended creative essays, general web trivia, or external personal/financial advice (`IntentRouterNode` filters out-of-scope prompts prior to retrieval).

---

#### Category 2: How the Pipeline Works (`"pipeline"`)

5. **Q: What is RAG (Retrieval-Augmented Generation) in simple terms?**
   - **A:** Instead of asking an LLM model to answer from hazy training memory, **RAG works like an open-book exam**: first, RAISE searches your uploaded documents to find the exact paragraphs, tables, and relationships related to your question; next, it hands *only* those verified excerpts to the language model to write a cited summary grounded in page-level evidence.

6. **Q: How does RAISE search through large documents so quickly?**
   - **A:** During ingestion, PDFs are parsed with structure-aware extractors (PyMuPDF / Docling with adaptive chunking and macro-parent hydration) into compact indexed chunks. At query time, RAISE runs **hybrid multi-channel retrieval** combining dense vector similarity (**ChromaDB**), exact lexical matching (**BM25**), and relational **Neo4j / NetworkX GraphRAG** traversals merged via **Reciprocal Rank Fusion (RRF)** and narrowed down with a policy-driven text/VL cross-encoder reranker—returning the highest-signal evidence in milliseconds even across 1,000+ pages.

7. **Q: What technology powers RAISE?**
   - **A:** RAISE combines a specialized local + configurable hybrid stack (defaults centralized in `ModelConfig`):
     - **Orchestration**: FastAPI + LangGraph 18-node state machine (`AcademicGraphRAGWorkflow`) + runtime `StageLedger`.
     - **Embeddings & Vector Store**: Persistent **ChromaDB** powered by `google/embeddinggemma-2` (configurable fallbacks: `BAAI/bge-m3`, `BAAI/bge-large-en-v1.5`, etc.).
     - **Dynamic Text/VL Reranking**: `BAAI/bge-reranker-v2-m3` (8,192-token multilingual cross-encoder) and `jinaai/jina-reranker-m0` (multimodal vision-language reranker for figures/tables/scanned pages) controlled via `RAISE_RERANKER_POLICY` (`auto` | `text` | `multimodal`).
     - **Graph & NER**: `urchade/gliner_medium-v2.1` entity extraction + **Neo4j / NetworkX** multi-hop subgraph reasoning + **Text-to-Cypher** with automated repair.
     - **Verification**: `dleemiller/finecat-nli-ultra-l` NLI model + deterministic DuckDB/math numeric verifier.
     - **LLM Synthesis Router**: Provider-agnostic `ProviderRouter` supporting local **vLLM / Ollama** as well as **Gemini, OpenAI, Groq, DeepSeek, Mistral, Anthropic, Cohere, NVIDIA, OpenRouter**, allowing speed (`fast`) vs exhaustive verification (`expert`) modes.
     - **Persistence & Caching**: PostgreSQL (chat history, document metadata, feedback analytics) and Redis / fast in-memory mode (`RAISE_STORAGE_MODE`).

---

#### Category 3: Languages, Scalability & Feedback (`"scale"`)

8. **Q: Does RAISE support multiple languages, typo tolerance, and accessibility?**
   - **A:** Yes—**cross-lingual semantic matching and multilingual synthesis** are supported natively by RAISE's neural backbone (`BAAI/bge-reranker-v2-m3`, multilingual `embeddinggemma-2` / `BAAI/bge-m3` fallbacks, and multilingual LLM backends), alongside legacy Hindi **KrutiDev-to-Unicode** font conversion utilities (`krutiDevConverter`) on the stack. Note that OCR, entity extraction (`gliner_medium-v2.1`), and strict NLI checks achieve highest precision on English and Unicode Hindi/Indic scripts; non-English PDFs with scanned raster fonts depend on OCR quality at ingestion time.
   - **Phonetic & Dyslexic Typo Normalization**: Prior to intent routing and retrieval, `QueryIntakeEngine.correct_spelling_and_typos` (`backend/src/features/query/intake.py`) normalizes phonetic and dyslexic spelling typos while strictly preserving uppercase acronyms, alphanumeric IDs, filenames, numbers, ranges, and years verbatim (`QueryIntakeResult.corrected_query`), with a word-boundary greeting guard so queries like `"History..."` are never misclassified as greetings.
   - **Input Modality & Voice Status**: RAISE currently supports **text queries and pasted/uploaded images (`query_images`) only**; **STT/TTS voice input and audio read-aloud are planned on the roadmap (not yet integrated)**.
   - **Dyslexia Readability & Accessibility Roadmap**: Planned client-side reading aids include a dyslexia-friendly `font-family` toggle, adjustable line-spacing, and high-contrast/low-glare surface themes alongside future voice accessibility.

9. **Q: Can RAISE be expanded with new sources or used for other topics?**
   - **A:** Yes. The entire backend follows a **zero-hardcoding, domain-agnostic architecture** (`test_no_hardcoded_models.py` enforces zero hardcoded model/institution/domain names). Any organization can upload new PDFs via `/api/upload` (or point `RAISE_AUDIT_CORPUS_DIR` to a custom folder) across finance, healthcare, legal compliance, engineering specs, or research compendiums. `ReasoningMemory` also groups learned retrieval strategies strictly by **generic structural document archetype** (`financial_audit`, `tabular_roster`, `scanned_ocr_report`, `research_compendium`, `general_report`) so improvements transfer automatically across new topics.

10. **Q: Is RAISE a finished product, and how can I share feedback?**
    - **A:** RAISE is currently an **active pre-production research workbench / engineering prototype** undergoing continuous evaluation (RAGAS, 7-category RAG taxonomy, Kaggle benchmark suites, latency profiling, and contrastive probing refinement). We welcome user testing and issue reports!
    - **Direct Feedback Integration**: Users can submit thumbs up/down ratings and free-text observations directly through `POST /api/feedback` (`ENDPOINTS.FEEDBACK`), while maintainers can inspect aggregate metrics at `GET /api/feedback/stats` (`ENDPOINTS.FEEDBACK_STATS`) and system health at `GET /api/preflight`.

---

## Part 2 — Compatibility & Sync Status Matrix (`origin/frontend bf9df53` vs `re-testing e754401`)

All Phase-1 (`c90cca8`) and Phase-2 (`90a6549` + PR #22 -> `bf9df53`) frontend updates AND full backend REST/SSE/`QueryService` telemetry parity (`e754401` / `origin/backend` `d644fa3`) are **100% implemented and verified green** (`npm run typecheck` & `npm run build` exit `0`, local 45/45 CI files `254 passed`, isolated `:18080` E2E passed, filtered `origin/main` **PR #23** open):

| Requirement / Feature | Frontend Status (`bf9df53`) | Backend Status (`e754401` / `d644fa3`) | Evidence / Details |
| :--- | :--- | :--- | :--- |
| `GET /api/preflight` & `PreflightChecksCard` | **Implemented** | **Implemented** | `ENDPOINTS.PREFLIGHT`, `PreflightReportSchema`, `PreflightChecksCard.tsx`, `OverviewStep.tsx`, `FaqFeedbackCard.tsx` |
| `stage_ledger`, `reranker_*`, `vl_escalation_reason`, `visual_evidence_pages`, `quality_gate_decision`, `synthesis_metadata` | **Implemented** | **Implemented (REST + SSE + `QueryService`)** | `StageWaterfallCard.tsx`, `RerankerTelemetryBar.tsx`, `QualityGateAbstentionBanner.tsx`, `SettingsGatewayTab.tsx`; `chat.py`, `chat_streaming.py`, `query/service.py` |
| `/audit` (`verified_claims`, `traceability_score`) & `/compare` (`CONTEXT_ADJUSTED`) | **Implemented** | **Implemented** | `AuditVerifiedClaimsCard.tsx`, `CompareScopeHeader.tsx`, `ComparabilityBadge.tsx` |
| Pasted / uploaded `query_images` (`MAX_QUERY_IMAGES=4`) | **Implemented** | **Implemented (REST + SSE + `QueryService`)** | `imageAttachmentUtils.ts` (`>4 MB` resize to `<=8 MB`), `QueryBox.tsx`, `UserTurnItem.tsx`; forwarded in `chat.py`, `chat_streaming.py`, `query/service.py` |
| `corrected_query` exposure & UI normalization chip | **Implemented (`90a6549`)** | **Implemented (`606369c` / `d644fa3`)** | `SubgraphQueryResponseSchema`, `AgentQueryResponseSchema`, `streamLineParser.ts`, `chatResponseSynthesizer.ts`, `sessionStorageUtils.ts`, `AssistantTurnItem.tsx` |
| Kabot FAQ #4 (out-of-corpus vs task-boundary + upfront `[n]` facts) | **Implemented (`90a6549`)** | **Implemented (`system_synthesis.py` rule 5)** | Updated in `src/features/faq/faqContent.ts` & `FaqPage-Dsdc2iZo.js` |
| Kabot FAQ #8 (`correct_spelling_and_typos`, text+image vs planned STT/TTS, dyslexia roadmap) | **Implemented (`90a6549`)** | **Implemented (`intake.py`)** | Updated in `src/features/faq/faqContent.ts` & `FaqPage-Dsdc2iZo.js` |
| Voice buttons labeled `Coming Soon` | **Implemented (`90a6549`)** | N/A | Badged & disabled as `Coming Soon` in `VoiceInputButton.tsx`, `AssistantActionToolbar.tsx`, `VoiceTab.tsx` |
| Client-side dyslexia / readability toggle | **Implemented (`90a6549`)** | N/A | Added `ThemeTab.tsx`, `src/utils/readabilityPreference.ts`, `localStorage` `raise_readability_mode`, `data-readability="dyslexia"` in `globals.css` |

### Contract Reference (Live Backend Endpoints & Payloads)

### 1. New Preflight Endpoint (`frontend/src/api/endpoints.ts` & Control Center)
- **Backend Added**: `GET /api/preflight` (alias `/preflight`), returning `PreflightReport`:
  ```ts
  export interface PreflightReport {
    ok: boolean;
    error_count: number;
    warning_count: number;
    errors: string[];
    warnings: string[];
    checks: Array<{
      name: string;
      status: 'pass' | 'warn' | 'fail';
      detail: string;
      remediation?: string;
    }>;
    scrubbed_env_keys?: string[];
  }
  ```
- **Frontend Action**:
  - Add `PREFLIGHT: '/api/preflight'` to `ENDPOINTS` in `frontend/src/api/endpoints.ts`.
  - Display preflight status + remediations inside `features/control-center/` (alongside `/api/health` and `/api/ready`). Returns HTTP `200` when ready or `503` when degraded.

### 2. `/api/chat` Reranker Telemetry Badges & Stage Waterfall (`frontend/src/schemas/chat.ts` & Message UI)
- **Backend Added** (in `backend/src/api/schemas.py` `ChatResponse` & `VisualEvidencePage`):
  ```ts
  export interface VisualEvidencePage {
    pdf_filename: string;
    page: number;
    page_image_path?: string | null;
    page_image_url?: string | null;
    chunk_id?: string | null;
    has_visual_elements: boolean;
  }

  export interface StageLedgerEntry {
    stage: string;
    status: 'completed' | 'fell_back' | 'abstained' | 'failed' | 'skipped';
    duration_ms: number;
    attempts: number;
    cached: boolean;
    error?: string;
    metrics?: Record<string, unknown>;
  }

  export interface StageLedgerPayload {
    run_id: string;
    pipeline_name: string;
    ok: boolean;
    total_duration_ms: number;
    stage_count: number;
    fell_back: string[];
    failed: string[];
    stages: StageLedgerEntry[];
  }
  ```
- **New Optional Fields on `POST /api/chat` Responses**:
  - `reranker_mode_used?: 'text' | 'multimodal'`
  - `reranker_model_used?: string | null`
  - `vl_escalation_reason?: string | null` (e.g., `'query_images_attached'`, `'visual_query_with_page_images'`, `'visual_elements_with_page_images'`, `'table_cues_with_page_images'`, `'low_confidence_score_margin'`, `'policy_multimodal'`)
  - `visual_evidence_pages?: VisualEvidencePage[]`
  - `multimodal_active?: boolean`
  - `stage_ledger?: StageLedgerPayload`
  - `quality_gate_report?: Record<string, unknown>` (`faithfulness`, `citation_errors`, `numerical_mismatches`, decision reason)
  - `synthesis_metadata?: { contrastive_executed?: boolean; selected_profile?: string; selected_blind_id?: string; beat_base?: boolean; profile_diff?: Record<string, unknown>; probe_scores?: Record<string, { score: number; faithfulness: number; gate_decision: string }> }`
- **Frontend Action**:
  - **Reranker Telemetry Badges**: Render a compact badge in the assistant message metadata bar showing `reranker_mode_used` (`Text Rerank` vs `VL Vision Rerank`) and tooltip/popover showing `reranker_model_used` + `vl_escalation_reason` when escalated.
  - **Visual Evidence Strip**: When `visual_evidence_pages` is non-empty, display clickable thumbnail chips linking to `page_image_url` (`/api/pdf/<doc>/pages/<page>/image`) or opening the PDF page inspector.
  - **Abstention Banner (`quality_gate_decision`)**: When `quality_gate_decision` is `'unable_to_verify'` or `'empty_workspace'`, render an explicit *"Unverified / Out-of-Scope Abstention"* notice style with a CTA to upload PDFs or refine the query.
  - **Expert Verification Badge (`synthesis_metadata`)**: When `synthesis_metadata?.contrastive_executed` is `true`, show a subtle `"Verified via Contrastive Probe"` badge (expanding on hover/click to show `probe_scores` and winning profile levers).
  - **Stage Waterfall (`stage_ledger`)**: Feed `stage_ledger.stages` into `features/control-center/` to show per-node latency (`ms`), cached chunk reuse (`cached: true`), fallbacks (`fell_back`), and abstentions (`abstained`).

### 3. `/audit` Verified Claims UI (`POST /api/chat` when `command === '/audit'`)
- **Backend Upgrade**: `/audit` now executes real chunk retrieval + `ClaimLevelVerifier` / NLI entailment + numeric tolerance checks instead of returning a static stub.
- **Response Fields Available**:
  - `command: '/audit'`
  - `verified_claims`: Array of claim verification items (claim text, entailment/numeric status, supporting chunk & page coordinate).
  - `citations`: Real chunk citations with grounded `primary_page`, `page_image_url`, `page_view_url` (never dummy `primary_page=1`).
  - `traceability_score`: Real computed grounding score (`0.0` – `1.0`).
  - `quality_gate_decision`: `'accept'` when supported, or `'unable_to_verify'` / `INSUFFICIENT_EVIDENCE` when offline or lacking evidence.
- **Frontend Action**:
  - When `response.command === '/audit'` (or `verified_claims.length > 0`), render a dedicated **Verified Claims Breakdown** card above/below the markdown answer showing per-claim pass/warn/unverified pills, numeric tolerance badges, and clickable page citations (`[N]`), plus a clear warning banner when `quality_gate_decision === 'unable_to_verify'`.

### 4. `/compare` Scope Badge & Comparability Indicators (`command === '/compare'`)
- **Backend Upgrade**: `pdf_metric_extractor.py` + `compare_command.py` now classify documents by organizational scope (`constituent_institute` vs `apex_council`, e.g., standalone institute report vs consolidated council annual report with constituent annexure rows) and flag scope differences with `CONTEXT_ADJUSTED`.
- **Frontend Action**:
  - When rendering `/compare` responses, highlight **Scope Badges** (`Constituent Institute` vs `Apex Council`, and `🟣 CONTEXT_ADJUSTED` comparability pills) cleanly in the comparison header/factsheet bar so users immediately see whether metrics reflect a single institute or an apex council total.
  - Preserve clickable multimodal page preview thumbnails (`/api/pdf/<doc>/pages/<page>/image`) and Mermaid topology diagrams inside the `/compare` markdown renderer.

### 5. FAQ "Share Feedback" & Dynamic Reranker Config Parity
- **Feedback (`ENDPOINTS.FEEDBACK`)**: Reuse `chatFeedbackApi.ts` inside FAQ #10 (`POST /api/feedback` with `session_id`, `rating`, `reason`, `query`, `message_id`; aggregate stats via `GET /api/feedback/stats`).
- **Settings (`features/settings/` & `useDynamicModels.ts`)**: Ensure the reranker policy selector (`auto | text | multimodal`) matches `GET /api/system/config` and `POST /api/system/config`.

### 6. Resolved Phase-2 Frontend + Backend Sync Record (`bf9df53` / `e754401`)

All 5 Kabot UI items above are **now implemented on `origin/frontend` (`bf9df53` incl. `90a6549` + PR #22)** and synced into `re-testing/frontend/`, alongside `QueryService` telemetry parity (`d644fa3` / PR #21):
1. `corrected_query` normalization chip (`src/schemas/chat.ts`, `streamLineParser.ts`, `chatResponseSynthesizer.ts`, `sessionStorageUtils.ts`, `AssistantTurnItem.tsx`).
2. FAQ #4 out-of-corpus vs task-boundary & upfront `[n]` facts (`src/features/faq/faqContent.ts`).
3. FAQ #8 `QueryIntakeEngine.correct_spelling_and_typos`, Text + Image only vs planned STT/TTS, and dyslexia roadmap (`src/features/faq/faqContent.ts`).
4. Voice / STT / TTS controls badged & disabled as `Coming Soon` (`VoiceInputButton.tsx`, `AssistantActionToolbar.tsx`, `VoiceTab.tsx`).
5. Client-side Dyslexia / Readability toggle (`ThemeTab.tsx`, `src/utils/readabilityPreference.ts`, `localStorage` `raise_readability_mode`, `data-readability="dyslexia"` in `src/styles/globals.css`).

---

## Part 3 — Pasted-Image Multimodal Query Pipeline (Clipboard Paste & Image Upload)

The backend accepts user-pasted images directly inside `POST /api/chat` (`ChatMessageRequest`) and automatically triggers multimodal Vision-Language reranking (`RAISE_RERANKER_POLICY=auto`, escalation reason `query_images_attached`) + vision context attachment when the active provider supports vision.

### Backend Request & Response Contract (`backend/src/api/schemas.py` & `routers/chat.py`)
- **Request (`POST /api/chat`)**:
  ```ts
  export interface ChatRequestPayload {
    query?: string;
    message?: string;
    mode?: 'fast' | 'expert';
    session_id?: string;
    active_docs?: string[];
    // Array of up to 4 base64 data URIs (`data:image/png;base64,...`) from clipboard paste / drop
    query_images?: string[];
  }
  ```
- **Response Additions**:
  - `multimodal_active?: boolean` (`true` whenever pasted `query_images` were processed or visual/VL reranking engaged automatically)
  - `reranker_mode_used?: 'text' | 'multimodal'`
  - `reranker_model_used?: string | null`
  - `vl_escalation_reason?: string | null`
  - `visual_evidence_pages?: VisualEvidencePage[]`

### Implemented Frontend Composer Modules (`origin/frontend c90cca8`)
1. **Clipboard Image Paste (`onPaste`) & Drag-and-Drop (`QueryBox.tsx` + `imageAttachmentUtils.ts`)**:
   - Inspects `clipboardData.items` / dropped files for accepted image MIME types (`png`, `jpeg`, `webp`, `gif`, `bmp`), max `MAX_QUERY_IMAGES = 4` per turn.
   - Compresses client-side above `CLIENT_RESIZE_THRESHOLD_BYTES = 4 MB` to fit `BACKEND_MAX_IMAGE_BYTES = 8 MB`.
2. **Attachment Preview Strip & Telemetry Pill (`UserTurnItem.tsx` + `RerankerTelemetryBar.tsx`)**:
   - Renders removable thumbnail chips above the composer and displays `Text Rerank` vs `VL Vision Rerank` badges with `vl_escalation_reason` and `visual_evidence_pages` links.
