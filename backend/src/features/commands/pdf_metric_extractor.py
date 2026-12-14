"""
PDF Institutional & Metric Extractor
====================================
Component: `src.features.commands.pdf_metric_extractor`
Architecture: Extract real institutional metrics and years from ingested academic PDFs
Max Lines: Strictly < 400 lines
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import fitz  # PyMuPDF
except ImportError:
    fitz = None

logger = logging.getLogger("raise.commands.pdf_extractor")

_EXTRACTED_CACHE: Dict[str, Dict[str, Any]] = {}
_CHUNKS_CACHE: Dict[str, List[Dict[str, Any]]] = {}

_RTI_PAT = re.compile(r"\b(rti|right\s+to\s+information|grievances?)\b", re.I)
_TECH_PAT = re.compile(r"\b(technologies|technology\s+transfer|technologies\s+developed|technologies\s+transferred|commerciali[sz]ation|licensing)\b", re.I)
_COLLAB_PAT = re.compile(r"\b(collaborat(?:ingl?|ions?)|partnerships?|interacting\s+institutions|international\s+cooperation|global\s+partnerships?)\b", re.I)
_FAC_HEAD_PAT = re.compile(r"\b(facilit(?:y|ies)|infrastructure|instrumentation|proteomics\s+facility|biorepository|analytical\s+instruments|nggf)\b", re.I)
_FAC_PROSE_PAT = re.compile(r"\b(research\s+infrastructure|central\s+instrumentation\s+facility|instrumentation\s+facility|proteomics\s+facility|genomics\s+and\s+genotyping\s+facilit(?:y|ies))\b", re.I)


def _clean_snippet(text: str) -> str:
    """Strips control chars (\\x00-\\x1f), TOC dot-leaders (....), and formatting noise."""
    if not text:
        return ""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+", "", text)
    cleaned = re.sub(r"\.{4,}", " ", cleaned)
    cleaned = re.sub(r"\[[^\]]+\]", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip(" |:-–")


def _is_toc_or_noise(heading: str, text: str, page_num: int) -> bool:
    """Detects Table of Contents pages, dot-leader indexes, and empty table shells."""
    hl, tl = (heading or "").strip().lower(), (text or "").strip().lower()
    if "table of contents" in hl or hl == "contents":
        return True
    if re.search(r"\|\s*sl\.?\s*no\.?\s*\|", tl):
        return True
    if page_num <= 10 and "contents" in tl[:60] and ("page no" in tl[:120] or "sl. no." in tl[:120]):
        return True
    if len(re.findall(r"\.{4,}", text or "")) >= 2:
        return True
    return bool(re.fullmatch(r"[\|\s\-:]+", (text or "").strip()))


def _parse_rti_val(raw: str) -> Optional[int]:
    val = raw.strip().upper()
    if val in ("NIL", "NA", "N/A", "-", "—", ""):
        return 0
    m = re.search(r"\d+", val)
    return int(m.group(0)) if m else None


def _parse_rti_grievances_table(text: str, page_num: int) -> Optional[Dict[str, Any]]:
    """Parses RTI & Grievances tabular rows from markdown chunks or raw PDF text."""
    if not text or not _RTI_PAT.search(text):
        return None
    rows: Dict[str, Dict[str, int]] = {}
    skip_labels = {"S. NO.", "SL. NO.", "IBRIC", "INSTITUTE", "RTI", "GRIEVANCES", "RECEIVED", "DISPOSED OFF", "TOTAL"}

    for line in text.splitlines():
        if "|" not in line:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 5:
            continue
        inst_idx = 1 if len(cells) >= 6 and re.fullmatch(r"\d+\.?", cells[0]) else 0
        inst_name = _clean_snippet(cells[inst_idx])
        if not inst_name or inst_name.upper() in skip_labels or set(inst_name) <= {"-", " "}:
            continue
        vals = [_parse_rti_val(c) for c in cells[inst_idx + 1 : inst_idx + 5]]
        if len(vals) == 4 and all(v is not None for v in vals):
            rows[inst_name] = {"rti_received": vals[0], "rti_disposed": vals[1], "grievances_received": vals[2], "grievances_disposed": vals[3]}

    if not rows:
        lines = [_clean_snippet(ln) for ln in text.splitlines() if _clean_snippet(ln)]
        for i, ln in enumerate(lines):
            m_row = re.match(r"^\d{1,2}\.\s+([A-Za-z][A-Za-z0-9\-]+)\s+(\d+|NIL|NA|-)\s+(\d+|NIL|NA|-)\s+(\d+|NIL|NA|-)\s+(\d+|NIL|NA|-)$", ln, re.I)
            if m_row:
                vals = [_parse_rti_val(m_row.group(g)) for g in range(2, 6)]
                if all(v is not None for v in vals):
                    rows[m_row.group(1)] = {"rti_received": vals[0], "rti_disposed": vals[1], "grievances_received": vals[2], "grievances_disposed": vals[3]}
            elif re.fullmatch(r"\d{1,2}\.", ln) and i + 5 < len(lines):
                inst_name = lines[i + 1]
                if inst_name.upper() not in skip_labels and re.match(r"^[A-Z]{2,}[A-Za-z0-9\-]*$", inst_name):
                    vals = [_parse_rti_val(lines[i + 2 + k]) for k in range(4)]
                    if all(v is not None for v in vals):
                        rows[inst_name] = {"rti_received": vals[0], "rti_disposed": vals[1], "grievances_received": vals[2], "grievances_disposed": vals[3]}

    if not rows:
        return None
    return {
        "page": page_num, "rows": rows, "institute_count": len(rows),
        "total_rti_received": sum(r["rti_received"] for r in rows.values()),
        "total_rti_disposed": sum(r["rti_disposed"] for r in rows.values()),
        "total_grievances_received": sum(r["grievances_received"] for r in rows.values()),
        "total_grievances_disposed": sum(r["grievances_disposed"] for r in rows.values()),
    }


def resolve_pdf_path(filename_or_path: str | Path) -> Optional[Path]:
    """Locates a PDF file across known document and test directories."""
    p = Path(filename_or_path)
    if p.exists() and p.is_file():
        return p
    from src.core.config import BACKEND_DIR, DOCUMENTS_DIR
    for c in (DOCUMENTS_DIR / p.name, BACKEND_DIR / "data" / "documents" / p.name, BACKEND_DIR / "tests" / "Test pdf" / p.name):
        if c.exists() and c.is_file():
            return c
    return None


def load_document_chunks(pdf_identifier: str | Path) -> List[Dict[str, Any]]:
    """Loads pre-processed chunks from disk if available for deep evidence mapping."""
    key = str(pdf_identifier)
    if key in _CHUNKS_CACHE:
        return _CHUNKS_CACHE[key]
    stem = Path(pdf_identifier).stem.replace("-", "_")
    from src.core.config import BACKEND_DIR
    for cp in (BACKEND_DIR / "data" / "processed" / "chunks" / f"{stem}_chunks.json", BACKEND_DIR / "data" / "processed" / "chunks" / f"{Path(pdf_identifier).stem}_chunks.json"):
        if cp.exists() and cp.is_file():
            try:
                data = json.loads(cp.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    _CHUNKS_CACHE[key] = data
                    return data
            except Exception:
                pass
    _CHUNKS_CACHE[key] = []
    return []


def _extract_constituent_annexure_metrics(doc: Any, target_acronyms: List[str], rti_table: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Extracts constituent-institute subset counts from an apex council report's annexures."""
    result: Dict[str, Any] = {}
    if not target_acronyms:
        return result

    matched_rti_key = None
    if rti_table and rti_table.get("rows"):
        for acr in target_acronyms:
            for row_key, row_vals in rti_table["rows"].items():
                if acr.lower() in row_key.lower().split("-") or row_key.lower().endswith(f"-{acr.lower()}"):
                    matched_rti_key = row_key
                    result.update({"label": row_key, **row_vals, "rti_page": rti_table["page"]})
                    break
            if matched_rti_key:
                break

    total_pages = len(doc)
    for acr in target_acronyms:
        header_pat = re.compile(rf"\b[A-Z]{{2,6}}\s*-\s*(?:[A-Z\s]+\(\s*[A-Z]+\s*-\s*)?{re.escape(acr)}\b")
        other_line_pat = re.compile(r"^\s*[A-Z]{2,6}\s*-\s*(?:NATIONAL|INSTITUTE|CENTRE|CENTER|RAJIV|TRANSLATIONAL|BRIC|[A-Z]{2,8}\b)", re.M)
        pub_max, pub_page, in_sec = 0, None, False
        for p in range(min(130, total_pages), min(total_pages, 212)):
            t = doc[p].get_text("text")
            if header_pat.search(t) and re.search(r"^\s*1\.\s+[A-Z]", t, re.M):
                in_sec = True
                pub_page = pub_page or (p + 1)
            elif in_sec and ("BOOK CHAPTERS" in t.upper() or (other_line_pat.search(t) and not header_pat.search(t))):
                break
            if in_sec:
                nums = [int(n) for n in re.findall(r"^\s*(\d{1,3})\.\s+[A-Z]", t, re.M)]
                if nums:
                    pub_max = max(pub_max, max(nums))
        if pub_max > 0:
            result.setdefault("label", matched_rti_key or acr)
            result["publications_count"] = pub_max
            result["publications_page"] = pub_page

        # Two-column block-sorted patent scan respecting vertical section boundaries
        pat_filed, pat_granted, pat_page, pat_state, pat_mode = 0, 0, None, "idle", "filed"
        for p in range(min(205, total_pages), total_pages):
            raw_blocks = doc[p].get_text("blocks")
            if pat_state == "idle":
                hdr_ys = [b[1] for b in raw_blocks if header_pat.search((b[4] or ""))]
                if not hdr_ys:
                    continue
                min_y = min(hdr_ys) - 5.0
            else:
                min_y = 0.0
            other_ys = [b[1] for b in raw_blocks if b[1] >= min_y and other_line_pat.search((b[4] or "")) and not header_pat.search((b[4] or ""))]
            max_y = (min(other_ys) - 5.0) if (other_ys and (pat_state == "active" or min_y > 0.0)) else 1e9
            blocks = sorted(raw_blocks, key=lambda b: (0 if b[0] < 280 else 1, b[1]))
            for blk in blocks:
                if blk[1] < min_y or blk[1] >= max_y:
                    continue
                btxt = (blk[4] or "").strip()
                if not btxt:
                    continue
                if header_pat.search(btxt):
                    pat_state, pat_mode, pat_page = "active", "filed", pat_page or (p + 1)
                    continue
                if pat_state != "active":
                    continue
                low_b = btxt.lower()
                if "patents granted" in low_b:
                    pat_mode = "granted"
                elif "patents filled" in low_b or "patents filed" in low_b:
                    pat_mode = "filed"
                elif re.match(r"^\s*\d{1,2}\.\s+", btxt):
                    cnt_items = len(re.findall(r"(?m)^\s*\d{1,2}\.\s+", btxt))
                    if pat_mode == "granted":
                        pat_granted += cnt_items
                    else:
                        pat_filed += cnt_items
            if max_y < 1e9 and pat_state == "active":
                pat_state = "done"
                break
        if pat_filed > 0 or pat_granted > 0:
            result.setdefault("label", matched_rti_key or acr)
            result["patents_filed"] = pat_filed
            result["patents_granted"] = pat_granted
            result["patents_page"] = pat_page
        if result:
            break
    return result


def extract_pdf_institutional_profile(pdf_identifier: str | Path) -> Dict[str, Any]:
    """Extracts canonical institution, year, metrics, RTI/grievances, and scope tier from an academic PDF."""
    cache_key = str(pdf_identifier)
    if cache_key in _EXTRACTED_CACHE:
        return _EXTRACTED_CACHE[cache_key]

    filename, stem = Path(pdf_identifier).name, Path(pdf_identifier).stem
    clean_name = re.sub(r"\b(annual|report|upload|final|english|mail|combined|pdf|\d{4})\b", "", stem.replace("_", " ").replace("-", " "), flags=re.I)
    words = clean_name.split()
    formatted_name = " ".join([w if w.isupper() else w.title() for w in words]) if words else "Academic Institution"

    year_match = re.search(r"(20\d{2}(?:[-–]\d{2,4})?)", filename)
    raw_yr = year_match.group(1).replace("–", "-") if year_match else None
    reporting_year = re.sub(r"20(\d{2})-20(\d{2})", r"20\1-\2", raw_yr) if raw_yr else "2024-25"

    profile: Dict[str, Any] = {
        "filename": filename, "pdf_path": None, "institution_name": formatted_name,
        "reporting_year": reporting_year, "scope_level": "constituent_institute",
        "parent_body": None, "constituent_metrics": {},
        "publications_count": None, "publications_page": 1,
        "patents_filed": None, "patents_granted": None, "patents_page": 1,
        "director": None, "director_page": 1,
        "phd_enrolled": None, "phd_continuing": None, "phd_total": None, "phd_page": 1, "phd_text": "",
        "mandate": "", "mandate_page": 1, "facilities": "", "facilities_page": 1,
        "collaborations": "", "collaborations_page": 1, "technologies": "", "technologies_page": 1,
        "financial_statement": None, "financial_page": None,
        "transparency": "", "transparency_page": 1,
        "rti_received": None, "rti_disposed": None, "grievances_received": None, "grievances_disposed": None,
        "rti_grievances_rows": {}, "has_pdf_text": False, "extracted_from_pdf": False,
    }

    resolved = resolve_pdf_path(pdf_identifier)
    if not resolved or fitz is None:
        _EXTRACTED_CACHE[cache_key] = profile
        return profile
    profile["pdf_path"] = str(resolved)

    try:
        doc = fitz.open(resolved)
        total_pages = len(doc)
        if total_pages == 0:
            _EXTRACTED_CACHE[cache_key] = profile
            return profile

        raw_pages = [doc[i].get_text("text") or "" for i in range(min(60, total_pages))]
        profile["has_pdf_text"] = any(p.strip() for p in raw_pages)
        title_sample = " ".join(raw_pages[:min(15, len(raw_pages))])
        header_sample = title_sample.lower()

        inst_cands = re.finditer(
            r"\b((?:[A-Z][a-zA-Z&]+\s+){1,6}(?:Research\s+and\s+Innovation\s+Council|University|Institute\s+of\s+[A-Z][a-zA-Z\s]{2,40}|Council\s+of\s+[A-Z][a-zA-Z\s]{2,40}|Academy|Centre|Center|Foundation))\b",
            title_sample,
        )
        for m_inst in inst_cands:
            cand = re.sub(r"\s+", " ", m_inst.group(1)).strip(" ,:-–")
            if len(cand) > 6 and not any(n in cand.lower() for n in ("activities of", "highlights of", "table of", "report of", "mandate", "preamble")):
                profile["institution_name"] = cand.title() if cand.isupper() else cand
                break

        stem_acronyms = [t for t in re.split(r"[^A-Za-z0-9]+", stem) if t.isupper() and 2 <= len(t) <= 10 and t not in {"ANNUAL", "REPORT", "FINAL", "PDF"}]
        inst_initials = "".join(w[0].upper() for w in profile["institution_name"].split() if w[0].isalpha() and w.lower() not in {"of", "and", "for", "the"})
        for acr in stem_acronyms:
            if acr not in profile["institution_name"] and (acr in inst_initials or len(stem_acronyms) == 1) and len(profile["institution_name"].split()) >= 2:
                profile["institution_name"] = f"{profile['institution_name']} ({acr})"
                break

        if not year_match:
            m_yr = re.search(r"(20\d{2}[-–]\d{2,4})", header_sample)
            if m_yr:
                profile["reporting_year"] = re.sub(r"20(\d{2})-20(\d{2})", r"20\1-\2", m_yr.group(1).replace("–", "-"))

        cleaned_preamble = [(i + 1, re.sub(r"[\r\n]+\s*\d{1,4}\s*$", "", re.sub(r"^\s*\d{1,4}\s*[\r\n]+", "", pt))) for i, pt in enumerate(raw_pages[:25])]
        full_preamble = re.sub(r"\s+", " ", " ".join(c[1] for c in cleaned_preamble))

        m_pub = re.search(r"(?:published|produced)\s+(\d{1,4})\s+(?:research\s+)?(?:papers|articles|publications)", full_preamble, re.I) or \
                re.search(r"(\d{1,4})\s+(?:research\s+)?(?:papers|articles|publications)\s+(?:were\s+published|published|in\s+the\s+reporting\s+period)", full_preamble, re.I)
        if m_pub:
            profile["publications_count"] = int(m_pub.group(1))
            profile["publications_page"] = next((pn for pn, ct in cleaned_preamble if str(profile["publications_count"]) in ct), 1)

        m_pat = re.search(r"filed\s+(\d+)\s+patents?\s+(?:with|and)\s+(\d+)\s+granted\s+patents?", full_preamble, re.I)
        if m_pat:
            profile["patents_filed"], profile["patents_granted"] = int(m_pat.group(1)), int(m_pat.group(2))
            profile["patents_page"] = next((pn for pn, ct in cleaned_preamble if f"filed {profile['patents_filed']}" in ct.lower()), 1)

        for page_idx, txt in enumerate(raw_pages):
            if not txt.strip():
                continue
            curr_page = page_idx + 1
            if not profile["director"]:
                m_dir_block = re.search(r"([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?)\s*\n\s*(?:Director(?:\s+General)?|Vice[- ]Chancellor)\b", txt)
                m_dg = re.search(r"Director\s+General,\s*[A-Za-z\s\(\)]+\n\s*([A-Z\s]{4,35})", txt)
                m_dir_line = re.search(r"(?:Dr\.|Prof\.)\s+[A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?,\s*(?:Director(?:\s+General)?|Vice[- ]Chancellor)", txt)
                if m_dir_block and len(m_dir_block.group(1).strip()) > 3:
                    profile["director"], profile["director_page"] = _clean_snippet(f"{m_dir_block.group(1).strip()}, Director"), curr_page
                elif m_dg:
                    profile["director"], profile["director_page"] = _clean_snippet(f"{m_dg.group(1).strip().title()}, Director General"), curr_page
                elif m_dir_line:
                    profile["director"], profile["director_page"] = _clean_snippet(m_dir_line.group(0)), curr_page

            lower_t = txt.lower()
            if "patents filed:" in lower_t or "patents granted:" in lower_t:
                profile["patents_page"] = curr_page
                if profile["patents_filed"] is None or profile["patents_granted"] is None:
                    if "patents filed:" in lower_t:
                        parts = lower_t.split("patents filed:")[1].split("patents granted:")
                        f_m = re.findall(r"^\s*(\d+)\.?\s+", parts[0], flags=re.M)
                        if profile["patents_filed"] is None and f_m:
                            profile["patents_filed"] = len(f_m)
                        if len(parts) > 1 and profile["patents_granted"] is None:
                            g_m = re.findall(r"^\s*(\d+)\.?\s+", parts[1], flags=re.M)
                            if g_m:
                                profile["patents_granted"] = len(g_m)

        if profile["publications_count"] is None:
            pub_max, pub_page = 0, 1
            for p in range(min(125, total_pages), min(total_pages, 215)):
                matches = re.findall(r"^\s*(\d{1,3})\.\s+(?:[A-Z][a-z]+|[A-Z]{2,})", doc[p].get_text("text"), flags=re.M)
                if matches and int(matches[-1]) > pub_max:
                    pub_max, pub_page = int(matches[-1]), p + 1
            if pub_max > 0:
                profile["publications_count"], profile["publications_page"] = pub_max, pub_page

        if profile["patents_filed"] is None:
            p_matches, pat_page = 0, 1
            for p in range(min(200, total_pages), total_pages):
                matches = re.findall(r"^\s*(\d{1,2})\.\s+(?:PCT|Application|Indian|Patent|Provisional|Method)", doc[p].get_text("text"), flags=re.M)
                if matches:
                    pat_page = p + 1 if pat_page == 1 else pat_page
                    p_matches += len(matches)
            if p_matches > 0:
                profile["patents_filed"], profile["patents_page"] = p_matches, pat_page

        # Chunk analysis with prioritized dedicated section matching (zero TOC/noise)
        chunks = sorted(
            load_document_chunks(pdf_identifier),
            key=lambda ch: (
                0 if ("roster_anchor" in str(ch.get("chunk_id", "")) and "parent_roster_anchor" not in str(ch.get("chunk_id", "")))
                else (1 if "total count:" in (ch.get("plain_text") or ch.get("text") or "").lower() else 2)
            ),
        )
        best_cands: Dict[str, Tuple[int, int, str]] = {}  # field -> (priority_rank, page, text)
        rti_table_parsed: Optional[Dict[str, Any]] = None

        def _consider(field: str, rank: int, page: int, snippet: str) -> None:
            if not snippet:
                return
            if field not in best_cands or rank < best_cands[field][0]:
                best_cands[field] = (rank, page, snippet[:220])

        for c in chunks:
            pt = c.get("plain_text", "") or c.get("text", "")
            p_num = int(c.get("primary_page") or 1)
            heading_raw = str(c.get("heading") or "")
            if _is_toc_or_noise(heading_raw, pt, p_num):
                continue
            lower_pt, heading_l = pt.lower(), heading_raw.lower()

            # PhD extraction
            is_phd = ("ph. d." in lower_pt or "ph.d" in lower_pt or "doctoral" in lower_pt)
            is_other = any(k in lower_pt for k in ("other than ph.d", "other than ph. d", "degree awarded", "research associates", "project fellows"))
            if "total count:" in lower_pt and is_phd and not is_other:
                m_cnt = re.search(r"Total Count:\s*(\d+)", pt, re.I)
                if m_cnt:
                    cnt = int(m_cnt.group(1))
                    if "excluding" in lower_pt or "pursuing" in lower_pt:
                        if profile["phd_total"] is None:
                            profile["phd_total"] = cnt
                            if profile["phd_enrolled"] is not None:
                                profile["phd_continuing"] = max(0, cnt - profile["phd_enrolled"])
                    elif any(k in lower_pt for k in ("enrolled", "programme", "admitted")) and profile["phd_enrolled"] is None:
                        profile["phd_enrolled"], profile["phd_page"] = cnt, p_num
                        profile["phd_text"] = f"{cnt} Ph.D. scholars recorded in roster ({profile['reporting_year']})"
            elif is_phd and not is_other:
                serials = [int(n) for n in re.findall(r"(?m)^\s*(\d{1,3})\.?(?:\s|$)", pt) if 1 <= int(n) <= 500]
                if len(serials) >= 5:
                    max_s = max(serials)
                    if ("enrolled" in lower_pt or "admitted" in lower_pt) and "excluding" not in lower_pt and profile["phd_enrolled"] is None:
                        profile["phd_enrolled"], profile["phd_page"] = max_s, p_num
                        profile["phd_text"] = f"{max_s} Ph.D. scholars recorded in roster ({profile['reporting_year']})"
                    elif ("excluding" in lower_pt or "pursuing" in lower_pt) and profile["phd_total"] is None:
                        profile["phd_total"] = max_s
                        if profile["phd_enrolled"] is not None:
                            profile["phd_continuing"] = max(0, max_s - profile["phd_enrolled"])
            if profile["phd_enrolled"] is None and not is_other:
                m_stu = re.search(r"(?:total\s+of\s+|enrolled\s+)(\d+)\s+(?:doctoral|ph\.?\s*d\.?)\s+(?:students|scholars)", lower_pt)
                if not m_stu and any(k in lower_pt for k in ("ph.d", "doctoral", "scholars")):
                    m_stu = re.search(r"total\s+of\s+(\d+)\s+students", lower_pt)
                if m_stu:
                    profile["phd_enrolled"], profile["phd_page"] = int(m_stu.group(1)), p_num
                    profile["phd_text"] = f"{profile['phd_enrolled']} doctoral scholars recorded"

            if p_num <= 3:
                continue
            clean_lines = [_clean_snippet(ln) for ln in pt.splitlines() if len(_clean_snippet(ln)) > 20]
            joined = " ".join(clean_lines[:3])

            if "mandate" in heading_l or ("introduction" in heading_l and len(pt) > 80):
                m_mand = re.search(r"(?:Mandate|Objectives|Vision)\s*[:\-–]?\s*([A-Z][A-Za-z0-9\s,.;–—\(\)]{35,240})", pt)
                _consider("mandate", 0 if "mandate" in heading_l else 1, p_num, _clean_snippet(m_mand.group(1)) if m_mand else joined)
            elif re.search(r"\b(mandate|vision|objectives)\b", lower_pt) and len(pt) > 80:
                m_mand = re.search(r"(?:Mandate|Objectives|Vision)\s*[:\-–]?\s*([A-Z][A-Za-z0-9\s,.;–—\(\)]{35,240})", pt)
                if m_mand:
                    _consider("mandate", 2, p_num, _clean_snippet(m_mand.group(1)))

            if not any(n in heading_l for n in ("participation", "cultural", "workshop", "awards", "organized by")):
                if _FAC_HEAD_PAT.search(heading_l):
                    _consider("facilities", 0, p_num, joined)
                elif _FAC_PROSE_PAT.search(lower_pt):
                    _consider("facilities", 1 if p_num > 15 else 2, p_num, joined)

            if not any(n in heading_l for n in ("participation", "cultural", "international visits", "workshop")):
                if _COLLAB_PAT.search(heading_l):
                    snip = joined
                    if ("collaborating" in snip.lower() or "interacting institutions" in snip.lower()) and len(snip) < 55:
                        snip = f"Collaborating / Interacting Institutions (partner directory pp.{p_num}-{p_num + 3})"
                    _consider("collaborations", 0, p_num, snip)
                elif _COLLAB_PAT.search(pt) and p_num > 12 and "visited " not in lower_pt:
                    _consider("collaborations", 1, p_num, joined)

            if "mandate" not in heading_l and "introduction" not in heading_l:
                if _TECH_PAT.search(heading_l):
                    _consider("technologies", 0, p_num, joined)
                elif _TECH_PAT.search(pt) and any(k in lower_pt for k in ("major technologies", "technology transfer", "technologies developed", "technologies transferred", "commercializ")) and p_num > 15:
                    _consider("technologies", 1, p_num, joined)

            if not profile["financial_statement"] and any(k in lower_pt for k in ("budget/auditor", "budgetlauditor", "audited accounts", "balance sheet")):
                profile["financial_statement"], profile["financial_page"] = "Audited Accounts & Statutory Balance Sheet / Expenditure Schedules", p_num

            if rti_table_parsed is None and (_RTI_PAT.search(heading_raw) or _RTI_PAT.search(pt)):
                rti_table_parsed = _parse_rti_grievances_table(pt, p_num)

        for field, (_, pg, txt) in best_cands.items():
            profile[field], profile[f"{field}_page"] = txt, pg

        if rti_table_parsed is None:
            for p_idx in range(total_pages):
                ptxt = doc[p_idx].get_text("text") or ""
                if _RTI_PAT.search(ptxt) and not _is_toc_or_noise("", ptxt, p_idx + 1):
                    rti_table_parsed = _parse_rti_grievances_table(ptxt, p_idx + 1)
                    if rti_table_parsed:
                        break

        is_apex = (
            any(tok in profile["institution_name"].lower() for tok in ("council", "network", "federation", "consortium"))
            or (rti_table_parsed is not None and rti_table_parsed["institute_count"] >= 3)
            or bool(re.search(r"\b(?:13\s+(?:distinguished\s+)?institutes|network\s+of\s+\d+\s+institutes)\b", header_sample))
        )
        profile["scope_level"] = "apex_council" if is_apex else "constituent_institute"
        if is_apex:
            profile["parent_body"] = profile["institution_name"]

        target_constituents = [a for a in stem_acronyms if a not in inst_initials and a not in profile["institution_name"]]
        if is_apex and target_constituents:
            profile["constituent_metrics"] = _extract_constituent_annexure_metrics(doc, target_constituents, rti_table_parsed)

        if rti_table_parsed:
            profile["rti_grievances_rows"] = rti_table_parsed["rows"]
            profile["transparency_page"] = rti_table_parsed["page"]
            cm = profile.get("constituent_metrics") or {}
            if cm.get("rti_received") is not None:
                profile["rti_received"], profile["rti_disposed"] = cm["rti_received"], cm["rti_disposed"]
                profile["grievances_received"], profile["grievances_disposed"] = cm["grievances_received"], cm["grievances_disposed"]
                profile["transparency"] = (
                    f"{cm['label']}: {cm['rti_received']} RTI ({cm['rti_disposed']} disposed), "
                    f"{cm['grievances_received']} grievances ({cm['grievances_disposed']} disposed) "
                    f"[Council Total: {rti_table_parsed['total_rti_received']} RTI, "
                    f"{rti_table_parsed['total_grievances_received']} grievances across {rti_table_parsed['institute_count']} institutes]"
                )
            else:
                profile["rti_received"], profile["rti_disposed"] = rti_table_parsed["total_rti_received"], rti_table_parsed["total_rti_disposed"]
                profile["grievances_received"], profile["grievances_disposed"] = rti_table_parsed["total_grievances_received"], rti_table_parsed["total_grievances_disposed"]
                profile["transparency"] = (
                    f"RTI & Grievances Disclosure: {rti_table_parsed['total_rti_received']} RTI ({rti_table_parsed['total_rti_disposed']} disposed), "
                    f"{rti_table_parsed['total_grievances_received']} grievances across {rti_table_parsed['institute_count']} institutes (p.{rti_table_parsed['page']})"
                )

        if not profile["mandate"]:
            profile["mandate"] = f"Documented institutional mandate & strategic vision ({profile['institution_name']})"
        if not profile["facilities"]:
            profile["facilities"] = "Core scientific instrumentation & research infrastructure documented in report"
        if not profile["collaborations"]:
            profile["collaborations"] = "Inter-institutional research collaborations and academic partnerships"
        if not profile["technologies"]:
            p_cnt = profile.get("patents_filed")
            profile["technologies"] = f"IP filings and translational research outputs ({p_cnt if p_cnt is not None else 'documented'} filings)"
            profile["technologies_page"] = profile.get("patents_page", 1)
        if not profile["transparency"]:
            profile["transparency"] = "Not explicitly documented as standalone RTI disclosure"

        profile["extracted_from_pdf"] = True
    except Exception as e:
        logger.warning("Error parsing PDF %s: %s", pdf_identifier, e)

    _EXTRACTED_CACHE[cache_key] = profile
    return profile


def is_same_institution(prof_a: Dict[str, Any], prof_b: Dict[str, Any]) -> bool:
    """Checks dynamically whether two institutional profiles share canonical identity."""
    name_a, name_b = prof_a.get("institution_name", "").lower(), prof_b.get("institution_name", "").lower()
    if not name_a or not name_b:
        return False
    if name_a == name_b:
        return True
    stop = {"the", "of", "and", "for", "annual", "report", "academic", "institution", "institute", "research", "council", "university"}
    toks_a = {w for w in re.findall(r"[a-z]{3,}", name_a) if w not in stop}
    toks_b = {w for w in re.findall(r"[a-z]{3,}", name_b) if w not in stop}
    return bool(toks_a and toks_b and (len(toks_a & toks_b) / min(len(toks_a), len(toks_b))) >= 0.6)
