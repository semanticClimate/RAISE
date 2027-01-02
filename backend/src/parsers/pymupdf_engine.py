"""
RAISE PyMuPDF High-Speed Document Parser Engine
================================================
Purpose:
  Provides fast, layout-aware geometric PDF parsing utilizing PyMuPDF,
  supplemented with targeted OCR for scanned graphics/pages and markdown table extraction.

Architecture:
  - PyMuPDFParserEngine:
      1. Geometric text block sorting (top-to-bottom, left-to-right).
      2. Targeted page-level EasyOCR fallback when block character density is minimal.
      3. Printed document page number extraction from footer margin zones.
      4. Embedded vector table parsing via `page.find_tables()` converted into clean Markdown.
      5. Multi-section detection and sub-page splitting for complex multi-topic pages.
      6. 100% Page-continuity enforcement ensuring zero missed pages.

Author: RAISE Core Architecture Team
Maintainability: Keep under 300 lines with clean error resilience and resource management.
"""

from __future__ import annotations
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import pymupdf
    HAS_PYMUPDF = True
except Exception:
    HAS_PYMUPDF = False

from src.parsers.text_quality import normalize_text, coalesce_markdown_sections
from src.parsers.stitcher import stitch_and_chunk_sections, chunk_sections


def _recover_ocr_numeric_cells(ocr_reader: Any, img: Any, rows: List[List[Any]]) -> None:
    """
    Recover isolated single/short-digit numerals missed by EasyOCR CRAFT detector inside
    aligned numeric table columns by running recognizer-only inference on tight glyph crops.
    """
    try:
        import cv2
        import numpy as np
    except Exception:
        return

    if not rows or not hasattr(ocr_reader, "recognize"):
        return

    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY) if len(img.shape) == 3 else img
    img_h, img_w = gray.shape[:2]

    # Collect x-centers of short numeric tokens across multi-cell rows
    num_xs: List[Tuple[float, float, float]] = []
    for row in rows:
        if len(row) < 2:
            continue
        for _, x_min, x_max, _, txt in row[1:]:
            t_clean = str(txt).strip()
            if re.fullmatch(r"\d{1,5}(?:[.,]\d+)?%?", t_clean):
                num_xs.append(((x_min + x_max) / 2.0, x_min, x_max))

    if len(num_xs) < 4:
        return

    num_xs.sort(key=lambda t: t[0])
    clusters: List[List[Tuple[float, float, float]]] = [[num_xs[0]]]
    for item in num_xs[1:]:
        band_mid = sum(c[0] for c in clusters[-1]) / len(clusters[-1])
        if abs(item[0] - band_mid) <= 45.0:
            clusters[-1].append(item)
        else:
            clusters.append([item])

    col_bands = [
        (min(c[1] for c in cl) - 14.0, max(c[2] for c in cl) + 14.0)
        for cl in clusters
        if len(cl) >= 2
    ]
    if not col_bands:
        return

    for row in rows:
        if len(row) < 2:
            continue
        has_num = any(re.fullmatch(r"\d{1,5}(?:[.,]\d+)?%?", str(b[4]).strip()) for b in row)
        if not has_num:
            continue
        y_vals = [b[0] for b in row]
        h_vals = [b[3] for b in row]
        row_ymid = sum(y_vals) / len(y_vals)
        row_h = max(h_vals)
        if row_h > 45.0:
            continue
        y0 = max(0, int(row_ymid - row_h * 0.75))
        y1 = min(img_h, int(row_ymid + row_h * 0.75))

        for col_x0, col_x1 in col_bands:
            already_covered = any(not (b[2] < col_x0 or b[1] > col_x1) for b in row)
            if already_covered:
                continue
            x0 = max(0, int(col_x0))
            x1 = min(img_w, int(col_x1))
            if x1 <= x0 + 6 or y1 <= y0 + 6:
                continue
            cell = gray[y0:y1, x0:x1]
            dark_ys, dark_xs = np.where(cell < 180)
            if len(dark_xs) < 25 or len(dark_xs) > (cell.size * 0.65):
                continue
            gx0 = max(0, int(dark_xs.min()) - 6)
            gx1 = min(cell.shape[1], int(dark_xs.max()) + 7)
            gy0 = max(0, int(dark_ys.min()) - 6)
            gy1 = min(cell.shape[0], int(dark_ys.max()) + 7)
            tight = cell[gy0:gy1, gx0:gx1]
            if tight.shape[0] < 6 or tight.shape[1] < 3:
                continue
            padded = cv2.copyMakeBorder(tight, 10, 10, 14, 14, cv2.BORDER_CONSTANT, value=255)
            try:
                rec = ocr_reader.recognize(padded, detail=1, allowlist="0123456789.")
                if rec and isinstance(rec, list) and len(rec[0]) >= 3:
                    cand_txt = str(rec[0][1]).strip()
                    cand_conf = float(rec[0][2])
                    if re.fullmatch(r"\d{1,5}(?:\.\d+)?", cand_txt) and cand_conf >= 0.70:
                        row.append((row_ymid, float(x0 + gx0), float(x0 + gx1), row_h, cand_txt))
            except Exception:
                continue


def _format_ocr_markdown_tables(formatted_rows: List[str]) -> List[str]:
    """
    Convert contiguous pipe-delimited OCR table rows into aligned Markdown tables with
    explicit header separators so downstream chunkers and LLMs bind every row label
    strictly to its column values.
    """
    if len(formatted_rows) < 2:
        return formatted_rows

    out: List[str] = []
    i = 0
    n = len(formatted_rows)
    while i < n:
        row = formatted_rows[i]
        parts = [c.strip() for c in row.split(" | ")]
        # Look ahead for header row followed by aligned numeric/pipe rows
        if (
            len(parts) >= 2
            and not any(re.fullmatch(r"\d+(?:[.,]\d+)?%?", p) for p in parts)
            and i + 1 < n
        ):
            nxt_parts = [c.strip() for c in formatted_rows[i + 1].split(" | ")]
            is_table_body = (
                len(nxt_parts) in (len(parts), len(parts) + 1)
                and any(re.search(r"\d", p) for p in nxt_parts[1:])
            )
            if is_table_body:
                # Guard against multi-chart y-axis tick grids (e.g. bar charts side-by-side)
                # being converted into synthetic Markdown tables.
                hdr_low = " ".join(parts).lower()
                is_chart_hdr = any(
                    kw in hdr_low
                    for kw in ("publications", "patents", "extramural", "chart", "figure", "fig.")
                )
                y_tick_nums: List[int] = []
                j_scan = i + 1
                while j_scan < n:
                    s_parts = [c.strip() for c in formatted_rows[j_scan].split(" | ")]
                    if len(s_parts) < 2:
                        break
                    for sp in s_parts:
                        if re.fullmatch(r"\d{2,4}", sp):
                            val = int(sp)
                            if val % 50 == 0 and 50 <= val <= 5000:
                                y_tick_nums.append(val)
                    j_scan += 1

                sorted_ticks = sorted(set(y_tick_nums), reverse=True)
                descending_ticks = sum(
                    1
                    for a, b in zip(sorted_ticks, sorted_ticks[1:])
                    if (a - b) in (50, 100, 200, 250, 500)
                )
                if is_chart_hdr and descending_ticks >= 4:
                    out.append("[Visual Chart OCR Excerpt — verify exact bar/chart values from the page image]:")
                    out.append(row)
                    for k_idx in range(i + 1, j_scan):
                        out.append(formatted_rows[k_idx])
                    i = j_scan
                    continue

                target_cols = len(nxt_parts)
                hdr = (["Category"] + parts) if target_cols == len(parts) + 1 else list(parts)
                out.append("| " + " | ".join(hdr) + " |")
                out.append("| " + " | ".join(["---"] * target_cols) + " |")
                j = i + 1
                while j < n:
                    d_parts = [c.strip() for c in formatted_rows[j].split(" | ")]
                    if len(d_parts) == target_cols and any(re.search(r"\d", p) for p in d_parts[1:]):
                        out.append("| " + " | ".join(d_parts) + " |")
                        j += 1
                    else:
                        break
                i = j
                continue
        out.append(row)
        i += 1
    return out


class PyMuPDFParserEngine:
    """
    High-speed, geometric-aware PDF parsing engine.
    Extracts text blocks, recognizes headers, converts tables, and preserves page continuity.
    """

    def __init__(self):
        self._easyocr_reader = None

    def _get_ocr_reader(self):
        if self._easyocr_reader is None:
            try:
                import easyocr
                self._easyocr_reader = easyocr.Reader(['en'], gpu=True)
            except Exception:
                self._easyocr_reader = False
        return self._easyocr_reader if self._easyocr_reader is not False else None

    def has_scanned_pages(self, pdf_path: Path, max_check: int = 20) -> bool:
        """Checks if a PDF document contains predominantly scanned pages."""
        if not HAS_PYMUPDF:
            return True
        try:
            with pymupdf.open(str(pdf_path)) as doc:
                total = len(doc)
                step = max(1, total // max_check)
                indices = range(0, total, step)
                scanned_count = 0
                for idx in indices:
                    if len(doc[idx].get_text("text").strip()) < 20:
                        scanned_count += 1
                return scanned_count > (len(indices) // 2)
        except Exception:
            return True

    def parse(
        self,
        pdf_path: Path | str,
        max_pages: Optional[int] = None,
        extract_tables: bool = True,
        do_ocr: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Executes high-speed geometric parsing on the target PDF.
        Returns a list of structured page dictionaries.
        """
        pdf_path = Path(pdf_path)
        t_parse_start = time.time()
        pages_label = f"max_pages={max_pages}" if (max_pages and int(max_pages) > 0) else "full document, no cap"
        print(f" [SmartParser] Routing '{pdf_path.name}' -> Fast PyMuPDF Structure Parser ({pages_label})...")
        
        pages_data: List[Dict[str, Any]] = []
        if not HAS_PYMUPDF:
            return []

        doc = pymupdf.open(str(pdf_path))
        pages_to_process = min(len(doc), int(max_pages)) if (max_pages and int(max_pages) > 0) else len(doc)

        prev_page_raw = ""
        last_meaningful_heading = ""
        active_theme_category = ""

        table_hdr_regex = re.compile(
            r"^\s*(?:sl\.?\s*no\.?|s\.?\s*no\.?|sr\.?\s*no\.?|sl\.?$|item\s*no\.?|no\.?$|"
            r"name\s+of\s+the\b|thesis\s+title\b|date\b|title\b|speaker\b|"
            r"name\s+of\s+the\s+(?:student|speaker|supervisor|co-supervisor|scholar|project|trainee)|"
            r"\|\s*---|\|\s*sl\b|\|\s*patent\b|^\|)",
            re.IGNORECASE
        )

        for pno in range(pages_to_process):
            page = doc[pno]
            
            # Extract embedded tables geometrically
            table_count = 0
            table_blocks = []
            table_bboxes = []
            if extract_tables:
                try:
                    tables = page.find_tables()
                    if tables and len(tables.tables) > 0:
                        table_count = len(tables.tables)
                        for t in tables:
                            df = t.extract()
                            if df and len(df) > 1:
                                header = [str(c or '').replace('\n', ' ').strip() for c in df[0]]
                                t_md = "\n| " + " | ".join(header) + " |\n"
                                t_md += "| " + " | ".join(["---"] * len(header)) + " |\n"
                                for row in df[1:]:
                                    clean_row = [str(c or '').replace('\n', ' ').strip() for c in row]
                                    t_md += "| " + " | ".join(clean_row) + " |\n"
                                table_blocks.append((t.bbox[0], t.bbox[1], t.bbox[2], t.bbox[3], t_md.strip()))
                                table_bboxes.append(t.bbox)
                except Exception:
                    pass

            # Extract text blocks geometrically (x0, y0, x1, y1), filtering out cell fragments inside table bboxes
            blocks = page.get_text("blocks")
            filtered_blocks = []
            for b in blocks:
                if len(b) >= 5 and b[4] and b[4].strip():
                    bx_center = (b[0] + b[2]) / 2
                    by_center = (b[1] + b[3]) / 2
                    in_table = any(tb[0] <= bx_center <= tb[2] and tb[1] <= by_center <= tb[3] for tb in table_bboxes)
                    if not in_table:
                        filtered_blocks.append(b)

            all_items = filtered_blocks + table_blocks
            all_items.sort(key=lambda item: (item[1], item[0]))
            raw_text = "\n\n".join(item[4].strip() for item in all_items) if all_items else page.get_text("text").strip()
            
            # 1. OCR fallback for scanned report pages BEFORE length filtering (only when requested)
            if do_ocr and len(raw_text.strip()) < 80 and len(page.get_images()) > 0:
                ocr_reader = self._get_ocr_reader()
                if ocr_reader is not None:
                    try:
                        import numpy as np
                        pix = page.get_pixmap(dpi=200)
                        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, pix.n)
                        ocr_detections = ocr_reader.readtext(img, detail=1)
                        if ocr_detections:
                            boxes = []
                            for det in ocr_detections:
                                if not isinstance(det, (list, tuple)) or len(det) < 2:
                                    continue
                                bbox, text = det[0], str(det[1]).strip()
                                conf = float(det[2]) if len(det) > 2 else 1.0
                                if not text or conf < 0.08:
                                    continue
                                xs = [float(p[0]) for p in bbox]
                                ys = [float(p[1]) for p in bbox]
                                x_min, x_max = min(xs), max(xs)
                                y_mid = sum(ys) / len(ys)
                                height = max(10.0, max(ys) - min(ys))
                                boxes.append((y_mid, x_min, x_max, height, text))
                            if boxes:
                                boxes.sort(key=lambda b: b[0])
                                rows = []
                                cur_row = [boxes[0]]
                                cur_y = boxes[0][0]
                                cur_h = boxes[0][3]
                                for item in boxes[1:]:
                                    if abs(item[0] - cur_y) <= max(10.0, cur_h * 0.55):
                                        cur_row.append(item)
                                        cur_y = sum(b[0] for b in cur_row) / len(cur_row)
                                        cur_h = max(cur_h, item[3])
                                    else:
                                        rows.append(cur_row)
                                        cur_row = [item]
                                        cur_y, cur_h = item[0], item[3]
                                rows.append(cur_row)
                                _recover_ocr_numeric_cells(ocr_reader, img, rows)
                                formatted_rows = []
                                for row in rows:
                                    row.sort(key=lambda b: b[1])
                                    parts = [row[0][4]]
                                    prev_x_max = row[0][2]
                                    prev_h = row[0][3]
                                    for _, x_min, x_max, h, txt in row[1:]:
                                        gap = x_min - prev_x_max
                                        sep = " | " if gap > max(18.0, prev_h * 1.35) else " "
                                        parts.append(sep + txt)
                                        prev_x_max = max(prev_x_max, x_max)
                                        prev_h = max(prev_h, h)
                                    formatted_rows.append("".join(parts))
                                formatted_rows = _format_ocr_markdown_tables(formatted_rows)
                                raw_text = "\n".join(formatted_rows)
                    except Exception:
                        pass

            # Normalize text
            raw_text = normalize_text(raw_text)
            if not raw_text or len(raw_text) < 15:
                raw_text = f"[Page {pno+1} Graphic / Form]"

            # Extract printed document page number from footer zone (bottom 65pt)
            doc_page_number = None
            H = page.rect.height
            for b in reversed(blocks):
                if len(b) >= 5 and (b[1] > H - 65 or b[3] > H - 45):
                    txt_b = b[4].strip()
                    m_p = re.match(r"^(?:page\s*)?([ivxlcdm]+|\d{1,4})$", txt_b, re.IGNORECASE)
                    if m_p:
                        doc_page_number = m_p.group(1)
                        break

            # Fallback check for printed page number in header zone (top 50pt) or first line
            lines = [l.strip() for l in raw_text.split("\n") if l.strip()]
            clean_lines = list(lines)
            if clean_lines and re.match(r"^(?:page\s*)?([ivxlcdm]+|\d{1,4})$", clean_lines[0], re.IGNORECASE):
                if not doc_page_number:
                    doc_page_number = clean_lines[0]
                clean_lines = clean_lines[1:]

            # Fallback check for printed page number in the last two text lines
            if clean_lines and re.match(r"^(?:page\s*)?([ivxlcdm]+|\d{1,4})$", clean_lines[-1], re.IGNORECASE):
                if not doc_page_number:
                    doc_page_number = clean_lines[-1]
                clean_lines = clean_lines[:-1]
                raw_text = "\n".join(clean_lines)

            if not doc_page_number and raw_text:
                for line_cand in reversed([l.strip() for l in raw_text.split("\n") if l.strip()][-2:]):
                    m_p = re.match(r"^(?:page\s*)?([ivxlcdm]+|\d{1,4})$", line_cand, re.IGNORECASE)
                    if m_p:
                        doc_page_number = m_p.group(1)
                        break

            ocr_pipe_rows = sum(1 for l in raw_text.splitlines() if " | " in l and re.search(r"\d", l))
            has_table = table_count > 0 or ("| --- |" in raw_text) or ocr_pipe_rows >= 3
            if has_table and table_count == 0:
                table_count = 1

            # Check theme category pattern (e.g. "C.\nPlant responses to abiotic stresses")
            theme_m = re.search(r"\b([A-Z]\.\s+[A-Z][A-Za-z\s&–—,()]{4,64})\b", raw_text)
            if theme_m:
                cand_theme = re.sub(r"\s+", " ", theme_m.group(1)).strip()
                if not any(kw in cand_theme.lower() for kw in ("fig", "table", "sl.", "dr.", "prof.")):
                    active_theme_category = cand_theme[:60]

            # Detect multiple distinct section headings on the same physical page
            sec_matches = list(re.finditer(
                r'\b1[1-9]\s+(?:Board of Governors|Finance Committee|The Senate|Administration|Historical Purview|List of the Departments)|\b\d+\.\d+\s+[A-Z][A-Za-z\s&–—,()]{3,55}',
                raw_text,
                re.IGNORECASE
            ))
            
            # Robust Table of Contents detection
            has_toc_header = any(
                re.match(r"^\s*(?:table\s+of\s+contents|contents|index)\s*$", line, re.IGNORECASE)
                for line in clean_lines[:6]
            )
            has_dot_leaders = sum(
                1 for line in clean_lines
                if re.search(r"(?:\.{3,}|…|·\s*·|\s{4,})\s*\d+\s*$", line)
            ) >= 3
            is_toc = has_toc_header or (has_dot_leaders and (has_toc_header or len(sec_matches) > 3))

            # Pattern A: Multi-Project Research Pages with (PI: ...) markers
            pi_matches = list(re.finditer(r'\(PI:\s*([^)]+)\)', raw_text)) if not is_toc else []
            if not is_toc and len(pi_matches) >= 2:
                valid_b = []
                for b in blocks:
                    b_txt = b[4].strip()
                    if not b_txt:
                        continue
                    if re.match(r'^\d{1,4}$', b_txt) and (b[1] > H - 65 or b[1] < 60):
                        continue
                    valid_b.append((b[0], b[1], b[2], b[3], b_txt))
                valid_b.sort(key=lambda x: (x[1], x[0]))

                pi_b_indices = []
                for b_i, vb in enumerate(valid_b):
                    m_pi = re.search(r'\(PI:\s*([^)]+)\)', vb[4])
                    if m_pi:
                        pi_b_indices.append((b_i, m_pi.group(1).strip()))

                if len(pi_b_indices) >= 2:
                    # Identify whether blocks before the first (PI: ...) marker contain an orphan
                    # continuation paragraph from the previous page (rather than only the project title).
                    first_pi_idx = pi_b_indices[0][0]
                    pre_first_blocks = valid_b[:first_pi_idx]
                    orphan_blocks: List[Any] = []
                    first_title_blocks: List[Any] = []
                    for pre_i, pb in enumerate(pre_first_blocks):
                        pb_t = pb[4].strip()
                        is_theme_hdr = bool(re.match(r"^[A-Z]\.\s+[A-Z]", pb_t))
                        # A block is part of the orphan continuation from the previous page if:
                        # - there are later title blocks before the first PI marker, AND
                        # - this block is multi-sentence/long prose (>100 chars) or starts lowercase/continuation,
                        #   OR precedes a theme header / short project title.
                        has_later_pre_block = pre_i < len(pre_first_blocks) - 1
                        looks_like_prose_cont = (
                            not is_theme_hdr
                            and (
                                pb_t[:1].islower()
                                or len(pb_t) > 120
                                or (has_later_pre_block and len(pb_t.split()) > 14)
                            )
                        )
                        if looks_like_prose_cont and not first_title_blocks:
                            orphan_blocks.append(pb)
                        else:
                            first_title_blocks.append(pb)

                    if orphan_blocks:
                        orphan_text = "\n\n".join(ob[4].strip() for ob in orphan_blocks if ob[4].strip())
                        cont_heading = (
                            f"{last_meaningful_heading} (Contd.)"
                            if last_meaningful_heading
                            else f"Section (Page {pno+1}) (Contd.)"
                        )
                        pages_data.append({
                            "page_number": pno + 1,
                            "doc_page_number": doc_page_number,
                            "heading": cont_heading,
                            "text": orphan_text,
                            "engine": "PyMuPDF High-Speed Parser",
                            "tables_count": 0,
                            "has_table": False,
                        })

                    for p_i, (b_idx, pi_name) in enumerate(pi_b_indices):
                        if p_i == 0:
                            inter_blocks = first_title_blocks
                        else:
                            prev_b_idx = pi_b_indices[p_i - 1][0]
                            # Collect only the trailing title/theme blocks right before valid_b[b_idx]
                            raw_inter = valid_b[prev_b_idx + 1:b_idx]
                            inter_blocks = []
                            for rb in reversed(raw_inter):
                                rb_t = rb[4].strip()
                                if re.match(r"^[A-Z]\.\s+[A-Z]", rb_t) or (
                                    len(rb_t) <= 180 and not rb_t.endswith(".")
                                ) or not inter_blocks:
                                    inter_blocks.insert(0, rb)
                                    if len(inter_blocks) >= 2 and not re.match(r"^[A-Z]\.\s+[A-Z]", rb_t):
                                        break
                                else:
                                    break
                        title_blocks = []
                        for ib in inter_blocks:
                            ib_t = ib[4].strip()
                            if re.match(r'^[A-Z]\.\s+[A-Z]', ib_t):
                                active_theme_category = re.sub(r'\s+', ' ', ib_t).strip()[:60]
                            elif not table_hdr_regex.search(ib_t):
                                title_blocks.append(ib_t)
                        proj_title = " ".join(title_blocks) if title_blocks else "Research Project"
                        proj_title = re.sub(r"\s+", " ", proj_title).strip()
                        proj_title_short = proj_title[:65]

                        pi_block_text = valid_b[b_idx][4].strip()
                        next_b_idx = pi_b_indices[p_i + 1][0] if p_i + 1 < len(pi_b_indices) else len(valid_b)
                        # Identify how many trailing blocks before next_b_idx belong to the next project's title
                        trailing_title_count = 0
                        if next_b_idx < len(valid_b):
                            for tb_cand in reversed(valid_b[b_idx + 1:next_b_idx]):
                                tb_t = tb_cand[4].strip()
                                if re.match(r"^[A-Z]\.\s+[A-Z]", tb_t) or (
                                    len(tb_t) <= 180 and not tb_t.endswith(".")
                                ) or trailing_title_count == 0:
                                    trailing_title_count += 1
                                    if trailing_title_count >= 2 and not re.match(r"^[A-Z]\.\s+[A-Z]", tb_t):
                                        break
                                else:
                                    break
                        body_end_idx = next_b_idx - trailing_title_count
                        body_parts = [proj_title, pi_block_text]
                        for extra_b in valid_b[b_idx + 1:body_end_idx]:
                            body_parts.append(extra_b[4].strip())

                        proj_full_text = "\n\n".join(bp for bp in body_parts if bp)
                        if active_theme_category and not proj_title_short.lower().startswith(active_theme_category[:12].lower()):
                            proj_heading = f"{active_theme_category} - {proj_title_short}"[:55] + f" (PI: {pi_name})"
                        else:
                            proj_heading = f"{proj_title_short}"[:52] + f" (PI: {pi_name})"

                        last_meaningful_heading = re.sub(r"\s*\((?:Contd\.?|Part\s*\d+)\)", "", proj_heading).strip()
                        pages_data.append({
                            "page_number": pno + 1,
                            "doc_page_number": doc_page_number,
                            "heading": proj_heading,
                            "text": proj_full_text,
                            "engine": "PyMuPDF High-Speed Parser",
                            "tables_count": 0,
                            "has_table": False
                        })
                    prev_page_raw = raw_text
                    continue

            # Pattern B: Table Continuation & Mid-Page Section Transitions
            digit_lines_count = sum(1 for l in clean_lines[:25] if l.isdigit())
            has_early_digit = any(l.isdigit() for l in clean_lines[:3]) if clean_lines else False
            has_roster_continuation = bool(
                not is_toc
                and last_meaningful_heading
                and has_early_digit
                and digit_lines_count >= 3
                and clean_lines
                and not clean_lines[0].startswith(("#", "Chapter", "Section"))
            )
            starts_with_table = bool(
                clean_lines and (
                    table_hdr_regex.search(clean_lines[0])
                    or (len(clean_lines) > 1 and table_hdr_regex.search(clean_lines[1]))
                    or has_roster_continuation
                )
            )

            if not is_toc and starts_with_table:
                # Check for intermediate section heading within this continuation page (e.g. Page 101, Page 109)
                split_idx = None
                for i, line in enumerate(clean_lines):
                    if i > 5 and len(line) >= 5:
                        next_text = " ".join(clean_lines[i + 1:i + 4])
                        if table_hdr_regex.search(next_text):
                            if not table_hdr_regex.search(line) and not line.lower().startswith(("dr.", "mr.", "ms.", "prof.", "|")):
                                split_idx = i
                                break

                if split_idx:
                    part1_h = f"{last_meaningful_heading} (Contd.)" if last_meaningful_heading else f"Section (Page {pno+1}) (Part 1)"
                    part1_text = "\n".join(clean_lines[:split_idx]).strip()
                    pages_data.append({
                        "page_number": pno + 1,
                        "doc_page_number": doc_page_number,
                        "heading": part1_h,
                        "text": part1_text,
                        "engine": "PyMuPDF High-Speed Parser",
                        "tables_count": 1 if has_table else 0,
                        "has_table": has_table
                    })

                    part2_raw_h = clean_lines[split_idx].strip()
                    if " - " in last_meaningful_heading:
                        parent_prefix = last_meaningful_heading.split(" - ")[0].strip()
                        part2_h = f"{parent_prefix} - {part2_raw_h}"[:70]
                    else:
                        part2_h = re.sub(r"\s+", " ", part2_raw_h)[:70]
                    last_meaningful_heading = re.sub(r"\s*\((?:Contd\.?|Part\s*\d+)\)", "", part2_h).strip()
                    part2_text = "\n".join(clean_lines[split_idx:]).strip()
                    pages_data.append({
                        "page_number": pno + 1,
                        "doc_page_number": doc_page_number,
                        "heading": part2_h,
                        "text": part2_text,
                        "engine": "PyMuPDF High-Speed Parser",
                        "tables_count": 1 if has_table else 0,
                        "has_table": has_table
                    })
                    prev_page_raw = raw_text
                    continue

                # Whole page is continuation table
                if last_meaningful_heading:
                    cont_h = f"{last_meaningful_heading} (Contd.)"
                    pages_data.append({
                        "page_number": pno + 1,
                        "doc_page_number": doc_page_number,
                        "heading": cont_h,
                        "text": raw_text,
                        "engine": "PyMuPDF High-Speed Parser",
                        "tables_count": table_count if table_count > 0 else (1 if has_table else 0),
                        "has_table": has_table
                    })
                    prev_page_raw = raw_text
                    continue

            if not is_toc and 2 <= len(sec_matches) <= 4:
                sub_slices = []
                for s_i, s_m in enumerate(sec_matches):
                    s_start = 0 if s_i == 0 else s_m.start()
                    s_end = sec_matches[s_i + 1].start() if s_i + 1 < len(sec_matches) else len(raw_text)
                    sub_text = raw_text[s_start:s_end].strip()
                    sub_slices.append((s_m, sub_text))

                if all(len(st) >= 180 for _, st in sub_slices):
                    prev_page_raw = raw_text
                    for s_i, (s_m, sub_text) in enumerate(sub_slices):
                        raw_h = s_m.group(0).strip()
                        ocr_m = re.match(r'^1([1-9])\s+(.*)', raw_h)
                        if ocr_m and "." not in raw_h[:4]:
                            sub_heading = f"1.{ocr_m.group(1)} {ocr_m.group(2)}"
                        else:
                            sub_heading = raw_h
                        sub_heading = re.sub(r"\s+", " ", sub_heading).strip()[:70]
                        last_meaningful_heading = re.sub(r"\s*\((?:Contd\.?|Part\s*\d+)\)", "", sub_heading).strip()

                        pages_data.append({
                            "page_number": pno + 1,
                            "doc_page_number": doc_page_number,
                            "heading": sub_heading,
                            "text": sub_text,
                            "engine": "PyMuPDF High-Speed Parser",
                            "tables_count": table_count if s_i == len(sub_slices) - 1 else 0,
                            "has_table": has_table if s_i == len(sub_slices) - 1 else False
                        })
                    continue

            heading = "Table of Contents" if is_toc else f"Section (Page {pno+1})"

            # Numbered section headers
            sec_num_match = re.search(r"\b([1-9]\d{0,1}\.\d{1,2}(?:\.\d{1,2})?\s+[A-Z][A-Za-z\s&–—,()]{3,55})\b", raw_text)
            if sec_num_match and any(kw in sec_num_match.group(0).lower() for kw in ("fee", "payment", "rupee", "inr", "usd", "amount", "paid", "due", "total", "confirm", "declaration")):
                sec_num_match = None
            if not is_toc and sec_num_match:
                heading = re.sub(r"\s+", " ", sec_num_match.group(1)).strip()[:70]
            elif not is_toc:
                ocr_sec_match = re.search(r"\b1([1-9])\s+((?:Board of Governors|Finance Committee|The Senate|Administration|Historical Purview|List of the Departments)[A-Za-z\s&–—,()]*)\b", raw_text, re.IGNORECASE)
                gov_match = re.search(r"\b((?:Board of Governors|Finance Committee|The Senate|Council Nominees|Senate Nominees|Administration|Historical Purview))\b", raw_text, re.IGNORECASE)
                if ocr_sec_match:
                    clean_sec_name = re.sub(r"\s+", " ", ocr_sec_match.group(2)).strip()[:60]
                    heading = f"1.{ocr_sec_match.group(1)} {clean_sec_name}"
                elif gov_match and any(lead in raw_text.lower() for lead in ("the visitor", "board of governors", "council nominees")):
                    clean_gov = gov_match.group(1).strip()
                    first_l = clean_lines[0].strip()[:30] if clean_lines else ""
                    if first_l.lower() != clean_gov.lower() and len(first_l) > 3:
                        heading = f"{first_l} & {clean_gov}"[:70]
                    else:
                        heading = clean_gov
                elif clean_lines:
                    if clean_lines[0].startswith("#"):
                        heading = clean_lines[0].lstrip("#").strip()[:70]
                    else:
                        detected_h = None
                        first_line = clean_lines[0].strip() if clean_lines else ""
                        
                        # Multi-line title check (e.g. "Academic Courses and" + "Training Programmes")
                        if (
                            first_line.lower().endswith((" and", " &", " of", " in", " for", " to", " than", " other than", " other"))
                            or (len(clean_lines) > 1 and len(first_line.split()) <= 4 and clean_lines[1].lower().startswith(("ph.d.", "phd", "students", "programmes", "program", "studies", "fellows", "associates")))
                        ) and len(clean_lines) > 1:
                            first_line = f"{first_line} {clean_lines[1]}".strip()
                            if (
                                len(clean_lines) > 2
                                and 1 <= len(clean_lines[2].split()) <= 4
                                and not re.match(r"^\d+\.", clean_lines[2].strip())
                                and not table_hdr_regex.search(clean_lines[2])
                                and not clean_lines[2].strip().startswith(("-", "•", "*", "("))
                            ):
                                first_line = f"{first_line} - {clean_lines[2].strip()}"

                        is_hdr_ban = lambda l: (
                            not l or len(l) < 3 or len(l) > 65
                            or bool(re.match(r"^[A-Z]{2,8}(?:[-–][A-Z]{2,8})?$", l.strip()))
                            or re.match(r"^(?:[\w\-]+\s+)?(?:annual|audit)\s+report\b", l, re.IGNORECASE)
                            or re.match(r"^PAGE\s*\d+$", l, re.IGNORECASE)
                            or re.match(r"^[\d\s.%+\-/()]+$", l)
                            or l.startswith(("-", "•", "–", "—", "&", "and ", "(", "|"))
                            or table_hdr_regex.search(l)
                        )

                        if not is_hdr_ban(first_line):
                            detected_h = first_line[:70]
                        else:
                            for line in clean_lines[:6]:
                                if not is_hdr_ban(line) and (line.isupper() or line.istitle() or len(line) >= 8):
                                    detected_h = line[:70]
                                    break
                        
                        first_line = clean_lines[0]
                        is_frag = (
                            first_line[0].islower()
                            or first_line.startswith(("-", "•", "–", "—", "&", "and "))
                            or bool(re.match(r"^[a-zA-Z\s]+-\s*\d{4}$", first_line))
                        )
                        if is_frag and prev_page_raw:
                            prev_lines = [l.strip() for l in prev_page_raw.split("\n") if l.strip()]
                            for pl in reversed(prev_lines):
                                if not is_hdr_ban(pl) and (pl.isupper() or pl.istitle()):
                                    subheads = [l for l in clean_lines if not is_hdr_ban(l) and (l.isupper() or l.istitle())]
                                    if subheads:
                                        detected_h = f"{pl} & {subheads[0]}"[:70]
                                    else:
                                        detected_h = f"{pl} (Contd.)"[:70]
                                    break

                        if not detected_h:
                            for line in clean_lines:
                                if not is_hdr_ban(line) and (line.isupper() or line.istitle()):
                                    detected_h = line[:70]
                                    break

                        if not detected_h and not is_hdr_ban(first_line):
                            detected_h = first_line[:70]

                        heading = detected_h if detected_h else f"Section (Page {pno+1})"

            # Append single PI attribution if present
            if not is_toc and len(pi_matches) == 1 and "(PI:" not in heading:
                pi_name = pi_matches[0].group(1).strip()
                if active_theme_category and not heading.lower().startswith(active_theme_category[:12].lower()) and not heading.startswith("Section (Page"):
                    heading = f"{active_theme_category} - {heading}"[:55] + f" (PI: {pi_name})"
                else:
                    heading = f"{heading}"[:52] + f" (PI: {pi_name})"

            if not heading.startswith("Section (Page") and heading != "Table of Contents":
                last_meaningful_heading = re.sub(r"\s*\((?:Contd\.?|Part\s*\d+)\)", "", heading).strip()

            prev_page_raw = raw_text

            # Dense text handling: split into coherent sub-page chunks
            word_list = raw_text.split()
            if len(word_list) > 350:
                para_blocks = [p.strip() for p in raw_text.split("\n\n") if p.strip()]
                coalesced_paras = coalesce_markdown_sections(para_blocks, target_words=350, min_words=80, max_words=600)
                if len(coalesced_paras) > 1:
                    for s_i, p_chunk in enumerate(coalesced_paras):
                        sub_h = f"{heading} (Part {s_i+1})"
                        pages_data.append({
                            "page_number": pno + 1,
                            "doc_page_number": doc_page_number,
                            "heading": sub_h,
                            "text": p_chunk,
                            "engine": "PyMuPDF High-Speed Parser",
                            "tables_count": 1 if ("| --- |" in p_chunk) else 0,
                            "has_table": bool("| --- |" in p_chunk)
                        })
                    continue

            pages_data.append({
                "page_number": pno + 1,
                "doc_page_number": doc_page_number,
                "heading": heading,
                "text": raw_text,
                "engine": "PyMuPDF High-Speed Parser",
                "tables_count": table_count,
                "has_table": has_table
            })

        # Final Page-Continuity Validator for PyMuPDF (ensures 100% of pages are present)
        existing_pages = {p["page_number"] for p in pages_data}
        for p_idx in range(pages_to_process):
            p_num = p_idx + 1
            if p_num not in existing_pages:
                fb_page = doc[p_idx]
                fb_txt = normalize_text(fb_page.get_text("text").strip())
                pages_data.append({
                    "page_number": p_num,
                    "heading": f"Section (Page {p_num})",
                    "text": fb_txt if fb_txt else f"[Page {p_num} Graphic / Blank]",
                    "engine": "PyMuPDF Continuity Fallback",
                    "tables_count": 0,
                    "has_table": False
                })
        pages_data.sort(key=lambda p: p["page_number"])

        doc.close()
        duration = round(time.time() - t_parse_start, 2)
        tables_total = sum(p.get("tables_count", 0) for p in pages_data)
        print(f" [SmartParser] Completed '{pdf_path.name}' via PyMuPDF: {len(pages_data)} pages in {duration}s ({len(pages_data)/max(duration, 0.01):.1f} p/s, {tables_total} tables)")
        return pages_data
