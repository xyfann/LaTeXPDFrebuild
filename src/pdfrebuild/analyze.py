"""Turn pdfmath's glyph/rule extraction into page maths and text rows.

The analysis layer is deliberately deterministic: every decision is made from a
measured glyph position, font, size or rule.  When a construct cannot be
recognised we keep the glyphs and mark the region as unresolved instead of
dropping or guessing them.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Optional
import unicodedata
import re

from pdfmath.detection.equations import (
    EquationRegion, find_displayed_equations, _lines, _body_text_size,
)
from pdfmath.detection.inline import find_inline_math
from pdfmath.extraction.model import PageExtract, Rule
from pdfmath.fonts.mathparams import Style
from pdfmath.fonts.symbols import AtomClass, Role
from pdfmath.latex.serializer import to_latex
from pdfmath.parse.driver import parse_region

# Families that are mathematics by construction (Computer Modern / Latin Modern
# math fonts, AMS, Euler, Xy-pic).  A leftover glyph from one of these families
# is a detection failure and must be dealt with, not silently emitted as prose.
MATH_FAMILIES = {
    "cmmi", "cmsy", "cmex", "msam", "msbm", "eufm", "eufb", "eurm", "stmary",
    "xysat", "xycmat", "xycmbt", "xyat", "xydash",
}

# Family name fragments seen in xdvipdfmx documents (Latin Modern subsets are
# reported by pdfmath after normalisation; keep a few defensive aliases).
MATH_FAMILY_HINTS = (
    "cmmi", "cmsy", "cmex", "msam", "msbm", "eufm", "stmary", "xy",
    "latinmodernmath", "xitsmath", "stixtwomath", "cambriamath", "asanamath", "libertinusmath",
)
_OT_MATH_HINTS = (
    "latinmodernmath", "xitsmath", "stixtwomath", "cambriamath", "asanamath", "libertinusmath",
)
_GREEK_ITALIC_MAP = {
    "\U0001d6fc": ("alpha", "α"), "\U0001d6fd": ("beta", "β"), "\U0001d6fe": ("gamma", "γ"),
    "\U0001d6ff": ("delta", "δ"), "\U0001d700": ("epsilon", "ε"), "\U0001d701": ("zeta", "ζ"),
    "\U0001d702": ("eta", "η"), "\U0001d703": ("theta", "θ"), "\U0001d704": ("iota", "ι"),
    "\U0001d705": ("kappa", "κ"), "\U0001d706": ("lambda", "λ"), "\U0001d707": ("mu", "μ"),
    "\U0001d708": ("nu", "ν"), "\U0001d709": ("xi", "ξ"), "\U0001d70b": ("pi", "π"),
    "\U0001d70c": ("rho", "ρ"), "\U0001d70d": ("sigma1", "ς"), "\U0001d70e": ("sigma", "σ"),
    "\U0001d70f": ("tau", "τ"), "\U0001d710": ("upsilon", "υ"), "\U0001d711": ("phi", "ϕ"),
    "\U0001d712": ("chi", "χ"), "\U0001d713": ("psi", "ψ"), "\U0001d714": ("omega", "ω"),
    "\U0001d716": ("epsilon1", "ϵ"), "\U0001d717": ("theta1", "ϑ"), "\U0001d719": ("phi1", "φ"),
    "\U0001d71a": ("rho1", "ϱ"), "\U0001d71b": ("pi1", "ϖ"),
}
_GREEK_UPPER_UNI = {
    "Γ": "Gamma", "Δ": "Delta", "Θ": "Theta", "Λ": "Lambda", "Ξ": "Xi",
    "Π": "Pi", "Σ": "Sigma", "Υ": "Upsilon", "Φ": "Phi", "Ψ": "Psi", "Ω": "Omega",
}
_BB_SPECIAL = {"ℝ": "R", "ℚ": "Q", "ℤ": "Z", "ℕ": "N", "ℂ": "C", "ℙ": "P", "ℍ": "H"}
_OT_SYMBOL_MAP = {
    "(": ("cmr", "OT1", "normal", "parenleft", "(", AtomClass.OPEN, Role.DELIM_OPEN),
    ")": ("cmr", "OT1", "normal", "parenright", ")", AtomClass.CLOSE, Role.DELIM_CLOSE),
    "[": ("cmr", "OT1", "normal", "bracketleft", "[", AtomClass.OPEN, Role.DELIM_OPEN),
    "]": ("cmr", "OT1", "normal", "bracketright", "]", AtomClass.CLOSE, Role.DELIM_CLOSE),
    "{": ("cmsy", "OMS", "normal", "braceleft", "{", AtomClass.OPEN, Role.DELIM_OPEN),
    "}": ("cmsy", "OMS", "normal", "braceright", "}", AtomClass.CLOSE, Role.DELIM_CLOSE),
    "|": ("cmsy", "OMS", "normal", "bar", "|", AtomClass.ORD, Role.SYMBOL),
    "∣": ("cmsy", "OMS", "normal", "bar", "|", AtomClass.REL, Role.SYMBOL),
    "∤": ("msbm", "AMSB", "normal", "notbar", "∤", AtomClass.REL, Role.SYMBOL),
    "+": ("cmr", "OT1", "normal", "plus", "+", AtomClass.BIN, Role.SYMBOL),
    ",": ("cmmi", "OML", "italic", "comma", ",", AtomClass.PUNCT, Role.SYMBOL),
    ".": ("cmmi", "OML", "italic", "period", ".", AtomClass.ORD, Role.SYMBOL),
    "/": ("cmmi", "OML", "italic", "slash", "/", AtomClass.ORD, Role.SYMBOL),
    "<": ("cmmi", "OML", "italic", "less", "<", AtomClass.REL, Role.SYMBOL),
    "=": ("cmr", "OT1", "normal", "equal", "=", AtomClass.REL, Role.SYMBOL),
    ">": ("cmmi", "OML", "italic", "greater", ">", AtomClass.REL, Role.SYMBOL),
    ":": ("cmr", "OT1", "normal", "colon", ":", AtomClass.REL, Role.SYMBOL),
    "∶": ("cmr", "OT1", "normal", "colon", ":", AtomClass.REL, Role.SYMBOL),
    ";": ("cmr", "OT1", "normal", "semicolon", ";", AtomClass.PUNCT, Role.SYMBOL),
    "−": ("cmsy", "OMS", "normal", "minus", "−", AtomClass.BIN, Role.SYMBOL),
    "-": ("cmsy", "OMS", "normal", "minus", "−", AtomClass.BIN, Role.SYMBOL),
    "±": ("cmsy", "OMS", "normal", "plusminus", "±", AtomClass.BIN, Role.SYMBOL),
    "∓": ("cmsy", "OMS", "normal", "minusplus", "∓", AtomClass.BIN, Role.SYMBOL),
    "×": ("cmsy", "OMS", "normal", "multiply", "×", AtomClass.BIN, Role.SYMBOL),
    "⋅": ("cmsy", "OMS", "normal", "periodcentered", "⋅", AtomClass.BIN, Role.SYMBOL),
    "∈": ("cmsy", "OMS", "normal", "element", "∈", AtomClass.REL, Role.SYMBOL),
    "∉": ("cmsy", "OMS", "normal", "notin", "∉", AtomClass.REL, Role.SYMBOL),
    "≠": ("cmsy", "OMS", "normal", "notequal", "≠", AtomClass.REL, Role.SYMBOL),
    "≤": ("cmsy", "OMS", "normal", "lessequal", "≤", AtomClass.REL, Role.SYMBOL),
    "≥": ("cmsy", "OMS", "normal", "greaterequal", "≥", AtomClass.REL, Role.SYMBOL),
    "⩽": ("amsa", "AMSA", "normal", "lessorequalslant", "⩽", AtomClass.REL, Role.SYMBOL),
    "⩾": ("amsa", "AMSA", "normal", "greaterorequalslant", "⩾", AtomClass.REL, Role.SYMBOL),
    "⊆": ("cmsy", "OMS", "normal", "reflexsubset", "⊆", AtomClass.REL, Role.SYMBOL),
    "⊇": ("cmsy", "OMS", "normal", "reflexsuperset", "⊇", AtomClass.REL, Role.SYMBOL),
    "⊂": ("cmsy", "OMS", "normal", "propersubset", "⊂", AtomClass.REL, Role.SYMBOL),
    "⊃": ("cmsy", "OMS", "normal", "propersuperset", "⊃", AtomClass.REL, Role.SYMBOL),
    "→": ("cmsy", "OMS", "normal", "arrowright", "→", AtomClass.REL, Role.SYMBOL),
    "⟶": ("cmsy", "OMS", "normal", "longrightarrow", "⟶", AtomClass.REL, Role.SYMBOL),
    "←": ("cmsy", "OMS", "normal", "arrowleft", "←", AtomClass.REL, Role.SYMBOL),
    "↦": ("cmsy", "OMS", "normal", "mapsto", "↦", AtomClass.REL, Role.SYMBOL),
    "⇒": ("cmsy", "OMS", "normal", "arrowdblright", "⇒", AtomClass.REL, Role.SYMBOL),
    "⇐": ("cmsy", "OMS", "normal", "arrowdblleft", "⇐", AtomClass.REL, Role.SYMBOL),
    "⇔": ("cmsy", "OMS", "normal", "arrowdblboth", "⇔", AtomClass.REL, Role.SYMBOL),
    "∑": ("cmex", "OMX", "normal", "summationtext", "∑", AtomClass.OP, Role.LARGE_OP),
    "∏": ("cmex", "OMX", "normal", "producttext", "∏", AtomClass.OP, Role.LARGE_OP),
    "⨆": ("cmex", "OMX", "normal", "unionsqtext", "⨆", AtomClass.OP, Role.LARGE_OP),
    "∫": ("cmex", "OMX", "normal", "integraltext", "∫", AtomClass.OP, Role.LARGE_OP),
    "√": ("cmsy", "OMS", "normal", "radical", "√", AtomClass.ORD, Role.RADICAL),
    "′": ("cmsy", "OMS", "normal", "prime", "′", AtomClass.ORD, Role.SYMBOL),
    "…": ("cmmi", "OML", "italic", "ellipsis", "…", AtomClass.ORD, Role.SYMBOL),
    "⋯": ("cmsy", "OMS", "normal", "cdots", "⋯", AtomClass.ORD, Role.SYMBOL),
    "̃": ("cmr", "OT1", "normal", "tilde", "̃", AtomClass.ORD, Role.ACCENT),
    "̂": ("cmr", "OT1", "normal", "circumflex", "̂", AtomClass.ORD, Role.ACCENT),
    "̄": ("cmr", "OT1", "normal", "macron", "̄", AtomClass.ORD, Role.ACCENT),
    "∀": ("cmsy", "OMS", "normal", "universal", "∀", AtomClass.ORD, Role.SYMBOL),
    "∃": ("cmsy", "OMS", "normal", "existential", "∃", AtomClass.ORD, Role.SYMBOL),
    "∅": ("cmsy", "OMS", "normal", "emptyset", "∅", AtomClass.ORD, Role.SYMBOL),
    "∞": ("cmsy", "OMS", "normal", "infinity", "∞", AtomClass.ORD, Role.SYMBOL),
}


def _map_ot_math_glyph(u: str) -> Optional[tuple[str, str, str, str, str, AtomClass, Role]]:
    if not u:
        return None
    if u in _OT_SYMBOL_MAP:
        return _OT_SYMBOL_MAP[u]
    if u == "\u210e":
        return ("cmmi", "OML", "italic", "h", "h", AtomClass.ORD, Role.SYMBOL)
    if u in _GREEK_ITALIC_MAP:
        gn, gu = _GREEK_ITALIC_MAP[u]
        return ("cmmi", "OML", "italic", gn, gu, AtomClass.ORD, Role.SYMBOL)
    if u in _GREEK_UPPER_UNI:
        gn = _GREEK_UPPER_UNI[u]
        return ("cmr", "OT1", "normal", gn, u, AtomClass.ORD, Role.SYMBOL)
    if u in _BB_SPECIAL:
        ch = _BB_SPECIAL[u]
        return ("msbm", "MSBM", "double-struck", ch, ch, AtomClass.ORD, Role.SYMBOL)
    cp = ord(u[0]) if len(u) == 1 else -1
    if 0x30 <= cp <= 0x39:
        dn = _DIGIT_NAMES[cp - 0x30]
        return ("cmr", "OT1", "normal", dn, u, AtomClass.ORD, Role.SYMBOL)
    if 0x1D434 <= cp <= 0x1D44D:
        ch = chr(ord("A") + (cp - 0x1D434))
        return ("cmmi", "OML", "italic", ch, ch, AtomClass.ORD, Role.SYMBOL)
    if 0x1D44E <= cp <= 0x1D467:
        ch = chr(ord("a") + (cp - 0x1D44E))
        return ("cmmi", "OML", "italic", ch, ch, AtomClass.ORD, Role.SYMBOL)
    if 0x1D400 <= cp <= 0x1D419:
        ch = chr(ord("A") + (cp - 0x1D400))
        return ("cmbx", "OT1", "bold", ch, ch, AtomClass.ORD, Role.SYMBOL)
    if 0x1D41A <= cp <= 0x1D433:
        ch = chr(ord("a") + (cp - 0x1D41A))
        return ("cmbx", "OT1", "bold", ch, ch, AtomClass.ORD, Role.SYMBOL)
    if 0x1D538 <= cp <= 0x1D551:
        ch = chr(ord("A") + (cp - 0x1D538))
        return ("msbm", "MSBM", "double-struck", ch, ch, AtomClass.ORD, Role.SYMBOL)
    return None

TEXT_FONT_FAMILIES = {
    "cmr": "rm", "cmti": "it", "cmbx": "bf", "cmcsc": "sc", "cmtt": "tt",
    "cmss": "sf", "cmb": "bf", "cmbc": "bf", "cmssbx": "sf",
}

MATH_RELATION_CHARS = set("=≤≥<>→←↦≡≈∼⊂⊃⊆⊇")
MATH_OPERATOR_CHARS = set(
    "=+−-±∓×÷·∗<>≤≥≠≈≡∈∉⊂⊃⊆⊇∪∩→←↦⇒⇐⇔∅∞∑∏∫√()[]{},.;:!?/|'"
)
# CM-font symbols that are unmistakably math operators/relations.  Unlike
# punctuation they do not also occur as ordinary prose in an italic theorem
# body, so recovering a leftover one as math is safe.
# For Latin-Modern-text documents, a *CM-font* parenthesis/comma is also
# mathematical (prose punctuation is LMRoman).  The `not LMRoman` guard in
# analyze_page keeps prose safe.
MATH_CM_OPERATORS = set(
    "=+−-±∓×÷·∗<>≤≥≠≈≡∈∉⊂⊃⊆⊇∪∩→←↦⇒⇐⇔∅∞∑∏∫√0123456789()[]{},.;:!?"
)


def glyph_text(g) -> str:
    """The glyph's text, preferring the PDF ToUnicode map for LM Type0 fonts.

    pdfmath normalises xdvipdfmx's LMRoman* Type0 fonts onto legacy
    Computer-Modern text font identities (OT1/CMTI, ...).  That is right for
    metrics, but the legacy encoding tables then supply the *wrong* Unicode
    letter (e.g. "LECTURE" becomes "G1Chl…").  The PDF's ToUnicode value is
    authoritative for these fonts.  For the pdfTeX CM fonts we keep pdfmath's
    resolved symbol (their ToUnicode can use math variants such as U+2206).
    """
    base = (getattr(g.font, "base_name", "") or "")
    if base.startswith("LMRoman") and getattr(g, "unicode_from_pdf", None):
        return g.unicode_from_pdf
    return g.unicode or ""


_DIGIT_NAMES = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


_FAM_TO_BASE = {
    "cmmi": "CMMI10", "cmsy": "CMSY10", "cmex": "CMEX10",
    "cmr": "CMR10", "cmbx": "CMBX10", "amsa": "MSAM10", "msbm": "MSBM10",
}


def normalise_lm_unicodes(page: PageExtract) -> None:
    """Make ``g.unicode`` follow ToUnicode for LMRoman Type0 glyphs in place."""
    for g in page.glyphs:
        base = (getattr(g.font, "base_name", "") or "")
        if "stmary" in base.lower():
            # stmaryrd's llbracket/rrbracket are encoded as J/K in the TeX
            # font encoding; their ToUnicode values are ordinary letters.
            sym = {0x4A: "\u27e6", 0x4B: "\u27e7"}.get(getattr(g, "char_code", -1))
            if sym and g.unicode != sym:
                r = g.resolved
                try:
                    g._resolved = replace(r, symbol=replace(r.symbol, unicode=sym))
                except Exception:
                    pass
            continue
        if any(h in base.lower() for h in _OT_MATH_HINTS):
            u = g.unicode_from_pdf or g.unicode or ""
            mapped = _map_ot_math_glyph(u)
            if mapped is not None:
                fam, enc, mv, gname, uni, atom, role = mapped
                r = g.resolved
                try:
                    bname = _FAM_TO_BASE.get(fam, "CMMI10")
                    new_font = replace(r.font, base_name=bname, family=fam, encoding=enc, mathvariant=mv)
                    new_sym = replace(r.symbol, glyph=gname, unicode=uni, atom=atom, role=role, base=gname)
                    g._resolved = replace(r, font=new_font, symbol=new_sym)
                    g._is_ot_math = True
                except Exception:
                    pass
            continue
        if not base.startswith("LMRoman") or not g.unicode_from_pdf:
            continue
        if g.unicode == g.unicode_from_pdf:
            continue
        u = g.unicode_from_pdf
        sym_name = None
        if len(u) == 1 and u.isascii():
            if u.isalpha():
                sym_name = u
            elif u.isdigit():
                sym_name = _DIGIT_NAMES[int(u)]
        r = g.resolved
        try:
            new_sym = replace(r.symbol, unicode=u, glyph=sym_name, base=sym_name) if sym_name else replace(r.symbol, unicode=u)
            g._resolved = replace(r, symbol=new_sym)
        except Exception:
            # Read-only helper fallback: consumers that use glyph_text still
            # get the correct character even if pdfmath's cache cannot be
            # mutated.  (Failures here must never stop the report.)
            pass


def is_math_family(family: str) -> bool:
    f = (family or "").lower()
    return f in MATH_FAMILIES or any(h in f for h in MATH_FAMILY_HINTS)


@dataclass
class Region:
    """A recognised mathematics region on a page."""

    id: int
    page: int
    style: str                      # "inline" or "display"
    bbox: tuple[float, float, float, float]   # TeX pt, bottom-left origin (pdfmath)
    glyph_ids: list[int]
    latex: str
    confidence: float = 0.0
    structural_confidence: float = 0.0
    spacing_confidence: float = 0.0
    unresolved: list[str] = field(default_factory=list)
    unknown_nodes: list[dict[str, Any]] = field(default_factory=list)
    source: str = "inline"
    flags: list[str] = field(default_factory=list)
    reps_y: float = 0.0
    reps_x: float = 0.0

    @property
    def x0(self) -> float:
        return self.bbox[0]

    @property
    def x1(self) -> float:
        return self.bbox[2]

    def bbox_top_left(self, page_height: float, scale: float) -> list[float]:
        x0, y0, x1, y1 = self.bbox
        return [round(x0 * scale, 2), round((page_height - y1) * scale, 2),
                round(x1 * scale, 2), round((page_height - y0) * scale, 2)]


@dataclass
class Row:
    """A visual text line: glyphs outside maths plus math region placeholders."""

    baseline: float
    items: list[Any] = field(default_factory=list)

    @property
    def x0(self) -> float:
        return min(float(i.x0) if hasattr(i, "x0") else float(i.x)
                   for i in self.items) if self.items else 0.0

    @property
    def x1(self) -> float:
        return max(float(i.x1) if hasattr(i, "x1") else float(i.x + i.width)
                   for i in self.items) if self.items else 0.0


@dataclass
class PageAnalysis:
    page: int
    width: float
    height: float
    glyphs: list[Any]
    rules: list[Rule]
    regions: list[Region]
    rows: list[Row]
    warnings: list[str] = field(default_factory=list)
    covered_glyph_ids: set[int] = field(default_factory=set)
    unaccounted_glyph_ids: set[int] = field(default_factory=set)

    def bbox_top_left(self, scale: float) -> list[float]:
        return [0.0, 0.0, round(self.width * scale, 2), round(self.height * scale, 2)]


def _as_latex(tree) -> str:
    res = to_latex(tree)
    if hasattr(res, "latex"):
        return res.latex
    if hasattr(res, "text"):
        return res.text
    return str(res)


def _tree_quality(tree) -> tuple[float, float, float, list[dict[str, Any]]]:
    """Return (confidence, structural, spacing, unknown_nodes)."""
    conf = 0.0
    structural = 0.0
    spacing = 0.0
    try:
        structural = float(tree.structural_confidence())
    except Exception:
        pass
    try:
        spacing = float(tree.spacing_confidence())
    except Exception:
        pass
    try:
        conf = float(tree.structural_confidence()) * float(tree.spacing_confidence())
    except Exception:
        conf = structural
    unknown: list[dict[str, Any]] = []
    try:
        from pdfmath.tree.nodes import Unknown
        for node in tree.walk():
            if isinstance(node, Unknown):
                unknown.append({"id": getattr(node, "node_id", None),
                                "reason": getattr(node, "reason", "unknown node")})
    except Exception:
        pass
    return conf, structural, spacing, unknown


def _parse_and_build(page: PageExtract, glyphs: list[Any], rules: list[Rule],
                     style: Style) -> tuple[str, float, float, float, list[str], list[dict[str, Any]]]:
    """Parse an explicit glyph/rule subset (not a bbox query)."""
    if not glyphs:
        return "", 0.0, 0.0, 0.0, ["empty region"], []
    sub = PageExtract(page=page.page, width=page.width, height=page.height,
                      glyphs=list(glyphs), rules=list(rules), warnings=list(page.warnings))
    try:
        _src, tree, _ctx = parse_region(sub, None, style)
        late = _as_latex(tree).strip()
        # pdfmath attaches a bar to the last base in "\bar{ab}" and outputs
        # "a \bar{b}".  The measured accent glyph is centred on the midpoint of
        # both letters, whereas a genuine \bar{b} would be centred on b alone.
        # Detect that geometric case and restore the grouped accent.
        accents = sorted([g for g in glyphs if g.unicode and unicodedata.combining(g.unicode[0])],
                         key=lambda g: g.x)
        applied = 0
        if accents and "\\bar" in late:
            nonacc = sorted([g for g in glyphs
                             if g.unicode and not unicodedata.combining(g.unicode[0])
                             and abs(g.y - accents[0].y) < 0.35 * accents[0].size],
                            key=lambda g: g.x)
            matches = list(re.finditer(
                r"(?:([A-Za-z0-9])\s*)?\\bar\s*\{\s*([A-Za-z0-9])\s*\}", late))
            applied = 0
            for ai, acc in enumerate(accents):
                if ai >= len(matches):
                    break
                ac = acc.x + acc.width / 2.0
                pair = None
                for k in range(len(nonacc) - 1):
                    c1 = nonacc[k]; c2 = nonacc[k + 1]
                    mid = ((c1.x + c1.width / 2.0) + (c2.x + c2.width / 2.0)) / 2.0
                    if (abs(ac - mid) < 0.7
                            and abs(ac - (c1.x + c1.width / 2.0)) > 0.6
                            and abs(ac - (c2.x + c2.width / 2.0)) > 0.6):
                        pair = (c1, c2)
                        break
                if pair is None:
                    continue
                m = matches[ai]
                if not m.group(1):
                    continue
                chars = glyph_text(pair[0]) + glyph_text(pair[1])
                if not chars or any(ch in "{}" + chr(92) for ch in chars):
                    continue
                # Replace the preceding single letter + "\bar{b}" with the
                # accent over both letters: "\bar{ab}".
                late = late[:m.start()] + r"\bar{" + chars + "}" + late[m.end():]
                applied += 1
                break  # offsets changed; one repair per region pass is enough
        if applied:
            late = late.strip()
        conf, structural, spacing, unknown = _tree_quality(tree)
        in_tree = set()
        try:
            for n in tree.walk():
                in_tree.update(n.prov.glyph_ids)
        except Exception:
            in_tree = {g.id for g in glyphs}
        unresolved = [f"glyph {g.id} ({g.unicode!r}, {g.font.base_name}) not represented in tree"
                      for g in glyphs if g.id not in in_tree]
        if not late:
            unresolved.append("parser produced empty LaTeX")
        return late, conf, structural, spacing, unresolved, unknown
    except Exception as exc:  # parser bug or unsupported construct
        return "", 0.0, 0.0, 0.0, [f"parser exception: {type(exc).__name__}: {exc}"], []


def _region_from_equation(
    page: PageExtract,
    eq: EquationRegion,
    style: Style,
    idx: int,
    source: str,
) -> Region:
    glyphs = [g for g in page.glyphs if g.id in set(eq.glyph_ids)]
    rules = [r for r in page.rules if r.bbox.cx >= eq.bbox.x0 - 0.1
             and r.bbox.cx <= eq.bbox.x1 + 0.1
             and r.bbox.cy >= eq.bbox.y0 - 0.1 and r.bbox.cy <= eq.bbox.y1 + 0.1]
    late, conf, structural, spacing, unresolved, unknown = _parse_and_build(
        page, glyphs, rules, style)
    rep = max(glyphs, key=lambda g: (round(g.size, 2), g.width)) if glyphs else None
    if glyphs and style == Style.DISPLAY:
        maxsize = max(g.size for g in glyphs)
        rel = [g for g in glyphs
               if g.size >= 0.9 * maxsize
               and (g.unicode or "") in MATH_RELATION_CHARS]
        if rel:
            rel_non_sim = [g for g in rel if (g.unicode or "") != "∼"]
            if rel_non_sim:
                rel = rel_non_sim
            # The main baseline of a displayed formula is the baseline of a
            # full-size relation symbol (not the largest glyph: a superscript
            # or radical can be taller).
            from collections import Counter
            counts = Counter(round(float(g.y), 2) for g in rel)
            reps_y = max(counts, key=counts.get)
        else:
            reps_y = _pick_rep_y(glyphs, 0.5 * (eq.bbox.y0 + eq.bbox.y1))
    else:
        reps_y = _pick_rep_y(glyphs, 0.5 * (eq.bbox.y0 + eq.bbox.y1))
    reps_x = float(eq.bbox.x0)
    return Region(
        id=idx, page=page.page, style="inline" if style == Style.TEXT else "display",
        bbox=tuple(eq.bbox.as_list()), glyph_ids=list(eq.glyph_ids), latex=late,
        confidence=conf, structural_confidence=structural,
        spacing_confidence=spacing, unresolved=unresolved, unknown_nodes=unknown,
        source=source, reps_y=reps_y, reps_x=reps_x,
    )


def _expand_inline_regions(page: PageExtract, inline_eqs: list[EquationRegion],
                           excluded: set[int]) -> list[dict[str, Any]]:
    """Attach orphan glyphs to inline regions with a global, deterministic rule.

    Two kinds of glyph are left behind by a baseline-run detector:

    * script-size math glyphs (limits above/below a big operator);
    * combining accents set in the text font over a math letter (``\\bar a``).

    Each orphan is attached to at most one region, chosen by the smallest
    geometric distance and bounded by the original region box.  No full-size
    math glyph from a neighbouring line is ever absorbed.
    """
    glyphs = {g.id: g for g in page.glyphs}
    infos: list[dict[str, Any]] = []
    used: set[int] = set(excluded)
    for eq in inline_eqs:
        ids = set(eq.glyph_ids)
        used |= ids
        gs = [glyphs[i] for i in ids if i in glyphs]
        infos.append({
            "eq": eq, "ids": set(ids), "bbox": list(eq.bbox.as_list()),
            "maxsize": max((g.size for g in gs), default=12.0),
            "reps_y": (max(gs, key=lambda g: (round(g.size, 2), g.width)).y if gs else 0.0),
            "added": [],
        })

    for g in page.glyphs:
        if g.id in used or not g.unicode or not g.unicode.strip():
            continue
        gx0, gy0, gx1, gy1 = g.bbox.as_list()
        is_combining = unicodedata.combining(g.unicode[0]) != 0
        best = None
        best_score = None
        for idx, info in enumerate(infos):
            bx0, by0, bx1, by1 = info["bbox"]
            maxsize = info["maxsize"]
            if is_combining:
                if not (bx0 - 1.5 <= g.x <= bx1 + 1.5):
                    continue
                # A combining accent sits above an existing glyph in the
                # region (never 8pt below a separate formula line above).
                cands = [glyphs[gid] for gid in info["ids"]
                         if gid in glyphs
                         and not (glyphs[gid].unicode and unicodedata.combining(glyphs[gid].unicode[0]))
                         and glyphs[gid].x - 2.0 <= g.x + g.width
                         and g.x <= glyphs[gid].x + glyphs[gid].width + 2.0
                         and 0.0 <= g.y - glyphs[gid].y <= 0.85 * maxsize]
                if not cands:
                    continue
                best_base = min(cands, key=lambda b: abs((b.x + b.width / 2.0) - (gx0 + gx1) / 2.0) + abs(g.y - b.y))
                score = abs((best_base.x + best_base.width / 2.0) - (gx0 + gx1) / 2.0) + max(0.0, g.y - (best_base.y + best_base.height))
            elif (is_math_family((g.font.family or "") + " " + (g.font.base_name or ""))
                  and (g.size < 0.9 * maxsize
                       or (g.unicode in ".,;:"
                           and not (gy1 < by0 - 1.5 or gy0 > by1 + 1.5)))):
                # Punctuation is often split off the formula by the baseline
                # detector (e.g. ",...," or a sentence-final period).  Allow
                # it a slightly wider horizontal reach than a script glyph.
                cmex_gs = [
                    glyphs[gid] for gid in info["ids"]
                    if gid in glyphs and (glyphs[gid].font.base_name or "").startswith("CMEX")
                ]
                has_cmex = bool(cmex_gs)
                near_cmex = any(
                    g.x + g.width >= op.x - 1.2 * maxsize
                    and g.x <= op.x + op.width + 1.2 * maxsize
                    for op in cmex_gs
                )
                hpad = (0.6 * maxsize if g.unicode in ".,;:"
                        else 1.2 * maxsize if near_cmex
                        else 2.0)
                if gx1 < bx0 - hpad or gx0 > bx1 + hpad:
                    continue
                vgap = max(0.0, by0 - gy1, gy0 - by1)
                if vgap > 0.6 * maxsize:
                    continue
                # Without a tall CMEX operator or horizontal rule, a script glyph
                # cannot belong to a baseline 10+ pt away (stops a line's big-op
                # lower limit from attaching to the prose formula below it).
                if g.size < 0.85 * maxsize and not has_cmex:
                    dy_down = info["reps_y"] - g.y
                    dy_up = g.y - info["reps_y"]
                    if dy_down > 0.55 * maxsize or dy_up > 0.85 * maxsize:
                        has_rule_here = any(
                            bx0 - 1.0 <= ru.bbox.cx <= bx1 + 1.0
                            and by0 - 2.0 <= ru.bbox.cy <= by1 + 2.0
                            for ru in page.rules
                        )
                        if not has_rule_here:
                            continue
                if g.size < 0.62 * maxsize and (info["reps_y"] > gy1 or gx0 < bx0 - 0.5):
                    # A second-order superscript (scriptscriptstyle) cannot hang
                    # below the bottom of a body-size line above; it belongs to
                    # a script-size base on its own line.
                    has_script_peer = any(
                        glyphs[gid].size < 0.85 * maxsize
                        and abs(g.y - glyphs[gid].y) <= 0.55 * maxsize
                        for gid in info["ids"] if gid in glyphs
                    )
                    if not has_script_peer:
                        continue
                # prefer vertically closest, then horizontally inside
                hgap = max(0.0, bx0 - gx1, gx0 - bx1)
                score = vgap + 0.25 * hgap
            else:
                continue
            if best_score is None or score < best_score:
                best_score, best = score, idx
        if best is not None and best_score is not None and best_score <= 1.2 * infos[best]["maxsize"]:
            infos[best]["ids"].add(g.id)
            infos[best]["added"].append(g.id)
            b = infos[best]["bbox"]
            b[0] = min(b[0], gx0); b[1] = min(b[1], gy0)
            b[2] = max(b[2], gx1); b[3] = max(b[3], gy1)
            used.add(g.id)

    # Script limits often contain non-math-font tokens such as "=" and "0"/"1"
    # in CMR8/LMRoman8 right next to a CMMI8/CMSY8 glyph (e.g. \sum_{i=0}^{n}).
    # Extend each region along already-owned script glyphs on the exact same
    # baseline until closure; requiring an existing script-baseline neighbour
    # prevents accidentally absorbing prose digits or footnote numbers.
    script_changed = True
    while script_changed:
        script_changed = False
        for info in infos:
            maxsize = info["maxsize"]
            script_peers = [glyphs[gid] for gid in info["ids"]
                            if gid in glyphs and glyphs[gid].size < 0.85 * maxsize]
            if not script_peers:
                continue
            for g in page.glyphs:
                if g.id in used or not g.unicode or not g.unicode.strip():
                    continue
                if g.size >= 0.85 * maxsize:
                    continue
                if unicodedata.combining(g.unicode[0]):
                    continue
                base_name = (g.font.base_name or "")
                if not (is_math_family((g.font.family or "") + " " + base_name)
                        or base_name.startswith(("CMR", "LMRoman"))):
                    continue
                gx0, gy0, gx1, gy1 = g.bbox.as_list()
                hit = any(
                    abs(g.y - s.y) <= 1.2
                    and max(g.x - (s.x + s.width), s.x - (g.x + g.width)) <= 0.45 * maxsize
                    for s in script_peers
                )
                if hit:
                    info["ids"].add(g.id)
                    info["added"].append(g.id)
                    b = info["bbox"]
                    b[0] = min(b[0], gx0); b[1] = min(b[1], gy0)
                    b[2] = max(b[2], gx1); b[3] = max(b[3], gy1)
                    used.add(g.id)
                    script_peers.append(g)
                    script_changed = True
            # Also pick up a stacked superscript (e.g. "(1)" in CMR8 sitting
            # directly over subscript "n" in A_n^{(1)} / S_n^{(1)}).
            for g in page.glyphs:
                if g.id in used or not g.unicode or not g.unicode.strip():
                    continue
                if g.size >= 0.85 * maxsize or unicodedata.combining(g.unicode[0]):
                    continue
                base_name = (g.font.base_name or "")
                if not (is_math_family((g.font.family or "") + " " + base_name)
                        or base_name.startswith(("CMR", "LMRoman"))):
                    continue
                gx0, gy0, gx1, gy1 = g.bbox.as_list()
                if any(abs(gx0 - s.x) <= 0.65 * maxsize
                       and 0.0 < g.y - s.y <= 0.65 * maxsize
                       for s in script_peers):
                    info["ids"].add(g.id)
                    info["added"].append(g.id)
                    b = info["bbox"]
                    b[0] = min(b[0], gx0); b[1] = min(b[1], gy0)
                    b[2] = max(b[2], gx1); b[3] = max(b[3], gy1)
                    used.add(g.id)
                    script_peers.append(g)
                    script_changed = True

    return infos


def _trim_lm_text_edges(gs: list[Any]) -> list[Any]:
    """Remove a Latin-Modern *text-font* delimiter/ punctuation from region edges.

    In xdvipdfmx lectures the body text is LMRoman (often LMRoman-Italic inside
    a theorem) while real math punctuation is Computer Modern (CMR).  The
    baseline detector sometimes grows an inline region over a text-font closing
    parenthesis, producing ``... \\mathit{)}`` — impossible to match the
    original LMRoman glyph.  Trim such text-font edge glyphs back to prose.
    """
    if not gs:
        return gs
    gs = sorted(gs, key=lambda g: g.x)

    def is_lm_text_edge(g) -> bool:
        base = (g.font.base_name or "")
        return (base.startswith("LMRoman")
                and (g.unicode or "") in "(),.;:!?[]")

    while gs and is_lm_text_edge(gs[0]):
        gs = gs[1:]
    while gs and is_lm_text_edge(gs[-1]):
        gs = gs[:-1]
    return gs


ACCENT_CHARS = set("\u00af\u02c6\u02c7\u02c9\u02ca\u02cb\u02d8\u02d9\u02da\u02dc\u00b4\u0302\u0303\u0304")


def _is_accent_glyph(g) -> bool:
    u = getattr(g, "unicode", None) or ""
    return bool(u) and (unicodedata.combining(u[0]) != 0 or u[0] in ACCENT_CHARS)


def _pick_rep_y(glyphs: list[Any], fallback: float = 0.0) -> float:
    """Pick the text baseline representative y for a region.

    CMEX10 tall operators (\\sum, \\prod, \\bigcap, huge delimiters) have their
    pdfminer y near the top of the glyph rather than the equation baseline, so
    prefer non-CMEX, non-combining full-size glyphs when available.
    """
    if not glyphs:
        return fallback
    ordinary = [
        g for g in glyphs
        if not (g.font.base_name or "").startswith("CMEX")
        and not _is_accent_glyph(g)
    ]
    pool = ordinary if ordinary else glyphs
    maxsize = max(g.size for g in pool)
    full = [g for g in pool if g.size >= 0.85 * maxsize] or pool
    from collections import Counter
    counts = Counter(round(float(g.y), 2) for g in full)
    best_count = max(counts.values())
    tied_ys = {y for y, c in counts.items() if c == best_count}
    cands = [g for g in full if round(float(g.y), 2) in tied_ys]
    # On ties (e.g. "\sim =" where ~ floats 3.8pt above =), prefer CMR/CMMI
    # over CMSY so the relation baseline (=) wins over the floating tilde.
    rep = max(cands, key=lambda g: (
        round(g.size, 2),
        not (g.font.base_name or "").startswith("CMSY"),
        g.width,
    ))
    return float(rep.y)


def _split_on_intervening_prose(
    seg: list[Any],
    all_glyphs: list[Any],
    owned_ids: set[int],
    body_size: float,
) -> list[list[Any]]:
    """Split an inline segment if unowned prose glyphs sit horizontally between parts."""
    if len(seg) < 2:
        return [seg] if seg else []
    seg_sorted = sorted(seg, key=lambda g: g.x)
    sy0 = min(g.y for g in seg_sorted)
    sy1 = max(g.y + g.height for g in seg_sorted)
    has_cmex_seg = any((g.font.base_name or "").startswith("CMEX") for g in seg_sorted)
    pad_below = (1.0 if has_cmex_seg else 0.35) * body_size
    prose = [
        g for g in all_glyphs
        if g.id not in owned_ids
        and g.unicode and g.unicode.strip()
        and sy0 - pad_below <= g.y <= sy1 + 0.35 * body_size
        and g.size >= 0.8 * body_size
    ]
    out: list[list[Any]] = []
    cur: list[Any] = [seg_sorted[0]]
    cur_x1 = seg_sorted[0].x + seg_sorted[0].width
    for g in seg_sorted[1:]:
        gap = g.x - cur_x1
        has_intervening = ((g.unicode or "") == "√" and (cur[-1].unicode or "") == "√"
                           and gap > 1.0)
        if gap > 0.6 * body_size:
            has_intervening = has_intervening or any(
                cur_x1 - 0.5 <= pg.x and (pg.x + pg.width) <= g.x + 0.5
                for pg in prose
            )
        if has_intervening:
            out.append(cur)
            cur = [g]
            cur_x1 = g.x + g.width
        else:
            cur.append(g)
            cur_x1 = max(cur_x1, g.x + g.width)
    if cur:
        out.append(cur)
    return out


def _split_on_lm_text_punctuation(
    gs: list[Any],
    *,
    multiline: bool = False,
) -> list[list[Any]]:
    """Split an inline region at LMRoman text-font punctuation.

    Such a glyph is prose punctuation inside/around a formula (e.g. the
    parenthesis in ``... in H ( ... in H )``) — real math delimiters in these
    xdvipdfmx documents are CMR.  The punctuation glyph becomes ordinary text
    again; the remaining math pieces are parsed separately.
    """
    if not gs:
        return []
    if multiline:
        maxsize = max(g.size for g in gs)
        big = [g for g in gs if g.size >= 0.85 * maxsize
               and not (g.font.base_name or "").startswith("CMEX")]
        baselines: list[float] = []
        for g in sorted(big, key=lambda g: -g.y):
            if not baselines or abs(g.y - baselines[-1]) > 0.6 * maxsize:
                baselines.append(float(g.y))
        has_cmex_delim = any(
            (g.font.base_name or "").startswith("CMEX")
            and ((g.unicode or "") in "()[]{}|" or g.height > 1.6 * maxsize)
            for g in gs
        )
        if len(baselines) >= 2 and not has_cmex_delim:
            rows: list[list[Any]] = [[] for _ in baselines]
            for g in gs:
                li = min(range(len(baselines)), key=lambda i: abs(g.y - baselines[i]))
                rows[li].append(g)
            multi_out: list[list[Any]] = []
            for row in rows:
                multi_out.extend(_split_on_lm_text_punctuation(row, multiline=False))
            return multi_out
    out: list[list[Any]] = []
    cur: list[Any] = []
    for g in sorted(gs, key=lambda g: g.x):
        base = (g.font.base_name or "")
        # Any LMRoman glyph inside a math region is text, not a math letter:
        # real math in xdvipdfmx documents uses CM math fonts.  Split it back
        # to prose (e.g. the words "for all" / "if" inside a display).
        is_punct = base.startswith("LMRoman")
        if is_punct:
            if cur:
                out.append(cur); cur = []
        else:
            cur.append(g)
    if cur:
        out.append(cur)
    return out


def _build_cases_latex(
    page: PageExtract,
    eq: EquationRegion,
) -> Optional[tuple[str, list[int], float]]:
    """Reconstruct a displayed ``\\begin{cases} ... \\end{cases}`` equation.

    Returns ``(latex, kept_glyph_ids, reps_y)`` or ``None`` if ``eq`` is not a
    single-left-brace cases display.
    """
    glyph_by_id = {g.id: g for g in page.glyphs}
    gs = [glyph_by_id[i] for i in eq.glyph_ids if i in glyph_by_id]
    braces = [g for g in gs
              if (g.font.base_name or "").startswith("CMEX") and (g.unicode or "") == "{"]
    if len(braces) != 1:
        return None
    if any((g.font.base_name or "").startswith("CMEX") and (g.unicode or "") == "}" for g in gs):
        return None
    brace = braces[0]
    ordinary = [g for g in gs if g is not brace and g.unicode and g.unicode.strip()]
    if not ordinary:
        return None
    maxsize = max(g.size for g in ordinary)

    # Prune any glyphs belonging to a separate paragraph below the brace
    # (e.g. a \sum on the line below L6 p5's cases).
    rhs_big = [g for g in ordinary
               if g.x > brace.x + brace.width - 0.5
               and g.size >= 0.85 * maxsize
               and (g.unicode or "") != "√"
               and not (g.font.base_name or "").startswith("CMEX")
               and brace.y - 3.2 * maxsize <= g.y <= brace.y + 0.5 * maxsize]
    row_ys: list[float] = []
    for g in sorted(rhs_big, key=lambda g: -g.y):
        if not row_ys or abs(g.y - row_ys[-1]) > 0.65 * maxsize:
            row_ys.append(float(g.y))
    if len(row_ys) < 2:
        return None

    min_keep_y = min(row_ys) - 0.6 * maxsize
    kept = [g for g in gs if g.y >= min_keep_y]
    kept_ids = [g.id for g in kept]

    lhs_gs = [g for g in kept if g is not brace and g.x + g.width <= brace.x + 1.0]
    rhs_gs = [g for g in kept if g is not brace and g.x >= brace.x + brace.width - 1.0]
    if not rhs_gs:
        return None

    def _parse_chunk(chunk_gs: list[Any], style: Style) -> str:
        if not chunk_gs:
            return ""
        chunk_sorted = sorted(chunk_gs, key=lambda g: g.x)
        # Split out pure LMRoman prose words (like "if", "otherwise") inside
        # a cases cell so pdfmath does not mis-typeset them.
        parts: list[str] = []
        cur_m: list[Any] = []
        cur_t: list[Any] = []

        def _flush_m():
            if not cur_m:
                return
            ub = BBox.union([g.bbox for g in cur_m])
            rs = [ru for ru in page.rules
                  if ub.x0 - 0.5 <= ru.bbox.cx <= ub.x1 + 0.5
                  and ub.y0 - 2.0 <= ru.bbox.cy <= ub.y1 + 2.0]
            late, _, _, _, _, _ = _parse_and_build(page, cur_m, rs, style)
            if late:
                parts.append(late)
            cur_m.clear()

        def _flush_t():
            if not cur_t:
                return
            txt = "".join(glyph_text(g) for g in cur_t)
            is_it = any("Italic" in (g.font.base_name or "") or "TI" in (g.font.base_name or "")
                        for g in cur_t)
            tail_sp = " " if txt and txt[-1].isalpha() else ""
            parts.append((r"\textit{" if is_it else r"\text{") + txt + tail_sp + "}")
            cur_t.clear()

        for g in chunk_sorted:
            if (g.font.base_name or "").startswith("LMRoman"):
                _flush_m()
                cur_t.append(g)
            else:
                _flush_t()
                cur_m.append(g)
        _flush_m()
        _flush_t()
        return " ".join(parts)

    from pdfmath.geometry.bbox import BBox
    lhs_latex = _parse_chunk(lhs_gs, Style.DISPLAY)

    # Assign every RHS glyph to one of the row_ys baselines.
    # Full-size glyphs snap to their baseline; smaller scripts/radicals snap
    # to the row whose horizontal+vertical span is closest.
    rows_gs: list[list[Any]] = [[] for _ in row_ys]
    for g in rhs_big:
        li = min(range(len(row_ys)), key=lambda i: abs(g.y - row_ys[i]))
        rows_gs[li].append(g)
    big_set = {g.id for g in rhs_big}
    for g in rhs_gs:
        if g.id in big_set:
            continue
        # Prefer a row with a small glyph or rule near this x/y, otherwise nearest baseline.
        li = min(
            range(len(row_ys)),
            key=lambda i: (
                0.0 if row_ys[i] - 0.35 * maxsize <= g.y <= row_ys[i] + 1.05 * maxsize
                else abs(g.y - row_ys[i])
            ),
        )
        rows_gs[li].append(g)

    case_lines: list[str] = []
    for rgs in rows_gs:
        if not rgs:
            continue
        # Split row into columns at a wide horizontal gap (>= 1.4 * maxsize)
        # between consecutive clusters.  \begin{cases} only permits 2 columns
        # (at most one "&" per row), so split only at the widest column gap
        # when one exists.
        rgs_sorted = sorted(rgs, key=lambda g: g.x)
        best_split = None
        best_gap = 0.85 * maxsize
        cur_x1 = rgs_sorted[0].x + rgs_sorted[0].width
        for idx, g in enumerate(rgs_sorted[1:], 1):
            gap = g.x - cur_x1
            if gap >= best_gap:
                best_gap = gap
                best_split = idx
            cur_x1 = max(cur_x1, g.x + g.width)
        if best_split is not None:
            cols = [rgs_sorted[:best_split], rgs_sorted[best_split:]]
        else:
            cols = [rgs_sorted]
        col_strs = [_parse_chunk(c, Style.TEXT) for c in cols]
        case_lines.append(" & ".join(s for s in col_strs if s))

    if len(case_lines) < 2:
        return None
    full_latex = ((lhs_latex + " ") if lhs_latex else "") + r"\begin{cases} " + r" \\ ".join(case_lines) + r" \end{cases}"
    lhs_big = [g for g in lhs_gs if g.size >= 0.85 * maxsize and not (g.font.base_name or "").startswith("CMEX")]
    reps_y = _pick_rep_y(lhs_big, row_ys[0]) if lhs_big else row_ys[0]
    return full_latex, kept_ids, reps_y


def analyze_page(page: PageExtract, body_size: Optional[float] = None) -> PageAnalysis:
    """Detect maths regions and build the text rows of one page."""
    normalise_lm_unicodes(page)
    warnings: list[str] = []
    all_glyphs = list(page.glyphs)
    glyph_by_id = {g.id: g for g in all_glyphs}

    # --- displayed equations: only accept genuinely centred displays ---------
    display_candidates = find_displayed_equations(page)
    displays: list[EquationRegion] = []
    for eq in display_candidates:
        center = 0.5 * (eq.bbox.x0 + eq.bbox.x1)
        if abs(center - page.width / 2.0) > 0.05 * page.width:
            # a list / indented display-looking paragraph, not a display formula
            continue
        displays.append(eq)

    # A display can swallow a small floating script line from the next *prose*
    # line.  Example: Lecture 2 p2, the isolated "−1" of "b^{-1}" sits 4 pt
    # above its prose baseline but >10 pt below the display, and pdfmath's
    # display detector treats that small math-font line as part of the display.
    # It then mis-parses the display ("bb =_{-} ...").  If a script-size glyph
    # sits just above a prose line whose horizontal span covers it, it belongs
    # to that prose line, not to the display.
    if displays:
        from pdfmath.geometry.bbox import BBox
        text_body = body_size or _body_text_size(page.glyphs)
        all_lines = _lines(page, tol=max(0.05, 0.02 * text_body))
        prose_lines = [ln for ln in all_lines
                       if ln.math_ratio < 0.45 and len(ln.glyphs) > 5]
        pruned: list[EquationRegion] = []
        for eq in displays:
            eq_gs = [glyph_by_id[i] for i in eq.glyph_ids if i in glyph_by_id]
            eq_body_ys = [g.y for g in eq_gs
                          if g.size >= 0.85 * text_body
                          and not (g.font.base_name or "").startswith("CMEX")
                          and (g.unicode or "") not in ("□", "■")
                          and not _is_accent_glyph(g)]
            eq_min_body_y = min(eq_body_ys) if eq_body_ys else eq.bbox.y0
            keep = []
            for gid in eq.glyph_ids:
                g = glyph_by_id.get(gid)
                if g is None:
                    continue
                foreign = False
                is_cmex_op = (g.font.base_name or "").startswith("CMEX")
                if (g.y < 72.0 and g.size <= 0.85 * text_body
                        and (g.unicode or "").isdigit()):
                    # Lone page-number footer (e.g. "1" at y=68.7 under a low display).
                    foreign = True
                elif ((g.unicode or "") in ("□", "■")
                      and eq_min_body_y - g.y > 0.6 * text_body):
                    # End-of-proof QED square on a lower baseline belongs to prose.
                    foreign = True
                elif g.size < 0.9 * text_body or _is_accent_glyph(g):
                    for ln in prose_lines:
                        dy = g.y - ln.baseline
                        if (0.0 < dy <= 0.55 * text_body
                                and ln.bbox.x0 - 2.0 <= g.x <= ln.bbox.x1 + 2.0):
                            foreign = True
                            break
                elif is_cmex_op and eq_min_body_y - g.y > 1.2 * text_body:
                    for ln in prose_lines:
                        dy = g.y - ln.baseline
                        if (0.0 < dy <= 1.0 * text_body
                                and ln.bbox.x0 - 2.0 <= g.x <= ln.bbox.x1 + 2.0):
                            foreign = True
                            break
                if not foreign:
                    keep.append(gid)
            keep_set = set(keep)
            if len(keep) != len(eq.glyph_ids) and keep:
                gs = [glyph_by_id[i] for i in keep]
                ev = dict(eq.evidence)
                ev["n_glyphs"] = len(keep)
                ev["pruned_prose_scripts"] = len(eq.glyph_ids) - len(keep)
                eq = EquationRegion(bbox=BBox.union([g.bbox for g in gs]),
                                    glyph_ids=keep, rule_ids=list(eq.rule_ids),
                                    confidence=eq.confidence, evidence=ev,
                                    style=eq.style)
            if len(eq.glyph_ids) >= 2:
                pruned.append(eq)
        displays = pruned

    inline_candidates = find_inline_math(page, body_size=body_size, exclude=[])
    display_glyph_set: set[int] = set()
    for eq in displays:
        display_glyph_set.update(eq.glyph_ids)

    inline_eqs: list[EquationRegion] = []
    for eq in inline_candidates:
        ids = set(eq.glyph_ids)
        if ids and ids <= display_glyph_set:
            continue  # already covered by a display region
        if ids & display_glyph_set:
            # partial overlap: give precedence to the display, trim the rest
            if len(ids - display_glyph_set) <= 1:
                continue
        inline_eqs.append(eq)

    regions: list[Region] = []
    for eq in displays:
        from .diagram import build_diagram_latex
        diagram_latex = build_diagram_latex(page, eq)
        if diagram_latex:
            glyphs = [g for g in page.glyphs if g.id in set(eq.glyph_ids)]
            maxsize = max((g.size for g in glyphs), default=12.0)
            largest = [g for g in glyphs if g.size >= 0.85 * maxsize]
            # Xy-pic sets the matrix box's baseline at its top row.  Measure
            # the same way so the layout calibrator aligns the whole diagram.
            reps_y = max(g.y for g in largest) if largest else 0.5 * (eq.bbox.y0 + eq.bbox.y1)
            regions.append(Region(
                id=len(regions), page=page.page, style="diagram",
                bbox=tuple(eq.bbox.as_list()), glyph_ids=list(eq.glyph_ids),
                latex=diagram_latex, confidence=1.0,
                structural_confidence=1.0, spacing_confidence=1.0,
                source="xymatrix-reconstruction", flags=["xymatrix"],
                reps_y=float(reps_y),
                reps_x=float(eq.bbox.x0),
            ))
            continue
        cases_res = _build_cases_latex(page, eq)
        if cases_res is not None:
            cases_latex, kept_ids, cases_reps_y = cases_res
            kept_gs = [glyph_by_id[i] for i in kept_ids if i in glyph_by_id]
            cb = BBox.union([g.bbox for g in kept_gs]) if kept_gs else eq.bbox
            # Update display_glyph_set so pruned lines below can become inline math.
            display_glyph_set -= (set(eq.glyph_ids) - set(kept_ids))
            regions.append(Region(
                id=len(regions), page=page.page, style="display",
                bbox=tuple(cb.as_list()), glyph_ids=kept_ids,
                latex=cases_latex, confidence=1.0,
                structural_confidence=1.0, spacing_confidence=1.0,
                source="cases-reconstruction", flags=["cases"],
                reps_y=float(cases_reps_y),
                reps_x=float(cb.x0),
            ))
            continue
        regions.append(_region_from_equation(page, eq, Style.DISPLAY, len(regions), "display"))

    # Expand inline regions with orphan script/accent glyphs.
    infos = _expand_inline_regions(page, inline_eqs, display_glyph_set)
    from pdfmath.geometry.bbox import BBox
    body_est = body_size or _body_text_size(page.glyphs)
    for info in infos:
        eq = info["eq"]
        x0, y0, x1, y1 = info["bbox"]
        eq = EquationRegion(bbox=BBox(x0, y0, x1, y1),
                            glyph_ids=sorted(info["ids"]),
                            rule_ids=list(eq.rule_ids),
                            confidence=eq.confidence, evidence=dict(eq.evidence),
                            style=eq.style)
        ids = set(eq.glyph_ids)
        if ids & display_glyph_set:
            continue  # display takes precedence; never duplicate glyphs
        gs = [glyph_by_id[i] for i in eq.glyph_ids if i in glyph_by_id]
        raw_segments = _split_on_lm_text_punctuation(gs)
        segments: list[list[Any]] = []
        for rseg in raw_segments:
            segments.extend(_split_on_intervening_prose(
                rseg, all_glyphs, ids | display_glyph_set, body_est))
        is_expanded = bool(info["added"])
        for seg in segments:
            seg_ids = {g.id for g in seg}
            bbox = BBox(min(g.x for g in seg), min(g.y for g in seg),
                        max(g.x + g.width for g in seg),
                        max(g.y + g.height for g in seg))
            rs = [r for r in page.rules
                  if r.bbox.cx >= bbox.x0 - 0.1 and r.bbox.cx <= bbox.x1 + 0.1
                  and r.bbox.cy >= bbox.y0 - 0.1 and r.bbox.cy <= bbox.y1 + 0.1]
            late, conf, structural, spacing, unresolved, unknown = _parse_and_build(
                page, seg, rs, Style.TEXT)
            regions.append(Region(
                id=len(regions), page=page.page, style="inline",
                bbox=tuple(bbox.as_list()), glyph_ids=list(seg_ids), latex=late,
                confidence=conf, structural_confidence=structural,
                spacing_confidence=spacing, unresolved=unresolved,
                unknown_nodes=unknown,
                source=("inline-expanded" if is_expanded else "inline")
                if len(segments) == 1 else "inline-split",
                reps_y=_pick_rep_y(seg, 0.5 * (bbox.y0 + bbox.y1)),
                reps_x=float(bbox.x0),
            ))

    # --- recover orphan math glyphs ------------------------------------------
    # The baseline detectors are deliberately conservative: a lone `R`, the
    # QED `□`, a `\sigma` after a larger region, a sentence-final `,` ... can
    # be left outside every region.  Falling through as prose would then put a
    # Unicode math glyph into the .tex and break pdflatex.  Each orphan that is
    # a math-font glyph is therefore parsed as its own tiny math region.  A
    # CM-font operator/punctuation glyph is only recovered when it sits beside
    # an existing math region (so ordinary prose parentheses are untouched).
    covered_now: set[int] = set()
    for r in regions:
        covered_now.update(r.glyph_ids)

    def _near_region(g) -> bool:
        gx0, gy0, gx1, gy1 = g.bbox.as_list()
        for r in regions:
            bx0, by0, bx1, by1 = r.bbox
            if gy1 < by0 - 2.0 or gy0 > by1 + 2.0:
                continue
            if not (gx1 < bx0 - 12.0 or gx0 > bx1 + 12.0):
                return True
        return False

    orphan_gs = []
    has_lm_text = any((g.font.base_name or "").startswith("LMRoman") for g in all_glyphs)
    for g in all_glyphs:
        if g.id in covered_now or not g.unicode or not g.unicode.strip():
            continue
        if unicodedata.combining(g.unicode[0]):
            continue  # a combining mark alone is not a formula
        # In a pdfTeX/CM document a stray CM-font "=" or "," set as text still
        # renders with the same glyph as in the original.  In an xdvipdfmx /
        # Latin-Modern document text is LMRoman, so a CM operator left outside
        # a region would come back in the wrong font; recover it as math too.
        if is_math_family((g.font.family or "") + " " + (g.font.base_name or "")) or (
                has_lm_text
                and not (g.font.base_name or "").startswith("LMRoman")
                and (g.unicode in MATH_CM_OPERATORS
                     or (g.font.base_name or "").startswith("CMR"))):
            orphan_gs.append(g)

    # In LM-text documents an uncovered CMR (upright CM) run is usually a
    # math operator name such as "Aut", "GL" or "Hom" typeset with
    # \mathrm{...}.  Group adjacent CMR glyphs so pdfmath can serialize the
    # whole word; parsing single letters would turn them into math italics.
    # Sort by baseline first: sorting only by x interleaves glyphs from other
    # lines and can split a CM-roman word such as GL/Aut into several groups.
    # Cluster orphan CMR glyphs by baseline row first, then sort strictly left
    # to right within each row so tiny sub-pixel y differences never put a
    # rightmost glyph before a leftmost glyph (giving a negative gap <= 1.8).
    cmr_raw = sorted([g for g in orphan_gs
                      if (g.font.base_name or "").startswith("CMR")],
                     key=lambda g: -g.y)
    cmr_rows: list[list[Any]] = []
    for g in cmr_raw:
        if cmr_rows and abs(g.y - cmr_rows[-1][0].y) <= 0.8:
            cmr_rows[-1].append(g)
        else:
            cmr_rows.append([g])
    cmr_groups: list[list[Any]] = []
    for crow in cmr_rows:
        crow.sort(key=lambda g: g.x)
        cur_grp: list[Any] = []
        for g in crow:
            if (cur_grp
                    and -1.0 <= g.x - (cur_grp[-1].x + cur_grp[-1].width) <= 1.8):
                cur_grp.append(g)
            else:
                if cur_grp:
                    cmr_groups.append(cur_grp)
                cur_grp = [g]
        if cur_grp:
            cmr_groups.append(cur_grp)
    other_orphans = [g for g in orphan_gs
                     if not (g.font.base_name or "").startswith("CMR")]

    from pdfmath.geometry.bbox import BBox
    for group in [[g] for g in other_orphans] + cmr_groups:
        g = group[0]
        late, conf, structural, spacing, unresolved, unknown = _parse_and_build(
            page, group, [], Style.TEXT)
        if not late:
            continue  # leave it as prose + warning rather than guessing
        # A recovered orphan keeps its original size: scripts recovered out of
        # a formula are CMMI8/CMMI6, but a bare TEXT parse would rebuild them
        # at CMMI12.  Select the TeX style explicitly.
        body_for_size = body_size or _body_text_size(page.glyphs)
        if g.size < 0.55 * body_for_size:
            late = r"\scriptscriptstyle " + late
        elif g.size < 0.85 * body_for_size:
            late = r"\scriptstyle " + late
        bbox = BBox.union([x.bbox for x in group])
        regions.append(Region(
            id=len(regions), page=page.page, style="inline",
            bbox=tuple(bbox.as_list()), glyph_ids=[x.id for x in group], latex=late,
            confidence=conf, structural_confidence=structural,
            spacing_confidence=spacing, unresolved=unresolved,
            unknown_nodes=unknown, source="orphan-glyph",
            reps_y=float(g.y), reps_x=float(g.x),
        ))

    # A display is parsed as one glyph set; if it contains LMRoman text-font
    # words ("for all", "if", ...), pdfmath serialises them as \\mathit and the
    # rebuild uses CMTI instead of the original LMRoman italic.  Split every
    # region that contains such text glyphs into math-only runs + prose glyphs.
    split_regions: list[Region] = []
    for r in regions:
        if r.source == "diagram":
            split_regions.append(r)
            continue
        gs = [glyph_by_id[i] for i in r.glyph_ids if i in glyph_by_id]
        if not any((g.font.base_name or "").startswith("LMRoman") for g in gs):
            split_regions.append(r)
            continue
        # Never split a \begin{cases} display containing a CMEX left brace at
        # embedded LMRoman text words (e.g. "if", "otherwise"): splitting it
        # destroys the brace and breaks multiline limits inside cases.
        if r.style == "display" and any(
            (g.font.base_name or "").startswith("CMEX") and (g.unicode or "") == "{"
            for g in gs
        ):
            split_regions.append(r)
            continue
        segs = _split_on_lm_text_punctuation(gs, multiline=(r.style == "display"))
        for seg in segs:
            bbox = BBox(min(g.x for g in seg), min(g.y for g in seg),
                        max(g.x + g.width for g in seg),
                        max(g.y + g.height for g in seg))
            style = Style.DISPLAY if r.style == "display" else Style.TEXT
            rs = [rule for rule in page.rules
                  if bbox.x0 - 0.1 <= rule.bbox.cx <= bbox.x1 + 0.1
                  and bbox.y0 - 0.1 <= rule.bbox.cy <= bbox.y1 + 0.1]
            late, conf, structural, spacing, unresolved, unknown = _parse_and_build(
                page, seg, rs, style)
            rep = max(seg, key=lambda g: (round(g.size, 2), g.width))
            split_regions.append(Region(
                id=len(split_regions), page=page.page, style=r.style,
                bbox=tuple(bbox.as_list()), glyph_ids=[g.id for g in seg],
                latex=late, confidence=conf, structural_confidence=structural,
                spacing_confidence=spacing, unresolved=unresolved,
                unknown_nodes=unknown, source="lm-text-split",
                reps_y=_pick_rep_y(seg, float(rep.y)), reps_x=float(bbox.x0),
            ))
    regions = split_regions

    # An earlier detector can leave the upright prefix of an operator name
    # (e.g. the CMR "GL" of \mathrm{GL}_n(k)) outside the inline region, while
    # the following subscript n becomes a region of its own.  Orphan recovery
    # then adds "GL" as a separate \mathrm{GL} region.  Merge such a CMR word
    # back with the immediately adjacent inline region so pdfmath can parse
    # \mathrm{GL}_{n}(k) as one expression instead of a loose CMMI8 n.
    changed = True
    while changed:
        changed = False
        for i, o in enumerate(regions):
            if (o.source not in ("orphan-glyph", "orphan-cmr-merged")
                    or o.style != "inline" or r"\mathrm{" not in o.latex):
                continue
            best_j = None
            best_gap = None
            for j, r in enumerate(regions):
                if i == j or r.style != "inline" or r.source == "orphan-glyph":
                    continue
                if min(o.bbox[3], r.bbox[3]) - max(o.bbox[1], r.bbox[1]) <= 0:
                    continue
                gap = r.bbox[0] - o.bbox[2] if r.bbox[0] >= o.bbox[0] else o.bbox[0] - r.bbox[2]
                if -1.0 <= gap <= 2.0 and (best_gap is None or gap < best_gap):
                    best_gap, best_j = gap, j
            if best_j is None:
                continue
            r = regions[best_j]
            ids = sorted(set(o.glyph_ids) | set(r.glyph_ids))
            gs = [glyph_by_id[x] for x in ids if x in glyph_by_id]
            late, conf, structural, spacing, unresolved, unknown = _parse_and_build(
                page, gs, [], Style.TEXT)
            if not late:
                continue
            r.glyph_ids = ids
            r.latex = late
            r.confidence = conf
            r.structural_confidence = structural
            r.spacing_confidence = spacing
            r.unresolved = unresolved
            r.unknown_nodes = unknown
            r.source = "orphan-cmr-merged"
            r.bbox = tuple(BBox.union([g.bbox for g in gs]).as_list())
            reps = [g for g in gs if (g.font.base_name or "").startswith("CMR")]
            r.reps_y = float(max(reps, key=lambda g: (round(g.size, 2), g.width)).y) if reps else float(r.reps_y)
            r.reps_x = float(r.bbox[0])
            del regions[i]
            changed = True
            break

    # A script-sized inline fragment (e.g. CMMI8 "n" or "2^n") must be emitted in
    # \scriptstyle; parsing it as TEXT would rebuild it as CMMI12.
    body_for_size = body_size or _body_text_size(page.glyphs)
    for r in regions:
        if (r.style != "display" and r.latex
                and not r.latex.startswith(
                (r"\scriptstyle", r"\scriptscriptstyle"))
                and r"\frac" not in r.latex and r"\binom" not in r.latex
                and r"\begin{" not in r.latex):
            rgs = [glyph_by_id[i] for i in r.glyph_ids if i in glyph_by_id]
            if rgs and max(g.size for g in rgs) < 0.85 * body_for_size:
                cmd = (r"\scriptscriptstyle " if max(g.size for g in rgs) < 0.55 * body_for_size
                       else r"\scriptstyle ")
                r.latex = cmd + (r.latex if len(r.glyph_ids) == 1 else "{" + r.latex + "}")

    # Inline detection can leave two pieces of one expression as overlapping
    # or touching regions (the accent expansion extends their bbox).  Merge
    # such overlapping inline regions and re-parse the union: e.g. on Lecture
    # 2 page 4 \bar a and \bar b = \bar a are actually one formula.
    merged = True
    while merged:
        merged = False
        for i in range(len(regions)):
            a = regions[i]
            if a.style != "inline":
                continue
            for j in range(i + 1, len(regions)):
                b = regions[j]
                if b.style != "inline":
                    continue
                ox = min(a.bbox[2], b.bbox[2]) - max(a.bbox[0], b.bbox[0])
                oy = min(a.bbox[3], b.bbox[3]) - max(a.bbox[1], b.bbox[1])
                if ox < -0.1:
                    continue
                if oy <= 0.2:
                    # Allow a CMEX delimiter pair "( )" to merge with the small
                    # matrix sitting horizontally inside it even when the top
                    # of the matrix sits 0.5pt below the CMEX glyph's y0.
                    a_gs0 = [glyph_by_id[x] for x in a.glyph_ids if x in glyph_by_id]
                    b_gs0 = [glyph_by_id[x] for x in b.glyph_ids if x in glyph_by_id]
                    a_cmex_only = bool(a_gs0) and all((g.font.base_name or "").startswith("CMEX") for g in a_gs0)
                    b_cmex_only = bool(b_gs0) and all((g.font.base_name or "").startswith("CMEX") for g in b_gs0)
                    vgap_ab = max(0.0, a.bbox[1] - b.bbox[3], b.bbox[1] - a.bbox[3])
                    enclosed = (
                        (a_cmex_only and a.bbox[0] - 1.0 <= b.bbox[0] and b.bbox[2] <= a.bbox[2] + 1.0)
                        or (b_cmex_only and b.bbox[0] - 1.0 <= a.bbox[0] and a.bbox[2] <= b.bbox[2] + 1.0)
                    )
                    if not (enclosed and vgap_ab <= body_for_size):
                        continue
                ids = sorted(set(a.glyph_ids) | set(b.glyph_ids))
                gs = [glyph_by_id[x] for x in ids if x in glyph_by_id]
                ub = BBox.union([g.bbox for g in gs])
                # Never merge two full-size regions on different text lines
                # unless a fraction/overline rule, a radical sign, or a
                # script-only piece bridges them vertically.
                if abs(a.reps_y - b.reps_y) > 0.55 * body_for_size:
                    has_rule = any(
                        ub.x0 - 1.0 <= ru.bbox.cx <= ub.x1 + 1.0
                        and ub.y0 - 2.0 <= ru.bbox.cy <= ub.y1 + 2.0
                        for ru in page.rules
                    )
                    has_rad = any(
                        ("√" in (x.latex or "") or r"\surd" in (x.latex or ""))
                        for x in (a, b)
                    )
                    a_gs = [glyph_by_id[x] for x in a.glyph_ids if x in glyph_by_id]
                    b_gs = [glyph_by_id[x] for x in b.glyph_ids if x in glyph_by_id]
                    has_small_only = (
                        bool(a_gs) and bool(b_gs)
                        and min(max(g.size for g in a_gs),
                                max(g.size for g in b_gs)) < 0.85 * body_for_size
                    )
                    if not (has_rule or has_rad or has_small_only):
                        continue
                rs = [rule for rule in page.rules
                      if ub.x0 - 0.1 <= rule.bbox.cx <= ub.x1 + 0.1
                      and ub.y0 - 0.1 <= rule.bbox.cy <= ub.y1 + 0.1]
                late, conf, structural, spacing, unresolved, unknown = _parse_and_build(
                    page, gs, rs, Style.TEXT)
                if not late:
                    continue
                b.glyph_ids = ids
                b.latex = late
                b.confidence = conf
                b.structural_confidence = structural
                b.spacing_confidence = spacing
                b.unresolved = unresolved
                b.unknown_nodes = unknown
                b.bbox = tuple(ub.as_list())
                b.source = "inline-overlap-merged"
                b.reps_y = _pick_rep_y(gs, b.reps_y)
                b.reps_x = float(b.bbox[0])
                del regions[i]
                merged = True
                break
            if merged:
                break

    # Merge a detached radical sign ("√") with the radicand region sitting
    # immediately to its right/below, and merge a detached script-only limit
    # region (e.g. "i+j=r+s" or "n=0") sitting directly above/below a CMEX10
    # big operator.
    big_ops = set("∑∏⨁⋂⋃∫∮⨆⨅⋁⋀")
    special_merged = True
    while special_merged:
        special_merged = False
        for i in range(len(regions)):
            a = regions[i]
            a_gs = [glyph_by_id[x] for x in a.glyph_ids if x in glyph_by_id]
            if not a_gs:
                continue
            # Case 1: standalone radical sign "√" + adjacent radicand inline region
            if (a.style == "inline" and len(a_gs) == 1
                    and (a_gs[0].unicode or "") == "√"):
                best_j = None
                best_d = None
                for j, b in enumerate(regions):
                    if i == j or b.style != "inline":
                        continue
                    hgap = max(0.0, b.bbox[0] - a.bbox[2], a.bbox[0] - b.bbox[2])
                    vgap = max(0.0, b.bbox[1] - a.bbox[3], a.bbox[1] - b.bbox[3])
                    if b.bbox[2] >= a.bbox[2] - 1.0 and hgap <= 4.0 and vgap <= 4.0:
                        d = hgap + vgap
                        if best_d is None or d < best_d:
                            best_d, best_j = d, j
                if best_j is not None:
                    b = regions[best_j]
                    ids = sorted(set(a.glyph_ids) | set(b.glyph_ids))
                    gs = [glyph_by_id[x] for x in ids if x in glyph_by_id]
                    ub = BBox.union([g.bbox for g in gs])
                    rs = [rule for rule in page.rules
                          if ub.x0 - 1.0 <= rule.bbox.cx <= ub.x1 + 1.0
                          and ub.y0 - 2.0 <= rule.bbox.cy <= ub.y1 + 2.0]
                    late, conf, st, sp, unres, unk = _parse_and_build(page, gs, rs, Style.TEXT)
                    if late:
                        b.glyph_ids = ids
                        b.latex = late
                        b.confidence = conf
                        b.structural_confidence = st
                        b.spacing_confidence = sp
                        b.unresolved = unres
                        b.unknown_nodes = unk
                        b.bbox = tuple(ub.as_list())
                        b.source = "radical-merged"
                        b.reps_y = _pick_rep_y(gs, b.reps_y)
                        b.reps_x = float(b.bbox[0])
                        del regions[i]
                        special_merged = True
                        break
            # Case 2: detached script-only limit sitting over/under a CMEX big operator
            if a.style == "inline" and max(g.size for g in a_gs) < 0.85 * body_for_size:
                best_j = None
                best_v = None
                for j, b in enumerate(regions):
                    if i == j or b.style not in ("inline", "display"):
                        continue
                    b_gs = [glyph_by_id[x] for x in b.glyph_ids if x in glyph_by_id]
                    ops = [g for g in b_gs
                           if ((g.font.base_name or "").startswith("CMEX")
                               and (g.unicode or "") in big_ops)]
                    if not ops:
                        continue
                    for op in ops:
                        ox = min(a.bbox[2], op.x + op.width) - max(a.bbox[0], op.x)
                        vgap = max(0.0, op.y - a.bbox[3], a.bbox[1] - (op.y + op.height))
                        # CMEX glyph's y is near top or bottom; also check b.bbox vertically
                        vgap_box = max(0.0, b.bbox[1] - a.bbox[3], a.bbox[1] - b.bbox[3])
                        v_eff = min(vgap, vgap_box)
                        if ox >= -6.5 and v_eff <= 0.7 * body_for_size:
                            if best_v is None or v_eff < best_v:
                                best_v, best_j = v_eff, j
                if best_j is not None:
                    b = regions[best_j]
                    ids = sorted(set(a.glyph_ids) | set(b.glyph_ids))
                    gs = [glyph_by_id[x] for x in ids if x in glyph_by_id]
                    ub = BBox.union([g.bbox for g in gs])
                    rs = [rule for rule in page.rules
                          if ub.x0 - 0.5 <= rule.bbox.cx <= ub.x1 + 0.5
                          and ub.y0 - 0.5 <= rule.bbox.cy <= ub.y1 + 0.5]
                    st_enum = Style.DISPLAY if b.style == "display" else Style.TEXT
                    late, conf, st, sp, unres, unk = _parse_and_build(page, gs, rs, st_enum)
                    if late:
                        b.glyph_ids = ids
                        b.latex = late
                        b.confidence = conf
                        b.structural_confidence = st
                        b.spacing_confidence = sp
                        b.unresolved = unres
                        b.unknown_nodes = unk
                        b.bbox = tuple(ub.as_list())
                        b.source = "limit-merged"
                        b.reps_y = _pick_rep_y(gs, b.reps_y)
                        b.reps_x = float(b.bbox[0])
                        del regions[i]
                        special_merged = True
                        break
            # Case 3: detached CMEX big-operator+limits sitting horizontally inside
            # a same-line inline region (e.g. "c_i = u ... d_i" missing "\prod^r").
            if a.style == "inline" and any(
                (g.font.base_name or "").startswith("CMEX") and (g.unicode or "") in big_ops
                for g in a_gs
            ) and not any(g.size >= 0.85 * body_for_size and not (g.font.base_name or "").startswith("CMEX") for g in a_gs):
                ops = [g for g in a_gs if (g.font.base_name or "").startswith("CMEX") and (g.unicode or "") in big_ops]
                best_j = None
                best_d = None
                for j, b in enumerate(regions):
                    if i == j or b.style != "inline":
                        continue
                    if b.bbox[0] - 2.0 <= a.bbox[0] and a.bbox[2] <= b.bbox[2] + 2.0:
                        if any(0.0 <= op.y - b.reps_y <= 1.1 * body_for_size for op in ops):
                            d = abs(b.reps_y - ops[0].y)
                            if best_d is None or d < best_d:
                                best_d, best_j = d, j
                if best_j is not None:
                    b = regions[best_j]
                    ids = sorted(set(a.glyph_ids) | set(b.glyph_ids))
                    gs = [glyph_by_id[x] for x in ids if x in glyph_by_id]
                    ub = BBox.union([g.bbox for g in gs])
                    rs = [rule for rule in page.rules
                          if ub.x0 - 0.5 <= rule.bbox.cx <= ub.x1 + 0.5
                          and ub.y0 - 0.5 <= rule.bbox.cy <= ub.y1 + 0.5]
                    late, conf, st, sp, unres, unk = _parse_and_build(page, gs, rs, Style.TEXT)
                    if late:
                        b.glyph_ids = ids
                        b.latex = late
                        b.confidence = conf
                        b.structural_confidence = st
                        b.spacing_confidence = sp
                        b.unresolved = unres
                        b.unknown_nodes = unk
                        b.bbox = tuple(ub.as_list())
                        b.source = "bigop-inside-merged"
                        b.reps_y = _pick_rep_y(gs, b.reps_y)
                        b.reps_x = float(b.bbox[0])
                        del regions[i]
                        special_merged = True
                        break
            if special_merged:
                break

    # A horizontal fraction rule can sit between two separate inline regions
    # (e.g. orphan numerator "1" above and orphan denominator "2" below in
    # "\frac{1}{2}").  Merge vertically paired inline regions bridged by a rule
    # before attaching remaining rules.
    frac_merged = True
    while frac_merged:
        frac_merged = False
        for ru in page.rules:
            if ru.bbox.height > 2.0 or ru.bbox.width < 2.0:
                continue
            # Skip radical overbars (a "√" glyph touches the rule's left end).
            is_rad_bar = any(
                (g.unicode or "") == "√"
                and abs((g.x + g.width) - ru.bbox.x0) <= 2.5
                and abs(g.y - ru.bbox.cy) <= 4.0
                for g in all_glyphs
            )
            if is_rad_bar:
                continue
            above = [r for r in regions if r.style == "inline"
                     and min(r.bbox[2], ru.bbox.x1) - max(r.bbox[0], ru.bbox.x0) >= 0.5
                     and 0.0 <= r.bbox[1] - ru.bbox.cy <= 5.0]
            below = [r for r in regions if r.style == "inline"
                     and min(r.bbox[2], ru.bbox.x1) - max(r.bbox[0], ru.bbox.x0) >= 0.5
                     and 0.0 <= ru.bbox.cy - r.bbox[3] <= 5.0]
            straddle = [r for r in regions if r.style == "inline"
                        and min(r.bbox[2], ru.bbox.x1) - max(r.bbox[0], ru.bbox.x0) >= 0.5
                        and r.bbox[1] < ru.bbox.cy < r.bbox[3]]
            group_fr: list[Region] = []
            if len(above) == 1 and len(below) == 1 and above[0] is not below[0]:
                group_fr = [above[0], below[0]]
            elif len(straddle) == 1 and (above or below):
                pieces = [r0 for r0 in above + below
                          if r0 is not straddle[0]
                          and ru.bbox.x0 - 1.5 <= r0.bbox[0]
                          and r0.bbox[2] <= ru.bbox.x1 + 1.5]
                if pieces:
                    group_fr = [straddle[0], *pieces]
            if len(group_fr) < 2:
                continue
            if max(r0.reps_y for r0 in group_fr) - min(r0.reps_y for r0 in group_fr) > 0.95 * body_for_size:
                continue
            a = group_fr[0]
            others = group_fr[1:]
            ids = sorted({x for r0 in group_fr for x in r0.glyph_ids})
            gs = [glyph_by_id[x] for x in ids if x in glyph_by_id]
            # An underline on line 1 (e.g. \underline{v}) above line 2 must not
            # weld two full-size text lines into a matrix.  A real inline
            # fraction has script-size (<0.85*body) entries or tight spacing.
            if (max(r0.reps_y for r0 in group_fr) - min(r0.reps_y for r0 in group_fr) > 0.65 * body_for_size
                    and all(g.size >= 0.85 * body_for_size for g in gs)):
                continue
            ub = BBox.union([g.bbox for g in gs])
            rs = [r0 for r0 in page.rules
                  if ub.x0 - 0.5 <= r0.bbox.cx <= ub.x1 + 0.5
                  and ub.y0 - 2.0 <= r0.bbox.cy <= ub.y1 + 2.0]
            late, conf, st, sp, unres, unk = _parse_and_build(page, gs, rs, Style.TEXT)
            if not late or r"\frac" not in late:
                continue
            a.glyph_ids = ids
            a.bbox = tuple(ub.as_list())
            a.latex = late
            a.confidence = conf
            a.structural_confidence = st
            a.spacing_confidence = sp
            a.unresolved = unres
            a.unknown_nodes = unk
            a.source = "fraction-merged"
            a.reps_y = _pick_rep_y(gs, a.reps_y)
            a.reps_x = float(ub.x0)
            for r0 in others:
                if r0 in regions:
                    regions.remove(r0)
            frac_merged = True
            break

    # A fraction/overline rule can sit just outside the glyph bbox (its centre
    # is 1-4 pt above the glyphs).  Inline detection then parses "a^{-1}" and
    # "= m + n" without the rule and the rebuilt PDF loses the bar.  Attach
    # such a rule to the horizontally overlapping inline region just below/
    # above it and re-parse.
    rule_for: dict[int, list[Any]] = {}
    for ru in page.rules:
        rcy = ru.bbox.cy
        best = None
        best_gap = None
        for r in regions:
            if r.style not in ("inline", "display"):
                continue
            overlap = min(r.bbox[2], ru.bbox.x1) - max(r.bbox[0], ru.bbox.x0)
            if overlap <= 0:
                continue
            gap = max(r.bbox[1] - rcy, rcy - r.bbox[3], 0.0)
            if gap > 4.0:
                continue
            inside = r.bbox[1] <= rcy <= r.bbox[3]
            if inside:
                continue
            if best_gap is None or gap < best_gap:
                best_gap, best = gap, r
        if best is not None:
            rule_for.setdefault(best.id, []).append(ru)
    for r in regions:
        rules = rule_for.get(r.id)
        if not rules:
            continue
        gs = [glyph_by_id[i] for i in r.glyph_ids if i in glyph_by_id]
        st = Style.DISPLAY if r.style == "display" else Style.TEXT
        late, conf, structural, spacing, unresolved, unknown = _parse_and_build(
            page, gs, rules, st)
        if late:
            r.latex = late
            r.confidence = conf
            r.structural_confidence = structural
            r.spacing_confidence = spacing
            r.unresolved = unresolved
            r.unknown_nodes = unknown

    # For a large inline formula the "largest glyph" can be an operator whose
    # baseline is far from the text baseline (e.g. the σ(...)=... formula with
    # \prod limits on Lecture 2 page 5).  Attach the region to the modal glyph
    # baseline instead, so the whole row is not shifted by 11.4 pt.
    from collections import Counter
    for r in regions:
        if r.style != "inline":
            continue
        rgs0 = [glyph_by_id[i] for i in r.glyph_ids if i in glyph_by_id]
        if any(_is_accent_glyph(g) for g in rgs0):
            r.reps_y = _pick_rep_y(rgs0, r.reps_y)
        ys = [round(glyph_by_id[i].y, 2) for i in r.glyph_ids if i in glyph_by_id]
        if len(ys) >= 3:
            y, n = Counter(ys).most_common(1)[0]
            if (len(ys) >= 20 and n >= 2) or (n >= 3 and n >= 0.5 * len(ys)):
                r.reps_y = float(y)
            if len(ys) >= 20 and "\\limits" in r.latex and any(
                (g.font.base_name or "").startswith("CMEX")
                and g.y - r.reps_y >= 10.5
                for g in rgs0
            ):
                # A wide formula with forced limits is display style even if
                # the inline detector missed it.
                r.style = "display"
            # The modal glyph baseline can be a subscript row in a formula
            # with many scripts (e.g. I_k = { (a_ij)_{1<=i,j<=n} | ... }).
            # Prefer the modal baseline among full-size (non-script) glyphs.
            if rgs0:
                r.reps_y = _pick_rep_y(rgs0, r.reps_y)

    # Some Xy-pic diagrams are split by the line/inline detectors: e.g. the
    # square commutative diagram on Lecture 3 p4 has its top row in a display
    # region and the bottom nodes as several inline regions.  Reunite all
    # overlapping regions around the Xy glyphs and let the diagram builder
    # reconstruct the whole grid.
    from types import SimpleNamespace
    from .diagram import is_xy_glyph, build_diagram_latex
    for r in list(regions):
        if r.style not in ("display", "inline") or "\\xymatrix" in r.latex:
            continue
        rgs = [glyph_by_id[i] for i in r.glyph_ids if i in glyph_by_id]
        if not any(is_xy_glyph(g) for g in rgs):
            continue
        pad = 15.0
        box = r.bbox
        group = [r]
        for o in regions:
            if o is r or o.style not in ("inline", "display") or "\\xymatrix" in o.latex:
                continue
            if (o.bbox[0] <= box[2] + pad and o.bbox[2] >= box[0] - pad
                    and o.bbox[1] <= box[3] + pad and o.bbox[3] >= box[1] - pad):
                group.append(o)
        ids = sorted({i for o in group for i in o.glyph_ids})
        ub = BBox(min(o.bbox[0] for o in group), min(o.bbox[1] for o in group),
                  max(o.bbox[2] for o in group), max(o.bbox[3] for o in group))
        # Some Xy arrowheads were never claimed by a region; pick up any Xy
        # glyph physically inside the reunited diagram bbox.
        extras = {g.id for g in page.glyphs
                  if is_xy_glyph(g) and g.id not in ids
                  and ub.x0 - 2 <= g.x <= ub.x1 + 2
                  and ub.y0 - 2 <= g.y <= ub.y1 + 2}
        if extras:
            ids = sorted(set(ids) | extras)
        gs = [glyph_by_id[i] for i in ids if i in glyph_by_id]
        diagram_latex = build_diagram_latex(
            page, SimpleNamespace(bbox=ub, glyph_ids=ids))
        if not diagram_latex:
            continue
        r.glyph_ids = ids
        r.bbox = tuple(ub.as_list())
        r.latex = diagram_latex
        r.style = "diagram"
        r.source = "xymatrix-reconstruction"
        r.confidence = r.structural_confidence = r.spacing_confidence = 1.0
        r.unresolved = []
        r.unknown_nodes = []
        big = [g for g in gs if not is_xy_glyph(g) and g.size >= 8.0]
        r.reps_y = float(max(g.y for g in big)) if big else float(ub.y1)
        r.reps_x = float(ub.x0)
        for o in group[1:]:
            regions.remove(o)

    # A displayed two-line text condition is not a matrix: pdfmath wraps it in
    # \begin{matrix} with comma-aligned "&" columns.  Split such top-level
    # matrix glyph sets by baseline into independent display lines; the
    # existing layout calibration then pins each line's own x0/baseline.
    display_split: list[Region] = []
    for r in regions:
        gs = [glyph_by_id[i] for i in r.glyph_ids if i in glyph_by_id]
        has_cmex_d = any((g.font.base_name or "").startswith("CMEX")
                         and (g.unicode or "") in "()[]{}" for g in gs)
        if (r.style in ("display", "inline")
                and r.latex.lstrip().startswith(r"\begin{matrix}")
                and gs and not has_cmex_d):
            # If an inline pseudo-matrix only merges a top line with a CMEX '|'
            # on the line below (whose pdfminer y sits ~4pt below line 1),
            # separate the CMEX '|' onto its own region first.
            if r.style == "inline" and any((g.font.base_name or "").startswith("CMEX") and (g.unicode or "") == "|" for g in gs):
                non_bar = [g for g in gs if not ((g.font.base_name or "").startswith("CMEX") and (g.unicode or "") == "|")]
                bars_cmex = [g for g in gs if (g.font.base_name or "").startswith("CMEX") and (g.unicode or "") == "|"]
                if non_bar and bars_cmex:
                    nb_y = _pick_rep_y(non_bar, r.reps_y)
                    if all(nb_y - bg.y >= 3.0 for bg in bars_cmex):
                        b_nb = BBox.union([g.bbox for g in non_bar])
                        rs_nb = [ru for ru in page.rules if b_nb.x0 - 0.1 <= ru.bbox.cx <= b_nb.x1 + 0.1 and b_nb.y0 - 0.1 <= ru.bbox.cy <= b_nb.y1 + 0.1]
                        l_nb, c_nb, st_nb, sp_nb, u_nb, unk_nb = _parse_and_build(page, sorted(non_bar, key=lambda g: g.x), rs_nb, Style.TEXT)
                        b_br = BBox.union([g.bbox for g in bars_cmex])
                        if l_nb:
                            display_split.append(Region(
                                id=len(display_split), page=page.page, style="inline",
                                bbox=tuple(b_nb.as_list()), glyph_ids=[g.id for g in non_bar],
                                latex=l_nb, confidence=c_nb, structural_confidence=st_nb,
                                spacing_confidence=sp_nb, unresolved=u_nb, unknown_nodes=unk_nb,
                                source="inline-bar-split", reps_y=nb_y, reps_x=float(b_nb.x0)))
                            display_split.append(Region(
                                id=len(display_split), page=page.page, style="inline",
                                bbox=tuple(b_br.as_list()), glyph_ids=[g.id for g in bars_cmex],
                                latex=r"\big\vert", confidence=1.0, structural_confidence=1.0,
                                spacing_confidence=1.0, unresolved=[], unknown_nodes=[],
                                source="inline-bar-split", reps_y=float(bars_cmex[0].y - 10.2),
                                reps_x=float(b_br.x0)))
                            continue
            # Special case: "1-1" over "--\to" (e.g. G} --\to {L | L in L19 p5)
            # is an injection label \xrightarrow{\mathrm{1\text{-}1}}, not a 2-row matrix.
            if r.style == "inline":
                arr_gs = [g for g in gs if (g.unicode or "") == "→"]
                min_gs = [g for g in gs if (g.unicode or "") in ("-", "−")]
                one_gs = [g for g in gs if (g.unicode or "") in ("1", "-") and g.y - _pick_rep_y(gs, r.reps_y) >= 4.0]
                if arr_gs and len(min_gs) >= 2 and len(one_gs) >= 2:
                    bot_gs = [g for g in gs if g not in one_gs]
                    b_bot = BBox.union([g.bbox for g in bot_gs])
                    lt_bot, c_b, st_b, sp_b, u_b, unk_b = _parse_and_build(
                        page, sorted(bot_gs, key=lambda g: g.x), [], Style.TEXT)
                    if lt_bot and r"\to" in lt_bot:
                        lt_bot = re.sub(r"[-−]\s*[-−]\s*\\to", r"\\xrightarrow{1\\text{\\normalsize\\textit{-}}1}", lt_bot, count=1)
                        display_split.append(Region(
                            id=len(display_split), page=page.page, style="inline",
                            bbox=tuple(BBox.union([g.bbox for g in gs]).as_list()),
                            glyph_ids=[g.id for g in gs], latex=lt_bot,
                            confidence=c_b, structural_confidence=st_b, spacing_confidence=sp_b,
                            unresolved=u_b, unknown_nodes=unk_b,
                            source="inline-1to1-arrow", reps_y=_pick_rep_y(bot_gs, r.reps_y),
                            reps_x=float(b_bot.x0)))
                        continue
            maxsize = max(g.size for g in gs)
            big = [g for g in gs if g.size >= 0.85 * maxsize]
            baselines: list[float] = []
            y_thresh = 0.7 * maxsize
            for g in sorted(big, key=lambda g: -g.y):
                if not baselines or abs(g.y - baselines[-1]) > y_thresh:
                    baselines.append(float(g.y))
            if len(baselines) < 2:
                display_split.append(r)
                continue
            line_gs: list[list[Any]] = [[] for _ in baselines]
            for g in gs:
                li = min(range(len(baselines)), key=lambda i: abs(g.y - baselines[i]))
                line_gs[li].append(g)
            made = []
            split_st = Style.DISPLAY if r.style == "display" else Style.TEXT
            for li, lg in enumerate(line_gs):
                if len(lg) < 2:
                    continue
                b = BBox(min(g.x for g in lg), min(g.y for g in lg),
                         max(g.x + g.width for g in lg),
                         max(g.y + g.height for g in lg))
                rs = [ru for ru in page.rules
                      if b.x0 - 0.1 <= ru.bbox.cx <= b.x1 + 0.1
                      and b.y0 - 0.1 <= ru.bbox.cy <= b.y1 + 0.1]
                late, conf, st, sp, unres, unk = _parse_and_build(
                    page, sorted(lg, key=lambda g: g.x), rs, split_st)
                if not late or "\\begin{matrix}" in late:
                    continue
                made.append(Region(
                    id=len(display_split), page=page.page, style=r.style,
                    bbox=tuple(b.as_list()), glyph_ids=[g.id for g in lg],
                    latex=late, confidence=conf, structural_confidence=st,
                    spacing_confidence=sp, unresolved=unres, unknown_nodes=unk,
                    source=("display-lines-split" if r.style == "display" else "inline-lines-split"),
                    reps_y=baselines[li],
                    reps_x=float(b.x0)))
            if len(made) == len(baselines):
                display_split.extend(made)
            else:
                display_split.append(r)
        elif (r.style == "display" and r"\left(" in r.latex
                and r.latex.count(r"\begin{matrix}") >= 2
                and has_cmex_d):
            # Reconstruct a tall column vector (e.g. \mathbf{v}_i = (\sigma_1(x_i) \\ \vdots \\ \sigma_n(x_i)))
            # row by row when pdfmath nests an accidental inner \begin{matrix}.
            cmex_l = [g for g in gs if (g.font.base_name or "").startswith("CMEX") and (g.unicode or "") == "("]
            cmex_r = [g for g in gs if (g.font.base_name or "").startswith("CMEX") and (g.unicode or "") == ")"]
            if len(cmex_l) >= 1 and len(cmex_r) >= 1:
                lx1 = max(g.x + g.width for g in cmex_l)
                rx0 = min(g.x for g in cmex_r)
                lhs_g = [g for g in gs if g.x + g.width <= min(g.x for g in cmex_l) + 0.5]
                rhs_g = [g for g in gs if g.x >= max(g.x + g.width for g in cmex_r) - 0.5]
                mid_g = [g for g in gs if not (g.font.base_name or "").startswith("CMEX") and lx1 - 0.5 <= g.x <= rx0 + 0.5]
                if mid_g:
                    m_max = max(g.size for g in mid_g)
                    m_big = [g for g in mid_g if g.size >= 0.85 * m_max]
                    r_ys: list[float] = []
                    for g in sorted(m_big, key=lambda g: -g.y):
                        if not r_ys or abs(g.y - r_ys[-1]) > 0.7 * m_max:
                            r_ys.append(float(g.y))
                    if len(r_ys) >= 2:
                        rows_g: list[list[Any]] = [[] for _ in r_ys]
                        for g in mid_g:
                            li = min(range(len(r_ys)), key=lambda i: abs(g.y - r_ys[i]))
                            rows_g[li].append(g)
                        row_texs = []
                        ok_vec = True
                        for rg in rows_g:
                            if all((g.unicode or "") == "." for g in rg) and len(rg) >= 2 and max(g.x for g in rg) - min(g.x for g in rg) < 2.0:
                                row_texs.append(r"\vdots")
                                continue
                            lt, _, _, _, _, _ = _parse_and_build(page, sorted(rg, key=lambda g: g.x), [], Style.TEXT)
                            if not lt or r"\begin{matrix}" in lt:
                                ok_vec = False
                                break
                            row_texs.append(lt)
                        if ok_vec:
                            lhs_t = ""
                            if lhs_g:
                                lhs_t, _, _, _, _, _ = _parse_and_build(page, sorted(lhs_g, key=lambda g: g.x), [], Style.DISPLAY)
                            rhs_t = ""
                            if rhs_g:
                                rhs_t, _, _, _, _, _ = _parse_and_build(page, sorted(rhs_g, key=lambda g: g.x), [], Style.DISPLAY)
                            r.latex = (lhs_t + " " if lhs_t else "") + r"\left( \begin{array}{c} " + r" \\ ".join(row_texs) + r" \end{array} \right)" + (" " + rhs_t if rhs_t else "")
                            r.source = "vector-rows-rebuilt"
            display_split.append(r)
        else:
            display_split.append(r)
    regions = display_split

    # A diagram whose nodes are plain CMR text may never reach display
    # detection at all: its XY arrowheads have empty Unicode and no region
    # owns them.  Use those orphan XY glyphs as seeds, take the surrounding
    # short lines in a tight vertical window, and try a whole-diagram parse.
    covered_now = set()
    owner_region: dict[int, Region] = {}
    for r in regions:
        covered_now.update(r.glyph_ids)
        for gid in r.glyph_ids:
            owner_region[gid] = r
    all_xy = [g for g in all_glyphs if is_xy_glyph(g)]
    bad_xy = [g for g in all_xy
              if g.id not in owner_region or owner_region[g.id].style != "diagram"]
    if bad_xy:
        # Rebuild the whole XY cluster from *all* its arrowheads, not only
        # those currently unowned.  A malformed display region often owns
        # part of the diagram and must be replaced as a unit.
        bs = body_size or _body_text_size(page.glyphs)
        ylo = min(g.y for g in all_xy) - 2.0 * bs
        yhi = max(g.y for g in all_xy) + 2.5 * bs
        xlo = min(g.x for g in all_xy) - 7.5 * bs
        xhi = max(g.x for g in all_xy) + 7.5 * bs
        # Exclude glyphs from any full-width prose line above/below the
        # diagram (e.g. "which makes the following diagram commute").
        prose_ys: set[float] = set()
        all_by_y: dict[float, list[Any]] = {}
        for g in all_glyphs:
            if ylo <= g.y <= yhi:
                ky = round(g.y, 1)
                all_by_y.setdefault(ky, []).append(g)
        for ky, row_gs in all_by_y.items():
            span = max(g.x + g.width for g in row_gs) - min(g.x for g in row_gs)
            if span > 0.55 * page.width or (len(row_gs) >= 28 and span > 0.35 * page.width):
                prose_ys.add(ky)
        cand = [g for g in all_glyphs if ylo <= g.y <= yhi
                and not any(abs(g.y - py) <= 0.6 * bs for py in prose_ys)
                and xlo <= g.x <= xhi]
        if cand:
            ub = BBox(min(g.x for g in cand), min(g.y for g in cand),
                      max(g.x + g.width for g in cand),
                      max(g.y + g.height for g in cand))
            fake = SimpleNamespace(bbox=ub, glyph_ids=[g.id for g in cand])
            dl = build_diagram_latex(page, fake)
            if dl:
                cand_ids = {g.id for g in cand}
                for r in list(regions):
                    if set(r.glyph_ids) & cand_ids:
                        regions.remove(r)
                big = [g for g in cand if not is_xy_glyph(g) and g.size >= 8.0]
                regions.append(Region(
                    id=len(regions), page=page.page, style="diagram",
                    bbox=tuple(ub.as_list()), glyph_ids=[g.id for g in cand],
                    latex=dl, confidence=1.0, structural_confidence=1.0,
                    spacing_confidence=1.0, unresolved=[], unknown_nodes=[],
                    source="xymatrix-cluster",
                    reps_y=float(max(g.y for g in big)) if big else float(ub.y1),
                    reps_x=float(ub.x0)))

    # Existing diagrams can miss unowned glyphs that lie geometrically inside
    # their bbox (e.g. the "Im" of "Im(sigma)" in Lecture 5's square diagram).
    # Those glyphs otherwise fall back to the prose path and make the
    # xymatrix too narrow, shifting every node.
    owned = set()
    for r in regions:
        owned.update(r.glyph_ids)
    for r in list(regions):
        if r.style != "diagram":
            continue
        inside = [g for g in all_glyphs
                  if g.id not in owned
                  and r.bbox[0] - 0.5 <= g.x <= r.bbox[2] + 0.5
                  and r.bbox[1] - 0.5 <= g.y <= r.bbox[3] + 0.5]
        if not inside:
            continue
        ids = sorted(set(r.glyph_ids) | {g.id for g in inside})
        gs = [glyph_by_id[i] for i in ids if i in glyph_by_id]
        ub = BBox.union([g.bbox for g in gs])
        dl = build_diagram_latex(
            page, SimpleNamespace(bbox=ub, glyph_ids=ids))
        if not dl:
            continue
        r.glyph_ids = ids
        r.bbox = tuple(ub.as_list())
        r.latex = dl
        r.source = "xymatrix-reconstruction"
        owned.update(g.id for g in inside)

    # A region can begin with a script-size glyph whose body-size base was
    # split off into prose, e.g. "n(k)" from "M_n(k)".  If a body-size letter
    # abuts the left edge of such a region, pull it back in and reparse.
    body_for_base = body_size or _body_text_size(page.glyphs)
    for r in list(regions):
        if r.style != "inline":
            continue
        rgs = sorted((glyph_by_id[i] for i in r.glyph_ids if i in glyph_by_id),
                     key=lambda g: g.x)
        if not rgs:
            continue
        first = rgs[0]
        if first.size >= 0.85 * body_for_base:
            continue
        added: list[Any] = []
        right_edge = first.x
        for g in sorted((g for g in all_glyphs if g.id not in owned
                         and (g.unicode or "").isalpha()),
                        key=lambda g: -g.x):
            if g.size < 0.85 * body_for_base or not (r.bbox[1] - 0.6 * body_for_base <= g.y <= r.bbox[3] + 2.0):
                continue
            # Preserve \mathbf{...} when recovering a CMBX base letter.
            if (g.font.base_name or "").startswith("CMBX"):
                gap = right_edge - (g.x + g.width)
                if -0.2 <= gap <= 2.5:
                    added.append(g)
                    right_edge = g.x
                continue
            gap = right_edge - (g.x + g.width)
            if -0.2 <= gap <= 2.5:
                added.append(g)
                right_edge = g.x
        if not added:
            continue
        ids = sorted(set(r.glyph_ids) | {g.id for g in added})
        gs = sorted((glyph_by_id[i] for i in ids if i in glyph_by_id),
                    key=lambda g: g.x)
        ub = BBox.union([g.bbox for g in gs])
        style = Style.DISPLAY if r.style == "display" else Style.TEXT
        late, conf, st, sp, unres, unk = _parse_and_build(page, gs, [], style)
        if not late:
            continue
        # If pdfmath formats stacked 8pt sup/sub after a recovered 12pt letter
        # as "\mathrm{A} \begin{matrix} (1) \\ n \end{matrix}", rewrite it
        # cleanly to "\mathrm{A}_{n}^{(1)}".
        m_stk = re.match(
            r"^((?:\\mathrm\{[A-Za-z]+\}|[A-Za-z]))\s*\\begin\{matrix\}\s*(.+?)\s*\\\\\s*(.+?)\s*\\end\{matrix\}$",
            late,
            flags=re.DOTALL,
        )
        if m_stk:
            late = f"{m_stk.group(1)}_{{{m_stk.group(3).strip()}}}^{{{m_stk.group(2).strip()}}}"
        r.glyph_ids = ids
        r.bbox = tuple(ub.as_list())
        r.latex = late
        r.reps_y = _pick_rep_y(gs, r.reps_y)
        owned.update(g.id for g in added)

    # Fold unowned single upright/bold math letters (e.g. CMBX i,j,k inside
    # "{1, i, j, k}" or CMR S inside "G_f = G_h = S_2") that sit strictly inside
    # an existing inline region's horizontal span on its baseline.
    for r in regions:
        if r.style != "inline":
            continue
        inside_cm = [
            g for g in all_glyphs
            if g.id not in owned and (g.unicode or "").isalpha()
            and (g.font.base_name or "").startswith(("CMR", "CMBX"))
            and g.size >= 0.85 * body_for_base
            and r.bbox[0] + 0.5 < g.x and g.x + g.width < r.bbox[2] - 0.5
            and abs(g.y - r.reps_y) <= 0.35 * body_for_base
            and not any(
                h is not g and h.id not in owned and (h.unicode or "").isalpha()
                and abs(h.y - g.y) <= 0.3 * g.size
                and min(abs(h.x - (g.x + g.width)), abs(g.x - (h.x + h.width))) <= 0.35 * g.size
                for h in all_glyphs
            )
        ]
        if not inside_cm:
            continue
        rgs = sorted([glyph_by_id[i] for i in r.glyph_ids if i in glyph_by_id] + inside_cm,
                     key=lambda g: g.x)
        ub = BBox.union([g.bbox for g in rgs])
        rs = [ru for ru in page.rules if ub.x0 - 0.1 <= ru.bbox.cx <= ub.x1 + 0.1 and ub.y0 - 0.1 <= ru.bbox.cy <= ub.y1 + 0.1]
        late, conf, st, sp, unres, unk = _parse_and_build(page, rgs, rs, Style.TEXT)
        if late:
            r.glyph_ids = [g.id for g in rgs]
            r.bbox = tuple(ub.as_list())
            r.latex = late
            r.confidence = conf; r.structural_confidence = st; r.spacing_confidence = sp
            r.unresolved = unres; r.unknown_nodes = unk
            r.reps_y = _pick_rep_y(rgs, r.reps_y)
            r.reps_x = float(ub.x0)
            owned.update(g.id for g in inside_cm)

    # Recover unowned bold/upright letters with an unowned 8pt superscript
    # sitting directly at upper-right (e.g. \mathbf{i}^2, \mathbf{j}^2).
    for g in list(all_glyphs):
        if g.id in owned or not (g.unicode or "").isalnum():
            continue
        if g.size >= 0.85 * body_for_base or not (g.font.base_name or "").startswith(("CMR", "CMMI", "CMSY")):
            continue
        bases = [b for b in all_glyphs
                 if b.id not in owned and (b.unicode or "").isalpha()
                 and (b.font.base_name or "").startswith(("CMBX", "CMR"))
                 and b.size >= 0.85 * body_for_base
                 and -0.5 <= g.x - (b.x + b.width) <= 2.5
                 and 2.0 <= g.y - b.y <= 0.65 * body_for_base]
        if len(bases) != 1:
            continue
        bg = bases[0]
        pack = [bg, g]
        ub = BBox.union([x.bbox for x in pack])
        late, conf, st, sp, unres, unk = _parse_and_build(page, pack, [], Style.TEXT)
        if late:
            regions.append(Region(
                id=-1, page=page.page, style="inline",
                bbox=tuple(ub.as_list()), glyph_ids=[bg.id, g.id],
                latex=late, confidence=conf, structural_confidence=st,
                spacing_confidence=sp, unresolved=unres, unknown_nodes=unk,
                source="unowned-sup-pair", reps_y=float(bg.y), reps_x=float(ub.x0)))
            owned.update([bg.id, g.id])

    # Split any wide inline region containing \mskip >= 50mu when unowned
    # prose letters occupy that gap (e.g. "is" inside \sqrt[3]{2}) ... \mathbb{Q}).
    wide_split: list[Region] = []
    for r in regions:
        if r.style != "inline" or not re.search(r"\\mskip\s+(?:[5-9]\d|\d{3,})", r.latex):
            wide_split.append(r)
            continue
        prose_in = [g for g in all_glyphs
                    if g.id not in owned and g.unicode and g.unicode.strip()
                    and r.bbox[0] + 1.0 < g.x < r.bbox[2] - 1.0
                    and abs(g.y - r.reps_y) <= 0.4 * body_for_base]
        if not prose_in:
            wide_split.append(r)
            continue
        rgs = sorted((glyph_by_id[i] for i in r.glyph_ids if i in glyph_by_id), key=lambda g: g.x)
        chunks: list[list[Any]] = [[]]
        for g in rgs:
            if chunks[-1] and any(chunks[-1][-1].x + chunks[-1][-1].width < pg.x and pg.x + pg.width < g.x for pg in prose_in):
                chunks.append([g])
            else:
                chunks[-1].append(g)
        if len(chunks) > 1:
            ok_w = True
            made_w: list[Region] = []
            for ch in chunks:
                ub = BBox.union([g.bbox for g in ch])
                rs = [ru for ru in page.rules if ub.x0 - 0.5 <= ru.bbox.cx <= ub.x1 + 0.5 and ub.y0 - 2.0 <= ru.bbox.cy <= ub.y1 + 2.0]
                lt, cf, st, sp, ur, uk = _parse_and_build(page, ch, rs, Style.TEXT)
                if not lt:
                    ok_w = False
                    break
                made_w.append(Region(
                    id=-1, page=page.page, style="inline",
                    bbox=tuple(ub.as_list()), glyph_ids=[g.id for g in ch],
                    latex=lt, confidence=cf, structural_confidence=st,
                    spacing_confidence=sp, unresolved=ur, unknown_nodes=uk,
                    source="wide-mskip-split", reps_y=_pick_rep_y(ch, r.reps_y),
                    reps_x=float(ub.x0)))
            if ok_w:
                wide_split.extend(made_w)
                continue
        wide_split.append(r)
    regions = wide_split

    # Recover unowned radicand digits/letters sitting directly beneath a
    # radical overbar rule whose "√" was parsed without its radicand (e.g.
    # "\sqrt[3]{2}" or "\sqrt{2}" where "2" in CMR12 fell back to prose).
    rad_body = body_size or _body_text_size(page.glyphs)
    for r in regions:
        if r.style != "inline" or ("√" not in r.latex and r"\mathrm{√}" not in r.latex):
            continue
        rgs = [glyph_by_id[i] for i in r.glyph_ids if i in glyph_by_id]
        rads = [g for g in rgs if (g.unicode or "") == "√"]
        if not rads:
            continue
        rad = rads[-1]
        bars = [ru for ru in page.rules
                if ru.bbox.height <= 2.0 and ru.bbox.width >= 2.0
                and abs((rad.x + rad.width) - ru.bbox.x0) <= 3.5
                and abs(rad.y - ru.bbox.cy) <= 4.0]
        if not bars:
            continue
        ru = min(bars, key=lambda x: abs(x.bbox.cy - rad.y))
        extra_rad = [g for g in all_glyphs
                     if g.id not in owned and g.unicode and g.unicode.strip()
                     and ru.bbox.x0 - 1.5 <= g.x <= ru.bbox.x1 + 1.5
                     and 0.0 < ru.bbox.cy - g.y <= 1.2 * rad_body]
        if not extra_rad:
            continue
        pack = sorted(rgs + extra_rad, key=lambda g: g.x)
        ub = BBox.union([g.bbox for g in pack])
        rs = [r0 for r0 in page.rules
              if ub.x0 - 0.5 <= r0.bbox.cx <= ub.x1 + 0.5
              and ub.y0 - 2.0 <= r0.bbox.cy <= ub.y1 + 2.0]
        late, conf, st, sp, unres, unk = _parse_and_build(page, pack, rs, Style.TEXT)
        if late and (r"\sqrt" in late or "√" not in late):
            r.glyph_ids = [g.id for g in pack]
            r.bbox = tuple(ub.as_list())
            r.latex = late
            r.confidence = conf
            r.structural_confidence = st
            r.spacing_confidence = sp
            r.unresolved = unres
            r.unknown_nodes = unk
            r.source = "radical-radicand-recovered"
            r.reps_y = _pick_rep_y(pack, r.reps_y)
            r.reps_x = float(ub.x0)
            owned.update(g.id for g in extra_rad)

    # Accent glyphs are often the only non-text-font glyph in a short inline
    # expression such as "(0-bar)", so inline detection never makes a region
    # for them.  Fold an unowned combining mark with the body glyph it sits
    # on into a small inline math region instead of emitting an empty \bar{}.
    owner_by_gid: dict[int, Region] = {}
    for rr in regions:
        for gid in rr.glyph_ids:
            owner_by_gid[gid] = rr
    for acc in all_glyphs:
        if acc.id in owned or not acc.unicode or not unicodedata.combining(acc.unicode[0]):
            continue
        acx = acc.x + acc.width / 2.0
        bases = [g for g in all_glyphs
                 if g.unicode
                 and not unicodedata.combining(g.unicode[0])
                 and abs((g.x + g.width / 2.0) - acx) <= 0.35 * acc.size
                 and -0.2 <= acc.y - g.y <= 0.6 * acc.size]
        if not bases:
            continue
        base = min(bases, key=lambda g: abs((g.x + g.width / 2.0) - acx))
        owner = owner_by_gid.get(base.id)
        if owner is not None:
            if owner.style == "diagram":
                continue
            pack = sorted([glyph_by_id[i] for i in owner.glyph_ids] + [acc],
                          key=lambda g: g.x)
            ub = BBox.union([g.bbox for g in pack])
            rs = [ru for ru in page.rules
                  if ub.x0 - 2 <= ru.bbox.cx <= ub.x1 + 2
                  and ub.y0 - 2 <= ru.bbox.cy <= ub.y1 + 2]
            style = Style.DISPLAY if owner.style == "display" else Style.TEXT
            late, conf, st, sp, unres, unk = _parse_and_build(page, pack, rs, style)
            if not late or "\\bar{}" in late or "\\hat{}" in late or "\\tilde{}" in late:
                continue
            owner.glyph_ids = [g.id for g in pack]
            owner.bbox = tuple(ub.as_list())
            owner.latex = late
            owner.confidence = conf
            owner.structural_confidence = st
            owner.spacing_confidence = sp
            owner.unresolved = unres
            owner.unknown_nodes = unk
            owned.update(g.id for g in pack)
            for g in pack:
                owner_by_gid[g.id] = owner
            continue
        pack = sorted([base, acc], key=lambda g: g.x)
        late, conf, st, sp, unres, unk = _parse_and_build(
            page, pack, [], Style.TEXT)
        if not late or "\\bar{}" in late or "\\hat{}" in late or "\\tilde{}" in late:
            continue
        ub = BBox.union([g.bbox for g in pack])
        regions.append(Region(
            id=-1, page=page.page, style="inline",
            bbox=tuple(ub.as_list()), glyph_ids=[g.id for g in pack],
            latex=late, confidence=conf, structural_confidence=st,
            spacing_confidence=sp, unresolved=unres, unknown_nodes=unk,
            source="accent-pair", reps_y=float(base.y), reps_x=float(ub.x0)))
        owned.update(g.id for g in pack)

    # sort regions in reading order (top to bottom, left to right)
    regions.sort(key=lambda r: (-round(r.bbox[3], 1), r.bbox[0]))

    # Trim compound-word hyphens in text fonts (CMTI/CMR/LMRoman) at inline
    # region edges when they abut an unowned prose letter (e.g. "$k$-linear").
    owned_all = {gid for r in regions for gid in r.glyph_ids}
    trimmed_regions: list[Region] = []
    for r in regions:
        if r.style != "inline" or len(r.glyph_ids) < 2:
            trimmed_regions.append(r)
            continue
        rgs = sorted((glyph_by_id[i] for i in r.glyph_ids if i in glyph_by_id),
                     key=lambda g: g.x)
        popped = False
        while len(rgs) >= 2:
            last = rgs[-1]
            base_name = (last.font.base_name or "")
            if ((last.unicode or "") == "-"
                    and base_name.startswith(("CMTI", "CMR", "CMBX", "CMCSC", "LMRoman"))):
                has_right_prose = any(
                    g.id not in owned_all
                    and (g.font.base_name or "").startswith(("CMTI", "CMR", "CMBX", "CMCSC", "LMRoman"))
                    and (g.unicode or "").isalpha()
                    and abs(g.y - last.y) <= 0.3 * last.size
                    and -0.5 <= g.x - (last.x + last.width) <= 0.45 * last.size
                    for g in all_glyphs
                )
                at_line_end = not any(
                    g is not last
                    and abs(g.y - last.y) <= 0.3 * last.size
                    and g.x > last.x + last.width - 0.5
                    for g in all_glyphs
                )
                if has_right_prose or at_line_end:
                    owned_all.discard(last.id)
                    rgs.pop()
                    popped = True
                    continue
            break
        while len(rgs) >= 2:
            first = rgs[0]
            base_name = (first.font.base_name or "")
            if ((first.unicode or "") == "-"
                    and base_name.startswith(("CMTI", "CMR", "CMBX", "CMCSC", "LMRoman"))):
                has_left_prose = any(
                    g.id not in owned_all
                    and (g.font.base_name or "").startswith(("CMTI", "CMR", "CMBX", "CMCSC", "LMRoman"))
                    and (g.unicode or "").isalpha()
                    and abs(g.y - first.y) <= 0.3 * first.size
                    and -0.5 <= first.x - (g.x + g.width) <= 0.45 * first.size
                    for g in all_glyphs
                )
                if has_left_prose:
                    owned_all.discard(first.id)
                    rgs.pop(0)
                    popped = True
                    continue
            break
        if popped:
            ub = BBox.union([g.bbox for g in rgs])
            rs = [ru for ru in page.rules
                  if ub.x0 - 0.1 <= ru.bbox.cx <= ub.x1 + 0.1
                  and ub.y0 - 0.1 <= ru.bbox.cy <= ub.y1 + 0.1]
            late, conf, st, sp, unres, unk = _parse_and_build(page, rgs, rs, Style.TEXT)
            if late:
                r.glyph_ids = [g.id for g in rgs]
                r.bbox = tuple(ub.as_list())
                r.latex = late
                r.confidence = conf
                r.structural_confidence = st
                r.spacing_confidence = sp
                r.unresolved = unres
                r.unknown_nodes = unk
                r.reps_y = _pick_rep_y(rgs, r.reps_y)
                r.reps_x = float(ub.x0)
        trimmed_regions.append(r)
    regions = trimmed_regions

    # If an inline region starts with a tiny scriptscript glyph (6pt) hanging
    # far below its own baseline while sitting directly above-right of a script
    # region below (e.g. the "r" in g^{p^r} mistakenly attached to the line
    # above), or contains a small script symbol (e.g. the "~" of \xrightarrow{\cong})
    # hanging >0.55*body below its baseline while sitting directly over "=" / "\to"
    # in an inline region below, transfer that glyph to the region below and reparse both.
    body_for_ss = body_size or _body_text_size(page.glyphs)
    for r in list(regions):
        if r.style != "inline" or len(r.glyph_ids) < 2:
            continue
        rgs = sorted((glyph_by_id[i] for i in r.glyph_ids if i in glyph_by_id),
                     key=lambda g: g.x)
        cand_glyphs = []
        first = rgs[0]
        last = rgs[-1]
        if first.size < 0.62 * body_for_ss and r.reps_y - (first.y + first.height) > 2.5:
            cand_glyphs.append(first)
        if (last is not first and last.size < 0.85 * body_for_ss
                and r.reps_y - last.y > 0.55 * body_for_ss):
            cand_glyphs.append(last)
        for g in rgs:
            if (g is not first and g.size < 0.85 * body_for_ss
                    and (g.unicode or "") == "∼"
                    and g is not last
                    and r.reps_y - g.y > 0.55 * body_for_ss):
                cand_glyphs.append(g)
        for cg in cand_glyphs:
            target = None
            best_dist = None
            for o in regions:
                if o is r or o.style != "inline":
                    continue
                if cg is not first:
                    if (cg.unicode or "") == "∼":
                        if r"\to" not in o.latex and r"\xrightarrow" not in o.latex:
                            continue
                    else:
                        # Trailing script hanging over a big operator below
                        # (e.g. upper limit "s" of \prod below a line's ".").
                        o_gs = [glyph_by_id[gid] for gid in o.glyph_ids if gid in glyph_by_id]
                        if not any((g.font.base_name or "").startswith("CMEX")
                                   and (g.unicode or "") in "∑∏⨁⋂⋃∫"
                                   and abs(cg.x - g.x) <= 0.8 * body_for_ss
                                   and 0.0 <= cg.y - g.y <= 5.0
                                   for g in o_gs):
                            continue
                if (o.bbox[0] - 2.0 <= cg.x <= o.bbox[2] + 4.0
                        and 0.0 <= cg.y - o.reps_y <= 1.15 * body_for_ss):
                    d = abs(cg.y - o.bbox[3]) + max(0.0, cg.x - o.bbox[2])
                    if best_dist is None or d < best_dist:
                        best_dist, target = d, o
            if target is None:
                continue
            cur_rgs = sorted((glyph_by_id[i] for i in r.glyph_ids if i in glyph_by_id),
                             key=lambda g: g.x)
            new_rgs = [g for g in cur_rgs if g.id != cg.id]
            if not new_rgs:
                continue
            ub_r = BBox.union([g.bbox for g in new_rgs])
            rs_r = [ru for ru in page.rules
                    if ub_r.x0 - 0.1 <= ru.bbox.cx <= ub_r.x1 + 0.1
                    and ub_r.y0 - 0.1 <= ru.bbox.cy <= ub_r.y1 + 0.1]
            l_r, c_r, st_r, sp_r, u_r, unk_r = _parse_and_build(page, new_rgs, rs_r, Style.TEXT)
            new_tgs = sorted([glyph_by_id[i] for i in target.glyph_ids if i in glyph_by_id] + [cg],
                             key=lambda g: g.x)
            ub_t = BBox.union([g.bbox for g in new_tgs])
            rs_t = [ru for ru in page.rules
                    if ub_t.x0 - 0.1 <= ru.bbox.cx <= ub_t.x1 + 0.1
                    and ub_t.y0 - 0.1 <= ru.bbox.cy <= ub_t.y1 + 0.1]
            l_t, c_t, st_t, sp_t, u_t, unk_t = _parse_and_build(page, new_tgs, rs_t, Style.TEXT)
            if l_r and l_t:
                r.glyph_ids = [g.id for g in new_rgs]
                r.bbox = tuple(ub_r.as_list())
                r.latex = l_r; r.confidence = c_r; r.structural_confidence = st_r
                r.spacing_confidence = sp_r; r.unresolved = u_r; r.unknown_nodes = unk_r
                r.reps_y = _pick_rep_y(new_rgs, r.reps_y); r.reps_x = float(ub_r.x0)
                target.glyph_ids = [g.id for g in new_tgs]
                target.bbox = tuple(ub_t.as_list())
                target.latex = l_t; target.confidence = c_t; target.structural_confidence = st_t
                target.spacing_confidence = sp_t; target.unresolved = u_t; target.unknown_nodes = unk_t
                target.reps_y = _pick_rep_y(new_tgs, target.reps_y); target.reps_x = float(ub_t.x0)

    # Inside inline \frac{...}{...}, pdfmath can leave a 6pt subscript next to
    # its 8pt numerator/denominator base as "r i" instead of "r_{i}" because the
    # vertical offset (~1pt) is smaller than a 12pt subscript threshold.
    for r in regions:
        if r"\frac{" not in r.latex:
            continue
        rgs = sorted((glyph_by_id[i] for i in r.glyph_ids if i in glyph_by_id),
                     key=lambda g: g.x)
        pairs = []
        for g in rgs:
            if g.size >= 0.62 * body_for_ss or not (g.unicode or "").isalnum():
                continue
            prev_bases = [b for b in rgs
                          if b is not g and 0.62 * body_for_ss <= b.size < 0.85 * body_for_ss
                          and (b.unicode or "").isalpha()
                          and -0.5 <= g.x - (b.x + b.width) <= 2.5
                          and 0.5 <= b.y - g.y <= 3.0]
            if prev_bases:
                base = min(prev_bases, key=lambda b: abs(g.x - (b.x + b.width)))
                pairs.append((base.unicode, g.unicode))
        if pairs:
            for bch, sch in pairs:
                r.latex = re.sub(
                    r"(?<![_^\\])\b" + re.escape(bch) + r"\s+" + re.escape(sch) + r"\b",
                    f"{bch}_{{{sch}}}",
                    r.latex,
                    count=1,
                )

    # A matrix whose entries are script-sized (e.g. 8pt 2x2 matrix inside
    # set-builder notation) is a \begin{smallmatrix}, not a 12pt \begin{matrix}.
    for r in regions:
        if r.style not in ("inline", "display") or r"\begin{matrix}" not in r.latex:
            continue
        rgs = [glyph_by_id[i] for i in r.glyph_ids if i in glyph_by_id]
        cmex_open = [g for g in rgs if (g.font.base_name or "").startswith("CMEX") and (g.unicode or "") in "([{"]
        cmex_close = [g for g in rgs if (g.font.base_name or "").startswith("CMEX") and (g.unicode or "") in ")]}"]
        if not cmex_open or not cmex_close:
            continue
        cmex_open_s = sorted(cmex_open, key=lambda g: g.x)
        cmex_close_s = sorted(cmex_close, key=lambda g: g.x)
        # Pair each CMEX opener with its nearest following CMEX closer so a
        # formula containing multiple matrices (e.g. A B = C on L4 p4) checks
        # each matrix's own inner entries rather than operators between them.
        inners: list[list[Any]] = []
        used_close: set[int] = set()
        for op in cmex_open_s:
            cl = next((c for c in cmex_close_s if c.id not in used_close and c.x > op.x), None)
            if cl is None:
                continue
            used_close.add(cl.id)
            mx0 = op.x + op.width - 0.5
            mx1 = cl.x + 0.5
            inners.append([g for g in rgs
                           if mx0 <= g.x <= mx1
                           and abs(g.y - op.y) <= 2.2 * body_for_ss
                           and not (g.font.base_name or "").startswith("CMEX")])
        if inners and all(len(inn) >= 2 and all(g.size < 0.85 * body_for_ss for g in inn) for inn in inners):
            r.latex = r.latex.replace(r"\begin{matrix}", r"\begin{smallmatrix}").replace(r"\end{matrix}", r"\end{smallmatrix}")
            if r.style == "inline" and len(inners) == 1:
                # Centre inline smallmatrix vertically on the math axis between its two rows.
                ys_inn = [g.y for g in inners[0]]
                r.reps_y = float(0.5 * (min(ys_inn) + max(ys_inn)) - 0.35)

    # Merge stacked CMEX delimiter pieces (e.g. a second "|" directly over
    # another CMEX "|" in \Bigm\vert) and mark display-tall inline operators
    # (\bigcap/\sum sitting >=9.5pt above baseline with \limits) so emit uses
    # \displaystyle instead of \textstyle.
    cmex_stack_changed = True
    while cmex_stack_changed:
        cmex_stack_changed = False
        for i, a in enumerate(regions):
            if a.style != "inline" or len(a.glyph_ids) != 1:
                continue
            ag = glyph_by_id.get(a.glyph_ids[0])
            if not ag or not (ag.font.base_name or "").startswith("CMEX") or (ag.unicode or "") != "|":
                continue
            for j, b in enumerate(regions):
                if i == j or b.style != "inline":
                    continue
                b_bars = [glyph_by_id[gid] for gid in b.glyph_ids
                          if gid in glyph_by_id
                          and (glyph_by_id[gid].font.base_name or "").startswith("CMEX")
                          and (glyph_by_id[gid].unicode or "") == "|"]
                if any(abs(ag.x - bg.x) <= 1.5 and abs(ag.y - bg.y) <= 12.0 for bg in b_bars):
                    b.glyph_ids = sorted(set(b.glyph_ids) | set(a.glyph_ids))
                    gs = [glyph_by_id[gid] for gid in b.glyph_ids if gid in glyph_by_id]
                    b.bbox = tuple(BBox.union([g.bbox for g in gs]).as_list())
                    del regions[i]
                    cmex_stack_changed = True
                    break
            if cmex_stack_changed:
                break

    for r in regions:
        rgs = [glyph_by_id[gid] for gid in r.glyph_ids if gid in glyph_by_id]
        if r.style == "inline" and r"\limits" in r.latex:
            has_body_base = any(
                g.size >= 0.85 * body_for_ss and not (g.font.base_name or "").startswith("CMEX")
                for g in rgs
            )
            if has_body_base and any((g.font.base_name or "").startswith("CMEX")
                                     and (g.unicode or "") in "∑∏⨁⋂⋃∫"
                                     and g.y - r.reps_y >= 10.5 for g in rgs):
                if "displaystyle" not in r.flags:
                    r.flags.append("displaystyle")
        # Restore single-sided tall CMEX braces/delimiters split across prose.
        has_cmex_lbrace = any((g.font.base_name or "").startswith("CMEX") and (g.unicode or "") == "{" for g in rgs)
        has_cmex_rbrace = any((g.font.base_name or "").startswith("CMEX") and (g.unicode or "") == "}" for g in rgs)
        has_cmex_bar = any((g.font.base_name or "").startswith("CMEX") and (g.unicode or "") == "|" for g in rgs)
        if has_cmex_lbrace and not has_cmex_rbrace and r"\{" in r.latex and r"\left\{" not in r.latex:
            r.latex = r.latex.replace(r"\{", r"\left\{", 1) + r" \right."
        elif has_cmex_rbrace and not has_cmex_lbrace and r"\}" in r.latex and r"\right\}" not in r.latex:
            idx_rb = r.latex.rfind(r"\}")
            if idx_rb >= 0:
                r.latex = r.latex[:idx_rb] + r"\Biggl\}" + r.latex[idx_rb + 2:]
        if has_cmex_bar and r"\vert" in r.latex:
            bars_x = [g.x for g in rgs if (g.font.base_name or "").startswith("CMEX") and (g.unicode or "") == "|"]
            mid_rx = 0.5 * (r.bbox[0] + r.bbox[2])
            idx_v = r.latex.rfind(r"\vert") if (bars_x and max(bars_x) > mid_rx and r.latex.count(r"\vert") > 1) else r.latex.find(r"\vert")
            repl_v = r"\bigm\vert" if (has_cmex_lbrace and r.latex[:idx_v].strip()) else r"\big\vert"
            r.latex = r.latex[:idx_v] + repl_v + r.latex[idx_v + 5:]
        # Labeled short arrows in exact sequences (e.g. -\to i -> \xrightarrow{i}).
        if r"\to" in r.latex and "-" in r.latex:
            arrows = [g for g in rgs if (g.unicode or "") == "→"]
            minuses = [g for g in rgs if (g.unicode or "") in ("-", "−")]
            for ga in arrows:
                if not any(abs(gm.x - ga.x) <= 2.5 and abs(gm.y - ga.y) <= 1.0 for gm in minuses):
                    continue
                lbls = [g for g in rgs
                        if g.size < 0.85 * body_for_ss
                        and (g.unicode or "").isalnum()
                        and ga.x - 2.0 <= g.x <= ga.x + 12.0
                        and 4.0 <= g.y - ga.y <= 10.0]
                if len(lbls) == 1:
                    ch = lbls[0].unicode
                    r.latex = re.sub(
                        r"-\s*\\to(?:\s*\\mskip\s+-?[0-9.]+\s*mu)?\s*" + re.escape(ch) + r"(?![A-Za-z0-9_])",
                        r"\\xrightarrow{" + ch + "}",
                        r.latex,
                        count=1,
                    )
        # Replace \left( \sum\limits ... \right) with \Bigl( ... \Bigr) when the
        # measured original CMEX '(' sits <= 12pt above baseline (~9.7pt, not 20.5pt).
        if (r.style in ("display", "inline")
                and (r"\left(" in r.latex or r"\left\{" in r.latex or r"\left\lbrace" in r.latex)
                and (r"\sum\limits" in r.latex or r"\prod\limits" in r.latex)):
            cmex_lp = [g for g in rgs
                       if (g.font.base_name or "").startswith("CMEX")
                       and (g.unicode or "") in ("(", "{")]
            if cmex_lp and max(g.y - r.reps_y for g in cmex_lp) <= 12.0:
                is_big1 = max(g.y - r.reps_y for g in cmex_lp) <= 10.2
                delim_cmd = r"\\bigl" if is_big1 else r"\\Bigl"
                close_cmd = r"\\bigr" if is_big1 else r"\\Bigr"
                r.latex = re.sub(
                    r"\\left\(\s*((?:(?!\\left\(|\\frac|\\begin\{matrix\}).)*?\\(?:sum|prod)\\limits.*?)\s*\\right\)",
                    delim_cmd + r"(\1" + close_cmd + ")",
                    r.latex,
                    flags=re.DOTALL,
                )
                r.latex = re.sub(
                    r"\\left\\\{\s*((?:(?!\\left\\\{|\\frac|\\begin\{matrix\}).)*?\\(?:sum|prod)\\limits.*?)\s*\\right\\\}",
                    delim_cmd + r"\\{\1" + close_cmd + r"\\}",
                    r.latex,
                    flags=re.DOTALL,
                )
                r.latex = re.sub(
                    r"\\left\\lbrace\s*((?:(?!\\left\\lbrace|\\frac|\\begin\{matrix\}).)*?\\(?:sum|prod)\\limits.*?)\s*\\right\\rbrace",
                    delim_cmd + r"\\lbrace \1" + close_cmd + r"\\rbrace",
                    r.latex,
                    flags=re.DOTALL,
                )
        # Restore script-sized \times superscript inside \mathbb{F}_p^{\times}
        # when pdfmath parsed the 6pt \times as a 12pt binary operator.
        if r"\mathbb{F}" in r.latex and r"\times" in r.latex:
            if any((g.unicode or "") == "×" and g.size < 0.62 * body_for_ss for g in rgs):
                r.latex = re.sub(
                    r"(\\mathbb\{F\}_\{[A-Za-z0-9]+\})\s*\\times\b",
                    r"\1^{\\times}",
                    r.latex,
                )
                r.latex = re.sub(
                    r"(\\mathbb\{F\}_\{[A-Za-z0-9]+\})(\s*\})\s*\\times\b",
                    r"\1^{\\times}\2",
                    r.latex,
                )
        # Re-apply \scriptstyle wrapper for small-glyph regions merged after the
        # first pass (e.g. "n k" exponent left outside its display base).
        if (r.style != "display" and r.latex
                and not r.latex.startswith((r"\scriptstyle", r"\scriptscriptstyle"))
                and r"\frac" not in r.latex and r"\binom" not in r.latex
                and r"\begin{" not in r.latex):
            if rgs and max(g.size for g in rgs) < 0.85 * body_for_ss:
                cmd = (r"\scriptscriptstyle " if max(g.size for g in rgs) < 0.55 * body_for_ss
                       else r"\scriptstyle ")
                r.latex = cmd + (r.latex if len(r.glyph_ids) == 1 else "{" + r.latex + "}")
        # Restore dropped \underline{u} marks in polynomial/power series formulas
        # when a short rule sits directly beneath a single letter in the region.
        short_bars = [ru for ru in page.rules
                      if ru.bbox.height <= 1.5 and 2.5 <= ru.bbox.width <= 12.0
                      and r.bbox[0] - 1.5 <= ru.bbox.cx <= r.bbox[2] + 1.5
                      and r.bbox[1] - 2.5 <= ru.bbox.cy <= r.bbox[3] + 2.5]
        if short_bars and len(short_bars) > r.latex.count(r"\underline{") + r.latex.count(r"\overline{"):
            for ru in short_bars:
                cands = [g for g in rgs
                         if (g.unicode or "").isalpha()
                         and 0.3 <= g.y - ru.bbox.cy <= 3.0
                         and abs(g.x - ru.bbox.x0) <= 2.0
                         and abs((g.x + g.width) - ru.bbox.x1) <= 2.5]
                if len(cands) == 1:
                    cg = cands[0]
                    ch = cg.unicode
                    if cg.size < 0.7 * body_for_ss and re.search(r"\^\{\s*" + re.escape(ch) + r"\s*\}", r.latex):
                        r.latex = re.sub(r"\^\{\s*" + re.escape(ch) + r"\s*\}",
                                         r"^{\\underline{" + ch + "}}", r.latex, count=1)
                    elif re.search(r"\(\s*" + re.escape(ch) + r"\s*\)", r.latex):
                        r.latex = re.sub(r"\(\s*" + re.escape(ch) + r"\s*\)",
                                         r"( \\underline{" + ch + "} )", r.latex, count=1)
                    elif len(re.findall(r"(?<![\\A-Za-z{])" + re.escape(ch) + r"(?![A-Za-z])", r.latex)) == 1:
                        r.latex = re.sub(r"(?<![\\A-Za-z{])" + re.escape(ch) + r"(?![A-Za-z])",
                                         r"\\underline{" + ch + "}", r.latex, count=1)
        # Fix 6pt 'n' superscript on \mathbb{N}^n inside \prod/\sum limits when
        # pdfmath drops it outside as "_{n}" or body "n".
        if r"\mathbb{N}" in r.latex and any((g.unicode or "") == "n" and g.size < 0.62 * body_for_ss for g in rgs):
            r.latex = re.sub(
                r"\{\s*\{\s*\}\s*\\(prod|sum)\\limits_\{((?:[^{}]|\{[^{}]*\})*\\mathbb\{N\})\s*\}\s*\}\s*_\{([A-Za-z])\}",
                lambda m: "\\" + m.group(1) + r"\limits_{" + m.group(2) + r"^{" + m.group(3) + r"}}",
                r.latex,
            )
            r.latex = re.sub(
                r"(\\mathbb\{N\})\s*\}\s*([A-Za-z])(?=\s*\\mskip)",
                r"\1^{\2}}",
                r.latex,
            )
        # Fix spurious "\overline{i} 1" when pdfmath misreads stacked x_1^i with no rule.
        if r"\overline{" in r.latex:
            def _fix_fake_ov(m: re.Match[str]) -> str:
                has_ru = any(ru.bbox.height <= 1.5 and r.bbox[0] - 1 <= ru.bbox.cx <= r.bbox[2] + 1
                             and r.bbox[1] - 2 <= ru.bbox.cy <= r.bbox[3] + 2
                             for ru in page.rules)
                if has_ru:
                    return m.group(0)
                return f"{m.group(1)}_{{{m.group(3)}}}^{{{m.group(2)}}}"
            r.latex = re.sub(r"([A-Za-z])\s*\\overline\{([A-Za-z0-9]+)\}\s*([0-9]+)", _fix_fake_ov, r.latex)
        # OpenType unicode-math radical '√' sits at the top of its bar so pdfmath
        # sometimes emits \mathrm{\surd} [n] \overline{x} or a stacked matrix;
        # rewrite to real \sqrt[n]{x} / \sqrt{x}.
        if r"\mathrm{\surd}" in r.latex and r"\overline{" in r.latex:
            r.latex = re.sub(
                r"\\mathrm\{\\surd\}\s*([0-9]+)\s*\\overline\{([^{}]+(?:\{[^{}]*\}[^{}]*)*)\}",
                r"\\sqrt[\1]{\2}",
                r.latex,
            )
            r.latex = re.sub(
                r"\\mathrm\{\\surd\}\s*\\overline\{([^{}]+(?:\{[^{}]*\}[^{}]*)*)\}",
                r"\\sqrt{\1}",
                r.latex,
            )
            r.latex = re.sub(
                r"\\begin\{matrix\}\s*\\mathrm\{\\surd\}\s*([0-9]*)\s*\\\\\s*(?:(.+?),\s*)?\\overline\{([^{}]+(?:\{[^{}]*\}[^{}]*)*)\}(.*?)\s*\\end\{matrix\}",
                lambda m: (
                    (m.group(2) + " , " if m.group(2) else "")
                    + (f"\\sqrt[{m.group(1)}]{{{m.group(3)}}}" if m.group(1) else f"\\sqrt{{{m.group(3)}}}")
                    + m.group(4)
                ),
                r.latex,
                flags=re.DOTALL,
            )

    # Fold stray 6pt superscripts (e.g. "n" of \mathbb{N}^n left as an orphan
    # glyph right beside a display region) back into that display region.
    sup_merged = True
    while sup_merged:
        sup_merged = False
        for i, a in enumerate(regions):
            if a.style != "inline" or a.source != "orphan-glyph":
                continue
            a_gs = [glyph_by_id[gid] for gid in a.glyph_ids if gid in glyph_by_id]
            if not a_gs or max(g.size for g in a_gs) >= 0.7 * body_for_ss:
                continue
            ag0 = min(a_gs, key=lambda g: g.x)
            for j, b in enumerate(regions):
                if i == j or b.style != "display":
                    continue
                b_gs = [glyph_by_id[gid] for gid in b.glyph_ids if gid in glyph_by_id]
                if any(bg.size >= 0.85 * body_for_ss
                       and -0.5 <= ag0.x - (bg.x + bg.width) <= 3.5
                       and 0.0 < ag0.y - bg.y <= 0.75 * body_for_ss
                       for bg in b_gs):
                    pack = sorted(b_gs + a_gs, key=lambda g: g.x)
                    ub = BBox.union([g.bbox for g in pack])
                    rs = [ru for ru in page.rules
                          if ub.x0 - 0.5 <= ru.bbox.cx <= ub.x1 + 0.5
                          and ub.y0 - 2.0 <= ru.bbox.cy <= ub.y1 + 2.0]
                    late, conf, st, sp, unres, unk = _parse_and_build(page, pack, rs, Style.DISPLAY)
                    if late:
                        b.glyph_ids = [g.id for g in pack]
                        b.bbox = tuple(ub.as_list())
                        b.latex = late
                        b.confidence = conf
                        b.structural_confidence = st
                        b.spacing_confidence = sp
                        b.unresolved = unres
                        b.unknown_nodes = unk
                        b.reps_y = _pick_rep_y(pack, b.reps_y)
                        b.reps_x = float(ub.x0)
                        del regions[i]
                        sup_merged = True
                        break
            if sup_merged:
                break

    # Reunite an inline region whose superscript has unclosed '(' (e.g.
    # ^{\mathrm{Gal}(\mathbb{Q}(\sqrt[3]{2}}) with the abutting closing piece
    # ")/ \mathbb{Q}) = ...".
    gal_merged = True
    while gal_merged:
        gal_merged = False
        for i, a in enumerate(regions):
            if a.style != "inline" or a.latex.count("(") <= a.latex.count(")"):
                continue
            if not re.search(r"\^\{(?:[^{}]|\{[^{}]*\})*\((?:[^{}]|\{[^{}]*\})*\}$", a.latex.rstrip()):
                continue
            for j, b in enumerate(regions):
                if i == j or b.style != "inline":
                    continue
                if abs(b.reps_y - a.reps_y) <= 0.5 * body_for_ss and -1.0 <= b.bbox[0] - a.bbox[2] <= 3.0 and b.latex.lstrip().startswith(")"):
                    ags = [glyph_by_id[gid] for gid in a.glyph_ids if gid in glyph_by_id]
                    bgs = [glyph_by_id[gid] for gid in b.glyph_ids if gid in glyph_by_id]
                    pack = sorted(ags + bgs, key=lambda g: g.x)
                    ub = BBox.union([g.bbox for g in pack])
                    rs = [ru for ru in page.rules if ub.x0 - 0.5 <= ru.bbox.cx <= ub.x1 + 0.5 and ub.y0 - 2.0 <= ru.bbox.cy <= ub.y1 + 2.0]
                    lt, cf, st, sp, ur, uk = _parse_and_build(page, pack, rs, Style.TEXT)
                    if lt:
                        lt = re.sub(
                            r"(\^\{(?:[^{}]|\{[^{}]*\})*)\}\s*\)\s*_\{(/\s*\\mathbb\{[A-Z]+\}\s*\))\}",
                            r"\1)\2}",
                            lt,
                        )
                        a.glyph_ids = [g.id for g in pack]
                        a.bbox = tuple(ub.as_list())
                        a.latex = lt
                        a.confidence = cf; a.structural_confidence = st; a.spacing_confidence = sp
                        a.unresolved = ur; a.unknown_nodes = uk
                        a.reps_y = _pick_rep_y(pack, a.reps_y)
                        a.reps_x = float(ub.x0)
                        del regions[j]
                        gal_merged = True
                        break
            if gal_merged:
                break

    # Fold small script-only inline fragments (e.g. ", ..., i" of a_{i_1,...,i_n})
    # that lie horizontally inside an existing display region on the same line.
    disp_sub_merged = True
    while disp_sub_merged:
        disp_sub_merged = False
        for i, a in enumerate(regions):
            if a.style != "inline":
                continue
            a_gs = [glyph_by_id[gid] for gid in a.glyph_ids if gid in glyph_by_id]
            if not a_gs or max(g.size for g in a_gs) >= 0.85 * body_for_ss:
                continue
            for j, b in enumerate(regions):
                if i == j or b.style != "display":
                    continue
                if (b.source != "cases-reconstruction"
                        and abs(a.reps_y - b.reps_y) <= 0.55 * body_for_ss
                        and b.bbox[0] < a.bbox[0] and a.bbox[2] < b.bbox[2]
                        and b.bbox[1] - 4.0 <= a.bbox[1] and a.bbox[3] <= b.bbox[3] + 4.0):
                    b_gs = [glyph_by_id[gid] for gid in b.glyph_ids if gid in glyph_by_id]
                    pack = sorted(b_gs + a_gs, key=lambda g: g.x)
                    ub = BBox.union([g.bbox for g in pack])
                    rs = [ru for ru in page.rules
                          if ub.x0 - 0.5 <= ru.bbox.cx <= ub.x1 + 0.5
                          and ub.y0 - 2.0 <= ru.bbox.cy <= ub.y1 + 2.0]
                    late, conf, st, sp, unres, unk = _parse_and_build(page, pack, rs, Style.DISPLAY)
                    if late:
                        b.glyph_ids = [g.id for g in pack]
                        b.bbox = tuple(ub.as_list())
                        b.latex = late
                        b.confidence = conf; b.structural_confidence = st; b.spacing_confidence = sp
                        b.unresolved = unres; b.unknown_nodes = unk
                        b.reps_y = _pick_rep_y(pack, b.reps_y)
                        b.reps_x = float(ub.x0)
                        del regions[i]
                        disp_sub_merged = True
                        break
            if disp_sub_merged:
                break

    # Rejoin a floating '\sim' split out of a display block with '=' directly below it
    # into inline '\cong' (e.g. R/P \cong Z/(p)), and attach slightly separated
    # superscripts (e.g. \bar{p}^{\,n} with 0.4pt \, gap) to their preceding base.
    sim_merged = True
    while sim_merged:
        sim_merged = False
        for i, a in enumerate(regions):
            if len(a.glyph_ids) != 1 or a.latex.strip() != r"\sim":
                continue
            for j, b in enumerate(regions):
                if i == j or b.latex.strip() != "=":
                    continue
                if abs(a.bbox[0] - b.bbox[0]) <= 2.5 and -1.5 <= a.bbox[1] - b.bbox[3] <= 3.5:
                    ags = [glyph_by_id[gid] for gid in a.glyph_ids if gid in glyph_by_id]
                    bgs = [glyph_by_id[gid] for gid in b.glyph_ids if gid in glyph_by_id]
                    pack = sorted(ags + bgs, key=lambda g: g.x)
                    ub = BBox.union([g.bbox for g in pack])
                    late, conf, st, sp, unres, unk = _parse_and_build(page, pack, [], Style.TEXT)
                    if late:
                        b.glyph_ids = [g.id for g in pack]
                        b.bbox = tuple(ub.as_list())
                        b.latex = late
                        b.style = "inline"
                        b.confidence = conf; b.structural_confidence = st; b.spacing_confidence = sp
                        b.unresolved = unres; b.unknown_nodes = unk
                        b.reps_y = float(bgs[0].y) if bgs else _pick_rep_y(pack, b.reps_y)
                        b.reps_x = float(ub.x0)
                        del regions[i]
                        sim_merged = True
                        break
            if sim_merged:
                break

    sup_gap_merged = True
    while sup_gap_merged:
        sup_gap_merged = False
        for i, a in enumerate(regions):
            if a.style != "inline" or len(a.glyph_ids) > 4:
                continue
            a_gs = [glyph_by_id[gid] for gid in a.glyph_ids if gid in glyph_by_id]
            if not a_gs or max(g.size for g in a_gs) >= 0.85 * body_for_ss:
                continue
            for j, b in enumerate(regions):
                if i == j or b.style != "inline":
                    continue
                gap_x = a.bbox[0] - b.bbox[2]
                dy_y = a.reps_y - b.reps_y
                if -0.2 <= gap_x <= 0.35 * body_for_ss and 0.1 < dy_y <= 0.65 * body_for_ss:
                    b_gs = [glyph_by_id[gid] for gid in b.glyph_ids if gid in glyph_by_id]
                    b_nonacc = [g for g in b_gs if not _is_accent_glyph(g)]
                    if not b_nonacc:
                        continue
                    b_last = max(b_nonacc, key=lambda g: g.x)
                    if not ((b_last.unicode or "").isalnum() or (b_last.unicode or "") in ")]}|′'"):
                        continue
                    pack = sorted(b_gs + a_gs, key=lambda g: g.x)
                    ub = BBox.union([g.bbox for g in pack])
                    rs = [ru for ru in page.rules if ub.x0 - 0.5 <= ru.bbox.cx <= ub.x1 + 0.5 and ub.y0 - 2.0 <= ru.bbox.cy <= ub.y1 + 2.0]
                    late, conf, st, sp, unres, unk = _parse_and_build(page, pack, rs, Style.TEXT)
                    if late:
                        b.glyph_ids = [g.id for g in pack]
                        b.bbox = tuple(ub.as_list())
                        b.latex = late
                        b.confidence = conf; b.structural_confidence = st; b.spacing_confidence = sp
                        b.unresolved = unres; b.unknown_nodes = unk
                        b.reps_y = _pick_rep_y(pack, b.reps_y)
                        b.reps_x = float(ub.x0)
                        del regions[i]
                        sup_gap_merged = True
                        break
            if sup_gap_merged:
                break

    for i, r in enumerate(regions):
        r.id = i

    # --- build text rows from the glyphs not consumed by mathematics --------
    covered: set[int] = set()
    for r in regions:
        covered.update(r.glyph_ids)

    # flag leftover math-font glyphs: they are a coverage defect, not prose
    leftover_math = [g for g in all_glyphs if g.id not in covered and is_math_family((g.font.family or "") + " " + (g.font.base_name or ""))]
    for g in leftover_math:
        warnings.append(
            f"uncovered math-font glyph {g.id} U+{ord(g.unicode[0]) if g.unicode else 0:04X} "
            f"font={g.font.base_name} at x={g.x:.1f} y={g.y:.1f}")

    text_glyphs = [g for g in all_glyphs
                   if g.id not in covered and g.unicode and g.unicode.strip()]
    # cluster by baseline
    text_glyphs.sort(key=lambda g: (-g.y, g.x))
    rows: list[Row] = []
    for g in text_glyphs:
        if rows and abs(g.y - rows[-1].baseline) <= 0.6:
            rows[-1].items.append(g)
        else:
            rows.append(Row(baseline=float(g.y), items=[g]))

    # Attach region placeholders to a row whose baseline lies inside the
    # region's vertical span.  A big operator's own baseline can be shifted
    # away from the line baseline, so its y must not be used to invent a row.
    for r in regions:
        if r.style == "diagram":
            # The diagram builder measures the baseline of its top row.  An
            # xymatrix's high vertical extent must attach to that baseline,
            # not to an unrelated text row that happens to lie inside its bbox.
            near = [row for row in rows if abs(row.baseline - r.reps_y) <= 0.8]
            if near:
                target = min(near, key=lambda row: abs(row.baseline - r.reps_y))
                target.items.append(r)
            else:
                rows.append(Row(baseline=float(r.reps_y), items=[r]))
            continue
        inside = [row for row in rows
                  if r.bbox[1] - 0.01 <= row.baseline <= r.bbox[3] + 0.01]
        if inside:
            target = min(inside, key=lambda row: abs(row.baseline - r.reps_y))
            target.items.append(r)
        else:
            # A one-glyph orphan's metric bbox can sit slightly above the
            # baseline (e.g. "=" has height/depth that excludes y).  If a row
            # already exists at the representative baseline, attach there
            # instead of creating a duplicate row (which would reorder the
            # glyph sequence).
            near = [row for row in rows if abs(row.baseline - r.reps_y) <= 0.8]
            if near:
                target = min(near, key=lambda row: abs(row.baseline - r.reps_y))
                target.items.append(r)
            else:
                rows.append(Row(baseline=float(r.reps_y), items=[r]))

    for row in rows:
        row.items.sort(key=lambda it: (float(it.x) if hasattr(it, "x") else float(it.reps_x)))
    rows.sort(key=lambda row: -row.baseline)

    unaccounted = set(g.id for g in all_glyphs) - covered - {g.id for g in text_glyphs}
    if unaccounted:
        warnings.append(f"{len(unaccounted)} glyphs unaccounted (whitespace/empty unicode)")

    return PageAnalysis(
        page=page.page, width=page.width, height=page.height,
        glyphs=all_glyphs, rules=list(page.rules), regions=regions, rows=rows,
        warnings=warnings, covered_glyph_ids=covered,
        unaccounted_glyph_ids=unaccounted,
    )
