"""Style-aware glyph tokens and reading-order streams for verifier v2.

The verifier v2 model deliberately ignores page layout, line breaks and font
family names.  A token is identified by its *content* (the base character,
with mathematical-alphabet styling folded into the style signature) and its
*style class* (weight, slant, family class, small caps, relative size tier).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from pdfmath.extraction.pdfminer_backend import extract_pages

from ..analyze import glyph_text, normalise_lm_unicodes

# ---------------------------------------------------------------------------
# Style classification
# ---------------------------------------------------------------------------

# Unicode mathematical alphanumeric blocks: (start, end, weight, slant, family).
# Base text comes from NFKC; only the style bucket is derived from the range.
_UNICODE_STYLE_RANGES: tuple[tuple[int, int, str, str, str], ...] = (
    (0x1D400, 0x1D433, "bold", "roman", "serif"),
    (0x1D434, 0x1D467, "normal", "italic", "serif"),
    (0x1D468, 0x1D49B, "bold", "italic", "serif"),
    (0x1D49C, 0x1D4CF, "normal", "roman", "script"),
    (0x1D4D0, 0x1D503, "bold", "roman", "script"),
    (0x1D504, 0x1D537, "normal", "roman", "frak"),
    (0x1D538, 0x1D56B, "normal", "roman", "bb"),
    (0x1D56C, 0x1D59F, "bold", "roman", "frak"),
    (0x1D5A0, 0x1D5D3, "normal", "roman", "sans"),
    (0x1D5D4, 0x1D607, "bold", "roman", "sans"),
    (0x1D608, 0x1D63B, "normal", "italic", "sans"),
    (0x1D63C, 0x1D66F, "bold", "italic", "sans"),
    (0x1D670, 0x1D6A3, "normal", "roman", "mono"),
    (0x1D6A8, 0x1D6E1, "bold", "roman", "serif"),
    (0x1D6E2, 0x1D71B, "normal", "italic", "serif"),
    (0x1D7CE, 0x1D7FF, "bold", "roman", "serif"),
)

# Letterlike symbols that carry an explicit mathematical alphabet.
_LETTERLIKE_STYLE: dict[str, tuple[str, str, str, str]] = {
    "ℝ": ("R", "normal", "roman", "bb"),
    "ℚ": ("Q", "normal", "roman", "bb"),
    "ℤ": ("Z", "normal", "roman", "bb"),
    "ℕ": ("N", "normal", "roman", "bb"),
    "ℂ": ("C", "normal", "roman", "bb"),
    "ℙ": ("P", "normal", "roman", "bb"),
    "ℍ": ("H", "normal", "roman", "bb"),
    "ℎ": ("h", "normal", "italic", "serif"),
    "ℓ": ("l", "normal", "roman", "script"),
    "℘": ("P", "normal", "roman", "script"),
    "ℑ": ("I", "normal", "roman", "frak"),
    "ℜ": ("R", "normal", "roman", "frak"),
    "ℵ": ("ℵ", "normal", "roman", "serif"),
}

# Canonical symbol equivalences (same mathematical meaning, different Unicode
# presentation).  Typographic characters such as en/em dashes are deliberately
# NOT folded, because a wrong dash is a real content error.
_CANONICAL_SYMBOLS = {
    "∶": ":",
    "∣": "|",
    "⩽": "≤",
    "⩾": "≥",
}

_NO_NFKC_SCRIPT_DIGITS = frozenset(
    "¹²³"
    + "".join(chr(0x2070 + i) for i in range(10))  # ⁰¹²³⁴⁵⁶⁷⁸⁹
    + "".join(chr(0x2080 + i) for i in range(10))  # ₀₁₂₃₄₅₆₇₈₉
)

_MATH_HINTS = (
    "cmmi", "cmsy", "cmex", "msam", "msbm", "eufm", "eufb", "eurm", "stmary",
    "xy", "latinmodernmath", "xitsmath", "stixtwomath", "cambriamath",
    "asanamath", "libertinusmath",
)


def _style_range(cp: int) -> Optional[tuple[str, str, str]]:
    for lo, hi, weight, slant, family in _UNICODE_STYLE_RANGES:
        if lo <= cp <= hi:
            return weight, slant, family
    return None


def canonical_text(raw: str) -> tuple[str, str, str, str]:
    """Return ``(base_text, weight, slant, family)`` for a raw glyph string.

    Mathematical alphanumeric characters are folded to their base character;
    their visual style is returned separately so that bold/italic/blackboard
    distinctions are preserved in the style signature rather than the content.
    """
    if not raw:
        return "", "normal", "roman", "serif"
    out: list[str] = []
    weight, slant, family = "normal", "roman", "serif"
    for ch in raw:
        if ch in _LETTERLIKE_STYLE:
            base, w, s, f = _LETTERLIKE_STYLE[ch]
            out.append(base)
            weight = _merge_weight(weight, w)
            slant = _merge_slant(slant, s)
            family = _merge_family(family, f)
            continue
        st = _style_range(ord(ch))
        if st is not None:
            base = unicodedata.normalize("NFKC", ch)
            if base and base != ch:
                out.append(base)
                w, s, f = st
                weight = _merge_weight(weight, w)
                slant = _merge_slant(slant, s)
                family = _merge_family(family, f)
                continue
        if ch in _NO_NFKC_SCRIPT_DIGITS:
            # Superscript/subscript digits carry mathematical meaning and must
            # NOT collapse into ordinary body digits via NFKC ('²' != '2').
            out.append(ch)
            continue
        out.append(unicodedata.normalize("NFKC", ch))
    text = "".join(_CANONICAL_SYMBOLS.get(c, c) for c in "".join(out))
    return text, weight, slant, family


def _merge_weight(a: str, b: str) -> str:
    return "bold" if "bold" in (a, b) else "normal"


def _merge_slant(a: str, b: str) -> str:
    return "italic" if "italic" in (a, b) else "roman"


def _merge_family(a: str, b: str) -> str:
    if a and a != "serif":
        return a
    return b or "serif"


def _font_style(base_name: str, family: str) -> tuple[str, str, str, bool]:
    """Infer ``(weight, slant, family_class, small_caps)`` from font names.

    Font *family names* (CM vs LM vs Helvetica) are intentionally collapsed:
    CMBX12 and LMRoman-Bold are both ``bold roman serif``.
    """
    up = f"{base_name or ''} {family or ''}".upper()

    bold = bool(
        re.search(
            r"(?:^|[\s\-_0-9])(?:BX|BOLD|DEMI|SEMIBOLD|HEAVY|BLACK)(?:[\s\-_0-9]|$)"
            r"|CMBX|CMB\d|CMBSY|CMMIB|EUFB|LMBX|BOLDITALIC|HELVETICA-BOLD"
            r"|TIMES-BOLD|COURIER-BOLD|HEBO|TIBO|COBO",
            up,
        )
    )
    italic = bool(
        re.search(
            r"ITALIC|OBLIQUE|SLANT|CMTI|CMSL|CMMI|LMMATHITALIC|TEXTIT"
            r"|HELVETICA-OBLIQUE|TIMES-ITALIC|COURIER-OBLIQUE|HEIT|TIIT|COIT",
            up,
        )
    )
    small_caps = bool(re.search(r"CMCSC|SMALLCAPS|SMALL-CAPS|ROMANCAPS|LMRomanCaps".upper(), up))

    if re.search(r"CMSS|LMSS|SANS|HELVETICA|ARIAL|VERDANA|DEJAVUSANS|HEBO|HEBI|HEIT", up):
        fam = "sans"
    elif re.search(r"CMTT|LMTT|MONO|TYPEWRITER|COURIER|CONSOLAS|MENLO|COBO|COBI|COIT", up):
        fam = "mono"
    elif re.search(r"MSBM|DOUBLESTRUCK|BLACKBOARD", up):
        fam = "bb"
    elif re.search(r"EUFM|EUFB|FRAKTUR|FRAK", up):
        fam = "frak"
    elif re.search(r"CALLIGRAPHIC|SCRIPT", up):
        fam = "script"
    else:
        fam = "serif"

    return ("bold" if bold else "normal", "italic" if italic else "roman", fam, small_caps)


def size_tier(size: float, body_size: float) -> str:
    """Coarse relative size tier, robust to small font-metric differences."""
    if not body_size or body_size <= 0:
        return "body"
    ratio = float(size) / float(body_size)
    if ratio < 0.58:
        return "scriptscript"
    if ratio < 0.85:
        return "script"
    if ratio <= 1.10:
        return "body"
    if ratio <= 1.35:
        return "medium"
    if ratio <= 1.70:
        return "large"
    return "huge"


@dataclass
class GlyphToken:
    page: int
    gid: int
    text: str
    raw: str
    weight: str
    slant: str
    family: str
    caps: bool
    tier: str
    size: float
    x: float
    y: float
    font: str
    marginal: bool = False
    empty_glyph: bool = False
    w: float = 0.0
    h: float = 0.0
    page_height: float = 800.0
    spatial_role: str = "base"
    spatial_dy: Optional[float] = None
    # Word-space boundary state: 1 = clear separator (space or line start),
    # 0 = touching/adjacent glyphs with no word space, -1 = ambiguous/unset.
    # Ambiguous (-1) tokens are never compared on space boundaries so normal
    # font-metric spacing jitter does not create false mismatches.
    space_state: int = -1

    @property
    def bbox(self) -> list[float]:
        """Top-left PDF coordinates ``[x0, y0, x1, y1]`` for overlay maps."""
        w = self.w or max(2.0, 0.55 * self.size)
        h = self.h or self.size
        y_top = self.page_height - (self.y + h)
        return [round(self.x, 2), round(y_top, 2), round(self.x + w, 2), round(y_top + h, 2)]

    @property
    def style_key(self) -> tuple[str, str, str, bool, str]:
        return (self.weight, self.slant, self.family, self.caps, self.tier)

    def style_dict(self) -> dict[str, Any]:
        return {
            "weight": self.weight,
            "slant": self.slant,
            "family": self.family,
            "caps": self.caps,
            "size_tier": self.tier,
        }

    def brief(self) -> dict[str, Any]:
        return {
            "page": self.page,
            "gid": self.gid,
            "text": self.text,
            "raw": self.raw,
            "font": self.font,
            "size": round(self.size, 2),
            "style": self.style_dict(),
            "spatial_role": self.spatial_role,
            "spatial_dy": self.spatial_dy,
            "bbox": self.bbox,
            "x": round(self.x, 2),
            "y": round(self.y, 2),
        }

    def describe(self) -> str:
        s = self.style_dict()
        return (
            f"{self.text!r} [{s['weight']}/{s['slant']}/{s['family']}"
            f"/{s['size_tier']}{'/caps' if s['caps'] else ''}]"
            f" {self.font} @p{self.page}({self.x:.1f},{self.y:.1f})"
        )


def make_token(
    *,
    page: int,
    gid: int,
    raw: str,
    font: str,
    size: float,
    x: float,
    y: float,
    body_size: float,
    empty_glyph: bool = False,
    w: Optional[float] = None,
    h: Optional[float] = None,
    page_height: float = 800.0,
) -> Optional[GlyphToken]:
    """Build one token, or ``None`` when the glyph carries no content."""
    if not raw:
        if not empty_glyph:
            return None
        text, uw, us, uf = "<XY>", "normal", "roman", "serif"
    else:
        text, uw, us, uf = canonical_text(raw)
        if not text or not text.strip():
            return None
    fw, fs, ff, caps = _font_style(font, "")
    weight = _merge_weight(uw, fw)
    slant = _merge_slant(us, fs)
    family = _merge_family(uf, ff)
    return GlyphToken(
        page=page,
        gid=gid,
        text=text,
        raw=raw,
        weight=weight,
        slant=slant,
        family=family,
        caps=caps,
        tier=size_tier(size, body_size),
        size=float(size),
        x=float(x),
        y=float(y),
        font=font,
        empty_glyph=empty_glyph,
        w=float(w) if w is not None else float(size) * 0.55,
        h=float(h) if h is not None else float(size),
        page_height=float(page_height or 800.0),
    )


# ---------------------------------------------------------------------------
# Stream extraction
# ---------------------------------------------------------------------------

def _body_size_from_glyphs(pages: Iterable[Any]) -> float:
    counts: dict[float, int] = {}
    for p in pages:
        for g in p.glyphs:
            sz = round(float(getattr(g, "size", 0.0) or 0.0), 1)
            if sz > 0:
                counts[sz] = counts.get(sz, 0) + 1
    if not counts:
        return 12.0
    return max(counts, key=counts.get)


def _is_xy_font(base_name: str) -> bool:
    up = (base_name or "").upper()
    return up.startswith("XY") or "XYCM" in up or "XYAT" in up


def _rows_of_page(tokens: list[GlyphToken], body_size: float, tol_ratio: float = 0.35) -> list[list[GlyphToken]]:
    """Cluster tokens into visual lines by baseline (top-to-bottom, left-to-right)."""
    tol = max(0.6, tol_ratio * body_size)
    rows: list[list[GlyphToken]] = []
    for t in sorted(tokens, key=lambda t: (-t.y, t.x)):
        if rows and abs(rows[-1][0].y - t.y) <= tol:
            rows[-1].append(t)
        else:
            rows.append([t])
    for row in rows:
        row.sort(key=lambda t: (t.x, t.y, t.gid))
    return rows


def _line_text(row: list[GlyphToken]) -> str:
    return "".join(t.text for t in row).strip()


# Strict page-number patterns. Bare Roman numerals are uppercase-only and
# canonical (up to CCCXCIX) so lowercase math variables ('x', 'v') and English
# words ('Civil', 'did') are NEVER classified as page numbers.
_ROMAN_UPPER_PN_RE = re.compile(r"^(?:D?C{0,3})?(?:XC|XL|L?X{0,3})?(?:IX|IV|V?I{0,3})$")
_NUMERIC_PN_RE = re.compile(
    r"^(?:page\s*\d{1,5}|p\.\s*\d{1,5}|\d{1,4}|\(\d{1,4}\)|\d{1,3}\s*[-–—/]\s*\d{1,3})$",
    re.IGNORECASE,
)


def _looks_page_number(txt: str) -> bool:
    t = (txt or "").strip()
    if not t or len(t) > 16:
        return False
    if _NUMERIC_PN_RE.match(t):
        return True
    return bool(2 <= len(t) <= 7 and _ROMAN_UPPER_PN_RE.match(t))


def _looks_outer_page_number(txt: str) -> bool:
    """Stricter page-number pattern for lines far outside the 9% page edge.

    Outside the page's 9% header/footer strips, bare Roman numerals or 4-digit
    years/numbers are easily real body content (equation results, theorem
    counters).  Only small integers or explicit 'Page N' prefixes qualify here.
    """
    t = (txt or "").strip()
    if not t or len(t) > 16:
        return False
    return bool(re.match(r"^(?:(?:page|p\.)\s*\d{1,5}|\d{1,3}|\(\d{1,3}\))$", t, re.IGNORECASE))


def mark_running_elements(
    tokens: list[GlyphToken],
    page_heights: dict[int, float],
    page_count: int,
) -> int:
    """Flag repeated marginal lines and page numbers as marginal.

    Reflowing a document can legitimately change page count and positions, so
    running headers/footers and page numbers must not participate in content
    comparison.  A row is marginal when it is either:
    * in the top/bottom 9% page zone and repeated across pages or page-number-like, or
    * outside the main text block by more than ~3 body lines and repeated or
      page-number-like (handles large margins / footers far below the text).
    """
    if not tokens:
        return 0
    by_page: dict[int, list[GlyphToken]] = {}
    for t in tokens:
        by_page.setdefault(t.page, []).append(t)

    page_rows: dict[int, list[tuple[list[GlyphToken], float, str, float]]] = {}
    for pg, toks in by_page.items():
        h = page_heights.get(pg) or 0.0
        if h <= 0:
            continue
        sizes = sorted(t.size for t in toks)
        body = sizes[len(sizes) // 2] if sizes else 12.0
        rows_out: list[tuple[list[GlyphToken], float, str, float]] = []
        for row in _rows_of_page(toks, body):
            avg_y = sum(t.y for t in row) / len(row)
            txt = _line_text(row)
            if txt:
                rows_out.append((row, avg_y, txt, body))
        if rows_out:
            page_rows[pg] = rows_out

    # Count how many distinct pages each line text appears on.
    pages_by_text: dict[str, set[int]] = {}
    for pg, rows in page_rows.items():
        for _row, _avg_y, txt, _body in rows:
            pages_by_text.setdefault(txt, set()).add(pg)

    flagged = 0
    for pg, rows in page_rows.items():
        h = page_heights.get(pg) or 0.0
        non_pn_ys = [avg_y for _row, avg_y, txt, _body in rows if not _looks_page_number(txt)]
        body_min = min(non_pn_ys) if non_pn_ys else None
        body_max = max(non_pn_ys) if non_pn_ys else None
        for row, avg_y, txt, body in rows:
            in_zone = avg_y >= 0.91 * h or avg_y <= 0.09 * h
            pn = _looks_page_number(txt)
            repeated = len(pages_by_text.get(txt, ())) >= 2
            # Even outside the 9% strips, marginal candidates must stay in a
            # genuine header/footer edge band (top/bottom 22% of page) AND well
            # outside the main text block — never mid-page body lines.
            in_edge_band = avg_y <= 0.22 * h or avg_y >= 0.78 * h
            if body_min is not None and body_max is not None:
                gap = max(3.0 * body, 24.0)
                far_from_body = (avg_y < body_min - gap) or (avg_y > body_max + gap)
            else:
                far_from_body = page_count >= 2
            edge_outer = in_edge_band and far_from_body and (_looks_outer_page_number(txt) or repeated)
            if (in_zone and (repeated or pn)) or edge_outer:
                for t in row:
                    if not t.marginal:
                        t.marginal = True
                        flagged += 1
    return flagged


def compute_spatial_roles(tokens: list[GlyphToken], body_size: float) -> int:
    """Annotate script-size tokens with vertical offset relative to row baseline.

    Uses a 0.60-em row clustering band: TeX superscripts/subscripts sit ~0.4-0.6
    em from the base line, while separate prose lines are >=1.1 em apart.  The
    reference baseline is the median baseline of non-script glyphs *in the same
    visual row*, so horizontal reflow cannot swap the reference anchor.
    """
    changed = 0
    by_page: dict[int, list[GlyphToken]] = {}
    for t in tokens:
        if not t.marginal:
            by_page.setdefault(t.page, []).append(t)
    for toks in by_page.values():
        rows = _rows_of_page(toks, body_size, tol_ratio=0.60)
        row_refs: list[Optional[float]] = []
        for row in rows:
            ref_ys = sorted(t.y for t in row if t.tier not in ("script", "scriptscript"))
            if ref_ys:
                mid = len(ref_ys) // 2
                row_refs.append(ref_ys[mid] if len(ref_ys) % 2 else 0.5 * (ref_ys[mid - 1] + ref_ys[mid]))
            else:
                row_refs.append(None)
        for r_idx, row in enumerate(rows):
            ref_y = row_refs[r_idx]
            for t in row:
                if t.tier in ("script", "scriptscript"):
                    use_ref = ref_y
                    if use_ref is None:
                        candidates = [
                            (abs(ry - t.y), idx2) for idx2, ry in enumerate(row_refs)
                            if ry is not None and idx2 != r_idx
                        ]
                        if candidates:
                            candidates.sort(key=lambda item: (round(item[0], 2), item[1]))
                            use_ref = row_refs[candidates[0][1]]
                    if use_ref is not None:
                        dy = (t.y - use_ref) / max(1.0, body_size)
                        dy_val: Optional[float] = round(dy, 3)
                        role = "sup" if dy > 0.22 else "sub" if dy < -0.22 else "script-base"
                    else:
                        dy_val = None
                        role = "script-only"
                else:
                    dy_val = 0.0
                    role = "base"
                if t.spatial_role != role or t.spatial_dy != dy_val:
                    t.spatial_role = role
                    t.spatial_dy = dy_val
                    changed += 1
    return changed


def extract_stream(pdf_path: str, *, normalise: bool = True) -> dict[str, Any]:
    """Extract a style-aware reading-order stream from a PDF.

    Returns a dict with ordered non-marginal ``tokens``, raw ``all_tokens``,
    document body size, page metadata and rule/empty-glyph counts.
    """
    pages = list(extract_pages(str(pdf_path)))
    if normalise:
        for p in pages:
            try:
                normalise_lm_unicodes(p)
            except Exception:
                pass
    body_size = _body_size_from_glyphs(pages)
    page_heights: dict[int, float] = {}
    page_widths: dict[int, float] = {}
    for i, p in enumerate(pages, 1):
        pg = int(getattr(p, "page", i)) or i
        page_heights[pg] = float(getattr(p, "height", 0.0) or 0.0)
        page_widths[pg] = float(getattr(p, "width", 0.0) or 0.0)

    all_tokens: list[GlyphToken] = []
    empty_count = 0
    rule_count = 0
    for idx, p in enumerate(pages, 1):
        pg = int(getattr(p, "page", idx)) or idx
        ph = float(getattr(p, "height", 0.0) or 0.0) or 800.0
        rule_count += len(getattr(p, "rules", []) or [])
        for g in p.glyphs:
            raw = glyph_text(g) or ""
            base = getattr(g, "font", None)
            font_name = getattr(base, "base_name", "") or ""
            gid = int(getattr(g, "id", len(all_tokens)))
            w = float(getattr(g, "width", 0.0) or 0.0)
            h = float(getattr(g, "height", 0.0) or 0.0)
            if not raw.strip():
                if _is_xy_font(font_name):
                    t = make_token(
                        page=pg, gid=gid, raw="", font=font_name,
                        size=float(getattr(g, "size", body_size) or body_size),
                        x=float(getattr(g, "x", 0.0)), y=float(getattr(g, "y", 0.0)),
                        body_size=body_size, empty_glyph=True,
                        w=w, h=h, page_height=ph,
                    )
                    if t is not None:
                        t.text = "<XY>"
                        all_tokens.append(t)
                else:
                    empty_count += 1
                continue
            t = make_token(
                page=pg, gid=gid, raw=raw, font=font_name,
                size=float(getattr(g, "size", body_size) or body_size),
                x=float(getattr(g, "x", 0.0)), y=float(getattr(g, "y", 0.0)),
                body_size=body_size, w=w, h=h, page_height=ph,
            )
            if t is not None:
                all_tokens.append(t)

    marginal = mark_running_elements(all_tokens, page_heights, len(pages))
    compute_spatial_roles(all_tokens, body_size)

    # Reading order: pages in order, rows top-to-bottom within each page.
    ordered: list[GlyphToken] = []
    by_page: dict[int, list[GlyphToken]] = {}
    for t in all_tokens:
        if not t.marginal:
            by_page.setdefault(t.page, []).append(t)
    for pg in sorted(by_page):
        for row in _rows_of_page(by_page[pg], body_size):
            # Word-boundary states within each visual line (PDF glyph gaps).
            for idx, t in enumerate(row):
                if idx == 0:
                    t.space_state = 1  # line start separates words
                    continue
                prev = row[idx - 1]
                gap = t.x - (prev.x + (prev.w or 0.0))
                em = max(prev.size, t.size, 1.0)
                if gap >= 0.20 * em:
                    t.space_state = 1
                elif gap <= 0.08 * em:
                    t.space_state = 0
                else:
                    t.space_state = -1
            ordered.extend(row)

    return {
        "path": str(pdf_path),
        "pages": len(pages),
        "body_size": round(body_size, 3),
        "page_heights": page_heights,
        "page_widths": page_widths,
        "tokens": ordered,
        "all_tokens": all_tokens,
        "marginal_tokens": marginal,
        "empty_glyphs": empty_count,
        "rule_count": rule_count,
    }
