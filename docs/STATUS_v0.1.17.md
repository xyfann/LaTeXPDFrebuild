# Batch status after v0.1.17

Full run: `latexpdf2tex_all_v0117/`, 16 lectures, tolerance 1.75 TeX pt.
All 16 documents compile and `unresolved_findings = 0`.

| lecture | result |
|---|---|
| 1 | **PASS** 4/4 exact |
| 2 | **PASS** 7/7 exact |
| 17 | **PASS** 4/4 exact |
| 3 | 2 exact, 1 shifted, 1 different |
| 5 | 1 shifted, 2 different |
| 7 | 1 shifted, 6 different |
| 11 | 1 exact, 5 different |
| 4, 8, 12, 14 | different pages |
| 6, 9, 13, 15, 16 | page count differs |

Aggregate: 18 exact, 3 shifted, 32 different (63 comparable pages);
3 whole-document passes. Regression tests: 8 OK.

Key changes since the v0.1.5 status:

- v0.1.7: stop display regions from swallowing script-only glyphs of the
  following prose line (Lecture 2 page 2 `bb = ...` fixed).
- v0.1.8–0.1.9: group/recover CMR operator-name words (`Aut`,`GL`,`Hom`),
  split LMRoman text words/hyphens out of math regions, script style for
  orphan script glyphs.
- v0.1.12: merge orphan CMR operator names with adjacent subscript regions
  (`GL_n(k)`, `M_n(k)`, `SL_n(k)`).
- v0.1.13: drop pdfmath-inserted `\mskip` immediately before punctuation.
- v0.1.14: allow merged CMR-word regions to absorb further adjacent pieces.
- v0.1.15: merge overlapping multi-glyph inline regions.
- v0.1.16: restore grouped bar accents from geometry; attach fraction/overline
  rules just outside inline glyph bboxes.
- v0.1.17: modal glyph baseline for large inline formulas; forced-limit
  operators become display style. Lecture 2 and 17 now pass.

Known blockers (unchanged):

- Lecture 3 p4: complex quotient display with rules is beyond pdfmath's
  current tree reconstruction (confidence ~0.2).
- Lecture 3 p1: subscript baseline 2.05pt off (base height difference).
- Page-count differences for 6, 9, 13, 15, 16.
- Held-out Hacker-Code-J 25p sample uses TeXGyrePagellaX/NewPXMI, fonts not
  mapped by pdfmath; v0.1.9 run failed at U+1D465 and found few math regions.

