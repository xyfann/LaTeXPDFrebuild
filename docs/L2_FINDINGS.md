# L2 findings corrected: display contained a prose script line

**Correction (v0.1.7).**  The earlier claim that pdfmath's script/noad
classifier was to blame was wrong.  Rendering a validation page showed that the
stray `−1` glyphs (y=286.7) belong to **"b^{-1}" in the following prose line**
(baseline 282.4), not to the display (baseline 302).  The display detector
clustered that small script-only row separately and then swallowed it.  Once
such script glyphs are pruned from the display, region 40 parses as
`bb = (aa^{-1})(aa^{-1}) = ... = b.` with confidence 1.0.  See the v0.1.7
prune in `analyze_page`.

The rest of this file is the original (pre-correction) investigation.

After v0.1.5 the largest remaining mismatches in a validation document are
caused by pdfmath's math-node association, not by L1 coverage or the preamble.

Example: a validation page, display region 40 (46 glyphs, 3 baseline levels):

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
