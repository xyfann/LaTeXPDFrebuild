"""A complex TikZ picture is reported as unsupported, never silently accepted.

The expected behaviour is a *failed* roundtrip plus an explicit
'unsupported vector graphics' finding: v0.1 reconstructs glyphs and straight
rules, not curved/filled vector art.
"""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from latexpdfrebuild.document import convert_pdf

TIKZ_TEX = r"""
\documentclass[12pt]{article}
\usepackage{amsmath,amssymb}
\usepackage{tikz}
\usetikzlibrary{arrows.meta,positioning}
\begin{document}
\section{A TikZ figure}
We study the graph below.
\begin{figure}[h]
\centering
\begin{tikzpicture}[>=Stealth, every node/.style={circle,draw,minimum size=8mm}]
  \node (A) at (0,0) {A};
  \node (B) at (3,1) {B};
  \node (C) at (2,-2) {C};
  \node (D) at (5,-1) {D};
  \draw[->,thick] (A) -- node[above] {$f$} (B);
  \draw[->,thick] (A) to[bend left=20] node[left] {$g$} (C);
  \draw[->,dashed] (C) -- (D);
  \draw[->] (B) .. controls (4,0) and (4,-1) .. (D);
  \fill[blue!20] (1,1.5) circle (0.4);
\end{tikzpicture}
\caption{A graph with curved arrows.}
\end{figure}
After the figure, the formula $x^2+y^2=1$ is unchanged.
\end{document}
"""


@unittest.skipUnless(shutil.which("pdflatex"), "pdflatex is not on PATH")
class TikzUnsupportedProbe(unittest.TestCase):
    def test_complex_tikz_fails_verification_and_is_reported(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "tikz_complex.tex").write_text(TIKZ_TEX, encoding="utf-8")
            proc = subprocess.run(
                ["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "tikz_complex.tex"],
                cwd=td, capture_output=True)
            if proc.returncode != 0:
                self.skipTest("TikZ is not available in this TeX installation")
            report = convert_pdf(root / "tikz_complex.pdf", root / "out", name="tikz_complex")
            self.assertFalse(report["summary"].get("roundtrip_passed"),
                             "complex TikZ must not be declared roundtrip-exact in v0.1")
            warnings = " ".join(
                w for pg in report["pages"] for w in pg.get("warnings", []))
            self.assertIn("unsupported vector graphics", warnings)
            self.assertGreaterEqual(report["summary"].get("unresolved_findings", 0), 1)


if __name__ == "__main__":
    unittest.main()
