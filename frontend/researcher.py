"""The researcher's arrival: a globe, one question at a time, then the result.

Signing in used to open the last result at once: filters, matrix, evidence and legend, for a
country nobody had chosen. Now the first screen asks for a country, then a topic, says what is
stored for that pair, and only then offers to open it. Someone coming back can skip all of it
with "Continue where you stopped".
"""
from __future__ import annotations

import html as _html

import streamlit as st

from backend.auth import ADMIN, RESEARCHER
from backend.rdtii.codes import pillar_of
from backend.rdtii.indicators import get_indicators
from backend.rdtii.indicators_wide import PILLAR_NAMES
from backend.schemas import ECONOMY_UN_NAME
from backend.storage import db, verdicts

#: Tabs of a result per role. A researcher reads, checks and downloads; what exposes the
#: pipeline's internals belongs to the administrator.
REFERENCE_TAB = "Extended reference"
TABS = {ADMIN: ("Matrix", REFERENCE_TAB, "Needs review", "Details", "Download"),
        RESEARCHER: ("Matrix", REFERENCE_TAB, "Download")}


def surface(role: str) -> dict:
    """What a role may see and do. The screens read this; the tests assert on it."""
    admin = role == ADMIN
    return {"tabs": TABS[ADMIN if admin else RESEARCHER], "can_run": admin}


def econ_label(code: str) -> str:
    return ECONOMY_UN_NAME.get(code, code)


def _parsed(ts: str | None):
    from datetime import datetime                                     # noqa: PLC0415
    try:
        return datetime.fromisoformat((ts or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def when_text(ts: str | None) -> str:
    """'18 Dec 2026, 14:02 UTC' from an ISO timestamp; the raw text if it will not parse."""
    if not ts:
        return "an unknown date"
    d = _parsed(ts)
    return d.strftime("%d %b %Y, %H:%M") + " UTC" if d else ts[:16].replace("T", " ")


def day_text(ts: str | None) -> str:
    d = _parsed(ts)
    return d.strftime("%d %b %Y") if d else when_text(ts)


def empty_state_html(economy: str, pillar: int) -> str:
    return ('<div class="vt-empty" role="status">'
            '<b role="heading" aria-level="2">'
            'No analysis has been run for this country and topic yet</b>'
            f'<p>Nothing is stored for {_html.escape(econ_label(economy))} on topic {pillar}, '
            f'{_html.escape(PILLAR_NAMES.get(pillar, ""))}. Ask your administrator to run it. '
            'The result will appear here as soon as it finishes.</p></div>')


def last_place(user_id: str) -> tuple[str, int] | None:
    """The country and topic of this person's most recent decision."""
    try:
        mine = verdicts.list_verdicts(reviewer_id=user_id, latest_only=False)
        r = max(mine, key=lambda r: r.get("decided_at") or "", default=None)
        return (r["economy"], pillar_of(r["indicator_id"])) if r else None
    except Exception:  # noqa: BLE001 - a shortcut must never block the way in
        return None


def _open(economy: str, pillar: int) -> None:
    from . import nav                                                 # noqa: PLC0415
    st.session_state.update(economy=economy, pillar=pillar)
    st.session_state.pop("check", None)
    nav.go("results")


def _topic_note(s) -> str:
    if not s.exists:
        return "Not run yet"
    return (f"Finished {day_text(s.run['finished_at'])}, "
            + ("incomplete, " if s.incomplete else "")
            + (f"{s.to_check} rows to check" if s.to_check else "nothing left to check"))


def render(user) -> None:
    from . import accounts, geo, home, shell, stored                  # noqa: PLC0415
    ss = st.session_state
    accounts.first_admin_offer(user)
    left, right = st.columns([1.35, 1], gap="large")
    with left:
        picked = geo.country_picker(selected=ss.get("economy"), key="geo_arrive", height=500,
                                    ready=stored.countries())
        if picked and picked != ss.get("economy"):
            ss["economy"] = picked
            ss.pop("pillar", None)
            st.rerun()
    with right:
        economy = ss.get("economy")
        if not economy:
            st.markdown('<div class="vt-title" role="heading" aria-level="1">Start with a country'
                        '</div>', unsafe_allow_html=True)
            shell.lead("Press one on the globe, or its name below it. Next you choose a topic, "
                       "then the latest result opens.")
            place = last_place(user.user_id)
            if place and stored.status(*place).exists:
                shell.heading("Continue where you stopped")
                s = stored.status(*place)
                st.markdown(f'<p class="vt-small">{econ_label(place[0])}, '
                            f'{home.topic_label(place[1])}. {s.checked} of {s.checked + s.to_check} '
                            f'rows checked.</p>', unsafe_allow_html=True)
                if st.button("Continue", key="r_continue", type="primary"):
                    _open(*place)
            return

        st.markdown(f'<div class="vt-title" role="heading" aria-level="1">{econ_label(economy)}</div>',
                    unsafe_allow_html=True)
        found = {p: stored.status(economy, p) for p in PILLAR_NAMES}
        topics = [p for p in PILLAR_NAMES if p in home.MEASURED_PILLARS or found[p].exists]
        with st.container(key="cards_col_topic"):
            pillar = st.radio(
                "Topic", topics, format_func=home.topic_label, key=f"r_topic_{economy}",
                index=topics.index(ss["pillar"]) if ss.get("pillar") in topics else None,
                captions=[_topic_note(found[p]) for p in topics])
        rest = len(PILLAR_NAMES) - len(topics)
        if rest:
            st.caption(f"The other {rest} topics have no result for this country yet.")
        if not pillar:
            return
        ss["pillar"] = pillar
        s = found[pillar]
        if not s.exists:
            st.markdown(empty_state_html(economy, pillar), unsafe_allow_html=True)
            return
        shell.heading("Latest result")
        if s.incomplete:
            shell.reach_notice(db.reach_of(s.run), admin=False)
        st.markdown(f'<dl class="vt-kv"><dt>Finished</dt><dd>{when_text(s.run["finished_at"])}</dd>'
                    f'<dt>Indicators with evidence</dt><dd>{s.covered} of '
                    f'{len(get_indicators(pillar))}</dd>'
                    f'<dt>Rows to check</dt><dd>{s.to_check}</dd></dl>', unsafe_allow_html=True)
        if st.button("Open the result", type="primary", key="r_open", width="stretch"):
            _open(economy, pillar)
