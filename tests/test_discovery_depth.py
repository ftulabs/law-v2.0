"""Search depth on per-indicator sources (2026-12-19): Indonesia's pagination, instrument-type
passes, type weights and re-ranking (`adapter_indonesia`), and China's notices of issuance
(`adapter_china._resolve_issuance_notices`).

Each feature has its own switch in `backend/config.py` and is inert when per-indicator
discovery is off — the legacy run must make exactly the requests it made before. Every page
here is INVENTED (no fixture from a live portal, no network): rows are synthesised in the
shape `_result_rows` / `_article_links` parse.
"""
from __future__ import annotations

import urllib.parse

import pytest

from backend.config import settings
from backend.pipeline import adapter_china, adapter_indonesia, discovery, portal
from backend.rdtii import get_indicators
from backend.schemas import Economy

BASE = "https://peraturan.bpk.go.id"


# ─────────────────────────── invented BPK result pages ───────────────────────────
def _bpk_page(ids, kind="Peraturan Menteri Contoh"):
    cards = "".join(
        f'<div class="card"><div class="fw-semibold">{kind} Nomor {i} Tahun 2020</div>'
        f'<a href="/Details/{i}/x">Judul Rekaan {i}</a></div>' for i in ids)
    return f"<html><body>{cards}</body></html>"


class _Res:
    def __init__(self, html):
        self.body = html.encode("utf-8")


def _src(**extra):
    src = {"name": "JDIH BPK (test)", "base_url": BASE,
           "queries_p6": ["istilah lama"],
           "queries_by_indicator": {"P6-I1": ["topik satu", "frasa kewajiban panjang"],
                                    "P6-I2": ["topik dua"]}}
    src.update(extra)
    return src


DEPTH = {"pages": 3, "max_rank": 1}
TYPES = {"max_rank": 1, "pages": 1, "groups": [{"label": "regulator", "jenis": [80, 78]}]}


@pytest.fixture
def bpk(monkeypatch):
    """Serve invented pages by URL; record every URL asked for. A bare topic term has three
    full pages and a short fourth; everything else one short page."""
    asked: list[str] = []

    def fetch(url, *a, **k):
        asked.append(url)
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        kw = q["keywords"][0]
        page = int(q.get("p", ["1"])[0])
        jenis = q.get("jenis", [])
        if jenis:
            return _Res(_bpk_page([900 + page], "Peraturan Otoritas Jasa Keuangan"))
        if kw.startswith("topik"):
            base = 100 if "satu" in kw else 500
            n = 10 if page <= 3 else 4
            return _Res(_bpk_page(range(base + 10 * page, base + 10 * page + n)))
        return _Res(_bpk_page([300]))

    monkeypatch.setattr(adapter_indonesia.scrapling_fetch, "available", lambda: True)
    monkeypatch.setattr(adapter_indonesia.scrapling_fetch, "fetch", fetch)
    monkeypatch.setattr(adapter_indonesia.robots, "allowed", lambda *a, **k: (True, ""))
    return asked


def _run(src, pillar=6):
    return adapter_indonesia.search_id_bpk(None, src, "", Economy.ID, get_indicators(pillar),
                                           log=lambda *_: None)


@pytest.fixture
def on(monkeypatch):
    for k in ("discovery_per_indicator", "discovery_search_depth", "discovery_type_passes",
              "discovery_type_weights", "discovery_cn_issuance_notices"):
        monkeypatch.setattr(settings, k, True)
    return monkeypatch


# ─────────────────────────── URL shape ───────────────────────────
def test_page_one_without_a_type_filter_is_the_legacy_url():
    assert (adapter_indonesia._search_url(BASE, "data pribadi")
            == BASE + "/Search?" + urllib.parse.urlencode({"keywords": "data pribadi"})
            == BASE + "/Search?keywords=data+pribadi")


def test_type_filter_and_page_use_the_forms_own_parameters():
    u = adapter_indonesia._search_url(BASE, "teknologi informasi", page=2, jenis=(80, 78))
    assert u == BASE + "/Search?keywords=teknologi+informasi&jenis=80&jenis=78&p=2"


# ─────────────────────────── the off switch ───────────────────────────
def test_switch_off_makes_exactly_the_legacy_requests(on, bpk):
    """Depth configured, per-indicator OFF: one page-1 request per legacy term, nothing else."""
    on.setattr(settings, "discovery_per_indicator", False)
    _run(_src(search_depth=DEPTH, type_passes=TYPES))
    assert bpk == [adapter_indonesia._search_url(BASE, '"istilah lama"'),
                   adapter_indonesia._search_url(BASE, "istilah lama")]
    assert not any("p=" in u or "jenis=" in u for u in bpk)


@pytest.mark.parametrize("key", ["discovery_search_depth", "discovery_type_passes"])
def test_each_depth_feature_has_its_own_switch(on, bpk, key):
    on.setattr(settings, key, False)
    _run(_src(search_depth=DEPTH, type_passes=TYPES))
    paged = any("&p=" in u for u in bpk)
    typed = any("jenis=" in u for u in bpk)
    assert (paged, typed) == ((False, True) if key == "discovery_search_depth" else (True, False))


def test_no_depth_without_configuration(on, bpk):
    _run(_src())
    assert not any("&p=" in u or "jenis=" in u for u in bpk)


# ─────────────────────────── pagination ───────────────────────────
def test_topic_terms_are_paginated_and_the_walk_stops_at_the_configured_depth(on, bpk):
    docs = _run(_src(search_depth=DEPTH))
    pages = [u for u in bpk if "topik+satu" in u or "topik satu" in urllib.parse.unquote_plus(u)]
    assert sum("&p=2" in u for u in pages) == 1 and sum("&p=3" in u for u in pages) == 1
    assert not any("&p=4" in u for u in bpk)                       # pages: 3
    ids = {d.source_url.split("/Details/")[1].split("/")[0] for d in docs}
    assert {"110", "120", "130", "139"} <= ids                     # rows of pages 1-3 kept


def test_only_leading_topic_terms_are_paginated(on, bpk):
    """max_rank 1: rank-0 terms only. The obligation phrase (rank 1) stays on page 1."""
    _run(_src(search_depth=DEPTH))
    assert not any("frasa" in u and "&p=" in u for u in bpk)


def test_a_short_page_ends_the_walk(on, bpk):
    src = _src(search_depth={"pages": 6, "max_rank": 1})
    _run(src)
    satu = [u for u in bpk if "topik+satu" in u]
    # pages 1-3 are full, page 4 is short (4 rows): no page 5 is asked for
    assert any("&p=4" in u for u in satu) and not any("&p=5" in u for u in satu)


# ─────────────────────────── type passes ───────────────────────────
def test_type_passes_rerun_topic_terms_with_the_jenis_filter_and_attribute(on, bpk):
    docs = _run(_src(type_passes=TYPES))
    typed = [u for u in bpk if "jenis=80&jenis=78" in u]
    assert typed and all(("topik" in u) for u in typed)
    assert not any("frasa" in u for u in typed)
    pojk = [d for d in docs if "Otoritas Jasa Keuangan" in d.title]
    assert pojk and all(d.found_by_indicators for d in pojk)


# ─────────────────────────── weights and re-ranking ───────────────────────────
def test_legacy_table_never_matched_an_ojk_rule_and_the_configured_one_does(on):
    title = ("Peraturan Otoritas Jasa Keuangan Nomor 1/POJK.03/2020 Tahun 2020 — "
             "Judul Rekaan")
    legacy = adapter_indonesia._relevance(title, [], [])
    weights = adapter_indonesia._type_weights(
        {"queries_by_indicator": {"P6-I1": ["x"]},
         "type_weights": [{"peraturan otoritas jasa keuangan": 0.75}]})
    assert weights == (("peraturan otoritas jasa keuangan", 0.75),)
    new = adapter_indonesia._relevance(title, [], [], weights)
    assert legacy == round(0.55 * adapter_indonesia._DEFAULT_TYPE_WEIGHT, 4)
    assert new == round(0.55 * 0.75, 4)


def test_configured_weights_read_the_type_half_only(on):
    w = (("undang-undang", 0.95), ("peraturan pemerintah", 0.85))
    t = "Peraturan Pemerintah (PP) Nomor 1 Tahun 2020 — Pelaksanaan Undang-Undang Nomor 2"
    pp_only = (("peraturan pemerintah", 0.85),)
    assert (adapter_indonesia._relevance(t, [], [], w)
            == adapter_indonesia._relevance(t, [], [], pp_only))
    assert adapter_indonesia._relevance(t, [], []) > adapter_indonesia._relevance(t, [], [], w)


def test_weights_off_by_switch_or_without_per_indicator(on):
    src = {"queries_by_indicator": {"P6-I1": ["x"]}, "type_weights": [{"a": 0.5}]}
    on.setattr(settings, "discovery_type_weights", False)
    assert adapter_indonesia._type_weights(src) is None
    on.setattr(settings, "discovery_type_weights", True)
    on.setattr(settings, "discovery_per_indicator", False)
    assert adapter_indonesia._type_weights(src) is None


def test_rerank_position_agreement_and_issuer():
    mk = lambda i, t, s: portal.make_doc(Economy.ID, f"{BASE}/Details/{i}/x", t, "t", score=s)
    a = mk(1, "Peraturan Badan Contoh Nomor 1 — x", 0.5)
    b = mk(2, "Peraturan Badan Contoh Nomor 2 — x", 0.5)
    c = mk(3, "Peraturan Badan Contoh Nomor 3 — x", 0.5)
    a.found_by_terms = ["t1", "t2", "t3"]
    adapter_indonesia._rerank([a, b, c], {"position_bonus": 0.1, "position_span": 10,
                                          "agreement_bonus": 0.02, "agreement_cap": 0.03,
                                          "issuer_free": 2, "issuer_decay": 0.05},
                              {a.doc_id: 0, b.doc_id: 5})
    assert a.relevance_score == round(0.5 + 0.1 + 0.03, 4)        # position 0, capped agreement
    assert b.relevance_score == round(0.5 + 0.05, 4)              # position 5 of 10
    assert c.relevance_score == round(0.5 - 0.05, 4)              # third of one issuer
    assert adapter_indonesia._issuer_key("Undang-undang (UU) Nomor 1 Tahun 2020 — x") == \
        "undang-undang"


# ─────────────────────────── China: notices of issuance ───────────────────────────
@pytest.mark.parametrize("title, name", [
    ("某部关于印发《示例数据管理办法（试行）》的通知", "示例数据管理办法（试行）"),
    ("关于印发《示例 网络安全事件应急 预案》的通知", "示例网络安全事件应急预案"),
    ("印发《示例数据安全管理暂行办法》的通知", "示例数据安全管理暂行办法"),
    ("三部门联合印发《示例数据管理办法》", None),             # news about an issuance
    ("某某印发《示例规划》", None),
    ("《示例办法》答记者问", None),
    ("关于印发《示例办法（征求意见稿）》的通知", None),          # a draft stays out
])
def test_issuance_notice_name(title, name):
    assert adapter_china.issuance_notice_name(title) == name


ARTICLES = ("<html><body><p>各有关单位：现将《示例办法》印发给你们。</p>"
            + "".join(f"<p>第{n}条 本办法规定事项{n}。</p>" for n in "一二三四五")
            + "</body></html>")
SECTIONS = ("<html><body><p>现将预案印发给你们。</p>"
            + "".join(f"<p>{a}.{b} 小节标题</p><p>内容。</p>" for a in (1, 2) for b in (1, 2, 3))
            + "</body></html>")
COVER = "<html><body><p>各有关单位：现将《示例指南》印发给你们，请遵照执行。</p><p>附件：示例指南</p></body></html>"


@pytest.mark.parametrize("html, ok", [(ARTICLES, True), (SECTIONS, True), (COVER, False)])
def test_carries_instrument_text(html, ok):
    assert adapter_china.carries_instrument_text(html) is ok


class _Resp:
    def __init__(self, text):
        self.text = text


def _cn_docs():
    mk = lambda i, t: portal.make_doc(Economy.CN, f"https://www.cac.gov.cn/c_{i}.htm", t,
                                      "cac", score=0.7)
    return [mk(1, "某部关于印发《示例数据管理办法》的通知"),
            mk(2, "关于印发《示例数据指南》的通知"),
            mk(3, "示例数据规定")]


def _serve(monkeypatch):
    pages = {"https://www.cac.gov.cn/c_1.htm": ARTICLES, "https://www.cac.gov.cn/c_2.htm": COVER}
    asked = []

    def get(client, url, log, **kw):
        asked.append(url)
        return _Resp(pages[url])
    monkeypatch.setattr(adapter_china.portal, "portal_get", get)
    return asked


SRC_CN = {"queries_by_indicator": {"P7-I2": ["x"]}}


def test_a_notice_carrying_its_instrument_is_kept_under_the_instruments_name(on):
    asked = _serve(on)
    docs = _cn_docs()
    assert adapter_china._resolve_issuance_notices(None, docs, SRC_CN, lambda *_: None) == 1
    assert docs[0].law_name == "示例数据管理办法"
    assert docs[1].law_name is None                    # cover letter only: left to be dropped
    assert len(asked) == 2                             # the plain row was never opened
    kept = discovery._drop_unscoreable(docs, lambda *_: None)
    assert [d.source_url.rsplit("/", 1)[1] for d in kept] == ["c_1.htm", "c_3.htm"]


@pytest.mark.parametrize("key", ["discovery_cn_issuance_notices", "discovery_per_indicator"])
def test_issuance_notices_are_dropped_as_before_when_switched_off(on, key):
    asked = _serve(on)
    on.setattr(settings, key, False)
    docs = _cn_docs()
    assert adapter_china._resolve_issuance_notices(None, docs, SRC_CN, lambda *_: None) == 0
    assert asked == [] and all(d.law_name is None for d in docs)
    assert len(discovery._drop_unscoreable(docs, lambda *_: None)) == 1


def test_issuance_checks_are_bounded(on):
    asked = _serve(on)
    docs = _cn_docs()
    adapter_china._resolve_issuance_notices(
        None, docs, {**SRC_CN, "issuance_notice_checks": 1}, lambda *_: None)
    assert len(asked) == 1


def test_a_type_group_may_run_further_down_the_term_lists(on, bpk):
    groups = [{"label": "statutes", "jenis": [8], "max_rank": 99},
              {"label": "regulator", "jenis": [80]}]
    _run(_src(type_passes={**TYPES, "groups": groups}))
    assert any("jenis=8" in u.split("&") and "frasa" in u for u in bpk)
    assert not any("jenis=80" in u.split("&") and "frasa" in u for u in bpk)


def _row(title, score, terms=()):
    d = adapter_indonesia.portal.make_doc(Economy.ID, f"{BASE}/Details/{abs(hash(title))}", title,
                                          "x", score=score)
    d.found_by_terms = list(terms)
    return d


def test_statutes_about_a_term_are_not_one_issuers_rows():
    docs = [_row(f"{t} Nomor {n} Tahun 2020 — Hal rekaan {n}", 0.6, ["hal rekaan"])
            for t in ("Undang-undang", "Peraturan Badan Contoh") for n in range(3)]
    docs += [_row(f"Undang-undang Nomor {n} Tahun 1950 — Lain {n}", 0.6, ["hal rekaan"])
             for n in range(2)]
    adapter_indonesia._rerank(docs, {"issuer_free": 1, "issuer_decay": 0.05,
                                     "issuer_exempt": ["undang-undang"]}, {})
    assert [d.relevance_score for d in docs[:3]] == [0.6, 0.6, 0.6]
    assert sorted(d.relevance_score for d in docs[3:6]) == [0.5, 0.55, 0.6]
    assert sorted(d.relevance_score for d in docs[6:]) == [0.55, 0.6]


def test_an_amendment_ranks_behind_the_regulation_it_amends():
    base = _row("Peraturan Menteri Contoh Nomor 5 Tahun 2020 — Sistem Rekaan", 0.66)
    amend = _row("Peraturan Menteri Contoh Nomor 9 Tahun 2021 — Perubahan atas Peraturan Menteri "
                 "Contoh Nomor 5 Tahun 2020", 0.4)
    other = _row("Peraturan Menteri Contoh Nomor 8 Tahun 2021 — Perubahan atas Peraturan Menteri "
                 "Lain Nomor 5 Tahun 2020", 0.4)
    adapter_indonesia._rerank([base, amend, other], {"amendment_follows": True}, {})
    assert (amend.relevance_score, other.relevance_score) == (0.65, 0.4)


# ─────────────────────────── a search the site left unanswered ───────────────────────────
@pytest.fixture
def refusing(on, bpk, monkeypatch):
    """BPK answers, except that `block[url]` more requests for that URL get no answer."""
    block: dict[str, int] = {}
    serve = adapter_indonesia.scrapling_fetch.fetch
    asked, waits = [], []

    def fetch(url, *a, **k):
        asked.append(url)
        if block.get(url, 0) > 0:
            block[url] -= 1
            return None
        return serve(url)

    monkeypatch.setattr(adapter_indonesia.scrapling_fetch, "fetch", fetch)
    monkeypatch.setattr(adapter_indonesia.time, "sleep", waits.append)
    counted = []
    monkeypatch.setattr(adapter_indonesia.portal, "count", lambda u, m: counted.append((u, m)))
    return block, asked, waits, counted


def test_an_unanswered_search_is_asked_once_more_and_loses_nothing(refusing):
    block, asked, waits, counted = refusing
    src = _src(search_depth=DEPTH, type_passes=TYPES)
    whole = {d.source_url for d in _run(src)}
    normal = len(asked)
    page2 = next(u for u in asked if "&p=2" in u)
    typed = next(u for u in asked if "jenis=" in u)
    asked.clear(), counted.clear()
    block.update({page2: 1, typed: 1})
    assert {d.source_url for d in _run(src)} == whole
    assert asked.count(page2) == 2 and asked.count(typed) == 2
    assert len(asked) <= normal + 3                    # pages already read are not read again
    assert len(waits) == 2 and not any(m for _, m in counted)


def test_a_site_that_keeps_refusing_is_left_alone_and_the_gap_is_counted(refusing):
    block, asked, waits, counted = refusing
    block.update({u: 99 for u in [adapter_indonesia._search_url(BASE, q) for t in
                  ("topik satu", "topik dua", "frasa kewajiban panjang") for q in (f'"{t}"', t)]})
    _run(_src())
    assert len(waits) == adapter_indonesia._STILL_REFUSING
    assert {u for u, m in counted if m} == set(block)
