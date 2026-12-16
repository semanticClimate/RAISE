---
title: "RAISE: Multimodal, Embeddings & Rerankers"
subtitle: "4-Slide Non-Technical Presentation"
date: "2026-12-04"
slides: 4
---

# Slide 1 — What is RAISE?

**RAISE** is an intelligent research & document-analysis system built for complex reports and university/institutional documents.

- **Semantic Search:** Searches by *meaning*, not just exact keywords (so searching *"funding"* also finds *"grants"* and *"budget"*).
- **Compare Reports & Universities:** Compares metrics, departments, and achievements across multiple annual reports and universities side by side.
- **Verified Answers with Citations:** Every answer points back to the exact source page so nothing is guessed.

```mermaid
flowchart LR
    A["University & Annual Reports (PDFs)"] --> B["Semantic Search + Knowledge Graph"]
    B --> C["Compare Reports & Institutions"]
    C --> D["Cited, Verified Answers"]
```

---

# Slide 2 — What I Am Doing: Embeddings & Multimodal Vision

Real reports are not just plain text—they are full of **tables, charts, and scanned pages**. I am upgrading how RAISE reads them:

- **Embeddings (`google/embeddinggemma-2`):** Turns text into a "meaning map" and reads long sections (up to 8,192 tokens) without losing context.
- **Multimodal & Vision:** Lets RAISE *see* charts, figures, and scanned tables—not just read paragraphs.
  - **Vision Models Tried:** `EmbeddingGemma-2` (Vision mode), `Llama-3.2-11B-Vision`, `Nomic Embed Vision`, and `BGE-Visualized-M3`.
  - **Table & Scan Recovery:** `Docling` + `EasyOCR` extract clean tables and recover missed numbers from scanned pages.

```mermaid
flowchart TD
    A["Complex PDF Page (Text + Tables + Charts)"] --> B["Docling + EasyOCR (Tables & Scans)"]
    A --> C["Multimodal Vision Models (Charts & Figures)"]
    B --> D["Embeddings: Meaning Map (EmbeddingGemma-2)"]
    C --> D
```

---

# Slide 3 — Rerankers: Picking the Best Answer

First-pass search is fast, but it can return 20–50 *maybe-relevant* pages. A **Reranker** acts like a careful human reviewer—reading the question and each page side by side to put the **#1 most accurate page at the top**.

**Rerankers I Am Trying:**
- **`BAAI/bge-reranker-v2-m3`** *(Primary)* — Handles long tables and multi-page sections.
- **`Jina Reranker v3.5` & `Jina Reranker m0`** — List-wise ranking and multimodal (text + image) reranking.
- **`NVIDIA Nemotron Rerank`** & **`FlashRank`** — Comparing high-capacity neural ranking vs. ultra-fast CPU ranking.

```mermaid
flowchart LR
    Q["User Question"] --> S["Fast Search (Top 20-50 Pages)"]
    S --> R["Reranker (Reads Question + Page Together)"]
    R --> T["#1 Most Accurate Page"]
```

---

# Slide 4 — Why This Is Important

- **No Missed Numbers:** Tables, scanned reports, and charts are read accurately instead of being skipped.
- **Reliable Comparisons:** Comparing universities and annual reports becomes fast and trustworthy with exact page citations.
- **Next Steps:**
  1. Benchmark candidate **rerankers** side by side on real report questions.
  2. Measure **multimodal vision** accuracy on chart- and figure-heavy pages.
  3. Roll out the best-performing combination to the main system.
