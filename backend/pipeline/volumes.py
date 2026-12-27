"""A law published as several files, read as ONE law.

legislation.gov.au prints a large Act in volumes, each a PDF with its own contents table and page
numbering, and answers 404 for the single file. The precomputed corpus has read every volume
since 2026-08-15; the live run asked for one body per law and so read volume 1 alone. Measured
2026-12-25: 4 of 21 Australian documents stopped there, and what the later volumes hold (the
data-retention Part of the interception Act, the Criminal Code's computer offences) was never
split, retrieved or graded, while the law itself was counted as read.

One implementation for every path: `backend/corpus/build.py`, the run (`orchestrator`), the
discovery command (`zone1`) and `tools/measure_not_discovered.py`.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Callable

from ..schemas import DiscoveredDoc, Economy, OCRMetrics, Provision

Log = Callable[[str], None]


def body_urls(economy: Economy, source_url: str) -> list[str]:
    """Every address that has to be downloaded to hold this law's full text, in reading order."""
    from . import discovery                                         # noqa: PLC0415
    if economy == Economy.AU:
        tid = discovery._au_title_id(source_url)
        urls = discovery._au_compilation_pdf_urls(tid) if tid else []
        if urls:
            return list(urls)
    if economy == Economy.ID and "peraturan.bpk.go.id/Details/" in source_url:
        # The Election Act stands there as "Hal. 1-150" and "Hal. 151-317"; the step from the page
        # to its first file read 206 of its articles and nothing said so (2026-12-27).
        from . import bpk_relations, fetch                          # noqa: PLC0415
        page = fetch.landing_page(source_url, log=lambda _m: None)
        files = bpk_relations.body_files(page, source_url) if page else []
        if len(files) > 1:
            return files
    return [discovery._resolve_pdf_url(economy, source_url)[0]]


@dataclass
class Body:
    """What arrived for one law."""
    parts: list = field(default_factory=list)          # fetch.FetchResult, in reading order
    missing: list[str] = field(default_factory=list)   # addresses that did not arrive

    @property
    def sha256(self) -> str:
        """The law's content hash: its file's own, or that of all its files together."""
        if len(self.parts) == 1:
            return self.parts[0].sha256
        return hashlib.sha256("|".join(p.sha256 for p in self.parts).encode()).hexdigest()


def fetch_body(doc: DiscoveredDoc, log: Log = print) -> Body:
    """Download the law and record on `doc` where its text is."""
    from . import fetch                                             # noqa: PLC0415
    body = Body()
    urls = body_urls(doc.economy, doc.source_url)
    paths: list[str] = []
    for url in urls:
        got = fetch.fetch_to_cache(url, log=log)
        paths.append(got.local_path if got else "")
        if got:
            body.parts.append(got)
        else:
            body.missing.append(url)
    if body.parts:
        doc.local_path, doc.fmt = body.parts[0].local_path, body.parts[0].fmt
        doc.volumes = paths if len(urls) > 1 else []
    if len(urls) > 1:
        log(f"[fetch] {doc.title[:60]}: {len(body.parts)} of {len(urls)} volumes received")
    return body


#: The best state any volume reached is the law's: a last volume of tables has no sections.
_STATES = ("units", "passages", "whole", "empty")


def read_volumes(doc: DiscoveredDoc, ocr_provider=None
                 ) -> tuple[str, OCRMetrics, list[Provision]]:
    """(text, metrics, provisions) of a law held in several files, `doc.volumes`.

    Each volume is extracted AND SPLIT on its own, then the provisions are merged. Joining the
    texts first loses law: the splitter takes the opening of volume 2 for a table of contents and
    drops it — measured on the Telecommunications (Interception and Access) Act 1979, whose
    Part 5-1A (ss 187A-187N) vanished. A section straddling two volumes is cut in two; that is
    rare and visible, where the other failure was silent.

    A provision keeps the file and the page it stands on; its span is counted in the joined text.
    """
    from . import extraction, ocr                                   # noqa: PLC0415
    texts, provisions, metrics, states = [], [], None, []
    offset = 0
    for n, path in enumerate(doc.volumes):
        if not path:                                                # this volume did not arrive
            continue
        vol = doc.model_copy(update={"local_path": path})
        text, m = ocr.get_document_text(vol, ocr_provider=ocr_provider)
        provs = extraction.extract_provisions(vol, text, m)
        states.append(vol.split_state)
        for p in provs:
            p.provision_id = f"{p.provision_id}v{n}"                # unique across volumes
            if p.char_span:
                p.char_span = (p.char_span[0] + offset, p.char_span[1] + offset)
            if re.match(r"p\. \d", p.location_ref or ""):
                p.location_ref = f"Volume {n + 1}, {p.location_ref}"
            if provisions:
                p.law_name = provisions[0].law_name                 # one law, one name
        provisions.extend(provs)
        texts.append(text)
        offset += len(text) + 2
        if metrics is None:
            metrics = m.model_copy()
        else:
            metrics.pages += m.pages
            metrics.chars += m.chars
            if m.used and not metrics.used:
                metrics.used, metrics.provider = True, m.provider
                metrics.mean_confidence, metrics.cer = m.mean_confidence, m.cer
    doc.split_state = next((s for s in _STATES if s in states), None)
    return "\n\n".join(texts), metrics or OCRMetrics(), provisions


def read_document(doc: DiscoveredDoc, ocr_provider=None) -> tuple[str, OCRMetrics, list[Provision]]:
    """(text, metrics, provisions) of a fetched document, whether it is one file or several."""
    from . import extraction, ocr                                   # noqa: PLC0415
    if len(doc.volumes) > 1:
        return read_volumes(doc, ocr_provider)
    text, metrics = ocr.get_document_text(doc, ocr_provider=ocr_provider)
    return text, metrics, extraction.extract_provisions(doc, text, metrics)
