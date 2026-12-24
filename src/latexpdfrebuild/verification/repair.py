"""Deterministic, conservative artifact repairs for ATE retest bins.

Only repairs whose correctness is structural/normalising (no content change)
are automated here — e.g. dropping redundant TeX glue in Markdown math or
replacing unsupported command spellings with standard equivalents.  Inputs are
never overwritten; repaired outputs are written to a separate directory.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .artifacts import audit_markdown

_MD_RULES: list[tuple[str, str, str]] = [
    ("drop_mskip_mkern", r"\\(?:mskip|mkern)\s*-?[0-9.]+\s*mu\s*", " "),
    ("mapstochar_to", r"\\mapstochar\s*\\to(?![A-Za-z])", r"\mapsto"),
    ("not_equals", r"\\not\s*=", r"\neq"),
    ("mathrm_mod_split", r"\\mathrm\s*\{\s*mo\s*\}\s*\\mathrm\s*\{\s*d\s*\}", r"\bmod"),
    ("mathrm_mod", r"\\mathrm\s*\{\s*mod\s*\}", r"\bmod"),
    ("lhd_to_katex", r"\\lhd\b", r"\vartriangleleft"),
    ("rhd_to_katex", r"\\rhd\b", r"\vartriangleright"),
    ("lhook_to_hookrightarrow", r"\\lhook\s*\\to\b", r"\hookrightarrow"),
    ("normalsize_text_minus", r"\\text\{\\normalsize\\textit\{-\}\}", r"\text{-}"),
]


import re


# Code spans (fenced ``` / ~~~ or inline backticks) — NEVER touch these.
_CODE_SPAN_RE = re.compile(r"(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]+`)")
# Math spans ($$...$$, $...$, \[...\], \(...\)) — the ONLY regions repaired.
_MATH_SPAN_RE = re.compile(
    r"(?<!\\)(\$\$)([\s\S]*?)(?<!\\)\$\$"
    r"|(?<!\\)(\$)(?!\$)([^$\n]+?)(?<!\\)\$"
    r"|\\\[([\s\S]*?)\\\]"
    r"|\\\(([\s\S]*?)\\\)"
)


def normalize_md_math_text(md_text: str) -> tuple[str, dict[str, int]]:
    """Apply conservative normalisation ONLY inside math spans.

    Code blocks, inline code spans and plain prose are left byte-identical so
    automatic repair can never alter documentation or non-math content.
    """
    counts = {name: 0 for name, _, _ in _MD_RULES}
    out: list[str] = []
    for chunk in _CODE_SPAN_RE.split(md_text):
        if chunk.startswith(("```", "~~~", "`")):
            out.append(chunk)
            continue
        pos = 0
        for m in _MATH_SPAN_RE.finditer(chunk):
            out.append(chunk[pos:m.start()])
            seg = m.group(0)
            for name, pat, repl in _MD_RULES:
                seg, n = re.subn(pat, lambda _m, r=repl: r, seg)
                counts[name] += n
            out.append(seg)
            pos = m.end()
        out.append(chunk[pos:])
    total = sum(counts.values())
    return "".join(out), ({k: v for k, v in counts.items() if v} if total else {})


def repair_markdown_file(md_path: str | Path, out_dir: str | Path) -> dict[str, Any]:
    """Write a normalised copy and re-run the Markdown audit (retest)."""
    src = Path(md_path)
    before_text = src.read_text(encoding="utf-8", errors="replace")
    before_audit = audit_markdown(before_text)
    after_text, applied = normalize_md_math_text(before_text)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    dst = out / f"{src.stem}.repaired.md"
    dst.write_text(after_text, encoding="utf-8")
    after_audit = audit_markdown(after_text)
    return {
        "retest_supported": True,
        "repair_applied": bool(applied),
        "replacements": applied,
        "repaired_path": str(dst.resolve()),
        "before": {
            "passed": before_audit["passed"],
            "syntax_ok": before_audit["syntax_ok"],
            "katex_risk_total": before_audit["katex"]["risk_total"],
        },
        "after": {
            "passed": after_audit["passed"],
            "syntax_ok": after_audit["syntax_ok"],
            "katex_risk_total": after_audit["katex"]["risk_total"],
            "approx_tokens": after_audit["approx_tokens"],
        },
        "resolved": (not before_audit["passed"]) and after_audit["passed"],
    }
