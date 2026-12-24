# LaTeXPDFrebuild — LaTeX PDF Rebuilder & Verifier

`latexpdfrebuild` deterministically reverses a **LaTeX-generated born-digital PDF**
into LaTeX / Markdown and checks it by recompiling (legacy roundtrip tools below),
and also ships the independent, reflow-tolerant **Verifier v2**.

**Scope:** only PDFs whose producer is a TeX engine (`pdfTeX`, `XeTeX`,
`LuaTeX`, `dvipdfmx`). Scans, Word exports, browser prints and other arbitrary
PDFs are not supported; `latexpdfrebuild_inspect` rejects them.

## Tools

| tool | purpose |
|---|---|
| `latexpdfrebuild_inspect` | print producer/creator, page count and the LaTeX scope check |
| `latexpdfrebuild_convert` | convert a PDF file or directory → `.tex`, `.md`, `.report.json`, `.verify.pdf` |
| `latexpdfrebuild_verify` | compare an original and rebuilt PDF glyph-by-glyph, page-by-page |

All three shell out to the standalone Python package (`latexpdfrebuild`). Nothing
here is a vision/OCR or LLM step. They wrap the legacy converter and page-exact
`verify` command; **Verifier v2** (`verify-doc` / `verify-batch`, ATE hard bins
H1–H5 and soft bins Bxx with reflow-tolerant content, script-role, style-class and
object checks) is exposed by the Python CLI and `skill/SKILL.md`, not yet as a
separate DSH tool row in this bundle.

## Requirements

- Python ≥ 3.10 with the `latexpdfrebuild` package (this repository, `pip install -e .`)
- TeX Live (`pdflatex` and/or `xelatex`; `xy` package for Xy-pic diagrams)
- `pdfmath==0.1.0` (a dependency of the Python package)

If `python` is not the right executable, edit the plugin row's `config.python`
in the profile patch.

## Notes

- Verification uses a small geometric tolerance (default 1.75 TeX pt ≈ 0.6 mm)
  because equivalent re-typesetting can differ by sub-point amounts. `exact`
  verdicts mean this tolerance-level equivalence, not byte-identical PDFs.
- Unresolved glyphs/regions (e.g. complex TikZ or unknown Xy-pic diagrams) are
  reported with page + bbox and visible placeholders — not dropped.
- v0.1 supports text, inline/display math, fractions, scripts, large operators,
  matrices, delimiters, accents and simple Xy-pic triangle diagrams. It is not a
  proof of coverage for every LaTeX package.
