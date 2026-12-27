"""The file as the portal publishes it, for documents the pipeline reads as text.

Three portals hand the pipeline their law as text: legalinfo.mn (its Word export, cleaned),
law.go.th (a JSON API) and India Code (one section per API item). Extraction and grading work on
that text and nothing here changes it. But a reviewer checks a quote against the law AS
PUBLISHED, so for every document a result cites this module finds the human-readable version on
the same portal, keeps it in the fetch cache, and links it to the text file
(`export.source_file.link_original`):

    legalinfo.mn      the Word export itself (the adapter links it at discovery, from the same
                      download; `collect` only fills in runs made before that)
    law.go.th         the law's own page, drawn by the browser: the page shows the same record the
                      API answers with. `&law_id=` picks the version the text came from
    indiacode.gov.in  the Act's PDF, one per Act, shared by all its sections

A file is linked only when it says what the text says (`agreement`): the portal may show another
version, and a quote checked against the wrong version is worse than one not checked. It costs a
few requests per cited law, at the normal pace, after the results are known.
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlsplit

from ..config import settings
from ..export import source_file
from . import robots, tls

Log = Callable[[str], None]
#: Share of the text's samples that must stand in the published file. Below 1.0 because a PDF puts
#: footnote marks and page breaks inside sentences; another version of a law scores far lower.
AGREE = 0.8


def _letters(s: str) -> str:
    """Letters and digits only; ๒๕๖๒ and 2562 are the same digits (law.go.th's page prints the
    first where its API answers with the second)."""
    return "".join(str(unicodedata.digit(c)) if c.isdigit() else c for c in s.casefold()
                   if c.isalnum())


def agreement(text: str, published: str, samples: int = 40, size: int = 30) -> float:
    """Share of `samples` short stretches, spread evenly over `text`, that `published` contains."""
    a, b = _letters(text), _letters(published)
    if not a or not b:
        return 0.0
    size = min(size, len(a))
    step = max(1, (len(a) - size) // max(1, samples - 1))
    at = range(0, len(a) - size + 1, step)
    return sum(a[i:i + size] in b for i in at) / len(at)


def html_text(body: bytes | str) -> str:
    from bs4 import BeautifulSoup                                 # noqa: PLC0415
    if isinstance(body, bytes):
        body = body.decode("utf-8", "replace")
    return BeautifulSoup(body, "html.parser").get_text(" ")


def pdf_text(data: bytes) -> str:
    import pypdfium2                                              # noqa: PLC0415
    doc = pypdfium2.PdfDocument(data)
    try:
        return "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    finally:
        doc.close()


def _allowed(url: str, log: Log) -> bool:
    ok, why = robots.allowed(url, settings.crawl_user_agent)
    if not ok:
        log(f"[originals] robots refuses {url} ({why})")
    return ok


# ─────────────────────────── Mongolia ───────────────────────────
def _mongolia(url: str, text: str, tools: dict, log: Log):
    from . import adapter_mongolia as mn                          # noqa: PLC0415
    law_id = (parse_qs(urlsplit(url).query).get("lawId") or [""])[0]
    if not law_id or not _allowed(mn.EXPORT.format(id=law_id), log):
        return None
    _, body = mn.export_law(tools["client"], law_id)
    if not body:
        return None
    # The adapter's text is a function of this file, so "same version" can be asked exactly.
    same = mn.export_text(body).strip() == text.strip()
    return body, "text/html", mn.EXPORT.format(id=law_id), "word_export", 1.0 if same else \
        agreement(text, mn.export_text(body))


# ─────────────────────────── Thailand ───────────────────────────
def _render(tools: dict, url: str, log: Log) -> bytes | None:
    """law.go.th's page with its text loaded. Only the portal's own requests are let through."""
    from . import browser_fetch                                   # noqa: PLC0415
    if "browser" not in tools:
        tools["browser"] = browser_fetch.Browser().__enter__()
    page = tools["browser"]._ctx.new_page()
    try:
        page.route("**/*", lambda r: r.continue_()
                   if (urlsplit(r.request.url).hostname or "").endswith("law.go.th") else r.abort())
        page.goto(url, wait_until="domcontentloaded", timeout=90_000)
        last, stop = -1, time.monotonic() + 90
        while time.monotonic() < stop:                # the text arrives after the shell
            page.wait_for_timeout(2000)
            n = page.evaluate("document.body.innerText.length")
            if n == last and n > 1500:
                break
            last = n
        return page.content().encode("utf-8")
    except Exception as e:  # noqa: BLE001
        log(f"[originals] page not drawn ({type(e).__name__}): {url}")
        return None
    finally:
        page.close()


def _th_version(payload: dict, text: str) -> str | None:
    """The law_id of the stored version whose articles are `text`."""
    from . import adapter_thailand as th                          # noqa: PLC0415
    best, score = None, 0.0
    for row in (payload or {}).get("rows") or []:
        body = th._row_articles(row)[0] or (row.get("content_all") or "")
        got = 1.0 if body.strip() == text.strip() else agreement(text, body)
        if got > score:
            best, score = row.get("law_id"), got
    return str(best) if best is not None and score >= AGREE else None


def _thailand(url: str, text: str, tools: dict, log: Log):
    tid = (parse_qs(urlsplit(url).query).get("table_of_law_id") or [""])[0]
    if not tid or not _allowed(url, log):
        return None
    body = _render(tools, url, log)
    score = agreement(text, html_text(body)) if body else 0.0
    if score >= AGREE:
        return body, "text/html", url, "rendered_page", score
    # The page opens on the newest version; the text may be of the one that holds the whole law.
    src = tools["source"]("law.go.th")
    api = f"{(src.get('api_base') or '').rstrip('/')}/dga-user-service-phase2/law/detail/{tid}"
    if not src.get("api_key") or not _allowed(api, log):
        return None
    time.sleep(settings.crawl_delay_seconds)
    r = tools["client"].get(api, timeout=120, headers={
        "x-api-key": src["api_key"], "Origin": "https://www.law.go.th",
        "Referer": "https://www.law.go.th/"})
    law_id = _th_version(r.json(), text) if r.status_code == 200 else None
    if not law_id:
        return body, "text/html", url, "rendered_page", score
    at = f"{url}&law_id={law_id}"
    time.sleep(settings.crawl_delay_seconds)
    body = _render(tools, at, log)
    return (body, "text/html", at, "rendered_page",
            agreement(text, html_text(body)) if body else 0.0)


# ─────────────────────────── India ───────────────────────────
_HANDLE = re.compile(r"/handle/([\w./-]+)$")


def _india(url: str, text: str, tools: dict, log: Log):
    """A section's handle → its Act's item (same act_id, collection ACT) → the Act's PDF."""
    from . import adapter_india as ind                            # noqa: PLC0415
    hit = _HANDLE.search(url)
    if not hit or not _allowed(ind.API + "/core/items", log):
        return None
    get = tools["client"].get

    def ask(path, **params):
        time.sleep(settings.crawl_delay_seconds)
        r = get(ind.API + path, params=params, headers={"Accept": "application/json"})
        r.raise_for_status()
        return r.json()
    item = ask("/pid/find", id=hit.group(1))
    act = ind._md(item, "dc.identifier.act_id")
    if not act:
        return None
    # An Act has a PDF in English and often one in Hindi; the one that says what the text says.
    pdfs, todo = tools.setdefault("acts", {}).setdefault(act, ([], [None]))
    if todo == [None]:
        _, found = ind._objects(ask("/discover/search/objects", dsoType="item", size=5, query=(
            f'dc.identifier.act_id:"{act}" AND dc.identifier.collection:ACT')))
        todo[:] = [href for x in found if ind._md(x, "dc.identifier.collection") == "ACT"
                   for href in _act_pdfs(ask, x)][:4]
    best = max(((agreement(text, w), b, h) for b, h, w in pdfs), default=(0.0, None, ""))
    while best[0] < AGREE and todo:
        href = todo.pop(0)
        time.sleep(settings.crawl_delay_seconds)
        r = get(href, timeout=180)
        if r.status_code == 200 and b"%PDF-" in r.content[:1024]:
            pdfs.append((r.content, href, pdf_text(r.content)))
            best = max(best, (agreement(text, pdfs[-1][2]), r.content, href))
    score, body, href = best
    return (body, "application/pdf", href, "act_pdf", score) if body else None


def _act_pdfs(ask, item: dict) -> list[str]:
    """Addresses of the PDFs in the item's ORIGINAL bundle, English-looking names first."""
    got = []
    for bu in (ask(f"/core/items/{item.get('uuid') or item.get('id')}/bundles")
               .get("_embedded") or {}).get("bundles") or []:
        if bu.get("name") == "ORIGINAL":
            for x in (ask(f"/core/bundles/{bu['uuid']}/bitstreams").get("_embedded") or {}).get("bitstreams") or []:
                name = str(x.get("name", "")).lower()
                if name.endswith(".pdf"):
                    got.append((name.startswith("h") or "hindi" in name, x["_links"]["content"]["href"]))
    return [href for _, href in sorted(got)]


PORTALS = {"legalinfo.mn": _mongolia, "www.law.go.th": _thailand, "indiacode.gov.in": _india}


# ─────────────────────────── the one entry point ───────────────────────────
def _source_entry(host: str) -> dict:
    """The sources.yaml entry whose API serves `host`."""
    import yaml                                                   # noqa: PLC0415
    from ..config import ROOT                                     # noqa: PLC0415

    def walk(o):
        if isinstance(o, dict):
            if o.get("api_key") and host in str(o.get("api_base")):
                return o
            o = list(o.values())
        for v in o if isinstance(o, list) else ():
            got = walk(v)
            if got:
                return got
        return None
    return walk(yaml.safe_load((ROOT / "data" / "sources.yaml").read_text(encoding="utf-8"))) or {}


def wanted(mappings) -> dict[str, str]:
    """{text file: official address} of the cited documents that still need their original."""
    out: dict[str, str] = {}
    for m in mappings:
        path, url = getattr(m, "source_pdf_path", None), getattr(m, "source_url", "") or ""
        if (path and not path.lower().endswith(".pdf") and (urlsplit(url).hostname or "") in PORTALS
                and "/bitstreams/" not in url and not source_file.original_of(path)
                and source_file.find(path)):
            out.setdefault(path, url)
    return out


def _plain(path: Path) -> str:
    raw = path.read_text(encoding="utf-8", errors="replace")
    return html_text(raw.split("</h1>", 1)[-1]) if path.suffix.lower() in (".html", ".htm") else raw


def collect(mappings, log: Log = print) -> dict[str, int]:
    """Find, check and link the published file of every cited document that lacks one.
    {"linked": n, "other version": n, "none": n}. Never raises: a run must not fail for this."""
    from .fetch import _load_index, _store                        # noqa: PLC0415
    count = {"linked": 0, "other version": 0, "none": 0}
    todo = wanted(mappings)
    if not todo:
        return count
    import httpx                                                  # noqa: PLC0415
    tools: dict = {"source": _source_entry, "client": httpx.Client(verify=tls.context(), 
        headers={"User-Agent": settings.crawl_user_agent}, follow_redirects=True, timeout=60)}
    refused: set[str] = set()
    try:
        for path, url in todo.items():
            host = urlsplit(url).hostname or ""
            if host in refused:
                count["none"] += 1
                continue
            time.sleep(settings.crawl_delay_seconds)
            try:
                got = PORTALS[host](url, _plain(source_file.find(path)), tools, log)
            except httpx.HTTPStatusError as e:
                got = None
                if e.response.status_code in (403, 429):
                    refused.add(host)              # a site that refuses is not asked again
                log(f"[originals] HTTP {e.response.status_code}: {url}")
            except Exception as e:  # noqa: BLE001
                got = None
                log(f"[originals] {type(e).__name__}: {url}")
            if not got or not got[0]:
                count["none"] += 1
                log(f"[originals] no published file found for {url}")
                continue
            body, ctype, at, kind, score = got
            if score < AGREE:
                count["other version"] += 1
                log(f"[originals] {score:.0%} agreement, another version, not kept: {at}")
                continue
            res = _store(at, body, ctype, _load_index(), None, None, lambda _m: None,
                         engine="original")
            if res:
                source_file.link_original(path, res.local_path, at, kind)
                count["linked"] += 1
                log(f"[originals] {score:.0%} agreement: {at}")
    finally:
        tools["client"].close()
        if "browser" in tools:
            tools["browser"].__exit__(None, None, None)
    log("[originals] " + json.dumps(count))
    return count
