"""Per-indicator discovery: one term picker, one attribution record, one budget floor.

WHY THE INDICATOR AND NOT THE PILLAR. `data/sources.yaml` used to key a portal's native
queries per PILLAR (`queries_p6`, `queries_p7`), and three adapters each picked from those
lists with their own hard-coded `for p in (6, 7)` loop and their own cap: China 6 terms in
total, Indonesia 6 per pillar, Russia none. An indicator with no term inside the cap was never
searched, and nothing reported it. A pillar list also cannot say WHICH indicator a term is
for, so a document's provenance stopped at "something in pillar 6 found it".

`queries_by_indicator:` on a source maps an indicator id (any of the 65, `P1-I1` …
`P12-I4`) to that portal's terms for it. This module turns that into an ordered term list,
records on each document which term(s) and indicator(s) found it, logs each term's yield, and
keeps a per-indicator floor when the document budget cuts.

WHY HERE, NOT IN `portal.py` OR `discovery.py`. `portal.py` is fetch mechanics plus title
ranking, imported at the top of every adapter; the term picker is configuration semantics, and
the off switch has to restore three different legacy behaviours, which does not belong next
to a robots check. `discovery.py` cannot be imported by the adapters at module level (it
imports them — a cycle). One small module holds the whole feature, so its ablation switch
(`settings.discovery_per_indicator`) is read in one place.

OFF SWITCH. With `DISCOVERY_PER_INDICATOR=false` — or on any source that carries no
`queries_by_indicator:` — `pick_terms` returns exactly the list the pillar-keyed code returned,
including each adapter's legacy cap; `cap_with_floor` is never called, so the cut is the plain
score cut. `tests/test_per_indicator.py` pins the identity against frozen copies of the three
deleted functions.
"""
from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass
from itertools import zip_longest
from typing import Callable, Iterable, Sequence, TypeVar

from ..config import settings

Log = Callable[[str], None]
T = TypeVar("T")

#: Log prefix for every line this feature writes. Registered in `frontend/runview.py::STAGES`
#: under "Discover", so the run screen files it under the right stage.
PREFIX = "[discovery_terms]"


@dataclass(frozen=True)
class Term:
    """One search term and the indicator(s) it is fired on behalf of. `indicators == ()` means
    a legacy (per-pillar or caller-supplied) term with no indicator attribution."""
    text: str
    indicators: tuple[str, ...] = ()


def enabled() -> bool:
    return bool(settings.discovery_per_indicator)


def active_for(src: dict) -> bool:
    """True when this source is searched per indicator in this run."""
    return enabled() and bool((src or {}).get("queries_by_indicator"))


#: Terms per indicator sent to a portal's search from the other pillars' native table: the two
#: topic words and two phrases. The whole cell is used where a text is read, not searched.
WIDE_SEARCH_TERMS = 4


def with_native_terms(src: dict, economy: str, indicators: Sequence) -> dict:
    """`src` with the native-language terms of a run over pillars 1-5 or 8-12 as its
    `queries_by_indicator:`, for the indicators it configures nothing for. The SAME object for a
    pillar 6-7 run, an economy that legislates in English, and with the switch off."""
    from ..rdtii.query_terms_i18n import is_wide, native_terms
    own = src.get("queries_by_indicator") or {}
    if src.get("terms_from") or not is_wide(indicators):
        return src
    add = {i.indicator_id: got[:WIDE_SEARCH_TERMS] for i in indicators
           if not own.get(i.indicator_id) and (got := native_terms(i.indicator_id, economy))}
    return {**src, "queries_by_indicator": {**own, **add}} if add else src


#: An indicator's share of what a whole pillar may read or bring: 6 and 7 hold four and five.
PILLAR_SHARE = 4


def share(n: int, src: dict, least: int = 1) -> int:
    """`n`, a limit set for a whole pillar, for this pass. A quarter of it (at least `least`) in
    a pass over one indicator, so nine such passes read about what two pillar passes read."""
    if not (src or {}).get("one_indicator"):
        return n
    return min(n, max(least, -(-n // PILLAR_SHARE)))


def _ind_id(ind) -> str:
    return ind if isinstance(ind, str) else getattr(ind, "indicator_id", "")


def _pillar_of(ind) -> int | None:
    p = getattr(ind, "pillar", None)
    if p is None:
        m = re.match(r"P(\d+)-", _ind_id(ind))
        p = int(m.group(1)) if m else None
    try:
        return int(p) if p is not None else None
    except (TypeError, ValueError):
        return None


def _as_list(fallback) -> list[str]:
    if not fallback:
        return []
    if isinstance(fallback, str):
        return [fallback]
    return [f for f in fallback if f]


def _norm(text: str) -> str:
    return " ".join((text or "").split()).casefold()


# ─────────────────────────── legacy (switch off) ───────────────────────────
def legacy_terms(src: dict, indicators: Sequence, fallback=None, *,
                 total_cap: int | None = None, pillar_cap: int | None = None,
                 native_lang: str | None = None) -> list[str]:
    """The pillar-keyed term list, exactly as the three deleted adapter copies built it.

    China (`adapter_china._search_terms`):     total_cap=6, native_lang="zh"
    Indonesia (`adapter_indonesia._search_terms`): pillar_cap=6 (interleaved, total 6 x lists)
    Russia (`adapter_russia._queries`):        no cap
    Each read `queries_p<N>` for the pillars `indicators` belong to (pillar-blind `queries:`
    was never read by them), appended the caller's `query`, de-duplicated by exact string.
    """
    # (6, 7) on purpose: the legacy code read only those two lists, and the off switch must
    # reproduce it exactly — including its blindness to any other pillar.
    present = {_pillar_of(i) for i in indicators}
    pillars = [p for p in (6, 7) if p in present]
    if pillar_cap is not None:
        lists = [(src.get(f"queries_p{p}") or [])[:pillar_cap] for p in pillars]
        terms = [t for group in zip_longest(*lists) for t in group if t]
        cap = pillar_cap * max(1, len(lists))
    else:
        terms = [t for p in pillars for t in (src.get(f"queries_p{p}") or [])]
        cap = total_cap
    terms.extend(_as_list(fallback))
    if not terms and native_lang and indicators:
        from ..rdtii.query_terms_i18n import NATIVE_QUERY_TERMS
        native = NATIVE_QUERY_TERMS.get(native_lang, {})
        for ind in indicators:
            got = native.get(_ind_id(ind), [])
            if got:
                terms.append(got[0])
    seen: set[str] = set()
    out: list[str] = []
    for t in terms:
        if t and t not in seen:
            seen.add(t)
            out.append(t)
        if cap is not None and len(out) >= cap:
            break
    return out


# ─────────────────────────── the picker ───────────────────────────
def pick_terms(src: dict, indicators: Sequence, fallback=None, *,
               legacy_total_cap: int | None = None, legacy_pillar_cap: int | None = None,
               native_lang: str | None = None, per_indicator: bool | None = None) -> list[Term]:
    """Ordered `(term, indicator_ids)` list for this source and this run's indicators.

    Per-indicator (switch on and `queries_by_indicator:` present):
      * each indicator's configured terms, interleaved round-robin — every indicator's 1st
        term before any indicator's 2nd — so no indicator is starved wherever a caller stops;
      * de-duplicated on case/whitespace, with the indicator ids MERGED when two indicators
        configure the same term (it is fired once, and its results count for both);
      * NO term cap, unless `max_terms_per_indicator:` on the source or
        `settings.discovery_terms_per_indicator_cap` sets one (WAF throttling only);
      * an indicator with no configured term falls back, in order, to its pillar's legacy
        `queries_p<N>` list, to the first native-language term (`native_lang`), then to the
        caller's `fallback` — each attributed to the indicator(s) it stands in for, and the
        gap is visible in `describe()` rather than silent.

    Otherwise the legacy list (`legacy_terms`), unattributed.
    """
    on = enabled() if per_indicator is None else per_indicator
    qbi = (src or {}).get("queries_by_indicator") or {}
    if not (on and qbi):
        return [Term(t) for t in legacy_terms(src or {}, indicators, fallback,
                                              total_cap=legacy_total_cap,
                                              pillar_cap=legacy_pillar_cap,
                                              native_lang=native_lang)]

    cap = int(src.get("max_terms_per_indicator") or settings.discovery_terms_per_indicator_cap
              or 0) or None
    lists: list[tuple[str, list[str]]] = []
    uncovered: list = []
    for ind in indicators:
        terms = [t for t in (qbi.get(_ind_id(ind)) or []) if t and str(t).strip()]
        if cap:
            terms = terms[:cap]
        if terms:
            lists.append((_ind_id(ind), [str(t) for t in terms]))
        else:
            uncovered.append(ind)

    merged: "OrderedDict[str, list]" = OrderedDict()

    def _add(text: str, ids: Iterable[str]) -> None:
        key = _norm(text)
        if not key:
            return
        slot = merged.setdefault(key, [text, []])
        for i in ids:
            if i and i not in slot[1]:
                slot[1].append(i)

    depth = max((len(t) for _, t in lists), default=0)
    for rank in range(depth):
        for ind_id, terms in lists:
            if rank < len(terms):
                _add(terms[rank], [ind_id])

    # Fallbacks for indicators the source has no vocabulary for (e.g. a pillar the config
    # does not cover yet) — attributed to the indicators they stand in for.
    still: list = []
    by_pillar: dict[int | None, list] = {}
    for ind in uncovered:
        by_pillar.setdefault(_pillar_of(ind), []).append(ind)
    for p, inds in by_pillar.items():
        legacy = (src.get(f"queries_p{p}") or []) if p is not None else []
        if legacy:
            for t in legacy:
                _add(t, [_ind_id(i) for i in inds])
        else:
            still.extend(inds)
    if still and native_lang:
        from ..rdtii.query_terms_i18n import lang_terms
        rest = []
        for ind in still:
            got = lang_terms(_ind_id(ind), native_lang)
            if got:
                _add(got[0], [_ind_id(ind)])
            else:
                rest.append(ind)
        still = rest
    if still:
        for t in _as_list(fallback):
            _add(t, [_ind_id(i) for i in still])
    if not merged:
        for t in _as_list(fallback):
            _add(t, [])
    return [Term(text, tuple(ids)) for text, ids in merged.values()]


def describe(terms: Sequence[Term], indicators: Sequence) -> dict[str, int]:
    """indicator id -> number of terms fired on its behalf (0 = never searched)."""
    out = {_ind_id(i): 0 for i in indicators}
    for t in terms:
        for i in t.indicators:
            out[i] = out.get(i, 0) + 1
    return out


# ─────────────────────────── attribution ───────────────────────────
def attribute(doc, term: Term | str | None, indicators: Iterable[str] = ()) -> None:
    """Record on `doc` that `term` (on behalf of its indicators) surfaced it. Idempotent."""
    if term is None:
        return
    text = term.text if isinstance(term, Term) else str(term)
    ids = list(term.indicators) if isinstance(term, Term) else []
    ids += [i for i in indicators if i]
    if text and text not in doc.found_by_terms:
        doc.found_by_terms.append(text)
    for i in ids:
        if i not in doc.found_by_indicators:
            doc.found_by_indicators.append(i)


def merge_attribution(into, *others) -> None:
    """Union the attribution of `others` into `into` (two records of one document)."""
    for o in others:
        if o is None or o is into:
            continue
        for t in o.found_by_terms:
            if t not in into.found_by_terms:
                into.found_by_terms.append(t)
        for i in o.found_by_indicators:
            if i not in into.found_by_indicators:
                into.found_by_indicators.append(i)


def log_term_yield(log: Log, lane: str, i: int, n: int, term: Term, returned: int,
                   new: int) -> None:
    """One line per term fired. Silent with the switch off, so OFF's log is today's log."""
    if not enabled():
        return
    ids = ",".join(term.indicators) or "-"
    log(f"{PREFIX} {lane} term {i}/{n} {term.text[:60]!r} for {ids}: "
        f"{returned} returned, {new} new")


# ─────────────────────────── the budget floor ───────────────────────────
def cap_with_floor(items: Sequence[T], budget: int, indicator_order: Sequence[str], *,
                   floor: int | None = None,
                   indicators_of: Callable[[T], Iterable[str]] = lambda d: d.found_by_indicators,
                   unit_of: Callable[[T], str] | None = None) -> list[T]:
    """Keep `budget` units of `items` (already sorted best-first) with a per-indicator floor.

    THE RULE. Units are documents, or laws when `unit_of` groups several records into one
    (India Code ships sections; a law is admitted or not as a whole). Selection runs in two
    passes, and the total is exactly `min(budget, number of units)`:

      1. FLOOR, round-robin over the run's indicators: in round r (r < floor) every indicator
         whose kept units number <= r takes its best not-yet-kept unit. A unit serving several
         indicators counts once and counts for each of them — so a shared statute fills several
         floors with one slot. Round-robin means that when floor x indicators exceeds the
         budget, every indicator has its 1st before any has its 2nd.
      2. FILL the rest of the budget in score order.

    Output keeps the input (score) order. An indicator that found nothing reserves nothing.
    """
    floor = settings.discovery_indicator_floor if floor is None else floor
    key = unit_of or (lambda d: str(id(d)))
    units: "OrderedDict[str, list[T]]" = OrderedDict()
    inds: dict[str, set[str]] = {}
    for it in items:
        k = key(it)
        units.setdefault(k, []).append(it)
        inds.setdefault(k, set()).update(i for i in indicators_of(it) if i)
    order = list(units)
    chosen: set[str] = set()
    if floor > 0 and budget > 0:
        count = {i: 0 for i in indicator_order}
        for rank in range(floor):
            for ind in indicator_order:
                if len(chosen) >= budget:
                    break
                if count.get(ind, 0) > rank:
                    continue
                pick = next((k for k in order if k not in chosen and ind in inds[k]), None)
                if pick is None:
                    continue
                chosen.add(pick)
                for i in inds[pick]:
                    count[i] = count.get(i, 0) + 1
    for k in order:
        if len(chosen) >= budget:
            break
        chosen.add(k)
    return [it for k in order if k in chosen for it in units[k]]


# ─────────────────────────── per-lane quotas ───────────────────────────
#: The one group every lane without `adds_docs:` belongs to. They share the base budget, on
#: scores that were built to be compared with each other.
BASE_LANE = "base"


def split_budget(total: int, base: int, adds: dict[str, int]) -> tuple[int, dict[str, int]]:
    """Divide `total` document slots between the base budget and each supplementary lane.

    At the deployed budget (`total == base + sum(adds)`) every group gets exactly what the
    configuration gives it. An explicit smaller total is divided in the SAME proportions and an
    explicit larger one leaves each lane at its `adds_docs` and gives the rest to the base, so a
    caller that passes `max_docs` still gets exactly that many slots.

    Slots are handed out one at a time (Sainte-Laguë: next slot to the group with the largest
    quota / (2 x slots held + 1)), because that is monotonic: a larger total never takes a slot
    away from any group. Rounding each share on its own does not have that property.
    """
    adds = {k: int(n) for k, n in adds.items() if int(n) > 0}
    held = {k: 0 for k in adds}
    n_base = 0
    for _ in range(max(0, int(total))):
        best, best_q = None, base / (2 * n_base + 1)
        for k, quota in adds.items():
            if held[k] >= quota:
                continue
            q = quota / (2 * held[k] + 1)
            if q > best_q:
                best, best_q = k, q
        if best is None:
            n_base += 1
        else:
            held[best] += 1
    return n_base, held


def cap_by_lane(items: Sequence[T], base_budget: int, quotas: dict[str, int],
                scores_of: Callable[[T], dict[str, float]],
                base_cut: Callable[[list[T], int], list[T]], *,
                unit_of: Callable[[T], str] | None = None, spill: bool = False
                ) -> tuple[list[T], dict[str, int]]:
    """The final cut with each supplementary lane confined to its own slots.

    `scores_of(item)` maps every lane that found the item to the score THAT lane gave it
    (`BASE_LANE` for the lanes sharing the base budget). Scores are compared only inside a
    group: a full-text screen and a title match are on different scales, and one shared sort let
    whichever scale ran higher take the whole budget.

      1. BASE. Items a base lane found, by base score, cut by `base_cut(items, base_budget)`.
      2. LANES, in configuration order. Each fills its own slots with its best items not kept
         yet — so a law the base already kept costs the lane nothing, and a law the base cut
         can still enter on the lane's slots.
      3. Slots a lane cannot fill stay empty, unless `spill` hands them to the base cut.

    Units are documents, or laws with `unit_of`. Returns (kept items in input order, units kept
    per group). `items` must be sorted best-first; ties keep that order."""
    key = unit_of or (lambda d: str(id(d)))
    found = [(it, scores_of(it) or {BASE_LANE: 0.0}) for it in items]

    def _of(lane: str) -> list[T]:
        rows = [(s[lane], it) for it, s in found if lane in s]
        rows.sort(key=lambda r: -r[0])
        return [it for _, it in rows]

    base_items = _of(BASE_LANE)
    kept = base_cut(base_items, base_budget)
    units = {key(d) for d in kept}
    used = {BASE_LANE: len(units)}
    empty = 0
    for lane, quota in quotas.items():
        new: set[str] = set()
        for it in _of(lane):
            k = key(it)
            if k in units:
                continue
            if len(new) >= quota:
                break
            new.add(k)
            units.add(k)
        used[lane] = len(new)
        empty += quota - len(new)
    if spill and empty:
        units |= {key(d) for d in base_cut(base_items, base_budget + empty)}
        used[BASE_LANE] = len(units) - sum(n for k, n in used.items() if k != BASE_LANE)
    return [it for it in items if key(it) in units], used


def floor_rescue(items: Sequence[T], indicator_order: Sequence[str], *,
                 floor: int | None = None,
                 indicators_of: Callable[[T], Iterable[str]] = lambda d: d.found_by_indicators
                 ) -> list[T]:
    """Each indicator's best `floor` items (score order assumed) — what an EARLY cut (a merge
    break, a pre-fetch trim) must not drop, so the final floor has something to keep."""
    floor = settings.discovery_indicator_floor if floor is None else floor
    out: list[T] = []
    seen: set[int] = set()
    for ind in indicator_order:
        n = 0
        for it in items:
            if n >= floor:
                break
            if ind in set(indicators_of(it)):
                n += 1
                if id(it) not in seen:
                    seen.add(id(it))
                    out.append(it)
    return out


def summarize(docs: Sequence, terms_fired: dict[str, int], indicator_order: Sequence[str],
              log: Log, label: str = "",
              unit_of: Callable[[object], str] | None = None) -> dict[str, int]:
    """One line per indicator — terms fired, documents found — and a LOUD line for any
    indicator with zero documents. Returns indicator -> documents (laws, with `unit_of`)."""
    units: dict[str, set[str]] = {i: set() for i in indicator_order}
    for n, d in enumerate(docs):
        u = unit_of(d) if unit_of else str(n)
        for i in d.found_by_indicators:
            if i in units:
                units[i].add(u)
    found = {i: len(u) for i, u in units.items()}
    tag = f" {label}" if label else ""
    for i in indicator_order:
        log(f"{PREFIX}{tag} {i}: {terms_fired.get(i, 0)} term(s) fired, {found[i]} document(s)")
    for i in indicator_order:
        if found[i] == 0:
            why = ("no term was configured or fired for it" if not terms_fired.get(i)
                   else f"its {terms_fired[i]} term(s) brought nothing that survived the cut")
            log(f"{PREFIX}{tag} ZERO DOCUMENTS for {i} — {why}. This indicator was not "
                f"searched successfully; an empty result for it is a discovery gap, not "
                f"evidence of no law.")
    return found
