# RAISE Architecture Blueprint

> Visual-first LLM system architecture for **RAISE (Research Assessment Intelligence & Semantic Extraction)** compiled by [sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops) — designed for clean diagram-to-image export (`Mermaid` -> `PNG` / `SVG`).

---

## 1. End-to-End System Architecture

```mermaid
flowchart TB
    classDef client fill:#0F172A,stroke:#38BDF8,stroke-width:2px,color:#F8FAFC
    classDef gateway fill:#1E293B,stroke:#60A5FA,stroke-width:2px,color:#F8FAFC
    classDef ingest fill:#172554,stroke:#818CF8,stroke-width:2px,color:#F8FAFC
    classDef store fill:#064E3B,stroke:#10B981,stroke-width:2px,color:#F8FAFC
    classDef reason fill:#312E81,stroke:#A78BFA,stroke-width:2px,color:#F8FAFC
    classDef gate fill:#4C1D95,stroke:#F472B6,stroke-width:2px,color:#F8FAFC
    classDef eval fill:#3F2E00,stroke:#FBBF24,stroke-width:2px,color:#FEF3C7

    subgraph L1 ["1. Client & Edge Presentation Layer"]
        direction LR
        UI["React 19.3 + TypeScript Workstation\nChat, Graph Canvas, FAQ, Audit/Compare UI, Paste Image"]:::client
        TUI["Terminal Studio & Health Monitor\nSlash Commands, Stage Waterfall, Diagnostics"]:::client
        NGX["Nginx Reverse Proxy\nTLS 1.2/1.3, Rate Limits, Zero-Buffering SSE"]:::client
    end

    subgraph L2 ["2. FastAPI Gateway & Preflight Control"]
        direction LR
        API["FastAPI Gateway :8000\nREST APIs, SSE Stream, WebSockets, SPA Mount"]:::gateway
        PRE["Preflight & Scrub Guard\nModelConfig, Writable Storage, SCRUB_ENV"]:::gateway
        LED["StageLedger & Telemetry Bus\nRequest-ID Correlation & Timing"]:::gateway
    end

    subgraph L3 ["3. Crash-Safe Document Ingestion Pipeline"]
        direction LR
        PAR["Layout-Aware PDF Parser\nPyMuPDF / Docling + Page Image PNGs"]:::ingest
        RES["Dynamic Entity & Period Resolver\nZero-Hardcoded Institution & Scope Metadata"]:::ingest
        CHK["Adaptive Hierarchical Chunker\nGGAHC Parent-Child & Table Anchors"]:::ingest
        MRK["Atomic Run-Mark & Sandbox Sync\nInput/Config Digest + OKF Catalog Isolation"]:::ingest
    end

    subgraph L4 ["4. Tri-Substrate Knowledge Base"]
        direction LR
        VEC["Dense Vector Index\nChromaDB Singleton + Multimodal Vectors"]:::store
        LEX["Lexical & SQL Table Engine\nBM25 + DuckDB Deterministic Math"]:::store
        KG["Property Knowledge Graph\nNeo4j / NetworkX Multi-Hop Relations"]:::store
        MEM["Session & Semantic Cache\nRedis / FakeRedis + PostgreSQL / SQLite"]:::store
    end

    subgraph L5 ["5. Agentic Reasoning, VL Reranking & Quality Gate"]
        direction LR
        RT["18-Node LangGraph Router\nFast / Expert + Slash Commands"]:::reason
        FUS["Parallel Search, RRF & Policy Reranker\nDynamic Text / VL Cross-Scoring"]:::reason
        SYN["Evidence-Bound LLM Core\nProviderRouter Failover + Vision Synthesis"]:::reason
        VFY{"Faithfulness & Citation Gate\nNLI + Numeric Verifier + Safe Abstention"}:::gate
    end

    subgraph L6 ["6. Continuous Evaluation & Kaggle Benchmark Loop"]
        direction LR
        COR["NIPGR Corpus Harness\nIsolated RAISE_DATA_DIR Execution"]:::eval
        KGL["Kaggle Benchmarks & 7-Class RAG Suite\nkbench.task + Offline Grader"]:::eval
        PNL["Multi-LLM Panel & RAGAS Engine\nDynamic Provider Comparison & CI Guards"]:::eval
    end

    UI <-->|"HTTPS / SSE / WS"| NGX
    NGX <-->|"HTTP Proxy"| API
    TUI <-->|"WS /ws/telemetry & REST"| API
    API --> PRE
    API <--> LED

    API -->|"PDF Upload / Batch"| PAR
    PAR --> RES --> CHK --> MRK
    MRK --> VEC
    MRK --> LEX
    MRK --> KG
    MRK --> MEM

    API -->|"Query / Slash Command"| RT
    RT <--> MEM
    RT --> VEC
    RT --> LEX
    RT --> KG

    VEC --> FUS
    LEX --> FUS
    KG --> FUS
    FUS --> SYN --> VFY

    VFY -->|"Verified Answer + Telemetry"| UI
    VFY -->|"Reformulate Retries < 2"| RT
    VFY -->|"Insufficient Evidence"| UI

    COR --> KGL --> PNL
    COR -. "Isolated Eval Storage" .-> PAR
    PNL -. "Regression & Gate Checks" .-> VFY
```

---

## 2. Dynamic Text / Vision-Language (VL) Reranker & Synthesis Routing

```mermaid
flowchart LR
    classDef input fill:#0F172A,stroke:#38BDF8,stroke-width:2px,color:#F8FAFC
    classDef decide fill:#312E81,stroke:#A78BFA,stroke-width:2px,color:#F8FAFC
    classDef text fill:#064E3B,stroke:#10B981,stroke-width:2px,color:#F8FAFC
    classDef vision fill:#4C1D95,stroke:#F472B6,stroke-width:2px,color:#F8FAFC
    classDef out fill:#1E293B,stroke:#60A5FA,stroke-width:2px,color:#F8FAFC

    Q["Incoming Query + Optional query_images\n+ Retrieved Candidate Chunks"]:::input
    POL{"RAISE_RERANKER_POLICY\nauto | text | multimodal"}:::decide

    CHK_UP{"Upfront VL Escalation?\n1. query_images attached\n2. visual query + page_image_path\n3. has_visual_elements or table cues"}:::decide

    TXT_R["Text CrossEncoder Reranker\nmodels.RERANKER_MODEL_NAME\nMulti-Query Max-Pooling"]:::text
    MARGIN{"Auto Confidence Check\nLow top-1 or narrow top-k margin\n+ page_image_path exists?"}:::decide

    VL_R["Multimodal VL Reranker\nmodels.MULTIMODAL_RERANKER_MODEL_NAME\nImage + Text compute_score"]:::vision

    VIS_PROV{"Provider Supports Vision\nand Visual Pages / Query Images?"}:::decide
    MM_SYN["Multimodal LLM Synthesis\nText + Attached Page PNGs / Query Images"]:::vision
    TXT_SYN["Text-Only LLM Synthesis\nClean Textual Fallback"]:::text

    TEL["Emit /api/chat Telemetry\nreranker_mode_used, reranker_model_used\nvl_escalation_reason, visual_evidence_pages"]:::out

    Q --> POL
    POL -->|"text"| TXT_R
    POL -->|"multimodal"| VL_R
    POL -->|"auto"| CHK_UP

    CHK_UP -->|"Yes"| VL_R
    CHK_UP -->|"No"| TXT_R

    TXT_R -->|"policy == text or high margin"| VIS_PROV
    TXT_R -->|"policy == auto"| MARGIN
    MARGIN -->|"High Confidence"| VIS_PROV
    MARGIN -->|"Ambiguous + Visual Pages"| VL_R

    VL_R --> VIS_PROV
    VIS_PROV -->|"Yes"| MM_SYN
    VIS_PROV -->|"No"| TXT_SYN

    MM_SYN --> TEL
    TXT_SYN --> TEL
```

---

## 3. Kaggle Benchmark & Multi-LLM Panel Evaluation Loop

```mermaid
flowchart TB
    classDef fixture fill:#172554,stroke:#818CF8,stroke-width:2px,color:#F8FAFC
    classDef runner fill:#312E81,stroke:#A78BFA,stroke-width:2px,color:#F8FAFC
    classDef judge fill:#064E3B,stroke:#10B981,stroke-width:2px,color:#F8FAFC
    classDef report fill:#3F2E00,stroke:#FBBF24,stroke-width:2px,color:#FEF3C7

    SUITE["evaluation/nipgr_rag_suite.json\n7 RAG Categories from NIPGR PDFs"]:::fixture
    ENV["Dynamic Provider Discovery\nProviderRouter + Active API Keys / Local vLLM"]:::fixture

    MODE{"kaggle_benchmarks SDK\nand Live Providers Ready?"}:::runner
    KBENCH["@kbench.task Live Runner\nExecute Task Suite per Provider"]:::runner
    OFFLINE["Offline Deterministic Grader\nMock/Cached Fixture Fallback"]:::runner

    METRICS["Deterministic & Grounding Graders\n1. Numeric Tolerance Accuracy\n2. Citation Bracket Grounding\n3. Abstention Precision & Injection Guard"]:::judge

    CMP["evaluation/benchmark_llm_panel.py\nCross-Provider Score & Latency Comparison\nNever Fakes Unconfigured Providers"]:::report
    OUT["evaluation/reports/nipgr_benchmark_report.json\n+ CI Pytest Verification"]:::report

    SUITE --> MODE
    ENV --> MODE
    MODE -->|"Live"| KBENCH
    MODE -->|"Offline / CI"| OFFLINE
    KBENCH --> METRICS
    OFFLINE --> METRICS
    METRICS --> CMP --> OUT
```

---

## 4. Streaming Query & Telemetry Request Flow

```mermaid
sequenceDiagram
    autonumber
    actor Researcher
    participant UI as Frontend / CLI Client
    participant GW as FastAPI Gateway :8000
    participant WF as LangGraph 18-Node Workflow
    participant RR as Text/VL CrossEncoderReranker
    participant DB as Tri-Substrate Stores
    participant QG as Quality Gate & NLI

    Researcher->>UI: Submit query + optional pasted images
    UI->>GW: POST /api/chat (X-Request-Id, query_images)
    GW->>WF: Bind Request-Id, StageLedger, clear_abort()
    WF->>DB: Parallel Vector, BM25 Lexical, DuckDB & Graph search
    DB-->>WF: Ranked chunks, table rows, page_image_path, subgraph
    WF->>RR: Rerank with policy auto/text/multimodal
    RR-->>WF: Scored chunks + last_rerank_mode + vl_escalation_reason
    WF->>QG: Evidence-bound synthesis + ClaimLevelVerifier / NLI
    alt Grounded & Verified
        QG-->>GW: Stream SSE tokens + citations + visual_evidence_pages
        GW-->>UI: SSE chunks + terminal telemetry payload
        UI-->>Researcher: Cited answer with page & VL badges
    else Unverified with Retries Remaining
        QG->>WF: Reformulate sub-query & re-retrieve
    else Retry Budget Exhausted or Offline Empty Scope
        QG-->>UI: Controlled Safe Abstention (unable_to_verify / empty_workspace)
    end
```

---

## 5. Subsystem Ownership & Design Invariants

| Layer | Key Modules | Core Responsibility |
| :--- | :--- | :--- |
| **Configuration & Preflight** | `backend/src/core/config.py`, `preflight.py` | Centralized `ModelConfig` (`models.*`), `RAISE_DATA_DIR` isolation, writable path checks, and `SCRUB_ENV` secret stripping |
| **Reliability & Accounting** | `backend/src/core/runmark.py`, `stage_ledger.py` | Atomic completion markers (`*.tmp` + `os.replace`) with input/config digests and per-stage latency/retry accounting |
| **Ingestion & Catalog Isolation** | `backend/src/features/ingestion/*`, `catalog/*`, `parsers/*` | Layout-aware PDF parsing, dynamic institution/period extraction, sandboxed OKF catalog paths, and `should_ingest()` filtering |
| **Retrieval & Policy Reranking** | `backend/src/retrieval/*`, `infrastructure/vector/*`, `graph/*` | Concurrent balanced multi-doc vector + lexical + graph retrieval, RRF + `expand_serial_list_tails()` + `find_entity_header_chunks()`, shared Windows-safe ChromaDB client, and dynamic text/VL reranking |
| **Agentic Orchestration & Commands** | `backend/src/features/agent/*`, `features/commands/*` | 18-node cyclical LangGraph state machine, Gemini `_dead_models` + vLLM routing, `/compare` scope-aware extraction, `/audit` NLI/numeric verifier, `/boost`, `/browser` |
| **Frontend Workstation (`origin/frontend` `c90cca8`)** | `frontend/src/features/faq/*`, `control-center/*`, `raise/*` | Settings FAQ modal/page, `PreflightChecksCard`, `StageWaterfallCard`, `AuditVerifiedClaimsCard`, `CompareScopeHeader`, `QualityGateAbstentionBanner`, `RerankerTelemetryBar`, Mermaid parser, clipboard image paste (`MAX_QUERY_IMAGES=4`) |
| **API, Streaming & Proxy Edge** | `backend/src/api/routers/*`, `deploy/nginx/*`, `security/ip_resolver.py` | REST + SSE endpoints, `/api/preflight`, `/api/ready`, `/api/chat/abort` cleanup, trusted proxy IP resolution, and Nginx zero-buffering SSE |
| **Evaluation & Benchmark Harness** | `evaluation/*`, `backend/tests/*` | 7-category NIPGR RAG suite, `kaggle-benchmarks` adapter, dynamic multi-LLM panel comparator, RAGAS scorer, and zero-hardcoding CI guards |

---

## 6. Exporting Diagram Images

Render the Mermaid blocks in this document into crisp PNG or SVG assets using the Mermaid CLI:

```bash
npx -p @mermaid-js/mermaid-cli mmdc -i ARCHITECTURE.md -o architecture_diagram.png -b transparent -s 2
```
