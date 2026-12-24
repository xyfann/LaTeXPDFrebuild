"""Lightweight deterministic LaTeX math parser for formula structure checks.

Parses groups, scripts, fractions, square roots, matrices/environments and
style wrappers into a canonical tuple AST so formula structure (not pixel
position) can be compared without extra dependencies.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Optional


class MathParseError(ValueError):
    pass


_TOKEN_RE = re.compile(
    r"\\begin\s*\{[^{}]+\}|\\end\s*\{[^{}]+\}|\\[a-zA-Z@]+\s*|\\.|[^\s]",
    re.DOTALL,
)

_CMD_ALIASES = {
    r"\le": r"\leq",
    r"\ge": r"\geq",
    r"\ne": r"\neq",
    r"\to": r"\rightarrow",
    r"\gets": r"\leftarrow",
    r"\iff": r"\Leftrightarrow",
    r"\implies": r"\Rightarrow",
    r"\land": r"\wedge",
    r"\lor": r"\vee",
}

_STYLE_CMDS = {
    r"\mathrm", r"\text", r"\mathbf", r"\textbf", r"\mathit", r"\textit",
    r"\mathcal", r"\mathbb", r"\mathfrak", r"\operatorname",
}
_IGNORED_META_RE = re.compile(r"\\(?:label|nonumber|notag)\s*(?:\{[^{}]*\})?")


def tokenize(tex: str) -> list[str]:
    out: list[str] = []
    for t in _TOKEN_RE.findall(tex or ""):
        t = t.rstrip()
        if not t:
            continue
        out.append(t)
    return out


def _clean_tex(tex: str) -> str:
    s = _IGNORED_META_RE.sub("", tex or "")
    # \left / \right only adjust delimiter sizing; canonical structure ignores them.
    s = re.sub(r"\\left(?![A-Za-z])", "", s)
    s = re.sub(r"\\right(?![A-Za-z])", "", s)
    s = re.sub(r"\\mapstochar\s*\\to(?![A-Za-z])", r"\\mapsto", s)
    s = re.sub(r"\\not\s*=", r"\\neq", s)
    return s


def _collapse(items: list[Any]) -> Any:
    flat: list[Any] = []
    for it in items:
        if isinstance(it, tuple) and it and it[0] == "Seq":
            flat.extend(it[1])
        else:
            flat.append(it)
    if len(flat) == 1:
        return flat[0]
    return ("Seq", tuple(flat))


class _Parser:
    def __init__(self, tokens: list[str]):
        self.toks = tokens
        self.pos = 0

    def peek(self) -> Optional[str]:
        return self.toks[self.pos] if self.pos < len(self.toks) else None

    def next(self) -> str:
        t = self.peek()
        if t is None:
            raise MathParseError("unexpected end of math")
        self.pos += 1
        return t

    def expect(self, tok: str) -> None:
        got = self.next()
        if got != tok:
            raise MathParseError(f"expected {tok!r}, got {got!r}")

    def parse_seq(self, stops: tuple[str, ...] = ()) -> Any:
        items: list[Any] = []
        while True:
            t = self.peek()
            if t is None:
                if "}" in stops:
                    raise MathParseError("unclosed group {")
                break
            if stops and t in stops:
                break
            if t.startswith(r"\end"):
                raise MathParseError(f"unexpected {t}")
            if t in ("&", r"\\"):
                raise MathParseError(f"unexpected separator {t!r}")

            node = self.parse_atom()
            sup = None
            sub = None
            while self.peek() in ("^", "_"):
                kind = self.next()
                arg = self.parse_argument()
                if kind == "^":
                    sup = arg if sup is None else _collapse([sup, arg])
                else:
                    sub = arg if sub is None else _collapse([sub, arg])
            if sup is not None or sub is not None:
                items.append(("Script", node, sup, sub))
            else:
                items.append(node)
        return _collapse(items)

    def parse_argument(self) -> Any:
        t = self.peek()
        if t is None:
            raise MathParseError("missing argument")
        if t == "{":
            self.next()
            inner = self.parse_seq(("}",))
            self.expect("}")
            return inner
        return self.parse_atom()

    def parse_atom(self) -> Any:
        t = self.next()
        if t == "{":
            inner = self.parse_seq(("}",))
            self.expect("}")
            return inner
        if t in ("}", "^", "_", "&", r"\\"):
            raise MathParseError(f"unexpected token {t!r}")
        if t in (r"\frac", r"\dfrac", r"\tfrac"):
            return ("Frac", self.parse_argument(), self.parse_argument())
        if t == r"\sqrt":
            idx = None
            if self.peek() == "[":
                self.next()
                chars: list[str] = []
                while self.peek() is not None and self.peek() != "]":
                    chars.append(self.next())
                self.expect("]")
                idx = _parse_tokens("".join(chars))
            return ("Sqrt", idx, self.parse_argument())
        if t in _STYLE_CMDS:
            return ("Style", _CMD_ALIASES.get(t, t), self.parse_argument())
        if t.startswith(r"\begin"):
            m = re.match(r"\\begin\s*\{([^{}]+)\}", t)
            name = (m.group(1) if m else "env").strip()
            return self.parse_environment(name)
        if t.startswith("\\"):
            cmd = t.rstrip("\\") if t.endswith("\\") and len(t) > 2 and t[1:-1].isalpha() else t
            cmd = _CMD_ALIASES.get(cmd, cmd)
            return ("Cmd", cmd)
        return ("Char", t)

    def parse_environment(self, name: str) -> Any:
        body: list[str] = []
        depth = 0
        closed = False
        while self.peek() is not None:
            t = self.peek()
            if t.startswith(r"\begin"):
                depth += 1
            elif t.startswith(r"\end"):
                m = re.match(r"\\end\s*\{([^{}]+)\}", t)
                ename = m.group(1).strip() if m else ""
                if depth == 0:
                    self.next()
                    if ename != name:
                        raise MathParseError(f"expected end of {name}, got {ename}")
                    closed = True
                    break
                depth -= 1
            body.append(self.next())
        if not closed:
            raise MathParseError(f"unclosed environment {name}")

        rows_tokens: list[list[list[str]]] = [[]]
        cell: list[str] = []
        braces = 0
        for t in body:
            if t == "{":
                braces += 1
            elif t == "}":
                braces -= 1
            if braces == 0 and t == "&":
                rows_tokens[-1].append(cell)
                cell = []
                continue
            if braces == 0 and t == r"\\":
                rows_tokens[-1].append(cell)
                rows_tokens.append([])
                cell = []
                continue
            cell.append(t)
        rows_tokens[-1].append(cell)
        if len(rows_tokens) > 1 and all(len(c) == 0 for c in rows_tokens[-1]):
            rows_tokens.pop()
        rows: list[tuple[Any, ...]] = []
        for r in rows_tokens:
            rows.append(tuple(_parse_tokens("".join(c)) for c in r))

        is_grid = any(len(r) > 1 for r in rows) or name in (
            "matrix", "pmatrix", "bmatrix", "vmatrix", "Vmatrix", "smallmatrix",
            "array", "tabular", "cases", "align", "align*", "CD",
        )
        if is_grid:
            return ("Grid", name, tuple(rows))
        return ("Env", name, _collapse([c for r in rows for c in r]))


def _parse_tokens(s: str) -> Any:
    p = _Parser(tokenize(_clean_tex(s)))
    res = p.parse_seq(())
    if p.peek() is not None:
        raise MathParseError(f"unexpected trailing token {p.peek()!r}")
    return res


def parse_math(tex: str) -> Any:
    """Parse a LaTeX math string into a canonical tuple AST."""
    p = _Parser(tokenize(_clean_tex(tex)))
    res = p.parse_seq(())
    if p.peek() is not None:
        raise MathParseError(f"unexpected trailing token {p.peek()!r}")
    return res


def ast_labels(node: Any) -> Counter:
    """Multiset of canonical node labels (for node-level Dice similarity)."""
    c: Counter = Counter()

    def walk(n: Any) -> None:
        if not isinstance(n, tuple):
            c[("atom", str(n))] += 1
            return
        tag = n[0]
        if tag == "Seq":
            c["Seq"] += 1
            for ch in n[1]:
                walk(ch)
        elif tag == "Script":
            c["Script"] += 1
            c[("has_sup", n[2] is not None)] += 1
            c[("has_sub", n[3] is not None)] += 1
            walk(n[1])
            if n[2] is not None:
                walk(n[2])
            if n[3] is not None:
                walk(n[3])
        elif tag == "Frac":
            c["Frac"] += 1
            walk(n[1]); walk(n[2])
        elif tag == "Sqrt":
            c["Sqrt"] += 1
            if n[1] is not None:
                walk(n[1])
            walk(n[2])
        elif tag in ("Style", "Space"):
            c[(tag, str(n[1]))] += 1
            if tag == "Style":
                walk(n[2])
        elif tag in ("Grid", "Env"):
            c[(tag, str(n[1]))] += 1
            if tag == "Grid":
                rows = n[2]
                c[("rows", len(rows))] += 1
                c[("max_cols", max((len(r) for r in rows), default=0))] += 1
                for r in rows:
                    for cell in r:
                        walk(cell)
            else:
                walk(n[2])
        else:
            c[tag] += 1
            for ch in n[1:]:
                if ch is not None:
                    walk(ch)

    walk(node)
    return c


def ast_dice_similarity(a: Any, b: Any) -> float:
    """Bounded [0, 1] structural similarity via node-label multiset Dice."""
    ca, cb = ast_labels(a), ast_labels(b)
    ta, tb = sum(ca.values()), sum(cb.values())
    if ta == 0 and tb == 0:
        return 1.0
    overlap = sum((ca & cb).values())
    return round(2.0 * overlap / max(1, ta + tb), 6)


# ---------------------------------------------------------------------------
# Math extraction from TeX documents
# ---------------------------------------------------------------------------

_DISPLAY_ENVS = ("equation", "equation*", "displaymath")
_KEEP_ENVS = ("align", "align*", "gather", "gather*", "multline", "multline*", "eqnarray", "eqnarray*", "flalign", "flalign*")


def extract_tex_math(tex: str) -> list[dict[str, Any]]:
    """Extract ``$...$``/``$$...$$``/``\\[...\\]`` and display environments in order."""
    from .artifacts import _strip_tex_comments

    s = _strip_tex_comments(tex)
    placeholders: list[str] = []

    env_pat = re.compile(
        r"\\begin\s*\{(" + "|".join(re.escape(x) for x in _DISPLAY_ENVS + _KEEP_ENVS) + r")\}"
        r"([\s\S]*?)\\end\s*\{\1\}"
    )

    def repl_env(m: re.Match[str]) -> str:
        name, body = m.group(1), m.group(2)
        placeholders.append(body if name in _DISPLAY_ENVS else m.group(0))
        return f"\x00MATH{len(placeholders) - 1}\x00"

    s2 = env_pat.sub(repl_env, s)

    def repl_bracket(m: re.Match[str]) -> str:
        placeholders.append(m.group(1))
        return f"\x00MATH{len(placeholders) - 1}\x00"

    s2 = re.sub(r"\\\[([\s\S]*?)\\\]", repl_bracket, s2)

    def repl_dollar(m: re.Match[str]) -> str:
        body = m.group(2) if m.group(1) == "$$" else m.group(3)
        placeholders.append(body)
        return f"\x00MATH{len(placeholders) - 1}\x00"

    s2 = re.sub(r"(\$\$)([\s\S]*?)\$\$|(?<!\\)\$(?!\$)([^$]*?)(?<!\\)\$", repl_dollar, s2)
    out: list[dict[str, Any]] = []
    for m in re.finditer(r"\x00MATH(\d+)\x00", s2):
        idx = int(m.group(1))
        out.append({"tex": placeholders[idx].strip(), "index": len(out)})
    return out


def compare_tex_math_sources(original_tex: str, rebuilt_tex: str) -> dict[str, Any]:
    """Compare formula ASTs of original and rebuilt TeX sources (benchmark mode)."""
    orig = extract_tex_math(original_tex)
    reb = extract_tex_math(rebuilt_tex)
    orig_asts: list[Any] = []
    reb_asts: list[Any] = []
    orig_parse_err = 0
    reb_parse_err = 0
    for s in orig:
        try:
            orig_asts.append(parse_math(s["tex"]))
        except Exception:
            orig_parse_err += 1
            orig_asts.append(None)
    for s in reb:
        try:
            reb_asts.append(parse_math(s["tex"]))
        except Exception:
            reb_parse_err += 1
            reb_asts.append(None)

    n = max(len(orig_asts), len(reb_asts))
    exact = 0
    sim_sum = 0.0
    compared = 0
    pair_sims: list[float] = []
    for i in range(min(len(orig_asts), len(reb_asts))):
        a, b = orig_asts[i], reb_asts[i]
        if a is None or b is None:
            pair_sims.append(0.0)
            sim_sum += 0.0
            compared += 1
            continue
        exact_here = a == b
        if exact_here:
            exact += 1
        sim = 1.0 if exact_here else ast_dice_similarity(a, b)
        pair_sims.append(sim)
        sim_sum += sim
        compared += 1
    # Missing rebuilt formulas count as zero-sim pairs; extra rebuilt count in denominator.
    for i in range(min(len(orig_asts), len(reb_asts)), n):
        pair_sims.append(0.0)
        compared += 1
    return {
        "original_formulas": len(orig_asts),
        "rebuilt_formulas": len(reb_asts),
        "original_parse_errors": orig_parse_err,
        "rebuilt_parse_errors": reb_parse_err,
        "formula_count_match": len(orig_asts) == len(reb_asts),
        "exact_formula_count": exact,
        "exact_formula_rate": round(exact / n, 6) if n else 1.0,
        "mean_ast_similarity": round(sum(pair_sims) / max(1, n), 6),
        "ast_similarity_sum": round(sum(pair_sims), 6),
        "pair_count": n,
    }


def audit_tex_formulas(tex: str) -> dict[str, Any]:
    """Parse all math segments of a TeX source and report AST statistics."""
    segs = extract_tex_math(tex)
    ok = 0
    errors: list[dict[str, Any]] = []
    scripts = 0
    fracs = 0
    for seg in segs:
        try:
            ast = parse_math(seg["tex"])
            ok += 1
            lbl = ast_labels(ast)
            scripts += lbl[("has_sup", True)] + lbl[("has_sub", True)]
            fracs += lbl["Frac"]
        except Exception as exc:
            if len(errors) < 20:
                errors.append({
                    "index": seg["index"],
                    "error": f"{type(exc).__name__}: {exc}",
                    "tex": seg["tex"][:200],
                })
    total = len(segs)
    return {
        "formula_count": total,
        "parsed_ok": ok,
        "parse_error_count": total - ok,
        "errors": errors,
        "ast_script_count": scripts,
        "ast_frac_count": fracs,
        "parse_pass_rate": round(ok / total, 6) if total else 1.0,
    }
