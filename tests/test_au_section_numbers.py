"""Australian section numbers longer than "77A": "1041E", "1317AAA" (Corporations Act) and "477.1"
(Criminal Code). Their headings were neither marked nor cut, so they ran on inside the one before."""
import pytest

from backend.pipeline import extraction, ocr
from backend.schemas import DiscoveredDoc, OCRMetrics

BOLD = [{"text": "x", "fontname": "Times-Bold"}]
HEADS = ("1041E False statements", "1317AAA Eligible persons", "477.1 Unauthorised access")


def _split(economy, text):
    d = DiscoveredDoc(doc_id="x", economy=economy, title="Example Act 1995", portal="p",
                      source_url="https://example.test/a", fmt="pdf_text", relevance_score=0.5)
    return extraction.extract_provisions(d, text, OCRMetrics())


def test_long_and_dotted_numbers_are_headings():
    for h in HEADS + ("77A Requirement",):
        assert ocr._is_bold_heading(h, BOLD), h
    assert not ocr._is_bold_heading("477.1 Unauthorised access", [{"text": "x", "fontname": "Times"}])


def test_each_is_a_unit_of_its_own():
    body = "\n(1) A person must not do the thing this section describes, whatever the reason.\n"
    got = _split("AU", "".join(f"{ocr.HEADING_MARK}{h}{body}" for h in ("77A Requirement",) + HEADS))
    assert [p.article_section for p in got] == [
        "Section 77A", "Section 1041E", "Section 1317AAA", "Section 477.1"]


@pytest.mark.parametrize("economy", ("IN", "TH", "ID", "SG", "MY"))
def test_no_other_economy_sees_the_new_marks(economy):
    text = "".join(f"{h}\nThe provider shall keep each record for five years.\n" for h in HEADS)
    marked = "".join(f"{ocr.HEADING_MARK}{h}\nThe provider shall keep each record for five years.\n"
                     for h in HEADS)
    as_units = lambda t: [(p.article_section, p.verbatim_snippet) for p in _split(economy, t)]  # noqa: E731
    assert as_units(marked) == as_units(text)
