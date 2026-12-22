# Things NOT to Try (Hard-Won Anti-Patterns & Dead Ends)

> Save LLM engineering time and avoid breaking CI, branch topology, or data integrity by avoiding these proven pitfalls documented by [sid0sid-ops (Siddharth_Tripathi)](https://github.com/sid0sid-ops) during RAISE production hardening.

1. **DO NOT edit `frontend/` or push directly to `origin/frontend` from backend workflows.**
   - Keep frontend requests strictly documented in handoff files (`FRONTEND_FAQ_HANDOFF.md`) rather than mixing frontend changes into backend PRs.
2. **DO NOT place `backend/` wrapper subfolders or `evaluation/` onto `origin/backend`, and DO NOT place loose `src/` / `server.py` at `re-testing` root.**
   - Violates `AGENTS.md` topology invariants and breaks relative imports/CI scripts. Never mirror `backend/src/` at the repository root.
3. **DO NOT commit non-NIPGR PDFs or legacy benchmark JSONs (`Medical_Knowledge_Corpus.pdf`, `graphrag_benchmark_results.json`, `run_graphrag_benchmark.py`) or extra exploratory `*.md` files to `re-testing` / `main`.**
   - Code branches stay strictly scoped (`NIPGR-22-23.pdf`, `NIPGR_BRIC_Annual_Report_2025.pdf`, canonical `README.md`). Use `documents` / `handover` for extended docs.
4. **DO NOT hardcode model IDs, Hugging Face checkpoints, university names, or reference repo names (`"harness2"`, `"serenity"`) inside `backend/src/`, `backend/tests/`, or `evaluation/*.py`.**
   - Automated AST checks in `backend/tests/test_no_hardcoded_models.py` will fail the build immediately. Always import `models` from `src.core.config`.
5. **DO NOT use raw substring checks (`kw in text.lower()`) for short words like `"rti"` or `"rate"`.**
   - `"rti"` matches `"participation"`; `"rate"` matches `"citrate"`, `"substrate"`, `"nitrate"`, etc. Always use `\b...\b` word-boundary regexes.
6. **DO NOT put `pytest.importorskip(...)` at module top level in files expected to run standalone on isolated `origin/backend`.**
   - It produces `0 tests collected` → pytest **exit code `5`**, failing CI bash steps. Use `try ... except ImportError` + `pytestmark = pytest.mark.skipif(...)`.
7. **DO NOT mutate `os.environ` inside `ThreadPoolExecutor` / concurrent contrastive workers.**
   - Global env changes race across parallel probe threads and leak state (`RAISE_RERANKER_POLICY`) into subsequent pytest tests. Pass per-plan config in `plan.retrieved_evidence`.
8. **DO NOT run concurrent contrastive probes (`max_workers=2`) against single-GPU local providers (`vllm`, `local`, `ollama`).**
   - Concurrent heavy prefill requests cause KV-cache contention and HTTP timeouts on 24 GB GPUs. Keep `probe_workers = 1` for local providers and `probe_workers = 2` for cloud providers.
9. **DO NOT set a single `document_filter` when multiple active documents match a comparative query, or run unbalanced single-pool top-k retrieval across multi-doc workspaces.**
   - One verbose report dominates top-k and starves the second report. Use `search_multi_doc_balanced()`, `balance_chunks_by_doc()`, and `len(matched_docs) == 1` filtering.
10. **DO NOT pass new optional keyword arguments unconditionally to injected collaborator mocks like `self.reranker.rerank(...)`.**
    - Minimal test stubs (`lambda query, candidates, text_key="text", top_n=8: ...`) will raise `TypeError`. Only include optional kwargs when set, with a `TypeError` compatibility fallback.
11. **DO NOT load `google/embeddinggemma-2` in `torch.float16` or run `test_*` without CPU-safe `torch` / `torchvision` on CI.**
    - `float16` causes NaN/zero embeddings; missing `torchvision` breaks `EmbeddingGemma2VideoProcessor`.
12. **DO NOT open multiple `chromadb.PersistentClient` directories inside one Windows Python process during heavy evaluation runs.**
    - Always isolate eval corpora with `RAISE_DATA_DIR` / `CHROMA_PERSIST_DIRECTORY` in a clean subprocess.
13. **DO NOT run all 28–45 Torch/Sklearn/Chroma/gRPC tests together in one Ubuntu 24.04 Python process without `conftest.py` cleanup + per-file isolation.**
    - Mixed C++ static destructors trigger intermittent `Py_FinalizeEx` `SIGABRT (134)` after tests pass.
14. **DO NOT fabricate or extrapolate scores for unconfigured LLM/Kaggle slots (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `XAI_API_KEY`, `KAGGLE_KEY`).**
    - Always emit honest `SKIPPED_UNCONFIGURED` status unless credentials are genuinely active.
15. **DO NOT let trailing HTTP `404` responses in Gemini fallback loops overwrite earlier `429` / `503` errors, or set `temperature=0.0` on local vLLM.**
    - Cache `404` models in `GeminiProvider._dead_models`, preserve error priority (`429/503 > timeout > 404`), and keep `temperature >= 0.05` + `frequency_penalty = 0.05` on vLLM.
16. **DO NOT commit API tokens (`GEMINI_API_KEY`, `HF_TOKEN`, GitHub PATs) into `.env.example`, `.agents/mcp_config.json`, test fixtures, or markdown docs.**
