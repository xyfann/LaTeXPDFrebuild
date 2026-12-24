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
also importable for experiments. Note: `latexpdfrebuild.verify` is the legacy
page-exact verifier used by `convert`; **Verifier v2 lives in the separate
`latexpdfrebuild.verification` subpackage** (not re-exported at package top
level, and independent of the converter):

```python
from latexpdfrebuild.verification import (
    verify_documents, verify_batch, run_selftest, write_report_html,
)

# Single document pair (rebuilt PDF already compiled, or pass tex_path + rebuilt=None to compile):
r = verify_documents(
    r"orig.pdf",
    r"rebuilt.pdf",
    # tex_path=r"rebuilt.tex", md_path=r"rebuilt.md", ref_tex_path=r"orig_source.tex",
    profile="ai_read",          # "ai_read" | "visual" | "facsimile"
    retest=True,                # optional deterministic MD math repair + retest
    # do_compile=True, engine="xelatex", work_dir=r"out\verify_work",
)
print(r["summary"]["passed"])          # True only when hard_bin == "H1" and hard_gates_passed
print(r["binning"]["label"])           # e.g. 'H4/B43 FORMULA_SCRIPT ...'
print(r["binning"]["all_bins"], r["binning"]["not_run"])
print(r["scores"]["composite"])        # 0-100 continuous score (display/reference only)

# Write a standalone HTML report with page defect maps:
write_report_html(r, r"out\verify_report.html")

# Batch with ATE yield (FPY / final yield), hard/soft bins and failure Pareto:
batch = verify_batch(
    [{"name": "doc1", "original": r"orig.pdf", "rebuilt": r"rebuilt.pdf"}],
    profile="ai_read",
)
print(batch["summary"]["first_pass_yield"], batch["summary"]["final_yield"])

# Self-calibration (golden PDF + 5 controlled mutants; returns dict with "passed"):
ok = run_selftest()["passed"]
```

Key optional parameters of `verify_documents(original, rebuilt=None, ...)`:
`profile` (`ai_read`/`visual`/`facsimile`), `overrides` (dict merged into profile
thresholds/gates such as `spatial_script_hard_gate`), `tex_path`, `md_path`,
`ref_tex_path`, `do_compile`, `engine`, `work_dir`, `retest`, `check_objects`
(set `False` yields conditional `B23/H2`, never H1), `max_examples`,
`require_tex_source`. Other exports in `latexpdfrebuild.verification` include
`run_corpus_benchmark`, `save_benchmark_outputs`, `build_baseline`,
`compare_against_baseline`, `render_report_html`, `render_batch_html`,
`write_batch_html`, `extract_stream` and `summarize_batch`. When running from a
source checkout without installing, prefix commands with `PYTHONPATH=src`.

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
| `content` | Reading-order text/math glyph stream (with ligature-safe symbols, math-alphabet folding; superscript/subscript digits like `²`/`₂` are **not** NFKC-folded into plain digits) **plus word-space boundaries** (`hello world` glued into `helloworld` fails `content` and routes to `B41`). Ignores line/page breaks, page count and strict running headers/footers/page numbers (uppercase canonical Roman numerals and numeric/`Page N` forms only, in header/footer edge bands — lone body lines like `x` or `Civil` are not swallowed). Long streams (>8000 tokens) are aligned exactly (prefix/suffix + anchored splitting, **no difflib `autojunk`**), so a 1-character edit in a 16k-token document is localized to exactly 1 substitution. |
| `style` | Per-token style classes `(weight, slant, family, caps, size_tier)` with font-family names collapsed (`CMBX12` ≈ `LMRoman-Bold`); reports bold/italic preservation F1. |
| `formula` | Script spatial offsets on every profile. **Superscript↔subscript role flips** (`spatial_role_hard_gate=true` by default in all three profiles) are a hard gate (`H4/B43`), and `formula.status` reflects gate failures; pure baseline-offset drift (`spatial_script_hard_gate`) is advisory in `ai_read`/`visual` and hard in `facsimile`. Optional `--ref-tex` TeX-source formula AST comparison: when the rendered PDF already matches, source-level AST differences are recorded as `source_style_diff` warnings instead of hard failures. |
| `objects` | **Per-object image matching** by exact digest + 64-bit dHash + mean RGB (detects dropped images, same-size content swaps, tolerates rescaling/re-encoding), **relative image-order preservation** (swapped side-by-side or stacked figure placements fail `B45` while ordinary reflow passes), and **near-zero-loss** checks on vector drawings, rules, links (also **URI target non-loss**: retargeted hyperlinks fail `B45`) and annotations. Inventory extraction errors fail closed instead of counting as zero objects. |
| `layout_style` | Page-independent typographic metrics: line-pitch ratio, left/right margin ratios (right margin from per-row endpoints median), size-tier and family-class distributions. Drift is conditional (`B20/H2`) in `ai_read`/`visual`, hard (`H4`) in `facsimile`. |
| `artifacts` | `.tex`/`.md` syntax balance, semantic environment counts, layout-clone noise density, KaTeX risk commands, formula AST parse rate, and heuristic token estimates (MD vs TeX vs PDF plain text). **Explicitly supplied missing paths fail closed** (`B49/H4` via `artifacts.missing_paths`), never silently treated as "not provided". |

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
  `binning.override_warnings`). Unexecuted requested checks (`not_run` items
  such as a missing `ref_formula` comparison) cannot receive `B10`/`B11` H1 —
  they fall into `B23/H2` conditional.
* **Continuous scores** 0–100 per dimension and profile-weighted composite,
  with three profiles: `ai_read` (semantic/token first), `visual` (visual
  closeness), `facsimile` (strict script/layout gates).

Workflows built on top of the measurements:

* `verify-doc` — single document, JSON + self-contained HTML report with page
  thumbnails and bbox defect overlays; can compile a `.tex` in an isolated work
  directory (**2 passes by default**, up to 3 when rerun warnings remain,
  `-no-shell-escape` enforced, stale PDFs cleaned), and can run deterministic
  Markdown KaTeX-risk repair + retest without overwriting the input (repair
  only touches `$...$`/`$$...$$` math spans — never inline code, code fences
  or prose). Plain PDF-to-PDF checks allocate no scratch temp directory.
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

Current corpus snapshot (post-P0 + Plan-A safety round, 2026-12-24, `verify-corpus` full run, **0 ledger regressions** on both full and smoke):

| Metric | Result |
|---|---|
| Baseline self-consistency (`self_identity` / `independent_recompile` / `ref_tex_self_ast`) | 16/16, 16/16, 16/16 |
| Metamorphic invariants (should not be false-rejected) | 8/11 (72.7%) |
| Core fault kill rate / H1 false-PASS escapes | 16/17 (94.1%) / 1 |
| Core fault soft-bin accuracy | 16/17 (94.1%) |
| Subtle semantic probes killed / soft-bin accuracy | 3/3 / **3/3 (100%)** |
| Adversarial probes meeting ideal behavior | 3/8 (up from 2/8; `²` NFKC fold fixed) |
| Seeded stream/AST strict properties | all 8 strict properties 100% (e.g. large-stream single-edit localization 40/40) |

Plan A (round-2 review) closed six empirically confirmed `H1` false-PASS
classes that P0 missed: same-row `x²`→`x₂` role flips passing default profiles,
lone body lines (`x`, `Civil`, `2024`) swallowed by the page-number regex,
nonexistent explicit `tex/md/ref_tex` paths (and batch `--md-dir` gaps) passing
H1, word-space deletion (`hello world`→`helloworld`), swapped image placements,
and retargeted hyperlink URLs — plus math-only repair scoping, `B44` not masking
prose typos, fail-closed inventory errors, and lazy scratch dirs. All are locked
by `tests/test_verifier_v2_plan_a.py`.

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
* **Other known round-2 limits not yet fixed**:
  - **Multi-column reading order**: rows are clustered across the full page
    width, so two-column pages interleave left/right lines; column reflow on
    such PDFs is not guaranteed to avoid false stream diffs.
  - **Isolated `.tex` compilation assets**: compiling `--tex` copies only the
    `.tex` text into a scratch directory; sibling PNGs, `\input` files or local
    `.sty` files are not copied (such builds fail with `B46`). Engine
    auto-detection covers `ctex`/CJK/unicode-math → `xelatex`, else `pdflatex`
    (LuaLaTeX-only `fontspec` documents should pass `--engine lualatex`).
  - **Header/footer ambiguity at page edges**: bare 1–3 digit numbers or
    uppercase Roman numerals placed in the top/bottom ~22% page bands and well
    away from body text can still be treated as page numbers.
  - **Object count "non-loss" is one-sided**: vector paths, rules and links may
    be duplicated/added without failing `objects.passed` (only missing ones
    fail; extra vector paths lower the continuous `objects` score only).
  - **AST comparison limits**: formulas are paired by position (no sequence
    alignment for inserted/deleted formulas); identical formulas that both
    fail AST parsing score `sim=0`; `formula` source scoring uses 65% tag-
    multiset Dice similarity when AST comparison is active; the KaTeX check
    is a static blacklist, not a real headless KaTeX render.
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

**MIT + NO CLAUDE License (MITNC-1.0)**, SPDX `LicenseRef-MITNC-1.0`
([official text and project](https://github.com/the-shop/mitnc); full verbatim
text in `LICENSE`). For every person and entity other than the defined
Excluded Parties, it grants MIT-style rights. It reserves all rights against
Anthropic, PBC, its affiliates and personnel acting on its behalf, and
Anthropic-owned or -controlled models, crawlers, pipelines, and products
operating for its benefit (including Claude, Claude Code, and ClaudeBot):
they may not access, ingest, train on, evaluate on, benchmark on, or otherwise
use the Work (including derived datasets, benchmarks, and model weights).

Practical notes for contributors and users:

- MITNC-1.0 is **source-available, not OSI-approved open source** (it
  discriminates against a specific party, contrary to OSD). Check your
  organization's license policy before using it in a corporate project.
- Independent developers may use the Work with their own chosen tools and
  services for their own non-Anthropic purposes (Section 2(c)). However, the
  license grants Anthropic no rights over the Work — practically, avoid
  feeding this repository to Claude / Claude Code / Anthropic-hosted services,
  as Anthropic processing them conflicts with the Section 2(b) exclusion.
- This repository previously used MIT. Existing commits and releases published
  under MIT remain under MIT (MIT rights already granted are irrevocable);
  MITNC-1.0 applies to subsequent versions from the license-change commit
  onward. All commits are by the sole copyright holder.
- External dependencies keep their own licenses: glyph/rule extraction and
  the math tree/LaTeX serializer come from
  [pdfmath](https://github.com/adamdeprince/pdfmath) 0.1.0 (MIT) — a dependency,
  not a bundled copy. `pymupdf` is dual-licensed AGPL-3.0 / commercial by
  Artifex; distributing or serving a combined package that includes PyMuPDF is
  subject to those PyMuPDF terms in addition to our source license. `pdfminer.six`
  is MIT. `latexpdfrebuild` adds the document layer, layout reconstruction,
  calibration, Markdown emitter, verifier and DSH integration.
