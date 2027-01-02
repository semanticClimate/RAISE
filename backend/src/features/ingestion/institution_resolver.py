"""
Academic Institution & Reporting Period Resolver
================================================
Component: `src.features.ingestion.institution_resolver`
Architecture Layer: Ingestion / Entity Canonicalization & Metadata Extraction

Overview:
---------
Dynamically resolves canonical institution/organization names and reporting
fiscal years from PDF filenames and front-matter pages without hardcoding any
specific university, institute, or organization names.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Tuple

logger = logging.getLogger("raise.ingestion.institution_resolver")

_NOISE_PHRASES = (
    "activities of",
    "highlights of",
    "table of",
    "report of",
    "annual report",
    "audit report",
    "preamble",
    "mandate",
    "contents",
    "foreword",
    "published in",
)


def _normalize_year_str(raw: str) -> str:
    cleaned = re.sub(r"\s*[-–]\s*", "-", raw.strip())
    return re.sub(r"^(20\d{2})-20(\d{2})$", r"\1-\2", cleaned)


def _extract_year(filename: str, front_text: str) -> str:
    # 1. Explicit range in filename (handles underscore delimiters such as AR_2023-24_Combined.pdf)
    for pat in (
        r"(?<![A-Za-z0-9])(20\d{2}\s*[-–]\s*(?:20)?\d{2})(?![A-Za-z0-9])",
        r"(?<![A-Za-z0-9])([12]\d\s*[-–]\s*\d{2})(?![A-Za-z0-9])",
        r"(?<![A-Za-z0-9])(20\d{2})(?![A-Za-z0-9])",
    ):
        m = re.search(pat, filename)
        if m:
            val = m.group(1)
            if re.match(r"^[12]\d\s*[-–]", val):
                val = f"20{val}"
            return _normalize_year_str(val)

    # 2. Range or single year in front-matter text
    sample = front_text[:5000]
    for pat in (
        r"(?<![A-Za-z0-9])(20\d{2}\s*[-–]\s*(?:20)?\d{2})(?![A-Za-z0-9])",
        r"(?<![A-Za-z0-9])(20\d{2})(?![A-Za-z0-9])",
    ):
        m = re.search(pat, sample)
        if m:
            return _normalize_year_str(m.group(1))

    return "Undated"


def _clean_candidate(raw: str) -> str:
    cand = re.sub(r"\s+", " ", raw).strip(" ,;:-–|©.")
    cand = re.sub(r"\b(?:ANNUAL\s+REPORT|AUDIT\s+REPORT)\b.*$", "", cand, flags=re.IGNORECASE).strip(" ,;:-–|")
    if cand.isupper():
        # Preserve acronyms inside parentheses or short uppercase tokens while title-casing words
        parts = []
        for tok in cand.split():
            if tok.startswith("(") and tok.endswith(")") and len(tok) <= 8:
                parts.append(tok)
            elif tok.lower() in {"of", "and", "for", "the", "in"} and parts:
                parts.append(tok.lower())
            else:
                parts.append(tok.title())
        cand = " ".join(parts)
    return cand


def identify_institution(pdf_path: Path, first_page_text: str) -> Tuple[str, str]:
    """Dynamically determine canonical institution/organization name and reporting year."""
    search_text = first_page_text or ""
    if len(search_text.strip()) < 200 and pdf_path.exists():
        try:
            import pymupdf

            with pymupdf.open(str(pdf_path)) as _pdoc:
                front_parts = []
                total_chars = 0
                for idx in range(min(25, len(_pdoc))):
                    t = (_pdoc[idx].get_text("text") or "").strip()
                    if t:
                        front_parts.append(t)
                        total_chars += len(t)
                        if total_chars >= 8000:
                            break
                if front_parts:
                    search_text = "\n".join(front_parts)
        except Exception:
            pass

    year = _extract_year(pdf_path.name, search_text)

    # Generic structural patterns matching institutional bodies across varied report layouts
    inst_patterns = [
        # Uppercase multi-word institute with optional parenthetical qualifier and campus city
        r"\b((?:INDIAN|NATIONAL|CENTRAL|STATE|FEDERAL)\s+(?:INSTITUTE|CENTRE|CENTER|COUNCIL|UNIVERSITY|ACADEMY|LABORATORY)\s+OF\s+[A-Z][A-Z\s&,\(\)\-]{2,90}?)(?=\s*(?:–\s*\d|\d{3,6}|ANNUAL\s+REPORT|AUDIT\s+REPORT|Contents|Published|\||$))",
        # Title-case institute/university with city or discipline qualifier
        r"\b((?:National|Indian|Central|State|Federal)\s+(?:Institute|Centre|Center|Council|University|Academy|Laboratory)\s+of\s+[A-Za-z][A-Za-z\s&,\(\)]{2,75}?)(?=\s*(?:\d{3,6}|Annual\s+Report|Audit\s+Report|Contents|\.\s|\||$))",
        # Uppercase research council / park / university headers
        r"\b([A-Z][A-Z&\s]{3,55}\s+(?:RESEARCH\s+AND\s+INNOVATION\s+COUNCIL|RESEARCH\s+PARK|UNIVERSITY|INSTITUTE|COUNCIL|ACADEMY|FOUNDATION))(?=\s*(?:ANNUAL\s+REPORT|AUDIT\s+REPORT|\d{3,6}|\.\s|\||$))",
        # Title-case "<Name> University / Research and Innovation Council / Institute of ... / Research Park"
        r"\b([A-Z][A-Za-z&]+(?:\s+(?:and|of|for|in)?\s*[A-Z][A-Za-z&]+){0,7}\s+(?:Research\s+and\s+Innovation\s+Council|Research\s+Park|University|Institute\s+of\s+[A-Z][A-Za-z&\s]{2,50}|Council\s+of\s+[A-Z][A-Za-z&\s]{2,50}|Academy|Foundation))(?=\s*(?:Annual\s+Report|Audit\s+Report|\d{3,6}|,|\.\s|\||$))",
    ]

    uni = ""
    head_slice = re.sub(r"\s+", " ", search_text[:10000])
    for pat in inst_patterns:
        for m in re.finditer(pat, head_slice):
            cand = _clean_candidate(m.group(1))
            c_low = cand.lower()
            if len(cand) <= 6 or any(noise in c_low for noise in _NOISE_PHRASES):
                continue
            # Reject generic fragments starting with pronouns/articles or verbs
            if c_low.split()[0] in {"the", "this", "for", "and", "about", "our", "at"}:
                continue
            uni = cand
            break
        if uni:
            break

    if uni:
        acro_match = re.search(rf"{re.escape(uni)}\s*\(([A-Z]{{2,10}})\)", head_slice, re.IGNORECASE)
        if acro_match:
            uni = f"{uni} ({acro_match.group(1).upper()})"
        else:
            fn_acr = re.search(r"\b([A-Z]{3,10})\b", pdf_path.stem)
            _ignored_acr = {"PDF", "FINAL", "MAIL", "REPORT", "ANNUAL", "AUDIT", "ARE", "AR", "DOC", "VOL"}
            if fn_acr and fn_acr.group(1) not in uni.upper() and fn_acr.group(1) not in _ignored_acr:
                uni = f"{uni} ({fn_acr.group(1)})"
    else:
        # Clean filename stem fallback (never hardcode any institution)
        stem_clean = re.sub(r"[-_]+", " ", pdf_path.stem)
        stem_clean = re.sub(r"\b(?:annual|audit|report|final|upload|english|mail|combined|are|ar|\d{4}|\d{2})\b", "", stem_clean, flags=re.IGNORECASE)
        stem_clean = re.sub(r"\s+", " ", stem_clean).strip()
        uni = stem_clean.title() if len(stem_clean) >= 2 else "Institutional Report"

    return uni, year
