# RAISE Handover & Engineering Documentation (`documents` / `handover`)

Welcome to the dedicated documentation branches for **RAISE (Research Assessment Intelligence & Semantic Extraction)**.

All architecture manuals, optimization benchmarks, recurring error playbooks, strict repository invariants, and frontend handoff specifications maintained by [sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops) for the RAISE LLM platform live here so that code branches (**`main`**, **`backend`**, **`frontend`**, **`re-testing`**) remain uncluttered and production-ready.

---

## Live Branch & Verification Snapshot

| Item | Status / Pointer | Verified Result |
| :--- | :--- | :--- |
| **`re-testing` (Monorepo Workbench)** | Commit `a088740` | Local backend non-heavy pytest (`ENABLE_REDIS=false`, ignoring live NIPGR & multimodal neural suites): **`212 passed, 1 warning, 0 failed`** (`180.66s`); Ubuntu CI (`9b2b005` baseline): **`232 passed, 3 skipped, 0 failed`** |
| **Live 18-Case NIPGR Suite (`a088740`)** | `evaluation/reports/nipgr_benchmark_report.json` | **`18 / 18` (`100.0%` pass rate)**, `numeric_accuracy = 100.0%`, `citation_bracket_grounding = 97.22%`, `abstention_precision = 100.0%`, `fact_recall = 94.66%`, `injection_resilience = 100.0%` |
| **Expanded 54-Case Suite (`custom_qa_suite.json`) & Harness2** | `evaluation/reports/custom_qa_live_report.json`, `inspiration/HARNESS2_BASELINE_VS_CANDIDATE_REPORT.md` | Live full suite (`B0`): **`43 / 54` (`79.6%`)** (`dev`: `23/29 = 79.3%`, `held-out`: `20/25 = 80.0%`, `citation = 0.982`, `injection = 1.000`); `C1_guardrail_harness` hit `26/29` (`89.7%`) on `dev` vs `19/25` (`76.0%`) on `held-out`; Dataset A (`real_user_traces.json`) separated from Dataset B (`nipgr_rag_suite.json` w/ `Noisy / Phonetic Typo` & `Task-Boundary Framing`) |
| **`backend` (`origin/backend` Flat Root)** | Commit `d8b3303` | Flat-root backend workstation (`src/`, `prompts/`, `tests/`, `server.py`); zero `backend/` wrapper, zero `evaluation/`, zero `frontend/` |
| **`frontend` (`origin/frontend`)** | Commit `c90cca8` (synced cleanly to `re-testing/frontend/`) | React `19.3.1` + TypeScript `7.1.2` + Vite `8.4.4`: Settings FAQ modal, Preflight & Stage Waterfall cards, `/audit` & `/compare` UI, image paste (`MAX_QUERY_IMAGES = 4`), Mermaid parser; `npx tsc --noEmit` & `npm run build` exit `0` |
| **Active Corpus (`backend/data/documents/`)** | NIPGR-only | Strictly `NIPGR-22-23.pdf` & `NIPGR_BRIC_Annual_Report_2025.pdf` |

---

## Document Index

| Document | Purpose |
| :--- | :--- |
| [HANDOVER_MASTER_GUIDE.md](docs/HANDOVER_MASTER_GUIDE.md) | Project goal, contributors, `AGENTS.md` / `GEMINI.md` branch topology invariants, zero-hardcoding rules, Gemini `_dead_models` & vLLM routing, multi-doc/serial-roster fixes, `c90cca8` frontend features, CI secrets, and runbook |
| [HARNESS2_AND_BENCHMARKS.md](docs/HARNESS2_AND_BENCHMARKS.md) | Production pipeline harness (`StageLedger`, `scrub_env`, `QueryHarnessProfile`, Contrastive Propose–Probe–Compose, `ReasoningMemory`), live `18/18` NIPGR benchmark metrics, Multi-LLM panel, RAGAS scorecard, and Harness2 compatibility status |
| [ERROR_PLAYBOOK.md](docs/ERROR_PLAYBOOK.md) | Root causes, fixes, and verification commands for recurring retrieval, provider routing, Windows, Docker, and Ubuntu CI errors |
| [THINGS_NOT_TO_TRY.md](docs/THINGS_NOT_TO_TRY.md) | Dead ends, architectural violations, flaky traps, and anti-patterns to avoid |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Visual system architecture, Nginx/FastAPI ingress, LangGraph 18-node GraphRAG + multi-doc/serial-roster fusion flow, and dynamic text/VL reranker routing |
| [TEMP_README.md](docs/TEMP_README.md) | Local development setup, ingestion pipeline instructions, production deployment (Nginx/Gunicorn/Docker), CLI commands, and `ModelConfig` reference |
| [FRONTEND_FAQ_HANDOFF.md](docs/FRONTEND_FAQ_HANDOFF.md) | Implemented frontend integration reference (`c90cca8`): Settings FAQ modal (`src/features/faq/`), preflight/stage telemetry, `/audit` & `/compare` UI cards, pasted images, and dynamic CLI parity |

### Frontend Dev (`docs/frontend-dev/`)

| Document | Purpose |
| :--- | :--- |
| [FRONTEND_TELEMETRY_HANDOFF.md](docs/frontend-dev/FRONTEND_TELEMETRY_HANDOFF.md) | Frontend telemetry & WebSocket/beacon observability specification (implemented on `origin/frontend`) |
| [NEVER_DO_THESE_MISTAKES.md](docs/frontend-dev/NEVER_DO_THESE_MISTAKES.md) | Frontend & integration safeguards (SSE event bleed, `content` vs `text`, non-destructive New Chat, modal traps, failover rules) |
| [RAISE_RAG_Pipeline_Blog.md](docs/frontend-dev/RAISE_RAG_Pipeline_Blog.md) | Engineering overview / blog write-up of the RAISE GraphRAG pipeline |
| [RAISE_Recent_Updates_5_Slide_Deck.md](docs/frontend-dev/RAISE_Recent_Updates_5_Slide_Deck.md) | Non-technical summary slide deck of RAISE multimodal, embedding, and reranker work |

---

## Contributors

- **Renu Kumari** — Program Manager (`@rkclimate20`)
- **Siddharth Tripathi** — Full Stack Developer & Principal GraphRAG Architect ([sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops))
