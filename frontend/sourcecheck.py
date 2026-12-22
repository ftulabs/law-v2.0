""""Check the quote" — the law's own text beside a result, with the quote highlighted.

A result row claims that a provision says something. The researcher should be able to see that
claim against the law rather than take it on trust, so checking a row replaces the matrix with two
halves side by side:

    left   the result being judged (law, provision, the quote, its working translation kept
           visibly separate) and the decision: Accept / Reject, an optional reason, Save
    right  the ORIGINAL document (the published PDF page, or the stored web page) with the
           quoted passage marked in yellow; or, one switch away, the text extracted from it.
           The pane always names which of the two it is showing, and says plainly when the
           quote was not located

A SIBLING of the evidence panel, not an extension of it. The evidence panel is write-only
markdown in a one-third column, sized for a quote and a legal test; a statute is tens of
thousands of characters that need a scrollable pane wide enough to read, and a pane that can be
scrolled to the passage needs script, which markdown cannot run. So it is a small component
(`components/sourcecheck/index.html`, same hand-rolled handshake as the matrix), and the
decision controls are native Streamlit widgets so they stay keyboard-operable for free.

Where the text comes from, and what is said when it is only partial: backend/export/source_text.py.
How the quote is found, and the three states: frontend/quote_locator.py.
The original document, by file format: frontend/original.py.
"""
from __future__ import annotations

import base64
import html
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

from backend.export import source_text
from backend.storage import verdicts

from . import evidence, matrix, original, original_pdf, quote_locator, theme
from .findings import ABSENCE_HEADING, is_absence

_DIR = Path(__file__).resolve().parent / "components" / "sourcecheck"
_pane = components.declare_component("veritrade_sourcecheck", path=str(_DIR))

# The highlight. Yellow because that is what a researcher reaches for on paper — but yellow
# on white and yellow on deep slate are different problems, so each theme gets its own trio:
#   bg   the fill, under DARK ink in both themes (text inside the mark must keep 4.5:1)
#   ink  the text colour inside the mark
#   edge a 2px ring: pale yellow on white is ~1.2:1, which no one can find at a glance, so
#        the ring carries the 3:1 non-text contrast against the panel instead
# tests/test_sourcecheck.py measures all of these with the WCAG formula.
HIGHLIGHT = {
    "light": {"--hl-bg": "#fde047", "--hl-ink": "#1c1917", "--hl-edge": "#a16207"},
    "dark": {"--hl-bg": "#fde68a", "--hl-ink": "#0f172a", "--hl-edge": "#facc15"},
}
PANEL = {"light": "#ffffff", "dark": "#0f172a"}

_TOKEN_KEYS = ("--paper", "--paper-2", "--ink", "--ink-soft", "--ink-faint", "--rule",
               "--accent", "--accent-soft", "--good", "--warn", "--bad", "--panel",
               "--panel-2", "--shadow", "--ring")

CSS = """
  .qc-card{border:1px solid var(--rule);border-radius:14px;background:var(--panel);
    padding:1rem 1.1rem;box-shadow:var(--shadow);}
  .qc-card h4{font-size:1rem;line-height:1.35;margin:0 0 .15rem;font-weight:600;}
  .qc-card .qc-cite{font-family:var(--mono);font-size:.8rem;color:var(--ink-soft);}
  .qc-card .qc-xname{font-size:.8rem;color:var(--ink-soft);margin:.1rem 0 .1rem;}
  .qc-card blockquote{margin:.75rem 0 0;padding:.8rem .9rem;border-radius:10px;
    background:var(--panel-2);border:1px solid var(--rule);font-size:.87rem;line-height:1.62;
    color:var(--ink);white-space:pre-wrap;overflow-wrap:anywhere;opacity:1;
    max-height:16rem;overflow-y:auto;}
  /* An inherited blockquote rule renders at 0.6 opacity (measured in the browser); this one IS the quote being judged, so it
     keeps full contrast. A long quote scrolls inside its box instead of pushing the decision
     controls below the fold. */
  .qc-card .qc-lab{display:block;font-size:.82rem;
    color:var(--ink-soft);font-weight:600;margin:.8rem 0 .25rem;}
  /* Working translation: dashed and recessed, the same treatment as the evidence panel's,
     so it never reads as a second copy of the citation. */
  .qc-card .qc-xlat{padding:.65rem .9rem;border-radius:10px;background:var(--paper-2);
    border:1px dashed var(--rule);font-size:.83rem;line-height:1.6;color:var(--ink-soft);
    overflow-wrap:anywhere;}
  .qc-card .test b{display:block;}
  .qc-card .test{font-size:.92rem;line-height:1.6;color:var(--ink);}
  .qc-prior{margin:.7rem 0 0;padding:.55rem .8rem;border-radius:10px;font-size:.8rem;
    line-height:1.5;border:1px solid var(--rule);background:var(--paper-2);color:var(--ink-soft);}
  .qc-prior b{color:var(--ink);}
  .evp.evtop{margin-bottom:0;}
  .evp.evbot{box-shadow:var(--shadow);}
"""


# ─────────────────────────── contrast (WCAG 2.x) ───────────────────────────
def _lum(hex_colour: str) -> float:
    h = hex_colour.lstrip("#")
    out = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255
        out.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    r, g, b = out
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _tokens() -> dict[str, str]:
    dark = theme.is_dark()
    block = theme.DARK if dark else theme.LIGHT
    out: dict[str, str] = {}
    for part in block.replace("\n", "").split(";"):
        name, _, value = part.partition(":")
        name, value = name.strip(), value.strip()
        if name in _TOKEN_KEYS:
            out[name] = value
    out.update(HIGHLIGHT["dark" if dark else "light"])
    return out


# ─────────────────────────── what the check found, in words ───────────────────────────
def _lang(m) -> str:
    try:
        from backend.providers.ocr_languages import profile_for
        return profile_for(getattr(m.economy, "value", m.economy)).azure or ""
    except Exception:  # noqa: BLE001
        return ""


def _is_scanned(m) -> bool:
    return bool(getattr(getattr(m, "ocr", None), "used", False))


def describe(match: quote_locator.QuoteMatch, page: int | None, heading: str | None) -> tuple[str, str, str]:
    """(tone, title, detail) for the bar above the text. Plain words; no "span", no "anchor"."""
    where = ""
    if page:
        where += f" on page {page}"
    if heading:
        where += f", under {heading}"
    if match.status == "exact":
        return "found", "Matches the law", f"The quote appears word for word in the law's text{where}."
    if match.status == "normalised":
        return ("found", "Matches the law",
                f"The same words appear in the law{where}; only spacing or punctuation differs.")
    if match.status == "approximate":
        pct = min(99, int(match.score * 100))      # never "100%" for something not exact
        return ("approx", "Close match — not word for word",
                f"The quote does not appear exactly. The highlighted passage{where} is the closest "
                f"one: the two agree on about {pct}% of their characters. Read it before "
                f"you accept.")
    return ("missing", "Not found in the document",
            "The quoted text was not found in the stored document. It may have been altered, or "
            "taken from a different version of the law. Treat this result with care.")


def _clean_text(m, meta, raw: str) -> str:
    """The stored text as the splitter reads it: page headers and footers, the table of contents
    and the annexed amendment history taken out. "" when it cannot be made."""
    from backend.pipeline.extraction import source_view           # noqa: PLC0415 — heavy import
    from backend.schemas import DiscoveredDoc, DocFormat          # noqa: PLC0415
    doc = next((d for d in getattr(meta, "documents", None) or []
                if d.source_url == m.source_url), None)
    try:
        doc = doc or DiscoveredDoc(doc_id="check", economy=m.economy, title=m.law_name,
                                   source_url=m.source_url, portal="", fmt=DocFormat.TEXT)
        return source_view(doc, raw)
    except Exception:  # noqa: BLE001 — the raw text is always there to check against
        return ""


def _page_in_raw(passage: str, raw: str, pages) -> int | None:
    """The page a passage of the cleaned text starts on. The cleaned text has no page marks, so
    its opening words are looked up in the raw text. Said only when they occur there once."""
    for n in (len(passage), 120, 60, 30):
        hit = quote_locator.locate(passage[:n], raw)
        if hit.found and hit.occurrences == 1:
            return quote_locator.page_at(pages, hit.start)
    return None


def _find(m, meta, src) -> tuple[str, quote_locator.QuoteMatch, int | None, bool]:
    """(text to show, where the quote is in it, page, was the text cleaned).

    A quote that runs over a page break is unbroken in the cleaned text and interrupted by the
    running header in the raw one, so the cleaned text is searched first. The raw text is used
    when it holds the quote and the cleaned one does not, or when cleaning is not possible.
    Neither changes a word of the law, so a quote whose words differ stays "not word for word".
    """
    raw, pages = quote_locator.prepare_text(src.text or "")
    clean = _clean_text(m, meta, src.text) if src.text and src.origin != "passage" else ""
    if clean.strip():
        match = quote_locator.locate(m.verbatim_snippet, clean)
        if match.found:
            at = clean[match.start:match.end]
            return clean, match, _page_in_raw(at, raw, pages), clean.strip() != raw.strip()
    in_raw = quote_locator.locate(m.verbatim_snippet, raw)
    if clean.strip() and not in_raw.found and match.start is not None and match.score >= in_raw.score:
        at = clean[match.start:match.end]
        return clean, match, _page_in_raw(at, raw, pages), clean.strip() != raw.strip()
    return raw, in_raw, quote_locator.page_at(pages, in_raw.start), False


def check_view(m, meta=None, whole: bool = False) -> dict:
    """Everything the pane draws for row `m`: located quote, segments, words, notes."""
    src = source_text.load_for_row(m, meta)
    text, match, page, cleaned = _find(m, meta, src)
    # The heading is looked up only when the quote itself was found. For a closest-passage
    # match it would be the row's OWN label found somewhere above an unrelated passage — the
    # demo showed "under 第十五条" over article 40.
    head = quote_locator.heading_before(text, match.start, m.article_section) if match.found else None
    seg = quote_locator.segments(text, match, head, window=None if whole else 25000)
    tone, title, detail = describe(match, page, m.article_section if head else None)

    notes = []
    if src.origin == "passage":
        notes.append({"lead": "Only a short passage was kept.",
                      "text": "The full text of this law is not stored on this computer, so the "
                              "check covers the provision and a few lines either side of it, not "
                              "the whole law."})
    if _is_scanned(m):
        notes.append({"lead": "Scanned document.",
                      "text": "This text was read from page images by OCR and can contain "
                              "recognition errors, so a small difference from the quote may come "
                              "from the scan rather than the law."})
    return {
        "match": match, "source": src, "page": page, "cleaned": cleaned, "has_heading": head is not None,
        "tone": tone, "title": title, "detail": detail, "notes": notes,
        "segments": seg["segments"], "cut_before": seg["cut_before"],
        "cut_after": seg["cut_after"], "length": seg["length"],
    }


@st.cache_data(show_spinner=False, max_entries=48)
def _cached_view(mapping_id: str, run_id: str, whole: bool, _m, _meta) -> dict:
    v = check_view(_m, _meta, whole)
    v["match"] = v["match"].__dict__
    v["source"] = {"origin": v["source"].origin, "key": v["source"].key,
                   "engine": v["source"].engine}
    return v


# Kept ten minutes, so a file that failed to open on a busy machine is tried again.
@st.cache_data(show_spinner=False, max_entries=12, ttl=600)
def _cached_original(mapping_id: str, run_id: str, page: int | None, _m) -> dict:
    return original.load(_m, page)


@st.cache_data(show_spinner=False, max_entries=24)
def _page_url(path: str, page: int) -> str:
    return "data:image/webp;base64," + base64.b64encode(original_pdf.page_image(path, page)).decode()


# ─────────────────────────── the section ───────────────────────────
def _esc(s) -> str:
    return html.escape(str(s or ""), quote=True)


_ORIGIN_WORDS = {
    "saved": "the copy of the law's text saved with the results",
    "extraction_cache": "the law's text as read during the analysis (working cache on this computer)",
    "run_document": "the law's text as it arrived from the portal during the analysis",
    "passage": "only the passage around the provision, kept with the result",
}

VERDICT_WORDS = {"accept": "Accepted", "reject": "Rejected"}


def prior_html(prior: dict, current_run: str | None = None) -> str:
    when = (prior.get("decided_at") or "")[:16].replace("T", " ")
    who = prior.get("reviewer_name") or prior.get("reviewer_id") or "a reviewer"
    reason = f" — “{_esc(prior['reason'])}”" if prior.get("reason") else ""
    earlier = (" This decision was made on an earlier analysis of the same text."
               if current_run and prior.get("run_id") and prior["run_id"] != current_run else "")
    return (f'<div class="qc-prior"><b>{VERDICT_WORDS.get(prior["verdict"], prior["verdict"])}</b>'
            f' by {_esc(who)} on {_esc(when)} UTC{reason}.{earlier}</div>')


def quote_card_html(m) -> str:
    lang = _lang(m)
    lang_attr = f' lang="{lang}"' if lang else ""
    xname = (f'<div class="qc-xname">{_esc(m.law_name_translated)}</div>'
             if getattr(m, "law_name_translated", None) else "")
    xlat = ""
    if getattr(m, "snippet_translated", None):
        target = getattr(m, "translation_target", None) or "English"
        xlat = (f'<span class="qc-lab">Working {_esc(target)} translation · machine-made, '
                f'not the citation</span><div class="qc-xlat">{_esc(m.snippet_translated)}</div>')
    return (f'<div class="qc-card"><h4{lang_attr}>{_esc(m.law_name)}</h4>{xname}'
            f'<div class="qc-cite">{_esc(m.article_section)} · indicator '
            f'{matrix.num(m.indicator_id)}</div>'
            + (f'<div class="qc-cite"><b>{ABSENCE_HEADING}</b></div>' if is_absence(m) else "") +
            f'<span class="qc-lab">The quote in this result</span>'
            f'<blockquote{lang_attr} tabindex="0">{_esc(m.verbatim_snippet)}</blockquote>{xlat}'
            + f'<span class="qc-lab">What the quote has to show</span>'
            + evidence.legal_test_html(m.indicator_id) + '</div>')


ORIGINAL, EXTRACTED = "Original document", "Extracted text"


def _switch(m, run_id: str, orig: dict) -> str:
    """Which of the two the pane shows. The original whenever there is one."""
    if orig["kind"] is None:
        return EXTRACTED
    # A web page without the quote in it is more likely the wrong part of the site than the law,
    # so it is offered but not opened first. A PDF page is worth reading even unmarked.
    first = 0 if orig["kind"] == "pdf" or orig["status"] != "not_found" else 1
    return st.radio("Show", [ORIGINAL, EXTRACTED], index=first, horizontal=True,
                    key=f"qc_show_{run_id}_{m.mapping_id}",
                    help="The original is the file as published. The extracted text is what the "
                         "system read out of it.")


def _text_pane(m, run_id: str, view: dict, whole: bool, whole_key: str, orig: dict) -> None:
    match = view["match"]
    notes = list(view["notes"])
    if orig["kind"] is None:
        notes.insert(0, {"lead": "", "text": orig["why"]})
    _pane(
        mode="text", showing=EXTRACTED,
        tone=view["tone"], title=view["title"], detail=view["detail"], notes=notes,
        segments=view["segments"], has_mark=match["start"] is not None,
        approx=match["status"] == "approximate",
        cut_before=view["cut_before"], cut_after=view["cut_after"],
        cut_before_text="Earlier text of the law is not shown here — "
                        "turn on “Show the whole law” below to read it.",
        cut_after_text="The rest of the law is not shown here — "
                       "turn on “Show the whole law” below to read it.",
        lang=_lang(m), height=520, open_id=f"{m.mapping_id}:{whole}",
        tokens=_tokens(), key=f"qc_pane_{run_id}", default=None)
    if view["cut_before"] or view["cut_after"]:
        st.toggle("Show the whole law", key=whole_key,
                  help="The pane opens on the part of the law around the quote. "
                       "Turn this on to load the complete text (slower for long laws).")


def _turn(key: str, page: int) -> None:
    st.session_state[key] = page


def _original_pane(m, run_id: str, orig: dict, view: dict) -> None:
    """The published page, marked. Rectangles come only from `orig`, never from the text view."""
    common = dict(showing=ORIGINAL, tone=orig["tone"], title=orig["title"], detail=orig["detail"],
                  notes=[orig["note"]] if orig["note"] else [], lang=_lang(m), tokens=_tokens(),
                  approx=orig["status"] == "approximate", key=f"qc_orig_{run_id}", default=None)
    if orig["kind"] == "html":
        _pane(mode="page", html=orig["html"], has_mark=orig["status"] != "not_found", height=560,
              open_id=f"{m.mapping_id}:page", **common)
    else:
        page_key = f"qc_page_{run_id}_{m.mapping_id}"
        page = min(max(1, st.session_state.get(page_key, orig["open"])), orig["pages"])
        try:
            image = _page_url(orig["path"], page)
        except Exception as e:  # noqa: BLE001
            st.warning(f"Page {page} could not be drawn ({type(e).__name__}). "
                       f"Choose “{EXTRACTED}” above to read the text instead.")
            return
        rects = orig["marks"].get(page, [])
        said = ("with the quoted passage marked" if rects and orig["status"] != "approximate" else
                "with the closest passage marked" if rects else "with nothing marked")
        _pane(mode="image", image=image, rects=rects, has_mark=bool(rects), height=620,
              alt=f"Page {page} of the published PDF, {said}",
              open_id=f"{m.mapping_id}:p{page}", **common)
        c = st.columns([1, 1.1, 1], vertical_alignment="center")
        c[0].button("Previous page", icon=":material/chevron_left:", key=f"{page_key}_prev",
                    disabled=page <= 1, on_click=_turn, args=(page_key, page - 1), width="stretch")
        c[1].markdown(f'<p class="vt-small" style="text-align:center;margin:0">Page {page} of '
                      f'{orig["pages"]}{"" if rects else "<br>Nothing marked here"}</p>',
                      unsafe_allow_html=True)
        c[2].button("Next page", icon=":material/chevron_right:", icon_position="right",
                    key=f"{page_key}_next", disabled=page >= orig["pages"], on_click=_turn,
                    args=(page_key, page + 1), width="stretch")
        if orig["marks"] and page not in orig["marks"]:
            st.button("Back to the page with the quote", key=f"{page_key}_back", on_click=_turn,
                      args=(page_key, orig["open"]))
    if orig["status"] == "not_found":
        st.markdown(beside_html(view, _lang(m)), unsafe_allow_html=True)


def beside_html(view: dict, lang: str = "") -> str:
    """The same place in the extracted text, shown under an original that could not be marked."""
    seg = view["segments"]
    at = next((i for i, s in enumerate(seg) if s["k"] == "m"), None)
    if at is None:
        return (f'<div class="qc-card"><span class="qc-lab">{EXTRACTED}</span>'
                f'{_esc(view["title"])}. {_esc(view["detail"])}</div>')
    before = "".join(s["t"] for s in seg[:at])[-300:]
    after = "".join(s["t"] for s in seg[at + 1:])[:300]
    attr = f' lang="{lang}"' if lang else ""
    return (f'<div class="qc-card"><span class="qc-lab">{EXTRACTED}: {_esc(view["title"].lower())}'
            f'</span><blockquote{attr} tabindex="0">{_esc(before)}<mark class="qc-mark">'
            f'{_esc(seg[at]["t"])}</mark>{_esc(after)}</blockquote></div>')


def section(m, meta, user, run_id: str, *, after_save=None,
            save_label: str = "Save decision") -> None:
    """Draw the check for row `m`: the result and the decision on the left, the law on the right.

    `after_save` is called once a decision is stored; the results screen uses it to open the
    next row. Nothing is called when the decision could not be saved."""
    hl = HIGHLIGHT["dark" if theme.is_dark() else "light"]
    theme.inject_style(CSS + f"  .qc-mark{{background:{hl['--hl-bg']};color:{hl['--hl-ink']};"
                             f"box-shadow:0 0 0 2px {hl['--hl-edge']};border-radius:3px;}}\n")
    left, right = st.columns([1, 1.55], gap="medium")

    whole_key = f"qc_whole_{run_id}_{m.mapping_id}"
    whole = bool(st.session_state.get(whole_key, False))
    try:
        view = _cached_view(m.mapping_id, run_id, whole, m, meta)
    except Exception as e:  # noqa: BLE001 — a failed check must never take the results down
        st.warning(f"The law's text could not be opened for this result ({type(e).__name__}).")
        return
    match = view["match"]

    with right:
        with st.spinner("Opening the original document"):
            orig = _cached_original(m.mapping_id, run_id, view["page"], m)
        showing = _switch(m, run_id, orig)
        if showing == ORIGINAL:
            _original_pane(m, run_id, orig, view)
        else:
            _text_pane(m, run_id, view, whole, whole_key, orig)
        link = original.official_link(m, orig.get("open"))
        if link:
            st.link_button("Open on the official site", link[0], icon=":material/open_in_new:",
                           help=link[1])
        with st.expander("About this document"):
            src = view["source"]
            kind = ("scanned document, text read by OCR" if _is_scanned(m) else
                    "PDF with a text layer" if (m.source_pdf_path or "").lower().endswith(".pdf")
                    else "web page")
            rows = [
                ("Official source", f'<a href="{_esc(m.source_url)}" target="_blank" '
                                    f'rel="noopener">{_esc(m.source_url)}</a>'),
                ("Document", _esc(kind)),
                ("Text shown", _esc(_ORIGIN_WORDS.get(src["origin"], src["origin"]))),
                ("Length", f'{view["length"]:,} characters'),
            ]
            if view["cleaned"]:
                rows.append(("Hidden here", "page headers and footers, and any table of contents "
                                            "or amendment history. The law's own words are "
                                            "unchanged"))
            if view["page"]:
                rows.append(("Page", str(view["page"])))
            if match["status"] == "approximate":
                rows.append(("Closeness", f'about {min(99, int(match["score"] * 100))}% of characters agree'))
            if match["occurrences"] and match["occurrences"] > 1:
                rows.append(("Note", f'the quote occurs {match["occurrences"]} times; the first '
                                     f'is highlighted'))
            if src.get("key"):
                rows.append(("Text reference", f'<code>{_esc(src["key"])}</code>'))
            st.markdown("<br>".join(f"<b>{k}</b> · {v}" for k, v in rows),
                        unsafe_allow_html=True)

    with left:
        st.markdown(quote_card_html(m), unsafe_allow_html=True)
        try:
            prior = verdicts.latest_for(m)
        except Exception:  # noqa: BLE001
            prior = None
        if prior:
            st.markdown(prior_html(prior, run_id), unsafe_allow_html=True)

        absent = is_absence(m)
        with st.form(key=f"qc_form_{run_id}_{m.mapping_id}", border=False):
            choice = st.radio(
                "Your decision", list(verdicts.VERDICTS), index=None,
                format_func=lambda v: {"accept": "Accept — the quote matches the law",
                                       "reject": "Reject — it does not"}[v],
                captions=(["It is in the law, and it shows the measure is not imposed.",
                           "It is missing or altered, or it does not show that."] if absent else
                          ["It is in the law, and it meets the indicator's legal test.",
                           "It is missing or altered, or it does not meet the test."]),
                key=f"qc_choice_{run_id}_{m.mapping_id}")
            reason = st.text_input("Reason (optional)", max_chars=verdicts.REASON_MAX,
                                   placeholder="For example: the quote is from the 2018 version",
                                   key=f"qc_reason_{run_id}_{m.mapping_id}")
            saved = st.form_submit_button(save_label, type="primary", width="stretch")
        if saved:
            if choice is None:
                st.error("Choose Accept or Reject, then press the button again.")
            else:
                try:
                    verdicts.record(m, choice, reason=reason,
                                    reviewer_id=getattr(user, "user_id", "") or "",
                                    reviewer_name=getattr(user, "display_name", "") or
                                    getattr(user, "name", "") or "",
                                    match_status=match["status"])
                except Exception as e:  # noqa: BLE001
                    st.error(f"The decision could not be saved ({type(e).__name__}). "
                             f"Nothing was changed; please try again.")
                else:
                    st.toast(f"Saved: {VERDICT_WORDS[choice].lower()}.")
                    if after_save:
                        after_save()
