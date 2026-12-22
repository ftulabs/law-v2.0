"""Malaysian codes of practice, guidelines and standards are split per clause.

Before 2026-12-22 a code whose clauses are numbered "3.1.4" was split at "PART 3" only, so the
clause the panel cites was never a provision. All fixtures are invented."""
from __future__ import annotations

from backend.pipeline import clause_outline
from backend.pipeline.extraction import extract_provisions
from backend.schemas import DiscoveredDoc, DocFormat, Economy, OCRMetrics


def _sentence(n) -> str:
    return (f"A widget operator must keep record {n} of every widget it handles and must show "
            f"that record to the Widget Registrar when the Registrar asks for it.")


def _extract(text: str, economy=Economy.MY):
    doc = DiscoveredDoc(doc_id="w", economy=economy, title="Widget Sector Paper",
                        source_url="https://example.test/w.pdf", portal="x",
                        fmt=DocFormat.PDF_TEXT)
    return extract_provisions(doc, text, OCRMetrics())


def _by_label(text: str) -> dict[str, str]:
    provs = _extract(text)
    labels = [p.article_section for p in provs]
    assert len(labels) == len(set(labels)), labels
    return {p.article_section: p.verbatim_snippet for p in provs}


CONTINUOUS = "\n".join(
    ["PART 1", "INTRODUCTION", "1.1 SCOPE"]
    + [f"1.1.{i} {_sentence(i)}" for i in range(1, 4)]
    + ["PART 2", "HANDLING OF WIDGETS", "2.1 GENERAL RULE"]
    + [f"2.1.{i} {_sentence(i)}" for i in range(1, 5)]
    + ["2.2 STORAGE", f"2.2.1 {_sentence('s')}",
       "2.2.2 Storage is allowed where the:", "2.2.2.1 widget is clean;", "2.2.2.2 widget is dry;",
       f"2.2.3 {_sentence('t')}"]
    + ["SCHEDULE 1", "NOTES FOR WIDGET OWNERS", "PART I", "YOUR POSITION"]
    + [f"{i}. {_sentence(i)}" for i in range(1, 5)])

RESTARTING = "\n".join(
    line for part in range(1, 4)
    for line in [f"PART {part}", "HEADING"]
    + [f"{c}.0 Topic\n{c}.1 {_sentence(c)}\n{c}.2 {_sentence(c)}" for c in range(1, 4)])


def test_each_clause_is_a_provision_and_headings_go_with_their_first_clause():
    got = _by_label(CONTINUOUS)
    assert "Clause 2.1.4" in got and "Clause 2.2.3" in got
    assert got["Clause 2.2.1"].startswith("2.2 STORAGE\n2.2.1 A widget operator")
    assert not any(label.lower().startswith("part") for label in got)
    assert got["Clause 2.1.4"] == f"2.1.4 {_sentence(4)}"


def test_a_schedule_with_parts_of_its_own_is_still_the_schedule():
    got = _by_label(CONTINUOUS)
    assert got["Schedule 1, paragraph 4"].startswith("4. A widget operator")
    assert not any(label.startswith("Part I") for label in got)


def test_the_part_is_named_when_clause_numbers_restart():
    got = _by_label(RESTARTING)
    assert {"Clause 2.1 (Part 1)", "Clause 2.1 (Part 2)", "Clause 2.1 (Part 3)"} <= set(got)
    assert got["Clause 3.1 (Part 2)"].startswith("3.0 Topic\n3.1 ")


def test_contents_list_is_not_a_set_of_clauses():
    toc = "TABLE OF CONTENTS\n" + "\n".join(
        f"{a}.{b} Entry {a}{b}" for a in range(1, 4) for b in range(1, 4)) + "\n"
    got = _by_label(toc + CONTINUOUS)
    assert not any("Entry" in text for text in got.values())
    assert "Clause 2.1.4" in got


def test_an_act_keeps_the_ordinary_path():
    act = "\n".join(f"Heading {n}\n{n}. (1) {_sentence(n)}\n(2) {_sentence(n)}" for n in range(1, 20))
    act += "\nThe rates are:\n" + "\n".join(f"{i}.{i} per cent" for i in range(1, 10))
    assert clause_outline.split(act) is None
    assert "Section 7" in [p.article_section for p in _extract(act)]


def test_other_economies_are_untouched():
    labels = [p.article_section for p in _extract(CONTINUOUS, Economy.SG)]
    assert not any(label.startswith("Clause") for label in labels)


def test_a_running_banner_does_not_enter_a_clause():
    banner = "Widget Sector Paper For Operators Under The Widgets Act 1999"
    clauses = CONTINUOUS.split("\n")
    pages = [clauses[i:i + 5] for i in range(0, len(clauses), 5)]
    text = "\n".join(f"\x0c{n}\x0c\n{banner}\n" + "\n".join(p) for n, p in enumerate(pages, 1))
    got = _by_label(text)
    assert "Clause 2.1.4" in got
    assert not any(banner in t for t in got.values())
