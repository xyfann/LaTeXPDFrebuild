# Acceptance record — Lecture 1 (copied local fixture)

This file records how the roundtrip gate was exercised. The source PDF is not
in the repository (local `testdata/` is gitignored); the numbers below are
from the local copy of `Lecture 1-Preliminaries.pdf` (4 pages,
pdfTeX-1.40.27, 12 pt Computer Modern).

## Command

```powershell
$env:PYTHONPATH = "src"
python -X utf8 -m latexpdfrebuild inspect "testdata\Lecture 1-Preliminaries.pdf"
python -X utf8 -m latexpdfrebuild convert "testdata\Lecture 1-Preliminaries.pdf" `
  --out "out\acceptance" --name "Lecture1"
```

Result:

```
PASS Lecture 1-Preliminaries.pdf: pages=4 glyphs=7244 math_regions=244 unresolved=0
  roundtrip: {'exact': 4, 'shifted': 0, 'different': 0} tolerance_pt: 1.75
exit=0
```

## Measured roundtrip

| page | verdict | max displacement (TeX pt) | glyphs |
|---|---|---:|---:|
| 1 | exact | 0.9518 | 1683 |
| 2 | exact | 1.6325 | 1755 |
| 3 | exact | 0.6992 | 2021 |
| 4 | exact | 1.1272 | 1785 |

`exact` means: the complete glyph sequence matches (same character, font
family, size, and reading order), rules match, page count/dimensions match,
and every glyph is within 1.75 pt of its original position. Pages 1, 3, 4
also matched at a much tighter check; the fixed 1.75 pt gate is set by the
largest residual (page 2's inline `\varphi:S\to T`, 1.63 pt) after spacing
variant selection.

Verification history from the automatic spacing selector:

```
attempts_passed: [False, False, True]
final_keep_mskip_regions: [[2, 52], [2, 57]]
layout calibration: max error history ~[45.88, 0.0052] pt, converged
```

- all 244 math regions emitted; `unresolved_findings = 0`;
- the Xy-pic commutative diagram on page 2 was reconstructed from geometry
  (`\xymatrix@C=25pt@R=25pt{...}` with `[all,cmtip]{xy}`) and its 15 glyphs
  match within ~0.6 pt;
- `Lecture1.tex`, `Lecture1.md`, `Lecture1.report.json`,
  `Lecture1.verify.pdf` were produced; no existing course file was written.

## Synthetic generality test

`tests/test_synthetic.py` compiles its own original LaTeX document (a
different page class/margins, display fraction, `\sum` with limits, pmatrix,
inline math) and converts it with the same code:

```
pages=1 glyphs=180 math_regions=5 unresolved=0
verdicts: {'exact': 1, 'shifted': 0, 'different': 0}
roundtrip_max_offset_pt: 0.3523
```

## What was not claimed

- This is not a byte-identical PDF comparison; PDF metadata and compression
  are ignored by design.
- v0.1 has been exercised on the two documents above (and unit tests). It is
  not a proof of coverage for arbitrary LaTeX packages.
- Complex diagrams/TikZ or raster figures are not silently guessed; they are
  reported as unresolved.

## Complex TikZ probe (expected failure in v0.1)

A self-authored TikZ test was appended to the suite
(`tests/test_tikz_unsupported.py`): one page, 113 glyphs, four circular nodes,
straight + bent + Bézier arrows, a filled blue circle, a caption and one
inline formula.

Observed result after adding explicit vector-graphics detection:

```
CHECK tikz_complex.pdf: pages=1 glyphs=113 math_regions=2 unresolved=1
  roundtrip: {'exact': 0, 'shifted': 0, 'different': 1} tolerance_pt: 1.75
exit=1
```

and in the report:

```
unsupported vector graphics: 13 curved/filled path(s), bbox pdf top-left
pt=[222.7, 180.3, 387.5, 302.2]; not represented in the emitted LaTeX
roundtrip_max_offset_pt = 47.1582
```

Rules reported by the extractor: original 15 vs rebuilt 2 (`rules_match=false`).
Conclusion: v0.1 does **not** reconstruct complex TikZ/vector graphics. The
unsupported-art warning (page + bbox) and the failed roundtrip are the honest
outcome; the generated files must not be treated as a valid conversion. A full
TikZ decompiler/renderer fallback is future work (e.g. preserving the vector
drawing as an embeddable object instead of reconstructing its authoring code).
