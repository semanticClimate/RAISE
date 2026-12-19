"""
RAISE Academic GraphRAG Studio - System Synthesis Prompt Module
Formatted for optimal LLM adherence (Qwen 2.5, GPT-4, Claude, LLaMA)
with clear semantic boundaries, citation formatting, and anti-hallucination guardrails.
"""

import re
from typing import Dict, List, Optional


def deduplicate_citation_brackets(text: str) -> str:
    """
    Cleans and deduplicates inline citation brackets:
    - [1][1] -> [1]
    - [1] [1] -> [1]
    - [1], [1] -> [1]
    - [1][2] -> [1, 2]
    - [1] [2] -> [1, 2]
    - [1, 1] -> [1]
    - [1, 2, 1] -> [1, 2]
    - Fixes floating spaces before punctuation: "word . [1]" -> "word. [1]"
    """
    if not text:
        return ""

    result = text

    # 1. Deduplicate inside compound brackets: [1, 1] -> [1], [1, 2, 1] -> [1, 2]
    def _dedup_compound(m):
        raw = m.group(1)
        nums = [int(n) for n in re.findall(r"\d+", raw)]
        seen = set()
        unique = [n for n in nums if not (n in seen or seen.add(n))]
        return f"[{', '.join(str(n) for n in unique)}]"

    result = re.sub(r"\[([0-9\s,\-–]+)\]", _dedup_compound, result)

    # 2. Merge adjacent brackets: [1][2] or [1] [2] or [1], [2] or [1][1]
    adjacent_pattern = re.compile(r"\[([0-9\s,]+)\](?:[ \t]*,?[ \t]*|;[ \t]*)\[([0-9\s,]+)\]")
    prev = ""
    while prev != result:
        prev = result
        def _merge_adjacent(m):
            nums1 = [int(n) for n in re.findall(r"\d+", m.group(1))]
            nums2 = [int(n) for n in re.findall(r"\d+", m.group(2))]
            combined = nums1 + nums2
            seen = set()
            unique = [n for n in combined if not (n in seen or seen.add(n))]
            return f"[{', '.join(str(n) for n in unique)}]"
        result = adjacent_pattern.sub(_merge_adjacent, result)

    # 3. Clean floating spaces before punctuation: "word . [1]" -> "word. [1]"
    result = re.sub(r"\s+([.,;:!?])(\s*\[)", r"\1\2", result)
    result = re.sub(r"([A-Za-z0-9\)])\s+\.($|\s)", r"\1.\2", result)

    # 4. Strip stray unmatched closing ']' after numeric tokens (e.g. '21]', '#1]') at bracket depth 0
    cleaned_lines = []
    for line in result.split("\n"):
        if line.count("]") > line.count("["):
            chars = list(line)
            depth = 0
            for idx, ch in enumerate(chars):
                if ch == "[":
                    depth += 1
                elif ch == "]":
                    if depth > 0:
                        depth -= 1
                    elif idx > 0 and chars[idx - 1].isdigit():
                        chars[idx] = ""
            line = "".join(chars)
        cleaned_lines.append(line)
    result = "\n".join(cleaned_lines)

    return result


def clean_repetitive_citations(text: str) -> str:
    """
    Cleans repetitive and cluttered inline citations.
    1. If an intro header (ending with ':') has citation [N], strips [N] from child bullets.
    2. If all child bullets share the same citation [N] and intro ends with ':',
       promotes [N] to the intro line and strips [N] from child bullets.
    3. If a list of bullets shares the exact same citation [N] without an intro, keeps [N]
       on the first bullet and strips it from subsequent consecutive bullets.
    4. Removes duplicate identical citations within the same line.
    """
    if not text:
        return ""

    text = deduplicate_citation_brackets(text)
    lines = text.split("\n")
    cit_pattern = r"\s*(\[(\d+(?:,\s*\d+)*)\])\s*\.?\s*$"

    # Pass 1: Deduplicate adjacent brackets on each line
    for idx, line in enumerate(lines):
        lines[idx] = deduplicate_citation_brackets(line)

    # Pass 2: Process blocks of bullets and their headers
    i = 0
    while i < len(lines):
        line = lines[i]
        is_bullet = bool(re.match(r"^\s*(?:•|\*|-|\d+\.)\s+", line))

        if is_bullet:
            bullet_start = i
            bullet_indices = []
            while i < len(lines):
                b_line = lines[i]
                if not b_line.strip():
                    if i + 1 < len(lines) and re.match(r"^\s*(?:•|\*|-|\d+\.)\s+", lines[i + 1]):
                        i += 1
                        continue
                    else:
                        break
                if re.match(r"^\s*(?:•|\*|-|\d+\.)\s+", b_line):
                    bullet_indices.append(i)
                    i += 1
                else:
                    break

            if len(bullet_indices) >= 2:
                bullet_cits = []
                for b_idx in bullet_indices:
                    m = re.search(cit_pattern, lines[b_idx])
                    bullet_cits.append(m.group(1).strip() if m else None)

                non_empty = [c for c in bullet_cits if c is not None]
                if non_empty and len(set(non_empty)) == 1:
                    common_cit = non_empty[0]

                    prev_idx = bullet_start - 1
                    while prev_idx >= 0 and not lines[prev_idx].strip():
                        prev_idx -= 1

                    has_intro = prev_idx >= 0 and lines[prev_idx].strip().endswith(":")

                    if has_intro:
                        intro_line = lines[prev_idx]
                        if common_cit in intro_line:
                            for b_idx in bullet_indices:
                                lines[b_idx] = re.sub(
                                    rf"\s*{re.escape(common_cit)}\s*(\.?)\s*$", r"\1", lines[b_idx]
                                )
                        else:
                            colon_idx = intro_line.rfind(":")
                            lines[prev_idx] = f"{intro_line[:colon_idx].rstrip()} {common_cit}:"
                            for b_idx in bullet_indices:
                                lines[b_idx] = re.sub(
                                    rf"\s*{re.escape(common_cit)}\s*(\.?)\s*$", r"\1", lines[b_idx]
                                )
                    else:
                        first_kept = False
                        for b_idx in bullet_indices:
                            if common_cit in lines[b_idx]:
                                if not first_kept:
                                    first_kept = True
                                else:
                                    lines[b_idx] = re.sub(
                                        rf"\s*{re.escape(common_cit)}\s*(\.?)\s*$", r"\1", lines[b_idx]
                                    )
            continue
        i += 1

    return deduplicate_citation_brackets("\n".join(lines))


def sanitize_rag_text(text: str) -> str:
    """
    Sanitizes RAG text, stripping control characters, normalizing newlines,
    and ensuring bullet points, lists, and paragraphs are formatted cleanly for
    both terminal and web frontends without mutating grounded prose.
    """
    if not text:
        return ""

    # Early strip <think>...</think> and unclosed <think>... from reasoning models (e.g. DeepSeek-R1)
    stripped = re.sub(r'<think>[\s\S]*?(?:</think>|$)', '', text, flags=re.IGNORECASE).strip()
    if stripped:
        text = stripped
    else:
        # If the generation was entirely inside <think>...</think>, rescue the conclusion or inner text
        think_inner = re.search(r'<think>([\s\S]*?)(?:</think>|$)', text, flags=re.IGNORECASE)
        inner_text = think_inner.group(1).strip() if think_inner else ""
        conclusion_match = re.search(
            r'(?:(?:###?\s*(?:Conclusion|Final Answer|Summary|Findings|Answer)|Therefore|In conclusion|In summary|To summarize|To conclude|Final Answer|The answer is|Hence)[:\s]+)([\s\S]+)$',
            inner_text,
            flags=re.IGNORECASE,
        )
        if conclusion_match and len(conclusion_match.group(1).strip()) > 20:
            text = conclusion_match.group(1).strip()
        elif inner_text:
            text = inner_text
        else:
            return ""

    # Strip non-printable control characters (ASCII 0-8, 11, 12, 14-31, 127)
    cleaned = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]", "", text)
    cleaned = re.sub(r"\r\n|\r", "\n", cleaned)

    # Strip internal scaffolding tags and leaked inline filename/page references
    cleaned = re.sub(
        r"\[(?:Section Context|Verified Knowledge Graph|Knowledge Graph)[^\]]*\]",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\s*\([^)]*?\.pdf,\s*(?:PDF\s*)?Pages?\s*\d+(?:\s*[-–]\s*\d+)?[^)]*?\)", "", cleaned, flags=re.IGNORECASE
    )
    cleaned = re.sub(
        r"\s*\[Doc:\s*[^\]]+?\.pdf,\s*(?:PDF\s*)?Pages?\s*\d+(?:\s*[-–]\s*\d+)?[^\]]*?\]",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s*\((?:p\.|page)\s*\d+\)", "", cleaned, flags=re.IGNORECASE)

    # Strip negative enumeration or omission explanations
    cleaned = re.sub(
        r"(?:(?:Excerpts?|Passages?|Sources?|References?)\s*(?:\[\d+\][,\s&and–-]*)+[^.\n]*(?:omitted|excluded|not\s+(?:used|relevant)|do\s+not\s+pertain|pertain\s+to|refer\s+to|irrelevant)[^.\n]*[.\n]?)",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )

    # Normalize colon followed immediately by newline
    cleaned = re.sub(r":\s*\n+", ":\n\n", cleaned)

    # Clean delimiter artifacts like ---:### or ---:#### or ---:
    cleaned = re.sub(r"^[ \t]*---:+\s*(#{1,4})\s*", r"\n\n\1 ", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"^[ \t]*---:+\s*", r"\n\n---\n\n", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\n---:+#*", r"\n\n### ", cleaned)

    # Clean floating period on its own line
    cleaned = re.sub(r"([A-Za-z0-9\)\"])[ \t]*\n+[ \t]*\.", r"\1.", cleaned)
    cleaned = re.sub(r"[ \t]*\n+[ \t]*\.", r".", cleaned)
    cleaned = re.sub(r"\s+\.", ".", cleaned)

    # Ensure space after colon in Key:Value pairs (ignoring URLs/timestamps)
    cleaned = re.sub(r"([A-Za-z\)])\:([A-Z])", r"\1: \2", cleaned)

    # Normalize standalone section markers like "A. Section Title" into H4 markdown
    cleaned = re.sub(
        r"^[ \t]*([A-Z]\.\s+[A-Za-z0-9\s,–—\-]+)$", r"#### \1", cleaned, flags=re.MULTILINE
    )

    # Convert standard markdown bullets to unicode bullet '• ' for frontend rich card renderer
    cleaned = re.sub(r"(^|\n)\s*[\-\*\+]\s+", r"\1• ", cleaned)

    # Deduplicate consecutive identical non-empty lines and format standalone Key: Value lines
    lines = [l.strip() for l in cleaned.split("\n")]
    processed: List[str] = []

    for line in lines:
        if not line:
            processed.append("")
            continue

        # Format unbulleted "Key: Value" lines into clean bullets (skipping headings/quotes)
        m_kv = re.match(r"^([A-Z][A-Za-z0-9\s/–—\-]{1,55}?):\s+([A-Z0-9₹$€£~][\s\S]+)$", line)
        if m_kv and not line.startswith(("•", "*", "-", "#", ">", "http")):
            line = f"• **{m_kv.group(1)}**: {m_kv.group(2)}"

        last_non_empty = next((pl for pl in reversed(processed) if pl.strip()), None)
        if last_non_empty and line == last_non_empty:
            continue

        processed.append(line)

    result = "\n".join(processed)
    # Ensure double newlines around bullets for frontend card rendering
    result = re.sub(r"\n(•\s+)", r"\n\n\1", result)
    result = re.sub(r"(:\s*\n+)(•\s+)", r":\n\n\2", result)
    result = re.sub(r"\n{3,}", "\n\n", result)

    return clean_repetitive_citations(result).strip()


SYSTEM_SYNTHESIS_PROMPT = """SYS_CONTRACT:STRICT_GROUNDED_RAG
SOURCE_CONSTRAINT: Use ONLY provided Document Evidence excerpts ([1]..[N]). Zero external knowledge, extrapolation, or omitted-excerpt meta-commentary.
CONSTRAINTS:
1. CITATIONS: Tag positive claims inline using ONLY ASCII numeric `[n]` or `[a, b]` matching source chunks. Cite list header once if single-source; cite items individually only if multi-source. FORBIDDEN: prose citation tags (`[citation...]`), filenames/page numbers in prose, trailing Reference/Bibliography/Cited Evidence blocks, `[n]` on negative/absent claims.
2. FORMAT: Start sentence-1 directly with the exact answer (zero preamble). Use `### Heading`, `• **Key**: Val` bullets, or aligned Markdown tables covering ALL queried columns/rows (keep `~`/`-`/`Nil` intact). In rankings/positions, `#1` or the smallest rank number is highest/best unless stated otherwise. Bind BOTH exact queried row label AND exact queried column header strictly (when columns distinguish scope like `Global` vs country like `India`, report the queried column value accurately: never report a `Global` value as domestic rank or call a country/domestic column value `global`, even if the subject's name contains a country name).
3. ENTITY_BINDING: Bind strictly to queried entity/cohort/period. Preserve negations and contrasts literally (`not X, but Y` -> report Y, never X). If a roster or cohort heading already specifies an exclusion/qualifier (e.g., `(excluding ...)` or `other than ...`), report its stated total directly and NEVER subtract another cohort or compute a derived remainder (`A - B`). Compute explicit arithmetic (`A + B = total`, deltas, or ratios) whenever the query asks for combined totals, sums across cohorts, or comparisons.
4. ROSTERS_AND_FORMS: For multi-page/serial rosters or `[Table Summary & Roster Anchor]`, extract `Total Count` or terminal serial value unless "list all" is requested. For inverted key-value forms, extract value immediately above parenthesized `(Label)`.
5. ABSTENTION: Scan ALL excerpts [1]..[N] before declaring absence concisely without `[n]`. When abstaining, state only that the documents lack the queried information without mentioning unrelated dates, counts, or metrics from other periods."""

COMPACT_SYSTEM_SYNTHESIS_PROMPT = SYSTEM_SYNTHESIS_PROMPT


def get_synthesis_system_prompt(mode: str = "fast", compact: bool = False) -> str:
    """Returns the canonical LLM-native compact system synthesis prompt tailored for mode."""
    base = SYSTEM_SYNTHESIS_PROMPT.strip()
    if str(mode).lower() == "expert":
        return (
            base
            + "\n6. MODE=EXPERT: Follow the direct sentence-1 answer with exhaustive structured breakdowns (categories, reporting periods, entity relations, and context) grounded strictly in the excerpts."
        )
    return (
        base
        + "\n6. MODE=FAST: Answer concisely and directly upfront using structured bullets or key-value metrics."
    )


def format_synthesis_user_prompt(query: str, evidence: str) -> str:
    """
    Constructs the formatted user prompt pairing the research query with retrieved evidence.
    """
    return f"""<user_query>
{query.strip()}
</user_query>

<retrieved_evidence>
{evidence.strip()}
</retrieved_evidence>

Please generate the grounded, cited answer following all system instructions:"""


def build_synthesis_chat_messages(
    query: str,
    evidence: str,
    chat_history: Optional[List[Dict[str, str]]] = None,
) -> List[Dict[str, str]]:
    """
    Builds an OpenAI/vLLM compliant message list for multi-turn chat synthesis.
    """
    messages: List[Dict[str, str]] = [
        {"role": "system", "content": get_synthesis_system_prompt()}
    ]

    if chat_history:
        for msg in chat_history:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if content and role in ("user", "assistant"):
                messages.append({"role": role, "content": content})

    user_content = format_synthesis_user_prompt(query, evidence)
    messages.append({"role": "user", "content": user_content})

    return messages
