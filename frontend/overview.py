"""The administrator's first screen: what is stored, what is waiting, what went wrong.

It answers three questions in the order they are asked. Which countries have a result? How many
rows still need a person? Did anything fail? Every figure that can be acted on is a button that
opens the place where you act on it.
"""
from __future__ import annotations

from html import escape

import streamlit as st

from backend import run_reach
from backend.schemas import Economy
from backend.storage import db, verdicts

from . import decisions, home, nav, runner, shell, stored, theme
from .researcher import day_text, econ_label, when_text

CSS = """
  .ov-facts{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));border:1px solid var(--rule);
    border-radius:12px;background:var(--panel);overflow:hidden;margin:.2rem 0 .6rem;}
  .ov-facts div{padding:.9rem 1.1rem;border-left:1px solid var(--rule);}
  .ov-facts div:first-child{border-left:0;}
  .ov-facts b{display:block;font-size:1.35rem;line-height:1.25;color:var(--ink);
    font-variant-numeric:tabular-nums;}
  .ov-facts span{font-size:.88rem;color:var(--ink-soft);}
  @media(max-width:900px){.ov-facts{grid-template-columns:1fr 1fr;}
    .ov-facts div:nth-child(3){border-left:0;}}
  .st-key-ov_table [data-testid="stVerticalBlock"]{gap:0;}
  .st-key-ov_table{gap:0 !important;}
  .st-key-ov_table [data-testid="stHorizontalBlock"]{border-bottom:1px solid var(--rule);
    align-items:center;padding:.1rem 0;}
  .st-key-ov_table .stButton button:not([kind="primary"]){justify-content:flex-start;text-align:left;border-color:transparent !important;
    background:transparent !important;font-weight:400 !important;padding-left:.5rem;width:100%;}
  .st-key-ov_table .stButton button > div,.st-key-ov_table .stButton button p{justify-content:flex-start;text-align:left;}
  .st-key-ov_table .stButton button:not([kind="primary"]):hover{border-color:var(--accent) !important;}
  .st-key-ov_table p.ec{margin:0;font-weight:600;}
  .st-key-ov_table p.hd{margin:0;padding:.3rem .5rem;font-size:.88rem;color:var(--ink-soft);}
  .st-key-ov_table p.hd.first{padding-left:0;}
"""


def summary(statuses: dict) -> dict:
    """The four facts, from {(economy, topic): Status}."""
    have = [s for s in statuses.values() if s.exists]
    return {"last": max((s.run["finished_at"] for s in have), default=None),
            "countries": len({e for (e, _), s in statuses.items() if s.exists}),
            "to_check": sum(s.to_check for s in have)}


def unfinished(runs: list[dict], active_since: str | None = None) -> list[dict]:
    """Runs that started and never finished, newest first. One that is going right now is not a
    failure, so anything started since the active job began is left out."""
    return [r for r in runs if not r["finished_at"]
            and not (active_since and (r["started_at"] or "") >= active_since)]


def no_result(runs: list[dict]) -> list[dict]:
    """Runs that ended but read no law, or too little of it. A country with a newer complete run
    has been dealt with, so its older failures are left out."""
    out, fine = [], set()
    for r in runs:                                    # newest first
        if r["finished_at"]:
            for p in stored.pillars_of(r):
                if run_reach.can_say_absent(db.reach_of(r)):
                    fine.add((r["economy"], p))
                elif (r["economy"], p) not in fine and r not in out:
                    out.append(r)
    return out


def _cell(col, economy: str, pillar: int, s) -> None:
    label = "Not run yet"
    if s.exists:
        label = f"{day_text(s.run['finished_at'])}, " + (f"{s.to_check} to check" if s.to_check
                                                        else "none to check")
        label += ", incomplete" if s.incomplete else ""
    if col.button(label, key=f"ov_{economy}_{pillar}", width="stretch"):
        st.session_state.update(economy=economy, pillar=pillar)
        if s.exists:
            st.session_state["run_id"] = s.run["run_id"]
            nav.go("results")
        nav.go("run")


def render(user) -> None:
    theme.inject_style(CSS)
    economies = sorted((e.value for e in Economy), key=econ_label)
    topics = home.MEASURED_PILLARS
    statuses = {(e, p): stored.status(e, p) for e in economies for p in topics}
    facts = summary(statuses)
    try:
        rejected = verdicts.list_verdicts(verdict="reject", latest_only=True)
    except Exception:  # noqa: BLE001
        rejected = []

    if not facts["countries"]:
        st.markdown('<div class="vt-empty"><b>Nothing has been analysed yet</b><p>Choose a country '
                    'and a topic, and the result will appear here and for every researcher.</p>'
                    '</div>', unsafe_allow_html=True)
    else:
        cells = [(day_text(facts["last"]), "last analysis"),
                 (f"{facts['countries']} of {len(economies)}", "countries with a result"),
                 (f"{facts['to_check']:,}", "rows waiting for a check"),
                 (f"{len(rejected):,}", "rows rejected by reviewers")]
        st.markdown('<div class="ov-facts">' + "".join(f"<div><b>{v}</b><span>{k}</span></div>"
                                                       for v, k in cells) + "</div>",
                    unsafe_allow_html=True)
    if st.button("Run an analysis", type="primary", key="ov_run"):
        nav.go("run")

    left, right = st.columns([1.7, 1], gap="large")
    with left:
        shell.heading("Latest result for each country")
        with st.container(key="ov_table"):
            widths = [1, 1.3, 1.3]
            for i, (col, text) in enumerate(zip(st.columns(widths), ["Country"] + [
                    home.topic_label(p) for p in topics])):
                col.markdown(f'<p class="hd{" first" if not i else ""}">{text}</p>',
                             unsafe_allow_html=True)
            for e in economies:
                row = st.columns(widths)
                row[0].markdown(f'<p class="ec">{econ_label(e)}</p>', unsafe_allow_html=True)
                for col, p in zip(row[1:], topics):
                    _cell(col, e, p, statuses[(e, p)])
    with right:
        job = runner.running(user.user_id)
        recent = db.list_runs(limit=100)
        failed = unfinished(recent, job.started if job else None)[:5]
        cut_short = no_result(recent)[:5]
        shell.heading("Did not finish")
        for r in cut_short:
            st.markdown(f'<p class="vt-small"><b>{econ_label(r["economy"])}</b>, topic '
                        f'{", ".join(map(str, stored.pillars_of(r)))}, {when_text(r["finished_at"])}. '
                        f'{escape(db.reach_of(r).reason)}</p>', unsafe_allow_html=True)
        if failed or cut_short:
            for r in failed:
                st.markdown(f'<p class="vt-small"><b>{econ_label(r["economy"])}</b>, topic '
                            f'{", ".join(map(str, stored.pillars_of(r)))}, started '
                            f'{when_text(r["started_at"])}</p>', unsafe_allow_html=True)
        else:
            st.markdown('<p class="vt-small">Every analysis finished.</p>', unsafe_allow_html=True)
        shell.heading("Rejected by reviewers")
        if rejected:
            theme.inject_style(decisions.CSS)
            for r in rejected[:3]:
                st.markdown(decisions.rejection_html(r, quote=False), unsafe_allow_html=True)
            if st.button("Read all decisions", key="ov_decisions"):
                nav.go("decisions")
        else:
            st.markdown('<p class="vt-small">No row has been rejected.</p>', unsafe_allow_html=True)

    with st.expander("How far each country has been taken"):
        home.coverage_screen()
