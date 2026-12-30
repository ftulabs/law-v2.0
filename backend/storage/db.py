"""Audit store — the spine of auditability.

Every run, document, provision, mapping, and human review action is persisted, so
any exported row can be traced back through the exact provision, retrieval log, OCR
metrics, and reviewer decisions that produced it. JSON blobs keep the schema simple
while preserving the full structured record.

Backed by SQLAlchemy (see `engine.py`), so the same code runs on the local SQLite
file today and on a hosted Postgres by setting `DATABASE_URL`. The public function
signatures below are unchanged from the original sqlite3 implementation — callers in
the pipeline, CLI, API and dashboard were not touched.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import delete, insert, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .. import run_reach
from ..rdtii.indicators import get_indicators
from ..rdtii.selection import covers
from ..schemas import DiscoveredDoc, EvidenceMapping, Provision, RunMeta, RunReach
from .engine import (
    documents, get_engine, init_schema, mappings, provisions, review_log, runs,
)


def _upsert(table, values: dict, pk_cols: list[str]):
    """INSERT … ON CONFLICT DO UPDATE, portable across SQLite and Postgres."""
    eng = get_engine()
    if eng.dialect.name == "sqlite":
        stmt = sqlite_insert(table).values(**values)
    else:  # postgresql
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        stmt = pg_insert(table).values(**values)
    update_cols = {k: v for k, v in values.items() if k not in pk_cols}
    return stmt.on_conflict_do_update(index_elements=pk_cols, set_=update_cols) if update_cols else \
        stmt.on_conflict_do_nothing(index_elements=pk_cols)


def init_db() -> None:
    init_schema()


# ─────────── writes ───────────
def start_run(run_id, economy, pillars, started_at, ocr_provider, llm_provider, model_version,
              user_id: str | None = None) -> None:
    with get_engine().begin() as c:
        c.execute(_upsert(runs, {
            "run_id": run_id, "economy": economy, "pillars": json.dumps(pillars),
            "started_at": started_at, "ocr_provider": ocr_provider, "llm_provider": llm_provider,
            "model_version": model_version, "meta_json": "{}", "user_id": user_id,
        }, ["run_id"]))


def finish_run(meta: RunMeta) -> None:
    with get_engine().begin() as c:
        c.execute(update(runs).where(runs.c.run_id == meta.run_id).values(
            finished_at=meta.finished_at, meta_json=meta.model_dump_json()))


def save_doc(run_id: str, d: DiscoveredDoc) -> None:
    with get_engine().begin() as c:
        c.execute(_upsert(documents, {
            "doc_id": d.doc_id, "run_id": run_id, "economy": d.economy.value, "title": d.title,
            "source_url": d.source_url, "portal": d.portal, "fmt": d.fmt.value,
            "relevance": d.relevance_score, "discovery_tag": d.discovery_tag.value,
            "amendment_date": d.amendment_date, "doc_json": d.model_dump_json(),
        }, ["doc_id", "run_id"]))


def save_provision(run_id: str, p: Provision) -> None:
    with get_engine().begin() as c:
        c.execute(_upsert(provisions, {
            "provision_id": p.provision_id, "run_id": run_id, "doc_id": p.doc_id,
            "law_name": p.law_name, "article_section": p.article_section,
            "prov_json": p.model_dump_json(),
        }, ["provision_id", "run_id"]))


def save_mapping(m: EvidenceMapping) -> None:
    with get_engine().begin() as c:
        c.execute(_upsert(mappings, {
            "mapping_id": m.mapping_id, "run_id": m.run_id, "economy": m.economy.value,
            "pillar": m.pillar, "indicator_id": m.indicator_id, "confidence": m.confidence_score,
            "review_status": m.review_status.value, "human_note": m.human_note,
            "mapping_json": m.model_dump_json(),
        }, ["mapping_id"]))


def log_review(mapping_id, action, reviewer, note, ts, before_json, after_json) -> None:
    with get_engine().begin() as c:
        c.execute(insert(review_log).values(
            mapping_id=mapping_id, action=action, reviewer=reviewer, note=note, ts=ts,
            before_json=before_json, after_json=after_json))


# ─────────── reads ───────────
def get_mapping(mapping_id: str) -> EvidenceMapping | None:
    with get_engine().connect() as c:
        row = c.execute(select(mappings.c.mapping_json).where(
            mappings.c.mapping_id == mapping_id)).fetchone()
    return EvidenceMapping.model_validate_json(row[0]) if row else None


def list_mappings(run_id: str | None = None, status: str | None = None) -> list[EvidenceMapping]:
    q = select(mappings.c.mapping_json)
    if run_id:
        q = q.where(mappings.c.run_id == run_id)
    if status:
        q = q.where(mappings.c.review_status == status)
    q = q.order_by(mappings.c.confidence.desc())
    with get_engine().connect() as c:
        rows = c.execute(q).fetchall()
    return [EvidenceMapping.model_validate_json(r[0]) for r in rows]


def get_run(run_id: str) -> RunMeta | None:
    with get_engine().connect() as c:
        row = c.execute(select(runs.c.meta_json).where(runs.c.run_id == run_id)).fetchone()
    if not row or row[0] in (None, "{}"):
        return None
    return RunMeta.model_validate_json(row[0])


def list_runs(user_id: str | None = None, limit: int | None = None) -> list[dict]:
    """Run index, newest first. `user_id` scopes it to one account's history; omit it
    (CLI/API/admin) to list every run including the pre-accounts ones."""
    q = select(runs.c.run_id, runs.c.economy, runs.c.pillars, runs.c.started_at,
               runs.c.finished_at, runs.c.user_id)
    if user_id:
        q = q.where(runs.c.user_id == user_id)
    q = q.order_by(runs.c.started_at.desc())
    if limit:
        q = q.limit(limit)
    with get_engine().connect() as c:
        rows = c.execute(q).fetchall()
    return [dict(r._mapping) for r in rows]


_REACH: dict[tuple, RunReach] = {}      # a finished run never changes; its envelope can be 2 MB


def reach_of(run: dict) -> RunReach:
    """Whether a row of the run index read enough law to be a result (`run_reach`)."""
    key = (str(get_engine().url), run["run_id"], run["finished_at"])
    if key not in _REACH:
        _REACH[key] = run_reach.of(get_run(run["run_id"]))
    return _REACH[key]


def latest_run_for(economy: str, pillar: int) -> dict | None:
    """The newest run over the whole pillar, by the rule of `_runs_with_rows`; one limited to
    single indicators only when there is no other."""
    found = _runs_with_rows(economy, pillar)
    return _newest([r for r in found if not indicators_of(r)]) or _newest(found)


def _runs_with_rows(economy: str, pillar: int) -> list[dict]:
    """The COMPLETED runs that produced rows for (economy, pillar), newest first.

    This is what a researcher sees — no publish step: whatever an admin ran last is the
    answer. "Completed" means the run recorded `finished_at` (a run that crashed half-way
    never does) AND stored at least one row for this pillar, so a run that covered other
    pillars only, or produced nothing, cannot blank out an earlier good result. Runs are
    read across all accounts: the researcher did not launch them. Newest by finish time,
    run id as the tie-break so the answer is deterministic.

    A run that read no law is not a result and is passed over. One that was cut short by the
    portal is used only when there is no complete one: it must not replace a good answer.
    """
    code = str(getattr(economy, "value", economy) or "").upper()
    has_rows = (select(mappings.c.run_id)
                .where(mappings.c.pillar == int(pillar), mappings.c.economy == code)
                .distinct())
    q = (select(runs.c.run_id, runs.c.economy, runs.c.pillars, runs.c.started_at,
                runs.c.finished_at, runs.c.user_id)
         .where(runs.c.economy == code, runs.c.finished_at.is_not(None),
                runs.c.run_id.in_(has_rows))
         .order_by(runs.c.finished_at.desc(), runs.c.run_id.desc()))
    with get_engine().connect() as c:
        return [dict(r._mapping) for r in c.execute(q).fetchall()]


def indicators_of(run: dict) -> list[str]:
    """The indicators a run was limited to; empty when it covered its pillars whole."""
    key = (str(get_engine().url), run["run_id"], run["finished_at"])
    if key not in _LIMITED:
        meta = get_run(run["run_id"])
        _LIMITED[key] = list(meta.indicators) if meta else []
    return _LIMITED[key]


_LIMITED: dict[tuple, list[str]] = {}


def _newest(found: list[dict]) -> dict | None:
    cut_short = None
    for run in found:
        state = reach_of(run).state
        if state == run_reach.COMPLETE:
            return run
        if state == run_reach.INCOMPLETE:
            cut_short = cut_short or run
    return cut_short


def runs_behind(economy: str, pillar: int) -> dict[str, dict]:
    """indicator id -> the run whose rows are its latest result. A run limited to some indicators
    is the newest word on those and says nothing about the others, which keep theirs."""
    found = _runs_with_rows(economy, pillar)
    out = {}
    for ind in get_indicators(int(pillar)):
        run = _newest([r for r in found if covers(indicators_of(r), ind.indicator_id)])
        if run:
            out[ind.indicator_id] = run
    return out


def latest_result(economy: str, pillar: int) -> tuple[dict | None, list[EvidenceMapping]]:
    """(run index row, the latest rows of every indicator of the pillar) — `(None, [])` when
    nothing has been run for the pair. The run is the newest over the whole pillar; where single
    indicators were run again since, their rows come from those runs (`m.run_id` says which)."""
    run = latest_run_for(economy, pillar)
    if not run:
        return None, []
    behind = {i: r["run_id"] for i, r in runs_behind(economy, pillar).items()}
    ids = dict.fromkeys([run["run_id"], *behind.values()])
    return run, [m for rid in ids for m in list_mappings(run_id=rid)
                 if m.pillar == int(pillar) and behind.get(m.indicator_id, run["run_id"]) == rid]


def claim_run(run_id: str, user_id: str) -> None:
    """Attach a run to the account that launched it (set after the pipeline returns)."""
    with get_engine().begin() as c:
        c.execute(update(runs).where(runs.c.run_id == run_id).values(user_id=user_id))


def run_summary(user_id: str | None = None) -> dict:
    """Headline counts for the account's history panel."""
    from sqlalchemy import func
    q = select(func.count()).select_from(runs)
    if user_id:
        q = q.where(runs.c.user_id == user_id)
    mq = select(func.count()).select_from(mappings)
    if user_id:
        mq = mq.where(mappings.c.run_id.in_(select(runs.c.run_id).where(runs.c.user_id == user_id)))
    with get_engine().connect() as c:
        return {"runs": c.execute(q).scalar() or 0, "mappings": c.execute(mq).scalar() or 0}


def delete_run(run_id: str, user_id: str | None = None) -> bool:
    """Remove a run and everything traceable to it. When `user_id` is given the delete
    only lands if that account owns the run (so one user can't delete another's history)."""
    eng = get_engine()
    with eng.begin() as c:
        owner = c.execute(select(runs.c.user_id).where(runs.c.run_id == run_id)).fetchone()
        if not owner or (user_id is not None and owner[0] != user_id):
            return False
        for tbl in (documents, provisions, mappings):
            c.execute(delete(tbl).where(tbl.c.run_id == run_id))
        c.execute(delete(runs).where(runs.c.run_id == run_id))
    return True


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
