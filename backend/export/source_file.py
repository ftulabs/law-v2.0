"""Keep the ORIGINAL file of every cited document: the published PDF or web page itself.

`source_text.py` keeps the text the pipeline extracted. A reviewer who wants to check a quote
against the law as published needs the file it was extracted from, and that lives in
`data/cache/`, the first directory anyone empties. So at export time the file behind every row
that CITES it (not every file read) is copied to `outputs/source_files/<sha20>.<ext>`, under the
same key as its text in `outputs/source_texts/`.

Lookup tries the working cache first (same bytes, no second copy to read), then the saved copy.
A row's path may come from another checkout or machine; the file's NAME carries the hash, so the
name alone is enough to find it.

A document the pipeline read as TEXT (legalinfo.mn, law.go.th, India Code) has a second file: the
page, Word copy or PDF the portal publishes. `link_original` records which one belongs to which
text, in `data/cache/_originals/<sha16 of the text>.json`; `persist_run` copies file and record
to the store. The link is by content, so every run that read the same text finds it.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from ..config import settings
from . import source_text


def store_dir() -> Path:
    """Under SOURCE_STORE_DIR. Created only when something is saved."""
    return settings.source_store_path / "source_files"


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


# ─────────────────────────── text → the published file ───────────────────────────
def _links() -> Path:
    d = settings.cache_path / "_originals"
    d.mkdir(parents=True, exist_ok=True)
    return d


def link_original(text_path: str, original_path: str, url: str, kind: str) -> None:
    """Record that `original_path` is the published form of the text in `text_path`. `kind`:
    "word_export" | "rendered_page" | "act_pdf"."""
    stem, _ = _name(text_path)
    (_links() / f"{stem}.json").write_text(json.dumps(
        {"file": Path(original_path).name, "url": url, "kind": kind}, ensure_ascii=False),
        encoding="utf-8")


def original_of(source_pdf_path: str | None) -> tuple[Path, dict] | None:
    """(published file, {"url", "kind"}) behind a document that was read as text, or None."""
    stem, _ = _name(source_pdf_path)
    if not source_text._prefix(f"{stem}.x"):
        return None
    for rec in (settings.cache_path / "_originals" / f"{stem}.json",
                store_dir() / f"{stem}.original.json"):
        try:
            d = json.loads(rec.read_text(encoding="utf-8"))
            f = find(d["file"])
        except (OSError, ValueError, KeyError):
            continue
        if f:
            return f, d
    return None


def _keep(src: Path) -> str | None:
    """Copy one file into the store under its content key; the name it has there."""
    key = source_text.content_key(str(src))
    if not key:
        return None
    store_dir().mkdir(parents=True, exist_ok=True)
    target = store_dir() / f"{key}{src.suffix.lower()}"
    if not target.exists():
        tmp = target.with_name(target.name + ".part")
        shutil.copyfile(src, tmp)
        os.replace(tmp, target)
    return target.name


def persist_run(result) -> dict[str, str]:
    """Copy each cited original into `outputs/source_files/`. {source_pdf_path: file name}.

    Stored once per content, however many rows and runs cite it. Best-effort: a failure here
    must never cost the run its export.
    """
    saved: dict[str, str] = {}
    for path in {m.source_pdf_path for m in result.mappings if m.source_pdf_path}:
        try:
            src = find(path)
            name = _keep(src) if src else None
            if not name:
                continue
            published = original_of(path)
            if published:
                _keep(published[0])
                rec = store_dir() / f"{_name(path)[0]}.original.json"
                rec.write_text(json.dumps(published[1], ensure_ascii=False), encoding="utf-8")
            saved[path] = name
        except Exception:  # noqa: BLE001
            continue
    return saved
