"""Core evidence or extended reference: which rows decide an indicator, and which are background.

A run may accept hundreds of provisions for one indicator. The analyst wants the ones that decide
its score and coverage; the rest stay readable, one section away. The mark is made by the model
(`pipeline/role_step.py`), may be changed by a reviewer, and is read here by everything that shows,
counts, scores or exports rows. A row without a mark is core, so older results look as they did.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from .schemas import (EVIDENCE_CORE, EVIDENCE_REFERENCE, FINDING_MEASURE, PLACEHOLDER_LAW_NAMES,
                      SUBMITTABLE_STATUSES, ReviewStatus)

PROMOTED_NOTE = ("EVIDENCE ROLE: every provision accepted for this indicator was judged extended "
                 "reference. This one, the strongest, is kept as core evidence so that the "
                 "indicator is not read as having none. Check it.")

PROMOTED_REASON = "The strongest of the provisions found; all of them were judged extended reference."


def _val(x) -> str:
    return str(getattr(x, "value", x) or "")


def is_accepted(m) -> bool:
    """An accepted measure: the only kind of row that carries a mark."""
    return (_val(getattr(m, "review_status", "")) in SUBMITTABLE_STATUSES
            and getattr(m, "finding", None) in (None, FINDING_MEASURE)
            and m.law_name not in PLACEHOLDER_LAW_NAMES)


def is_reference(m) -> bool:
    return getattr(m, "evidence_role", None) == EVIDENCE_REFERENCE


def _without_core(mappings) -> list:
    """For each indicator whose accepted rows are all reference, the strongest of them."""
    held = defaultdict(list)
    for m in mappings:
        if is_accepted(m):
            held[_val(getattr(m, "economy", "")), m.indicator_id].append(m)
    return [max(ms, key=lambda m: m.confidence_score) for ms in held.values()
            if all(map(is_reference, ms))]


def split(mappings) -> tuple[list, list]:
    """(core rows, reference rows), order kept. Absences, placeholders and set-aside rows count as
    core: they are shown where they always were. An indicator with accepted rows always keeps one
    in the first list, also after a reviewer moved or rejected the others."""
    kept = {id(m) for m in _without_core(mappings)}
    core, reference = [], []
    for m in mappings:
        (reference if is_reference(m) and id(m) not in kept else core).append(m)
    return core, reference


def promote(mappings) -> list:
    """Keep one core row for each indicator left with none. Returns the rows changed."""
    chosen = _without_core(mappings)
    for m in chosen:
        m.evidence_role = EVIDENCE_CORE
        m.evidence_role_reason = PROMOTED_REASON
        if m.review_status == ReviewStatus.AUTO_ACCEPTED:      # a person's decision stays
            m.review_status = ReviewStatus.PENDING_REVIEW
        if PROMOTED_NOTE not in (m.notes or ""):
            m.notes = f"{m.notes} {PROMOTED_NOTE}" if m.notes else PROMOTED_NOTE
    return chosen


def with_reviewer_moves(mappings) -> list:
    """The rows with reviewers' own moves applied. They win over the model's mark, and hold for
    the same words of the same law in any later run. An unreadable store changes nothing."""
    from .storage import verdicts
    try:
        moves = verdicts.role_moves()
        if not moves:
            return list(mappings)
        out = []
        for m in mappings:
            move = moves.get(verdicts.role_key(m)) if is_accepted(m) else None
            out.append(m if move is None else m.model_copy(update={
                "evidence_role": move["verdict"],
                "evidence_role_reason": f"Moved by a reviewer on {_day(move['decided_at'])}."}))
        return out
    except Exception:  # noqa: BLE001
        return list(mappings)


def _day(ts: str) -> str:
    try:
        return datetime.fromisoformat(ts).strftime("%d %b %Y")
    except (TypeError, ValueError):
        return "an unknown date"
