"""Top-level orchestration: PDF in, LaTeX + Markdown + report out."""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any, Optional

import pymupdf as fitz
from pdfmath.extraction.pdfminer_backend import extract_pages

from . import __version__
from .analyze import PageAnalysis, analyze_page
from .calibrate import CalibrationError, calibrate_layout
from .emit import LayoutMetrics, initial_fit, infer_metrics, render_document_latex
from .markdown import render_markdown
from .verify import audit_markdown, compare_pdfs, compile_tex
from .ir import IR_SCHEMA, build_ir, ir_summary


class LaTeXPDFrebuildError(RuntimeError):
    """Base error for a conversion that cannot be completed honestly."""


LatexPdf2TexError = LaTeXPDFrebuildError


class NotLatexGeneratedError(LaTeXPDFrebuildError):
    """The input does not look like a LaTeX-generated born-digital PDF."""


class CompileFailed(LaTeXPDFrebuildError):
    pass


def _metadata(path: Path) -> dict[str, Any]:
    with fitz.open(path) as doc:
        md = dict(doc.metadata or {})
        return {
            "page_count": doc.page_count,
            "title": md.get("title", ""),
            "creator": md.get("creator", "") or "",
            "producer": md.get("producer", "") or "",
            "format": md.get("format", ""),
            "encrypted": bool(doc.is_encrypted),
            "page_sizes": [[round(p.rect.width, 3), round(p.rect.height, 3)]
                           for p in doc],
        }


def _is_latex_generated(meta: dict[str, Any]) -> tuple[bool, str]:
    producer = (meta.get("producer") or "").lower()
    creator = (meta.get("creator") or "").lower()
    marks = ("pdftex", "xetex", "luatex", "xdvipdfmx", "dvipdfmx", "dvips",
             "dvipdfm")
    if any(m in producer for m in marks):
        return True, "producer " + meta.get("producer", "")
    if "latex" in creator or "tex" in creator:
        return True, "creator " + meta.get("creator", "")
    return False, (f"producer={meta.get('producer')!r} creator={meta.get('creator')!r} "
                   "does not identify a TeX/LaTeX producer")


def engine_for(meta: dict[str, Any]) -> str:
    p = (meta.get("producer") or "").lower()
    if "xdvipdfmx" in p or "xetex" in p:
        return "xelatex"
    if "luatex" in p:
        return "lualatex"
    return "pdflatex"


def inspect_pdf(pdf: str | Path) -> dict[str, Any]:
    """Read-only summary.  Raises NotLatexGeneratedError for non-LaTeX PDFs."""
    path = Path(pdf)
    if not path.exists():
        raise FileNotFoundError(str(path))
    if path.suffix.lower() != ".pdf":
        raise NotLatexGeneratedError(f"not a PDF: {path.name}")
    md = _metadata(path)
    ok, evidence = _is_latex_generated(md)
    if not ok:
        raise NotLatexGeneratedError(
            "latexpdfrebuild only converts LaTeX-generated born-digital PDFs; " + evidence)
    return {"path": str(path), **md, "latex_evidence": evidence,
            "suggested_engine": engine_for(md)}


def analyze_document(pdf: str | Path) -> tuple[list[PageAnalysis], LayoutMetrics, dict[str, Any]]:
    path = Path(pdf)
    md = _metadata(path)
    ok, evidence = _is_latex_generated(md)
    if not ok:
        raise NotLatexGeneratedError(
            "latexpdfrebuild only converts LaTeX-generated born-digital PDFs; " + evidence)
    if md.get("encrypted"):
        raise LaTeXPDFrebuildError("encrypted PDFs are not supported")
    pages = list(extract_pages(str(path)))
    analyses = [analyze_page(p) for p in pages]
    _flag_vector_graphics(path, analyses)
    metrics = infer_metrics(analyses)
    return analyses, metrics, md


def _flag_vector_graphics(path: Path, analyses: list[PageAnalysis]) -> None:
    """Flag curved/filled vector art that the text+rule reconstructor ignores.

    Straight rules (fraction bars, table rules) and glyphs are modelled.  A
    TikZ/pgfplots picture, rounded node, curve, shading, ... is not: make that
    explicit in the report instead of silently omitting it.  (The roundtrip
    verifier would fail anyway; the warning makes the unresolved count honest.)
    """
    try:
        with fitz.open(path) as doc:
            for i, page in enumerate(doc):
                if i >= len(analyses):
                    break
                bad = []
                for d in page.get_drawings():
                    has_curve = any(it[0] == "c" for it in d.get("items", []))
                    if has_curve or d.get("fill") is not None:
                        bad.append(d)
                if not bad:
                    continue
                rect = fitz.Rect(bad[0]["rect"])
                for d in bad[1:]:
                    rect |= fitz.Rect(d["rect"])
                analyses[i].warnings.append(
                    "unsupported vector graphics: %d curved/filled path(s), bbox pdf "
                    "top-left pt=[%.1f, %.1f, %.1f, %.1f]; not represented in the "
                    "emitted LaTeX" %
                    (len(bad), rect.x0, rect.y0, rect.x1, rect.y1))
    except Exception:
        # The report will still carry the roundtrip failure; a possible
        # detection failure should not prevent that.
        pass


def _region_report(r, a: PageAnalysis) -> dict[str, Any]:
    return {
        "id": r.id, "style": r.style, "source": r.source,
        "bbox_pdf_top_left_pt": r.bbox_top_left(a.height, 72.0 / 72.27),
        "glyph_count": len(r.glyph_ids),
        "glyph_ids": list(r.glyph_ids),
        "confidence": round(r.confidence, 4),
        "structural_confidence": round(r.structural_confidence, 4),
        "spacing_confidence": round(r.spacing_confidence, 4),
        "latex": r.latex,
        "unknown_nodes": r.unknown_nodes,
        "unresolved": r.unresolved,
    }


def conversion_report(analyses: list[PageAnalysis], metrics: LayoutMetrics,
                      md: dict[str, Any], input_path: Path) -> dict[str, Any]:
    pages = []
    total_regions = 0
    total_glyphs = 0
    total_unresolved = 0
    total_low_conf = 0
    for a in analyses:
        total_regions += len(a.regions)
        n = len(a.glyphs)
        total_glyphs += n
        unres = sum(len(r.unresolved) for r in a.regions) + len(
            [w for w in a.warnings
             if "uncovered math-font" in w or "unsupported vector graphics" in w])
        total_unresolved += unres
        low_conf = sum(1 for r in a.regions if r.confidence < 0.5)
        total_low_conf += low_conf
        pages.append({
            "page": a.page,
            "width_tex_pt": round(a.width, 3), "height_tex_pt": round(a.height, 3),
            "glyphs": n,
            "glyphs_in_math": len(a.covered_glyph_ids),
            "rows": len(a.rows),
            "math_regions": len(a.regions),
            "math": [_region_report(r, a) for r in a.regions],
            "warnings": a.warnings,
            "unresolved_count": unres,
            "low_confidence_math_regions": low_conf,
        })
    return {
        "tool": "latexpdfrebuild", "version": __version__,
        "scope": "only LaTeX-generated born-digital PDFs; not a general PDF/OCR converter",
        "input": {"path": str(input_path), "page_count": md.get("page_count"),
                  "producer": md.get("producer"), "creator": md.get("creator")},
        "engine": engine_for(md),
        "summary": {"pages": len(analyses), "glyphs": total_glyphs,
                    "math_regions": total_regions,
                    "unresolved_findings": total_unresolved,
                    "low_confidence_math_regions": total_low_conf,
                    "glyphs_in_math": sum(len(a.covered_glyph_ids) for a in analyses)},
        "layout": {"left_tex_pt": metrics.left, "text_width_tex_pt": metrics.text_width,
                   "body_size_tex_pt": metrics.body_size},
        "pages": pages,
    }


def _region_error_map(verification: dict[str, Any],
                      report_pages: list[dict[str, Any]]) -> dict[tuple[int, Any], float]:
    """Maximum geometric residual per (page, math region id); 'TEXT' is prose."""
    out: dict[tuple[int, Any], float] = {}
    for pg in verification.get("pages", []):
        try:
            page_report = report_pages[pg["page"] - 1]
        except Exception:
            continue
        g2r: dict[int, Any] = {}
        for m in page_report.get("math", []):
            for gid in m.get("glyph_ids", []):
                g2r[gid] = m["id"]
        for mm in pg.get("mismatches", []):
            rid = g2r.get(mm.get("index"), "TEXT")
            val = max(float(mm.get("dx_pt", 0.0)), float(mm.get("dy_pt", 0.0)))
            key = (pg["page"], rid)
            out[key] = max(out.get(key, 0.0), val)
    return out


def convert_pdf(pdf: str | Path, outdir: str | Path, *,
                name: Optional[str] = None, do_compile: bool = True,
                do_verify: bool = True, tolerance: float = 1.75,
                engine: Optional[str] = None) -> dict[str, Any]:
    """Convert one LaTeX-generated PDF.

    Produces: ``<name>.tex``, ``<name>.md``, ``<name>.report.json`` and (when
    compiling) ``<name>.verify.pdf`` (the recompiled PDF).
    """
    t0 = time.time()
    src = Path(pdf).resolve()
    out = Path(outdir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    stem = name or src.stem
    tex_path = out / (stem + ".tex")
    md_path = out / (stem + ".md")
    report_path = out / (stem + ".report.json")

    analyses, metrics, md = analyze_document(src)
    eng = engine or engine_for(md)
    md_text = render_markdown(analyses, md, source_name=src.name,
                              body_size=metrics.body_size)
    md_path.write_text(md_text, encoding="utf-8")

    report = conversion_report(analyses, metrics, md, src)
    md_audit = audit_markdown(md_text)
    report["markdown_audit"] = md_audit
    report["summary"]["md_defects"] = md_audit["total_defects"]
    ir = build_ir(analyses)
    ir_path = out / (stem + ".ir.json")
    ir_path.write_text(json.dumps(ir, ensure_ascii=False), encoding="utf-8")
    report["ir"] = ir_summary(ir)
    report["ir"]["path"] = str(ir_path)
    report["outputs"] = {"tex": str(tex_path), "md": str(md_path),
                         "report": str(report_path), "ir": str(ir_path)}
    report["timing_seconds"] = {"analysis": round(time.time() - t0, 2)}

    if do_compile:
        verify_pdf = out / (stem + ".verify.pdf")
        from . import emit as emit_mod
        ms_keys = {(r.page, r.id) for a in analyses for r in a.regions
                   if "\\mskip" in r.latex}
        keep: set[tuple[int, Any]] = set()
        verifications: list[dict[str, Any]] = []
        kept_sets: list[set[tuple[int, Any]]] = []
        calibration: dict[str, Any] | None = None

        # Pass 1: drop pdfmath's explicit glue everywhere (it is usually
        # already implied by TeX's atom spacing).  If the roundtrip is not
        # clean, pass 2 keeps every such glue, and pass 3 keeps only the
        # regions for which that variant measured closer.  This is a
        # deterministic choice, not a guess.
        for attempt in range(3):
            emit_mod.KEEP_MSKIP_REGIONS.clear()
            emit_mod.KEEP_MSKIP_REGIONS.update(keep)
            kept_sets.append(set(keep))
            fit = None
            try:
                fit, calibration = calibrate_layout(
                    analyses, metrics, source_name=src.name, engine=eng)
            except CalibrationError as exc:
                calibration = {"converged": False, "error": str(exc)}
            if fit is None:
                fit = initial_fit(analyses, metrics)
            tex = render_document_latex(analyses, metrics, source_name=src.name, fit=fit)
            tex_path.write_text(tex, encoding="utf-8")
            compiled = compile_tex(str(tex_path), engine=eng)
            report["compile"] = {k: val for k, val in compiled.items()}
            report["outputs"]["rebuilt_pdf"] = compiled.get("pdf")
            if compiled["returncode"] != 0:
                report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
                raise CompileFailed(compiled.get("error", "TeX compilation failed"))
            rebuilt = Path(compiled["pdf"])
            if rebuilt.resolve() != verify_pdf.resolve():
                shutil.copyfile(rebuilt, verify_pdf)
            report["outputs"]["verify_pdf"] = str(verify_pdf)
            if not do_verify:
                break
            v = compare_pdfs(str(src), str(verify_pdf), tolerance=tolerance)
            verifications.append(v)
            if v.get("passed"):
                break
            if attempt == 0:
                if not ms_keys:
                    break
                keep = set(ms_keys)
                continue
            if attempt == 1:
                e0 = _region_error_map(verifications[0], report["pages"])
                e1 = _region_error_map(verifications[1], report["pages"])
                chosen = {k for k in ms_keys
                          if e1.get(k, 0.0) < e0.get(k, 0.0) - 0.05}
                if chosen == keep:
                    break
                keep = chosen
                continue
            break

        if calibration is not None:
            report["layout_calibration"] = calibration
        if do_verify and verifications:
            v = verifications[-1]
            report["verification"] = v
            report["summary"]["roundtrip_passed"] = bool(v.get("passed"))
            report["summary"]["semantic_passed"] = bool(v.get("semantic_passed"))
            report["summary"]["semantic_verdicts"] = (
                v.get("summary", {}).get("semantic_verdicts")
                if "summary" in v else None)
            report["summary"]["roundtrip_verdicts"] = (
                v.get("summary", {}).get("verdicts") if "summary" in v else None)
            report["summary"]["roundtrip_max_offset_pt"] = max(
                (float(pg.get("max_offset_pt", 0.0)) for pg in v.get("pages", [])),
                default=0.0)
            report["spacing_variants"] = {
                "attempts": len(verifications),
                "attempts_passed": [bool(x.get("passed")) for x in verifications],
                "final_keep_mskip_regions": [list(k) for k in sorted(keep, key=str)],
            }

    report["timing_seconds"]["total"] = round(time.time() - t0, 2)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    report["report_path"] = str(report_path)
    return report
