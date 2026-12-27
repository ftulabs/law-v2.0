"""Confidence scoring + human-in-the-loop routing.

Final confidence is a transparent weighted blend of four auditable signals, every
one of which is stored on the mapping so a reviewer can see *why* a score landed
where it did:

  retrieval_score   how strongly the provision was retrieved for the indicator
  legal_match       model judgement the provision satisfies the indicator's legal test
  snippet_grounding is the cited snippet actually present in the source text (anti-hallucination)
  scope_alignment   national vs sectoral fit (penalised on scope mismatch)

Routing (configurable in .env):
  final >= 0.85           → auto_accepted
  0.60 <= final < 0.85    → pending_review
  final < 0.60            → quarantined
A hard scope flag (SECTORAL_NOT_NATIONAL) caps the score so it can never auto-accept.
"""
from __future__ import annotations

import re

from ..config import settings
from ..schemas import ConfidenceBreakdown, ReviewStatus

WEIGHTS = {
    "retrieval_score": 0.25,
    "legal_match": 0.40,
    "snippet_grounding": 0.20,
    "scope_alignment": 0.15,
}
# A sectoral law under a framework indicator can never auto-accept: a person confirms it. It was
# 0.55, below the review floor, which DISCARDED it, against the indicator's own legal test ("a
# sectoral privacy provision STILL maps here ... it does not disqualify", scored 0.5 rather than
# 0). On the runs of 2026-12-27 that was 284 rows of 7.1 for no other reason.
SCOPE_FLAG_CAP = 0.84
TOPICAL_FAIL_CAP = 0.45       # snippet shares NO concept vocabulary with the pillar → likely
                              # a fabricated reading (e.g. a weak model mapping a "may make
                              # regulations" boilerplate clause to a cross-border indicator)

# Indicators that ask about general / comprehensive scope, where a SECTORAL instrument is the
# weaker answer — only here should SECTORAL_NOT_NATIONAL cap the score. For
# every other indicator (esp. the P6 localisation mandates P6-I1..I4, and P7 retention/access),
# a sectoral law is a legitimate, scored answer — e.g. the health-sector My Health Records Act
# s77 ("must not hold records outside Australia") IS the RDTII answer for P6-I1. Capping it
# there wrongly quarantines a correct mapping, so the cap must NOT fire for these indicators.
SCOPE_SENSITIVE_INDICATORS = {"P7-I1"}

# Concept vocabulary per pillar. A provision the model maps to a pillar should contain at least
# one of these (substring match). It is NOT keyed to a specific law — only to the pillar's legal
# subject — so it catches hallucinated mappings of off-topic boilerplate without hardcoding any
# law name or suppressing a genuinely on-topic provision phrased in its own words.
_PILLAR_CONCEPT_TERMS = {
    6: ("outside", "overseas", "abroad", "foreign", "cross-border", "cross border", "border",
        "transfer", "transmit", "export", "another country", "other country", "third country",
        "within the country", "in-country", "locally", "local processing", "domestic", "territory",
        "jurisdiction", "server", "data centre", "data center", "datacentre", "infrastructure",
        "stored", "store", "storage", "located", "reside", "hosted", "premises", "process",
        # Indonesian. It is Latin script, so the non-Latin exemption below never covered it, and
        # PP 71/2019 art. 20 — "wajib melakukan … penyimpanan … Data Elektronik di wilayah
        # Indonesia", the localisation rule itself — was quarantined as off-topic on 2026-09-26.
        "wilayah", "luar negeri", "dalam negeri", "pusat data", "penyimpanan", "disimpan",
        "pemrosesan", "pengiriman", "transfer", "yurisdiksi",
        # Portuguese (Timor-Leste) — also Latin script, so the same blind spot
        "território", "estrangeiro", "transferência", "armazena", "servidor", "centro de dados",
        "infraestrutura", "tratamento"),
    7: ("personal data", "personal information", "data protection", "privacy", "process", "collect",
        "disclos", "consent", "security", "secur", "cyber", "encrypt", "breach", "retain",
        "retention", "store", "storage", "period", "officer", "impact assessment", "assessment",
        "access", "law enforcement", "enforcement", "surveillance", "intercept", "warrant",
        "data", "information",
        # Indonesian (see pillar 6)
        "informasi", "keamanan", "siber", "penyimpanan", "jangka waktu", "akses", "penyadapan",
        # Portuguese (Timor-Leste)
        "dados", "informação", "segurança", "ciber", "conserva", "prazo", "acesso"),
}


def topical_grounded(snippet: str, pillar: int | None) -> bool:
    """True when the snippet contains at least one of the pillar's concept terms (or we have no
    concept set / no usable snippet to judge). Non-Latin-script snippets are exempt (the concept
    terms are English) so non-English provisions are never wrongly failed — a known Round-1-safe
    limitation; localise _PILLAR_CONCEPT_TERMS for non-English finals."""
    terms = _PILLAR_CONCEPT_TERMS.get(pillar)
    if not terms or not snippet:
        return True
    low = snippet.lower()
    if sum(c.isascii() for c in low) / max(len(low), 1) < 0.85:  # mostly non-Latin → don't judge
        return True
    return any(t in low for t in terms)


# Extraction sentinels: the heading mark, and the self-describing page mark "\x0c<page>\x0c".
_MARKS_RE = re.compile(r"\x1e|\x0c\d*\x0c?")


def snippet_grounding(snippet: str, source_text: str) -> float:
    """Fraction of the snippet verifiably present in the source — guards against
    fabricated quotes. 1.0 = exact substring; partial credit for token overlap.

    Both sides are stripped of the extraction sentinels (HEADING_MARK, PAGE_MARK) first. The
    sentinels stay in the source text so char spans and page counts remain valid, but they are
    removed from the snippet — without normalising here, a provision that straddles a page
    break would fail the exact-substring test and silently score partial credit."""
    if not snippet or not source_text:
        return 0.0
    snippet = _MARKS_RE.sub("", snippet)
    source_text = _MARKS_RE.sub("", source_text)
    if snippet.strip()[:200] in source_text:
        return 1.0
    s_tokens = set(snippet.lower().split())
    src_tokens = set(source_text.lower().split())
    if not s_tokens:
        return 0.0
    return round(len(s_tokens & src_tokens) / len(s_tokens), 3)


def score(
    retrieval_score: float,
    legal_match: float,
    grounding: float,
    scope_alignment: float,
    scope_flag: str | None,
    apply_scope_cap: bool = True,
    topical_ok: bool = True,
    explanation: str = "",
) -> ConfidenceBreakdown:
    final = (
        WEIGHTS["retrieval_score"] * retrieval_score
        + WEIGHTS["legal_match"] * legal_match
        + WEIGHTS["snippet_grounding"] * grounding
        + WEIGHTS["scope_alignment"] * scope_alignment
    )
    caps = []
    # Sectoral cap ONLY where the legal test requires general scope (see SCOPE_SENSITIVE_INDICATORS).
    if scope_flag and apply_scope_cap:
        final = min(final, SCOPE_FLAG_CAP)
        caps.append(f"capped at {SCOPE_FLAG_CAP} — {scope_flag}")
    # Topical guard: no concept vocabulary in the snippet → treat as a likely fabricated mapping.
    if not topical_ok:
        final = min(final, TOPICAL_FAIL_CAP)
        caps.append(f"capped at {TOPICAL_FAIL_CAP} — snippet has no pillar concept terms (likely off-topic)")
    final = round(max(0.0, min(1.0, final)), 3)
    note = explanation or (
        f"0.25·ret({retrieval_score}) + 0.40·legal({legal_match}) + "
        f"0.20·ground({grounding}) + 0.15·scope({scope_alignment})"
        + ("  [" + "; ".join(caps) + "]" if caps else "")
    )
    return ConfidenceBreakdown(
        retrieval_score=round(retrieval_score, 3),
        legal_match=round(legal_match, 3),
        snippet_grounding=round(grounding, 3),
        scope_alignment=round(scope_alignment, 3),
        final=final,
        explanation=note,
    )


VERIFY_REFUSED_CAP = 0.45     # the second-pass check found an element the text does not show
VERIFY_UNSETTLED_CAP = 0.84   # the check could not settle it → a person looks, never auto-accept


def apply_verification(b: ConfidenceBreakdown, verdict: bool | None,
                       reason: str) -> ConfidenceBreakdown:
    """Fold the second-pass check into the score.

    The four signals above cannot separate a right row from a wrong one on a live run: grounding
    and scope are ~1.0 on every accepted row and the grader's legal_match was 1.0 on rows that
    were plainly wrong, so the score moved only with retrieval. The check is the discriminating
    signal, so it decides the band — a refusal lands in quarantine, an unsettled check can reach
    review but not auto-accept — and a pass leaves the blend as it was."""
    final, note = b.final, b.explanation
    if verdict is False:
        final = min(final, VERIFY_REFUSED_CAP)
        note += f"  [refused by second-pass check: {reason}]"
    elif verdict is None:
        final = min(final, VERIFY_UNSETTLED_CAP)
        note += f"  [second-pass check unsettled: {reason}]"
    else:
        note += f"  [second-pass check quoted {reason}]"
    return b.model_copy(update={"final": round(final, 3), "explanation": note[:1500]})


def route(final: float) -> ReviewStatus:
    if final >= settings.conf_auto_accept:
        return ReviewStatus.AUTO_ACCEPTED
    if final >= settings.conf_review_floor:
        return ReviewStatus.PENDING_REVIEW
    return ReviewStatus.QUARANTINED
