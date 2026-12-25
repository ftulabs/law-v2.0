"""Russia read from the President's bank of documents when pravo.gov.ru does not answer.

Result rows and document pages are synthetic, in the shape the site serves (2026-12-25); no
network. The law texts are invented."""
from __future__ import annotations

import urllib.parse

import pytest

from backend import run_reach
from backend.config import settings
from backend.pipeline import adapter_russia as IPS
from backend.pipeline import adapter_russia_kremlin as K
from backend.pipeline import discovery, fetch, portal
from backend.rdtii.indicators import get_indicators
from backend.schemas import Economy

FZ = "Федеральный закон от {} г. № {}-ФЗ"


def _row(nd, designation, subject):
    return (f'<h3 class="hentry__title"> <a href="/acts/bank/{nd}" data-weight="1">{designation}  '
            f'<span class="hentry__meta_acts"> {subject} </span> <span class="hentry__meta">'
            f'<time datetime="2020-01-01">x</time></span> </a> </h3>')


def _law(title, *, note="", above="", articles="<p>Статья 1. Предмет</p><p>Текст закона.</p>"):
    return (f"<html><head><title>{title}</title><style>.a{{}}</style></head><body><pre>{above}"
            f"<h4>РОССИЙСКАЯ ФЕДЕРАЦИЯ</h4><h4>{title}</h4>{note}{articles}</pre></body></html>")


NOTE = ("<h4>(В редакции федеральных законов от&nbsp;27.07.2010 №&nbsp;227-ФЗ, от 26.06.2026 "
        "№ 210-ФЗ, от 01.04.2025 № 41-ФЗ)</h4>")


class _Resp:
    status_code = 200

    def __init__(self, text):
        self.text, self.content = text, text.encode("utf-8")


# ── what a page says ────────────────────────────────────────────────────────────────────
def test_rows_carry_number_and_name():
    rows = K.parse_rows(_row(11, FZ.format("27.07.2006", 1), "О персональных данных"))
    assert rows == [{"nd": "11", "status": "", "designation": FZ.format("27.07.2006", 1),
                     "subject": "О персональных данных"}]


def test_the_edition_is_the_latest_amending_law_named_at_the_head():
    assert K.edition_date(_law("О связи", note=NOTE)) == "2026-06-26"
    assert K.edition_date(_law("О связи")) is None          # the text as signed
    later = "<p>Статья 1. Предмет</p><p>(В редакции Федерального закона от 01.01.2020 № 5-ФЗ)</p>"
    assert K.edition_date(_law("О связи", articles=later)) is None   # one article's note


def test_a_repealed_law_is_told_from_a_law_with_a_repealed_point():
    assert K.is_repealed(_law("О связи", above="<p>Утратил силу - Федеральный закон от …</p>"))
    assert not K.is_repealed(_law("О связи", articles="<p>1) (Подпункт утратил силу - …)</p>"))


def test_an_inserted_article_gets_its_number_back():
    def heads(*ns):
        return "".join(f"<p>Статья {n}. Имя</p>" for n in ns)
    nums = [*range(1, 11), "101", "102", "102-1", 11, "111", 12]
    assert K.restore_article_numbers(heads(*nums)) == heads(
        *range(1, 11), "10.1", "10.2", "10.2-1", 11, "11.1", 12)
    long = [*range(1, 103)]                                    # a code really has article 101
    assert K.restore_article_numbers(heads(*long)) == heads(*long)
    assert K.restore_article_numbers("<p>по статье 101 закона</p>") == "<p>по статье 101 закона</p>"


# ── the lane ────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def bank(monkeypatch):
    rows = {
        "1": (FZ.format("27.07.2006", 1), "О персональных данных"),
        "2": (FZ.format("01.07.2020", 2),
              "О внесении изменений в Федеральный закон «О персональных данных»"),
        "3": (FZ.format("01.07.1995", 3), "Об обработке персональных данных"),
        "4": (FZ.format("27.07.2006", 1), "О персональных данных"),           # an older copy of 1
        "5": ("Кодекс Российской Федерации от 30.12.2001 г. № 5-ФЗ", "Кодекс о труде"),
        "6": (FZ.format("01.12.2014", 6), "О федеральном бюджете на 2015 год"),
    }
    pages = {K.print_url("1"): _law("О персональных данных", note=NOTE),
             K.print_url("2"): _law("О внесении изменений"),
             K.print_url("3"): _law("Старый", above="<p>Утратил силу - Федеральный закон</p>"),
             K.print_url("4"): _law("О персональных данных"),
             K.print_url("5"): _law("Кодекс о труде", note=NOTE)}
    asked, stored = [], {}

    def get(client, url, log, tries=4, memo=False, **kw):
        asked.append(url)
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        if "/search?" in url:
            ids = ["1", "2", "3", "4"] if "title" in q else ["5"] if q.get("type") == K.CODE else ["6"]
            body = "".join(_row(n, *rows[n]) for n in ids)
        else:
            body = pages.get(url)
        portal.count(url, body is None)
        return _Resp(body) if body is not None else None
    monkeypatch.setattr(portal, "portal_get", get)
    monkeypatch.setattr(portal, "memoized", lambda url: False)
    monkeypatch.setattr(fetch, "seed_cache",
                        lambda url, data, *a, **k: stored.update({url: data.decode("utf-8")}))
    monkeypatch.setattr(settings, "discovery_max_docs", 5)
    portal.open_ledger()
    yield {"asked": asked, "stored": stored, "get": get}
    portal.open_ledger()


SRC = {"name": "bank", "adapter": "ru_kremlin", "min_interval_s": 0,
       "queries_by_indicator": {"P7-I1": ["персональных данных"]}, "queries_p7": []}


def _run(log=lambda _m: None):
    return K.search_ru_kremlin(None, SRC, "", Economy.RU, get_indicators(7)[:1], log)


def test_the_principal_law_comes_first_in_its_newest_copy_and_codes_are_admitted(bank):
    docs = _run()
    urls = [d.source_url for d in docs]
    assert urls[0] == K.print_url("1") and K.print_url("4") not in urls
    assert K.print_url("5") in urls                               # a code, found by its text
    assert K.print_url("3") not in urls                           # repealed
    assert K.print_url("6") not in urls                           # one year's budget
    assert urls.index(K.print_url("2")) == len(urls) - 1          # an amending law comes last
    assert docs[0].text_current_to == docs[0].amendment_date == "2026-06-26"
    assert docs[-1].text_current_to is None
    assert docs[0].document_family == "act"
    assert set(urls) <= set(bank["stored"])


def test_a_doctrine_ranks_above_other_decrees_on_the_topic():
    def score(subject):
        return K._score({"nd": "1", "designation": "Указ Президента Российской Федерации № 1",
                         "subject": subject, "terms": ["информационной безопасности"],
                         "in_title": True, "rank": 0}, get_indicators(7))
    assert score("Об утверждении Доктрины информационной безопасности") > score(
        "О составе комиссии по информационной безопасности")


def test_it_asks_nothing_when_the_main_portal_answered(bank):
    portal.count("http://pravo.gov.ru/x", False)
    said = []
    assert _run(said.append) == [] and bank["asked"] == []
    assert "not needed" in said[0]


def test_it_stops_after_three_silent_answers(bank, monkeypatch):
    asked = []
    monkeypatch.setattr(portal, "portal_get", lambda c, url, log, **k: asked.append(url))
    monkeypatch.setitem(SRC, "queries_by_indicator", {"P7-I1": [f"слово {i}" for i in range(9)]})
    assert _run() == [] and len(asked) == K.MAX_SILENT
    assert portal.ledger().stood_in == {}


def test_the_main_lane_gives_up_on_a_host_that_never_answers(monkeypatch):
    portal.open_ledger()
    asked = []

    def dead(client, url, log, tries=4, **kw):
        asked.append(url)
        portal.count(url, True)
    monkeypatch.setattr(portal, "portal_get", dead)
    src = next(s for s in discovery.load_sources() if s.get("adapter") == "ru_ips")
    assert IPS.search_ru_ips(None, src, "", Economy.RU, get_indicators(7), lambda _m: None) == []
    assert 3 <= len(asked) <= 4
    portal.open_ledger()


# ── what the run may say ────────────────────────────────────────────────────────────────
def _search(bank_lost=0, stood_in=True):
    led = portal.Ledger()
    led.pages = {K.STANDS_IN_FOR: [4, 4], "www.kremlin.ru": [30, bank_lost]}
    led.main = {K.STANDS_IN_FOR, "www.kremlin.ru"}
    if stood_in:
        led.stood_in = {K.STANDS_IN_FOR: "www.kremlin.ru"}
    return led


def test_a_run_read_from_the_bank_is_a_result():
    r = run_reach.assess(20, 20, 900, search=_search())
    assert r.state == run_reach.COMPLETE and r.search_gaps == {}
    assert K.STANDS_IN_FOR in r.hosts                       # still on record as silent


def test_the_banks_own_losses_still_count():
    assert run_reach.assess(20, 20, 900, search=_search(20)).state == run_reach.INCOMPLETE
    assert run_reach.assess(20, 20, 900,
                            search=_search(stood_in=False)).state == run_reach.INCOMPLETE
    assert run_reach.assess(0, 0, 0, search=_search(30, False)).state == run_reach.NOT_RUN
