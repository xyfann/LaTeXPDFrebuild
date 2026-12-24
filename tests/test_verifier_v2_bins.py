"""Tests for verifier v2 ATE binning, scoring, retest, batch and HTML."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import pymupdf as fitz

from latexpdfrebuild import cli
from latexpdfrebuild.verification import (
    verify_batch,
    verify_documents,
    write_report_html,
)
from latexpdfrebuild.verification.binning import evaluate_bins
from latexpdfrebuild.verification.mathast import (
    MathParseError,
    compare_tex_math_sources,
    extract_tex_math,
    parse_math,
)
from latexpdfrebuild.verification.repair import normalize_md_math_text
from latexpdfrebuild.verification.selftest import run_selftest
from latexpdfrebuild.verification.stream import compare_streams
from latexpdfrebuild.verification.tokens import make_token


class MathAstTests(unittest.TestCase):
    def test_equivalent_forms_canonicalize(self):
        self.assertEqual(parse_math(r"\left(\frac{a}{b}\right)"), parse_math(r"(\frac{a}{b})"))
        self.assertEqual(parse_math(r"a \not= b"), parse_math(r"a \neq b"))
        self.assertEqual(parse_math(r"a \le b"), parse_math(r"a \leq b"))
        self.assertNotEqual(parse_math(r"x^{2}"), parse_math(r"x_{2}"))

    def test_matrix_and_sqrt_parse(self):
        a = parse_math(r"\begin{pmatrix} 1 & 2 \\ 3 & 4 \end{pmatrix}")
        self.assertEqual(a[0], "Grid")
        self.assertEqual(len(a[2]), 2)
        self.assertEqual(len(a[2][0]), 2)
        s = parse_math(r"\sqrt[3]{x}")
        self.assertEqual(s[0], "Sqrt")
        self.assertEqual(s[1], ("Char", "3"))

    def test_invalid_math_raises(self):
        with self.assertRaises(MathParseError):
            parse_math(r"\begin{pmatrix} a & b \end{array}")
        with self.assertRaises(MathParseError):
            parse_math("{a")

    def test_extract_and_compare_sources(self):
        tex = r"Inline $a^2$ and display \[ \frac{x}{y} \] plus \begin{equation}\sum_{i=1}^n i\label{e1}\end{equation}"
        self.assertEqual(len(extract_tex_math(tex)), 3)
        same = compare_tex_math_sources(tex, tex)
        self.assertEqual(same["exact_formula_rate"], 1.0)
        diff = compare_tex_math_sources(tex, tex.replace(r"\frac{x}{y}", r"\frac{x}{z}"))
        self.assertEqual(diff["exact_formula_count"], 2)
        self.assertLess(diff["mean_ast_similarity"], 1.0)


class BinningRulesTests(unittest.TestCase):
    def test_script_bin_has_priority_over_generic_text_missing(self):
        content = {
            "status": "fail", "passed": False, "original_tokens": 10, "rebuilt_tokens": 10,
            "matched": 8, "missing_count": 1, "extra_count": 1, "substitution_count": 0,
            "same_multiset": False, "missing": [], "extra": [], "substitutions": [],
        }
        report = {
            "content": content,
            "spatial": {"status": "fail", "passed": False, "mismatch_count": 1, "role_counter_equal": False},
            "objects": {"status": "pass", "passed": True},
            "style": {"status": "pass", "mismatch_count": 0, "by_field": {}},
            "scores": {"composite": 80.0},
            "summary": {"hard_gates_passed": False, "dimensions": {}},
            "_facts": {"not_run": []},
        }
        b = evaluate_bins(report, profile="ai_read", overrides={"spatial_script_hard_gate": True})
        self.assertEqual(b["soft_bin"], "B43")
        self.assertEqual(b["hard_bin"], "H4")
        self.assertTrue(any(x["code"] == "B41" for x in b["secondary_bins"]))

    def test_abort_bin_has_top_priority_and_is_h5(self):
        b = evaluate_bins({
            "abort": "RuntimeError: boom",
            "summary": {"hard_gates_passed": False, "dimensions": {}},
            "_facts": {"not_run": ["content"]},
        })
        self.assertEqual(b["soft_bin"], "B99")
        self.assertEqual(b["hard_bin"], "H5")
        self.assertEqual(b["disposition"], "abort")

    def test_bin_hard_overrides_cannot_promote_failing_bin_to_h1(self):
        report = {
            "content": {"status": "fail", "passed": False, "original_tokens": 10, "rebuilt_tokens": 10, "matched": 9, "missing_count": 1, "extra_count": 0, "substitution_count": 0, "same_multiset": False},
            "style": {"status": "pass", "mismatch_count": 0, "by_field": {}},
            "spatial": {"status": "pass", "passed": True},
            "objects": {"status": "pass", "passed": True},
            "summary": {"hard_gates_passed": False, "dimensions": {}},
            "_facts": {"not_run": []},
        }
        b = evaluate_bins(report, overrides={"bin_hard_overrides": {"B41": "H1", "B10": "H1"}})
        self.assertEqual(b["soft_bin"], "B41")
        self.assertNotEqual(b["hard_bin"], "H1")
        self.assertEqual(b["hard_bin"], "H4")
        self.assertTrue(b["override_warnings"])
        self.assertEqual(b["override_warnings"][0]["requested"], "H1")

    def test_h1_requires_hard_gates_passed_even_without_failing_bins(self):
        report = {
            "content": {"status": "pass", "passed": True, "original_tokens": 10, "rebuilt_tokens": 10, "matched": 10, "missing_count": 0, "extra_count": 0, "substitution_count": 0, "same_multiset": True},
            "style": {"status": "pass", "mismatch_count": 0, "by_field": {}},
            "spatial": {"status": "pass", "passed": True},
            "objects": {"status": "pass", "passed": True},
            "scores": {"composite": 100.0},
            "summary": {"hard_gates_passed": False, "dimensions": {}},
            "_facts": {"not_run": []},
        }
        b = evaluate_bins(report)
        self.assertNotEqual(b["hard_bin"], "H1")
        self.assertEqual(b["soft_bin"], "B89")

    def test_pure_reorder_is_b42_even_when_decomposed_into_del_ins(self):
        a = [make_token(page=1, gid=i, raw=ch, font="CMR12", size=12.0, x=i * 1.0, y=500.0, body_size=12.0) for i, ch in enumerate("abcdefgh")]
        b_txt = "defghabc"
        b_toks = [make_token(page=1, gid=i + 100, raw=ch, font="CMR12", size=12.0, x=i * 1.0, y=500.0, body_size=12.0) for i, ch in enumerate(b_txt)]
        r = compare_streams(a, b_toks)
        self.assertFalse(r["content"]["passed"])
        self.assertTrue(r["content"]["same_multiset"])
        b = evaluate_bins({
            "content": r["content"],
            "style": {"status": "pass", "mismatch_count": 0, "by_field": {}},
            "spatial": {"status": "pass", "passed": True},
            "objects": {"status": "pass", "passed": True},
            "summary": {"hard_gates_passed": False, "dimensions": {}},
            "_facts": {"not_run": []},
        })
        self.assertEqual(b["soft_bin"], "B42")


class EndToEndBinningTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.orig_pdf = self._pdf(self.root / "orig.pdf", lines=[
            ("Theorem statement and x", 72, 100, "tibo", 12),
            ("ordinary body text line two", 72, 125, "tiro", 12),
        ], with_image=False)

    def tearDown(self):
        self.td.cleanup()

    @staticmethod
    def _pdf(path: Path, lines, with_image=False) -> Path:
        doc = fitz.open()
        p = doc.new_page(width=595, height=842)
        for text, x, y, font, size in lines:
            p.insert_text((x, y), text, fontname=font, fontsize=size)
        if with_image:
            pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 10, 10))
            pix.clear_with(100)
            p.insert_image(fitz.Rect(72, 200, 132, 260), pixmap=pix)
        doc.set_metadata({"producer": "pdfTeX-1.40.27", "creator": "LaTeX"})
        doc.save(str(path))
        doc.close()
        return path

    def test_profile_specific_binning_layout_clone(self):
        tex_path = self.root / "clone.tex"
        tex_path.write_text(
            "\\documentclass{article}\\begin{document}\n"
            + "".join(f"\\makebox[12pt]{{{ch}}}\\hspace*{{1pt}}" for ch in "Theoremstatementandx") + "\n\\end{document}",
            encoding="utf-8",
        )
        r_ai = verify_documents(self.orig_pdf, self.orig_pdf, tex_path=tex_path, profile="ai_read")
        r_vis = verify_documents(self.orig_pdf, self.orig_pdf, tex_path=tex_path, profile="visual")
        self.assertEqual(r_ai["binning"]["soft_bin"], "B22")
        self.assertEqual(r_ai["binning"]["hard_bin"], "H3")
        self.assertEqual(r_vis["binning"]["hard_bin"], "H1")

    def test_md_katex_retest_recovers_pass_without_overwriting_input(self):
        md_path = self.root / "sample.md"
        raw_md = "# Title\n\nFormula $a \\mskip 4mu b$ and $\\mathrm{mo}\\mathrm{d}$.\n"
        md_path.write_text(raw_md, encoding="utf-8")
        r0 = verify_documents(self.orig_pdf, self.orig_pdf, md_path=md_path, retest=False)
        self.assertEqual(r0["binning"]["soft_bin"], "B30")
        self.assertEqual(r0["binning"]["hard_bin"], "H3")

        r1 = verify_documents(self.orig_pdf, self.orig_pdf, md_path=md_path, retest=True, work_dir=self.root / "retest")
        self.assertTrue(r1["retest"]["triggered"])
        self.assertTrue(r1["retest"]["improved_pass"])
        self.assertEqual(r1["binning"]["hard_bin"], "H1")
        self.assertEqual(r1["retest"]["first_pass"]["soft_bin"], "B30")
        # Original file was not overwritten.
        self.assertEqual(md_path.read_text(encoding="utf-8"), raw_md)
        self.assertTrue(Path(r1["retest"]["repair"]["repaired_path"]).exists())

    def test_compile_failure_is_not_run_not_content_fail(self):
        bad_tex = self.root / "bad.tex"
        bad_tex.write_text("\\documentclass{article}\\begin{document}\n\\undefinedcommandxyz\n\\end{document}", encoding="utf-8")
        r = verify_documents(self.orig_pdf, None, tex_path=bad_tex, work_dir=self.root / "compile_bad")
        self.assertIsNotNone(r["compile"])
        self.assertFalse(r["compile"]["compiled"])
        self.assertEqual(r["binning"]["soft_bin"], "B46")
        self.assertEqual(r["binning"]["hard_bin"], "H4")
        self.assertEqual(r["content"]["status"], "not_run")
        self.assertIn("content", r["binning"]["not_run"])

    def test_compile_from_tex_succeeds(self):
        good_tex = self.root / "good.tex"
        good_tex.write_text(
            "\\documentclass[12pt]{article}\n\\begin{document}\n"
            "\\noindent {\\bfseries Theorem statement and x}\\par\n"
            "\\noindent ordinary body text line two\n\\end{document}\n",
            encoding="utf-8",
        )
        r = verify_documents(self.orig_pdf, None, tex_path=good_tex, work_dir=self.root / "compile_ok")
        self.assertTrue(r["compile"]["compiled"])
        self.assertTrue(Path(r["rebuilt"]["path"]).exists())
        # Original had no margins at x=72? Built-in tibo/tiro metrics differ from TeX; allow H1/H2 but never H4 on content.
        self.assertNotEqual(r["binning"]["soft_bin"], "B40")

    def test_skipped_objects_is_conditional_not_run(self):
        r = verify_documents(self.orig_pdf, self.orig_pdf, check_objects=False)
        self.assertEqual(r["binning"]["soft_bin"], "B23")
        self.assertEqual(r["binning"]["hard_bin"], "H2")
        self.assertFalse(r["summary"]["passed"])

    def test_invalid_input_and_abort_separated_from_converter_failure(self):
        r_missing = verify_documents(self.root / "does_not_exist.pdf", self.orig_pdf)
        self.assertEqual(r_missing["binning"]["hard_bin"], "H5")
        self.assertEqual(r_missing["binning"]["soft_bin"], "B90")
        self.assertEqual(r_missing["content"]["status"], "not_run")

        with mock.patch("latexpdfrebuild.verification.engine.extract_stream", side_effect=RuntimeError("injected")):
            r_abort = verify_documents(self.orig_pdf, self.orig_pdf)
        self.assertEqual(r_abort["binning"]["soft_bin"], "B99")
        self.assertEqual(r_abort["binning"]["hard_bin"], "H5")

    def test_ref_tex_diff_when_pdf_matches_is_source_style_diff_not_b44(self):
        ref_tex = self.root / "ref.tex"
        reb_tex = self.root / "reb.tex"
        ref_tex.write_text(r"\documentclass{article}\begin{document} $x^2 + \frac{a}{b}$ \end{document}", encoding="utf-8")
        reb_tex.write_text(r"\documentclass{article}\begin{document} $x^3 + \frac{a}{b}$ \end{document}", encoding="utf-8")
        r = verify_documents(self.orig_pdf, self.orig_pdf, tex_path=reb_tex, ref_tex_path=ref_tex)
        self.assertTrue(r["content"]["passed"])
        self.assertEqual(r["formula"]["ref_tex"]["status"], "source_style_diff")
        self.assertTrue(r["summary"]["source_style_diff"])
        self.assertIn("source_style_diff", r["summary"]["warnings"])
        self.assertNotIn("B44", r["binning"]["all_bins"])
        self.assertTrue(r["summary"]["passed"], r["summary"])
        self.assertIn(r["binning"]["soft_bin"], ("B10", "B11"))
        self.assertGreaterEqual(r["scores"]["components"]["formula"], 95.0)

    def test_ref_tex_diff_with_pdf_mismatch_still_triggers_b44(self):
        ref_tex = self.root / "ref2.tex"
        reb_tex = self.root / "reb2.tex"
        ref_tex.write_text(r"\documentclass{article}\begin{document} $x^2 + \frac{a}{b}$ \end{document}", encoding="utf-8")
        reb_tex.write_text(r"\documentclass{article}\begin{document} $x^3 + \frac{a}{b}$ \end{document}", encoding="utf-8")
        bad_pdf = self._pdf(self.root / "bad_ref.pdf", lines=[
            ("Theorem stateXent and x", 72, 100, "tibo", 12),
            ("ordinary body text line two", 72, 125, "tiro", 12),
        ])
        r = verify_documents(self.orig_pdf, bad_pdf, tex_path=reb_tex, ref_tex_path=ref_tex)
        self.assertFalse(r["content"]["passed"])
        self.assertEqual(r["formula"]["ref_tex"]["status"], "mismatch")
        self.assertIn("B44", r["binning"]["all_bins"])
        self.assertFalse(r["summary"]["passed"])
        self.assertEqual(r["binning"]["hard_bin"], "H4")

    def test_override_promotion_to_h1_cannot_make_failing_doc_pass(self):
        bad_pdf = self._pdf(self.root / "bad_override.pdf", lines=[
            ("Theorem stateXent and x", 72, 100, "tibo", 12),
            ("ordinary body text line two", 72, 125, "tiro", 12),
        ])
        r = verify_documents(
            self.orig_pdf, bad_pdf,
            overrides={"bin_hard_overrides": {"B41": "H1", "B40": "H1"}},
        )
        self.assertFalse(r["summary"]["hard_gates_passed"])
        self.assertNotEqual(r["binning"]["hard_bin"], "H1")
        self.assertFalse(r["summary"]["passed"])
        self.assertTrue(r["binning"]["override_warnings"])

    def test_html_report_contains_bin_and_defect_overlay(self):
        bad_pdf = self._pdf(self.root / "bad.pdf", lines=[
            ("Theorem stateXent and x", 72, 100, "tibo", 12),
            ("ordinary body text line two", 72, 125, "tiro", 12),
        ])
        r = verify_documents(self.orig_pdf, bad_pdf)
        self.assertEqual(r["binning"]["hard_bin"], "H4")
        out_html = self.root / "report.html"
        write_report_html(r, out_html)
        text = out_html.read_text(encoding="utf-8")
        self.assertIn(r["binning"]["label"], text)
        self.assertIn("data:image/png;base64,", text)
        self.assertIn('class="box', text)


class BatchAndSelftestTests(unittest.TestCase):
    def test_batch_yields_and_pareto_and_retest(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            a = root / "a.pdf"
            b = root / "b.pdf"
            for path, ch in ((a, "a"), (b, "Q")):
                doc = fitz.open()
                p = doc.new_page(width=300, height=400)
                p.insert_text((72, 100), f"content {ch} line", fontname="tiro", fontsize=12)
                doc.save(str(path))
                doc.close()
            md_bad = root / "m.md"
            md_bad.write_text("Good $a \\mskip 2mu b$", encoding="utf-8")

            items = [
                {"original": str(a), "rebuilt": str(a), "name": "pass"},
                {"original": str(a), "rebuilt": str(b), "name": "text_bad"},
                {"original": str(a), "rebuilt": str(a), "md": str(md_bad), "name": "md_retestable"},
                {"original": str(root / "missing.pdf"), "rebuilt": str(a), "name": "invalid"},
            ]
            batch0 = verify_batch(items, retest=False)
            s0 = batch0["summary"]
            self.assertEqual(s0["total"], 4)
            self.assertAlmostEqual(s0["first_pass_yield"], 0.25)
            self.assertAlmostEqual(s0["final_yield"], 0.25)
            self.assertEqual(s0["invalid_or_abort"], 1)

            batch1 = verify_batch(items, retest=True)
            s1 = batch1["summary"]
            self.assertAlmostEqual(s1["first_pass_yield"], 0.25)
            self.assertGreater(s1["final_yield"], s1["first_pass_yield"])
            self.assertAlmostEqual(s1["final_yield"], 0.5)
            self.assertTrue(s1["failure_pareto"])
            pareto_codes = {x["code"] for x in s1["failure_pareto"]}
            self.assertTrue(any(c in pareto_codes for c in ("B40", "B41")))

    def test_selftest_mutations_all_detected(self):
        r = run_selftest()
        self.assertTrue(r["passed"], r)
        self.assertEqual(r["mutation_detection_rate"], 1.0)

    def test_stream_large_list_performance_smoke(self):
        toks_a = [make_token(page=1, gid=i, raw="a", font="CMR12", size=12.0, x=i * 1.0, y=500.0, body_size=12.0) for i in range(12000)]
        toks_b = list(toks_a)
        t0 = time.time()
        r1 = compare_streams(toks_a, toks_b)
        self.assertTrue(r1["content"]["passed"])
        toks_b[6000] = make_token(page=1, gid=6000, raw="b", font="CMR12", size=12.0, x=6000.0, y=500.0, body_size=12.0)
        r2 = compare_streams(toks_a, toks_b)
        self.assertFalse(r2["content"]["passed"])
        self.assertLess(time.time() - t0, 10.0)

    def test_cli_subcommands_and_files(self):
        with tempfile.TemporaryDirectory() as td:
            out_json = Path(td) / "selftest.json"
            rc = cli.main(["verify-selftest", "--json"])
            self.assertEqual(rc, 0)
            _ = out_json  # CLI --json is stdout; file flags are on verify-doc below

            pdf = Path(td) / "p.pdf"
            doc = fitz.open()
            p = doc.new_page(width=300, height=400)
            p.insert_text((72, 100), "Hello", fontname="tiro", fontsize=12)
            doc.save(str(pdf))
            doc.close()
            report_json = Path(td) / "r.json"
            report_html = Path(td) / "r.html"
            rc2 = cli.main(["verify-doc", str(pdf), str(pdf), "--save-json", str(report_json), "--html", str(report_html)])
            self.assertEqual(rc2, 0)
            data = json.loads(report_json.read_text(encoding="utf-8"))
            self.assertEqual(data["binning"]["hard_bin"], "H1")
            self.assertTrue(report_html.exists())

    def test_normalizer_preserves_fenced_code(self):
        md = "```\n\\mskip 4mu\n```\n$x \\mskip 4mu y$\n"
        out, applied = normalize_md_math_text(md)
        self.assertIn("```\n\\mskip 4mu\n```", out)
        self.assertIn("drop_mskip_mkern", applied)

    def test_style_bin_kept_as_secondary_when_content_also_fails(self):
        report = {
            "content": {"status": "fail", "passed": False, "original_tokens": 100, "rebuilt_tokens": 100, "missing_count": 2, "extra_count": 2, "substitution_count": 0, "same_multiset": False},
            "style": {"status": "fail", "mismatch_count": 5, "by_field": {"weight": 5}},
            "spatial": {"status": "pass", "passed": True},
            "objects": {"status": "pass", "passed": True},
            "scores": {"composite": 70.0},
            "summary": {"hard_gates_passed": False, "dimensions": {}},
            "_facts": {"not_run": []},
        }
        b = evaluate_bins(report)
        self.assertEqual(b["soft_bin"], "B41")
        self.assertIn("B47", b["all_bins"])

    def test_cli_verify_batch_with_manifest_and_config(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdf = root / "p.pdf"
            doc = fitz.open()
            p = doc.new_page(width=300, height=400)
            p.insert_text((72, 100), "Hello world", fontname="tiro", fontsize=12)
            doc.save(str(pdf))
            doc.close()
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps([{"original": str(pdf), "rebuilt": str(pdf), "name": "one"}]), encoding="utf-8")
            cfg = root / "cfg.json"
            cfg.write_text(json.dumps({"profile": "ai_read", "overrides": {"prime_score_min": 90.0}}), encoding="utf-8")
            out_json = root / "batch.json"
            out_html = root / "batch.html"
            rc = cli.main([
                "verify-batch", str(manifest), "--binning-config", str(cfg),
                "--out", str(out_json), "--html", str(out_html), "--min-yield", "1.0",
            ])
            self.assertEqual(rc, 0)
            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(data["summary"]["final_yield"], 1.0)
            self.assertEqual(data["profile"], "ai_read")
            html_text = out_html.read_text(encoding="utf-8")
            self.assertIn("FPY", html_text)
            self.assertIn("100.0%", html_text)


if __name__ == "__main__":
    unittest.main()
