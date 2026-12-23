"""Emit LaTeX source from the page analysis.

The emitted LaTeX is deliberately ordinary LaTeX: text, font style groups,
``$...$`` mathematics, and a measured page layout (geometry, baseline skips).
No pre-existing PDF is embedded and no pixel data is used.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from .analyze import PageAnalysis, Region

COMMAND_BY_STYLE = {
    "rm": "",
    "it": "textit",
    "bf": "textbf",
    "sc": "textsc",
    "tt": "texttt",
    "sf": "textsf",
}

DECL_BY_STYLE = {
    "rm": "",
    "it": r"\itshape",
    "bf": r"\bfseries",
    "sl": r"\slshape",
    "sc": r"\scshape",
    "tt": r"\ttfamily",
    "sf": r"\sffamily",
    "heiti": r"\heiti",
    "kaiti": r"\kaishu",
    "fangsong": r"\fangsong",
}

TEXT_ESCAPES = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "$": r"\$",
    "&": r"\&",
    "#": r"\#",
    "%": r"\%",
    "_": r"\_",
    "^": r"\^{}",
    "~": r"\~{}",
    "’": "'",
    "‘": "`",
    "“": "``",
    "”": "''",
    "–": "--",
    "—": "---",
    "…": r"\ldots{}",
    "\u00a0": "~",
    "\u0302": r"\ensuremath{\hat{}}",
    "\u0303": r"\ensuremath{\tilde{}}",
    "\u0304": r"\ensuremath{\bar{}}",
    "\u0338": r"\ensuremath{\not}",
    "\u221a": r"\ensuremath{\surd}",
    "ﬁ": "fi",
    "ﬂ": "fl",
    "ﬀ": "ff",
    "ﬃ": "ffi",
    "ﬄ": "ffl",
}

# Text-mode unicode that is really a math symbol.  Such a glyph outside a
# detected math region is unusual; representing it in \ensuremath keeps the
# LaTeX compilable, while the analysis report still records the detection gap.
TEXT_MATH_UNICODE = {
    "∈": r"\in", "∉": r"\notin", "≤": r"\le", "≥": r"\ge", "≠": r"\ne",
    "⊂": r"\subset", "⊃": r"\supset", "⊆": r"\subseteq", "⊇": r"\supseteq",
    "→": r"\to", "↦": r"\mapsto", "×": r"\times", "∪": r"\cup", "∩": r"\cap",
    "∅": r"\emptyset", "∞": r"\infty", "±": r"\pm", "∑": r"\sum", "∏": r"\prod",
    "Γ": r"\Gamma", "Δ": r"\Delta", "Θ": r"\Theta", "Λ": r"\Lambda",
    "Ξ": r"\Xi", "Π": r"\Pi", "Σ": r"\Sigma", "Υ": r"\Upsilon",
    "Φ": r"\Phi", "Ψ": r"\Psi", "Ω": r"\Omega",
}


class LatexTextError(ValueError):
    pass


def _escape_one(ch: str) -> str:
    if ch in TEXT_ESCAPES:
        return TEXT_ESCAPES[ch]
    if ch in TEXT_MATH_UNICODE:
        return r"\ensuremath{" + TEXT_MATH_UNICODE[ch] + "}"
    if ord(ch) < 128:
        return ch
    # Give TeX a deterministic chance for remaining letters (UTF-8 input is
    # the default for current LaTeX).  Callers record these as unresolved.
    return ch


def latex_escape(text: str) -> str:
    return "".join(_escape_one(ch) for ch in text)


def _style_of_glyph(g) -> str:
    base = getattr(g.font, "base_name", "") or ""
    if "LMRomanCaps" in base:
        return "sc"
    if "LMRomanSlant" in base:
        return "sl"
    bl = base.lower()
    if "simhei" in bl or "heiti" in bl:
        return "heiti"
    if "kaiti" in bl or "kai" in bl:
        return "kaiti"
    if "fangsong" in bl:
        return "fangsong"
    fam = (g.font.family or "").lower()
    return {
        "cmr": "rm", "cmti": "it", "cmbx": "bf", "cmcsc": "sc", "cmtt": "tt",
        "cmsl": "sl", "cmss": "sf", "lmr": "rm", "lmri": "it", "lmbx": "bf",
        "lmsl": "sl", "lmtt": "tt", "lmss": "sf",
    }.get(fam, "rm")


def _item_edges(item: Any) -> tuple[float, float]:
    if isinstance(item, Region):
        return item.x0, item.x1
    return float(item.x), float(item.x + item.width)


#: Regions whose explicit pdfmath ``\mskip`` glue is kept.  The converter
#: decides this per region from the measured roundtrip (see document.py).
KEEP_MSKIP_REGIONS: set[tuple[int, int]] = set()


_OP_EDGE_RE = re.compile(r"(?:[+\-=,<>\[\](]|\\to|\\equiv|\\in|\\le|\\ge|\\ne|\\neq|\\Vert|\|)\s*$")
_OP_HEAD_RE = re.compile(r"^\s*(?:[+\-=,<>\])]|\\to\b|\\equiv\b|\\in\b|\\le\b|\\ge\b|\\ne\b|\\neq\b|\\Vert\b|\|)")


def restore_matrix_ampersands(latex: str) -> str:
    """Turn column-separating \\mskip glue inside (small)matrix rows into '&'.

    pdfmath often records the column spacing inside a 2x2 inline matrix such
    as ``0 \\mskip 5.193mu 0 \\\\ a \\mskip 4.999mu 0`` as \\mskip instead of
    '&'.  When normalise_math_latex drops \\mskip, the two columns collapse into
    '0 0'.  Restore '&' before dropping \\mskip when no '&' is present on the
    row and the glue is not adjacent to a binary/relation operator.
    """
    if "matrix}" not in latex or r"\mskip" not in latex:
        return latex

    def _fix_block(m: re.Match[str]) -> str:
        env, body = m.group(1), m.group(2)
        rows = body.split(r"\\")
        fixed_rows: list[str] = []
        for row in rows:
            if "&" in row or r"\mskip" not in row:
                fixed_rows.append(row)
                continue

            def _rep(gm: re.Match[str]) -> str:
                try:
                    val = float(gm.group(1))
                except ValueError:
                    return gm.group(0)
                if val < 3.5:
                    return gm.group(0)
                before = row[:gm.start()]
                after = row[gm.end():]
                if not before.strip() or not after.strip():
                    return gm.group(0)
                if _OP_EDGE_RE.search(before) or _OP_HEAD_RE.match(after):
                    return gm.group(0)
                return " & "

            fixed_rows.append(
                re.sub(r"\s*\\mskip\s+([0-9.]+)\s*mu\s*", _rep, row)
            )
        return f"\\begin{{{env}}}" + r"\\".join(fixed_rows) + f"\\end{{{env}}}"

    return re.sub(
        r"\\begin\{((?:small)?matrix)\}((?:(?!\\begin\{).)*?)\\end\{\1\}",
        _fix_block,
        latex,
        flags=re.DOTALL,
    )


def normalise_math_latex(latex: str) -> str:
    """Drop pdfmath's explicit ``\\mskip`` glues.

    pdfmath often records the already-stretched inter-atom space of the
    original justified line as an explicit ``\\mskip``.  TeX adds the normal
    math glue for the same atoms again, so keeping both doubles the space.
    Our formula boxes let TeX restore the measured total width by stretching
    the real math glue instead.  (Verified empirically on the acceptance
    fixture; any damage would show up in the roundtrip report.)
    """
    latex = restore_matrix_ampersands(latex)
    def _drop_mskip(m):
        before = latex[:m.start()].rstrip()
        # A space immediately after a quotient slash is not reconstructed by
        # TeX's atom spacing (e.g. G/\ker(f) needs the measured 3mu); keep it.
        if before.endswith("/"):
            return m.group(0)
        # Keep explicit wide spacing (>=14mu) before \mathrm{mo}\mathrm{d}
        # (e.g. "-1 \mod p" inside cases), while leaving \pmod (~6mu) alone.
        if latex[m.end():].lstrip().startswith(r"\mathrm{mo}"):
            try:
                val = float(re.search(r"-?[0-9.]+", m.group(0)).group(0))
                if val >= 14.0:
                    return m.group(0)
            except Exception:
                pass
        return ""

    s = sanitize_math_unicode(
        re.sub(r"\\mskip\s+-?[0-9.]+\s*mu\s*", _drop_mskip, latex))
    # pdfmath wraps a parenthesised base in braces before its superscript,
    # e.g. "{{(a^{-1})}}^{-1}".  TeX then measures the whole group (whose
    # height includes the inner superscript) instead of the ")" noad, which
    # raises the outer superscript by ~2 pt.  Drop that redundant grouping.
    s = re.sub(r"\{\s*\(((?:[^{}]|\{[^{}]*\})*)\)\s*\}\s*([_^])", r"(\1)\2", s)
    # Unwrap empty-brace accented groups like "{{}\hat{R}}_{i}^{\prime}" so the
    # prime attaches at the height of \hat{R} rather than over the whole group.
    s = re.sub(r"\{\s*\{\s*\}\s*(\\(?:hat|bar|tilde)\s*\{[^{}]+\})\s*\}", r"\1", s)
    return s


def sanitize_math_unicode(latex: str) -> str:
    # pdfmath sometimes leaves an un-recognised combining accent or a radical
    # sign as a literal Unicode glyph (e.g. \mathrm{√}, \mathrm{̃}).  pdflatex
    # cannot typeset those as text.  Use the equivalent empty math accent /
    # surd so the document still compiles; the roundtrip report will expose
    # any geometric difference that remains.
    s = latex
    # pdfmath sometimes turns the whitespace in "..., x" into an explicit
    # \mskip before the punctuation.  LaTeX already supplies the correct
    # spacing there; keeping that glue shifts the rest of the line (an
    # explicit glue before punctuation can be ~2.97mu = 1.98pt too wide).
    s = re.sub(r"\\mskip\s+-?[0-9.]+\s*mu\s*(?=[,.;:!?)\]])", "", s)
    # After punctuation TeX already inserts \thinmuskip.  pdfmath's measured
    # \mskip includes that automatic 3mu; subtract it so keeping the measured
    # value does not double count the comma-to-word gap.
    def _after_punct(m):
        v = float(m.group(2)) - 3.0
        return m.group(1) if v <= 0.05 else "%s \\mskip %.3fmu" % (m.group(1), v)
    s = re.sub(r"([,;:])\s*\\mskip\s+(-?[0-9.]+)\s*mu", _after_punct, s)
    # Composite labeled arrows: pdfmath leaves the pieces of
    # \xrightarrow{\cong} as "-\to \sim =".  Recombine them.
    s = re.sub(r"-\s*\\to\s*\\sim\s*=", r"\\xrightarrow{\\cong}", s)
    # The same composite glyph is split when used as a relation: "\sim =".
    s = re.sub(r"\\sim\s*=", r"\\cong", s)
    # pdfmath sometimes places the first atom of a wide \sum lower limit
    # (e.g. i_1 in \sum_{i_1, ..., i_n >= 0}) before \sum, leaving the
    # subscript starting with a comma.  Pull that atom back inside.
    s = re.sub(
        r"([A-Za-z](?:_\{[^{}]+\}|_[A-Za-z0-9])?)\s*\\sum\\limits_\{,",
        r"\\sum\\limits_{\1,",
        s,
    )
    s = re.sub(
        r"=\s*_\{([^{}]+(?:\{[^{}]*\}[^{}]*)*)\}\s*\\sum\\limits_\{,",
        r"= \\sum\\limits_{\1,",
        s,
    )
    # pdfmath sometimes puts both lower limits of "\sum_{i=1}^m \sum_{j=1}^n"
    # under the first \sum and leaves the second \sum with no lower limit.
    s = re.sub(
        r"\\sum\\limits_\{([A-Za-z0-9]+\s*=\s*[A-Za-z0-9]+)\s*(?:\\mskip\s+-?[0-9.]+\s*mu\s*)?([A-Za-z0-9]+\s*=\s*[A-Za-z0-9]+)\}\s*\^\s*\{([^{}]+)\}\s*\\sum\\limits\s*\^\s*\{([^{}]+)\}",
        r"\\sum\\limits_{\1}^{\3} \\sum\\limits_{\2}^{\4}",
        s,
    )
    # \notin is drawn as a slash over the \in glyph.  pdfmath leaves the two
    # glyphs as the sequence "\in /"; restore the negated relation.  Only
    # compensate the measured relation-to-next-token gap when something
    # actually follows; a trailing "/" is just the symbol itself.
    _before_notin = s
    s = re.sub(
        r"\\in\s*/\s*",
        lambda m: (r"\notin\mkern-6.1mu "
                   if _before_notin[m.end():].strip() else r"\notin"),
        _before_notin)
    for ch, repl in (("\u0302", r"\hat{}"), ("\u0303", r"\tilde{}"),
                     ("\u0304", r"\bar{}"), ("\u0338", r"\not"),
                     ("\u221a", r"\surd")):
        s = s.replace(ch, repl)
    s = s.replace("\u27e6", r"\llbracket ").replace("\u27e7", r"\rrbracket ")
    # A 2-row \begin{smallmatrix} inside \left( ... \right) is slightly too
    # short for TeX to select CMEX10 delimiters, falling back to 12pt CMR12
    # parens (1.9pt narrower).  \bigl( / \bigr) selects the exact CMEX10 glyph.
    s = re.sub(
        r"\\left\(\s*(\\begin\{smallmatrix\}.*?\\end\{smallmatrix\})\s*\\right\)",
        r"\\bigl(\1\\bigr)",
        s,
        flags=re.DOTALL,
    )
    # Unwrap braced norm bars like "{\vert \alpha \vert}^{2}" -> "\vert \alpha \vert^{2}"
    # so the superscript sits at the natural bar height rather than 0.9pt higher.
    s = re.sub(
        r"\{\s*(\\(?:vert|lvert|\|)\s*(?:[^{}]|\{[^{}]*\})*?\s*\\(?:vert|rvert|\|))\s*\}\s*([_^])",
        r"\1\2",
        s,
    )
    # CJK inside \mathrm{...} selects Latin Modern and renders \uffff under XeTeX;
    # switch to \text{...} so xeCJK/ctex renders the CJK font cleanly.
    s = re.sub(r"\\mathrm\{([^}]*[\u4e00-\u9fff][^}]*)\}", r"\\text{\1}", s)
    for u_ch, cmd in (
        ("∉", r"\notin"), ("≠", r"\neq"), ("⟶", r"\longrightarrow"),
        ("↦", r"\mapsto"), ("∣", r"\mid"), ("∶", ":"), ("⋯", r"\cdots"),
        ("…", r"\ldots"), ("−", "-"), ("′", r"\prime"), ("∈", r"\in"),
        ("⩽", r"\leqslant"), ("⩾", r"\geqslant"), ("∤", r"\nmid"),
    ):
        s = s.replace(r"\mathrm{" + u_ch + "}", cmd)
    return s


def row_to_latex(row, body_size: float, *, with_spaces: bool = True) -> str:
    """One visual line -> ordinary LaTeX with math and font style groups."""
    items = list(row.items)
    if not items:
        return ""
    sizes = [float(i.size) for i in items if not isinstance(i, Region) and i.size]
    size_ref = sorted(sizes)[len(sizes) // 2] if sizes else body_size
    space_threshold = max(1.2, 0.14 * size_ref)

    out: list[str] = []
    current: Optional[tuple[str, float]] = None
    pending_space = False

    def open_group(style: str, size: float) -> None:
        nonlocal current
        decls = []
        if abs(size - body_size) > 0.03:
            decls.append(r"\fontsize{%.3f}{%.3f}\selectfont" % (size, size * 1.2))
        decl = DECL_BY_STYLE.get(style, "")
        if decl:
            decls.append(decl)
        out.append("{" + " ".join(decls) + (" " if decls else ""))
        current = (style, size)

    def close_group() -> None:
        nonlocal current
        if current is not None:
            out.append("}")
            current = None

    prev_end: Optional[float] = None
    prev_item: Any = None
    for it in items:
        x0, x1 = _item_edges(it)
        if (not with_spaces and prev_end is not None
                and (isinstance(it, Region) or isinstance(prev_item, Region))):
            inner_gap = x0 - prev_end
            if inner_gap > 0.005:
                # A formula box ends exactly at its measured bbox; keep the
                # measured little gap to an adjacent punctuation glyph.
                out.append(r"\kern%.3fpt" % inner_gap)
        large_gap = False
        if with_spaces and prev_end is not None and x0 - prev_end > space_threshold:
            gap = x0 - prev_end
            if gap > max(9.0, 0.75 * size_ref):
                large_gap = True
            else:
                pending_space = True
        if large_gap:
            # A structural gap (header/page number, tab stop, ...).  Do not let
            # TeX decide its size: keep the measured distance explicitly.
            close_group()
            pending_space = False
            out.append(r"\hspace*{%.3fpt}" % float(x0 - prev_end))

        if isinstance(it, Region):
            if pending_space:
                out.append(" ")
                pending_space = False
            latex = it.latex.strip()
            if not latex:
                # A visible, compilable placeholder; report carries details.
                latex = r"\text{[UNRESOLVED math region %d]}" % it.id
            if (it.page, it.id) not in KEEP_MSKIP_REGIONS:
                latex = normalise_math_latex(latex)
            else:
                latex = sanitize_math_unicode(latex)
            if with_spaces:
                out.append("$" + latex + "$")
            else:
                # In exact-layout chunks, let TeX stretch/shrink the formula's
                # own math glue to the formula's original measured width.
                # The paragraph-level justification is deliberately disabled,
                # so this is the only place where a formula's inter-atom
                # spacing can absorb the original line's stretch.
                prefix = (r"\displaystyle "
                          if (it.style == "display" or "displaystyle" in getattr(it, "flags", ()))
                          else "")
                if getattr(it, "source", "") in ("cases-reconstruction", "vector-rows-rebuilt"):
                    box = r"\hbox{$%s%s$}" % (prefix, latex)
                else:
                    box = (r"\hbox to %.3fpt{$%s%s$}" %
                           (float(it.x1 - it.x0), prefix, latex))
                # A recovered inline script sits on a different (lower)
                # baseline than the row baseline: lower it by the measured
                # reps_y - row.baseline difference.
                shift = float(getattr(it, "reps_y", row.baseline)) - float(row.baseline)
                if it.style == "inline" and 0.2 < abs(shift) < 4.0:
                    box = r"\raisebox{%.3fpt}{%s}" % (shift, box)
                out.append(box)
        else:
            style = _style_of_glyph(it)
            size = float(it.size)
            if current != (style, size):
                if pending_space:
                    # Use the preceding text font for the space (it is inside
                    # the still-open group), exactly as in a font switch.
                    out.append(" ")
                    pending_space = False
                close_group()
                open_group(style, size)
            elif pending_space:
                out.append(" ")
                pending_space = False
            out.append(latex_escape(it.unicode or ""))
        prev_end = x1
        prev_item = it
    close_group()
    # Collapse accidental double spaces but do not strip a meaningful leading
    # space; the emitter positions lines with \hspace*.
    return "".join(out).replace("  ", " ")


def split_chunks(items, size_ref: float):
    """Split a row into word/formula chunks at spacing-sized gaps."""
    threshold = max(1.2, 0.14 * size_ref)
    chunks: list[list[Any]] = []
    prev_end: Optional[float] = None
    for it in items:
        x0, x1 = _item_edges(it)
        if prev_end is None or x0 - prev_end > threshold or not chunks:
            chunks.append([it])
        else:
            chunks[-1].append(it)
        prev_end = x1
    return chunks


@dataclass
class LayoutMetrics:
    left: float
    text_width: float
    page_width: float
    page_height: float
    body_size: float
    baseline_skip: float = 14.0
    top_first_baseline: float = 12.0


@dataclass
class LayoutFit:
    """Per-page/per-row vertical adjustments found by the layout calibrator."""

    top_shift: list[float]
    gap_extra: list[list[float]]

    def clone(self) -> "LayoutFit":
        return LayoutFit(list(self.top_shift),
                         [list(x) for x in self.gap_extra])


def initial_fit(analyses: list[PageAnalysis], metrics: LayoutMetrics) -> LayoutFit:
    top: list[float] = []
    gaps: list[list[float]] = []
    for a in analyses:
        rows = [r for r in a.rows if r.items]
        if not rows:
            top.append(0.0); gaps.append([]); continue
        first_top = a.height - rows[0].baseline
        top.append(first_top - metrics.top_first_baseline - metrics.baseline_skip)
        g = [0.0] * len(rows)
        for i in range(1, len(rows)):
            g[i] = (rows[i - 1].baseline - rows[i].baseline) - metrics.baseline_skip
        gaps.append(g)
    return LayoutFit(top, gaps)


def infer_metrics(analyses: list[PageAnalysis]) -> LayoutMetrics:
    sizes: list[float] = []
    for a in analyses:
        for row in a.rows:
            for it in row.items:
                if not isinstance(it, Region) and it.size:
                    sizes.append(round(float(it.size), 2))
    # mode of glyph sizes = body size
    body = max(set(sizes), key=sizes.count) if sizes else 12.0

    lefts: list[float] = []
    rights: list[float] = []
    for a in analyses:
        for g in a.glyphs:
            lefts.append(float(g.x))
            rights.append(float(g.x + g.width))
    left = min(lefts) if lefts else 72.27
    right = max(rights) if rights else left + 460.0
    return LayoutMetrics(left=round(left, 3), text_width=round(right - left, 3),
                         page_width=round(analyses[0].width, 3) if analyses else 614.295,
                         page_height=round(analyses[0].height, 3) if analyses else 794.97,
                         body_size=body)


def render_document_latex(analyses: list[PageAnalysis], metrics: LayoutMetrics,
                          *, source_name: str = "",
                          fit: Optional[LayoutFit] = None,
                          probe: bool = False) -> str:
    """Emit a complete, compilable, layout-faithful LaTeX document."""
    m = metrics
    if fit is None:
        fit = initial_fit(analyses, m)
    lines: list[str] = []
    lines.append("% Generated deterministically by latexpdfrebuild.")
    lines.append("% Input is a LaTeX-generated PDF: " + source_name.replace("\n", " "))
    lines.append("% This is a layout-faithful reconstruction, not the original source.")
    lines.append(r"\documentclass[12pt]{article}")
    has_ot_math = any(
        getattr(g, "_is_ot_math", False)
        or any(h in (getattr(g.font, "base_name", "") or "").lower()
               for h in ("latinmodernmath", "xitsmath", "stixtwomath", "cambriamath", "asanamath", "libertinusmath"))
        for a in analyses for g in a.glyphs
    )
    has_cjk = any("\u4e00" <= ch <= "\u9fff"
                  for a in analyses for g in a.glyphs for ch in (g.unicode or ""))
    lines.append(r"\usepackage{amsmath,amssymb}")
    if has_ot_math:
        lines.append(r"\usepackage{unicode-math}")
    if has_cjk:
        lines.append(r"\usepackage[UTF8]{ctex}")
    if has_ot_math and has_cjk:
        lines.append(r"\setmathfont{Latin Modern Math}")
    if any(("\\llbracket" in r.latex or "\\rrbracket" in r.latex
            or "\u27e6" in r.latex or "\u27e7" in r.latex)
           for a in analyses for r in a.regions):
        lines.append(r"\usepackage{stmaryrd}")
    if any(r.style == "diagram" for a in analyses for r in a.regions):
        lines.append(r"\usepackage[all,cmtip]{xy}")
    # During calibration use a taller probe page so a high box cannot push its
    # last row to the next page before we have measured and corrected it.
    # calibrate.py subtracts the same padding from \pdflastypos.
    probe_pad = 300.0 if probe else 0.0
    probe_height = m.page_height + probe_pad
    lines.append(
        r"\usepackage[paperwidth=%.3fpt,paperheight=%.3fpt,left=%.3fpt,textwidth=%.3fpt,"
        r"top=0pt,textheight=%.3fpt,nohead,nofoot]{geometry}" %
        (m.page_width, probe_height, m.left, m.text_width, probe_height))
    lines.append(r"\pagestyle{empty}")
    lines.append(r"\parindent=0pt")
    lines.append(r"\parskip=0pt")
    if probe:
        lines.append(r"\newwrite\latexpdfrowpos")
        lines.append(r"\immediate\openout\latexpdfrowpos=\jobname.rowpos")
    lines.append(r"\begin{document}")
    lines.append(r"\fontsize{%.3f}{%.3f}\selectfont" % (m.body_size, m.baseline_skip))
    lines.append("")

    probe_index = 0
    for pi, a in enumerate(analyses):
        lines.append("% " + "=" * 20 + f" page {a.page} " + "=" * 20)
        rows = [r for r in a.rows if r.items]
        if not rows:
            lines.append(r"\newpage" if pi else "")
            continue
        if pi:
            lines.append(r"\newpage")
        # Place the first baseline at its measured distance from the page top.
        shift = fit.top_shift[pi]
        if abs(shift) > 0.005:
            lines.append(r"\vspace*{%.3fpt}" % shift)
        else:
            lines.append(r"\noindent")

        right_edge = m.left + m.text_width
        for i, row in enumerate(rows):
            diagram = next((it for it in row.items
                            if isinstance(it, Region) and it.style == "diagram"), None)
            if diagram is not None and len(row.items) == 1:
                # Place the diagram at its measured left edge rather than at
                # the line centre: original displays are not necessarily
                # centred in the text column (e.g. an equation with an
                # explicit indent/overlap).
                # Xy-pic adds a small left margin to its matrix box; the
                # measured glyph bbox starts ~3pt inside it.
                ind = diagram.bbox[0] - m.left - 3.0
                piece = (r"\noindent \hspace*{%.3fpt}$" % ind +
                         diagram.latex.strip() + "$")
                if i > 0:
                    extra = fit.gap_extra[pi][i]
                    if abs(extra) > 0.005:
                        lines.append(r"\vspace{%.3fpt}" % extra)
                marker = ""
                if probe:
                    marker = (r"\pdfsavepos\write\latexpdfrowpos{ROW %d \thepage\space\the\pdflastypos}"
                              % probe_index)
                    probe_index += 1
                lines.append(piece + marker + r"\par")
                continue
            # Exact horizontal layout: each word/formula chunk is its own
            # fixed-width box, abutting the next chunk at the originally
            # measured x coordinate.  This removes dependence on TeX's
            # justification stretch, which can differ slightly when a
            # reconstructed formula has a different natural width.
            sizes = [float(x.size) for x in row.items
                     if not isinstance(x, Region) and x.size]
            size_ref = sorted(sizes)[len(sizes) // 2] if sizes else m.body_size
            chunks = split_chunks(row.items, size_ref)
            ind = round(row.x0 - m.left, 3)
            hs = (r"\hspace*{%.3fpt}" % ind) if abs(ind) > 0.005 else ""
            boxes: list[str] = []
            for ci, ch in enumerate(chunks):
                chunk_x0 = _item_edges(ch[0])[0]
                next_x0 = _item_edges(chunks[ci + 1][0])[0] if ci + 1 < len(chunks) else right_edge
                width = next_x0 - chunk_x0
                if width < 0.01:
                    width = 0.01
                content = row_to_latex(type(row)(row.baseline, ch), m.body_size,
                                       with_spaces=False)
                boxes.append(r"\makebox[%.3fpt][l]{%s}" % (width, content))
            piece = r"\noindent " + hs + "".join(boxes)
            if i > 0:
                extra = fit.gap_extra[pi][i]
                if abs(extra) > 0.005:
                    lines.append(r"\vspace{%.3fpt}" % extra)
            marker = ""
            if probe:
                marker = (r"\pdfsavepos\write\latexpdfrowpos{ROW %d \thepage\space\the\pdflastypos}"
                          % probe_index)
                probe_index += 1
            lines.append(piece + marker + r"\par")
        lines.append("")

    lines.append(r"\end{document}")
    return "\n".join(lines) + "\n"
