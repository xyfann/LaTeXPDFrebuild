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

### Verifier v2 — multi-dimensional acceptance, ATE binning and corpus benchmark

A standalone verifier lives in `src/latexpdfrebuild/verification/`. It is
**independent of `convert`** and targets the two product goals directly:

1. **AI-readable output**: text/formula content must be semantically exact
   (zero missing/extra/substituted characters or formula errors) while being far
   more token-efficient than raw PDF;
2. **human-visible closeness**: typographic style classes (bold / italic /
   small caps / family class / relative size tier) and formula layout must
   match; **line breaks, pagination, page count and font family names are
   explicitly ignored**, so semantic reflow is never punished.

#### What the verifier can do

| Dimension | What is measured |
|---|---|
| `content` | Reading-order text/math glyph stream (with ligature-safe symbols, math-alphabet folding). Ignores line/page breaks, page count, running headers/footers and page numbers. Long streams (>8000 tokens) are aligned exactly (prefix/suffix + anchored splitting, **no difflib `autojunk`**), so a 1-character edit in a 16k-token document is localized to exactly 1 substitution. |
| `style` | Per-token style classes `(weight, slant, family, caps, size_tier)` with font-family names collapsed (`CMBX12` ≈ `LMRoman-Bold`); reports bold/italic preservation F1. |
| `formula` | Script spatial offsets (sup/sub baseline shift in em) on every profile, plus optional `--ref-tex` TeX-source formula AST comparison (exact match, AST label-multiset Dice similarity). When the rendered PDF already matches, source-level AST differences are recorded as `source_style_diff` warnings instead of hard failures (macro spelling / `\(...\)` / parser gaps are not false-killed). |
| `objects` | **Per-object image matching** by exact digest + 64-bit dHash + mean RGB (detects dropped images, same-size image content swaps, tolerates rescaling/re-encoding), plus **near-zero-loss** checks on curved/filled/straight vector drawings, rules (fraction bars, table rules), hyperlinks and annotations. No global 25% count tolerance. |
| `layout_style` | Page-independent typographic metrics: line-pitch ratio, left/right margin ratios (right margin from per-row endpoints median), size-tier and family-class distributions. Drift is conditional (`B20/H2`) in `ai_read`/`visual`, hard (`H4`) in `facsimile`. |
| `artifacts` | `.tex`/`.md` syntax balance, semantic environment counts, layout-clone noise density, KaTeX risk commands, formula AST parse rate, and heuristic token estimates (MD vs TeX vs PDF plain text). |

Classification follows **ATE-style binning** (see [docs/BINNING.md](docs/BINNING.md)):

* **Hard bins** `H1` deliver / `H2` conditional / `H3` repair-and-retest /
  `H4` hard reject / `H5` invalid or verifier abort (not counted as a converter
  defect).
* **Soft bins** `Bxx` with stable codes, priority arbitration, secondary bins,
  retestability and action hints (`B40` text substitution, `B41` missing/extra,
  `B42` reading order, `B43` script placement, `B44` formula structure, `B45`
  object loss, `B47` style loss, `B30` Markdown KaTeX risk, …).
* **Safety invariants**: `summary.passed` requires **both** all hard gates
  passing and `hard_bin == H1`; a failing soft bin can never be promoted to H1
  through `bin_hard_overrides` (the attempt is ignored and reported in
  `binning.override_warnings`).
* **Continuous scores** 0–100 per dimension and profile-weighted composite,
  with three profiles: `ai_read` (semantic/token first), `visual` (visual
  closeness), `facsimile` (strict script/layout gates).

Workflows built on top of the measurements:

* `verify-doc` — single document, JSON + self-contained HTML report with page
  thumbnails and bbox defect overlays; can compile a `.tex` in an isolated work
  directory (**2 passes by default**, up to 3 when rerun warnings remain,
  `-no-shell-escape` enforced, stale PDFs cleaned), and can run deterministic
  Markdown KaTeX-risk repair + retest without overwriting the input.
* `verify-batch` — manifest or directory batch; first-pass yield (FPY), final
  yield after retest, hard/soft bin distributions and failure Pareto tables
  (H5 excluded).
* `verify-selftest` — golden baseline + 5 controlled mutant PDFs self-calibration.
* `verify-corpus` — high-complexity benchmark with **16 self-authored
  multi-engine LaTeX templates** (CM macros, Palatino/libertine/newtx, xeCJK
  SimSun/SimHei/KaiTi, unicode-math, amsmath grids, 4 PNGs + TikZ paths, table
  rules, two-column, hyperref/footnotes, 16k-token dense multipage), **11
  metamorphic relations** (pagination, paper height, `$...$`→`\(...\)`, macro
  expansion, `\left/\right`, ligatures off, font swap, narrower text width),
  **20 injected-fault mutants** (17 core + 3 subtle), **seeded stream/AST
  property fuzz** and adversarial units, and a **baseline ledger**
  (`tests/verifier_corpus_baseline.json`) that separates new regressions from
  known XFAIL defects and reports XPASS when a known defect is fixed.

Current corpus snapshot (post-P0 fixes, 2026-12-24, `verify-corpus` full run):

| Metric | Result |
|---|---|
| Baseline self-consistency (`self_identity` / `independent_recompile` / `ref_tex_self_ast`) | 16/16, 16/16, 16/16 |
| Metamorphic invariants (should not be false-rejected) | 8/11 (72.7%) |
| Core fault kill rate / H1 false-PASS escapes | 16/17 (94.1%) / 1 |
| Core fault soft-bin accuracy | 16/17 (94.1%) |
| Subtle semantic probes killed | 3/3 |
| Seeded stream/AST strict properties | all 8 strict properties 100% (e.g. large-stream single-edit localization 40/40) |

See [docs/VERIFIER.md](docs/VERIFIER.md), [docs/BINNING.md](docs/BINNING.md)
and [docs/TESTING.md](docs/TESTING.md).

#### Boundaries — what it does not do (honest limits)

* **Scope**: only born-digital PDFs produced by a TeX engine (`pdfTeX`,
  `XeTeX`, `LuaTeX`, `dvipdfmx`). No OCR, no scans, no Word/browser PDFs;
  non-TeX or encrypted/corrupt inputs go to `H5` (`B90`/`B91`), and verifier
  crashes go to `B99` (invalid test, never counted as a converter defect).
* **Not pixel-exact**: the verifier intentionally ignores line breaks, page
  breaks, page count and font family names. It does not check per-page pixel
  similarity, exact coordinates or exact font names; `facsimile` only tightens
  script/layout/style gates, it is still not a pixel-diff or full facsimile
  proof.
* **Semantic structure is audited, not proven**: `.tex`/`.md` checks cover
  syntax balance, semantic environment counts, layout-clone noise density,
  KaTeX risks and token estimates. They do not prove that the reconstructed
  LaTeX/Markdown uses the *best* semantic markup (e.g. theorem vs plain text)
  or recover the original source (LaTeX→PDF is many-to-one).
* **Formula AST is a lightweight parser**: it covers common math constructs
  and command aliases, not every macro/package or advanced layout. Its parse
  rate is not a default hard gate; when the PDF matches, `--ref-tex` AST
  differences are advisory (`source_style_diff`). Known AST parser gaps
  (array column specs treated as cells, nested grids, `\(...\)` extraction,
  order-insensitive similarity) are tracked as XFAIL in the corpus ledger.
* **Known XFAIL defects currently tracked**: CJK bold recognition
  (`SimHei`/黑体 not yet mapped to `bold`, so removing `\textbf` around a
  SimHei phrase can still pass as `H1`), ligature glyph granularity (`ﬁ` vs
  `f`+`i`), line-end hyphenation changes (`-` inserted/removed by line
  breaking), and occasional reading-order differences for large operators
  under an alternate math font.
* **Token estimates are heuristic** (deterministic approximation), not a
  specific model tokenizer; use them for relative MD/TeX/PDF comparison only.
* **Converter untouched**: this verifier is experimental and does not modify
  the legacy `verify` or `convert` pipelines.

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
- `tests/test_verifier_v2.py`, `tests/test_verifier_v2_bins.py`,
  `tests/test_verifier_v2_p0.py` cover verifier v2 style/content/objects/AST
  checks, ATE binning and the P0 safety fixes (near-zero object loss,
  autojunk-free large-stream alignment, two-pass/shell-escape-off compilation,
  `source_style_diff`, H1 override protection).
- `tests/test_verifier_corpus.py` is the corpus regression gate: transform
  anchor/non-identity self-checks, strict stream/AST properties, baseline
  ledger integrity and a smoke benchmark run with `regression_count == 0`
  against `tests/verifier_corpus_baseline.json` (skips compile parts without
  TeX engines).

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
