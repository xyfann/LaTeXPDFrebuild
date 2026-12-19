"""latexpdfrebuild: reverse a LaTeX-generated PDF into LaTeX and Markdown.

Scope: born-digital PDFs whose producer is a TeX engine.  This is not a
general-purpose PDF/OCR tool.
"""

__version__ = "0.2.35"
SCOPE = "latex-generated-born-digital-pdf-only"

from .document import convert_pdf, inspect_pdf  # noqa: E402,F401

__all__ = ["__version__", "SCOPE", "convert_pdf", "inspect_pdf"]
