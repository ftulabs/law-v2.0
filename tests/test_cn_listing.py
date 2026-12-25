"""China: government listings walked page by page (`backend/pipeline/adapter_cn_listing.py`).

The pages here are synthetic, in the shape the two portals serve. Nothing touches the network.
"""
from __future__ import annotations

import types

import pytest

from backend.config import settings
from backend.pipeline import adapter_cn_gazette as G
from backend.pipeline import adapter_cn_listing as L
from backend.pipeline import discovery, robots
from backend.rdtii.indicators import get_indicators
from backend.schemas import Economy

BASE = "https://www.gov.cn/zhengce/zhengceku/bmwj/"
SRC = {"name": "library", "listing_url": BASE, "page_url": BASE + "home_{page}.htm",
       "link_pattern": r"/content_\d+\.htm$", "title_filter": True, "max_docs": 5}
P67 = get_indicators(6) + get_indicators(7)


def listing(rows, total=2):
    lis = "".join(f'<li><a href="/zhengce/zhengceku/{u}/content_{u}.htm">{t}</a>'
                  f"<span>{d}</span></li>" for u, t, d in rows)
    return f"<html><ul>{lis}</ul><script>var nPageCount = {total};</script></html>"


class Site:
    """Serves `pages`; anything else, and anything in `dead`, does not answer."""
    def __init__(self, pages):
        self.pages, self.asked, self.dead = pages, [], set()

    def get(self, client, url, log, tries=2, **kw):
        self.asked.append(url)
        if url in self.dead or url not in self.pages:
            return None
        return types.SimpleNamespace(text=self.pages[url], status_code=200)


@pytest.fixture
def site(monkeypatch, tmp_path):
    s = Site({})
    disk: dict = {}
    monkeypatch.setattr(G, "_Pacer", lambda *_a: s)
    monkeypatch.setattr(G, "_load", lambda name: dict(disk.get(name, {})))
    monkeypatch.setattr(G, "_save", lambda name, data: disk.__setitem__(name, data))
    return s


def run(src=SRC, log=lambda m: None):
    return L.search_cn_listing(None, src, "", Economy.CN, P67, log)


def test_rows_carry_address_title_and_date():
    rows = L.parse_rows(listing([(11, "数据安全管理办法", "2024-01-02")]), BASE, SRC["link_pattern"])
    assert rows == [["https://www.gov.cn/zhengce/zhengceku/11/content_11.htm",
                     "数据安全管理办法", "2024-01-02"]]


def test_both_ways_a_listing_states_its_length():
    assert L.page_count("var nPageCount = 629;") == 629
    assert L.page_count('<a href="index_49.html">尾页</a>') == 50
    assert L.page_count("<p>nothing</p>") is None


def test_title_order_is_by_subject_not_by_instrument():
    assert L.title_rank("个人信息管理办法") > L.title_rank("电子档案管理办法") > 0
    assert L.title_rank("关于发放种粮补贴的通知") == 0


def test_a_list_of_statutes_is_read_whole_but_not_its_paperwork():
    assert L._candidate("中华人民共和国森林法", False)
    assert L._candidate("中华人民共和国森林法（2019年修订）", False)
    assert not L._candidate("全国人民代表大会常务委员会关于修改森林法的决定", False)
    assert not L._candidate("森林法（草案）", False)


def test_a_second_run_reads_only_what_is_new(site):
    site.pages = {BASE: listing([(1, "甲", "2024-01-03"), (2, "乙", "2024-01-02")]),
                  BASE + "home_1.htm": listing([(3, "丙", "2024-01-01")])}
    state: dict = {}
    L.walk(site, None, SRC, state, print, lambda: False)
    assert [r[1] for r in state["rows"]] == ["甲", "乙", "丙"] and state["next"] == 2
    site.pages[BASE] = listing([(9, "新", "2024-02-01"), (1, "甲", "2024-01-03")])
    site.asked.clear()
    L.walk(site, None, SRC, state, print, lambda: False)
    assert [r[1] for r in state["rows"]] == ["新", "甲", "乙", "丙"]
    assert site.asked == [BASE]


def test_an_unanswered_page_is_where_the_next_run_goes_on(site):
    site.pages = {BASE: listing([(1, "甲", "2024-01-03")], 3),
                  BASE + "home_1.htm": listing([(2, "乙", "2024-01-02")], 3),
                  BASE + "home_2.htm": listing([(3, "丙", "2024-01-01")], 3)}
    site.dead = {BASE + "home_1.htm"}
    state: dict = {}
    L.walk(site, None, SRC, state, print, lambda: False)
    assert [r[1] for r in state["rows"]] == ["甲"] and state["next"] == 1
    site.dead = set()
    L.walk(site, None, SRC, state, print, lambda: False)
    assert [r[1] for r in state["rows"]] == ["甲", "乙", "丙"] and state["next"] == 3


DUTY = "".join(f"<p>{a}</p>" for a in (
    "第一条 为了规范数据管理，制定本办法。", "第二条 本办法适用于境内业务。",
    "第三条 经营者应当在中华人民共和国境内存储在境内收集和产生的个人信息和重要数据，不得向境外提供。",
    "第四条 经营者应当留存网络日志不少于六个月。", "第五条 本办法自公布之日起施行。"))


def test_only_texts_that_carry_a_duty_come_back(site):
    site.pages = {
        BASE: listing([(1, "关于印发《行业数据管理办法》的通知", "2024-01-03"),
                       (2, "电子商务统计办法", "2024-01-02"),
                       (3, "关于发放种粮补贴的通知", "2024-01-01")], 1),
        BASE.replace("bmwj/", "1/content_1.htm"): f"<div class='pages_content'>{DUTY}</div>",
        BASE.replace("bmwj/", "2/content_2.htm"): "<div class='pages_content'>第一条 按月填报。</div>"}
    docs = run()
    # issued by a covering notice, returned under the name of what the page prints
    assert [d.title for d in docs] == ["行业数据管理办法"]
    assert docs[0].found_by_indicators
    assert not any("content_3" in u for u in site.asked)      # nothing in its title: not read
    site.asked.clear()
    assert [d.title for d in run()] == ["行业数据管理办法"]
    assert site.asked == [BASE]                               # the texts are kept


def test_off_switch_asks_nothing(site, monkeypatch):
    monkeypatch.setattr(settings, "discovery_cn_listings", False)
    assert run() == [] and site.asked == []


def test_a_site_that_stops_answering_is_left_alone(site):
    site.pages = {BASE: listing([(n, f"数据管理办法{n}", "2024-01-01") for n in range(9)], 1)}
    assert run() == []
    assert len(site.asked) == 1 + L._MAX_REFUSALS


def test_the_configured_listings_are_ones_this_lane_can_walk():
    srcs = [s for s in discovery.load_sources() if s.get("adapter") == "cn_listing"]
    assert srcs
    for s in srcs:
        assert "{page}" in s["page_url"] and "flk.npc" not in s["listing_url"] + s["page_url"]


def test_a_byte_order_mark_does_not_hide_the_first_robots_group():
    """www.gov.cn's robots.txt starts with one; read as part of "User-agent" it voided every
    Disallow line in the file."""
    rules = robots.parse("\ufeffUser-agent: *\nDisallow: /secret/\n")
    assert rules == robots.parse("User-agent: *\nDisallow: /secret/\n")
