"""Command line interface for latexpdfrebuild."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional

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


def _resolve_profile_args(args: argparse.Namespace) -> tuple[str, Optional[dict[str, Any]]]:
    from .verification.binning import load_profile_file

    profile = getattr(args, "profile", None)
    overrides = None
    cfg_file = getattr(args, "binning_config", None)
    if cfg_file:
        file_profile, overrides = load_profile_file(cfg_file)
        if not profile:
            profile = file_profile
    return profile or "ai_read", overrides


def cmd_verify_doc(args: argparse.Namespace) -> int:
    from .verification import verify_documents, write_report_html

    profile, overrides = _resolve_profile_args(args)
    report = verify_documents(
        args.original, args.rebuilt,
        tex_path=args.tex, md_path=args.md, ref_tex_path=args.ref_tex,
        profile=profile, overrides=overrides,
        max_examples=args.max_examples,
        check_objects=not args.no_objects,
        do_compile=args.compile, engine=args.engine, work_dir=args.work_dir,
        require_tex_source=args.require_tex_source, retest=args.retest,
    )
    if args.save_json:
        p = Path(args.save_json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.html:
        write_report_html(report, args.html)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        s = report["summary"]
        b = report["binning"]
        orig_name = Path(str(args.original)).name
        reb_name = Path(str(report["rebuilt"].get("path") or args.rebuilt or "-")).name
        print(f"{s['verdict'].upper()} [{b['hard_bin']}/{b['soft_bin']}] {b['title']} | {orig_name} -> {reb_name}")
        print(f"  bin label: {b['label']} · retestable={b['retestable']} · 建议: {b['action']}")
        print(f"  综合分: {report['scores']['composite']} · 分项: {report['scores']['components']}")
        print(f"  硬门禁: {'PASS' if s['hard_gates_passed'] else 'FAIL'} · dimensions: {s['dimensions']}")
        c = report["content"]
        if c.get("status") != "not_run":
            print(f"  content: orig={c['original_tokens']} rebuilt={c['rebuilt_tokens']} "
                  f"matched={c['matched']} missing={c['missing_count']} "
                  f"extra={c['extra_count']} substitutions={c['substitution_count']}")
        else:
            print(f"  content: NOT_RUN ({c.get('reason')})")
        if b.get("secondary_bins"):
            print("  次级软 bin:", ", ".join(f"{x['code']}({x['hard_bin']})" for x in b["secondary_bins"]))
        if b.get("not_run"):
            print("  not_run:", b["not_run"])
        rt = report.get("retest") or {}
        if rt.get("triggered"):
            print(f"  重测: {rt['first_pass']['label']} -> {rt['final_pass']['label']}")
        if args.save_json:
            print(f"  JSON: {args.save_json}")
        if args.html:
            print(f"  HTML: {args.html}")
    if s["verdict"] == "pass":
        return 0
    if s["verdict"] == "conditional" and args.allow_conditional:
        return 0
    return 1


def _load_batch_items(args: argparse.Namespace) -> list[dict[str, Any]]:
    src = Path(args.manifest_or_dir)
    items: list[dict[str, Any]] = []
    if src.is_file() and src.suffix.lower() == ".json":
        data = json.loads(src.read_text(encoding="utf-8"))
        raw_items = data["items"] if isinstance(data, dict) else data
        return list(raw_items)
    if src.is_dir() and args.rebuilt_dir:
        reb_dir = Path(args.rebuilt_dir)
        tex_dir = Path(args.tex_dir) if args.tex_dir else None
        md_dir = Path(args.md_dir) if args.md_dir else None
        for pdf in sorted(src.glob("*.pdf")):
            rebuilt = reb_dir / pdf.name
            item: dict[str, Any] = {"original": str(pdf), "rebuilt": str(rebuilt) if rebuilt.exists() else None}
            # If --tex-dir / --md-dir was explicitly requested, always pass the
            # expected path (even when missing) so the verifier fails closed
            # with B49 instead of silently skipping artifact verification.
            if tex_dir is not None:
                item["tex"] = str(tex_dir / f"{pdf.stem}.tex")
            if md_dir is not None:
                item["md"] = str(md_dir / f"{pdf.stem}.md")
            items.append(item)
        return items
    raise FileNotFoundError("provide a JSON manifest, or a PDF directory together with --rebuilt-dir")


def cmd_verify_batch(args: argparse.Namespace) -> int:
    from .verification.batch import verify_batch
    from .verification.htmlreport import write_batch_html

    profile, overrides = _resolve_profile_args(args)
    items = _load_batch_items(args)
    if not items:
        print("error: no items to verify", file=sys.stderr)
        return 2
    batch = verify_batch(
        items, profile=profile, overrides=overrides,
        retest=args.retest, check_objects=not args.no_objects,
    )
    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(batch, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.html:
        write_batch_html(batch, args.html)

    s = batch["summary"]
    print(f"Batch n={s['total']} FPY(H1)={s['first_pass_yield']*100:.1f}% FinalYield={s['final_yield']*100:.1f}% "
          f"H5={s['invalid_or_abort']} mean_score={s['mean_composite_score']}")
    print("  hard bins (final):", s["hard_bins_final"])
    if s["failure_pareto"]:
        top = s["failure_pareto"][:5]
        print("  Pareto top:", ", ".join(f"{x['code']}:{x['count']}({x['share']*100:.0f}%)" for x in top))
    if args.out:
        print("  JSON:", args.out)
    if args.html:
        print("  HTML:", args.html)
    return 0 if s["final_yield"] >= args.min_yield else 1


def cmd_verify_selftest(args: argparse.Namespace) -> int:
    from .verification.selftest import run_selftest

    r = run_selftest(keep_dir=args.keep_dir)
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print(f"SELFTEST {'PASS' if r['passed'] else 'FAIL'}: baseline_ok={r['golden_baseline_ok']} "
              f"mutants={r['mutants_detected_as_expected']}/{r['mutant_cases']} rate={r['mutation_detection_rate']*100:.1f}%")
        for c in r["cases"]:
            print(f"  {c['name']}: expected={c['expected']} got={c['observed_hard_bin']}/{c['observed_soft_bin']} score={c['composite_score']}")
    return 0 if r["passed"] else 1


def cmd_verify_corpus(args: argparse.Namespace) -> int:
    from .verification.benchmark import run_corpus_benchmark, save_benchmark_outputs

    baseline = None
    if args.baseline:
        baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    report = run_corpus_benchmark(
        mode="smoke" if args.smoke else "full",
        cache_root=args.cache_dir, workers=args.workers, baseline=baseline,
    )
    written = save_benchmark_outputs(
        report, json_path=args.json_out, html_path=args.html, md_path=args.md,
    )
    s = report["summary"]
    print(f"Corpus {report['mode']}: cases={len(report['cases'])} harness_issues={len(report['harness_issues'])} time={report['timing']['total_s']}s")
    print(f"  蜕变不变量通过率: {s['metamorphic']['met_expected']}/{s['metamorphic']['total']} ({s['metamorphic']['pass_rate']*100:.1f}%)")
    print(f"  核心故障 kill 率: {s['faults']['core']['kill_rate']*100:.1f}% "
          f"(漏检 H1: {s['faults']['core']['escaped_h1_false_pass']}, 验证器 H5: {s['faults']['core']['verifier_error_h5']}) "
          f"软 bin 精确率: {s['faults']['core']['bin_accuracy_rate']*100:.1f}%")
    if report.get("baseline_check"):
        bc = report["baseline_check"]
        print(f"  baseline 回归检查: new_regressions={bc['regression_count']} "
              f"xpass_fixed={len(bc['xpass_fixed_known_failures'])} still_open={bc['known_failures_still_open']}")
    for k, v in written.items():
        print(f"  {k}: {v}")
    if args.baseline:
        return 0 if report.get("baseline_check", {}).get("regression_count", 0) == 0 and not report["harness_issues"] else 1
    # Pure benchmark run: exit 0 for harness success (faults found are findings, not runner errors).
    return 1 if report["harness_issues"] else 0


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

    pvd = sub.add_parser(
        "verify-doc",
        help="verifier v2 with ATE bins: content/formula/style/objects/layout "
             "checks + scores; tolerates line/page reflow",
    )
    pvd.add_argument("original")
    pvd.add_argument("rebuilt", nargs="?", help="rebuilt PDF (optional if --tex is compiled)")
    pvd.add_argument("--tex", help="generated .tex to audit (and compile when rebuilt omitted)")
    pvd.add_argument("--md", help="generated .md to audit")
    pvd.add_argument("--ref-tex", help="optional ground-truth source .tex for formula AST benchmark")
    pvd.add_argument("--profile", choices=["ai_read", "visual", "facsimile"], help="verification profile (default ai_read)")
    pvd.add_argument("--binning-config", help="JSON file with {profile, overrides} thresholds/weights")
    pvd.add_argument("--compile", action="store_true", help="compile --tex and verify the produced PDF")
    pvd.add_argument("--engine", choices=["pdflatex", "xelatex", "lualatex"])
    pvd.add_argument("--work-dir", help="directory for compile artifacts/logs and retest outputs")
    pvd.add_argument("--retest", action="store_true", help="auto-repair supported retest bins (MD KaTeX) and re-test")
    pvd.add_argument("--require-tex-source", action="store_true", help="reject original PDFs not marked as TeX-produced")
    pvd.add_argument("--json", action="store_true", help="print full JSON report")
    pvd.add_argument("--save-json", help="write full JSON report to file")
    pvd.add_argument("--html", help="write self-contained HTML report with defect maps")
    pvd.add_argument("--allow-conditional", action="store_true", help="exit 0 for H2 conditional results as well")
    pvd.add_argument("--max-examples", type=int, default=20)
    pvd.add_argument("--no-objects", action="store_true", help="skip image/vector/rule inventory (not_run)")
    pvd.set_defaults(func=cmd_verify_doc)

    pvb = sub.add_parser("verify-batch", help="batch verifier v2 with FPY/final yield and soft-bin Pareto")
    pvb.add_argument("manifest_or_dir", help="JSON manifest (list of items) or PDF directory")
    pvb.add_argument("--rebuilt-dir", help="rebuilt PDF directory when input is a directory")
    pvb.add_argument("--tex-dir", help="optional .tex directory matching PDF stems")
    pvb.add_argument("--md-dir", help="optional .md directory matching PDF stems")
    pvb.add_argument("--profile", choices=["ai_read", "visual", "facsimile"])
    pvb.add_argument("--binning-config")
    pvb.add_argument("--retest", action="store_true")
    pvb.add_argument("--no-objects", action="store_true")
    pvb.add_argument("--min-yield", type=float, default=1.0, help="minimum final yield required for exit 0")
    pvb.add_argument("--out", help="write batch JSON report")
    pvb.add_argument("--html", help="write batch HTML report")
    pvb.set_defaults(func=cmd_verify_batch)

    pvs = sub.add_parser("verify-selftest", help="verifier self-calibration with golden baseline and mutation PDFs")
    pvs.add_argument("--json", action="store_true")
    pvs.add_argument("--keep-dir", help="keep generated test PDFs in directory")
    pvs.set_defaults(func=cmd_verify_selftest)

    pvc = sub.add_parser("verify-corpus", help="high-complexity corpus benchmark (metamorphic, fault injection, fuzz properties)")
    pvc.add_argument("--smoke", action="store_true", help="run representative smoke subset")
    pvc.add_argument("--cache-dir", help="compile cache directory (2-pass TeX builds)")
    pvc.add_argument("--workers", type=int, default=6)
    pvc.add_argument("--baseline", help="baseline ledger JSON for regression comparison")
    pvc.add_argument("--json-out", help="write full benchmark JSON")
    pvc.add_argument("--html", help="write benchmark HTML summary")
    pvc.add_argument("--md", help="write benchmark Markdown summary")
    pvc.set_defaults(func=cmd_verify_corpus)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        return 130
