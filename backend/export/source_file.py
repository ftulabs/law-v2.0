"""Keep the ORIGINAL file of every cited document: the published PDF or web page itself.

`source_text.py` keeps the text the pipeline extracted. A reviewer who wants to check a quote
against the law as published needs the file it was extracted from, and that lives in
`data/cache/`, the first directory anyone empties. So at export time the file behind every row
that CITES it (not every file read) is copied to `outputs/source_files/<sha20>.<ext>`, under the
same key as its text in `outputs/source_texts/`.

Lookup tries the working cache first (same bytes, no second copy to read), then the saved copy.
A row's path may come from another checkout or machine; the file's NAME carries the hash, so the
name alone is enough to find it.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from ..config import settings
from . import source_text


def store_dir() -> Path:
    d = settings.output_path / "source_files"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _name(path: str | None) -> tuple[str, str]:
    """(stem, extension) of a path written on either Windows or Linux."""
    base = (path or "").replace("\\", "/").rsplit("/", 1)[-1]
    stem, _, ext = base.rpartition(".")
    return stem, ext.lower()


def find(source_pdf_path: str | None) -> Path | None:
    """The original file behind a row, or None when it is no longer stored."""
    if not source_pdf_path:
        return None
    p = Path(source_pdf_path)
    stem, ext = _name(source_pdf_path)
    for c in (p, settings.cache_path / f"{stem}.{ext}"):
        if c.is_file():
            return c
    if source_text._prefix(f"{stem}.{ext}"):          # a content-hash name: a prefix of the key
        return next(iter(sorted(store_dir().glob(f"{stem}*.{ext}"))), None)
    return None


def persist_run(result) -> dict[str, str]:
    """Copy each cited original into `outputs/source_files/`. {source_pdf_path: file name}.

    Stored once per content, however many rows and runs cite it. Best-effort: a failure here
    must never cost the run its export.
    """
    saved: dict[str, str] = {}
    for path in {m.source_pdf_path for m in result.mappings if m.source_pdf_path}:
        try:
            src = find(path)
            key = source_text.content_key(str(src)) if src else None
            if not key:
                continue
            target = store_dir() / f"{key}{src.suffix.lower()}"
            if not target.exists():
                tmp = target.with_name(target.name + ".part")
                shutil.copyfile(src, tmp)
                os.replace(tmp, target)
            saved[path] = target.name
        except Exception:  # noqa: BLE001
            continue
    return saved
