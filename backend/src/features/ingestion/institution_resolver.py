"""
Academic Institution & Reporting Period Resolver
================================================
Component: `src.features.ingestion.institution_resolver`
Architecture Layer: Ingestion / Entity Canonicalization & Metadata Extraction

Overview:
---------
Resolves canonical university / research council names and academic / reporting fiscal years
from PDF filenames and cover page text.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Tuple

logger = logging.getLogger("raise.ingestion.institution_resolver")


def identify_institution(pdf_path: Path, first_page_text: str) -> Tuple[str, str]:
    """Dynamically determine canonical institution or organization name and academic/reporting year (zero hardcoded entities)."""
    # Check filename first for explicit reporting period e.g. 22-23, 2022-23, 2024-25
    year = ""
    fn_year_match = re.search(r"\b(20[12][0-9][-–](?:20)?[0-9]{2})\b", pdf_path.name)
    if fn_year_match:
        year = fn_year_match.group(1)
    else:
        fn_short_match = re.search(r"\b([12][0-9][-–][0-9]{2})\b", pdf_path.name)
        if fn_short_match:
            year = f"20{fn_short_match.group(1)}"
        else:
            fn_single_year = re.search(r"\b(20[12][0-9])\b", pdf_path.name)
            if fn_single_year:
                year = fn_single_year.group(1)

    search_text = first_page_text or ""
    if len(search_text.strip()) < 120 and pdf_path.exists():
        try:
            import pymupdf
            with pymupdf.open(str(pdf_path)) as _pdoc:
                front_parts = []
                total_chars = 0
                for idx in range(min(15, len(_pdoc))):
                    t = (_pdoc[idx].get_text("text") or "").strip()
                    if t:
                        front_parts.append(t)
                        total_chars += len(t)
                        if total_chars >= 6000:
                            break
                if front_parts:
                    search_text = "\n".join(front_parts)
        except Exception:
            pass

    combined_text = (pdf_path.name + " " + search_text[:3000]).lower()
    if not year:
        year_match = re.search(r"(20[12][0-9](?:[-–][0-9]{2,4})?)", combined_text)
        year = year_match.group(1) if year_match else "2024-25"

    # Dynamic extraction: identify proper-noun organizational entities (reject lowercase TOC fragments like "Activities of the Institute")
    inst_patterns = [
        r"\b((?:National|Indian|Central|State|Federal)\s+(?:Institute|Centre|Center|Council|University|Academy|Laboratory)\s+of\s+[A-Z][A-Za-z\s&,]{3,70}?)(?=\s*[\n,\.\(\|]|$)",
        r"\b([A-Z][A-Za-z&]+(?:\s+(?:and|of|for)?\s*[A-Z][A-Za-z&]+){0,7}\s+(?:Research\s+and\s+Innovation\s+Council|University|Institute\s+of\s+[A-Z][A-Za-z&\s]{3,50}|Council\s+of\s+[A-Z][A-Za-z&\s]{3,50}))(?=\s*[\n,\.\(\|]|$)",
    ]
    uni = ""
    for pat in inst_patterns:
        for m in re.finditer(pat, search_text[:8000]):
            cand = re.sub(r"\s+", " ", m.group(1)).strip()
            c_low = cand.lower()
            if len(cand) <= 6 or any(noise in c_low for noise in ("activities of", "highlights of", "table of", "report of", "preamble", "mandate")):
                continue
            uni = cand
            break
        if uni:
            break

    if uni:
        if uni.isupper():
            uni = uni.title()
        acro_match = re.search(rf"{re.escape(uni)}\s*\(([A-Z]{{2,8}})\)", search_text[:8000], re.IGNORECASE)
        if acro_match:
            uni = f"{uni} ({acro_match.group(1).upper()})"
    else:
        uni = pdf_path.stem.replace("_", " ").replace("-", " ").title()

    return uni, year
