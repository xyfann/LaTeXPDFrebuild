import tempfile
import unittest
from pathlib import Path

import pymupdf as fitz

from latexpdf2tex.diagram import _direction
from latexpdf2tex.document import NotLatexGeneratedError, _is_latex_generated, inspect_pdf
from latexpdf2tex.emit import normalise_math_latex


class UnitTests(unittest.TestCase):
    def test_latex_producer_is_accepted(self):
        ok, _ = _is_latex_generated(
            {"producer": "pdfTeX-1.40.27", "creator": "LaTeX with hyperref"})
        self.assertTrue(ok)
        ok, _ = _is_latex_generated(
            {"producer": "xdvipdfmx (20210318)", "creator": "LaTeX with hyperref"})
        self.assertTrue(ok)
        ok, _ = _is_latex_generated(
            {"producer": "LuaTeX-1.17.0", "creator": "TeX"})
        self.assertTrue(ok)

    def test_non_latex_producer_is_rejected(self):
        ok, _ = _is_latex_generated(
            {"producer": "Microsoft Word", "creator": "Word"})
        self.assertFalse(ok)
        ok, _ = _is_latex_generated({"producer": "", "creator": ""})
        self.assertFalse(ok)

    def test_non_latex_pdf_is_rejected_by_inspect(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "not-latex.pdf"
            doc = fitz.open()
            doc.new_page().insert_text((72, 72), "hello")
            doc.set_metadata({"producer": "some other writer", "creator": "x"})
            doc.save(p)
            doc.close()
            with self.assertRaises(NotLatexGeneratedError):
                inspect_pdf(p)

    def test_normalise_math_latex_drops_mskip(self):
        self.assertEqual(normalise_math_latex(r"a \mskip 4.986mu b"), "a b")
        self.assertEqual(normalise_math_latex(r"a \mskip -3.0mu b"), "a b")
        self.assertEqual(normalise_math_latex(r"\frac{1}{2}"), r"\frac{1}{2}")

    def test_xy_direction(self):
        self.assertEqual(_direction(0, 2), "rr")
        self.assertEqual(_direction(1, 1), "dr")
        self.assertEqual(_direction(-1, 1), "ur")


if __name__ == "__main__":
    unittest.main()

