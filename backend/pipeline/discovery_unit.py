"""One discovery pass per pillar, or one per indicator (`settings.discovery_unit`).

"pillar"     the pass that was always made: a pillar's indicators share the search words and the
             document places. Limited to single indicators, a pass searches with theirs only.
"indicator"  every indicator gets a pass of its own, with its own words and places, whatever else
             the run covers. The passes share one set of pages (`run_requests.py`), and what one
             of them finds is graded for every indicator of the run, as before.
"""
from __future__ import annotations

from typing import Sequence

from ..config import settings
from ..rdtii.codes import to_rdtii_code
from ..rdtii.selection import indicators_of
from ..schemas import DiscoveredDoc, Economy
from . import discovery, per_indicator, run_requests

UNITS = ("pillar", "indicator")
_LEAST = 12


def unit() -> str:
    u = str(settings.discovery_unit or "pillar").strip().lower()
    if u not in UNITS:
        raise ValueError(f"DISCOVERY_UNIT={u!r}: use one of {', '.join(UNITS)}")
    return u


def places(pillar_places: int) -> int:
    """Documents one indicator's pass may bring, where a pillar's pass brings `pillar_places`."""
    return int(settings.discovery_indicator_docs or 0) or per_indicator.share(
        pillar_places, {"one_indicator": True}, _LEAST)


def passes(pillars: Sequence[int], only: Sequence[str] | None = None) -> list[tuple]:
    """[(pillar, indicators or None for all of it, one of several per-indicator passes)]"""
    if unit() == "indicator":
        return [(i.pillar, [i], True) for i in indicators_of(pillars, only)]
    out = []
    for p in pillars:
        inds = indicators_of([p], only)
        out.append((p, None if len(inds) == len(indicators_of([p])) else inds, False))
    return out


def discover(economy: Economy, pillars: Sequence[int], only: Sequence[str] | None = None, *,
             use_samples: bool = False, log=print, each=None) -> list[DiscoveredDoc]:
    """The documents of the whole run. `each(pillar, indicators, docs)` is told what every pass
    found, before the passes are put together."""
    todo = passes(pillars, only)
    own_pass = unit() == "indicator"
    if not own_pass:
        return _together(economy, todo, use_samples, log, each)
    with run_requests.sharing() as memo:
        docs = _together(economy, todo, use_samples, log, each, memo)
        log(f"[discovery] {len(todo)} indicator pass(es): {memo.sent} request(s) sent, "
            f"{memo.reused} answered from a page this run already had")
    return docs                                # a law at two addresses: the run drops the double


def _together(economy, todo, use_samples, log, each, memo=None) -> list[DiscoveredDoc]:
    docs: dict[str, DiscoveredDoc] = {}
    for n, (pillar, inds, alone) in enumerate(todo, 1):
        limited = {} if inds is None else {"indicators": inds, "one_indicator": alone}
        if memo:
            memo.begin_pass()
            log(f"[discovery] pass {n} of {len(todo)}: {to_rdtii_code(inds[0].indicator_id)} "
                f"{inds[0].title}")
        found = discovery.discover(economy, pillar, use_samples=use_samples, log=log, **limited)
        if each:
            each(pillar, inds, found)
        for d in found:
            if memo and inds[0].indicator_id not in d.found_by_indicators:
                d.found_by_indicators.append(inds[0].indicator_id)
            kept = docs.setdefault(d.doc_id, d)
            if memo and kept is not d:
                per_indicator.merge_attribution(kept, d)
                kept.relevance_score = max(kept.relevance_score, d.relevance_score)
    return list(docs.values())
