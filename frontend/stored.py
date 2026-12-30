"""What is already stored, in the shape the screens ask for it. No drawing here.

"Rows to check" means one thing everywhere in the app: core results the pipeline marked
`pending_review` that no reviewer has decided on. The overview, the researcher's arrival and
the progress bar all count it with these functions, so they cannot disagree.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from backend import evidence_role, run_reach
from backend.rdtii import selection
from backend.rdtii.codes import to_rdtii_code
from backend.schemas import PLACEHOLDER_LAW_NAMES, SUBMITTABLE_STATUSES
from backend.storage import db, verdicts

from .evidence import is_no_evidence
from .findings import is_absence


def pillars_of(run: dict) -> list[int]:
    p = run.get("pillars") or []
    return [int(x) for x in (json.loads(p) if isinstance(p, str) else p)]


def scope_label(run: dict) -> str:
    """`topics 6, 7`, or `indicator 6.4` for an analysis limited to single indicators."""
    only = db.indicators_of(run)
    return (selection.label(pillars_of(run), only) if only
            else "topics " + ", ".join(map(str, pillars_of(run))))


def run_again_since(run: dict) -> str:
    """For the reader of one whole-topic run: which of its indicators have a newer result."""
    if db.indicators_of(run):
        return ""
    from .researcher import when_text                                 # noqa: PLC0415 - circular
    newer: dict[str, list[str]] = {}
    for p in pillars_of(run):
        for ind, r in db.runs_behind(run["economy"], p).items():
            if r["finished_at"] > run["finished_at"] and db.indicators_of(r):
                newer.setdefault(when_text(r["finished_at"]), []).append(to_rdtii_code(ind))
    return ("" if not newer else "Run again since, and shown to researchers from the newer "
            "analysis: " + "; ".join(f"{', '.join(i)} ({at})" for at, i in newer.items())
            + ". Choose it above to read it.")


def meta_with_all_sources(meta, rows):
    """The run's record, with the documents of the other runs its rows come from."""
    others = [db.get_run(i) for i in {m.run_id for m in rows} - {meta.run_id}]
    if not any(others):
        return meta
    docs = {d.doc_id: d for m in (meta, *filter(None, others)) for d in reversed(m.documents)}
    return meta.model_copy(update={"documents": list(docs.values())})


def _order(m):
    # 12.4.1 and 4.01 are codes too: read as numbers part by part, 4.01 before 4.1.
    parts = to_rdtii_code(m.indicator_id).split(".")
    return [int(x) if x.isdigit() else 0 for x in parts], parts, m.law_name, m.article_section


def queue(mappings) -> list:
    """Every row that asks for a person's check, in reading order: by indicator, then law. Extended
    reference asks for none: nothing rests on it."""
    return sorted((m for m in evidence_role.split(mappings)[0] if m.review_status.value == "pending_review"
                   and m.law_name not in PLACEHOLDER_LAW_NAMES and not is_no_evidence(m)),
                  key=_order)


def decided(mappings) -> frozenset[str]:
    """Mapping ids that carry a reviewer's decision. An unreadable store hides no result."""
    try:
        latest = verdicts.latest_for_many(mappings)
    except Exception:  # noqa: BLE001
        return frozenset()
    return frozenset(m.mapping_id for m in mappings if verdicts.key_for(m) in latest)


@dataclass
class Status:
    """The latest stored result for one country and topic, in numbers."""
    run: dict | None = None
    rows: list = field(default_factory=list)
    to_check: int = 0
    checked: int = 0
    covered: int = 0
    incomplete: str = ""        # why, when the portal cut the run short

    @property
    def exists(self) -> bool:
        return bool(self.run and self.rows)


def countries() -> set[str]:
    """Countries with at least one finished analysis that read some law."""
    have: set[str] = set()
    for r in db.list_runs(limit=1000):
        if (r["finished_at"] and r["economy"] not in have
                and db.reach_of(r).state != run_reach.NOT_RUN):
            have.add(r["economy"])
    return have


def status(economy: str, pillar: int) -> Status:
    run, rows = db.latest_result(economy, pillar)
    if not run or not rows:
        return Status()
    rows = evidence_role.with_reviewer_moves(rows)
    waiting = queue(rows)
    done = decided(waiting)
    left = sum(m.mapping_id not in done for m in waiting)
    covered = {m.indicator_id for m in rows if not is_no_evidence(m) and not is_absence(m)
               and m.review_status.value in SUBMITTABLE_STATUSES}
    reach = db.reach_of(run)
    return Status(run, rows, left, len(waiting) - left, len(covered),
                  "" if run_reach.can_say_absent(reach) else reach.reason)
