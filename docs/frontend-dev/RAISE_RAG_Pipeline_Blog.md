# Beyond Naive Vector Search: Inside the RAISE GraphRAG Pipeline

When you point a basic Retrieval-Augmented Generation (RAG) setup at a 300-page university annual report, it fails in predictable ways. Fixed-size character chunking splits financial schedules mid-row and detaches numbers from their column headers. Dense embeddings smooth over exact grant codes and alphanumeric identifiers. And when an answer requires linking a funding entry on page 14 to an equipment breakdown on page 182, single-pass similarity search pulls the wrong neighborhood and leaves the language model to fill in the blanks.

**RAISE (Research Assessment Intelligence & Semantic Extraction)** is built to solve those failures on dense institutional, academic, and scientific PDFs. Instead of wiring a single vector index directly to an LLM prompt, RAISE separates document processing from query execution behind a FastAPI gateway, pairs semantic extraction with lexical and graph retrieval, and checks generated claims against deterministic math rules and entailment gates before returning an answer.

---

## System Boundary: One Gateway, Zero Direct Database Access

A common anti-pattern in early RAG prototypes is letting client code query vector stores or model endpoints directly. In RAISE, the React 19 and TypeScript workstation communicates exclusively with a single **FastAPI modular monolith** (`backend/app.py`, port `8000`) over REST and Server-Sent Events (SSE).

Behind that API boundary, the backend manages:

- **Persistent and ephemeral state**: PostgreSQL (port `5432`) for sessions and metadata, plus Redis (port `6379`) for caching.
- **Dense semantic vectors**: ChromaDB using cosine HNSW indexing.
- **Knowledge graph storage**: Neo4j (`bolt://localhost:7687`), with an embedded **Kuzu** graph fallback when Neo4j is offline.
- **Inference routing**: Local **vLLM** (configured for `Qwen/Qwen2.5-14B-Instruct-GPTQ-Int4` on port `8002`) or Ollama, alongside optional cloud LLM providers managed by a unified provider router.

Keeping storage and model routing behind port `8000` lets us swap embedding models, rerankers, or graph stores without touching frontend code.

```text
OFFLINE INGESTION PIPELINE
  PDFs -> Docling (TableFormer/LayoutFormer) + PyMuPDF + EasyOCR
       -> AdaptiveChunkingPipeline (GGAHC + SemanticSegmenter + GLiNER)
       -> [ChromaDB Semantic Vectors | BM25 Lexical Index | Neo4j / Kuzu Graph]

ONLINE QUERY PIPELINE (LangGraph StateGraph - 18 Nodes)
  User Query -> FastAPI (:8000) -> Query Intake & Coreference -> Intent Router
             -> [Cypher + Repair | Community Summary | Multi-Hop Planner | Hybrid Retrieval]
             -> RRF Fusion (k=60) -> Cross-Encoder Reranker -> Macro-Chunk Hydration
             -> Context Sandwiching -> LLM Synthesis
             -> RuntimeFaithfulnessQualityGate (LocalHeuristicEvaluator + RigorousQualityGate + CitationValidator)
             -> [Cited Answer (#page=N) | Query Reformulation Retry | Advisory Warning / Safe Refusal]
```

---

## Phase 1: Layout-Aware Parsing and Graph-Guided Semantic Chunking

Retrieval quality is capped by ingestion quality. Institutional reports mix narrative prose with multi-column layouts, scanned schedules, and tables that span page breaks.

RAISE parses PDFs using **Docling** (`TableFormer` and `LayoutFormer`) and **PyMuPDF**, backed by **EasyOCR** (`backend/src/parsers/`) to recover numeric cells from scanned pages. Parsed sections then pass to `AdaptiveChunkingPipeline` (`backend/src/chunking/pipeline.py`). While the pipeline supports eight configurable strategies (`fixed`, `recursive`, `semantic`, `structure_aware`, `hierarchical`, `proposition`, `contextual`, and `gga_hybrid`), the production default is **Graph-Guided Adaptive Hierarchical Chunking (GGAHC)** (`gga_hybrid`).

GGAHC avoids blind token-window slicing by running a multi-stage semantic and structural pass:

1. **Structural protection**: `DocumentStructureExtractor` and `SemanticSegmenter` (`backend/src/chunking/semantic.py`) isolate tables and figures as standalone units so tabular figures never get separated from their headers.
2. **Semantic segmentation**: Adjacent text units are grouped using discourse transition markers and semantic similarity (`semantic_similarity_threshold = 0.65`) rather than rigid character counts.
3. **Zero-shot semantic extraction and community clustering**: `AcademicDomainExtractor` (`backend/src/features/ingestion/academic_extractor.py`) runs **GLiNER** (`urchade/gliner_medium-v2.1`) over pre-split 750-character spans to extract domain entities (`University`, `Department`, `Research Centre`, `Degree Program`, `Faculty`, `Administrative Role`, `Laboratory`, `Academic Regulation`). A temporary graph connects candidate chunks and runs community detection.
4. **Weighted boundary scoring**: Split-versus-merge decisions balance `SemanticDiscontinuity`, `StructuralBoundaryStrength`, and `TopicTransition` against `EntityContinuity`, `RelationshipContinuity`, `GraphConnectivity`, `CommunityContinuity`, and `CrossSectionDependency` (`split_threshold = 0.60`, `merge_threshold = -0.20`).
5. **Parent-child assembly and contextualization**: `HierarchicalChunkAssembler` emits child chunks (`150` to `350` tokens, targeting `250`) linked to parent macro-chunks (`450` to `1,400` tokens, targeting `800`), plus extracted atomic propositions and section-level context headers.

To prevent Python bottlenecks on large PDFs, boundary evaluation, text normalization, and reciprocal rank fusion can call a native Rust engine (`raise_engine` via PyO3 or ctypes in `backend/src/chunking/rust_bridge.py`), falling back cleanly to pure Python if the compiled library is absent.

For dense indexing, RAISE encodes chunks into ChromaDB using `google/embeddinggemma-2` by default (768 dimensions in `VectorConfig`, with `BAAI/bge-large-en-v1.5` at 1024 dimensions and `BAAI/bge-m3` configured as fallbacks).

---

## Phase 2: Stateful Routing, Tri-Substrate Retrieval, and Context Engineering

Online queries run through `AcademicGraphRAGWorkflow` (`backend/src/features/agent/workflow.py`), a cyclical **LangGraph `StateGraph`** with 18 registered nodes.

### Intake and Cheap Early Exits
The `query_intake` node resolves conversational coreferences against session memory and checks whether retrieval is actually needed:
- General conversational turns route to `general_chat_responder` and exit without touching any database.
- If the active workspace has zero uploaded PDFs, `empty_workspace_responder` terminates immediately with zero LLM calls.

### Four-Way Strategy Routing
For active document queries, `classification_and_routing` inspects query intent and operational mode (`fast` vs. `expert`) and selects one of four retrieval branches:

- **Iterative multi-hop planner (`expert` mode)**: When `mode == "expert"` and either `hops > 1` or the intent is multi-hop or comparative, `iterative_planner` and `sub_query_retriever` loop to gather bridge facts across documents until the evidence is resolved or the hop budget is exhausted.
- **Global community retrieval**: Broad overview or thematic questions query NetworkX hierarchical community summaries alongside hybrid vector/BM25 retrieval.
- **Local Text-to-Cypher**: Relationship queries (asking who leads a center, which startup was incubated, or which grant funded a lab) generate Cypher against Neo4j (or Kuzu offline), validate execution, attempt up to three syntax repairs if needed, and pass extracted triples through `relational_path_critic` before merging with hybrid search.
- **Hybrid tri-substrate retrieval**: Standard queries run three retrieval channels in parallel:
  1. **Dense semantic search** via ChromaDB (`google/embeddinggemma-2` / `BAAI/bge-large-en-v1.5`) to match conceptual phrasing (such as linking "funding" to "grants" or "endowments").
  2. **Sparse lexical search** via `SelfContainedBM25` (`backend/src/retrieval/bm25.py`) so exact project IDs, report years, and monetary figures are not washed out by semantic smoothing.
  3. **Graph neighborhood traversal** querying 2-hop entity connections tied to the retrieved chunk IDs or query tokens.

### Fusion, Cross-Encoder Reranking, and Lost-in-the-Middle Ordering
Results from all active channels are combined using **Reciprocal Rank Fusion (RRF)** (`k = 60` in `backend/src/retrieval/fusion.py`):

```text
RRF(d) = sum( w_m / (60 + rank_m(d)) )
```

When a query contains tabular or financial cues (like "balance sheet", "schedule", "crore", percentages, or exact identifiers), BM25 weights increase (up to `1.30`) and table candidates receive a `1.35x` RRF boost.

Next, `CrossEncoderReranker` (`backend/src/retrieval/reranker.py`, configured with `BAAI/bge-reranker-v2-m3` primary and `cross-encoder/ms-marco-MiniLM-L-6-v2` fallback, plus support for `jinaai/jina-reranker-v3.5`) scores each candidate directly against the query. For multi-hop queries, it takes the maximum cross-encoder score across the main query and any decomposed sub-queries so bridge passages are not penalized for answering only one leg of a question.

Before sending context to the LLM, two final adjustments run in `backend/src/features/agent/router_executor.py`:
- **Macro-chunk hydration (`hydrate_macro_chunks`)**: Expands matched `250`-token child chunks back into their `800`-token parent sections so the generator sees surrounding context and table headers.
- **Context sandwich reordering (`_reorder_context_sandwich`)**: Reorders the top ranked chunks into `[c1, c3, c5, c6, c4, c2]`, placing the strongest evidence at the beginning and end of the prompt to counter Lost-in-the-Middle attention drop-off.

---

## Phase 3: Evaluation, 4-Tier Claim Verification, and Safe Refusals

A fluent answer with a fabricated total is worse than no answer. After `fusion_and_response_synthesis` generates a cited draft, `runtime_faithfulness_gate` runs `RuntimeFaithfulnessQualityGate` (`backend/src/features/evaluation/runtime_gate.py`). It combines three checks:

1. **`LocalHeuristicEvaluator` (`heuristic_evaluator.py`)**: Computes offline RAGAS-aligned proxy metrics (faithfulness weighted at `0.40`, answer relevance at `0.30`, context precision at `0.15`, and context recall at `0.15`) alongside domain completeness and anti-fabrication checks.
2. **`CitationValidator` (`citation_verifier.py`)**: Verifies that every bracketed citation (`[1]`, `[1, 2]`, `[1-3]`) maps to an actual retrieved chunk inside the active document filter.
3. **`RigorousQualityGate` (`quality_gate.py`)**: Rejects responses that omit named entities already present in the retrieved context or invent fake boundary excuses like `"Section 14 and Section 21 records are missing"`.

Despite the name `LocalHeuristicEvaluator`, its faithfulness scorer (`ClaimLevelVerifier` in `claim_verifier.py` and `single_claim_evaluator.py`) goes beyond simple string matching. It decomposes the draft answer into atomic sentences (shielding academic abbreviations like `Dr.`, `Prof.`, `Rs.`, `Fig.`, `e.g.`, and `i.e.`) and verifies each claim across **four tiers**:

1. **Tier 1: Deterministic Numerical & OCR Verification (`NumericalClaimVerifier`)**: Regex-extracts currencies (`Rs.`, `INR`, `$`, `₹`), scale words (`crore`, `lakh`, `million`, `billion`), percentages, and dates. It normalizes common scanned-table OCR misreads (`S -> 5`, `O -> 0`, `I/l -> 1`) and validates pairwise additions and subtractions within a `0.05` tolerance. Unsupported critical metrics fail immediately as `NUMERICAL_MISMATCH`.
2. **Tier 2: Direct Lexical Fast-Path**: Claims with high unigram and bigram overlap against retrieved evidence (`grounding_score >= 0.70` or `overlap_ratio >= 0.80`) pass immediately as `DIRECT` without running neural inference.
3. **Tier 3: Neural NLI Escalation (`FineCatNLIVerifier`)**: Paraphrased or ambiguous claims escalate to `FineCatNLIVerifier` (`backend/src/features/evaluation/nli_verifier.py`), designed around `dleemiller/finecat-nli-ultra-l` (a 395M-parameter ModernBERT-large cross-encoder) to classify `(premise, hypothesis)` pairs into `ENTAILMENT`, `NEUTRAL`, or `CONTRADICTION` (`P(contradiction) >= 0.50` rejects; `P(entailment) >= 0.55` accepts). When model weights are not loaded in memory (currently `_ensure_loaded()` checks `_CACHED_MODEL` without automatically fetching Hugging Face weights), it drops into a zero-crash `_heuristic_fallback` using stemmed token overlap and negation-mismatch checks.
4. **Tier 4: Soft Containment Fallback**: Accepts partially overlapping non-contradicted claims (`grounding_score >= 0.30` or `overlap_ratio >= 0.40`).

### Retry Loop vs. Graduated Response / Refusal
If the gate rejects the draft (`threshold = 0.70` by default in `AcademicGraphRAGWorkflow`), the LangGraph workflow loops back through `query_reformulation` and `secondary_retrieval` (capped at `1` retry in `fast` mode and `2` retries in `expert` mode), widening `top_k` and hop depth before re-synthesizing.

If retries still fail to clear the gate, `unverified_responder` chooses between two safe exits:
- If the draft has partial grounding (`faithfulness_score >= 0.40`, valid citations, or verified claims), it attaches an explicit inline advisory warning telling the user to inspect the cited passages.
- If grounding fails completely, it replaces the output with a hard refusal message rather than surfacing unsupported claims.

Verified answers exit through `citation_validation`, which strips dangling citations attached to negative statements and aligns `[1..N]` indices to source chunks with page-level coordinates (`#page=N`).

---

## Practical Trade-Offs Learned Building RAISE

- **Mode separation beats one-size-fits-all latency**: Running multi-hop query decomposition, graph traversal, cross-encoder reranking, and retries on every simple lookup wastes seconds. Gating iterative planning and extra retries behind `expert` mode keeps `fast` mode responsive while reserving deeper traversal for complex audit queries.
- **Deterministic math checks belong ahead of neural models**: Neither embedding similarity nor a 395M-parameter NLI model reliably catches whether `317.99 + 906.41 = 1224.40` or notices an OCR digit swap in a financial table. Running deterministic numerical extraction in Tier 1 before invoking semantic entailment prevents subtle arithmetic errors from slipping through.
- **Every heavy component needs an offline fallback**: Real deployments fail when Neo4j is stopped, a Rust library is not compiled for the host OS, or GPU VRAM is tight. Pairing Rust FFI with Python fallbacks, Neo4j with embedded Kuzu, and neural NLI with lexical negation checks keeps both local development and test runs deterministic.
