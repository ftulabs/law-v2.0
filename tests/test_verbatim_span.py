"""A provision is a contiguous span of the document: nothing is dropped from the middle of it.

Until 2026-12-22 every line occurring four times in an Australian Act was deleted after its
first occurrence ("and", "or", "Penalty: …"), and the amendment notes were cut out of Singapore
sections, so the Verbatim Snippet could not be found in the statute. Fixtures are invented."""
from __future__ import annotations

import pytest

from backend.pipeline.extraction import HEADING_MARK as M
from backend.pipeline.extraction import extract_provisions, source_view
from backend.schemas import DiscoveredDoc, DocFormat, Economy, OCRMetrics


def _au_section(n: int) -> str:
    return (f"{M}{n} Duty number {n}\n(1) A person commits an offence if:\n"
            f"(a) the person holds widget {n};\nand\n(b) the widget is not registered;\nor\n"
            f"(c) the person knows that it is not.\nPenalty: Imprisonment for 2 years.\n")


def _au_text() -> str:
    """Two sections a page; each second section runs over the page break after its "or"."""
    out, carry = ["Part 2—Widgets\n"], ""
    for page in range(1, 7):
        a, b = _au_section(2 * page - 1), _au_section(2 * page)
        head, tail = b.split("(c)")
        title = ("Part 2 Widgets\n" if page % 2 else "Widgets Part 2\n")
        out.append(f"\x0c{page}\x0c\n{title}Section {2 * page - 1}\n{carry}{a}{head}"
                   f"{page} Widgets Act 1999\n")
        carry = "(c)" + tail
    return "".join(out) + f"\x0c7\x0c\nPart 2 Widgets\nSection 12\n{carry}"


SG_TEXT = "".join(
    f"Heading {n}\n{n}.—(1) An organisation must keep widget {n} safe.\n[36/2014]\n"
    f"(2) An organisation that does not is guilty of an offence.\n[S 26/2022 wef 13/01/2022]\n"
    for n in range(1, 12))


def _doc(economy):
    return DiscoveredDoc(doc_id="t", economy=economy, title="Widgets Act 1999",
                         source_url="https://example.test/a", portal="x", fmt=DocFormat.PDF_TEXT)


@pytest.mark.parametrize("economy,text", [(Economy.AU, _au_text()), (Economy.SG, SG_TEXT)])
def test_every_provision_is_a_contiguous_span(economy, text):
    provs = extract_provisions(_doc(economy), text, OCRMetrics())
    view = source_view(_doc(economy), text)
    assert len(provs) >= 11
    for p in provs:
        assert p.verbatim_snippet in view, p.article_section


def test_repeated_operative_lines_stay_and_page_headers_go():
    provs = {p.article_section: p.verbatim_snippet
             for p in extract_provisions(_doc(Economy.AU), _au_text(), OCRMetrics())}
    for n in range(1, 13):
        text = provs[f"Section {n}"].replace("\n\n", "\n")      # the page break leaves a blank line
        assert text == _au_section(n).replace(M, "").strip()


def test_amendment_note_inside_a_section_stays():
    provs = {p.article_section: p.verbatim_snippet
             for p in extract_provisions(_doc(Economy.SG), SG_TEXT, OCRMetrics())}
    assert "safe.\n[36/2014]\n(2) An organisation" in provs["Section 5"]


def test_a_cross_reference_at_the_top_of_a_page_is_not_a_header():
    text = _au_text().replace("Part 2 Widgets\nSection 12\n(c)", "Division 3 of Part 4 applies to\n(c)")
    joined = "\n".join(p.verbatim_snippet
                       for p in extract_provisions(_doc(Economy.AU), text, OCRMetrics()))
    assert "Division 3 of Part 4 applies to" in joined


def test_an_arrangement_of_that_kind_is_not_the_arrangement_of_sections():
    text = _au_text().replace("(a) the person holds widget 3;",
                              "(a) the person is party to an arrangement of that kind;")
    provs = {p.article_section: p.verbatim_snippet
             for p in extract_provisions(_doc(Economy.AU), text, OCRMetrics())}
    assert "arrangement of that kind;\nand\n(b)" in provs["Section 3"]
