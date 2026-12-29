"""Law library: are the stored law texts still current?

A check searches a country's official websites again, downloads its laws again and keeps the ones
that changed (`backend/corpus/refresh.py`). This screen answers, in this order: is that happening
by itself and when next; what is happening now; what is stored for each country and what the last
check found. Opening a country lists the laws behind those numbers.

The check runs in a process of its own. Everything here is read from the database, so it shows
checks started by the schedule, by another administrator or from the command line alike.
"""
from __future__ import annotations

from datetime import datetime
from html import escape

import streamlit as st

from backend import auth
from backend.corpus import refresh, store
from backend.schemas import Economy

from . import runner, shell, theme
from .researcher import econ_label

CSS = """
  .st-key-lib_table{gap:0 !important;}
  .st-key-lib_table [data-testid="stHorizontalBlock"]{border-bottom:1px solid var(--rule);
    align-items:center;padding:.2rem 0;}
  .st-key-lib_table p.hd,.st-key-lib_table p.ac{margin:0;font-size:.92rem;line-height:1.45;}
  .st-key-lib_table p.hd{font-size:.88rem;color:var(--ink-soft);}
  .st-key-lib_table p.num{font-variant-numeric:tabular-nums;}
  .st-key-lib_table [class*="st-key-lib_open_"] button{justify-content:flex-start;padding-left:0;
    border-color:transparent !important;background:transparent !important;}
  .st-key-lib_table [class*="st-key-lib_open_"] button > div,
  .st-key-lib_table [class*="st-key-lib_open_"] button > div > span,
  .st-key-lib_table [class*="st-key-lib_open_"] button p{justify-content:flex-start;
    text-align:left;font-weight:600;color:var(--accent) !important;}
  .st-key-lib_table p{overflow-wrap:normal;word-break:normal;}
  .st-key-lib_table [class*="st-key-lib_check_"] button{padding-left:.2rem;padding-right:.2rem;min-width:max-content;}
  .st-key-lib_table [class*="st-key-lib_check_"] button p{white-space:nowrap;font-size:.88rem;}
  .lib-bad{color:var(--bad);font-weight:600;}
  .lib-law{border-bottom:1px solid var(--rule);padding:.55rem 0;max-width:90ch;line-height:1.5;
    overflow-wrap:anywhere;}
  .lib-law a{color:var(--accent);font-weight:600;}
  .lib-law span{display:block;font-size:.9rem;color:var(--ink-soft);}
"""
_STATUS = {"running": "Running", "done": "Finished", "failed": "Did not finish",
           "interrupted": "Interrupted"}


# ─────────────────────────── words ───────────────────────────
def when(t: str | datetime | None) -> str:
    """'29 Dec 2026, 02:00' on the server's clock, which is the one the schedule follows."""
    if not t:
        return "Never"
    return (refresh.local(t) if isinstance(t, str) else t).strftime("%d %b %Y, %H:%M")


def _n(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def found(run: dict | None) -> str:
    """What a check found, in one line."""
    if not run:
        return ""
    if run["status"] == "running":
        return "Being checked now"
    if run["status"] != "done":
        return "The check was interrupted" if run["status"] == "interrupted" else \
               "The check did not finish"
    parts = ([f"{run['n_new']:,} new"] if run["n_new"] else []) + \
            ([f"{run['n_changed']:,} changed"] if run["n_changed"] else [])
    return ", ".join(parts) or "Nothing changed"


def problem(run: dict | None) -> str:
    if not run or run["status"] == "running":
        return ""
    if run["status"] != "done":
        return "Check again"
    return f"{_n(run['n_failed'], 'law')} not checked" if run["n_failed"] else ""


def schedule_line(sched: dict, rows: dict[str, dict]) -> str:
    if not sched["on"]:
        return "The periodic check is <b>off</b>. Laws are checked only when you press “Check now”."
    nexts = sorted((r["next"], e) for e, r in rows.items() if r["next"])
    every = "every day" if sched["every_days"] == 1 else f"every {sched['every_days']} days"
    line = f"The periodic check is <b>on</b>: {every}, from {sched['hour']:02d}:00."
    if nexts:
        at, e = nexts[0]
        line += (f" Next: <b>{econ_label(e)}</b>, " +
                 ("as soon as nothing else is running." if at <= datetime.now() else f"{when(at)}."))
    return line


def change_text(item: dict) -> str:
    """'2 articles reworded (Section 5, Section 7), 1 added' for a changed law."""
    if item["outcome"] == "failed":
        return item["reason"] + (". The stored text is kept." if item.get("kept") else
                                 ". No text is stored for it.")
    if item["outcome"] == "new":
        return f"{_n(item['articles'], 'article')} stored"
    parts = []
    for key in ("reworded", "added", "removed"):
        if item.get(key):
            names = [n for n in item.get("examples", {}).get(key, []) if n]
            parts.append(f"{_n(item[key], 'article')} {key}"
                         + (f" ({', '.join(names)}{', …' if item[key] > len(names) else ''})"
                            if names else ""))
    return "; ".join(parts)


# ─────────────────────────── pieces ───────────────────────────
def _check(user, economy: str) -> None:
    try:
        refresh.start(user, economy)
    except (PermissionError, refresh.Busy) as e:
        st.session_state["lib_error"] = str(e)
    except Exception as e:  # noqa: BLE001 - e.g. the process could not be started
        st.session_state["lib_error"] = f"The check could not be started: {e}"


def _now(user, shown: str | None) -> None:
    """What is running now. Redrawn on its own; the page follows when a check starts or ends."""
    @st.fragment(run_every=3.0 if shown else 30.0)
    def live() -> None:
        run = refresh.active()
        if (run or {}).get("run_id") != shown:
            st.rerun()
        if not run:
            return
        shell.heading(f"Checking {econ_label(run['economy'])}")
        if run["total"]:
            st.progress(min(1.0, run["current"] / run["total"]),
                        text=f"Law {min(run['current'] + 1, run['total'])} of {run['total']}")
        st.markdown(f'<p class="vt-small" role="status">{escape(run["stage"] or "Finishing")}<br>'
                    f'Started {when(run["started_at"])}'
                    f'{" by the schedule" if run["trigger"] == "schedule" else ""}. So far: '
                    f'{run["n_new"]} new, {run["n_changed"]} changed, {run["n_unchanged"]} '
                    f'unchanged, {run["n_failed"]} not checked. You can leave this screen.</p>',
                    unsafe_allow_html=True)
        st.button("Stop this check", key="lib_stop", on_click=refresh.stop, args=(user,),
                  help="It ends after the current law. The laws already checked are kept.")
    live()


def _settings(user, sched: dict) -> None:
    with st.expander("Change the schedule"), st.form("lib_schedule", border=False):
        on = st.toggle("Check the laws periodically", value=sched["on"])
        a, b = st.columns(2)
        days = a.number_input("Every how many days", 1, 365, sched["every_days"])
        hour = b.selectbox("Start at", range(24), index=sched["hour"],
                           format_func=lambda h: f"{h:02d}:00",
                           help="On the server's clock. Countries are checked one after another, "
                                "so choose an hour when nobody runs an analysis.")
        countries = st.multiselect("Countries", sorted((e.value for e in Economy), key=econ_label),
                                   default=sched["economies"], format_func=econ_label)
        if st.form_submit_button("Save the schedule", type="primary"):
            if on and not countries:
                st.error("Choose at least one country, or turn the periodic check off.")
                return
            refresh.save_schedule(user, on=on, every_days=days, hour=hour, economies=countries)
            st.rerun()


def _table(user, rows: dict[str, dict], blocked: bool) -> None:
    widths = [1.3, .7, .9, 1.2, 1.3, 1.1, 1.4]
    with st.container(key="lib_table"):
        for col, text in zip(st.columns(widths), ["Country", "Laws", "Articles", "Last check",
                                                  "What it found", "Problems", ""]):
            col.markdown(f'<p class="hd">{text}</p>', unsafe_allow_html=True)
        for e in sorted(rows, key=econ_label):
            r, last = rows[e], rows[e]["last"]
            c = st.columns(widths)
            if c[0].button(econ_label(e), key=f"lib_open_{e}", width="stretch"):
                st.session_state["lib_country"] = e
                st.rerun()
            cells = [(f"{r['laws']:,}", "num"), (f"{r['articles']:,}", "num"),
                     (when(last and last["started_at"]), "num"), (found(last), ""),
                     (problem(last), "lib-bad")]
            for col, (text, cls) in zip(c[1:], cells):
                col.markdown(f'<p class="ac {cls}">{text or "&nbsp;"}</p>', unsafe_allow_html=True)
            c[6].button("Check now", key=f"lib_check_{e}", width="stretch", disabled=blocked,
                        on_click=_check, args=(user, e))


def _laws(title: str, items: list[dict]) -> None:
    if not items:
        return
    shell.heading(f"{title} ({len(items)})")
    for part, box in ((items[:20], st.container()),
                      (items[20:], st.expander(f"{len(items) - 20} more") if items[20:] else None)):
        if part:
            box.markdown("".join(
                f'<div class="lib-law"><a href="{escape(i["url"], quote=True)}" target="_blank" '
                f'rel="noopener">{escape(i["title"])}</a><span>{escape(change_text(i))}</span></div>'
                for i in part), unsafe_allow_html=True)


def _country(user, economy: str, row: dict, blocked: bool) -> None:
    a, b, _ = st.columns([1, 1, 3])
    if a.button("All countries", key="lib_back", icon=":material/arrow_back:", width="stretch"):
        st.session_state.pop("lib_country", None)
        st.rerun()
    b.button("Check now", key="lib_check", type="primary", width="stretch", disabled=blocked,
             on_click=_check, args=(user, economy))
    shell.heading(econ_label(economy))
    st.markdown(f'<p class="vt-small">{_n(row["laws"], "law")} stored, '
                f'{_n(row["articles"], "article")}. '
                + (f'Next check: {when(row["next"])}.' if row["next"] else "No check is planned.")
                + '</p>', unsafe_allow_html=True)
    past = [r for r in refresh.history(economy) if r["status"] != "running"]
    if not past:
        st.markdown('<div class="vt-empty"><b>Not checked yet</b><p>The first check stores the text '
                    'of every law it finds. Later checks compare with it.</p></div>',
                    unsafe_allow_html=True)
        return
    last = past[0]
    if last["status"] != "done":
        st.warning(f"{found(last)}, {when(last['started_at'])}. {last['error'] or ''} "
                   "The laws already stored were not affected. Press “Check now” to try again.")
    done = next((r for r in past if r["status"] == "done" or r["detail"].get("items")), None)
    if done:
        items = done["detail"].get("items", [])
        st.markdown(f'<p class="vt-small">Check of {when(done["started_at"])}: {found({**done, "status": "done"}).lower()}, '
                    f'{_n(done["n_unchanged"], "law")} the same as before.</p>', unsafe_allow_html=True)
        for title, kind in (("Changed", "changed"), ("Could not be checked", "failed"),
                            ("New in the library", "new")):
            _laws(title, [i for i in items if i["outcome"] == kind])
        gaps = done["detail"].get("gaps", [])
        if gaps:
            with st.expander("Searches that got no answer"):
                st.markdown("A law listed only there may be missing from this check.")
                st.markdown("\n".join(f"- {g}" for g in gaps))
    shell.heading("Past checks")
    st.dataframe([{"Started": when(r["started_at"]),
                   "By": "Schedule" if r["trigger"] == "schedule" else "A person",
                   "Result": _STATUS[r["status"]], "New": r["n_new"], "Changed": r["n_changed"],
                   "The same": r["n_unchanged"], "Not checked": r["n_failed"]} for r in past],
                 hide_index=True, width="stretch")


def render(user) -> None:
    if not auth.can_run(user):
        return
    theme.inject_style(CSS)
    store.init()
    sched, rows, run = refresh.schedule(), refresh.overview(), refresh.active()
    error = st.session_state.pop("lib_error", None)
    if error:
        st.error(error)
    analysing = runner.any_running()
    blocked = bool(run) or analysing
    chosen = st.session_state.get("lib_country")
    if chosen not in rows:
        shell.lead("The text of each law, downloaded and divided into articles. A check asks the "
                   "official websites again and keeps what changed. It judges nothing and costs "
                   "nothing.")
        st.markdown(f'<p class="vt-small">{schedule_line(sched, rows)}</p>', unsafe_allow_html=True)
        _settings(user, sched)
    _now(user, run and run["run_id"])
    if analysing:
        st.caption("An analysis is running. Checks can start when it has finished.")
    if chosen in rows:
        _country(user, chosen, rows[chosen], blocked)
    else:
        _table(user, rows, blocked)
    offset = datetime.now().astimezone().strftime("%z")
    st.caption(f"Times are on the server's clock (UTC{offset[:3]}:{offset[3:]}).")
