"""Laos: the gazette publishes scans and legacy-font files, read by Tesseract and cut by article.

No test needs the Tesseract program: a stand-in for `pytesseract` says what it would return.
"""
from __future__ import annotations

import sys
import types

import pytest

from backend.pipeline import lao_outline
from backend.pipeline import ocr as ocr_mod
from backend.providers import ocr_factory
from backend.providers.ocr_base import OCRPageResult, OCRProvider, OCRResult

LAO = "ກົດໝາຍສະບັບນີ້ ກໍານົດ ຫຼັກການ ແລະ ມາດຕະການ"


def _fake_pytesseract(monkeypatch, languages):
    fake = types.SimpleNamespace(get_languages=lambda config="": languages,
                                 pytesseract=types.SimpleNamespace(tesseract_cmd=""),
                                 Output=types.SimpleNamespace(DICT="dict"))
    monkeypatch.setitem(sys.modules, "pytesseract", fake)


def test_tesseract_is_chosen_for_lao_where_it_has_the_language(monkeypatch):
    pytest.importorskip("pypdfium2")
    _fake_pytesseract(monkeypatch, ["eng", "lao", "osd"])
    provider = ocr_factory.get_ocr_provider("rapidocr", economy="LA")
    assert provider.name == "tesseract" and provider.lang == "lao+eng"
    assert provider.substituted_for == "rapidocr"


def test_without_the_lao_data_the_clear_error_stays(monkeypatch):
    _fake_pytesseract(monkeypatch, ["eng", "osd"])
    monkeypatch.setattr(ocr_factory.settings, "vlm_ocr_auto_fallback", False)
    provider = ocr_factory.get_ocr_provider("rapidocr", economy="LA")
    assert isinstance(provider, ocr_factory.UnavailableOCR)
    with pytest.raises(RuntimeError, match="can read Lao"):
        provider.ocr_pdf("anything.pdf")


def test_the_printed_lines_of_a_page_are_kept():
    from backend.providers.ocr_tesseract import _lines
    data = {"text": ["", "ມາດຕາ", "1", "ຈຸດປະສົງ", "ກົດໝາຍ"], "conf": ["-1", "90", "80", "70", "60"],
            "block_num": [1, 1, 1, 1, 1], "par_num": [1, 1, 1, 1, 1], "line_num": [0, 1, 1, 1, 2]}
    text, confidence = _lines(data)
    assert text == "ມາດຕາ 1 ຈຸດປະສົງ\nກົດໝາຍ"
    assert confidence == pytest.approx(0.75)


def _doc(*heads):
    return "".join(f"{h} ຫົວຂໍ້\n{LAO}\n" for h in heads)


def _labels(text):
    return [b[2] for b in lao_outline.split(text)]


def test_misread_headings_and_digits_are_labelled_by_their_place():
    # "83" between 2 and 4 is article 3; the heading word is read four different ways
    text = _doc("ມາດຕາ 1.", "ມາດຕໆ 2", "ມາດດຕາ 83", "ມາວຕາ 4", "ມາດດ9 5")
    assert _labels(text) == [f"ມາດຕາ {n}" for n in range(1, 6)]
    start, end, _, _ = lao_outline.split(text)[2]
    assert text[start:end] == "ມາດດຕາ 83"                # the text itself is left as read


def test_references_and_measures_are_not_articles():
    text = _doc("ມາດຕາ 1", "ມາດຕາ 2") + "ມາດຕາ 90 ຂອງກົດໝາຍນີ້\nມາດຕະການ 3 ຢ່າງ\n" + _doc("ມາດຕາ 3")
    assert _labels(text) == ["ມາດຕາ 1", "ມາດຕາ 2", "ມາດຕາ 3"]


def test_an_unread_heading_does_not_lose_the_rest_and_lao_digits_count():
    assert _labels(_doc("ມາດຕາ ໑", "ມາດຕາ ໒", "ມາດຕາ ໔", "ມາດຕາ ໕")) == [
        "ມາດຕາ 1", "ມາດຕາ 2", "ມາດຕາ 4", "ມາດຕາ 5"]


def test_the_instrument_in_front_of_a_law_is_named_apart():
    cover = "ມາດຕາ 1 ປະກາດໃຊ້\nມາດຕາ 2 ລັດຖະດໍາລັດ ສະບັບນີ້\n"
    text = cover + _doc("ມາດຕາ 1", "ມາດຕາ 2", "ມາດຕາ 3")
    assert _labels(text) == ["ລັດຖະດໍາລັດ, ມາດຕາ 1", "ລັດຖະດໍາລັດ, ມາດຕາ 2",
                             "ມາດຕາ 1", "ມາດຕາ 2", "ມາດຕາ 3"]


def test_an_english_translation_is_not_read_again_in_lao(tmp_path, monkeypatch):
    from backend.schemas import DiscoveredDoc, DocFormat, Economy, OCRMetrics

    english = ("Article 1. The provisions of this law shall apply to any person and to the data "
               "of the state. ") * 20
    monkeypatch.setattr(ocr_mod, "_extract_pdf", lambda path, p, m, eco=None: (english, OCRMetrics()))

    class Reader(OCRProvider):
        name = "tesseract"

        def ocr_pdf(self, pdf_path, pages=None):
            return OCRResult(text=LAO * 20, pages=[OCRPageResult(1, LAO * 20, 0.9)],
                             provider=self.name)

    doc = DiscoveredDoc(economy=Economy.LA, doc_id="d", law_name="Education Law", title="Education Law", portal="gazette",
                        source_url="https://x/a.pdf",
                        local_path=str(tmp_path / "a.pdf"), fmt=DocFormat.PDF_TEXT)
    text, _ = ocr_mod._extract_document_text(doc, Reader())
    assert text == english


def test_a_number_read_as_letters_is_placed_between_its_neighbours():
    # "ອ1" is 31 read as letters, and the 32 after it is read "82"
    heads = [f"ມາດຕາ {n}" for n in range(1, 31)] + ["ມາດຕາ ອ1", "ມາດຕາ 82", "ມາດຕາ 33", "DINO) 34."]
    assert _labels(_doc(*heads)) == [f"ມາດຕາ {n}" for n in range(1, 35)]
    assert _labels(_doc("ມາດຕາ 1", "ມາດຕາ 2", "ມາດຕາ ອອ", "ມາດຕາ 9")) == ["ມາດຕາ 1", "ມາດຕາ 2"]


def test_latin_lines_alone_are_not_lao_articles():
    assert lao_outline.split("Page 1 of the text\nRule 2 applies\nPart 3 follows\n") == []
