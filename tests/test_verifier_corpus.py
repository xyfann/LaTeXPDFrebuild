"""Regression-gate tests for the high-complexity verifier v2 corpus benchmark.

Layers
------
1. Corpus self-tests (fast, no TeX needed): unique templates, non-identity
   transforms (anchor-rot guard), privacy scan, deterministic adversarial probes.
2. Strict invariants (fast, no TeX needed): properties that must hold 100% of the
   time are asserted strictly; known-failing properties are tracked via ledger.
3. Baseline ledger integrity & meta-tests of ``compare_against_baseline``.
4. Smoke benchmark regression gate against ``verifier_corpus_baseline.json``
   (skipped automatically if TeX engines are unavailable).

Run standalone or via ``python -m unittest discover -s tests``.
"""

from __future__ import annotations

import json
import shutil
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from latexpdfrebuild.verification.benchmark import (  # noqa: E402
    BASELINE_SCHEMA,
    compare_against_baseline,
    run_corpus_benchmark,
)
from latexpdfrebuild.verification.corpus_templates import (  # noqa: E402
    FAULTS,
    METAMORPHICS,
    TEMPLATES,
    TEMPLATES_BY_ID,
)
from latexpdfrebuild.verification.fuzz import (  # noqa: E402
    run_adversarial_units,
    run_ast_fuzz,
    run_stream_fuzz,
)

BASELINE_PATH = Path(__file__).resolve().parent / "verifier_corpus_baseline.json"

STRICT_PROPERTIES = {
    "stream_alignment_mass_bounded_by_levenshtein",
    "stream_font_family_alias_invariance",
    "stream_pass_iff_sequence_equal",
    "stream_schema_and_example_caps",
    "stream_small_single_edit_exact",
    "stream_zipf_math_large_single_edit_exact",
    "ast_canonical_rendering_equivalence",
    "ast_valid_grammar_expressions_parse",
}

PRIVATE_MARKERS = ("lecture", "hacker-code", "preliminaries", "private_test")


def load_baseline() -> dict:
    return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


class CorpusDefinitionTests(unittest.TestCase):
    def test_templates_unique_and_diverse(self) -> None:
        self.assertGreaterEqual(len(TEMPLATES), 16)
        ids = [t.id for t in TEMPLATES]
        self.assertEqual(len(ids), len(set(ids)), "duplicate template ids")
        self.assertEqual(set(ids), set(TEMPLATES_BY_ID))
        self.assertGreaterEqual(len({t.engine for t in TEMPLATES}), 3)
        self.assertGreaterEqual(len({t.domain for t in TEMPLATES}), 8)
        for t in TEMPLATES:
            self.assertIn(r"\begin{document}", t.tex, t.id)

    def test_transforms_non_identity_and_anchors_valid(self) -> None:
        """Every declared transform must find its anchor and change the TeX.

        A transform silently returning None (anchor rot) or returning unchanged
        input would produce fake 'passes' in the benchmark.
        """
        self.assertGreaterEqual(len(METAMORPHICS), 10)
        self.assertGreaterEqual(len(FAULTS), 20)
        met_ids = [m.id for m in METAMORPHICS]
        fault_ids = [f.id for f in FAULTS]
        self.assertEqual(len(met_ids), len(set(met_ids)))
        self.assertEqual(len(fault_ids), len(set(fault_ids)))

        for spec in (*METAMORPHICS, *FAULTS):
            tpl = TEMPLATES_BY_ID[spec.template_id]
            out = spec.transform(tpl.tex)
            self.assertIsNotNone(out, f"anchor missing for {spec.id} on {tpl.id}")
            assert out is not None
            self.assertNotEqual(out, tpl.tex, f"identity transform: {spec.id}")
            self.assertIn(r"\begin{document}", out, f"broken TeX from {spec.id}")

    def test_no_private_dataset_markers(self) -> None:
        blobs = [t.tex + " " + t.title for t in TEMPLATES]
        blobs += [m.description for m in METAMORPHICS] + [f.description for f in FAULTS]
        blobs.append(BASELINE_PATH.read_text(encoding="utf-8"))
        for blob in blobs:
            low = blob.lower()
            for marker in PRIVATE_MARKERS:
                self.assertNotIn(marker, low)

    def test_adversarial_units_deterministic(self) -> None:
        a1 = run_adversarial_units()
        a2 = run_adversarial_units()
        self.assertGreaterEqual(len(a1), 8)
        self.assertEqual(len({a["id"] for a in a1}), len(a1))
        self.assertEqual(
            [(a["id"], a["passed_expected"]) for a in a1],
            [(a["id"], a["passed_expected"]) for a in a2],
        )


class StrictInvariantTests(unittest.TestCase):
    def test_strict_properties_hold_100_percent(self) -> None:
        stream_fuzz = run_stream_fuzz(
            seed=20261224, small_trials=40, large_trials=10, zipf_trials=10,
        )
        ast_fuzz = run_ast_fuzz(seed=20261225, trials=80)
        self.assertTrue(stream_fuzz["invariant_all_passed"])
        by_name = {
            p["property"]: p
            for p in (stream_fuzz["properties"] + ast_fuzz["properties"])
        }
        missing = STRICT_PROPERTIES - set(by_name)
        self.assertFalse(missing, f"expected strict properties not emitted: {missing}")
        for name in sorted(STRICT_PROPERTIES):
            p = by_name[name]
            self.assertEqual(
                p["passed"], p["trials"],
                f"strict property {name} failed: {p['failure_samples'][:1]}",
            )


class BaselineLedgerTests(unittest.TestCase):
    def test_baseline_file_integrity_and_smoke_full_consistency(self) -> None:
        b = load_baseline()
        self.assertEqual(b["schema"], BASELINE_SCHEMA)
        smoke_ids = set(b["smoke_case_ids"])
        self.assertEqual(set(b["smoke"]["cases"]), smoke_ids)
        self.assertGreaterEqual(len(smoke_ids), 20)
        self.assertGreaterEqual(len(b["full_reference"]["cases"]), 75)

        full_cases = b["full_reference"]["cases"]
        for cid, snap in b["smoke"]["cases"].items():
            self.assertIn(cid, full_cases)
            self.assertEqual(
                snap, full_cases[cid],
                f"smoke vs full_reference divergence for {cid}",
            )
        for snap in (b["smoke"], b["full_reference"]):
            for name, entry in snap["properties"].items():
                self.assertGreaterEqual(entry["min_passed"], 0)
                self.assertLessEqual(entry["min_passed"], entry["trials"], name)
            for cid in smoke_ids:
                self.assertIn("met_expected", b["smoke"]["cases"][cid])

    def test_compare_against_baseline_meta(self) -> None:
        baseline_slice = {
            "cases": {
                "good": {"met_expected": True, "hard_bin": "H1", "soft_bin": "B10"},
                "bad_known": {"met_expected": False, "hard_bin": "H4", "soft_bin": "B41"},
            },
            "properties": {"prop_a": {"trials": 10, "min_passed": 8}},
            "adversarial": {"adv_keep": True, "adv_open": False},
        }

        def run(cases, props=None, adv=None, **kw):
            return compare_against_baseline(
                cases,
                props if props is not None else [{"property": "prop_a", "passed": 8}],
                adv if adv is not None else [
                    {"id": "adv_keep", "passed_expected": True},
                    {"id": "adv_open", "passed_expected": False},
                ],
                baseline_slice,
                **kw,
            )

        # 1. Unchanged pass + unchanged known failure -> clean.
        clean = run([
            {"id": "good", "met_expected": True, "hard_bin": "H1", "soft_bin": "B10"},
            {"id": "bad_known", "met_expected": False, "hard_bin": "H4", "soft_bin": "B41"},
        ])
        self.assertEqual(clean["regression_count"], 0)
        self.assertEqual(clean["known_failures_still_open"], 1)

        # 2. Previously passing regresses + unknown failing case -> 2 regressions.
        reg = run([
            {"id": "good", "met_expected": False, "hard_bin": "H4", "soft_bin": "B41"},
            {"id": "brand_new", "met_expected": False, "hard_bin": "H4", "soft_bin": "B44"},
        ])
        self.assertEqual(reg["regression_count"], 2)
        self.assertEqual(len(reg["new_regressions"]), 2)

        # 3. XPASS: known failure fixed -> reported in xpass, not a regression.
        xp = run([{"id": "bad_known", "met_expected": True, "hard_bin": "H1", "soft_bin": "B10"}])
        self.assertEqual(xp["regression_count"], 0)
        self.assertEqual(xp["xpass_fixed_known_failures"], ["bad_known"])

        # 4. case_filter_ids ignores failures outside filter.
        filtered = run(
            [{"id": "good", "met_expected": False, "hard_bin": "H4", "soft_bin": "B41"}],
            case_filter_ids=set(),
        )
        self.assertEqual(filtered["regression_count"], 0)

        # 5. Property drop vs improvement; adversarial regression vs fix.
        pr = run([], props=[{"property": "prop_a", "passed": 7}])
        self.assertEqual(pr["regression_count"], 1)
        pi = run([], props=[{"property": "prop_a", "passed": 10}], adv=[
            {"id": "adv_keep", "passed_expected": False},
            {"id": "adv_open", "passed_expected": True},
        ])
        self.assertEqual(len(pi["improved_properties"]), 1)
        self.assertEqual(pi["new_regressions"], ["adv_keep"])
        self.assertEqual(pi["fixed_adversarial"], ["adv_open"])


class SmokeBenchmarkGateTests(unittest.TestCase):
    def test_smoke_benchmark_has_zero_regressions(self) -> None:
        engines = ("pdflatex", "xelatex", "lualatex")
        missing = [e for e in engines if shutil.which(e) is None]
        if missing:
            self.skipTest(f"TeX engines not on PATH: {missing}")
        baseline = load_baseline()
        report = run_corpus_benchmark(mode="smoke", baseline=baseline)
        self.assertEqual(
            report["harness_issues"], [],
            f"corpus harness anchor/compile issues: {report['harness_issues'][:3]}",
        )
        bc = report["baseline_check"]
        self.assertEqual(
            bc["regression_count"], 0,
            f"new verifier regressions vs baseline ledger: {bc['new_regressions']}",
        )
        self.assertTrue(report["stream_invariants_all_passed"])


if __name__ == "__main__":
    unittest.main()
