"""Acceptance test on the copied Lecture 1.

The lecture PDF lives in the gitignored local testdata/ directory, so this
test is skipped on a clean checkout.  It is the acceptance evidence recorded
in docs/ACCEPTANCE.md.
"""

import json
import tempfile
import unittest
from pathlib import Path

from latexpdfrebuild.document import convert_pdf

ROOT = Path(__file__).resolve().parent.parent
LECTURE = ROOT / "testdata" / "Lecture 1-Preliminaries.pdf"


@unittest.skipUnless(LECTURE.exists(), "local lecture fixture not present")
class LectureOneAcceptance(unittest.TestCase):
    def test_lecture1_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            report = convert_pdf(LECTURE, td, name="Lecture1")
            self.assertTrue(report["summary"].get("roundtrip_passed"), report.get("verification", {}).get("summary"))
            self.assertEqual(report["summary"].get("unresolved_findings"), 0)
            self.assertEqual(report["summary"].get("pages"), 4)
            self.assertEqual(report["summary"].get("glyphs"), 7244)
            self.assertLessEqual(report["summary"].get("roundtrip_max_offset_pt"), 1.75)
            v = report["verification"]["summary"]
            self.assertEqual(v["verdicts"], {"exact": 4, "shifted": 0, "different": 0})
            out = Path(td)
            for ext in (".tex", ".md", ".report.json", ".verify.pdf", ".ir.json"):
                self.assertTrue((out / ("Lecture1" + ext)).exists())
            md = (out / "Lecture1.md").read_text(encoding="utf-8")
            tex = (out / "Lecture1.tex").read_text(encoding="utf-8")
            self.assertIn("**Definition 1.1.**", md)
            self.assertIn("## 1. Equivalence relations", md)
            self.assertIn(r"\xymatrix", tex)
            self.assertIn("cmtip", tex)
            saved = json.loads((out / "Lecture1.report.json").read_text(encoding="utf-8"))
            self.assertTrue(saved["verification"]["passed"])
            ir = json.loads((out / "Lecture1.ir.json").read_text(encoding="utf-8"))
            self.assertTrue(ir["summary"]["complete_ownership"])
            self.assertEqual(ir["summary"]["glyphs_total"], 7244)
            self.assertEqual(ir["summary"]["glyphs_unowned"], 0)


if __name__ == "__main__":
    unittest.main()
