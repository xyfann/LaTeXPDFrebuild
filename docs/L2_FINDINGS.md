# L2 script-association findings (Lecture 2, page 2)

After v0.1.5 the largest remaining mismatches in Lecture 2 are caused by
pdfmath's math-node association, not by L1 coverage or the preamble.

Example: Lecture 2 page 2, display region 40 (46 glyphs, 3 baseline levels):

```
parsed:  b b =_{-} ( a a^{-1} ) 1 ... ( a a^{-1} ) = ...
```

* `structural_confidence = 0.16`
* tree top-level children include
  `Subscript[glyph 1061, 1114]` whose children are `Operator '='` and
  `Operator '−'`, followed by a separate `Number '1'` glyph after the next
  Delimited group.  The script/unary pair `− 1` was not attached as one
  superscript to its intended base.

Example region 48 (26 glyphs):

```
parsed:  ... ( a a^{-1} ) -_{1} a = ...
```

* `− 1` (CMSY8 + CMR8 at y=228.5, main baseline 223.5) is on the superscript
  side, but the tree has a top-level `Subscript` built from `−` and `1`.
* a text-level regex replacing `)-_{1}` with `)^{-1}` made no change to the
  mismatch count (87 before and after), so this is not a single-pattern typo;
  the surrounding noad association is wrong too.

Consequences for the next L2 implementation:

1. do not trust pdfmath's script nodes in long chains; rebuild them from
   glyph coordinates (baseline height, size ratios, TeX shifts) and compare
   alternative associations by geometry;
2. keep the stage-1 IR glyph/rule provenance so a corrected MathNode still
   maps back to the exact pixel evidence;
3. validate a candidate MathNode by compile + glyph geometry, not by the
   parser's confidence alone.

