"""
Autonomous Query Analyzer & Tool Selection Mixin
================================================
Deconstructs natural user queries into intents, target institutions, target fiscal years,
and selects the appropriate tool execution schedule.

Architectural Role & Analysis Pipeline:
---------------------------------------
1. Document Scope Discovery:
   - Identifies whether the query mentions a specific PDF in the active workspace.
   - Extracts university / institution names from active document filenames and metadata.

2. Temporal Filtering:
   - Detects target years (e.g. 2021, 2022, 2023, 2024, 2025) via regex pattern `20[12][0-9]`.

3. Query Intent Classification:
   - `COMPARATIVE_ANALYSIS`: Triggered if multiple institutions are extracted, or keywords
     like "compare", "versus", "vs" appear.
     Selected tools: `structured_fact_search`, `comparative_engine`, `vector_search`, `claim_verifier`.
   - `RELATIONSHIP_QUERY`: Triggered by organizational keywords ("who leads", "director", "collaborated with").
     Selected tools: `cypher_query`, `graph_traversal`, `vector_search`, `claim_verifier`.
   - `SIMPLE_FACT`: Triggered by financial or metric keywords ("balance sheet", "audit", "budget", "expenditure").
     Selected tools: `structured_fact_search`, `vector_search`, `claim_verifier`.
   - `SEMANTIC_EXPLORATION`: Default research query.
     Selected tools: `vector_search`, `graph_traversal`, `claim_verifier`.

4. Mathematical Operand Extractor (`_extract_math_operands`):
   - Searches markdown table rows and matching sentences for numbers to support arithmetic operations
     (e.g., computing growth rates, sums, differences).

How to Update or Tune:
----------------------
- To add a new intent category or tool, modify `analyze_query()`.
- To update keyword lists for financial or organizational queries, edit `analyze_query()`.
"""

from __future__ import annotations

import re
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .router_models import AgentExecutionPlan


class QueryAnalyzerMixin:
    """Provides query intent classification, institution extraction, and operand parsing."""

    def _get_active_documents(self) -> List[str]:
        """Dynamically fetch list of confirmed active PDF filenames from manifest."""
        try:
            from src.core.config import MANIFEST_FILE
            manifest_file = MANIFEST_FILE
        except Exception:
            from src.core.config import settings
            manifest_file = settings.processed_dir / "ingested_manifest.json"
        if manifest_file.exists():
            try:
                data = json.loads(manifest_file.read_text(encoding="utf-8"))
                return [d["filename"] for d in data.get("ready_documents", []) if "filename" in d]
            except Exception:
                pass
        return []

    @staticmethod
    def _extract_relevant_chunk_text(text: str, query: str = "", max_chars: int = 16000) -> str:
        """Preserves chunk text up to max_chars, centering around query keyword density if longer."""
        if len(text) <= max_chars:
            return text
        # If the text is a structured table, roster, or schedule, preserve from the beginning up to max_chars
        # rather than slicing from the middle which severs column headers and leading serial numbers.
        is_table_content = bool(
            "|" in text or "sl. no." in text.lower() or "\n1.\n" in text or re.search(r"^\s*1\.\s+", text, re.MULTILINE)
        )
        if is_table_content:
            return text[:max_chars]

        if query:
            stop_words = {"what", "which", "where", "when", "that", "this", "from", "with", "have", "does", "about", "into"}
            query_words = [w for w in re.findall(r"\b[a-zA-Z0-9_\-]{4,}\b", query) if w.lower() not in stop_words]
            matches = []
            for qw in query_words:
                for m in re.finditer(r"\b" + re.escape(qw) + r"\b", text, re.IGNORECASE):
                    matches.append(m.start())
            if matches:
                best_idx = matches[0]
                best_count = -1
                for idx in matches:
                    count = sum(1 for m in matches if idx - 150 <= m <= idx + 650)
                    if count > best_count:
                        best_count = count
                        best_idx = idx
                start_idx = max(0, best_idx - 500)
                return text[start_idx : start_idx + max_chars]
        return text[:max_chars]

    @staticmethod
    def _linearize_markdown_table_cells(text: str) -> str:
        """
        Annotates Markdown pipe-table data cells (columns 1..N) with their exact
        column header labels (e.g. `| Overall | Global: 665 | India: 21 |`) so
        synthesis LLMs cannot transpose adjacent numeric columns across rows.
        """
        if not text or "|" not in text:
            return text

        sep_re = re.compile(r"^\|\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$")
        lines = text.split("\n")
        out: List[str] = []
        active_headers: Optional[List[str]] = None
        i = 0

        while i < len(lines):
            line = lines[i]
            stripped = line.strip()

            if (
                i + 1 < len(lines)
                and stripped.startswith("|")
                and sep_re.match(lines[i + 1].strip())
            ):
                headers = [c.strip() for c in stripped.strip("|").split("|")]
                active_headers = headers
                out.append(line)
                out.append(lines[i + 1])
                i += 2
                continue

            if active_headers and stripped.startswith("|"):
                cells = [c.strip() for c in stripped.strip("|").split("|")]
                if len(cells) == len(active_headers):
                    labeled = [cells[0]]
                    for h, val in zip(active_headers[1:], cells[1:]):
                        h_clean = h.strip()
                        v_clean = val.strip()
                        if (
                            h_clean
                            and not re.match(r"^-{2,}$", h_clean)
                            and v_clean
                            and v_clean not in ("-", "~", "—", "N/A", "Nil")
                            and not v_clean.lower().startswith(f"{h_clean.lower()}:")
                        ):
                            labeled.append(f"{h_clean}: {v_clean}")
                        else:
                            labeled.append(v_clean)
                    out.append("| " + " | ".join(labeled) + " |")
                    i += 1
                    continue
                active_headers = None

            if active_headers and not stripped.startswith("|"):
                active_headers = None

            out.append(line)
            i += 1

        return "\n".join(out)

    def analyze_query(
        self,
        query: str,
        active_docs: Optional[List[str]] = None,
        doc_filter: Optional[str] = None,
    ) -> AgentExecutionPlan:
        """Deconstruct natural query into intent, target universities/documents, and tools."""
        q_lower = query.lower()
        active_doc_list = active_docs if active_docs is not None else self._get_active_documents()

        # 1. Dynamically identify Target Document Filter from Active Workspace or explicit argument
        target_doc = doc_filter if (doc_filter and doc_filter != "ALL") else None
        if not target_doc:
            matched_docs: List[str] = []
            for fname in active_doc_list:
                stem = Path(fname).stem.lower().replace("_", " ").replace("-", " ")
                if fname.lower() in q_lower or (len(stem) > 4 and stem in q_lower):
                    matched_docs.append(fname)
            if len(matched_docs) == 1:
                target_doc = matched_docs[0]

        # 2. Identify University Keywords or Names
        unis: List[str] = []
        for fname in active_doc_list:
            clean_name = Path(fname).stem.replace("_", " ").replace("-", " ")
            words = [w for w in clean_name.split() if len(w) > 3 and w.lower() not in {"report", "annual", "english", "final", "upload", "combined"}]
            if any(w.lower() in q_lower for w in words):
                if clean_name not in unis:
                    unis.append(clean_name)

        # 3. Identify Years
        years: List[int] = []
        for y_match in re.finditer(r"\b(20[12][0-9])\b", query):
            years.append(int(y_match.group(1)))

        # 4. Classify Query Type
        if len(unis) >= 2 or "compare" in q_lower or "versus" in q_lower or " vs " in q_lower:
            q_type = "COMPARATIVE_ANALYSIS"
            tools = ["structured_fact_search", "comparative_engine", "vector_search", "claim_verifier"]
        elif any(w in q_lower for w in ["who leads", "director", "collaborated with", "partner", "relationship", "network", "programs", "institutes", "centres", "initiatives", "faculty"]):
            q_type = "RELATIONSHIP_QUERY"
            tools = ["cypher_query", "graph_traversal", "vector_search", "claim_verifier"]
        elif any(w in q_lower for w in ["balance sheet", "audit", "cag", "financial", "expenditure", "grant", "budget", "patents", "enrollment", "funding", "money", "rupees", "inr", "crore", "lakh"]):
            q_type = "SIMPLE_FACT"
            tools = ["structured_fact_search", "vector_search", "claim_verifier"]
        else:
            q_type = "SEMANTIC_EXPLORATION"
            tools = ["vector_search", "graph_traversal", "claim_verifier"]

        plan = AgentExecutionPlan(
            query=query,
            query_type=q_type,
            extracted_universities=unis,
            selected_tools=tools,
            target_years=years,
        )
        if target_doc:
            plan.retrieved_evidence["target_doc_filter"] = target_doc
        return plan

    def _get_bm25_search(
        self,
        query: str,
        top_k: int = 12,
        doc_filter: Optional[str] = None,
        active_docs: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Performs lexical BM25 retrieval across processed chunks or ChromaDB collection."""
        if active_docs is not None and len(active_docs) == 0:
            return []
        try:
            from src.retrieval.bm25 import SelfContainedBM25
            if not hasattr(self, "_cached_bm25") or self._cached_bm25 is None:
                try:
                    from src.core.config import CHUNKS_DIR
                    chunks_dir = CHUNKS_DIR
                except Exception:
                    from src.core.config import settings
                    chunks_dir = settings.processed_dir / "chunks"
                corpus_chunks = []
                if chunks_dir.exists():
                    for cf in chunks_dir.glob("*_chunks.json"):
                        try:
                            c_list = json.loads(cf.read_text(encoding="utf-8"))
                            if isinstance(c_list, list):
                                corpus_chunks.extend(c_list)
                        except Exception:
                            pass
                if not corpus_chunks and hasattr(self, "vector_engine") and self.vector_engine.collection:
                    try:
                        cdata = self.vector_engine.collection.get()
                        for idx, cid in enumerate(cdata.get("ids", [])):
                            corpus_chunks.append({
                                "chunk_id": cid,
                                "plain_text": cdata["documents"][idx] if idx < len(cdata["documents"]) else "",
                                "metadata": cdata["metadatas"][idx] if idx < len(cdata["metadatas"]) else {},
                            })
                    except Exception:
                        pass
                self._cached_bm25 = SelfContainedBM25(corpus_chunks) if corpus_chunks else None

            if self._cached_bm25:
                raw_hits = self._cached_bm25.search(query, top_k=top_k, active_docs=active_docs)
                res = []
                for b in raw_hits:
                    pdf_n = b.get("pdf_filename") or (b.get("metadata") or {}).get("pdf_filename", "")
                    if doc_filter and doc_filter != "ALL" and pdf_n:
                        clean_df = re.sub(r"[^a-zA-Z0-9]", "", str(doc_filter).lower())
                        clean_n = re.sub(r"[^a-zA-Z0-9]", "", str(pdf_n).lower())
                        if clean_df not in clean_n and clean_n not in clean_df:
                            continue
                    b_meta = dict(b.get("metadata") or {})
                    if "pdf_filename" not in b_meta:
                        b_meta["pdf_filename"] = b.get("pdf_filename")
                    if "primary_page" not in b_meta:
                        b_meta["primary_page"] = b.get("primary_page", 1)
                    if "heading" not in b_meta:
                        b_meta["heading"] = b.get("heading", "")
                    if "chunk_id" not in b_meta:
                        b_meta["chunk_id"] = b.get("chunk_id")
                    if "doc_id" not in b_meta:
                        b_meta["doc_id"] = b.get("document_id")
                    res.append({
                        "id": b.get("chunk_id"),
                        "chunk_id": b.get("chunk_id"),
                        "text": b.get("plain_text", ""),
                        "similarity": round(float(b.get("bm25_score", 1.0)), 4),
                        "boosted_score": round(float(b.get("bm25_score", 1.0)), 4),
                        "metadata": b_meta,
                    })
                return res
        except Exception:
            pass
        return []

    def _extract_math_operands(
        self,
        query: str,
        chunks: List[Dict[str, Any]],
        intent: str,
    ) -> Tuple[List[float], Optional[str]]:
        """
        Extract numerical operands and units from retrieved chunks and tabular rows
        matching the query's semantic keywords, enforcing unit/metric compatibility
        and rejecting unrelated single-clause counts.
        """
        unit = None
        q_lower = query.lower()
        if "crore" in q_lower:
            unit = "Rs. Crore"
        elif "lakh" in q_lower:
            unit = "Rs. Lakh"
        elif "%" in q_lower or "percent" in q_lower:
            unit = "%"
        elif re.search(r"\b(?:inr|rupees?|rs\.?)\b|₹", q_lower):
            unit = "INR"
        elif any("crore" in (c.get("text") or "").lower() for c in chunks):
            unit = "Rs. Crore"
        elif any("lakh" in (c.get("text") or "").lower() for c in chunks):
            unit = "Rs. Lakh"

        requires_currency = bool(
            re.search(r"\b(?:rupees?|inr|rs\.?|crores?|lakhs?|expenditure|budget|cost|revenue|grant|funding)\b|₹|\$", q_lower)
        )
        requires_percent = bool(
            re.search(r"%|percent|percentage|growth\s+rate", q_lower)
        )
        currency_ctx_re = re.compile(
            r"\b(?:rupees?|inr|rs\.?|crores?|lakhs?|expenditure|budget|cost|revenue|grant|funding|allocation|receipt|payment)\b|₹|\$",
            re.IGNORECASE,
        )

        stop_words = {
            "what", "was", "the", "growth", "rate", "of", "in", "between", "and", "fy", "year",
            "total", "sum", "average", "to", "for", "is", "by", "how", "much", "many", "combined",
            "all", "across", "annual", "report", "reports", "show", "calculate", "find", "net",
            "change", "exact", "percentage", "increase", "decrease", "under", "conditions",
            "consolidated", "produced", "did", "does", "were", "are", "from", "with", "that",
            "this", "which", "using", "institutes", "institute", "rupees", "inr", "crore", "lakh",
        }
        kw_tokens = [w for w in re.findall(r"\b[a-zA-Z]{3,}\b", q_lower) if w not in stop_words]
        min_kw_hits = 2 if len(kw_tokens) >= 2 else 1

        candidates: List[float] = []
        meta_pfx = (
            "[table summary", "document:", "pages:", "page span:",
            "summary:", "range:", "first item:", "last item:", "heading:",
        )

        def _extract_row_or_sentence_numbers(snippet: str) -> List[float]:
            cleaned_s = re.sub(r"\b\d{1,4}\s*[-–—]\s*\d{1,4}\b", " ", snippet)
            nums: List[float] = []
            for m in re.finditer(r"(?:Rs\.?|INR|\$)?\s*(\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\b", cleaned_s):
                val_str = m.group(1).replace(",", "")
                try:
                    fval = float(val_str)
                    if 1900 <= fval <= 2099 and "." not in val_str:
                        continue
                    nums.append(fval)
                except ValueError:
                    continue
            return nums

        def _validate_candidates(vals: List[float]) -> bool:
            if len(vals) < 2:
                return False
            if intent.upper() in ("GROWTH_RATE", "DIFFERENCE", "RATIO") and len(set(vals)) < 2:
                return False
            return True

        # 1. Search real markdown pipe-table rows containing matching keywords
        for c in chunks:
            text = c.get("text") or ""
            for line in text.split("\n"):
                l_strip = line.strip()
                l_lower = l_strip.lower()
                if (
                    not l_strip.startswith("|")
                    or l_lower.startswith(meta_pfx)
                    or re.match(r"^\|\s*:?-{2,}:?", l_strip)
                ):
                    continue
                row_hits = sum(1 for k in kw_tokens if k in l_lower) if kw_tokens else 0
                if row_hits >= 1:
                    if requires_currency and not currency_ctx_re.search(f"{text[:300]}\n{l_strip}"):
                        continue
                    cells = [col.strip() for col in l_strip.split("|") if col.strip()]
                    eval_cells = cells
                    if len(cells) >= 3 and cells[0].isdigit() and 1 <= int(cells[0]) <= 30:
                        eval_cells = cells[1:]
                    for cell in eval_cells:
                        candidates.extend(_extract_row_or_sentence_numbers(cell))
            if _validate_candidates(candidates):
                return candidates, unit

        # 2. Search prose sentences matching keywords with strict unit & semantic compatibility
        candidates.clear()
        for c in chunks:
            text = c.get("text") or ""
            for line in text.split("\n"):
                l_strip = line.strip()
                l_lower = l_strip.lower()
                if not l_strip or l_lower.startswith(meta_pfx) or "|" in l_strip:
                    continue
                for s in re.split(r"(?<=[.!?])\s+", l_strip):
                    s_lower = s.lower()
                    sent_hits = sum(1 for k in kw_tokens if k in s_lower) if kw_tokens else 0
                    if sent_hits < min_kw_hits:
                        continue
                    if requires_currency and not currency_ctx_re.search(s):
                        continue
                    if requires_percent and not ("%" in s_lower or "percent" in s_lower or "increase" in s_lower or "growth" in s_lower):
                        continue
                    s_nums = _extract_row_or_sentence_numbers(s)
                    if _validate_candidates(s_nums):
                        return s_nums, unit

        return [], unit
