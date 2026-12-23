# Batch status (v0.1.5 / IR v0.1.6)

Full validation-corpus conversion (16 documents), 4-way parallel, output
`out_v015/`.  All 16 documents compile; `unresolved_findings=0` everywhere.

Aggregate over the 63 comparable pages: 9 exact, 1 shifted, 53 different.
Only one document is a complete pass.

Regression tests: 8 tests OK (fixture acceptance, synthetic article,
complex-TikZ expected-failure probe, scope rejection, unit tests).

What this means: the L1 coverage repairs removed the compile failures and
most garbling, and simple formulas/pages now roundtrip exactly.  The
remaining failures are predominantly L2 math-box-tree errors (scripts
attached to the wrong noad in long display formulas), page-count changes and
unresolved L4 font/template mismatches.
