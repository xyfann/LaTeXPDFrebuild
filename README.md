# LaTeXPDFrebuild (`latexpdfrebuild`)

**Rebuild LaTeX from TeX-generated PDF display lists — math-heavy documents + Markdown + roundtrip report.**

> Scope: only born-digital PDFs produced by a LaTeX engine (`pdfTeX`, `XeTeX`,
> `LuaTeX`, `dvipdfmx`). This is **not** a general PDF converter, not OCR,
> and not for scanned papers. Inputs whose producer is not a TeX engine are
> rejected with an explicit error. See [Scope and limits](#scope-and-limits).

`latexpdfrebuild` reads the positioned glyphs, fonts, font sizes, rules and
layout of a LaTeX-generated PDF, reconstructs the text / mathematics
structure, emits readable LaTeX and Markdown with real `$...$` / `$$...$$`
math, and then **proves the result by recompiling it and comparing it glyph by
glyph with the original PDF**. No vision model is used in the conversion
pipeline.

## Install

```powershell
python -m pip install -e .
```

Requirements: Python ≥ 3.10, `pymupdf`, `pdfminer.six`, `pdfmath==0.1.0`
(installed automatically), and TeX Live (for verification: `pdflatex` and
`xelatex`; `xy` package for Xy-pic diagrams). The test system was Python 3.14,
TeX Live 2024, DSH 0.3.0-rc.3.

For this machine the package is installed in editable mode from this checkout
(`python -m pip install -e . --no-deps`); `python -m latexpdfrebuild …` works from
any directory. The `Scripts` directory of this Python is not on PATH, so use
`python -m latexpdfrebuild` (or add that directory to PATH) rather than relying
on the bare console command.

## CLI

```powershell
# metadata + scope check (rejects non-LaTeX PDFs)
latexpdfrebuild inspect "paper.pdf"

# one PDF
latexpdfrebuild convert "paper.pdf" --out out\paper

# a directory of PDFs
latexpdfrebuild convert path\to\pdfs --out out\batch --pattern "*.pdf"

# compare a rebuilt PDF with the original (stand-alone oracle)
latexpdfrebuild verify original.pdf rebuilt.pdf
```

`convert` exits 0 only when the roundtrip verification passed. A conversion
that cannot be completed honestly reports `CHECK` / a non-zero exit status
and writes the details into the report; it does not silently drop glyphs.

### Outputs

| File | Content |
|---|---|
| `<name>.tex` | Complete compilable LaTeX (`article`, amsmath/amssymb; Xy-pic when needed) |
| `<name>.md` | Readable Markdown: headings, paragraphs, bold theorem labels, `$...$` / `$$...$$` math |
| `<name>.report.json` | Per-page and per-region provenance: bbox, glyph ids, font/confidence, unknowns, verification details |
| `<name>.verify.pdf` | The recompiled PDF produced from `<name>.tex` |

The report includes absolute paths, per-region LaTeX and glyph ids, and the
full verification result.

## Python API

The engine is an ordinary Python package and does not depend on DSH:

```python
from latexpdfrebuild import inspect_pdf, convert_pdf

info = inspect_pdf(r"paper.pdf")      # raises NotLatexGeneratedError otherwise
report = convert_pdf(r"paper.pdf", r"out\paper")
print(report["summary"]["roundtrip_passed"])
```

Internal building blocks (`latexpdfrebuild.analyze`, `.emit`, `.verify`) are
also importable for experiments.

## How verification works

The rebuilt `.tex` is compiled with the engine family matching the original
producer (`pdflatex` for pdfTeX, `xelatex` for xdvipdfmx, `lualatex` for
LuaTeX), then compared with the original PDF:

1. same page count and page size;
2. **every glyph**, in reading order: same Unicode character, same font
   family, same font size, same position (x, baseline y);
3. horizontal/vertical rules (fraction bars, etc.) have the same geometry;
4. the maximum displacement must be within the tolerance (default **1.75 TeX
   points**, about 0.6 mm). `exact` is a verdict **within tolerance**, not a
   byte-identical PDF claim; PDF metadata/compression are never compared.

A page that differs is reported as `shifted` or `different` with the first
5000 mismatching glyphs in the JSON report.

### Verifier v2 (experimental, independent of `convert`)

A new standalone verifier lives in `src/latexpdfrebuild/verification/`.  It
targets semantic correctness and human visual/style closeness rather than
exact pagination, and classifies results with **ATE-style hard bins (H1–H5) and
soft bins (Bxx)** plus 0–100 scores:

* **content** — reading-order text/math token stream; ignores line breaks, page
  breaks, page count and font family names;
* **formula / style** — formula structure AST comparison when source `.tex` is
  provided (`--ref-tex`), script-offset diagnostics, and bold/italic/family-class/
  size-tier checks (font family names are collapsed);
* **objects** — images, curved/filled vector drawings, rules and links, closing
  silent-drop blind spots;
* **layout_style & artifacts** — page-independent typographic metrics, `.tex`/`.md`
  syntax and semantic-environment audits, layout-clone noise, KaTeX risk patterns
  and token estimates.

It also supports compiling a `.tex` in an isolated work directory, deterministic
Markdown repair-and-retest, batch first-pass yield (FPY) / final yield with
failure Pareto tables, self-contained HTML reports with page defect maps, and
mutation-based self-calibration.  See [docs/VERIFIER.md](docs/VERIFIER.md),
[docs/BINNING.md](docs/BINNING.md) and [docs/TESTING.md](docs/TESTING.md).

It also ships with a **high-complexity corpus benchmark** (`verify-corpus`):
16 self-authored multi-engine LaTeX templates (CM/Palatino/libertine/newtx,
xeCJK, Unicode math, TikZ/PNG/table rules, two-column, 16k-token dense prose),
11 metamorphic relations, 20 injected-fault mutants, seeded stream/AST fuzz
properties, adversarial unit probes, and a **baseline ledger** that separates
new regressions from known XFAIL defects (XPASS reported when fixed).

```powershell
python -m latexpdfrebuild verify-doc original.pdf rebuilt.pdf `
  --tex rebuilt.tex --md rebuilt.md --profile ai_read `
  --retest --save-json out\verify.json --html out\verify.html

python -m latexpdfrebuild verify-batch manifest.json --retest --min-yield 0.95 --out batch.json --html batch.html
python -m latexpdfrebuild verify-selftest

python -m latexpdfrebuild verify-corpus --smoke `
  --baseline tests\verifier_corpus_baseline.json `
  --html out\verify_corpus_smoke.html
```

Legacy `verify` and `convert` are unchanged.

### Deterministic layout closure

Two measured, deterministic mechanisms make the recompiled page agree with
the original:

- **vertical calibration**: the emitted document is compiled with
  `\pdfsavepos` markers, row baselines are measured and explicit vertical glue
  is adjusted by fixed-point iteration until each row hits its measured
  baseline (typically 2 iterations, < 0.01 pt);
- **horizontal placement**: word/formula chunks are fixed-width boxes whose
  edges are the measured original x coordinates; a formula box is sized to
  its original bbox so TeX stretches the formula's own math glue back to the
  measured width. Explicit pdfmath `\mskip` glues are deduplicated where TeX
  already supplies the atom spacing; a deterministic 2-variant measurement
  decides per region whether the explicit glue is kept.

### Accepted scope (v0.1)

- `pdfTeX` (Computer Modern text/math, AMS, Xy-pic) and `xdvipdfmx`/XeLaTeX
  (Latin Modern OpenType text + CM math) documents in the validation corpus.
- Text, inline/display math, fractions, scripts, large operators with limits,
  radicals, matrices/arrays, delimiters, accents.
- Xy-pic commutative diagrams with the simple two-row / three-column triangle
  shape (reconstructed as `\xymatrix@C=25pt@R=25pt{...}` with `cmtip` fonts).
- Verification is a hard gate: a document that does not reproduce every glyph
  within tolerance is reported, not declared done.

### Scope and limits

- **Only LaTeX-generated born-digital PDFs.** Scans, Word/Office exports,
  browser prints and post-processed PDFs are out of scope and normally rejected
  by producer/creator metadata. A PDF that lies about its producer can still be
  rejected by unsupported glyph coverage.
- This is experimental decompiler software, not a proof that every possible
  LaTeX construct is supported. Complex TikZ/pgfplots graphics, arbitrary
  Xy-pic diagrams, custom fonts, images and multi-column layouts can leave
  unresolved regions; those are recorded in the report with page + bbox and a
  visible placeholder in output instead of being dropped.
- **Complex TikZ test (v0.1):** a 1-page, 113-glyph TikZ figure with rounded
  nodes, curved arrows and a filled circle is **not** supported. The converter
  records an `unsupported vector graphics` finding (curved/filled paths +
  bbox), the roundtrip verdict is `different`, and `convert` exits non-zero.
  It is never reported as a pass. See [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md).
- Exact spacing depends on the installed TeX version and package versions; a
  different TeX Liveyear can change a tie-break. The verifier will say so.
- No original `.tex` source recovery is attempted (LaTeX → PDF is many-to-one).
  We produce a canonical, compilable equivalent.
- The repository does not redistribute the validation-corpus PDFs. `testdata/` is
  gitignored.

## Test commands

```powershell
python -m unittest discover -s tests -v
```

- `tests/test_synthetic.py` compiles its own small original LaTeX document and
  round-trips it (skips without pdflatex).
- `tests/test_fixture_acceptance.py` runs the full acceptance on a locally
  copied fixture PDF (skips on a clean checkout where the gitignored fixture
  is absent; override the path with `LATEXPDFREBUILD_ACCEPTANCE_PDF`).
- `tests/test_tikz_unsupported.py` builds a complex TikZ figure and asserts
  that v0.1 reports it as unsupported and fails the roundtrip (no false pass).
- `tests/test_unit.py` covers scope rejection, math normalization and helpers.

Acceptance numbers and exact commands are in
[docs/ACCEPTANCE.md](docs/ACCEPTANCE.md).

## DSH plugin

The repository also ships a thin DeepSeek Harness Host bundle in
[`dsh-plugin/`](dsh-plugin/README.md). It wraps the same CLI as DSH tools
(`latexpdfrebuild_inspect`, `latexpdfrebuild_convert`, `latexpdfrebuild_verify`) and does no
conversion itself. Install it from **Plugins → Add plugin** with the
`dsh-plugin` directory (or via `plugin_manager` `install_bundle`). It is
optional: the Python package works by itself.

### So DSH reaches for it automatically

This repository also contains a global-skill definition in
[`skill/SKILL.md`](skill/SKILL.md). It is installed for the current user as a
**directory junction** at `~/.dsh/skills/latexpdfrebuild` → this repository's
`skill/` directory; DSH's skill catalog lists it as `latexpdfrebuild`. An agent
seeing a matching single-column LaTeX PDF request can load the skill and call
`python -m latexpdfrebuild inspect` / `convert` / `verify` directly — no
DSH-specific progress or server is needed.

Because it is a junction, editing `skill/SKILL.md` in the repository updates
the installed skill with no copy step.

To install it for another DSH profile/user, either create a junction from
`<DSH home>/skills/latexpdfrebuild` to this repository's `skill/` directory or copy
`skill/SKILL.md` there.

### Updating after a new version

Run the helper from the checkout:

```powershell
.\update.ps1
```

It performs, in order:

1. `git pull --ff-only` (skip with `-NoPull`);
2. `python -m pip install -e . --no-deps --quiet` (skip with `-NoInstall`;
   re-run the editable install when dependencies or package metadata change);
3. checks `python -m latexpdfrebuild --version`, and ensures
   `~/.dsh/skills/latexpdfrebuild` is a junction to this repository's `skill/`
   directory (migrating an old plain copy to `~/.dsh/skill-backups/` first).

The DSH Host plugin is linked from the plugin directory on local install, so
after `git pull` ask DSH to recompose its profile (for example call
`plugin_manager` `set_plugin` for the `latexpdfrebuild` row with `enabled:true`)
or restart DSH. A plain DSH restart also reloads the current files.

## License and credits

MIT. Glyph/rule extraction and the math tree/LaTeX serializer are provided by
the installed [pdfmath](https://github.com/adamdeprince/pdfmath) 0.1.0
(MIT) — a dependency, not a bundled copy. `latexpdfrebuild` adds the document
layer, layout reconstruction, calibration, Markdown emitter, verifier and
DSH integration.
