"""How one result is drawn: status words, the evidence panel, scores, text-reading quality.

Pure presentation. Every function takes mappings and returns HTML, so any screen (the matrix,
the review queue, the details tab) draws a result the same way.
"""
from __future__ import annotations

import html as _html_mod
from urllib.parse import urlparse

from backend.config import settings
from backend.rdtii.indicators import get_indicator
from backend.schemas import PLACEHOLDER_LAW_NAMES, SUBMITTABLE_STATUSES

from . import matrix
from .findings import ABSENCE_HEADING, is_absence

CSS = """
  /* Panel that opens beside the coverage matrix. Its job is to let a researcher judge the
     mapping themselves, so the indicator's legal test sits directly above the quote —
     without it the reader can only take the confidence score on trust. */
  .evp{border:1px solid var(--rule);border-radius:14px;background:var(--panel);
    padding:1.05rem 1.15rem 1.15rem;}
  .evp .evhead{display:flex;align-items:center;gap:.5rem;flex-wrap:wrap;}
  .evp .evid{font-family:var(--mono);font-size:.82rem;font-weight:600;color:var(--accent);
    background:var(--accent-soft);padding:2px 8px;border-radius:6px;}
  .evp h4{font-size:1.02rem;line-height:1.3;margin:.5rem 0 .1rem;font-weight:600;}
  .evp .evcite{font-family:var(--mono);font-size:.78rem;color:var(--ink-soft);}
  .evp .test{margin:.85rem 0;font-size:.85rem;
    color:var(--ink-soft);}
  .evp .test b{display:block;font-size:.78rem;
    color:var(--ink-soft);margin-bottom:.15rem;font-weight:600;}
  .evp .test details,.qc-card .test details{margin-top:.35rem;}
  .evp .test summary,.qc-card .test summary{cursor:pointer;color:var(--accent);font-size:.82rem;}
  .evp .test details p,.qc-card .test details p{font-size:.84rem;line-height:1.6;margin:.3rem 0 0;}
  .evp blockquote{opacity:1;margin:0;padding:.85rem .95rem;border-radius:10px;background:var(--panel-2);
    border:1px solid var(--rule);font-size:.92rem;line-height:1.62;color:var(--ink);}
  /* Working translation. Deliberately SUBORDINATE to the quote above it: the quote is the
     citation the panel checks, this is a reading aid. The difference is carried by a DASHED
     rule, a recessed background and the label's own words — never by colour alone, and never
     by the traffic-light palette, which means confidence on this screen and would read as a
     quality score for the translation. */
  .evp .xlat{margin:.45rem 0 0;padding:.7rem .95rem;border-radius:10px;background:var(--paper-2);
    border:1px dashed var(--rule);font-size:.83rem;line-height:1.62;color:var(--ink-soft);
    overflow-wrap:anywhere;}
  .evp .xlat b{display:block;font-size:.78rem;
    color:var(--ink-soft);margin-bottom:.25rem;font-weight:600;}
  /* The translated law name sits under the original heading, not in place of it — the row's
     identity in the submission file is the statute's own name. */
  .evp .xname{font-size:.8rem;line-height:1.45;color:var(--ink-soft);margin:.15rem 0 .1rem;}
  .evp .why{font-size:.78rem;color:var(--ink-soft);margin:.75rem 0 0;}
  .evp .why b{color:var(--ink);}
  .evp .bars{margin:.95rem 0 0;display:flex;flex-direction:column;gap:.35rem;}
  .evp .bd{display:grid;grid-template-columns:88px 1fr 34px;align-items:center;gap:.55rem;
    font-size:.72rem;}
  .evp .bd .lab{color:var(--ink-faint);}
  .evp .bd .track{height:6px;border-radius:99px;background:var(--paper-2);overflow:hidden;}
  .evp .bd .track i{display:block;height:100%;border-radius:99px;background:var(--accent);}
  .evp .bd .val{font-family:var(--mono);text-align:right;color:var(--ink-soft);}
  .evp .bd.tot{font-weight:600;font-size:.78rem;margin-top:.15rem;}
  .evp .bd.tot .lab{color:var(--ink);} .evp .bd.tot .track{height:9px;}
  .evp .evlink{display:block;margin-top:.85rem;font-family:var(--mono);font-size:.72rem;
    word-break:break-all;}
  .evp.empty{box-shadow:var(--shadow);}
  .evp .nofind{font-size:.85rem;color:var(--ink-soft);line-height:1.6;}
  .mxhint{font-size:.75rem;color:var(--ink-faint);margin:.5rem 0 .75rem;}
  .mxkey{display:flex;flex-wrap:wrap;gap:.25rem 1.1rem;margin:.7rem 0 0;
    font-size:.72rem;color:var(--ink-faint);}
  .mxkey b{font-family:var(--mono);color:var(--ink-soft);font-weight:600;}
"""

SEAL = {"auto_accepted": "s-auto", "pending_review": "s-review", "quarantined": "s-quar",
        "approved": "s-appr", "rejected": "s-rej", "corrected": "s-appr"}
# plain-language status names (shown to users instead of raw codes)
STATUS_LABEL = {"auto_accepted": "high confidence", "pending_review": "needs review",
                "quarantined": "set aside", "approved": "approved", "rejected": "rejected",
                "corrected": "corrected"}


def vcolor(c: float) -> str:
    if c >= settings.conf_auto_accept:
        return "var(--good)"
    if c >= settings.conf_review_floor:
        return "var(--warn)"
    return "var(--bad)"


def vband(c: float) -> str:
    if c >= settings.conf_auto_accept:
        return "high confidence"
    if c >= settings.conf_review_floor:
        return "needs a check"
    return "low confidence"


def verdict_html(c: float) -> str:
    return (f'<div class="verdict" style="--c:{vcolor(c)}"><div class="vbar"><i style="width:{int(c*100)}%"></i></div>'
            f'<span class="vnum">{c:.2f}</span></div>'
            f'<div class="vtag" style="text-align:right">{vband(c)}</div>')


def seal_html(s: str) -> str:
    return f'<span class="seal {SEAL.get(s, "s-review")}">{STATUS_LABEL.get(s, s.replace("_", " "))}</span>'


def tip_html(trigger: str, inner: str, right: bool = False, plain: str = "") -> str:
    """A hover tooltip: `trigger` text + a small ? badge that reveals `inner` on hover.
    `plain` is a text-only fallback set as the native title attribute (never clipped)."""
    cls = "tip right" if right else "tip"
    t = f' title="{plain}"' if plain else ""
    return (f'<span class="{cls}"{t}>{trigger}<span class="tq">?</span>'
            f'<span class="tipbox">{inner}</span></span>')


def cutoff_html() -> str:
    """Explains the 0.60 / 0.85 confidence cut-offs and why results are banded."""
    a, r = settings.conf_auto_accept, settings.conf_review_floor
    return (
        '<div class="thead"><b>How results are sorted by confidence</b></div>'
        'Every result gets a 0&ndash;1 confidence score, then falls into one band:'
        f'<div class="row"><span class="k"><span class="d" style="background:var(--good)"></span>'
        f'<b>Accept</b> &mdash; signals agree, no human check needed</span><span class="w">&ge; {a:.2f}</span></div>'
        f'<div class="row"><span class="k"><span class="d" style="background:var(--warn)"></span>'
        f'<b>Review</b> &mdash; a real but imperfect match; a person should glance</span>'
        f'<span class="w">{r:.2f}&ndash;{a:.2f}</span></div>'
        f'<div class="row"><span class="k"><span class="d" style="background:var(--bad)"></span>'
        f'<b>Set aside</b> &mdash; too weak to trust; kept out of the submission</span>'
        f'<span class="w">&lt; {r:.2f}</span></div>'
        '<div class="note">The score is a weighted blend of four signals (open any result&rsquo;s '
        '<b>Details</b> to see the breakdown). The cut-offs are deliberately conservative, so only '
        'strong, well-grounded matches auto-accept &mdash; both are tunable in <span class="mono">.env</span>.</div>'
    )


def formula_html() -> str:
    """Explains how the confidence score is built and why the weights are set as they are."""
    return (
        '<div class="thead"><b>How the confidence score is built</b></div>'
        'A transparent, weighted blend of four auditable signals &mdash; each stored on the result:'
        '<div class="row"><span class="k"><b>Legal fit</b> &mdash; does the text actually satisfy the '
        'indicator&rsquo;s legal test?</span><span class="w">0.40</span></div>'
        '<div class="row"><span class="k"><b>Search match</b> &mdash; how strongly search surfaced this '
        'provision</span><span class="w">0.25</span></div>'
        '<div class="row"><span class="k"><b>Quote grounding</b> &mdash; is the quoted snippet really in the '
        'source text?</span><span class="w">0.20</span></div>'
        '<div class="row"><span class="k"><b>Scope fit</b> &mdash; national vs sector-specific</span>'
        '<span class="w">0.15</span></div>'
        '<span class="frm">final = 0.40&middot;legal + 0.25&middot;search + 0.20&middot;quote + 0.15&middot;scope</span>'
        '<div><b>Why these weights:</b> legal fit weighs most because whether the provision meets the legal '
        'test is the core question; quote grounding is a strong anti-hallucination guard (the snippet must '
        'appear verbatim in the source).</div>'
        '<div class="note"><b>Safety caps:</b> a scope mismatch caps the score at 0.55 (it can never '
        'auto-accept); a snippet with no on-topic vocabulary caps at 0.45 (likely off-topic).</div>'
    )


def is_no_evidence(m) -> bool:
    """Placeholder rows the pipeline writes for an indicator with no submittable finding.
    These carry confidence 0.0 but review_status=auto_accepted (a *confident negative*),
    so the normal traffic-light card renders a contradiction — render them differently."""
    return (m.verbatim_snippet or "").strip().startswith("No evidence") or m.law_name in PLACEHOLDER_LAW_NAMES


def no_evidence_text(m) -> tuple[str, str]:
    """(heading, sentence) for a placeholder row: searched and not found, or never assessed."""
    if m.law_name == "Not assessed":
        return "Not assessed", (_html_mod.escape(m.mapping_rationale or "")
                                or "This analysis could not judge the indicator.")
    return "No relevant law found", (
        "The official portal was searched and no active provision matched this test. It ships in "
        "the submission file as an explicit “no evidence” row, so the indicator is never left blank.")


def is_cited_absence(m) -> bool:
    """A row citing a real provision to show a measure is NOT imposed. The placeholder rows
    are also marked as absences but cite nothing; `is_no_evidence` handles those."""
    return is_absence(m) and not is_no_evidence(m)


def absence_seal_html(status: str) -> str:
    """Neutral, whatever the review status: the traffic-light colours mean confidence."""
    return (f'<span class="seal s-none">stated absent · '
            f'{STATUS_LABEL.get(status, status.replace("_", " "))}</span>')


def host(url: str) -> str:
    try:
        return urlparse(url).netloc or url
    except Exception:
        return url


def _score_tier(s: float) -> str:
    return "heavy" if s >= 1.0 else ("partial" if s >= 0.5 else "light")


def _score_num(s: float) -> str:
    return str(int(s)) if float(s).is_integer() else f"{s:g}"


def score_stamp_html(s: float | None, mini: bool = False) -> str:
    """The RDTII raw-score chip (neutral grey, not the confidence traffic-light)."""
    if s is None:
        return ""
    pct = int(float(s) * 100)
    cls = "stamp mini" if mini else "stamp"
    if mini:
        return (f'<span class="{cls}"><span class="pie" style="--p:{pct}%"></span>'
                f'<span class="sc-num">{_score_num(s)}</span></span>')
    return (f'<div class="{cls}"><span class="pie" style="--p:{pct}%"></span>'
            f'<span><span class="sc-cap">RDTII score</span>'
            f'<span class="sc-num">{_score_num(s)}</span> '
            f'<span class="sc-tier">{_score_tier(s)}</span></span></div>')


def score_tiles(mappings) -> list[dict]:
    """One entry per indicator for the score roll-up: `{ind, score, n, state, basis}`.

    The state follows the MEASURES first. The roll-up only sees scored rows, so an indicator
    whose measures were not scored while a cited absence was used to read "not imposed" beside
    laws that impose it. `state` is one of
        "scored"      a score from the measures found
        "unscored"    measures found, none of them scored yet: no number is shown
        "not_imposed" no measure found, and a law is cited to show there is none
    """
    from backend.pipeline.scoring import aggregate_indicator_scores
    found: dict[str, int] = {}
    for m in mappings:
        if (not is_absence(m) and not is_no_evidence(m)
                and m.review_status.value in SUBMITTABLE_STATUSES):
            found[m.indicator_id] = found.get(m.indicator_id, 0) + 1
    out = []
    for ind, info in aggregate_indicator_scores(mappings).items():
        if info["n_measures"]:
            state, score, n = "scored", info["score"], info["n_measures"]
        elif found.get(ind):
            state, score, n = "unscored", None, found[ind]
        else:
            state, score, n = "not_imposed", info["score"], 0
        out.append({"ind": ind, "score": score, "n": n, "state": state, "basis": info["basis"]})
    return sorted(out, key=lambda t: [int(x) for x in matrix.num(t["ind"]).split(".")])


def scorecard_html(mappings) -> str:
    """The indicator-level roll-up as tiles. Empty when scoring did not run."""
    tiles = []
    for t in score_tiles(mappings):
        many = f'{t["n"]} measure{"s" if t["n"] != 1 else ""}'
        meta = {"scored": many, "unscored": f"{many}, not scored yet",
                "not_imposed": "not imposed"}[t["state"]]
        tip = "measures were found but not scored" if t["state"] == "unscored" else t["basis"]
        if t["score"] is None:
            value = '<span class="scv">–</span>'
        else:
            value = (f'<span class="pie" style="--p:{int(float(t["score"]) * 100)}%"></span>'
                     f'<span class="scv">{_score_num(t["score"])}</span>')
        tiles.append(f'<div class="sc-tile" title="{esc(tip)}">'
                     f'<span class="ind">Indicator {matrix.num(t["ind"])}</span>'
                     f'<span class="scrow">{value}</span><span class="meta">{meta}</span></div>')
    return '<div class="scorecard">' + "".join(tiles) + "</div>" if tiles else ""


def ocr_forensics_html(reports) -> str:
    """Text-extraction quality panel — shows how well scanned PDFs were read. Each scanned
    document shows its engine, mean confidence, and the measured character-error-rate (CER),
    stamped PASS (< 5%) or OVER 5%. Empty when no scanned document was processed."""
    used = [r for r in (reports or []) if r.ocr_used]
    if not used:
        return ""
    measured = [r for r in used if r.cer is not None]
    worst = max((r.cer for r in measured), default=None)
    if worst is None:
        hk, hv, hc = "read from the text layer", "no scans to correct", "var(--ink-faint)"
    elif worst < 0.05:
        hk, hv, hc = "error rate under 5% — good", f"worst {worst*100:.2f}%", "var(--good)"
    else:
        hk, hv, hc = "error rate over 5% — check", f"worst {worst*100:.2f}%", "var(--bad)"

    rows = ""
    for r in used:
        conf = r.mean_confidence
        conf_pct = int(conf * 100) if conf is not None else 0
        conf_lbl = f"{conf*100:.1f}%" if conf is not None else "—"
        if r.cer is None:
            cer_num = '<span class="ocr-cer" style="--c:var(--ink-faint)">—</span>'
            stamp = '<span class="ocr-stamp none">no scan measured</span>'
        else:
            ok = bool(r.cer_under_5pct)
            c = "var(--good)" if ok else "var(--bad)"
            cer_num = f'<span class="ocr-cer" style="--c:{c}">{r.cer*100:.2f}<small>%</small></span>'
            stamp = (f'<span class="ocr-stamp {"pass" if ok else "fail"}">'
                     f'{"under 5% — pass" if ok else "over 5%"}</span>')
        rows += (
            '<div class="ocr-row">'
            f'<div class="ocr-doc"><div class="ttl">{r.title}</div>'
            f'<div class="meta">{r.provider} · {r.fmt} · {r.pages} pages</div></div>'
            f'<div class="ocr-conf"><div class="cap">Reading confidence</div>'
            f'<div class="track"><i style="width:{conf_pct}%"></i></div>'
            f'<div class="cval">{conf_lbl}</div></div>'
            f'<div class="ocr-verdict"><div class="cap">Character error rate</div>'
            f'{cer_num}{stamp}</div>'
            '</div>'
        )
    return (
        '<div class="ocr-forensics">'
        '<div class="ocr-head"><div class="kicker">Text-extraction quality '
        '<span class="muted">(how well scanned PDFs were read)</span></div>'
        f'<div class="ocr-headline" style="--c:{hc}"><span class="hv">{hv}</span>'
        f'<span class="hk">{hk}</span></div></div>'
        f'{rows}</div>'
    )


def esc(s: str) -> str:
    return _html_mod.escape(str(s), quote=True)


SIGNAL_LABEL = {"retrieval_score": "search match", "legal_match": "legal fit",
                 "snippet_grounding": "quote grounding", "scope_alignment": "scope fit"}


def legal_test_html(indicator_id: str) -> str:
    """What the indicator asks, as one question; the full test is one press away.

    `Indicator.legal_test` is the wording the grading model works from: up to 4,500 characters
    of instructions, written for a model. Showing it whole pushed the quote off the screen."""
    ind = get_indicator(indicator_id)
    if ind is None:
        return ""
    return (f'<div class="test"><b>{matrix.num(indicator_id)} {esc(ind.title)}</b>'
            f'{esc(ind.description)}<details><summary>Full legal test given to the model</summary>'
            f'<p>{esc(ind.legal_test)}</p></details></div>')


def lang_attr(economy: str) -> str:
    """A BCP-47 `lang` attribute for the statute's own text, or "" when unknown.

    Read from the same language registry the OCR engine, the reranker and the CSV's "Language
    of Source" column already read, so the language a screen reader is told cannot disagree
    with the language the pipeline assumed while processing the document.
    """
    from backend.providers.ocr_languages import profile_for
    return f' lang="{profile_for(economy).azure}"' if profile_for(economy).azure else ""


def translation_html(m) -> str:
    """The working translation of one mapping's snippet, or "" when there is none.

    Shown EXPANDED, not behind a disclosure control. Progressive disclosure is the right
    default on this dashboard and is used everywhere else on it, but it inverts here: for a
    Mongolian or Chinese result the translation is the only part of the panel the reviewer can
    actually read, so hiding it puts a click in front of the content and leaves the visible
    surface unreadable. The original stays first and stays whole — it is the citation.
    """
    if not getattr(m, "snippet_translated", None):
        return ""
    target = getattr(m, "translation_target", None) or "English"
    return (f'<div class="xlat"><b>Working {target} translation · machine-made, '
            f'not the citation</b>{esc(m.snippet_translated)}</div>')


def evidence_panel_html(m, split: bool = False):
    """The evidence for one matrix cell, rendered beside the matrix.

    Deliberately leads with the indicator's own legal test and then the verbatim quote:
    that ordering lets a policy researcher judge the mapping themselves instead of
    taking the confidence number on trust. The number comes last, broken into the four
    signals that produced it.
    """
    if m is None:
        html_ = ('<div class="evp empty"><div class="nofind">Press a cell in the matrix to read '
                 'the law behind it — the exact quote, why it was mapped there, and how '
                 'confident the system is.</div></div>')
        return (html_, "") if split else html_

    ind = get_indicator(m.indicator_id)
    head = (f'<div class="evhead"><span class="evid">{matrix.num(m.indicator_id)}</span>'
            f'{seal_html(m.review_status.value)}</div>')

    if is_no_evidence(m):
        where = (f'<a class="evlink" href="{m.source_url}" target="_blank">'
                 f'{"Portal" if m.law_name == "Not assessed" else "Searched"} · {host(m.source_url)}</a>') if m.source_url else ""
        html_ = (f'<div class="evp empty">{head}'
                f'<h4>{no_evidence_text(m)[0]}</h4>'
                f'<div class="evcite">{m.economy.value} · Pillar {m.pillar}</div>'
                f'{legal_test_html(m.indicator_id)}'
                f'<div class="nofind">{no_evidence_text(m)[1]}</div>{where}</div>')
        return (html_, "") if split else html_

    if is_cited_absence(m):
        score = score_stamp_html(m.raw_score, mini=True) if m.raw_score is not None else ""
        quote_part = (
            f'<div class="evhead"><span class="evid">{matrix.num(m.indicator_id)}</span>'
            f'{absence_seal_html(m.review_status.value)}</div>'
            f'<h4>{ABSENCE_HEADING}</h4>'
            f'<div class="xname"><span{lang_attr(m.economy.value)}><b>{esc(m.law_name)}</b></span>'
            + (f' · {esc(m.law_name_translated)}' if m.law_name_translated else "") + '</div>'
            f'<div class="evcite">{esc(m.article_section)} · {esc(m.law_number or m.economy.value)}'
            f' · {host(m.source_url)}</div>'
            f'{legal_test_html(m.indicator_id)}'
            f'<blockquote{lang_attr(m.economy.value)}>{esc(m.verbatim_snippet)}</blockquote>'
            + translation_html(m))
        rest_part = (
            f'<p class="why"><b>What this rests on.</b> {esc(m.notes or "")}</p>'
            f'<p class="why"><b>Why this provision.</b> {esc(m.mapping_rationale)}</p>'
            f'<div style="margin-top:.7rem">{score}</div>'
            f'<a class="evlink" href="{m.source_url}" target="_blank">{m.source_url}</a>')
        if split:
            return (f'<div class="evp evtop">{quote_part}</div>',
                    f'<div class="evp evbot">{rest_part}</div>')
        return f'<div class="evp">{quote_part}{rest_part}</div>'

    cb = m.confidence.model_dump()
    bars = "".join(
        f'<div class="bd"><div class="lab">{SIGNAL_LABEL[k]}</div>'
        f'<div class="track"><i style="width:{int(float(cb[k]) * 100)}%"></i></div>'
        f'<div class="val">{float(cb[k]):.2f}</div></div>'
        for k in ("legal_match", "retrieval_score", "snippet_grounding", "scope_alignment")
        if k in cb)
    tone = vcolor(m.confidence_score)
    bars += (f'<div class="bd tot"><div class="lab">Confidence</div>'
             f'<div class="track"><i style="width:{int(m.confidence_score * 100)}%;'
             f'background:{tone}"></i></div>'
             f'<div class="val">{m.confidence_score:.2f}</div></div>')

    score = (score_stamp_html(m.raw_score, mini=True) + " ") if m.raw_score is not None else ""
    flag = (f'<div class="why" style="color:var(--flag)">Sector-flagged · {esc(m.scope_flag)} '
            f'— capped so a sector-specific rule is not auto-accepted.</div>'
            if m.scope_flag else "")
    quote_part = (
        f'{head}'
        f'<h4{lang_attr(m.economy.value)}>{esc(m.law_name)}</h4>'
        + (f'<div class="xname">{esc(m.law_name_translated)}</div>'
           if getattr(m, "law_name_translated", None) else "") +
        f'<div class="evcite">{esc(m.article_section)} · {esc(m.law_number or m.economy.value)}'
        f' · {host(m.source_url)}</div>'
        f'{legal_test_html(m.indicator_id)}'
        f'<blockquote{lang_attr(m.economy.value)}>{esc(m.verbatim_snippet)}</blockquote>'
        + translation_html(m))
    role = m.evidence_role_reason if getattr(m, "evidence_role", None) == "core" else None
    rest_part = (
        f'<p class="why"><b>Why this mapping.</b> {esc(m.mapping_rationale)}</p>'
        + (f'<p class="why"><b>Why it is core evidence.</b> {esc(role)}</p>' if role else "")
        + f'{flag}'
        f'<div class="bars">{bars}</div>'
        f'<div style="margin-top:.7rem">{score}</div>'
        f'<a class="evlink" href="{m.source_url}" target="_blank">{m.source_url}</a>')
    if split:
        # The "Check the quote" control goes between the two halves, directly under the quote
        # it checks — so the panel is drawn as two cards with the control between them.
        return f'<div class="evp evtop">{quote_part}</div>', f'<div class="evp evbot">{rest_part}</div>'
    return f'<div class="evp">{quote_part}{rest_part}</div>'
