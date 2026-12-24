"""Batch verification and ATE-style yield / Pareto analytics."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any, Optional

from .engine import verify_documents

BATCH_SCHEMA = "latexpdfrebuild.batch/1"


def summarize_batch(reports: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute first-pass yield, final yield, hard/soft bin counts and Pareto."""
    n = len(reports)
    first_hard: Counter = Counter()
    final_hard: Counter = Counter()
    primary_soft: Counter = Counter()
    soft_titles: dict[str, str] = {}
    all_soft_mentions: Counter = Counter()
    abort_count = 0

    for r in reports:
        b = r.get("binning", {})
        hb_final = b.get("hard_bin", "H5")
        final_hard[hb_final] += 1
        b_soft = b.get("soft_bin", "B99")
        primary_soft[b_soft] += 1
        soft_titles[b_soft] = b.get("title", b_soft)

        rt = r.get("retest") or {}
        fp = rt.get("first_pass") if rt.get("triggered") else None
        hb_first = fp["hard_bin"] if fp else hb_final
        first_hard[hb_first] += 1
        for code in b.get("all_bins", []):
            if b.get("hard_bin") != "H1":
                all_soft_mentions[code] += 1
        if hb_final == "H5":
            abort_count += 1

    # FPY: hard bin H1 on first pass. Final yield: H1 on final pass.
    fpy = first_hard.get("H1", 0) / n if n else 0.0
    fy = final_hard.get("H1", 0) / n if n else 0.0
    invalid_rate = abort_count / n if n else 0.0

    # Pareto over non-H1 primary soft bins (H5 excluded from DUT failure Pareto by
    # default, but reported separately via all_soft_mentions / invalid bin count).
    fail_counts = [
        (code, count) for code, count in primary_soft.items()
        if not code.startswith("B1") and code not in ("B90", "B91", "B99")
    ]
    fail_total = sum(c for _, c in fail_counts)
    fail_counts.sort(key=lambda x: (-x[1], x[0]))
    pareto: list[dict[str, Any]] = []
    cum = 0
    for code, count in fail_counts:
        cum += count
        pareto.append({
            "code": code,
            "title": soft_titles.get(code, code),
            "count": count,
            "share": round(count / fail_total, 4) if fail_total else 0.0,
            "cumulative_share": round(cum / fail_total, 4) if fail_total else 0.0,
        })

    scores = [r.get("scores", {}).get("composite", 0.0) for r in reports]
    return {
        "total": n,
        "first_pass_yield": round(fpy, 6),
        "final_yield": round(fy, 6),
        "first_pass_h1": first_hard.get("H1", 0),
        "final_h1": final_hard.get("H1", 0),
        "invalid_or_abort": abort_count,
        "invalid_or_abort_rate": round(invalid_rate, 6),
        "hard_bins_first_pass": dict(sorted(first_hard.items())),
        "hard_bins_final": dict(sorted(final_hard.items())),
        "soft_bins_primary": dict(sorted(primary_soft.items())),
        "soft_bins_all_mentions": dict(sorted(all_soft_mentions.items())),
        "failure_pareto": pareto,
        "mean_composite_score": round(sum(scores) / max(1, n), 2),
        "note": "H5 (input out of scope / verifier abort) is excluded from DUT failure Pareto.",
    }


def verify_batch(
    items: list[dict[str, Any]],
    *,
    profile: str = "ai_read",
    overrides: Optional[dict[str, Any]] = None,
    retest: bool = False,
    check_objects: bool = True,
) -> dict[str, Any]:
    """Run verifier v2 over a list of item dicts.

    Each item may contain: ``original`` (required), ``rebuilt``, ``tex``, ``md``,
    ``ref_tex``, ``name`` and optional ``engine``.  Errors are captured as
    verifier-abort bins rather than crashing the batch.
    """
    reports: list[dict[str, Any]] = []
    for idx, it in enumerate(items):
        try:
            r = verify_documents(
                it["original"], it.get("rebuilt"),
                tex_path=it.get("tex"), md_path=it.get("md"),
                ref_tex_path=it.get("ref_tex"),
                profile=profile, overrides=overrides,
                check_objects=check_objects, retest=retest,
                engine=it.get("engine"),
            )
        except Exception as exc:
            r = {
                "schema": "latexpdfrebuild.verify/2",
                "original": {"path": str(it.get("original"))},
                "binning": {"hard_bin": "H5", "soft_bin": "B99", "label": "H5/B99 验证器自身异常中止", "all_bins": ["B99"]},
                "scores": {"composite": 0.0},
                "summary": {"passed": False, "verdict": "abort", "bin": "B99"},
                "abort": f"batch wrapper: {type(exc).__name__}: {exc}",
            }
        r["item_index"] = idx
        r["item_name"] = it.get("name") or Path(str(it.get("original", idx))).stem
        reports.append(r)
    summary = summarize_batch(reports)
    return {
        "schema": BATCH_SCHEMA,
        "profile": profile,
        "summary": summary,
        "reports": reports,
    }
