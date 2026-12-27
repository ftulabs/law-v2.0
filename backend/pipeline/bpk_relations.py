"""What a regulation's own page on peraturan.bpk.go.id says about its text: the files it is
printed in, and the instruments that amended or replaced it.

BPK publishes no consolidated text. The page of the Banking Act holds the Act as signed in 1992
and, under "Diubah dengan" (amended by), a link to each Act that changed it; what is in force is
the two read together. Measured 2026-12-27 on the 109 Indonesian documents of one run: 39 pages
carry "Diubah dengan" or "Dicabut dengan" (replaced by), and most of the instruments named there
were not among the documents read — the present health Act stood one link from the repealed one.

Nothing is named here: the portal's own links are followed from what the search found.
"""
from __future__ import annotations

import html as _html
import re
import urllib.parse
from typing import Callable

from ..schemas import DiscoveredDoc, Economy
from . import portal

Log = Callable[[str], None]

_ID = re.compile(r"/Details/(\d+)")
_FILE = re.compile(r'href="(/Download/\d+/[^"]+\.pdf)"', re.I)
#: A law's own text cut into several files says so: "Batang Tubuh - Hal. 151-317", "Bagian 2".
#: Elucidation, annexes, translations and second copies are other documents and carry no such mark.
_PART = re.compile(r"batang[ _]tubuh|\bhal(?:aman)?[._ ]+\d+|\b(?:bagian|jilid|buku|part)[._ ]+(?:\d|[ivx]+\b)",
                   re.I)
_NOT_BODY = re.compile(r"penjelasan|lampiran|annex|terjemahan|abstrak", re.I)
_BLOCK = r'>\s*{}\s*:\s*</div>\s*</div>(.*?)</ol>'
_LINK = re.compile(r'<a[^>]+href="(/Details/\d+/[^"]*)"[^>]*>([^<]+)</a>(.*?)</li>', re.S)
_NUMBER = re.compile(r"\b(?:nomor|no\.?)\s*(\S+)\s+tahun\s+(\d{4})", re.I)
_AMENDS = re.compile(r"—\s*perubahan\b.*?\batas\b(.*)$", re.I)
_TITLE = re.compile(r"Judul\s*</div>\s*<div[^>]*>(.*?)</div>", re.S)


def body_files(page: str, base: str) -> list[str]:
    """The files that together hold the law's articles, in page order; the first file alone when
    the page does not mark its files as parts of one text."""
    files = list(dict.fromkeys(_FILE.findall(page)))
    named = [(f, urllib.parse.unquote(f.rsplit("/", 1)[1]).replace("_", " ")) for f in files]
    parts = [f for f, n in named if _PART.search(n) and not _NOT_BODY.search(n)]
    return [urllib.parse.urljoin(base, f) for f in (parts if len(parts) > 1 else files[:1])]


def related(page: str, base: str, relation: str) -> list[tuple[str, str]]:
    """(address, title) of each instrument listed under `relation`, e.g. "Diubah dengan"."""
    m = re.search(_BLOCK.format(re.escape(relation)), page, re.S)
    out = []
    for href, name, rest in _LINK.findall(m.group(1)) if m else ():
        subject = re.sub(r"^\s*tentang\s+", "", _text(rest), flags=re.I)
        out.append((urllib.parse.urljoin(base, href), f"{_text(name)} — {subject}"))
    return out


def full_title(page: str) -> str:
    """"Undang-undang (UU) Nomor 36 Tahun 2014 — Tenaga Kesehatan", as the search rows write it."""
    m = _TITLE.search(page)
    head, sep, subject = _text(m.group(1)).partition(" tentang ") if m else ("", "", "")
    return f"{head} — {subject}" if sep else ""


def _text(fragment: str) -> str:
    return " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def follow(docs: list[DiscoveredDoc], cfg: dict, economy: Economy, portal_name: str,
           open_page: Callable[[str], str | None], log: Log) -> None:
    """Add to `docs`, the documents that will be read, the instruments that amended or replaced
    them, best document first and `cfg["max_added"]` at most.

    An instrument that amends a REPEALED law is left out (its successor carries the rule), and so
    is an amending one that is itself repealed. The repealed law is kept: it was found on its
    own merits, and dropping it is a judgement about time this module does not make.
    """
    room = int(cfg.get("max_added") or 0)
    if not room:
        return
    by_id = {_key(d.source_url): d for d in docs if "peraturan.bpk.go.id" in d.source_url}
    queue = sorted(by_id.values(), key=lambda d: d.relevance_score, reverse=True)
    opened, added, left = set(), 0, 0
    pages: dict[str, str] = {}
    reached: list[DiscoveredDoc] = []

    def page_of(url: str) -> str:
        k = _key(url)
        if k not in pages:
            pages[k] = open_page(url) or ""
        return pages[k]

    while queue:
        doc = queue.pop(0)
        if _key(doc.source_url) in opened:
            continue
        opened.add(_key(doc.source_url))
        page = page_of(doc.source_url)
        replaced = related(page, doc.source_url, "Dicabut dengan")
        changed = related(page, doc.source_url, "Diubah dengan")
        names = "; ".join(t.partition(" — ")[0] for _, t in (replaced or changed)[:3])
        if replaced:
            doc.validity_note = f"NOT IN FORCE: replaced by {names} (the portal's own record)."
        elif changed:
            doc.validity_note = (f"AS FIRST MADE: later amended by {names}; the portal keeps no "
                                 f"consolidated text.")
        for url, title in replaced or changed:
            if _key(url) in by_id:
                continue
            if not replaced and not _concerns(title, doc, doc in reached):
                continue
            theirs = page_of(url)
            if not replaced and related(theirs, url, "Dicabut dengan"):
                continue
            if added >= room:
                left += 1
                continue
            new = portal.make_doc(economy, url, full_title(theirs) or title, portal_name,
                                  score=round(max(0.05, doc.relevance_score - 0.01), 4))
            new.found_by_terms = list(doc.found_by_terms)
            new.found_by_indicators = list(doc.found_by_indicators)
            by_id[_key(url)] = new
            docs.append(new)
            reached.append(new)
            queue.append(new)                      # what replaced it may itself be amended
            added += 1
    log(f"[id_bpk] amended or replaced by (the portal's own links, {len(opened)} pages read): "
        f"{added} instruments added" + (f", {left} left out" if left else ""))


def _concerns(title: str, doc: DiscoveredDoc, reached: bool) -> bool:
    """Is the amending instrument `title` about `doc`? The page of an omnibus law lists every
    amendment to every law it touched: "Third amendment to the Shipping Act" stood under the
    job-creation law (2026-12-27). One that names the law it amends must name this one. One that
    names none (an omnibus law itself) is taken for a document the search found, and not for one
    `reached` through a link."""
    m = _AMENDS.search(title)
    named = _NUMBER.search(m.group(1)) if m else None
    own = _NUMBER.search(doc.title.partition(" — ")[0])
    if named and own:
        return (named.group(1).lower(), named.group(2)) == (own.group(1).lower(), own.group(2))
    return not reached


def _key(url: str) -> str:
    m = _ID.search(url or "")
    return m.group(1) if m else url
