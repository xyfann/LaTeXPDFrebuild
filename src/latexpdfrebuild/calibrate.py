"""Deterministic vertical layout calibration.

After the first pass the typesetter is compiled with ``\\pdfsavepos`` markers
after every reconstructed row.  The measured baselines are compared with the
originates' baselines and the explicit vertical glue is adjusted until the
two agree.  This lets TeX itself account for line-height dependent glue
(\lineskip, big operator limits, paragraph boundaries, ...).
"""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from .emit import LayoutFit, LayoutMetrics, PageAnalysis, initial_fit, render_document_latex
from .verify import compile_tex

_ROW_RE = re.compile(r"^ROW (\d+) (\d+) (-?\d+)\s*$")


class CalibrationError(RuntimeError):
    pass


def _rows_of(analyses: list[PageAnalysis]):
    return [[r for r in a.rows if r.items] for a in analyses]


def _parse_rowpos(path: Path) -> list[tuple[int, int, int]]:
    out: list[tuple[int, int, int]] = []
    if not path.exists():
        raise CalibrationError(f"row position file was not written: {path}")
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = _ROW_RE.match(line.strip())
        if m:
            out.append((int(m.group(1)), int(m.group(2)), int(m.group(3))))
    return out


def calibrate_layout(analyses: list[PageAnalysis], metrics: LayoutMetrics,
                     *, source_name: str, engine: str,
                     max_iter: int = 5, tolerance: float = 0.01,
                     verbose: bool = False) -> tuple[LayoutFit, dict[str, Any]]:
    """Compile/measure/adjust until the reconstructed rows hit their targets."""
    fit = initial_fit(analyses, metrics)
    rows_by_page = _rows_of(analyses)
    flat_targets: list[float] = []
    flat_page: list[int] = []
    for pi, rows in enumerate(rows_by_page):
        for r in rows:
            flat_targets.append(float(r.baseline))
            flat_page.append(pi + 1)
    expected = len(flat_targets)
    history: list[float] = []

    with tempfile.TemporaryDirectory(prefix="latexpdfrebuild-cal-") as td:
        work = Path(td)
        for iteration in range(max_iter):
            for f in ("probe.tex", "probe.pdf", "probe.rowpos", "probe.aux",
                      "probe.log", "probe.out", "probe.compile.log"):
                p = work / f
                if p.exists():
                    p.unlink()
            tex = render_document_latex(analyses, metrics, source_name=source_name,
                                        fit=fit.clone(), probe=True)
            tex_path = work / "probe.tex"
            tex_path.write_text(tex, encoding="utf-8")
            compiled = compile_tex(str(tex_path), engine=engine)
            if compiled["returncode"] != 0:
                raise CalibrationError(
                    "calibration compile failed: " + str(compiled.get("error", ""))[:1000])
            recs = _parse_rowpos(work / "probe.rowpos")
            if len(recs) != expected:
                raise CalibrationError(
                    f"calibration recorded {len(recs)} rows, expected {expected}")
            errors: list[float] = []
            for k, (idx, page, value) in enumerate(recs):
                if idx != k:
                    raise CalibrationError(f"unexpected row marker order: {idx} != {k}")
                if page != flat_page[k]:
                    raise CalibrationError(
                        f"row {k} was shipped on page {page}, expected {flat_page[k]}")
                # render_document_latex(probe=True) uses a page 300pt taller
                # than the real page; \pdflastypos is measured from its bottom.
                measured = value / 65536.0 - 300.0
                errors.append(flat_targets[k] - measured)
            maxerr = max((abs(e) for e in errors), default=0.0)
            history.append(round(maxerr, 4))
            if verbose:
                print(f"calibration iteration {iteration}: max baseline error {maxerr:.4f} pt")
            if maxerr <= tolerance:
                break

            pos = 0
            for pi, rows in enumerate(rows_by_page):
                n = len(rows)
                es = errors[pos:pos + n]
                if n:
                    fit.top_shift[pi] -= es[0]
                    for i in range(1, n):
                        fit.gap_extra[pi][i] -= (es[i] - es[i - 1])
                pos += n

    converged = bool(history) and history[-1] <= tolerance
    return fit, {"iterations": len(history), "max_error_history_pt": history,
                 "converged": converged, "tolerance_pt": tolerance}
