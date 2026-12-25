"""A law printed in volumes is read whole by the live run, as one law.

Until 2026-12-25 the run asked for one body per law, so a large Australian Act was read to the
end of volume 1 and counted as read. The network is replaced; the splitter is the real one.
"""
import pytest

from backend.config import settings
from backend.pipeline import discovery, fetch, orchestrator, volumes
from backend.schemas import DiscoveredDoc, DocFormat, Economy
from test_run_reach import store                                   # noqa: F401 — a fixture

BASE = "https://www.legislation.gov.au/C2099A00001/2099-01-01/2099-01-01/text/original/pdf"


def _volume(first: int, topic: str) -> str:
    return ("<html><h1>Ledger Act 2099</h1>" + "".join(
        f"<p>{n}. A carrier shall keep {topic} record {n} for the period stated.</p>"
        for n in range(first, first + 5)) + "</html>")


@pytest.fixture
def portal_of_volumes(tmp_path, monkeypatch):
    """`arrives` holds the volume numbers the portal serves."""
    monkeypatch.setattr(settings, "cache_dir", str(tmp_path / "cache"))
    arrives, asked = {1, 2, 3}, []
    monkeypatch.setattr(discovery, "_au_compilation_pdf_urls",
                        lambda tid: [f"{BASE}/{v}" for v in (1, 2, 3)])

    def get(url, log=print):
        asked.append(url)
        v = int(url.rsplit("/", 1)[1])
        if v not in arrives:
            fetch._missed()[url] = (fetch.UNREACHABLE, "timeout")
            return None
        return fetch._store(url, _volume(v * 10, f"kind-{v}").encode(), "text/html", {}, None,
                            None, log)
    monkeypatch.setattr(fetch, "fetch_to_cache", get)
    return arrives, asked


def _doc():
    return DiscoveredDoc(doc_id="AU-x", economy=Economy.AU, title="Ledger Act 2099",
                         source_url="https://www.legislation.gov.au/C2099A00001",
                         portal="p", fmt=DocFormat.HTML)


def test_every_volume_is_fetched_and_split_under_one_law(portal_of_volumes):
    d = _doc()
    body = volumes.fetch_body(d, log=lambda _m: None)
    assert [u.rsplit("/", 1)[1] for u in portal_of_volumes[1]] == ["1", "2", "3"]
    assert len(d.volumes) == 3 and d.local_path == d.volumes[0] and not body.missing
    text, _m, provs = volumes.read_document(d)
    labels = [p.article_section for p in provs]
    assert {"Section 10", "Section 20", "Section 34"} <= set(labels)
    assert len({p.provision_id for p in provs}) == len(provs)
    assert {p.law_name for p in provs} == {provs[0].law_name}
    assert d.split_state == "units"
    # each unit names the file it stands in, and its span counts in the joined text
    late = next(p for p in provs if p.article_section == "Section 34")
    assert late.source_pdf_path == d.volumes[2]
    assert "kind-3 record 34" in text[late.char_span[0]:late.char_span[1]]


def test_a_missing_volume_keeps_its_number(portal_of_volumes, monkeypatch):
    portal_of_volumes[0].discard(2)
    d = _doc()
    body = volumes.fetch_body(d, log=lambda _m: None)
    assert body.missing == [f"{BASE}/2"] and d.volumes[1] == ""
    from backend.pipeline import extraction
    monkeypatch.setattr(extraction, "_location_ref", lambda *a, **k: "p. 4")
    _t, _m, provs = volumes.read_document(d)
    assert {p.location_ref for p in provs} == {"Volume 1, p. 4", "Volume 3, p. 4"}


def test_a_law_in_one_file_is_read_exactly_as_before(portal_of_volumes, monkeypatch):
    monkeypatch.setattr(discovery, "_au_compilation_pdf_urls", lambda tid: [f"{BASE}/1"])
    d = _doc()
    volumes.fetch_body(d, log=lambda _m: None)
    _t, _m, provs = volumes.read_document(d)
    assert d.volumes == [] and all("v" not in p.provision_id.split("#")[1] for p in provs)


def _run(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "output_dir", str(tmp_path / "out"))
    monkeypatch.setattr(settings, "keep_originals", False)
    monkeypatch.setattr(discovery, "discover", lambda *a, **k: [_doc()])
    return orchestrator.run_pipeline(Economy.AU, [7], use_samples=False, ocr_provider="mock",
                                     llm_provider="mock", translation_enabled=False,
                                     scoring_enabled=False, use_result_cache=False,
                                     log=lambda *_: None)


def test_the_live_run_reads_all_volumes(store, portal_of_volumes, tmp_path, monkeypatch):  # noqa: F811
    meta = _run(monkeypatch, tmp_path).meta
    assert (meta.provisions_extracted, meta.reach.state) == (15, "complete")


def test_a_run_that_lost_a_volume_says_so(store, portal_of_volumes, tmp_path, monkeypatch):  # noqa: F811
    portal_of_volumes[0].discard(3)
    meta = _run(monkeypatch, tmp_path).meta
    assert (meta.provisions_extracted, meta.reach.state) == (10, "incomplete")
