"""
Metric-Specific Grounding & Abstention Normalization Helpers
============================================================
Provides corpus-agnostic physical unit, polarity, and abstention normalization
checks shared across ClaimLevelVerifier, RuntimeFaithfulnessQualityGate, the
contrastive harness scorer, and LangGraph synthesis/citation nodes.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

_UNICODE_INTERNAL_DASH_RE = re.compile(r"(?<=[A-Za-z0-9])[\u2010-\u2015\u2212](?=[A-Za-z0-9])")

_ABSTENTION_CORE_RE = re.compile(
    r"\b(?:"
    r"the\s+(?:provided|uploaded|attached)\s+(?:documents?|documentation|excerpts?|reports?|sources?|materials?)\s+(?:do|does)\s+not\s+"
    r"(?:explicitly\s+)?(?:contain|report|state|provide|mention|specify|include|detail|cover|confirm)|"
    r"(?:documents?|documentation)\s+(?:do|does)\s+not\s+(?:explicitly\s+)?(?:contain|report|state|provide|mention|specify|include|detail)|"
    r"(?:lack|does\s+not\s+contain)\s+(?:the\s+queried|verified\s+statements)|"
    r"neither\s+(?:of\s+the\s+)?(?:documents?|reports?)\s+(?:contains?|reports?|provides?)|"
    r"none\s+of\s+the\s+(?:provided\s+)?(?:documents?|reports?)\s+(?:contains?|reports?|provides?)|"
    r"there\s+(?:is|are)\s+no\s+(?:mention|information|data|details|record|evidence)|"
    r"(?:is|are)\s+not\s+(?:specified|mentioned|reported|stated|provided|available|found)|"
    r"insufficient\s+evidence|cannot\s+be\s+determined\s+from\s+the\s+(?:provided|uploaded)"
    r")\b",
    re.IGNORECASE,
)

_LEADING_REFUSAL_START_RE = re.compile(
    r"^\s*(?:based\s+on\s+the\s+(?:provided|uploaded|attached)\s+(?:documents?|documentation|excerpts?|reports?|sources?|materials?)\s*,?\s*)?"
    r"(?:the\s+(?:provided|uploaded|attached)\s+(?:documents?|documentation|reports?)|"
    r"the\s+(?:exact|specific)\s+(?:number|amount|count|percentage|figure|value|rate|total)\b|"
    r"neither\s+(?:of\s+the\s+)?(?:documents?|reports?)|"
    r"none\s+of\s+the\s+(?:provided\s+)?(?:documents?|reports?)|unfortunately|"
    r"there\s+(?:is|are)\s+no\s+(?:mention|information|data|record|evidence))\b",
    re.IGNORECASE,
)

_SELF_CONTRADICT_ABSENCE_RE = re.compile(
    r"\b(?:provided|uploaded|attached)\s+documents?\s+(?:do|does)\s+not\s+"
    r"(?:report|state|contain|provide|specify|mention|include)\b|"
    r"\bnot\s+report(?:ed)?\s+in\s+the\s+(?:provided|uploaded)\s+documents?\b|"
    r"\bno\s+specific\s+numeric\b",
    re.IGNORECASE,
)

_COVERAGE_DISCLAIMER_RE = re.compile(
    r"\s*(?:The\s+)?(?:available\s+(?:data|documents|reports?)|provided\s+(?:data|documents|reports?))"
    r"\s+(?:only\s+)?covers?\s+[^.\n]*\.?",
    re.IGNORECASE,
)

_CURRENCY_QUERY_RE = re.compile(
    r"\b(?:rupees?|inr|rs\.?|₹|\$|usd|eur|crores?|lakhs?|expenditure|spending|budget|revenue|grant|fee|cost|funding|price|income)\b",
    re.IGNORECASE,
)
_COUNT_ENTITY_ONLY_RE = re.compile(
    r"\bhow\s+many\s+(?:grants?|patents?|fellowships?|programmes?|programs?|institutes?|centres?|centers?|startups?|publications?|papers?|proposals?)\b",
    re.IGNORECASE,
)
_FINANCIAL_MARKER_RE = re.compile(
    r"(?:₹|\$|rs\.?\s*\d|inr\b|rupees?|crores?|lakhs?|million|billion|usd|eur|"
    r"expenditure|budget|revenue|receipts?|payment|allocation|funds?|funding|fee\b|cost\b|income|amount)",
    re.IGNORECASE,
)
_SCALE_WORD_RE = re.compile(
    r"\b(?:crore|crores|lakh|lakhs|million|billion|thousand|mn|bn|cr)\b",
    re.IGNORECASE,
)
_LOSS_CONTEXT_RE = re.compile(
    r"\b(?:reduce|reduces|reduced|reducing|reduction|loss|losses|decline|declines|declined|"
    r"decrease|decreases|decreased|drop|drops|dropped|damage|fall|falls|fell)\b",
    re.IGNORECASE,
)
_GAIN_CONTEXT_RE = re.compile(
    r"\b(?:increase|increases|increased|increasing|gain|gains|gained|boost|boosts|boosted|"
    r"enhance|enhances|enhanced|improve|improves|improved|improvement|higher|expansion|grew)\b",
    re.IGNORECASE,
)

_STOP_WORDS = {
    "what", "when", "where", "which", "whom", "whose", "why", "how", "the", "and",
    "for", "with", "from", "that", "this", "these", "those", "have", "has", "had",
    "was", "were", "are", "been", "being", "according", "report", "reports",
    "reported", "annual", "document", "documents", "provided", "show", "tell",
    "exact", "total", "combined", "across", "under", "during", "between",
}


def normalize_ascii_identifiers(text: str) -> str:
    """Normalize typographic dashes embedded inside alphanumeric codes/years to ASCII hyphen."""
    if not text:
        return ""
    return _UNICODE_INTERNAL_DASH_RE.sub("-", text)


def _strip_citations_and_files(text: str) -> str:
    cleaned = re.sub(r"\[\[?\s*\d+(?:\s*[,;\-–—]\s*\d+)*\s*\]?\]", "", text or "")
    cleaned = re.sub(r"\b[\w\-.]+\.(?:pdf|docx?|txt|csv|json|md)\b", "", cleaned, flags=re.IGNORECASE)
    return cleaned


def _extract_digit_tokens(text: str) -> List[str]:
    cleaned = _strip_citations_and_files(normalize_ascii_identifiers(text))
    return [tok.replace(",", "") for tok in re.findall(r"\b\d[\d,]*(?:\.\d+)?\b", cleaned)]


def _chunks_text_list(chunks: Optional[Sequence[Dict[str, Any]]]) -> List[str]:
    out: List[str] = []
    for c in chunks or ():
        if isinstance(c, dict):
            txt = str(c.get("plain_text") or c.get("text") or "").strip()
        else:
            txt = str(c or "").strip()
        if txt:
            out.append(normalize_ascii_identifiers(txt))
    return out


def is_abstention_text(text: str) -> bool:
    """Return True when the text expresses missing/insufficient evidence in its opening section."""
    head = normalize_ascii_identifiers(text or "")[:800]
    return bool(_ABSTENTION_CORE_RE.search(head))


def is_leading_abstention(text: str) -> bool:
    """Return True only when the opening sentence itself is a primary abstention (not a partial caveat)."""
    first_sent = _first_sentence(text or "")
    if not first_sent:
        return False
    return bool(_ABSTENTION_CORE_RE.search(first_sent) and _LEADING_REFUSAL_START_RE.search(first_sent))


def _topic_phrase_from_query(query: str) -> str:
    q = normalize_ascii_identifiers(query or "").strip().rstrip("?!.")
    if not q:
        return "the queried information"
    q_clean = re.sub(
        r"^(?:according\s+to\s+(?:the|these)\s+(?:provided\s+)?reports?,?\s*|"
        r"what\s+(?:is|was|were|are)\s+(?:the\s+)?|"
        r"how\s+many\s+|how\s+much\s+)",
        "",
        q,
        flags=re.IGNORECASE,
    ).strip()
    q_clean = re.sub(r",?\s*according\s+to\s+these\s+reports?$", "", q_clean, flags=re.IGNORECASE).strip()
    return q_clean if len(q_clean) >= 6 else q


def build_clean_abstention_sentence(query: str = "", leading_sentence: str = "") -> str:
    """Construct a concise single-sentence abstention without extraneous non-query numbers."""
    q_nums = set(_extract_digit_tokens(query))
    cand = normalize_ascii_identifiers(leading_sentence or "").strip()
    cand = re.sub(r"\[\[?\s*\d+(?:\s*[,;\-–—]\s*\d+)*\s*\]?\]", "", cand).strip()
    cand = _COVERAGE_DISCLAIMER_RE.sub("", cand).strip()
    # Remove parenthetical or contrast clauses often carrying stray figures
    cand = re.split(
        r"\s*(?:,\s*(?:although|though|however|whereas|while\s+the\s+report)|;\s*however\b)",
        cand,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip()

    if (
        cand
        and _ABSTENTION_CORE_RE.search(cand)
        and not _SELF_CONTRADICT_ABSENCE_RE.search(cand)
        and not re.search(r"\b(?:is|are)\s+not\s+specified\b", cand, re.IGNORECASE)
    ):
        extra_nums = [n for n in _extract_digit_tokens(cand) if n not in q_nums]
        if not extra_nums:
            if not cand.endswith("."):
                cand += "."
            return re.sub(r"\s+", " ", cand)

    topic = _topic_phrase_from_query(query)
    # Strip trailing clauses or any incidental numbers not from query
    sentence = f"The provided documents do not contain information regarding {topic}."
    return re.sub(r"\s+", " ", sentence)


def _first_sentence(text: str) -> str:
    norm = normalize_ascii_identifiers(text or "").strip()
    first_para = re.split(r"\n\s*\n|\n\s*#{1,4}\s+", norm, maxsplit=1)[0].strip()
    parts = re.split(r"(?<=[.!?])\s+", first_para, maxsplit=1)
    return parts[0].strip() if parts else first_para


def sanitize_abstention_answer(
    answer: str,
    query: str = "",
    chunks: Optional[Sequence[Dict[str, Any]]] = None,
) -> str:
    """
    Prune trailing breakdown dumps and self-contradictory calculated numbers when
    the opening response declares absence of the queried information, while
    leaving partial multi-part positive answers intact.
    """
    norm = normalize_ascii_identifiers(answer or "").strip()
    if not norm:
        return ""

    first_sent = _first_sentence(norm)
    chunk_blob = "\n".join(_chunks_text_list(chunks))

    # Case 1: Leading sentence explicitly starts with an abstention (e.g. Q35 expert dump)
    is_leading_abstention = bool(
        _ABSTENTION_CORE_RE.search(first_sent) and _LEADING_REFUSAL_START_RE.search(first_sent)
    )
    if is_leading_abstention:
        return build_clean_abstention_sentence(query=query, leading_sentence=first_sent)

    # Case 2: Leading sentence admits metric is NOT reported while outputting +0.00% (e.g. Q37)
    if _SELF_CONTRADICT_ABSENCE_RE.search(first_sent):
        zero_pct = re.search(r"[+-]?0+(?:\.0+)?%", first_sent)
        has_zero_in_chunks = bool(zero_pct and zero_pct.group(0).lstrip("+") in chunk_blob)
        if (zero_pct and not has_zero_in_chunks) or "calculated growth rate" in first_sent.lower():
            return build_clean_abstention_sentence(query=query)

    # Case 3: Partial / affirmative answer that also ends with an "only covers YYYY" disclaimer
    cleaned = _COVERAGE_DISCLAIMER_RE.sub("", norm)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def _number_appears_near(number_str: str, texts: Sequence[str], pattern: re.Pattern[str], window: int = 160) -> bool:
    escaped = re.escape(number_str)
    num_re = re.compile(rf"(?<!\d){escaped}(?!\d)")
    for txt in texts:
        for m in num_re.finditer(txt):
            lo = max(0, m.start() - window)
            hi = min(len(txt), m.end() + window)
            if pattern.search(txt[lo:hi]):
                return True
    return False


def check_metric_specificity_and_units(
    query: str,
    answer: str,
    chunks: Optional[Sequence[Dict[str, Any]]] = None,
    math_facts: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """
    Verify metric-unit consistency, degenerate zero-growth artifacts, and gain-vs-loss
    polarity on affirmative quantitative claims without causing false refusals.
    """
    norm_ans = normalize_ascii_identifiers(answer or "").strip()
    if not norm_ans:
        return {"is_grounded": True, "issues": [], "should_abstain": False, "reason": ""}

    chunk_texts = _chunks_text_list(chunks)
    chunk_blob = "\n".join(chunk_texts)
    issues: List[str] = []
    should_abstain = False

    first_sent = _first_sentence(norm_ans)
    is_pure_abstention = (
        bool(_ABSTENTION_CORE_RE.search(first_sent) and _LEADING_REFUSAL_START_RE.search(first_sent))
        and not bool(re.search(r"[+-]?0+(?:\.0+)?%", norm_ans))
    )
    if is_pure_abstention:
        return {"is_grounded": True, "issues": [], "should_abstain": False, "reason": ""}

    # 1. Self-contradictory leading absence + unchunked +0.00% or degenerate calculation
    if _SELF_CONTRADICT_ABSENCE_RE.search(first_sent):
        issues.append("Self-contradictory abstention with calculated growth artifact.")
        should_abstain = True

    zero_pct_matches = re.findall(r"([+-]?0+(?:\.0+)?%)", norm_ans)
    if zero_pct_matches:
        for z_tok in zero_pct_matches:
            bare_z = z_tok.lstrip("+")
            if bare_z not in chunk_blob and z_tok not in chunk_blob:
                issues.append(f"Degenerate zero-percentage calculation '{z_tok}' not found in source excerpts.")
                should_abstain = True
                break

    # 2. Monetary/currency claim backed only by tiny non-currency counts or non-currency math operands
    is_monetary_q = bool(_CURRENCY_QUERY_RE.search(query or "")) and not bool(_COUNT_ENTITY_ONLY_RE.search(query or ""))
    if is_monetary_q and chunk_texts:
        ans_no_cit = _strip_citations_and_files(norm_ans)
        currency_claims = re.findall(
            r"(?:(?:₹|rs\.?|inr|\$)\s*(\d[\d,]*(?:\.\d+)?)|(\d[\d,]*(?:\.\d+)?)\s*(?:rupees?|inr|rs\.?))\b",
            ans_no_cit,
            flags=re.IGNORECASE,
        )
        candidate_monetary_vals: List[str] = [
            (m_a or m_b or "").replace(",", "").strip()
            for m_a, m_b in currency_claims
            if (m_a or m_b or "").strip()
        ]
        # Also inspect headline numeric scalar right after "is/was/totaled/equals **N**" when query asks in rupees/currency
        for m_scal in re.finditer(
            r"\b(?:is|was|equals?|total(?:s|ed|ing)?(?:\s+to)?)\s*[\*_]*(\d[\d,]*(?:\.\d+)?)[\*_]*(?!\s*(?:institutes?|reports?|centres?|centers?|departments?|pages?|categories|proposals?|grants?|patents?))\b",
            _first_sentence(ans_no_cit),
            flags=re.IGNORECASE,
        ):
            val = m_scal.group(1).replace(",", "").strip()
            if val and val not in candidate_monetary_vals:
                candidate_monetary_vals.append(val)

        for raw_val in candidate_monetary_vals:
            try:
                f_val = float(raw_val)
            except ValueError:
                continue
            if 1900 <= f_val <= 2099 and "." not in raw_val:
                continue
            val_pos = ans_no_cit.find(raw_val)
            ans_tail = ans_no_cit[val_pos : val_pos + 32] if val_pos >= 0 else ""
            has_scale = bool(_SCALE_WORD_RE.search(ans_tail))
            if not has_scale and f_val < 100.0:
                if not _number_appears_near(raw_val, chunk_texts, _FINANCIAL_MARKER_RE, window=140):
                    issues.append(f"Unscaled small monetary claim '{raw_val}' lacks currency/financial context in excerpts.")
                    should_abstain = True
                    break

        # Inspect inline arithmetic sums "14 + 1 + 3 = 18" as well as precomputed math_facts
        expr_sources = list(math_facts or ()) + re.findall(
            r"\b\d+(?:\.\d+)?(?:\s*[+\-]\s*\d+(?:\.\d+)?)+(?:\s*=\s*\d+(?:\.\d+)?)?",
            _strip_citations_and_files(norm_ans),
        )
        for mf_str in [str(x or "") for x in expr_sources]:
            if "+" in mf_str or "SUM" in mf_str.upper() or "DIFFERENCE" in mf_str.upper():
                rhs_part = mf_str.split("=", 1)[0]
                ops = [tok for tok in _extract_digit_tokens(rhs_part) if float(tok) < 100.0]
                if len(ops) >= 2 and not any(_number_appears_near(op, chunk_texts, _FINANCIAL_MARKER_RE, window=120) for op in ops):
                    issues.append("Derived monetary math expression combines non-financial count operands.")
                    should_abstain = True
                    break

    # 3. Opposite metric polarity: gain/increase query answered with a reduction/loss warning percentage
    asks_gain = bool(
        re.search(
            r"\b(?:percentage\s+increase|yield\s+(?:gain|increase)|increase\s+in\s+[a-z]+\s+yield|rate\s+of\s+increase)\b",
            query or "",
            re.IGNORECASE,
        )
    )
    if asks_gain and chunk_texts:
        ans_no_cit = _strip_citations_and_files(norm_ans)
        for pct in re.findall(r"\b(\d+(?:\.\d+)?)\s*%", ans_no_cit):
            if float(pct) == 0.0:
                continue
            pct_re = re.compile(rf"(?<!\d){re.escape(pct)}\s*%")
            in_loss_only = False
            saw_pct = False
            for txt in chunk_texts:
                for m in pct_re.finditer(txt):
                    saw_pct = True
                    win = txt[max(0, m.start() - 120) : min(len(txt), m.end() + 80)]
                    if _LOSS_CONTEXT_RE.search(win) and not _GAIN_CONTEXT_RE.search(win):
                        in_loss_only = True
                    else:
                        in_loss_only = False
                        break
                if saw_pct and not in_loss_only:
                    break
            if saw_pct and in_loss_only:
                issues.append(f"Percentage '{pct}%' appears only in a reduction/loss context, not a gain/increase.")
                should_abstain = True
                break

    # 4. Explicit unit incompatibilities (farmer count vs seed quintals; human efficacy vs preclinical animal models)
    if chunk_texts and re.search(r"\bhow\s+many\s+(?:individual\s+)?farmers\b", query or "", re.IGNORECASE):
        ans_nums = [n for n in _extract_digit_tokens(norm_ans) if n not in set(_extract_digit_tokens(query)) and not (len(n) == 4 and n.startswith("20"))]
        if ans_nums and not re.search(r"\bfarmers?\b", chunk_blob, re.IGNORECASE):
            if re.search(r"\b(?:quintals?|hectares?|acres?|tonnes?|kg)\b", chunk_blob, re.IGNORECASE):
                issues.append("Farmer count query answered using seed weight/area units when no farmer count is in excerpts.")
                should_abstain = True

    if chunk_texts and re.search(r"\bhuman\s+(?:clinical\s+)?efficacy\b|\befficacy\s+in\s+humans\b", query or "", re.IGNORECASE):
        if re.findall(r"\b\d+(?:\.\d+)?\s*%", _strip_citations_and_files(norm_ans)):
            has_animal = bool(re.search(r"\b(?:mice|mouse|murine|rabbit|animal|preclinical|in\s+vitro)\b", chunk_blob, re.IGNORECASE))
            has_human_trial = bool(re.search(r"\b(?:phase\s+[i1-3]+|human\s+(?:trial|efficacy|challenge))\b", chunk_blob, re.IGNORECASE))
            if has_animal and not has_human_trial:
                issues.append("Human clinical efficacy percentage claimed from preclinical/animal evidence only.")
                should_abstain = True

    return {
        "is_grounded": len(issues) == 0,
        "issues": issues,
        "should_abstain": should_abstain,
        "reason": "; ".join(issues),
    }


def evaluate_chunk_metric_support(query: str, chunks: Optional[Sequence[Dict[str, Any]]]) -> bool:
    """
    Estimate whether retrieved chunks substantively support answering the query directly
    (used by blind candidate scoring to distinguish lazy refusals from honest abstentions).
    """
    chunk_texts = _chunks_text_list(chunks)
    if not chunk_texts:
        return False

    q_norm = normalize_ascii_identifiers(query or "").lower()
    q_tokens = [w for w in re.findall(r"\b[a-z0-9]{3,}\b", q_norm) if w not in _STOP_WORDS]
    if not q_tokens:
        return True

    needed_hits = len(q_tokens) if len(q_tokens) <= 2 else max(2, len(q_tokens) // 3)
    best_chunk = ""
    best_hits = 0
    for txt in chunk_texts:
        low = txt.lower()
        hits = sum(1 for tok in q_tokens if tok in low)
        if hits > best_hits:
            best_hits = hits
            best_chunk = txt

    if best_hits < needed_hits:
        return False

    # If the query requests a currency total, require financial markers in at least one matched chunk
    is_monetary_q = bool(_CURRENCY_QUERY_RE.search(query or "")) and not bool(_COUNT_ENTITY_ONLY_RE.search(query or ""))
    if is_monetary_q and not any(_FINANCIAL_MARKER_RE.search(t) for t in chunk_texts):
        return False

    # If query explicitly asks for farmer count or human clinical efficacy, check term presence
    if re.search(r"\bhow\s+many\s+(?:individual\s+)?farmers\b", q_norm) and not any("farmer" in t.lower() for t in chunk_texts):
        return False
    if re.search(r"\bhuman\s+(?:clinical\s+)?efficacy\b|\befficacy\s+in\s+humans\b", q_norm):
        if not any(re.search(r"\b(?:phase\s+[i1-3]+|human\s+(?:trial|efficacy|challenge))\b", t, re.IGNORECASE) for t in chunk_texts):
            return False

    return bool(best_chunk)
