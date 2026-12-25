"""Schedules, annexures and forms at the back of an Indian instrument (2026-12-25). Invented texts."""
from __future__ import annotations

from backend.pipeline import extraction
from backend.schemas import DiscoveredDoc, DocFormat, Economy, OCRMetrics

RULE = "Every pilot shall keep a log of the vessels guided and hand it to the harbour master. "
BODY = "".join(f"{n}. Duty.—(1) {RULE * 4}\n" for n in range(1, 7))


def _split(text, title="Harbour Regulations, 2022"):
    doc = DiscoveredDoc(doc_id="d", title=title, economy=Economy.IN, portal="Example",
                        source_url="https://e.example/d", fmt=DocFormat.PDF_TEXT, law_name=title)
    return [(p.article_section, p.verbatim_snippet)
            for p in extraction.extract_provisions(doc, text, OCRMetrics())]


def test_schedules_and_their_forms_have_their_own_labels():
    text = (BODY + "FIRST SCHEDULE\nFORMS\nFORM A\nApplication for a licence\n1. Name of the applicant and "
            "address\n2. Date of birth of the applicant\n41[SCHEDULE - II\n[See regulation 4]\nCode of conduct\n"
            f"1. {RULE}\n2. {RULE}\n")
    got = _split(text)
    labels = [label for label, _ in got]
    assert labels[:6] == [f"Regulation {n}" for n in range(1, 7)]
    assert labels[6:] == ["First Schedule, Form A", "Schedule II", "Schedule II, paragraph 1",
                          "Schedule II, paragraph 2"]
    assert "applicant" not in got[5][1] and "Date of birth" in got[6][1]


def test_a_schedule_a_sentence_names_is_not_a_heading():
    text = BODY + f"7. Fees.—(1) {RULE}The fee is as specified in\nSchedule II\nof these regulations. {RULE}\n"
    assert [label for label, _ in _split(text)] == [f"Regulation {n}" for n in range(1, 8)]


def test_a_contents_list_of_annexes_opens_nothing_and_the_annexes_do():
    listed = "Annex I\nBuoy marks\nAnnex II\nLight signals\nAnnex III\nTide tables\n"
    body = "".join(f"{n}. {RULE * 3}\n" for n in range(1, 7))
    text = listed + body + "".join(f"Annex {n}\nText of the annex\n{RULE * 4}\n" for n in ("I", "II", "III"))
    labels = [label for label, _ in _split(text, "Harbour Authority Directions, 2022")]
    assert [x for x in labels if x.startswith("Annex")] == ["Annex I", "Annex II", "Annex III"]
    assert labels[-4] == "Paragraph 6"


def test_the_next_instrument_after_a_schedule_keeps_its_own_numbers():
    text = BODY + f"SCHEDULE I\nFees\n{RULE * 3}\n1. Short title and commencement.—(1) {RULE}\n2. Duty.—(1) {RULE}\n"
    assert [label for label, _ in _split(text)][-3:] == ["Schedule I", "Regulation 1", "Regulation 2"]
