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


def _text_latex_for(glyphs) -> Optional[str]:
    """Reconstruct a plain CMR/LMRoman word/phrase node as \\text{...}."""
    if not glyphs:
        return None
    ligatures = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl",
                 "\ufb03": "ffi", "\ufb04": "ffl"}
    out = ""
    prev = None
    for g in sorted(glyphs, key=lambda g: g.x):
        base = (g.font.base_name or "")
        if not base.startswith(("CMR", "LMRoman")):
            return None
        u = g.unicode or ""
        if not u or not all(ch.isalpha() or ch.isspace() for ch in u):
            return None
        if prev is not None and g.x - (prev.x + prev.width) > 0.14 * max(g.size, prev.size):
            out += " "
        out += ligatures.get(u, u)
        prev = g
    if len(out.strip()) < 2 or " " not in out.strip():
        return None
    return r"\text{" + out.strip() + "}"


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
    used_small_ids: set[int] = set()
    for row in rows:
        groups = _split_x(row, gap_threshold=0.75 * max_size)
        if len(groups) > 1 and small_glyphs:
            # A superscript between two base glyphs, as in S^{-1}R, bridges
            # what would otherwise look like two node groups.  Only attach a
            # small glyph that touches one end of the gap, not a mid-arrow
            # label (e.g. f over R -> R').
            merged: list[list[Any]] = []
            row_y = min(g.y for g in row)
            for grp in groups:
                if merged:
                    prev = merged[-1]
                    px1 = max(g.x + g.width for g in prev)
                    nx0 = min(g.x for g in grp)
                    bridge = []
                    if nx0 - px1 <= 2.2 * max_size:
                        cands = sorted(
                            (g for g in small_glyphs
                             if g.id not in used_small_ids
                             and px1 - 1.0 <= g.x <= nx0 + 1.0
                             and row_y - 0.45 * max_size <= g.y <= row_y + 1.0 * max_size),
                            key=lambda g: g.x,
                        )
                        if cands:
                            # Verify the small glyphs actually fill the gap
                            # (no wide empty arrow gap inside).
                            cur_end = px1
                            max_subgap = 0.0
                            for g in cands:
                                max_subgap = max(max_subgap, g.x - cur_end)
                                cur_end = max(cur_end, g.x + g.width)
                            max_subgap = max(max_subgap, nx0 - cur_end)
                            if max_subgap <= 0.6 * max_size:
                                bridge = cands
                    if bridge:
                        merged[-1] = sorted(prev + grp + bridge, key=lambda g: g.x)
                        used_small_ids.update(g.id for g in bridge)
                        continue
                merged.append(grp)
            groups = merged
        nodes_row = []
        for grp in groups:
            # Fold any attached sub/superscript (e.g. the prime in R'/\sigma(J)
            # or subscript 1 in H_1, N_1) directly into the node before parsing.
            if small_glyphs:
                attached_gs = [
                    g for g in small_glyphs
                    if g.id not in used_small_ids
                    and any(
                        max(0.0, g.x - (h.x + h.width), h.x - (g.x + g.width)) <= 0.35 * max_size
                        and max(0.0, g.y - (h.y + h.height), h.y - (g.y + g.height)) <= 0.35 * max_size
                        for h in grp
                    )
                ]
                if attached_gs:
                    grp = sorted(grp + attached_gs, key=lambda g: g.x)
                    used_small_ids.update(g.id for g in attached_gs)
            late = _text_latex_for(grp) or _latex_for(grp, page)
            if not late:
                return None
            x0 = min(g.x for g in grp); x1 = max(g.x + g.width for g in grp)
            nodes_row.append({"glyphs": grp, "x": (x0 + x1) / 2.0,
                              "y": max(g.y for g in grp), "latex": late,
                              "x0": x0, "x1": x1})
        node_rows.append(nodes_row)
    if used_small_ids:
        small_glyphs = [g for g in small_glyphs if g.id not in used_small_ids]
    if len(node_rows) != 2:
        return None
    top, bot = node_rows
    inverted = False
    if len(top) == 1 and len(bot) == 2:
        bot = sorted(bot, key=lambda n: n["x"])
        nodes: list[dict[str, Any]] = [
            {**top[0], "row": 0, "col": 1},
            {**bot[0], "row": 1, "col": 0},
            {**bot[1], "row": 1, "col": 2},
        ]
        nrows, ncols = 2, 3
        square = False
        inverted = True
    elif len(top) != 2:
        return None
    elif len(bot) == 1:
        # triangle (two top nodes, one centred bottom node)
        if not (top[0]["x"] < bot[0]["x"] < top[1]["x"]):
            return None
        nodes: list[dict[str, Any]] = [
            {**top[0], "row": 0, "col": 0},
            {**bot[0], "row": 1, "col": 1},
            {**top[1], "row": 0, "col": 2},
        ]
        nrows, ncols = 2, 3
        square = False
    elif len(bot) == 2:
        # 2x2 commutative square
        top = sorted(top, key=lambda n: n["x"])
        bot = sorted(bot, key=lambda n: n["x"])
        nodes = [
            {**top[0], "row": 0, "col": 0},
            {**top[1], "row": 0, "col": 1},
            {**bot[0], "row": 1, "col": 0},
            {**bot[1], "row": 1, "col": 1},
        ]
        nrows, ncols = 2, 2
        square = True
    else:
        return None

    # arrows from the rules
    arrows: list[dict[str, Any]] = []
    for r in page.rules:
        cx, cy = r.bbox.cx, r.bbox.cy
        if not (eq.bbox.x0 - 2 <= cx <= eq.bbox.x1 + 2 and
                eq.bbox.y0 - 2 <= cy <= eq.bbox.y1 + 2):
            continue
        if square:
            left, right = r.bbox.x0, r.bbox.x1
            is_horizontal = r.bbox.width >= r.bbox.height
            if is_horizontal:
                p0 = (left, cy); p1 = (right, cy)
            else:
                p0 = (cx, r.bbox.y0); p1 = (cx, r.bbox.y1)
            # Xy-pic's arrowhead glyph sits at the destination end.  Compare
            # both endpoints to every Xy glyph to find which end is the head.
            def _near_xy(pt):
                if not xy:
                    return float("inf")
                return min((g.x - pt[0]) ** 2 + (g.y - pt[1]) ** 2 for g in xy)
            d0, d1 = _near_xy(p0), _near_xy(p1)
            if min(d0, d1) > 100.0:
                # No nearby arrowhead (e.g. Xy draws this arrow without a
                # separate tip glyph): default to right/down-or-up layout
                # direction, i.e. the coordinate-increasing endpoint.
                p_dst, p_src = (p1, p0) if p1[0] >= p0[0] and p1[1] >= p0[1] else (p1, p0)
            elif d0 <= d1:
                p_dst, p_src = p0, p1
            else:
                p_dst, p_src = p1, p0
            src = min(nodes, key=lambda n: (n["x"] - p_src[0]) ** 2 + (n["y"] - p_src[1]) ** 2)
            dst = min(nodes, key=lambda n: (n["x"] - p_dst[0]) ** 2 + (n["y"] - p_dst[1]) ** 2)
        elif inverted:
            bottom_y = max(n["y"] for n in nodes if n["row"] == 1)
            top_y = max(n["y"] for n in nodes if n["row"] == 0)
            if abs(r.bbox.cy - bottom_y) < abs(r.bbox.cy - top_y):
                src = min(nodes, key=lambda n: abs(n["x"] - r.x0))
                dst = min(nodes, key=lambda n: abs(n["x"] - r.x1))
            else:
                near_xy = min(xy, key=lambda g: (g.x - r.bbox.cx) ** 2
                              + (g.y - r.bbox.cy) ** 2)
                dst = min(nodes, key=lambda n: (n["x"] - near_xy.x) ** 2
                          + (n["y"] - near_xy.y) ** 2)
                src = min((n for n in nodes if n["row"] == 0),
                          key=lambda n: (n["x"] - r.bbox.cx) ** 2 + (n["y"] - r.bbox.cy) ** 2)
        else:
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
        # Group by baseline *first*: a top-arrow label and a bottom-arrow
        # label can share the same x but are different rows.  Sorting only by
        # x split sigma from its combining bar into two labels.
        for srow in _group_by_baseline(small_glyphs, tol=0.9 * max_size):
            for g in sorted(srow, key=lambda g: g.x):
                if (labels and abs(g.y - labels[-1][0].y) <= 0.9 * max_size
                        and g.x - max(h.x + h.width for h in labels[-1])
                        <= 0.8 * max_size):
                    labels[-1].append(g)
                else:
                    labels.append([g])
        for grp in labels:
            late = _text_latex_for(grp) or _latex_for(grp, page)
            if not late:
                continue
            gx0 = min(g.x for g in grp); gx1 = max(g.x + g.width for g in grp)
            gy0 = min(g.y for g in grp); gy1 = max(g.y + g.height for g in grp)
            # A small script glyph immediately touching a node (e.g. the
            # prime in R') belongs to that node, not to an arrow label.
            attached = False
            for n in nodes:
                nx0, nx1 = n.get("x0", n["x"]), n.get("x1", n["x"])
                ng = n["glyphs"]
                ny0 = min(g.y for g in ng); ny1 = max(g.y + g.height for g in ng)
                if (max(0.0, gx0 - nx1, nx0 - gx1) <= 0.35 * max_size
                        and max(0.0, gy0 - ny1, ny0 - gy1) <= 0.35 * max_size):
                    n["latex"] += ("^{%s}" if gy1 > n["y"] else "_{%s}") % late
                    attached = True
                    break
            if attached:
                continue
            lx = sum(g.x + g.width / 2.0 for g in grp) / len(grp)
            ly = max(g.y for g in grp)
            # nearest arrow by midpoint distance
            arrow = min(arrows, key=lambda a: (a["midx"] - lx) ** 2 + (a["midy"] - ly) ** 2)
            if arrow["label"] is None:
                arrow["label"] = late
                # Xy-pic's ^/_ select the left/right side of the *directed*
                # arrow, not absolute above/below.  Use the cross product of
                # the arrow vector with the label offset from its midpoint.
                sx, sy = arrow["src"]["x"], arrow["src"]["y"]
                tx, ty = arrow["dst"]["x"], arrow["dst"]["y"]
                vx, vy = tx - sx, ty - sy
                wx, wy = lx - (sx + tx) / 2.0, ly - (sy + ty) / 2.0
                cross = vx * wy - vy * wx
                if abs(cross) > 0.5:
                    arrow["side"] = "sup" if cross > 0 else "sub"
                else:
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

    colsep = 25.0
    rowsep = 25.0
    out_lines = [r"\xymatrix@C=%.2fpt@R=%.2fpt{" % (colsep, rowsep)]
    for rr in range(nrows):
        parts = [cell.get((rr, cc), "") for cc in range(ncols)]
        line = " & ".join(parts)
        if rr < nrows - 1:
            line += r" \\"
        out_lines.append("  " + line)
    out_lines.append("}")
    return "\n".join(out_lines)
