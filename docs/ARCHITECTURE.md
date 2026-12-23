# LaTeXPDFrebuild architecture

The target pipeline is a layered inverse of the deterministic
LaTeX/TeX → PDF process.  We do not try to recover the original source; we
choose a canonical equivalent source and let a compile-and-compare oracle
decide whether it is right.

```
PDF
 → L0  measured atoms: glyphs, font resources, rules, vector paths
 → L1  lines + math regions (complete glyph ownership)
 → L2  TeX box tree / MathNode (math typesetting inverse)
 → L3  Document AST (section, theorem, list, paragraph, display math)
 → L4  Template inference (fonts, sizes, margins, line spacing)
 → L5  semantic LaTeX emitter → compile → glyph/rule roundtrip verifier
```

## Current implementation (v0.1.x)

Implemented:

- PDF scope check (only TeX-engine born-digital PDFs);
- L0/L1 over `pdfmath` glyph/rule extraction, with a Latin-Modern ToUnicode
  correction for xdvipdfmx Type0 text;
- L1 coverage repairs: bbox-based orphan accent/punctuation attachment,
  singleton math-glyph recovery, LM-text punctuation splitting, CM digit
  recovery;
- a layout-faithful LaTeX emitter using measured word/formula boxes and a
  deterministic vertical `\pdfsavepos` calibration (productive but not the
  final semantic emitter);
- L5 compile/glyph compare verifier (default tolerance 1.75 TeX pt);
- Markdown emitter from the same row/region model;
- a stage-1 provenance IR (`*.ir.json`, schema `latexpdfrebuild.ir/1`) recording
  glyph ownership: every glyph id belongs to a text row, a math region, or is
  explicitly unowned.

Not yet implemented:

- full L2 MathNode tree (pdfmath is still the parser and remains incomplete);
- L3 Document AST and semantic environment emitter;
- L4 template/font inference (the current LaTeX preamble is still a generic
  article template);
- full validation-corpus roundtrip acceptance.

## Stage-1 IR invariants

`build_ir` in `src/latexpdfrebuild/ir.py` produces one owner per glyph id:

```
owner[glyph_id] = {"kind": "math", "region": region_id}
                | {"kind": "text", "row": row_index}
                | {"kind": "unowned"}
```

`summary.complete_ownership` is true when every glyph has an owner and no
glyph was claimed twice.  The report embeds the per-page counts; the full
owner map and region/row information are in `<stem>.ir.json`.

The stage-1 IR is not yet the semantic Document AST.  It is the ledger the next
layers must preserve: any MathNode or Block added later must retain these
glyph/rule provenance links.
