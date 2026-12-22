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


def assess(listed: int, read: int, provisions: int, missed=(), listing: dict | None = None,
           prior: RunReach | None = None) -> RunReach:
    """`missed`: (kind, host) of every chosen document that did not arrive. `listing`: host ->
    (pages asked, pages never answered). `prior`: the first pass's reach, when this one re-reads
    its documents; what that pass could not get, this one cannot have seen either."""
    kinds = [k for k, _ in missed]
    listing = listing or {}
    r = RunReach(documents_listed=listed, documents_read=read,
                 documents_refused=kinds.count("refused"),
                 documents_unreachable=kinds.count("unreachable"),
                 documents_unreadable=0,
                 listing_requests=sum(a for a, _ in listing.values()),
                 listing_unanswered=sum(m for _, m in listing.values()),
                 hosts=sorted({h for k, h in missed if k != "unavailable" and h}
                              | {h for h, (_, m) in listing.items() if m}))
    if prior:                      # it was handed what the first pass got, not what that lost
        r.documents_listed = max(listed, prior.documents_listed)
        r.documents_refused += prior.documents_refused
        r.documents_unreachable += prior.documents_unreachable
        r.listing_requests, r.listing_unanswered = prior.listing_requests, prior.listing_unanswered
        r.hosts = sorted({*r.hosts, *prior.hosts})
    # Whatever else gave no provision: a dead link, a file robots.txt keeps closed, an empty page.
    r.documents_unreadable = max(0, r.documents_listed - read - r.documents_refused
                                 - r.documents_unreachable)
    at = f" ({', '.join(r.hosts[:3])})" if r.hosts else ""
    lost = r.documents_refused + r.documents_unreachable + r.documents_unreadable
    list_lost = (r.listing_unanswered >= MIN_LISTING_LOST
                 and r.listing_unanswered >= MAX_LISTING_SHARE * r.listing_requests)
    if not provisions:
        r.state = NOT_RUN
        r.reason = (f"Not run: portal unreachable{at}. No legal text was read." if r.hosts else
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
        verbatim_snippet=("Not assessed — portal unreachable" if reach.hosts else
                          "Not assessed — the law was not read"),
        mapping_rationale=(f"{reach.reason} This is NOT a finding that no such provision exists; "
                           f"run the economy again."),
        source_url=m.source_url, confidence_score=0.0, discovery_tag=m.discovery_tag,
        coverage=None, notes=reach.reason, review_status=ReviewStatus.PENDING_REVIEW,
        finding=FINDING_NOT_ASSESSED, model_version=m.model_version)
