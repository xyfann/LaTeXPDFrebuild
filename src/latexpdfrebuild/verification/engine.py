"""Verifier v2 engine: content + style + formula + objects + layout + artifacts.

Flow (ATE-inspired):
  preflight -> [compile .tex] -> deterministic measurements -> continuous scores
  -> hard-gate check -> ATE hard/soft binning -> optional repair/retest pass.

Converter modules are not modified by this package.
"""

from __future__ import annotations

import tempfile
import time
from pathlib import Path
from typing import Any, Optional

import pymupdf as fitz

from .artifacts import audit_artifacts, estimate_tokens
from .binning import get_profile_config, evaluate_bins
from .compile import compile_tex_in_workdir
from .mathast import compare_tex_math_sources
from .profile import (
    compare_inventory,
    compare_layout_style,
    inventory_pdf,
    layout_style_metrics,
    style_profile,
)
from .repair import repair_markdown_file
from .scoring import compute_scores
from .stream import compare_streams
from .tokens import extract_stream

VERIFY_V2_SCHEMA = "latexpdfrebuild.verify/2"


def _count_ok(a: int, b: int, *, min_abs: int = 2, rel: float = 0.25) -> bool:
    if a == 0 and b == 0:
        return True
    if (a == 0) != (b == 0):
        return False
    return abs(a - b) <= max(min_abs, rel * max(a, b))


def _pdf_preflight(path: Optional[str | Path], *, is_original: bool, require_tex_source: bool = False) -> dict[str, Any]:
    if path is None:
        return {"ok": False, "error_code": "B90" if is_original else "B48", "error": "PDF path not provided"}
    p = Path(path)
    if not p.exists() or not p.is_file():
        return {"ok": False, "error_code": "B90" if is_original else "B48", "error": f"PDF not found: {p}"}
    try:
        with fitz.open(str(p)) as doc:
            if doc.needs_pass or doc.is_encrypted:
                return {"ok": False, "error_code": "B91" if is_original else "B48", "error": f"PDF encrypted: {p.name}"}
            if doc.page_count <= 0:
                return {"ok": False, "error_code": "B91" if is_original else "B48", "error": f"PDF has no pages: {p.name}"}
            md = dict(doc.metadata or {})
            producer = (md.get("producer") or "").lower()
            creator = (md.get("creator") or "").lower()
            marks = ("pdftex", "xetex", "luatex", "xdvipdfmx", "dvipdfmx", "dvips", "dvipdfm")
            looks_tex = any(m in producer for m in marks) or ("latex" in creator or "tex" in creator)
            if is_original and require_tex_source and not looks_tex:
                return {"ok": False, "error_code": "B90", "error": f"producer/creator not TeX: {producer!r}/{creator!r}"}
            return {
                "ok": True,
                "pages": doc.page_count,
                "producer": md.get("producer", ""),
                "creator": md.get("creator", ""),
                "looks_tex": looks_tex,
            }
    except Exception as exc:
        return {"ok": False, "error_code": "B91" if is_original else "B48", "error": f"{type(exc).__name__}: {exc}"}


def _not_run_comparison(reason: str):
    content = {
        "status": "not_run", "passed": False, "reason": reason,
        "original_tokens": 0, "rebuilt_tokens": 0, "matched": 0,
        "missing_count": 0, "extra_count": 0, "substitution_count": 0,
        "space_mismatch_count": 0, "space_mismatches": [],
        "same_multiset": False, "missing": [], "extra": [], "substitutions": [],
        "first_divergence": None,
    }
    style = {"status": "not_run", "passed": False, "reason": reason, "mismatch_count": 0, "by_field": {}, "examples": []}
    spatial = {
        "status": "not_run", "passed": False, "reason": reason,
        "mismatch_count": 0, "role_mismatch_count": 0, "script_tokens_compared": 0, "role_counter_equal": False, "examples": [],
    }
    objects = {"status": "not_run", "passed": False, "reason": reason, "score": None}
    return content, style, spatial, objects, None


def _verify_once(
    original: str | Path,
    rebuilt: Optional[str | Path],
    *,
    tex_path: Optional[str | Path] = None,
    md_path: Optional[str | Path] = None,
    ref_tex_path: Optional[str | Path] = None,
    profile: str = "ai_read",
    overrides: Optional[dict[str, Any]] = None,
    max_examples: int = 40,
    check_objects: bool = True,
    do_compile: bool = False,
    engine: Optional[str] = None,
    work_dir: Optional[str | Path] = None,
    require_tex_source: bool = False,
    _out_work_dir: Optional[Path] = None,
) -> dict[str, Any]:
    t0 = time.time()
    cfg = get_profile_config(profile, overrides)
    # Lazy work-dir allocation: plain PDF-to-PDF checks need no scratch dir at
    # all (previously leaked thousands of empty verify-v2-* dirs in Temp).
    if _out_work_dir is not None:
        work: Optional[Path] = Path(_out_work_dir)
    elif work_dir is not None:
        work = Path(work_dir)
    else:
        work = None

    facts: dict[str, Any] = {}
    not_run: list[str] = []
    abort: Optional[str] = None
    compile_info = None

    orig_pre = _pdf_preflight(original, is_original=True, require_tex_source=require_tex_source)
    facts["preflight"] = {}
    if not orig_pre["ok"]:
        facts["preflight"]["original_error_code"] = orig_pre["error_code"]
        facts["preflight"]["original_error"] = orig_pre["error"]

    rebuilt_path: Optional[Path] = Path(rebuilt) if rebuilt is not None else None
    if rebuilt_path is None and tex_path is not None:
        do_compile = True
    if do_compile:
        if tex_path is None:
            compile_info = {"compiled": False, "engine": engine, "error": "compile requested without tex_path"}
        else:
            compile_work = work if work is not None else Path(tempfile.mkdtemp(prefix="verify-v2-compile-"))
            compile_info = compile_tex_in_workdir(tex_path, compile_work, engine=engine)
        if compile_info.get("compiled"):
            rebuilt_path = Path(compile_info["pdf"])
        else:
            rebuilt_path = None
    facts["compile"] = compile_info

    reb_pre: dict[str, Any] = {"ok": False}
    if rebuilt_path is not None:
        reb_pre = _pdf_preflight(rebuilt_path, is_original=False)
    facts["preflight"]["rebuilt"] = reb_pre
    if rebuilt_path is not None and not reb_pre.get("ok"):
        facts["preflight"]["rebuilt_error_code"] = reb_pre["error_code"]
        facts["preflight"]["rebuilt_error"] = reb_pre["error"]

    can_compare_pdf = bool(orig_pre["ok"] and rebuilt_path is not None and reb_pre.get("ok"))
    orig_stream = reb_stream = None
    if can_compare_pdf:
        try:
            orig_stream = extract_stream(str(original))
            reb_stream = extract_stream(str(rebuilt_path))
            comp = compare_streams(orig_stream["tokens"], reb_stream["tokens"], max_examples=max_examples)
            content = comp["content"]
            content["status"] = "pass" if content["passed"] else "fail"
            style = comp["style"]
            style["status"] = "pass" if style["passed"] else "fail"
            style["profile"] = {
                "original": style_profile(orig_stream["tokens"]),
                "rebuilt": style_profile(reb_stream["tokens"]),
            }
            spatial = comp["spatial"]
            spatial["status"] = "pass" if spatial["passed"] else "fail"

            if check_objects:
                objects = compare_inventory(inventory_pdf(str(original)), inventory_pdf(str(rebuilt_path)))
                rules_o, rules_r = int(orig_stream["rule_count"]), int(reb_stream["rule_count"])
                # Near-zero loss: a rebuilt document must not lose rules
                # (fraction bars, table rules); extra rules from reflow are ok.
                rules_ok = rules_r >= rules_o
                objects["rules"] = {
                    "passed": rules_ok, "original": rules_o, "rebuilt": rules_r,
                    "lost": max(0, rules_o - rules_r),
                }
                objects["passed"] = bool(objects["passed"] and rules_ok)
                if not rules_ok:
                    objects.setdefault("failures", []).append("rules")
                objects["status"] = "pass" if objects["passed"] else "fail"
            else:
                objects = {"status": "not_run", "passed": True, "skipped": True, "score": None}
                not_run.append("objects")

            ls_o = layout_style_metrics(orig_stream["tokens"], orig_stream["page_widths"], orig_stream["page_heights"], orig_stream["body_size"])
            ls_r = layout_style_metrics(reb_stream["tokens"], reb_stream["page_widths"], reb_stream["page_heights"], reb_stream["body_size"])
            layout_style = compare_layout_style(ls_o, ls_r)
        except Exception as exc:
            abort = f"{type(exc).__name__}: {exc}"
            content, style, spatial, objects, layout_style = _not_run_comparison("verifier abort during PDF comparison")
    else:
        reason = "preflight or compile failed before PDF comparison"
        if not orig_pre["ok"]:
            reason = "original PDF preflight failed"
        elif rebuilt_path is None and compile_info is not None and not compile_info.get("compiled"):
            reason = "TeX compile failed before producing rebuilt PDF"
        elif rebuilt_path is not None and not reb_pre.get("ok"):
            reason = "rebuilt PDF preflight failed"
        content, style, spatial, objects, layout_style = _not_run_comparison(reason)
        not_run.extend(["content", "style", "spatial", "objects", "layout_style"])

    try:
        pdf_text_tokens = estimate_tokens("".join(t.text for t in orig_stream["tokens"]))["approx_tokens"] if orig_stream else None
        artifacts = audit_artifacts(tex_path, md_path, pdf_text_tokens=pdf_text_tokens)
        tex_audit = artifacts.get("tex")
        md_audit = artifacts.get("md")
        facts["tex_audit"] = tex_audit
        facts["md_audit"] = md_audit
    except Exception as exc:
        abort = abort or f"artifact audit error: {type(exc).__name__}: {exc}"
        artifacts = {"provided": False, "passed": False, "error": abort, "tokens": {}}
        tex_audit = md_audit = None

    ref_formula = None
    if ref_tex_path is not None:
        if tex_path is not None and Path(ref_tex_path).exists() and Path(tex_path).exists():
            try:
                o_tex = Path(ref_tex_path).read_text(encoding="utf-8", errors="replace")
                r_tex = Path(tex_path).read_text(encoding="utf-8", errors="replace")
                ref_formula = compare_tex_math_sources(o_tex, r_tex)
            except Exception as exc:
                abort = abort or f"ref formula comparison error: {type(exc).__name__}: {exc}"
        else:
            not_run.append("ref_formula")
    facts["ref_formula"] = ref_formula
    facts["layout_style"] = layout_style
    facts["not_run"] = not_run

    # Did the rendered PDF itself already match (content + style + objects)?
    # Source-level TeX AST differences are only hard failures when the rendered
    # output does not match; otherwise they are recorded as source_style_diff.
    pdf_core_matched = bool(
        abort is None
        and content.get("status") == "pass"
        and int(style.get("mismatch_count") or 0) == 0
        and bool(objects.get("passed", False))
        and (compile_info is None or bool(compile_info.get("compiled")))
    )
    if ref_formula is not None:
        ref_exact = bool(
            ref_formula.get("formula_count_match")
            and ref_formula.get("exact_formula_count") == ref_formula.get("original_formulas")
        )
        ref_formula["exact_match"] = ref_exact
        if ref_exact:
            ref_formula["status"] = "exact"
        elif pdf_core_matched:
            ref_formula["status"] = "source_style_diff"
            ref_formula["note"] = (
                "PDF content/style/objects matched; source-level AST difference "
                "is treated as a TeX spelling/macro/parser note, not a hard failure"
            )
        else:
            ref_formula["status"] = "mismatch"

    ref_formula_ok = ref_formula is None or ref_formula.get("status") in ("exact", "source_style_diff")
    warnings: list[str] = []
    if ref_formula is not None and ref_formula.get("status") == "source_style_diff":
        warnings.append("source_style_diff")

    spatial_hard_gate = bool(cfg.get("spatial_script_hard_gate", False))
    # Superscript/subscript role flips (sup<->sub) or unbalanced script roles
    # are mathematical errors and are hard gates in EVERY profile by default.
    spatial_role_hard_gate = bool(cfg.get("spatial_role_hard_gate", True))
    role_gate_ok = (
        spatial.get("status") != "not_run"
        and int(spatial.get("role_mismatch_count") or 0) == 0
        # Script multiset imbalance caused by plain missing/extra text is a
        # content defect (B41/B40), not a spatial-role defect; only enforce
        # role-counter balance when the text stream itself already matched.
        and (not content.get("passed") or bool(spatial.get("role_counter_equal", True)))
    )
    spatial_full_hard_ok = (
        not spatial_hard_gate
        or (spatial.get("status") != "not_run" and bool(spatial.get("passed")))
    )
    spatial_role_hard_ok = (not spatial_role_hard_gate) or role_gate_ok
    missing_artifact_paths = list(artifacts.get("missing_paths") or [])
    hard_gates_ok = (
        abort is None
        and content.get("status") != "not_run"
        and bool(content.get("passed"))
        and spatial_full_hard_ok
        and spatial_role_hard_ok
        and objects.get("status") != "not_run"
        and bool(objects.get("passed"))
        and style.get("mismatch_count", 0) == 0
        and ref_formula_ok
        and "ref_formula" not in not_run
        and not missing_artifact_paths
        and (compile_info is None or bool(compile_info.get("compiled")))
        and (tex_audit is None or bool(tex_audit.get("syntax_ok")))
        and (md_audit is None or bool(md_audit.get("passed")))
    )

    script_tokens = sum(1 for t in orig_stream["tokens"] if t.spatial_role in ("sup", "sub", "script-base")) if orig_stream else 0
    scores = compute_scores(
        content=content,
        style=style,
        spatial=spatial,
        objects=objects,
        layout_style=layout_style,
        artifacts=artifacts,
        ref_formula=ref_formula,
        script_token_count=script_tokens,
        weights=cfg.get("weights", {}),
    )

    dimensions = {
        "content": content.get("status"),
        "formula_spatial": spatial.get("status"),
        "style": style.get("status"),
        "objects": objects.get("status"),
        "layout_style": ("pass" if layout_style and layout_style.get("passed") else ("fail" if layout_style else "not_run")),
        "artifacts": (("pass" if artifacts.get("passed") else "fail") if artifacts.get("provided") else None),
        "compile": (("pass" if compile_info.get("compiled") else "fail") if compile_info else None),
    }
    formula_status = (
        "not_run" if (ref_formula is None and content.get("status") == "not_run")
        else "pass" if (
            (content.get("status") != "not_run" and content.get("passed"))
            and ref_formula_ok and spatial_full_hard_ok and spatial_role_hard_ok
        )
        else "fail"
    )
    spatial_warning = (
        spatial.get("status") != "not_run"
        and not spatial_hard_gate
        and not spatial.get("passed")
    )
    if spatial_warning and spatial_role_hard_ok:
        warnings.append("spatial_script_drift")

    report = {
        "schema": VERIFY_V2_SCHEMA,
        "model": "ATE-binning verifier v2: content+formula+style+objects+layout+artifacts",
        "profile": profile,
        "original": {"path": str(original), "preflight": orig_pre, "pages": orig_pre.get("pages")},
        "rebuilt": {"path": str(rebuilt_path) if rebuilt_path else (str(rebuilt) if rebuilt else None), "preflight": reb_pre},
        "compile": compile_info,
        "streams": {
            "original": ({"tokens": len(orig_stream["tokens"]), "marginal_tokens": orig_stream["marginal_tokens"], "empty_glyphs": orig_stream["empty_glyphs"], "rules": orig_stream["rule_count"], "body_size": orig_stream["body_size"]} if orig_stream else None),
            "rebuilt": ({"tokens": len(reb_stream["tokens"]), "marginal_tokens": reb_stream["marginal_tokens"], "empty_glyphs": reb_stream["empty_glyphs"], "rules": reb_stream["rule_count"], "body_size": reb_stream["body_size"]} if reb_stream else None),
        },
        "content": content,
        "style": style,
        "spatial": spatial,
        "formula": {
            "status": formula_status,
            "ref_tex": ref_formula,
            "pdf_core_matched": pdf_core_matched,
            "spatial_mismatches": spatial.get("mismatch_count"),
            "spatial_hard_gate": spatial_hard_gate,
        },
        "objects": objects,
        "layout_style": layout_style,
        "artifacts": artifacts,
        "scores": scores,
        "abort": abort,
        "summary": {
            "hard_gates_passed": hard_gates_ok,
            "dimensions": dimensions,
            "not_run": list(not_run),
            "warnings": warnings,
            "source_style_diff": ("source_style_diff" in warnings),
            "spatial_script_warning": spatial_warning,
            "spatial_script_gate": spatial_hard_gate,
            "spatial_role_script_gate": spatial_role_hard_gate,
        },
        "_facts": facts,
    }

    binning = evaluate_bins(report, profile=profile, overrides=overrides)
    report["binning"] = binning
    report["bin"] = binning
    hb = binning["hard_bin"]
    # A pass requires BOTH all hard gates and a non-failing ATE bin; a failing
    # soft bin can never be overridden into H1 (see binning.evaluate_bins).
    report["summary"]["passed"] = bool(hb == "H1" and hard_gates_ok)
    report["summary"]["bin"] = binning["label"]
    report["summary"]["disposition"] = binning["disposition"]
    report["summary"]["verdict"] = {
        "H1": "pass", "H2": "conditional", "H3": "retest", "H4": "reject", "H5": "abort",
    }.get(hb, "unknown")
    report["timing_seconds"] = round(time.time() - t0, 3)
    report.pop("_facts", None)
    return report


def verify_documents(
    original: str | Path,
    rebuilt: Optional[str | Path] = None,
    *,
    tex_path: Optional[str | Path] = None,
    md_path: Optional[str | Path] = None,
    ref_tex_path: Optional[str | Path] = None,
    profile: str = "ai_read",
    overrides: Optional[dict[str, Any]] = None,
    max_examples: int = 40,
    check_objects: bool = True,
    do_compile: bool = False,
    engine: Optional[str] = None,
    work_dir: Optional[str | Path] = None,
    require_tex_source: bool = False,
    retest: bool = False,
) -> dict[str, Any]:
    """Public verifier entry point (see docs/VERIFIER.md and docs/BINNING.md)."""
    first = _verify_once(
        original, rebuilt, tex_path=tex_path, md_path=md_path, ref_tex_path=ref_tex_path,
        profile=profile, overrides=overrides, max_examples=max_examples,
        check_objects=check_objects, do_compile=do_compile, engine=engine,
        work_dir=work_dir, require_tex_source=require_tex_source,
    )

    use_retest = bool(
        retest
        and md_path is not None
        and ("B30" in (first.get("binning", {}).get("all_bins", [])))
    )
    if not use_retest:
        first["retest"] = {"triggered": False, "eligible": False}
        return first

    out_base = Path(work_dir) if work_dir is not None else Path(tempfile.mkdtemp(prefix="verify-v2-retest-"))
    repair_info = repair_markdown_file(md_path, out_base)
    repaired_md = repair_info["repaired_path"]
    final = _verify_once(
        original, rebuilt, tex_path=tex_path, md_path=repaired_md, ref_tex_path=ref_tex_path,
        profile=profile, overrides=overrides, max_examples=max_examples,
        check_objects=check_objects, do_compile=do_compile, engine=engine,
        work_dir=work_dir, require_tex_source=require_tex_source,
    )
    resolved_bins = sorted(set(first["binning"]["all_bins"]) - set(final["binning"]["all_bins"]))
    final["retest"] = {
        "triggered": True,
        "first_pass": {"hard_bin": first["binning"]["hard_bin"], "soft_bin": first["binning"]["soft_bin"], "label": first["binning"]["label"], "passed": first["summary"]["passed"]},
        "final_pass": {"hard_bin": final["binning"]["hard_bin"], "soft_bin": final["binning"]["soft_bin"], "label": final["binning"]["label"], "passed": final["summary"]["passed"]},
        "improved_pass": final["summary"]["passed"] and not first["summary"]["passed"],
        "resolved_bins": resolved_bins,
        "repair": repair_info,
    }
    return final
