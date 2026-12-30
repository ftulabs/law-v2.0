"""Analyses run in the background, and stay running when you look at something else.

The run used to be a loop inside the page script: open another screen and the loop died, so
the finished result was never filed or exported. Here a run is a `Job` owned by the process.
The worker thread files the result itself; any screen can look at the job, and one section
(`progress`) redraws the five stages while someone is watching.

`start()` is the only way to begin a run from the interface, and it refuses anyone who may
not run, whatever a page or a session says.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone

import streamlit as st

from backend import auth
from backend.pipeline import orchestrator
from backend.rdtii import selection
from backend.schemas import ECONOMY_UN_NAME, Economy

from . import runview


@dataclass
class Pass:
    """One model's go at the work. A plain analysis has one; a comparison has two."""
    slot: str
    llm_provider: str
    llm_model: str | None = None
    llm_api_key: str | None = field(default=None, repr=False)


@dataclass
class Job:
    user_id: str
    kind: str                          # "run" | "compare"
    economy: str
    pillars: list[int]
    passes: list[Pass]
    ocr_provider: str
    options: dict = field(default_factory=dict)
    indicators: list[str] | None = None    # None: all of the pillars
    started: str = ""
    view: dict = field(default_factory=runview.new_state)
    log: list[str] = field(default_factory=list)
    current: str = "A"
    run_id: str | None = None
    served_from_cache: str | None = None
    reach: object | None = None        # schemas.RunReach of the last pass
    compare: dict | None = None        # frontend/compare.py state, for kind == "compare"
    error: BaseException | None = None
    done: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def label(self) -> str:
        return (f"{ECONOMY_UN_NAME.get(self.economy, self.economy)}, "
                + selection.label(self.pillars, self.indicators))

    def note(self, line: str) -> None:
        """The pipeline's log. Called from its worker pools, hence the lock."""
        with self.lock:
            self.log.append(line)
            runview.absorb(self.view, line)

    def snapshot(self) -> tuple[str, str, list[str]]:
        with self.lock:
            return runview.track_html(self.view), runview.streams_html(self.view), list(self.log)


#: One job per account. It belongs to the process, not to a browser tab: closing the tab does
#: not stop the run, and opening the app again finds it.
_JOBS: dict[str, Job] = {}
_GUARD = threading.Lock()


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def current(user_id: str) -> Job | None:
    return _JOBS.get(user_id)


def running(user_id: str) -> Job | None:
    job = _JOBS.get(user_id)
    return job if job and not job.done else None


def any_running() -> bool:
    return any(not job.done for job in list(_JOBS.values()))


def clear(user_id: str) -> None:
    """Forget a finished job. The result it filed is untouched."""
    with _GUARD:
        job = _JOBS.get(user_id)
        if job and job.done:
            del _JOBS[user_id]


def start(user, *, kind: str, economy: str, pillars: list[int], passes: list[Pass],
          ocr_provider: str, indicators: list[str] | None = None, **options) -> Job:
    if not auth.can_run(user):
        raise PermissionError("This account may read and check results, not run analyses.")
    job = Job(user_id=user.user_id, kind=kind, economy=economy, pillars=list(pillars),
              passes=passes, ocr_provider=ocr_provider, options=options, started=now(),
              indicators=indicators or None)
    with _GUARD:
        old = _JOBS.get(user.user_id)
        if old and not old.done:
            raise RuntimeError("An analysis is already running. Wait for it to finish.")
        _JOBS[user.user_id] = job
    threading.Thread(target=_work, args=(job,), daemon=True).start()
    return job


def _file(job: Job, result) -> None:
    """Attribute the run to the account and write its files."""
    from backend.export import (export_by_law_csv, export_csv, export_json,   # noqa: PLC0415
                                export_scored_csv)
    from backend.storage import db                                          # noqa: PLC0415
    db.claim_run(result.meta.run_id, job.user_id)
    export_csv(result.mappings, result.meta.run_id, meta=result.meta)
    export_by_law_csv(result.mappings, result.meta.run_id, meta=result.meta)
    export_json(result)
    if any(m.raw_score is not None for m in result.mappings):
        export_scored_csv(result.mappings, result.meta.run_id, meta=result.meta)


def _work(job: Job) -> None:
    """The worker thread. It never touches Streamlit: a value read from the browser session in
    here comes back empty, which once turned a second pass into a fresh crawl."""
    from . import compare                                                   # noqa: PLC0415
    reuse_docs = first_reach = None
    try:
        if job.kind == "compare":
            job.compare = compare.new_state(job.economy, job.pillars[0], job.passes)
        for p in job.passes:
            job.current, began = p.slot, now()
            with job.lock:
                job.view = runview.new_state()
                line_from = len(job.log)
            try:
                result = orchestrator.run_pipeline(
                    Economy(job.economy), job.pillars, log=job.note, top_k=5,
                    **({"indicators": job.indicators} if job.indicators else {}),
                    ocr_provider=job.ocr_provider, llm_provider=p.llm_provider,
                    llm_model=p.llm_model or None, llm_api_key=p.llm_api_key or None,
                    reuse_documents=reuse_docs, first_reach=first_reach, **job.options)
            except Exception as e:  # noqa: BLE001 - filed against its model, then reported
                if job.compare is not None:
                    compare.capture_failure(job.compare, p.slot, e, began, now(),
                                            log_lines=job.log[line_from:])
                raise
            _file(job, result)
            job.run_id = result.meta.run_id
            job.reach = result.meta.reach
            waiting = sum(m.review_status.value == "pending_review" for m in result.mappings)
            with job.lock:
                job.view["sub"] = f"{len(result.mappings)} rows recorded, {waiting} need a check"
            job.served_from_cache = getattr(result.meta, "served_from_cache", None)
            if job.compare is not None:
                compare.capture(job.compare, p.slot, result, began, now(),
                                log_lines=job.log[line_from:])
                # The second model reads the very same documents and contacts no portal.
                reuse_docs, first_reach = list(result.meta.documents), result.meta.reach
    except Exception as e:  # noqa: BLE001 - shown on the run screen
        job.error = e
        with job.lock:
            job.view["now"] = "The run stopped early"
            job.view["sub"] = "the reason is below; the technical log has the detail"
    finally:
        job.done = True


@st.fragment(run_every=1.0)
def progress(job: Job) -> None:
    """The five stages, redrawn every second for as long as this screen is open."""
    if job.done:
        st.rerun()
    track, streams, log = job.snapshot()
    if len(job.passes) > 1:
        name = "first" if job.current == "A" else "second"
        st.markdown(f'<p class="vt-small">Working with the {name} of two models: '
                    f'<b>{runview._esc(_pass(job).llm_model or _pass(job).llm_provider)}</b></p>',
                    unsafe_allow_html=True)
    st.markdown(track, unsafe_allow_html=True)
    st.markdown(streams, unsafe_allow_html=True)
    with st.expander("Technical log"):
        st.code("\n".join(log[-400:]) or "Nothing written yet.", language=None)


def _pass(job: Job) -> Pass:
    return next(p for p in job.passes if p.slot == job.current)


def error_box(job: Job) -> None:
    st.error(f"**{job.label} did not finish.** {type(job.error).__name__}: {job.error}")
    with st.expander("Technical log"):
        st.code("\n".join(job.log[-400:]) or "Nothing was written.", language=None)


@st.fragment(run_every=5.0)
def menu_line(user_id: str) -> None:
    """One line under the left menu while something runs, on every screen."""
    job = current(user_id)
    if job is None:
        return
    if not job.done:
        st.caption(f"Running: {job.label}. {job.view['now']}")
    elif job.error:
        st.caption(f"Did not finish: {job.label}")
    else:
        st.caption(f"Finished: {job.label}")
