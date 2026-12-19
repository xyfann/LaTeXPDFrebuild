"""Command line interface for latexpdfrebuild."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from . import __version__
from .document import (CompileFailed, LaTeXPDFrebuildError, convert_pdf,
                       inspect_pdf)
from .verify import compare_pdfs


def _collect(paths: list[str], pattern: str, recursive: bool) -> list[Path]:
    out: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            it = p.rglob(pattern) if recursive else p.glob(pattern)
            out.extend(sorted(x for x in it if x.is_file() and x.suffix.lower() == ".pdf"))
        elif p.is_file():
            out.append(p)
        else:
            raise FileNotFoundError(raw)
    # de-dup preserving order
    seen: set[str] = set()
    res = []
    for p in out:
        rp = str(p.resolve())
        if rp not in seen:
            seen.add(rp); res.append(p)
    return res


def cmd_inspect(args: argparse.Namespace) -> int:
    info = inspect_pdf(args.pdf)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print(f"file: {info['path']}")
        print(f"pages: {info['page_count']}")
        print(f"producer: {info.get('producer')}")
        print(f"creator: {info.get('creator')}")
        print(f"LaTeX evidence: {info['latex_evidence']}")
        print(f"suggested engine: {info['suggested_engine']}")
    return 0


def cmd_convert(args: argparse.Namespace) -> int:
    try:
        pdfs = _collect(args.input, args.pattern, args.recursive)
    except FileNotFoundError as exc:
        print(f"error: input not found: {exc}", file=sys.stderr)
        return 2
    if not pdfs:
        print("error: no PDF files found", file=sys.stderr)
        return 2
    failed = 0
    for p in pdfs:
        outdir = args.out or str(p.parent / (p.stem + "_latexpdfrebuild"))
        try:
            report = convert_pdf(
                p, outdir,
                name=args.name if len(pdfs) == 1 else None,
                do_compile=not args.no_compile,
                do_verify=not args.no_verify,
                tolerance=args.tolerance,
                engine=args.engine,
            )
        except CompileFailed as exc:
            print(f"FAIL {p.name}: compilation failed: {exc}", file=sys.stderr)
            failed += 1
            continue
        except LaTeXPDFrebuildError as exc:
            print(f"REJECTED {p.name}: {exc}", file=sys.stderr)
            failed += 1
            continue
        s = report.get("summary", {})
        passed = s.get("roundtrip_passed")
        print(f"{'PASS' if passed else 'CHECK' if passed is False else 'DONE'} "
              f"{p.name}: pages={s.get('pages')} glyphs={s.get('glyphs')} "
              f"math_regions={s.get('math_regions')} "
              f"unresolved={s.get('unresolved_findings')}")
        if "verification" in report and "summary" in report["verification"]:
            vs = report["verification"]["summary"]
            print("  roundtrip:", vs.get("verdicts"), "tolerance_pt:",
                  vs.get("tolerance_pt"))
        print("  out:", outdir)
        if passed is False:
            failed += 1
    return 1 if failed else 0


def cmd_verify(args: argparse.Namespace) -> int:
    v = compare_pdfs(args.original, args.rebuilt, tolerance=args.tolerance)
    print(json.dumps(v.get("summary", v), ensure_ascii=False, indent=2))
    if not v.get("passed"):
        for pg in v.get("pages", []):
            if pg["verdict"] != "exact":
                print(f"page {pg['page']}: {pg['verdict']} max_offset={pg['max_offset_pt']}pt")
                for m in pg.get("mismatches", [])[:5]:
                    print("   ", m)
    return 0 if v.get("passed") else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="latexpdfrebuild",
        description=("Deterministically reverse a LaTeX-generated PDF into "
                     "LaTeX + Markdown + a report. LaTeX-generated born-digital "
                     "PDFs only; arbitrary PDFs / scans are rejected."))
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)
    pi = sub.add_parser("inspect", help="show metadata and scope check")
    pi.add_argument("pdf")
    pi.add_argument("--json", action="store_true")
    pi.set_defaults(func=cmd_inspect)

    pc = sub.add_parser("convert", help="convert one PDF or a directory of PDFs")
    pc.add_argument("input", nargs="+")
    pc.add_argument("--out", help="output directory (single-input use)")
    pc.add_argument("--name", help="output stem (single-input use)")
    pc.add_argument("--pattern", default="*.pdf", help="glob used for directory input")
    pc.add_argument("--recursive", action="store_true")
    pc.add_argument("--no-compile", action="store_true")
    pc.add_argument("--no-verify", action="store_true")
    pc.add_argument("--tolerance", type=float, default=1.75,
                    help="roundtrip geometry tolerance in TeX points (default 1.75)")
    pc.add_argument("--engine", choices=["pdflatex", "xelatex", "lualatex"])
    pc.set_defaults(func=cmd_convert)

    pv = sub.add_parser("verify", help="compare a rebuilt PDF with the original")
    pv.add_argument("original")
    pv.add_argument("rebuilt")
    pv.add_argument("--tolerance", type=float, default=1.75)
    pv.set_defaults(func=cmd_verify)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        return 130
