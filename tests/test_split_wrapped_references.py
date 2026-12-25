"""Singapore and Malaysia: a cited Part is not a heading, and the opening sections are not the
table of contents (2026-12-25). All texts are invented."""
from __future__ import annotations

from backend.pipeline import extraction
from backend.schemas import DiscoveredDoc, DocFormat, Economy, OCRMetrics

RULE = "A harbour unit must keep the record of every pilot for a period of eight years."


def _split(text, economy=Economy.SG):
    doc = DiscoveredDoc(doc_id="d", title="Harbour Act 1990", economy=economy, portal="Example",
                        source_url="https://e.example/d", fmt=DocFormat.PDF_TEXT, law_name="Harbour Act 1990")
    return [(p.article_section, p.verbatim_snippet)
            for p in extraction.extract_provisions(doc, text, OCRMetrics())]


def test_a_cited_part_that_opens_a_wrapped_line_does_not_cut_the_section():
    text = (f"3.—(1) {RULE}\n"
            "4.—(1) In this Act, “Harbour Standards” means the standards made by the Committee under\n"
            "Part 3 of the Harbour Standards Act 2007 and applying to pilots;\n"
            "“resulting unit” means a unit formed by a\nDivision 6 FI, after its transfer;\n"
            "“foreign unit” means a unit registered under\nDivision 2 of Part 11;\n"
            "“pilot” means a person who holds a licence.\n"
            f"5.—(1) {RULE}\n")
    got = _split(text)
    assert [label for label, _ in got] == ["Section 3", "Section 4", "Section 5"]
    assert "holds a licence" in got[1][1]


def test_real_part_and_division_headings_still_close_the_section_before_them():
    text = (f"3.—(1) {RULE}\nPART 2\nPILOTS\nDivision 1 — Licences\n4.—(1) {RULE}\n"
            f"Division 2 — Fees\n5.—(1) {RULE}\n")
    got = dict(_split(text))
    assert list(got) == ["Section 3", "Section 4", "Section 5"]
    assert "PILOTS" not in got["Section 3"] and "Fees" not in got["Section 4"]


def test_a_malaysian_division_heading_under_its_parts_title_is_kept():
    text = (f"3. (1) {RULE}\nPart II\nFormation Of Units\nDivision 1\nTypes of Units\n4. (1) {RULE}\n"
            f"5. (1) {RULE}\n")
    assert "Types of Units" not in dict(_split(text, Economy.MY))["Section 3"]


def test_opening_sections_without_a_subsection_are_not_cut_with_the_contents():
    text = ("HARBOUR ACT 1990\nARRANGEMENT OF SECTIONS\nSection\n1. Short title\n2. Interpretation\n3. Records\n"
            "4. Fees\n5. Appeals\nAn Act to regulate the harbour.\n[1 January 1990]\n"
            "Short title\n1. This Act is the Harbour Act 1990.\nInterpretation\n2. In this Act, unless the "
            "context otherwise requires, “pilot” means a person who holds a licence.\n"
            f"Records\n3.—(1) {RULE}\nFees\n4.—(1) {RULE}\nAppeals\n5.—(1) {RULE}\n")
    got = _split(text)
    assert [label for label, _ in got] == [f"Section {n}" for n in range(1, 6)]
    assert "holds a licence" in got[1][1]
