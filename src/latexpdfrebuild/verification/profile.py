"""Document object inventory and typographic style profile for verifier v2."""

from __future__ import annotations

import hashlib
from collections import Counter
from typing import Any

import pymupdf as fitz

from .tokens import GlyphToken, _rows_of_page


def _image_digest(doc, xref: int) -> str | None:
    try:
        info = doc.extract_image(xref)
        data = info.get("image") if info else None
        if data:
            return hashlib.sha1(data).hexdigest()[:16]
    except Exception:
        pass
    return None


def inventory_pdf(pdf_path: str) -> dict[str, Any]:
    """Count visible objects that the glyph/rule verifier cannot see.

    Images, curved/filled vector paths, straight rules and links are counted
    per document.  The verifier compares these totals so that a rebuilt PDF
    cannot silently drop a figure, TikZ picture or link.
    """
    inv: dict[str, Any] = {
        "pages": 0,
        "images": {"placements": 0, "unique": 0, "area_pt2": 0.0, "digests": []},
        "drawings": {"total": 0, "curved": 0, "filled": 0, "straight": 0, "area_pt2": 0.0},
        "links": 0,
        "annots": 0,
        "page_sizes": [],
    }
    try:
        with fitz.open(str(pdf_path)) as doc:
            inv["pages"] = doc.page_count
            seen_xrefs: set[int] = set()
            digests: list[str] = []
            for page in doc:
                inv["page_sizes"].append([round(page.rect.width, 2), round(page.rect.height, 2)])
                try:
                    for img in page.get_images(full=True):
                        xref = int(img[0])
                        inv["images"]["placements"] += 1
                        seen_xrefs.add(xref)
                        dg = _image_digest(doc, xref)
                        if dg and dg not in digests:
                            digests.append(dg)
                        try:
                            for rect in page.get_image_rects(xref):
                                inv["images"]["area_pt2"] += float(rect.width * rect.height)
                        except Exception:
                            pass
                except Exception:
                    pass
                try:
                    for d in page.get_drawings():
                        inv["drawings"]["total"] += 1
                        items = d.get("items", []) or []
                        if any(it and it[0] == "c" for it in items):
                            inv["drawings"]["curved"] += 1
                        if d.get("fill") is not None:
                            inv["drawings"]["filled"] += 1
                        if items and all(it and it[0] == "l" for it in items):
                            inv["drawings"]["straight"] += 1
                        rect = d.get("rect")
                        if rect is not None:
                            inv["drawings"]["area_pt2"] += float(rect.width * rect.height)
                except Exception:
                    pass
                try:
                    inv["links"] += len(page.get_links())
                except Exception:
                    pass
                try:
                    inv["annots"] += sum(1 for _ in (page.annots() or []))
                except Exception:
                    pass
            inv["images"]["unique"] = len(seen_xrefs)
            inv["images"]["digests"] = sorted(digests)
            inv["images"]["area_pt2"] = round(inv["images"]["area_pt2"], 2)
            inv["drawings"]["area_pt2"] = round(inv["drawings"]["area_pt2"], 2)
    except Exception as exc:
        inv["error"] = f"{type(exc).__name__}: {exc}"
    return inv


def _count_ok(a: int, b: int, *, min_abs: int = 2, rel: float = 0.25) -> bool:
    if a == 0 and b == 0:
        return True
    if (a == 0) != (b == 0):
        return False
    tol = max(min_abs, rel * max(a, b))
    return abs(a - b) <= tol


def compare_inventory(original: dict[str, Any], rebuilt: dict[str, Any]) -> dict[str, Any]:
    """Compare object inventories with reflow-tolerant count tolerances."""
    oi, ri = original.get("images", {}), rebuilt.get("images", {})
    od, rd = original.get("drawings", {}), rebuilt.get("drawings", {})

    img_o, img_r = int(oi.get("placements", 0)), int(ri.get("placements", 0))
    images_passed = _count_ok(img_o, img_r, min_abs=1, rel=0.2)
    # If both have images, area should be in the same ballpark (layout reflow
    # may scale figures slightly, but not make them disappear).
    area_o, area_r = float(oi.get("area_pt2", 0.0)), float(ri.get("area_pt2", 0.0))
    area_ok = True
    if img_o > 0 and img_r > 0 and area_o > 0:
        ratio = area_r / area_o
        area_ok = 0.35 <= ratio <= 2.5
    images_passed = images_passed and area_ok

    drawings_passed = _count_ok(int(od.get("total", 0)), int(rd.get("total", 0)))
    curved_passed = _count_ok(int(od.get("curved", 0)), int(rd.get("curved", 0)))
    filled_passed = _count_ok(int(od.get("filled", 0)), int(rd.get("filled", 0)))
    straight_passed = _count_ok(int(od.get("straight", 0)), int(rd.get("straight", 0)))
    links_passed = _count_ok(int(original.get("links", 0)), int(rebuilt.get("links", 0)), min_abs=1, rel=0.2)

    objects_passed = (
        images_passed and drawings_passed and curved_passed
        and filled_passed and straight_passed
    )

    def ratio_score(a: float, b: float) -> float:
        if a == 0 and b == 0:
            return 1.0
        if max(a, b) <= 0:
            return 0.0
        return min(a, b) / max(a, b)

    checks_map = {
        "images": images_passed,
        "drawings_total": drawings_passed,
        "drawings_curved": curved_passed,
        "drawings_filled": filled_passed,
        "drawings_straight": straight_passed,
    }
    object_scores = {
        "images": ratio_score(img_o, img_r),
        "drawings_total": ratio_score(od.get("total", 0), rd.get("total", 0)),
        "drawings_curved": ratio_score(od.get("curved", 0), rd.get("curved", 0)),
        "drawings_filled": ratio_score(od.get("filled", 0), rd.get("filled", 0)),
        "drawings_straight": ratio_score(od.get("straight", 0), rd.get("straight", 0)),
        "links": ratio_score(original.get("links", 0), rebuilt.get("links", 0)),
    }
    return {
        "passed": objects_passed,
        "score": round(100.0 * min(object_scores[k] for k in ("images", "drawings_total", "drawings_curved", "drawings_filled", "drawings_straight")), 2),
        "failures": [k for k, ok in checks_map.items() if not ok],
        "images": {
            "passed": images_passed,
            "ratio_score": round(object_scores["images"], 6),
            "original": {"placements": img_o, "unique": oi.get("unique", 0), "area_pt2": area_o},
            "rebuilt": {"placements": img_r, "unique": ri.get("unique", 0), "area_pt2": area_r},
            "area_ratio": round(area_r / area_o, 4) if area_o else None,
            "digests_original": oi.get("digests", []),
            "digests_rebuilt": ri.get("digests", []),
        },
        "drawings": {
            "passed": drawings_passed and curved_passed and filled_passed and straight_passed,
            "original": od,
            "rebuilt": rd,
            "checks": {
                "total": drawings_passed,
                "curved": curved_passed,
                "filled": filled_passed,
                "straight": straight_passed,
            },
        },
        "links": {
            "passed": links_passed,
            "original": int(original.get("links", 0)),
            "rebuilt": int(rebuilt.get("links", 0)),
        },
        "annots": {
            "original": int(original.get("annots", 0)),
            "rebuilt": int(rebuilt.get("annots", 0)),
        },
    }


def style_profile(tokens: list[GlyphToken]) -> dict[str, Any]:
    """Aggregate typographic style profile (for reporting and sanity checks)."""
    n = len(tokens)
    weights = Counter(t.weight for t in tokens)
    slants = Counter(t.slant for t in tokens)
    families = Counter(t.family for t in tokens)
    tiers = Counter(t.tier for t in tokens)
    sizes = Counter(round(t.size, 1) for t in tokens)
    body = sizes.most_common(1)[0][0] if sizes else 0.0

    def frac(c: int) -> float:
        return round(c / n, 4) if n else 0.0

    return {
        "tokens": n,
        "body_size": body,
        "weights": dict(weights),
        "weight_fractions": {k: frac(v) for k, v in weights.items()},
        "slants": dict(slants),
        "slant_fractions": {k: frac(v) for k, v in slants.items()},
        "families": dict(families),
        "family_fractions": {k: frac(v) for k, v in families.items()},
        "size_tiers": dict(tiers),
        "size_tier_fractions": {k: frac(v) for k, v in tiers.items()},
        "bold_tokens": weights.get("bold", 0),
        "italic_tokens": slants.get("italic", 0),
        "small_caps_tokens": sum(1 for t in tokens if t.caps),
    }


def _median(values: list[float], default: float = 0.0) -> float:
    if not values:
        return default
    s = sorted(values)
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else 0.5 * (s[mid - 1] + s[mid])


def layout_style_metrics(
    tokens: list[GlyphToken],
    page_widths: dict[int, float],
    page_heights: dict[int, float],
    body_size: float,
) -> dict[str, Any]:
    """Page-independent typographic metrics (pitch, margins, tier profile)."""
    by_page: dict[int, list[GlyphToken]] = {}
    for t in tokens:
        by_page.setdefault(t.page, []).append(t)
    pitches: list[float] = []
    left_ratios: list[float] = []
    right_ratios: list[float] = []
    for pg, toks in by_page.items():
        if not toks:
            continue
        w = page_widths.get(pg) or 0.0
        rows = _rows_of_page(toks, body_size)
        baselines = [sum(t.y for t in r) / len(r) for r in rows if r]
        for i in range(1, len(baselines)):
            diff = baselines[i - 1] - baselines[i]
            if diff > 0.3 * body_size:
                pitches.append(diff)
        if w > 0:
            left = min(t.x for t in toks)
            right = max(t.x + (t.w or t.size * 0.5) for t in toks)
            left_ratios.append(max(0.0, left / w))
            right_ratios.append(max(0.0, (w - right) / w))

    prof = style_profile(tokens)
    return {
        "body_size": body_size,
        "line_pitch_ratio": round(_median(pitches, 1.2 * body_size) / body_size, 4) if body_size else 1.2,
        "left_margin_ratio": round(_median(left_ratios, 0.1), 4),
        "right_margin_ratio": round(_median(right_ratios, 0.1), 4),
        "size_tier_fractions": prof["size_tier_fractions"],
        "weight_fractions": prof["weight_fractions"],
        "family_fractions": prof["family_fractions"],
    }


def _dist_l1(d1: dict[str, float], d2: dict[str, float]) -> float:
    keys = set(d1) | set(d2)
    return sum(abs(float(d1.get(k, 0.0)) - float(d2.get(k, 0.0))) for k in keys) / 2.0


def compare_layout_style(orig: dict[str, Any], rebuilt: dict[str, Any]) -> dict[str, Any]:
    """Compare page-independent layout/style features with reflow-tolerant bands."""
    pitch_o = float(orig.get("line_pitch_ratio", 1.2))
    pitch_r = float(rebuilt.get("line_pitch_ratio", 1.2))
    pitch_diff = abs(pitch_o - pitch_r)
    left_diff = abs(float(orig.get("left_margin_ratio", 0.1)) - float(rebuilt.get("left_margin_ratio", 0.1)))
    right_diff = abs(float(orig.get("right_margin_ratio", 0.1)) - float(rebuilt.get("right_margin_ratio", 0.1)))
    tier_tv = _dist_l1(orig.get("size_tier_fractions", {}), rebuilt.get("size_tier_fractions", {}))
    fam_tv = _dist_l1(orig.get("family_fractions", {}), rebuilt.get("family_fractions", {}))

    checks = {
        "line_pitch": pitch_diff <= 0.20,
        "left_margin": left_diff <= 0.06,
        "right_margin": right_diff <= 0.06,
        "size_tiers": tier_tv <= 0.18,
        "font_families": fam_tv <= 0.20,
    }
    # Continuous closeness score (0-100): each feature contributes closeness.
    c_pitch = max(0.0, 1.0 - pitch_diff / 0.5)
    c_left = max(0.0, 1.0 - left_diff / 0.15)
    c_right = max(0.0, 1.0 - right_diff / 0.15)
    c_tier = max(0.0, 1.0 - tier_tv / 0.5)
    c_fam = max(0.0, 1.0 - fam_tv / 0.5)
    score = round(100.0 * (0.25 * c_pitch + 0.15 * c_left + 0.15 * c_right + 0.25 * c_tier + 0.20 * c_fam), 2)
    return {
        "passed": all(checks.values()),
        "score": score,
        "checks": checks,
        "diffs": {
            "line_pitch_ratio": round(pitch_diff, 4),
            "left_margin_ratio": round(left_diff, 4),
            "right_margin_ratio": round(right_diff, 4),
            "size_tier_tv": round(tier_tv, 4),
            "family_tv": round(fam_tv, 4),
        },
        "original": orig,
        "rebuilt": rebuilt,
    }
