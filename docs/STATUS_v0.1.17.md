# Batch status after v0.1.17

Full validation-corpus run: 16 documents, tolerance 1.75 TeX pt.
All 16 documents compile and `unresolved_findings = 0`.

Aggregate: 3 whole-document passes; 18 exact, 3 shifted, 32 different
(63 comparable pages).  Regression tests: 8 OK.

Key changes since the v0.1.5 status:

- v0.1.7: stop display regions from swallowing script-only glyphs of the
  following prose line (a display that had swallowed a following script-only
  line now parses correctly).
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
  operators become display style. Two more documents now pass.

Known blockers (unchanged):

- A complex quotient display with rules is beyond pdfmath's current tree
  reconstruction (confidence ~0.2).
- A subscript baseline can be off by ~2.05pt (base height difference).
- Page-count differences remain in several documents.
- A held-out 25-page sample using TeXGyrePagellaX/NewPXMI fonts is not mapped
  by pdfmath; the v0.1.9 run failed at U+1D465 and found few math regions.
