"""Splitting by document family: what a handbook, a circular, a licence and a code are cut into,
what the pieces are called, and that a text nothing can be cut from says so.

All texts are invented.
"""
from __future__ import annotations

import pytest

from backend.pipeline import extraction, paragraph_outline
from backend.pipeline.mapping import _with_subsection
from backend.rdtii import document_family as F
from backend.schemas import DiscoveredDoc, DocFormat, Economy, OCRMetrics

RULE = "A harbour unit shall keep the record of every pilot for a period of eight years."

HANDBOOK = f"""HARBOUR HANDBOOK
MODULE NO. 1 Pilots 3-4
1. Application ........................ 3
2. Records ............................ 4
MODULE NO. 2 Buoys 5-6
MODULE NO. 1
PILOTS
1. Application
These directions apply to every harbour unit in the zone.
2. Records
{RULE} The record shall show:
1. The name of the pilot
2. The ship
3. The day
3. Reports
Every unit shall report to the Authority in each quarter.
MODULE NO. 2
BUOYS
1) Application
These directions apply to the owners of buoys in the harbour.
2) Colours
A buoy shall be red or green as the Authority may direct.
3) Lights
A buoy shall carry a light from dusk to dawn on every day.
"""


def _doc(title, family=None, economy=Economy.IN):
    return DiscoveredDoc(doc_id="d", title=title, economy=economy, source_url="https://e.example/d",
                         fmt=DocFormat.HTML, portal="Example", law_name=title,
                         **({"document_family": family} if family else {}))


def _split(doc, text):
    return extraction.extract_provisions(doc, text, OCRMetrics())


def test_a_handbook_names_the_module_its_paragraph_stands_in():
    doc = _doc("Harbour Handbook Directions")
    got = {p.article_section: p.verbatim_snippet for p in _split(doc, HANDBOOK)}
    assert list(got) == ["Paragraph 1 (Module 1)", "Paragraph 2 (Module 1)",
                         "Paragraph 3 (Module 1)", "Paragraph 1 (Module 2)",
                         "Paragraph 2 (Module 2)", "Paragraph 3 (Module 2)"]
    # the list inside paragraph 2 stays in it
    assert RULE in got["Paragraph 2 (Module 1)"] and "3. The day" in got["Paragraph 2 (Module 1)"]
    assert doc.split_state == "units"


def test_each_snippet_is_the_documents_own_text():
    for p in _split(_doc("Harbour Handbook Directions"), HANDBOOK):
        assert p.verbatim_snippet in HANDBOOK


@pytest.mark.parametrize("title, family, unit", [
    ("Harbour Guidelines", F.GUIDELINE, "Paragraph"),
    ("Circular on pilots", F.CIRCULAR, "Paragraph"),
    ("Unified Harbour Licence", F.LICENCE, "Condition"),
    ("Harbour Code of Practice", F.CODE, "Clause"),
])
def test_a_unit_is_called_what_its_family_calls_it(title, family, unit):
    text = "\n".join(f"{n}. Subject {n}\n{RULE}" for n in range(1, 6))
    got = [p.article_section for p in _split(_doc(title, family), text)]
    assert got == [f"{unit} {n}" for n in range(1, 6)]


def test_a_regulation_printed_with_its_amendments_keeps_its_regulations():
    text = "\n".join(f"{n}. Subject {n}\n{RULE}" for n in range(1, 6))
    doc = _doc("Harbour (Pilots) Regulations, 2022, as amended up to April 11, 2023")
    assert [p.article_section for p in _split(doc, text)][0] == "Regulation 1"


def test_an_act_is_cut_as_before_whatever_its_lists_look_like():
    text = "\n".join(f"{n}. Subject {n}\n(1) {RULE}" for n in range(1, 6))
    doc = _doc("Harbour Act, 1990")
    assert doc.document_family == F.ACT
    assert [p.article_section for p in _split(doc, text)] == [f"Section {n}" for n in range(1, 6)]


@pytest.mark.parametrize("text, state", [
    ("The Authority hereby gives notice that the harbour is open to pilots.", "whole"),
    ("The harbour is open to pilots at all hours of the day. " * 600, "passages"),
    ("", "empty"),
], ids=["short", "long", "none"])
def test_a_text_without_units_says_so(text, state):
    doc = _doc("Notice to pilots", F.CIRCULAR)
    _split(doc, text)
    assert doc.split_state == state
    assert ("NOT SPLIT" in extraction.split_note(doc)) == (state != "empty")


def test_words_before_the_first_paragraph_are_not_lost():
    text = "An opening statement of the policy. " * 60 + "\n" + "\n".join(
        f"{n}. Subject {n}\n{RULE}" for n in range(1, 5))
    assert paragraph_outline.split(text)[0] == (0, "Opening text")


def test_an_annex_under_no_heading_is_counted_on_its_own():
    long = RULE * 4
    text = "\n".join([*(f"{n}. Subject {n}\n{long}" for n in range(1, 6)),
                      *(f"{n}. Form {n}\n{long}" for n in range(1, 9))])
    assert [int(lab.split()[1]) for _, lab in paragraph_outline.split(text)] == \
        [*range(1, 6), *range(1, 9)]


def test_a_list_does_not_take_the_number_of_the_paragraph_after_it():
    long = RULE * 4
    text = (f"1. Scope\n{long}\n2. Papers\n{long}\n1. A chart\n2. A log\n3. Fees\n{long}\n"
            f"4. Appeals\n{long}")
    got = paragraph_outline.split(text)
    assert [text[p:].split("\n")[0] for p, _ in got] == \
        ["1. Scope", "2. Papers", "3. Fees", "4. Appeals"]


def test_the_subsection_follows_the_number_not_the_place():
    assert _with_subsection("Section 26", "(2)") == "Section 26(2)"
    assert _with_subsection("Paragraph 9 (Module 3)", "(2)") == "Paragraph 9(2) (Module 3)"
    assert _with_subsection("Section 12 (part 1 of 2)", "(4)") == "Section 12(4) (part 1 of 2)"


def test_thai_clauses_read_by_ocr_without_the_space():
    from backend.pipeline.extraction import _boundaries
    from backend.schemas import Economy
    body = "ให้ผู้ประกอบการจัดทำบันทึกรายการเรือเข้าออกและเก็บไว้ ตามข้อ๒ ของประกาศนี้"
    ocr = f"ข้อ๑ {body}\nข้อ๒{body}\nข้อ 3{body}\nข้อ๔{body}\n"
    assert [b[2] for b in _boundaries(ocr, Economy.TH)] == ["ข้อ ๑", "ข้อ ๒", "ข้อ ๓", "ข้อ ๔"]
    clean = f"ข้อ ๑ {body}\nข้อ ๒ {body}\nข้อ ๓ ตามความใน\nข้อ ๔วรรคสอง {body}\n"
    assert [b[2] for b in _boundaries(clean, Economy.TH)] == ["ข้อ ๑", "ข้อ ๒", "ข้อ ๓"]


def test_a_malay_act_does_not_give_its_contents_as_sections():
    from backend.pipeline.extraction import _strip_arrangement_toc
    text = ("AKTA PELABUHAN CONTOH 2012\nSUSUNAN SEKSYEN\nSeksyen\n1. Tajuk ringkas\n2. Tafsiran\n"
            "AKTA PELABUHAN CONTOH 2012\nDIPERBUAT oleh Parlimen Malaysia seperti yang berikut:\n"
            "Tajuk ringkas\n1. (1) Akta ini bolehlah dinamakan Akta Pelabuhan Contoh.\n")
    assert "2. Tafsiran" not in _strip_arrangement_toc(text)
    assert "1. (1) Akta ini" in _strip_arrangement_toc(text)


def test_an_indonesian_heading_with_a_space_inside_its_number():
    from backend.pipeline.extraction import _boundaries
    from backend.schemas import Economy
    text = "Pasal 40\nIsi pertama.\nPasal 4 1\nIsi kedua.\nPasal 42\nSesuai Pasal 4 1 huruf a.\n"
    assert [b[2] for b in _boundaries(text, Economy.ID)] == ["Pasal 40", "Pasal 41", "Pasal 42"]


def test_thai_clauses_survive_a_lost_line_and_a_misread_digit():
    from backend.pipeline.extraction import _boundaries
    from backend.schemas import Economy
    body = "ให้ผู้ประกอบการเก็บบันทึกรายการเรือ\n"
    def labels(nums):
        return [b[2] for b in _boundaries("".join(f"ข้อ{n}{body}" for n in nums), Economy.TH)]
    assert labels(["๑", "๓", "๔"]) == ["ข้อ ๑", "ข้อ ๓", "ข้อ ๔"]           # ๒ lost by the reader
    assert labels(["๑", "๒", "๔", "๓", "๔"]) == ["ข้อ ๑", "ข้อ ๒", "ข้อ ๓", "ข้อ ๔"]
    assert labels([*"๑๒๓๔๕๖๗๘๙", "๑0", "ด๑", " ด๒"])[-3:] == ["ข้อ ๑๐", "ข้อ ๑๑", "ข้อ ๑๒"]


def test_a_number_alone_on_its_line_numbers_the_paragraph_under_it():
    # the Reserve Bank of India's pages: four such numbers in a row used to end the count for good
    long = RULE * 3
    text = "\n".join([*(f"{n}. Subject {n}\n{long}" for n in range(1, 4)),
                      *(f"{n}.\nSubject {n}\n{long}" for n in range(4, 9)),
                      f"9.\n16\nA footnote mark stands between the lines. {long}",
                      *(f"{n}. Subject {n}\n{long}" for n in range(10, 13))])
    assert [lab for _, lab in paragraph_outline.split(text)] == [f"Paragraph {n}" for n in range(1, 13)]


def test_the_number_column_of_a_table_does_not_number_paragraphs():
    long = RULE * 3
    text = (f"1. Scope\n{long}\n2. Terms\n{long}\n3. Units\n{long}\n1.\nPilots\n2.\nTugs\n3.\nBuoys\n4.\n"
            f"Lighthouses\n5.\nHarbours\n4. Fees\n{long}\n5.\nAppeals\n{long}")
    got = paragraph_outline.split(text)
    assert [text[p:].split("\n")[0] for p, _ in got] == ["1. Scope", "2. Terms", "3. Units", "4. Fees", "5."]


def test_a_piece_of_the_cover_does_not_replace_the_portals_title():
    from backend.pipeline import extraction
    from backend.schemas import DiscoveredDoc

    def name(title, cover):
        d = DiscoveredDoc(doc_id="x", economy="MY", title=title, source_url="https://x.test/a.pdf",
                          portal="p", fmt="pdf_text")
        return extraction._law_name(d, cover + "\n\n1. Introduction\nThis applies to data users.\n")
    aviation = "Personal Data Protection Practices For The Malaysian Aviation Sector"
    for cover in ("CODE OF PRACTICE", "PROTECTION CODE", "CODE OF PRACTICE ON PERSONAL DATA"):
        assert name(aviation, cover) == aviation
    assert not extraction._names_no_instrument("Personal Data Protection Regulations 2021")


# ─────────────────────── regulators' directions and circulars (2026-12-27) ───────────────────────
_BODY = "The bank shall carry out the step described here and keep a note of having done so. "


def _india(title: str, text: str):
    return _split(_doc(title), text)


def test_paragraphs_win_when_the_dotted_numbers_stand_only_in_an_annex():
    """An order annexed to a direction numbers itself 3.1, 3.2; the direction's own paragraphs were
    one unit. A mark of a footnote numbered over 99 may stand between a number and its text."""
    body = "\n".join(f"{n}.\n{100 + n}\n{_BODY * 4}" for n in range(1, 21))
    annex = "\n".join(f"{a}.{b} {_BODY}" for a in (3, 4) for b in (1, 2, 3))
    got = [p.article_section for p in _india("Master Direction - Customer Records Direction, 2016",
                                             f"{body}\nOrder of the Government\n{annex}\n")]
    assert [g for g in got if g.startswith("Paragraph")][:20] == [f"Paragraph {n}" for n in range(1, 21)]


def test_a_circular_keeps_its_own_paragraphs_and_names_the_annex_of_a_clause():
    cover = f"Dear Sir,\n{_BODY}\n" + "\n".join(f"{n}. {_BODY * 3}" for n in range(2, 6))
    annex = "\n".join(f"{a}.{b} {_BODY * 2}" for a in range(1, 7) for b in (1, 2))
    text = f"{cover}\nYours faithfully,\nChief General Manager\nAnnex I\n{annex}\nAnnex II\n{annex}\n"
    got = [p.article_section for p in _india("Circular on Cyber Security Controls", text)]
    assert "Paragraph 5" in got                                 # was in no unit
    assert "Paragraph 1.1 (Annex I)" in got and "Paragraph 1.1 (Annex II)" in got
    assert len(got) == len(set(got))
