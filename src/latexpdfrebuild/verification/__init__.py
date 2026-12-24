"""Verifier v2 public API.

See ``docs/VERIFIER.md`` and ``docs/BINNING.md`` for the acceptance and
ATE-binning model.  The legacy page-exact verifier remains in
``latexpdfrebuild.verify`` and is used by ``convert`` (untouched).
"""

from .engine import VERIFY_V2_SCHEMA, verify_documents
from .tokens import GlyphToken, extract_stream
from .batch import verify_batch, summarize_batch
from .selftest import run_selftest
from .htmlreport import write_report_html, write_batch_html, render_report_html, render_batch_html
from .benchmark import run_corpus_benchmark, save_benchmark_outputs, build_baseline, compare_against_baseline
from .fuzz import run_stream_fuzz, run_ast_fuzz, run_adversarial_units

__all__ = [
    "VERIFY_V2_SCHEMA",
    "verify_documents",
    "extract_stream",
    "GlyphToken",
    "verify_batch",
    "summarize_batch",
    "run_selftest",
    "write_report_html",
    "write_batch_html",
    "render_report_html",
    "render_batch_html",
    "run_corpus_benchmark",
    "save_benchmark_outputs",
    "build_baseline",
    "compare_against_baseline",
    "run_stream_fuzz",
    "run_ast_fuzz",
    "run_adversarial_units",
]
