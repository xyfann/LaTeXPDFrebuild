"""Standalone TeX compilation helper for verifier v2 (writes to a work dir)."""

from __future__ import annotations

import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Optional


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
) -> dict[str, Any]:
    """Compile ``tex_path`` inside ``work_dir`` without touching its directory."""
    src = Path(tex_path)
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    if not src.exists():
        return {
            "compiled": False, "returncode": None, "engine": engine,
            "pdf": None, "error": f"tex not found: {src}", "timeout": False,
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
        }

    target_tex = work / "verify_input.tex"
    target_tex.write_text(text, encoding="utf-8")
    t0 = time.time()
    try:
        proc = subprocess.run(
            [exe, "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", target_tex.name],
            cwd=str(work), capture_output=True, timeout=timeout,
        )
        timed_out = False
        rc = proc.returncode
        out = (proc.stdout or b"") + (proc.stderr or b"")
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        rc = None
        out = (exc.stdout or b"") + (exc.stderr or b"")
    dur = round(time.time() - t0, 3)
    log_text = out.decode("utf-8", errors="replace")
    log_path = work / "verify_input.compile.log"
    log_path.write_text(log_text, encoding="utf-8")
    pdf_path = target_tex.with_suffix(".pdf")
    ok = (not timed_out) and rc == 0 and pdf_path.exists()
    err = None
    if not ok:
        m = re.search(r"^.*?:\d+: (.*)$", log_text, re.MULTILINE)
        err = m.group(0).strip() if m else (log_text[-1500:] or ("timeout" if timed_out else "compile failed"))
    return {
        "compiled": ok,
        "returncode": rc,
        "engine": eng,
        "pdf": str(pdf_path.resolve()) if ok else None,
        "log": str(log_path.resolve()),
        "error": err,
        "timeout": timed_out,
        "duration_s": dur,
    }
