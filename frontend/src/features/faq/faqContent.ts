export type FaqCategoryId = 'trust' | 'pipeline' | 'scale';

export interface FaqCategoryMeta {
  id: FaqCategoryId;
  label: string;
  shortLabel: string;
  description: string;
}

export interface FaqBullet {
  label: string;
  text: string;
}

export interface FaqItem {
  id: number;
  category: FaqCategoryId;
  question: string;
  summary: string;
  paragraphs: string[];
  bullets?: FaqBullet[];
  dynamicComponent?: 'manifest' | 'feedback';
}

export const FAQ_CATEGORIES: readonly FaqCategoryMeta[] = [
  {
    id: 'pipeline',
    label: 'How the Pipeline Works',
    shortLabel: 'Pipeline',
    description: 'Open-book RAG, hybrid retrieval (ChromaDB + BM25 + GraphRAG), and neural stack.',
  },
  {
    id: 'trust',
    label: 'Trust & Guardrails',
    shortLabel: 'Trust',
    description: 'Traceability, grounding boundaries, NLI verification, and scope abstention.',
  },
  {
    id: 'scale',
    label: 'Languages & Scale',
    shortLabel: 'Scale & Feedback',
    description: 'Multilingual matching, domain extensibility, and direct user feedback analytics.',
  },
];

export const FAQ_ITEMS: readonly FaqItem[] = [
  {
    id: 1,
    category: 'trust',
    question: 'What makes RAISE a "responsible" LLM system?',
    summary:
      'RAISE enforces strict source traceability and multi-stage runtime verification on every answer rather than relying on unverified LLM recall.',
    paragraphs: [
      'Each positive claim must tie back to indexed passages with clickable numeric bracket citations ([1], [2]), undergoes deterministic numerical/date matching plus neural NLI entailment verification (configurable via ModelConfig.NLI_MODEL_NAME, default dleemiller/finecat-nli-ultra-l), and passes a RuntimeFaithfulnessQualityGate before delivery.',
      'In addition, internal reasoning traces (<think> blocks) are isolated cleanly, and subprocess diagnostics scrub sensitive API/database environment secrets automatically (SCRUB_ENV).',
    ],
  },
  {
    id: 2,
    category: 'trust',
    question: 'Where does RAISE get its information from?',
    summary:
      'RAISE answers exclusively from curated PDF documents ingested into your active workspace vault.',
    paragraphs: [
      'Documents uploaded via /api/upload or loaded from the local document store—such as institutional annual reports, financial statements, governance rosters, and research compendiums—are indexed into your active workspace.',
    ],
    dynamicComponent: 'manifest',
  },
  {
    id: 3,
    category: 'trust',
    question: 'How does RAISE prevent hallucinations?',
    summary:
      'RAISE applies a four-stage defense-in-depth grounding pipeline instead of open-web generation.',
    paragraphs: [],
    bullets: [
      {
        label: 'Closed-Book Evidence Boundary',
        text: 'Prompts (SYS_CONTRACT:STRICT_GROUNDED_RAG) restrict generation strictly to retrieved chunks [1]..[N] and graph triples.',
      },
      {
        label: '4-Tier Claim & Numerical Verification',
        text: 'ClaimLevelVerifier checks numeric figures, units, dates, percentages, citation bracket provenance, and NLI entailment.',
      },
      {
        label: 'Contrastive Propose–Probe–Compose (Expert Mode & Retries)',
        text: 'When confidence drops or expert mode is active, RAISE probes orthogonal grounding/retrieval strategies in parallel, anonymizes candidate outputs (Base, A, B), and selects only the highest-grounded answer.',
      },
      {
        label: 'Citation Sanitizer',
        text: 'Strips invalid or non-numeric placeholders and detaches accidental citations from negative claims.',
      },
    ],
  },
  {
    id: 4,
    category: 'trust',
    question: 'What happens if I ask a question outside RAISE’s scope?',
    summary:
      'RAISE distinguishes out-of-corpus abstention from task-boundary or formatting limits instead of guessing.',
    paragraphs: [
      'Out-of-corpus abstention applies when active documents contain zero matching evidence or when claims fail faithfulness thresholds after bounded retries: the RuntimeFaithfulnessQualityGate transitions to unable_to_verify or empty_workspace (unverified_responder / empty_workspace_responder) and returns a clear notice asking you to upload relevant documents or refine your query.',
      'Task-boundary and formatting limits are different: if a request asks for capabilities outside the workbench (such as open-web browsing, unindexed external actions, or unsupported output formats), RAISE explains the boundary directly while still answering whatever is supported by your workspace.',
      'On broad or educational queries, RAISE leads with verified excerpt facts from your indexed documents upfront and explicitly scopes only the missing or unsupported aspects, rather than opening with a blanket refusal.',
    ],
  },
  {
    id: 5,
    category: 'trust',
    question: 'How does /audit verify individual factual and numeric claims?',
    summary:
      'Running /audit triggers chunk retrieval, NLI entailment checks, and numeric tolerance verification across extracted statements.',
    paragraphs: [
      'Instead of trusting surface prose, /audit evaluates each claim with ClaimLevelVerifier, binds citations to grounded primary_page coordinates in your source PDFs, and computes an overall traceability_score.',
      'Claims that fail numerical or textual entailment checks are flagged explicitly, and low-evidence runs trigger an unable_to_verify notice.',
    ],
  },
  {
    id: 6,
    category: 'pipeline',
    question: 'What is RAG (Retrieval-Augmented Generation) in simple terms?',
    summary:
      'Instead of asking an LLM model to answer from hazy training memory, RAG works like an open-book exam.',
    paragraphs: [
      'First, RAISE searches your uploaded documents to find the exact paragraphs, tables, and relationships related to your question.',
      'Next, it hands only those verified excerpts to the language model to write a cited summary grounded in page-level evidence.',
    ],
  },
  {
    id: 7,
    category: 'pipeline',
    question: 'How does RAISE search through large documents so quickly?',
    summary:
      'Structure-aware ingestion plus hybrid multi-channel retrieval (ChromaDB + BM25 + GraphRAG) merged via RRF and cross-encoder reranking.',
    paragraphs: [
      'During ingestion, PDFs are parsed with structure-aware extractors (PyMuPDF / Docling with adaptive chunking and macro-parent hydration) into compact indexed chunks.',
      'At query time, RAISE runs hybrid multi-channel retrieval combining dense vector similarity (ChromaDB), exact lexical matching (BM25), and relational Neo4j / NetworkX GraphRAG traversals merged via Reciprocal Rank Fusion (RRF) and narrowed down with a policy-driven text/VL cross-encoder reranker—returning the highest-signal evidence in milliseconds even across 1,000+ pages.',
    ],
  },
  {
    id: 9,
    category: 'pipeline',
    question: 'How do pasted-image queries and /compare scope reconciliation work?',
    summary:
      'You can paste or drop up to 4 screenshots/charts directly into the composer, and /compare reconciles organizational scope across reports.',
    paragraphs: [
      'When images are pasted or attached (up to 4 images per turn, automatically resized client-side above 4 MB to fit the 8 MB limit), RAISE engages Vision-Language reranking under the auto or multimodal policy and cites matching visual evidence pages.',
      'For side-by-side institutional queries, /compare classifies documents as Constituent Institute vs Apex Council, highlights CONTEXT_ADJUSTED scope differences, renders PDF page thumbnails, and generates relational topology diagrams.',
    ],
  },
  {
    id: 8,
    category: 'pipeline',
    question: 'What technology powers RAISE?',
    summary:
      'RAISE combines a specialized local + configurable hybrid stack with defaults centralized in ModelConfig.',
    paragraphs: [
      'Before retrieval runs, QueryIntakeEngine.correct_spelling_and_typos applies phonetic and dyslexic typo normalization to improve matching while preserving uppercase acronyms, alphanumeric IDs, filenames, numbers, and years verbatim.',
      'Current input is Text + pasted/uploaded images only. Speech-to-text (STT) dictation and text-to-speech (TTS) read-aloud controls are planned (Coming Soon) and are currently disabled in the UI until native server-backed speech ships.',
      'As part of our dyslexia and readability accessibility roadmap, Settings → Theme includes a client-side Dyslexia / Readability Mode toggle with a high-legibility font stack, expanded line, word, and letter spacing, and low-glare reading contrast persisted locally across reloads.',
    ],
    bullets: [
      {
        label: 'Orchestration',
        text: 'FastAPI + LangGraph 18-node state machine (AcademicGraphRAGWorkflow) + runtime StageLedger.',
      },
      {
        label: 'Embeddings & Vector Store',
        text: 'Persistent ChromaDB powered by google/embeddinggemma-2 (configurable fallbacks: BAAI/bge-m3, BAAI/bge-large-en-v1.5, etc.).',
      },
      {
        label: 'Dynamic Text/VL Reranking',
        text: 'BAAI/bge-reranker-v2-m3 (8,192-token multilingual cross-encoder) and jinaai/jina-reranker-m0 (multimodal vision-language reranker for figures, tables, and scanned pages) controlled via RAISE_RERANKER_POLICY (auto | text | multimodal).',
      },
      {
        label: 'Graph & NER',
        text: 'urchade/gliner_medium-v2.1 entity extraction + Neo4j / NetworkX multi-hop subgraph reasoning + Text-to-Cypher with automated repair.',
      },
      {
        label: 'Verification',
        text: 'dleemiller/finecat-nli-ultra-l NLI model + deterministic DuckDB/math numeric verifier.',
      },
      {
        label: 'LLM Synthesis Router',
        text: 'Provider-agnostic ProviderRouter supporting local vLLM / Ollama as well as Gemini, OpenAI, Groq, DeepSeek, Mistral, Anthropic, Cohere, NVIDIA, and OpenRouter, allowing speed (fast) vs exhaustive verification (expert) modes.',
      },
      {
        label: 'Persistence & Caching',
        text: 'PostgreSQL (chat history, document metadata, feedback analytics) and Redis / fast in-memory mode (RAISE_STORAGE_MODE).',
      },
    ],
  },
  {
    id: 10,
    category: 'scale',
    question: 'Does RAISE support multiple languages?',
    summary:
      'Yes—cross-lingual semantic matching and multilingual synthesis are supported natively by RAISE’s neural backbone.',
    paragraphs: [
      'RAISE uses multilingual neural models (BAAI/bge-reranker-v2-m3, multilingual embeddinggemma-2 / BAAI/bge-m3 fallbacks, and multilingual LLM backends) alongside legacy Hindi KrutiDev-to-Unicode font conversion utilities (krutiDevConverter).',
      'Note that OCR, entity extraction (gliner_medium-v2.1), and strict NLI checks achieve highest precision on English and Unicode Hindi/Indic scripts; non-English PDFs with scanned raster fonts depend on OCR quality at ingestion time.',
    ],
  },
  {
    id: 11,
    category: 'scale',
    question: 'Can RAISE be expanded with new sources or used for other topics?',
    summary:
      'Yes. The entire backend follows a zero-hardcoding, domain-agnostic architecture.',
    paragraphs: [
      'The backend enforces zero hardcoded model, institution, or domain names (test_no_hardcoded_models.py). Any organization can upload new PDFs via /api/upload or point RAISE_AUDIT_CORPUS_DIR to a custom folder across finance, healthcare, legal compliance, engineering specs, or research compendiums.',
      'ReasoningMemory also groups learned retrieval strategies strictly by generic structural document archetype (financial_audit, tabular_roster, scanned_ocr_report, research_compendium, general_report) so improvements transfer automatically across new topics.',
    ],
  },
  {
    id: 12,
    category: 'scale',
    question: 'How can I monitor pipeline latency, model routing, and readiness?',
    summary:
      'Open Control Center or Settings → Gateway to inspect preflight checks, node-by-node timing waterfalls, and active routing.',
    paragraphs: [
      'Control Center → Overview and Telemetry display startup preflight checks (GET /api/preflight with pass/warn/fail remediations) alongside stage_ledger execution waterfalls showing per-node duration, cached hits, and fallbacks.',
      'Control Center → Neural and Settings → Gateway also let you switch the reranker escalation policy (auto, text, or multimodal) and monitor dynamic LLM fallback chains in real time.',
    ],
  },
  {
    id: 13,
    category: 'scale',
    question: 'Is RAISE a finished product, and how can I share feedback?',
    summary:
      'RAISE is currently an active pre-production research workbench undergoing continuous evaluation.',
    paragraphs: [
      'Ongoing benchmarking spans RAGAS, a 7-category RAG taxonomy, Kaggle benchmark suites, latency profiling, and contrastive probing refinement. We welcome user testing and issue reports.',
      'Submit thumbs up/down ratings and free-text observations below via POST /api/feedback, or inspect aggregate stats from GET /api/feedback/stats and system diagnostics at GET /api/preflight.',
    ],
    dynamicComponent: 'feedback',
  },
];
