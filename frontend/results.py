"""One stored result: read it in the matrix, then check the rows that need a person.

The screen has one main action, "Start checking". It opens the first row that needs a check
with the law's text beside it; saving a decision opens the next. The matrix is for reading, the
check is for working, and they are never on screen together, because each needs the full width.

Both roles use this screen. The administrator also gets the list of past analyses and the two
tabs that expose how the pipeline decided (Needs review, Details).
"""
from __future__ import annotations

import inspect
from pathlib import Path

import pandas as pd
import streamlit as st

from backend import auth, evidence_role, run_reach
from backend.export import export_by_law_csv, export_csv, export_json, export_scored_csv
from backend.export.csv_export import reference_csv_text, reference_name
from backend.rdtii.indicators import get_indicator
from backend.review import workflow
from backend.schemas import (EVIDENCE_CORE, EVIDENCE_REFERENCE, SUBMISSION_COLUMNS,
                             SUBMITTABLE_STATUSES, Economy, RunResult)
from backend.storage import db, verdicts

from . import evidence, home, matrix, nav, researcher, shell, sourcecheck, stored, theme
from .findings import ABSENCE_HEADING, split as split_findings
from .researcher import REFERENCE_TAB, econ_label, when_text

CSS = """
  .rs-legend{display:flex;flex-wrap:wrap;gap:.3rem 1.3rem;font-size:.86rem;color:var(--ink-soft);
    margin:.4rem 0 .2rem;}
  .rs-legend i{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:.4rem;
    vertical-align:-1px;border:1px solid transparent;}
  .rs-legend .x{border:1px dashed var(--ink-soft);}
  .st-key-res_progress [data-testid="stProgress"] p{color:var(--ink) !important;font-size:.95rem;}
"""


# ── which result ─────────────────────────────────────────────────────────────────────
def read_address() -> None:
    """Take country, topic and analysis from the page address, once per visit, so a link to a
    result opens that result."""
    q, ss = st.query_params, st.session_state
    if q.get("country") in {e.value for e in Economy} and not ss.get("economy"):
        ss["economy"] = q["country"]
        if (q.get("topic") or "").isdigit() and int(q["topic"]) in range(1, 13):
            ss["pillar"] = int(q["topic"])
    if q.get("analysis") and not ss.get("run_id"):
        ss["run_id"] = q["analysis"]


def title(user) -> str:
    if auth.can_run(user):
        return "Results"
    economy, pillar = st.session_state.get("economy"), st.session_state.get("pillar")
    if not economy or not pillar:
        return "Results"
    return f"{econ_label(economy)}: {home.PILLAR_SHORT.get(pillar, f'topic {pillar}').lower()}"


def _admin_run() -> dict | None:
    """The analysis picker: every finished run, newest first."""
    runs = [r for r in db.list_runs(limit=300) if r["finished_at"]]
    if not runs:
        return None
    ids = [r["run_id"] for r in runs]
    wanted = st.session_state.get("run_id")
    by_id = dict(zip(ids, runs))
    c = st.columns([1.6, 1])
    rid = c[0].selectbox(
        "Analysis", ids, index=ids.index(wanted) if wanted in by_id else 0, key="res_run",
        format_func=lambda i: (f"{econ_label(by_id[i]['economy'])}, "
                               f"{stored.scope_label(by_id[i])}, "
                               f"{when_text(by_id[i]['finished_at'])}"))
    st.session_state["run_id"] = rid
    st.query_params["analysis"] = rid
    return by_id[rid]


def render(user) -> None:
    admin = auth.can_run(user)
    theme.inject_style(CSS + evidence.CSS + sourcecheck.CSS)
    if admin:
        run = _admin_run()
        if not run:
            st.markdown('<div class="vt-empty"><b>No analysis has finished yet</b>'
                        '<p>Results appear here as soon as the first one does.</p></div>',
                        unsafe_allow_html=True)
            if st.button("Run an analysis", type="primary", key="res_to_run"):
                nav.go("run")
            return
        mappings = db.list_mappings(run_id=run["run_id"])
        reach = db.reach_of(run)
        if reach.state == run_reach.NOT_RUN:
            shell.reach_notice(reach, admin)
            return
    else:
        economy, pillar = st.session_state.get("economy"), st.session_state.get("pillar")
        if not economy or not pillar:
            nav.go("arrive")
        run, mappings = db.latest_result(economy, pillar)
        st.query_params.from_dict({"country": economy, "topic": str(pillar)})
        if not run or not mappings:
            st.markdown(researcher.empty_state_html(economy, pillar), unsafe_allow_html=True)
            if st.button("Change country or topic", key="res_change"):
                nav.go("arrive")
            return
    run_id, meta = run["run_id"], db.get_run(run["run_id"])
    if not mappings:
        st.warning("This analysis recorded no rows. Run it again to get a result.")
        return
    if admin:
        newer = stored.run_again_since(run)
        if newer:
            st.caption(newer)
    else:
        meta = stored.meta_with_all_sources(meta, mappings)

    reach = db.reach_of(run)
    mappings = evidence_role.with_reviewer_moves(run_reach.withhold(mappings, reach))
    waiting, done = stored.queue(mappings), stored.decided(mappings)
    check = st.session_state.get("check")
    if check and check[0] == run_id:
        row = next((m for m in mappings if m.mapping_id == check[1]), None)
        if row is not None:
            _check(row, waiting, done, meta, user, run_id, evidence_role.split(mappings)[0])
            return
        st.session_state.pop("check", None)

    if not admin:
        c = st.columns([3, 1], vertical_alignment="center")
        c[0].markdown(f'<p class="vt-small">Latest analysis, finished '
                      f'{when_text(run["finished_at"])}.</p>', unsafe_allow_html=True)
        if c[1].button("Change country or topic", key="res_change", width="stretch"):
            nav.go("arrive")
    shell.reach_notice(reach, admin)
    stored_at = st.session_state.get("served_from_cache", {}).get(run_id)
    if stored_at:
        st.info(f"**Stored result from {when_text(stored_at)}.** No portal was contacted and no "
                "model was called this time. To search again, turn on **Search the portals again** "
                "under Options and run the analysis.")
    _progress(waiting, done, run_id)

    # Fixed labels and a key, so a decision that changes a count cannot make Streamlit see a
    # new set of tabs and jump back to the first one.
    names = researcher.surface(user.role)["tabs"]
    kw = {"key": f"result_tabs_{run_id}"} if "key" in inspect.signature(st.tabs).parameters else {}
    tabs = dict(zip(names, st.tabs(list(names), **kw)))
    with tabs["Matrix"]:
        _matrix(mappings, meta, done, user, run_id, admin)
    with tabs[REFERENCE_TAB]:
        _extended_reference([m for m in evidence_role.split(mappings)[1]
                             if m.review_status.value in SUBMITTABLE_STATUSES], user, run_id)
    if "Needs review" in tabs:
        with tabs["Needs review"]:
            _review(run_id, evidence_role.split(mappings)[1])
    if "Details" in tabs:
        with tabs["Details"]:
            _details(mappings)
    with tabs["Download"]:
        _download(mappings, meta, run_id, admin)


# ── checking ─────────────────────────────────────────────────────────────────────────
def open_check(run_id: str, mapping_id: str) -> None:
    st.session_state["check"] = (run_id, mapping_id)
    st.session_state["_scroll_top"] = True
    st.rerun()


def close_check(run_id: str, m) -> None:
    """Back to the matrix, with the row just read selected in it."""
    st.session_state.pop("check", None)
    st.session_state[f"cell_{run_id}"] = f"{m.law_name}|{m.indicator_id}"
    st.rerun()


def next_row(waiting: list, done, after=None):
    """The next row nobody has decided on, starting after `after` and wrapping round once."""
    ids = [m.mapping_id for m in waiting]
    start = ids.index(after.mapping_id) + 1 if after is not None and after.mapping_id in ids else 0
    return next((m for m in waiting[start:] + waiting[:start]
                 if m.mapping_id not in done and m is not after), None)


def _progress(waiting: list, done, run_id: str) -> None:
    if not waiting:
        st.markdown('<p class="vt-small">No row in this result needs a check.</p>',
                    unsafe_allow_html=True)
        return
    n = sum(m.mapping_id in done for m in waiting)
    c = st.columns([3, 1], vertical_alignment="center", gap="medium")
    with c[0].container(key="res_progress"):
        st.progress(n / len(waiting), text=f"{n} of {len(waiting)} rows that need a check are checked")
    upcoming = next_row(waiting, done)
    if upcoming is None:
        c[1].markdown('<p class="vt-small">All checked.</p>', unsafe_allow_html=True)
    elif c[1].button("Check the next row" if n else "Start checking", type="primary",
                     key=f"check_start_{run_id}", width="stretch"):
        open_check(run_id, upcoming.mapping_id)


def _check(m, waiting: list, done, meta, user, run_id: str, core=()) -> None:
    """One row and the law it quotes, side by side."""
    if st.session_state.pop("_scroll_top", False):
        shell.to_top()
    ids = [x.mapping_id for x in waiting]
    at = ids.index(m.mapping_id) if m.mapping_id in ids else None
    c = st.columns([1.3, 1.6, 1.6, .8, .8], vertical_alignment="center")
    if c[0].button("Back to the matrix", icon=":material/arrow_back:", key="check_back",
                   width="stretch"):
        close_check(run_id, m)
    if at is not None:
        c[1].markdown(f'<p class="vt-small">Row {at + 1} of {len(ids)} to check. '
                      f'{sum(i in done for i in ids)} checked so far.</p>', unsafe_allow_html=True)
        if c[3].button("Previous", key="check_prev", disabled=at == 0, width="stretch"):
            open_check(run_id, ids[at - 1])
        if c[4].button("Skip", key="check_skip", disabled=at == len(ids) - 1, width="stretch"):
            open_check(run_id, ids[at + 1])

    def _after_save() -> None:
        following = next_row(waiting, done | {m.mapping_id}, after=m) if at is not None else None
        if following is not None:
            open_check(run_id, following.mapping_id)
        close_check(run_id, m)

    if any(x is m for x in core):
        with c[2]:
            _to_reference_button(m, core, user, run_id, "check_to_ref", then=_after_save)

    more = at is not None and next_row(waiting, done | {m.mapping_id}, after=m) is not None
    sourcecheck.section(m, meta, user, run_id, after_save=_after_save,
                        save_label="Save and go to the next row" if more else "Save decision")


# ── the matrix ───────────────────────────────────────────────────────────────────────
def _matrix(mappings, meta, done, user, run_id: str, admin: bool) -> None:
    core, reference = evidence_role.split(mappings)
    n = sum(m.review_status.value in SUBMITTABLE_STATUSES for m in reference)
    if n:
        st.markdown(f'<p class="vt-small">The matrix shows the provisions that decide each score. '
                    f'{n:,} related provision{"s are" if n != 1 else " is"} under the tab '
                    f'<b>{REFERENCE_TAB}</b>.</p>', unsafe_allow_html=True)
    area = st.container()
    with st.expander("Filter rows"):
        f = st.columns(3)
        topics = sorted({m.pillar for m in mappings})
        topic_f = (f[0].multiselect("Topic", topics, default=topics, key=f"f_topic_{run_id}")
                   if len(topics) > 1 else topics)
        # Opens on the rows the download contains. Set-aside and rejected rows are one filter
        # away rather than painted into the matrix, where a red cell reads as a finding.
        kinds = sorted({m.review_status.value for m in mappings})
        kind_f = f[1].multiselect("Status", kinds, key=f"f_status_{run_id}",
                                  default=[k for k in kinds if k in SUBMITTABLE_STATUSES] or kinds,
                                  format_func=lambda k: evidence.STATUS_LABEL.get(k, k))
        only_flag = f[2].toggle("Only rules for one sector", key=f"f_sector_{run_id}",
                                help="Rows whose law applies to a single sector, not in general.")
    def chosen(rows):
        return [m for m in rows if m.pillar in topic_f and m.review_status.value in kind_f
                and (not only_flag or m.scope_flag)]
    inds = matrix.indicator_columns(sorted({m.pillar for m in mappings}),
                                    {m.indicator_id for m in mappings} if meta.indicators else None)
    with area:
        _matrix_and_panel(chosen(core), core, inds, done, user, run_id)
    _about(mappings, meta, inds, admin)


# ── core evidence and extended reference ─────────────────────────────────────────────
def _move(m, role: str, user, run_id: str, then=None) -> None:
    """Save a reviewer's move and show it in its new place, or do `then`."""
    try:
        verdicts.record(m, role, reviewer_id=getattr(user, "user_id", "") or "",
                        reviewer_name=getattr(user, "display_name", "") or "")
    except Exception as e:  # noqa: BLE001
        st.error(f"The move could not be saved ({type(e).__name__}). Nothing was changed; "
                 "please try again.")
        return
    if role == EVIDENCE_CORE:
        st.toast(f"{m.article_section} is now core evidence for {matrix.num(m.indicator_id)}.")
    else:
        st.toast(f"{m.article_section} moved to the extended reference of "
                 f"{matrix.num(m.indicator_id)}.")
    (then or st.rerun)()


def _to_reference_button(m, core, user, run_id: str, key: str, then=None) -> None:
    """Core to reference. Not for an indicator's last core row: it would be left with none."""
    if not evidence_role.is_accepted(m):
        return
    last = not any(evidence_role.is_accepted(x) and x is not m and x.indicator_id == m.indicator_id
                   for x in core)
    if st.button("Move to extended reference", key=key, width="stretch", disabled=last,
                 icon=":material/low_priority:",
                 help=(f"This is the only core row for {matrix.num(m.indicator_id)}, so it stays."
                       if last else "For a provision that is related but not needed to decide this "
                                    "indicator. It stays readable under the tab Extended reference.")):
        _move(m, EVIDENCE_REFERENCE, user, run_id, then)


def _extended_reference(rows, user, run_id: str) -> None:
    """One closed section per indicator, with the rows that do not decide it."""
    if not rows:
        st.markdown('<p class="vt-small">Every accepted provision of this result is in the matrix.</p>',
                    unsafe_allow_html=True)
        return
    st.markdown('<p class="vt-small">Related provisions that are not needed to decide the score. They '
                'are not in the matrix, the rows to check or the submission file. Move one to core '
                'evidence if the score rests on it.</p>',
                unsafe_allow_html=True)
    by: dict[str, list] = {}
    for m in rows:
        by.setdefault(m.indicator_id, []).append(m)
    for ind in sorted(by, key=lambda i: [int(x) for x in matrix.num(i).split(".")]):
        found = sorted(by[ind], key=lambda m: (m.law_name.casefold(), m.article_section))
        with st.expander(f"{matrix.num(ind)} {get_indicator(ind).title}: extended reference "
                         f"({len(found)})",
                         expanded=st.session_state.get(f"ref_open_{run_id}") == ind):
            _reference_rows(ind, found, user, run_id)


@st.fragment
def _reference_rows(ind: str, found: list, user, run_id: str) -> None:
    laws = list(dict.fromkeys(m.law_name for m in found))
    c = st.columns([1.35, 1], gap="medium")
    # Both boxes are keyed by what they list: under an unchanged key Streamlit keeps showing the old
    # label after a row has left. The law being read is remembered beside them.
    kept = f"ref_law_{run_id}_{ind}"
    law = c[0].selectbox("Law", laws, key=f"{kept}_{len(found)}",
                         index=laws.index(st.session_state[kept])
                         if st.session_state.get(kept) in laws else 0,
                         format_func=lambda n: f"{n} ({sum(m.law_name == n for m in found)})")
    st.session_state[kept] = law
    here = [m for m in found if m.law_name == law]
    m = here[c[1].selectbox("Provision", range(len(here)),
                            key=f"ref_prov_{run_id}_{ind}_{here[0].mapping_id}_{len(here)}",
                            format_func=lambda i: here[i].article_section)]
    if m.evidence_role_reason:
        st.markdown(f'<p class="vt-small"><b>Why it is here.</b> '
                    f'{evidence.esc(m.evidence_role_reason)}</p>', unsafe_allow_html=True)
    b = st.columns([1, 1, 1.2])
    if b[0].button("Move to core evidence", key=f"ref_up_{run_id}_{ind}", width="stretch",
                   icon=":material/arrow_upward:"):
        st.session_state[f"ref_open_{run_id}"] = ind      # the count in its title changes: keep it open
        _move(m, EVIDENCE_CORE, user, run_id)
    if b[1].button("Check this quote in the law", key=f"ref_qc_{run_id}_{ind}", width="stretch",
                   icon=":material/fact_check:"):
        open_check(run_id, m.mapping_id)
    st.markdown(f'<div class="evp"><div class="evcite">{evidence.esc(m.article_section)} \u00b7 '
                f'{evidence.esc(m.law_number or m.economy.value)} \u00b7 {evidence.host(m.source_url)}'
                f'</div><blockquote{evidence.lang_attr(m.economy.value)}>'
                f'{evidence.esc(m.verbatim_snippet)}</blockquote>{evidence.translation_html(m)}'
                f'<p class="why"><b>Why this mapping.</b> {evidence.esc(m.mapping_rationale)}</p></div>',
                unsafe_allow_html=True)


def _matrix_and_panel(view, core, inds, done, user, run_id: str) -> None:
    rows = matrix.build_rows(view, evidence.is_no_evidence, evidence.host, checked=done)
    states = [matrix.column_state(rows, i["id"]) for i in inds]
    covered = sum(1 for n, _ in states if n)
    not_imposed = sum(1 for n, absent in states if absent and not n)
    measures, absent, _ = split_findings(view, evidence.is_no_evidence)
    best = max(measures or absent, key=lambda m: m.confidence_score, default=None)
    default = f"{best.law_name}|{best.indicator_id}" if best else None
    key = f"cell_{run_id}"
    cells = {f"{m.law_name}|{m.indicator_id}" for m in view}

    # The matrix needs 660px to show nine indicators; this split leaves it that much.
    mcol, ecol = st.columns([2, 1.18], gap="medium")
    with mcol:
        st.markdown(f'<p class="vt-small">{len(rows)} law{"s" if len(rows) != 1 else ""}. '
                    f'{covered} of {len(inds)} indicators have evidence'
                    + (f", {not_imposed} cited as not imposed" if not_imposed else "")
                    + '. Press a cell to read its quote.</p>', unsafe_allow_html=True)
        picked = matrix.coverage_matrix(rows, inds, selected=st.session_state.get(key) or default,
                                        key=f"mx_{run_id}")
        st.markdown(
            '<div class="rs-legend">'
            '<span><i style="background:var(--good-soft);border-color:var(--good)"></i>'
            'High confidence</span>'
            '<span><i style="background:var(--warn-soft);border-color:var(--warn)"></i>'
            'Needs a check</span>'
            '<span><i class="x"></i>Dashed, “absent”: the law is cited to show the measure is '
            'not imposed</span><span>\u2713 Checked by a reviewer</span></div>',
            unsafe_allow_html=True)
    if picked not in cells:                        # its last row was moved, or filtered out
        picked = default
    st.session_state[key] = picked

    with ecol:
        cands = matrix.cell_mappings(view, picked or default, evidence.is_no_evidence)
        shown = cands[0] if cands else None
        if len(cands) > 1:
            i = st.selectbox(
                f"{len(cands)} provisions of this law for {matrix.num(cands[0].indicator_id)}",
                range(len(cands)), key=f"prov_{run_id}_{picked}",
                format_func=lambda i: (
                    f"{cands[i].article_section}, "
                    + ("cited as not imposed" if evidence.is_cited_absence(cands[i]) else
                       evidence.STATUS_LABEL.get(cands[i].review_status.value,
                                                 cands[i].review_status.value))
                    + (", checked" if cands[i].mapping_id in done else "")))
            shown = cands[i]
        top, rest = evidence.evidence_panel_html(shown, split=True)
        st.markdown(top, unsafe_allow_html=True)
        if shown is not None and not evidence.is_no_evidence(shown):
            try:
                prior = verdicts.latest_for(shown)
            except Exception:  # noqa: BLE001 - an unreadable store must not hide the result
                prior = None
            if prior:
                st.markdown(sourcecheck.prior_html(prior, run_id), unsafe_allow_html=True)
            if st.button("Check this quote in the law", key=f"qc_btn_{run_id}", width="stretch",
                         icon=":material/fact_check:"):
                open_check(run_id, shown.mapping_id)
            _to_reference_button(shown, core, user, run_id, f"to_ref_{run_id}")
        if rest:
            st.markdown(rest, unsafe_allow_html=True)


def _about(mappings, meta, inds, admin: bool) -> None:
    """Everything true about the run that nobody needs in order to read it."""
    core, reference = evidence_role.split(mappings)
    real, absent, _ = split_findings(core, evidence.is_no_evidence)
    def n(*kinds):
        return sum(m.review_status.value in kinds for m in real)
    with st.expander("About this result"):
        rows = [("Documents found", meta.docs_discovered if meta else "unknown"),
                ("Provisions read", meta.provisions_extracted if meta else "unknown"),
                ("Accepted with high confidence", n("auto_accepted", "approved", "corrected")),
                ("Need a check", n("pending_review")),
                *([("In extended reference", len(reference))] if reference else []),
                ("Cited as not imposed", sum(m.review_status.value in SUBMITTABLE_STATUSES
                                             for m in absent)),
                ("Set aside, too weak to use", n("quarantined")),
                ("Indicators with no law found", sum(evidence.is_no_evidence(m) and m.law_name != "Not assessed"
                                                  for m in mappings))]
        st.markdown('<dl class="vt-kv">' + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows)
                    + "</dl>", unsafe_allow_html=True)
        tiles = evidence.scorecard_html(mappings)
        if tiles:
            shell.heading("RDTII score by indicator")
            st.markdown(tiles, unsafe_allow_html=True)
        if admin and meta:
            panel = evidence.ocr_forensics_html(meta.ocr_reports)
            if panel:
                st.markdown(panel, unsafe_allow_html=True)
        shell.heading("What each indicator asks")
        st.markdown('<dl class="vt-kv">' + "".join(
            f'<dt>{i["num"]}</dt><dd style="font-weight:400">'
            f'{evidence.esc(get_indicator(i["id"]).title)}</dd>' for i in inds) + "</dl>",
            unsafe_allow_html=True)
        st.markdown(f'<div class="explain">{evidence.cutoff_html()}</div>', unsafe_allow_html=True)


# ── administrator tabs ───────────────────────────────────────────────────────────────
def _review(run_id: str, reference=()) -> None:
    """Change what the submission file contains: approve, reject or correct a row."""
    st.markdown('<p class="vt-small">Approving, rejecting or correcting here changes the '
                'submission file. To compare a quote with the law first, use Start checking.</p>',
                unsafe_allow_html=True)
    aside = {m.mapping_id for m in reference}
    queue = [m for m in workflow.queue(run_id) if m.mapping_id not in aside]
    if queue:
        st.markdown(f'<div class="kicker" style="margin:.4rem 0 .6rem">{len(queue)} '
                    f'result{"s" if len(queue) != 1 else ""} waiting for a decision</div>',
                    unsafe_allow_html=True)
    if not queue:
        st.markdown('<p class="vt-lead">Nothing is waiting here.</p>', unsafe_allow_html=True)
    for m in queue:
        with st.container(border=True):
            st.markdown(
                f'<div style="display:flex;justify-content:space-between;align-items:baseline;gap:1rem">'
                f'<div class="law">{m.indicator_id} &middot; {m.law_name}'
                f'<span class="cite"> — {m.article_section}</span></div></div>'
                f'<div style="display:flex;gap:1rem;align-items:center;margin:.4rem 0 .2rem">'
                + (f'<div style="flex:1">{evidence.absence_seal_html(m.review_status.value)} '
                   f'<b>{ABSENCE_HEADING}</b></div>' if evidence.is_cited_absence(m) else
                   f'<div style="max-width:300px;flex:1">{evidence.verdict_html(m.confidence_score)}</div>') +
                f'{evidence.score_stamp_html(m.raw_score, mini=True)}</div>'
                f'<div class="quote"{evidence.lang_attr(m.economy.value)}>{m.verbatim_snippet}</div>'
                # The reviewer is being asked to approve or reject THIS row, so a snippet they
                # cannot read is the one place a translation matters most.
                + (f'<div class="cite" style="margin:.35rem 0 .2rem">Working '
                   f'{m.translation_target or "English"} translation — machine-made, not the '
                   f'citation</div><div class="quote">{m.snippet_translated}</div>'
                   if m.snippet_translated else "")
                + f'<div class="cite">Why this mapping · {m.mapping_rationale}</div>'
                + (f'<div class="cite">Impact · {m.impact}</div>' if m.impact else "")
                + (f'<div class="cite">{evidence.esc(m.notes or "")}</div>' if evidence.is_cited_absence(m) else ""),
                unsafe_allow_html=True,
            )
            note = st.text_input("Note (optional)", key=f"note_{m.mapping_id}",
                                 placeholder="optional — saved to the audit log")
            b = st.columns([1, 1, 1.4, 1])
            if b[0].button("Approve", key=f"ap_{m.mapping_id}", width="stretch"):
                workflow.approve(m.mapping_id, "dashboard", note); st.rerun()
            if b[1].button("Reject", key=f"rj_{m.mapping_id}", width="stretch"):
                workflow.reject(m.mapping_id, "dashboard", note); st.rerun()
            new_ind = b[2].text_input("Indicator", value=m.indicator_id, key=f"ci_{m.mapping_id}",
                                      label_visibility="collapsed")
            if b[3].button("Fix indicator", key=f"co_{m.mapping_id}", width="stretch"):
                workflow.correct(m.mapping_id, {"indicator_id": new_ind}, "dashboard", note); st.rerun()


def _details(mappings) -> None:
    aside = {m.mapping_id for m in evidence_role.split(mappings)[1]}
    ids = [f"{m.indicator_id} · {m.law_name[:30]} {m.article_section}"
           + (" · stated absent" if evidence.is_cited_absence(m) else "")
           + (" · extended reference" if m.mapping_id in aside else "") for m in mappings]
    idx = st.selectbox("Pick a result to inspect", range(len(mappings)), format_func=lambda i: ids[i])
    m = mappings[idx]
    if evidence.is_no_evidence(m):
        # A no-evidence row has nothing to score or quote — show a clean explanation instead
        # of an all-zero confidence breakdown that reads as a broken result.
        title, text = evidence.no_evidence_text(m)
        st.markdown(f"### {m.indicator_id} — {title}")
        st.markdown(f'<div class="cite">{m.economy.value} &middot; Pillar {m.pillar}</div>', unsafe_allow_html=True)
        st.markdown(f'<div class="quote">{text}</div>', unsafe_allow_html=True)
        if m.source_url:
            st.markdown(f'<div class="srcurl">Portal · <a href="{m.source_url}">{evidence.host(m.source_url)}</a></div>',
                        unsafe_allow_html=True)
    elif evidence.is_cited_absence(m):
        # No confidence breakdown: the figures would read as "how sure we are it was found".
        theme.inject_style(evidence.CSS)
        st.markdown(evidence.evidence_panel_html(m), unsafe_allow_html=True)
    else:
        left, right = st.columns([1.3, 1])
        with left:
            st.markdown(f"### {m.indicator_id} — {m.law_name}")
            st.markdown(f'<div class="cite">{m.article_section} &middot; {m.economy.value} &middot; Pillar {m.pillar} '
                        f'&middot; {m.discovery_tag.value}</div>', unsafe_allow_html=True)
            if m.law_name_translated:
                st.markdown(f'<div class="cite">{m.law_name_translated}</div>',
                            unsafe_allow_html=True)
            st.markdown('<div class="kicker" style="margin-top:.8rem">Exact quote</div>', unsafe_allow_html=True)
            st.markdown(f'<div class="quote"{evidence.lang_attr(m.economy.value)}>{m.verbatim_snippet}</div>',
                        unsafe_allow_html=True)
            if m.snippet_translated:
                _target = m.translation_target or "English"
                st.markdown(f'<div class="kicker" style="margin-top:.8rem">Working {_target} '
                            f'translation — machine-made, not the citation</div>',
                            unsafe_allow_html=True)
                st.markdown(f'<div class="quote">{m.snippet_translated}</div>',
                            unsafe_allow_html=True)
            st.markdown(f'<div class="srcurl">Source · <a href="{m.source_url}">{m.source_url}</a></div>',
                        unsafe_allow_html=True)
            st.markdown(f'<div class="cite" style="margin-top:.6rem">Why this mapping · {m.mapping_rationale}</div>',
                        unsafe_allow_html=True)
            if m.raw_score is not None:
                st.markdown('<div class="kicker" style="margin-top:.9rem">Restrictiveness score</div>', unsafe_allow_html=True)
                st.markdown(f'<div style="display:flex;gap:.8rem;align-items:center">{evidence.score_stamp_html(m.raw_score)}'
                            f'<span class="cite">Coverage · {m.coverage or "—"}</span></div>', unsafe_allow_html=True)
                if m.impact:
                    st.markdown(f'<div class="cite" style="margin-top:.5rem">Impact · {m.impact}</div>',
                                unsafe_allow_html=True)
            if m.scope_flag:
                st.markdown(f'<div style="margin-top:.7rem">{evidence.seal_html("scope").replace("s-review","s-flag")} '
                            f'<span class="cite">{m.scope_flag} — capped so a sector-specific rule is not auto-accepted.</span></div>',
                            unsafe_allow_html=True)
        with right:
            cb = m.confidence.model_dump()
            shell.heading("How the confidence was scored")
            rows = [(k, cb[k]) for k in ("retrieval_score", "legal_match", "snippet_grounding", "scope_alignment")]
            html = ""
            for lab, v in rows:
                html += (f'<div class="bd"><div class="lab">{evidence.SIGNAL_LABEL.get(lab, lab.replace("_"," "))}</div>'
                         f'<div class="track"><i style="width:{int(float(v)*100)}%"></i></div>'
                         f'<div class="val">{float(v):.2f}</div></div>')
            html += (f'<div class="bd"><div class="lab" style="color:var(--good);font-weight:600">overall</div>'
                     f'<div class="track"><i class="final" style="width:{int(cb["final"]*100)}%"></i></div>'
                     f'<div class="val">{cb["final"]:.2f}</div></div>')
            st.markdown(html, unsafe_allow_html=True)
            st.markdown(f'<div class="muted">{cb["explanation"]}</div>', unsafe_allow_html=True)
            with st.expander("What the four parts mean"):
                st.markdown(f'<div class="explain">{evidence.formula_html()}</div>',
                            unsafe_allow_html=True)
            st.markdown('<div class="kicker" style="margin-top:.9rem">Text-reading metrics</div>', unsafe_allow_html=True)
            st.json(m.ocr.model_dump(), expanded=False)
            st.markdown('<div class="kicker">Search log</div>', unsafe_allow_html=True)
            st.code("\n".join(m.retrieval_log) or "—")
            st.markdown(f'<div class="muted">model · {m.model_version}</div>', unsafe_allow_html=True)


# ── download ─────────────────────────────────────────────────────────────────────────
def _money(v) -> str:
    """A missing price reports as "unpriced", never as $0.00 — zero is a claim, and we only
    make it where a price is actually on file (see backend/metering.py)."""
    return "unpriced" if v is None else f"${v:.4f}"


def _meter_table(cost: dict) -> str:
    """This run's cost by component, in the same shape the README carries.

    Rebuilt from the run's own counters rather than copied, so the number on screen and the
    number in the submission cannot disagree.
    """
    rows = ["| Component | Engine | Units | Cost |", "| :--- | :--- | :--- | ---: |"]
    for r in cost.get("ocr", []):
        rows.append(f"| OCR | {r['provider']} | {r['pages']} pages | {_money(r['cost_usd'])} |")
    emb = cost.get("embedding") or {}
    if emb.get("sentences"):
        rows.append(f"| Embedding | local | {emb['sentences']} sentences | $0.0000 |")
    for r in cost.get("llm", []):
        tokens = r["prompt_tokens"] + r["completion_tokens"]
        rows.append(f"| Mapping | {r['model']} | {r['calls']} calls, {tokens:,} tokens | "
                    f"{_money(r['cost_usd'])} |")
    for r in cost.get("search", []):
        rows.append(f"| Crawling | {r['engine']} | {r['queries']} queries | "
                    f"{_money(r['cost_usd'])} |")
    fetch = cost.get("fetch") or {}
    if fetch.get("requests"):
        rows.append(f"| Crawling | fetch | {fetch['requests']} requests, "
                    f"{fetch['bytes'] // 1000} KB | $0.0000 |")
    rows.append(f"| **Total** | | **{cost.get('wall_seconds', 0):.0f}s** | "
                f"**${cost.get('total_usd', 0):.4f}** |")
    return "\n".join(rows)


def _download(mappings, meta, run_id: str, admin: bool) -> None:
    result = RunResult(meta=meta, mappings=mappings)
    # Rows of several runs get a file of their own, so the first run's file keeps its content.
    name = {"out_stem": f"{run_id}_latest"} if {m.run_id for m in mappings} - {run_id} else {}
    # What the run cost, counted by backend/metering.py as it was spent. Shown here rather
    # than buried in the JSON because the template requires it per run and per engine, and a
    # figure nobody sees is a figure nobody checks.
    _cost = meta.cost or {}
    if admin and (_cost.get("llm") or _cost.get("ocr")):
        _cols = st.columns(3)
        _cols[0].metric("This run cost", f"${_cost.get('total_usd', 0):.4f}")
        _cols[1].metric("Wall clock", f"{_cost.get('wall_seconds', 0):.0f}s")
        _calls = sum(r["calls"] for r in _cost.get("llm", []))
        _cols[2].metric("Model calls", _calls)
        if not _cost.get("total_is_complete", True):
            st.caption(f"Floor, not the full cost — no price on file for "
                       f"{', '.join(_cost.get('unpriced', []))}.")
        with st.expander("Cost by component"):
            st.code(_meter_table(_cost), language="markdown")
    st.markdown('<dl class="vt-kv"><dt>Submission CSV</dt><dd>The official RDTII file, exact template '
                'columns</dd><dt>One row per law</dt><dd>The same rows folded: each law once under an '
                'indicator, with all its articles, as the RDTII database lists them</dd><dt>Evidence JSON</dt><dd>The full trace behind every row</dd>'
                '<dt>Scored CSV</dt><dd>The same rows with RDTII scores, when they were rated</dd></dl>',
                unsafe_allow_html=True)
    sub_only = st.toggle("Submission set only — leave out rejected & set-aside rows", value=True,
                         help="Keeps sector-flagged and low-confidence rows out of the official submission.")
    csv_path = export_csv(mappings, run_id, submission_only=sub_only, meta=meta, **name)
    law_path = export_by_law_csv(mappings, run_id, submission_only=sub_only, meta=meta, **name)
    json_path = export_json(result, **name)
    has_scores = any(m.raw_score is not None for m in mappings)
    scored_path = export_scored_csv(mappings, run_id, submission_only=sub_only, meta=meta, **name) if has_scores else None
    n_rows = len(pd.read_csv(csv_path, dtype=str))   # records, not lines: quotes span lines
    ref_text = reference_csv_text(mappings, submission_only=sub_only, meta=meta)
    _exported = split_findings(
        [m for m in evidence_role.split(mappings)[0] if not sub_only or m.review_status.value in SUBMITTABLE_STATUSES],
        evidence.is_no_evidence)
    st.markdown(f'<div class="kicker">{n_rows} rows · {len(SUBMISSION_COLUMNS)} columns'
                + (f' · {len(_exported[1])} of them cite a law to show a measure is not imposed'
                   if _exported[1] else "") + '</div>', unsafe_allow_html=True)
    cols = st.columns(4 if scored_path else 3)
    cols[0].download_button("Submission CSV", Path(csv_path).read_bytes(),
                            file_name=Path(csv_path).name, mime="text/csv", width="stretch")
    cols[1].download_button("One row per law", Path(law_path).read_bytes(),
                            file_name=Path(law_path).name, mime="text/csv", width="stretch")
    cols[2].download_button("Evidence JSON", Path(json_path).read_bytes(),
                            file_name=Path(json_path).name, mime="application/json", width="stretch")
    if ref_text:
        st.download_button("Extended reference CSV", ref_text.encode("utf-8-sig"),
                           file_name=reference_name(Path(csv_path).stem) + ".csv", mime="text/csv",
                           help="The rows left out of the submission file as background, with the "
                                "reason for each.")
    if scored_path:
        cols[3].download_button("Scored CSV", Path(scored_path).read_bytes(),
                                file_name=Path(scored_path).name, mime="text/csv", width="stretch")
    if any(d["verdict"] == "reject" for d in verdicts.latest_for_many(mappings).values()):
        st.info("Some of these rows were rejected by a reviewer. They stay in the file until an "
                "administrator removes them under Needs review.")
    st.dataframe(pd.read_csv(csv_path, dtype=str).fillna(""), width="stretch", height=380)
