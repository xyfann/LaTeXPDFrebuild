"""Deterministic property-based and fuzz tests for verifier v2 internals.

Uses standard-library ``random.Random`` with explicit seeds (no Hypothesis
dependency).  Returns structured property results instead of raising on the
first failure so benchmarks can report per-property pass rates and keep a
regression baseline.
"""

from __future__ import annotations

import random
import time
from collections import deque
from typing import Any

from .mathast import (
    MathParseError,
    ast_dice_similarity,
    extract_tex_math,
    parse_math,
)
from .stream import compare_streams
from .tokens import GlyphToken, make_token

_ALPHABET = ["a", "b", "c", "x", "y", "=", "+", "-", "1", "2", "(", ")", r"\alpha"]


def _mk_tok(txt: str, gid: int, *, font: str = "CMR12", size: float = 12.0, x: float = 0.0, y: float = 500.0) -> GlyphToken:
    t = make_token(
        page=1, gid=gid, raw=txt, font=font, size=size, x=x, y=y,
        body_size=12.0, w=6.0, h=size, page_height=800.0,
    )
    assert t is not None
    return t


def _levenshtein(a: list[str], b: list[str]) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(cur[-1] + 1, prev[j] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


class _PropertyRecorder:
    def __init__(self) -> None:
        self.stats: dict[str, dict[str, Any]] = {}

    def record(self, prop: str, ok: bool, detail: dict[str, Any], duration_s: float = 0.0) -> None:
        st = self.stats.setdefault(prop, {"trials": 0, "passed": 0, "failures": [], "durations_s": []})
        st["trials"] += 1
        st["passed"] += int(ok)
        st["durations_s"].append(round(duration_s, 5))
        if not ok and len(st["failures"]) < 8:
            st["failures"].append(detail)

    def summary(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for name, st in self.stats.items():
            ds = sorted(st["durations_s"])
            out.append({
                "property": name,
                "trials": st["trials"],
                "passed": st["passed"],
                "failed": st["trials"] - st["passed"],
                "pass_rate": round(st["passed"] / max(1, st["trials"]), 6),
                "failure_samples": st["failures"],
                "duration_ms_mean": round(1000.0 * sum(ds) / max(1, len(ds)), 3),
                "duration_ms_max": round(1000.0 * (ds[-1] if ds else 0.0), 3),
            })
        return sorted(out, key=lambda d: d["property"])


# ---------------------------------------------------------------------------
# Stream comparison fuzzing
# ---------------------------------------------------------------------------

_FONT_EQUIV = [
    ("CMBX12", "LMRoman10-Bold"),
    ("CMTI12", "LMRoman10-Italic"),
    ("CMR12", "LMRoman12-Regular"),
    ("CMMI12", "LMMathItalic12-Regular"),
]


def run_stream_fuzz(seed: int = 20261224, small_trials: int = 160, large_trials: int = 40, zipf_trials: int = 30) -> dict[str, Any]:
    rng = random.Random(seed)
    rec = _PropertyRecorder()

    def run_pair(a_txt: list[str], b_txt: list[str], prop: str, check: Any) -> None:
        t0 = time.perf_counter()
        try:
            a_tok = [_mk_tok(s, gid=i, x=(i % 40) * 7.0, y=700 - (i // 40) * 14.0) for i, s in enumerate(a_txt)]
            b_tok = [_mk_tok(s, gid=i + 100000, x=(i % 40) * 7.0, y=700 - (i // 40) * 14.0) for i, s in enumerate(b_txt)]
            r = compare_streams(a_tok, b_tok, max_examples=10)
            c = r["content"]
            schema_ok = (
                0 <= c["missing_count"] <= len(a_txt)
                and 0 <= c["extra_count"] <= len(b_txt)
                and c["matched"] <= min(len(a_txt), len(b_txt))
                and len(c["missing"]) <= 10 and len(c["extra"]) <= 10 and len(c["substitutions"]) <= 10
            )
            rec.record("stream_schema_and_example_caps", schema_ok, {"a_len": len(a_txt), "b_len": len(b_txt)}, time.perf_counter() - t0)
            eq_ok = (c["passed"] == (a_txt == b_txt))
            rec.record("stream_pass_iff_sequence_equal", eq_ok, {
                "a_len": len(a_txt), "b_len": len(b_txt), "reported_passed": c["passed"],
                "sub": c["substitution_count"], "miss": c["missing_count"], "extra": c["extra_count"],
            }, time.perf_counter() - t0)
            ok, detail = check(c)
            detail.update({"a_len": len(a_txt), "b_len": len(b_txt)})
            rec.record(prop, ok, detail, time.perf_counter() - t0)
        except Exception as exc:
            rec.record(prop, False, {"exception": f"{type(exc).__name__}: {exc}"})

    # Single-edit localization across small and >8000-token streams.
    for idx in range(small_trials + large_trials):
        is_large = idx >= small_trials
        n = rng.randint(20, 260) if not is_large else rng.randint(9500, 22000)
        base = [rng.choice(_ALPHABET) for _ in range(n)]
        pos = rng.randint(1, n - 2)
        mode = rng.choice(["sub", "del", "ins"])
        b = list(base)
        if mode == "sub":
            b[pos] = f"UNIQ_S_{idx}"  # unique token not present in base
        elif mode == "del":
            b.pop(pos)
        else:
            b.insert(pos, f"UNIQ_I_{idx}")

        def check_single(c: dict[str, Any], m=mode) -> tuple[bool, dict[str, Any]]:
            if m == "sub":
                ok = (c["substitution_count"] == 1 and c["missing_count"] == 0 and c["extra_count"] == 0)
            elif m == "del":
                ok = (c["missing_count"] == 1 and c["substitution_count"] == 0 and c["extra_count"] == 0)
            else:
                ok = (c["extra_count"] == 1 and c["missing_count"] == 0 and c["substitution_count"] == 0)
            return ok, {
                "mode": m, "expected_single_edit": True,
                "sub": c["substitution_count"], "miss": c["missing_count"], "extra": c["extra_count"],
                "matched": c["matched"], "autojunk": c["alignment_autojunk"],
            }

        run_pair(base, b, "stream_large_single_edit_exact" if is_large else "stream_small_single_edit_exact", check_single)

    # Multi-edit streams with exact Levenshtein ground truth (small N only).
    for idx in range(120):
        n = rng.randint(25, 140)
        base = [rng.choice(_ALPHABET) for _ in range(n)]
        b = list(base)
        k = rng.randint(1, 8)
        for _ in range(k):
            op = rng.choice(["sub", "del", "ins"])
            p = rng.randrange(len(b)) if b else 0
            if op == "sub" and b:
                b[p] = rng.choice(_ALPHABET)
            elif op == "del" and b:
                b.pop(p)
            else:
                b.insert(p, rng.choice(_ALPHABET))
        lev = _levenshtein(base, b)

        def check_lev(c: dict[str, Any], d=lev, a_n=len(base), b_n=len(b)) -> tuple[bool, dict[str, Any]]:
            # Unmatched mass on both sides compared to optimal Levenshtein distance.
            mass = (a_n - c["matched"]) + (b_n - c["matched"])
            ratio = mass / max(1, d)
            return mass <= max(6, 4 * d), {"true_levenshtein": d, "unmatched_mass": mass, "mass_over_lev": round(ratio, 3)}

        run_pair(base, b, "stream_alignment_mass_bounded_by_levenshtein", check_lev)

    # Zipf-weighted math-like stream (some frequent symbols, many rare anchors).
    zipf_vocab = [chr(ord("a") + (i % 26)) if i < 26 else f"s{i}" for i in range(60)] + ["=", "+", "1", "2"]
    zipf_weights = [1.0 / ((i % 10 + 1) ** 0.9) for i in range(len(zipf_vocab))]
    for idx in range(zipf_trials):
        n = rng.randint(9500, 18000)
        base = rng.choices(zipf_vocab, weights=zipf_weights, k=n)
        pos = rng.randint(2, n - 3)
        b = list(base)
        b[pos] = f"ZUNIQUE_{idx}"
        def check_zipf(c: dict[str, Any], ix=idx) -> tuple[bool, dict[str, Any]]:
            return (c["substitution_count"] == 1 and c["missing_count"] == 0 and c["extra_count"] == 0), {
                "sub": c["substitution_count"], "miss": c["missing_count"], "extra": c["extra_count"], "autojunk": c["alignment_autojunk"],
            }
        run_pair(base, b, "stream_zipf_math_large_single_edit_exact", check_zipf)

    # Font-family alias invariance property.    for idx in range(120):
        n = rng.randint(15, 120)
        fonts = [rng.choice(_FONT_EQUIV) for _ in range(n)]
        texts = [rng.choice(["A", "x", "R", "+", "2"]) for _ in range(n)]
        a_tok = [_mk_tok(tx, gid=i, font=f[0]) for i, (tx, f) in enumerate(zip(texts, fonts))]
        b_tok = [_mk_tok(tx, gid=i + 999, font=f[1], x=i * 11.0) for i, (tx, f) in enumerate(zip(texts, fonts))]
        t0 = time.perf_counter()
        r = compare_streams(a_tok, b_tok)
        rec.record(
            "stream_font_family_alias_invariance",
            bool(r["content"]["passed"] and r["style"]["mismatch_count"] == 0),
            {"content_passed": r["content"]["passed"], "style_mismatches": r["style"]["mismatch_count"], "by_field": r["style"]["by_field"]},
            time.perf_counter() - t0,
        )

    props = rec.summary()
    core_props = {"stream_pass_iff_sequence_equal", "stream_schema_and_example_caps"}
    return {
        "schema": "latexpdfrebuild.stream_fuzz/1",
        "seed": seed,
        "properties": props,
        "invariant_all_passed": all(p["failed"] == 0 for p in props if p["property"] in core_props),
    }


# ---------------------------------------------------------------------------
# LaTeX math AST fuzzing & canonical equivalence
# ---------------------------------------------------------------------------

_LETTERS = ["a", "b", "x", "y", "z", "p", "q"]
_REL_OPS = [r"\leq", r"\geq", r"\neq", r"="]


def _rand_simple_expr(rng: random.Random, depth: int = 0) -> str:
    if depth >= 2:
        return rng.choice(_LETTERS + ["1", "2", "n"])
    choice = rng.randrange(7)
    if choice == 0:
        return rf"\frac{{{_rand_simple_expr(rng, depth+1)}}}{{{_rand_simple_expr(rng, depth+1)}}}"
    if choice == 1:
        base = rng.choice(_LETTERS)
        return rf"{base}^{{{rng.choice(['1','2','3','n'])}}}"
    if choice == 2:
        base = rng.choice(_LETTERS)
        return rf"{base}_{{{rng.randint(1, 9)}}}"
    if choice == 3:
        return rf"\sqrt{{{_rand_simple_expr(rng, depth+1)}}}"
    if choice == 4:
        a, b = rng.choice(_LETTERS), rng.choice(_LETTERS)
        return rf"{a} {_rand_rel(rng)} {b}"
    if choice == 5:
        return rng.choice([r"\alpha", r"\beta", r"\gamma", r"x", "y"])
    return rng.choice(_LETTERS + ["1", "2"])


def _rand_rel(rng: random.Random) -> str:
    return rng.choice(_REL_OPS)


def _add_left_right(tex: str) -> str:
    return rf"\left({tex}\right)"


def _strip_spaces_tex(tex: str) -> str:
    return "".join(ch for ch in tex if not ch.isspace())


def run_ast_fuzz(seed: int = 20261225, trials: int = 240) -> dict[str, Any]:
    rng = random.Random(seed)
    rec = _PropertyRecorder()

    # 1) Random valid expressions generated by grammar must parse.
    generated: list[str] = []
    for _ in range(trials):
        tex = _rand_simple_expr(rng, 0)
        generated.append(tex)
        t0 = time.perf_counter()
        try:
            parse_math(tex)
            rec.record("ast_valid_grammar_expressions_parse", True, {}, time.perf_counter() - t0)
        except Exception as exc:
            rec.record("ast_valid_grammar_expressions_parse", False, {"tex": tex, "error": str(exc)}, time.perf_counter() - t0)

    # 2) Equivalence renderings: braces, whitespace, command aliases must canonicalise identically.
    for i in range(trials):
        inner = _rand_simple_expr(rng, 0)
        v1 = inner
        v2 = rf"{{{inner}}}"  # redundant outer braces
        v3 = "  " + inner + "\n"
        # Alias command equivalence.
        v_alias_a = "a \\le b"
        v_alias_b = "a \\leq b"
        t0 = time.perf_counter()
        try:
            ok = parse_math(v1) == parse_math(v2) == parse_math(v3) and parse_math(v_alias_a) == parse_math(v_alias_b)
            rec.record("ast_canonical_rendering_equivalence", ok, {"v1": v1, "v2": v2}, time.perf_counter() - t0)
        except Exception as exc:
            rec.record("ast_canonical_rendering_equivalence", False, {"tex": v1, "error": str(exc)}, time.perf_counter() - t0)

    # 3) Delimiter sizing wrappers: (x) vs \left(x\right) vs \bigl(x\bigr) for simple subexpr.
    for inner in [r"\frac{a}{b}", "x", r"x^{2}", r"\sum_{k=1}^{n} k"]:
        pairs = [
            (f"({inner})", rf"\left({inner}\right)"),
            (f"({inner})", rf"\bigl({inner}\bigr)"),
            (f"[{inner}]", rf"\left[{inner}\right]"),
        ]
        for a, b in pairs:
            t0 = time.perf_counter()
            try:
                ok = parse_math(a) == parse_math(b)
                rec.record("ast_delimiter_sizing_wrapper_equivalence", ok, {"a": a, "b": b}, time.perf_counter() - t0)
            except Exception as exc:
                rec.record("ast_delimiter_sizing_wrapper_equivalence", False, {"a": a, "b": b, "error": str(exc)}, time.perf_counter() - t0)

    # 4) array column specifications must not become cell content.
    for spec in ("c", "cc", "ccc", "ccl"):
        ncols = len(spec)
        r1 = " & ".join(f"a{i}" for i in range(1, ncols + 1))
        r2 = " & ".join(f"b{i}" for i in range(1, ncols + 1))
        tex = rf"\begin{{array}}{{{spec}}} {r1} \\ {r2} \end{{array}}"
        expected_cells = [[parse_math(f"a{i}") for i in range(1, ncols + 1)], [parse_math(f"b{i}") for i in range(1, ncols + 1)]]
        t0 = time.perf_counter()
        try:
            ast = parse_math(tex)
            rows = ast[2] if isinstance(ast, tuple) and len(ast) > 2 and ast[0] == "Grid" else []
            got_cells = [[c for c in r] for r in rows]
            ok = got_cells == expected_cells
            rec.record("ast_array_column_spec_not_a_cell", ok, {"tex": tex, "cell0": str(got_cells[0][0]) if got_cells and got_cells[0] else None, "expected0": str(expected_cells[0][0])}, time.perf_counter() - t0)
        except Exception as exc:
            rec.record("ast_array_column_spec_not_a_cell", False, {"tex": tex, "error": str(exc)}, time.perf_counter() - t0)

    # 5) Nested environments (block matrices / nested arrays).
    nested_cases = [
        r"\begin{array}{cc} \begin{pmatrix} a & b \\ c & d \end{pmatrix} & I \\ 0 & E \end{array}",
        r"\begin{pmatrix} \begin{pmatrix} a & b \\ c & d \end{pmatrix} & 0 \\ 0 & 1 \end{pmatrix}",
        r"\begin{array}{c} \begin{cases} x & x>0 \\ -x & x\le 0 \end{cases} \end{array}",
    ]
    for tex in nested_cases:
        t0 = time.perf_counter()
        try:
            ast = parse_math(tex)
            ok = isinstance(ast, tuple) and ast[0] == "Grid" and len(ast[2]) == 2
            rec.record("ast_nested_grid_environments_parse", ok, {"tex": tex, "ast_tag": ast[0] if isinstance(ast, tuple) else str(type(ast))}, time.perf_counter() - t0)
        except Exception as exc:
            rec.record("ast_nested_grid_environments_parse", False, {"tex": tex, "error": str(exc)}, time.perf_counter() - t0)

    # 6) Text spacing inside \text{...} is semantically meaningful.
    t0 = time.perf_counter()
    try:
        ok = parse_math(r"\text{for all}") != parse_math(r"\text{forall}")
        rec.record("ast_text_spaces_preserved", ok, {}, time.perf_counter() - t0)
    except Exception as exc:
        rec.record("ast_text_spaces_preserved", False, {"error": str(exc)}, time.perf_counter() - t0)

    # 7) Semantic mutations must not score maximal AST similarity.
    pairs = [
        (r"\frac{a}{b}", r"\frac{b}{a}"),
        ("x-y", "y-x"),
        ("x^{2}", "x_{2}"),
        ("a+b", "a-b"),
        (r"\begin{matrix} a & b \\ c & d \end{matrix}", r"\begin{matrix} a & c \\ b & d \end{matrix}"),
    ]
    for a, b in pairs:
        t0 = time.perf_counter()
        try:
            aa, bb = parse_math(a), parse_math(b)
            sim = ast_dice_similarity(aa, bb)
            ok = (aa != bb and sim < 1.0)
            rec.record("ast_similarity_distinguishes_semantic_permutations", ok, {"a": a, "b": b, "ast_equal": aa == bb, "similarity": sim}, time.perf_counter() - t0)
        except Exception as exc:
            rec.record("ast_similarity_distinguishes_semantic_permutations", False, {"a": a, "b": b, "error": str(exc)}, time.perf_counter() - t0)

    # 8) Formula extraction across $, \( \), \[ \], equation environment; ignore verbatim/code.
    extraction_cases = [
        (r"Text $a$ and \(b^2\) end.", 2),
        (r"\[ x+1 \] and $$\frac{1}{2}$$ and \begin{equation}y=z\end{equation}", 3),
        (r"\begin{verbatim} print($x$) \end{verbatim} Real $y$.", 1),
    ]
    for doc, expected_n in extraction_cases:
        t0 = time.perf_counter()
        try:
            got = len(extract_tex_math(doc))
            rec.record("ast_math_extractor_finds_expected_segments", got == expected_n, {"doc": doc, "expected": expected_n, "got": got}, time.perf_counter() - t0)
        except Exception as exc:
            rec.record("ast_math_extractor_finds_expected_segments", False, {"doc": doc, "error": str(exc)}, time.perf_counter() - t0)

    return {"schema": "latexpdfrebuild.ast_fuzz/1", "seed": seed, "properties": rec.summary()}


# ---------------------------------------------------------------------------
# Adversarial unit fixtures (Markdown / font / Unicode edge cases)
# ---------------------------------------------------------------------------

def run_adversarial_units() -> list[dict[str, Any]]:
    """Pure-Python adversarial checks; each item has id/expected/observed_ok/detail."""
    from .artifacts import audit_markdown, audit_tex
    from .tokens import canonical_text, _font_style
    from .profile import compare_inventory

    out: list[dict[str, Any]] = []

    def add(cid: str, category: str, ok: bool, detail: dict[str, Any]) -> None:
        out.append({"id": cid, "category": category, "passed_expected": bool(ok), "detail": detail})

    # Ligature character granularity vs separate letters.
    l1 = [_mk_tok("ﬁ", gid=1)]
    l2 = [_mk_tok("f", gid=2, x=0), _mk_tok("i", gid=3, x=5)]
    r = compare_streams(l1, l2)
    add("adv_ligature_vs_separate_letters", "unicode_granularity", r["content"]["passed"], {
        "observed_passed": r["content"]["passed"], "sub": r["content"]["substitution_count"],
    })

    # Superscript digit ² must not collapse to plain body '2'.
    t_sup = _mk_tok("²", gid=1)
    t_two = _mk_tok("2", gid=2)
    add("adv_unicode_superscript_not_plain_digit", "unicode_nfkc", t_sup.text != t_two.text or t_sup.tier != t_two.tier, {
        "canonical_2nd": canonical_text("²"), "canonical_2": canonical_text("2"), "tiers": (t_sup.tier, t_two.tier),
    })

    # SimHei black font vs SimSun body font.
    simhei = _font_style("SimHei", "")
    simsun = _font_style("SimSun", "")
    add("adv_simhei_distinguished_from_simsun", "font_style_cjk", simhei != simsun, {"simhei": simhei, "simsun": simsun})

    # Lose 1 of 2 images must fail object gate.
    inv_o = {"images": {"placements": 2, "area_pt2": 2000.0}, "drawings": {}, "links": 0}
    inv_r = {"images": {"placements": 1, "area_pt2": 1000.0}, "drawings": {}, "links": 0}
    ci = compare_inventory(inv_o, inv_r)
    add("adv_half_images_lost_fails_objects", "object_tolerance", not ci["images"]["passed"], {"images_passed": ci["images"]["passed"]})

    # Inline code dollars should not unbalance Markdown math.
    m1 = audit_markdown("Code `$x$` plus real $a+b$ math.")
    add("adv_md_inline_code_dollar_ignored", "md_parser", m1["syntax_ok"] and m1["math_delimiters"]["inline_segments"] == 1 and m1["structure"]["inline_math"] == 1, {"syntax_ok": m1["syntax_ok"], "segments": m1["math_delimiters"], "structure": m1["structure"]["inline_math"]})

    # Price dollars should not be treated as formula content.
    m2 = audit_markdown("Prices are $5 and $10 today.")
    add("adv_md_currency_dollars_not_math", "md_parser", m2["math_delimiters"]["inline_segments"] == 0, {
        "segments": m2["math_delimiters"]["inline_segments"],
    })

    # \\% (escaped newline command followed by comment) must strip comment.
    a_tex = audit_tex(r"\documentclass{article}\begin{document}" + "\n" + r"\newpage\\% comment { $ \begin{bogus}" + "\n" + r"\end{document}")
    add("adv_tex_escaped_backslash_then_comment", "tex_comment_strip", a_tex["syntax_ok"], {"syntax_ok": a_tex["syntax_ok"]})

    # Reading-order swap should prefer B42 rather than B41.
    from .binning import evaluate_bins
    A = [_mk_tok("ab"[0], gid=1), _mk_tok("ab"[1], gid=2), _mk_tok("c", gid=3)]
    # Pure rotation triggers SequenceMatcher insert/delete decomposition.
    s1 = "abcdefgh"
    s2 = "defghabc"
    A = [_mk_tok(ch, gid=i) for i, ch in enumerate(s1)]
    B = [_mk_tok(ch, gid=i + 100) for i, ch in enumerate(s2)]
    r_ord = compare_streams(A, B)
    b_ord = evaluate_bins({
        "content": r_ord["content"],
        "style": {"status": "pass", "mismatch_count": 0, "by_field": {}},
        "spatial": {"status": "pass", "passed": True},
        "objects": {"status": "pass", "passed": True},
        "summary": {"hard_gates_passed": False}, "_facts": {"not_run": []},
    })
    add("adv_pure_reorder_gets_reading_order_bin", "bin_priority", b_ord["soft_bin"] == "B42", {
        "got_bin": b_ord["soft_bin"], "miss": r_ord["content"]["missing_count"], "extra": r_ord["content"]["extra_count"], "same_multiset": r_ord["content"]["same_multiset"],
    })

    return out
