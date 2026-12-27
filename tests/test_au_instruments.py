"""Australia's regulations and rules: listed in full, chosen by name. No network; the register's
answers are synthetic in its own shape."""
from __future__ import annotations

import json
import urllib.parse

import pytest

from backend.config import settings
from backend.pipeline import adapter_au_instruments as A
from backend.pipeline import discovery, portal
from backend.rdtii.indicators import get_indicators
from backend.schemas import Economy


def _it(tid, name, principal=True):
    return {"id": tid, "name": name, "isPrincipal": principal, "makingDate": "2021-03-18T00:00:00"}


REGS = [_it("F2021L1", "Telecommunications Regulations 2021"),
        _it("F2021L2", "Telecommunications Amendment (Fees) Regulations 2021", False),
        _it("F2021L3", "Criminal Code (Terrorist Organisation—Example Group) Regulations 2021"),
        _it("F2021L4", "Fisheries Management Regulations 2019"),
        _it("F2001B5", "Corporations Regulations 2001"),
        _it("F2021L6", "Foreign Evidence (Criminal Code) Regulations 2018")]
SRC = {"name": "Register", "api_base": "https://api.example.gov.au/v1/titles", "max_volumes": 2,
       "max_docs": 5}


class _Resp:
    status_code = 200

    def __init__(self, rows):
        self.text = json.dumps({"value": rows})

    def json(self):
        return json.loads(self.text)


@pytest.fixture
def register(monkeypatch):
    asked = []

    def get(client, url, log, tries=4, memo=False, **kw):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        asked.append(q)
        rows = REGS if "'Regulations'" in q["$filter"] else []
        return _Resp(rows[int(q["$skip"]):][:int(q["$top"])])
    monkeypatch.setattr(portal, "portal_get", get)
    monkeypatch.setattr(A, "_LISTED", {})
    monkeypatch.setattr(A, "_PAGE", 4)
    monkeypatch.setattr(settings, "crawl_delay_seconds", 0)
    monkeypatch.setattr(settings, "discovery_regulator_lanes", True)
    monkeypatch.setattr(discovery, "_au_compilation_pdf_urls",
                        lambda tid: ["v"] * (7 if tid == "F2001B5" else 1))
    return asked


def _run(log=lambda _m: None):
    return A.search_au_instruments(None, SRC, "", Economy.AU, get_indicators(7), log)


def test_the_regulations_of_a_relevant_act_are_found_and_nothing_else(register):
    said = []
    docs = _run(said.append)
    assert [d.title for d in docs] == ["Telecommunications Regulations 2021"]
    assert docs[0].document_family == "subsidiary"
    assert docs[0].source_url.endswith("/F2021L1")
    assert "Corporations Regulations 2001" in said[-1]            # too long, and said so


def test_the_list_is_read_to_its_end_once_for_both_pillars(register):
    _run(), _run()
    assert [(q["$skip"]) for q in register] == ["0", "4", "0"]    # Regulations twice, Rules once


def test_the_switch_leaves_the_acts_only_run(register, monkeypatch):
    monkeypatch.setattr(settings, "discovery_regulator_lanes", False)
    assert _run() == [] and register == []


def test_coverage_reads_the_name_from_its_beginning():
    f = ["telecommunications", "interception and access", "criminal code"]
    assert A.coverage("Telecommunications (Interception and Access) Regulations 2017", f) == 1.0
    assert A.coverage("Criminal Code (Terrorist Organisation—Example) Regulations 2021", f) < 0.6
    assert A.coverage("Telecommunications (Fees) Rules (LIN 22/026) 2022", f) == 0.5
    assert A.coverage("Foreign Evidence (Criminal Code) Regulations 2018", f) == 0.0


def test_an_instrument_entered_later_is_not_taken_for_a_bill():
    at = "https://www.legislation.gov.au/"
    assert discovery._au_title_id(at + "F2001B00274") == "F2001B00274"
    assert discovery._au_title_id(at + "C2004B00274") is None


def test_a_slow_title_search_is_waited_for_and_not_asked_twice():
    """On 2026-12-27 the API took 38 to 52 s a search; at 30 s every search was dropped."""
    import httpx

    from backend.pipeline import discovery
    from backend.schemas import Economy
    asked = []

    class Slow:
        def get(self, url, **kw):
            asked.append(kw["timeout"])
            raise httpx.ReadTimeout("slow")
    log = []
    assert discovery._search_au_api(Slow(), {"api_base": "https://api.example/titles"}, "privacy act",
                                    Economy.AU, None, log.append) == []
    assert asked == [discovery._AU_API_WAIT_S] and asked[0] >= 90
    assert "skipping" in log[0]
