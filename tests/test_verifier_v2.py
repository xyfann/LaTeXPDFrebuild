"""Tests for verifier v2 (content/style/objects/artifacts)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pymupdf as fitz

from latexpdfrebuild.verification import verify_documents
from latexpdfrebuild.verification.artifacts import (
    audit_markdown,
    audit_tex,
    estimate_tokens,
)
from latexpdfrebuild.verification.profile import inventory_pdf
from latexpdfrebuild.verification.stream import compare_streams
from latexpdfrebuild.verification.tokens import (
    canonical_text,
    make_token,
    size_tier,
)


def _tok(text, *, page=1, font="CMR12", size=12.0, body=12.0, x=0.0, y=0.0, gid=1):
    return make_token(
        page=page, gid=gid, raw=text, font=font, size=size, x=x, y=y, body_size=body,
    )


class StyleClassificationTests(unittest.TestCase):
    def test_font_family_is_collapsed_but_weight_and_slant_remain(self):
        cmbx = _tok("A", font="CMBX12")
        lmbold = _tok("A", font="LMRoman10-Bold")
        self.assertEqual(cmbx.weight, "bold")
        self.assertEqual(lmbold.weight, "bold")
        self.assertEqual(cmbx.style_key, lmbold.style_key)

        cmti = _tok("A", font="CMTI12")
        lmitalic = _tok("A", font="LMRoman10-Italic")
        self.assertEqual(cmti.slant, "italic")
        self.assertEqual(lmitalic.slant, "italic")
        self.assertEqual(cmti.style_key, lmitalic.style_key)

        normal = _tok("A", font="CMR12")
        self.assertEqual(normal.weight, "normal")
        self.assertNotEqual(normal.style_key, cmbx.style_key)

    def test_family_and_caps_classes(self):
        self.assertEqual(_tok("x", font="CMSS10").family, "sans")
        self.assertEqual(_tok("x", font="CMTT10").family, "mono")
        self.assertEqual(_tok("x", font="MSBM10").family, "bb")
        self.assertEqual(_tok("x", font="EUFM10").family, "frak")
        self.assertTrue(_tok("A", font="CMCSC10").caps)
        self.assertEqual(_tok("x", font="CMMI12").slant, "italic")

    def test_size_tiers_are_relative_not_absolute(self):
        self.assertEqual(size_tier(12.0, 12.0), "body")
        self.assertEqual(size_tier(10.95, 12.0), "body")
        # 7.67 vs 8.00 around an 11pt body are both script tier.
        self.assertEqual(size_tier(7.67, 10.95), "script")
        self.assertEqual(size_tier(8.00, 10.95), "script")
        self.assertEqual(size_tier(17.28, 12.0), "large")

    def test_unicode_math_alphabet_folds_to_base_with_style(self):
        text, weight, slant, family = canonical_text("\U0001D400")  # bold A
        self.assertEqual((text, weight, slant, family), ("A", "bold", "roman", "serif"))
        text, weight, slant, family = canonical_text("\U0001D465")  # italic x
        self.assertEqual((text, weight, slant, family), ("x", "normal", "italic", "serif"))
        text, weight, slant, family = canonical_text("ℝ")
        self.assertEqual((text, family), ("R", "bb"))
        self.assertEqual(canonical_text("∶")[0], ":")


class StreamCompareTests(unittest.TestCase):
    def test_reflow_and_font_family_swap_pass(self):
        original = [
            _tok("A", page=1, font="CMBX12", gid=1),
            _tok("B", page=1, font="CMTI12", gid=2),
            _tok("c", page=1, font="CMR12", gid=3),
        ]
        rebuilt = [
            _tok("A", page=1, font="LMRoman-Bold", gid=11),
            _tok("B", page=2, font="LMRoman-Italic", gid=12),
            _tok("c", page=2, font="LMRoman-Regular", gid=13),
        ]
        r = compare_streams(original, rebuilt)
        self.assertTrue(r["content"]["passed"])
        self.assertTrue(r["style"]["passed"], r["style"])

    def test_missing_token_fails_content(self):
        original = [_tok("A", gid=1), _tok("B", gid=2), _tok("C", gid=3)]
        rebuilt = [_tok("A", gid=1), _tok("C", gid=3)]
        r = compare_streams(original, rebuilt)
        self.assertFalse(r["content"]["passed"])
        self.assertEqual(r["content"]["missing_count"], 1)
        self.assertEqual(r["content"]["first_divergence"]["kind"], "missing")

    def test_substitution_reports_both(self):
        original = [_tok("x", gid=1), _tok("2", gid=2, font="CMMI8", size=8.4)]
        rebuilt = [_tok("x", gid=1), _tok("3", gid=2, font="CMMI8", size=8.4)]
        r = compare_streams(original, rebuilt)
        self.assertFalse(r["content"]["passed"])
        self.assertEqual(r["content"]["substitution_count"], 1)
        self.assertEqual(r["content"]["substitutions"][0]["original"]["text"], "2")

    def test_bold_lost_fails_style_only(self):
        original = [_tok("T", font="CMBX12", gid=1), _tok("h", font="CMBX12", gid=2)]
        rebuilt = [_tok("T", font="CMR12", gid=1), _tok("h", font="CMR12", gid=2)]
        r = compare_streams(original, rebuilt)
        self.assertTrue(r["content"]["passed"])
        self.assertFalse(r["style"]["passed"])
        self.assertEqual(r["style"]["by_field"]["weight"], 2)

    def test_size_tier_change_fails_style(self):
        original = [_tok("x", gid=1), _tok("2", gid=2, size=8.4)]
        rebuilt = [_tok("x", gid=1), _tok("2", gid=2, size=12.0)]
        r = compare_streams(original, rebuilt)
        self.assertTrue(r["content"]["passed"])
        self.assertFalse(r["style"]["passed"])
        self.assertEqual(r["style"]["by_field"]["size_tier"], 1)


class PdfPairTests(unittest.TestCase):
    def _make_pdf(self, path, pages):
        doc = fitz.open()
        for items in pages:
            page = doc.new_page(width=595, height=842)
            for text, x, y, font, size in items:
                page.insert_text((x, y), text, fontname=font, fontsize=size)
        doc.save(path)
        doc.close()

    def test_page_break_and_line_break_changes_pass(self):
        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "a.pdf"
            b = Path(td) / "b.pdf"
            self._make_pdf(a, [
                [("Hello world", 72, 100, "tiro", 12), ("Second line", 72, 130, "tiro", 12)],
            ])
            self._make_pdf(b, [
                [("Hello", 72, 80, "tiro", 12), ("world", 130, 80, "tiro", 12)],
                [("Second", 72, 80, "tiro", 12), ("line", 140, 80, "tiro", 12)],
            ])
            r = verify_documents(a, b)
            self.assertTrue(r["content"]["passed"], r["content"])
            self.assertTrue(r["style"]["passed"], r["style"])
            # Layout reflow may move line pitch/margins into conditional H2; it
            # must never fail content or style gates.
            self.assertIn(r["summary"]["verdict"], ("pass", "conditional"), r["summary"])

    def test_bold_lost_in_rebuilt_pdf_fails(self):
        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "a.pdf"
            b = Path(td) / "b.pdf"
            self._make_pdf(a, [[("Theorem", 72, 100, "tibo", 12), (" text", 140, 100, "tiro", 12)]])
            self._make_pdf(b, [[("Theorem", 72, 100, "tiro", 12), (" text", 140, 100, "tiro", 12)]])
            r = verify_documents(a, b)
            self.assertTrue(r["content"]["passed"])
            self.assertFalse(r["style"]["passed"])
            self.assertEqual(r["style"]["by_field"]["weight"], 7)

    def test_running_header_and_page_number_ignored_across_page_count(self):
        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "a.pdf"
            b = Path(td) / "b.pdf"
            self._make_pdf(a, [
                [("RUNNING HEADER", 72, 30, "tiro", 10), ("Body one", 72, 100, "tiro", 12), ("1", 290, 810, "tiro", 10)],
                [("RUNNING HEADER", 72, 30, "tiro", 10), ("Body two", 72, 100, "tiro", 12), ("2", 290, 810, "tiro", 10)],
            ])
            self._make_pdf(b, [
                [("RUNNING HEADER", 72, 30, "tiro", 10), ("Body one", 72, 100, "tiro", 12), ("1", 290, 810, "tiro", 10)],
                [("RUNNING HEADER", 72, 30, "tiro", 10), ("Body two", 72, 100, "tiro", 12), ("2", 290, 810, "tiro", 10)],
                [("RUNNING HEADER", 72, 30, "tiro", 10), ("3", 290, 810, "tiro", 10)],
            ])
            r = verify_documents(a, b)
            self.assertEqual(r["content"]["original_tokens"], 14)  # "Body one" + "Body two"
            self.assertEqual(r["content"]["rebuilt_tokens"], 14)
            self.assertTrue(r["content"]["passed"], r["content"])
            self.assertTrue(r["summary"]["passed"], r["summary"])

    def test_footer_page_number_outside_nine_percent_zone_ignored(self):
        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "a.pdf"
            b = Path(td) / "b.pdf"
            # Footer sits at 20% of page height from the bottom (large bottom margin).
            self._make_pdf(a, [
                [("Body line one", 72, 100, "tiro", 12), ("Body line two", 72, 130, "tiro", 12), ("1", 290, 676, "tiro", 10)],
            ])
            self._make_pdf(b, [
                [("Body line one", 72, 100, "tiro", 12), ("Body line two", 72, 130, "tiro", 12), ("1", 290, 676, "tiro", 10)],
                [("2", 290, 676, "tiro", 10)],
            ])
            r = verify_documents(a, b)
            self.assertEqual(r["content"]["original_tokens"], 22)
            self.assertEqual(r["content"]["rebuilt_tokens"], 22)
            self.assertTrue(r["content"]["passed"], r["content"])
            self.assertTrue(r["summary"]["passed"], r["summary"])

    def test_numeric_content_line_near_body_is_not_filtered(self):
        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "a.pdf"
            self._make_pdf(a, [
                [("Count:", 72, 100, "tiro", 12), ("42", 72, 116, "tiro", 12)],
            ])
            r = verify_documents(a, a)
            self.assertEqual(r["content"]["original_tokens"], 8)  # "Count:" + "42"
            self.assertTrue(r["content"]["passed"])

    def test_dropped_image_fails_objects(self):
        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "a.pdf"
            b = Path(td) / "b.pdf"
            pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 16, 16))
            pix.clear_with(200)
            doc = fitz.open()
            p = doc.new_page(width=595, height=842)
            p.insert_text((72, 100), "Figure", fontname="tiro", fontsize=12)
            p.insert_image(fitz.Rect(72, 120, 152, 200), pixmap=pix)
            doc.save(a)
            doc.close()
            self._make_pdf(b, [[("Figure", 72, 100, "tiro", 12)]])
            self.assertEqual(inventory_pdf(str(a))["images"]["placements"], 1)
            self.assertEqual(inventory_pdf(str(b))["images"]["placements"], 0)
            r = verify_documents(a, b)
            self.assertTrue(r["content"]["passed"])
            self.assertFalse(r["objects"]["images"]["passed"])
            self.assertFalse(r["summary"]["passed"])


class ArtifactAuditTests(unittest.TestCase):
    def test_tex_audit_semantic_vs_layout_clone(self):
        semantic = (
            "\\documentclass{article}\n\\begin{document}\n"
            "\\section{Intro}\n\\begin{theorem}For all $x$, $x^2\\ge 0$.\\end{theorem}\n"
            "\\begin{itemize}\\item one\\end{itemize}\n\\end{document}\n"
        )
        a = audit_tex(semantic)
        self.assertTrue(a["syntax_ok"])
        self.assertGreaterEqual(a["structure"]["section_commands"], 1)
        self.assertEqual(a["structure"]["semantic_environments"].get("theorem"), 1)
        self.assertEqual(a["layout"]["total"], 0)

        clone = (
            "\\documentclass{article}\n\\begin{document}\n"
            + "".join(f"\\noindent\\makebox[20pt][l]{{x}}\\hspace*{{2pt}}\\kern1pt\n" for _ in range(25))
            + "\\end{document}\n"
        )
        c = audit_tex(clone)
        self.assertTrue(c["syntax_ok"])
        self.assertGreaterEqual(c["layout"]["total"], 50)
        self.assertTrue(c["layout"]["is_layout_clone_like"])

    def test_tex_unbalanced_detected(self):
        bad = "\\documentclass{article}\\begin{document}\\begin{itemize}\\item x\\end{document}"
        a = audit_tex(bad)
        self.assertFalse(a["syntax_ok"])
        self.assertFalse(a["environments"]["ok"])
        self.assertFalse(audit_tex("\\begin{document} $x \\end{document}")["math_delimiters"]["ok"])

    def test_markdown_audit_structure_and_katex_risk(self):
        md = (
            "# Title\n\nSome $x^2$ inline math.\n\n$$\n\\frac{a}{b}\n$$\n\n"
            "| A | B |\n|---|---|\n| 1 | 2 |\n\n- item\n"
        )
        m = audit_markdown(md)
        self.assertTrue(m["passed"], m)
        self.assertEqual(m["structure"]["heading_total"], 1)
        self.assertEqual(m["structure"]["display_math"], 1)
        self.assertEqual(m["structure"]["inline_math"], 1)
        self.assertGreaterEqual(m["structure"]["tables"], 1)
        risky = audit_markdown("$$\na \\mskip 4mu b\n$$")
        self.assertFalse(risky["passed"])
        self.assertGreater(risky["katex"]["risk_total"], 0)
        unbalanced = audit_markdown("inline $x + 1")
        self.assertFalse(unbalanced["syntax_ok"])

    def test_token_estimate_basic(self):
        t = estimate_tokens("你好 world")
        self.assertEqual(t["cjk_chars"], 2)
        self.assertGreaterEqual(t["approx_tokens"], 3)
        self.assertEqual(estimate_tokens("")["approx_tokens"], 0)


if __name__ == "__main__":
    unittest.main()
