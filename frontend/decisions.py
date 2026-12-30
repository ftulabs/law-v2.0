"""Reviewer decisions — what researchers accepted and rejected, read by an administrator.

The point of this screen is the REJECTIONS. A rejected row with a reason ("the quote is from
the 2018 version", "this is a definition, not an obligation") is a labelled failure of the
pipeline, and it is the signal the team improves the harness from. So the screen opens on
current decisions, counts accepted vs rejected per indicator, lists the rejections with their
reasons first, and exports the filtered set as CSV.

Reads only `backend/storage/verdicts.py`; the filtering itself is done there, in SQL, so the
table on screen and the exported file are the same query.
"""
from __future__ import annotations

from collections import Counter
from datetime import date

import pandas as pd
import streamlit as st

from backend.rdtii import get_indicators
from backend.schemas import ECONOMY_UN_NAME
from backend.storage import verdicts

from . import theme

CSS = """
  .rd-lead{font-size:.92rem;color:var(--ink-soft);max-width:80ch;line-height:1.55;margin:.2rem 0 .8rem;}
  .rd-sec{font-size:1.02rem;font-weight:600;color:var(--ink);margin:1.1rem 0 .45rem;}
  .rd-rej{border:1px solid var(--rule);border-radius:10px;
    background:var(--panel);padding:.7rem .9rem;margin:0 0 .55rem;}
  .rd-rej .t{font-weight:600;color:var(--ink);font-size:.93rem;}
  .rd-rej .m{font-size:.82rem;color:var(--ink-soft);margin:.15rem 0 .35rem;
    overflow-wrap:anywhere;}
  .rd-rej .r{font-size:.9rem;color:var(--ink);}
  .rd-rej .r b{font-weight:600;}
  .rd-rej .q{font-size:.85rem;color:var(--ink-soft);margin-top:.35rem;line-height:1.5;}
"""

ANY = "Any"
VERDICT_WORD = {"accept": "Accepted", "reject": "Rejected"}


def _ind_ids() -> list[str]:
    ids: list[str] = []
    for p in range(1, 13):
        try:
            ids += [i.indicator_id for i in get_indicators(p)]
        except Exception:  # noqa: BLE001 — a pillar without definitions just adds nothing
            pass
    return ids


def _num(ind: str) -> str:
    try:
        p, i = ind.replace("P", "").split("-I")
        return f"{p}.{i}"
    except ValueError:
        return ind


def filters_to_kwargs(*, economy: str = ANY, indicator: str = ANY, verdict: str = ANY,
                      reviewer: str = ANY, since: date | None = None, until: date | None = None,
                      current_only: bool = True) -> dict:
    """Screen choices → `verdicts.list_verdicts` keyword arguments. Dates are whole days:
    `until` includes everything decided on that day."""
    kw: dict = {"latest_only": current_only}
    if economy != ANY:
        kw["economy"] = economy
    if indicator != ANY:
        kw["indicator_id"] = indicator
    if verdict != ANY:
        kw["verdict"] = verdict
    if reviewer != ANY:
        kw["reviewer_id"] = reviewer
    if since:
        kw["since"] = since.isoformat()
    if until:
        kw["until"] = until.isoformat() + "T23:59:59~"   # sorts after any time on that day
    return kw


def counts_by_indicator(rows: list[dict]) -> pd.DataFrame:
    """Accepted / rejected per indicator, most-rejected first."""
    acc, rej = Counter(), Counter()
    for r in rows:
        (acc if r.get("verdict") == "accept" else rej)[r.get("indicator_id") or "?"] += 1
    inds = sorted(set(acc) | set(rej), key=lambda i: (-rej[i], _num(i)))
    return pd.DataFrame({"Indicator": [_num(i) for i in inds],
                         "Accepted": [acc[i] for i in inds],
                         "Rejected": [rej[i] for i in inds]})


def reviewers(all_rows: list[dict]) -> dict[str, str]:
    """{reviewer_id: display name} seen in the store."""
    out: dict[str, str] = {}
    for r in all_rows:
        rid = r.get("reviewer_id")
        if rid and rid not in out:
            out[rid] = r.get("reviewer_name") or rid
    return out


def _esc(s) -> str:
    import html
    return html.escape(str(s or ""), quote=True)


def rejection_html(r: dict, quote: bool = True) -> str:
    reason = (f'<div class="r"><b>Reason:</b> {_esc(r["reason"])}</div>' if r.get("reason")
              else '<div class="r" style="color:var(--ink-soft)">No reason given.</div>')
    return ('<div class="rd-rej">'
            f'<div class="t">{_esc(r.get("law_name"))}, {_esc(r.get("provision_label"))}</div>'
            f'<div class="m">{_esc(ECONOMY_UN_NAME.get(r.get("economy"), r.get("economy")))} · '
            f'indicator {_num(r.get("indicator_id") or "")} · '
            f'{_esc(r.get("reviewer_name") or r.get("reviewer_id") or "unknown reviewer")} · '
            f'{_esc((r.get("decided_at") or "")[:16].replace("T", " "))} UTC</div>'
            + reason
            + (f'<div class="q">{_esc((r.get("snippet") or "")[:400])}</div>' if quote else "")
            + '</div>')


def _moves() -> None:
    """Rows a reviewer moved between core evidence and extended reference; latest move each."""
    rows = verdicts.list_verdicts(kind=verdicts.ROLES)
    if not rows:
        return
    with st.expander(f"Moved between core evidence and extended reference ({len(rows)})"):
        st.dataframe(pd.DataFrame([{
            "Moved (UTC)": (r.get("decided_at") or "")[:16].replace("T", " "),
            "Country": r.get("economy"), "Indicator": _num(r.get("indicator_id") or ""),
            "Now in": "Core evidence" if r["verdict"] == "core" else "Extended reference",
            "Law": r.get("law_name") or "", "Provision": r.get("provision_label") or "",
            "Reviewer": r.get("reviewer_name") or r.get("reviewer_id") or "",
        } for r in rows]), hide_index=True, width="stretch")


def render(user=None) -> None:
    theme.inject_style(CSS)
    st.markdown('<div class="rd-lead">What researchers decided when they checked quotes '
                'against the law. <b>Rejected rows with their reasons</b> are the ones to read: '
                'each is a result the pipeline got wrong.</div>', unsafe_allow_html=True)

    try:
        everything = verdicts.list_verdicts(latest_only=False)
    except Exception as e:  # noqa: BLE001
        st.warning(f"The decisions could not be read ({type(e).__name__}).")
        return
    if not everything:
        st.info("No decisions yet. They appear here once a researcher accepts or rejects a "
                "result with “Check the quote”.")
        _moves()
        return

    names = reviewers(everything)
    econs = sorted({r["economy"] for r in everything if r.get("economy")})
    c = st.columns([1, 1, 1, 1.2, 1.3], gap="small", vertical_alignment="bottom")
    economy = c[0].selectbox("Country", [ANY] + econs, key="rd_econ",
                             format_func=lambda e: e if e == ANY else ECONOMY_UN_NAME.get(e, e))
    indicator = c[1].selectbox("Indicator", [ANY] + _ind_ids(), key="rd_ind",
                               format_func=lambda i: i if i == ANY else _num(i))
    verdict = c[2].selectbox("Decision", [ANY, "reject", "accept"], key="rd_verdict",
                             format_func=lambda v: VERDICT_WORD.get(v, v))
    reviewer = c[3].selectbox("Reviewer", [ANY] + list(names), key="rd_reviewer",
                              format_func=lambda r: names.get(r, r))
    span = c[4].date_input("Decided between", value=(), key="rd_dates",
                           help="Leave empty for all dates.")
    current = st.toggle("Current only", value=True, key="rd_current",
                          help="On: each result's latest decision. Off: every decision ever "
                               "saved, including ones later changed.")
    since = span[0] if len(span) >= 1 else None
    until = span[1] if len(span) >= 2 else None

    kw = filters_to_kwargs(economy=economy, indicator=indicator, verdict=verdict,
                           reviewer=reviewer, since=since, until=until, current_only=current)
    rows = verdicts.list_verdicts(**kw)
    n_rej = sum(1 for r in rows if r["verdict"] == "reject")

    m = st.columns(3)
    m[0].metric("Decisions shown", len(rows))
    m[1].metric("Accepted", len(rows) - n_rej)
    m[2].metric("Rejected", n_rej)

    left, right = st.columns([1, 2], gap="large")
    with left:
        st.markdown('<div class="rd-sec">By indicator</div>', unsafe_allow_html=True)
        st.dataframe(counts_by_indicator(rows), hide_index=True, width="stretch")
        st.download_button("Download these decisions (CSV)", verdicts.export_csv(**kw),
                           file_name="reviewer_decisions.csv", mime="text/csv",
                           icon=":material/download:", width="stretch")
    with right:
        rejected = [r for r in rows if r["verdict"] == "reject"]
        st.markdown(f'<div class="rd-sec">Rejected, with reasons · {len(rejected)}</div>',
                    unsafe_allow_html=True)
        if not rejected:
            st.caption("No rejections under these filters.")
        for r in rejected[:50]:
            st.markdown(rejection_html(r), unsafe_allow_html=True)
        if len(rejected) > 50:
            st.caption(f"Showing the 50 newest of {len(rejected)} — the CSV has them all.")

    st.markdown('<div class="rd-sec">All decisions under these filters</div>',
                unsafe_allow_html=True)
    table = pd.DataFrame([{
        "Decided (UTC)": (r.get("decided_at") or "")[:16].replace("T", " "),
        "Country": r.get("economy"), "Indicator": _num(r.get("indicator_id") or ""),
        "Decision": VERDICT_WORD.get(r["verdict"], r["verdict"]),
        "Reason": r.get("reason") or "", "Law": r.get("law_name") or "",
        "Provision": r.get("provision_label") or "",
        "Reviewer": r.get("reviewer_name") or r.get("reviewer_id") or "",
        "Quote check": r.get("match_status") or "",
    } for r in rows])
    st.dataframe(table, hide_index=True, width="stretch", height=360)
    _moves()
