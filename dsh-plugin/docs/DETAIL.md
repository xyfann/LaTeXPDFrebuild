# latexpdf2tex — LaTeX-generated PDF → LaTeX

`latexpdf2tex` deterministically reverses a **LaTeX-generated born-digital PDF**
into readable LaTeX / Markdown and proves the result by recompiling it.

**Scope:** only PDFs whose producer is a TeX engine (`pdfTeX`, `XeTeX`,
`LuaTeX`, `dvipdfmx`). Scans, Word exports, browser prints and other arbitrary
PDFs are not supported; `pdf2tex_inspect` rejects them.

## Tools

| tool | purpose |
|---|---|
| `pdf2tex_inspect` | print producer/creator, page count and the LaTeX scope check |
| `pdf2tex_convert` | convert a PDF file or directory → `.tex`, `.md`, `.report.json`, `.verify.pdf` |
| `pdf2tex_verify` | compare an original and rebuilt PDF glyph-by-glyph, page-by-page |

All three shell out to the standalone Python package (`latexpdf2tex`). Nothing
here is a vision/OCR or LLM step.

## Requirements

- Python ≥ 3.10 with the `latexpdf2tex` package (this repository, `pip install -e .`)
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

