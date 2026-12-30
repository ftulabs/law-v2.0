"""Run an analysis: country on the globe, topic beside it, one button.

Everything a run needs has a sensible default, so the screen asks for two things and offers the
rest under "Options". While a run is going the same screen shows its five stages; it runs in the
background (`runner.py`), so leaving the screen does not stop it.
"""
from __future__ import annotations

import streamlit as st

from backend import auth
from backend.config import settings
from backend.rdtii.codes import to_rdtii_code
from backend.rdtii.indicators import get_indicator, get_indicators
from backend.rdtii.indicators_wide import PILLAR_NAMES
from backend.schemas import ECONOMY_UN_NAME

from . import enginebench, geo, nav, runner, runview, shell, stored, theme

#: Topics whose indicator definitions were tuned and scored against the panel's answer key. The
#: other ten are coded from the Methodology and have never been scored; the screen says so.
MEASURED_PILLARS = (6, 7)

PILLAR_SHORT = {
    1: "Tariffs & trade defence", 2: "Public procurement", 3: "Foreign investment",
    4: "Intellectual property", 5: "Telecom & competition", 6: "Cross-border data",
    7: "Data protection", 8: "Intermediary liability", 9: "Content access",
    10: "Non-technical NTMs", 11: "Standards", 12: "Online sales",
}

LEVEL_WORD = {"measured": "measured end to end", "extracted": "provisions extracted",
              "reachable": "portal answers", "declared": "declared only"}


def topic_label(pillar: int) -> str:
    return f"{pillar}. {PILLAR_SHORT.get(pillar, PILLAR_NAMES.get(pillar, 'Pillar'))}"


def translate_needed(economy: str) -> bool:
    """Whether a run on this economy would produce any translation at all.

    Asks the translator itself rather than keeping a second list of English-speaking
    economies here — two lists is how the control ends up offering a translation the
    pipeline then skips.
    """
    try:
        from backend.pipeline.translate import needs_translation
        return needs_translation(economy)
    except Exception:                       # noqa: BLE001 — a control must not break the screen
        return True


def topic_picker(current: int) -> int:
    """The two measured topics as cards, the other ten behind a third card."""
    options = [*MEASURED_PILLARS, 0]
    with st.container(key="cards_topic"):
        pick = st.radio(
            "Topic", options, index=options.index(current if current in MEASURED_PILLARS else 0),
            format_func=lambda p: topic_label(p) if p else "Another topic", key="run_topic",
            captions=[f"{len(get_indicators(p))} indicators, tested against the official answers"
                      for p in MEASURED_PILLARS] + ["Ten more, not yet tested"], horizontal=True)
    if pick:
        return pick
    rest = [p for p in PILLAR_NAMES if p not in MEASURED_PILLARS]
    return st.selectbox("Which topic", rest, key="run_topic_other",
                        index=rest.index(current) if current in rest else 0,
                        format_func=lambda p: f"{p}. {PILLAR_NAMES[p]}")


def _options(economy: str, pillar: int) -> dict:
    """The switches, and which indicators. Kept in plain session keys, so they survive leaving
    the screen."""
    ss = st.session_state
    with st.expander("Options"):
        own = [i.indicator_id for i in get_indicators(pillar)]
        kept = ss.setdefault("only_indicators", {})
        chosen = st.multiselect(
            "Only these indicators", own, default=kept.get(pillar, []), key=f"opt_ind_{pillar}",
            format_func=lambda i: f"{to_rdtii_code(i)} {get_indicator(i).title}",
            placeholder=f"All {len(own)} indicators of this topic",
            help="Leave empty to run the whole topic. The stored results of the other indicators "
                 "are kept.")
        kept[pillar] = chosen
        ss["fresh_run"] = st.checkbox(
            "Search the portals again", value=ss.get("fresh_run", True), key="opt_fresh",
            help="Off: if the same analysis ran in the last 30 days on this version, its stored "
                 "result is shown instead, marked as stored.")
        ss["scoring_on"] = st.checkbox(
            "Rate how restrictive each law is", key="opt_score",
            value=ss.get("scoring_on", settings.scoring_enabled),
            help="Adds the RDTII score (0, 0.5 or 1). One more model call per law. It is never "
                 "written to the submission file.")
        needs = translate_needed(economy)
        on = st.checkbox(
            "Add an English translation", key="opt_translate", disabled=not needs,
            value=needs and ss.get("translate_on", settings.translation_enabled),
            help="Shown beside the original law name and quote, never instead of them." if needs else
                 "This country publishes its laws in English, so there is nothing to translate.")
        if needs:
            ss["translate_on"] = on
        ss["use_samples"] = st.checkbox(
            "Use the offline sample documents", value=ss.get("use_samples", False),
            key="opt_samples", help="For practice, or when a portal is down. Nothing is searched.")
    return {"use_samples": ss["use_samples"], "use_result_cache": not ss["fresh_run"],
            "scoring_enabled": ss["scoring_on"], "translation_enabled": bool(on),
            "indicators": chosen if 0 < len(chosen) < len(own) else None}


def _setup(user) -> None:
    ss = st.session_state
    ready = stored.countries()
    left, right = st.columns([1.15, 1], gap="large")
    with left:
        picked = geo.country_picker(selected=ss.get("economy"), key="geo_home", height=430,
                                    ready=ready)
        if picked and picked != ss.get("economy"):
            ss["economy"] = picked
            st.rerun()
    with right:
        economy = ss.get("economy")
        shell.heading(ECONOMY_UN_NAME.get(economy, "") if economy else "Choose a country on the globe")
        if economy:
            if economy not in ready:
                st.caption("Nothing is stored for this country yet.")
        ss["pillar"] = topic_picker(ss.get("pillar") or 6)

        provider, model = enginebench.current_llm()
        c1, c2 = st.columns([3, 1], vertical_alignment="center")
        c1.markdown(f'<p class="vt-small">Model: <b>{enginebench.model_name(provider, model)}</b><br>'
                    f'Reads scans with: <b>{enginebench.OCR_NAME.get(enginebench.current_ocr())}</b>'
                    f'</p>', unsafe_allow_html=True)
        if c2.button("Change", key="run_change_engine", width="stretch"):
            nav.go("engines")
        opts = _options(economy or "", ss["pillar"])
        issue = enginebench.problem(provider)
        if issue:
            st.warning(f"{issue} Press Change to add it or to pick another model.")
        if (provider == "mock" or opts["use_samples"]) and economy in ready:
            st.warning("This is a practice run, and it will still be stored. Researchers would see "
                       "it as the latest result for this country and topic.")
        if st.button("Run analysis", type="primary", width="stretch", key="run_home",
                     disabled=not economy or bool(issue)):
            try:
                runner.start(user, kind="run", economy=economy, pillars=[ss["pillar"]],
                             passes=[runner.Pass("A", provider, model, enginebench.key_for(provider))],
                             ocr_provider=enginebench.current_ocr(), **opts)
            except (PermissionError, RuntimeError) as e:
                st.error(str(e))
            else:
                st.rerun()
        st.caption("A run takes between 6 and 30 minutes. You can leave this screen while it runs.")


def render(user) -> None:
    if not auth.can_run(user):
        return
    job = runner.current(user.user_id)
    if not job:
        _setup(user)
        return
    theme.inject_style(runview.CSS)
    if not job.done:
        shell.heading(job.label)
        shell.lead("You can open any other section; the analysis carries on.")
        runner.progress(job)
        return
    if job.error:
        runner.error_box(job)
        if st.button("Set up the run again", type="primary", key="run_again"):
            runner.clear(user.user_id)
            st.rerun()
        return
    not_run = job.reach is not None and job.reach.state == "not_run"
    shell.heading(f"{job.label} has no result" if not_run else f"{job.label} is finished")
    if job.reach is not None:
        shell.reach_notice(job.reach, admin=True)
    st.markdown(job.snapshot()[0], unsafe_allow_html=True)
    st.markdown('<hr class="vt-rule" style="border:0">', unsafe_allow_html=True)
    c = st.columns([1, 1, 3])
    if not_run:
        if c[0].button("Set up the run again", type="primary", key="run_again", width="stretch"):
            runner.clear(user.user_id)
            st.rerun()
        return
    if c[0].button("Open the result", type="primary", key="run_open", width="stretch"):
        st.session_state.update(run_id=job.run_id, economy=job.economy, pillar=job.pillars[0])
        if job.served_from_cache:
            st.session_state.setdefault("served_from_cache", {})[job.run_id] = job.served_from_cache
        runner.clear(user.user_id)
        nav.go("results")
    if c[1].button("Run another", key="run_another", width="stretch"):
        runner.clear(user.user_id)
        st.rerun()


def coverage_screen() -> None:
    """The readiness table, generated — the long form of what the globe shows.

    It exists because a map answers "roughly where are we" and a submission needs "exactly
    what, and what is the next blocker". Both read the same rows, so they cannot disagree.
    """
    import pandas as pd

    rows = list(geo.readiness().values())
    if not rows:
        st.info("Readiness could not be computed — tools/readiness.py did not load.")
        return
    order = {"measured": 0, "extracted": 1, "reachable": 2, "declared": 3}
    rows.sort(key=lambda r: (order.get(r["level"], 9), r["economy"]))
    st.dataframe(
        pd.DataFrame([{
            "Economy": r["economy"],
            "On the panel's list": "yes" if r["listed"] else "—",
            "Reached": LEVEL_WORD.get(r["level"], r["level"]),
            "Language of source": r["language"],
            "Portal": r["portal"],
            "OCR": r["ocr"],
            "Next blocker": r["blocker"],
        } for r in rows]),
        width="stretch", hide_index=True)
    st.caption("Generated from data/sources.yaml, the language profiles and the OCR registry — "
               "not typed. Only *measured* is a claim about quality; the rungs below it are "
               "claims about plumbing.")
