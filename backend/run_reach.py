"""Did this run read enough law to say that something is NOT there? One answer, kept with the run.

"No provision found" is a statement about a country. On 2026-12-22 the pipeline made it nine
times for Russia after reading no document at all, and on 2026-12-23 for Singapore after its
portal refused 28 of 29 Acts. Nothing had failed loudly, so the rows looked like any others.

`assess` decides once, at the end of extraction, and the answer is stored in `RunMeta.reach`:

  complete     the run may say what it did not find
  incomplete   it read some law, but a meaningful share never arrived. What it FOUND stands
               (each row quotes its article); what it did not find is unknown
  not_run      it read no legal text. There is no result

Everything that states or shows an absence asks here and nowhere else: the absence step and the
"no provision found" rows (orchestrator), the exports, the choice of the latest result
(storage/db.py) and the screens.
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

from .schemas import (FINDING_ABSENCE, FINDING_NOT_ASSESSED, EvidenceMapping, ReviewStatus,
                      RunMeta, RunReach)

COMPLETE, INCOMPLETE, NOT_RUN = "complete", "incomplete", "not_run"

#: Share of the chosen documents that may go missing before silence stops meaning "not there".
#: The seven economies measured on 2026-12-22 lost none of theirs (0 of 21 to 0 of 3,618, and
#: none was read without yielding text); the refused Singapore run lost 28 of 29.
MAX_MISSING_SHARE = 0.20
#: Listing pages are retried and overlap, so one lost page costs little: half of them, and at
#: least three, before the list of laws itself is in doubt.
MAX_LISTING_SHARE, MIN_LISTING_LOST = 0.50, 3

#: A run found invalid AFTER it finished has its files moved into a folder of this name, beside
#: the good ones. Its database row stays as it was written (history is not edited), so whatever
#: reads finished runs from disk asks the three functions below first.
NOT_A_RESULT = "not_a_result"


def is_set_aside(path) -> bool:
    return NOT_A_RESULT in (p.lower() for p in Path(path).resolve().parts)


def refuse_set_aside(path) -> None:
    if is_set_aside(path):
        raise SystemExit(f"{path}: refused. Runs under '{NOT_A_RESULT}' were found invalid "
                         f"and may not be loaded or scored.")


def set_aside_runs(folder) -> set[str]:
    """Ids of the runs set aside in `folder`, which its database still lists as finished."""
    ids = set()
    for f in (Path(folder) / NOT_A_RESULT).rglob("*.json"):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        run = data.get("run") if isinstance(data, dict) else None
        if isinstance(run, dict) and run.get("run_id"):
            ids.add(run["run_id"])
    return ids


def _search_gaps(search) -> dict[str, str]:
    """host -> what the search lost there, for every loss that puts the list of laws in doubt.
    `search` is the run's `portal.Ledger`.

      * a list that hangs on one request (Malaysia's catalogue of Acts) did not arrive;
      * the economy's own statute portal left half of its pages unanswered, however many pages
        the regulators' extra listings answered beside it;
      * a fifth of the laws whose text the search itself asks for did not arrive. Those laws are
        dropped before the fetch stage, so they are in no other count."""
    replaced = _replaced(search)
    gaps = {h: "its list of laws was not received in full" for h in search.lists_lost - replaced}
    for h in search.main - set(gaps) - replaced:
        asked, lost = search.pages.get(h, (0, 0))
        if _half_lost(asked, lost):
            gaps[h] = f"{lost} of {asked} searches were not answered"
    laws: dict[str, list[bool]] = {}
    for url, lost in search.laws.items():
        laws.setdefault((urlsplit(url).hostname or "").lower(), []).append(lost)
    for h, ls in laws.items():
        if h in replaced:
            continue
        if sum(ls) and sum(ls) >= MAX_MISSING_SHARE * len(ls):
            gaps.setdefault(h, f"{sum(ls)} of the {len(ls)} laws it was asked for were not received")
    return gaps


def _replaced(search) -> set[str]:
    """Portals that did not answer while another official host supplied the same laws (Russia:
    www.kremlin.ru for pravo.gov.ru). Such a run is judged by the host it read, and that host's
    own losses still count."""
    return {h for h, by in search.stood_in.items() if not _half_lost(*search.pages.get(by, (0, 0)))}


def _half_lost(asked: int, lost: int) -> bool:
    return lost >= MIN_LISTING_LOST and lost >= MAX_LISTING_SHARE * asked


def assess(listed: int, read: int, provisions: int, missed=(), listing: dict | None = None,
           prior: RunReach | None = None, search=None) -> RunReach:
    """`missed`: (kind, host) of every chosen document that did not arrive. `search`: the run's
    `portal.Ledger`, what it asked for while looking for laws; `listing` is its page counts alone,
    host -> (pages asked, pages never answered). `prior`: the first pass's reach, when this one
    re-reads its documents; what that pass could not get, this one cannot have seen either."""
    kinds = [k for k, _ in missed]
    listing = (search.pages if search else listing) or {}
    r = RunReach(documents_listed=listed, documents_read=read,
                 documents_refused=kinds.count("refused"),
                 documents_unreachable=kinds.count("unreachable"),
                 documents_unreadable=0,
                 listing_requests=sum(a for a, _ in listing.values()),
                 listing_unanswered=sum(m for _, m in listing.values()),
                 hosts=sorted({h for k, h in missed if k != "unavailable" and h}
                              | {h for h, (_, m) in listing.items() if m}))
    if search:
        r.search_laws_asked, r.search_laws_lost = len(search.laws), sum(search.laws.values())
        r.search_gaps = _search_gaps(search)
    if prior:                      # it was handed what the first pass got, not what that lost
        r.documents_listed = max(listed, prior.documents_listed)
        r.documents_refused += prior.documents_refused
        r.documents_unreachable += prior.documents_unreachable
        r.listing_requests, r.listing_unanswered = prior.listing_requests, prior.listing_unanswered
        r.search_laws_asked, r.search_laws_lost = prior.search_laws_asked, prior.search_laws_lost
        r.search_gaps = dict(prior.search_gaps)
        r.hosts = sorted({*r.hosts, *prior.hosts})
    r.hosts = sorted({*r.hosts, *r.search_gaps})
    # Whatever else gave no provision: a dead link, a file robots.txt keeps closed, an empty page.
    r.documents_unreadable = max(0, r.documents_listed - read - r.documents_refused
                                 - r.documents_unreachable)
    at = f" ({', '.join(r.hosts[:3])})" if r.hosts else ""
    lost = r.documents_refused + r.documents_unreachable + r.documents_unreadable
    gone = _replaced(search) if search else set()
    unheard = [listing.get(h, (0, 0)) for h in gone]
    list_lost = _half_lost(r.listing_requests - sum(a for a, _ in unheard),
                           r.listing_unanswered - sum(m for _, m in unheard))
    # A page or two lost among many answered ones is not why a run found nothing.
    silent = (r.search_gaps or list_lost or (r.hosts and (
        listed or r.listing_unanswered == r.listing_requests)))
    if not provisions:
        r.state = NOT_RUN
        r.reason = (f"Not run: portal unreachable{at}. No legal text was read." if silent else
                    "Not run: the search returned no document. No legal text was read."
                    if not listed else
                    "Not run: no text could be read from the documents found.")
    elif r.documents_listed and lost >= MAX_MISSING_SHARE * r.documents_listed:
        r.state = INCOMPLETE
        why = ", ".join(f"{n} {word}" for n, word in (
            (r.documents_refused, "refused by the portal"),
            (r.documents_unreachable, "not reachable"),
            (r.documents_unreadable, "without any text we could read")) if n)
        r.reason = (f"Incomplete: {lost} of {r.documents_listed} laws were not read "
                    f"({why}){at}.")
    elif r.search_gaps:
        r.state = INCOMPLETE
        r.reason = ("Incomplete: " + "; ".join(f"{h}: {w}" for h, w in
                                               sorted(r.search_gaps.items())[:3])
                    + ". Laws may be missing.")
    elif list_lost:
        r.state = INCOMPLETE
        r.reason = (f"Incomplete: {r.listing_unanswered} of {r.listing_requests} pages of the "
                    f"portal's list of laws were not answered{at}, so laws may be missing.")
    return r


def of(meta: RunMeta | None) -> RunReach:
    """The reach of a stored run. Runs stored before 2026-12-23 carry none; the one thing their
    numbers still prove is that nothing was read."""
    if meta is None:
        return RunReach()
    if meta.reach is not None:
        return meta.reach
    if "provisions_extracted" in meta.model_fields_set:
        return assess(meta.docs_discovered, meta.docs_discovered, meta.provisions_extracted)
    return RunReach()


def can_say_absent(reach: RunReach | None) -> bool:
    return reach is None or reach.state == COMPLETE


def file_tag(reach: RunReach | None) -> str:
    """Goes into every exported file's name, so such a file is never taken for a result."""
    return "" if can_say_absent(reach) else f"_{reach.state.upper()}"


def withhold(mappings: list[EvidenceMapping], reach: RunReach | None) -> list[EvidenceMapping]:
    """The rows this run may state. When it cannot speak of absence, every row that does becomes
    "Not assessed", with the reason; one per indicator, and none beside a row that was found."""
    if can_say_absent(reach):
        return list(mappings)

    def denies(m) -> bool:
        return m.law_name == "No provision found" or m.finding == FINDING_ABSENCE
    said = {m.indicator_id for m in mappings if not denies(m)
            and m.review_status not in (ReviewStatus.QUARANTINED, ReviewStatus.REJECTED)}
    out = []
    for m in mappings:
        if not denies(m):
            out.append(m)
        elif m.indicator_id not in said:
            said.add(m.indicator_id)
            out.append(_not_assessed(m, reach))
    return out


def _not_assessed(m: EvidenceMapping, reach: RunReach) -> EvidenceMapping:
    return EvidenceMapping(
        mapping_id=m.mapping_id, run_id=m.run_id, economy=m.economy, pillar=m.pillar,
        indicator_id=m.indicator_id, provision_id=f"not-assessed-{m.indicator_id.lower()}",
        law_name="Not assessed", article_section="N/A",
        verbatim_snippet=("Not assessed — portal unreachable"
                          if reach.hosts and "returned no document" not in reach.reason else
                          "Not assessed — the law was not read"),
        mapping_rationale=(f"{reach.reason} This is NOT a finding that no such provision exists; "
                           f"run the economy again."),
        source_url=m.source_url, confidence_score=0.0, discovery_tag=m.discovery_tag,
        coverage=None, notes=reach.reason, review_status=ReviewStatus.PENDING_REVIEW,
        finding=FINDING_NOT_ASSESSED, model_version=m.model_version)
