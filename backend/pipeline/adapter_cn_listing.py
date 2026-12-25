"""China — government LISTINGS of legal documents, walked page by page and screened by full text.

WHY THIS LANE EXISTS. `cn_gazette` reads the State Council Gazette and `cn_portal` reads
cac.gov.cn. Two official listings hold what neither prints (diagnosed 2026-12-25):

  * www.gov.cn/zhengce/zhengceku/bmwj/   the State Council policy library, ministries' documents:
    629 server-rendered pages of 20 rows. Measures a ministry ISSUED BY NOTICE (a 规范性文件, as
    opposed to a numbered decree) are here and mostly not in the gazette.
  * www.npc.gov.cn/npc/c2/c12435/c12488/ the National People's Congress's own list of enacted
    texts (法律文件): 50 pages of 30 rows, back to December 2012. National statutes on security,
    intelligence and terrorism are printed by neither of the other two lanes.

Both are plain numbered HTML pages. The library's SEARCH is served by sousuo.www.gov.cn, whose
robots.txt says `Disallow: /`, so it is not used; www.gov.cn does not disallow /zhengce/zhengceku/
and www.npc.gov.cn disallows one named spider only (both read 2026-12-25). flk.npc.gov.cn, the
NPC's database, is a different host and is never asked.

HOW
  1. WALK the listing, newest first, one request a second. The rows are kept on disk: a later run
     reads the front pages until it meets a row it knows, then goes on from the depth the last run
     stopped at. `walk_budget_s` bounds one call; the log says how many pages are left.
  2. ORDER rows by what their TITLE says (`title_rank`): general words for data, networks, records
     and communications. `title_filter: true` leaves out rows with none of them (the library's
     12,000 rows are mostly subsidies and appointments); a list of statutes is read whole, because
     a statute that lets an agency call for data seldom says so in its name.
  3. SCREEN the text with the gazette lane's own sentence rules (`adapter_cn_gazette.screen`), at
     most `screen_budget_s` a call. The counts are kept by address: these pages do not change.
  4. RETURN the best `max_docs`, attributed to the indicators whose rule matched. A notice issuing
     《X》 is returned as X when the page prints X, and left out when it is a covering letter.

No law is named here or in the configuration. OFF SWITCH: DISCOVERY_CN_LISTINGS=false.
"""
from __future__ import annotations

import re
import time
import urllib.parse
from typing import Callable

from bs4 import BeautifulSoup

from ..config import settings
from ..rdtii import instrument
from ..schemas import DiscoveredDoc, Economy
from . import adapter_cn_gazette as G
from . import portal

Log = Callable[[str], None]
TAG = "[discovery] cn_listing"

_WALK_BUDGET_S = 120.0
_SCREEN_BUDGET_S = 180.0
_MAX_DOCS = 12
#: Texts in a row that may go unanswered before the site is left alone for this run.
_MAX_REFUSALS = 8
_ROWS_FILE = "listing_rows.json"
_SCREEN_FILE = "listing_screen.json"
#: Bump when what is kept about a page changes (the gazette's own version is kept beside it).
_VERSION = 1

_DATE_RE = re.compile(r"\b((?:19|20)\d{2}-\d{2}-\d{2})\b")
_TOTAL_RE = re.compile(r"nPageCount\s*=\s*(\d+)")
_LAST_RE = re.compile(r"""href=["']index_(\d+)\.html["'][^>]*>\s*尾页""")

#: Subject words of the two pillars, not of any instrument. (weight, words)
_TOPIC = (
    (3, re.compile(r"个人信息|数据|隐私|网络安全|信息安全|信息保护")),
    (2, re.compile(r"情报|侦查|监控|国家安全|恐怖|间谍|刑事诉讼|警察")),        # state access to data
    (2, re.compile(r"信息|网络|互联网|电子|档案|记录|数字|通信|电信|跨境|征信|支付|密码|保密|"
                   r"云计算|平台|存储|留存")),
)
_BINDING = re.compile(r"办法|规定|条例|细则|规则|规范|准则|标准|指南|指引|要求|制度")
#: Rows of a listing that are about a document and are not one.
_NOT_A_TEXT = re.compile(r"草案|说明$|的报告|主席令|讲话|意见和建议|名单|任免|解读|征求意见")
#: Papers on one year's work, a prize, a pilot list, an exam: they bind nobody the pillars ask of.
_ROUTINE = re.compile(r"申报|评选|竞赛|大赛|遴选|招生|试点名单|示范名单|培训|表彰|活动的通知|"
                      r"考试|专项行动|工作要点|废止|批复")


def parse_rows(html: str, page_url: str, link_pattern: str) -> list[list[str]]:
    """[url, title, date] of every document one listing page links, in page order."""
    rx = re.compile(link_pattern)
    out, seen = [], set()
    for a in BeautifulSoup(html or "", "html.parser").select("a[href]"):
        url = urllib.parse.urljoin(page_url, a["href"].strip())
        if not rx.search(url) or url in seen:
            continue
        title = re.sub(r"\s+", " ", a.get("title") or a.get_text(" ", strip=True)).strip()
        row = a.find_parent("li")
        date = _DATE_RE.search(row.get_text(" ")) if row is not None else None
        title = _DATE_RE.sub("", title).strip()
        if title:
            seen.add(url)
            out.append([url, title, date.group(1) if date else ""])
    return out


def page_count(html: str) -> int | None:
    """How many pages the listing says it has."""
    m = _TOTAL_RE.search(html or "")
    if m:
        return int(m.group(1))
    m = _LAST_RE.search(html or "")
    return int(m.group(1)) + 1 if m else None


def title_rank(title: str) -> int:
    """How much a title says about data, networks, records or communications; 0 = nothing."""
    topic = sum(w for w, rx in _TOPIC if rx.search(title or ""))
    return topic + bool(_BINDING.search(title or "")) if topic else 0


def _candidate(title: str, title_filter: bool) -> bool:
    if _NOT_A_TEXT.search(title) or _ROUTINE.search(title):
        return False
    if title_filter:
        return title_rank(title) > 0
    # A list of statutes: the law itself, not the decision that amends or adopts one.
    return bool(re.search(r"(?:法|法典|条例)(?:[（(][^（）()]*[）)])?$", title))


def walk(pacer, client, src: dict, state: dict, log: Log, out_of_time: Callable[[], bool]) -> int:
    """Bring `state` ({rows, next, total}) up to date, in place. Returns the requests made."""
    first, later = src["listing_url"], src["page_url"]
    rows: list = state.setdefault("rows", [])
    known = {r[0] for r in rows}
    front: list = []
    deep = int(state.get("next") or 0)
    page, asked, met = 0, 0, not rows
    while not out_of_time():
        total = state.get("total")
        if total is not None and page >= total:
            deep = max(deep, page)
            break
        url = first if page == 0 else later.replace("{page}", str(page))
        resp = pacer.get(client, url, log, tries=2)
        asked += 1
        if resp is None:
            break                                  # the next run goes on from this page
        state["total"] = page_count(resp.text) or state.get("total") or 1
        got = parse_rows(resp.text, url, src["link_pattern"])
        new = [r for r in got if r[0] not in known]
        known.update(r[0] for r in new)
        if met:
            rows.extend(new)
            page += 1
            deep = page
            continue
        front.extend(new)
        page += 1
        if len(new) < len(got) or not got:         # met the rows of an earlier run
            met = True
            # what was put in front pushed the old depth down by as many pages
            page = max(page, deep + len(front) // max(1, len(got)))
            deep = page
    if front:
        rows[:0] = front
        if not met:
            deep = page                            # the gap behind the new rows is walked next time
    state["next"] = deep
    return asked


def search_cn_listing(client, src: dict, query: str, economy: Economy, indicators: list,
                      log: Log) -> list[DiscoveredDoc]:
    """Adapter entry point. `query` is unused: the lane enumerates its listing."""
    from . import per_indicator
    from .adapter_china import _is_structured, issuance_notice_name
    name = src.get("name", "China: listing")
    if not settings.discovery_cn_listings:
        log(f"{TAG} {name}: OFF (discovery_cn_listings=false)")
        return []
    pacer = G._Pacer(float(src.get("min_interval_s", G._MIN_INTERVAL_S)))

    def clock(budget: float) -> Callable[[], bool]:
        t0 = time.monotonic()
        return lambda: time.monotonic() - t0 > budget

    store = G._load(_ROWS_FILE)
    state = store.setdefault(src["listing_url"], {})
    asked = walk(pacer, client, src, state, log,
                 clock(float(src.get("walk_budget_s", _WALK_BUDGET_S))))
    if asked:
        # over what is on disk now: the other listing's lane writes the same file
        G._save(_ROWS_FILE, {**G._load(_ROWS_FILE), src["listing_url"]: state})
    rows, total = state.get("rows") or [], state.get("total") or 0
    left = max(0, total - int(state.get("next") or 0))
    log(f"{TAG} {name}: {len(rows)} row(s) kept, {asked} page(s) read now"
        + (f", {left} of {total} page(s) left for the next run" if left else f", all {total} read"))

    title_filter = bool(src.get("title_filter", True))
    cands = [r for r in rows if _candidate(r[1], title_filter)]
    cands.sort(key=lambda r: r[2], reverse=True)                  # newest first …
    cands.sort(key=lambda r: title_rank(r[1]), reverse=True)      # … among equals
    cands = cands[: int(src.get("max_screen") or len(cands) or 1)]

    screened = G._load(_SCREEN_FILE)
    version = [_VERSION, G.SCREEN_VERSION]
    late = clock(float(src.get("screen_budget_s", _SCREEN_BUDGET_S)))
    done = failed = in_a_row = unread = 0
    for url, title, _ in cands:
        if (screened.get(url) or {}).get("v") == version:
            continue
        if late() or in_a_row >= _MAX_REFUSALS:
            unread += 1
            continue
        resp = pacer.get(client, url, log, tries=2)
        if resp is None:
            failed, in_a_row = failed + 1, in_a_row + 1
            continue
        in_a_row = 0
        text = G._text_of(resp.text)
        screened[url] = {**G.screen(text), "p7_ind": G.screen_p7_indicators(text),
                         "printed": _is_structured(text), "v": version}
        done += 1
        if done % 50 == 0:
            G._save(_SCREEN_FILE, {**G._load(_SCREEN_FILE), **screened})
    if done:
        G._save(_SCREEN_FILE, {**G._load(_SCREEN_FILE), **screened})

    pillars = G._pillars(indicators)
    best: dict[str, tuple] = {}
    letters = 0
    for url, title, date in cands:
        rec = screened.get(url) or {}
        hits = sum(int(rec.get(f"p{p}", 0)) for p in pillars)
        if rec.get("v") != version or hits <= 0:
            continue
        issued = issuance_notice_name(title)
        if instrument.classify(title) is not instrument.Status.SCOREABLE:
            if not (issued and rec.get("printed")):
                letters += bool(issued)
                continue
        law = issued if issued and rec.get("printed") else title
        if law not in best or date > best[law][2]:
            best[law] = (hits, title_rank(title), date, url, rec)

    def order(kv) -> tuple:
        # Breadth before volume: a food-safety statute repeats one record-keeping duty, a
        # security statute states three different ones once each. A title about the subject
        # counts as one more.
        hits, rank, date, _url, rec = kv[1]
        return (len(G.screened_indicators(rec, pillars) or ()) + (rank > 0), hits, rank, date)
    ranked = sorted(best.items(), key=order, reverse=True)
    docs = [portal.make_doc(economy, url, law, name, law_name=law, score=G.score(hits))
            for law, (hits, _t, _d, url, _r) in ranked]
    for d, (_, (_h, _t, _dt, _u, rec)) in zip(docs, ranked):
        per_indicator.attribute(d, per_indicator.Term(
            "cn_listing full-text screen", tuple(G.screened_indicators(rec, pillars) or ())))
    limit = int(src.get("max_docs") or _MAX_DOCS)
    docs = per_indicator.cap_with_floor(docs, limit, [i.indicator_id for i in indicators])
    log(f"{TAG} {name}: {len(cands)} candidate(s) by title; screened {done} now"
        + (f", {failed} not received" if failed else "")
        + (f", {unread} left for the next run" if unread else "")
        + f"; {len(best)} carry a duty of pillar(s) {'/'.join(map(str, pillars))}"
        + (f"; {letters} covering letter(s) left out" if letters else "")
        + f"; returning {len(docs)}")
    return docs


def warm(log: Log = print) -> None:
    """Fill the cache with no time budget, one request a second (about an hour from cold):
        python -m backend.pipeline.adapter_cn_listing --warm"""
    import httpx
    from ..rdtii.indicators import get_indicators
    from .discovery import load_sources
    with httpx.Client(timeout=settings.crawl_timeout_seconds, headers=portal.headers(),
                      follow_redirects=True) as client:
        for src in load_sources():
            if src.get("adapter") == "cn_listing":
                search_cn_listing(client, {**src, "walk_budget_s": float("inf"),
                                           "screen_budget_s": float("inf")},
                                  "", Economy.CN, get_indicators(6) + get_indicators(7), log)


portal.register("cn_listing", search_cn_listing, enumerates_portal=True)


if __name__ == "__main__":                              # pragma: no cover
    import sys
    if "--warm" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8")
        warm(lambda m: print(m, flush=True))
    else:
        print("usage: python -m backend.pipeline.adapter_cn_listing --warm")
