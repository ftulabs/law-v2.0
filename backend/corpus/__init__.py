"""Precompute-first corpus layer.

Layers (see docs/precompute-corpus.md §7):
  L0 catalogue  — the portal's own in-force list          (catalogue.py)
  L1 body       — fetched bytes, content-addressed        (build.py, reuses pipeline/fetch.py)
  L2 text       — extracted text + OCR metrics            (build.py, reuses pipeline/ocr.py)
  L3 provisions — split sections                          (build.py, reuses pipeline/extraction.py)
  L4 candidates — retrieval seam: shipped selector over the whole store (select.py)
  L5 evidence   — graded (provision, indicator) verdicts  (NOT IMPLEMENTED)
  L6 answer     — assembled CSV rows, never cached        (NOT IMPLEMENTED)

The build stops after L3; L4 is run separately (`python -m backend.corpus.cli select`) and
stores its shortlists tagged with select.SELECTOR_VERSION. L5/L6 are not wired.
"""
from . import store  # noqa: F401  — registers the corpus tables on the shared metadata
