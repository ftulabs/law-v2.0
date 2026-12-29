"""The periodic check of the law library (backend/corpus/refresh.py) and its screen.

No network: discovery is a list, and a download is a file written by the test.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, update

from backend import auth
from backend.config import settings
from backend.corpus import refresh as R
from backend.corpus import store as corpus
from backend.pipeline import discovery, fetch
from backend.schemas import DiscoveredDoc, DocFormat, Economy
from backend.storage import db, verdicts
from backend.storage import engine as eng_mod
from tests.test_roles_and_latest import _app, _restore_main, _text  # noqa: F401 - fixture

ADMIN = auth.User(user_id="u-a", email="a@example.org", name="a", role=auth.ADMIN)
READER = auth.User(user_id="u-r", email="r@example.org", name="r", role=auth.RESEARCHER)
URL = "https://sso.agc.gov.sg/Act/WA1999"
QUIET = lambda _m: None                                                          # noqa: E731


def _law(n=6, stamp="", **words) -> str:
    body = "\n".join(f"Heading {i}\n{i}. A widget operator must keep record {i} of every widget "
                     f"and {words.get(f's{i}', 'show it to the Registrar')}." for i in range(1, n + 1))
    return f"<html><head><meta name='t' content='{stamp}'></head><body><pre>{body}</pre></body></html>"


@pytest.fixture()
def store(tmp_path, monkeypatch):
    eng = create_engine(f"sqlite:///{(tmp_path / 'l.db').as_posix()}", future=True,
                        connect_args={"check_same_thread": False, "timeout": 30})
    monkeypatch.setattr(eng_mod, "_engine", eng)
    monkeypatch.setattr(verdicts, "_ready", False)
    monkeypatch.setattr(settings, "cache_dir", str(tmp_path / "cache"))
    monkeypatch.setattr(R, "_busy", lambda: False)
    db.init_db()
    corpus.init()
    yield eng
    eng.dispose()


@pytest.fixture()
def web(store, monkeypatch, tmp_path):
    """`web.pages`: address -> HTML, or None for a refusal. `web.found`: today's search."""
    w = SimpleNamespace(pages={URL: _law()}, found=[URL])

    def get(url, log=print, follow=True):
        page = w.pages.get(url)
        if page is None:
            fetch._missed()[url] = (fetch.REFUSED, "HTTP 403")
            return None
        data = page.encode()
        f = tmp_path / f"{hashlib.sha256(data).hexdigest()[:16]}.html"
        f.write_bytes(data)
        return fetch.FetchResult(str(f), DocFormat.HTML, hashlib.sha256(data).hexdigest(), "", False)

    monkeypatch.setattr(fetch, "fetch_to_cache", get)
    monkeypatch.setattr(discovery, "_resolve_pdf_url", lambda e, u: (u, DocFormat.HTML))
    monkeypatch.setattr(discovery, "discover_live", lambda e, p, log=None: [
        DiscoveredDoc(doc_id=u, economy=e, title="Widgets Act 1999", source_url=u, portal="SSO",
                      fmt=DocFormat.HTML) for u in w.found])
    return w


def _counts(r):
    return tuple(r[k] for k in R.OUTCOMES)


def _check(**kw):
    return _counts(R.refresh("SG", QUIET, **kw))


def _versions():
    with eng_mod.get_engine().connect() as c:
        return [dict(r._mapping) for r in c.execute(corpus.corpus_version.select())]


# ───────────────────────────── one check ─────────────────────────────
def test_first_check_stores_and_the_second_finds_nothing_to_do(web, monkeypatch):
    assert _check() == (1, 0, 0, 0)
    assert len(corpus.load_provisions("SG")) == 6
    from backend.pipeline import volumes
    monkeypatch.setattr(volumes, "read_document", lambda *a, **k: pytest.fail("read again"))
    assert _check() == (0, 0, 1, 0)


def test_other_bytes_with_the_same_articles_are_no_change(web):
    _check()
    web.pages[URL] = _law(stamp="session 42")
    assert _check() == (0, 0, 1, 0)
    assert len(_versions()) == 1 and R.history("SG")[0]["detail"]["items"] == []


def test_a_changed_law_gets_a_new_version_and_the_old_one_is_kept(web):
    _check()
    web.pages[URL] = _law(7, s2="burn it")
    assert _check() == (0, 1, 0, 0)
    item = R.history("SG")[0]["detail"]["items"][0]
    assert (item["reworded"], item["added"], item["removed"]) == (1, 1, 0)
    old, new = sorted(_versions(), key=lambda v: bool(v["superseded_by"]), reverse=True)
    assert old["superseded_by"] == new["version_id"] and new["superseded_by"] is None
    assert len(corpus.provision_rows(old["version_id"])) == 6
    assert len(corpus.load_provisions("SG")) == 7
    # and back again: the first text is in use once more
    web.pages[URL] = _law()
    assert _check() == (0, 1, 0, 0)
    assert [v["version_id"] for v in _versions() if not v["superseded_by"]] == [old["version_id"]]


def test_better_splitting_is_not_reported_as_an_amendment(web):
    _check()
    vid = _versions()[0]["version_id"]
    stored = corpus.provision_rows(vid)
    with eng_mod.get_engine().begin() as c:          # as an older splitter would have left it
        c.execute(corpus.corpus_provision.delete().where(
            corpus.corpus_provision.c.provision_id == stored[-1]["provision_id"]))
    web.pages[URL] = _law(stamp="x")
    assert _check() == (0, 0, 1, 0)
    assert len(corpus.load_provisions("SG")) == 6


@pytest.mark.parametrize("page", [None, "<html><body>Site under maintenance</body></html>",
                                  "<html><body></body></html>",
                                  "<html><body>" + "Welcome to the portal. " * 900 + "</body></html>"])
def test_a_refusal_or_a_page_that_is_no_law_leaves_the_stored_text(web, page):
    _check()
    web.pages[URL] = page
    assert _check() == (0, 0, 0, 1)
    assert len(corpus.load_provisions("SG")) == 6 and len(_versions()) == 1
    item = R.history("SG")[0]["detail"]["items"][0]
    assert item["kept"] and ("refused" in item["reason"] if page is None else "not the text" in item["reason"])


def test_a_volume_that_did_not_arrive_is_a_failure_not_a_shorter_law(web, monkeypatch):
    from backend.pipeline import volumes
    monkeypatch.setattr(volumes, "body_urls", lambda e, u: [URL + "/1", URL + "/2"])
    web.pages = {URL + "/1": _law(), URL + "/2": _law(3, s1="weigh it")}
    assert _check() == (1, 0, 0, 0) and len(corpus.load_provisions("SG")) == 9
    del web.pages[URL + "/2"]
    assert _check() == (0, 0, 0, 1)
    assert "1 of 2 parts" in R.history("SG")[0]["detail"]["items"][0]["reason"]
    assert len(corpus.load_provisions("SG")) == 9


def test_a_law_the_search_misses_is_still_checked_and_never_deleted(web):
    _check()
    web.found = []
    web.pages[URL] = _law(s1="lock it away")
    assert _check() == (0, 1, 0, 0)
    web.pages[URL] = None
    assert _check() == (0, 0, 0, 1) and len(corpus.load_provisions("SG")) == 6


def test_laws_of_the_latest_analysis_are_checked_too(web, monkeypatch):
    other = "https://sso.agc.gov.sg/Act/GA2001"
    d = DiscoveredDoc(doc_id="g", economy=Economy.SG, title="Gadgets Act 2001", source_url=other,
                      portal="SSO", fmt=DocFormat.HTML, local_path="/gone")
    db.save_doc("run-1", d)
    monkeypatch.setattr(db, "latest_run_for", lambda e, p: {"run_id": "run-1"})
    web.pages[other] = _law(5, s1="name it")
    assert _check() == (2, 0, 0, 0)


def test_a_site_that_disallows_reading_is_never_asked(web):
    web.found = ["https://wb.flk.npc.gov.cn/flfg/a.pdf"]
    web.pages = {}
    assert _counts(R.refresh("CN", QUIET)) == (0, 0, 0, 1)
    assert "does not allow" in R.history("CN")[0]["detail"]["items"][0]["reason"]


def test_nothing_paid_can_be_reached(store, monkeypatch):
    from backend.providers import get_ocr_provider
    monkeypatch.setattr(settings, "serper_api_key", "k")
    monkeypatch.setattr(settings, "vlm_ocr_api_key", "k")
    monkeypatch.setattr(settings, "ocr_provider", "vlm")
    with R._free_only():
        assert not settings.serper_api_key and not settings.azure_vision_key
        assert {get_ocr_provider(economy=e.value).name for e in Economy} <= {
            "rapidocr", "paddle", "tesseract", "markitdown", "unavailable"}
    assert settings.serper_api_key == "k" and settings.ocr_provider == "vlm"


def test_a_young_copy_is_asked_for_again_only_inside_a_check(tmp_path):
    f = tmp_path / "a.html"
    f.write_text("x")
    os.utime(f, (time.time() - 60,) * 2)
    assert fetch.is_fresh(f)
    with fetch.asking_again():
        assert not fetch.is_fresh(f)
        os.utime(f)
        assert fetch.is_fresh(f)                     # received during this check
    assert fetch.is_fresh(f)                         # what an analysis afterwards reuses


def test_a_failed_rebuild_does_not_supersede_the_stored_text(store):
    corpus.save_version({"version_id": "a@1", "law_id": "a", "economy": "SG", "state": "split"})
    corpus.save_version({"version_id": "a@2", "law_id": "a", "economy": "SG", "state": "failed"})
    assert R._good_versions("SG")["a"]["version_id"] == "a@1"


# ───────────────────────────── the lock and dead processes ─────────────────────────────
def test_only_one_check_at_a_time(store):
    rid = R._claim("SG", "manual")
    with pytest.raises(R.Busy):
        R._claim("AU", "schedule")
    R._close(rid, "done")
    R._close(R._claim("AU", "manual"), "done")
    assert R.active() is None


def test_a_dead_process_shows_as_interrupted_and_frees_the_lock(store):
    rid = R._claim("SG", "manual")
    assert R.active()["run_id"] == rid
    old = R._ago(R.STALE_SECONDS + 5)
    with store.begin() as c:
        c.execute(update(R.corpus_refresh).values(beat_at=old))
        c.execute(update(R.corpus_setting).values(at=old))
    assert R.active() is None and R.history("SG")[0]["status"] == "interrupted"
    new = R._claim("SG", "manual")
    assert not R._beat(rid) and R._beat(new)         # the sleeper must stop
    with pytest.raises(R.Busy):
        R.refresh("SG", QUIET, run_id=rid)
    assert R.active()["run_id"] == new


def test_a_killed_child_is_closed_at_once(store, monkeypatch):
    monkeypatch.setattr(R, "_spawn", lambda e, r: SimpleNamespace(wait=lambda: -9))
    R.start(ADMIN, "SG")
    for _ in range(50):
        if not R.active():
            break
        time.sleep(.05)
    assert R.history("SG")[0]["status"] == "interrupted"
    R._close(R._claim("AU", "manual"), "done")       # and the lock is free


def test_a_search_that_finds_nothing_is_a_failed_check(web):
    web.found = []
    with pytest.raises(RuntimeError, match="returned no law"):
        _check()
    assert R.history("SG")[0]["status"] == "failed" and R.active() is None


# ───────────────────────────── the schedule ─────────────────────────────
def _utc(local: datetime) -> str:
    return local.astimezone(timezone.utc).isoformat(timespec="seconds")


def test_the_schedule_is_off_until_an_administrator_turns_it_on(store, monkeypatch):
    monkeypatch.setattr(R, "_spawn", lambda *a: pytest.fail("started"))
    assert not R.schedule()["on"] and R.due(datetime(2099, 1, 1)) == []
    assert R.tick(datetime(2099, 1, 1)) is None
    assert R.start_scheduler(lambda: False) is False                # LIBRARY_SCHEDULER=false here


def test_when_the_next_check_is_due():
    s = {"on": True, "every_days": 7, "hour": 2, "saved_at": _utc(datetime(2026, 12, 1, 15))}
    run = lambda status: {"status": status, "started_at": _utc(datetime(2026, 12, 10, 4, 30))}  # noqa: E731
    assert R.next_due({**s, "on": False}, None) is None
    assert R.next_due(s, None) == datetime(2026, 12, 2, 2)
    assert R.next_due(s, run("done")) == datetime(2026, 12, 17, 2)
    assert R.next_due(s, run("interrupted")) == datetime(2026, 12, 11, 2)


def test_the_most_overdue_country_starts_alone_and_never_beside_an_analysis(store, monkeypatch):
    R.save_schedule(ADMIN, on=True, every_days=7, hour=2, economies=["SG", "AU"])
    R._close(R._claim("AU", "manual"), "done")
    later = datetime.now() + timedelta(days=30)
    assert R.due() == [] and R.due(later) == ["SG", "AU"]
    started = []
    monkeypatch.setattr(R, "_spawn", lambda e, r: started.append(e) or
                        SimpleNamespace(wait=lambda: time.sleep(30)))
    monkeypatch.setattr(R, "_busy", lambda: True)
    assert R.tick(later) is None
    with pytest.raises(R.Busy, match="analysis"):
        R.start(ADMIN, "SG")
    monkeypatch.setattr(R, "_busy", lambda: False)
    assert R.tick(later) and R.tick(later) is None and started == ["SG"]


def test_stopping_a_check_frees_the_lock_and_its_process_notices(store):
    run_id = R._claim("SG", "manual")
    with pytest.raises(PermissionError):
        R.stop(READER)
    R.stop(ADMIN)
    assert R.active() is None and not R._beat(run_id)
    last = R.history("SG")[0]
    assert last["status"] == "interrupted" and "administrator" in last["error"]
    R._close(run_id, "failed", "late")                  # the process ending later changes nothing
    assert R.history("SG")[0]["status"] == "interrupted" and R._claim("MY", "manual")


def test_a_researcher_is_refused(store):
    with pytest.raises(PermissionError):
        R.start(READER, "SG")
    with pytest.raises(PermissionError):
        R.save_schedule(READER, on=True, every_days=1, hour=2, economies=["SG"])
    assert R.active() is None and not R.schedule()["on"]


# ───────────────────────────── the screen ─────────────────────────────
def test_the_screen_shows_the_schedule_the_countries_and_a_country(web, monkeypatch, _restore_main):  # noqa: F811
    _check()
    web.pages[URL] = _law(s2="burn it <b>")
    web.found.append("https://sso.agc.gov.sg/Act/Gone")
    _check()
    at, _ = _app(monkeypatch, "admin", "library")
    at.run()
    assert not at.exception, at.exception
    assert "periodic check is <b>off</b>" in _text(at) and "1 changed" in _text(at)
    assert "1 law not checked" in _text(at)
    started = []
    monkeypatch.setattr(R, "_spawn", lambda e, r: started.append(e) or
                        SimpleNamespace(wait=lambda: time.sleep(30)))
    next(b for b in at.button if b.key == "lib_open_SG").click().run()
    assert not at.exception, at.exception
    assert "Widgets Act 1999" in _text(at) and "1 article reworded" in _text(at)
    assert "The website refused the download (HTTP 403). No text is stored" in _text(at)
    next(b for b in at.button if b.key == "lib_check").click().run()
    assert not at.exception, at.exception
    assert started == ["SG"] and "Checking Singapore" in _text(at)
    assert next(b for b in at.button if b.key == "lib_check").disabled


def test_the_screen_saves_the_schedule(store, monkeypatch, _restore_main):  # noqa: F811
    at, _ = _app(monkeypatch, "admin", "library")
    at.run()
    at.toggle[0].set_value(True)
    at.number_input[0].set_value(3)
    next(b for b in at.button if b.label == "Save the schedule").click().run()
    assert not at.exception, at.exception
    assert R.schedule()["on"] and R.schedule()["every_days"] == 3
    assert "every 3 days, from 02:00" in _text(at)


def test_a_researcher_has_no_such_section(store, monkeypatch, _restore_main):  # noqa: F811
    from frontend import nav
    assert "library" not in nav.sections(auth.RESEARCHER)
    at, _ = _app(monkeypatch, "researcher", "library")
    at.run()
    assert not at.exception and not [b for b in at.button if (b.key or "").startswith("lib_")]
