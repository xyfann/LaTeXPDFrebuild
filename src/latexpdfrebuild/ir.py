"""Stage-1 provenance IR: glyph ownership, regions and visual rows.

This is deliberately *not* claiming to be the final semantic Document AST.
It is the provenance ledger the remaining layers build on:

  * every PDF glyph id has exactly one owner (text row, math region, unresolved);
  * every math region lists its glyphs, geometry, style and parser confidence;
  * every visual row records which glyph/region ids it contains.

The next layer (Document AST: sections, theorems, lists, MathNode trees) will
attach to these ids.  The conversion report already embeds the summary.
"""

from __future__ import annotations

from typing import Any

from .analyze import PageAnalysis, Region
from . import __version__

IR_SCHEMA = "latexpdfrebuild.ir/1"


def build_ir(analyses: list[PageAnalysis]) -> dict[str, Any]:
    """Build the provenance ledger and check the ownership invariants."""
    pages_out: list[dict[str, Any]] = []
    total_glyphs = 0
    total_math = 0
    total_text = 0
    total_unowned = 0
    duplicate_ids: list[dict[str, Any]] = []

    for a in analyses:
        owner: dict[str, dict[str, Any]] = {}
        dup: list[int] = []

        def claim(gid: int, who: dict[str, Any]) -> None:
            key = str(gid)
            if key in owner:
                dup.append(gid)
            else:
                owner[key] = who

        for row_i, row in enumerate(a.rows):
            for it in row.items:
                if isinstance(it, Region):
                    for gid in it.glyph_ids:
                        claim(gid, {"kind": "math", "region": it.id})
                else:
                    claim(it.id, {"kind": "text", "row": row_i})

        all_ids = [g.id for g in a.glyphs]
        unowned = [gid for gid in all_ids if str(gid) not in owner]
        if unowned:
            for gid in unowned:
                owner[str(gid)] = {"kind": "unowned"}
        if dup:
            duplicate_ids.append({"page": a.page, "glyph_ids": dup[:100]})

        n_math = sum(1 for v in owner.values() if v["kind"] == "math")
        n_text = sum(1 for v in owner.values() if v["kind"] == "text")
        total_glyphs += len(all_ids); total_math += n_math
        total_text += n_text; total_unowned += len(unowned)

        region_rows = [{
            "id": r.id, "style": r.style, "source": r.source,
            "bbox_pdf_top_left_pt": r.bbox_top_left(a.height, 72.0 / 72.27),
            "glyph_ids": list(r.glyph_ids),
            "confidence": round(r.confidence, 4),
            "unresolved": list(r.unresolved),
        } for r in a.regions]
        rows_out = [{
            "row": i, "baseline": round(float(row.baseline), 3),
            "glyph_ids": [it.id for it in row.items if not isinstance(it, Region)],
            "region_ids": [it.id for it in row.items if isinstance(it, Region)],
        } for i, row in enumerate(a.rows)]

        pages_out.append({
            "page": a.page,
            "width_tex_pt": round(a.width, 3), "height_tex_pt": round(a.height, 3),
            "glyphs_total": len(all_ids),
            "glyphs_math": n_math, "glyphs_text": n_text,
            "glyphs_unowned": len(unowned),
            "unowned_glyph_ids": unowned,
            "duplicate_assignments": dup,
            "owners": owner,
            "regions": region_rows,
            "rows": rows_out,
            "warnings": list(a.warnings),
        })

    return {
        "schema": IR_SCHEMA, "tool": "latexpdfrebuild", "version": __version__,
        "summary": {
            "pages": len(analyses), "glyphs_total": total_glyphs,
            "glyphs_math": total_math, "glyphs_text": total_text,
            "glyphs_unowned": total_unowned,
            "complete_ownership": total_unowned == 0 and not duplicate_ids,
            "duplicate_pages": [d["page"] for d in duplicate_ids],
        },
        "pages": pages_out,
    }


def ir_summary(ir: dict[str, Any]) -> dict[str, Any]:
    """Small copy for the report (full owner maps live in *.ir.json)."""
    return {
        "schema": ir["schema"],
        "summary": ir["summary"],
        "pages": [{"page": p["page"],
                   "glyphs_total": p["glyphs_total"],
                   "glyphs_math": p["glyphs_math"],
                   "glyphs_text": p["glyphs_text"],
                   "glyphs_unowned": p["glyphs_unowned"]}
                  for p in ir["pages"]],
    }
