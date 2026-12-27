"""Give the words of a scanned Latin-script page their spaces back.

RapidOCR's built-in recogniser is a Chinese-English model, and on some English scans it reads
every letter and drops the spaces: "TheLlCENSEEshallmaintainallcommercialrecords". No search term
matches that, so a licence's clause on keeping records was read, split and never graded
(India, 2026-12-27). PaddleOCR's English model reads the same line with its spaces but is far too
slow for whole pages; here it reads only the lines of a page that came out jammed (0.15 s a line).

A second reading replaces the first only when both agree on the letters, so this changes spacing
and never what the page says. Without PaddleOCR installed the first reading stands."""
from __future__ import annotations

import re
import threading
from difflib import SequenceMatcher

MODEL = "en_PP-OCRv5_mobile_rec"
#: Longer than any word of English or Indonesian law ("mempertanggungjawabkan" has 22 letters).
_LONG_RUN = re.compile(r"[A-Za-z]{23,}")
_JAMMED_FROM = 2
_AGREE = 0.9

_lock = threading.Lock()
_reader = None                      # None: not tried; False: not available here


def is_jammed(text: str, pages: int = 1) -> bool:
    """A page with two such runs; a document with one a page (40 of 133 stored scans, most of
    them Malaysian codes of practice, 2026-12-27)."""
    return len(_LONG_RUN.findall(text or "")) >= max(_JAMMED_FROM, pages)


def same_letters(a: str, b: str) -> bool:
    a, b = ("".join(t.split()).casefold() for t in (a, b))
    if sum(c.isalpha() and not c.isascii() for c in a) > sum(
            c.isalpha() and not c.isascii() for c in b):
        return False                # the English model has no "ç" or "ã"
    return a == b or SequenceMatcher(None, a, b, autojunk=False).ratio() >= _AGREE


def _crop(img, box):
    import cv2
    import numpy as np
    b = np.array(box, dtype=np.float32)
    w = int(max(np.linalg.norm(b[0] - b[1]), np.linalg.norm(b[2] - b[3])))
    h = int(max(np.linalg.norm(b[0] - b[3]), np.linalg.norm(b[1] - b[2])))
    if w < 2 or h < 2:
        return None
    to = np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32)
    return cv2.warpPerspective(img, cv2.getPerspectiveTransform(b, to), (w, h),
                               borderMode=cv2.BORDER_REPLICATE, flags=cv2.INTER_CUBIC)


def _read(crops: list) -> list[str] | None:
    """The English model's reading of each line, or None where it cannot run."""
    global _reader
    with _lock:
        if _reader is False:
            return None
        # oneDNN is twelve times faster and fails on some CPU builds, at the first prediction.
        for fast in ((True, False) if _reader is None else (None,)):
            try:
                if fast is not None:
                    from paddleocr import TextRecognition
                    _reader = TextRecognition(model_name=MODEL, enable_mkldnn=fast)
                return [r["rec_text"] for r in _reader.predict(crops, batch_size=8)]
            except Exception as e:  # noqa: BLE001 — the first reading still stands
                why = e
        print(f"[ocr] jammed words left as read: {MODEL} is not available ({type(why).__name__})")
        _reader = False
        return None


def restore(img, boxes: list, lines: list[str], read=_read) -> list[str]:
    """`lines` with the spaces of a jammed page restored. `read` is replaced in tests."""
    if not is_jammed("\n".join(lines)):
        return lines
    at, crops = [], []
    for i, (box, line) in enumerate(zip(boxes, lines)):
        crop = _crop(img, box) if len(line) >= 8 else None
        if crop is not None:
            at.append(i)
            crops.append(crop)
    again = read(crops) if crops else None
    if not again:
        return lines
    out = list(lines)
    for i, text in zip(at, again):
        if len(text.split()) > len(lines[i].split()) and same_letters(lines[i], text):
            out[i] = text
    return out
