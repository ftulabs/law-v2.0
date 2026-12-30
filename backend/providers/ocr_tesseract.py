"""Tesseract OCR provider (requires the system `tesseract` binary and its language data).

Heavy imports are deferred to __init__ so importing this module never fails on a
machine without the binaries — the factory only instantiates when selected. Pages are
rendered with pypdfium2, so no poppler is needed.
"""
from __future__ import annotations

import os

from .ocr_base import OCRProvider, OCRResult, OCRPageResult

#: Measured on Lao gazette scans: 300 dpi with Tesseract's own page segmentation (--psm 3).
_DPI = 300
_CONFIG = "--psm 3"


class TesseractOCR(OCRProvider):
    name = "tesseract"

    def __init__(self, tesseract_cmd: str = "", lang: str = "eng"):
        import pytesseract
        import pypdfium2

        self._pytesseract = pytesseract
        self._pdfium = pypdfium2
        # Was omitted entirely, so Tesseract fell back to `eng` for every document. It is also
        # the ONLY engine here that reads Lao, and the only one that can combine scripts in a
        # single pass ("tha+eng"), which matters for bilingual gazettes.
        self.lang = lang or "eng"
        if tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
        # The Python package alone reads nothing. Fail HERE, so the factory can say that no
        # engine reads this script instead of failing on every page of every document.
        missing = set(self.lang.split("+")) - set(pytesseract.get_languages(config=""))
        if missing:
            raise RuntimeError(f"tesseract has no language data for {', '.join(sorted(missing))}")
        # Tesseract's own threads cost more CPU time than they save on a page.
        os.environ.setdefault("OMP_THREAD_LIMIT", "1")

    def ocr_pdf(self, pdf_path: str, pages: list[int] | None = None) -> OCRResult:
        doc = self._pdfium.PdfDocument(pdf_path)
        want = set(pages) if pages else None
        out: list[OCRPageResult] = []
        try:
            for idx in range(1, len(doc) + 1):
                if want is not None and idx not in want:
                    continue
                img = doc[idx - 1].render(scale=_DPI / 72.0).to_pil()
                data = self._pytesseract.image_to_data(
                    img, lang=self.lang, config=_CONFIG,
                    output_type=self._pytesseract.Output.DICT)
                text, confidence = _lines(data)
                out.append(OCRPageResult(page=idx, text=text, confidence=confidence))
        finally:
            doc.close()
        return OCRResult(text="\n\n".join(p.text for p in out), pages=out, provider=self.name)


def _lines(data: dict) -> tuple[str, float | None]:
    """Tesseract's word table as (text with its printed lines, mean word confidence).

    Extraction finds an article by its heading at the START of a line, so the page must not be
    returned as one long line of words."""
    lines: dict[tuple, list[str]] = {}
    confs = []
    for i, word in enumerate(data["text"]):
        if not word.strip():
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append(word)
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            continue
        if conf >= 0:
            confs.append(conf / 100.0)
    text = "\n".join(" ".join(words) for words in lines.values())
    return text, (sum(confs) / len(confs) if confs else None)
