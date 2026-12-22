"""`resplit` splits stored documents again without fetching (backend/corpus/build.py)."""
from __future__ import annotations

import hashlib

from sqlalchemy import create_engine

from backend.corpus import build, store
from backend.pipeline import fetch, ocr
from backend.schemas import OCRMetrics
from backend.storage import engine as engine_mod

TEXT = "\n".join(f"Heading {n}\n{n}. (1) A widget operator must keep record {n} of every widget "
                 f"it handles and show it to the Registrar." for n in range(1, 8))


def test_resplit_rewrites_changed_documents_only_and_never_fetches(monkeypatch, tmp_path):
    eng = create_engine(f"sqlite:///{(tmp_path / 's.db').as_posix()}", future=True)
    monkeypatch.setattr(engine_mod, "_engine", eng)
    monkeypatch.setattr(fetch, "fetch_to_cache",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("fetched")))
    monkeypatch.setattr(ocr, "get_document_text", lambda doc, ocr_provider=None: (TEXT, OCRMetrics()))
    store.init()
    body = tmp_path / "w.pdf"
    body.write_bytes(b"w")
    for lid, sha in (("one", hashlib.sha256(b"w").hexdigest()), ("volumes", "f" * 64)):
        store.save_laws([{"law_id": lid, "economy": "MY", "portal": "x", "collection": "act",
                          "title": "Widgets Act 1999", "source_url": f"https://example.test/{lid}",
                          "status": "active"}])
        store.save_version({"version_id": f"{lid}@1", "law_id": lid, "economy": "MY",
                            "content_sha256": sha, "body_path": str(body), "fmt": "pdf_text",
                            "extraction_version": "split@v0", "state": "split"})
    quiet = lambda _m: None                                                     # noqa: E731
    dry = build.resplit("MY", dry_run=True, log=quiet)
    assert dry["changed"] == 1 and store.provision_rows("one@1") == []
    assert [s["law_id"] for s in dry["skipped"]] == ["volumes"]

    first = build.resplit("MY", log=quiet)
    assert first["provisions_after"] == len(store.provision_rows("one@1")) == 7
    assert store.versions_for(["one"])["one"]["extraction_version"] == store.EXTRACTION_VERSION
    again = build.resplit("MY", log=quiet)
    assert (again["changed"], again["unchanged"]) == (0, 1)
