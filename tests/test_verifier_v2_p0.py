"""Regression tests for verifier v2 P0 safety fixes.

Covers: objects near-zero loss & per-object image matching, large-stream
alignment without difflib autojunk, and two-pass/shell-escape-disabled TeX
compilation.
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

import pymupdf as fitz

from latexpdfrebuild.verification import verify_documents
from latexpdfrebuild.verification.compile import compile_tex_in_workdir
from latexpdfrebuild.verification.profile import compare_inventory, inventory_pdf
from latexpdfrebuild.verification.stream import compare_streams
from latexpdfrebuild.verification.tokens import make_token


def _tokens(text: str) -> list:
    return [
        make_token(
            page=1, gid=i, raw=ch, font="CMR12", size=12.0,
            x=i * 1.0, y=500.0, body_size=12.0,
        )
        for i, ch in enumerate(text)
    ]


def _mk_image_pdf(path: Path, colors: list[tuple[int, int, int]], *, link: bool = False, scale: float = 1.0) -> Path:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    for i, c in enumerate(colors):
        pix = fitz.Pixmap(fitz.csRGB, 24, 24, bytes(c) * 24 * 24, 0)
        w, h = 60.0 * scale, 60.0 * scale
        page.insert_image(fitz.Rect(72, 100 + i * 70, 72 + w, 100 + i * 70 + h), pixmap=pix)
    if link:
        page.insert_link({
            "kind": fitz.LINK_URI,
            "from": fitz.Rect(72, 500, 200, 520),
            "uri": "https://example.com",
        })
    doc.set_metadata({"producer": "pdfTeX-1.40.26", "creator": "LaTeX"})
    doc.save(str(path))
    doc.close()
    return path


class ObjectNearZeroLossTests(unittest.TestCase):
    COLORS = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 200, 0)]

    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.orig = _mk_image_pdf(self.root / "orig.pdf", self.COLORS, link=True)

    def tearDown(self) -> None:
        self.td.cleanup()

    def test_drop_one_of_four_images_fails_objects(self):
        rebuilt = _mk_image_pdf(self.root / "drop1.pdf", self.COLORS[:3], link=True)
        inv_o, inv_r = inventory_pdf(str(self.orig)), inventory_pdf(str(rebuilt))
        self.assertEqual(inv_o["images"]["placements"], 4)
        self.assertEqual(inv_r["images"]["placements"], 3)
        ci = compare_inventory(inv_o, inv_r)
        self.assertFalse(ci["images"]["passed"])
        self.assertEqual(ci["images"]["missing_count"], 1)
        self.assertEqual(ci["images"]["extra_count"], 0)
        r = verify_documents(self.orig, rebuilt)
        self.assertTrue(r["content"]["passed"])
        self.assertFalse(r["objects"]["passed"])
        self.assertIn("B45", r["binning"]["all_bins"])
        self.assertFalse(r["summary"]["passed"])

    def test_same_size_image_content_swap_fails_objects(self):
        swapped = [(0, 0, 255)] + self.COLORS[1:]
        rebuilt = _mk_image_pdf(self.root / "swap.pdf", swapped, link=True)
        ci = compare_inventory(inventory_pdf(str(self.orig)), inventory_pdf(str(rebuilt)))
        self.assertFalse(ci["images"]["passed"])
        self.assertEqual(ci["images"]["missing_count"], 1)
        self.assertEqual(ci["images"]["extra_count"], 1)
        r = verify_documents(self.orig, rebuilt)
        self.assertFalse(r["objects"]["images"]["passed"])
        self.assertEqual(r["binning"]["soft_bin"], "B45")

    def test_rescaled_and_repositioned_image_still_matches(self):
        rescaled = _mk_image_pdf(self.root / "scaled.pdf", self.COLORS, link=True, scale=1.25)
        ci = compare_inventory(inventory_pdf(str(self.orig)), inventory_pdf(str(rescaled)))
        self.assertTrue(ci["images"]["passed"], ci["images"])
        self.assertEqual(ci["images"]["matched"], 4)

    def test_link_loss_fails_objects(self):
        rebuilt = _mk_image_pdf(self.root / "nolink.pdf", self.COLORS, link=False)
        ci = compare_inventory(inventory_pdf(str(self.orig)), inventory_pdf(str(rebuilt)))
        self.assertFalse(ci["links"]["passed"])
        self.assertEqual(ci["links"]["lost"], 1)
        self.assertIn("links", ci["failures"])
        r = verify_documents(self.orig, rebuilt)
        self.assertFalse(r["objects"]["passed"])
        self.assertIn("B45", r["binning"]["all_bins"])

    def test_drawing_loss_fails_but_extra_drawings_are_tolerated(self):
        orig = {
            "images": {"placements": 0, "area_pt2": 0.0},
            "drawings": {"total": 5, "curved": 5, "filled": 5, "straight": 0},
            "links": 0, "annots": 0,
        }
        lost = {
            "images": {"placements": 0, "area_pt2": 0.0},
            "drawings": {"total": 4, "curved": 4, "filled": 4, "straight": 0},
            "links": 0, "annots": 0,
        }
        more = {
            "images": {"placements": 0, "area_pt2": 0.0},
            "drawings": {"total": 8, "curved": 8, "filled": 8, "straight": 0},
            "links": 0, "annots": 0,
        }
        ci_lost = compare_inventory(orig, lost)
        self.assertFalse(ci_lost["passed"])
        self.assertEqual(ci_lost["drawings"]["lost"]["filled"], 1)
        ci_more = compare_inventory(orig, more)
        self.assertTrue(ci_more["passed"], ci_more)

    def test_synthetic_image_count_mismatch_has_no_tolerance(self):
        o = {"images": {"placements": 4, "area_pt2": 4000.0}, "drawings": {}, "links": 0, "annots": 0}
        r = {"images": {"placements": 3, "area_pt2": 3000.0}, "drawings": {}, "links": 0, "annots": 0}
        ci = compare_inventory(o, r)
        self.assertFalse(ci["images"]["passed"])


class LargeStreamAlignmentTests(unittest.TestCase):
    def test_uniform_stream_single_edit_is_exact(self):
        base = "a" * 12000
        b = list(base)
        b[6000] = "b"
        r = compare_streams(_tokens(base), _tokens("".join(b)))
        c = r["content"]
        self.assertFalse(c["passed"])
        self.assertEqual(c["substitution_count"], 1)
        self.assertEqual(c["missing_count"], 0)
        self.assertEqual(c["extra_count"], 0)
        self.assertFalse(c["alignment_autojunk"])

    def test_uniform_stream_two_edits_are_localized(self):
        base = "a" * 12000
        b = list(base)
        b[3000] = "b"
        b[9000] = "c"
        r = compare_streams(_tokens(base), _tokens("".join(b)))
        c = r["content"]
        self.assertEqual(c["substitution_count"], 2)
        self.assertEqual(c["missing_count"], 0)
        self.assertEqual(c["extra_count"], 0)

    def test_large_insertion_and_deletion_localized(self):
        base = "a" * 10000
        deleted = base[:5000] + base[5010:]
        r_del = compare_streams(_tokens(base), _tokens(deleted))
        self.assertEqual(r_del["content"]["missing_count"], 10)
        self.assertEqual(r_del["content"]["extra_count"], 0)
        self.assertEqual(r_del["content"]["substitution_count"], 0)

        inserted = base[:5000] + "XYZ" + base[5000:]
        r_ins = compare_streams(_tokens(base), _tokens(inserted))
        self.assertEqual(r_ins["content"]["extra_count"], 3)
        self.assertEqual(r_ins["content"]["missing_count"], 0)
        self.assertEqual(r_ins["content"]["substitution_count"], 0)


class CompileP0Tests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("pdflatex"), "pdflatex not available")
    def test_two_passes_resolve_refs_and_shell_escape_disabled(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tex = root / "doc.tex"
            tex.write_text(
                "\\documentclass{article}\n\\begin{document}\n"
                "See Section~\\ref{sec:x} on page~\\pageref{sec:x}.\n"
                "\\immediate\\write18{echo pwned > pwned.txt}\n"
                "\\newpage\n\\section{Target}\\label{sec:x}\nDone.\n\\end{document}\n",
                encoding="utf-8",
            )
            work = root / "work"
            res = compile_tex_in_workdir(tex, work, engine="pdflatex")
            self.assertTrue(res["compiled"], res)
            self.assertGreaterEqual(res["passes"], 2)
            self.assertFalse((work / "pwned.txt").exists())
            with fitz.open(res["pdf"]) as doc:
                text = doc[0].get_text()
            self.assertNotIn("??", text)
            self.assertIn("Section 1", text)

    @unittest.skipUnless(shutil.which("pdflatex"), "pdflatex not available")
    def test_failed_recompile_does_not_reuse_stale_pdf(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tex = root / "doc.tex"
            work = root / "work"
            tex.write_text(
                "\\documentclass{article}\n\\begin{document}\nHello.\n\\end{document}\n",
                encoding="utf-8",
            )
            ok = compile_tex_in_workdir(tex, work, engine="pdflatex")
            self.assertTrue(ok["compiled"])
            self.assertTrue(Path(ok["pdf"]).exists())
            tex.write_text(
                "\\documentclass{article}\n\\begin{document}\n\\undefinedcommandxyz\n\\end{document}\n",
                encoding="utf-8",
            )
            bad = compile_tex_in_workdir(tex, work, engine="pdflatex")
            self.assertFalse(bad["compiled"])
            self.assertIsNone(bad["pdf"])
            self.assertFalse((work / "verify_input.pdf").exists())


if __name__ == "__main__":
    unittest.main()
