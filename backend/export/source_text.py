"""Keep each cited document's extracted text addressable from the result rows that quote it.

The "Check the quote" pane shows the law's own text with the quoted passage highlighted, so the
text has to be retrievable AFTER the run, from a result row alone. What a finished run already
leaves on disk:

  * `data/cache/<sha16>.<ext>` — the fetched bytes, content-addressed (fetch._store). A row's
    `source_pdf_path` points here, so the filename stem IS the first 16 hex of the document's
    SHA-256. Never deleted by the pipeline.
  * `data/cache/_extracted/<sha20>_<engine>_<format>.json` — the extracted text, keyed by the
    first 20 hex of the same SHA-256 (ocr.get_document_text). Written only while
    `extraction_cache_enabled` is on; one file per engine and format version.
  * The row itself — `raw_context_before` / `raw_context` / `raw_context_after`, about 300
    characters either side of the provision. Always present, but only a passage.

Both caches sit under `data/cache/`, which is a cache: re-fetchable, gitignored, and the first
thing anyone deletes to free disk. So at export time this module copies the extracted text of
every document a result row CITES (not every document read) into `outputs/source_texts/
<sha20>.json`, next to the run's other artefacts, and the JSON trace gains `source_text_key` per
row. Lookup at display time tries that copy, then the extraction cache, then the document text
the run envelope carries, and finally falls back to the passage in the row — and says which.

Nothing here extracts, re-extracts or grades anything: it reads text the pipeline already
produced. A document whose text was never cached (extraction cache off) is simply not copied.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..config import settings

_FORMAT_RE = re.compile(r"_v(\d+)$")


def store_dir() -> Path:
    """Under SOURCE_STORE_DIR. Created only when something is saved."""
    return settings.source_store_path / "source_texts"


def extracted_dir() -> Path:
    return settings.cache_path / "_extracted"


@dataclass(frozen=True)
class SourceText:
    text: str
    origin: str            # "saved" | "extraction_cache" | "run_document" | "passage"
    key: str | None = None
    engine: str | None = None


# ─────────────────────────── keys ───────────────────────────
@lru_cache(maxsize=512)
def _hash_file(path: str, mtime: float, size: int) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:20]


def content_key(path: str | None) -> str | None:
    """The extraction cache's key for a fetched file: SHA-256 of its bytes, first 20 hex."""
    if not path:
        return None
    p = Path(path)
    try:
        st = p.stat()
        return _hash_file(str(p), st.st_mtime, st.st_size)
    except OSError:
        return None


def text_key(raw_text: str) -> str:
    """Key of a document that arrived as text rather than a file (ocr._content_key)."""
    return hashlib.sha256(raw_text.encode("utf-8", errors="ignore")).hexdigest()[:20]


def _prefix(path: str | None) -> str | None:
    """When the fetched file itself is gone, its NAME still carries the first 16 hex of the
    hash (fetch._store names files `<sha16>.<ext>`), which is a prefix of the 20-hex key."""
    if not path:
        return None
    stem = Path(path).stem
    return stem if re.fullmatch(r"[0-9a-f]{16}", stem) else None


# ─────────────────────────── lookup ───────────────────────────
def _pick_extracted(prefix: str, engine: str | None) -> Path | None:
    d = extracted_dir()
    if not d.exists():
        return None
    files = list(d.glob(f"{prefix}*_*.json"))
    if not files:
        return None

    def rank(p: Path):
        stem = p.stem
        fm = _FORMAT_RE.search(stem)
        ver = int(fm.group(1)) if fm else 0
        eng = stem.split("_", 1)[1].rsplit("_", 1)[0] if "_" in stem else ""
        return (eng == (engine or ""), ver)

    return max(files, key=rank)


def _read_json_text(p: Path) -> str | None:
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("text") or None
    except Exception:  # noqa: BLE001 — unreadable cache entry: treat as absent
        return None


def find_text(source_pdf_path: str | None, engine: str | None = None) -> SourceText | None:
    """The stored extracted text behind `source_pdf_path`, or None."""
    key = content_key(source_pdf_path)
    prefix = key or _prefix(source_pdf_path)
    if not prefix:
        return None
    for s in sorted(store_dir().glob(f"{prefix}*.json")):
        try:
            data = json.loads(s.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if data.get("text"):
            return SourceText(data["text"], "saved", s.stem, data.get("engine"))
    p = _pick_extracted(prefix, engine)
    if p:
        txt = _read_json_text(p)
        if txt:
            return SourceText(txt, "extraction_cache", p.stem.split("_", 1)[0],
                              p.stem.split("_", 1)[1].rsplit("_", 1)[0])
    return None


def load_for_row(m, meta=None) -> SourceText:
    """Best available text for one result row, in order of completeness.

    `meta` (RunMeta) is optional; when given, a document that arrived as text (`raw_text`, no
    file) can still be matched by its source URL.
    """
    engine = getattr(meta, "ocr_provider", None) if meta is not None else None
    found = find_text(getattr(m, "source_pdf_path", None), engine)
    if found:
        return found
    if meta is not None:
        for d in getattr(meta, "documents", None) or []:
            if d.source_url == m.source_url and d.raw_text:
                key = text_key(d.raw_text)
                saved = store_dir() / f"{key}.json"
                if saved.exists():
                    txt = _read_json_text(saved)
                    if txt:
                        return SourceText(txt, "saved", key)
                p = _pick_extracted(key, engine)
                txt = _read_json_text(p) if p else None
                return SourceText(txt or d.raw_text, "run_document", key)
    passage = "".join(x for x in (getattr(m, "raw_context_before", "") or "",
                                  getattr(m, "raw_context", "") or "",
                                  getattr(m, "raw_context_after", "") or ""))
    return SourceText(passage, "passage")


# ─────────────────────────── persistence (export time) ───────────────────────────
def row_key(m) -> str | None:
    """The `source_text_key` written into the JSON trace for one row."""
    return content_key(getattr(m, "source_pdf_path", None)) or _prefix(getattr(m, "source_pdf_path", None))


def persist_run(result) -> dict[str, str]:
    """Copy the extracted text of every document a row cites into `outputs/source_texts/`.

    Content-addressed, so a document cited by forty rows across ten runs is stored once.
    Returns {source_pdf_path: key} for the documents now saved. Best-effort: a failure here
    must never cost the run its export.
    """
    saved: dict[str, str] = {}
    store_dir().mkdir(parents=True, exist_ok=True)
    engine = getattr(result.meta, "ocr_provider", None)
    for path in {m.source_pdf_path for m in result.mappings if m.source_pdf_path}:
        try:
            key = content_key(path)
            if not key:
                continue
            target = store_dir() / f"{key}.json"
            if target.exists():
                saved[path] = key
                continue
            p = _pick_extracted(key, engine)
            txt = _read_json_text(p) if p else None
            if not txt:
                continue
            eng = p.stem.split("_", 1)[1].rsplit("_", 1)[0]
            urls = sorted({m.source_url for m in result.mappings if m.source_pdf_path == path})
            target.write_text(json.dumps({"key": key, "engine": eng, "source_urls": urls,
                                          "text": txt}, ensure_ascii=False), encoding="utf-8")
            saved[path] = key
        except Exception:  # noqa: BLE001
            continue
    # Documents that arrived as text (an adapter rebuilt them; no file on disk) are cited by URL.
    cited_urls = {m.source_url for m in result.mappings if not m.source_pdf_path}
    for d in getattr(result.meta, "documents", None) or []:
        try:
            if d.source_url in cited_urls and d.raw_text and not d.local_path:
                key = text_key(d.raw_text)
                target = store_dir() / f"{key}.json"
                if not target.exists():
                    target.write_text(json.dumps({"key": key, "engine": None,
                                                  "source_urls": [d.source_url],
                                                  "text": d.raw_text}, ensure_ascii=False),
                                      encoding="utf-8")
                saved[d.source_url] = key
        except Exception:  # noqa: BLE001
            continue
    return saved
