# LaTeXPDFrebuild (`latexpdfrebuild`)

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0%20(No%20Claude)-red.svg)](#license-and-credits)
[![Input scope](https://img.shields.io/badge/Input-TeX--born%20PDF%20only-lightgrey.svg)](#scope-and-limits)
[![OCR](https://img.shields.io/badge/OCR-not%20used-brightgreen.svg)](#why-this-project)

**Deterministic rebuilding of LaTeX-generated PDFs into LaTeX and Markdown (no OCR), plus an ATE-inspired Verifier v2 with hard gates, formula/script and style-class checks, and yield analytics.**

> **中文速览**：`LaTeXPDFrebuild` 面向 **LaTeX 引擎生成的原生数字 PDF**（非扫描件、非任意 PDF，不用 OCR）。
> 目标有两条：① 重建出供 **AI 模型读取**的 LaTeX / Markdown，比直接读 PDF 更省 token，且**文字与公式零错**；② 重建 `.tex` 再编译的 PDF 与 Markdown 预览在**人类视觉与排版样式上接近原 PDF**（粗体/斜体等样式类别必须可区分，**换行、分页、页数增减无所谓**，字体族不必相同）。
> 当前最成熟的核心模块是独立的 **验证器 v2**（ATE 硬 bin H1–H5 + 软 bin 分 bin、六维测量、基线账本回归门禁）；转换器持续演进，当前仍以单栏确定性布局重构为主。本仓库自 `836535c` 起采用 **MITNC-1.0**（源码可得、明确排除 Anthropic 系主体使用，非 OSI 开源，详见[许可证](#license-and-credits)）。

- [Why this project](#why-this-project)
- [Verifier v2 (flagship module)](#verifier-v2-flagship-module)
  - [What the verifier measures](#what-the-verifier-measures)
  - [ATE binning and safety invariants](#ate-binning-and-safety-invariants)
  - [Profiles and corpus benchmark results](#profiles-and-corpus-benchmark-results)
  - [Verifier CLI and Python API](#verifier-cli-and-python-api)
  - [Honest boundaries and known limits](#honest-boundaries-and-known-limits-of-verifier-v2)
- [Converter](#converter)
- [Install](#install)
- [Testing and corpus regression gate](#testing-and-corpus-regression-gate)
- [Roadmap](#roadmap)
- [Optional DSH integration and agent skill](#optional-dsh-integration-and-agent-skill)
- [Scope and limits](#scope-and-limits)
- [Documentation map](#documentation-map)
- [License and credits](#license-and-credits)

## Why this project

Most PDF→Markdown / PDF→LaTeX tools (MinerU, Marker, Nougat, olmOCR, …) focus on
turning pages into a plausible document and measuring average scores on an
offline benchmark with human- or source-prepared ground truth. At conversion
time on a *new* PDF, they have no independent oracle checking the output back
against the source.

`LaTeXPDFrebuild` takes the deterministic route for **born-digital TeX PDFs**:
the source PDF itself is the ground-truth glyph stream (no vision model, no
OCR guessing). Verifier v2 checks the rebuilt PDF and generated `.tex`/`.md`
directly against that stream with **hard gates for content and formula errors**,
and only uses continuous 0–100 scores as supplementary information.

Product priorities (in order):

1. **Content and formula exactness**: characters, mathematical symbols,
   superscript/subscript roles, reading order, figures/rules and link targets.
2. **Semantic/structural usefulness for AI readers**: compilable `.tex` and
   clean `.md` that are far cheaper in tokens than PDF pages.
3. **Human-visible typographic closeness**: weight (`bold` vs `normal`), slant
   (`italic` vs `roman`), family class (`serif`/`sans`/`mono`/`bb`/…), small
   caps and relative size tier — **not** exact font family names or exact line/page
   breaks.
4. **Token efficiency**: measured with documented heuristics for relative
   MD/TeX/PDF budget comparisons.

> **Scope**: inputs must be PDFs produced by a TeX engine (`pdfTeX`, `XeTeX`/
> `xelatex`→`xdvipdfmx`, `LuaTeX`, `dvipdfmx`). Scans, Word/browser PDFs and
> arbitrary PDFs are out of scope. Conversion scope and Verifier v2 verification
> scope are not identical — see the specific sections below.

## Verifier v2 (flagship module)

A standalone verifier lives in `src/latexpdfrebuild/verification/` and the
`latexpdfrebuild.verification` Python package. It is **independent of the
converter**: you can use it to check PDFs and `.tex`/`.md` produced by *any*
pipeline, not just this project's `convert`.

### What the verifier measures

| Dimension | What is measured |
|---|---|
| `content` | Reading-order text/math glyph stream (math-alphabet style folding; superscript/subscript digits like `²`/`₂` are **not** NFKC-folded into plain digits) **plus word-space boundaries** (`hello world` glued into `helloworld` fails `content` and routes to `B41`). Ignores line/page breaks, page count and strict running headers/footers/page numbers (numeric / `Page N` / uppercase canonical Roman forms in page-edge bands — lone body lines like `x` or `Civil` are not swallowed). Long streams (>8000 tokens) are aligned exactly (prefix/suffix + anchored splitting, **no difflib `autojunk`**), so a 1-character edit in a 16k-token stream is localized to exactly 1 substitution. |
| `style` | Per-token style classes `(weight, slant, family, caps, size_tier)` with font-family names collapsed (`CMBX12` ≈ `LMRoman-Bold`); reports bold/italic preservation F1. |
| `formula` | Script spatial offsets on every profile. **Superscript↔subscript role flips** (`spatial_role_hard_gate=true` by default in all three profiles) are a hard gate (`H4/B43`) and `formula.status` reflects gate failures. Pure baseline-offset drift (`spatial_script_hard_gate`) is advisory in `ai_read`/`visual` and hard in `facsimile`. Optional `--ref-tex` source AST comparison: when rendered PDFs already match, source-level AST differences are `source_style_diff` warnings instead of hard failures. |
| `objects` | **Per-object image matching** by exact digest + 64-bit dHash + mean RGB (detects dropped images and same-size content swaps; tolerates rescaling/re-encoding), **relative image-order preservation** (swapped side-by-side or stacked figure placements fail `B45` while normal reflow passes), and **near-zero-loss** checks on vector drawings, rules, links (**URI target non-loss**: retargeted hyperlinks fail `B45`) and annotations. Object extraction errors fail closed. |
| `layout_style` | Page-independent metrics: line-pitch ratio, left/right margin ratios (median of per-row endpoints), size-tier and family-class distributions. Drift is conditional (`B20/H2`) in `ai_read`/`visual`, hard (`H4`) in `facsimile`. |
| `artifacts` | `.tex`/`.md` syntax balance, semantic environment counts, layout-clone noise density, KaTeX risk commands, formula AST parse rate, and heuristic token estimates (MD vs TeX vs PDF plain text). Explicitly supplied missing paths fail closed (`B49/H4` via `artifacts.missing_paths`). |

### ATE binning and safety invariants

Classification follows **ATE-style binning** (details in [docs/BINNING.md](docs/BINNING.md)):

- **Hard bins**: `H1` deliver / `H2` conditional / `H3` repair-and-retest /
  `H4` hard reject / `H5` invalid input or verifier abort (excluded from
  converter failure rates).
- **Soft bins** `Bxx`: stable codes, priority arbitration, `secondary_bins`,
  `all_bins`, retestability and action hints (`B40` substitution, `B41`
  missing/extra or glued word spaces, `B42` reading order, `B43` script role,
  `B44` formula structure, `B45` object/URL loss or image order, `B47` style
  loss, `B49` missing requested `.tex`/`.md` file, `B30` Markdown KaTeX risk, …).
- **Safety invariants**:
  - `summary.passed == True` requires **both** `hard_gates_passed == True` and
    `hard_bin == "H1"`.
  - A failing soft bin **cannot** be promoted to H1 via `bin_hard_overrides`
    (the attempt is ignored and logged in `binning.override_warnings`).
  - Unexecuted requested checks (`not_run` items such as an unpaired
    `ref_formula` comparison or `--no-objects`) never receive `B10`/`B11` H1;
    they fall into `B23/H2` conditional (`passed=False`).
  - CLI `verify-doc` exits `0` for H1 (or for H2 only when `--allow-conditional`
    is explicitly given), `1` otherwise.

### Profiles and corpus benchmark results

Three profiles tune tolerances (`overrides` can customize any threshold):

| Profile | Use case | Script role-flip gate | Full script `dy` gate | Layout-clone noise (`B22`) |
|---|---|---|---|---|
| `ai_read` | AI reading (semantics & tokens first) | Hard (`H4/B43`) | Advisory only | `>120 / 1000 tokens` → `B22/H3` |
| `visual` | Human visual closeness | Hard (`H4/B43`) | Advisory only | Not triggered |
| `facsimile` | Strict reproduction | Hard (`H4/B43`) | Hard (`H4/B43`) | Not triggered |

Current corpus snapshot (post-P0 + Plan-A safety round, 2026-12-24, `verify-corpus`
full run — **0 baseline-ledger regressions** on both full and smoke subsets):

| Metric | Result |
|---|---|
| Baseline self-consistency (`self_identity` / `independent_recompile` / `ref_tex_self_ast`) | 16/16, 16/16, 16/16 |
| Metamorphic invariants (should not be false-rejected) | 8/11 (72.7%) |
| Core fault kill rate / H1 false-PASS escapes | 16/17 (94.1%) / 1 (CJK SimHei) |
| Core fault soft-bin accuracy | 16/17 (94.1%) |
| Subtle semantic probes killed / soft-bin accuracy | 3/3 / 3/3 (100%) |
| Adversarial probes meeting ideal behavior | 3/8 |
| Seeded stream/AST strict properties | all 8 strict properties at 100% (large-stream single-edit localization 40/40) |

The benchmark uses **16 self-authored multi-engine LaTeX templates** (CM macros,
Palatino/libertine/newtx, xeCJK fonts, unicode-math, amsmath grids, PNG + TikZ
graphics, table rules, two-column, hyperref/footnotes, a 16k-token dense
multi-page document), **11 metamorphic relations**, **20 injected-fault mutants**
(17 core + 3 subtle), **seeded stream/AST property fuzzing**, adversarial units,
and a **baseline ledger** (`tests/verifier_corpus_baseline.json`) that separates
new regressions from known XFAIL defects and reports XPASS when a known defect
is fixed.

### Verifier CLI and Python API

```powershell
# Single document pair. Provide tex_path/md_path/ref_tex_path for source checks,
# or omit rebuilt.pdf and pass --tex rebuilt.tex (auto-compiles) or --compile.
python -m latexpdfrebuild verify-doc original.pdf rebuilt.pdf `
  --tex rebuilt.tex --md rebuilt.md --profile ai_read `
  --retest --save-json out\verify.json --html out\verify.html

# Compile --tex and verify (2 passes by default, up to 3 if rerun warnings remain,
# -no-shell-escape enforced; rebuilt positional PDF can be omitted):
python -m latexpdfrebuild verify-doc original.pdf --tex rebuilt.tex --engine xelatex --html out\verify.html

# Batch with FPY / final yield and Pareto (exit 1 unless final H1 yield >= --min-yield):
python -m latexpdfrebuild verify-batch manifest.json --retest --min-yield 0.95 --out batch.json --html batch.html

# Golden + 5-mutant self-calibration and high-complexity corpus benchmark:
python -m latexpdfrebuild verify-selftest
python -m latexpdfrebuild verify-corpus --smoke --baseline tests\verifier_corpus_baseline.json
```

Notes on isolated `--tex` compilation: TeX runs in a separate work directory with
`-no-shell-escape` and old `.pdf`/aux files cleaned beforehand. A PDF pair compiled
this way keeps its temporary compiled PDF so HTML page overlays can still render
it; pure PDF-to-PDF checks allocate no scratch directory.

Python API (in the `latexpdfrebuild.verification` subpackage — not re-exported at
package top level, and **not** the legacy `latexpdfrebuild.verify` module):

```python
from latexpdfrebuild.verification import (
    verify_documents, verify_batch, run_selftest, write_report_html,
)

r = verify_documents(
    r"orig.pdf",
    r"rebuilt.pdf",               # or None with tex_path=... to compile
    tex_path=r"rebuilt.tex",
    md_path=r"rebuilt.md",
    # ref_tex_path=r"orig_source.tex",
    profile="ai_read",            # "ai_read" | "visual" | "facsimile"
    retest=True,                  # deterministic math-only MD repair + retest
    # do_compile=True, engine="xelatex", work_dir=r"out\verify_work",
)
assert r["summary"]["passed"] == (r["binning"]["hard_bin"] == "H1" and r["summary"]["hard_gates_passed"])
print(r["binning"]["label"], r["binning"]["all_bins"], r["binning"]["not_run"])
print(r["scores"]["composite"])        # 0-100 reference score (bin decides delivery)
write_report_html(r, r"out\verify_report.html")

batch = verify_batch(
    [{"name": "doc1", "original": r"orig.pdf", "rebuilt": r"rebuilt.pdf"}],
    profile="ai_read",
)
print(batch["summary"]["first_pass_yield"], batch["summary"]["final_yield"])
print(run_selftest()["passed"])
```

Key optional arguments of `verify_documents`: `overrides` (dict merged into the
selected profile), `max_examples`, `check_objects` (`False` → conditional
`B23/H2`, never H1), `do_compile`, `engine`, `work_dir`, `require_tex_source`.
Other exports include `render_report_html`, `render_batch_html`,
`write_batch_html`, `run_corpus_benchmark`, `save_benchmark_outputs`,
`build_baseline`, `compare_against_baseline`, `extract_stream` and
`summarize_batch`.

### Honest boundaries and known limits of Verifier v2

- **Not pixel-exact**: it intentionally ignores line breaks, page breaks, page
  count and font family names. It does not compute per-page pixel similarity;
  `facsimile` tightens script/style/layout gates but is not a pixel diff.
- **Semantic structure is audited, not proven**: `.tex`/`.md` checks cover
  syntax balance, semantic environment counts, layout-clone density and KaTeX
  risk patterns. They do not prove the source used the best semantic markup or
  recover original macros (LaTeX→PDF is many-to-one). The KaTeX risk check is a
  static blacklist, not a real headless KaTeX render.
- **Formula AST is a lightweight parser**: known gaps (array column specs in
  cells, nested grids, `\(...\)` extraction and verbatim masking, `\text` spaces,
  position-paired formulas with no sequence alignment, formulas that both fail
  parsing scoring `sim=0`, tag-multiset Dice similarity not distinguishing
  `\frac{a}{b}` from `\frac{b}{a}`) are tracked as XFAIL in the corpus ledger.
  PDF-matched AST differences are advisory (`source_style_diff`).
- **Known XFAIL defects**: CJK `SimHei`/黑体 bold recognition (currently the sole
  core H1 escape, 1/17), font-name regex edge cases (`TimesNewRomanPS-BoldMT`,
  `CMBXTI10` bold-italic and stroke-based FakeBold), ligature glyph granularity
  (`ﬁ` vs `f`+`i`), line-end hyphenation (`-` added/removed by line breaks), and
  large-operator (`∑`) stream order differences under Latin Modern Math.
- **Additional known round-2 limits not yet fixed**:
  - **Multi-column reading order**: rows are clustered across the full page
    width, so two-column pages interleave left/right lines; column reflow on
    such PDFs can cause false stream diffs (or vice versa).
  - **Isolated `.tex` compilation assets**: compiling `--tex` copies only the
    `.tex` text into a scratch directory; sibling PNGs, `\input` files or local
    `.sty` files are not yet copied (such builds fail with `B46`). Engine
    auto-detection maps `ctex`/CJK/`unicode-math` to `xelatex` and everything
    else to `pdflatex`; pass `--engine lualatex` for LuaLaTeX-only documents.
  - **Edge-band header/footer ambiguity**: bare 1–3 digit numbers or uppercase
    Roman numerals placed in the top/bottom ~22% page bands and well away from
    body text can still be filtered as page numbers.
  - **Object non-loss is one-sided**: extra vector paths or rules do not fail
    `objects.passed` (missing ones do; extras only lower the continuous score).
  - **Token estimates are heuristic** (deterministic approximation), not a
    specific model's tokenizer.

## Converter

The converter (`latexpdfrebuild.convert_pdf` / CLI `convert`) deterministically
reverses a TeX-generated PDF's display list into `.tex` and `.md`:

- reads positioned glyphs, font names/sizes, rules and layout boxes;
- reconstructs inline/display math (fractions, scripts, large operators,
  radicals, matrices/arrays, delimiters, accents), paragraphs, headings and
  simple Xy-pic shapes into LaTeX and `$...$` / `$$...$$` Markdown;
- compiles the generated `.tex` with the original TeX engine family and runs the
  **legacy** page-exact roundtrip verifier (`latexpdfrebuild.verify`), applying
  deterministic vertical calibration (`\pdfsavepos` markers + fixed-point glue
  adjustment) and fixed-width horizontal boxes so rows land on measured
  positions.

### Legacy `verify` vs Verifier v2 — do not confuse them

| Item | Legacy `verify` | Verifier v2 (`verification`) |
|---|---|---|
| CLI | `latexpdfrebuild verify` | `latexpdfrebuild verify-doc` / `verify-batch` |
| Python | `latexpdfrebuild.verify` (`compare_pdfs`) | `latexpdfrebuild.verification` (`verify_documents`) |
| Used by `convert` | Yes (`summary.roundtrip_passed`, ~1.75 pt gate) | Independent; converter calls it only if you pass it explicitly |
| Layout model | Page-exact glyph/position tolerance | Reflow-tolerant glyph stream + style classes + objects + layout bands |
| Disposition | Pass/different | ATE hard bins `H1–H5` + soft bins `Bxx` + continuous scores |

`convert` exits `0` only when its legacy roundtrip gate passes; otherwise it
reports `CHECK` / a non-zero exit code with details rather than silently dropping
glyphs. **Why Verifier v2 exists alongside it**: page-exact geometric matching
penalizes the line/page reflow we explicitly allow, while layout-clone `.tex` can
score well geometrically without being clean semantic LaTeX. Verifier v2 checks
reflow-tolerant exact content, style classes and object integrity instead.

### Converter CLI and Python API

```powershell
# Metadata + TeX-producer scope check (rejects non-LaTeX PDFs)
python -m latexpdfrebuild inspect "paper.pdf"

# Convert one PDF or a directory of PDFs
python -m latexpdfrebuild convert "paper.pdf" --out out\paper
python -m latexpdfrebuild convert path\to\pdfs --out out\batch --pattern "*.pdf"
```

```python
from latexpdfrebuild import inspect_pdf, convert_pdf

info = inspect_pdf(r"paper.pdf")      # raises NotLatexGeneratedError otherwise
report = convert_pdf(r"paper.pdf", r"out\paper")
print(report["summary"]["roundtrip_passed"])
```

| Output file | Content |
|---|---|
| `<name>.tex` | Compilable LaTeX (`article`, amsmath/amssymb; Xy-pic when needed) |
| `<name>.md` | Markdown: headings, paragraphs, bold theorem labels, `$...$` / `$$...$$` math |
| `<name>.report.json` | Per-page/region provenance (bbox, glyph ids, fonts, unresolved regions, verification details) |
| `<name>.verify.pdf` | The recompiled PDF produced from `<name>.tex` |

**Current converter limitations (honest status)**:

- Converter development is currently **held stable while Verifier v2 is
  prioritized**. It is best suited to single-column TeX-born math PDFs.
- Its fixed-position fidelity mechanisms rely on explicit boxes and glue, so
  `.tex` output can be **layout-heavy** (`\makebox`/`\hspace`/`\kern` density).
  Verifier v2 `ai_read` deliberately flags such output with `B22/H3`
  (`LAYOUT_CLONE_BLOAT`) — this is intended to steer toward the planned semantic
  structure-inversion emitter, not a verifier bug.
- Complex TikZ/pgfplots graphics, arbitrary Xy-pic diagrams, Beamer, multi-column
  layouts and some commercial/custom-encoded fonts (e.g. `newpxmath` variants)
  can leave unresolved regions. Unresolved regions and unsupported vector
  graphics are recorded in the report with page + bbox and a visible placeholder
  (not silently dropped); complex TikZ tests explicitly verify a failing verdict.
- It does not recover the original `.tex` source or macro names (LaTeX→PDF is
  many-to-one). Exact geometry also depends on the installed TeX Live/package
  versions.

## Install

Requirements:

- **Python ≥ 3.10** (tested on Python 3.14).
- Dependencies installed automatically by pip: `pymupdf>=1.24`,
  `pdfminer.six>=20231228`, `pdfmath==0.1.0`.
- **TeX Live** for compilation-based checks (`pdflatex` and `xelatex`; `lualatex`
  for the multi-engine corpus templates; `xy` package for Xy-pic documents).

```powershell
# From the repository root:
python -m pip install -e .
```

- Use the **same Python interpreter** that installed the package. On systems
  where the `Scripts/` directory is not on `PATH` (or where `python` points to a
  different version than the one with dependencies installed), invoke
  `python -m latexpdfrebuild …` (or `py -3.14 -m latexpdfrebuild …` on Windows)
  instead of the bare `latexpdfrebuild` command.
- To run directly from a source checkout without installing, set
  `PYTHONPATH=src` (PowerShell: `$env:PYTHONPATH = "src"`).

## Testing and corpus regression gate

```powershell
# Full unit + integration suite (95 tests on a checkout with TeX Live installed;
# fixture-dependent tests self-skip when optional local PDFs or engines are absent).
python -m unittest discover -s tests -v
```

Test layers:

- `tests/test_synthetic.py`, `tests/test_unit.py`, `tests/test_tikz_unsupported.py`,
  `tests/test_fixture_acceptance.py`: converter scope rejection, math helpers,
  synthetic roundtrip, unsupported-TikZ non-false-pass, and optional local
  fixture acceptance (override with `LATEXPDFREBUILD_ACCEPTANCE_PDF`). See
  [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md).
- `tests/test_verifier_v2.py`, `tests/test_verifier_v2_bins.py`: style classes,
  content/style/spatial comparison, page-number/header handling, ATE binning,
  `source_style_diff`, override/H1 safety, retest and CLI behavior.
- `tests/test_verifier_v2_p0.py`: P0 object near-zero loss, per-object image
  matching, large-stream exact localization without `autojunk`, two-pass
  `-no-shell-escape` compilation and stale-PDF cleanup.
- `tests/test_verifier_v2_plan_a.py`: Plan-A false-PASS closures (script role
  flips, page-number over-filtering, missing explicit artifact paths and batch
  gaps, word-space loss, `²` folding, image position swap, URL retargeting,
  inventory errors, math-only repair scope, B44 priority and lazy temp dirs).
- `tests/test_verifier_corpus.py`: corpus anchor/self-tests, strict stream/AST
  properties, baseline ledger integrity and meta-tests, plus a smoke benchmark
  run requiring `regression_count == 0` against
  `tests/verifier_corpus_baseline.json` (compile portions skip without TeX engines).

Run the corpus benchmark directly (full 79 cases by default; `--smoke` runs 23):

```powershell
python -m latexpdfrebuild verify-corpus `
  --baseline tests\verifier_corpus_baseline.json `
  --json-out out\corpus.json --html out\corpus.html --md out\corpus.md
```

With `--baseline`, the exit code is non-zero on harness errors or any new
regression against the ledger. Methodology and baseline rules are documented in
[docs/TESTING.md](docs/TESTING.md).

## Roadmap

1. **Verifier v2 batch 2 (de-specialization & generality)**:
   - font style classification from PDF FontDescriptor flags / OS/2 weights +
     stroke FakeBold (fix SimHei, bold-italic abbreviations);
   - character-granularity ligatures, hyphenation tolerance and large-operator
     ordering; two-column column-cut reading order;
   - math AST fixes (array column specs, nested grids, `\(...\)` & verbatim
     handling, `\text` spaces, delimiter normalization), sequence alignment for
     formulas and position-sensitive similarity;
   - Markdown inline-code / currency `$` parsing, comment backslash parity,
     KaTeX blacklist demoted to warning with optional real KaTeX rendering;
   - isolated compilation copying external assets / `TEXINPUTS` and smarter
     engine inference (`lualatex`, magic comments) with bounded total timeout.
2. **Verifier v2 capability extensions**: PDF-only formula structure and
   rendering-equivalence checks (reducing reliance on `--ref-tex`), stable block
   locators mapping PDF bbox ↔ `.tex`/`.md` lines with incremental local retest,
   caption↔figure association, cross-reference/bookmark and table-cell structure
   checks, and CI-friendly SARIF/JUnit outputs.
3. **Semantic structure inversion in the converter** (after Verifier v2
   stabilizes, with per-node conservative fallback): replace layout-box output
   with structural LaTeX (sections, theorem/list environments, native math and
   tables) and verify each candidate block with Verifier v2.

## Optional DSH integration and agent skill

The Python package works entirely on its own and does not depend on DSH. For
DeepSeek Harness users, the repository also provides two optional integration
layers.

### Host plugin bundle (`dsh-plugin/`)

[`dsh-plugin/`](dsh-plugin/README.md) is a thin Host-only bundle wrapping the
legacy Python CLI commands as DSH tools:

- `latexpdfrebuild_inspect` — metadata and TeX-producer scope check;
- `latexpdfrebuild_convert` — convert a PDF or directory;
- `latexpdfrebuild_verify` — legacy glyph/position roundtrip comparison.

The bundle currently exposes these three legacy commands (Verifier v2 commands
such as `verify-doc` are available directly through the Python CLI or from an
agent skill). Install it from **Plugins → Add plugin** with the `dsh-plugin/`
directory, or via `plugin_manager` `install_bundle`. The plugin row accepts an
optional `python` config value (path to the interpreter that can import
`latexpdfrebuild`).

### Agent skill (`skill/SKILL.md`)

[`skill/SKILL.md`](skill/SKILL.md) teaches an agent how to run `inspect`,
`convert` **and the Verifier v2 CLI (`verify-doc` / `verify-batch`)** via
`python -X utf8 -m latexpdfrebuild`, with explicit scope and bin-verdict rules.

`update.ps1` installs/updates it for the current Windows user as a directory
junction `~/.dsh/skills/latexpdfrebuild` → this repository's `skill/` directory.
To install for another profile or machine, create the same junction to your
`<DSH home>/skills/latexpdfrebuild` (or copy `skill/SKILL.md`).

### Updating a local checkout (`update.ps1`)

```powershell
.\update.ps1
```

It performs, in order:

1. `git pull --ff-only` (skip with `-NoPull`);
2. `python -m pip install -e . --no-deps --quiet` (skip with `-NoInstall`);
3. checks `python -m latexpdfrebuild --version` and ensures
   `~/.dsh/skills/latexpdfrebuild` points to this repository's `skill/`
   (backing up an older plain copy to `~/.dsh/skill-backups/` first).

After pulling plugin changes, recompose the DSH profile (e.g. call
`plugin_manager` `set_plugin` for the `latexpdfrebuild` row with `enabled:true`)
or restart DSH.

## Scope and limits

- **Born-digital TeX PDFs only.** Inputs are checked by producer/creator
  metadata (`pdfTeX`, `xetex`/`xdvipdfmx`, `luatex`, `dvipdfmx`, etc.). Scans and
  arbitrary PDFs are out of scope; PDFs with falsified metadata may still fail
  downstream glyph coverage checks.
- **Converter vs verifier scope differ**: the converter's layout reconstruction
  supports a narrower set of document classes than what Verifier v2 can compare
  as rebuilt PDFs. Conversely, Verifier v2 does not turn arbitrary non-TeX PDFs
  into ground truth and is not an OCR checker.
- **No redistribution of private/validation corpora**: `testdata/` is gitignored;
  the corpus benchmark builds self-authored templates in its compile cache.

## Documentation map

| Document | Contents |
|---|---|
| [docs/VERIFIER.md](docs/VERIFIER.md) | Verifier v2 architecture, dimensions, compilation, corpus metrics and Plan-A/P0 history |
| [docs/BINNING.md](docs/BINNING.md) | Hard bin H1–H5, soft bin priority table, safety overrides, profiles and retest rules |
| [docs/TESTING.md](docs/TESTING.md) | Multi-layer test strategy, fuzz/metamorphic methods and baseline ledger rules |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Converter pipeline and module structure |
| [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md) | Legacy acceptance procedures and numbers |
| [docs/STATUS.md](docs/STATUS.md) | Historical status notes |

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

- **GitHub shows `Other` for this license**: GitHub's automatic detector only
  recognizes listed OSI licenses, so non-OSI `MITNC-1.0` appears as `Other`.
  It is not unlicensed and not closed-source; read `LICENSE`.
- MITNC-1.0 is **source-available, not OSI-approved open source** (it
  discriminates against a specific party, contrary to the OSD). Check your
  organization's license policy before using it in a corporate project.
- Independent developers may use the Work with their own chosen tools and
  services for their own non-Anthropic purposes (Section 2(c)). However, the
  license grants Anthropic no rights over the Work — practically, avoid
  feeding this repository to Claude / Claude Code / Anthropic-hosted services,
  as Anthropic processing them conflicts with the Section 2(b) exclusion.
- This repository previously used MIT. Existing commits and releases published
  under MIT remain under MIT (MIT rights already granted are irrevocable);
  MITNC-1.0 applies to subsequent versions from commit `836535c` onward. All
  commits are by the sole copyright holder.
- External dependencies keep their own licenses: glyph/rule extraction and
  the math tree/LaTeX serializer come from
  [pdfmath](https://github.com/adamdeprince/pdfmath) 0.1.0 (MIT) — a dependency,
  not a bundled copy. `pymupdf` is dual-licensed AGPL-3.0 / commercial by
  Artifex; distributing or serving a combined package that includes PyMuPDF is
  subject to those PyMuPDF terms in addition to our source license. `pdfminer.six`
  is MIT. `latexpdfrebuild` adds the document layer, layout reconstruction,
  calibration, Markdown emitter, verifier and DSH integration.
