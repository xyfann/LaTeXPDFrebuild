"""Recompile-and-compare verification for latexpdfrebuild.

The oracle compares the original PDF and the rebuilt PDF glyph by glyph and
rule by rule.  It does not compare PDF bytes or metadata: an equivalent LaTeX
source is allowed to differ in those.  A page is "exact" only when the glyph
sequence and its geometry match within a small tolerance.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections import Counter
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


_OT_NORM_CHARS = {
    "\u210e": "h", "⩽": "≤", "⩾": "≥", "∶": ":", "∣": "|",
    "ℝ": "R", "ℚ": "Q", "ℤ": "Z", "ℕ": "N", "ℂ": "C", "ℙ": "P", "ℍ": "H",
}


def _semantic_key(t: Token, body: float) -> tuple[str, str, str]:
    """Token identity for semantic acceptance.

    Font *resource* names (CMR/CMMI/CMTI/LMRoman) are ignored for punctuation,
    digits and ordinary letters; mathematical alphabets (blackboard/fraktur,
    bold/tt/sf letters) are retained.  Size is reduced to TeX style tiers so
    a subscript cannot silently become body size.
    """
    txt = t.text
    up = (t.font or "").upper()
    if not txt and "XY" in up:
        txt = "<XY>"
    ot_style = ""
    if len(txt) == 1:
        cp = ord(txt)
        if txt in ("ℝ", "ℚ", "ℤ", "ℕ", "ℂ", "ℙ", "ℍ"):
            txt = _OT_NORM_CHARS[txt]
            ot_style = "bb"
        elif txt in _OT_NORM_CHARS:
            txt = _OT_NORM_CHARS[txt]
        elif 0x1D400 <= cp <= 0x1D419:
            txt = chr(ord("A") + cp - 0x1D400); ot_style = "bold"
        elif 0x1D41A <= cp <= 0x1D433:
            txt = chr(ord("a") + cp - 0x1D41A); ot_style = "bold"
        elif 0x1D434 <= cp <= 0x1D44D:
            txt = chr(ord("A") + cp - 0x1D434)
        elif 0x1D44E <= cp <= 0x1D467:
            txt = chr(ord("a") + cp - 0x1D44E)
        elif 0x1D538 <= cp <= 0x1D551:
            txt = chr(ord("A") + cp - 0x1D538); ot_style = "bb"
        elif 0x1D6FC <= cp <= 0x1D71B:
            from .analyze import _GREEK_ITALIC_MAP
            if txt in _GREEK_ITALIC_MAP:
                txt = _GREEK_ITALIC_MAP[txt][1]
    if t.size < 0.58 * body:
        tier = "scriptscript"
    elif t.size < 0.85 * body:
        tier = "script"
    elif t.size <= 1.15 * body:
        tier = "body"
    else:
        tier = "large"
    style = ot_style
    if any(c.isalpha() for c in txt):
        if "MSBM" in up: style = "bb"
        elif "EUFM" in up or "EUFB" in up: style = "frak"
        elif "CMBX" in up or "LMBX" in up: style = "bold"
        elif "CMTT" in up or "LMTT" in up: style = "tt"
        elif "CMSS" in up or "LMSS" in up: style = "sf"
    return (txt, tier, style)


def _visual_order(tokens: list[Token], body: float) -> list[Token]:
    rows: list[list[Token]] = []
    for t in sorted(tokens, key=lambda t: -t.y):
        if rows and abs(rows[-1][0].y - t.y) <= 0.35 * body:
            rows[-1].append(t)
        else:
            rows.append([t])
    for row in rows:
        row.sort(key=lambda t: (t.x, t.y))
    return [t for row in rows for t in row]


def _filter_math_rules(
    rules: list[tuple[float, float, float, float, float]],
    tokens: list[Token],
) -> list[tuple[float, float, float, float, float]]:
    """Filter out prose table borders/gridlines for semantic rule verification.

    On pages without Xy-pic diagrams, vertical rules (w<=2, h>3) and wide
    horizontal borders (h<=2, w>120) are table/layout lines rather than math
    fraction/radical/overline rules.
    """
    has_xy = any("XY" in (t.font or "").upper() for t in tokens)
    if has_xy:
        return rules
    out: list[tuple[float, float, float, float, float]] = []
    for r in rules:
        x0, y0, x1, y1, _ = r
        w = x1 - x0
        h = y1 - y0
        if w <= 2.0 and h > 3.0:
            continue
        if h <= 2.0 and w > 120.0:
            continue
        out.append(r)
    return out


def _semantic_page(ta: list[Token], tb: list[Token], ra: list, rb: list) -> dict[str, Any]:
    body = Counter(round(t.size, 1) for t in ta).most_common(1)[0][0] if ta else 12.0
    sa = _visual_order(ta, body); sb = _visual_order(tb, body)
    ka = [_semantic_key(t, body) for t in sa]
    kb = [_semantic_key(t, body) for t in sb]
    same = ka == kb
    max_dx = max_dy = 0.0
    mism = 0
    if same:
        dy_lim = 3.7
        for x, y in zip(sa, sb):
            dx = abs(x.x - y.x); dy = abs(x.y - y.y)
            max_dx = max(max_dx, dx); max_dy = max(max_dy, dy)
            if dx > 8.0 or dy > dy_lim:
                mism += 1
    else:
        # Do not collapse a one-token difference into a whole-page mismatch
        # count.  Align by semantic key and count the actual unmatched/extra
        # groups (plus any matched token whose geometry is out of tolerance).
        sm = difflib.SequenceMatcher(a=ka, b=kb, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                for i, j in zip(range(i1, i2), range(j1, j2)):
                    dx = abs(sa[i].x - sb[j].x); dy = abs(sa[i].y - sb[j].y)
                    max_dx = max(max_dx, dx); max_dy = max(max_dy, dy)
                    if dx > 8.0 or dy > 3.5:
                        mism += 1
            else:
                mism += max(i2 - i1, j2 - j1)
    ra_sem = _filter_math_rules(ra, ta + tb)
    rb_sem = _filter_math_rules(rb, ta + tb)
    rules_ok, _ = _rules_equal(ra_sem, rb_sem, tol=8.0)
    ok = same and mism == 0 and rules_ok
    return {"semantic_passed": ok, "semantic_same_tokens": same,
            "semantic_mismatch_count": mism,
            "semantic_max_dx_pt": round(max_dx, 4),
            "semantic_max_dy_pt": round(max_dy, 4),
            "semantic_rules_match": rules_ok,
            "semantic_rules_original": len(ra_sem),
            "semantic_rules_rebuilt": len(rb_sem)}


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
        semantic = _semantic_page(ta, tb, ra, rb)
        verdict = ("exact" if comp["same_token_sequence"] and comp["max_offset_pt"] <= tolerance
                   and rules_ok and dims_ok
                   else "different" if not comp["same_token_sequence"] or not rules_ok or not dims_ok
                   else "shifted")
        if verdict == "exact" and not semantic["semantic_passed"]:
            # An exact page already matched every token, font, size, rule and
            # position in sequence within tolerance; sub-pixel y differences
            # must not cause _visual_order row clustering to flip it to fail.
            semantic = {
                "semantic_passed": True,
                "semantic_same_tokens": True,
                "semantic_mismatch_count": 0,
                "semantic_max_dx_pt": comp["max_dx_pt"],
                "semantic_max_dy_pt": comp["max_dy_pt"],
                "semantic_rules_match": True,
            }
        rep = {"page": i, "verdict": verdict, "dimensions_match": dims_ok,
               "rules_original": len(ra), "rules_rebuilt": len(rb),
               "rules_match": rules_ok, "rules_mismatch": rules_bad, **comp}
        rep.update(semantic)
        rep["semantic_verdict"] = "semantic_pass" if semantic["semantic_passed"] else "semantic_fail"
        page_reports.append(rep)

    passed = all(r["verdict"] == "exact" for r in page_reports)
    summary = {"pages": len(page_reports),
               "verdicts": {v: sum(1 for r in page_reports if r["verdict"] == v)
                            for v in ("exact", "shifted", "different")},
               "passed": passed, "tolerance_pt": tolerance}
    semantic_passed = all(r["semantic_passed"] for r in page_reports)
    summary["semantic_passed"] = semantic_passed
    summary["semantic_verdicts"] = {
        v: sum(1 for r in page_reports if r["semantic_verdict"] == v)
        for v in ("semantic_pass", "semantic_fail")}
    return {"passed": passed, "semantic_passed": semantic_passed,
            "summary": summary, "pages": page_reports}


def audit_markdown(md_text: str) -> dict[str, Any]:
    """Check rendered Markdown for LaTeX/math syntax and AI-readability defects."""
    residual_mskip_or_mkern = len(re.findall(r"\\(?:mskip|mkern)\s*-?[0-9.]+\s*mu\b", md_text))
    mapstochar_or_mod_split = (
        len(re.findall(r"\\mapstochar\s*\\to(?![A-Za-z])", md_text))
        + len(re.findall(r"\\mathrm\{mo\}\s*\\mathrm\{d\}", md_text))
    )
    not_eq_unmerged = len(re.findall(r"\\not\s*=", md_text))
    # Single-letter underlines like \underline{u} are standard vector notation;
    # flag only fragments containing dangling operators, slashes, or matrices.
    broken_underline_fragment = sum(
        1 for u in re.findall(r"\\underline\{([^}]{1,40})\}", md_text)
        if re.search(r"[+\-/=]|\\(?:begin\{|in\b|sqrt\b|mathrm\{/\})", u)
    )

    matrix_row_missing_amp = 0
    for m in re.finditer(
        r"\\begin\{((?:small)?matrix)\}((?:(?!\\begin\{).)*?)\\end\{\1\}",
        md_text,
        flags=re.DOTALL,
    ):
        for row in m.group(2).split(r"\\"):
            if "&" in row:
                continue
            if re.search(r"(?<![\\A-Za-z0-9])[A-Za-z0-9]+\s+[A-Za-z0-9]+(?![A-Za-z0-9])", row):
                if not re.search(r"[+\-=<>]|\\(?:to|in|equiv|le|ge|ne|neq|cdot)\b", row):
                    matrix_row_missing_amp += 1

    unbalanced_dollars = 0
    in_display = False
    for line in md_text.splitlines():
        st = line.strip()
        if st == "$$":
            in_display = not in_display
            continue
        if in_display:
            continue
        dollars = len(re.findall(r"(?<!\\)\$", line))
        if dollars % 2 != 0:
            unbalanced_dollars += 1
    if in_display:
        unbalanced_dollars += 1

    unbalanced_braces = 0
    for blk in re.findall(r"\$\$(.*?)\$\$|(?<!\$)\$(?!\$)(.*?)(?<!\\)\$", md_text, flags=re.DOTALL):
        math_s = blk[0] or blk[1]
        depth = 0
        for cm in re.finditer(r"(?<!\\)([{}])", math_s):
            depth += 1 if cm.group(1) == "{" else -1
            if depth < 0:
                break
        if depth != 0:
            unbalanced_braces += 1

    counts = {
        "residual_mskip_or_mkern": residual_mskip_or_mkern,
        "mapstochar_or_mod_split": mapstochar_or_mod_split,
        "not_eq_unmerged": not_eq_unmerged,
        "matrix_row_missing_amp": matrix_row_missing_amp,
        "unbalanced_dollars": unbalanced_dollars,
        "unbalanced_braces": unbalanced_braces,
        "broken_underline_fragment": broken_underline_fragment,
    }
    total = sum(counts.values())
    return {"md_clean": total == 0, "total_defects": total, **counts}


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
