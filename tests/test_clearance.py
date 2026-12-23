"""Singapore's portal lets about six requests through without its browser token, then refuses
(2026-12-23). The token is fetched once, up front, and goes with every request to that host."""
import base64
import sys
import types

import pytest

from backend.config import settings
from backend.pipeline import clearance, fetch, portal, robots, scrapling_fetch as sf

HOST = "sso.agc.gov.sg"
ACT = f"https://{HOST}/Act/CoA1967?ViewType=Pdf"
PDF = b"%PDF-1.7 Companies Act 1967"
CHALLENGE = b"<html><script>window.awsWafCookieDomainList = [];window.gokuProps = {}</script></html>"


@pytest.fixture
def portal_with_waf(monkeypatch, tmp_path):
    """Answers a request that carries a token it still honours; refuses every other one."""
    class P:
        now, issues, opened, valid, said = 1000.0, True, 0, set(), []

        def answer(self, headers):
            ok = (headers or {}).get("Cookie") in self.valid
            return (200, PDF) if ok else (202, CHALLENGE)
    p = P()
    p.valid, p.said = set(), []

    def cookie(url, name, log=None, **_k):
        p.opened += 1
        if not p.issues:
            return None
        p.valid = {f"{name}=t{p.opened}"}
        return f"t{p.opened}"

    def scrape(url, browser=False, log=None, headers=None, **_k):
        if browser:
            return None
        status, body = p.answer(headers)
        return sf.ScrapeResult(body, "application/pdf" if status == 200 else "text/html", status,
                               "scrapling-fetcher")
    monkeypatch.setattr(settings, "crawl_clearance_hosts", {HOST: 240.0})
    monkeypatch.setattr(settings, "fetch_browser_on_block", True)
    monkeypatch.setattr(settings, "cache_dir", str(tmp_path))
    monkeypatch.setattr(settings, "crawl_fetcher", "scrapling")
    monkeypatch.setattr(clearance, "_held", {})
    monkeypatch.setattr(clearance, "time", types.SimpleNamespace(monotonic=lambda: p.now))
    monkeypatch.setattr(fetch, "_throttled", {})
    monkeypatch.setattr(fetch, "_polite_wait", lambda *a, **k: None)
    monkeypatch.setattr(fetch, "_httpx_fetch", lambda *a, **k: None)
    monkeypatch.setattr(robots, "allowed", lambda *a, **k: (True, ""))
    monkeypatch.setattr(sf, "available", lambda: True)
    monkeypatch.setattr(sf, "browser_cookie", cookie)
    monkeypatch.setattr(sf, "fetch", scrape)
    portal.open_ledger()
    return p


def _get(p, n):
    return fetch.fetch_to_cache(f"https://{HOST}/Act/A{n}?ViewType=Pdf", log=p.said.append)


def test_one_visit_by_the_browser_serves_every_document(portal_with_waf):
    p = portal_with_waf
    assert all(_get(p, n) for n in range(30)) and p.opened == 1
    assert not any("CHALLENGE" in s for s in p.said)


def test_the_token_is_renewed_before_it_runs_out(portal_with_waf):
    p = portal_with_waf
    for n in range(30):                                  # 30 Acts at 20 s each: ten minutes
        assert _get(p, n)
        p.now += 20
    assert p.opened == 3 and not any("CHALLENGE" in s for s in p.said)


def test_without_a_token_the_refusal_is_reported_and_nothing_is_stored(portal_with_waf, tmp_path):
    p = portal_with_waf
    p.issues = False
    assert [_get(p, n) for n in range(6)] == [None] * 6
    assert p.opened == 1                                  # the browser is not sent again and again
    assert fetch.why_missing(f"https://{HOST}/Act/A0?ViewType=Pdf")[0] == fetch.REFUSED
    assert not list(tmp_path.glob("*.pdf")) and not list(tmp_path.glob("*.html"))


def test_a_token_that_ran_out_early_is_replaced_but_a_fresh_one_is_not(portal_with_waf):
    p = portal_with_waf
    assert _get(p, 0)
    p.valid = set()
    assert _get(p, 1) is None and _get(p, 2) is None and p.opened == 1
    p.now += 100
    assert _get(p, 3) is None and p.opened == 1            # this refusal is what shows it ran out
    fetch._throttled.clear()
    assert _get(p, 4) and p.opened == 2


def test_the_index_pages_carry_it_too_and_other_hosts_never_do(portal_with_waf, monkeypatch):
    monkeypatch.setattr(portal, "_allowed", lambda *a: True)
    seen = []

    class Client:
        def get(self, url, **kw):
            seen.append(kw)
            return types.SimpleNamespace(status_code=200, content=b"x", text="x")
    portal.portal_get(Client(), f"https://{HOST}/Browse/Act/Current/All", lambda *_: None)
    portal.portal_get(Client(), "https://other.test/list", lambda *_: None)
    assert seen == [{"headers": {"Cookie": "aws-waf-token=t1"}}, {}]


@pytest.mark.parametrize("off", [{"crawl_clearance_hosts": {}}, {"fetch_browser_on_block": False}])
def test_it_can_be_switched_off(portal_with_waf, monkeypatch, off):
    for k, v in off.items():
        monkeypatch.setattr(settings, k, v)
    assert clearance.headers_for(ACT) == {} and portal_with_waf.opened == 0


def test_robots_is_asked_before_the_front_page_is_opened(portal_with_waf, monkeypatch):
    monkeypatch.setattr(robots, "allowed", lambda url, *a: (False, "disallowed"))
    assert clearance.headers_for(ACT) == {} and portal_with_waf.opened == 0


def test_the_pdf_view_is_downloaded_from_inside_the_site_not_navigated_to(monkeypatch):
    opened = []

    class Page:
        def evaluate(self, js, u):
            assert u == ACT
            return {"status": 200, "ct": "application/pdf", "b64": base64.b64encode(PDF).decode()}

    def browse(url, **kw):
        opened.append(url)
        kw["page_action"](Page())
    mod = types.ModuleType("scrapling.fetchers")
    mod.StealthyFetcher = types.SimpleNamespace(fetch=browse)
    monkeypatch.setitem(sys.modules, "scrapling.fetchers", mod)
    res = sf.browser_fetch(ACT, log=lambda *_: None)
    assert opened == [f"https://{HOST}/"] and res.body == PDF


def test_the_browser_waits_for_the_cookie_the_script_sets(monkeypatch):
    class Page:
        waits = 0

        def wait_for_timeout(self, ms):
            self.waits += 1

        @property
        def context(self):
            jar = [{"name": "_ga", "value": "x"}]
            if self.waits > 2:
                jar.append({"name": clearance.TOKEN, "value": "tok"})
            return types.SimpleNamespace(cookies=lambda url: jar)
    mod = types.ModuleType("scrapling.fetchers")
    mod.StealthyFetcher = types.SimpleNamespace(fetch=lambda url, **kw: kw["page_action"](Page()))
    monkeypatch.setitem(sys.modules, "scrapling.fetchers", mod)
    assert sf.browser_cookie(f"https://{HOST}/", clearance.TOKEN) == "tok"
    assert sf.browser_cookie(f"https://{HOST}/", "never") is None
