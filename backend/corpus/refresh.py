"""The periodic check of the law library: search again, download again, keep what changed.

One check covers one economy: find its laws the way an analysis does, add the ones already known,
ask the source of each for its text again, and store a new version only where the ARTICLES differ.
Nothing is graded: no language model and no paid service is used (`_free_only`).

Three rules hold whatever a portal does on the day:
  - a stored text is replaced only by a text that is a law (not by a failure, a page without
    articles, or a law with a volume missing);
  - a law today's search does not return is still checked at its own address, never deleted;
  - one check runs at a time, over all processes: a row in the database is the lock, renewed
    while the work goes on, so a dead process frees it by itself.

Interface: `start`, `stop` and `save_schedule` (administrators only), `overview`, `active`, `history`.
Command line: `python -m backend.corpus.cli refresh --economy XX | --due`.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
import uuid
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from sqlalchemy import Column, Integer, String, Table, Text, func, insert, or_, select, update

from ..config import ROOT, settings
from ..schemas import DiscoveredDoc, DocFormat, Economy
from ..storage.engine import get_engine, metadata
from . import store

Log = Callable[[str], None]
_LOG = logging.getLogger(__name__)

corpus_refresh = Table(
    "corpus_refresh", metadata,
    Column("run_id", String, primary_key=True),
    Column("economy", String, index=True),
    Column("trigger", String),               # manual | schedule
    Column("started_by", String),
    Column("status", String, index=True),    # running | done | failed | interrupted
    Column("started_at", String, index=True), Column("finished_at", String),
    Column("beat_at", String),               # renewed while the process lives
    Column("stage", Text), Column("current", Integer), Column("total", Integer),
    Column("n_new", Integer), Column("n_changed", Integer),
    Column("n_unchanged", Integer), Column("n_failed", Integer),
    Column("error", Text), Column("detail_json", Text),
)
#: The schedule, and the lock (value = the run that holds it, at = its last sign of life).
corpus_setting = Table(
    "corpus_setting", metadata,
    Column("name", String, primary_key=True), Column("value", Text), Column("at", String),
)

BEAT_SECONDS, STALE_SECONDS = 20, 180
OUTCOMES = ("new", "changed", "unchanged", "failed")
_LOCK, _SCHEDULE = "refresh_lock", "refresh_schedule"
#: These disallow automatic reading; an address there is never asked, wherever it came from.
_NEVER_ASKED = ("flk.npc.gov.cn", "sousuo.www.gov.cn", "sousuoht.www.gov.cn")
_LOCAL_READERS = ("rapidocr", "paddle", "tesseract", "markitdown", "mock")


class Busy(RuntimeError):
    """Another check, or an analysis, is running."""


# ─────────────────────────── the run record and the lock ───────────────────────────
def _ago(seconds: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat(timespec="seconds")


def _write(*statements) -> int:
    """Run the statements in one transaction; the row count of the last."""
    def go():
        with get_engine().begin() as c:
            for s in statements:
                n = c.execute(s).rowcount
        return n
    return store._retry_write(go)


def prepare() -> None:
    """The tables exist after this, also on a new installation."""
    store.init()


def _claim(economy: str, trigger: str, by: str = "") -> str:
    """Take the lock and open the run record, in one transaction. Raises Busy."""
    store.init()
    run_id, ts, L, R = "chk-" + uuid.uuid4().hex[:10], store.now(), corpus_setting, corpus_refresh

    def go():
        with get_engine().begin() as c:
            c.execute(store._upsert(L, {"name": _LOCK}, ["name"]))
            taken = c.execute(update(L).where(L.c.name == _LOCK, or_(
                L.c.value.is_(None), L.c.at < _ago(STALE_SECONDS))).values(value=run_id, at=ts))
            if not taken.rowcount:
                return False
            c.execute(update(R).where(R.c.status == "running").values(status="interrupted"))
            c.execute(insert(R).values(
                run_id=run_id, economy=economy, trigger=trigger, started_by=by, status="running",
                started_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                beat_at=ts, stage="Starting", current=0, total=0,
                n_new=0, n_changed=0, n_unchanged=0, n_failed=0))
            return True
    if not store._retry_write(go):
        raise Busy("A check is already running. Only one runs at a time.")
    return run_id


def _beat(run_id: str) -> bool:
    """Renew the lock; False when it is no longer ours (this process was asleep too long)."""
    ts, L = store.now(), corpus_setting
    return bool(_write(
        update(corpus_refresh).where(corpus_refresh.c.run_id == run_id).values(beat_at=ts),
        update(L).where(L.c.name == _LOCK, L.c.value == run_id).values(at=ts)))


def _set(run_id: str, **values) -> None:
    _write(update(corpus_refresh).where(corpus_refresh.c.run_id == run_id).values(**values))


def _close(run_id: str, status: str, error: str | None = None, **values) -> None:
    """End the run if it is still open, and free the lock if it is still ours."""
    R, L = corpus_refresh, corpus_setting
    _write(update(R).where(R.c.run_id == run_id, R.c.status == "running").values(
               status=status, error=error, finished_at=store.now(), **values),
           update(L).where(L.c.name == _LOCK, L.c.value == run_id).values(value=None))


@contextmanager
def _alive(run_id: str):
    """Signs of life from a thread, so one long scanned law does not look like a dead process.
    Yields an event that is set when the lock was lost."""
    stop, lost = threading.Event(), threading.Event()

    def loop():
        while not stop.wait(BEAT_SECONDS):
            try:
                if not _beat(run_id):
                    lost.set()
                    return
            except Exception:  # noqa: BLE001 - a busy database; the next beat tries again
                pass
    threading.Thread(target=loop, daemon=True).start()
    try:
        yield lost
    finally:
        stop.set()


def _run(row) -> dict:
    r = dict(row._mapping)
    if r["status"] == "running" and (r["beat_at"] or "") < _ago(STALE_SECONDS):
        r["status"] = "interrupted"
    r["detail"] = json.loads(r.pop("detail_json", None) or "{}")
    return r


def history(economy: str | None = None, limit: int = 20) -> list[dict]:
    q = select(corpus_refresh).order_by(corpus_refresh.c.started_at.desc(),
                                        corpus_refresh.c.run_id).limit(limit)
    if economy:
        q = q.where(corpus_refresh.c.economy == economy)
    with get_engine().connect() as c:
        return [_run(r) for r in c.execute(q)]


def active() -> dict | None:
    """The check that is running now, in whichever process."""
    q = select(corpus_refresh).where(corpus_refresh.c.status == "running")
    with get_engine().connect() as c:
        return next((r for r in map(_run, c.execute(q)) if r["status"] == "running"), None)


# ─────────────────────────── one check ───────────────────────────
@contextmanager
def _free_only():
    """Blank every paid service: the search API, the cloud reader and the vision model that
    stands in for a missing reader. A scan no local reader can read is reported as failed."""
    off = {"serper_api_key": "", "azure_vision_endpoint": "", "azure_vision_key": "",
           "vlm_ocr_auto_fallback": False, "vlm_ocr_model": "", "vlm_ocr_api_key": ""}
    if settings.ocr_provider not in _LOCAL_READERS:
        off["ocr_provider"] = "rapidocr"
    before = {k: getattr(settings, k) for k in off}
    for k, v in off.items():
        setattr(settings, k, v)
    try:
        yield
    finally:
        for k, v in before.items():
            setattr(settings, k, v)


def _discover(economy: Economy, log: Log) -> tuple[list[DiscoveredDoc], list[str]]:
    """(laws found today for both pillars, what the search could not reach)."""
    from ..pipeline import discovery, portal
    docs, gaps = {}, []
    for pillar in (6, 7):
        portal.open_ledger()
        try:
            for d in discovery.discover_live(economy, pillar, log=log):
                docs.setdefault(d.source_url, d)
        except Exception as e:  # noqa: BLE001 - the known laws are still checked
            log(f"[refresh] search for pillar {pillar} failed: {type(e).__name__}: {e}")
            gaps.append(f"The search for topic {pillar} stopped early.")
        gaps += [f"{host} did not answer {lost} of {asked} requests while searching topic {pillar}."
                 for host, (asked, lost) in portal.ledger().pages.items() if lost]
    return list(docs.values()), gaps


def _known(economy: str) -> tuple[dict[str, dict], list[DiscoveredDoc]]:
    """(stored laws by address, documents of the stored laws and of the latest analyses)."""
    from ..storage import db
    from ..storage.engine import documents
    from ..storage.verdicts import canonical_url
    from .build import _doc_for
    laws, docs = {}, []
    for law in store.list_laws(economy):
        laws[canonical_url(law["source_url"])] = law
        try:
            docs.append(DiscoveredDoc.model_validate_json(law["catalogue_json"] or ""))
        except ValueError:                          # a row of the catalogue sweep
            docs.append(_doc_for(law, law.get("body_url") or "", DocFormat.HTML))
    runs = {r["run_id"] for p in (6, 7)
            for r in (db.latest_run_for(economy, p), *db.runs_behind(economy, p).values()) if r}
    with get_engine().connect() as c:
        for (blob,) in c.execute(select(documents.c.doc_json).where(documents.c.run_id.in_(runs))):
            docs.append(DiscoveredDoc.model_validate_json(blob))
    for d in docs:
        d.local_path, d.volumes, d.raw_text = None, [], None
    return laws, [d for d in docs if d.source_url.startswith("http")]


def _good_versions(economy: str) -> dict[str, dict]:
    """law_id -> the version in use: split into articles and not superseded."""
    V = store.corpus_version
    q = (select(V).where(V.c.economy == economy, V.c.state == "split", V.c.superseded_by.is_(None))
         .order_by(V.c.updated_at))
    with get_engine().connect() as c:
        return {r.law_id: dict(r._mapping) for r in c.execute(q)}


_KIND = {"refused": "The website refused the download", "unreachable": "The website did not answer",
         "unavailable": "The document is no longer at this address"}


class _NotReceived(Exception):
    """Why a law's text could not be taken over, in words for the administrator."""


def _receive(doc: DiscoveredDoc, body_url: str | None) -> str:
    """Download the whole law onto `doc`; its content hash."""
    from ..pipeline import fetch, volumes
    if doc.local_path and Path(doc.local_path).is_file():        # the search brought the text
        return hashlib.sha256(Path(doc.local_path).read_bytes()).hexdigest()
    ask = body_url or doc.source_url
    if any((urlsplit(u).hostname or "").endswith(_NEVER_ASKED) for u in (ask, doc.source_url)):
        raise _NotReceived("This website does not allow automatic reading")
    if fetch.text_came_with_search(ask):
        raise _NotReceived("The website gives this text only through its search, which did not "
                           "return it this time")
    said: list[str] = []
    probe = doc.model_copy(update={"source_url": ask})
    body = volumes.fetch_body(probe, log=lambda m: said.append(str(m)))
    if body.missing or not body.parts:
        kind, why = next((w for w in map(fetch.why_missing, body.missing + [ask]) if w), ("", ""))
        text = _KIND.get(kind, "The download failed")
        why = why or (said[-1].replace("[fetch] ", "")[:120] if said else "")
        if body.parts:
            text = (f"{len(body.missing)} of {len(body.missing) + len(body.parts)} parts of this "
                    f"law did not arrive. {text}")
        raise _NotReceived(f"{text} ({why})" if why else text)
    doc.local_path, doc.fmt, doc.volumes = probe.local_path, probe.fmt, probe.volumes
    return body.sha256


def _texts(rows) -> dict[str, Counter]:
    """article -> its texts. Spacing is layout, not wording."""
    out: dict[str, Counter] = defaultdict(Counter)
    for label, text in rows:
        out[label or ""][re.sub(r"\s+", " ", text or "").strip()] += 1
    return out


def compare(old: list[tuple], new: list[tuple]) -> dict[str, list[str]]:
    """{added, removed, reworded: article labels} between two lists of (article, text)."""
    a, b = _texts(old), _texts(new)
    out: dict[str, list[str]] = {"added": [], "removed": [], "reworded": []}
    for label in dict.fromkeys([*b, *a]):
        gone, came = (a[label] - b[label]).total(), (b[label] - a[label]).total()
        both = min(gone, came)
        out["reworded"] += [label] * both
        out["added"] += [label] * (came - both)
        out["removed"] += [label] * (gone - both)
    return out


def _as_rows(provisions) -> list[tuple]:
    return [(p.article_section, p.verbatim_snippet) for p in provisions]


def _resplit_stored(doc: DiscoveredDoc, version: dict, ocr):
    """The stored file split by TODAY's code, or None. Without it an improvement to the splitter
    would be announced as an amendment of every law whose file differs by a timestamp."""
    from ..pipeline.volumes import read_document
    path = Path(version.get("body_path") or "")
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != version["content_sha256"]:
        return None                                 # gone, or a law of several files
    old = doc.model_copy(update={"local_path": str(path), "fmt": DocFormat(version["fmt"]),
                                 "volumes": []})
    return read_document(old, ocr_provider=ocr)[2]


def _check_one(doc: DiscoveredDoc, law: dict | None, version: dict | None, ocr,
               seen: dict[str, str]) -> dict | None:
    """Check one law and store what changed. None: the same file as another law of this check."""
    from ..pipeline import fetch
    from ..pipeline.volumes import read_document
    from .build import _looks_like_a_shell
    from .version import version_signal
    economy = doc.economy.value
    lid = law["law_id"] if law else store.law_id(economy, doc.source_url)
    # AU's stored address names ONE dated compilation; the landing page leads to the latest.
    sha = _receive(doc, law.get("body_url") if law and economy != "AU" else None)
    if seen.setdefault(sha, lid) != lid and not version:
        return None
    if version and version["content_sha256"] == sha:
        return {"outcome": "unchanged", "law_id": lid}

    text, metrics, provisions = read_document(doc, ocr_provider=ocr)
    held = store.provision_rows(version["version_id"]) if version else []
    no_law = _looks_like_a_shell(provisions, len(text))
    numbered = bool(held) and not held[0]["article_section"].startswith(("(passage", "(document)"))
    if not no_law and numbered and doc.split_state != "units":
        no_law = "its articles are gone"
    if no_law:
        for path in filter(None, doc.volumes or [doc.local_path]):
            fetch.forget_body(hashlib.sha256(Path(path).read_bytes()).hexdigest())
        raise _NotReceived("What arrived is a web page or an unreadable file, not the text of the law")

    diff = None
    if version:
        diff = compare([(r["article_section"], r["text"]) for r in held], _as_rows(provisions))
        if any(diff.values()):
            again = _resplit_stored(doc, version, ocr)
            if again:
                diff = compare(_as_rows(again), _as_rows(provisions))
                if not any(diff.values()):          # our splitting improved, the law did not change
                    n = store.save_provisions(version["version_id"], economy, again)
                    store.set_state(version["version_id"], "split", provisions_n=n,
                                    extraction_version=store.EXTRACTION_VERSION)
        if not any(diff.values()):
            return {"outcome": "unchanged", "law_id": lid}

    name = provisions[0].law_name or doc.law_name or doc.title
    if not law:
        law = {"law_id": lid, "economy": economy, "portal": doc.portal, "title": name,
               "law_number": doc.law_number, "source_url": doc.source_url,
               "collection": doc.document_family, "status": "active",
               "catalogue_json": doc.model_dump_json(exclude={"local_path", "volumes", "raw_text"})}
        store.save_laws([law])
    key, amended = version_signal(law)
    # Named by content, not by the portal's date: a text corrected without a new date would
    # otherwise overwrite the version it replaces. Articles first: a version is current the
    # moment its row says so.
    vid = store.version_id(lid, None, sha)
    n = store.save_provisions(vid, economy, provisions)
    store.save_version({
        "version_id": vid, "law_id": lid, "economy": economy, "version_key": key,
        "amendment_date": amended or doc.amendment_date, "content_sha256": sha,
        "body_path": doc.local_path, "fmt": doc.fmt.value, "fetched_at": store.now(),
        "bytes": sum(Path(p).stat().st_size for p in filter(None, doc.volumes or [doc.local_path])),
        "pages": metrics.pages, "chars": len(text), "ocr_used": int(bool(metrics.used)),
        "ocr_provider": metrics.provider, "cer": metrics.cer, "provisions_n": n, "state": "split",
        "extraction_version": store.EXTRACTION_VERSION, "superseded_by": None, "error": None})
    out = {"outcome": "changed" if version else "new", "law_id": lid, "title": name, "articles": n}
    if diff:
        out.update({k: len(v) for k, v in diff.items()},
                   examples={k: list(dict.fromkeys(v))[:8] for k, v in diff.items() if v})
    return out


def _work(run_id: str, economy: str, limit: int | None, lost: threading.Event, log: Log) -> dict:
    from ..providers import get_ocr_provider
    from ..storage.verdicts import canonical_url
    _set(run_id, stage="Searching the official websites")
    found, gaps = _discover(Economy(economy), log)
    laws, known = _known(economy)
    todo: dict[str, DiscoveredDoc] = {}
    for d in [*found, *known]:                      # today's finding wins over the stored record
        todo.setdefault(canonical_url(d.source_url), d)
    docs = list(todo.items())[:limit]
    log(f"[refresh] {economy}: {len(found)} found today, {len(todo)} to check with the known ones")
    if not docs:
        raise RuntimeError("The search returned no law, and none is stored yet. " + " ".join(gaps))

    versions, ocr = _good_versions(economy), get_ocr_provider(economy=economy)
    counts, items, seen = Counter(), [], {}

    def keep():         # as it goes: after an interruption the next check finds these unchanged
        _set(run_id, detail_json=json.dumps({"items": items, "gaps": gaps}, ensure_ascii=False),
             **{f"n_{k}": counts[k] for k in OUTCOMES})

    for n, (url, doc) in enumerate(docs, 1):
        if lost.is_set():
            raise RuntimeError("It was stopped, or this computer was asleep for several minutes.")
        name = doc.law_name or doc.title
        _set(run_id, stage=name[:160], current=n - 1, total=len(docs),
             **{f"n_{k}": counts[k] for k in OUTCOMES})
        law = laws.get(url)
        try:
            got = _check_one(doc, law, versions.get(law["law_id"]) if law else None, ocr, seen)
        except Exception as e:  # noqa: BLE001 - one law must not end the check
            why = str(e) if isinstance(e, _NotReceived) else f"The text could not be read ({e})"
            got = {"outcome": "failed", "reason": why[:300],
                   "kept": bool(law and law["law_id"] in versions)}
        if got is None:
            log(f"[refresh] {n}/{len(docs)} same file as another law: {name[:80]}")
            continue
        counts[got["outcome"]] += 1
        log(f"[refresh] {n}/{len(docs)} {got['outcome']}: {name[:80]} {got.get('reason', '')}")
        if got["outcome"] != "failed":
            _write(update(store.corpus_law).where(store.corpus_law.c.law_id == got["law_id"])
                   .values(last_checked=store.now()))
        if got["outcome"] != "unchanged":
            items.append({"title": name, "url": doc.source_url, **got})
            keep()
    keep()
    _set(run_id, current=len(docs), total=len(docs), stage="",
         **{f"n_{k}": counts[k] for k in OUTCOMES})
    return {k: counts[k] for k in OUTCOMES}


def refresh(economy: str, log: Log = print, *, trigger: str = "manual", run_id: str | None = None,
            limit: int | None = None) -> dict:
    """Check one economy now, in this process. `run_id`: a record `_launch` already opened."""
    from ..pipeline.fetch import asking_again
    economy = Economy(economy.upper()).value
    if run_id is None:
        run_id = _claim(economy, trigger)
    elif not _beat(run_id):
        raise Busy("This check no longer holds its place.")
    try:
        with _alive(run_id) as lost, _free_only(), asking_again():
            counts = _work(run_id, economy, limit, lost, log)
        _close(run_id, "done")
        return {"economy": economy, "run_id": run_id, **counts}
    except BaseException as e:
        _close(run_id, "interrupted" if isinstance(e, KeyboardInterrupt) else "failed",
               f"{e}"[:1000] or type(e).__name__)
        raise


# ─────────────────────────── the schedule ───────────────────────────
def schedule() -> dict:
    """{on, every_days, hour, economies, saved_at}. Off until an administrator turns it on."""
    out = {"on": False, "every_days": 7, "hour": 2, "economies": [e.value for e in Economy],
           "saved_at": None}
    with get_engine().connect() as c:
        row = c.execute(select(corpus_setting).where(corpus_setting.c.name == _SCHEDULE)).fetchone()
    return {**out, **json.loads(row.value), "saved_at": row.at} if row else out


def _admin(user) -> None:
    from ..auth import can_run
    if not can_run(user):
        raise PermissionError("Only an administrator may check the law library or set its schedule.")


def save_schedule(user, *, on: bool, every_days: int, hour: int, economies: list[str]) -> None:
    _admin(user)
    value = {"on": bool(on), "every_days": min(365, max(1, int(every_days))),
             "hour": min(23, max(0, int(hour))), "economies": [Economy(e).value for e in economies]}
    _write(store._upsert(corpus_setting, {"name": _SCHEDULE, "value": json.dumps(value),
                                          "at": store.now()}, ["name"]))


def local(ts: str) -> datetime:
    """A stored UTC time on this computer's clock, which is the clock the schedule uses."""
    return datetime.fromisoformat(ts).astimezone().replace(tzinfo=None)


def next_due(sched: dict, last: dict | None) -> datetime | None:
    """When an economy's next check starts. One that did not finish is tried the next night; one
    never checked waits for the first start hour after the schedule was saved."""
    if not sched["on"]:
        return None
    if last is None:
        saved = local(sched["saved_at"])
        first = saved.replace(hour=sched["hour"], minute=0, second=0, microsecond=0)
        return first if first >= saved else first + timedelta(days=1)
    days = sched["every_days"] if last["status"] in ("done", "running") else 1
    day = local(last["started_at"]) + timedelta(days=days)
    return day.replace(hour=sched["hour"], minute=0, second=0, microsecond=0)


def _last_runs() -> dict[str, dict]:
    R = corpus_refresh
    newest = select(R.c.economy, func.max(R.c.started_at).label("at")).group_by(R.c.economy).subquery()
    q = select(R).join(newest, (R.c.economy == newest.c.economy) & (R.c.started_at == newest.c.at))
    with get_engine().connect() as c:
        return {r["economy"]: r for r in map(_run, c.execute(q))}


def due(now: datetime | None = None) -> list[str]:
    """Economies whose time has come, the longest overdue first."""
    sched, last = schedule(), _last_runs()
    at = {e: next_due(sched, last.get(e)) for e in sched["economies"]}
    now = now or datetime.now()
    return sorted((e for e, t in at.items() if t and t <= now), key=lambda e: (at[e], e))


def overview() -> dict[str, dict]:
    """economy -> {laws, articles, last, next}, for every economy."""
    L, V = store.corpus_law, store.corpus_version
    q = (select(L.c.economy, func.count(L.c.title.distinct()), func.sum(V.c.provisions_n))
         .join(V, V.c.law_id == L.c.law_id)
         .where(V.c.state == "split", V.c.superseded_by.is_(None)).group_by(L.c.economy))
    with get_engine().connect() as c:
        have = {e: (laws, n or 0) for e, laws, n in c.execute(q)}
    sched, last = schedule(), _last_runs()
    return {e.value: {"laws": have.get(e.value, (0, 0))[0], "articles": have.get(e.value, (0, 0))[1],
                      "last": last.get(e.value),
                      "next": next_due(sched, last.get(e.value)) if e.value in sched["economies"]
                      else None} for e in Economy}


# ─────────────────────────── starting one from the dashboard ───────────────────────────
def _spawn(economy: str, run_id: str) -> subprocess.Popen:
    """A process of its own: reading scans takes memory the dashboard must not run out of."""
    logs = settings.output_path / "library_checks"
    logs.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
           **{f"{lib}_NUM_THREADS": "2" for lib in ("OMP", "OPENBLAS", "MKL")}}
    with open(logs / f"{economy}.log", "w", encoding="utf-8") as out:      # the last check only
        return subprocess.Popen(
            [sys.executable, "-m", "backend.corpus.cli", "refresh", "--economy", economy,
             "--run-id", run_id], cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=out,
            stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _launch(economy: str, trigger: str, by: str = "") -> str:
    run_id = _claim(economy, trigger, by)
    try:
        proc = _spawn(economy, run_id)
    except Exception as e:
        _close(run_id, "failed", f"The check could not be started ({e})")
        raise

    def watch():                                    # a killed process cannot report itself
        code = proc.wait()
        _close(run_id, "interrupted", f"The process ended before it finished (code {code}).")
    threading.Thread(target=watch, daemon=True).start()
    return run_id


def start(user, economy: str) -> str:
    """"Check now". The rule is here, not only in the menu."""
    _admin(user)
    economy = Economy(economy).value
    if _busy():
        raise Busy("An analysis is running. Start the check when it has finished.")
    return _launch(economy, "manual", getattr(user, "user_id", ""))


def stop(user) -> None:
    """End the running check. Taking its lock away is what tells its process, which leaves off at
    the next law; what it had stored by then stays."""
    _admin(user)
    run = active()
    if run:
        _close(run["run_id"], "interrupted", "Stopped by an administrator.", stage="")


_busy: Callable[[], bool] = lambda: False
_THREAD = "law-library-schedule"


def tick(now: datetime | None = None) -> str | None:
    """Start the most overdue check if nothing else is going on; its run id."""
    if not schedule()["on"] or _busy() or active():
        return None
    todo = due(now)
    try:
        return _launch(todo[0], "schedule") if todo else None
    except Busy:                                    # another dashboard was faster
        return None


def start_scheduler(busy: Callable[[], bool]) -> bool:
    """One light thread per server process, asking once a minute whether a check is due."""
    global _busy
    _busy = busy
    if not settings.library_scheduler or any(t.name == _THREAD for t in threading.enumerate()):
        return False

    def loop():
        while not threading.Event().wait(60):
            try:
                tick()
            except Exception:  # noqa: BLE001 - it must still be there tomorrow
                _LOG.exception("law library schedule")
    threading.Thread(target=loop, name=_THREAD, daemon=True).start()
    return True
