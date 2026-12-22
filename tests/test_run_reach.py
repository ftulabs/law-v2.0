"""A run that did not read the law says nothing about what the law lacks.

2026-12-22: Russia's portal timed out, the run read 0 documents and wrote nine auto-accepted "no
active provision" rows. 2026-12-23: Singapore's portal refused 28 of 29 Acts and the run said the
country has no cybersecurity law. The pipeline is driven here with the network replaced: only the
answers of the portal are invented.
"""
import csv
import io
import json
import threading
from pathlib import Path

import pytest

from backend import run_reach
from backend.config import settings
from backend.export import csv_text, export_csv, export_json, export_scored_csv
from backend.pipeline import discovery, fetch, orchestrator, portal
from backend.schemas import (SUBMISSION_COLUMNS, DiscoveredDoc, DocFormat, Economy, RunMeta,
                             RunReach, RunResult)
from backend.storage import db
from backend.storage import engine as eng_mod

CHALLENGE = next((Path(__file__).parent / "fixtures" / "sso_challenge").glob("*.html")).read_bytes()
INVALID = Path(__file__).resolve().parents[1] / "outputs" / "rt_1222" / "not_a_result"
ACT = ("<html><h1>Ledger Act {n}</h1>" + "".join(
    f"<p>{i}. A person shall keep record {i} of the ledger for the period stated.</p>"
    for i in range(1, 6)) + "</html>")


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(eng_mod, "_engine", None)
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{(tmp_path / 't.db').as_posix()}")
    db.init_db()
    yield
    eng_mod.get_engine().dispose()


@pytest.fixture
def live(store, tmp_path, monkeypatch):
    """`live(n, arrives)`: a live run over n laws of which those in `arrives` can be read."""
    monkeypatch.setattr(settings, "cache_dir", str(tmp_path / "cache"))
    monkeypatch.setattr(settings, "output_dir", str(tmp_path / "out"))
    monkeypatch.setattr(settings, "absence_findings", True)
    monkeypatch.setattr(settings, "keep_originals", False)
    monkeypatch.setattr(settings, "result_cache_enabled", True)
    monkeypatch.setattr(discovery, "_resolve_pdf_url", lambda econ, url: (url, None))

    def run(n, arrives, economy=Economy.SG, listing=None, log=None, **kw):
        def discover(econ, pillar, **_k):
            for host, (asked, lost) in (listing or {}).items():
                for i in range(asked):
                    portal._count(f"https://{host}/{i}", i < lost)
            return [DiscoveredDoc(doc_id=f"d{i}", economy=econ, title=f"Ledger Act {i}",
                                  source_url=f"https://portal.test/{i}", portal="portal.test",
                                  fmt=DocFormat.HTML) for i in range(n)]

        def get(url, log=print):
            i = int(url.rsplit("/", 1)[1])
            body, status = (ACT.format(n=i).encode(), 200) if i in arrives else (CHALLENGE, 202)
            return fetch._store(url, body, "text/html", {}, None, None, log, status=status)
        monkeypatch.setattr(discovery, "discover", discover)
        monkeypatch.setattr(fetch, "fetch_to_cache", get)
        return orchestrator.run_pipeline(economy, [7], use_samples=False, ocr_provider="mock",
                                         llm_provider="mock", translation_enabled=False,
                                         scoring_enabled=True, log=log or (lambda *_: None), **kw)
    return run


def _claims_absence(rows):
    return [m for m in rows if m.law_name == "No provision found" or m.finding == "absence"]


# ─────────────────────────── the pipeline ───────────────────────────
def test_an_unreachable_portal_is_not_a_finding(live, tmp_path):
    lines = []
    r = live(0, (), economy=Economy.RU, listing={"pravo.gov.ru": (30, 30)}, log=lines.append)
    assert r.meta.reach.state == run_reach.NOT_RUN
    assert r.meta.reach.reason.startswith("Not run: portal unreachable (pravo.gov.ru)")
    assert _claims_absence(r.mappings) == [] and len(r.mappings) == 5
    assert {m.review_status.value for m in r.mappings} == {"pending_review"}
    assert all(m.raw_score is None and "portal unreachable" in m.notes for m in r.mappings)
    assert any(x.startswith("[error] Not run") for x in lines)
    # the file keeps the official columns, states nothing false, and is not named like a result
    path = export_csv(r.mappings, r.meta.run_id, tmp_path, out_stem="RU_P7_x", meta=r.meta)
    assert path.name == "RU_P7_x_NOT_RUN.csv"
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig")))
    assert list(rows[0]) == SUBMISSION_COLUMNS
    assert {(x["Law Name"], x["Confidence"]) for x in rows} == {("Not assessed", "N/A")}


def test_a_run_refused_most_of_the_law_is_incomplete(live, tmp_path):
    r = live(10, {0})
    assert (r.meta.reach.state, r.meta.reach.documents_refused) == (run_reach.INCOMPLETE, 9)
    assert "9 of 10 laws were not read (9 refused by the portal)" in r.meta.reach.reason
    assert _claims_absence(r.mappings) == []
    path = export_json(r, tmp_path, out_stem="SG_P7_x")
    assert path.name == "SG_P7_x_INCOMPLETE.json"
    assert json.loads(path.read_text(encoding="utf-8"))["run"]["reach"]["state"] == "incomplete"


def test_a_complete_run_still_says_what_it_did_not_find(live, tmp_path):
    r = live(10, set(range(10)))
    assert r.meta.reach.state == run_reach.COMPLETE and r.meta.reach.documents_read == 10
    assert _claims_absence(r.mappings)
    assert export_csv(r.mappings, "r", tmp_path, out_stem="x", meta=r.meta).name == "x.csv"


def test_a_run_cut_short_is_not_replayed_from_the_result_cache(live):
    assert live(10, {0}).meta.reach.state == run_reach.INCOMPLETE
    again = live(10, set(range(10)))
    assert again.meta.served_from_cache is None and again.meta.reach.state == run_reach.COMPLETE
    assert live(10, set()).meta.served_from_cache            # a complete one is, as before


def test_the_second_model_inherits_what_the_first_pass_could_not_get(live):
    first = live(10, {0})
    second = live(10, {0}, reuse_documents=list(first.meta.documents),
                  first_reach=first.meta.reach)
    assert second.meta.reach.state == run_reach.INCOMPLETE and _claims_absence(second.mappings) == []


def test_one_run_does_not_take_the_placeholder_rows_of_another(live):
    """The rows were keyed by indicator alone: RU kept 6 of its 9 after a later SG run."""
    a = live(3, {0, 1, 2}, use_result_cache=False)
    before = len(db.list_mappings(run_id=a.meta.run_id))
    live(3, {0, 1, 2}, use_result_cache=False)
    assert len(db.list_mappings(run_id=a.meta.run_id)) == before == len(a.mappings)


def test_two_runs_at_the_same_moment_do_not_count_each_other_s_failures(live, monkeypatch):
    """The dashboard starts every run on a thread of one process. The counts were the process's,
    so a run whose portal answered was marked incomplete by the other run's dead portal."""
    from concurrent.futures import ThreadPoolExecutor
    together = threading.Barrier(2, timeout=60)
    real = run_reach.assess

    def assess(*a, **kw):                      # neither run decides before both have asked
        together.wait()
        return real(*a, **kw)
    live(1, {0}, use_result_cache=False)       # patches the network once, before the threads
    asked = discovery.discover

    def discover(econ, pillar, **k):
        together.wait()
        for i in range(8):
            portal._count(f"https://down.test/{i}" if econ == Economy.RU else
                          f"https://up.test/{i}", econ == Economy.RU)
        together.wait()
        return asked(econ, pillar, **k)
    monkeypatch.setattr(discovery, "discover", discover)
    monkeypatch.setattr(run_reach, "assess", assess)

    def run(econ):
        return orchestrator.run_pipeline(econ, [7], use_samples=False, ocr_provider="mock",
                                         llm_provider="mock", translation_enabled=False,
                                         use_result_cache=False, log=lambda *_: None).meta.reach
    with ThreadPoolExecutor(2) as ex:
        dead, fine = ex.map(run, (Economy.RU, Economy.SG))
    assert (dead.state, dead.listing_unanswered, dead.hosts) == ("incomplete", 8, ["down.test"])
    assert (fine.state, fine.listing_requests, fine.hosts) == ("complete", 8, [])


def test_a_document_refused_to_one_run_is_not_forgotten_because_another_got_it():
    import contextvars
    portal.open_ledger()
    fetch._missed()["https://x.test/a"] = (fetch.REFUSED, "HTTP 202")
    other = contextvars.copy_context()
    other.run(portal.open_ledger)
    assert other.run(fetch.why_missing, "https://x.test/a") is None
    other.run(lambda: fetch._missed().pop("https://x.test/a", None))
    assert fetch.why_missing("https://x.test/a")[0] == fetch.REFUSED


# ─────────────────────────── the decision ───────────────────────────
@pytest.mark.parametrize("missed,listing,state", [
    ([], {}, "complete"),
    ([("refused", "h")] * 19, {}, "complete"),
    ([("refused", "h")] * 20, {}, "incomplete"),
    ([("unreachable", "h")] * 20, {}, "incomplete"),
    ([("unavailable", "h")] * 20, {}, "incomplete"),          # dead links: unread all the same
    ([], {"h": (4, 4)}, "incomplete"),                        # the list of laws itself
    ([], {"h": (35, 3)}, "complete"),                         # Thailand, 2026-12-22
    ([], {"h": (1, 1)}, "complete"),
])
def test_what_counts_as_enough(missed, listing, state):
    assert run_reach.assess(100, 100 - len(missed), 900, missed, listing).state == state


def test_documents_that_arrive_without_any_law_text_count_as_missing():
    """What Singapore looked like before the fetch layer knew: 29 stored, 28 without a provision."""
    r = run_reach.assess(29, 1, 150)
    assert (r.state, r.documents_unreadable) == ("incomplete", 28)


# ─────────────────────────── results already stored ───────────────────────────
def _stored(run_id, finished, rows=(), **meta):
    db.start_run(run_id, "SG", [7], finished, "o", "l", "m")
    db.finish_run(RunMeta(run_id=run_id, economy="SG", pillars=[7], started_at=finished,
                          finished_at=finished, **meta))
    for m in rows:
        db.save_mapping(m)


def _rows(run_id):
    from backend.rdtii import get_indicators
    return orchestrator._no_evidence_placeholders(run_id, Economy.SG, get_indicators(7), [],
                                                  lambda _m: None)


def test_the_latest_result_is_never_a_run_that_read_nothing(store):
    from frontend import overview, stored
    _stored("empty", "2026-12-04T00:00:00", _rows("empty"), provisions_extracted=0)
    assert db.latest_result("SG", 7) == (None, []) and stored.countries() == set()
    assert not stored.status("SG", 7).exists
    _stored("short", "2026-12-03T00:00:00", _rows("short"), provisions_extracted=9,
            reach=RunReach(state="incomplete", reason="Incomplete: 28 of 29 laws were not read."))
    assert db.latest_run_for("SG", 7)["run_id"] == "short"        # better than nothing, and marked
    assert "28 of 29" in stored.status("SG", 7).incomplete
    assert [r["run_id"] for r in overview.no_result(db.list_runs())] == ["empty", "short"]
    _stored("good", "2026-12-01T00:00:00", _rows("good"), provisions_extracted=900)
    assert db.latest_run_for("SG", 7)["run_id"] == "good"         # older, and still the answer
    assert stored.status("SG", 7).incomplete == ""


def test_exporting_an_old_empty_run_states_nothing_false(store, tmp_path):
    rows, meta = _rows("empty"), RunMeta(run_id="empty", economy="SG", pillars=[7],
                                         started_at="x", provisions_extracted=0)
    for m in rows:
        m.raw_score = 0.0
    assert "No provision found" in csv_text(rows)
    assert "No provision found" not in csv_text(rows, meta=meta)
    assert len(export_scored_csv(rows, "empty", tmp_path, meta=meta).read_text("utf-8-sig")
               .strip().splitlines()) == 1                                   # the header only


@pytest.mark.skipif(not INVALID.exists(), reason="the invalid runs are not on this machine")
def test_the_two_real_invalid_runs():
    from backend.schemas import EvidenceMapping
    ru = json.loads(next(INVALID.glob("RU_P67_*[0-9].json")).read_text(encoding="utf-8"))
    meta = RunMeta.model_validate(ru["run"])
    assert run_reach.of(meta).state == run_reach.NOT_RUN
    fields = set(EvidenceMapping.model_fields)
    rows = [EvidenceMapping.model_validate({k: v for k, v in m.items() if k in fields} |
                                           {"run_id": meta.run_id}) for m in ru["mappings"]]
    text = csv_text(RunResult(meta=meta, mappings=rows).mappings, meta=meta)
    names = [r["Law Name"] for r in csv.DictReader(io.StringIO(text))]
    assert names == ["Not assessed"] * 9
