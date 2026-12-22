"""PaddleOCR: the page filter is honoured, the detector's picture is capped, and OCR text of a
mixed PDF lands on the page it was read from. The engine itself is replaced: no model is loaded."""
import sys
import types

import pytest

from backend.pipeline import ocr, pdf_inspect
from backend.providers import ocr_paddle
from backend.providers.ocr_base import OCRPageResult, OCRProvider, OCRResult
from backend.schemas import OCRMetrics

PDF = "data/samples/SG/mas_notice_655.pdf"


@pytest.fixture
def engine(monkeypatch):
    built = {}

    class Fake:
        def __init__(self, **kw):
            built.update(kw, pages=0)

        def predict(self, img):
            built["pages"] += 1
            return [{"rec_texts": ["line"], "rec_scores": [0.9]}]
    monkeypatch.setitem(sys.modules, "paddleocr", types.SimpleNamespace(PaddleOCR=Fake))
    return built


def test_only_the_pages_asked_for_are_read(engine):
    got = ocr_paddle.PaddleOCRProvider(lang="th").ocr_pdf(PDF, pages=[1])
    assert engine["pages"] == 1 and [p.page for p in got.pages] == [1]


def test_the_detector_never_sees_a_full_size_page(engine):
    ocr_paddle.PaddleOCRProvider(lang="th")
    assert engine["text_det_limit_type"] == "max"
    assert engine["text_det_limit_side_len"] == ocr_paddle.DET_SIDE <= 1000


def test_ocr_text_of_a_mixed_pdf_stays_on_its_own_page(monkeypatch):
    class Whole(OCRProvider):
        """Ignores `pages`, and one page has a blank line in it: joined text cannot be split back."""
        name = "whole"

        def ocr_pdf(self, pdf_path, pages=None):
            out = [OCRPageResult(1, "one", 1.0), OCRPageResult(2, "two\n\nstill two", 1.0),
                   OCRPageResult(3, "three", 1.0), OCRPageResult(4, "four", 1.0)]
            return OCRResult("\n\n".join(p.text for p in out), out, self.name)

    class Prof:
        engine, doc_type, page_count = "t", "mixed", 4
        needs_any_ocr, is_fully_scanned, pages_needing_ocr = True, False, {2, 4}

        def text_pages(self):
            return [1, 3]
    monkeypatch.setattr(pdf_inspect, "profile_pdf", lambda *a, **k: Prof())
    monkeypatch.setattr(ocr, "_pdf_page_texts", lambda path, pages=None: {1: "first layer", 3: "a third"})
    text, metrics = ocr._extract_pdf("x.pdf", Whole(), OCRMetrics())
    pages = ocr.PAGE_MARK_RE.split(text)
    assert [x.strip() for x in pages[2::2]] == ["first layer", "two\n\nstill two", "a third", "four"]
    assert metrics.used


def test_a_slanted_watermark_is_not_read_as_text():
    from backend.pipeline import ocr
    chars = [dict(text=t, matrix=m) for t, m in (
        ("a", (12, 0, 0, 12, 0, 0)), ("I", (.71, .71, -.71, .71, 0, 0)), ("b", (0, 9, -9, 0, 0, 0)),
        ("c", (12, 0, 2.5, 12, 0, 0)))]                    # upright, watermark, sideways table, italic
    ocr._drop_watermark(chars)
    assert "".join(c["text"] for c in chars) == "abc"
