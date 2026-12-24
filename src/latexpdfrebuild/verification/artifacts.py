"""Audit generated .tex / .md artifacts and estimate token efficiency.

This module is independent of the converter: it only reads the produced text
files.  It checks syntax/structure balance, semantic-command richness, layout
noise (fixed-coordinate boxes) and KaTeX-risk constructs in Markdown math.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any, Optional


# ---------------------------------------------------------------------------
# Token estimation (documented heuristic; no external tokenizer required)
# ---------------------------------------------------------------------------

_CJK_RANGES = (
    (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF),
    (0x3040, 0x30FF), (0xAC00, 0xD7AF), (0x20000, 0x2FA1F),
)


def _is_cjk(ch: str) -> bool:
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in _CJK_RANGES)


def estimate_tokens(text: str) -> dict[str, Any]:
    """Heuristic token estimate for budget comparisons.

    * CJK characters count as 1 token each;
    * other non-ASCII characters count as 1 token each;
    * ASCII alphanumeric runs count as ``ceil(len / 4)`` tokens;
    * ASCII punctuation / symbols count as 1 token each.

    This is a deterministic, model-independent estimate meant for relative
    comparisons (MD vs TeX vs PDF plain text), not an exact tokenizer count.
    """
    if not text:
        return {"chars": 0, "cjk_chars": 0, "ascii_runs": 0, "approx_tokens": 0}
    cjk = sum(1 for ch in text if _is_cjk(ch))
    other_non_ascii = sum(1 for ch in text if ord(ch) > 127 and not _is_cjk(ch))
    approx = cjk + other_non_ascii
    runs = 0
    # LaTeX control words group as one token; ASCII words split ~4 chars/token;
    # runs of punctuation/braces group (closer to real BPE behavior than 1/char).
    for m in re.finditer(r"\\[a-zA-Z]+\*?|[A-Za-z0-9]+|[^\sA-Za-z0-9]+", text):
        tok = m.group(0)
        if tok.startswith("\\") and len(tok) > 1 and tok[1:2].isalpha():
            approx += 1
        elif tok[0].isascii() and tok[0].isalnum():
            runs += 1
            approx += math.ceil(len(tok) / 4)
        else:
            non_cjk = sum(1 for c in tok if ord(c) <= 127)
            if non_cjk:
                approx += max(1, math.ceil(non_cjk / 3))
    return {
        "chars": len(text),
        "cjk_chars": cjk,
        "ascii_runs": runs,
        "approx_tokens": int(approx),
    }


# ---------------------------------------------------------------------------
# Shared LaTeX syntax helpers
# ---------------------------------------------------------------------------

def _strip_tex_comments(text: str) -> str:
    out_lines: list[str] = []
    for line in text.splitlines():
        buf: list[str] = []
        i = 0
        while i < len(line):
            ch = line[i]
            if ch == "%" and (i == 0 or line[i - 1] != "\\"):
                break
            buf.append(ch)
            i += 1
        out_lines.append("".join(buf))
    return "\n".join(out_lines)


def _brace_balance(s: str) -> tuple[bool, int, int]:
    depth = 0
    min_depth = 0
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            min_depth = min(min_depth, depth)
        i += 1
    return depth == 0 and min_depth >= 0, depth, min_depth


def _env_balance(s: str) -> tuple[bool, list[dict[str, Any]]]:
    stack: list[str] = []
    issues: list[dict[str, Any]] = []
    for m in re.finditer(r"\\(begin|end)\s*\{([^}]+)\}", s):
        kind, name = m.group(1), m.group(2).strip()
        if kind == "begin":
            stack.append(name)
        else:
            if stack and stack[-1] == name:
                stack.pop()
            else:
                issues.append({"kind": "mismatch", "end": name, "open_stack": stack[-5:]})
                if name in stack:
                    while stack and stack[-1] != name:
                        stack.pop()
                    if stack:
                        stack.pop()
    for name in stack:
        issues.append({"kind": "unclosed", "begin": name})
    return (not issues and not stack), issues


def _left_right_balance(s: str) -> tuple[bool, int, int]:
    left = len(re.findall(r"\\left(?![A-Za-z])", s))
    right = len(re.findall(r"\\right(?![A-Za-z])", s))
    return left == right, left, right


def _dollar_balance(s: str) -> tuple[bool, int, int]:
    """Count unescaped ``$`` and ``$$`` delimiters; returns (ok, inline_pairs, display_pairs)."""
    i = 0
    n = len(s)
    singles = 0
    doubles = 0
    while i < n:
        ch = s[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "$":
            if i + 1 < n and s[i + 1] == "$":
                doubles += 1
                i += 2
                continue
            singles += 1
        i += 1
    return (singles % 2 == 0 and doubles % 2 == 0), singles // 2, doubles // 2


def _count(pattern: str, text: str, flags: int = 0) -> int:
    return len(re.findall(pattern, text, flags))


# ---------------------------------------------------------------------------
# TeX audit
# ---------------------------------------------------------------------------

_TEX_SEMANTIC_ENVS = (
    "theorem", "lemma", "proposition", "corollary", "definition", "example",
    "remark", "proof", "claim", "axiom", "exercise", "problem", "notation",
    "itemize", "enumerate", "description", "tabular", "tabularx", "longtable",
    "equation", "align", "gather", "multline", "eqnarray", "displaymath",
    "matrix", "pmatrix", "bmatrix", "vmatrix", "Vmatrix", "smallmatrix",
    "cases", "CD",
)
_TEX_LAYOUT_PATTERNS = {
    "makebox": r"\\makebox\b",
    "hspace": r"\\hspace\*?\s*\{",
    "kern": r"\\kern\b",
    "raisebox": r"\\raisebox\b",
    "pdfsavepos": r"\\pdfsavepos\b",
    "vspace": r"\\vspace\*?\s*\{",
    "fontsize": r"\\fontsize\b",
    "selectfont": r"\\selectfont\b",
    "hbox": r"\\hbox\b",
    "vbox": r"\\vbox\b",
}


def audit_tex(text: str) -> dict[str, Any]:
    """Audit a generated LaTeX source for syntax balance and structure."""
    stripped = _strip_tex_comments(text)
    braces_ok, brace_depth, brace_min = _brace_balance(stripped)
    env_ok, env_issues = _env_balance(stripped)
    dollars_ok, inline_math, display_math = _dollar_balance(stripped)
    bracket_math = _count(r"\\\[", stripped) + _count(r"\\\]", stripped)
    bracket_ok = _count(r"\\\[", stripped) == _count(r"\\\]", stripped)
    paren_ok = _count(r"\\\(", stripped) == _count(r"\\\)", stripped)
    math_ok = dollars_ok and bracket_ok and paren_ok
    lr_ok, left_n, right_n = _left_right_balance(stripped)

    env_counts = {
        name: _count(r"\\begin\s*\{" + re.escape(name) + r"\*?\}", stripped)
        for name in _TEX_SEMANTIC_ENVS
    }
    env_counts = {k: v for k, v in env_counts.items() if v}
    section_count = _count(r"\\(?:chapter|section|subsection|subsubsection)\*?\s*\{", stripped)
    display_math_total = (
        display_math + _count(r"\\\[", stripped)
        + sum(env_counts.get(k, 0) for k in ("equation", "align", "gather", "multline", "eqnarray", "displaymath"))
    )
    layout_counts = {name: _count(pat, stripped) for name, pat in _TEX_LAYOUT_PATTERNS.items()}
    layout_counts = {k: v for k, v in layout_counts.items() if v}
    layout_total = sum(layout_counts.values())
    tok = estimate_tokens(text)
    from .mathast import audit_tex_formulas
    formula_ast = audit_tex_formulas(text)

    syntax_ok = braces_ok and env_ok and math_ok and lr_ok
    return {
        "chars": tok["chars"],
        "approx_tokens": tok["approx_tokens"],
        "has_documentclass": bool(re.search(r"\\documentclass\b", stripped)),
        "syntax_ok": syntax_ok,
        "braces": {"ok": braces_ok, "depth": brace_depth, "min_depth": brace_min},
        "environments": {"ok": env_ok, "issues": env_issues[:20], "counts": env_counts},
        "math_delimiters": {
            "ok": math_ok,
            "inline_dollar_pairs": inline_math,
            "display_dollar_pairs": display_math,
            "bracket_pairs": _count(r"\\\[", stripped),
            "paren_pairs": _count(r"\\\(", stripped),
        },
        "left_right": {"ok": lr_ok, "left": left_n, "right": right_n},
        "structure": {
            "section_commands": section_count,
            "semantic_environments": env_counts,
            "semantic_environment_total": sum(env_counts.values()),
            "display_math_total": display_math_total,
            "bold_commands": _count(r"\\(?:textbf|mathbf|boldsymbol|bm)\b", stripped),
            "italic_commands": _count(r"\\(?:textit|emph|mathit)\b", stripped),
            "has_semantic_structure": bool(section_count or env_counts or display_math_total),
            "formula_ast": formula_ast,
        },
        "layout": {
            "commands": layout_counts,
            "total": layout_total,
            "per_1000_tokens": round(layout_total * 1000.0 / max(1, tok["approx_tokens"]), 2),
            "is_layout_clone_like": layout_total >= 20,
        },
        "passed": syntax_ok,
    }


# ---------------------------------------------------------------------------
# Markdown audit
# ---------------------------------------------------------------------------

_KATEX_RISK_PATTERNS = {
    "mskip_or_mkern": r"\\(?:mskip|mkern)\b",
    "xymatrix": r"\\xymatrix\b",
    "llbracket_rrbracket": r"\\(?:llbracket|rrbracket)\b",
    "mapstochar": r"\\mapstochar\b",
    "not_equals_split": r"\\not\s*=",
    "mathrm_mo_split": r"\\mathrm\s*\{\s*mo\s*\}",
    "normalsize_in_text": r"\\normalsize\b",
    "raw_unicode_math": r"[\U0001D400-\U0001D7FF]",
}


def _strip_fenced_code(md: str) -> str:
    return re.sub(r"^```.*?^```\s*$", "", md, flags=re.MULTILINE | re.DOTALL)


def _extract_md_math(md: str) -> tuple[list[str], list[str], bool]:
    """Return (display_math_segments, inline_math_segments, delimiters_balanced)."""
    text = _strip_fenced_code(md)
    displays: list[str] = []
    ok = True
    i = 0
    n = len(text)
    out: list[str] = []
    while i < n:
        if text.startswith("$$", i) and (i == 0 or text[i - 1] != "\\"):
            end = i + 2
            found = -1
            while end < n:
                if text.startswith("$$", end) and text[end - 1] != "\\":
                    found = end
                    break
                end += 1
            if found < 0:
                ok = False
                out.append(text[i:])
                break
            displays.append(text[i + 2:found])
            out.append(" ")
            i = found + 2
            continue
        out.append(text[i])
        i += 1
    rest = "".join(out)

    inlines: list[str] = []
    i = 0
    n = len(rest)
    buf: list[str] = []
    while i < n:
        ch = rest[i]
        if ch == "\\":
            buf.append(rest[i:i + 2])
            i += 2
            continue
        if ch == "$":
            # Inline math until next unescaped single '$'.
            j = i + 1
            found = -1
            while j < n:
                if rest[j] == "\\":
                    j += 2
                    continue
                if rest[j] == "$":
                    found = j
                    break
                j += 1
            if found < 0:
                ok = False
                buf.append(rest[i:])
                break
            inlines.append(rest[i + 1:found])
            buf.append(" ")
            i = found + 1
            continue
        buf.append(ch)
        i += 1
    return displays, inlines, ok


def audit_markdown(text: str) -> dict[str, Any]:
    """Audit Markdown output: math/structure balance and KaTeX risks."""
    displays, inlines, delimiters_ok = _extract_md_math(text)
    math_segments = displays + inlines
    braces_ok = True
    brace_issues = 0
    for seg in math_segments:
        ok, depth, _ = _brace_balance(seg)
        if not ok:
            braces_ok = False
            brace_issues += 1
    joined_math = "\n".join(math_segments)
    env_ok, env_issues = _env_balance(joined_math)
    lr_ok, left_n, right_n = _left_right_balance(joined_math)
    katex_risks = {name: _count(pat, joined_math) for name, pat in _KATEX_RISK_PATTERNS.items()}
    katex_risks = {k: v for k, v in katex_risks.items() if v}
    katex_risk_total = sum(katex_risks.values())

    no_code = _strip_fenced_code(text)
    heading_levels: dict[str, int] = {}
    for m in re.finditer(r"^(#{1,6})\s+\S", no_code, flags=re.MULTILINE):
        lvl = str(len(m.group(1)))
        heading_levels[lvl] = heading_levels.get(lvl, 0) + 1
    table_rows = len(re.findall(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$", no_code, flags=re.MULTILINE))
    list_items = len(re.findall(r"^\s*(?:[-*+]|\d+[.)])\s+\S", no_code, flags=re.MULTILINE))
    images = len(re.findall(r"!\[[^\]]*\]\([^)]+\)", no_code))
    links = len(re.findall(r"(?<!!)\[[^\]]+\]\([^)]+\)", no_code))
    fenced_blocks = len(re.findall(r"^```", text, flags=re.MULTILINE)) // 2
    tok = estimate_tokens(text)
    from .mathast import parse_math
    ast_ok = 0
    ast_errors: list[dict[str, Any]] = []
    for idx, seg in enumerate(math_segments):
        try:
            parse_math(seg)
            ast_ok += 1
        except Exception as exc:
            if len(ast_errors) < 20:
                ast_errors.append({"index": idx, "error": f"{type(exc).__name__}: {exc}", "tex": seg[:160]})

    syntax_ok = delimiters_ok and braces_ok and env_ok and lr_ok
    return {
        "chars": tok["chars"],
        "approx_tokens": tok["approx_tokens"],
        "syntax_ok": syntax_ok,
        "math_delimiters": {
            "ok": delimiters_ok,
            "display_segments": len(displays),
            "inline_segments": len(inlines),
        },
        "braces": {"ok": braces_ok, "issues": brace_issues},
        "environments": {"ok": env_ok, "issues": env_issues[:20]},
        "left_right": {"ok": lr_ok, "left": left_n, "right": right_n},
        "katex": {
            "risk_counts": katex_risks,
            "risk_total": katex_risk_total,
            "passed": katex_risk_total == 0,
        },
        "structure": {
            "headings": heading_levels,
            "heading_total": sum(heading_levels.values()),
            "display_math": len(displays),
            "inline_math": len(inlines),
            "tables": table_rows,
            "list_items": list_items,
            "images": images,
            "links": links,
            "fenced_code_blocks": fenced_blocks,
            "formula_ast": {
                "formula_count": len(math_segments),
                "parsed_ok": ast_ok,
                "parse_error_count": len(math_segments) - ast_ok,
                "errors": ast_errors,
            },
        },
        "passed": syntax_ok and katex_risk_total == 0,
    }


# ---------------------------------------------------------------------------
# Combined artifact audit
# ---------------------------------------------------------------------------

def audit_artifacts(
    tex_path: Optional[str | Path] = None,
    md_path: Optional[str | Path] = None,
    *,
    pdf_text_tokens: Optional[int] = None,
) -> dict[str, Any]:
    """Audit optional .tex/.md outputs and report token comparisons."""
    tex_audit = None
    md_audit = None
    tex_text = None
    md_text = None
    missing_paths: list[str] = []
    if tex_path is not None:
        if Path(tex_path).is_file():
            tex_text = Path(tex_path).read_text(encoding="utf-8", errors="replace")
            tex_audit = audit_tex(tex_text)
            tex_audit["path"] = str(tex_path)
        else:
            missing_paths.append(str(tex_path))
    if md_path is not None:
        if Path(md_path).is_file():
            md_text = Path(md_path).read_text(encoding="utf-8", errors="replace")
            md_audit = audit_markdown(md_text)
            md_audit["path"] = str(md_path)
        else:
            missing_paths.append(str(md_path))

    provided = tex_audit is not None or md_audit is not None or bool(missing_paths)
    tokens: dict[str, Any] = {}
    if md_audit is not None:
        tokens["md"] = {"chars": md_audit["chars"], "approx_tokens": md_audit["approx_tokens"]}
    if tex_audit is not None:
        tokens["tex"] = {"chars": tex_audit["chars"], "approx_tokens": tex_audit["approx_tokens"]}
    if md_audit is not None and tex_audit is not None and tex_audit["approx_tokens"] > 0:
        tokens["md_vs_tex_ratio"] = round(md_audit["approx_tokens"] / tex_audit["approx_tokens"], 4)
    if pdf_text_tokens:
        tokens["pdf_plain_text_baseline"] = int(pdf_text_tokens)
        if md_audit is not None:
            tokens["md_vs_pdf_ratio"] = round(md_audit["approx_tokens"] / pdf_text_tokens, 4)
        if tex_audit is not None:
            tokens["tex_vs_pdf_ratio"] = round(tex_audit["approx_tokens"] / pdf_text_tokens, 4)

    passed = True
    if tex_audit is not None:
        passed = passed and tex_audit["passed"]
    if md_audit is not None:
        passed = passed and md_audit["passed"]
    return {
        "provided": provided,
        "passed": passed and not missing_paths,
        "missing_paths": missing_paths,
        "tex": tex_audit,
        "md": md_audit,
        "tokens": tokens,
    }
