"""A page that refuses us is never stored as the law (Singapore, 2026-12-23).

SSO served its index and one Act, then HTTP 202 with a 2,432-byte bot check for the other 28.
The fetch layer stored each one as the Act and the run said Singapore has no cybersecurity law.
The opposite mistake was made the day before: SSO's real 1.8 MB index carries the same script
and was thrown away as a bot check. Both are pinned here, on the page SSO really sent.
"""
from pathlib import Path

import pytest

from backend.config import settings
from backend.pipeline import fetch, portal, robots, scrapling_fetch as sf

ROOT = Path(__file__).resolve().parent
CHALLENGE = (ROOT / "fixtures" / "sso_challenge" / "748a7a58e3b1a239.html").read_bytes()
#: The other 27, where the working copy still has them (outputs/ is not in git).
SAVED = sorted((ROOT.parent / "outputs/rt_1222/not_a_result/sso_challenge_pages").glob("*.html"))
ACT = b"<html><h1>Ledger Act 1990</h1><p>1. A person shall keep the record.</p></html>"
URL = "https://portal.test/Act/L1990?ViewType=Pdf"


def _page_with_the_script(text: str) -> bytes:
    head = CHALLENGE.decode().split("</head>")[0]
    return f"{head}</head><body><p>{text}</p></body></html>".encode()


@pytest.fixture
def net(tmp_path, monkeypatch):
    """A portal answering from `net.pages[url]` = (status, body); every request is recorded."""
    class Net:
        pages, asked, browser, said = {}, [], [], []
        drawn = None                                   # what the stealth browser comes back with

        def get(self, url):
            return fetch.fetch_to_cache(url, log=self.said.append)
    n = Net()
    n.pages, n.asked, n.browser, n.said = {}, [], [], []

    def scrape(url, browser=False, log=None, **_k):
        if browser:
            n.browser.append(url)
            return n.drawn
        n.asked.append(url)
        status, body = n.pages[url]
        return sf.ScrapeResult(body, "text/html", status, "scrapling-fetcher")
    monkeypatch.setattr(settings, "cache_dir", str(tmp_path))
    monkeypatch.setattr(settings, "crawl_fetcher", "scrapling")
    monkeypatch.setattr(settings, "crawl_browser", False)
    monkeypatch.setattr(settings, "fetch_browser_on_block", True)
    monkeypatch.setattr(robots, "allowed", lambda *a, **k: (True, ""))
    monkeypatch.setattr(fetch, "_polite_wait", lambda *a, **k: None)
    monkeypatch.setattr(fetch, "_throttled", {})
    portal.open_ledger()
    monkeypatch.setattr(sf, "available", lambda: True)
    monkeypatch.setattr(sf, "fetch", scrape)
    monkeypatch.setattr(fetch, "_httpx_fetch", lambda url, *a, **k: n.asked.append("httpx " + url))
    return n


def _stored(tmp_path):
    return [f.name for f in tmp_path.iterdir() if f.suffix in (".html", ".pdf", ".txt")]


def test_the_bot_check_is_not_stored_and_is_counted_as_a_refusal(net, tmp_path):
    net.pages[URL] = (202, CHALLENGE)
    assert net.get(URL) is None
    assert _stored(tmp_path) == [] and fetch._load_index() == {}
    kind, why = fetch.why_missing(URL)
    assert kind == fetch.REFUSED and "202" in why
    assert any("BOT CHALLENGE (status 202)" in s and URL in s for s in net.said)
    # one request, one visit to the browser lane, and no second engine on top of the refusal
    assert net.asked == [URL] and net.browser == [URL]


def test_the_browser_lane_may_still_clear_it(net):
    net.pages[URL] = (202, CHALLENGE)
    net.drawn = sf.ScrapeResult(ACT, "text/html", 200, "scrapling-stealth")
    got = net.get(URL)
    assert Path(got.local_path).read_bytes() == ACT
    assert fetch.why_missing(URL) is None


def test_a_page_the_browser_drew_is_judged_by_what_it_says_not_by_the_first_status():
    long_act = _page_with_the_script("The holder shall keep the record. " * 90)
    assert fetch.refusal(long_act, 202, "scrapling-stealth") is None
    assert fetch.refusal(CHALLENGE, 202, "scrapling-stealth") == "BOT CHALLENGE"


@pytest.mark.parametrize("text", ["The holder shall keep the record. " * 90,
                                  "个人信息处理者应当在境内存储个人信息" * 60])
def test_a_law_that_only_carries_the_script_is_stored(net, text):
    """d9dd852's case at the document door; the second is text with no spaces to count."""
    net.pages[URL] = (200, _page_with_the_script(text))
    assert net.get(URL) and net.browser == []


def test_a_bot_check_behind_a_200_is_refused_too(net, tmp_path):
    net.pages[URL] = (200, CHALLENGE)
    assert net.get(URL) is None and _stored(tmp_path) == []


def test_an_accepted_answer_with_no_vendor_mark_is_not_the_document(net, tmp_path):
    net.pages[URL] = (202, b"<html><p>Your request is being processed.</p></html>")
    assert net.get(URL) is None and _stored(tmp_path) == []
    assert fetch.why_missing(URL)[0] == fetch.REFUSED


def test_a_bot_check_already_in_the_cache_is_not_served(net, tmp_path):
    """The 28 files lived 24 hours in the cache; an older one may still be there."""
    (tmp_path / "old.html").write_bytes(CHALLENGE)
    fetch._save_index({URL: {"file": "old.html", "sha256": "x", "fmt": "html", "etag": "e"}})
    net.pages[URL] = (200, ACT)
    assert Path(net.get(URL).local_path).read_bytes() == ACT


def test_a_host_that_keeps_refusing_is_left_alone(net):
    urls = [f"https://portal.test/Act/{i}" for i in range(6)]
    other = "https://other.test/Act/1"
    net.pages = {**{u: (202, CHALLENGE) for u in urls}, other: (200, ACT)}
    assert [net.get(u) for u in urls] == [None] * 6
    assert net.asked == urls[:3] and net.browser == urls[:3]
    assert all(fetch.why_missing(u)[0] == fetch.REFUSED for u in urls)     # all six counted
    assert net.get(other)                                                  # and nobody else pays


def test_an_answer_in_between_ends_the_row(net):
    urls = [f"https://portal.test/Act/{i}" for i in range(6)]
    net.pages = {u: (200, ACT + u.encode()) if i == 2 else (202, CHALLENGE)
                 for i, u in enumerate(urls)}
    for u in urls:
        net.get(u)
    assert net.asked == urls[:6]


def test_a_landing_page_does_not_stand_in_for_a_refused_law(net):
    """The page about the act arrives, the act's PDF is refused: nothing was read."""
    land = "https://peraturan.bpk.go.id/Details/1/uu"
    pdf = "https://peraturan.bpk.go.id/Download/1/uu.pdf"
    net.pages = {land: (200, b'<p>Abstrak</p><a href="/Download/1/uu.pdf">unduh</a>'),
                 pdf: (202, CHALLENGE)}
    assert net.get(land) is None and fetch.why_missing(land)[0] == fetch.REFUSED


def test_no_lane_can_put_one_in_the_cache(net, tmp_path):
    assert fetch.seed_cache(URL, CHALLENGE, log=net.said.append) is None
    assert fetch.seed_cache_many([(URL, CHALLENGE, "text/html"), (URL + "2", ACT, "text/html")],
                                 log=net.said.append) == 1
    assert len(_stored(tmp_path)) == 1


@pytest.mark.skipif(len(SAVED) < 28, reason="the saved pages of 2026-12-23 are not on this machine")
def test_all_the_pages_singapore_sent_are_recognised():
    assert {fetch.refusal(f.read_bytes(), 200) for f in SAVED} == {"BOT CHALLENGE"}


def test_the_precompute_catalogue_does_not_take_a_bot_check_for_an_index(monkeypatch):
    from backend.corpus import catalogue
    long_index = _page_with_the_script("The holder shall keep the record. " * 90).decode()

    class R:
        def __init__(self, text):
            self.status_code, self.text, self.content = 200, text, text.encode()
    answers, said, waits = [R(CHALLENGE.decode()), R(long_index)], [], []

    class Client:
        def get(self, url, **kw):
            return answers.pop(0) if len(answers) > 1 else answers[0]
    monkeypatch.setattr(catalogue.time, "sleep", waits.append)
    assert catalogue._get(Client(), "https://list.test/", said.append).text == long_index
    assert len(waits) == 1 and any("BOT CHALLENGE" in s for s in said)
    answers[:] = [R(CHALLENGE.decode())]
    assert catalogue._get(Client(), "https://list.test/", said.append) is None


def test_listing_pages_count_what_was_asked_and_what_never_came(monkeypatch):
    class R:
        def __init__(self, status, text):
            self.status_code, self.text, self.content = status, text, text.encode()
    answers = iter([R(200, "ok"), R(202, CHALLENGE.decode()), R(404, "gone")])

    class Client:
        def get(self, url, **kw):
            return next(answers)
    portal.open_ledger()
    monkeypatch.setattr(portal, "_allowed", lambda url, log: True)
    for i in range(3):
        portal.portal_get(Client(), f"https://list.test/{i}", lambda _m: None, tries=1)
    assert portal.answers() == {"list.test": (3, 1)}             # a dead link is an answer
    monkeypatch.undo()
    portal.open_ledger()
    monkeypatch.setattr(robots, "allowed", lambda *a: (False, "robots.txt unreadable at x"))
    portal.portal_get(Client(), "http://down.test/", lambda _m: None)
    assert portal.answers() == {"down.test": (1, 1)}
