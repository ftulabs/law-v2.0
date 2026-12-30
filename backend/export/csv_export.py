"""CSV export — the OFFICIAL hackathon submission format.

Column names and order match the UNESCAP RDTII template EXACTLY (judges validate
programmatically). Economy uses the official UN member-state name; verbatim snippets
are written unaltered; confidence is a 2-dp decimal. By default only submittable rows
are written (rejected/quarantined are excluded), keeping a sectoral mis-map out of a
national-indicator submission — pass `submission_only=False` to dump everything.
"""
from __future__ import annotations

import csv
from pathlib import Path

from .. import evidence_role, run_reach
from ..config import settings
from ..rdtii import codes, instrument
from ..schemas import (ECONOMY_UN_NAME, PLACEHOLDER_LAW_NAMES, SUBMISSION_COLUMNS,
                       SUBMITTABLE_STATUSES, TRANSLATION_COLUMNS, EvidenceMapping, RunMeta)


def _row(m: EvidenceMapping) -> dict[str, str]:
    # "No provision found" placeholder rows follow the judges' Q&A exactly: Confidence and
    # Discovery Tag are "N/A" (neither NEW nor KNOWN applies, and 0.00 would read as a scored
    # mapping); Source URL stays the searched portal to prove Zone 1 ran.
    placeholder = m.law_name in PLACEHOLDER_LAW_NAMES
    # EXACT official template: the Round-1 13 columns PLUS the Round-2 "Language of Source"
    # (14 total, schemas.SUBMISSION_COLUMNS). Pillar/Coverage/OCR/CER — and the Zone-3 RDTII
    # raw_score — are deliberately NOT written here: the official template (Output Data sheet)
    # has NO score column, and per team decision (pending a judges' Q&A on where a Zone-3 score
    # belongs) we do NOT unilaterally inject it into the submission CSV — not even into Notes.
    # The score lives only in the supplementary *_scored.csv and the JSON. See NOTES_FOR_JUDGES.md.
    return {
        "Economy": ECONOMY_UN_NAME.get(m.economy.value, m.economy.value),
        "Law Name": m.law_name,
        "Law Number / Ref": m.law_number or "",
        "Last Amended": m.last_amended or "",
        # `6.4`, not our internal `P6-I4` — the template rejects the latter by name. Written
        # as a string so 12.10 cannot collapse to 12.1. See rdtii/codes.py.
        "Indicator ID": codes.to_rdtii_code(m.indicator_id),
        "Article / Section": m.article_section,
        "Discovery Tag": "N/A" if placeholder else m.discovery_tag.value,
        "Location Reference": m.location_ref or "",
        "Verbatim Snippet": m.verbatim_snippet,          # EXACT — never paraphrased
        "Mapping Rationale": m.mapping_rationale or "",
        "Source URL": m.source_url,
        "Confidence": "N/A" if placeholder else f"{m.confidence_score:.2f}",
        "Notes": _notes(m),
        "Language of Source": m.language_of_source or _language_of(m.economy.value),
    }


def _language_of(economy: str) -> str:
    """The authoritative statute language for an economy — the same registry the OCR and
    reranker decisions read, so the reported language cannot disagree with the language the
    pipeline actually assumed while processing the document."""
    from ..providers.ocr_languages import profile_for
    return profile_for(economy).language


def _notes(m: EvidenceMapping) -> str:
    """The row's own notes, plus an instrument warning when one applies.

    A draft, a repealed instrument or an amending act scores zero however well it reads, and
    all three retrieve and grade like the real thing. We do not silently drop the row — the
    finding is usually correct and only the citation is wrong — but the reviewer has to be
    told, in the row itself, because that is the only place they will be looking.
    """
    parts = [m.notes] if m.notes else []
    warn = instrument.note_for(instrument.classify(m.law_name))
    if warn and warn not in (m.notes or ""):
        parts.append(warn)
    return "  ".join(parts)


def _translation_cells(m: EvidenceMapping) -> dict[str, str]:
    """The two reviewer-facing translation cells for a row."""
    return {
        TRANSLATION_COLUMNS[0]: m.law_name_translated or "",
        TRANSLATION_COLUMNS[1]: m.snippet_translated or "",
    }


def _with_translations(mappings: list[EvidenceMapping]) -> bool:
    """Write the translation columns only when this run actually produced one.

    An economy that already legislates in the target language is skipped by the translator
    without a call, so every cell would be empty. Two always-blank columns on a Singapore
    submission are not a neutral default — they read as a feature that ran and found nothing,
    and they change the width of a file the judges validate. So the columns appear when there
    is something in them and are absent otherwise.
    """
    return any(m.law_name_translated or m.snippet_translated for m in mappings)


#: The extra column of the extended-reference file, last.
REASON_COLUMN = "Why Extended Reference"


def _write(rows: list[EvidenceMapping], reason: bool = False) -> str:
    import io                                                          # noqa: PLC0415
    buf = io.StringIO()
    translated = _with_translations(rows)
    cols = (SUBMISSION_COLUMNS + (TRANSLATION_COLUMNS if translated else [])
            + ([REASON_COLUMN] if reason else []))
    writer = csv.DictWriter(buf, fieldnames=cols, quoting=csv.QUOTE_ALL,
                            lineterminator="\r\n")
    writer.writeheader()
    for m in rows:
        row = _row(m)
        if translated:
            row.update(_translation_cells(m))
        if reason:
            row[REASON_COLUMN] = m.evidence_role_reason or ""
        writer.writerow(row)
    return buf.getvalue()


def csv_text(mappings: list[EvidenceMapping], submission_only: bool = True,
             meta: RunMeta | None = None) -> str:
    """The submission CSV as a string, for a caller that has nowhere to put a file.

    The browser is one such caller: during the live test the operator downloads the evidence
    from the interface, and routing that through a path on the server's disk would hand them
    whatever the server happened to write last rather than the run in front of them.

    `meta` is the run the rows come from: a run that did not read enough law states no absence
    here (`run_reach.withhold`), including one stored before the pipeline knew the difference.
    """
    core, _ = evidence_role.split(run_reach.withhold(mappings, run_reach.of(meta)))
    return _write([m for m in core
                   if not submission_only or m.review_status.value in SUBMITTABLE_STATUSES])


def reference_csv_text(mappings: list[EvidenceMapping], submission_only: bool = True,
                       meta: RunMeta | None = None) -> str:
    """The rows the submission leaves out as extended reference, with the reason; "" when none."""
    _, rows = evidence_role.split(run_reach.withhold(mappings, run_reach.of(meta)))
    rows = [m for m in rows if not submission_only or m.review_status.value in SUBMITTABLE_STATUSES]
    return _write(rows, reason=True) if rows else ""


def reference_name(stem: str) -> str:
    """"ExtendedReference_IN-P67-20261230-155027": no underscore after the prefix, because the
    scoring tools take every `*_P67_*.csv` for a run."""
    return "ExtendedReference_" + stem.replace("_", "-")


def export_csv(mappings: list[EvidenceMapping], run_id: str, out_dir: Path | None = None,
               submission_only: bool = True, out_stem: str | None = None,
               meta: RunMeta | None = None) -> Path:
    out_dir = out_dir or settings.output_path
    tag = run_reach.file_tag(run_reach.of(meta))
    path = Path(out_dir) / f"{out_stem or ('veritrade_' + run_id)}{tag}.csv"
    path.write_text(csv_text(mappings, submission_only, meta), encoding="utf-8-sig", newline="")
    # Its companion, always in step with it: gone when no row is reference any more.
    beside = path.with_name(reference_name(path.stem) + ".csv")
    text = reference_csv_text(mappings, submission_only, meta)
    if text:
        beside.write_text(text, encoding="utf-8-sig", newline="")
    else:
        beside.unlink(missing_ok=True)
    return path


# custom columns must come AFTER the mandatory 13 (confirmed OK by the judges' Q&A), with
# unambiguous headers — the Q&A's own example is "RDTII_Raw_Score", so we match it exactly
MASTER_EXTRA_COLUMNS = ["Pillar", "RDTII_Raw_Score", "Coverage"]


def export_master_csv(mappings: list[EvidenceMapping], out_dir: Path | None = None,
                      out_stem: str = "VeriTrade_MASTER", submission_only: bool = True) -> Path:
    """Single consolidated sheet across all economies/pillars, sorted so related rows sit together."""
    out_dir = out_dir or settings.output_path
    rows = [m for m in evidence_role.split(mappings)[0] if (not submission_only or m.review_status.value in SUBMITTABLE_STATUSES)]
    rows.sort(key=lambda m: (m.economy.value, m.pillar, m.indicator_id, m.law_name or "~"))
    path = Path(out_dir) / f"{out_stem}.csv"
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        translated = _with_translations(rows)
        cols = SUBMISSION_COLUMNS + MASTER_EXTRA_COLUMNS + (
            TRANSLATION_COLUMNS if translated else [])
        writer = csv.DictWriter(f, fieldnames=cols, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        for m in rows:
            r = _row(m)
            r["Pillar"] = str(m.pillar)
            r["RDTII_Raw_Score"] = ("" if m.raw_score is None
                                    else f"{m.raw_score:g}")
            r["Coverage"] = m.coverage or ""
            if translated:
                r.update(_translation_cells(m))
            writer.writerow(r)
    return path
