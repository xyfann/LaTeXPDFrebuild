"""Recompile-and-compare verification for latexpdf2tex.

The oracle compares the original PDF and the rebuilt PDF glyph by glyph and
rule by rule.  It does not compare PDF bytes or metadata: an equivalent LaTeX
source is allowed to differ in those.  A page is "exact" only when the glyph
sequence and its geometry match within a small tolerance.
"""

from __future__ import annotations

import difflib
import unicodedata
from dataclasses import dataclass
from typing import Any, Optional

from pdfmath.extraction.pdfminer_backend import extract_pages

from .analyze import glyph_text


def _normalise_unicode(u: Optional[str]) -> str:
    if not u:
        return ""
    return unicodedata.normalize("NFKC", u)


@dataclass
class Token:
    text: str
    font: str
    size: float
    x: float
    y: float

    @classmethod
    def from_glyph(cls, g) -> "Token":
        return cls(text=_normalise_unicode(glyph_text(g)), font=g.font.base_name,
                   size=round(float(g.size), 2), x=float(g.x), y=float(g.y))

    def key(self) -> tuple[str, str, float]:
        return (self.text, self.font, self.size)

    def describe(self) -> str:
        return f"{self.text!r} {self.font} {self.size:.2f} @({self.x:.2f},{self.y:.2f})"


def _compare_tokens(a: list[Token], b: list[Token], tolerance: float) -> dict[str, Any]:
    """Align two token lists and compute geometry deltas on aligned glyphs."""
    mismatches: list[dict[str, Any]] = []
    max_dx = 0.0
    max_dy = 0.0
    matched = 0
    if len(a) == len(b) and all(x.key() == y.key() for x, y in zip(a, b)):
        for i, (x, y) in enumerate(zip(a, b)):
            dx = abs(x.x - y.x)
            dy = abs(x.y - y.y)
            max_dx = max(max_dx, dx); max_dy = max(max_dy, dy)
            matched += 1
            if dx > tolerance or dy > tolerance:
                if len(mismatches) < 5000:
                    mismatches.append({
                        "index": i, "kind": "shift", "original": x.describe(),
                        "rebuilt": y.describe(),
                        "dx_pt": round(dx, 4), "dy_pt": round(dy, 4)})
        same_identity = True
    else:
        same_identity = False
        # PDF content-stream order is not visually meaningful for a diagram's
        # labels: TeX may write the label before/after the arrowhead while the
        # glyphs sit at identical positions.  Try a position-sorted pairing
        # before declaring missing/extra glyphs.
        if len(a) == len(b):
            sa_sorted = sorted(a, key=lambda t: (-round(t.y, 2), round(t.x, 2), t.text, t.font))
            sb_sorted = sorted(b, key=lambda t: (-round(t.y, 2), round(t.x, 2), t.text, t.font))
            if all(x.key() == y.key() for x, y in zip(sa_sorted, sb_sorted)):
                a, b = sa_sorted, sb_sorted
                same_identity = True
                for i, (x, y) in enumerate(zip(a, b)):
                    dx = abs(x.x - y.x); dy = abs(x.y - y.y)
                    max_dx = max(max_dx, dx); max_dy = max(max_dy, dy)
                    matched += 1
                    if dx > tolerance or dy > tolerance:
                        if len(mismatches) < 5000:
                            mismatches.append({
                                "index": i, "kind": "shift", "original": x.describe(),
                                "rebuilt": y.describe(),
                                "dx_pt": round(dx, 4), "dy_pt": round(dy, 4)})
                return {
                    "same_token_sequence": True, "matched_glyphs": matched,
                    "original_glyphs": len(a), "rebuilt_glyphs": len(b),
                    "max_dx_pt": round(max_dx, 4), "max_dy_pt": round(max_dy, 4),
                    "max_offset_pt": round(max(max_dx, max_dy), 4),
                    "mismatch_count": len(mismatches), "mismatches": mismatches,
                }
        sa = [t.key() for t in a]
        sb = [t.key() for t in b]
        sm = difflib.SequenceMatcher(a=sa, b=sb, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                for i, j in zip(range(i1, i2), range(j1, j2)):
                    dx = abs(a[i].x - b[j].x); dy = abs(a[i].y - b[j].y)
                    max_dx = max(max_dx, dx); max_dy = max(max_dy, dy)
                    matched += 1
                    if dx > tolerance or dy > tolerance:
                        if len(mismatches) < 5000:
                            mismatches.append({
                                "index": i, "kind": "shift", "original": a[i].describe(),
                                "rebuilt": b[j].describe(),
                                "dx_pt": round(dx, 4), "dy_pt": round(dy, 4)})
            else:
                # Record unaligned groups.  Limit verbosity but keep coverage.
                for i in range(i1, min(i2, i1 + 12)):
                    if len(mismatches) < 5000:
                        mismatches.append({"index": i, "kind": "missing",
                                           "original": a[i].describe()})
                for j in range(j1, min(j2, j1 + 12)):
                    if len(mismatches) < 5000:
                        mismatches.append({"index": j, "kind": "extra",
                                           "rebuilt": b[j].describe()})
    return {
        "same_token_sequence": same_identity,
        "matched_glyphs": matched,
        "original_glyphs": len(a),
        "rebuilt_glyphs": len(b),
        "max_dx_pt": round(max_dx, 4),
        "max_dy_pt": round(max_dy, 4),
        "max_offset_pt": round(max(max_dx, max_dy), 4),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
    }


def _rule_list(page) -> list[tuple[float, float, float, float, float]]:
    out = []
    for r in page.rules:
        out.append((round(r.x0, 2), round(r.y0, 2), round(r.x1, 2),
                    round(r.y1, 2), round(r.thickness, 2)))
    return sorted(out)


def _rules_equal(a: list, b: list, tol: float = 0.25) -> tuple[bool, int]:
    if len(a) != len(b):
        return False, abs(len(a) - len(b))
    bad = 0
    for x, y in zip(a, b):
        if any(abs(u - v) > tol for u, v in zip(x, y)):
            bad += 1
    return bad == 0, bad


def compare_pdfs(original: str, rebuilt: str, *, tolerance: float = 0.35,
                 include_pixels: bool = False) -> dict[str, Any]:
    """Return a machine-readable roundtrip report."""
    try:
        orig_pages = list(extract_pages(original))
    except Exception as exc:
        return {"passed": False, "error": f"cannot extract original PDF: {exc}"}
    try:
        new_pages = list(extract_pages(rebuilt))
    except Exception as exc:
        return {"passed": False, "error": f"cannot extract rebuilt PDF: {exc}"}

    page_reports = []
    if len(orig_pages) != len(new_pages):
        return {"passed": False,
                "error": f"page count differs: original {len(orig_pages)} vs rebuilt {len(new_pages)}"}
    for i, (oa, ob) in enumerate(zip(orig_pages, new_pages), 1):
        dims_ok = (abs(oa.width - ob.width) <= 0.05 and abs(oa.height - ob.height) <= 0.05)
        ta = [Token.from_glyph(g) for g in oa.glyphs]
        tb = [Token.from_glyph(g) for g in ob.glyphs]
        comp = _compare_tokens(ta, tb, tolerance)
        ra = _rule_list(oa); rb = _rule_list(ob)
        rules_ok, rules_bad = _rules_equal(ra, rb, tol=tolerance)
        verdict = ("exact" if comp["same_token_sequence"] and comp["max_offset_pt"] <= tolerance
                   and rules_ok and dims_ok
                   else "different" if not comp["same_token_sequence"] or not rules_ok or not dims_ok
                   else "shifted")
        rep = {"page": i, "verdict": verdict, "dimensions_match": dims_ok,
               "rules_original": len(ra), "rules_rebuilt": len(rb),
               "rules_match": rules_ok, "rules_mismatch": rules_bad, **comp}
        page_reports.append(rep)

    passed = all(r["verdict"] == "exact" for r in page_reports)
    summary = {"pages": len(page_reports),
               "verdicts": {v: sum(1 for r in page_reports if r["verdict"] == v)
                            for v in ("exact", "shifted", "different")},
               "passed": passed, "tolerance_pt": tolerance}
    return {"passed": passed, "summary": summary, "pages": page_reports}


def compile_tex(tex_path: str, *, engine: Optional[str] = None,
                timeout: int = 240) -> dict[str, Any]:
    """Compile a .tex in place.  Returns paths and process details."""
    import re
    import shutil
    import subprocess
    from pathlib import Path

    tex = Path(tex_path).resolve()
    if engine is None:
        engine = "pdflatex"
    exe = shutil.which(engine)
    if exe is None:
        raise FileNotFoundError(
            f"TeX engine not found: {engine}. Install TeX Live and put {engine} on PATH.")
    proc = subprocess.run(
        [exe, "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", tex.name],
        cwd=str(tex.parent), capture_output=True, timeout=timeout)
    log = (proc.stdout or b"") + (proc.stderr or b"")
    log_text = log.decode("utf-8", errors="replace")
    (tex.with_suffix(".compile.log")).write_text(log_text, encoding="utf-8")
    pdf = tex.with_suffix(".pdf")
    result = {"engine": engine, "returncode": proc.returncode,
              "pdf": str(pdf) if pdf.exists() else None,
              "log": str(tex.with_suffix(".compile.log"))}
    if proc.returncode != 0:
        m = re.search(r"^.*?:\d+: (.*)$", log_text, re.MULTILINE)
        result["error"] = m.group(0).strip() if m else log_text[-2000:]
    return result
