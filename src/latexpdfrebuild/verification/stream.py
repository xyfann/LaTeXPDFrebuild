"""Content/style stream comparison for verifier v2.

Content is compared as a reading-order token stream, so line breaks, page
breaks and page-count changes are invisible to the comparison.  Style is
checked separately on the aligned tokens (bold/italic/family/size tier), which
lets a rebuilt document use a different font family while still requiring the
same typographic distinctions.
"""

from __future__ import annotations

import difflib
from collections import Counter
from typing import Any

from .tokens import GlyphToken

_STYLE_FIELDS = ("weight", "slant", "family", "caps", "size_tier")

# Alignment thresholds.  difflib's autojunk heuristic silently drops all
# "popular" characters once a stream exceeds 200 elements, which destroyed
# localization on large uniform/low-entropy streams (a single edit reported
# thousands of replacements).  Instead we use exact difflib only on small
# sub-ranges and a linear prefix/suffix + anchored splitter for large ones.
_SMALL_ALIGN_BUDGET = 400_000  # na * nb product for exact SequenceMatcher
_ANCHOR_K = 12
_MAX_ANCHOR_DEPTH = 32


def _find_anchor(
    a: list[str], b: list[str], i1: int, i2: int, j1: int, j2: int,
) -> tuple[int, int, int] | None:
    """Find a shared k-gram between two large ranges (sampled, linear time).

    Same-offset matches are preferred so substitutions stay localized instead
    of being decomposed into insert+delete around a shifted anchor.
    """
    na, nb = i2 - i1, j2 - j1
    k = _ANCHOR_K
    if na < k or nb < k:
        return None

    def extend(ai: int, bj: int) -> tuple[int, int, int]:
        length = k
        while ai + length < i2 and bj + length < j2 and a[ai + length] == b[bj + length]:
            length += 1
        while ai > i1 and bj > j1 and a[ai - 1] == b[bj - 1]:
            ai -= 1
            bj -= 1
            length += 1
        return ai, bj, length

    # 1) Same-offset anchors (equal-length edits, substitutions).
    common = min(na, nb)
    stride_off = max(1, common // 4000)
    for pos in range(0, common - k + 1, stride_off):
        ai, bj = i1 + pos, j1 + pos
        ok = True
        for t in range(k):
            if a[ai + t] != b[bj + t]:
                ok = False
                break
        if ok:
            return extend(ai, bj)

    # 2) General sampled k-gram anchors (insertions/deletions shifting offset).
    stride_b = max(1, nb // 4000)
    stride_a = max(1, na // 4000)
    index: dict[tuple[str, ...], int] = {}
    for pos in range(j1, j2 - k + 1, stride_b):
        gram = tuple(b[pos:pos + k])
        index.setdefault(gram, pos)
    for pos in range(i1, i2 - k + 1, stride_a):
        gram = tuple(a[pos:pos + k])
        bpos = index.get(gram)
        if bpos is None:
            continue
        return extend(pos, bpos)
    return None


def _align_opcodes(a: list[str], b: list[str]) -> list[tuple[str, int, int, int, int]]:
    """Return difflib-style opcodes with exact localization and no autojunk."""
    if a == b:
        return [("equal", 0, len(a), 0, len(b))] if a else []
    out: list[tuple[str, int, int, int, int]] = []

    def emit(tag: str, i1: int, i2: int, j1: int, j2: int) -> None:
        if i1 == i2 and j1 == j2:
            return
        if out:
            pt, pi1, pi2, pj1, pj2 = out[-1]
            if pt == tag and pi2 == i1 and pj2 == j1:
                out[-1] = (tag, pi1, i2, pj1, j2)
                return
        out.append((tag, i1, i2, j1, j2))

    def align_middle(i1: int, i2: int, j1: int, j2: int, depth: int) -> None:
        na, nb = i2 - i1, j2 - j1
        if na == 0 and nb == 0:
            return
        if na == 0:
            emit("insert", i1, i1, j1, j2)
            return
        if nb == 0:
            emit("delete", i1, i2, j1, j1)
            return
        if na * nb <= _SMALL_ALIGN_BUDGET:
            sm = difflib.SequenceMatcher(None, a[i1:i2], b[j1:j2], autojunk=False)
            for tag, x1, x2, y1, y2 in sm.get_opcodes():
                emit(tag, i1 + x1, i1 + x2, j1 + y1, j1 + y2)
            return
        anchor = None if depth >= _MAX_ANCHOR_DEPTH else _find_anchor(a, b, i1, i2, j1, j2)
        if anchor is None:
            n = min(na, nb)
            emit("replace", i1, i1 + n, j1, j1 + n)
            if na > n:
                emit("delete", i1 + n, i2, j1 + n, j1 + n)
            if nb > n:
                emit("insert", i1 + n, i1 + n, j1 + n, j2)
            return
        ai, bj, length = anchor
        align_range(i1, ai, j1, bj, depth + 1)
        emit("equal", ai, ai + length, bj, bj + length)
        align_range(ai + length, i2, bj + length, j2, depth + 1)

    def align_range(i1: int, i2: int, j1: int, j2: int, depth: int) -> None:
        p1, q1 = i1, j1
        while p1 < i2 and q1 < j2 and a[p1] == b[q1]:
            p1 += 1
            q1 += 1
        if p1 > i1:
            emit("equal", i1, p1, j1, q1)
        p2, q2 = i2, j2
        while p2 > p1 and q2 > q1 and a[p2 - 1] == b[q2 - 1]:
            p2 -= 1
            q2 -= 1
        align_middle(p1, p2, q1, q2, depth)
        if p2 < i2:
            emit("equal", p2, i2, q2, j2)

    align_range(0, len(a), 0, len(b), 0)
    return out


def _tok_dict(t: GlyphToken) -> dict[str, Any]:
    return t.brief()


def _context(tokens: list[GlyphToken], idx: int, radius: int = 4) -> list[str]:
    lo = max(0, idx - radius)
    hi = min(len(tokens), idx + radius + 1)
    return [t.text for t in tokens[lo:hi]]


def _style_diff(a: GlyphToken, b: GlyphToken) -> list[str]:
    fields: list[str] = []
    if a.weight != b.weight:
        fields.append("weight")
    if a.slant != b.slant:
        fields.append("slant")
    if a.family != b.family:
        fields.append("family")
    if a.caps != b.caps:
        fields.append("caps")
    if a.tier != b.tier:
        fields.append("size_tier")
    return fields


def _prf(orig_n: int, reb_n: int, tp: int) -> dict[str, Any]:
    if orig_n == 0 and reb_n == 0:
        return {"f1": 1.0, "original": 0, "rebuilt": 0}
    denom = orig_n + reb_n
    f1 = 2.0 * tp / denom if denom else 0.0
    return {"f1": round(f1, 6), "original": orig_n, "rebuilt": reb_n}


def compare_streams(
    original: list[GlyphToken],
    rebuilt: list[GlyphToken],
    *,
    max_examples: int = 40,
) -> dict[str, Any]:
    """Compare two reading-order token streams.

    Returns a report with separate content and style sections.  ``content``
    ignores line/page breaks and font family names; ``style`` requires the
    same weight, slant, family class, small-caps flag and relative size tier
    on every aligned token.
    """
    oa = [t.text for t in original]
    ob = [t.text for t in rebuilt]
    same_multiset = Counter(oa) == Counter(ob)
    autojunk = False
    if oa == ob:
        opcodes = [("equal", 0, len(oa), 0, len(ob))]
    else:
        opcodes = _align_opcodes(oa, ob)

    missing: list[dict[str, Any]] = []
    extra: list[dict[str, Any]] = []
    substitutions: list[dict[str, Any]] = []
    style_mismatches: list[dict[str, Any]] = []
    spatial_mismatches: list[dict[str, Any]] = []
    spatial_by_role: dict[str, int] = {"sup": 0, "sub": 0, "script-base": 0}
    spatial_mismatch_tokens = 0
    style_by_field: dict[str, int] = {f: 0 for f in _STYLE_FIELDS}
    style_mismatch_tokens = 0
    space_mismatch_count = 0
    space_mismatches: list[dict[str, Any]] = []
    matched = 0
    first_divergence: dict[str, Any] | None = None
    bold_tp = bold_orig = bold_reb = 0
    italic_tp = italic_orig = italic_reb = 0
    equal_pairs: list[tuple[int, int]] = []

    def track_preservation(a: GlyphToken, b: GlyphToken) -> None:
        nonlocal bold_tp, bold_orig, bold_reb, italic_tp, italic_orig, italic_reb
        ab, bb = a.weight == "bold", b.weight == "bold"
        ai, bi = a.slant == "italic", b.slant == "italic"
        bold_orig += int(ab)
        bold_reb += int(bb)
        bold_tp += int(ab and bb)
        italic_orig += int(ai)
        italic_reb += int(bi)
        italic_tp += int(ai and bi)

    def note_first(idx: int, kind: str, **payload: Any) -> None:
        nonlocal first_divergence
        if first_divergence is None:
            first_divergence = {
                "index": idx,
                "kind": kind,
                "context": _context(original, idx),
                **payload,
            }

    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            for i, j in zip(range(i1, i2), range(j1, j2)):
                a, b = original[i], rebuilt[j]
                track_preservation(a, b)
                matched += 1
                equal_pairs.append((i, j))
                sa, sb = getattr(a, "space_state", -1), getattr(b, "space_state", -1)
                if sa in (0, 1) and sb in (0, 1) and sa != sb:
                    space_mismatch_count += 1
                    if len(space_mismatches) < max_examples:
                        space_mismatches.append({
                            "index": i, "page": a.page, "rebuilt_page": b.page,
                            "original_space": "space" if sa == 1 else "joined",
                            "rebuilt_space": "space" if sb == 1 else "joined",
                            "original": _tok_dict(a), "rebuilt": _tok_dict(b),
                        })
                fields = _style_diff(a, b)
                if fields:
                    style_mismatch_tokens += 1
                    for f in fields:
                        style_by_field[f] += 1
                    note_first(i, "style", original=_tok_dict(a), rebuilt=_tok_dict(b), fields=fields)
                    if len(style_mismatches) < max_examples:
                        style_mismatches.append({
                            "index": i,
                            "page": a.page,
                            "rebuilt_page": b.page,
                            "fields": fields,
                            "original": _tok_dict(a),
                            "rebuilt": _tok_dict(b),
                        })
            continue

        if tag == "replace":
            n = min(i2 - i1, j2 - j1)
            for k in range(n):
                i, j = i1 + k, j1 + k
                a, b = original[i], rebuilt[j]
                fields = _style_diff(a, b)
                note_first(i, "substitution", original=_tok_dict(a), rebuilt=_tok_dict(b), fields=fields)
                if len(substitutions) < max_examples:
                    substitutions.append({
                        "index": i,
                        "page": a.page,
                        "rebuilt_page": b.page,
                        "original": _tok_dict(a),
                        "rebuilt": _tok_dict(b),
                        "style_fields": fields,
                    })
                # A substituted token is a content failure; still record any
                # style difference on the pair for diagnostics.
                if fields:
                    style_mismatch_tokens += 1
                    for f in fields:
                        style_by_field[f] += 1
                if fields and len(style_mismatches) < max_examples:
                    style_mismatches.append({
                        "index": i,
                        "page": a.page,
                        "rebuilt_page": b.page,
                        "fields": fields,
                        "original": _tok_dict(a),
                        "rebuilt": _tok_dict(b),
                    })
            for i in range(i1 + n, i2):
                a = original[i]
                note_first(i, "missing", original=_tok_dict(a))
                if len(missing) < max_examples:
                    missing.append({"index": i, "page": a.page, "original": _tok_dict(a)})
            for j in range(j1 + n, j2):
                b = rebuilt[j]
                if first_divergence is None:
                    first_divergence = {
                        "index": i1,
                        "kind": "extra",
                        "rebuilt": _tok_dict(b),
                        "context": _context(rebuilt, j),
                    }
                if len(extra) < max_examples:
                    extra.append({"index": j, "page": b.page, "rebuilt": _tok_dict(b)})
            continue

        if tag == "delete":
            for i in range(i1, i2):
                a = original[i]
                note_first(i, "missing", original=_tok_dict(a))
                if len(missing) < max_examples:
                    missing.append({"index": i, "page": a.page, "original": _tok_dict(a)})
            continue

        if tag == "insert":
            for j in range(j1, j2):
                b = rebuilt[j]
                if first_divergence is None:
                    first_divergence = {
                        "index": i1,
                        "kind": "extra",
                        "rebuilt": _tok_dict(b),
                        "context": _context(rebuilt, j),
                    }
                if len(extra) < max_examples:
                    extra.append({"index": j, "page": b.page, "rebuilt": _tok_dict(b)})

    # Count full mismatch totals (examples above are capped).
    missing_count = 0
    extra_count = 0
    substitution_count = 0
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "delete":
            missing_count += i2 - i1
        elif tag == "insert":
            extra_count += j2 - j1
        elif tag == "replace":
            n = min(i2 - i1, j2 - j1)
            substitution_count += n
            missing_count += (i2 - i1) - n
            extra_count += (j2 - j1) - n

    total_orig = len(original)
    total_reb = len(rebuilt)
    content_passed = (
        missing_count == 0 and extra_count == 0
        and substitution_count == 0 and space_mismatch_count == 0
    )
    style_passed = content_passed and style_mismatch_tokens == 0

    # Script spatial comparison: compare continuous baseline offsets (em) on
    # (1) sequence-aligned script tokens, and (2) remaining unmatched script
    # tokens matched by their exact base text (handles scripts that move in
    # token order, such as sup->sub, without shifting unrelated scripts).
    def is_script(t: GlyphToken) -> bool:
        return t.tier in ("script", "scriptscript") and t.spatial_dy is not None

    checked_pairs: list[tuple[int, int]] = []
    for i, j in equal_pairs:
        if is_script(original[i]) and is_script(rebuilt[j]):
            checked_pairs.append((i, j))
    used_o = {i for i, _ in checked_pairs}
    used_r = {j for _, j in checked_pairs}
    reb_by_text: dict[str, list[int]] = {}
    for j, t in enumerate(rebuilt):
        if is_script(t) and j not in used_r:
            reb_by_text.setdefault(t.text, []).append(j)
    for i, a in enumerate(original):
        if is_script(a) and i not in used_o:
            bucket = reb_by_text.get(a.text)
            if bucket:
                j = bucket.pop(0)
                checked_pairs.append((i, j))

    script_pair_mismatches = 0
    role_mismatch_count = 0
    spatial_dy_diffs: list[float] = []
    for pair_i, (i, j) in enumerate(checked_pairs):
        a, b = original[i], rebuilt[j]
        if a.spatial_role != b.spatial_role:
            role_mismatch_count += 1
        diff = abs(float(a.spatial_dy) - float(b.spatial_dy))
        spatial_dy_diffs.append(diff)
        if diff > 0.22:
            script_pair_mismatches += 1
            role = a.spatial_role if a.spatial_role in spatial_by_role else b.spatial_role
            if role not in spatial_by_role:
                spatial_by_role[role] = 0
            spatial_by_role[role] += 1
            if len(spatial_mismatches) < max_examples:
                spatial_mismatches.append({
                    "pair_index": pair_i,
                    "page": a.page,
                    "rebuilt_page": b.page,
                    "original_role": a.spatial_role,
                    "rebuilt_role": b.spatial_role,
                    "dy_diff_em": round(diff, 4),
                    "original": _tok_dict(a),
                    "rebuilt": _tok_dict(b),
                })

    orig_rc: Counter = Counter((t.text, t.spatial_role) for t in original if t.tier in ("script", "scriptscript"))
    reb_rc: Counter = Counter((t.text, t.spatial_role) for t in rebuilt if t.tier in ("script", "scriptscript"))
    role_counter_equal = orig_rc == reb_rc
    role_counter_diff = sum((orig_rc - reb_rc).values()) + sum((reb_rc - orig_rc).values())
    spatial_passed = (
        script_pair_mismatches == 0
        and role_counter_equal
        and role_mismatch_count == 0
    )
    matched_ratio = (matched / max(total_orig, total_reb)) if max(total_orig, total_reb) else 1.0

    return {
        "content": {
            "passed": content_passed,
            "original_tokens": total_orig,
            "rebuilt_tokens": total_reb,
            "matched": matched,
            "matched_ratio": round(matched_ratio, 6),
            "missing_count": missing_count,
            "extra_count": extra_count,
            "substitution_count": substitution_count,
            "space_mismatch_count": space_mismatch_count,
            "space_mismatches": space_mismatches,
            "same_multiset": same_multiset,
            "alignment_autojunk": autojunk,
            "missing": missing,
            "extra": extra,
            "substitutions": substitutions,
            "first_divergence": first_divergence,
        },
        "style": {
            "passed": style_passed,
            "mismatch_count": style_mismatch_tokens,
            "by_field": style_by_field,
            "examples": style_mismatches,
            "preservation": {
                "bold": _prf(bold_orig, bold_reb, bold_tp),
                "italic": _prf(italic_orig, italic_reb, italic_tp),
            },
        },
        "spatial": {
            "passed": spatial_passed,
            "mismatch_count": script_pair_mismatches,
            "role_mismatch_count": role_mismatch_count,
            "script_tokens_compared": len(checked_pairs),
            "max_dy_diff_em": round(max(spatial_dy_diffs), 4) if spatial_dy_diffs else 0.0,
            "role_counter_equal": role_counter_equal,
            "role_counter_diff": role_counter_diff,
            "by_original_role": spatial_by_role,
            "examples": spatial_mismatches,
        },
    }
