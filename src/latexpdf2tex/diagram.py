"""Small, deterministic Xy-pic diagram reconstruction.

Only diagrams whose main nodes are large (body-size) glyphs and whose arrows
are straight rules are handled here.  The common two-row triangle
(two top nodes, one centred bottom node) is reconstructed as an ``\\xymatrix``
with Xy-pic's Computer Modern tips (the XYCMAT/XYCMBT fonts).

If the geometry does not fit this pattern the caller leaves the region as an
unresolved math region; nothing is guessed silently.
"""

from __future__ import annotations

import unicodedata
from typing import Any, Optional

from pdfmath.extraction.model import PageExtract
from pdfmath.fonts.mathparams import Style
from pdfmath.latex.serializer import to_latex
from pdfmath.parse.driver import parse_region


def is_xy_glyph(g) -> bool:
    name = (g.font.base_name or "").upper()
    return "XY" in name and name.startswith("XY")


def _latex_for(glyphs, page) -> str:
    sub = PageExtract(page=page.page, width=page.width, height=page.height,
                      glyphs=list(glyphs), rules=[], warnings=[])
    try:
        _src, tree, _ctx = parse_region(sub, None, Style.TEXT)
        res = to_latex(tree)
        s = res.latex if hasattr(res, "latex") else str(res)
        return s.strip()
    except Exception:
        return ""


def _group_by_baseline(glyphs, tol: float = 1.0):
    rows: list[list[Any]] = []
    for g in sorted(glyphs, key=lambda g: -g.y):
        if rows and abs(g.y - rows[-1][0].y) <= tol:
            rows[-1].append(g)
        else:
            rows.append([g])
    return rows


def _split_x(glyphs, gap_threshold: float):
    out: list[list[Any]] = []
    for g in sorted(glyphs, key=lambda g: g.x):
        if out and g.x - max(h.x + h.width for h in out[-1]) <= gap_threshold:
            out[-1].append(g)
        else:
            out.append([g])
    return out


def _direction(dr: int, dc: int) -> str:
    s = ""
    if dr > 0:
        s += "d" * dr
    elif dr < 0:
        s += "u" * (-dr)
    if dc > 0:
        s += "r" * dc
    elif dc < 0:
        s += "l" * (-dc)
    return s


def build_diagram_latex(page: PageExtract, eq) -> Optional[str]:
    """Return an Xy-pic expression, or None when this is not a handled diagram."""
    ids = set(eq.glyph_ids)
    gs = [g for g in page.glyphs if g.id in ids]
    xy = [g for g in gs if is_xy_glyph(g)]
    if not xy:
        return None
    ordinary = [g for g in gs if not is_xy_glyph(g) and g.unicode and g.unicode.strip()]
    if not ordinary:
        return None
    max_size = max(g.size for g in ordinary)
    nodes_glyphs = [g for g in ordinary if g.size >= 0.85 * max_size]
    small_glyphs = [g for g in ordinary if g not in nodes_glyphs]
    if not nodes_glyphs:
        return None

    # nodes: split the large-glyph rows at horizontal gaps larger than 3/4 em
    rows = _group_by_baseline(nodes_glyphs)
    node_rows: list[list[dict[str, Any]]] = []
    for row in rows:
        groups = _split_x(row, gap_threshold=0.75 * max_size)
        nodes_row = []
        for grp in groups:
            late = _latex_for(grp, page)
            if not late:
                return None
            x0 = min(g.x for g in grp); x1 = max(g.x + g.width for g in grp)
            nodes_row.append({"glyphs": grp, "x": (x0 + x1) / 2.0,
                              "y": max(g.y for g in grp), "latex": late})
        node_rows.append(nodes_row)
    if len(node_rows) != 2:
        return None
    top, bot = node_rows
    if len(top) != 2 or len(bot) != 1:
        return None
    if not (top[0]["x"] < bot[0]["x"] < top[1]["x"]):
        return None

    nodes: list[dict[str, Any]] = [
        {**top[0], "row": 0, "col": 0},
        {**bot[0], "row": 1, "col": 1},
        {**top[1], "row": 0, "col": 2},
    ]
    nrows, ncols = 2, 3

    # arrows from the rules
    arrows: list[dict[str, Any]] = []
    for r in page.rules:
        cx, cy = r.bbox.cx, r.bbox.cy
        if not (eq.bbox.x0 - 2 <= cx <= eq.bbox.x1 + 2 and
                eq.bbox.y0 - 2 <= cy <= eq.bbox.y1 + 2):
            continue
        src = min(nodes, key=lambda n: abs(n["x"] - r.x0))
        dst = min(nodes, key=lambda n: abs(n["x"] - r.x1))
        if src is dst:
            continue
        dr = dst["row"] - src["row"]
        dc = dst["col"] - src["col"]
        if dr == 0 and dc == 0:
            continue
        arrows.append({"src": src, "dst": dst,
                       "dir": _direction(dr, dc),
                       "midx": (r.x0 + r.x1) / 2.0,
                       "midy": cy, "label": None, "side": None})
    if not arrows:
        return None

    # labels: group the remaining small glyphs spatially
    if small_glyphs:
        labels: list[list[Any]] = []
        for g in sorted(small_glyphs, key=lambda g: g.x):
            if (labels and g.x - max(h.x + h.width for h in labels[-1]) <= 0.8 * max_size
                    and abs(g.y - labels[-1][0].y) <= 0.9 * max_size):
                labels[-1].append(g)
            else:
                labels.append([g])
        for grp in labels:
            late = _latex_for(grp, page)
            if not late:
                continue
            lx = sum(g.x + g.width / 2.0 for g in grp) / len(grp)
            ly = max(g.y for g in grp)
            # nearest arrow by midpoint distance
            arrow = min(arrows, key=lambda a: (a["midx"] - lx) ** 2 + (a["midy"] - ly) ** 2)
            if arrow["label"] is None:
                arrow["label"] = late
                arrow["side"] = "sup" if ly > arrow["midy"] else "sub"

    # emit
    cell = {(n["row"], n["col"]): n["latex"] for n in nodes}
    for a in arrows:
        key = (a["src"]["row"], a["src"]["col"])
        cmd = r"\ar[%s]" % a["dir"]
        if a["label"]:
            if a["side"] == "sup":
                cmd += "^{%s}" % a["label"]
            else:
                cmd += "_{%s}" % a["label"]
        cell[key] = cell.get(key, "") + " " + cmd

    out_lines = [r"\xymatrix@C=25pt@R=25pt{"]
    for rr in range(nrows):
        parts = [cell.get((rr, cc), "") for cc in range(ncols)]
        line = " & ".join(parts)
        if rr < nrows - 1:
            line += r" \\"
        out_lines.append("  " + line)
    out_lines.append("}")
    return "\n".join(out_lines)

