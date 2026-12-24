"""Standalone TeX compilation helper for verifier v2 (writes to a work dir)."""

from __future__ import annotations

import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Optional

_RERUN_RE = re.compile(
    r"Rerun to get|Label\(s\) may have changed|There were undefined references"
    r"|Citation\(s\) may have changed|Table widths have changed",
    re.IGNORECASE,
)


def infer_engine_from_tex(tex_text: str) -> str:
    s = tex_text[:20000]
    if "unicode-math" in s or "ctex" in s or re.search(r"[\u4e00-\u9fff]", s):
        if shutil.which("xelatex"):
            return "xelatex"
    return "pdflatex"


def compile_tex_in_workdir(
    tex_path: str | Path,
    work_dir: str | Path,
    *,
    engine: Optional[str] = None,
    timeout: int = 240,
    passes: int = 2,
    max_extra_passes: int = 1,
) -> dict[str, Any]:
    """Compile ``tex_path`` inside ``work_dir`` without touching its directory.

    Runs at least ``passes`` passes (default 2, so cross-references resolve and
    ``\\ref`` does not stay ``??``), and up to ``passes + max_extra_passes``
    when the log still asks for a rerun.  Shell escape is explicitly disabled.
    """
    src = Path(tex_path)
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    if not src.exists():
        return {
            "compiled": False, "returncode": None, "engine": engine,
            "pdf": None, "error": f"tex not found: {src}", "timeout": False,
            "passes": 0,
        }
    text = src.read_text(encoding="utf-8", errors="replace")
    eng = engine or infer_engine_from_tex(text)
    exe = shutil.which(eng)
    if exe is None and engine is None and eng != "pdflatex":
        eng = "pdflatex"
        exe = shutil.which(eng)
    if exe is None:
        return {
            "compiled": False, "returncode": None, "engine": eng,
            "pdf": None, "error": f"TeX engine not found on PATH: {eng}", "timeout": False,
            "passes": 0,
        }

    target_tex = work / "verify_input.tex"
    target_tex.write_text(text, encoding="utf-8")
    pdf_path = target_tex.with_suffix(".pdf")
    # Clean stale auxiliaries so a failed recompile cannot reuse an old PDF.
    for ext in (".pdf", ".aux", ".out", ".toc", ".lof", ".lot", ".log"):
        try:
            target_tex.with_suffix(ext).unlink(missing_ok=True)
        except OSError:
            pass

    base_passes = max(1, int(passes))
    max_passes = base_passes + max(0, int(max_extra_passes))
    cmd = [
        exe, "-interaction=nonstopmode", "-halt-on-error", "-file-line-error",
        "-no-shell-escape", target_tex.name,
    ]
    t0 = time.time()
    log_parts: list[str] = []
    last_pass_text = ""
    rc: Optional[int] = None
    timed_out = False
    passes_run = 0
    ok = False
    for pass_no in range(1, max_passes + 1):
        try:
            proc = subprocess.run(
                cmd, cwd=str(work), capture_output=True, timeout=timeout,
            )
            out = (proc.stdout or b"") + (proc.stderr or b"")
            rc = proc.returncode
            timed_out = False
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            rc = None
            out = (exc.stdout or b"") + (exc.stderr or b"")
        passes_run = pass_no
        pass_text = out.decode("utf-8", errors="replace")
        last_pass_text = pass_text
        log_parts.append(f"===== pass {pass_no} =====\n{pass_text}")
        if timed_out or rc != 0 or not pdf_path.exists():
            ok = False
            break
        ok = True
        needs_rerun = bool(_RERUN_RE.search(pass_text))
        if pass_no < base_passes:
            continue
        if needs_rerun and pass_no < max_passes:
            continue
        break

    dur = round(time.time() - t0, 3)
    log_text = "\n".join(log_parts)
    log_path = work / "verify_input.compile.log"
    log_path.write_text(log_text, encoding="utf-8")
    ok = bool(ok and not timed_out and rc == 0 and pdf_path.exists())
    err = None
    if not ok:
        m = re.search(r"^.*?:\d+: (.*)$", last_pass_text, re.MULTILINE)
        err = m.group(0).strip() if m else (last_pass_text[-1500:] or ("timeout" if timed_out else "compile failed"))
    return {
        "compiled": ok,
        "returncode": rc,
        "engine": eng,
        "pdf": str(pdf_path.resolve()) if ok else None,
        "log": str(log_path.resolve()),
        "error": err,
        "timeout": timed_out,
        "duration_s": dur,
        "passes": passes_run,
        "passes_requested": base_passes,
        "rerun_warning": bool(_RERUN_RE.search(last_pass_text)) if ok else False,
    }
