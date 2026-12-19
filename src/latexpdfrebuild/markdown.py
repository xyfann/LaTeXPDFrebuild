"""Readable Markdown emitter.

The layout rows are the same mathematical regions that feed the LaTeX
emitter.  Font/layout cues are turned into headings, bold theorem labels and
paragraphs; inline / display formulas stay real ``$...$`` / ``$$...$$``
LaTeX.  Nothing is translated or summarised.
"""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any, Optional

from pdfmath.fonts.mathparams import Style

from .analyze import PageAnalysis, Region, Row, _parse_and_build
from .emit import _item_edges, _style_of_glyph, normalise_math_latex, restore_matrix_ampersands, split_chunks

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
    s = re.sub(r"\\mathrm\{mo\}\s*\\mathrm\{d\}", r"\\bmod", s)
    s = re.sub(r"\\mathrm\{mod\}", r"\\bmod", s)
    s = re.sub(r"\\mathrm\{lo\}\s*\\mathrm\{calization\}", r"\\mathrm{localization}", s)
    s = re.sub(r"\\mathrm\{for\}\s*\\mathrm\{all\}", r"\\text{for all}", s)
    s = re.sub(r"(\\text(?:it)?\{[^}]*?[A-Za-z])\}(?=[A-Za-z\\])", r"\1 }", s)
    def _collapse_mathit_word(m: re.Match[str]) -> str:
        letters = re.findall(r"\\mathit\{([A-Za-z])\}", m.group(0))
        word = "".join(letters)
        mapped = _PROSE_WORDS_IN_MATH.get(word.lower())
        if mapped:
            return r"\text{" + mapped + "} "
        return m.group(0)
    s = re.sub(r"(?:\\mathit\{[A-Za-z]\}\s*){2,}", _collapse_mathit_word, s)
    # KaTeX compatibility replacements (ordinary symbols from stmaryrd / latexsym).
    s = re.sub(r"\\mathrm\{\s*\\llbracket\s*\}", r"[\\![", s)
    s = re.sub(r"\\mathrm\{\s*\\rrbracket\s*\}", r"]\\!]", s)
    s = re.sub(r"\\llbracket\b", r"[\\![", s)
    s = re.sub(r"\\rrbracket\b", r"]\\!]", s)
    s = re.sub(r"\\lhd\b", r"\\vartriangleleft", s)
    s = re.sub(r"\\rhd\b", r"\\vartriangleright", s)
    s = re.sub(r"\\lhook\s*\\to\b", r"\\hookrightarrow", s)
    s = s.replace(r"\text{\normalsize\textit{-}}", r"\text{-}")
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


_SENTENCE_END_RE = re.compile(r"[.。?!？！:：;；□■)）]$")
_EQ_TAG_RE = re.compile(r"^\(([0-9A-Za-z.]+)\)$")


def _is_display_row(row) -> Optional[Region]:
    if len(row.items) != 1:
        return None
    it = row.items[0]
    if isinstance(it, Region) and it.style in ("display", "diagram"):
        return it
    return None


def _is_display_with_tag(row, page_width: float) -> Optional[tuple[Region, str]]:
    d = _is_display_row(row)
    if d is not None:
        return d, ""
    if len(row.items) < 2 or not isinstance(row.items[0], Region):
        return None
    if row.items[0].style != "display":
        return None
    tail = row.items[1:]
    if any(isinstance(it, Region) for it in tail):
        return None
    tag_x0 = _item_edges(tail[0])[0]
    if tag_x0 < 0.62 * page_width:
        return None
    tag_s = "".join((it.unicode or "") for it in tail).strip()
    m = _EQ_TAG_RE.match(tag_s)
    if not m:
        return None
    return row.items[0], m.group(1)


def _is_tt_row(row) -> bool:
    if not row.items:
        return False
    return all(not isinstance(it, Region) and _style_of_glyph(it) == "tt" for it in row.items)


def _raw_tt_row(row, left: float) -> str:
    if not row.items:
        return ""
    ind_spaces = max(0, int(round((row.x0 - left) / 6.0)))
    out: list[str] = [" " * ind_spaces]
    prev_end: Optional[float] = None
    for it in row.items:
        x0, x1 = _item_edges(it)
        if prev_end is not None and x0 - prev_end > 2.0:
            n_sp = max(1, int(round((x0 - prev_end) / max(3.5, 0.5 * float(it.size or 10.0)))))
            out.append(" " * n_sp)
        out.append(it.unicode or "")
        prev_end = x1
    return "".join(out).rstrip()


def _is_cjk_glyph(g) -> bool:
    u = getattr(g, "unicode", None) or ""
    return any("\u4e00" <= ch <= "\u9fff" for ch in u)


def _parse_braced_arg(s: str, pos: int) -> tuple[str, int]:
    """Read one ``{...}`` argument (or single char) starting at ``pos``."""
    n = len(s)
    while pos < n and s[pos].isspace():
        pos += 1
    if pos >= n:
        return "", pos
    if s[pos] != "{":
        return s[pos], pos + 1
    depth = 0
    start = pos + 1
    i = pos
    while i < n:
        if s[i] == "{" and (i == 0 or s[i - 1] != "\\"):
            depth += 1
        elif s[i] == "}" and (i == 0 or s[i - 1] != "\\"):
            depth -= 1
            if depth == 0:
                return s[start:i].strip(), i + 1
        i += 1
    return s[start:].strip(), n


def _xymatrix_to_katex(latex: str) -> Optional[str]:
    """Convert simple 2x2 or triangle \\xymatrix diagrams into native KaTeX.

    Returns ``\\begin{CD}...\\end{CD}`` for orthogonal grids and
    ``\\begin{array}{ccc}...\\end{array}`` for 3-node triangles, or ``None``
    if the diagram uses unsupported Xy-pic routing.
    """
    m = re.match(r"^\s*\\xymatrix(?:@[A-Za-z]+=[^\s{]+)*\s*\{(.*)\}\s*$", latex, flags=re.DOTALL)
    if not m:
        return None
    body = m.group(1).strip()
    raw_rows = [r.strip() for r in body.split(r"\\") if r.strip()]
    if not raw_rows:
        return None

    grid: list[list[str]] = []
    arrows: list[tuple[int, int, str, str, str]] = []  # (r, c, dir, side, label)
    for ri, rstr in enumerate(raw_rows):
        cells = [c.strip() for c in rstr.split("&")]
        row_nodes: list[str] = []
        for ci, cell in enumerate(cells):
            i = 0
            node_parts: list[str] = []
            while i < len(cell):
                if cell.startswith(r"\ar[", i):
                    end_br = cell.find("]", i + 4)
                    if end_br < 0:
                        return None
                    d = cell[i + 4:end_br].strip()
                    i = end_br + 1
                    side, lbl = "", ""
                    if i < len(cell) and cell[i] in ("^", "_"):
                        side = cell[i]
                        lbl, i = _parse_braced_arg(cell, i + 1)
                    arrows.append((ri, ci, d, side, lbl))
                else:
                    node_parts.append(cell[i])
                    i += 1
            row_nodes.append(" ".join("".join(node_parts).split()))
        grid.append(row_nodes)

    ncols = max(len(r) for r in grid)
    for r in grid:
        while len(r) < ncols:
            r.append("")
    dirs = {d for _, _, d, _, _ in arrows}

    # Orthogonal grid -> KaTeX AMScd \begin{CD}
    if dirs and dirs <= {"r", "l", "u", "d"}:
        cd_lines: list[str] = []
        for ri in range(len(grid)):
            row_toks: list[str] = []
            for ci in range(ncols):
                row_toks.append(grid[ri][ci] or " ")
                if ci + 1 < ncols:
                    ar_r = next((a for a in arrows if a[0] == ri and a[1] == ci and a[2] == "r"), None)
                    ar_l = next((a for a in arrows if a[0] == ri and a[1] == ci + 1 and a[2] == "l"), None)
                    if ar_r is not None:
                        lbl = ar_r[4]
                        row_toks.append(f"@>{{{lbl}}}>>" if lbl else "@>>>")
                    elif ar_l is not None:
                        lbl = ar_l[4]
                        row_toks.append(f"@<{{{lbl}}}<<" if lbl else "@<<<")
                    else:
                        row_toks.append("@.")
            cd_lines.append(" ".join(row_toks))
            if ri + 1 < len(grid):
                v_toks: list[str] = []
                for ci in range(ncols):
                    ar_d = next((a for a in arrows if a[0] == ri and a[1] == ci and a[2] == "d"), None)
                    ar_u = next((a for a in arrows if a[0] == ri + 1 and a[1] == ci and a[2] == "u"), None)
                    if ar_d is not None:
                        lbl, side = ar_d[4], ar_d[3]
                        if not lbl:
                            v_toks.append("@VVV")
                        elif side == "_":
                            v_toks.append(f"@VV{{{lbl}}}V")
                        else:
                            v_toks.append(f"@V{{{lbl}}}VV")
                    elif ar_u is not None:
                        lbl, side = ar_u[4], ar_u[3]
                        if not lbl:
                            v_toks.append("@AAA")
                        elif side == "^":
                            v_toks.append(f"@AA{{{lbl}}}A")
                        else:
                            v_toks.append(f"@A{{{lbl}}}AA")
                    else:
                        v_toks.append("@.")
                cd_lines.append(" ".join(v_toks))
        return "\\begin{CD}\n" + " \\\\\n".join(cd_lines) + "\n\\end{CD}"

    # 3-node triangles (2 rows x 3 cols) -> KaTeX \begin{array}{ccc}
    if len(grid) == 2 and ncols == 3:
        if grid[0][0] and grid[0][2] and grid[1][1] and not grid[0][1]:
            top = next((a for a in arrows if a[0] == 0 and a[1] == 0 and a[2] == "rr"), None)
            dl = next((a for a in arrows if a[0] == 0 and a[1] == 0 and a[2] == "dr"), None)
            ur = next((a for a in arrows if a[0] == 1 and a[1] == 1 and a[2] == "ur"), None)
            top_s = f"\\xrightarrow{{\\;\\;{top[4]}\\;\\;}}" if (top and top[4]) else r"\longrightarrow"
            dl_s = f"{{}}_{{{dl[4]}}}\\!\\searrow" if (dl and dl[4]) else r"\searrow"
            ur_s = f"\\nearrow^{{{ur[4]}}}" if (ur and ur[4]) else r"\nearrow"
            return (
                "\\begin{array}{ccc}\n"
                f"{grid[0][0]} & {top_s} & {grid[0][2]} \\\\\n"
                f"& {dl_s} \\quad {ur_s} & \\\\\n"
                f"& {grid[1][1]} &\n"
                "\\end{array}"
            )
        if grid[0][1] and grid[1][0] and grid[1][2] and not grid[0][0]:
            dl = next((a for a in arrows if a[0] == 0 and a[1] == 1 and a[2] == "dl"), None)
            dr = next((a for a in arrows if a[0] == 0 and a[1] == 1 and a[2] == "dr"), None)
            bot = next((a for a in arrows if a[0] == 1 and a[1] == 0 and a[2] == "rr"), None)
            dl_s = f"{{}}_{{{dl[4]}}}\\!\\swarrow" if (dl and dl[4]) else r"\swarrow"
            dr_s = f"\\searrow^{{{dr[4]}}}" if (dr and dr[4]) else r"\searrow"
            bot_s = f"\\xrightarrow{{\\;\\;{bot[4]}\\;\\;}}" if (bot and bot[4]) else r"\longrightarrow"
            return (
                "\\begin{array}{ccc}\n"
                f"& {grid[0][1]} & \\\\\n"
                f"& {dl_s} \\quad {dr_s} & \\\\\n"
                f"{grid[1][0]} & {bot_s} & {grid[1][2]}\n"
                "\\end{array}"
            )
    return None


def _render_glyph_slice_md(a: PageAnalysis, gs: list[Any], body_size: float) -> str:
    """Render a slice of glyphs (split from a table-spanning region) as MD."""
    if not gs:
        return ""
    gs_sorted = sorted(gs, key=lambda g: g.x)
    parts: list[str] = []
    cur_math: list[Any] = []
    cur_cjk: list[Any] = []
    page_proxy = SimpleNamespace(page=a.page, width=a.width, height=a.height, rules=a.rules, glyphs=a.glyphs, warnings=[])

    def _flush_m() -> None:
        if not cur_math:
            return
        ub_x0 = min(g.x for g in cur_math)
        ub_x1 = max(g.x + g.width for g in cur_math)
        ub_y0 = min(g.y for g in cur_math)
        ub_y1 = max(g.y + g.height for g in cur_math)
        rs = [ru for ru in a.rules
              if ub_x0 - 0.5 <= ru.bbox.cx <= ub_x1 + 0.5
              and ub_y0 - 2.0 <= ru.bbox.cy <= ub_y1 + 2.0]
        late, _, _, _, _, _ = _parse_and_build(page_proxy, cur_math, rs, Style.TEXT)
        if late:
            parts.append("$" + markdown_math(late) + "$")
        else:
            parts.append("".join(_md_escape(g.unicode or "") for g in cur_math))
        cur_math.clear()

    def _flush_cjk() -> None:
        if not cur_cjk:
            return
        parts.append("".join(_md_escape(g.unicode or "") for g in cur_cjk))
        cur_cjk.clear()

    for g in gs_sorted:
        if _is_cjk_glyph(g):
            _flush_m()
            cur_cjk.append(g)
        else:
            _flush_cjk()
            cur_math.append(g)
    _flush_m()
    _flush_cjk()
    return " ".join(p for p in parts if p).strip()


def _detect_table_blocks(a: PageAnalysis, body_rows: list[Row], body_size: float) -> dict[int, tuple[int, list[str]]]:
    """Map starting row index -> (end_index_excl, markdown_table_lines) using PDF grid rules."""
    if any(r.style == "diagram" for r in a.regions):
        return {}
    v_rules = [ru for ru in a.rules if ru.x1 - ru.x0 <= 2.0 and ru.y1 - ru.y0 > 3.0]
    if not v_rules:
        return _detect_booktabs_tables(a, body_rows, body_size)
    # Cluster vertical rule segments sharing the same x into column borders.
    clusters: list[list[Any]] = []
    for ru in sorted(v_rules, key=lambda r: (0.5 * (r.x0 + r.x1), -r.y1)):
        cx = 0.5 * (ru.x0 + ru.x1)
        hit = next((c for c in clusters if abs(c[0] - cx) <= 2.5), None)
        if hit is not None:
            hit[1] = min(hit[1], ru.y0)
            hit[2] = max(hit[2], ru.y1)
            hit[3] += 1
        else:
            clusters.append([cx, ru.y0, ru.y1, 1])
    # Keep vertical lines spanning multiple rows (or repeated segments >= 2).
    cols_v = [c for c in clusters if c[3] >= 2 or (c[2] - c[1]) >= 2.2 * body_size]
    if not cols_v:
        return {}
    ty0 = min(c[1] for c in cols_v) - 6.0
    ty1 = max(c[2] for c in cols_v) + 6.0
    row_idxs = [idx for idx, r in enumerate(body_rows)
                if ty0 <= r.baseline <= ty1 and r.items]
    if len(row_idxs) < 2:
        return {}
    # Keep contiguous run of rows inside the table y-span.
    runs: list[list[int]] = []
    for idx in row_idxs:
        if runs and idx == runs[-1][-1] + 1:
            runs[-1].append(idx)
        else:
            runs.append([idx])
    main_run = max(runs, key=len)
    if len(main_run) < 2:
        return {}
    min_rx = min(body_rows[i].x0 for i in main_run)
    max_rx = max(body_rows[i].x1 for i in main_run)
    div_xs = sorted(c[0] for c in cols_v if min_rx + 3.0 < c[0] < max_rx - 3.0)
    if not div_xs:
        return {}

    glyph_by_id = {g.id: g for g in a.glyphs}
    n_cols = len(div_xs) + 1

    def _col_of_x(x: float) -> int:
        for ci, dx in enumerate(div_xs):
            if x < dx:
                return ci
        return len(div_xs)

    md_rows: list[list[str]] = []
    for idx in main_run:
        row = body_rows[idx]
        cells: list[list[Any]] = [[] for _ in range(n_cols)]
        split_cells: list[list[Any]] = [[] for _ in range(n_cols)]
        for it in row.items:
            ix0, ix1 = _item_edges(it)
            if isinstance(it, Region) and any(ix0 + 1.0 < dx < ix1 - 1.0 for dx in div_xs):
                for gid in it.glyph_ids:
                    g = glyph_by_id.get(gid)
                    if g is not None:
                        split_cells[_col_of_x(g.x + 0.5 * g.width)].append(g)
            else:
                cells[_col_of_x(0.5 * (ix0 + ix1))].append(it)
        row_texts: list[str] = []
        for ci in range(n_cols):
            t1 = _md_row(Row(row.baseline, cells[ci]), body_size) if cells[ci] else ""
            t2 = _render_glyph_slice_md(a, split_cells[ci], body_size) if split_cells[ci] else ""
            cell_s = " ".join(x for x in (t1, t2) if x).replace("|", r"\|").strip()
            row_texts.append(cell_s)
        md_rows.append(row_texts)

    # Drop empty outer columns if a border rule was slightly inset.
    active_cols = [ci for ci in range(n_cols) if any(r[ci] for r in md_rows)]
    if len(active_cols) < 2:
        return _detect_booktabs_tables(a, body_rows, body_size)
    tbl_lines = [
        "| " + " | ".join(md_rows[0][ci] for ci in active_cols) + " |",
        "| " + " | ".join("---" for _ in active_cols) + " |",
    ]
    for r in md_rows[1:]:
        tbl_lines.append("| " + " | ".join(r[ci] for ci in active_cols) + " |")
    return {main_run[0]: (main_run[-1] + 1, tbl_lines)}


def _detect_booktabs_tables(a: PageAnalysis, body_rows: list[Row], body_size: float) -> dict[int, tuple[int, list[str]]]:
    """Detect borderless three-line (booktabs) tables framed by wide horizontal rules."""
    h_rules = [ru for ru in a.rules if ru.y1 - ru.y0 <= 2.5 and ru.x1 - ru.x0 > 60.0]
    if len(h_rules) < 2:
        return {}
    h_rules_s = sorted(h_rules, key=lambda r: -r.y0)
    # Group wide rules sharing nearly the same horizontal [x0, x1] span.
    groups: list[list[Any]] = []
    for ru in h_rules_s:
        hit = next((g for g in groups if abs(g[0].x0 - ru.x0) <= 15.0 and abs(g[0].x1 - ru.x1) <= 15.0), None)
        if hit is not None:
            hit.append(ru)
        else:
            groups.append([ru])
    out: dict[int, tuple[int, list[str]]] = {}
    for grp in groups:
        if len(grp) < 2:
            continue
        ty1 = max(r.y1 for r in grp)
        ty0 = min(r.y0 for r in grp)
        tx0 = min(r.x0 for r in grp) - 8.0
        tx1 = max(r.x1 for r in grp) + 8.0
        if ty1 - ty0 < 2.0 * body_size:
            continue
        r_idxs = [i for i, r in enumerate(body_rows)
                  if ty0 <= r.baseline <= ty1 and r.items and r.x0 >= tx0 and r.x1 <= tx1]
        if len(r_idxs) < 2:
            continue
        # Keep contiguous rows.
        runs: list[list[int]] = []
        for i in r_idxs:
            if runs and i == runs[-1][-1] + 1:
                runs[-1].append(i)
            else:
                runs.append([i])
        main_run = max(runs, key=len)
        if len(main_run) < 2:
            continue
        # Find column dividers from shared horizontal gaps >= 1.1*body_size across row chunks.
        row_spans: list[list[tuple[float, float]]] = []
        for idx in main_run:
            chunks = split_chunks(body_rows[idx].items, body_size)
            merged: list[list[float]] = []
            for ch in chunks:
                cx0 = _item_edges(ch[0])[0]
                cx1 = _item_edges(ch[-1])[1]
                if merged and cx0 - merged[-1][1] < 1.1 * body_size:
                    merged[-1][1] = max(merged[-1][1], cx1)
                else:
                    merged.append([cx0, cx1])
            row_spans.append([(s[0], s[1]) for s in merged])
        if max(len(sp) for sp in row_spans) < 2:
            continue
        # Collect candidate divider midpoints from gaps in multi-chunk rows that do
        # not bisect any span in >= 80% of rows.
        cand_xs: list[float] = []
        for sp in row_spans:
            for k in range(len(sp) - 1):
                cand_xs.append(0.5 * (sp[k][1] + sp[k + 1][0]))
        cand_xs.sort()
        div_xs: list[float] = []
        for x in cand_xs:
            if div_xs and abs(x - div_xs[-1]) < 1.5 * body_size:
                continue
            cuts = sum(1 for sp in row_spans if any(a + 1.0 < x < b - 1.0 for a, b in sp))
            if cuts == 0:
                div_xs.append(x)
        if not div_xs:
            continue
        n_cols = len(div_xs) + 1

        def _col_of(x: float) -> int:
            for ci, dx in enumerate(div_xs):
                if x < dx:
                    return ci
            return len(div_xs)

        md_rows: list[list[str]] = []
        for idx in main_run:
            row = body_rows[idx]
            cells: list[list[Any]] = [[] for _ in range(n_cols)]
            for it in row.items:
                ix0, ix1 = _item_edges(it)
                cells[_col_of(0.5 * (ix0 + ix1))].append(it)
            md_rows.append([
                (_md_row(Row(row.baseline, cells[ci]), body_size).replace("|", r"\|").strip()
                 if cells[ci] else "")
                for ci in range(n_cols)
            ])
        active_cols = [ci for ci in range(n_cols) if any(r[ci] for r in md_rows)]
        if len(active_cols) < 2:
            continue
        tbl_lines = [
            "| " + " | ".join(md_rows[0][ci] for ci in active_cols) + " |",
            "| " + " | ".join("---" for _ in active_cols) + " |",
        ]
        for r in md_rows[1:]:
            tbl_lines.append("| " + " | ".join(r[ci] for ci in active_cols) + " |")
        out[main_run[0]] = (main_run[-1] + 1, tbl_lines)
    return out


def render_markdown(analyses: list[PageAnalysis], md_meta: dict[str, Any],
                    *, source_name: str = "", body_size: float = 12.0) -> str:
    blocks: list[str] = []
    note = (
        "> Reconstructed deterministically from a LaTeX-generated PDF "
        "(`%s`) by latexpdfrebuild. Only LaTeX-generated born-digital PDFs are "
        "supported; this is not an OCR converter for arbitrary PDFs."
    ) % (source_name.replace("`", "").replace("\n", " "))
    blocks.append(note)

    left = 72.27
    if analyses and analyses[0].glyphs:
        left = min(float(g.x) for g in analyses[0].glyphs)

    buf = ""
    title_done = False
    prev_page_last: Optional[Row] = None

    def flush() -> None:
        nonlocal buf
        if buf.strip():
            blocks.append(buf.strip())
        buf = ""

    for a in analyses:
        rows = [r for r in a.rows if r.items]
        body = []
        for r in rows:
            top = a.height - r.baseline
            plain0 = _plain_row(r).strip()
            if top < 45 or (a.page > 1 and (top < 62 or (top < 90 and re.match(r"^(?:LECTURE\s+\d+\b|CHAPTER\s+\d+\b|\d+)$", plain0, re.I)))):
                continue  # running header
            if r.baseline < 62 or (r.baseline < 90 and plain0.isdigit() and len(plain0) <= 4):
                continue  # page number
            body.append(r)

        tables = _detect_table_blocks(a, body, body_size)
        prev = None
        first_body = True
        idx = 0

        while idx < len(body):
            if idx in tables:
                end_idx, tbl_lines = tables[idx]
                flush()
                prev = None
                blocks.append("\n".join(tbl_lines))
                first_body = False
                idx = end_idx
                continue

            # Consecutive pure monospace rows (>=2) -> fenced code block.
            if _is_tt_row(body[idx]) and idx + 1 < len(body) and _is_tt_row(body[idx + 1]):
                flush()
                prev = None
                code_lines: list[str] = []
                while idx < len(body) and _is_tt_row(body[idx]) and idx not in tables:
                    code_lines.append(_raw_tt_row(body[idx], left))
                    idx += 1
                blocks.append("```\n" + "\n".join(code_lines) + "\n```")
                first_body = False
                continue

            row = body[idx]
            idx += 1
            disp_tagged = _is_display_with_tag(row, a.width)
            if disp_tagged is not None:
                display, tag = disp_tagged
                flush()
                prev = None
                latex = markdown_math(display.latex)
                if tag:
                    latex = latex + r" \tag{" + tag + "}"
                if display.style == "diagram" or r"\xymatrix" in latex:
                    katex_diag = _xymatrix_to_katex(latex)
                    if katex_diag is not None:
                        blocks.append("$$\n" + katex_diag + "\n$$")
                    else:
                        pretty = re.sub(r"^(\\xymatrix[^{]*\{)\s*", r"\1\n  ", latex)
                        pretty = re.sub(r"\s*\\\\\s*", " \\\\\\\\\n  ", pretty)
                        pretty = re.sub(r"\s*\}\s*$", "\n}", pretty)
                        blocks.append("```latex\n" + pretty + "\n```")
                else:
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
                title_done = True
                continue
            # Merge a second wrapped line of the main page-1 title (all-caps or >=1.15*body_size).
            if (a.page == 1 and title_done and prev is None and blocks
                    and blocks[-1].startswith("# ") and not blocks[-1].startswith("## ")):
                row_sizes = [float(it.size) for it in row.items if not isinstance(it, Region) and getattr(it, "size", 0)]
                is_big_sub = bool(row_sizes) and max(row_sizes) >= 1.15 * body_size
                is_caps_cont = bool(plain) and not any(ch.islower() for ch in plain) and any(ch.isalpha() for ch in plain)
                if is_caps_cont or (is_big_sub and len(blocks) == 2):
                    blocks[-1] = blocks[-1] + " " + mdrow
                    first_body = False
                    continue
            title_done = False
            first_body = False

            if _is_section_row(row):
                flush()
                blocks.append("## " + mdrow)
                prev = None
                continue

            if mdrow.startswith("• "):
                mdrow = "- " + mdrow[2:].lstrip()
                bullet_start = True
            else:
                bullet_start = False

            m = THEOREM_RE.match(plain)
            prev_ind = (prev.x0 - left) if prev is not None else 0.0
            label_match = re.match(r"^\((?:\d+|[a-z])\)\s", mdrow) is not None
            indented_first_line = 8.0 < ind < 16.0 and prev_ind < 3.0
            dedent_from_list = prev_ind > ind + 10.0 and prev_ind > 12.0
            if prev is None and buf:
                # Across a PDF page break, continue mid-sentence unless buf clearly ended
                # or the new line opens a list/theorem/indented paragraph.
                buf_closed = bool(_SENTENCE_END_RE.search(buf.rstrip()))
                starts_new = (buf_closed or bool(m) or label_match or bullet_start
                              or ind > 8.0)
            else:
                starts_new = ((not buf) or gap > 16.0 or bool(m) or label_match
                              or bullet_start or indented_first_line or dedent_from_list)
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
                elif (buf.endswith("$") and not buf.endswith("$$")
                      and mdrow.startswith("$") and not mdrow.startswith("$$")):
                    buf = buf[:-1] + " " + mdrow[1:]
                else:
                    buf = buf + " " + mdrow
            prev = row

    flush()

    return "\n\n".join(blocks).rstrip() + "\n"
