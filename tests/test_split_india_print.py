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


def test_an_amendment_mark_does_not_hide_the_number():
    text = (f"1. Title\n{RULE}\n2. 33[Terms\n{RULE}]\n25[3. Pilots\n{RULE}]\n"
            f"4. 47[(1) If the Authority so directs, {RULE}]\n43[4A. Tugs.—(1) {RULE}]\n"
            f"5. 26[***] The certificate granted to a pilot shall be shown on demand.\n[6. Fees\n{RULE}]\n")
    got = _split(text)
    assert list(got) == [f"Regulation {n}" for n in ("1", "2", "3", "4", "4A", "5", "6")]
    assert got["Regulation 4A"].startswith("43[4A. Tugs")      # as printed


def test_the_mark_is_read_in_india_only():
    text = f"1. Title\n{RULE}\n2. Terms\n{RULE}\n3. Pilots\n{RULE}\n43[4. Tugs.\n{RULE}\n"
    assert "Section 4" not in _split(text, title="Harbour Act 1990", economy=Economy.MY)


HINDI = "बंदरगाह इकाई प्रत्येक पायलट का अभिलेख आठ वर्ष की अवधि तक रखेगी और प्राधिकरण को प्रस्तुत करेगी। "


def _page(n, body):
    return f"\x0c{n}\x0c\n{body}\n"


def test_a_bilingual_gazette_is_cut_in_its_english_text_only():
    hindi = [_page(p, f"{2 * p}. (1) {HINDI * 4}\n{2 * p + 1}. (1) {HINDI * 4}") for p in range(1, 4)]
    english = ("HARBOUR AUTHORITY\nNOTIFICATION\nNew Delhi, the 3rd May, 2022\n", "", "")
    pages = [_page(4 + p, head + "\n".join(f"{n}. Duty.—(1) {RULE * 3}" for n in (2 * p + 1, 2 * p + 2)))
             for p, head in enumerate(english)]
    got = _split("".join(hindi + pages))
    assert list(got) == [f"Regulation {n}" for n in range(1, 7)]
    assert not any("बंदरगाह" in s for s in got.values())


def test_an_english_text_with_a_hindi_annex_loses_nothing():
    pages = [_page(p, f"{p}. Duty.—(1) {RULE * 3}") for p in range(1, 5)] + [_page(5, HINDI * 6)]
    got = _split("".join(pages))
    assert len(got) == 4 and "बंदरगाह" in got["Regulation 4"]


def test_a_one_section_page_takes_its_number_from_its_title():
    title = "The Harbour Act, 1962 — Section 45-O: Modes of service."
    doc = DiscoveredDoc(doc_id="d", title=title, economy=Economy.IN, portal="Example",
                        source_url="https://e.example/d", fmt=DocFormat.HTML, law_name="The Harbour Act, 1962")
    ps = extraction.extract_provisions(doc, f"Modes of service.\n45-O. 1 45-O. Modes of service. -- {RULE}",
                                       OCRMetrics())
    assert [p.article_section for p in ps] == ["Section 45-O"] and doc.split_state == "units"
