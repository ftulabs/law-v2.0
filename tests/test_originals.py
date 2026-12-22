"""Laws the pipeline reads as text: the published file is kept, linked, shown and moved.

The rule under test everywhere: the text that was graded never changes, and a published file is
linked only when it says what that text says.
"""
from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest

from backend.config import settings
from backend.export import source_file, source_text
from backend.pipeline import fetch, originals
from frontend import original

LAW = ("28 дугаар зүйл.Мэдээлэл хадгалах\n28.1.Мэдээллийн эзний мэдээллийг Монгол Улсын нутаг дэвсгэрт "
       "байршуулна.\n28.2.Мэдээлэл хариуцагч мэдээллийг таван жил хадгална.")
EXPORT = "<html><head><meta charset='utf-8'></head><body>" + "".join(
    f"<p><b>{ln}</b></p>" for ln in LAW.splitlines()) + "</body></html>"


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "cache_dir", str(tmp_path / "cache"))
    monkeypatch.setattr(settings, "output_dir", str(tmp_path / "outputs"))
    monkeypatch.setattr(settings, "source_store_dir", "")
    monkeypatch.setattr(settings, "crawl_delay_seconds", 0)
    return tmp_path


def _seed(url, body, ctype):
    return fetch.seed_cache(url, body.encode() if isinstance(body, str) else body, ctype,
                            log=lambda _m: None).local_path


def _row(path, quote, url="https://legalinfo.mn/mn/detail?lawId=1"):
    return NS(source_pdf_path=path, verbatim_snippet=quote, source_url=url, location_ref=None,
              economy=NS(value="MN"), mapping_id="m")


def _linked():
    text = _seed("https://legalinfo.mn/mn/detail?lawId=1", LAW, "text/plain; charset=utf-8")
    page = _seed("https://legalinfo.mn/x", EXPORT, "text/html")
    source_file.link_original(text, page, "https://legalinfo.mn/x", "word_export")
    return text


def test_the_pane_opens_the_published_file_of_a_text(place):
    text = _linked()
    got = original.load(_row(text, LAW.splitlines()[1]))
    assert got["kind"] == "html" and got["status"] == "exact" and got["note"] == original.WORD_COPY


def test_a_quote_the_published_file_lacks_is_not_marked(place):
    text = _linked()
    got = original.load(_row(text, "Хувийн мэдээллийг гадаад улсад дамжуулахыг бүрэн хориглоно гэж заасан."))
    assert got.get("status", "not_found") == "not_found"


def test_the_store_carries_the_published_file_to_a_machine_without_the_cache(place, monkeypatch):
    text = _linked()
    source_file.persist_run(NS(mappings=[_row(text, LAW)]))
    monkeypatch.setattr(settings, "cache_dir", str(place / "another_cache"))
    assert original.load(_row(text, LAW.splitlines()[2]))["status"] == "exact"


def test_another_version_of_the_law_is_not_linked(place, monkeypatch):
    text = _seed("https://legalinfo.mn/mn/detail?lawId=1", LAW, "text/plain; charset=utf-8")
    other = "Энэ бол өөр хувилбар бөгөөд огт өөр үгтэй, өөр зүйл заалттай хууль болно. " * 4
    monkeypatch.setitem(originals.PORTALS, "legalinfo.mn", lambda url, t, tools, log: (
        other.encode(), "text/html", url, "word_export", originals.agreement(t, other)))
    said = []
    assert originals.collect([_row(text, LAW)], said.append) == \
        {"linked": 0, "other version": 1, "none": 0}
    assert source_file.original_of(text) is None and "another version" in " ".join(said)


def test_a_portal_that_refuses_is_not_asked_again(place, monkeypatch):
    import httpx
    asked = []

    def refuse(url, *_a):
        asked.append(url)
        req = httpx.Request("GET", url)
        raise httpx.HTTPStatusError("no", request=req, response=httpx.Response(429, request=req))
    monkeypatch.setitem(originals.PORTALS, "legalinfo.mn", refuse)
    rows = [_row(_seed(f"https://legalinfo.mn/mn/detail?lawId={i}", LAW + str(i), "text/plain"), LAW,
                 f"https://legalinfo.mn/mn/detail?lawId={i}") for i in range(3)]
    assert originals.collect(rows, lambda _m: None)["none"] == 3 and len(asked) == 1


def test_india_opens_the_acts_own_pdf_at_the_page(place, monkeypatch):
    text = _seed("https://indiacode.gov.in/handle/1/2", "8. The Data Fiduciary shall.", "text/plain")
    pdf = _seed("https://indiacode.gov.in/a.pdf", b"%PDF-1.4 x", "application/pdf")
    href = "https://indiacode.gov.in/server/api/core/bitstreams/u/content"
    source_file.link_original(text, pdf, href, "act_pdf")
    m = _row(text, "8. The Data Fiduciary shall.", "https://indiacode.gov.in/handle/1/2")
    url, said = original.official_link(m, 9)
    assert url == href + "#page=9" and "page 9" in said and ":~:" not in url


# ─────────────────────────── the store can be moved ───────────────────────────
def test_one_setting_moves_the_store_for_export_and_pane(place, monkeypatch):
    from tools import source_store
    text = _linked()
    rows = NS(mappings=[_row(text, LAW)])
    source_file.persist_run(rows)
    source_text.store_dir().mkdir(parents=True, exist_ok=True)
    (source_text.store_dir() / "0123456789abcdef0123.json").write_text('{"text": "x"}', "utf-8")
    here, there = settings.source_store_path, place / "server"
    n = len(source_store.files(here))
    assert n == 4 and source_store.copy(here, there) == n and source_store.copy(here, there) == 0
    assert source_store.compare(here, there) == [] and source_store.unsound(there) == []

    monkeypatch.setattr(settings, "source_store_dir", str(there))
    monkeypatch.setattr(settings, "cache_dir", str(place / "another_cache"))
    assert source_file.store_dir().parent == there == source_text.store_dir().parent
    assert original.load(_row(text, LAW.splitlines()[1]))["status"] == "exact"

    page = next(f for f in (there / "source_files").iterdir() if f.suffix == ".html")
    page.write_bytes(page.read_bytes() + b" ")
    assert len(source_store.compare(here, there)) == 1 and len(source_store.unsound(there)) == 1


def test_a_store_that_is_not_mounted_reads_as_not_stored(place, monkeypatch):
    monkeypatch.setattr(settings, "source_store_dir", str(place / "not" / "mounted"))
    assert original.load(_row("0123456789abcdef.pdf", LAW))["kind"] is None
    assert not (place / "not").exists()
