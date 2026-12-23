"""The precompute regulator sweep tells a refusal from an empty page. Pages here are invented."""
from __future__ import annotations

import pytest

from backend.corpus import regulator
from backend.pipeline import portal


class _Resp:
    def __init__(self, text, status=200, ctype="text/html"):
        self.text, self.status_code = text, status
        self.content, self.headers = text.encode(), {"content-type": ctype}

    def json(self):
        import json
        return json.loads(self.text)


CHALLENGE = "<html><head><title>Just a moment...</title></head><body></body></html>"
INDEX = ('<html><body><a href="/files/code-of-practice-on-personal-data.pdf">Code of Practice on '
         'personal data for harbours</a></body></html>')


@pytest.fixture
def site(monkeypatch):
    monkeypatch.setattr(portal, "_allowed", lambda url, log: "forbidden" not in url)
    monkeypatch.setattr(portal.time, "sleep", lambda s: None)
    monkeypatch.setattr(regulator.time, "sleep", lambda s: None)
    portal.open_ledger()
    return {"host": "reg.example.gov", "remit": "data_protection", "strategies": ["crawl"]}


def _client(monkeypatch, answer):
    import httpx

    class Client:
        def __init__(self, *a, **k): ...
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def get(self, url, **kw): return answer(url)
    monkeypatch.setattr(httpx, "Client", Client)


def test_a_bot_check_is_not_an_empty_site(monkeypatch, site):
    _client(monkeypatch, lambda url: _Resp(CHALLENGE))
    said = []
    assert regulator.enumerate_site("SG", site, said.append) == []
    assert regulator.unanswered("reg.example.gov") == 1
    assert any("INCOMPLETE" in m for m in said)


def test_a_site_that_answers_is_read_and_nothing_is_counted_lost(monkeypatch, site):
    _client(monkeypatch, lambda url: _Resp(INDEX))
    said = []
    rows = regulator.enumerate_site("SG", site, said.append)
    assert [r["collection"] for r in rows] == ["code_of_practice"]
    assert regulator.unanswered("reg.example.gov") == 0
    assert not any("INCOMPLETE" in m for m in said)


def test_a_missing_page_is_an_answer(monkeypatch, site):
    _client(monkeypatch, lambda url: _Resp("gone", 404))
    regulator.enumerate_site("SG", site, lambda m: None)
    assert regulator.unanswered("reg.example.gov") == 0


def test_the_sweep_honours_robots(monkeypatch, site):
    asked = []
    _client(monkeypatch, lambda url: asked.append(url) or _Resp(INDEX))
    regulator.enumerate_site("SG", {**site, "base": "https://reg.example.gov/forbidden"},
                             lambda m: None)
    assert asked == []


def test_a_challenged_wordpress_index_is_counted(monkeypatch, site):
    _client(monkeypatch, lambda url: _Resp(CHALLENGE))
    assert regulator.enumerate_site("SG", {**site, "strategies": ["wp_media", "sitemap"]},
                                    lambda m: None) == []
    assert regulator.unanswered("reg.example.gov") >= 2
