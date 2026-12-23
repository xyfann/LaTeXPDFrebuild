"""End-to-end test on an original synthetic LaTeX-generated PDF.

This fixture is authored in this repository (not external corpus data) and
exercises a different layout from the local acceptance fixture: default
margins, a fraction, a sum with limits, and a pmatrix.  It skips cleanly when
TeX Live is unavailable.
"""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from latexpdfrebuild.document import convert_pdf

SYNTHETIC_TEX = r"""
\documentclass[12pt]{article}
\usepackage{amsmath,amssymb}
\begin{document}
\section{Quadratic formula and friends}
The roots of the quadratic equation $ax^2+bx+c=0$ are
\[
x = \frac{-b \pm \sqrt{b^2-4ac}}{2a}.
\]
We also have the identity
\[
\sum_{k=1}^{n} k = \frac{n(n+1)}{2}
\]
and the matrix
\[
A = \begin{pmatrix} 1 & 2 \\ 3 & 4 \end{pmatrix}.
\]
The expression $f(x)=\sin x+\cos x$ is periodic.
\end{document}
"""


@unittest.skipUnless(shutil.which("pdflatex"), "pdflatex is not on PATH")
class SyntheticRoundTrip(unittest.TestCase):
    def test_synthetic_document_roundtrips(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tex = root / "synth.tex"
            tex.write_text(SYNTHETIC_TEX, encoding="utf-8")
            proc = subprocess.run(
                ["pdflatex", "-interaction=nonstopmode", "-halt-on-error", tex.name],
                cwd=td, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout.decode("utf-8", "replace")[-2000:])
            report = convert_pdf(root / "synth.pdf", root / "out", name="synth")
            self.assertTrue(report["summary"].get("roundtrip_passed"), report.get("verification"))
            self.assertEqual(report["summary"].get("unresolved_findings"), 0)
            self.assertLessEqual(report["summary"].get("roundtrip_max_offset_pt"), 1.75)
            md = (root / "out" / "synth.md").read_text(encoding="utf-8")
            out_tex = (root / "out" / "synth.tex").read_text(encoding="utf-8")
            self.assertIn(r"\frac", md)
            self.assertIn("$$", md)
            self.assertIn(r"\documentclass", out_tex)
            self.assertIn(r"\begin{matrix}", out_tex)


if __name__ == "__main__":
    unittest.main()
