"""The researcher's way in: Country → Topic → the latest stored result.

A researcher does not run anything. They pick a country and a topic and see whatever an
administrator last ran for that pair — immediately, with no publish step and no waiting. The
results themselves are drawn by the SAME code the administrator's Results screen uses
(`frontend/app.py`: the coverage matrix, the evidence panel, "Check the quote"); this module
only supplies the two choices above them, the line saying how recent the answer is, and the
plain empty state when there is no answer yet.

What a researcher is shown is decided in one place, `surface(role)`, so the rule is testable
without a browser and app.py cannot drift into showing a run control by accident.
"""
from __future__ import annotations

import html as _html

import streamlit as st

from backend.auth import ADMIN, RESEARCHER
from backend.rdtii.indicators_wide import PILLAR_NAMES
from backend.schemas import ECONOMY_UN_NAME, Economy

from . import theme

#: Result tabs per role. A researcher reads and decides; everything that runs, tunes an engine,
#: or exposes the pipeline's internals (review queue for the run's own status, the per-row
#: scoring trace, engine cards) belongs to the administrator.
TABS = {
    ADMIN: ("Results", "Needs review", "Details", "Download", "Engines"),
    RESEARCHER: ("Results", "Download"),
}


def surface(role: str) -> dict:
    """What a role may see and do. The app reads this; the tests assert on it."""
    admin = role == ADMIN
    return {
        "tabs": TABS[ADMIN if admin else RESEARCHER],
        "can_run": admin,                 # start an analysis (enforced server-side too)
        "home_screens": admin,            # Run / Live test / Engines / Coverage / decisions
        "engines": admin,                 # engine, model, OCR, key choices
        "run_log": admin,                 # the technical log and run view
        "cost": admin,                    # model calls, tokens, dollars
        "past_runs": admin,               # pick any past run; a researcher sees the latest only
        "ocr_panel": admin,               # text-extraction engine detail
    }


CSS = """
  .rs-head{font-size:.68rem;font-weight:700;letter-spacing:.09em;text-transform:uppercase;
    color:var(--ink-faint);margin:.6rem 0 .35rem;}
  .rs-when{font-size:.9rem;color:var(--ink-soft);margin:.1rem 0 .6rem;line-height:1.5;}
  .rs-when b{color:var(--ink);font-weight:600;}
  .rs-empty{border:1px solid var(--rule);border-radius:14px;background:var(--panel);
    padding:1.4rem 1.6rem;margin:1rem 0 .5rem;max-width:72ch;}
  .rs-empty .ttl{margin:0 0 .35rem;font-size:1.15rem;font-weight:600;color:var(--ink);}
  .rs-empty p{margin:.2rem 0;color:var(--ink-soft);font-size:.95rem;line-height:1.6;}
"""

_ECON_CODES = [e.value for e in Economy]


def _econ_label(code: str) -> str:
    return ECONOMY_UN_NAME.get(code, code)


def _pillar_label(p: int) -> str:
    return f"{p} · {PILLAR_NAMES.get(p, f'Pillar {p}')}"


def when_text(ts: str | None) -> str:
    """'18 Dec 2026, 14:02 UTC' from an ISO timestamp; the raw text if it will not parse."""
    if not ts:
        return "an unknown date"
    from datetime import datetime
    try:
        d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return d.strftime("%d %b %Y, %H:%M") + " UTC"
    except ValueError:
        return ts[:16].replace("T", " ")


def picker(economy: str, pillar: int) -> tuple[str, int]:
    """Country and Topic, side by side. Returns the choice; the caller commits it."""
    theme.inject_style(CSS)
    st.markdown('<div class="rs-head">Choose what to read</div>', unsafe_allow_html=True)
    c1, c2 = st.columns(2, gap="medium")
    codes = sorted(_ECON_CODES, key=_econ_label)
    with c1:
        econ = st.selectbox("Country", codes, index=codes.index(economy) if economy in codes else 0,
                            format_func=_econ_label, key="r_economy")
    with c2:
        pillars = list(range(1, 13))
        pil = st.selectbox("Topic", pillars,
                           index=pillars.index(pillar) if pillar in pillars else 5,
                           format_func=_pillar_label, key="r_pillar",
                           help="The RDTII pillar. 6 (cross-border data) and 7 (data "
                                "protection) are the two this tool is measured on.")
    return econ, int(pil)


def latest_line_html(run: dict) -> str:
    return (f'<div class="rs-when">Showing the latest analysis, finished '
            f'<b>{_html.escape(when_text(run.get("finished_at")))}</b>. '
            f'When your administrator runs it again, the newer result appears here.</div>')


def empty_state_html(economy: str, pillar: int) -> str:
    return ('<div class="rs-empty" role="status">'
            # role=heading rather than <h3>: Streamlit bolts a permalink icon onto markdown
            # headings, which here read as a stray control.
            '<p class="ttl" role="heading" aria-level="2">'
            'No analysis has been run for this country and topic yet</p>'
            f'<p>Nothing is stored for <b>{_html.escape(_econ_label(economy))}</b> on '
            f'<b>{_html.escape(_pillar_label(pillar))}</b>. Ask your administrator to run it; '
            'the result will appear here as soon as it finishes.</p>'
            '<p>You can choose another country or topic above.</p></div>')
