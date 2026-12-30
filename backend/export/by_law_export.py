"""One row per law and indicator: how the panel's own Database counts.

The submission CSV has a row for every provision, as its template orders ("One row per provision").
The Database has a row for every MEASURE: a law under an indicator, with its articles listed together
(304 rows of pillars 6-7, 297 distinct law-indicator pairs). Reading one against the other makes a
data-protection Act of sixty sections look like sixty measures. This file folds the same rows; it
judges nothing, and drops nothing but the repetition.
"""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from .. import evidence_role, run_reach
from ..config import settings
from ..rdtii import codes
from ..schemas import (PLACEHOLDER_LAW_NAMES, SUBMISSION_COLUMNS, SUBMITTABLE_STATUSES,
                       EvidenceMapping, RunMeta)
from .csv_export import _row

BY_LAW_COLUMNS = SUBMISSION_COLUMNS + ["Provisions Cited"]
_CHECKED = {"approved": 0, "corrected": 0, "auto_accepted": 1}


def _article_order(name: str):
    return [int(n) for n in re.findall(r"\d+", name)[:4]] or [10 ** 9], name


def group(mappings: list[EvidenceMapping]) -> list[list[EvidenceMapping]]:
    """The rows of each law under each indicator, the best-supported one first. A finding that a
    measure is absent never joins the rows that show one."""
    out: dict[tuple, list[EvidenceMapping]] = {}
    for n, m in enumerate(mappings):
        alone = n if m.law_name in PLACEHOLDER_LAW_NAMES else None
        out.setdefault((m.economy.value, m.indicator_id, m.law_name.casefold().strip(), m.finding,
                        alone), []).append(m)
    return [sorted(g, key=lambda m: (_CHECKED.get(m.review_status.value, 2), -m.confidence_score))
            for g in out.values()]


def by_law_text(mappings: list[EvidenceMapping], submission_only: bool = True,
                meta: RunMeta | None = None) -> str:
    rows = [m for m in evidence_role.split(run_reach.withhold(mappings, run_reach.of(meta)))[0]
            if not submission_only or m.review_status.value in SUBMITTABLE_STATUSES]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=BY_LAW_COLUMNS, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    w.writeheader()
    # A law that carries the subject comes before one that mentions it in passing.
    for g in sorted(group(rows), key=lambda g: (codes.to_rdtii_code(g[0].indicator_id), -len(g))):
        row = _row(g[0])
        articles = sorted({m.article_section for m in g if m.article_section}, key=_article_order)
        if len(articles) > 1:
            row["Notes"] = "  ".join(filter(None, [
                row["Notes"], f"The quote is from {g[0].article_section}."]))
            row["Article / Section"] = "; ".join(articles)
        row["Provisions Cited"] = "" if g[0].law_name in PLACEHOLDER_LAW_NAMES else str(len(articles))
        w.writerow(row)
    return buf.getvalue()


def export_by_law_csv(mappings: list[EvidenceMapping], run_id: str, out_dir: Path | None = None,
                      submission_only: bool = True, out_stem: str | None = None,
                      meta: RunMeta | None = None) -> Path:
    tag = run_reach.file_tag(run_reach.of(meta))
    # The name opens differently on purpose: the scoring tools pick up every `SG_P67_*.csv`.
    path = Path(out_dir or settings.output_path) / f"ByLaw_{out_stem or ('veritrade_' + run_id)}{tag}.csv"
    path.write_text(by_law_text(mappings, submission_only, meta), encoding="utf-8-sig", newline="")
    return path
