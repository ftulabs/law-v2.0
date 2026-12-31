"""Australia — regulations and rules on the Federal Register of Legislation.

The Act lane asks the register for `collection eq 'Act'`, so no instrument made UNDER an Act was
ever listed, and duties the Act leaves to its regulations (what a carrier must keep, who counts
as critical infrastructure) were not read.

The register holds tens of thousands of instruments, nearly all of them determinations and
declarations for one body or one event. Its own `subCollection` field separates the general ones:
"Regulations" (970 in force on 2026-12-25) and "Rules" (321). This lane lists those two in full,
which with `$select` takes three requests, and selects by the same name fragments the Act lane
sends ("telecommunications act" -> "telecommunications").

HOW A NAME IS JUDGED. An instrument is named after its Act: "Telecommunications Regulations 2021".
What the name adds in words of its own narrows it: "Criminal Code (Terrorist Organisation—…)
Regulations", of which there are forty, lists one organisation. So a name must BEGIN with a
fragment, and is ranked by how much of it the fragments cover.
"""
from __future__ import annotations

import re
import time
import urllib.parse
from typing import Callable

from ..config import settings
from ..rdtii import document_family
from ..schemas import DiscoveredDoc, Economy
from . import portal, run_requests

Log = Callable[[str], None]

#: "Regulations" and "Rules" by the register's own classification of its instruments.
_DEFAULT_KINDS = ("Regulations", "Rules")
ACTS = "Act"
_PAGE = 500                                    # the API refuses more
_MIN_COVER = 0.6
_WORD = re.compile(r"[a-z0-9]+")
#: Words of a name that say what it is, not what it is about.
_NOT_TOPIC = {"act", "regulation", "regulations", "rule", "rules", "the", "and", "of", "for", "my"}

_LISTED: dict[str, tuple[float, list[dict]]] = {}


def stems(pillars, indicators=None) -> list[str]:
    """The Act lane's name fragments without the word "act"."""
    from ..rdtii.keywords import portal_search_queries              # noqa: PLC0415
    out = [re.sub(r"\s+act$", "", q.lower()).strip()
           for p in sorted(pillars) for q in portal_search_queries("AU", p, indicators=indicators)]
    return [s for s in dict.fromkeys(out) if s]


def _topic_words(text: str) -> list[str]:
    text = re.sub(r"\(LIN\s[^)]*\)", " ", text, flags=re.I)         # a department's file number
    return [w for w in _WORD.findall(text.lower()) if w not in _NOT_TOPIC and not w.isdigit()]


def coverage(name: str, fragments: list[str]) -> float:
    """Share of the name's own words that the fragments account for; 0 when none opens it."""
    words = _topic_words(name)
    joined = f" {' '.join(words)} "
    hits = [h for h in (" ".join(_topic_words(f)) for f in fragments) if h and f" {h} " in joined]
    if not words or not any(joined.startswith(f" {h} ") for h in hits):
        return 0.0
    covered = {w for h in hits for w in h.split()}
    return round(sum(w in covered for w in words) / len(words), 3)


def _list(client, api: str, kind: str, log: Log) -> list[dict]:
    """Every instrument of this kind in force ("Act" = the Acts), principal and amending alike.
    Kept for the second pillar's pass."""
    what = ("collection eq 'Act' and isInForce eq true" if kind == ACTS else
            f"subCollection eq '{kind}' and isInForce eq true "
            f"and collection eq 'LegislativeInstrument'")
    kept = _LISTED.get(kind)
    if kept and time.monotonic() - kept[0] < settings.discovery_page_memo_seconds:
        return kept[1]
    got: list[dict] = []
    while True:
        params = {"$filter": what,
                  "$select": "id,name,isPrincipal,makingDate", "$orderby": "id",
                  "$top": str(_PAGE), "$skip": str(len(got))}
        url = f"{api}?{urllib.parse.urlencode(params)}"
        resp = portal.portal_get(client, url, log, tries=2, headers={"Accept": "application/json"})
        if resp is None:
            log(f"[au_instruments] the list of {kind} was cut short at {len(got)}")
            break
        page = portal.json_of(resp).get("value", [])
        got += page
        if len(page) < _PAGE:
            _LISTED[kind] = (time.monotonic(), got)
            break
        if not run_requests.replayed():
            time.sleep(settings.crawl_delay_seconds)
    return got


def search_au_instruments(client, src: dict, query: str, economy: Economy, indicators: list,
                          log: Log) -> list[DiscoveredDoc]:
    from .discovery import _au_compilation_pdf_urls                 # noqa: PLC0415
    if not settings.discovery_regulator_lanes:
        log("[au_instruments] OFF (discovery_regulator_lanes=false)")
        return []
    fragments = stems({i.pillar for i in indicators}, indicators)
    listed = [it for kind in src.get("kinds") or _DEFAULT_KINDS
              for it in _list(client, src["api_base"], kind, log)]
    ranked = []
    for it in listed:
        # An amending instrument says so here; its changes stand in the one it amends.
        cover = coverage(it.get("name") or "", fragments) if it.get("isPrincipal") else 0.0
        if cover >= _MIN_COVER:
            topic = portal.title_relevance(it["name"], indicators, economy="AU")
            ranked.append((round(0.7 * cover + 0.3 * topic, 4), it))
    ranked.sort(key=lambda x: (-x[0], x[1]["name"]))
    out, too_long = [], []
    limit, volumes = int(src.get("max_docs") or 8), int(src.get("max_volumes") or 2)
    for score, it in ranked:
        if len(out) >= limit:
            break
        if len(_au_compilation_pdf_urls(it["id"])) > volumes:
            too_long.append(it["name"])
            continue
        doc = portal.make_doc(
            economy, src.get("detail_url_template", "https://www.legislation.gov.au/{id}")
            .replace("{id}", it["id"]), it["name"], src.get("name", "AU"), law_number=it["id"],
            score=score, amendment_date=(it.get("makingDate") or "")[:10] or None)
        doc.document_family = document_family.SUBSIDIARY
        out.append(doc)
    log(f"[au_instruments] {len(listed)} regulations and rules in force, {len(ranked)} named "
        f"after a relevant Act; returning {len(out)}"
        + (f"; left out, over {volumes} volumes: {'; '.join(too_long)}" if too_long else ""))
    return out


portal.register("au_instruments", search_au_instruments, enumerates_portal=True)
