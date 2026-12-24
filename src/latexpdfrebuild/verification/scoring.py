"""Continuous multi-dimensional scoring for verifier v2 (0-100)."""

from __future__ import annotations

from typing import Any


def compute_scores(
    *,
    content: dict[str, Any],
    style: dict[str, Any],
    spatial: dict[str, Any],
    objects: dict[str, Any],
    layout_style: dict[str, Any] | None,
    artifacts: dict[str, Any],
    ref_formula: dict[str, Any] | None,
    script_token_count: int,
    weights: dict[str, float],
) -> dict[str, Any]:
    """Compute component scores and weighted composite.

    ``None`` components (e.g. `not_run`) are excluded and their weights are
    renormalised, and `weights_used` records the actual weights.
    """
    denom_tokens = max(1, max(content.get("original_tokens", 0), content.get("rebuilt_tokens", 0)))
    content_score = None
    if content.get("status") != "not_run":
        content_score = round(100.0 * content.get("matched", 0) / denom_tokens, 2)

    # Formula: spatial script placement accuracy + optional source AST similarity.
    sm = spatial.get("mismatch_count", 0)
    spatial_denom = max(1, spatial.get("script_tokens_compared", script_token_count), sm)
    spatial_acc = max(0.0, 1.0 - sm / spatial_denom) if spatial.get("status") != "not_run" else None
    formula_score = None
    # ``source_style_diff`` means the rendered PDF matched and only TeX source
    # spelling (macros, delimiters, parser gaps) differs; do not penalize the
    # formula score for that.
    ref_usable = ref_formula is not None and ref_formula.get("status") != "source_style_diff"
    if ref_usable and spatial_acc is not None:
        formula_score = round(100.0 * (0.35 * spatial_acc + 0.65 * ref_formula.get("mean_ast_similarity", 0.0)), 2)
    elif ref_usable:
        formula_score = round(100.0 * ref_formula.get("mean_ast_similarity", 0.0), 2)
    elif spatial_acc is not None:
        formula_score = round(100.0 * spatial_acc, 2)

    style_score = None
    if content.get("status") != "not_run":
        sm_style = style.get("mismatch_count", 0)
        style_score = round(100.0 * max(0.0, 1.0 - sm_style / max(1, content.get("matched", 1) + content.get("substitution_count", 0))), 2)

    objects_score = objects.get("score") if objects.get("status") != "not_run" else None
    layout_score = layout_style.get("score") if layout_style is not None else None

    artifact_score = None
    if artifacts.get("provided"):
        parts: list[float] = []
        ta = artifacts.get("tex")
        if ta is not None:
            noise = float(ta.get("layout", {}).get("per_1000_tokens", 0.0))
            compact = 1.0 / (1.0 + noise / 100.0)
            tex_s = 100.0 * (0.6 * (1.0 if ta.get("syntax_ok") else 0.0) + 0.4 * compact)
            parts.append(tex_s)
        ma = artifacts.get("md")
        if ma is not None:
            md_s = 100.0 * (
                0.5 * (1.0 if ma.get("syntax_ok") else 0.0)
                + 0.5 * (1.0 if ma.get("katex", {}).get("passed") else 0.0)
            )
            parts.append(md_s)
        if parts:
            artifact_score = round(sum(parts) / len(parts), 2)

    components = {
        "content": content_score,
        "formula": formula_score,
        "style": style_score,
        "objects": objects_score,
        "layout": layout_score,
        "artifacts": artifact_score,
    }
    active = {k: float(weights.get(k, 0.0)) for k, v in components.items() if v is not None}
    total_w = sum(active.values())
    if total_w > 0:
        composite = round(sum(components[k] * w for k, w in active.items()) / total_w, 2)
        weights_used = {k: round(w / total_w, 4) for k, w in active.items()}
    else:
        composite = 0.0
        weights_used = {}
    return {
        "composite": composite,
        "components": components,
        "weights_used": weights_used,
        "scale": "0-100; hard gates and ATE bins still decide disposition",
    }
