import tempfile
import unittest
from pathlib import Path

import pymupdf as fitz

from types import SimpleNamespace
from latexpdfrebuild.analyze import PageAnalysis, Region, Row, _map_ot_math_glyph, normalise_lm_unicodes
from latexpdfrebuild.diagram import _direction
from latexpdfrebuild.document import NotLatexGeneratedError, _is_latex_generated, inspect_pdf
from latexpdfrebuild.emit import LayoutMetrics, normalise_math_latex, render_document_latex, restore_matrix_ampersands
from latexpdfrebuild.markdown import _md_row, markdown_math, render_markdown
from latexpdfrebuild.verify import Token, _filter_math_rules, audit_markdown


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

    def test_filter_math_rules_ignores_table_borders_only(self):
        body_tok = [Token(text="R", font="CMMI12", size=12.0, x=100.0, y=500.0)]
        table_rules = [
            (205.4, 490.3, 205.8, 504.3, 0.4),   # vertical table rule
            (205.6, 504.3, 398.9, 504.7, 0.4),   # wide horizontal table rule
            (180.0, 420.0, 205.0, 420.5, 0.4),   # genuine short fraction bar
        ]
        kept = _filter_math_rules(table_rules, body_tok)
        self.assertEqual(kept, [(180.0, 420.0, 205.0, 420.5, 0.4)])
        xy_tok = [Token(text="", font="XYCMAT-Medium", size=10.0, x=200.0, y=500.0)]
        self.assertEqual(_filter_math_rules(table_rules, xy_tok), table_rules)

    def test_restore_matrix_ampersands_and_markdown_math(self):
        raw = r"\lbrace \bigl(\begin{smallmatrix} 0 \mskip 5.193mu 0 \\ a \mskip 4.999mu 0 \end{smallmatrix}\bigr) \vert a \in K \rbrace"
        restored = restore_matrix_ampersands(raw)
        self.assertIn("0 & 0", restored)
        self.assertIn("a & 0", restored)
        # Do not insert & beside binary operators
        self.assertEqual(restore_matrix_ampersands(r"\begin{matrix} a \mskip 4.5mu + b \end{matrix}"),
                         r"\begin{matrix} a \mskip 4.5mu + b \end{matrix}")
        self.assertEqual(markdown_math(r"R / \mskip 3.0mu \ker(\sigma) \mapstochar \to R' \not = 0"),
                         r"R / \ker(\sigma) \mapsto R' \neq 0")
        self.assertEqual(markdown_math(r"m \equiv 1 (\mathrm{mo} \mathrm{d} 4)"),
                         r"m \equiv 1 (\bmod 4)")
        self.assertEqual(markdown_math(r"x \in G , \mathit{f} \mathit{o} \mathit{r} \mathit{a} \mathit{l} \mathit{l} y"),
                         r"x \in G , \text{for all} y")
        self.assertEqual(markdown_math(r"N \lhd G \rhd H , R \mathrm{\llbracket } x \mathrm{\rrbracket } , K \lhook \to F , 1\text{\normalsize\textit{-}}1"),
                         r"N \vartriangleleft G \vartriangleright H , R [\![ x ]\!] , K \hookrightarrow F , 1\text{-}1")

    def test_md_row_coalesces_adjacent_math_only(self):
        r1 = Region(id=1, page=1, style="inline", bbox=(10.0, 100.0, 22.0, 110.0),
                    glyph_ids=[], latex="R_{1}", confidence=1.0, structural_confidence=1.0,
                    spacing_confidence=1.0, reps_y=100.0, reps_x=10.0)
        r2 = Region(id=2, page=1, style="inline", bbox=(25.0, 100.0, 34.0, 110.0),
                    glyph_ids=[], latex="=", confidence=1.0, structural_confidence=1.0,
                    spacing_confidence=1.0, reps_y=100.0, reps_x=25.0)
        r3 = Region(id=3, page=1, style="inline", bbox=(37.0, 100.0, 65.0, 110.0),
                    glyph_ids=[], latex=r"\mathrm{M}_{2}(K)", confidence=1.0,
                    structural_confidence=1.0, spacing_confidence=1.0, reps_y=100.0, reps_x=37.0)
        row = SimpleNamespace(baseline=100.0, items=[r1, r2, r3])
        self.assertEqual(_md_row(row, 12.0), r"$R_{1} = \mathrm{M}_{2}(K)$")
        r_far = Region(id=4, page=1, style="inline", bbox=(120.0, 100.0, 130.0, 110.0),
                       glyph_ids=[], latex="S", confidence=1.0, structural_confidence=1.0,
                       spacing_confidence=1.0, reps_y=100.0, reps_x=120.0)
        row_far = SimpleNamespace(baseline=100.0, items=[r1, r_far])
        self.assertEqual(_md_row(row_far, 12.0), r"$R_{1}$ $S$")

    def test_audit_markdown(self):
        clean = audit_markdown("# Title\n\nLet $\\underline{u} \\in \\mathbb{N}^n$, $x \\mapsto y \\neq 0$ and $\\bigl(\\begin{smallmatrix} 0 & 0 \\\\ a & 0 \\end{smallmatrix}\\bigr)$.\n")
        self.assertTrue(clean["md_clean"])
        self.assertEqual(clean["total_defects"], 0)
        dirty = audit_markdown("Bad $a \\mskip 3.0mu b \\mapstochar \\to c \\not = d$, $\\underline{1 +}$, and $\\begin{smallmatrix} 0 0 \\\\ a 0 \\end{smallmatrix}$.\n")
        self.assertFalse(dirty["md_clean"])
        self.assertGreaterEqual(dirty["total_defects"], 5)

    def test_cjk_preamble_and_narrow_margin_markdown(self):
        self.assertEqual(normalise_math_latex(r"\bigcap_{\mathfrak{q}\ \mathrm{素}}"),
                         r"\bigcap_{\mathfrak{q}\ \text{素}}")
        r_disp = Region(id=1, page=1, style="display", bbox=(200.0, 65.0, 320.0, 78.0),
                        glyph_ids=[], latex="u a + v p^{n} = 1 ,", confidence=1.0,
                        structural_confidence=1.0, spacing_confidence=1.0, reps_y=68.3, reps_x=200.0)
        g_cjk = SimpleNamespace(id=1, unicode="解", x=70.0, y=760.0, width=12.0, height=12.0,
                                size=12.0, font=SimpleNamespace(base_name="SimSun", family=None))
        r_pgnum = Row(baseline=40.0, items=[
            SimpleNamespace(id=2, unicode="1", x=290.0, y=40.0, width=6.0, height=10.0,
                            size=10.0, font=SimpleNamespace(base_name="CMR10", family="cmr"))
        ])
        pa = PageAnalysis(page=1, width=597.5, height=845.0, glyphs=[g_cjk], rules=[], regions=[r_disp],
                          rows=[Row(baseline=760.0, items=[g_cjk]), Row(baseline=68.3, items=[r_disp]), r_pgnum],
                          warnings=[])
        tex = render_document_latex([pa], LayoutMetrics(left=68.0, text_width=460.0, page_width=597.5, page_height=845.0, body_size=12.0))
        self.assertIn(r"\usepackage[UTF8]{ctex}", tex)
        md = render_markdown([pa], {}, source_name="sample.pdf", body_size=12.0)
        self.assertIn("u a + v p^{n} = 1", md)
        self.assertNotIn("\n\n1\n", md)

    def test_markdown_table_multiline_title_and_cross_page_join(self):
        def _tg(gid, ch, x, y, sz=12.0, fam="lmr", base="LMRoman12-Regular"):
            return SimpleNamespace(id=gid, unicode=ch, x=x, y=y, width=6.0, height=10.0,
                                   size=sz, font=SimpleNamespace(base_name=base, family=fam))
        title1 = Row(baseline=720.0, items=[_tg(1, "L", 72, 720, 14.0), _tg(2, "E", 78, 720, 14.0), _tg(3, "C", 84, 720, 14.0)])
        title2 = Row(baseline=702.0, items=[_tg(4, "T", 72, 702, 14.0), _tg(5, "W", 78, 702, 14.0), _tg(6, "O", 84, 702, 14.0)])
        tbl_rules = [
            SimpleNamespace(x0=190.0, y0=500.0, x1=190.4, y1=520.0),
            SimpleNamespace(x0=190.0, y0=480.0, x1=190.4, y1=500.0),
        ]
        tbl_r1 = Row(baseline=505.0, items=[_tg(7, "A", 120, 505), _tg(8, "B", 240, 505)])
        tbl_r2 = Row(baseline=485.0, items=[_tg(9, "1", 120, 485), _tg(10, "2", 240, 485)])
        p1_end = Row(baseline=120.0, items=[_tg(11, "s", 72, 120), _tg(12, "o", 79, 120),
                                            Region(id=1, page=1, style="inline", bbox=(90.0, 120.0, 110.0, 130.0),
                                                   glyph_ids=[], latex="x =", confidence=1.0, structural_confidence=1.0,
                                                   spacing_confidence=1.0, reps_y=120.0, reps_x=90.0)])
        p2_start = Row(baseline=700.0, items=[Region(id=2, page=2, style="inline", bbox=(72.0, 700.0, 90.0, 710.0),
                                                     glyph_ids=[], latex="y .", confidence=1.0, structural_confidence=1.0,
                                                     spacing_confidence=1.0, reps_y=700.0, reps_x=72.0)])
        pa1 = PageAnalysis(page=1, width=600.0, height=800.0,
                           glyphs=[_tg(i, "x", 72, 720) for i in range(1, 13)],
                           rules=tbl_rules, regions=[], rows=[title1, title2, tbl_r1, tbl_r2, p1_end])
        pa2 = PageAnalysis(page=2, width=600.0, height=800.0, glyphs=[], rules=[], regions=[], rows=[p2_start])
        md = render_markdown([pa1, pa2], {}, source_name="t.pdf", body_size=12.0)
        self.assertIn("# LEC TWO", md)
        self.assertIn("| A | B |\n| --- | --- |\n| 1 | 2 |", md)
        self.assertIn("so $x = y .$", md)

    def test_unicode_math_booktabs_eqtag_and_codeblock(self):
        self.assertEqual(_map_ot_math_glyph("\u210e")[:4], ("cmmi", "OML", "italic", "h"))
        self.assertEqual(_map_ot_math_glyph("∈")[:4], ("cmsy", "OMS", "normal", "element"))
        self.assertEqual(_map_ot_math_glyph("⩾")[:4], ("amsa", "AMSA", "normal", "greaterorequalslant"))
        def _g(gid, ch, x, y, fam="lmr", base="LMRoman12-Regular"):
            return SimpleNamespace(id=gid, unicode=ch, x=x, y=y, width=6.0, height=10.0,
                                   size=12.0, font=SimpleNamespace(base_name=base, family=fam))
        bt_rules = [
            SimpleNamespace(x0=70.0, y0=600.0, x1=320.0, y1=601.0),
            SimpleNamespace(x0=70.0, y0=540.0, x1=320.0, y1=541.0),
        ]
        hdr = Row(baseline=585.0, items=[_g(1, "X", 80, 585), _g(2, "Y", 220, 585)])
        r1 = Row(baseline=555.0, items=[_g(3, "1", 80, 555), _g(4, "2", 220, 555)])
        eq_row = Row(baseline=480.0, items=[
            Region(id=1, page=1, style="display", bbox=(200.0, 475.0, 280.0, 490.0),
                   glyph_ids=[], latex="a = b", confidence=1.0, structural_confidence=1.0,
                   spacing_confidence=1.0, reps_y=480.0, reps_x=200.0),
            _g(5, "(", 480, 480), _g(6, "1", 486, 480), _g(7, ")", 492, 480),
        ])
        c1 = Row(baseline=400.0, items=[_g(8, "x", 72, 400, fam="cmtt", base="CMTT12"), _g(9, "=", 80, 400, fam="cmtt", base="CMTT12")])
        c2 = Row(baseline=385.0, items=[_g(10, "y", 72, 385, fam="cmtt", base="CMTT12"), _g(11, ";", 80, 385, fam="cmtt", base="CMTT12")])
        pa = PageAnalysis(page=1, width=600.0, height=800.0, glyphs=[], rules=bt_rules, regions=[],
                          rows=[hdr, r1, eq_row, c1, c2])
        md = render_markdown([pa], {}, source_name="bt.pdf", body_size=12.0)
        self.assertIn("| X | Y |\n| --- | --- |\n| 1 | 2 |", md)
        self.assertIn(r"a = b \tag{1}", md)
        self.assertIn("```\nx=\ny;\n```", md)
        diag_sq = Row(baseline=300.0, items=[
            Region(id=2, page=1, style="diagram", bbox=(100.0, 250.0, 260.0, 320.0),
                   glyph_ids=[], latex=r"\xymatrix@C=25.00pt@R=25.00pt{ R \ar[r]^{\sigma} \ar[d] & S \ar[d] \\ T \ar[r]^{\bar{\sigma}} & U }",
                   confidence=1.0, structural_confidence=1.0, spacing_confidence=1.0, reps_y=300.0, reps_x=100.0),
        ])
        diag_tri = Row(baseline=200.0, items=[
            Region(id=3, page=1, style="diagram", bbox=(100.0, 150.0, 260.0, 220.0),
                   glyph_ids=[], latex=r"\xymatrix@C=25.00pt@R=25.00pt{ S \ar[rr]^{\varphi} \ar[dr]_{\pi} & & T \\ & S / \sim \ar[ur]^{\bar{\varphi}} & }",
                   confidence=1.0, structural_confidence=1.0, spacing_confidence=1.0, reps_y=200.0, reps_x=100.0),
        ])
        pa_d = PageAnalysis(page=1, width=600.0, height=800.0, glyphs=[], rules=[], regions=[], rows=[diag_sq, diag_tri])
        md_d = render_markdown([pa_d], {}, source_name="d.pdf", body_size=12.0)
        self.assertIn("\\begin{CD}\nR @>{\\sigma}>> S", md_d)
        self.assertIn("\\begin{array}{ccc}\nS & \\xrightarrow{\\;\\;\\varphi\\;\\;} & T", md_d)
        self.assertNotIn("\\xymatrix", md_d)


if __name__ == "__main__":
    unittest.main()
