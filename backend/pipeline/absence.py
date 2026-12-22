"""ZONE 2e — absence findings: stating, with a citation, that a measure is NOT there.

Why this step exists. The analysts who wrote the panel's database do not leave an indicator blank
when an economy has no such measure. They write a row for it: score 0 (1 for the two inverted
indicators, where the thing looked for is a desirable framework), and in the "Act" column the law
that SHOWS the absence — the conditional-transfer article under "ban", the data-protection Act's
storage-limitation article under "minimum retention", or simply the framework Act that would have
contained the measure and does not. Our output had one bare "No provision found" row instead, so
that part of the researcher's work was still theirs to do.

How it decides. The mapping step has already asked "does this provision satisfy the test?" of the
whole shortlist. For an indicator left without an accepted measure, this step asks the same grader
a DIFFERENT question over a bounded part of that shortlist: does this provision show that the
measure is not imposed? The model decides; the code only checks what can be checked without
judgement — the quoted words are really in the snippet, the law and article come from extraction.

What it never does: invent a citation. When no provision answers the question, the run keeps the
plain "No provision found" row, extended with what was examined.

Limits a reader of these rows must know:
  · an absence rests on what the run READ. It is a statement about N documents, and every row
    says so. A law discovery never found can still contain the measure.
  · so no absence row is ever auto-accepted: its confidence is capped below that threshold.
  · an indicator that lost grading calls gets no absence row at all ("Not assessed").

Switch: `ABSENCE_FINDINGS` (off → the run's output is exactly what it was without this module).
Cost: at most `ABSENCE_MAX_PROVISIONS` calls per eligible indicator, one per provision, no second
pass. Verdicts go through the same grade cache as the mapping calls.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field

from ..config import settings
from ..providers.llm_base import LLMTerminalError
from ..rdtii import get_rubric, instrument
from ..schemas import (ABSENCE_NOTE_PREFIX, FINDING_ABSENCE, SUBMITTABLE_STATUSES,
                       ConfidenceBreakdown, DiscoveryTag, EvidenceMapping, Provision,
                       ReviewStatus)
from . import grade_cache
from .mapping import (_build_notes, _format_last_amended, _mapping_id, _snippet_language,
                      quote_in_snippet)
from .retrieval import Retrieved

#: Grounds on which a provision shows an absence, strongest first — the three ways the panel's
#: own absence rows cite a provision.
BASES = ("permits_opposite", "limited_form", "governs_without")
#: Below this the model itself is not sure the provision shows anything.
MIN_STRENGTH = 0.6
#: The indicator whose accepted rows identify the economy's general framework law.
FRAMEWORK_INDICATOR = "P7-I1"
#: Questions reserved per indicator (of `ABSENCE_MAX_PROVISIONS`): for rules accepted under a
#: sibling indicator, and for the first and second framework law. Coverage of the answer key is
#: flat over every split tried (tools/replay_absence.py coverage), so these are round numbers.
NEIGHBOUR_PLACES = 3
FRAMEWORK_PLACES = (8, 4)
#: Consecutive ordinary failures (nothing ever answered) after which the step gives up.
MAX_FAILURES = 5

SYSTEM = (
    "You are a legal analyst for the UNESCAP RDTII 2.1 framework. A search of an economy's laws "
    "looked for ONE kind of measure and accepted no provision of this law as imposing it. Your "
    "task is the opposite question: can the ONE provision below be cited to show that the "
    "measure is NOT imposed?\n\n"
    "Where MEASURE describes a legal framework rather than an obligation, read 'imposed' as "
    "'established'.\n"
    "Answer in this order:\n"
    "1. SUBJECT — does the provision regulate the very subject on which the measure would "
    "operate, so that a reader would expect to find the measure here if the law had it? A "
    "provision on another subject shows nothing, however true it is that it lacks the measure.\n"
    "2. IMPOSES — does it in fact impose the measure as MEASURE describes it? Then it is not "
    "evidence of absence: imposes_measure=true, shows_absence=false.\n"
    "3. BASIS — if the subject is right and the measure is not imposed, say why:\n"
    "   permits_opposite: it allows, on conditions or freely, what the measure would forbid, or "
    "requires the contrary of what the measure would require;\n"
    "   limited_form: it comes close but in a form the framework does not count — it binds only "
    "government bodies or government data, it is voluntary or only recommended, it only empowers "
    "someone to impose the measure later, or it lacks an element MEASURE requires;\n"
    "   governs_without: it is the law's operative rule on that subject and lays down other "
    "duties without this one;\n"
    "   none: anything else, including definitions, headings, penalties and commencement.\n"
    "shows_absence=true only for the first three. If in doubt, answer none: no citation is better "
    "than a wrong one.\n"
    "quote: the words of the SNIPPET your basis rests on, copied CHARACTER-FOR-CHARACTER in the "
    "snippet's own language, one contiguous span of at most 40 words; null if none.\n"
    "strength (0..1): how clearly these words show the absence.\n"
    "statement: at most 220 characters of ENGLISH, naming what this provision does and why the "
    "measure is therefore not imposed by it. Do not claim anything about other laws.\n"
    "The snippet may not be in English; judge it as written.\n"
    "Return ONLY JSON: {\"imposes_measure\":bool,\"basis\":str,\"shows_absence\":bool,"
    "\"quote\":str|null,\"strength\":number,\"statement\":str}"
)


def absence_score(indicator_id: str) -> float:
    """The raw score of an absence: 0, or 1 for an inverted indicator (no framework at all)."""
    rb = get_rubric(indicator_id)
    return 1.0 if (rb and rb.inverted) else 0.0


def _absence_criterion(indicator_id: str) -> str:
    """The methodology's own words for the tier an absence falls in."""
    rb = get_rubric(indicator_id)
    s = absence_score(indicator_id)
    return next((t.criteria for t in (rb.tiers if rb else ()) if t.score == s), "No requirement")


def user_prompt(ind, prov: Provision) -> str:
    # The element list where there is one: it states what the measure needs, briefly. The full
    # legal test is written to separate neighbouring indicators, and pulls the answer back to the
    # question the mapping step already asked.
    needs = ("\n".join(f"- {e}" for e in ind.verify_elements) if ind.verify_elements
             else ind.legal_test[:1500])
    return (
        f"<MEASURE>{ind.indicator_id} — {ind.title}\n{ind.description}\nIt needs:\n{needs}"
        f"\n</MEASURE>\n"
        f"<ABSENCE_MEANS>{_absence_criterion(ind.indicator_id)}</ABSENCE_MEANS>\n"
        f"<LAW>{prov.law_name} — {prov.article_section}</LAW>\n"
        f"<SNIPPET_LANGUAGE>{_snippet_language(prov)}</SNIPPET_LANGUAGE>\n"
        f"<SNIPPET>{prov.verbatim_snippet}</SNIPPET>\n"
        "Return the JSON object only."
    )


@dataclass
class Verdict:
    basis: str
    strength: float
    quote: str
    statement: str


def read_verdict(graded: dict | None, snippet: str) -> Verdict | None:
    """The answer, if it can stand as a citation. The quote check is the code's, not the
    model's: words that are not in the snippet are not evidence of anything."""
    if not graded or graded.get("_parse_error"):
        return None
    if graded.get("imposes_measure") or not graded.get("shows_absence"):
        return None
    basis = str(graded.get("basis") or "").strip()
    quote = graded.get("quote")
    try:
        strength = float(graded.get("strength") or 0.0)
    except (TypeError, ValueError):
        return None
    if basis not in BASES or strength < MIN_STRENGTH or not isinstance(quote, str) \
            or not quote_in_snippet(quote, snippet):
        return None
    return Verdict(basis, min(1.0, strength), quote,
                   " ".join(str(graded.get("statement") or "").split()))


@dataclass
class AbsenceReport:
    """What the step did — logged, and read by the replay tool."""
    calls: int = 0
    cached: int = 0
    failed: int = 0
    stopped: str = ""
    asked: dict[str, int] = field(default_factory=dict)      # indicator → provisions asked
    imposes: dict[str, int] = field(default_factory=dict)    # … read as imposing the measure
    incomplete: set[str] = field(default_factory=set)        # indicators that lost a call


def _law_key(name: str) -> str:
    return " ".join((name or "").casefold().split())


def _accepted(mappings) -> list:
    return [m for m in mappings if m.review_status.value in SUBMITTABLE_STATUSES
            and m.finding != FINDING_ABSENCE]


def framework_laws(mappings) -> list[str]:
    """The economy's general data-protection law first, then the other laws carrying part of the
    framework: laws by how many of their provisions were accepted under `FRAMEWORK_INDICATOR`.

    A run that did not cover that indicator falls back to the laws with most accepted rows of any
    kind. Nothing is named here: which law it is comes from this run's own accepted rows."""
    rows = _accepted(mappings)
    marked = [m for m in rows if m.indicator_id == FRAMEWORK_INDICATOR] or rows
    held: dict[str, set[str]] = {}
    for m in marked:
        held.setdefault(_law_key(m.law_name), set()).add(m.provision_id)
    return sorted(held, key=lambda law: (-len(held[law]), law))


def eligible_indicators(indicators, mappings, gaps: dict | None = None,
                        alongside: bool | None = None) -> list[tuple[object, set[str]]]:
    """[(indicator, laws to leave out)] this step may speak about.

    An indicator with no accepted measure: every law is a candidate.

    One with accepted measures is included only under `alongside`, and then only when the
    economy's main framework law is not among the laws that yielded them: the answer key has a
    measure row and an absence row for one indicator when a SECTORAL law imposes the measure and
    the GENERAL law is cited to show there is no general requirement. The laws that yielded the
    measures are left out. Never for an inverted indicator: "no framework exists" is false as
    soon as one is accepted.

    An indicator that lost grading calls is never included: the run cannot say what it did not
    read."""
    alongside = settings.absence_alongside_measures if alongside is None else alongside
    with_rows: dict[str, set[str]] = {}
    for m in _accepted(mappings):
        with_rows.setdefault(m.indicator_id, set()).add(_law_key(m.law_name))
    main = framework_laws(mappings)[:1]
    out = []
    for ind in indicators:
        if ind.indicator_id in (gaps or {}):
            continue
        laws = with_rows.get(ind.indicator_id, set())
        rb = get_rubric(ind.indicator_id)
        if not laws or (alongside and main and main[0] not in laws and not (rb and rb.inverted)):
            out.append((ind, laws))
    return out


def _spread(items, law_of) -> list:
    """Each law's best before any law's second, so one long Act cannot use every place."""
    seen: dict[str, int] = {}
    keyed = []
    for i, x in enumerate(items):
        depth = seen.get(law_of(x), 0)
        seen[law_of(x)] = depth + 1
        keyed.append((depth, i, x))
    return [x for _d, _i, x in sorted(keyed, key=lambda t: t[:2])]


def candidates(ind, shortlist: list[Retrieved], mappings, provisions_by_id: dict,
               skip_laws: set[str], limit: int) -> list[Retrieved]:
    """The provisions to ask about, following what the analysts cite for an absence. Read over
    the answer key's absence rows of pillars 6-7 (2026-12-22): nearly every one cites the
    economy's general data-protection law, or the one or two other laws that carry part of its
    framework, at the article closest to the measure's subject - not the best-ranked provision
    of the whole corpus, which is usually a sectoral rule. So, in this order:

      1. `NEIGHBOUR_PLACES` provisions accepted under a sibling indicator of the same pillar, one
         law at a time: a rule doing something else on the same subject (the conditional-transfer
         article under "ban") is evidence that this measure is not what the law chose;
      2. `FRAMEWORK_PLACES`: the best of the main framework law, then of the second one, in this
         indicator's own shortlist order;
      3. the rest of the shortlist, spread over laws - only where NO law yielded the measure.
         Beside an accepted measure the question is about the general law alone."""
    if limit <= 0:
        return []

    def _usable(prov) -> bool:
        # A draft or repealed instrument shows neither a measure nor its absence.
        return (_law_key(prov.law_name) not in skip_laws and instrument.classify(prov.law_name)
                not in (instrument.Status.DRAFT, instrument.Status.REPEALED))

    def _law(r: Retrieved) -> str:
        return _law_key(r.provision.law_name)

    short = [r for r in shortlist if _usable(r.provision)]
    by_id = {r.provision.provision_id: r for r in short}
    order = {pid: i for i, pid in enumerate(by_id)}
    neighbour_ids = {m.provision_id for m in _accepted(mappings)
                     if m.pillar == ind.pillar and m.indicator_id != ind.indicator_id
                     and not (get_rubric(m.indicator_id) and get_rubric(m.indicator_id).inverted)}
    neighbours = [by_id.get(pid) or Retrieved(provisions_by_id[pid], 0.0,
                                              provisions_by_id[pid].verbatim_snippet, [])
                  for pid in neighbour_ids
                  if pid in by_id or (pid in provisions_by_id
                                      and _usable(provisions_by_id[pid]))]
    neighbours.sort(key=lambda r: (order.get(r.provision.provision_id, len(order)),
                                   r.provision.provision_id))

    out: dict[str, Retrieved] = {}

    def _take(items, n: int) -> None:
        for r in items:
            if n <= 0 or len(out) >= limit:
                return
            if r.provision.provision_id not in out:
                out[r.provision.provision_id] = r
                n -= 1

    _take(_spread(neighbours, _law), NEIGHBOUR_PLACES)
    laws = [law for law in framework_laws(mappings) if law not in skip_laws]
    for law, places in zip(laws, FRAMEWORK_PLACES):
        _take([r for r in short if _law(r) == law], places)
    if not skip_laws:
        _take(_spread(short, _law), limit)
        _take(neighbours, limit)               # a short shortlist leaves room for more of them
    return list(out.values())


def examined_note(docs, provisions, asked: int | None = None, limit: int = 8) -> str:
    """"in N documents examined (…)": what the negative rests on, in the row itself."""
    names = list(dict.fromkeys(n for n in ((p.law_name or "").strip() for p in provisions) if n))
    counts: dict[str, int] = {}
    for p in provisions:
        counts[p.doc_id] = counts.get(p.doc_id, 0) + 1
    weight: dict[str, int] = {}
    for p in provisions:
        weight[(p.law_name or "").strip()] = weight.get((p.law_name or "").strip(), 0) + 1
    names.sort(key=lambda n: -weight[n])
    shown = "; ".join(names[:limit]) + (f"; and {len(names) - limit} more" if len(names) > limit
                                        else "")
    n_docs = len(counts) or len(docs or [])
    ask = f", {asked} of them read for this indicator" if asked else ""
    return (f"{n_docs} document{'s' if n_docs != 1 else ''} examined "
            f"({len(provisions)} provisions{ask}): {shown}")


def _row(run_id, ind, r: Retrieved, v: Verdict, doc_tags, llm, note: str,
         with_score: bool) -> EvidenceMapping:
    prov = r.provision
    # A quote proves the words are there, not that no other law imposes the measure, so the
    # figure stays inside the review band whatever the model's strength was.
    lo, hi = settings.conf_review_floor, settings.conf_auto_accept - 0.01
    conf = round(lo + (hi - lo) * (v.strength - MIN_STRENGTH) / (1 - MIN_STRENGTH), 3)
    code = ind.indicator_id
    rationale = f"Shows the ABSENCE of {ind.title} ({code}): {v.statement}"[:300]
    return EvidenceMapping(
        mapping_id=_mapping_id(run_id, f"absence:{code}", prov.provision_id),
        run_id=run_id, economy=prov.economy, pillar=ind.pillar, indicator_id=code,
        law_name=prov.law_name, law_number=prov.law_number,
        last_amended=_format_last_amended(prov.amendment_date, prov.law_name),
        article_section=prov.article_section, location_ref=prov.location_ref,
        verbatim_snippet=prov.verbatim_snippet, source_url=prov.source_url,
        mapping_rationale=rationale, confidence_score=conf,
        discovery_tag=doc_tags.get(prov.doc_id, DiscoveryTag.KNOWN), coverage="Horizontal",
        notes=" ".join(filter(None, [note, _build_notes(prov, None)])),
        review_status=ReviewStatus.PENDING_REVIEW, finding=FINDING_ABSENCE,
        raw_score=absence_score(code) if with_score else None,
        impact=v.statement[:320] if with_score else None,
        provision_id=prov.provision_id, source_pdf_path=prov.source_pdf_path,
        raw_context=r.raw_context,
        confidence=ConfidenceBreakdown(
            retrieval_score=round(r.score, 3), legal_match=v.strength, final=conf,
            explanation=f"absence finding ({v.basis}), strength {v.strength:g}, quoted "
                        f"“{v.quote[:120]}”; held in the review band"),
        ocr=prov.ocr, model_version=llm.model_version,
        retrieval_log=[*r.log, f"absence basis={v.basis}"],
    )


def find_absences(run_id, indicators, provisions, mappings, shortlists, llm, *, docs=None,
                  doc_tags=None, gaps=None, with_score=False, alongside=None,
                  log=lambda *_: None, ask=None) -> tuple[list[EvidenceMapping], AbsenceReport]:
    """Absence rows for the eligible indicators, and a report of what was asked.

    `ask(system, user) -> dict` replaces the model call (the replay tool sends its own, under its
    own limits); the default is `llm.complete_json`."""
    rep = AbsenceReport()
    if not provisions or getattr(llm, "name", "") == "mock":
        # The offline stand-in matches words. It cannot answer whether a rule shows an absence,
        # and a made-up citation is the one thing this step must not produce.
        return [], rep
    by_id = {p.provision_id: p for p in provisions}
    work = []
    for ind, skip in eligible_indicators(indicators, mappings, gaps, alongside):
        cands = candidates(ind, shortlists.get(ind.indicator_id) or [], mappings, by_id, skip,
                           settings.absence_max_provisions)
        rep.asked[ind.indicator_id] = len(cands)
        work += [(ind, bool(skip), r) for r in cands]
    if not work:
        return [], rep

    lock, stop = threading.Lock(), threading.Event()
    call = ask or llm.complete_json

    def _one(item):
        ind, _has, r = item
        if stop.is_set():
            return "skipped"
        user = user_prompt(ind, r.provision)
        got = grade_cache.get(llm.model_version, SYSTEM, user, llm.name)
        if got is not None:
            with lock:
                rep.cached += 1
            return got
        try:
            got = call(SYSTEM, user)
        except Exception as e:  # noqa: BLE001 — this step must never end a finished run
            with lock:
                rep.failed += 1
                if isinstance(e, LLMTerminalError) or (not rep.calls
                                                       and rep.failed >= MAX_FAILURES):
                    rep.stopped = rep.stopped or f"{type(e).__name__}: {e}"[:160]
                    stop.set()
            return "failed"
        if not got or got.get("_parse_error"):
            with lock:
                rep.failed += 1
            return "failed"
        with lock:
            rep.calls += 1
        grade_cache.put(llm.model_version, SYSTEM, user, got, llm.name)
        return got

    try:
        workers = int(llm.suggested_concurrency())
    except Exception:  # noqa: BLE001 — a provider with no opinion
        workers = int(settings.mapping_concurrency)
    workers = max(1, min(workers, len(work)))
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=workers) as ex:
        answers = list(ex.map(_one, work))

    found: dict[str, list] = {}
    has_measure: dict[str, bool] = {}
    for i, ((ind, has, r), g) in enumerate(zip(work, answers)):
        code = ind.indicator_id
        has_measure[code] = has
        if isinstance(g, str):
            rep.incomplete.add(code)
            continue
        if g.get("imposes_measure"):
            rep.imposes[code] = rep.imposes.get(code, 0) + 1
        v = read_verdict(g, r.provision.verbatim_snippet)
        if v:
            found.setdefault(code, []).append((BASES.index(v.basis), -v.strength, i, ind, r, v))

    rows = []
    for code, vs in found.items():
        vs.sort(key=lambda t: t[:3])
        doubt = rep.imposes.get(code, 0)
        set_aside = sum(1 for m in mappings if m.indicator_id == code
                        and m.review_status.value == "quarantined")
        for *_k, ind, r, v in vs[:max(1, settings.absence_max_rows)]:
            scope = ("cited to show this law does not impose the measure; other rows cite laws "
                     "that do." if has_measure[code] else
                     "cited to show the measure is NOT imposed. No measure identified in "
                     + examined_note(docs, provisions,
                                     len(shortlists.get(code) or []) or None) + ".")
            note = f"{ABSENCE_NOTE_PREFIX}: {scope}"
            if doubt:
                note += (f" CHECK: {doubt} other provision(s) read by this step appeared to "
                         f"impose the measure.")
            if set_aside:
                note += f" {set_aside} low-confidence candidate(s) for the measure were set aside."
            rows.append(_row(run_id, ind, r, v, doc_tags or {}, llm, note, with_score))
    log(f"[absence] {len(rep.asked)} indicator(s) without a measure, {rep.calls} extra call(s)"
        + (f" ({rep.cached} cached)" if rep.cached else "")
        + f" -> {len(rows)} cited absence row(s) for "
        + (", ".join(sorted(found)) or "none"))
    if rep.failed or rep.stopped:
        log(f"[warn] absence step: {rep.failed} call(s) failed"
            + (f"; stopped early ({rep.stopped})" if rep.stopped else "")
            + " - affected indicators may keep the plain 'No provision found' row")
    return rows, rep


def annotate_plain_rows(rows, docs, provisions, shortlists, with_score: bool) -> None:
    """Turn a "No provision found" row into a stated absence: what was examined, and the finding.
    Law Name, Verbatim Snippet and the N/A columns keep the wording the judges fixed."""
    if not provisions:
        return                      # nothing was read, so nothing can be said to be absent
    for m in rows:
        if m.law_name != "No provision found":
            continue
        m.finding = FINDING_ABSENCE
        n = len((shortlists or {}).get(m.indicator_id) or []) or None
        m.notes = (f"{ABSENCE_NOTE_PREFIX}: no measure identified in "
                   f"{examined_note(docs, provisions, n)}. No provision was found that can be "
                   f"cited to show it.")
        if with_score:
            m.raw_score = absence_score(m.indicator_id)
            m.impact = "No measure identified in the documents examined."
