"""The original document behind a row: what can be shown, where the quote is in it, what to say.

One question answered for the "Check the quote" pane, whatever the file is:

    PDF with text      the published page as a picture, the quote's lines marked
    scanned PDF        the same, with the lines found by reading that one page; unmarked when the
                       reading does not contain the quote, or this computer has no light reader
                       for the script
    web page           a safe copy of the stored page with the quote marked
    anything else      no original to show; the pane falls back to the extracted text

A mark is drawn only where the quote was located in the original itself, never carried over
from the extracted text. `why` holds the sentence the pane shows when there is no original.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from backend.export import source_file, source_text

from . import original_html, original_pdf

GONE = "The original file is no longer stored; showing the extracted text."
AS_TEXT = ("This law reached the system as text, not as a published page, so there is no original "
           "page to show here. Showing the extracted text.")
EMPTY_PAGE = ("The stored web page holds no law text: the site fills it in with a script that is "
              "not run here. Showing the extracted text.")
NO_DOCUMENT = "This result does not cite a stored document. Showing what was kept with it."
ENTRY_ONLY = {"indiacode.gov.in"}      # /handle/ pages: title and details, never the section's text
LATE_TEXT = {"www.law.go.th", "legalinfo.mn"}      # the page asks for its text after it has opened
WORD_COPY = {"lead": "The portal's own Word copy.",
             "text": "The site offers this law as a Word download. This is that file as received; "
                     "the words are unchanged."}
ACT_PDF = {"lead": "The whole Act.",
           "text": "The portal lists this law section by section. This is its PDF of the whole Act, "
                   "opened where the quote is."}
MIN_LETTERS = 200              # a page with less text than this is an empty shell, not a law
INDIA_REBUILT = "<html><body><h1>"        # adapter_india._seed: one section per file


def page_hint(m, found_page: int | None) -> int | None:
    if found_page:
        return found_page
    hit = re.search(r"\bp\.\s*(\d+)", getattr(m, "location_ref", None) or "")
    return int(hit.group(1)) if hit else None


@lru_cache(maxsize=8)
def _page_text(path: str, mtime: float) -> str:
    from backend.pipeline.ocr import _read_html                 # noqa: PLC0415 — heavy import
    return original_html.plain_text(_read_html(path))


def _stored_page(m) -> str:
    """The words of the stored web page the live address shows, or ""."""
    src = source_file.find(getattr(m, "source_pdf_path", None))
    try:
        if src and src.suffix.lower() in (".html", ".htm") and src.stat().st_size <= original_html.MAX_CHARS:
            return _page_text(str(src), src.stat().st_mtime)
    except Exception:  # noqa: BLE001 — the link then names the quote's plain first and last words
        pass
    return ""


def official_link(m, page: int | None = None) -> tuple[str, str] | None:
    """(address, what opening it does) for the official source, or None. `page` is where the quote
    was found, for a law whose published PDF is a file of its own (India)."""
    url = getattr(m, "source_url", "") or ""
    if not url.startswith(("http://", "https://")):
        return None
    host = (urlsplit(url).hostname or "").lower()
    if host in ENTRY_ONLY and "/handle/" in url:
        published = source_file.original_of(getattr(m, "source_pdf_path", None))
        if published and published[1].get("kind") == "act_pdf":
            return (published[1]["url"] + (f"#page={page}" if page else ""),
                    "Opens the official PDF of the whole Act in a new tab. The quote is not marked "
                    "there" + (f"; it is on page {page}." if page else "."))
        return url, ("Opens this section's entry on the official site in a new tab. The entry shows "
                     "the section's details only, not its text.")
    if urlsplit(url).path.lower().endswith(".pdf"):
        return url, "Opens the published PDF in a new tab."
    if (getattr(m, "source_pdf_path", None) or "").lower().endswith(".pdf"):
        return url, "Opens the law's page on the official site in a new tab."
    if host in LATE_TEXT:
        return (original_html.text_fragment_url(url, m.verbatim_snippet),
                "Opens the law's page in a new tab. The site fills in the text after the page opens, "
                "so the browser may not mark the quote.")
    return (original_html.text_fragment_url(url, m.verbatim_snippet, _stored_page(m)),
            "Opens the live page in a new tab. Most browsers mark the quote there if the page "
            "still has the same words.")


def _pages_words(pages: list[int]) -> str:
    if len(pages) == 1:
        return f"page {pages[0]}"
    return "pages " + ", ".join(map(str, pages[:-1])) + f" and {pages[-1]}"


def describe(status: str, score: float, where: str, kind: str, reader: str = "text",
             left_out: list[str] = (), too_long: bool = False) -> tuple[str, str, str]:
    """(tone, title, detail). `where` is e.g. "on page 5"; `kind` "published PDF"/"web page"."""
    by_ocr = (" The page is a picture, so its words were read by OCR to find the quote."
              if reader == "ocr" else "")
    if status == "exact":
        return "found", "Matches the original", f"The quote appears word for word {where}.{by_ocr}"
    if status == "normalised":
        return ("found", "Matches the original",
                f"The same words appear {where}; only spacing or punctuation differs.{by_ocr}")
    if status == "approximate" and left_out:
        some = "; ".join(f"“{x[:70]}{'…' if len(x) > 70 else ''}”" for x in left_out[:2])
        rest = f" and {len(left_out) - 2} more" if len(left_out) > 2 else ""
        return ("approx", "The quote leaves out words that are in the original",
                f"All of its own words are marked {where}. Between them the law also says {some}"
                f"{rest}, left unmarked. Read what is missing before you accept.{by_ocr}")
    if status == "approximate":
        return ("approx", "Close match, not word for word",
                f"The marked passage {where} is the closest one: it and the quote agree on about "
                f"{min(99, int(score * 100))}% of their characters. Read it before you accept.{by_ocr}")
    if too_long:
        return ("unmarked", "This quote is too long to be marked on a scan",
                "It starts on this page and runs over more pages than are read by OCR at a time. "
                "Turn the pages to read it, or compare with the extracted text shown below.")
    if reader == "none":
        return ("unmarked", "This page is a picture, so the quote is not marked",
                "The page could not be read well enough on this computer to find the quote on it. "
                "Compare the page with the extracted text shown below it.")
    return ("unmarked", "Quote not found in the original, so nothing is marked",
            ("These pages are pictures. The ones around the quote were read by OCR, and the quoted "
             "words were not found on them." if reader == "ocr" else
             f"The quoted words were not found in the {kind}.")
            + " Compare it with the extracted text shown below it.")


def load(m, found_page: int | None = None) -> dict:
    """{"kind": "pdf" | "html" | None, ...}. Never raises."""
    path = getattr(m, "source_pdf_path", None)
    if not path:
        return {"kind": None, "why": NO_DOCUMENT}
    published = source_file.original_of(path)
    if published:                  # the law was read as text; this is the page or PDF of it
        got = _open(m, published[0], found_page, published[1].get("kind") or "")
        # A PDF of the whole Act without the quote in it says less than the section as received.
        if got["kind"] and (got["status"] != "not_found" or published[1].get("kind") != "act_pdf"):
            return got
    src = source_file.find(path)
    if src is None:
        return {"kind": None, "why": GONE}
    return _open(m, src, found_page)


def _open(m, src: Path, found_page: int | None, kind: str = "") -> dict:
    ext = src.suffix.lower()
    try:
        if ext == ".pdf":
            return dict(_pdf(m, src, None if kind else found_page),
                        note=ACT_PDF if kind == "act_pdf" else None)
        if ext in (".html", ".htm"):
            got = _html(m, src)
            if got["kind"] and kind == "word_export":
                got["note"] = WORD_COPY
            return got
    except Exception as e:  # noqa: BLE001 — the extracted text is always there to fall back on
        reason = str(e) if isinstance(e, RuntimeError) else type(e).__name__
        return {"kind": None, "why": f"The original file could not be opened ({reason}). "
                                     f"Showing the extracted text."}
    return {"kind": None, "why": AS_TEXT}


def _pdf(m, src: Path, found_page: int | None) -> dict:
    economy = getattr(m.economy, "value", m.economy)
    steer = ""
    if getattr(getattr(m, "ocr", None), "used", False):
        kept = source_text.find_text(m.source_pdf_path)
        steer = kept.text if kept else ""
    a = original_pdf.open_at_quote(str(src), m.verbatim_snippet, page_hint(m, found_page), economy, steer)
    marked = sorted(int(p) for p in a["marks"])
    where = f"on {_pages_words(marked)}" if marked else ""
    tone, title, detail = describe(a["status"], a["score"], where, "published PDF", a["reader"],
                                   a["left_out"], a.get("too_long", False))
    if len(marked) > 1:
        detail += " It runs over a page break; turn the page to see the rest."
    return {"kind": "pdf", "path": str(src), "pages": a["pages"], "open": a["open"],
            "marks": {int(p): r for p, r in a["marks"].items()}, "status": a["status"],
            "scanned": a["scanned"], "tone": tone, "title": title, "detail": detail, "note": None}


def _html(m, src: Path) -> dict:
    from backend.pipeline.ocr import _read_html                 # noqa: PLC0415 — heavy import
    raw = _read_html(str(src))
    a = original_html.build(raw, m.verbatim_snippet)
    if a["status"] == "too_large":
        return {"kind": None, "why": "The stored web page is too large to show here. Showing the "
                                     "extracted text."}
    if a["letters"] < MIN_LETTERS and a["status"] == "not_found":
        return {"kind": None, "why": EMPTY_PAGE}
    tone, title, detail = describe(a["status"], a["score"], "on the stored web page", "stored web page")
    if raw.startswith(INDIA_REBUILT):
        note = {"lead": "One section only.",
                "text": "The portal supplied this law section by section, as text. This is that "
                        "section as received, not the portal's own page."}
    else:
        note = {"lead": "Saved copy of the web page.",
                "text": "The site's own styling, pictures and links are left out; the words are "
                        "unchanged."}
    return {"kind": "html", "html": a["html"], "status": a["status"], "tone": tone, "title": title,
            "detail": detail, "note": note}
