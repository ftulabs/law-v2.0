"""How India prints an amended instrument, and what a unit's number is not (2026-12-25).

All texts are invented.
"""
from __future__ import annotations

import pytest

from backend.pipeline import extraction
from backend.schemas import DiscoveredDoc, DocFormat, Economy, OCRMetrics

RULE = "A harbour unit shall keep the record of every pilot for a period of eight years."


def _split(text, title="Harbour (Pilots) Regulations, 2022", economy=Economy.IN):
    doc = DiscoveredDoc(doc_id="d", title=title, economy=economy, source_url="https://e.example/d",
                        fmt=DocFormat.PDF_TEXT, portal="Example", law_name=title)
    return {p.article_section: p.verbatim_snippet
            for p in extraction.extract_provisions(doc, text, OCRMetrics())}


@pytest.mark.parametrize("economy", [Economy.IN, Economy.MY])
def test_a_year_that_opens_a_wrapped_line_is_not_a_number(economy):
    text = (f"1. Title\n{RULE}\n2. Terms\n{RULE}\n3. Pilots\n(1) As provided in the Harbour (Tugs) "
            f"Regulations,\n2008.\n(2) Every pilot shall hold a licence issued by the Authority.\n"
            f"4. Fees\n{RULE}\n")
    got = _split(text, economy=economy)
    assert len(got) == 4 and not any("2008" in label for label in got)
    # and the regulation it stands in is whole
    third = list(got.values())[2]
    assert "2008." in third and "hold a licence" in third
