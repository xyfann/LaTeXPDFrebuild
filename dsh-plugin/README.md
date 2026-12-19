# DSH plugin for LaTeXPDFrebuild

This directory is a local DeepSeek Harness **Host-only bundle**. It is a thin
wrapper around the standalone `latexpdfrebuild` Python package; the engine works
without DSH.

## What it adds

- `latexpdfrebuild_inspect` — metadata + LaTeX-generated scope check
- `latexpdfrebuild_convert` — convert a LaTeX-generated PDF or directory
- `latexpdfrebuild_verify` — glyph-level roundtrip comparison

## Install

From this repository's root (where this `dsh-plugin/` folder lives), install
the Python engine first:

```powershell
python -m pip install -e .
```

Then add the `dsh-plugin` directory from **Plugins → Add plugin** (Add local
directory), or use the DSH `plugin_manager` tool with
`action: install_bundle` and this directory as `target`. It appears as
“LaTeX-PDF decompiler (latexpdfrebuild)” in the plugin list.

The plugin row accepts one optional config value:

```yaml
config:
  python: python   # Python executable that can import latexpdfrebuild
```

## Requirements and scope

The Python package requires `pdfmath==0.1.0`, PyMuPDF and TeX Live. Only
**LaTeX-generated born-digital PDFs** are supported. The tools reject scans and
arbitrary PDFs and state this in their descriptions.

## Development

The tools spawn:

```
python -X utf8 -m latexpdfrebuild <command> ...
```

with `PYTHONPATH` prepended by this repository's `src/`, so an editable install
is convenient but not strictly required when the repository layout is intact.
