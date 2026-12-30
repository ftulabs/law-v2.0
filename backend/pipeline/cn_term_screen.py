"""China's gazette and listings for pillars 1-5 and 8-12: rows chosen by the pillar's own words.

`adapter_cn_gazette` and `adapter_cn_listing` keep a text when it matches sentence rules written
for pillars 6 and 7. A run over another pillar used to fall back to those same rules, so
procurement and copyright runs were handed data-protection measures. For such a run the two
lanes come here once they have their list of titles:

  1. a row counts when its TITLE carries a term of one of the run's indicators (a list of
     statutes is read whole, as it is for pillars 6 and 7);
  2. its text is read, within the lane's own time budget, and every term is counted;
  3. rows are ranked by `adapter_regulator_listing.rank_screened`, with a floor per indicator.

LIMIT. In the gazette and the policy library an instrument whose title says nothing of the
subject is not found: reading 8,000 texts for ten more pillars is hours at a request a second.
What was read is kept in a file of its own, one entry per address and vocabulary.
"""
from __future__ import annotations

from typing import Callable, Iterable

from ..rdtii import instrument
from ..schemas import DiscoveredDoc, Economy
from . import adapter_cn_gazette as G
from . import adapter_regulator_listing as R
from . import per_indicator, portal

Log = Callable[[str], None]
TAG = "[discovery] cn_terms"
_CACHE = "other_pillars.json"
#: Titles that name the subject and are read in one call; the rest wait for the next run.
_MAX_READ = 400


def terms_of(indicators) -> list[R.IndTerm]:
    from ..rdtii.query_terms_i18n import native_terms
    return [R.IndTerm(i.indicator_id, t) for i in indicators
            for t in native_terms(i.indicator_id, "CN")]


def screen(rows: Iterable[tuple[str, str]], indicators, read: Callable[[str, str], dict | None],
           late: Callable[[], bool], log: Log, *, by_title: bool = True) -> list[tuple]:
    """[(score, url, title, {indicator: terms}, record)] best first. `rows` are (url, title),
    newest first. `read` returns {"text": …} plus whatever the lane wants kept, or None."""
    terms = terms_of(indicators)
    key = R.terms_key(terms)
    titled = {url: R.screen_title(title, terms) for url, title in rows}
    todo = [(u, t) for u, t in rows if titled[u] or not by_title]
    todo.sort(key=lambda r: -sum(map(len, titled[r[0]].values())))          # stable: newest first
    cache = G._load(_CACHE)
    done = lost = left = in_a_row = 0
    results, recs = [], {}
    for n, (url, title) in enumerate(todo):
        rec = (cache.get(url) or {}).get(key)
        if rec is None and (late() or done >= _MAX_READ or in_a_row >= R.MAX_REFUSALS):
            left += 1
        elif rec is None:
            got = read(url, title)
            if got is None:
                lost, in_a_row = lost + 1, in_a_row + 1
            else:
                in_a_row = 0
                rec = {**{k: v for k, v in got.items() if k != "text"},
                       "ind": R.screen_text(got["text"], terms)}
                cache.setdefault(url, {})[key] = rec
                done += 1
                if done % 50 == 0:
                    G._save(_CACHE, {**G._load(_CACHE), **cache})
        # A text not read yet still has its title; the title's terms count with the text's.
        found = {i: dict(ts) for i, ts in titled[url].items()}
        for i, ts in (rec or {}).get("ind", {}).items():
            for t, c in ts.items():
                found.setdefault(i, {})[t] = found.get(i, {}).get(t, 0) + c
        if found:
            recs[url] = rec or {}
            weight = min(1.0, sum(map(len, titled[url].values())) / 2.0)
            results.append((R.Row(url=url, title=title), found, "text" if rec else "title", weight))
    if done:
        G._save(_CACHE, {**G._load(_CACHE), **cache})
    ranked = R.rank_screened(results, [i.indicator_id for i in indicators])
    log(f"{TAG}: {len(todo)} title(s) to read, {done} read now"
        + (f", {lost} not received" if lost else "")
        + (f", {left} left for the next run" if left else "") + f"; {len(ranked)} kept")
    return [(score, r.url, r.title, mine, recs[r.url]) for score, r, mine, _ in ranked]


def _doc(economy, url, law, portal_name, score, mine) -> DiscoveredDoc:
    d = portal.make_doc(economy, url, law, portal_name, law_name=law, score=score)
    for ind, ts in mine.items():
        for t in ts:
            per_indicator.attribute(d, per_indicator.Term(t, (ind,)))
    return d


def gazette(client, pacer, items, src: dict, economy: Economy, indicators, portal_name: str,
            late: Callable[[], bool], log: Log) -> list[DiscoveredDoc]:
    """`items` are the gazette lane's (year, url, name), newest issue first."""
    newest: dict[str, str] = {}
    for _y, url, name in items:
        newest.setdefault(name, url)

    def read(url: str, _title: str) -> dict | None:
        text = G._fetch_cache_text(url)
        if text is None:
            resp = pacer.get(client, url, log, tries=2)
            if resp is None:
                return None
            R._seed(url, resp, log)
            text = G._text_of(resp.text)
        return {"text": text}

    ranked = screen([(u, n) for n, u in newest.items()], indicators, read, late, log)
    docs = [_doc(economy, u, law, portal_name, score, mine) for score, u, law, mine, _ in ranked]
    return per_indicator.cap_with_floor(docs, G._MAX_RETURN,
                                        [i.indicator_id for i in indicators])


def listing(client, pacer, rows, title_filter: bool, src: dict, economy: Economy, indicators,
            portal_name: str, late: Callable[[], bool], log: Log) -> list[DiscoveredDoc]:
    """`rows` are the listing lane's [url, title, date]."""
    from . import adapter_cn_listing as L
    from .adapter_china import issuance_notice_name
    rows = [r for r in rows if not (L._NOT_A_TEXT.search(r[1]) or L._ROUTINE.search(r[1]))
            and (title_filter or L._candidate(r[1], False))]
    rows.sort(key=lambda r: r[2], reverse=True)

    def read(url: str, title: str) -> dict | None:
        resp = pacer.get(client, url, log, tries=2)
        if resp is None:
            return None
        text, printed, doc = L.read_text(pacer, client, url, title, resp, log)
        return {"text": text, "printed": printed, "doc": doc}

    docs: list[DiscoveredDoc] = []
    seen: set[str] = set()
    for score, url, title, mine, rec in screen([(r[0], r[1]) for r in rows], indicators, read,
                                               late, log, by_title=title_filter):
        # The same rule as for pillars 6 and 7: a covering letter counts only when its page, or
        # the PDF on it, prints the instrument.
        issued = issuance_notice_name(title)
        own = issued if issued and (rec.get("printed") or rec.get("doc")) else None
        if not own and instrument.classify(title) is not instrument.Status.SCOREABLE:
            continue
        law = own or title
        if law not in seen:
            seen.add(law)
            docs.append(_doc(economy, rec.get("doc") or url, law, portal_name, score, mine))
    return per_indicator.cap_with_floor(docs, int(src.get("max_docs") or L._MAX_DOCS),
                                        [i.indicator_id for i in indicators])
