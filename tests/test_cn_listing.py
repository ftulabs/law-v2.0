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
       "link_pattern": r"/content_\d+\.htm$", "title_filter": True, "max_docs": 5,
       "sector_docs": 5}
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


# ── attached instruments, dead links, wider wordings (2026-12-27) ────────────────────────────

NOTICE = "关于印发《行业数据体系建设办法》的通知"


def _attached(monkeypatch, site, text):
    """One notice whose page prints nothing of the measure and links it as a PDF."""
    from backend.pipeline import adapter_regulator_listing as R
    page = "https://www.gov.cn/zhengce/zhengceku/1/content_1.htm"
    pdf = "https://www.gov.cn/zhengce/zhengceku/1/P1.pdf"
    site.pages = {BASE: listing([(1, NOTICE, "2024-06-07")], total=1),
                  page: '<p>现将办法印发给你们，请认真贯彻落实。</p>'
                        '<a href="https://elsewhere.example/x.pdf">别处</a>'
                        '<a href="./P1.pdf">行业数据体系建设办法</a>', pdf: ""}
    monkeypatch.setattr(R, "_robots_ok", lambda u: True)
    monkeypatch.setattr(R, "_is_pdf", lambda r: True)
    monkeypatch.setattr(R, "_pdf_text", lambda b: text)
    monkeypatch.setattr(R, "_seed", lambda *a: None)
    get = site.get
    monkeypatch.setattr(site, "get", lambda *a, **k: (
        lambda r: r and types.SimpleNamespace(**vars(r), content=b"%PDF-"))(get(*a, **k)))
    return page, pdf


def test_a_measure_printed_only_as_an_attachment_is_read_and_cited_there(site, monkeypatch):
    page, pdf = _attached(monkeypatch, site, "建立数据安全\n责任制，加强监测预警。对用户信息保密。" + "其他内容。" * 80)
    docs = run()
    assert [(d.law_name, d.source_url) for d in docs] == [("行业数据体系建设办法", pdf)]
    assert "P7-I2" in docs[0].found_by_indicators
    asked = len(site.asked)
    assert [d.source_url for d in run()] == [pdf]
    assert pdf not in site.asked[asked:], "what an attachment says is kept, like a page's text"


def test_every_sector_has_a_place_before_any_has_its_second(site):
    """One subject heading holds most of what the screen keeps; the others are not crowded out,
    and the ranked places come first and are what they were without the sectors."""
    def page(n, sector, text):
        site.pages[f"https://www.gov.cn/zhengce/zhengceku/{n}/content_{n}.htm"] = (
            f"<p>主题分类：</p><p>{sector}</p><p>{text}</p>")
    rows = [(n, f"第{n}类网络数据安全管理办法", f"2024-01-{n:02d}") for n in range(1, 7)]
    rows += [(7, "教育资源平台管理规范", "2024-01-07"), (8, "医师电子注册工作通知", "2024-01-08")]
    site.pages[BASE] = listing(rows, total=1)
    for n in range(1, 7):
        page(n, "工业、交通\\信息产业", "应当保护个人信息。应当留存网络日志不少于六个月。")
    page(7, "科技、教育\\教育", "依法留存网络日志。建立数据安全责任制。")
    page(8, "卫生、体育\\医药管理", "建立数据安全责任制。对患者信息保密。")
    ranked = [d.title for d in run({**SRC, "max_docs": 2, "sector_docs": 0})]
    got = run({**SRC, "max_docs": 2, "sector_docs": 3})
    assert [d.title for d in got][:2] == ranked and len(got) == 5
    assert {"教育资源平台管理规范", "医师电子注册工作通知"} <= {d.title for d in got}
    scores = [d.relevance_score for d in got]
    assert scores == sorted(scores, reverse=True)


def test_a_scanned_attachment_leaves_a_covering_letter(site, monkeypatch):
    _attached(monkeypatch, site, "")
    log = []
    assert run(log=log.append) == []


def test_dead_links_do_not_stop_the_lane_nor_are_asked_again(site, monkeypatch):
    n = L._MAX_REFUSALS + 1
    rows = [(i, f"第{i}类数据安全管理办法", f"2024-01-{i:02d}") for i in range(1, n + 2)]
    alive = "https://www.gov.cn/zhengce/zhengceku/1/content_1.htm"      # oldest: read last
    site.pages = {BASE: listing(rows, total=1), alive: "第一条 应当保护个人信息，防止泄露。"}
    monkeypatch.setattr(L.portal, "is_gone", lambda url: url not in site.pages)
    assert [d.source_url for d in run()] == [alive]
    asked = len(site.asked)
    run()
    assert site.asked[asked:] == [BASE]


def test_a_page_screened_by_the_earlier_rule_counts_until_it_is_read_again(site):
    page = "https://www.gov.cn/zhengce/zhengceku/1/content_1.htm"
    site.pages = {BASE: listing([(1, "数据安全管理办法", "2024-01-01")], total=1)}
    G._save(L._SCREEN_FILE, {page: {"p6": 0, "p6_local": 0, "p7": 2, "p7_ind": {"P7-I2": 2},
                                    "printed": True, "v": [1, G.SCREEN_VERSION]}})
    assert [d.source_url for d in run()] == [page]
    assert page in site.asked, "and it is read again when there is time"


@pytest.mark.parametrize("sentence, ind", [
    ("上述记录应当保存60日，并在国家有关机关依法查询时予以提供", "P7-I3"),
    ("上述记录应当保存60日，并在国家有关机关依法查询时予以提供", "P7-I5"),
    ("对用户的个人注册信息和电子邮件地址，负有保密的义务", "P7-I1"),
    ("采取技术措施保障平台安全，依法留存网络日志", "P7-I3"),
    ("落实数据安全管理责任制，加强数据安全监测和预警", "P7-I2"),
])
def test_duties_in_the_words_the_counted_screen_does_not_know(sentence, ind):
    assert ind not in G.screen_p7_indicators(sentence)
    assert ind in G.screen_p7_wide(sentence)


@pytest.mark.parametrize("sentence", [
    "加强医师队伍建设，提高服务水平和工作效率", "自公布之日起30日后施行",
    "企业应当在15日内提交申请材料", "统计数据每年发布一次"])
def test_the_wider_words_stay_off_ordinary_sentences(sentence):
    assert G.screen_p7_wide(sentence) == {}


def test_the_gazettes_page_is_kept_before_an_attached_pdf_of_the_same_rule():
    from backend.pipeline import discovery, portal
    page, pdf = (portal.make_doc(Economy.CN, u, "数据体系建设规范", "x", score=s) for u, s in (
        ("https://www.gov.cn/gongbao/2024/issue_1/202409/content_1.html", 0.8),
        ("https://www.gov.cn/zhengce/zhengceku/1/P1.pdf", 0.66)))
    assert discovery._pick_best([page, pdf]).source_url == page.source_url
