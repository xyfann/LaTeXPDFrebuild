"""Acceptance test on a locally copied fixture PDF.

The fixture lives in the gitignored ``testdata/`` directory, so this test is
skipped on a clean checkout.  Point ``LATEXPDFREBUILD_ACCEPTANCE_PDF`` at any
LaTeX-generated fixture to run the same end-to-end acceptance elsewhere.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path

from latexpdfrebuild.document import convert_pdf

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(
    os.environ.get("LATEXPDFREBUILD_ACCEPTANCE_PDF", ROOT / "testdata" / "acceptance.pdf")
)


@unittest.skipUnless(FIXTURE.exists(), "local acceptance fixture not present")
class FixtureAcceptance(unittest.TestCase):
    def test_fixture_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            report = convert_pdf(FIXTURE, td, name="acceptance")
            self.assertTrue(
                report["summary"].get("roundtrip_passed"),
                report.get("verification", {}).get("summary"),
            )
            self.assertEqual(report["summary"].get("unresolved_findings"), 0)
            self.assertEqual(report["summary"].get("pages"), 4)
            self.assertEqual(report["summary"].get("glyphs"), 7244)
            self.assertLessEqual(report["summary"].get("roundtrip_max_offset_pt"), 1.75)
            v = report["verification"]["summary"]
            self.assertEqual(v["verdicts"], {"exact": 4, "shifted": 0, "different": 0})
            out = Path(td)
            for ext in (".tex", ".md", ".report.json", ".verify.pdf", ".ir.json"):
                self.assertTrue((out / ("acceptance" + ext)).exists())
            md = (out / "acceptance.md").read_text(encoding="utf-8")
            tex = (out / "acceptance.tex").read_text(encoding="utf-8")
            self.assertIn("## ", md)
            self.assertIn("$", md)
            self.assertIn(r"\documentclass", tex)
            self.assertIn(r"\xymatrix", tex)
            self.assertIn("cmtip", tex)
            saved = json.loads((out / "acceptance.report.json").read_text(encoding="utf-8"))
            self.assertTrue(saved["verification"]["passed"])
            ir = json.loads((out / "acceptance.ir.json").read_text(encoding="utf-8"))
            self.assertTrue(ir["summary"]["complete_ownership"])
            self.assertEqual(ir["summary"]["glyphs_total"], 7244)
            self.assertEqual(ir["summary"]["glyphs_unowned"], 0)


if __name__ == "__main__":
    unittest.main()
