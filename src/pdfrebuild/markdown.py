"""Readable Markdown emitter.

The layout rows are the same mathematical regions that feed the LaTeX
emitter.  Font/layout cues are turned into headings, bold theorem labels and
paragraphs; inline / display formulas stay real ``$...$`` / ``$$...$$``
LaTeX.  Nothing is translated or summarised.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from .analyze import PageAnalysis, Region
from .emit import _item_edges, normalise_math_latex, restore_matrix_ampersands

THEOREM_RE = re.compile(
    r"^(Definition|Theorem|Lemma|Proposition|Corollary|Example|Remark|"
    r"Notation|Axiom|Proof|Claim|Problem|Exercise)\b"
    r"(?:\s+[0-9][0-9.]*)?(?:\s*\([^)]*\))?\.\s*")

_MD_ESCAPES = {
    "\\": r"\\", "*": r"\*", "_": r"\_", "[": r"\[", "]": r"\]",
    "<": r"\<", ">": r"\>", "#": r"\#", "`": r"\`",
}

_PROSE_WORDS_IN_MATH = {
    "for": "for", "all": "all", "forall": "for all",
    "and": "and", "or": "or", "if": "if", "then": "then", "else": "else",
    "where": "where", "with": "with", "when": "when", "let": "let",
    "not": "not", "is": "is", "in": "in", "on": "on", "of": "of",
    "by": "by", "to": "to", "otherwise": "otherwise",
}


def _md_escape(text: str) -> str:
    return "".join(_MD_ESCAPES.get(ch, ch) for ch in text)


def markdown_math(latex: str) -> str:
    """Normalise math LaTeX specifically for clean Markdown/AI/KaTeX rendering."""
    s = normalise_math_latex(restore_matrix_ampersands(latex.strip()))
    # Remove any remaining TeX glue (\mskip after '/', \mkern after \notin).
    s = re.sub(r"\\(?:mskip|mkern)\s*-?[0-9.]+\s*mu\s*", " ", s)
    s = re.sub(r"\\mapstochar\s*\\to(?![A-Za-z])", r"\\mapsto", s)
    s = re.sub(r"\\not\s*=", r"\\neq", s)
    s = re.sub(r"\\mathrm\{mo\}\s*\\mathrm\{d\}", r"\\mathrm{mod}", s)
    s = re.sub(r"(\\text(?:it)?\{[^}]*?[A-Za-z])\}(?=[A-Za-z\\])", r"\1 }", s)
    def _collapse_mathit_word(m: re.Match[str]) -> str:
        letters = re.findall(r"\\mathit\{([A-Za-z])\}", m.group(0))
        word = "".join(letters)
        mapped = _PROSE_WORDS_IN_MATH.get(word.lower())
        if mapped:
            return r"\text{" + mapped + "} "
        return m.group(0)
    s = re.sub(r"(?:\\mathit\{[A-Za-z]\}\s*){2,}", _collapse_mathit_word, s)
    return " ".join(s.split())


def _row_size_ref(row, body_size: float) -> float:
    sizes = [float(it.size) for it in row.items
             if not isinstance(it, Region) and getattr(it, "size", 0)]
    if not sizes:
        return body_size
    sizes.sort()
    return sizes[len(sizes) // 2]


def _md_row(row, body_size: float) -> str:
    """A visual row as Markdown, coalescing adjacent inline math into $...$."""
    ref_size = _row_size_ref(row, body_size)
    threshold = max(1.2, 0.14 * ref_size)
    merge_gap = 1.5 * ref_size
    out: list[str] = []
    prev_end: Optional[float] = None
    math_parts: list[str] = []
    math_end: Optional[float] = None
    math_had_space_before = False

    def _flush_math() -> None:
        nonlocal math_parts, math_end, math_had_space_before
        if not math_parts:
            return
        if math_had_space_before:
            out.append(" ")
        out.append("$" + " ".join(p for p in math_parts if p) + "$")
        math_parts = []
        math_end = None
        math_had_space_before = False

    for it in row.items:
        x0, x1 = _item_edges(it)
        if isinstance(it, Region):
            m_txt = markdown_math(it.latex)
            if math_parts and math_end is not None and x0 - math_end <= merge_gap:
                math_parts.append(m_txt)
                math_end = max(math_end, x1)
            else:
                _flush_math()
                math_had_space_before = (prev_end is not None and x0 - prev_end > threshold)
                math_parts = [m_txt]
                math_end = x1
        else:
            _flush_math()
            if prev_end is not None and x0 - prev_end > threshold:
                out.append(" ")
            out.append(_md_escape(it.unicode or ""))
        prev_end = x1
    _flush_math()
    return "".join(out).replace("  ", " ").strip()


def _plain_row(row) -> str:
    """Rough plain text (no math markup) used for structural regexes."""
    threshold = 1.4
    out: list[str] = []
    prev_end: Optional[float] = None
    for it in row.items:
        x0, x1 = _item_edges(it)
        if prev_end is not None and x0 - prev_end > threshold:
            out.append(" ")
        if isinstance(it, Region):
            out.append(" MATH ")
        else:
            out.append(it.unicode or "")
        prev_end = x1
    return " ".join("".join(out).split())


def _is_section_row(row) -> bool:
    for it in row.items:
        if isinstance(it, Region):
            continue
        if (getattr(it.font, "family", "") or "").lower() == "cmcsc":
            return True
        if "LMRomanCaps" in (getattr(it.font, "base_name", "") or ""):
            return True
    return False


def _is_display_row(row) -> Optional[Region]:
    if len(row.items) != 1:
        return None
    it = row.items[0]
    if isinstance(it, Region) and it.style in ("display", "diagram"):
        return it
    return None


def render_markdown(analyses: list[PageAnalysis], md_meta: dict[str, Any],
                    *, source_name: str = "", body_size: float = 12.0) -> str:
    blocks: list[str] = []
    note = (
        "> Reconstructed deterministically from a LaTeX-generated PDF "
        "(`%s`) by pdfrebuild. Only LaTeX-generated born-digital PDFs are "
        "supported; this is not an OCR converter for arbitrary PDFs."
    ) % (source_name.replace("`", "").replace("\n", " "))
    blocks.append(note)

    left = 72.27
    if analyses and analyses[0].glyphs:
        left = min(float(g.x) for g in analyses[0].glyphs)

    for a in analyses:
        rows = [r for r in a.rows if r.items]
        body = []
        for r in rows:
            top = a.height - r.baseline
            plain0 = _plain_row(r).strip()
            if a.page > 1 and (top < 62 or (top < 90 and re.match(r"^(?:LECTURE\s+\d+\b|CHAPTER\s+\d+\b|\d+)$", plain0, re.I))):
                continue  # running header
            if r.baseline < 62 or (r.baseline < 90 and plain0.isdigit() and len(plain0) <= 4):
                continue  # page number
            body.append(r)

        buf = ""
        prev = None
        first_body = True

        def flush() -> None:
            nonlocal buf
            if buf.strip():
                blocks.append(buf.strip())
            buf = ""

        for row in body:
            display = _is_display_row(row)
            if display is not None:
                flush()
                prev = None
                latex = markdown_math(display.latex)
                blocks.append("$$\n" + latex + "\n$$")
                first_body = False
                continue

            mdrow = _md_row(row, body_size)
            plain = _plain_row(row)
            ind = row.x0 - left
            gap = (prev.baseline - row.baseline) if prev is not None else 999.0

            if a.page == 1 and first_body:
                flush()
                blocks.append("# " + mdrow)
                prev = None
                first_body = False
                continue
            first_body = False

            if _is_section_row(row):
                flush()
                blocks.append("## " + mdrow)
                prev = None
                continue

            m = THEOREM_RE.match(plain)
            prev_ind = (prev.x0 - left) if prev is not None else 0.0
            label_match = re.match(r"^\((?:\d+|[a-z])\)\s", mdrow) is not None
            indented_first_line = 8.0 < ind < 16.0 and prev_ind < 3.0
            dedent_from_list = prev_ind > ind + 10.0 and prev_ind > 12.0
            starts_new = ((not buf) or gap > 16.0 or bool(m) or label_match
                           or indented_first_line or dedent_from_list)
            if m and mdrow.startswith(m.group(0).strip()):
                pref = m.group(0).strip()
                mdrow = "**" + pref + "** " + mdrow[len(pref):].lstrip()
            if starts_new:
                flush()
                buf = mdrow
            else:
                # rejoin words hyphenated at the original line break
                if buf.endswith("-") and mdrow[:1].islower():
                    buf = buf[:-1] + mdrow
                else:
                    buf = buf + " " + mdrow
            prev = row

        flush()

    return "\n\n".join(blocks).rstrip() + "\n"
