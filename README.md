# RAISE Handover & Engineering Documentation (`handover`)

Welcome to the dedicated **`handover`** documentation branch for **RAISE (Research Assessment Intelligence & Semantic Extraction)**.

All architecture manuals, optimization benchmarks, recurring error playbooks, strict repo invariants, and frontend handoff specifications maintained by [sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops) for the RAISE LLM platform live here so that code branches (**`main`**, **`backend`**, **`frontend`**, **`re-testing`**) remain uncluttered and production-ready.

---

## Live Branch & Verification Snapshot

| Item | Status / Pointer | Verified Result |
| :--- | :--- | :--- |
| **`re-testing` (Monorepo Workbench)** | Commit `9b2b005` | GitHub CI [Run 49416083122](https://github.com/semanticClimate/RAISE/actions/runs/49416083122): **`232 passed, 3 skipped, 0 failed`** (`py_compile` + `7a`–`7e`) |
| **`backend` (`origin/backend` Flat Root)** | Commit `6276730` (via [PR #8](https://github.com/semanticClimate/RAISE/pull/8)) | Pre-merge CI [Run 49416095564](https://github.com/semanticClimate/RAISE/actions/runs/49416095564): **`223 passed, 12 skipped, 0 failed`**; post-merge [Run 49419281123](https://github.com/semanticClimate/RAISE/actions/runs/49419281123): **`completed success`** |
| **`frontend` (`origin/frontend`)** | Untouched by backend track | `git diff --stat origin/frontend origin/re-testing:frontend` = `0 insertions, 0 deletions` |
| **Local Windows Suite (RTX 3090)** | Commit `9b2b005` | `220 passed, 3 warnings, 0 failed` across all 43 non-live-NIPGR backend test files (`ENABLE_REDIS=false`); live NIPGR suites pass in CI Step `7e` |
| **Active Corpus (`data/documents/`)** | NIPGR-only | Strictly `NIPGR-22-23.pdf` & `NIPGR_BRIC_Annual_Report_2025.pdf` |

---

## Document Index

| Document | Purpose |
| :--- | :--- |
| [HANDOVER_MASTER_GUIDE.md](docs/HANDOVER_MASTER_GUIDE.md) | Project goal, team contributors, branch topology invariants (`AGENTS.md` / `GEMINI.md`), zero-hardcoding rules, hybrid Gemini + vLLM routing, CI secrets, and runbook |
| [HARNESS2_AND_BENCHMARKS.md](docs/HARNESS2_AND_BENCHMARKS.md) | Production pipeline harness (`StageLedger`, `scrub_env`, `QueryHarnessProfile`, Contrastive Propose–Probe–Compose, `ReasoningMemory`, seeded sweeps) & full RAGAS / 18-case NIPGR / Multi-LLM panel results |
| [ERROR_PLAYBOOK.md](docs/ERROR_PLAYBOOK.md) | Root causes, fixes, and verification commands for all recurring Windows, Linux/Docker, and Ubuntu CI errors |
| [THINGS_NOT_TO_TRY.md](docs/THINGS_NOT_TO_TRY.md) | Dead ends, architectural violations, flaky traps, and anti-patterns to avoid |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Visual system architecture, Nginx/FastAPI ingress, LangGraph multi-substrate GraphRAG flow, and multimodal reranker routing |
| [TEMP_README.md](docs/TEMP_README.md) | Local development setup, ingestion pipeline instructions, production deployment (Nginx/Gunicorn/Docker), and known constraints |
| [FRONTEND_FAQ_HANDOFF.md](docs/FRONTEND_FAQ_HANDOFF.md) | Frontend developer specification for Trust/Pipeline/Language FAQ content, multimodal clipboard image paste (`/api/chat` `query_images`), and dynamic CLI parity |

### Frontend Dev (`docs/frontend-dev/`)

| Document | Purpose |
| :--- | :--- |
| [FRONTEND_BACKEND_HANDOFF.md](docs/frontend-dev/FRONTEND_BACKEND_HANDOFF.md) | Frontend-to-backend integration handoff notes and contract details |
| [FRONTEND_TELEMETRY_HANDOFF.md](docs/frontend-dev/FRONTEND_TELEMETRY_HANDOFF.md) | Frontend telemetry and observability handoff specification |
| [IMPROVEMENT_FOR_BACKEND.md](docs/frontend-dev/IMPROVEMENT_FOR_BACKEND.md) | Backend improvement requests and notes from frontend development |
| [NEVER_DO_THESE_MISTAKES.md](docs/frontend-dev/NEVER_DO_THESE_MISTAKES.md) | Common pitfalls and mistakes to avoid during frontend development |
| [RAISE_RAG_Pipeline_Blog.md](docs/frontend-dev/RAISE_RAG_Pipeline_Blog.md) | Overview/blog write-up of the RAISE RAG pipeline |
| [RAISE_Recent_Updates_5_Slide_Deck.md](docs/frontend-dev/RAISE_Recent_Updates_5_Slide_Deck.md) | Five-slide summary deck of recent RAISE updates |

---

## Contributors

- **Renu Kumari** — Program Manager (`@rkclimate20`)
- **Siddharth Tripathi** — Full Stack Developer & Principal GraphRAG Architect ([sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops))
