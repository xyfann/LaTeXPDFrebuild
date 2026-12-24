"""Regression tests for verifier v2 Plan-A (round-2 P0 false-PASS closures).

Covers:
  * superscript <-> subscript role flip must fail default profiles (H4/B43);
  * lone math/page-number-like body lines ('x', 'Civil', '2024') must not be
    swallowed as page numbers and hidden as false H1;
  * explicitly supplied missing tex/md/ref_tex paths (and batch --md-dir gaps)
    must never yield H1;
  * word-space deletion ('hello world' -> 'helloworld') and superscript '²' NFKC;
  * swapped image placements, retargeted hyperlink URLs, and inventory errors;
  * repair scope limited to math (never inline code / prose), B44 not masking
    prose substitutions, and no temp-dir leak on plain PDF comparisons.
"""

from __future__ import annotations

import argparse
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pymupdf as fitz

from latexpdfrebuild import cli
from latexpdfrebuild.verification import verify_documents
from latexpdfrebuild.verification.batch import verify_batch
from latexpdfrebuild.verification.profile import compare_inventory, inventory_pdf
from latexpdfrebuild.verification.repair import normalize_md_math_text
from latexpdfrebuild.verification.stream import compare_streams
from latexpdfrebuild.verification.tokens import canonical_text, make_token


def _pdf_lines(path: Path, lines: list[tuple[str, float, float, float, str]]) -> Path:
    """lines: (text, x, y_top, fontsize, fontname)."""
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    for text, x, y, size, font in lines:
        page.insert_text((x, y), text, fontname=font, fontsize=size)
    doc.set_metadata({"producer": "pdfTeX-1.40.27", "creator": "LaTeX"})
    doc.save(str(path))
    doc.close()
    return path


class SpatialRoleGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        # +3pt / -3pt baseline offset stays inside one visual row (tol=4.2pt),
        # giving spatial_role 'sup' vs 'sub' without changing reading order.
        self.orig = _pdf_lines(self.root / "orig.pdf", [
            ("x", 72, 100, 12, "tiit"),
            ("2", 80, 97.0, 8.4, "tiit"),
            ("abc", 95, 100, 12, "tiro"),
        ])
        self.sub = _pdf_lines(self.root / "sub.pdf", [
            ("x", 72, 100, 12, "tiit"),
            ("2", 80, 103.0, 8.4, "tiit"),
            ("abc", 95, 100, 12, "tiro"),
        ])

    def tearDown(self) -> None:
        self.td.cleanup()

    def test_superscript_to_subscript_fails_default_profiles(self) -> None:
        for prof in ("ai_read", "visual"):
            with self.subTest(profile=prof):
                r = verify_documents(self.orig, self.sub, profile=prof)
                self.assertTrue(r["content"]["passed"], r["content"])
                self.assertEqual(r["spatial"]["mismatch_count"], 1, r["spatial"])
                self.assertFalse(r["summary"]["passed"])
                self.assertEqual(r["binning"]["hard_bin"], "H4")
                self.assertEqual(r["binning"]["soft_bin"], "B43")
                self.assertEqual(r["formula"]["status"], "fail")
                self.assertNotIn("spatial", r["binning"]["all_bins"])  # no bogus B89

    def test_spatial_passed_includes_role_counter_imbalance(self) -> None:
        orig = [make_token(page=1, gid=0, raw="2", font="CMMI", size=8.4, x=10, y=100, body_size=12)]
        reb = [make_token(page=1, gid=0, raw="2", font="CMMI", size=12.0, x=10, y=100, body_size=12)]
        orig[0].spatial_role, orig[0].spatial_dy = "sup", 0.25
        # Rebuilt glyph is same text but at body tier (not in is_script pairs at all),
        # so script_pair_mismatches==0 while the script role multiset changed.
        reb[0].spatial_role, reb[0].spatial_dy = "base", 0.0
        comp = compare_streams(orig, reb)
        self.assertTrue(comp["content"]["passed"])
        self.assertEqual(comp["spatial"]["script_tokens_compared"], 0)
        self.assertFalse(comp["spatial"]["role_counter_equal"])
        self.assertFalse(comp["spatial"]["passed"])


class PageNumberFilterSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)

    def tearDown(self) -> None:
        self.td.cleanup()

    def test_lone_body_token_lines_not_swallowed_as_page_numbers(self) -> None:
        for token_text in ("x", "v", "Civil", "civil", "mix", "2024"):
            with self.subTest(lone=token_text):
                a = _pdf_lines(self.root / f"a_{token_text}.pdf", [
                    ("Body paragraph explaining theorem.", 72, 100, 12, "tiro"),
                    ("Second body line with more words.", 72, 130, 12, "tiro"),
                    (token_text, 72, 200, 12, "tiit"),
                ])
                b = _pdf_lines(self.root / f"b_{token_text}.pdf", [
                    ("Body paragraph explaining theorem.", 72, 100, 12, "tiro"),
                    ("Second body line with more words.", 72, 130, 12, "tiro"),
                ])
                r = verify_documents(a, b)
                self.assertFalse(r["content"]["passed"], f"{token_text} loss was hidden: {r['content']}")
                self.assertFalse(r["summary"]["passed"])
                self.assertNotEqual(r["binning"]["hard_bin"], "H1")


class ExplicitArtifactPathTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.pdf = _pdf_lines(self.root / "doc.pdf", [("Hello world", 72, 100, 12, "tiro")])
        self.missing = self.root / "missing_out"

    def tearDown(self) -> None:
        self.td.cleanup()

    def test_missing_explicit_md_path_is_not_h1(self) -> None:
        r = verify_documents(self.pdf, self.pdf, md_path=self.missing / "x.md")
        self.assertFalse(r["summary"]["passed"])
        self.assertEqual(r["binning"]["hard_bin"], "H4")
        self.assertIn("B49", r["binning"]["all_bins"])
        self.assertIn(str(self.missing / "x.md"), r["artifacts"]["missing_paths"])

    def test_missing_explicit_tex_path_is_not_h1(self) -> None:
        r = verify_documents(self.pdf, self.pdf, tex_path=self.missing / "x.tex")
        self.assertFalse(r["summary"]["passed"])
        self.assertEqual(r["binning"]["hard_bin"], "H4")
        self.assertIn("B49", r["binning"]["all_bins"])

    def test_missing_or_uncompilable_ref_tex_request_is_not_h1(self) -> None:
        r = verify_documents(self.pdf, self.pdf, ref_tex_path=self.missing / "ref.tex")
        self.assertFalse(r["summary"]["passed"])
        self.assertNotEqual(r["binning"]["hard_bin"], "H1")
        self.assertEqual(r["binning"]["hard_bin"], "H2")
        self.assertEqual(r["binning"]["soft_bin"], "B23")

        ref = self.root / "ref.tex"
        ref.write_text(r"$x^2$", encoding="utf-8")
        r2 = verify_documents(self.pdf, self.pdf, ref_tex_path=ref)  # no rebuilt tex_path
        self.assertFalse(r2["summary"]["passed"])
        self.assertEqual(r2["binning"]["hard_bin"], "H2")
        self.assertEqual(r2["binning"]["soft_bin"], "B23")

    def test_batch_missing_md_file_not_counted_as_yield(self) -> None:
        src = self.root / "origs"; src.mkdir()
        reb = self.root / "rebuilt"; reb.mkdir()
        md = self.root / "mds"; md.mkdir()
        (src / "a.pdf").write_bytes(self.pdf.read_bytes())
        (reb / "a.pdf").write_bytes(self.pdf.read_bytes())
        # Deliberately do NOT create md/a.md.
        items = cli._load_batch_items(argparse.Namespace(
            manifest_or_dir=str(src), rebuilt_dir=str(reb),
            tex_dir=None, md_dir=str(md),
        ))
        self.assertEqual(len(items), 1)
        self.assertIsNotNone(items[0].get("md"))
        batch = verify_batch(items)
        self.assertEqual(batch["summary"]["final_h1"], 0)
        self.assertEqual(batch["summary"]["final_yield"], 0.0)


class WhitespaceAndCanonicalTests(unittest.TestCase):
    def test_missing_word_space_not_h1(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = fitz.open(); p = d.new_page(width=595, height=842)
            p.insert_text((72, 100), "hello", fontsize=12)
            w_hello = fitz.get_text_length("hello", fontsize=12)
            p.insert_text((72 + w_hello + 4.0, 100), "world", fontsize=12)  # 4pt word space
            a = root / "a.pdf"; d.save(str(a)); d.close()
            # Second PDF with words glued directly adjacent with ~0 gap.
            d = fitz.open(); p = d.new_page(width=595, height=842)
            p.insert_text((72, 100), "helloworld", fontsize=12)
            b = root / "b.pdf"; d.save(str(b)); d.close()
            r = verify_documents(a, b)
            self.assertFalse(r["content"]["passed"], r["content"])
            self.assertGreaterEqual(r["content"].get("space_mismatch_count", 0), 1)
            self.assertFalse(r["summary"]["passed"])
            self.assertNotEqual(r["binning"]["hard_bin"], "H1")

    def test_word_space_preserved_and_reflow_across_lines_passes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = fitz.open(); p = d.new_page(width=595, height=842)
            p.insert_text((72, 100), "hello world", fontsize=12)
            a = root / "a.pdf"; d.save(str(a)); d.close()
            # Reflowed: 'world' moves to next line; word separator must still hold.
            d = fitz.open(); p = d.new_page(width=595, height=842)
            p.insert_text((72, 100), "hello", fontsize=12)
            p.insert_text((72, 114), "world", fontsize=12)
            b = root / "b.pdf"; d.save(str(b)); d.close()
            r = verify_documents(a, b)
            self.assertEqual(r["content"].get("space_mismatch_count"), 0, r["content"])
            self.assertTrue(r["content"]["passed"], r["content"])

    def test_superscript_two_not_folded_to_plain_two(self) -> None:
        self.assertNotEqual(canonical_text("²")[0], "2")
        self.assertNotEqual(canonical_text("₂")[0], "2")


class ObjectPlacementAndLinkTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)

    def tearDown(self) -> None:
        self.td.cleanup()

    def _mk_imgs(self, path: Path, *, swap: bool = False, stacked: bool = False, uri: str = "https://example.org/a") -> Path:
        d = fitz.open(); p = d.new_page(width=595, height=842)
        p.insert_text((72, 100), "Caption and body text above figures.", fontsize=12)
        pix_r = fitz.Pixmap(fitz.csRGB, 24, 24, bytes((220, 30, 30)) * 24 * 24, 0)
        pix_b = fitz.Pixmap(fitz.csRGB, 24, 24, bytes((30, 30, 220)) * 24 * 24, 0)
        r1, r2 = (fitz.Rect(72, 200, 132, 260), fitz.Rect(200, 200, 260, 260))
        if stacked:
            r1, r2 = (fitz.Rect(72, 200, 132, 260), fitz.Rect(72, 300, 132, 360))
        if swap:
            r1, r2 = r2, r1
        p.insert_image(r1, pixmap=pix_r)
        p.insert_image(r2, pixmap=pix_b)
        p.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(72, 90, 150, 105), "uri": uri})
        d.save(str(path)); d.close()
        return path

    def test_swapped_image_placements_fail_objects(self) -> None:
        a = self._mk_imgs(self.root / "a.pdf")
        b = self._mk_imgs(self.root / "b.pdf", swap=True)
        r = verify_documents(a, b)
        self.assertTrue(r["content"]["passed"])
        self.assertFalse(r["objects"]["passed"])
        self.assertFalse(r["summary"]["passed"])
        self.assertIn("B45", r["binning"]["all_bins"])

    def test_retargeted_hyperlink_fails_objects(self) -> None:
        a = self._mk_imgs(self.root / "a.pdf")
        b = self._mk_imgs(self.root / "b.pdf", uri="https://evil.example/other")
        r = verify_documents(a, b)
        self.assertFalse(r["objects"]["links"]["passed"])
        self.assertFalse(r["objects"]["passed"])
        self.assertFalse(r["summary"]["passed"])
        self.assertIn("B45", r["binning"]["all_bins"])

    def test_inventory_extraction_errors_fail_closed(self) -> None:
        inv = {
            "images": {"placements": 0, "area_pt2": 0.0, "items": []},
            "drawings": {"total": 0, "curved": 0, "filled": 0, "straight": 0},
            "links": 0, "annots": 0,
        }
        bad = dict(inv, extraction_errors=[{"page": 1, "kind": "drawings", "error": "boom"}])
        ci = compare_inventory(bad, dict(inv))
        self.assertFalse(ci["passed"])
        # End-to-end: a raising get_drawings on one page must not silently pass.
        a = self._mk_imgs(self.root / "ok.pdf")
        with mock.patch.object(fitz.Page, "get_drawings", side_effect=RuntimeError("decode fail")):
            r = verify_documents(a, a)
        self.assertFalse(r["objects"]["passed"])
        self.assertFalse(r["summary"]["passed"])


class RepairScopeAndHygieneTests(unittest.TestCase):
    def test_repair_only_changes_math_not_inline_code_or_prose(self) -> None:
        md = (
            "Prose mentions `\\not=` and plain \\not= outside math.\n"
            "Formula $a \\not= b$ and $c \\mskip 4mu d$.\n"
            "Inline `\\mskip 4mu` code.\n"
            "~~~\n\\not=\n~~~\n"
        )
        out, applied = normalize_md_math_text(md)
        self.assertIn("`\\not=`", out)
        self.assertIn("plain \\not= outside math", out)
        self.assertIn("$a \\neq b$", out)
        self.assertIn("`\\mskip 4mu`", out)
        self.assertIn("~~~\n\\not=\n~~~", out)
        self.assertIn("not_equals", applied)

    def test_no_temp_dir_leak_for_plain_pdf_verification(self) -> None:
        import tempfile as tf
        td = Path(tf.gettempdir())
        before = set(td.glob("verify-v2-*"))
        with tf.TemporaryDirectory() as work:
            p = _pdf_lines(Path(work) / "a.pdf", [("Simple body text here.", 72, 100, 12, "tiro")])
            verify_documents(p, p)
            verify_documents(p, p, check_objects=False)
        after = set(td.glob("verify-v2-*"))
        self.assertEqual(after, before)

    def test_b44_does_not_mask_prose_substitution(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            a = _pdf_lines(root / "a.pdf", [("Hello world", 72, 100, 12, "tiro")])
            b = _pdf_lines(root / "b.pdf", [("Hello wurld", 72, 100, 12, "tiro")])
            ot = root / "o.tex"; ot.write_text(r"\begin{document}$\frac{a}{b}$\end{document}", encoding="utf-8")
            rt = root / "r.tex"; rt.write_text(r"\begin{document}$\frac{a}{c}$\end{document}", encoding="utf-8")
            r = verify_documents(a, b, tex_path=rt, ref_tex_path=ot)
            self.assertIn(r["binning"]["soft_bin"], ("B40", "B41"))
            self.assertFalse(r["summary"]["passed"])


if __name__ == "__main__":
    unittest.main()
