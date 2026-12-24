"""Document object inventory and typographic style profile for verifier v2."""

from __future__ import annotations

import hashlib
import math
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


def _image_signature(doc, xref: int) -> dict[str, Any] | None:
    """Perceptual signature for an embedded image (dHash + mean RGB).

    Exact byte digests break when a rebuilt PDF re-encodes or rescales an
    image, while solid-colour swaps have identical dHash.  Combining a 64-bit
    difference hash with mean RGB distinguishes both content swaps and
    recompression/resampling.
    """
    try:
        pix = fitz.Pixmap(doc, xref)
        if pix.colorspace is None:
            return None
        if pix.alpha:
            pix = fitz.Pixmap(pix, 0)
        if pix.colorspace.n not in (1, 3):
            pix = fitz.Pixmap(fitz.csRGB, pix)
        w, h, n = pix.width, pix.height, pix.n
        if w <= 0 or h <= 0:
            return None
        samples = pix.samples
        if samples is None or len(samples) < w * h * n:
            return None

        def pixel(ix: int, iy: int) -> tuple[int, int, int]:
            ix = min(max(ix, 0), w - 1)
            iy = min(max(iy, 0), h - 1)
            base = (iy * w + ix) * n
            if n == 1:
                v = samples[base]
                return v, v, v
            return samples[base], samples[base + 1], samples[base + 2]

        # Mean RGB over a bounded number of samples.
        step = max(1, math.isqrt(max(1, (w * h) // 4096)))
        sr = sg = sb = cnt = 0
        for iy in range(0, h, step):
            for ix in range(0, w, step):
                r, g, b = pixel(ix, iy)
                sr += r
                sg += g
                sb += b
                cnt += 1
        mean_rgb = [int(round(sr / cnt)), int(round(sg / cnt)), int(round(sb / cnt))]

        # 9x8 grayscale grid (3x3 neighbourhood average) -> 64-bit dHash.
        grid: list[list[int]] = []
        for row in range(8):
            cy = int((row + 0.5) * h / 8)
            line: list[int] = []
            for col in range(9):
                cx = int((col + 0.5) * w / 9)
                acc = 0
                k = 0
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        r, g, b = pixel(cx + dx, cy + dy)
                        acc += (r * 299 + g * 587 + b * 114) // 1000
                        k += 1
                line.append(acc // k)
            grid.append(line)
        dhash = 0
        bit = 0
        for row in range(8):
            for col in range(8):
                if grid[row][col] > grid[row][col + 1]:
                    dhash |= 1 << bit
                bit += 1
        return {
            "dhash": dhash,
            "rgb": mean_rgb,
            "width": int(w),
            "height": int(h),
        }
    except Exception:
        return None


def inventory_pdf(pdf_path: str) -> dict[str, Any]:
    """Inventory visible objects that the glyph/rule verifier cannot see.

    Images are recorded per placement with page bbox, exact digest and a
    perceptual signature so loss, duplication and same-size content swaps can
    be matched object by object.  Drawings, rules and links are counted per
    document (compared with strict non-loss semantics in ``compare_inventory``).
    """
    inv: dict[str, Any] = {
        "pages": 0,
        "images": {
            "placements": 0, "unique": 0, "area_pt2": 0.0, "digests": [],
            "items": [],
        },
        "drawings": {"total": 0, "curved": 0, "filled": 0, "straight": 0, "area_pt2": 0.0},
        "links": 0,
        "link_uris": [],
        "annots": 0,
        "page_sizes": [],
        "extraction_errors": [],
    }
    try:
        with fitz.open(str(pdf_path)) as doc:
            inv["pages"] = doc.page_count
            seen_xrefs: set[int] = set()
            digests: list[str] = []
            sig_cache: dict[int, dict[str, Any] | None] = {}
            digest_cache: dict[int, str | None] = {}
            for page in doc:
                inv["page_sizes"].append([round(page.rect.width, 2), round(page.rect.height, 2)])
                try:
                    infos = page.get_image_info(xrefs=True)
                except Exception as exc:
                    infos = []
                    inv["extraction_errors"].append({
                        "page": page.number + 1, "kind": "images", "error": f"{type(exc).__name__}: {exc}"[:200],
                    })
                for inf in infos:
                    try:
                        xref = int(inf.get("xref") or 0)
                        bbox = inf.get("bbox") or (0.0, 0.0, 0.0, 0.0)
                        rect = fitz.Rect(bbox)
                        if xref > 0:
                            seen_xrefs.add(xref)
                            if xref not in digest_cache:
                                digest_cache[xref] = _image_digest(doc, xref)
                            if xref not in sig_cache:
                                sig_cache[xref] = _image_signature(doc, xref)
                            dg = digest_cache[xref]
                        else:
                            raw_dg = bytes(inf.get("digest") or b"")
                            dg = hashlib.sha1(raw_dg).hexdigest()[:16] if raw_dg else None
                        if dg and dg not in digests:
                            digests.append(dg)
                        area = float(rect.width * rect.height)
                        inv["images"]["placements"] += 1
                        inv["images"]["area_pt2"] += area
                        item = {
                            "page": page.number + 1,
                            "xref": xref,
                            "bbox": [round(rect.x0, 2), round(rect.y0, 2), round(rect.x1, 2), round(rect.y1, 2)],
                            "area_pt2": round(area, 2),
                            "digest": dg,
                        }
                        sig = sig_cache.get(xref) if xref > 0 else None
                        if sig:
                            item.update({
                                "dhash": sig["dhash"], "rgb": sig["rgb"],
                                "width": sig["width"], "height": sig["height"],
                            })
                        inv["images"]["items"].append(item)
                    except Exception as exc:
                        inv["extraction_errors"].append({
                            "page": page.number + 1, "kind": "image_item", "error": f"{type(exc).__name__}: {exc}"[:200],
                        })
                        continue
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
                except Exception as exc:
                    inv["extraction_errors"].append({
                        "page": page.number + 1, "kind": "drawings", "error": f"{type(exc).__name__}: {exc}"[:200],
                    })
                try:
                    page_links = page.get_links() or []
                    inv["links"] += len(page_links)
                    for lk in page_links:
                        if lk.get("uri"):
                            inv["link_uris"].append(str(lk["uri"]))
                except Exception as exc:
                    inv["extraction_errors"].append({
                        "page": page.number + 1, "kind": "links", "error": f"{type(exc).__name__}: {exc}"[:200],
                    })
                try:
                    inv["annots"] += sum(1 for _ in (page.annots() or []))
                except Exception as exc:
                    inv["extraction_errors"].append({
                        "page": page.number + 1, "kind": "annots", "error": f"{type(exc).__name__}: {exc}"[:200],
                    })
            inv["images"]["unique"] = len(seen_xrefs)
            inv["images"]["digests"] = sorted(digests)
            inv["images"]["area_pt2"] = round(inv["images"]["area_pt2"], 2)
            inv["drawings"]["area_pt2"] = round(inv["drawings"]["area_pt2"], 2)
    except Exception as exc:
        inv["error"] = f"{type(exc).__name__}: {exc}"
        inv["extraction_errors"].append({"page": None, "kind": "document", "error": inv["error"]})
    return inv


def _image_pair_cost(o: dict[str, Any], r: dict[str, Any]) -> float | None:
    """Return a match cost for two image placements, or None if incompatible."""
    if o.get("digest") and r.get("digest") and o["digest"] == r["digest"]:
        return 0.0
    if "dhash" in o and "dhash" in r and o.get("rgb") and r.get("rgb"):
        hamming = bin(int(o["dhash"]) ^ int(r["dhash"])).count("1")
        color_diff = max(abs(int(a) - int(b)) for a, b in zip(o["rgb"], r["rgb"]))
        if hamming <= 16 and color_diff <= 40:
            return float(hamming) + color_diff / 8.0
        return None
    return None


def _match_images(
    o_items: list[dict[str, Any]],
    r_items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Greedy one-to-one matching of image placements by perceptual signature."""
    candidates: list[tuple[float, int, int]] = []
    for i, o in enumerate(o_items):
        for j, r in enumerate(r_items):
            cost = _image_pair_cost(o, r)
            if cost is not None:
                candidates.append((cost, i, j))
    candidates.sort(key=lambda t: (t[0], t[1], t[2]))
    used_o: set[int] = set()
    used_r: set[int] = set()
    pairs: list[dict[str, Any]] = []
    idx_pairs: list[tuple[int, int]] = []
    size_mismatches: list[dict[str, Any]] = []
    for cost, i, j in candidates:
        if i in used_o or j in used_r:
            continue
        used_o.add(i)
        used_r.add(j)
        idx_pairs.append((i, j))
        o, r = o_items[i], r_items[j]
        area_o, area_r = float(o.get("area_pt2", 0.0)), float(r.get("area_pt2", 0.0))
        ratio = (area_r / area_o) if area_o > 0 else None
        pair = {
            "cost": round(cost, 3),
            "original": o,
            "rebuilt": r,
            "area_ratio": round(ratio, 4) if ratio is not None else None,
        }
        pairs.append(pair)
        if ratio is not None and not (0.25 <= ratio <= 4.0):
            size_mismatches.append({
                "original_bbox": o.get("bbox"), "rebuilt_bbox": r.get("bbox"),
                "area_ratio": round(ratio, 4),
            })
    missing = [o for i, o in enumerate(o_items) if i not in used_o]
    extra = [r for j, r in enumerate(r_items) if j not in used_r]
    return {
        "matched": len(pairs),
        "pairs": pairs,
        "idx_pairs": idx_pairs,
        "missing": missing,
        "extra": extra,
        "size_mismatches": size_mismatches,
    }


def _img_reading_key(it: dict[str, Any]) -> tuple[int, int, float]:
    """Reading-order key for an image placement (page, vertical band, x0).

    Bands group images on the same visual row (height-normalised) so reflow
    that turns side-by-side into stacked (or vice versa) keeps their relative
    order, while swapping left/right or top/bottom order inverts it.
    """
    b = it.get("bbox") or [0.0, 0.0, 0.0, 0.0]
    h = max(8.0, float(b[3]) - float(b[1]))
    band = int(float(b[1]) // max(10.0, 0.5 * h))
    return (int(it.get("page") or 1), band, round(float(b[0]), 1))


def _no_loss(original: int, rebuilt: int) -> bool:
    """Near-zero loss: rebuilt must not contain fewer objects than original."""
    return rebuilt >= original


def compare_inventory(original: dict[str, Any], rebuilt: dict[str, Any]) -> dict[str, Any]:
    """Compare object inventories with near-zero loss and per-object matching.

    Reflow may move or slightly rescale objects, but it must not drop or
    silently replace them.  Images are matched one-to-one by perceptual
    signature; vector drawings, rules, links and annotations must not lose
    objects (splitting one path into several is allowed).
    """
    oi, ri = original.get("images", {}), rebuilt.get("images", {})
    od, rd = original.get("drawings", {}), rebuilt.get("drawings", {})

    img_o, img_r = int(oi.get("placements", 0)), int(ri.get("placements", 0))
    area_o, area_r = float(oi.get("area_pt2", 0.0)), float(ri.get("area_pt2", 0.0))
    o_items = oi.get("items") if isinstance(oi.get("items"), list) else None
    r_items = ri.get("items") if isinstance(ri.get("items"), list) else None

    per_object = o_items is not None and r_items is not None
    match_info: dict[str, Any] | None = None
    if per_object:
        assert o_items is not None and r_items is not None
        match_info = _match_images(o_items, r_items)
        images_passed = (
            match_info["matched"] == len(o_items) == len(r_items)
            and not match_info["missing"]
            and not match_info["extra"]
            and not match_info["size_mismatches"]
        )
        matched = match_info["matched"]
        denom = max(len(o_items), len(r_items))
        images_ratio = (matched / denom) if denom else 1.0
    else:
        # Synthetic inventories without placement details: strict count equality
        # (no 25% tolerance that would let a dropped image pass).
        images_passed = img_o == img_r
        area_ok = True
        if img_o > 0 and img_r > 0 and area_o > 0:
            ratio = area_r / area_o
            area_ok = 0.35 <= ratio <= 2.5
        images_passed = images_passed and area_ok
        images_ratio = 1.0 if (img_o == 0 and img_r == 0) else (min(img_o, img_r) / max(img_o, img_r) if max(img_o, img_r) else 0.0)

    drawings_passed = _no_loss(int(od.get("total", 0)), int(rd.get("total", 0)))
    curved_passed = _no_loss(int(od.get("curved", 0)), int(rd.get("curved", 0)))
    filled_passed = _no_loss(int(od.get("filled", 0)), int(rd.get("filled", 0)))
    straight_passed = _no_loss(int(od.get("straight", 0)), int(rd.get("straight", 0)))

    # Fail closed if object extraction itself failed on either PDF.
    extraction_error_items = list(original.get("extraction_errors") or []) + list(rebuilt.get("extraction_errors") or [])
    inventory_error = bool(extraction_error_items or original.get("error") or rebuilt.get("error"))

    # Relative order of distinct images must survive reflow (LaTeX floats of the
    # same class never reorder relative to each other). Swapping two figures or
    # moving a figure to the wrong side of another changes the image sequence.
    image_order_ok = True
    if per_object and match_info is not None and len(match_info["pairs"]) == len(o_items) == len(r_items) and o_items:
        idx_pairs = match_info.get("idx_pairs", [])
        o_sorted = sorted(idx_pairs, key=lambda ij: _img_reading_key(o_items[ij[0]]))
        r_sorted = sorted(idx_pairs, key=lambda ij: _img_reading_key(r_items[ij[1]]))
        seq_o = [o_items[i].get("digest") or f"__oid_{i}" for i, _ in o_sorted]
        seq_r = [o_items[i].get("digest") or f"__oid_{i}" for i, _ in r_sorted]
        image_order_ok = seq_o == seq_r

    links_o, links_r = int(original.get("links", 0)), int(rebuilt.get("links", 0))
    annots_o, annots_r = int(original.get("annots", 0)), int(rebuilt.get("annots", 0))
    link_url_missing: list[str] = []
    if isinstance(original.get("link_uris"), list) and isinstance(rebuilt.get("link_uris"), list):
        co, cr = Counter(original["link_uris"]), Counter(rebuilt["link_uris"])
        for uri, cnt in co.items():
            if cr.get(uri, 0) < cnt:
                link_url_missing.extend([uri] * (cnt - cr.get(uri, 0)))
    links_passed = _no_loss(links_o, links_r) and not link_url_missing
    annots_passed = _no_loss(annots_o, annots_r)
    images_passed = images_passed and image_order_ok

    objects_passed = (
        images_passed and drawings_passed and curved_passed
        and filled_passed and straight_passed
        and links_passed and annots_passed
        and not inventory_error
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
        "links": links_passed,
        "annots": annots_passed,
        "inventory_extraction_ok": not inventory_error,
    }
    object_scores = {
        "images": images_ratio,
        "drawings_total": ratio_score(od.get("total", 0), rd.get("total", 0)),
        "drawings_curved": ratio_score(od.get("curved", 0), rd.get("curved", 0)),
        "drawings_filled": ratio_score(od.get("filled", 0), rd.get("filled", 0)),
        "drawings_straight": ratio_score(od.get("straight", 0), rd.get("straight", 0)),
        "links": ratio_score(links_o, links_r),
        "annots": ratio_score(annots_o, annots_r),
    }
    images_block: dict[str, Any] = {
        "passed": images_passed,
        "ratio_score": round(object_scores["images"], 6),
        "per_object_matching": per_object,
        "original": {"placements": img_o, "unique": oi.get("unique", 0), "area_pt2": area_o},
        "rebuilt": {"placements": img_r, "unique": ri.get("unique", 0), "area_pt2": area_r},
        "area_ratio": round(area_r / area_o, 4) if area_o else None,
        "order_ok": image_order_ok,
        "digests_original": oi.get("digests", []),
        "digests_rebuilt": ri.get("digests", []),
    }
    if match_info is not None:
        images_block.update({
            "matched": match_info["matched"],
            "missing_count": len(match_info["missing"]),
            "extra_count": len(match_info["extra"]),
            "size_mismatch_count": len(match_info["size_mismatches"]),
            "missing_items": match_info["missing"][:10],
            "extra_items": match_info["extra"][:10],
            "size_mismatches": match_info["size_mismatches"][:10],
            "pairs": [
                {
                    "original": {"page": p["original"].get("page"), "bbox": p["original"].get("bbox"), "digest": p["original"].get("digest")},
                    "rebuilt": {"page": p["rebuilt"].get("page"), "bbox": p["rebuilt"].get("bbox"), "digest": p["rebuilt"].get("digest")},
                    "cost": p["cost"], "area_ratio": p["area_ratio"],
                }
                for p in match_info["pairs"][:20]
            ],
        })
    return {
        "passed": objects_passed,
        "score": round(100.0 * min(object_scores[k] for k in ("images", "drawings_total", "drawings_curved", "drawings_filled", "drawings_straight", "links", "annots")), 2),
        "failures": [k for k, ok in checks_map.items() if not ok],
        "images": images_block,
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
            "lost": {
                "total": max(0, int(od.get("total", 0)) - int(rd.get("total", 0))),
                "curved": max(0, int(od.get("curved", 0)) - int(rd.get("curved", 0))),
                "filled": max(0, int(od.get("filled", 0)) - int(rd.get("filled", 0))),
                "straight": max(0, int(od.get("straight", 0)) - int(rd.get("straight", 0))),
            },
        },
        "links": {
            "passed": links_passed,
            "original": links_o,
            "rebuilt": links_r,
            "lost": max(0, links_o - links_r),
            "url_missing": link_url_missing[:20],
        },
        "extraction_errors": extraction_error_items[:20],
        "annots": {
            "passed": annots_passed,
            "original": annots_o,
            "rebuilt": annots_r,
            "lost": max(0, annots_o - annots_r),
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
    right_row_ratios: list[float] = []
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
            left_ratios.append(max(0.0, left / w))
            # Right edge from per-row endpoints (median across all rows in the
            # document), not a per-page max: a short final page or a last line
            # ending early must not change the inferred right margin.
            for row in rows:
                if not row:
                    continue
                row_right = max(t.x + (t.w or t.size * 0.5) for t in row)
                right_row_ratios.append(max(0.0, (w - row_right) / w))

    prof = style_profile(tokens)
    return {
        "body_size": body_size,
        "line_pitch_ratio": round(_median(pitches, 1.2 * body_size) / body_size, 4) if body_size else 1.2,
        "left_margin_ratio": round(_median(left_ratios, 0.1), 4),
        "right_margin_ratio": round(_median(right_row_ratios, 0.1), 4),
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
