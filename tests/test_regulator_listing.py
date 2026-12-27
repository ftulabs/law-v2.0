"""The regulator-listing lane (`backend/pipeline/adapter_regulator_listing.py`).

Every fixture here is INVENTED: a listing page in the SHAPE of a regulator's index (a table of
rows, a "see all" section link, an iframe-wrapped PDF), not a copy of any real instrument list.
No network: `portal.portal_get` and robots are replaced.
"""
from __future__ import annotations

import pytest

from backend.config import settings
from backend.pipeline import adapter_regulator_listing as R
from backend.pipeline import discovery, portal
from backend.rdtii import get_indicators
from backend.schemas import Economy

LISTING_P1 = """
<html><body>
<a href="/about">About us</a>
<table>
 <tr><td>12/03/2024</td><td><a href="/Docs/View.aspx?id=101">Exampleland Authority (Record
     Keeping by Licensed Operators) Regulations, 2024</a></td>
     <td><a href="/Docs/View.aspx?id=101">PDF</a></td></tr>
 <tr><td>01/02/2019</td><td><a href="/Docs/View.aspx?id=102">Exampleland Authority (Holiday
     Schedule) Directions, 2019</a></td></tr>
 <tr><td>05/05/2023</td><td><a href="/Docs/View.aspx?id=103">View</a> Press release on the
     annual sports day</td></tr>
</table>
<a href="/Docs/List/7">See all directions</a>
<a href="https://validator.example.org/check?uri=https://reg.example.gov/Docs/List/8">valid</a>
</body></html>
"""

LISTING_P2 = """
<html><body><ul>
 <li><a href="https://reg.example.gov/Docs/View.aspx?id=104">Exampleland Authority
   (Cybersecurity Framework) Directions, 2022</a> <span>Jul 03, 2022</span></li>
</ul></body></html>
"""

DOC_101 = ("Regulation 9. Every licensed operator shall maintain records of each transaction "
           "and shall retain such records for a minimum period of eight years. " * 3 +
           "Unrelated text about fees and forms. " * 30)
DOC_104 = ("Every regulated entity shall put in place a cybersecurity policy and shall report "
           "each cybersecurity incident to the Computer Emergency Response Team. " * 3 +
           "Further operational provisions. " * 30)
DOC_102 = "The office shall remain closed on the following days. " * 40

IFRAME_PAGE = ("<html><body><h1>Some Regulations</h1>"
               "<iframe src='../../web/?file=https://www.reg.example.gov/data/att/1700.pdf'>"
               "</iframe></body></html>")


class _Resp:
    def __init__(self, text: str = "", content: bytes | None = None,
                 ctype: str = "text/html", status: int = 200):
        self.text = text
        self.content = content if content is not None else text.encode("utf-8")
        self.headers = {"content-type": ctype}
        self.status_code = status

    def json(self):
        import json
        return json.loads(self.text)


def _html_doc(body: str) -> str:
    return f"<html><body><main><p>{body}</p></main></body></html>"


@pytest.fixture
def fake_site(monkeypatch, tmp_path):
    """A fake regulator: two listing pages, three documents, robots allows all but one path."""
    pages = {
        "https://reg.example.gov/Docs/Index": LISTING_P1,
        "https://reg.example.gov/Docs/List/7": LISTING_P2,
        "https://reg.example.gov/Docs/View.aspx?id=101": _html_doc(DOC_101),
        "https://reg.example.gov/Docs/View.aspx?id=102": _html_doc(DOC_102),
        "https://reg.example.gov/Docs/View.aspx?id=104": _html_doc(DOC_104),
    }
    calls: list[str] = []

    def fake_get(client, url, log, tries=4, memo=False, **kw):
        calls.append(url)
        if url not in pages:
            return None
        return _Resp(pages[url])

    monkeypatch.setattr(portal, "portal_get", fake_get)
    monkeypatch.setattr(portal, "memoized", lambda url: False)
    monkeypatch.setattr(R, "_robots_ok", lambda url: "id=103" not in url)
    monkeypatch.setattr(R, "_seed", lambda url, resp, log: None)
    monkeypatch.setattr(settings, "cache_dir", tmp_path, raising=False)
    monkeypatch.setattr(R, "_cache_dir", lambda: tmp_path)
    monkeypatch.setattr(settings, "discovery_regulator_lanes", True)
    return calls


def _src(**over):
    src = {"name": "Example Regulator", "base_url": "https://reg.example.gov",
           "adapter": "regulator_listing", "language": "en", "min_interval_s": 0.0,
           "listings": [{"kind": "html", "url": "https://reg.example.gov/Docs/Index",
                         "link_pattern": r"/Docs/View\.aspx\?id=\d+",
                         "follow_pattern": r"/Docs/List/\d+$"}],
           "max_screen": 10, "max_docs": 5}
    src.update(over)
    return src


# ─────────────────────────── listing parser ───────────────────────────
def test_html_listing_parser_reads_rows_titles_and_dates():
    rows = R.parse_html_listing(LISTING_P1, "https://reg.example.gov/Docs/Index",
                                r"/Docs/View\.aspx\?id=\d+")
    by_id = {r.url.rsplit("=", 1)[1]: r for r in rows}
    assert set(by_id) == {"101", "102", "103"}            # one row per URL, the PDF dup folded
    assert by_id["101"].title.startswith("Exampleland Authority (Record Keeping")
    assert by_id["101"].date == "12/03/2024"
    # An anchor too short to be a name ("View") takes its row's text instead.
    assert "Press release" in by_id["103"].title
    assert all(r.url.startswith("https://reg.example.gov/") for r in rows)


def test_follow_links_stays_on_the_listing_host():
    got = R.follow_links(LISTING_P1, "https://reg.example.gov/Docs/Index", r"/Docs/List/\d+$")
    assert got == ["https://reg.example.gov/Docs/List/7"]   # not the validator link


def test_json_listing_parser_flattens_nested_groups_and_templates_urls():
    data = {"groups": [{"items": [{"name": "Notice A on data", "link": "/f/a.pdf"},
                                  {"name": "Notice B", "link": "https://x.example/b.pdf"}]},
                       {"items": [{"name": "", "link": "/f/c.pdf"}]}]}
    rows = R.parse_json_listing(data, {"items": "groups[].items[]", "title_field": "name",
                                       "url_field": "link"}, "https://reg.example.gov/")
    assert [r.url for r in rows] == ["https://reg.example.gov/f/a.pdf", "https://x.example/b.pdf"]
    api = {"data": {"List": [{"Title": "Reg X", "FileID": "ab1", "FileName": "x.pdf",
                              "PublishDate": "18/09/2026"}]}}
    rows = R.parse_json_listing(api, {"items": "data.List", "title_field": "Title",
                                      "url_template": "/Download?id={FileID}&fn={FileName}",
                                      "date_field": "PublishDate"}, "https://reg.example.gov")
    assert rows[0].url == "https://reg.example.gov/Download?id=ab1&fn=x.pdf"
    assert rows[0].date == "18/09/2026"


def test_wp_items_take_the_media_id_from_custom_fields():
    items = [{"title": {"rendered": "Rules &amp; Policy"}, "date": "2024-01-02T00:00:00",
              "content": {"rendered": ""}, "acf": {"file": [{"pdf": 30332}]}},
             {"title": {"rendered": "No file at all"}, "content": {"rendered": ""}, "acf": {}}]
    rows = R.parse_wp_items(items, {"file_fields": ["acf.file[].pdf"]}, "https://reg.example.gov")
    assert len(rows) == 1 and rows[0].media_id == 30332 and rows[0].title == "Rules & Policy"


def test_embedded_document_reads_a_pdf_viewer_iframe():
    assert R.embedded_document(IFRAME_PAGE, "https://www.reg.example.gov/legal/regs/x.html") \
        == "https://www.reg.example.gov/data/att/1700.pdf"
    other = IFRAME_PAGE.replace("www.reg.example.gov", "cdn.elsewhere.example")
    assert R.embedded_document(other, "https://www.reg.example.gov/legal/regs/x.html") is None


def test_year_of_reads_gregorian_and_buddhist_era_dates():
    assert R.year_of("18/09/2026") == 2026
    assert R.year_of("Jul 03, 2018") == 2018
    assert R.year_of("ประกาศ เรื่อง มาตรฐาน พ.ศ. 2567") == 2024
    assert R.year_of("no date here") is None


# ─────────────────────────── terms and screening ───────────────────────────
def test_compile_term_handles_india_code_boolean_phrases():
    assert R.compile_term('"monitor" OR "decrypt" AND "information"') == \
        [["monitor", "decrypt"], ["information"]]
    c = R.compile_term('"retain" AND "period" AND "records"')
    assert R.term_in(c, "shall retain the records for a period of five years")
    assert not R.term_in(c, "shall retain the records")


def test_screen_text_attributes_each_indicator_only_to_matching_terms():
    terms = [R.IndTerm("P7-I3", "retain such records"), R.IndTerm("P7-I2", "cybersecurity"),
             R.IndTerm("P6-I1", "outside the territory")]
    got = R.screen_text(DOC_101, terms)
    assert set(got) == {"P7-I3"} and got["P7-I3"]["retain such records"] >= 1
    assert set(R.screen_text(DOC_104, terms)) == {"P7-I2"}


def test_readable_rejects_mojibake_for_a_thai_source():
    thai = "ประกาศคณะกรรมการ เรื่อง มาตรฐานการรักษาความมั่นคงปลอดภัยไซเบอร์ " * 20
    mojibake = "'#>Ö@0คè>Ö##!Ö@#Ö@##?Ö1@ค/@!!?P%คÜ'%อ ?\"RàN&อ#์OหNÜß@!> " * 20
    assert R.readable(thai, "th")
    assert not R.readable(mojibake, "th")
    assert not R.readable("short", "en")


def test_noise_rows_are_not_instruments():
    assert R.is_noise("Press release on the annual sports day")
    assert R.is_noise("ประกาศผู้ชนะการเสนอราคา ซื้อหมึกพิมพ์")
    assert not R.is_noise("Exampleland Authority (Record Keeping) Regulations, 2024")


# ─────────────────────────── the lane end to end (fake site) ───────────────────────────
def test_lane_walks_bounded_screens_and_attributes(fake_site):
    inds = get_indicators(7)
    docs = R.search_regulator_listing(None, _src(), "", Economy.IN, inds, log=lambda m: None)
    titles = {d.title.split("(")[1].split(")")[0]: d for d in docs}
    # Screened by TEXT: the record-keeping regulation (retention) and the cyber directions are
    # kept; the holiday directions say nothing an indicator asks about; the press release is
    # dropped as noise and the robots-refused row never fetched.
    assert set(titles) == {"Record Keeping by Licensed Operators", "Cybersecurity Framework"}
    assert "P7-I3" in titles["Record Keeping by Licensed Operators"].found_by_indicators
    assert "P7-I2" in titles["Cybersecurity Framework"].found_by_indicators
    assert all(d.found_by_terms for d in docs)
    assert all(0.62 <= d.relevance_score <= 0.95 for d in docs)
    assert not any("id=103" in u for u in fake_site)                # robots-refused, not fetched
    # the "see all" section page was followed (row 104 lives only there)
    assert "https://reg.example.gov/Docs/List/7" in fake_site


def test_lane_pagination_is_bounded_and_stops_on_an_empty_page(monkeypatch, fake_site):
    pages_seen: list[str] = []
    real = portal.portal_get

    def spy(client, url, log, **kw):
        pages_seen.append(url)
        if "/Index?page=" in url:
            n = int(url.rsplit("=", 1)[1])
            return _Resp(LISTING_P1 if n == 1 else "<html></html>")
        return real(client, url, log, **kw)

    monkeypatch.setattr(portal, "portal_get", spy)
    src = _src(listings=[{"kind": "html", "url": "https://reg.example.gov/Docs/Index?page={page}",
                          "pages": 6, "link_pattern": r"/Docs/View\.aspx\?id=\d+"}])
    R.search_regulator_listing(None, src, "", Economy.IN, get_indicators(7), log=lambda m: None)
    listing_calls = [u for u in pages_seen if "/Index?page=" in u]
    assert listing_calls == ["https://reg.example.gov/Docs/Index?page=1",
                             "https://reg.example.gov/Docs/Index?page=2"]   # stop at empty


def test_screen_cache_is_reused_on_the_second_call(fake_site):
    inds = get_indicators(7)
    R.search_regulator_listing(None, _src(), "", Economy.IN, inds, log=lambda m: None)
    first = len(fake_site)
    fake_site.clear()
    docs = R.search_regulator_listing(None, _src(), "", Economy.IN, inds, log=lambda m: None)
    assert docs and not any("View.aspx" in u for u in fake_site)       # only listing pages
    assert len(fake_site) < first


def test_title_only_mode_and_unreadable_text_fall_back_to_the_title(fake_site):
    src = _src(screen="title")
    docs = R.search_regulator_listing(None, src, "", Economy.IN, get_indicators(7),
                                      log=lambda m: None)
    assert [d for d in docs if "Cybersecurity" in d.title]        # title names the topic
    assert not any("View.aspx" in u for u in fake_site)            # nothing fetched to screen


def test_off_switch_returns_nothing_and_fetches_nothing(monkeypatch, fake_site):
    monkeypatch.setattr(settings, "discovery_regulator_lanes", False)
    lines: list[str] = []
    assert R.search_regulator_listing(None, _src(), "", Economy.IN, get_indicators(7),
                                      log=lines.append) == []
    assert R.search_in_subordinate(None, {"name": "x"}, "", Economy.IN, get_indicators(7),
                                   log=lines.append) == []
    assert fake_site == [] and all("OFF" in ln for ln in lines)


def test_off_switch_also_withdraws_the_lanes_budget_slots(monkeypatch):
    """discover_live adds `adds_docs` per source; with the family off those slots go too."""
    srcs = [{"economy": "IN", "adapter": "regulator_listing", "adds_docs": 7, "name": "r"}]
    monkeypatch.setattr(discovery, "load_sources", lambda: srcs)
    seen = {}

    def fake_adapter(client, src, query, economy, indicators, log):
        return []

    monkeypatch.setattr(portal, "get_adapter", lambda name: fake_adapter)
    real_cap = discovery._cap

    def spy_cap(docs, max_docs, section_unit):
        seen["max_docs"] = max_docs
        return real_cap(docs, max_docs, section_unit)

    monkeypatch.setattr(discovery, "_cap", spy_cap)
    monkeypatch.setattr(settings, "discovery_per_indicator", False)
    base = settings.discovery_max_docs
    monkeypatch.setattr(settings, "discovery_regulator_lanes", True)
    discovery.discover_live(Economy.IN, pillar=7, log=lambda m: None)
    assert seen["max_docs"] == base + 7
    monkeypatch.setattr(settings, "discovery_regulator_lanes", False)
    discovery.discover_live(Economy.IN, pillar=7, log=lambda m: None)
    assert seen["max_docs"] == base


def test_in_subordinate_says_why_when_no_act_was_found(monkeypatch):
    monkeypatch.setattr(settings, "discovery_regulator_lanes", True)
    lines: list[str] = []
    class _Client:          # a fresh client: the statute lane has recorded no Act on it
        pass

    assert R.search_in_subordinate(_Client(), {"name": "India Code subordinate"}, "",
                                   Economy.IN, get_indicators(7), log=lines.append) == []
    assert any("no Act found" in ln for ln in lines)


def test_in_subordinate_query_follows_the_found_acts():
    q = R._sub_query(["The Example Act, 2000"], '"cyber security"', ("RULE", "REGULATION"))
    assert 'dc.identifier.act_name:"The Example Act, 2000"' in q
    assert "dc.identifier.collection:RULE OR dc.identifier.collection:REGULATION" in q
    assert q.endswith('("cyber security")')


# ─────────────────────────── configuration ───────────────────────────
def test_configured_listings_name_no_instrument():
    """Background knowledge only: every regulator entry configures listing locations and URL
    shapes. A listing spec may not point at a document file, and no entry carries a per-entry
    title/number list."""
    import re
    srcs = [s for s in discovery.load_sources()
            if s.get("adapter") in ("regulator_listing", "in_subordinate")]
    assert {s["economy"] for s in srcs} >= {"IN", "TH"}
    in_order = [s.get("adapter") for s in discovery.load_sources() if s.get("economy") == "IN"]
    assert in_order.index("in_dspace") < in_order.index("in_subordinate")
    for s in srcs:
        for spec in s.get("listings") or []:
            loc = spec.get("url") or spec.get("api_root")
            assert loc and not re.search(r"\.(pdf|docx?)$", loc, re.I), loc
            assert spec.get("kind") in ("html", "json", "wp", "sitemap")
        assert not any(k in s for k in ("titles", "documents", "urls", "law_names"))


def test_json_is_read_from_the_body_not_from_an_httpx_method():
    """A memoised or metered response is a plain record (status/headers/body) with no
    `.json()`; the JSON listing kinds must still read it."""
    class _Plain:
        content = '\ufeff{"docgroup": [{"docitem": [{"doctitle": "T", "doclink": "/a"}]}]}'.encode()
        text = ""
        headers = {"x-wp-totalpages": "2"}
    assert R._json(_Plain())["docgroup"][0]["docitem"][0]["doctitle"] == "T"


def test_in_subordinate_whole_index_query_has_no_act_clause():
    q = R._sub_query([], '"transfer of personal data"', ("RULE", "REGULATION"))
    assert "act_name" not in q and q.endswith('("transfer of personal data")')


def test_per_entity_copies_of_one_instrument_do_not_crowd_the_budget():
    a = "Exampleland Authority (Commercial Banks – Data Security, Technology Risk) Directions, 2025"
    b = "Exampleland Authority (Payments Banks – Data Security, Technology Risk) Directions, 2025"
    c = "Exampleland Authority (Commercial Banks – Customer Records) Directions, 2025"
    assert R.near_duplicate(a, b) and not R.near_duplicate(a, c)
    assert R.diversify([a, b, c], key=lambda t: t) == [a, c, b]


# ─────────────────────────── deterministic ranking (2026-12-22) ───────────────────────────
def test_ranking_does_not_depend_on_the_listings_order():
    """Rows whose titles tie, cut at a `max_screen` inside the tie: the same rows must be
    screened, and in the same order, whatever order the site listed them in."""
    import random
    rows = [R.Row(url=f"https://reg.example.gov/d/{i}", title=f"Exampleland Rules on Topic {c}",
                  date=f"0{1 + i % 3}/05/2024") for i, c in enumerate("ABCDEFGHJKLM")]
    terms = [R.IndTerm("P7-I3", '"retain records"')]
    want = [r.url for _, r in R.prerank(rows, terms, ["P7-I3"])]
    screened = [(r, {"P7-I3": {"retain": 1}}, "text", 0.5) for r in rows]
    want2 = [r.url for _, r, _, _ in R.rank_screened(screened, ["P7-I3"])]
    for seed in range(5):
        mixed = rows[:]
        random.Random(seed).shuffle(mixed)
        assert [r.url for _, r in R.prerank(mixed, terms, ["P7-I3"])] == want
        random.Random(seed).shuffle(screened)
        assert [r.url for _, r, _, _ in R.rank_screened(screened, ["P7-I3"])] == want2


def test_content_key_puts_the_newest_first_and_undated_rows_last():
    row = lambda t, d=None: R.Row(url="u", title=t, date=d)      # noqa: E731
    got = sorted([row("a"), row("b", "2024-02-01"), row("c", "03/02/2024"), row("d", "Jul 03, 2022")],
                 key=R.content_key)
    assert [r.title for r in got] == ["c", "b", "d", "a"]


def test_rows_left_unscreened_by_the_time_budget_are_reported(monkeypatch, fake_site):
    """The clock runs out while reading: the lane must say how many rows it did not read,
    because a later run that reads them will rank differently."""
    now = {"t": 0.0}
    monkeypatch.setattr(R.time, "monotonic", lambda: now["t"])
    real = R.screen_text

    def slow_read(*a, **k):
        now["t"] = 1000.0
        return real(*a, **k)

    monkeypatch.setattr(R, "screen_text", slow_read)
    lines: list[str] = []
    R.search_regulator_listing(None, _src(), "", Economy.IN, get_indicators(7), log=lines.append)
    assert any("NOT screened (time budget" in ln for ln in lines)


# ─────────────────────────── registers, prints and copies (2026-12-23) ───────────────────────────
REGISTER = """
<ul><li data-link="/law/detail/1" data-header="1">Notifications under the Harbour Act
  <ul><li data-link="/law/detail/2" data-header="0">Harbour Board Notice on pilot records</li>
      <li data-link="/law/detail/3" data-header="0">Harbour Board Notice on buoys</li></ul></li>
<li data-link="/news/9" data-header="0">Opening hours</li></ul>
"""


def test_a_register_whose_rows_are_attributes_not_links_is_read():
    rows = R.parse_attr_listing(REGISTER, "https://reg.example.gov/law", r"/law/detail/\d+",
                                "data-link", "data-header")
    assert [r.url for r in rows] == ["https://reg.example.gov/law/detail/2",
                                     "https://reg.example.gov/law/detail/3"]
    assert rows[0].title == "Harbour Board Notice on pilot records"      # not its neighbour's text
    assert rows[0].extra["section"] == "Notifications under the Harbour Act"


def test_a_row_takes_its_family_from_the_listing_then_its_title_then_its_heading():
    from backend.rdtii import document_family as F
    row = R.Row(url="u", title="Pilot records", extra={"section": "Guidelines > Pilots"})
    assert R._family(row, Economy.IN) == F.GUIDELINE
    row.extra = {"spec": {"default_family": F.CIRCULAR}}
    assert R._family(row, Economy.IN) == F.CIRCULAR
    row.extra["spec"] = {"family": F.LICENCE}
    assert R._family(row, Economy.IN) == F.LICENCE


def test_an_amending_row_is_read_after_every_principal_one():
    rows = [R.Row(url=f"u{i}", title=t) for i, t in enumerate(
        ["Clarification on record keeping", "Harbour (Buoys) Regulations, 2020",
         "Harbour (Records) Regulations, 2019 as amended up to May 1, 2024"])]
    order = [r.url for _, r in R.prerank(rows, [], ["P7-I3"])]
    assert order[-1] == "u0"
    assert not R.amends_only(rows[2].title)


def test_the_issuers_name_does_not_make_two_instruments_alike():
    subjects = ["Banking", "Pilots", "Buoys", "Insurance", "Bullion", "Listing", "Funds", "Audit"]
    titles = [f"International Harbour Services Centres Authority ({s}) Regulations"
              for s in subjects]
    common = R.boilerplate(titles)
    assert R.near_duplicate(titles[0], titles[1])
    assert not R.near_duplicate(titles[0], titles[1], ignore=common)
    # nor are two notices under different sections of one Act
    assert not R.near_duplicate("Notice on data sent abroad under section 28 of the Harbour Act",
                                "Notice on data sent abroad under section 29 of the Harbour Act")


def test_a_thai_title_is_matched_on_its_subject():
    title = "ประกาศคณะกรรมการคุ้มครองข้อมูลส่วนบุคคล เรื่อง เครื่องแบบพนักงาน"
    assert R.subject_of(title) == "เครื่องแบบพนักงาน"
    assert R.screen_title(title, [R.IndTerm("P7-I1", "คุ้มครองข้อมูลส่วนบุคคล")]) == {}


def test_one_instrument_takes_one_place_however_often_it_was_reprinted():
    def k(score, title, date):
        return (score, R.Row(url=title, title=title, date=date), {"P7-I3": {"t": 1}}, "text")
    got = R.one_print_each([
        k(0.80, "Harbour (Funds) Regulations, 2025", "01/02/2025"),
        k(0.70, "Harbour (Funds) Regulations, 2025, as amended up to January 30, 2026", "30/01/2026"),
        k(0.60, "Harbour (Funds) Regulations, 2025 (Amended up to July 30, 2025)", "30/07/2025"),
        k(0.50, "Harbour (Funds) Regulations, 2022", "01/01/2022")])
    assert [(s, r.date) for s, r, *_ in got] == [(0.80, "30/01/2026"), (0.50, "01/01/2022")]


def test_one_place_per_rule_and_its_latest_print():
    titles = ["Port Dues Rules, 2021 updated as on 6.4.2023", "Crane Safety Rules, 2004.",
              "Port Dues Rules, 2021.", "Port Dues Rules, 2021 - as on 22.10.2025",
              "Port Dues (Amendment) Rules, 2022", "", ""]
    assert R.one_rule_each(titles, lambda t: t) == [
        "Port Dues Rules, 2021 - as on 22.10.2025", "Crane Safety Rules, 2004.",
        "Port Dues (Amendment) Rules, 2022", "", ""]


def test_each_indicator_puts_forward_its_own_best_rule():
    a, b, c, d = ({"by": w} for w in ({"I2": 9, "I5": 1}, {"I2": 8}, {"I2": 7}, {"I3": 1}))
    assert R.in_turn([a, b, c, d], ["I2", "I3"], lambda r, i: r["by"].get(i, 0)) == [a, d, b, c]


def test_rules_on_an_authoritys_own_posts_are_told_apart():
    assert R._STAFF_RULES.search("Recruitment Rules for Group A and Group B posts of an Agency")
    assert not R._STAFF_RULES.search("The Post Office Regulations, 2024")
    assert R.is_noise("Port Authority (Employees’ Service) Regulations, 2001")


# ── a listing the site serves through its own form; subjects; withdrawn instruments ──────────
FORM_PAGE = """<form id="f" method="post"><input type="hidden" name="__STATE" value="abc"/>
<input type="hidden" name="yr" value=""/><input type="text" name="q" value="x"/></form>"""


def _year_page(rows):
    return "<table>" + "".join(
        f'<tr><td><a href="Index.aspx?Id={i}">REF/{i}</a></td><td>1.4.{y}</td><td>Dept</td>'
        f"<td>{t}</td><td>All operators</td></tr>" for i, y, t in rows) + "</table>"


def test_a_form_listing_is_read_year_by_year_with_the_pages_own_fields(monkeypatch):
    sent = []

    class Pacer:
        def get(self, client, url, log, **kw):
            return _Resp(FORM_PAGE)

        def post(self, client, url, data, log):
            sent.append(data)
            y = data["yr"]
            return _Resp(_year_page([(int(y), y, f"Records of {y}")])) if y != "2024" else None

    monkeypatch.setattr(R.time, "localtime", lambda: type("T", (), {"tm_year": 2025})())
    spec = {"kind": "html", "url": "https://reg.example.gov/Index.aspx",
            "form": {"year_field": "yr", "first_year": 2023, "fields": {"mo": "0"}},
            "link_pattern": r"Index\.aspx\?Id=(?P<id>\d+)", "title_cell": 3,
            "url_template": "https://reg.example.gov/Text.aspx?Id={id}"}
    rows, _ = R.walk_listing(None, spec, "https://reg.example.gov", Pacer(), lambda m: None,
                             lambda: False)
    assert [d["yr"] for d in sent] == ["2025", "2024", "2023"]
    assert sent[0] == {"__STATE": "abc", "yr": "2025", "mo": "0"}      # hidden fields only
    # the subject cell names the row, the site's full-text address replaces the index one, and
    # a year that did not answer loses that year only
    assert [(r.title, r.url) for r in rows] == [
        ("Records of 2025", "https://reg.example.gov/Text.aspx?Id=2025"),
        ("Records of 2023", "https://reg.example.gov/Text.aspx?Id=2023")]


def test_copies_issued_per_class_of_institution_are_one_subject():
    a = "Example Bank (Small Lenders – Outsourcing of Services) Directions, 2025"
    b = "Example Bank (Rural Lenders - Outsourcing of Services) Directions, 2025 (Updated)"
    c = "Example Bank (Small Lenders – Record Keeping) Directions, 2025"
    assert R.near_duplicate(a, b) and not R.near_duplicate(a, c)


def test_title_topics_count_whole_words_of_the_subject():
    topics = ["records", "payments"]
    assert R.topic_count("Keeping of Records by Payments Operators", topics) == 2
    assert R.topic_count("Recordsmanship", topics) == 0
    assert R.topic_count("Example (Payments Banks – Branch Opening) Directions", topics) == 0


def test_by_topic_puts_subjects_first_and_amendments_and_copies_last():
    rows = [R.Row(url=str(i), title=t) for i, t in enumerate([
        "Holiday schedule", "Records (Amendment) Directions, 2024",
        "Example (Small Lenders – Records) Directions", "Example (Rural Lenders – Records) Directions",
        "Payment of fees"])]
    got = [r.title for _, r in R.by_topic([(0.5, r) for r in rows], ["records", "payment"])]
    assert sorted(got) == sorted(r.title for r in rows)
    assert got[:2] == ["Example (Small Lenders – Records) Directions", "Payment of fees"]
    assert got[-1] == "Records (Amendment) Directions, 2024"


def test_what_the_regulator_lists_as_withdrawn_is_not_returned(monkeypatch):
    def walk(client, spec, *a, **k):
        ids = (101,) if spec.get("withdrawn") else (101, 104)
        return [R.Row(url=f"https://reg.example.gov/{i}",
                      title=f"Cybersecurity Framework Directions {i}") for i in ids], 1

    monkeypatch.setattr(R, "walk_listing", walk)
    monkeypatch.setattr(R, "_robots_ok", lambda u: True)
    monkeypatch.setattr(R, "_load", dict)
    monkeypatch.setattr(R, "_save", lambda d: None)
    said = []
    docs = R.search_regulator_listing(
        None, {"name": "reg", "base_url": "https://reg.example.gov", "terms_from": "in_dspace",
               "screen": "title", "listings": [{}, {"withdrawn": True}]},
        "", Economy.IN, get_indicators(7), said.append)
    assert [d.source_url for d in docs] == ["https://reg.example.gov/104"]
    assert "1 withdrawn by the regulator" in said[-1]


def test_a_rule_is_found_by_its_own_title_whatever_its_parent_act(monkeypatch):
    from backend.pipeline import adapter_india as A

    def item(n, title):
        return {"handle": f"h{n}", "uuid": str(n), "metadata": {
            "dc.title": [{"value": title}], "dc.identifier.collection": [{"value": "RULE"}]}}
    asked = []

    def get(client, path, query="", **_):
        asked.append(query)
        return {"q": query}

    def objects(data):
        if 'dc.title:("records")' in data["q"]:
            return 1, [item(1, "The Operators (Keeping of Records) Rules, 2005")]
        return 1, [item(2, "The Holiday Rules, 1999")]
    monkeypatch.setattr(A, "_get", get)
    monkeypatch.setattr(A, "_objects", objects)
    monkeypatch.setattr(A, "is_central", lambda it: True)
    monkeypatch.setattr(A, "_run_state",
                        lambda c: {"score": __import__("collections").Counter({"Some Act": 1.0})})
    monkeypatch.setattr(R, "_bitstream_pdf", lambda c, it: f"https://x.example/{it['uuid']}.pdf")
    src = {"name": "sub", "terms_from": "in_dspace", "max_queries": 1, "max_docs": 5,
           "title_topics_by_indicator": {"P7-I3": ["records"]}}
    inds = [i for i in get_indicators(7) if i.indicator_id == "P7-I3"]
    docs = R.search_in_subordinate(object(), src, "", Economy.IN, inds, lambda m: None)
    assert docs[0].title == "The Operators (Keeping of Records) Rules, 2005"
    assert docs[0].found_by_indicators == ["P7-I3"]
    assert sum("dc.title" in q for q in asked) == 1


# ─────────────────── a site drawn by a script: sitemap + escaped links (2026-12-25) ───────────
A1, A2, A3 = (f"/assets/{c * 8}-0000-4000-8000-{c * 12}" for c in "abc")


def _drawn(title: str, body: str) -> str:
    """The SHAPE of a page whose content is only an escaped string inside a script."""
    esc = body.replace('"', '\\\\\\"').replace("<", "\\\\u003c").replace(">", "\\\\u003e")
    return (f"<html><head><title>EXA | {title}</title></head><body><h1>{title}</h1>"
            f'<script>self.__f.push([1,"{esc}"])</script></body></html>')


SITEMAP = "<urlset>" + "".join(f"<url><loc>https://reg.example.gov{p}</loc></url>" for p in (
    "/guides/guide-to-breach-reports", "/guides/guide-without-a-document", "/news/a-party",
    "/rules/call-service-framework", "/rules/ship-station-licence")) + "</urlset>"


def test_links_inside_an_escaped_string_are_read():
    html = _drawn("X", f'<p>See <a href="{A1}.pdf">Conditions for call services</a></p>')
    assert R.parse_html_listing(html, "https://reg.example.gov/x", r"/assets/[0-9a-f-]{36}") == []
    rows = R.parse_html_listing(R.unescape_page(html), "https://reg.example.gov/x",
                                r"/assets/[0-9a-f-]{36}")
    assert [(r.url, r.title) for r in rows] == [
        (f"https://reg.example.gov{A1}.pdf", "Conditions for call services")]


def _pages(monkeypatch, pages):
    asked = []

    def get(client, url, log, tries=4, memo=False, **kw):
        asked.append(url)
        body = pages.get(url)
        return (_Resp(content=body, ctype="application/pdf") if isinstance(body, bytes)
                else _Resp(body) if body else None)
    monkeypatch.setattr(portal, "portal_get", get)
    return asked


def _pdf(text: str) -> bytes:
    """One page of text, written by hand: no PDF writer is among the requirements."""
    import textwrap
    lines = [x for row in text.splitlines() for x in (textwrap.wrap(row, 100) or [""])]
    shown = " ".join("(%s) Tj T*" % x.replace("\\", "").replace("(", r"\(").replace(")", r"\)")
                     for x in lines)
    body = f"BT /F1 8 Tf 10 TL 40 800 Td {shown} ET".encode("latin-1", "replace")
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
               b"/Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n%s\nendstream" % (len(body), body),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, at = b"%PDF-1.4\n", []
    for n, o in enumerate(objects, 1):
        at.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, o)
    table = b"".join(b"%010d 00000 n \n" % a for a in at)
    return out + (b"xref\n0 6\n0000000000 65535 f \n%strailer\n<< /Size 6 /Root 1 0 R >>\n"
                  b"startxref\n%d\n%%%%EOF" % (table, len(out)))


def test_a_sitemap_lists_pages_and_each_page_leads_to_its_document(fake_site, monkeypatch):
    base = "https://reg.example.gov"
    asked = _pages(monkeypatch, {
        f"{base}/sitemap.xml": SITEMAP,
        f"{base}/guides/guide-to-breach-reports": _drawn(
            "Guide to Cybersecurity Breach Reports", f'<a href="{A2}">here</a>'),
        f"{base}/guides/guide-without-a-document": _drawn("Guide without one", "<p>soon</p>"),
        f"{base}{A2}": _pdf(DOC_104)})
    src = _src(listings=[{"kind": "sitemap", "url": f"{base}/sitemap.xml",
                          "link_pattern": "/guides/", "document_pattern": r"/assets/[0-9a-f-]{36}",
                          "family": "guideline"}])
    for _ in range(2):                                      # the second time from the cache
        docs = R.search_regulator_listing(None, src, "", Economy.SG, get_indicators(7),
                                          lambda _m: None)
        assert [(d.source_url, d.title, d.document_family) for d in docs] == [
            (f"{base}{A2}", "Guide to Cybersecurity Breach Reports", "guideline")]
    assert not any("/news/" in u for u in asked)


def test_pages_of_a_sitemap_can_themselves_list_the_documents(fake_site, monkeypatch):
    base = "https://reg.example.gov"
    asked = _pages(monkeypatch, {
        f"{base}/sitemap.xml": SITEMAP,
        f"{base}/rules/call-service-framework": _drawn(
            "Call services", f'<a href="{A3}.pdf">\\n Specific Conditions for Call Services</a>'),
        f"{base}/holders": _drawn("Holders", f'<ul><li><a href="{A1}">Big Carrier Pte Ltd</a>'
                                             f'</li></ul>')})
    walk = lambda spec: R.walk_listing(None, spec, base, R._Pacer(0), lambda _m: None,  # noqa: E731
                                       lambda: False)[0]
    rows = walk({"kind": "sitemap", "url": f"{base}/sitemap.xml", "page_pattern": "/rules/",
                 "page_skip": "station", "link_pattern": "/assets/", "escaped_links": True})
    assert [(r.title, r.extra["section"]) for r in rows] == [
        ("Specific Conditions for Call Services", "Call services")]
    assert f"{base}/rules/ship-station-licence" not in asked
    rows = walk({"kind": "html", "url": f"{base}/holders", "link_pattern": "/assets/",
                 "escaped_links": True, "title_template": "Carrier licence: {title}"})
    assert [r.title for r in rows] == ["Carrier licence: Big Carrier Pte Ltd"]


def test_a_register_of_one_form_gives_its_longest_and_its_oldest_only():
    form, other = {"keep_longest": 1, "keep_oldest": 1}, {}
    rows = [R.Row(url=u, title=u, extra={"spec": sp, "pages": n, "since": y, "place": i})
            for i, (u, sp, n, y) in enumerate((
                ("late", form, 5, 2011), ("long", form, 50, 2001), ("first", form, 4, 1992),
                ("same year, lower down", form, 4, 1992), ("undated", form, 4, None),
                ("c", other, 3, None), ("d", other, 2, None)))]
    kept = [(1.0, r, {}, "text") for r in rows]
    few = lambda: [k[1].url for k in R.few_of_a_register(  # noqa: E731
        kept, lambda r: r.extra["pages"], lambda r: r.extra["since"])]
    assert few() == ["long", "first", "c", "d"]
    form["keep_oldest"] = 0
    assert few() == ["long", "c", "d"]


def test_a_licence_is_dated_by_its_first_issue_not_by_the_act_it_names():
    assert R.issued_year("UNDER SECTION 5 OF THE TELECOMMUNICATIONS ACT 1999 \n"
                         "ISSUED ON 1 APRIL 2008 \nRENEWED ON 1 APRIL 2017") == 2008
    assert R.issued_year("LICENCE GRANTED BY THE AUTHORITY UNDER THE ACT 1999") is None


def test_singapore_reads_its_regulators_live_on_their_own_places():
    srcs = {s["name"]: s for s in discovery.load_sources() if s["economy"] == "SG"
            and s.get("adapter") == "regulator_listing"}
    assert {s["base_url"] for s in srcs.values()} == {"https://www.pdpc.gov.sg",
                                                      "https://www.imda.gov.sg"}
    for s in srcs.values():
        assert 0 < s["max_docs"] == s["adds_docs"] <= 16


# ─────────────────────────── time, past texts, files (2026-12-27) ───────────────────────────
def test_a_listing_that_used_the_whole_budget_still_gets_its_documents_read(monkeypatch, fake_site):
    """The walk alone took longer than `budget_s`, and the lane returned nothing although every
    text it wanted was one short request away, or already stored."""
    now = {"t": 0.0}
    monkeypatch.setattr(R.time, "monotonic", lambda: now["t"])
    real = R.walk_listing

    def slow_walk(*a, **k):
        out = real(*a, **k)
        now["t"] += 1000.0
        return out

    monkeypatch.setattr(R, "walk_listing", slow_walk)
    docs = R.search_regulator_listing(None, _src(), "", Economy.IN, get_indicators(7), log=print)
    assert any("Record Keeping" in d.title for d in docs)
    # A second run whose clock is past every limit still uses what is stored.
    again = R.search_regulator_listing(None, _src(budget_s=0.001), "", Economy.IN,
                                       get_indicators(7), log=print)
    assert {d.source_url for d in again} == {d.source_url for d in docs}


WITHDRAWN = """
<table><tr><td>1</td><td>EA.12/2018</td><td>Storage of Customer Records</td><td>Apr 06, 2018</td>
 <td><a href="/Docs/View.aspx?id=101">EA.12/2018</a></td></tr>
<tr><td>2</td><td>EA.9/2001</td><td>Customer Records of Old</td><td>May 01, 2001</td>
 <td><a href="/Docs/View.aspx?id=105">EA.9/2001</a></td></tr></table>
"""


def _withdrawn_src(**over):
    listing = _src()["listings"][0]
    return _src(listings=[listing, {"kind": "html", "withdrawn": True, "title_cell": 2,
                                    "url": "https://reg.example.gov/Docs/Withdrawn",
                                    "link_pattern": r"/Docs/View\.aspx\?id=\d+"}],
                title_topics=["records", "cybersecurity"], **over)


def _with_withdrawn_page(monkeypatch):
    was = portal.portal_get
    monkeypatch.setattr(portal, "portal_get", lambda client, url, log, **kw: (
        _Resp(WITHDRAWN) if url.endswith("/Withdrawn") else was(client, url, log, **kw)))


def test_withdrawn_texts_stay_out_unless_the_source_asks_for_them(monkeypatch, fake_site):
    _with_withdrawn_page(monkeypatch)
    docs = R.search_regulator_listing(None, _withdrawn_src(), "", Economy.IN, get_indicators(7),
                                      log=print)
    assert docs and not any("id=101" in d.source_url for d in docs)


def test_withdrawn_texts_take_places_of_their_own_and_are_marked(monkeypatch, fake_site):
    _with_withdrawn_page(monkeypatch)
    plain = R.search_regulator_listing(None, _withdrawn_src(max_docs=1), "", Economy.IN,
                                       get_indicators(7), log=print)
    docs = R.search_regulator_listing(None, _withdrawn_src(max_docs=1, past_docs=3, past_since=2015),
                                      "", Economy.IN, get_indicators(7), log=print)
    assert [d.source_url for d in docs[:1]] == [d.source_url for d in plain]    # nothing displaced
    (past,) = docs[1:]                                       # the 2001 one is before `past_since`
    assert past.title == "Storage of Customer Records" + R.PAST
    assert past.law_name == "Storage of Customer Records"
    assert past.relevance_score < docs[0].relevance_score


def test_an_earlier_edition_is_known_by_its_name_and_older_year():
    row = lambda t: R.Row(url=t, title=t)      # noqa: E731
    now = row("EA (Market Brokers) Regulations, 2025 as amended up to January 12, 2026")
    old = row("EA (Market Brokers) Regulations, 2021, as amended up to July 03, 2023")
    other = row("EA (Warehouses) Regulations, 2019")
    assert R.earlier_editions([now, old, other], [now]) == [old]
    assert R.earlier_editions([now, old, other], [other]) == []


def test_two_prints_are_one_instrument_whatever_their_commas():
    kept = [(0.7, R.Row(url="a", title="EA (Brokers) Regulations 2025 as amended upto 05 May, 2026"),
             {}, "text"),
            (0.8, R.Row(url="b", title="EA (Brokers) Regulations, 2025"), {}, "text")]
    assert [(k[0], k[1].url) for k in R.one_print_each(kept)] == [(0.8, "a")]


def test_wordpress_file_given_as_an_object_needs_no_second_request():
    items = [{"title": {"rendered": "Licence Agreement"}, "date": "2026-05-01",
              "acf": {"pdf": {"id": 57, "url": "https://dept.example.gov/up/a1.pdf"}}},
             {"title": {"rendered": "Licence Fee"}, "acf": {"pdf": 58}},
             {"title": {"rendered": "A page with no file"}, "acf": {"pdf": False}}]
    a, b = R.parse_wp_items(items, {"file_fields": ["acf.pdf"]}, "https://dept.example.gov")
    assert (a.url, a.media_id) == ("https://dept.example.gov/up/a1.pdf", None)
    assert (b.url, b.media_id) == ("wp-media:58", 58)


def test_only_a_row_without_its_own_file_is_opened():
    page = """<table>
      <tr><td>Act A</td><td><a href="/files/a.pdf">a</a></td><td><a href="/group/1">all</a></td></tr>
      <tr><td>Act B</td><td></td><td><a href="/group/2">all</a></td></tr></table>"""
    left = R.without_a_file(page, "https://dept.example.gov/list", r"/files/[^?#]+\.pdf$")
    assert R.follow_links(left, "https://dept.example.gov/list", r"/group/\d+$") == \
        ["https://dept.example.gov/group/2"]


@pytest.mark.parametrize("title", [
    "Chapter IV - The Chit (Accounts and Audit) Rules, 2014.",
    "Chit (Accounts and Audit) Second Amendment Rules, 2019",
    "The Chit (Accounts and Audit) Amendment Rules"])
def test_a_rule_and_its_amendments_share_their_subject(title):
    assert R._rule_subject(title) == "chit accounts audit"


@pytest.mark.parametrize("title, changes", [
    ("The Chit (Accounts) Second Amendment Rules, 2019", True),
    ("The Chit (Accounts) Rules, 2023", True),             # filed under the Rule's own name
    ("Chit (Accounts) Rules, 2005", False),                # the Rule itself
    ("The Chit (Inspection) Amendment Rules, 2019", False)])
def test_which_items_amend_a_rule(title, changes):
    assert R.changes_rule(title, "The Chit (Accounts) Rules, 2005") is changes


def test_of_two_undated_files_the_one_amended_last_is_kept():
    assert R.amended_to("Inserted by G.S.R. 12(E), dated 7th March, 2023 [w.e.f. 19.07.2024]") == 2024
    assert R.amended_to("Made in 2023. Nothing was changed.") == 0
    old, new = (R.Row(url=u, title="Chit (Accounts) Rules, 2005", extra={"amended_to": y})
                for u, y in (("a", 2015), ("b", 2024)))
    ((_, kept, *_),) = R.one_print_each([(0.9, old, {}, "text"), (0.8, new, {}, "text")])
    assert kept is new


def test_an_indian_amendment_is_not_a_copy_of_its_rule():
    def doc(title, economy, url):
        return portal.make_doc(economy, url, title, "p", law_name=title)
    titles = ["Chit (Accounts) Rules, 2005", "Chit (Accounts) Amendment Rules, 2019",
              "Chit (Accounts) Amendment Rules, 2023"]
    kept = lambda e: {d.title for d in discovery._dedup_by_law_title(      # noqa: E731
        [doc(t, e, f"https://x.example/{i}") for i, t in enumerate(titles)])}
    assert kept(Economy.IN) == set(titles)
    assert kept(Economy.TH) == {titles[0]}                  # unchanged elsewhere
