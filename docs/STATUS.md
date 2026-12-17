# Batch status (v0.1.5 / IR v0.1.6)

Full 16-lecture conversion, 4-way parallel, output `latexpdf2tex_all_v015/`.
All 16 documents compile; `unresolved_findings=0` everywhere.

| lecture | roundtrip verdicts | exact pages | whole doc |
|---|---:|---:|---|
| 1 | 4 exact | 4 | **PASS** |
| 2 | 3 exact, 4 different | 3 | CHECK |
| 3 | 4 different | 0 | CHECK |
| 4 | 4 different | 0 | CHECK |
| 5 | 1 shifted, 2 different | 0 | CHECK |
| 6 | page count 8 -> 9 | – | CHECK |
| 7 | 7 different | 0 | CHECK |
| 8 | 5 different | 0 | CHECK |
| 9 | page count 5 -> 6 | – | CHECK |
| 11 | 1 exact, 5 different | 1 | CHECK |
| 12 | 5 different | 0 | CHECK |
| 13 | 5 different | 0 | CHECK |
| 14 | 4 different | 0 | CHECK |
| 15 | page count 6 -> 7 | – | CHECK |
| 16 | 1 exact, 4 different | 1 | CHECK |
| 17 | 4 different | 0 | CHECK |

Aggregate over the 63 comparable pages: 9 exact, 1 shifted, 53 different.
Only Lecture 1 is a complete pass.

Regression tests: 8 tests OK (Lecture 1 acceptance, synthetic article,
complex-TikZ expected-failure probe, scope rejection, unit tests).

What this means: the L1 coverage repairs removed the compile failures and
most garbling, and simple formulas/pages now roundtrip exactly.  The
remaining failures are predominantly L2 math-box-tree errors (scripts
attached to the wrong noad in long display formulas), page-count changes and
unresolved L4 font/template mismatches.

