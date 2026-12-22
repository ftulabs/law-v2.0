"""Every lane that asks a portal for laws says when it was not answered (2026-12-23).

Australia, Malaysia, India, Mongolia, Thailand (and the browser lanes of Indonesia and China)
send their own requests. A search that lost half of them looked complete, and one that lost all
of them said "the search returned no document". Each lane is driven here through
`discovery.discover_live` with its real `sources.yaml` entry and an invented network.
"""
import json
import re
from zlib import crc32

import pytest

from backend import run_reach
from backend.config import settings
from backend.pipeline import (adapter_china, adapter_indonesia, adapter_mongolia, adapter_thailand,
                              adapter_wp_regulator, discovery, fetch, portal, robots,
                              scrapling_fetch)
from backend.schemas import Economy, RunReach

CHALLENGE = ('<html><head><script>AwsWafIntegration; gokuProps = {}</script></head>'
             '<body><noscript>Enable JavaScript.</noscript></body></html>')
PILLAR = 7


class Resp:
    def __init__(self, body="", status=200, headers=None):
        self.status_code, self.headers = status, headers or {}
        self.content = body if isinstance(body, bytes) else (
            body if isinstance(body, str) else json.dumps(body)).encode()
        self.text = self.content.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.content)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


@pytest.fixture
def net(monkeypatch, tmp_path):
    """`net.answer(method, url, kw)` is the portal; every request is in `net.asked`."""
    import httpx

    class Net:
        asked, answer = [], None

        def ask(self, method, url, **kw):
            self.asked.append((method, str(url)))
            got = self.answer(method, str(url), kw)
            if isinstance(got, Exception):
                raise got
            return got
    n = Net()
    n.asked = []

    class Client:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def get(self, url, **kw): return n.ask("GET", url, **kw)
        def post(self, url, **kw): return n.ask("POST", url, **kw)
    monkeypatch.setattr(httpx, "Client", Client)
    monkeypatch.setattr(httpx, "get", lambda url, **kw: n.ask("GET", url, **kw))
    monkeypatch.setattr(robots, "allowed", lambda *a, **k: (True, ""))
    monkeypatch.setattr(discovery, "discover_websearch", lambda *a, **k: [])
    monkeypatch.setattr("time.sleep", lambda *_: None)
    monkeypatch.setattr(settings, "cache_dir", str(tmp_path))
    monkeypatch.setattr(settings, "discovery_page_memo_seconds", 0)
    monkeypatch.setattr(settings, "discovery_regulator_lanes", False)     # the statute lanes only
    for name in ("_my_catalogue_cache", "_au_volumes_cache", "_au_compilation_cache",
                 "_au_inforce_cache"):
        monkeypatch.setattr(discovery, name, {})
    monkeypatch.setattr(adapter_wp_regulator, "_site_cache", {})
    monkeypatch.setattr(portal, "_KEPT_FAILURES", {})
    portal.open_ledger()
    return n


def _search(economy, provisions=900):
    """(documents found, what the run may say) for a run that reads all it finds."""
    portal.open_ledger()
    docs = discovery.discover_live(Economy(economy), PILLAR, log=lambda *_: None)
    n = len(docs)
    return docs, run_reach.assess(n, n, provisions if n else 0, search=portal.ledger())


# ─────────────────────────── the five portals ───────────────────────────
def _au(q=None):
    i = crc32(str(q).encode()) % 9000 + 1000
    return Resp({"value": [{"id": f"C2004A0{i}", "name": f"{q} Act 1990", "isInForce": True}]})


def _india(url):
    act = "The Ledger Act, 2001"
    item = {"handle": "1/" + str(crc32(str(url).encode()) % 10**6), "name": "Records", "metadata": {
        k: [{"value": v}] for k, v in {
            "dc.identifier.collection": "SECTION", "dc.identifier.state_name": "CENTRAL",
            "dc.identifier.act_name": act, "dc.identifier.section_number": "4",
            "dc.identifier.repealed": "false",
            "dc.identifier.section_page_note": "4. A person shall keep the record."}.items()}}
    return Resp({"_embedded": {"searchResult": {
        "page": {"totalElements": 1},
        "_embedded": {"objects": [{"_embedded": {"indexableObject": item}}]}}}})


def _thai(method, url, kw):
    if "/law/detail/" in url:
        return Resp({"rows": []})
    term = (kw.get("json") or {}).get("searchText") or "x"
    tid = crc32(str(term).encode()) % 10**6
    return Resp({"total": "1", "rows": [
        {"law_id": tid, "table_of_law_id": tid, "law_name_th": f"พระราชบัญญัติ{term} พ.ศ. 2562",
         "title": f"พระราชบัญญัติ{term} พ.ศ. 2562", "content_all": "มาตรา 1 ข้อความ" * 9}]})


def _export(url):
    name = "attachment; filename=\"law" + re.search(r"lawId=(\d+)", url)[1] + ".doc\""
    return Resp("<html><p>1 дүгээр зүйл. Хуулийн зорилт</p></html>",
                headers={"content-disposition": name})


def _answers(economy):
    """A portal of this economy with every request answered."""
    def answer(method, url, kw):
        if economy == "AU":
            m = re.search(r"contains\(name,'(.+?)'\)", str((kw.get("params") or {}).get("$filter")))
            return _au(m[1]) if m else Resp({"value": []})
        if economy == "IN":
            return _india(url)
        if economy == "TH":
            return _thai(method, url, kw)
        if economy == "MN":
            return _export(url) if method == "POST" else Resp("<html>in force</html>")
        if economy == "MY":
            if url.endswith(".php"):
                names = (["CYBER SECURITY ACT 2024"] if "amendment" in url else
                         ["PERSONAL DATA PROTECTION ACT 2010", "COMPUTER CRIMES ACT 1997"])
                return Resp({"records": [
                    {"title": f"<a>{t}</a>", "lgt_act_no": str(i), "URLDOCBI": f"/u/{t}.pdf"}
                    for i, t in enumerate(names, 700)]})
            return Resp({}) if "wp-json" in url else Resp("<html></html>")
        raise AssertionError(url)
    return answer


FIVE = ("AU", "IN", "MN", "MY", "TH")


@pytest.mark.parametrize("economy", FIVE)
def test_a_portal_that_answers_everything_is_complete(net, economy):
    net.answer = _answers(economy)
    _docs, reach = _search(economy)
    assert _docs, "the invented portal must yield documents, or the tests below prove nothing"
    assert (reach.state, reach.search_gaps, reach.listing_unanswered) == ("complete", {}, 0)


@pytest.mark.parametrize("economy", FIVE)
@pytest.mark.parametrize("failure", [TimeoutError("timed out"), Resp("down", 503),
                                     Resp(CHALLENGE, 200)], ids=["timeout", "503", "bot-check"])
def test_a_portal_that_answers_nothing_is_named_as_unreachable(net, economy, failure):
    net.answer = lambda *a: failure
    docs, reach = _search(economy)
    assert docs == [] and reach.state == run_reach.NOT_RUN
    assert reach.reason.startswith("Not run: portal unreachable ("), reach.reason
    assert any(h in reach.reason for h in ("legislation.gov.au", "indiacode.gov.in",
                                           "legalinfo.mn", "lom.agc.gov.my", "apig.law.go.th"))


@pytest.mark.parametrize("economy", ("AU", "IN", "MN", "TH"))
@pytest.mark.parametrize("failure", [TimeoutError("timed out"), Resp(CHALLENGE, 200)],
                         ids=["timeout", "bot-check"])
def test_a_search_that_lost_most_of_its_requests_is_incomplete(net, economy, failure):
    ok, seen = _answers(economy), {}

    def answer(method, url, kw):
        # By WHAT is asked, so that a retry or a second form of the question fares the same.
        key = url + json.dumps(kw.get("json") or 0) + re.sub(
            r"and isInForce.*|and collection.*", "", str((kw.get("params") or {}).get("$filter")))
        n = seen.setdefault(key, len(seen))
        if "act_name%3A" in url:            # India: the text of the one Act that was found
            n = 0
        return ok(method, url, kw) if n % 4 == 0 else failure
    net.answer = answer
    docs, reach = _search(economy)
    assert docs, "a PARTLY failed search still finds something"
    assert reach.state == run_reach.INCOMPLETE and reach.search_gaps
    assert reach.reason.startswith("Incomplete: ") and "Laws may be missing" in reach.reason
    assert not run_reach.can_say_absent(reach)


@pytest.mark.parametrize("failure", [TimeoutError("t"), Resp({"records": []}), Resp("x", 404),
                                     Resp({"encrypted": True, "data": "AAAA"})],
                         ids=["timeout", "empty", "gone", "no-key"])
def test_one_lost_catalogue_is_the_loss_of_every_malaysian_act_in_it(net, failure):
    """The Amendment Acts still arrive, one request of two failed, and no share would show it."""
    ok = _answers("MY")
    net.answer = lambda m, u, kw: failure if "json-updated-2024" in u else ok(m, u, kw)
    docs, reach = _search("MY")
    assert docs and reach.state == run_reach.INCOMPLETE
    assert "lom.agc.gov.my: its list of laws was not received" in reach.reason


def test_a_failed_catalogue_kept_in_memory_is_reported_to_the_next_run_too(net):
    """The adapter keeps the empty answer for the life of the process and does not ask again."""
    net.answer = lambda m, u, kw: TimeoutError("t")
    assert _search("MY")[1].state == run_reach.NOT_RUN
    asked = [u for _m, u in net.asked if u.endswith(".php")]
    net.asked.clear()
    _docs, again = _search("MY")
    assert not [u for _m, u in net.asked if u.endswith(".php")] and len(asked) == 2
    assert again.reason.startswith("Not run: portal unreachable (lom.agc.gov.my")


def test_a_dead_statute_portal_is_not_hidden_by_regulators_that_answered(net):
    led = portal.open_ledger()
    led.in_main_lane = True
    for i in range(14):
        portal.count("https://indiacode.gov.in/q", i > 2)
    led.in_main_lane = False
    for _ in range(60):
        portal.count("https://rbi.org.in/p", False)
    reach = run_reach.assess(30, 30, 900, search=led)
    assert reach.state == "incomplete" and "indiacode.gov.in: 11 of 14 searches" in reach.reason
    # the same loss at a regulator's extra listing does not condemn the statutes beside it
    led = portal.open_ledger()
    led.in_main_lane = True
    for _ in range(40):
        portal.count("https://indiacode.gov.in/q", False)
    led.in_main_lane = False
    for _ in range(5):
        portal.count("https://rbi.org.in/p", True)
    assert run_reach.assess(30, 30, 900, search=led).state == "complete"


def test_the_requests_themselves_did_not_change(net):
    """Counting is all this does: the questions put to a healthy portal, by number."""
    net.answer = _answers("AU")
    _search("AU")
    titles = [u for _m, u in net.asked if u.endswith("/v1/titles")]
    assert len(titles) == portal.answers()["api.prod.legislation.gov.au"][0]
    net.asked.clear()
    net.answer = lambda *a: TimeoutError("t")
    _search("AU")                             # one question, its two forms: counted once
    titles2 = [u for _m, u in net.asked if u.endswith("/v1/titles")]
    assert len(titles2) == 2 * portal.answers()["api.prod.legislation.gov.au"][1] == 2 * len(titles)


# ─────────────────────────── what a lane does with one answer ───────────────────────────
def test_a_mongolian_bot_check_is_not_stored_as_the_law(net, monkeypatch):
    stored = []
    monkeypatch.setattr(fetch, "seed_cache", lambda *a, **k: stored.append(a))
    net.answer = lambda *a: Resp(CHALLENGE, 200,
                                 {"content-disposition": 'attachment; filename="X.doc"'})
    assert _search("MN")[0] == [] and stored == []
    assert adapter_mongolia.export_law(type("C", (), {
        "post": lambda s, *a, **k: Resp(CHALLENGE)})(), "1") == ("", b"")


def test_a_thai_law_read_another_way_is_not_counted_as_lost(net):
    """`content_all` came with the search; only the page that splits it into articles did not."""
    net.answer = lambda m, u, kw: (TimeoutError("t") if "/law/detail/" in u else _thai(m, u, kw))
    docs, reach = _search("TH")
    assert docs and reach.search_laws_asked and reach.search_laws_lost == 0
    assert reach.state == "complete"


@pytest.mark.parametrize("economy,adapter,host", [
    ("ID", adapter_indonesia, "peraturan.bpk.go.id"), ("CN", adapter_china, "search.cac.gov.cn")])
@pytest.mark.parametrize("got", [None, "challenge"])
def test_the_browser_lanes_are_counted_as_well(net, monkeypatch, economy, adapter, host, got):
    body = CHALLENGE.encode()
    monkeypatch.setattr(scrapling_fetch, "available", lambda: True)
    monkeypatch.setattr(scrapling_fetch, "fetch", lambda *a, **k: got and
                        scrapling_fetch.ScrapeResult(body, "text/html", 200, "x"))
    net.answer = lambda *a: Resp("<html><p>nothing here</p></html>")
    _docs, reach = _search(economy)
    assert host in reach.search_gaps and "searches were not answered" in reach.search_gaps[host]
    monkeypatch.setattr(scrapling_fetch, "available", lambda: False)
    assert "list of laws" in _search(economy)[1].search_gaps[host]


def test_a_robots_file_that_cannot_be_read_closes_the_thai_lane_and_says_so(net, monkeypatch):
    why = {"w": "robots.txt unreadable at x"}
    monkeypatch.setattr(robots, "allowed", lambda *a, **k: (False, why["w"]))
    assert "portal unreachable (apig.law.go.th)" in _search("TH")[1].reason
    why["w"] = "disallowed by /law"                  # a rule the host gave us is an answer
    assert _search("TH")[1].reason.startswith("Not run: the search returned no document")


def test_an_empty_singapore_index_is_a_lost_list(net):
    net.answer = lambda *a: Resp("<html><p>Browse</p></html>")
    assert "sso.agc.gov.sg" in _search("SG")[1].search_gaps


def test_no_title_matches_is_an_answer_in_russia(net):
    """pravo.gov.ru says so with an empty HTTP 204; half of a term list does match nothing."""
    portal.open_ledger()
    net.answer = lambda *a: Resp("", 204)
    import httpx
    assert portal.portal_get(httpx.Client(), "http://pravo.gov.ru/x", lambda _m: None) is None
    assert portal.answers() == {"pravo.gov.ru": (1, 0)}


def test_a_gazette_index_that_breaks_off_is_counted_to_its_end(net):
    from backend.pipeline import adapter_laos as L
    net.answer = lambda *a: TimeoutError("t")
    reach = _search("LA")[1]
    assert reach.listing_unanswered == reach.listing_requests == L._MAX_PAGES


def test_a_dead_wordpress_index_and_a_page_past_its_end_are_told_apart(net):
    root = "https://www.reg.test"
    net.answer = lambda *a: Resp("Service unavailable", 503)
    client = type("C", (), {"get": lambda s, u, **k: net.ask("GET", u, **k)})()
    assert adapter_wp_regulator.enumerate_site(client, root, lambda *_: None) == []
    assert portal.ledger().lists_lost == {"www.reg.test"}

    portal.open_ledger()
    adapter_wp_regulator._site_cache.clear()
    net.answer = lambda m, u, kw: (Resp({"docs": {"rest_base": "docs"}}) if u.endswith("types")
                                   else Resp({"code": "rest_post_invalid_page_number"}, 400))
    adapter_wp_regulator.enumerate_site(client, root, lambda *_: None)
    assert portal.answers() == {"www.reg.test": (2, 0)} and not portal.ledger().lists_lost


def test_the_second_model_inherits_the_gap_in_the_search():
    first = RunReach(state="incomplete", search_gaps={"h": "3 of 4 searches were not answered"})
    r = run_reach.assess(30, 30, 900, prior=first)
    assert r.state == "incomplete" and "h: 3 of 4 searches" in r.reason
