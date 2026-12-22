"""Absence findings on screen: rows that cite a real provision to show a measure is NOT there.

Such a row has a law, an article and a quote like any measure, but says the opposite of one.
Every surface that shows or counts results asks here, so none of them can read it as found.
The CSV export is not involved: it already says "ABSENCE FINDING" in its Notes column.
"""
from __future__ import annotations

from backend.schemas import FINDING_ABSENCE, is_absence_note

#: Leads the evidence panel and the other places one absence row is read.
ABSENCE_HEADING = "Cited to show this measure is NOT imposed"


def is_absence(m) -> bool:
    """True for a row that records an absence. The Notes fallback covers a row whose
    `finding` field was not filled in (an older store, or a row rebuilt from the CSV)."""
    return (getattr(m, "finding", None) == FINDING_ABSENCE
            or is_absence_note(getattr(m, "notes", None)))


def split(mappings, is_no_evidence) -> tuple[list, list, list]:
    """(measures found, absences stated with a citation, "nothing found" placeholders).

    The plain "No provision found" row also carries `finding="absence"`; it cites nothing,
    so it stays a placeholder.
    """
    measures, cited, placeholders = [], [], []
    for m in mappings:
        (placeholders if is_no_evidence(m) else cited if is_absence(m) else measures).append(m)
    return measures, cited, placeholders
