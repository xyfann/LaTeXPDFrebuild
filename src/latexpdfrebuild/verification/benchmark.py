"""Corpus benchmark runner for verifier v2 (compile cache, metrics, baseline diff).

Benchmark layers:
  1. baseline_self / baseline_recompile / baseline_ref_tex_self
  2. metamorphic invariance cases (expected to preserve content or H1)
  3. fault injection cases compiled from mutated LaTeX sources (kill / escape /
     H5-error separation, plus expected-soft-bin accuracy)
  4. deterministic property/fuzz suites (stream alignment + math AST) and
     adversarial unit fixtures

A baseline ledger distinguishes *known failures at capture time* from *new
regressions* and *unexpected passes (improvements)*.  Converter code is never
invoked.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import subprocess
import tempfile
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

import pymupdf as fitz

from .corpus_templates import (
    FAULTS,
    METAMORPHICS,
    TEMPLATES,
    TEMPLATES_BY_ID,
    FaultSpec,
    MetamorphicSpec,
    Template,
)
from .engine import verify_documents
from .fuzz import run_adversarial_units, run_ast_fuzz, run_stream_fuzz

CORPUS_SCHEMA = "latexpdfrebuild.corpus_bench/1"
BASELINE_SCHEMA = "latexpdfrebuild.corpus_baseline/1"

_ENGINE_LOCKS: dict[str, threading.Lock] = {
    "pdflatex": threading.Lock(),  # only used inside non-parallel engine guard
    "xelatex": threading.Lock(),
    "lualatex": threading.Lock(),
}
_CACHE_LOCK = threading.Lock()
_GLOBAL_TEX_LOCK = threading.Lock()  # TeX runs serially on Windows to avoid aux/font race conditions

_FIXTURE_COLORS = {
    "img_red.png": (220, 40, 40),
    "img_blue.png": (40, 80, 220),
    "img_green.png": (40, 180, 60),
    "img_gold.png": (220, 170, 30),
}


def default_cache_dir() -> Path:
    env = os.environ.get("VERIFIER_CORPUS_CACHE")
    if env:
        return Path(env)
    # src/latexpdfrebuild/verification/benchmark.py -> parents[3] is repo root
    repo_root = Path(__file__).resolve().parents[3]
    out = repo_root / "out"
    return (out / "verifier_corpus_cache") if out.exists() else Path(tempfile.gettempdir()) / "verifier_corpus_cache"


def _write_fixtures(work: Path) -> None:
    for name, (r, g, b) in _FIXTURE_COLORS.items():
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 40))
        pix.clear_with((r << 16) | (g << 8) | b)
        pix.save(str(work / name))


def _pdf_valid(path: Path) -> bool:
    try:
        with fitz.open(str(path)) as doc:
            return (not doc.needs_pass) and doc.page_count > 0
    except Exception:
        return False


def _refs_unresolved(work: Path) -> bool:
    log_path = work / "doc.log"
    if not log_path.exists():
        return True
    txt = log_path.read_text(encoding="utf-8", errors="replace").lower()
    return ("undefined references" in txt or "label(s) may have changed" in txt
            or "rerun to get cross-references" in txt or "there were undefined references" in txt)


def _cache_valid(work: Path) -> bool:
    pdf = work / "doc.pdf"
    tex_path = work / "doc.tex"
    return pdf.exists() and tex_path.exists() and _pdf_valid(pdf) and not _refs_unresolved(work)


def compile_cached(
    tex: str,
    engine: str,
    *,
    cache_root: Optional[str | Path] = None,
    passes: int = 2,
    force: bool = False,
    salt: str = "",
    timeout: int = 120,
) -> dict[str, Any]:
    """Compile a self-authored test TeX document with aux-aware cache.

    TeX runs are serialised globally (parallel TeX Live processes on Windows
    can race on shared auxiliary/font state and produce unresolved `??`
    references).  Runs at least ``passes`` passes and up to 4 passes until the
    log shows cross-references are resolved.
    """
    root = Path(cache_root) if cache_root is not None else default_cache_dir()
    digest = hashlib.sha1(f"{engine}|{passes}|fixtures-v1|{salt}|{tex}".encode("utf-8")).hexdigest()[:16]
    work = root / digest
    pdf = work / "doc.pdf"
    tex_path = work / "doc.tex"

    with _GLOBAL_TEX_LOCK:
        if not force and _cache_valid(work):
            return {"ok": True, "pdf": str(pdf.resolve()), "tex": str(tex_path.resolve()), "work_dir": str(work.resolve()), "cached": True, "duration_s": 0.0}

        work.mkdir(parents=True, exist_ok=True)
        _write_fixtures(work)
        tex_path.write_text(tex, encoding="utf-8")
        t0 = time.time()
        err_msg = None
        max_passes = max(4, passes)
        for pass_i in range(max_passes):
            try:
                p = subprocess.run(
                    [engine, "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", "-no-shell-escape", tex_path.name],
                    cwd=str(work), capture_output=True, timeout=timeout,
                )
            except subprocess.TimeoutExpired:
                err_msg = f"compile timeout on pass {pass_i + 1}"
                break
            if p.returncode != 0:
                log = (work / "doc.log").read_text(encoding="utf-8", errors="replace") if (work / "doc.log").exists() else ""
                lines = [l for l in log.splitlines() if l.startswith("!") or ("Error" in l and "l." in l)][:4]
                err_msg = f"pass {pass_i + 1} rc={p.returncode}: " + " | ".join(lines)
                break
            if pass_i + 1 >= passes and not _refs_unresolved(work):
                break
        dur = round(time.time() - t0, 3)
        if err_msg is None and _refs_unresolved(work):
            err_msg = "cross-references still unresolved after max passes"
        ok = err_msg is None and pdf.exists() and _pdf_valid(pdf)
        return {
            "ok": ok,
            "pdf": str(pdf.resolve()) if ok else None,
            "tex": str(tex_path.resolve()),
            "work_dir": str(work.resolve()),
            "cached": False,
            "duration_s": dur,
            "error": err_msg,
        }


class _NullLock:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


# ---------------------------------------------------------------------------
# Case execution
# ---------------------------------------------------------------------------

def _run_verify_case(
    case_id: str,
    kind: str,
    category: str,
    domain: str,
    description: str,
    *,
    orig_pdf: str,
    reb_pdf: str,
    profile: str = "ai_read",
    tex_path: Optional[str] = None,
    ref_tex_path: Optional[str] = None,
) -> dict[str, Any]:
    t0 = time.time()
    try:
        r = verify_documents(
            orig_pdf, reb_pdf,
            tex_path=tex_path, ref_tex_path=ref_tex_path,
            profile=profile, max_examples=15,
        )
        b = r.get("binning", {})
        s = r.get("summary", {})
        hb = b.get("hard_bin", "H5")
        entry = {
            "id": case_id, "kind": kind, "category": category, "domain": domain, "profile": profile,
            "description": description,
            "hard_bin": hb, "soft_bin": b.get("soft_bin"), "bin_label": b.get("label"),
            "verdict": s.get("verdict"), "passed": bool(s.get("passed")),
            "hard_gates_passed": bool(s.get("hard_gates_passed")),
            "content_passed": bool(r.get("content", {}).get("passed")),
            "content_status": r.get("content", {}).get("status"),
            "original_tokens": r.get("content", {}).get("original_tokens"),
            "rebuilt_tokens": r.get("content", {}).get("rebuilt_tokens"),
            "ref_tex_exact": (r.get("formula", {}).get("ref_tex") or {}).get("exact_formula_count"),
            "ref_tex_total": (r.get("formula", {}).get("ref_tex") or {}).get("original_formulas"),
            "ref_tex_orig_parse_err": (r.get("formula", {}).get("ref_tex") or {}).get("original_parse_errors"),
            "missing_count": r.get("content", {}).get("missing_count"),
            "extra_count": r.get("content", {}).get("extra_count"),
            "substitution_count": r.get("content", {}).get("substitution_count"),
            "style_mismatches": r.get("style", {}).get("mismatch_count"),
            "spatial_mismatches": r.get("spatial", {}).get("mismatch_count"),
            "objects_passed": r.get("objects", {}).get("passed"),
            "layout_passed": (r.get("layout_style") or {}).get("passed"),
            "composite_score": r.get("scores", {}).get("composite"),
            "duration_s": round(time.time() - t0, 3),
        }
        return entry
    except Exception as exc:
        return {
            "id": case_id, "kind": kind, "category": category, "domain": domain, "profile": profile,
            "description": description, "hard_bin": "H5", "soft_bin": "B99", "bin_label": "B99 exception",
            "verdict": "abort", "passed": False, "hard_gates_passed": False,
            "content_passed": False, "style_mismatches": None, "objects_passed": False,
            "error": f"{type(exc).__name__}: {exc}", "duration_s": round(time.time() - t0, 3),
        }


def _expect_outcome(entry: dict[str, Any], *, kind: str, mode: Optional[str] = None, expected_soft: tuple[str, ...] = (), severity_group: str = "core") -> dict[str, Any]:
    hb = entry.get("hard_bin")
    if kind in ("baseline", "metamorphic"):
        if kind == "baseline" or mode == "h1":
            met = hb == "H1"
        else:  # content_style metamorphic invariance
            met = bool(entry.get("content_passed")) and entry.get("style_mismatches") == 0
        entry.update({
            "expectation": "H1" if (kind == "baseline" or mode == "h1") else "content_and_style_pass",
            "met_expected": met,
            "escaped": False, "killed": False, "verifier_error": hb == "H5",
            "bin_accurate": None,
        })
    elif kind == "fault":
        killed = hb in ("H2", "H3", "H4")
        escaped = hb == "H1"
        aborted = hb == "H5"
        entry.update({
            "expectation": "must_not_be_H1",
            "met_expected": killed,
            "escaped": escaped, "killed": killed, "verifier_error": aborted,
            "expected_soft_bins": list(expected_soft),
            "bin_accurate": (entry.get("soft_bin") in expected_soft) if expected_soft else None,
            "severity_group": severity_group,
        })
    return entry


def run_compiled_suite(
    *,
    cache_root: Optional[str | Path] = None,
    workers: int = 6,
    only_template_ids: Optional[set[str]] = None,
    include_case: Optional[Any] = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Compile templates and run baseline/metamorphic/fault cases.

    Returns ``(case_results, harness_issues)``.  Harness issues record missing
    anchors or compilation failures of test fixtures themselves.
    """
    root = Path(cache_root) if cache_root is not None else default_cache_dir()
    t_compile0 = time.time()
    harness_issues: list[dict[str, Any]] = []
    templates = [t for t in TEMPLATES if only_template_ids is None or t.id in only_template_ids]

    # Compile base templates sequentially under the global TeX lock.
    base_builds: dict[str, dict[str, Any]] = {}
    for t in templates:
        base_builds[t.id] = compile_cached(t.tex, t.engine, cache_root=root)
        if not base_builds[t.id]["ok"]:
            harness_issues.append({"stage": "template_compile", "id": t.id, "error": base_builds[t.id].get("error")})

    # Prepare derived sources (recompile-identical salt, metamorphic, fault).
    jobs: list[tuple[str, str, str, str, Any]] = []  # (kind_tag, id, tex, engine, payload)
    for t in templates:
        if not base_builds[t.id]["ok"]:
            continue
        if include_case is None or include_case("baseline", "independent_recompile", t.id, "recompile"):
            jobs.append(("recompile", f"baseline/recompile/{t.id}", t.tex, t.engine, t))
    for m in METAMORPHICS:
        if only_template_ids is not None and m.template_id not in only_template_ids:
            continue
        if include_case is not None and not include_case("metamorphic", m.category, m.template_id, m.id):
            continue
        t = TEMPLATES_BY_ID[m.template_id]
        tx = m.transform(t.tex)
        if tx is None or tx == t.tex:
            harness_issues.append({"stage": "metamorphic_transform", "id": m.id, "error": "anchor not found or no-op"})
            continue
        jobs.append(("metamorphic", f"metamorphic/{m.category}/{m.id}", tx, t.engine, m))
    for f in FAULTS:
        if only_template_ids is not None and f.template_id not in only_template_ids:
            continue
        if include_case is not None and not include_case("fault", f.category, f.template_id, f.id):
            continue
        t = TEMPLATES_BY_ID[f.template_id]
        tx = f.transform(t.tex)
        if tx is None or tx == t.tex:
            harness_issues.append({"stage": "fault_transform", "id": f.id, "error": "anchor not found or no-op"})
            continue
        jobs.append(("fault", f"fault/{f.category}/{f.id}", tx, t.engine, f))

    salt_jobs = [j for j in jobs if j[0] == "recompile"]
    plain_jobs = [j for j in jobs if j[0] != "recompile"]

    built: dict[str, dict[str, Any]] = {}
    for j in salt_jobs + plain_jobs:
        salt = "recompile-independent" if j[0] == "recompile" else ""
        built[j[1]] = compile_cached(j[2], j[3], cache_root=root, salt=salt)

    for k, cid in [(j[0], j[1]) for j in jobs]:
        b = built.get(cid)
        if b is None or not b.get("ok"):
            harness_issues.append({"stage": "derived_compile", "id": cid, "error": (b or {}).get("error")})

    compile_s = round(time.time() - t_compile0, 2)
    results: list[dict[str, Any]] = []

    # Baseline cases (self comparison, independent recompile, and AST self-check).
    for t in templates:
        bb = base_builds.get(t.id)
        if not bb or not bb.get("ok"):
            continue
        want_self = include_case is None or include_case("baseline", "self_identity", t.id, "self")
        if want_self:
            cid_self = f"baseline/self/{t.id}"
            e = _run_verify_case(cid_self, "baseline", "self_identity", t.domain, f"{t.title}: 原 PDF 自身比对", orig_pdf=bb["pdf"], reb_pdf=bb["pdf"])
            _expect_outcome(e, kind="baseline")
            e["template_id"] = t.id
            results.append(e)

        want_rec = include_case is None or include_case("baseline", "independent_recompile", t.id, "recompile")
        cid_rec = f"baseline/recompile/{t.id}"
        rb = built.get(cid_rec)
        if want_rec and rb and rb.get("ok"):
            e2 = _run_verify_case(cid_rec, "baseline", "independent_recompile", t.domain, f"{t.title}: 同源两次独立编译比对", orig_pdf=bb["pdf"], reb_pdf=rb["pdf"])
            _expect_outcome(e2, kind="baseline")
            e2["template_id"] = t.id
            results.append(e2)

        want_ast = include_case is None or include_case("baseline", "ref_tex_self_ast", t.id, "ref_tex_self")
        if want_ast:
            cid_ast = f"baseline/ref_tex_self/{t.id}"
            eas = _run_verify_case(
                cid_ast, "baseline", "ref_tex_self_ast", t.domain,
                f"{t.title}: 同一源文件对自身做 --ref-tex AST 比较（应恒为全对）",
                orig_pdf=bb["pdf"], reb_pdf=bb["pdf"], tex_path=bb["tex"], ref_tex_path=bb["tex"],
            )
            _expect_outcome(eas, kind="baseline")
            eas["template_id"] = t.id
            results.append(eas)

    # Metamorphic cases.
    for jk, cid, _tx, _eng, m in [j for j in jobs if j[0] == "metamorphic"]:
        bb = base_builds[m.template_id]
        bd = built[cid]
        if not bb.get("ok") or not bd.get("ok"):
            continue
        t = TEMPLATES_BY_ID[m.template_id]
        tex_arg = bd["tex"] if m.use_ref_tex else None
        ref_arg = bb["tex"] if m.use_ref_tex else None
        e = _run_verify_case(
            cid, "metamorphic", m.category, t.domain, m.description,
            orig_pdf=bb["pdf"], reb_pdf=bd["pdf"], profile=m.profile,
            tex_path=tex_arg, ref_tex_path=ref_arg,
        )
        _expect_outcome(e, kind="metamorphic", mode=m.mode)
        e.update({"template_id": m.template_id, "use_ref_tex": m.use_ref_tex, "mode": m.mode})
        results.append(e)

    # Fault cases (PDF-only black-box).
    for jk, cid, _tx, _eng, f in [j for j in jobs if j[0] == "fault"]:
        bb = base_builds[f.template_id]
        bd = built[cid]
        if not bb.get("ok") or not bd.get("ok"):
            continue
        t = TEMPLATES_BY_ID[f.template_id]
        e = _run_verify_case(
            cid, "fault", f.category, t.domain, f.description,
            orig_pdf=bb["pdf"], reb_pdf=bd["pdf"], profile=f.profile,
        )
        _expect_outcome(e, kind="fault", expected_soft=f.expected_soft_bins, severity_group=f.severity_group)
        e.update({"template_id": f.template_id})
        results.append(e)

    return results, harness_issues


# ---------------------------------------------------------------------------
# Metrics aggregation
# ---------------------------------------------------------------------------

def _rate(a: int, b: int) -> float:
    return round(a / b, 6) if b else 1.0


def compute_suite_metrics(cases: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    baselines = [c for c in cases if c["kind"] == "baseline"]
    b_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in baselines:
        b_cat[c["category"]].append(c)
    out["baselines"] = {
        cat: {"total": len(cs), "met_expected": sum(1 for c in cs if c["met_expected"]), "pass_rate": _rate(sum(1 for c in cs if c["met_expected"]), len(cs))}
        for cat, cs in sorted(b_cat.items())
    }

    metas = [c for c in cases if c["kind"] == "metamorphic"]
    out["metamorphic"] = {
        "total": len(metas),
        "met_expected": sum(1 for c in metas if c["met_expected"]),
        "pass_rate": _rate(sum(1 for c in metas if c["met_expected"]), len(metas)),
        "by_category": {},
    }
    by_mc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in metas:
        by_mc[c["category"]].append(c)
    for cat, cs in sorted(by_mc.items()):
        out["metamorphic"]["by_category"][cat] = {
            "total": len(cs), "met_expected": sum(1 for c in cs if c["met_expected"]),
            "pass_rate": _rate(sum(1 for c in cs if c["met_expected"]), len(cs)),
            "failed_ids": [c["id"].split("/")[-1] for c in cs if not c["met_expected"]],
        }

    faults = [c for c in cases if c["kind"] == "fault"]
    core = [f for f in faults if f.get("severity_group", "core") == "core"]
    subtle = [f for f in faults if f.get("severity_group") == "subtle"]

    def fault_block(fs: list[dict[str, Any]]) -> dict[str, Any]:
        killed = sum(1 for f in fs if f["killed"])
        escaped = sum(1 for f in fs if f["escaped"])
        verr = sum(1 for f in fs if f.get("verifier_error"))
        denom = killed + escaped  # H5 verifier errors excluded from fault-detection denominator
        b_ok = sum(1 for f in fs if f.get("bin_accurate"))
        b_tot = sum(1 for f in fs if f.get("bin_accurate") is not None)
        return {
            "total": len(fs), "killed": killed, "escaped_h1_false_pass": escaped, "verifier_error_h5": verr,
            "kill_rate": _rate(killed, denom), "escape_rate_false_pass": _rate(escaped, denom),
            "bin_accurate_count": b_ok, "bin_accuracy_rate": _rate(b_ok, b_tot),
        }

    out["faults"] = {
        "core": fault_block(core),
        "subtle_probes": fault_block(subtle),
        "overall": fault_block(faults),
        "by_category": {},
    }
    by_fc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in faults:
        by_fc[f["category"]].append(f)
    for cat, fs in sorted(by_fc.items()):
        out["faults"]["by_category"][cat] = fault_block(fs)

    # Expected vs observed bin confusion summary (for fault cases with a bin expectation).
    confusion: Counter = Counter()
    for f in faults:
        exp = "/".join(f.get("expected_soft_bins", [])[:1]) or "?"
        got = str(f.get("soft_bin"))
        confusion[(exp, got)] += 1
    out["bin_confusion_top"] = [
        {"expected_primary_hint": k[0], "observed_bin": k[1], "count": v}
        for k, v in confusion.most_common(25)
    ]

    # Domain breakdown across baseline + metamorphic + core faults.
    domains: dict[str, dict[str, Any]] = {}
    for dom in sorted({c["domain"] for c in cases}):
        dc = [c for c in cases if c["domain"] == dom and c["kind"] in ("baseline", "metamorphic")]
        df = [c for c in cases if c["domain"] == dom and c["kind"] == "fault" and c.get("severity_group") == "core"]
        inv_met = sum(1 for c in dc if c["met_expected"])
        fb = fault_block(df) if df else None
        domains[dom] = {
            "invariance_cases": len(dc), "invariance_pass_rate": _rate(inv_met, len(dc)),
            "core_fault_kill_rate": fb["kill_rate"] if fb else None,
            "core_fault_escapes": fb["escaped_h1_false_pass"] if fb else 0,
        }
    out["by_domain"] = domains
    out["escaped_faults"] = [
        {"id": c["id"], "category": c["category"], "severity_group": c.get("severity_group"), "description": c["description"], "score": c.get("composite_score"), "content_mismatch": (c.get("missing_count", 0) + c.get("extra_count", 0) + c.get("substitution_count", 0))}
        for c in faults if c.get("escaped")
    ]
    out["false_rejected_metamorphics"] = [
        {"id": c["id"], "description": c["description"], "hard_bin": c["hard_bin"], "soft_bin": c["soft_bin"], "missing": c.get("missing_count"), "subst": c.get("substitution_count")}
        for c in metas if not c["met_expected"]
    ]
    return out


# ---------------------------------------------------------------------------
# Baseline ledger (regression gating that separates known defects from new bugs)
# ---------------------------------------------------------------------------

def _snapshot_for_ledger(cases: list[dict[str, Any]], props: list[dict[str, Any]], adv: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "cases": {c["id"]: {"met_expected": c["met_expected"], "hard_bin": c["hard_bin"], "soft_bin": c["soft_bin"]} for c in cases},
        "properties": {p["property"]: {"trials": p["trials"], "min_passed": p["passed"]} for p in props},
        "adversarial": {a["id"]: a["passed_expected"] for a in adv},
    }


def build_baseline(full_report: dict[str, Any], smoke_report: dict[str, Any], smoke_ids: list[str]) -> dict[str, Any]:
    return {
        "schema": BASELINE_SCHEMA,
        "smoke_case_ids": list(smoke_ids),
        "smoke": _snapshot_for_ledger(smoke_report["cases"], smoke_report["fuzz_properties"], smoke_report["adversarial"]),
        "full_reference": _snapshot_for_ledger(full_report["cases"], full_report["fuzz_properties"], full_report["adversarial"]),
        "note": "baseline_met=True cases must never regress; baseline_met=False entries are known defects tracked as XFAIL (XPASS reported when fixed).",
    }


def compare_against_baseline(
    cases: list[dict[str, Any]],
    props: list[dict[str, Any]],
    adv: list[dict[str, Any]],
    baseline_slice: dict[str, Any],
    *,
    case_filter_ids: Optional[set[str]] = None,
) -> dict[str, Any]:
    reg_cases, xpass_cases, unchanged_known_fail = [], [], []
    for c in cases:
        if case_filter_ids is not None and c["id"] not in case_filter_ids:
            continue
        b = baseline_slice["cases"].get(c["id"])
        if b is None:
            # New cases without ledger entry are only regressions if they fail expectations.
            if not c["met_expected"]:
                reg_cases.append({"id": c["id"], "reason": "new failing case missing from baseline ledger"})
            continue
        if b["met_expected"] and not c["met_expected"]:
            reg_cases.append({"id": c["id"], "before": f"{b['hard_bin']}/{b['soft_bin']}", "now": f"{c['hard_bin']}/{c['soft_bin']}"})
        elif not b["met_expected"] and c["met_expected"]:
            xpass_cases.append(c["id"])
        elif not b["met_expected"] and not c["met_expected"]:
            unchanged_known_fail.append(c["id"])

    prop_reg, prop_impr = [], []
    for p in props:
        b = baseline_slice["properties"].get(p["property"])
        if not b:
            continue
        if p["passed"] < b["min_passed"]:
            prop_reg.append({"property": p["property"], "before_passed": b["min_passed"], "now_passed": p["passed"]})
        elif p["passed"] > b["min_passed"]:
            prop_impr.append({"property": p["property"], "before_passed": b["min_passed"], "now_passed": p["passed"]})

    adv_reg, adv_fix = [], []
    for a in adv:
        if a["id"] in baseline_slice["adversarial"]:
            before = baseline_slice["adversarial"][a["id"]]
            if before and not a["passed_expected"]:
                adv_reg.append(a["id"])
            elif (not before) and a["passed_expected"]:
                adv_fix.append(a["id"])

    return {
        "new_regressions": reg_cases + prop_reg + adv_reg,
        "regression_count": len(reg_cases) + len(prop_reg) + len(adv_reg),
        "xpass_fixed_known_failures": xpass_cases,
        "improved_properties": prop_impr,
        "fixed_adversarial": adv_fix,
        "known_failures_still_open": len(unchanged_known_fail),
    }


# ---------------------------------------------------------------------------
# HTML / Markdown summary reports for the benchmark
# ---------------------------------------------------------------------------

def render_benchmark_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        "# Verifier v2 高复杂度测试集基准报告",
        "",
        f"- 运行模式：`{report['mode']}`，引擎编译两遍，总耗时 {report['timing']['total_s']} 秒。",
        f"- 基线自一致性：{s['baselines']}",
        f"- 蜕变不变量通过率：{s['metamorphic']['met_expected']}/{s['metamorphic']['total']}（{s['metamorphic']['pass_rate']*100:.1f}%）",
        f"- 核心故障检出率（kill rate）：{s['faults']['core']['kill_rate']*100:.1f}%（漏检进 H1 假 PASS：{s['faults']['core']['escaped_h1_false_pass']}，验证器自身错误 H5：{s['faults']['core']['verifier_error_h5']}）",
        f"- 核心故障分 bin 精确率：{s['faults']['core']['bin_accuracy_rate']*100:.1f}%",
        f"- 细微语义探测漏检数：{s['faults']['subtle_probes']['escaped_h1_false_pass']}",
        "",
        "## 漏检（Escape 到 H1 假 PASS）的故障",
        "",
        "| case | 严重组 | 综合分 | 说明 |",
        "|---|---|---:|---|",
    ]
    for e in s["escaped_faults"]:
        lines.append(f"| `{e['id']}` | {e.get('severity_group')} | {e.get('score')} | {e.get('description')} |")
    lines += ["", "## 被误杀的蜕变关系（本应等价或内容不变）", "", "| case | 分 bin | 说明 |", "|---|---|---|"]
    for e in s["false_rejected_metamorphics"]:
        lines.append(f"| `{e['id']}` | {e.get('hard_bin')}/{e.get('soft_bin')} | miss={e.get('missing')} sub={e.get('subst')} · {e.get('description')} |")
    lines += ["", "## 属性/模糊测试属性通过率", "", "| property | 通过/总数 | 通过率 |", "|---|---:|---:|"]
    for p in report["fuzz_properties"]:
        lines.append(f"| `{p['property']}` | {p['passed']}/{p['trials']} | {p['pass_rate']*100:.1f}% |")
    lines += ["", "## 对抗单元测试（True=行为符合预期，False=复现缺陷）", ""]
    for a in report["adversarial"]:
        lines.append(f"- [{'x' if a['passed_expected'] else ' '}] `{a['id']}` ({a['category']})")
    lines.append("")
    return "\n".join(lines)


def render_benchmark_html(report: dict[str, Any]) -> str:
    s = report["summary"]
    css = "body{font-family:system-ui,sans-serif;margin:24px;color:#1f2328;line-height:1.5}h1{font-size:22px}h2{margin-top:24px;border-bottom:1px solid #ddd;padding-bottom:4px}table{border-collapse:collapse;width:100%;font-size:13px;margin:8px 0}th,td{border:1px solid #d0d7de;padding:5px 8px;text-align:left;vertical-align:top}th{background:#f6f8fa}.cards{display:flex;gap:12px;flex-wrap:wrap}.card{border:1px solid #d0d7de;border-radius:8px;padding:10px 16px;min-width:160px}.bad{color:#cf222e;font-weight:600}.ok{color:#1a7f37;font-weight:600}.warn{color:#9a6700;font-weight:600}"
    parts = [f"<!doctype html><html><head><meta charset='utf-8'><title>Verifier v2 Corpus Benchmark</title><style>{css}</style></head><body>",
             f"<h1>Verifier v2 高复杂度测试集报告</h1><p>mode={html.escape(report['mode'])} · 总耗时 {report['timing']['total_s']}s</p><div class='cards'>",
             f"<div class='card'>蜕变不变量通过率<br><b>{s['metamorphic']['met_expected']}/{s['metamorphic']['total']}</b> ({s['metamorphic']['pass_rate']*100:.1f}%)</div>",
             f"<div class='card'>核心故障检出率 kill<br><b>{s['faults']['core']['kill_rate']*100:.1f}%</b></div>",
             f"<div class='card'>核心漏检假 PASS<br><b class='bad'>{s['faults']['core']['escaped_h1_false_pass']}</b></div>",
             f"<div class='card'>软 bin 精确率<br><b>{s['faults']['core']['bin_accuracy_rate']*100:.1f}%</b></div></div>"]

    parts.append("<h2>漏检清单（缺陷变异后仍判 H1 良品 = 假 PASS）</h2><table><tr><th>Case</th><th>组别</th><th>分数</th><th>说明</th></tr>")
    for e in s["escaped_faults"]:
        parts.append(f"<tr><td>{html.escape(e['id'])}</td><td>{e.get('severity_group')}</td><td>{e.get('score')}</td><td>{html.escape(str(e.get('description')))}</td></tr>")
    parts.append("</table>")

    parts.append("<h2>蜕变误杀清单（等价变换被判不一致）</h2><table><tr><th>Case</th><th>软/硬 bin</th><th>说明</th></tr>")
    for e in s["false_rejected_metamorphics"]:
        parts.append(f"<tr><td>{html.escape(e['id'])}</td><td>{html.escape(e.get('hard_bin',''))}/{html.escape(e.get('soft_bin',''))}</td><td>{html.escape(str(e.get('description')))}</td></tr>")
    parts.append("</table>")

    parts.append("<h2>属性模糊测试结果</h2><table><tr><th>属性</th><th>通过/总</th><th>通过率</th><th>失败样例</th></tr>")
    for p in report["fuzz_properties"]:
        sample = html.escape(json.dumps(p["failure_samples"][:2], ensure_ascii=False)) if p["failure_samples"] else ""
        cls = "ok" if p["failed"] == 0 else ("warn" if p["pass_rate"] > 0.5 else "bad")
        parts.append(f"<tr><td>{html.escape(p['property'])}</td><td class='{cls}'>{p['passed']}/{p['trials']}</td><td>{p['pass_rate']*100:.1f}%</td><td><small>{sample[:500]}</small></td></tr>")
    parts.append("</table>")

    parts.append("<h2>对抗单元测试</h2><ul>")
    for a in report["adversarial"]:
        ok = a["passed_expected"]
        parts.append(f"<li><span class='{'ok' if ok else 'bad'}'>{'PASS' if ok else 'KNOWN DEFECT REPRODUCED'}</span> {html.escape(a['id'])} <small>{html.escape(json.dumps(a['detail'], ensure_ascii=False)[:250])}</small></li>")
    parts.append("</ul>")

    parts.append("<h2>按领域拆分</h2><table><tr><th>领域</th><th>不变量通过率</th><th>核心故障 kill 率</th><th>漏检数</th></tr>")
    for d, info in s["by_domain"].items():
        kr = f"{info['core_fault_kill_rate']*100:.1f}%" if info["core_fault_kill_rate"] is not None else "—"
        parts.append(f"<tr><td>{html.escape(d)}</td><td>{info['invariance_pass_rate']*100:.1f}%</td><td>{kr}</td><td>{info['core_fault_escapes']}</td></tr>")
    parts.append("</table></body></html>")
    return "".join(parts)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

SMOKE_TEMPLATE_IDS = [
    "cm_macro_alg", "amsmath_grids", "cjk_styles", "graphics_objects",
    "tables_rules", "prose_hyphenation", "dense_multipage",
]

SMOKE_METAMORPHIC_IDS = [
    "paginate_newpage",
    "delim_dollar_to_paren_ast",
    "macro_to_inline_ast",
    "left_right_equiv_parens",
    "disable_ligatures",
    "textwidth_narrower_prose",
]

SMOKE_FAULT_CATEGORIES = [
    "script_flatten", "symbol_substitution", "cjk_bold_lost", "math_alphabet_style_lost",
    "partial_image_loss", "image_content_swap", "vector_path_loss", "reading_order_swap",
    "large_stream_localization",
]


_SMOKE_FAULT_TEMPLATE_ALLOW = {
    "script_flatten": ("cm_macro_alg",),
    "symbol_substitution": ("cm_macro_alg",),
    "cjk_bold_lost": ("cjk_styles",),
    "math_alphabet_style_lost": ("cm_macro_alg",),
    "partial_image_loss": ("graphics_objects",),
    "image_content_swap": ("graphics_objects",),
    "vector_path_loss": ("graphics_objects",),
    "reading_order_swap": ("theorems_lists_styles",),
    "large_stream_localization": ("dense_multipage",),
}


def run_corpus_benchmark(
    *,
    mode: str = "full",
    cache_root: Optional[str | Path] = None,
    workers: int = 6,
    baseline: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    t0 = time.time()
    root = Path(cache_root) if cache_root is not None else default_cache_dir()

    if mode == "full":
        cases, harness_issues = run_compiled_suite(cache_root=root, workers=workers)
        stream_fuzz = run_stream_fuzz()
        ast_fuzz = run_ast_fuzz()
    elif mode == "smoke":
        def _smoke_inc(kind: str, cat: str, tpl: str, spec_id: str) -> bool:
            if kind == "baseline":
                if cat == "self_identity":
                    return tpl in ("cm_macro_alg", "graphics_objects", "cjk_styles")
                if cat == "ref_tex_self_ast":
                    return tpl in ("cm_macro_alg", "amsmath_grids")
                return tpl in ("cm_macro_alg", "graphics_objects") and cat == "independent_recompile"
            if kind == "metamorphic":
                return spec_id in set(SMOKE_METAMORPHIC_IDS)
            return cat in set(SMOKE_FAULT_CATEGORIES) and (
                # Pick at most 2 templates per category to keep smoke fast.
                tpl in _SMOKE_FAULT_TEMPLATE_ALLOW.get(cat, ())
            )
        cases, harness_issues = run_compiled_suite(cache_root=root, workers=workers, include_case=_smoke_inc)
        stream_fuzz = run_stream_fuzz(small_trials=30, large_trials=8, zipf_trials=8)
        ast_fuzz = run_ast_fuzz(trials=60)
    else:
        raise ValueError(f"unknown benchmark mode: {mode}")

    adv = run_adversarial_units()
    props = stream_fuzz["properties"] + ast_fuzz["properties"]
    suite_metrics = compute_suite_metrics(cases)
    durations = sorted(c.get("duration_s", 0.0) for c in cases)

    report: dict[str, Any] = {
        "schema": CORPUS_SCHEMA,
        "mode": mode,
        "cases": cases,
        "harness_issues": harness_issues,
        "fuzz_properties": props,
        "stream_invariants_all_passed": stream_fuzz["invariant_all_passed"],
        "adversarial": adv,
        "summary": suite_metrics,
        "timing": {
            "total_s": round(time.time() - t0, 2),
            "verify_cases_mean_s": round(sum(durations) / max(1, len(durations)), 3),
            "verify_cases_max_s": round(durations[-1] if durations else 0.0, 3),
            "case_count": len(cases),
        },
    }
    if baseline is not None:
        bslice = baseline["smoke" if mode == "smoke" else "full_reference"]
        report["baseline_check"] = compare_against_baseline(
            cases, props, adv, bslice,
            case_filter_ids={c["id"] for c in cases} if mode == "smoke" else None,
        )
    return report


def save_benchmark_outputs(
    report: dict[str, Any],
    *,
    json_path: Optional[str | Path] = None,
    html_path: Optional[str | Path] = None,
    md_path: Optional[str | Path] = None,
) -> dict[str, str]:
    written: dict[str, str] = {}
    if json_path:
        p = Path(json_path); p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        written["json"] = str(p.resolve())
    if html_path:
        p = Path(html_path); p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(render_benchmark_html(report), encoding="utf-8")
        written["html"] = str(p.resolve())
    if md_path:
        p = Path(md_path); p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(render_benchmark_markdown(report), encoding="utf-8")
        written["md"] = str(p.resolve())
    return written
