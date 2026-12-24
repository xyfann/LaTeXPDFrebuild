"""Mutation-based self-calibration for verifier v2 (ATE golden-reference dies).

Builds small synthetic PDFs with controlled defects and checks that verifier
v2 routes each to its intended soft bin.  This catches false PASS blind spots
and accidental gate changes after code edits.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

import pymupdf as fitz

from .engine import verify_documents


def _render_pdf(path: Path, *, mutate: str | None = None) -> None:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)

    # Formula-like baseline with a superscript at x=100.
    page.insert_text((72, 100), "Result", fontname="tiro", fontsize=12)
    page.insert_text((120, 100), "x", fontname="tiit", fontsize=12)
    if mutate != "script_missing":
        y_sup = 107.0 if mutate == "script_sup_to_sub" else 94.0
        page.insert_text((128, y_sup), "2", fontname="tiit", fontsize=8.4)
    page.insert_text((140, 100), "+1", fontname="tiro", fontsize=12)

    # Bold theorem label.
    bold_font = "tiro" if mutate == "bold_removed" else "tibo"
    page.insert_text((72, 135), "Theorem", fontname=bold_font, fontsize=12)
    page.insert_text((145, 135), "statement.", fontname="tiro", fontsize=12)

    # Ordinary body sentence with unique-ish characters.
    word = "abcdef"
    if mutate == "missing_text":
        word = "abcef"
    elif mutate == "substituted_text":
        word = "Qbcdef"
    page.insert_text((72, 170), word, fontname="tiro", fontsize=12)
    page.insert_text((72, 200), "Second ordinary sentence here.", fontname="tiro", fontsize=12)

    if mutate != "dropped_image":
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 12, 12))
        pix.clear_with(180)
        page.insert_image(fitz.Rect(72, 230, 104, 262), pixmap=pix)

    doc.set_metadata({"producer": "pdfTeX-1.40.27", "creator": "LaTeX with hyperref"})
    doc.save(str(path))
    doc.close()


_CASES: list[tuple[str, str | None, str | None]] = [
    ("baseline", None, "H1"),  # expected hard bin H1 (any pass soft bin)
    ("missing_text", "missing_text", "B41"),
    ("substituted_text", "substituted_text", "B40"),
    ("bold_removed", "bold_removed", "B47"),
    ("script_sup_to_sub", "script_sup_to_sub", "B43"),
    ("dropped_image", "dropped_image", "B45"),
]


def run_selftest(*, keep_dir: str | None = None) -> dict[str, Any]:
    """Run golden/mutation self-test and return a structured result."""
    import tempfile as _tf

    tmp_obj = None
    if keep_dir is not None:
        root = Path(keep_dir)
        root.mkdir(parents=True, exist_ok=True)
    else:
        tmp_obj = _tf.TemporaryDirectory(prefix="verify-selftest-")
        root = Path(tmp_obj.name)

    cases_out: list[dict[str, Any]] = []
    try:
        for name, mut, expected in _CASES:
            p = root / f"{name}.pdf"
            _render_pdf(p, mutate=mut)
            if expected == "H1":
                r = verify_documents(p, p)
                ok = r["summary"]["passed"] and r["binning"]["hard_bin"] == "H1"
            else:
                orig = root / "baseline.pdf"
                overrides = {"spatial_script_hard_gate": True} if name == "script_sup_to_sub" else None
                r = verify_documents(orig, p, overrides=overrides)
                ok = r["binning"]["soft_bin"] == expected and r["binning"]["hard_bin"] == "H4"
            cases_out.append({
                "name": name,
                "expected": expected,
                "observed_hard_bin": r["binning"]["hard_bin"],
                "observed_soft_bin": r["binning"]["soft_bin"],
                "composite_score": r.get("scores", {}).get("composite"),
                "passed_expectation": ok,
            })
    finally:
        if tmp_obj is not None:
            tmp_obj.cleanup()

    detected = sum(1 for c in cases_out[1:] if c["passed_expectation"])
    all_ok = all(c["passed_expectation"] for c in cases_out)
    return {
        "schema": "latexpdfrebuild.selftest/1",
        "passed": all_ok,
        "golden_baseline_ok": cases_out[0]["passed_expectation"] if cases_out else False,
        "mutant_cases": len(cases_out) - 1,
        "mutants_detected_as_expected": detected,
        "mutation_detection_rate": round(detected / max(1, len(cases_out) - 1), 4),
        "cases": cases_out,
    }
