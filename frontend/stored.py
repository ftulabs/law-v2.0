"""What is already stored, in the shape the screens ask for it. No drawing here.

"Rows to check" means one thing everywhere in the app: core results the pipeline marked
`pending_review` that no reviewer has decided on. The overview, the researcher's arrival and
the progress bar all count it with these functions, so they cannot disagree.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from backend import evidence_role, run_reach
from backend.schemas import PLACEHOLDER_LAW_NAMES, SUBMITTABLE_STATUSES
from backend.storage import db, verdicts

from .evidence import is_no_evidence
from .findings import is_absence


def pillars_of(run: dict) -> list[int]:
    p = run.get("pillars") or []
    return [int(x) for x in (json.loads(p) if isinstance(p, str) else p)]


def _order(m):
    p, i = m.indicator_id.replace("P", "").split("-I")
    return int(p), int(i), m.law_name, m.article_section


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
