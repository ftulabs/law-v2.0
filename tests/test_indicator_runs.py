"""A run over single indicators: what is chosen, searched, graded, stored and shown.

No network, no model: portals are stand-ins and the grader is the offline one.
"""
import collections
import types
from pathlib import Path

import httpx
import pytest

from backend.config import settings
from backend.pipeline import discovery, discovery_unit, orchestrator, portal, run_requests, scoring
from backend.rdtii import selection, topic_split
from backend.rdtii.indicators import get_indicator, get_indicators
from backend.schemas import DiscoveredDoc, DocFormat, Economy

ROOT = Path(__file__).resolve().parents[1]
NINE = [i.indicator_id for i in get_indicators(None)]


# ── choosing ─────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text, want", [
    ("6.4", "P6-I4"), ("P6-I4", "P6-I4"), ("p7i2", "P7-I2"), ("P4-I3", "4.3"), ("4.3", "4.3"),
    ("4.1", "4.1"), ("4.01", "4.01"), ("P4-I01", "4.01"), ("P10-I1", "10.1"), ("12.4.1", "12.4.1"),
    ("P12-I4.1", "12.4.1")])
def test_both_ways_of_writing_an_indicator(text, want):
    assert selection.resolve(text).indicator_id == want


@pytest.mark.parametrize("text", ["", "6.9", "P6-I5", "13.1", "privacy", "6"])
def test_an_unknown_indicator_is_refused(text):
    with pytest.raises(ValueError):
        selection.resolve(text)


def test_every_covered_indicator_can_be_named_by_its_official_code():
    from backend.rdtii.codes import to_rdtii_code
    every = [i for p in range(1, 13) for i in get_indicators(p)]
    assert [selection.resolve(to_rdtii_code(i.indicator_id)) for i in every] == every


def test_a_pillar_is_short_for_its_indicators():
    assert selection.choose([6, 7], None) == ([6, 7], None)
    assert selection.choose([], ["P6-I4", "P6-I1", "P6-I2", "P6-I3"]) == ([6], None)
    assert selection.choose([], ["10.1", "P4-I3"]) == ([4, 10], ["4.3", "10.1"])
    pillars, only = selection.choose([6], ["7.2"])
    assert pillars == [6, 7] and only == NINE[:4] + ["P7-I2"]


def test_names_of_whole_pillars_stay_and_those_of_indicators_cannot_be_taken_for_them():
    import fnmatch
    assert selection.tag([6, 7]) == "P67" and selection.tag([6]) == "P6"
    tag = selection.tag([4, 10], ["4.3", "10.1"])
    assert tag == "I4-3+10-1"
    for name in (tag, selection.tag([6, 7], ["P6-I4"]), selection.tag([12], [str(n) for n in range(20)])):
        assert not set("._") & set(name)
        assert not any(fnmatch.fnmatch(f"SG_{name}_1.csv", g) for g in ("SG_P67_*", "SG_P*", "*_P6_*"))


def test_the_command_line(monkeypatch):
    import main
    assert main.parse_selection(None, None) == ([6, 7], None)
    assert main.parse_selection("all", None) == ([6, 7], None)
    assert main.parse_selection(None, ["P4-I3", "P10-I1"]) == ([4, 10], ["4.3", "10.1"])
    assert main.parse_selection("7", ["6.4"]) == ([6, 7], ["P6-I4"] + NINE[4:])
    with pytest.raises(SystemExit):
        main.parse_selection(None, ["9.99"])


def test_the_night_passes_the_indicators_on(monkeypatch, tmp_path):
    from tools import measured_run as M
    cmds = []
    monkeypatch.setattr(M, "run_watched", lambda cmd, *a, **k: cmds.append(cmd) or 0)
    monkeypatch.setattr(M, "may_start", lambda *a: True)
    monkeypatch.setattr(M, "run_night", lambda ecs, last, one: {e: str(one(e)) for e in ecs})
    a = types.SimpleNamespace(logs=str(tmp_path), out="o", skip_hosts=[], documents_from=[],
                              stop_if_refused=[], indicator=["6.4"], economies=["SG"],
                              last_start="05:30")
    M.cmd_night(a)
    assert len(cmds) == 1                       # no ledger of a whole run afterwards
    assert cmds[0][cmds[0].index("--indicator") + 1] == "6.4"
    a.indicator = None
    cmds.clear()
    M.cmd_night(a)
    assert "--indicator" not in cmds[0] and len(cmds) == 2


# ── passes ───────────────────────────────────────────────────────────────────────────
def _doc(name, **kw):
    return DiscoveredDoc(doc_id=name, economy=Economy.SG, title=name, portal="t",
                         source_url=f"https://x.example/{name}", fmt=DocFormat.HTML, **kw)


def test_pillar_mode_asks_as_it_always_did(monkeypatch):
    calls = []
    monkeypatch.setattr(discovery, "discover",
                        lambda e, p, **kw: calls.append((p, sorted(kw))) or [])
    assert settings.discovery_unit == "pillar"
    discovery_unit.discover(Economy.SG, [6, 7], log=print)
    assert calls == [(6, ["log", "use_samples"]), (7, ["log", "use_samples"])]
    assert run_requests.active() is None


def test_each_indicator_gets_its_own_pass_and_a_document_says_who_found_it(monkeypatch):
    monkeypatch.setattr(settings, "discovery_unit", "indicator")
    seen = []

    def one(e, pillar, *, use_samples, log, indicators, one_indicator):
        (i,) = indicators
        assert one_indicator and i.pillar == pillar and run_requests.active()
        seen.append(i.indicator_id)
        return [_doc("shared"), _doc(i.indicator_id)]
    monkeypatch.setattr(discovery, "discover", one)
    docs = discovery_unit.discover(Economy.SG, [4, 6], ["4.3", "P6-I1", "P6-I4"], log=lambda *_: None)
    assert seen == ["4.3", "P6-I1", "P6-I4"]
    by = {d.doc_id: d.found_by_indicators for d in docs}
    assert by["shared"] == seen and by["4.3"] == ["4.3"]
    assert run_requests.active() is None


def test_an_unknown_unit_is_refused(monkeypatch):
    monkeypatch.setattr(settings, "discovery_unit", "law")
    with pytest.raises(ValueError):
        discovery_unit.unit()


def test_places_of_one_indicator(monkeypatch):
    assert discovery_unit.places(40) == 12 and discovery_unit.places(200) == 50
    monkeypatch.setattr(settings, "discovery_indicator_docs", 7)
    assert discovery_unit.places(200) == 7


def test_an_indicator_outside_6_and_7_searches_with_its_own_words_in_a_mixed_run():
    """The whole run counts as a 6-7 run, so together 4.3 would get the old word list."""
    from backend.rdtii.query_terms_i18n import is_wide
    from backend.rdtii.title_terms import native_fragments
    p4, p6 = get_indicator("4.3"), get_indicator("P6-I4")
    assert not is_wide([p4, p6]) and is_wide([p4])
    alone = native_fragments("TH", [p4])
    assert alone and set(alone) != set(native_fragments("TH", [p4, p6]))


def test_the_words_of_one_indicator_of_a_topic_are_its_own():
    from backend.rdtii.title_terms import native_fragments
    for lang in ("CN", "TH", "LA", "ID", "TL", "RU"):
        full = native_fragments(lang)
        assert full
        for p in (6, 7):
            assert native_fragments(lang, get_indicators(p)) == full
        for i in NINE:
            got = native_fragments(lang, [get_indicator(i)])
            assert got and set(got) <= set(full), (lang, i)
    cyber = native_fragments("CN", [get_indicator("P7-I2")])
    assert "网络安全" in cyber and "刑事诉讼" not in cyber


def test_every_phrase_of_the_split_is_in_a_list_the_search_uses():
    """A phrase that is spelled differently from its list would silently do nothing."""
    from backend.pipeline import adapter_thailand as TH
    from backend.rdtii.title_terms import NATIVE_NAME_FRAGMENTS
    lists = {t for v in NATIVE_NAME_FRAGMENTS.values() for t in v}
    lists |= {t for d in (TH._TITLE_TERMS, TH._BODY_TERMS) for v in d.values() for t in v}
    lists |= {t for s in discovery.load_sources() for k, v in s.items()
              if k.startswith("queries_p") for t in v or ()}
    assert not set(topic_split._FOR) - lists


# ── one set of pages for nine passes ─────────────────────────────────────────────────
@pytest.fixture
def web(monkeypatch, tmp_path):
    """Every site answers with one of the saved portal pages, and every request is counted."""
    from backend.pipeline import robots, scrapling_fetch, websearch
    pages = {"sso.agc.gov.sg": "sg_browse_act.html", "mj.gov.tl": "tl_rdtl_laws.htm",
             "laoofficialgazette.gov.la": "la_list_page1.html"}
    bodies = {h: (ROOT / "tests/fixtures/portals" / f).read_bytes() for h, f in pages.items()}
    sent = collections.Counter()

    def handle(self, request):
        sent[request.url.host] += 1
        return httpx.Response(200, request=request, headers={"content-type": "text/html"},
                              content=bodies.get(request.url.host, b"<html><body>none</body></html>"))
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setattr(scrapling_fetch, "fetch",
                        run_requests.reused(lambda url, *a, **k: sent.update(["browser"]) or None))
    monkeypatch.setattr(robots, "allowed", lambda *a, **k: (True, ""))
    monkeypatch.setattr(settings, "crawl_delay_seconds", 0)
    monkeypatch.setattr(settings, "cache_dir", str(tmp_path))
    monkeypatch.setattr("time.sleep", lambda s: None)

    def count(ec, unit):
        monkeypatch.setattr(settings, "discovery_unit", unit)
        sent.clear()
        portal._MEMO.clear()
        websearch.reset_diagnostics()
        docs = discovery_unit.discover(Economy(ec), [6, 7], log=lambda *_: None)
        return dict(sent), docs
    return count


@pytest.mark.parametrize("ec, host, finds", [
    ("SG", "sso.agc.gov.sg", True), ("LA", "laoofficialgazette.gov.la", True),
    ("TL", "mj.gov.tl", True), ("MN", "legalinfo.mn", False), ("RU", "pravo.gov.ru", False)])
def test_nine_indicators_cost_a_portal_no_more_than_two_pillars(web, ec, host, finds):
    before, docs_before = web(ec, "pillar")
    after, docs = web(ec, "indicator")
    assert before[host] and after[host] <= before[host]
    for h, n in after.items():
        assert n <= max(before.get(h, 0), 1), (h, before, after)
    if finds:
        assert docs and all(d.found_by_indicators for d in docs)
        assert set().union(*(d.found_by_indicators for d in docs)) == set(NINE)


def _client(answers, memo_log):
    def handle(request):
        memo_log.append(str(request.url))
        a = answers[str(request.url)]
        if isinstance(a, Exception):
            raise a
        return httpx.Response(a[0], content=a[1], request=request)
    return run_requests.client(transport=httpx.MockTransport(handle))


def test_a_page_is_asked_for_once_and_a_dead_one_twice():
    ok, dead, down = "https://a.example/ok", "https://a.example/503", "https://a.example/down"
    asked = []
    answers = {ok: (200, b"law"), dead: (503, b""), down: httpx.ConnectError("no")}
    with run_requests.sharing() as memo:
        for n in range(1, 5):
            memo.begin_pass()
            with _client(answers, asked) as c:
                assert run_requests.holds(c, ok) == (n > 1)
                assert c.get(ok).text == "law"
                assert run_requests.replayed() == (n > 1)
                assert c.get(dead).status_code == 503
                with pytest.raises(httpx.ConnectError):
                    c.get(down)
        assert collections.Counter(asked) == {ok: 1, dead: 2, down: 2}
    assert not run_requests.replayed() and type(run_requests.client()) is httpx.Client


def test_a_page_the_portal_layer_calls_a_refusal_is_asked_for_again():
    url, asked = "https://a.example/empty", []
    with run_requests.sharing() as memo:
        for _ in range(4):
            memo.begin_pass()
            with _client({url: (200, b"<html></html>")}, asked) as c:
                c.get(url)
                portal.forget(url)
    assert len(asked) == 2


def test_a_reused_page_is_not_changed_by_the_one_who_read_it_first():
    url = "https://a.example/th"
    with run_requests.sharing() as memo:
        with _client({url: (200, "กฎหมาย".encode("cp874"))}, []) as c:
            c.get(url).encoding = "cp874"
            memo.begin_pass()
            again = c.get(url)
            again.encoding = "cp874"            # still allowed: its text was not decoded yet
            assert again.text == "กฎหมาย"


# ── China's screened gazette ─────────────────────────────────────────────────────────
def test_a_gazette_text_goes_only_to_the_indicator_it_speaks_to(monkeypatch):
    from backend.pipeline import adapter_cn_gazette as G
    base = {"v": G.SCREEN_VERSION, "p6": 0, "p6_local": 0, "p7": 0, "p7_ind": {}}
    recs = {"u1": {**base, "p6": 4, "p6_local": 2}, "u2": {**base, "p6": 3},
            "u3": {**base, "p7": 2, "p7_ind": {"P7-I3": 2}}, "u4": {**base, "p7": 5, "p7_ind": None}}
    items = [(2020, "u1", "存储规定"), (2021, "u2", "出境规定"), (2022, "u3", "保存规定"),
             (2023, "u4", "旧记录")]
    monkeypatch.setattr(G, "_fetch_cache_text", lambda u: None)

    def names(*ids):
        docs = G._for_some(items, recs, [get_indicator(i) for i in ids], Economy.CN, "g",
                           lambda *_: None)
        return {d.title: d.found_by_indicators for d in docs}
    assert names("P6-I2") == {"存储规定": ["P6-I2"]}
    assert names("P6-I4") == {"出境规定": ["P6-I4"]}
    assert names("P7-I3") == {"保存规定": ["P7-I3"]}
    assert names("P7-I5") == {}


# ── from words to rows ───────────────────────────────────────────────────────────────
@pytest.fixture
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "cache_dir", str(tmp_path))
    monkeypatch.setattr(orchestrator, "_CODE_FINGERPRINT", "code-a")

    def run(indicators, **kw):
        return orchestrator.run_pipeline(
            Economy.SG, [], indicators=indicators, use_samples=True, ocr_provider="mock",
            llm_provider="mock", log=lambda *_: None, translation_enabled=False, **kw)
    return run


@pytest.mark.parametrize("ind", ["P4-I3", "12.2", "P6-I4"])
def test_a_run_over_one_indicator_answers_that_one_and_no_other(offline, ind):
    got = offline([ind], scoring_enabled=True)
    want = selection.resolve(ind)
    assert got.meta.indicators == [want.indicator_id] and got.meta.pillars == [want.pillar]
    assert {m.indicator_id for m in got.mappings} == {want.indicator_id}
    again = offline([ind], scoring_enabled=True)
    assert again.meta.served_from_cache and again.meta.run_id == got.meta.run_id


def test_the_stored_answer_of_one_indicator_is_not_that_of_its_pillar(monkeypatch, tmp_path):
    from backend.providers import get_llm_provider, get_ocr_provider
    monkeypatch.setattr(settings, "cache_dir", str(tmp_path))
    args = (Economy.SG, [6, 7], False, get_ocr_provider("mock"), get_llm_provider("mock"), 5, False, None)
    full = orchestrator._result_cache_file(*args)
    one = orchestrator._result_cache_file(*args, only=["P6-I4"])
    assert full.name.startswith("SG_P67_") and one.name.startswith("SG_I6-4_")
    assert len(one.stem.split("_")) == len(full.stem.split("_")) == 4
    monkeypatch.setattr(settings, "discovery_unit", "indicator")
    assert orchestrator._result_cache_file(*args) != full


def test_grading_and_screening_know_the_neighbours_of_a_single_indicator():
    from backend.pipeline import screen
    from backend.rdtii.indicators import siblings
    for code in ("4.3", "12.2", "P6-I4"):
        ind = get_indicator(code)
        around = siblings(code)
        assert around and all(s.pillar == ind.pillar and s.indicator_id != code for s in around)
        system, topics = screen.plan([ind])
        if ind.pillar in (6, 7):                # one prompt for the nine, whichever are run
            assert (system, topics) == (screen.SYSTEM, screen.TOPICS)
        else:
            assert set(topics.values()) == {code} and ind.title in system


def test_scores_of_the_other_inverted_indicators():
    """4.1, 5.1, 8.1 ... ask for a framework, as 7.1 does: having it scores 0, lacking it 1."""
    from backend.pipeline.absence import absence_score
    from backend.rdtii import is_inverted
    from backend.rdtii.indicators_wide import INVERTED
    assert [i for i in NINE if is_inverted(i)] == ["P7-I1", "P7-I2"]
    for code in INVERTED:
        assert is_inverted(code) and absence_score(code) == 1.0
    assert absence_score("4.3") == 0.0

    def row(code, score):
        return types.SimpleNamespace(indicator_id=code, raw_score=score, finding="measure",
                                     coverage="Horizontal")
    rolled = scoring.aggregate_indicator_scores(
        [row("5.1", 0.5), row("5.1", 0.0), row("4.3", 0.5), row("4.3", 0.0)])
    assert rolled["5.1"]["score"] == 0.0 and rolled["4.3"]["score"] == 0.5


# ── the latest result, per indicator ─────────────────────────────────────────────────
@pytest.fixture
def store(tmp_path, monkeypatch):
    import backend.storage.engine as eng_mod
    from backend.storage import db
    monkeypatch.setattr(eng_mod, "_engine", None)
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{(tmp_path / 't.db').as_posix()}")
    db.init_db()
    yield db
    eng_mod.get_engine().dispose()


def _file(db, run_id, at, inds, only=(), economy="SG", missing=0):
    from backend.schemas import (DiscoveryTag, EvidenceMapping, ReviewStatus, RunMeta, RunReach)
    pillars = sorted({get_indicator(i).pillar for i in inds})
    db.start_run(run_id, economy, pillars, at, "m", "m", "m")
    for i in inds:
        db.save_mapping(EvidenceMapping(
            mapping_id=f"{run_id}-{i}", run_id=run_id, economy=economy,
            pillar=get_indicator(i).pillar, indicator_id=i, provision_id="p", law_name="Act",
            article_section="1", verbatim_snippet="x", source_url="https://x.example/a",
            mapping_rationale="r", confidence_score=.9, discovery_tag=DiscoveryTag.NEW,
            review_status=ReviewStatus.PENDING_REVIEW))
    db.finish_run(RunMeta(
        run_id=run_id, economy=economy, pillars=pillars, indicators=list(only), started_at=at,
        finished_at=at, docs_discovered=29, provisions_extracted=100,
        reach=RunReach(state="incomplete" if missing else "complete",
                       reason="the portal refused" if missing else "")))


P6 = NINE[:4]


def _sources(rows):
    return {m.indicator_id: m.run_id for m in rows}


def test_a_rerun_of_one_indicator_leaves_the_others_in_place(store):
    _file(store, "full", "2026-12-01T10:00:00", P6)
    _file(store, "one", "2026-12-02T10:00:00", ["P6-I4"], only=["P6-I4"])
    run, rows = store.latest_result("SG", 6)
    assert run["run_id"] == "full"
    assert _sources(rows) == {**dict.fromkeys(P6[:3], "full"), "P6-I4": "one"}
    _file(store, "full2", "2026-12-03T10:00:00", P6)
    assert set(_sources(store.latest_result("SG", 6)[1]).values()) == {"full2"}


def test_a_rerun_the_portal_cut_short_replaces_nothing(store):
    _file(store, "full", "2026-12-01T10:00:00", P6)
    _file(store, "one", "2026-12-02T10:00:00", ["P6-I4"], only=["P6-I4"], missing=9)
    assert set(_sources(store.latest_result("SG", 6)[1]).values()) == {"full"}


def test_indicators_run_one_by_one_add_up(store):
    _file(store, "a", "2026-12-01T10:00:00", ["4.3"], only=["4.3"])
    _file(store, "b", "2026-12-02T10:00:00", ["4.6"], only=["4.6"])
    run, rows = store.latest_result("SG", 4)
    assert run and _sources(rows) == {"4.3": "a", "4.6": "b"}


def test_the_screens_read_every_pillar_and_name_what_was_run_again(store):
    from frontend import matrix, stored
    _file(store, "full", "2026-12-01T10:00:00", P6)
    _file(store, "one", "2026-12-02T10:00:00", ["P6-I4"], only=["P6-I4"])
    runs = {r["run_id"]: r for r in store.list_runs()}
    assert stored.scope_label(runs["full"]) == "topics 6"
    assert stored.scope_label(runs["one"]) == "indicator 6.4"
    assert "6.4" in stored.run_again_since(runs["full"]) and not stored.run_again_since(runs["one"])
    _file(store, "wide", "2026-12-03T10:00:00", ["12.4.1", "12.2", "12.01"])
    s = stored.status("SG", 12)                 # numeric ids crashed the ordering before
    assert s.to_check == 3
    assert [m.indicator_id for m in stored.queue(s.rows)] == ["12.01", "12.2", "12.4.1"]
    assert len(matrix.indicator_columns([12])) == len(get_indicators(12))
    assert [c["num"] for c in matrix.indicator_columns([12], {"12.2"})] == ["12.2"]
    assert [c["short"] for c in matrix.indicator_columns([6, 7])] == list(matrix.SHORT.values())


def test_the_documents_of_every_run_behind_a_result_are_at_hand(monkeypatch):
    from frontend import stored
    from backend.schemas import RunMeta
    meta = {r: RunMeta(run_id=r, economy="SG", pillars=[6], started_at="x", documents=[_doc(r)])
            for r in ("a", "b")}
    monkeypatch.setattr(stored.db, "get_run", meta.get)
    rows = [types.SimpleNamespace(run_id=r) for r in ("a", "b")]
    assert {d.doc_id for d in stored.meta_with_all_sources(meta["a"], rows).documents} == {"a", "b"}
    assert stored.meta_with_all_sources(meta["a"], rows[:1]) is meta["a"]


def test_the_options_can_narrow_a_topic_and_remember_it():
    from streamlit.testing.v1 import AppTest

    def screen():
        import streamlit as st
        from frontend import home
        st.session_state["got"] = home._options("SG", st.session_state.get("pillar", 4))
    at = AppTest.from_function(screen, default_timeout=60).run()
    assert not at.exception and at.session_state["got"]["indicators"] is None
    picked = [get_indicators(4)[2].indicator_id]
    at.multiselect[0].set_value(picked).run()
    assert at.session_state["got"]["indicators"] == picked
    second = [get_indicators(4)[1].indicator_id, *picked]
    at.multiselect[0].set_value(second).run()
    picked = at.run().session_state["got"]["indicators"]
    assert sorted(picked) == sorted(second)
    at.session_state["pillar"] = 6
    assert at.run().session_state["got"]["indicators"] is None      # another topic, whole
    at.session_state["pillar"] = 4
    assert at.run().session_state["got"]["indicators"] == picked


def test_a_job_says_and_passes_on_what_it_is_limited_to(monkeypatch):
    from frontend import runner
    asked = {}
    monkeypatch.setattr(runner.orchestrator, "run_pipeline",
                        lambda *a, **k: asked.update(k) or (_ for _ in ()).throw(RuntimeError("stop")))
    job = runner.Job("u", "run", "SG", [6], [runner.Pass("A", "mock")], "mock", indicators=["P6-I4"])
    runner._work(job)
    assert asked["indicators"] == ["P6-I4"] and job.label.endswith("indicator 6.4")
    asked.clear()
    job = runner.Job("u", "run", "SG", [6], [runner.Pass("A", "mock")], "mock")
    runner._work(job)
    assert "indicators" not in asked and job.label.endswith("topic 6")


def test_a_page_with_a_native_file_name_in_its_headers_is_copied():
    """legalinfo.mn names the export in Cyrillic; copying the answer raised, and every pass over
    Mongolia came back with no law."""
    import httpx

    from backend.pipeline import run_requests
    name = "attachment; filename=ХУУЛЬ.doc".encode()
    page = httpx.Response(200, content=b"text", headers=[(b"Content-Disposition", name),
                                                         (b"Content-Encoding", b"identity")],
                          request=httpx.Request("GET", "https://legalinfo.mn/x"))
    got = run_requests._copy(page)
    assert got.content == b"text" and dict(got.headers.raw)[b"Content-Disposition"] == name
    assert "content-encoding" not in got.headers
