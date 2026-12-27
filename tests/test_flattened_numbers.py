"""Russian articles whose raised figure the page prints on the line."""
from backend.pipeline import extraction
from backend.pipeline.flattened_numbers import restore
from backend.schemas import DiscoveredDoc, DocFormat, Economy, OCRMetrics


def _r(*numbers):
    return [x.split(" ", 1)[1] for x in restore([f"Статья {n}" for n in numbers])]


def test_an_inserted_article_is_read_from_its_place():
    assert _r(*range(1, 11), 101, 102, "102-1", 103, 11, 111, 12) == [
        *map(str, range(1, 11)), "10.1", "10.2", "10.2-1", "10.3", "11", "11.1", "12"]


def test_the_same_figures_in_a_long_code_are_an_article_of_its_own():
    n = list(range(1, 106))
    assert _r(*n) == list(map(str, n))
    assert _r(*n[:104], 1041, 1042, 105)[-4:] == ["104", "104.1", "104.2", "105"]


def test_a_part_that_opens_late_and_a_gap_of_repealed_articles():
    assert _r(143, 144, 145, 1451, 146) == ["143", "144", "145", "145.1", "146"]
    assert _r(352, 353, 3891, 3892, 390) == ["352", "353", "389.1", "389.2", "390"]


def test_a_cross_reference_at_a_line_start_does_not_break_the_order():
    assert _r(8, 9, 10, 159, 101, 11, 12) == ["8", "9", "10", "159", "10.1", "11", "12"]


def test_only_the_label_changes():
    text = "\n".join(f"Статья {n}. Обязанности оператора\nОператор обязан хранить сведения {n} лет.\n"
                     for n in (9, 10, 101, 11))
    doc = DiscoveredDoc(doc_id="x", economy=Economy.RU, title="О связи", portal="p",
                        source_url="http://www.kremlin.ru/acts/bank/1/print", fmt=DocFormat.HTML)
    got = extraction.extract_provisions(doc, text, OCRMetrics())
    assert [p.article_section for p in got] == ["Статья 9", "Статья 10", "Статья 10.1", "Статья 11"]
    assert "101 лет" in got[2].verbatim_snippet
    doc.source_url = "http://pravo.gov.ru/x"
    assert [p.article_section for p in extraction.extract_provisions(doc, text, OCRMetrics())][2] == "Статья 101"
