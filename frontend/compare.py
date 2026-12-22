"""Compare two models on the same work, and say exactly where they differ.

Model A searches the portals and downloads the laws. Model B then reads the very same
documents and contacts no portal, so a difference between the two results comes from the model
and not from what a website served that minute. One button runs both, in the background.

Two results that are already stored can be compared the same way, at no cost. Those two may
have read different documents, and the screen says so when they did.

This replaces the "Live test" screen built for the October finale. The comparison itself is the
same (`backend/export/engine_compare.py`); the clock, the four steps and the printed note for
the stewards are gone. `backend/export/live_note.py` still writes that note from the state here.
"""
from __future__ import annotations

import html
import json
from datetime import datetime

import streamlit as st

from backend import auth
from backend.config import settings
from backend.export import engine_compare, live_note
from backend import run_reach
from backend.schemas import PLACEHOLDER_LAW_NAMES
from backend.storage import db

from . import enginebench, home, runner, shell, stored, theme
from .findings import is_absence
from .researcher import econ_label, when_text

CSS = """
  .cmp{width:100%;border-collapse:collapse;font-size:.95rem;margin:.3rem 0 .2rem;}
  .cmp th,.cmp td{padding:.5rem .7rem;border-bottom:1px solid var(--rule);text-align:right;}
  .cmp th:first-child,.cmp td:first-child{text-align:left;}
  .cmp thead th{color:var(--ink-soft);font-weight:600;font-size:.86rem;vertical-align:bottom;}
  .cmp td{font-variant-numeric:tabular-nums;color:var(--ink);}
  .cmp td:last-child{color:var(--ink-soft);}
"""


def new_state(economy: str = "", pillar: int | None = None, passes=None) -> dict:
    """The comparison being built. The default pair is the one declared in backend/config.py,
    the same two the README names."""
    engines = {"A": {"provider": settings.declared_engine_a_provider,
                     "model": settings.declared_engine_a_model},
               "B": {"provider": settings.declared_engine_b_provider,
                     "model": settings.declared_engine_b_model}}
    for p in passes or []:
        engines[p.slot] = {"provider": p.llm_provider, "model": p.llm_model or ""}
    return {"brief": {"economy": econ_label(economy) if economy else "", "code": economy,
                      "pillar": pillar},
            "runs": {}, "engines": engines}


# ── files ────────────────────────────────────────────────────────────────────────────
def _q(text: str) -> str:
    return str(text or "").replace('"', "'")


def _diff(a: dict | None, b: dict | None, key: str, fmt: str) -> str:
    if not a or not b:
        return ""
    try:
        return fmt.format(b[key] - a[key])
    except (KeyError, TypeError):
        return ""


def engine_comparison(state: dict) -> str:
    """Engine Comparison, as CSV — the template's own rows, plus the difference it asks for."""
    a, b = state["runs"].get("A"), state["runs"].get("B")

    def cell(r, key, fmt="{}"):
        return fmt.format(r[key]) if r else ""

    rows = [("Field", "Engine A — first pass", "Engine B — second pass", "Difference (B − A)"),
            ("Provider / model", cell(a, "model"), cell(b, "model"), ""),
            ("Provisions read", cell(a, "provisions"), cell(b, "provisions"),
             _diff(a, b, "provisions", "{:+d}")),
            ("Provisions exported", cell(a, "exported"), cell(b, "exported"),
             _diff(a, b, "exported", "{:+d}")),
            ("Absent from the 2025 baseline", cell(a, "new"), cell(b, "new"),
             _diff(a, b, "new", "{:+d}")),
            ("Documents fetched during this pass", cell(a, "fetched"), cell(b, "fetched"),
             "second pass must be 0"),
            ("Elapsed (minutes)", cell(a, "elapsed_min", "{:.1f}"),
             cell(b, "elapsed_min", "{:.1f}"), _diff(a, b, "elapsed_min", "{:+.1f}")),
            ("Cost of this pass (US$)", cell(a, "cost_usd", "{:.4f}"),
             cell(b, "cost_usd", "{:.4f}"), _diff(a, b, "cost_usd", "{:+.4f}")),
            ("Rows exported", cell(a, "rows"), cell(b, "rows"), _diff(a, b, "rows", "{:+d}")),
            ("Rows needing review", cell(a, "review"), cell(b, "review"),
             _diff(a, b, "review", "{:+d}")),
            ("Provisions only this engine found",
             str(a.get("only", "")) if a else "", str(b.get("only", "")) if b else "", "")]
    s = (state.get("compare") or {}).get("summary")
    if s:
        # Provision-level agreement. The full provision-by-provision sheet is its own file
        # (`provision_comparison`); these are its totals, so the two can be checked together.
        rows += [
            ("Provisions found by both engines", s["both"], s["both"], ""),
            ("  of which: indicator differs", s["indicator_differs"], s["indicator_differs"], ""),
            ("  of which: article citation differs", s["citation_differs"],
             s["citation_differs"], ""),
            ("  of which: quoted words differ", s["quote_differs"], s["quote_differs"], ""),
            ("  of which: identical", s["identical"], s["identical"], ""),
        ]
    return "\n".join(",".join(f'"{_q(c)}"' for c in r) for r in rows) + "\n"


def provision_comparison(state: dict) -> bytes | None:
    """Every provision either engine exported, one row each — the comparison note's body."""
    cmp = (state.get("compare") or {}).get("rows")
    return None if cmp is None else engine_compare.to_csv(cmp)


def provision_sentence(s: dict) -> str:
    return (f"{s['provisions']} distinct provisions across both models: {s['both']} found by "
            f"both, {s['a_only']} by model A only, {s['b_only']} by model B only. Of the "
            f"shared ones, {s['indicator_differs']} differ in indicator, "
            f"{s['citation_differs']} in article citation and {s['quote_differs']} in the "
            f"quoted words; {s['identical']} are identical.")


# ── recording a pass ─────────────────────────────────────────────────────────────────
def capture(state: dict, slot: str, result, started: str, finished: str,
            log_lines: list[str] | None = None) -> None:
    """Record one engine's pass. Reads the run; asks the operator for nothing.

    The whole RunResult is kept, not just its numbers: the evidence files are generated from it
    on this screen, so what is downloaded is the run in front of the reader rather than
    whatever a shared output directory happens to hold.
    """
    meta = result.meta
    # The rows this engine hands in (submittable, not placeholders) — the same set as its
    # evidence file. "Provisions exported" is counted per provision over these, which is the
    # template's unit; `provisions` stays the number READ, a different figure.
    rows = [m for m in engine_compare.exported(result.mappings)
            if m.law_name not in PLACEHOLDER_LAW_NAMES and not is_absence(m)]
    n_exported, n_new = engine_compare.provision_counts(rows)
    state["runs"][slot] = {
        "model": meta.model_version or meta.llm_provider,
        "provider": meta.llm_provider,
        "run_id": meta.run_id,
        "start": started, "end": finished,
        "elapsed_s": meta.processing_time_seconds,
        "elapsed_min": meta.processing_time_seconds / 60.0,
        "cost_usd": float((meta.cost or {}).get("total_usd", 0.0)),
        "documents": meta.docs_discovered,
        "fetched": meta.docs_fetched,
        "provisions": meta.provisions_extracted,
        "rows": len(rows),
        "exported": n_exported,
        "review": sum(1 for m in rows if m.review_status.value == "pending_review"),
        "new": n_new,
        # what the run's own log reported as going wrong — section 4 of the note quotes it
        "issues": live_note.run_issues(log_lines),
        "result": result,
    }
    a, b = state["runs"].get("A"), state["runs"].get("B")
    if a and b:                      # each engine's unique finds, computed not counted by hand
        # Per PROVISION, not per (indicator, law, article): a provision both engines found but
        # mapped to different indicators is a disagreement, not two independent finds.
        cmp = engine_compare.compare(a["result"].mappings, b["result"].mappings)
        s = engine_compare.summary(cmp)
        state["compare"] = {"rows": cmp, "summary": s}
        a["only"], b["only"] = s["a_only"], s["b_only"]
    else:
        state.pop("compare", None)


def capture_failure(state: dict, slot: str, error: BaseException, started: str, finished: str,
                    log_lines: list[str] | None = None) -> None:
    """Record a pass that stopped with an error. Zero rows, the error itself and the log's own
    failure lines are kept, so the note reports the break instead of an engine that never ran."""
    try:
        elapsed = (datetime.fromisoformat(finished) - datetime.fromisoformat(started)).total_seconds()
    except (TypeError, ValueError):
        elapsed = 0.0
    eng = state["engines"][slot]
    state["runs"][slot] = {
        "model": eng.get("model", ""), "provider": eng.get("provider", ""), "run_id": "",
        "start": started, "end": finished, "elapsed_s": elapsed, "elapsed_min": elapsed / 60.0,
        "cost_usd": 0.0, "documents": 0, "fetched": 0, "provisions": 0, "rows": 0,
        "exported": 0, "review": 0, "new": 0,
        "failed": f"{type(error).__name__}: {error}",
        "issues": live_note.run_issues(log_lines), "result": None,
    }
    state.pop("compare", None)


def from_stored(run_a: str, run_b: str) -> dict:
    """The same comparison, from two results already in the store. Only the topics both runs
    covered are compared; a topic one of them never ran is not a difference between models."""
    from backend.schemas import RunResult                           # noqa: PLC0415
    metas = [db.get_run(run_a), db.get_run(run_b)]
    common = sorted(set(metas[0].pillars) & set(metas[1].pillars))
    state = new_state(metas[0].economy.value, common[0] if common else None)
    state["brief"]["pillars"] = common
    for slot, meta in zip("AB", metas):
        rows = [m for m in db.list_mappings(run_id=meta.run_id) if m.pillar in common]
        state["engines"][slot] = {"provider": meta.llm_provider, "model": meta.model_version}
        capture(state, slot, RunResult(meta=meta, mappings=rows), meta.started_at,
                meta.finished_at or meta.started_at)
    return state


def same_documents(state: dict) -> bool:
    """Did both passes read the same documents? True by construction for a comparison run here."""
    urls = [{d.source_url for d in state["runs"][s]["result"].meta.documents} for s in "AB"]
    return urls[0] == urls[1]


# ── the screen ───────────────────────────────────────────────────────────────────────
_ROWS = [("Provisions in the result", "exported", "{}", "{:+d}"),
         ("Found only by this model", "only", "{}", None),
         ("Rows that need a check", "review", "{}", "{:+d}"),
         ("Documents downloaded", "fetched", "{}", None),
         ("Time, minutes", "elapsed_min", "{:.1f}", "{:+.1f}"),
         ("Cost, US$", "cost_usd", "{:.2f}", "{:+.2f}")]


def table_html(state: dict) -> str:
    a, b = state["runs"]["A"], state["runs"]["B"]
    body = "".join(
        f"<tr><td>{label}</td><td>{fmt.format(a.get(key, 0))}</td><td>{fmt.format(b.get(key, 0))}"
        f"</td><td>{_diff(a, b, key, diff) if diff else ''}</td></tr>"
        for label, key, fmt, diff in _ROWS)
    names = [html.escape(enginebench.model_name(state["engines"][s]["provider"],
                                                state["runs"][s]["model"])) for s in "AB"]
    return (f'<table class="cmp"><thead><tr><th></th><th scope="col">Model A<br>{names[0]}</th>'
            f'<th scope="col">Model B<br>{names[1]}</th><th scope="col">Difference<br>B minus A</th>'
            f'</tr></thead><tbody>{body}</tbody></table>')


def verdict_line(s: dict) -> str:
    """The answer in one sentence, before any table."""
    n = s["provisions"]
    if not n:
        return "Neither model found a provision"
    agree = s["identical"]
    if agree == n:
        return f"The two models agree on all {n} provisions"
    return f"The two models agree fully on {agree} of {n} provisions"


def result(state: dict) -> None:
    a, b = state["runs"].get("A"), state["runs"].get("B")
    if not (a and b and a.get("result") and b.get("result")):
        return
    theme.inject_style(CSS)
    s = state["compare"]["summary"]
    brief = state["brief"]
    shell.heading(verdict_line(s))
    st.markdown(f'<p class="vt-small">{html.escape(brief["economy"])}, topic {", ".join(map(str, brief.get("pillars") or [brief["pillar"]]))}. '
                f'{html.escape(provision_sentence(s))}</p>', unsafe_allow_html=True)
    if not same_documents(state):
        st.warning("These two analyses did not read the same documents, so part of the "
                   "difference comes from what the portals returned, not from the models. "
                   "Run both models above to compare them on the same documents.")
    st.markdown(table_html(state), unsafe_allow_html=True)

    rows = engine_compare.table(state["compare"]["rows"])
    shell.heading("Provision by provision")
    only_diff = st.toggle("Show only the differences", value=True, key="cmp_only_diff")
    if only_diff:
        rows = [r for r in rows if r["What differs"] != "No difference"]
    if rows:
        st.dataframe(rows, hide_index=True, width="stretch", column_order=[
            "Law name", "Article (engine A)", "Article (engine B)", "Found by",
            "Indicators (engine A)", "Indicators (engine B)", "What differs"],
            column_config={"Article (engine A)": "Article, model A",
                           "Article (engine B)": "Article, model B",
                           "Indicators (engine A)": "Indicators, model A",
                           "Indicators (engine B)": "Indicators, model B"})
    else:
        st.caption("No differences.")

    from backend.export import csv_text                              # noqa: PLC0415
    from backend.export.json_export import build_payload             # noqa: PLC0415
    stem = f"VeriTrade_{brief['code'] or 'XX'}_P{brief['pillar'] or ''}"
    shell.heading("Download")
    c = st.columns(4)
    c[0].download_button("Every provision, both models (CSV)", provision_comparison(state),
                         f"{stem}_comparison.csv", "text/csv", width="stretch",
                         icon=":material/download:", key="cmp_dl_rows")
    c[1].download_button("Totals (CSV)", engine_comparison(state), f"{stem}_totals.csv",
                         "text/csv", width="stretch", key="cmp_dl_totals")
    for col, slot in ((c[2], "A"), (c[3], "B")):
        res = state["runs"][slot]["result"]
        col.download_button(f"Result of model {slot} (CSV)",
                            csv_text(res.mappings, meta=res.meta),
                            f"{stem}_model{slot}{run_reach.file_tag(run_reach.of(res.meta))}.csv", "text/csv", width="stretch",
                            key=f"cmp_dl_{slot}")
    with st.expander("Full traces (JSON)"):
        for slot in "AB":
            st.download_button(f"Trace of model {slot}", json.dumps(
                build_payload(state["runs"][slot]["result"]), indent=2, ensure_ascii=False),
                f"{stem}_model{slot}.json", "application/json", key=f"cmp_json_{slot}")


def _start_form(user) -> None:
    from backend.schemas import Economy                              # noqa: PLC0415
    codes = sorted((e.value for e in Economy), key=econ_label)
    choices = enginebench.model_choices()
    labels = [enginebench.model_name(*c) for c in choices]

    def _index(provider, model, fallback):
        return choices.index((provider, model)) if (provider, model) in choices else fallback

    c = st.columns([1, 1.2, 1.4, 1.4])
    econ = st.session_state.get("economy")
    economy = c[0].selectbox("Country", codes, format_func=econ_label, key="cmp_econ",
                             index=codes.index(econ) if econ in codes else 0)
    pillar = c[1].selectbox("Topic", list(range(1, 13)), format_func=home.topic_label,
                            index=(st.session_state.get("pillar") or 6) - 1, key="cmp_pillar")
    first = c[2].selectbox("Model A", range(len(choices)), format_func=labels.__getitem__,
                           index=_index(settings.declared_engine_a_provider,
                                        settings.declared_engine_a_model, 0), key="cmp_a")
    second = c[3].selectbox("Model B", range(len(choices)), format_func=labels.__getitem__,
                            index=_index(settings.declared_engine_b_provider,
                                         settings.declared_engine_b_model, 0), key="cmp_b")
    problems = [p for p in dict.fromkeys(enginebench.problem(choices[i][0]) for i in (first, second))
                if p]
    for p in problems:
        st.warning(f"{p} Add it under Engines and settings, then come back.")
    if first == second:
        st.info("Both sides are the same model. That shows how much one model varies from run "
                "to run, not a difference between two.")
    if st.button("Run both models", type="primary", key="cmp_run", disabled=bool(problems)):
        passes = [runner.Pass(slot, *choices[i], enginebench.key_for(choices[i][0]))
                  for slot, i in (("A", first), ("B", second))]
        try:
            runner.start(user, kind="compare", economy=economy, pillars=[pillar], passes=passes,
                         ocr_provider=enginebench.current_ocr(), use_samples=False,
                         use_result_cache=False, scoring_enabled=False,
                         translation_enabled=settings.translation_enabled)
        except (PermissionError, RuntimeError) as e:
            st.error(str(e))
            return
        st.session_state.pop("cmp_state", None)
        st.rerun()
    st.caption("Both results are stored like any other analysis. A researcher who opens this "
               "country and topic sees the newest one, which will be model B's.")


def _stored_form() -> None:
    runs = [r for r in db.list_runs(limit=300) if r["finished_at"]]
    by_econ: dict[str, list[dict]] = {}
    for r in runs:
        by_econ.setdefault(r["economy"], []).append(r)
    by_econ = {k: v for k, v in by_econ.items() if len(v) > 1}
    if not by_econ:
        st.markdown('<p class="vt-small">This needs two finished analyses of the same country. '
                    'No country has two yet.</p>', unsafe_allow_html=True)
        return
    c = st.columns([1, 1.6, 1.6, .8], vertical_alignment="bottom")
    econ = c[0].selectbox("Country", sorted(by_econ, key=econ_label), format_func=econ_label,
                          key="cmp_s_econ")
    mine = by_econ[econ]

    def _label(i):
        r = mine[i]
        topics = ", ".join(str(p) for p in stored.pillars_of(r))
        meta = db.get_run(r["run_id"])
        name = enginebench.model_name(meta.llm_provider, meta.model_version) if meta else ""
        return f"{when_text(r['finished_at'])}, topic {topics}, {name}"

    a = c[1].selectbox("Model A", range(len(mine)), index=1, format_func=_label, key="cmp_s_a")
    b = c[2].selectbox("Model B", range(len(mine)), index=0, format_func=_label, key="cmp_s_b")
    shared = set(stored.pillars_of(mine[a])) & set(stored.pillars_of(mine[b]))
    if c[3].button("Compare", key="cmp_s_go", width="stretch", disabled=a == b or not shared):
        st.session_state["cmp_state"] = from_stored(mine[a]["run_id"], mine[b]["run_id"])
        st.rerun()
    if a != b and not shared:
        st.caption("These two analyses covered different topics, so there is nothing to compare.")


def render(user) -> None:
    if not auth.can_run(user):
        return
    shell.lead("Model A searches the portals and downloads the laws. Model B then reads exactly "
               "the same documents, so any difference between the two results comes from the model.")
    job = runner.current(user.user_id)
    if job and not job.done:
        if job.kind == "compare":
            shell.heading(job.label)
            theme.inject_style(runner.runview.CSS)
            runner.progress(job)
        else:
            st.info(f"An analysis is running ({job.label}). Two models can be compared once it "
                    f"has finished.")
        return
    _start_form(user)
    with st.expander("Compare two results that are already stored"):
        _stored_form()
    if job and job.kind == "compare":
        if job.error:
            runner.error_box(job)
        elif "cmp_state" not in st.session_state:
            st.session_state["cmp_state"] = job.compare
    state = st.session_state.get("cmp_state")
    if state:
        st.markdown('<hr class="vt-rule">', unsafe_allow_html=True)
        result(state)
