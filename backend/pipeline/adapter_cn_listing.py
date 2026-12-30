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
     A notice that prints no text of its own and carries the instrument as an attached PDF is
     screened by that PDF, and the PDF is what is returned: ministries issue plans and measures
     this way, and until 2026-12-27 every one of them was left out as a covering letter.
     A page that answers "no such page" is remembered as gone. Eight dead links used to stand
     in front of every run's queue, look like a site refusing, and stop it from reading on.
  4. RETURN the best `max_docs`, attributed to the indicators whose rule matched, then
     `sector_docs` more, taken in turn from the library's own subject headings (`by_sector`).
     A notice issuing 《X》 is returned as X when the page or its attachment prints X, and left
     out when it is a covering letter.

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
#: Below every score of `G.score` (0.70 up), so a sector's place never takes a ranked one.
_SECTOR_SCORE = 0.66
#: Texts in a row that may go unanswered before the site is left alone for this run.
_MAX_REFUSALS = 8
_ROWS_FILE = "listing_rows.json"
_SCREEN_FILE = "listing_screen.json"
#: Bump when what is kept about a page changes (the gazette's own version is kept beside it).
_VERSION = 2
#: A page screened by an earlier rule still counts until it is read again: dropping it at once
#: would empty the lane for the runs a re-read takes (1,400 pages at one a second).
_USABLE = (1, 2)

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
#: Rank 0, read after all of the above: schemes that run on what others record and hand in. Their
#: titles name the scheme, never the data ("…management system", "…accounting", "…tracing"),
#: and the duty to keep that data secure stands in the text (2026-12-27).
_SCHEME = re.compile(r"体系|监测|统计|核算|追溯|溯源")
_BINDING = re.compile(r"办法|规定|条例|细则|规则|规范|准则|标准|指南|指引|要求|制度")
#: The body of a title that says the row brings an instrument out.
_ISSUES = re.compile(r"印发|发布|公布")
_PDF_LINK = re.compile(r"\.pdf(?:$|[?#])", re.I)
#: Characters an attached PDF must hold to be read as text (a scan gives none).
_MIN_ATTACHED = 300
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
        return title_rank(title) > 0 or bool(_SCHEME.search(title))
    # A list of statutes: the law itself, not the decision that amends or adopts one.
    return bool(re.search(r"(?:法|法典|条例)(?:[（(][^（）()]*[）)])?$", title))


def attached_pdfs(html: str, page_url: str, name: str | None) -> list[str]:
    """The PDFs a page carries on its own host, the one whose link names `name` first."""
    host = urllib.parse.urlsplit(page_url).netloc
    found: dict[str, str] = {}
    for a in BeautifulSoup(html or "", "html.parser").select("a[href]"):
        url = urllib.parse.urljoin(page_url, a["href"].strip())
        if _PDF_LINK.search(url) and urllib.parse.urlsplit(url).netloc == host:
            found[url] = found.get(url) or re.sub(r"\s+", "", a.get_text(""))
    return sorted(found, key=lambda u: not (name and name in found[u]))      # stable


def read_text(pacer, client, url: str, title: str, resp, log: Log) -> tuple[str, bool, str | None]:
    """(text, printed on the page itself, address of the attached PDF when that is where the
    instrument is printed)."""
    from .adapter_china import _is_structured, issuance_notice_name
    from .adapter_regulator_listing import _is_pdf, _pdf_text, _robots_ok, _seed
    text = G._text_of(resp.text)
    printed, doc = _is_structured(text), None
    if not printed and _ISSUES.search(title):
        for pdf in attached_pdfs(resp.text, url, issuance_notice_name(title))[:1]:
            got = pacer.get(client, pdf, log, tries=2) if _robots_ok(pdf) else None
            inner = _pdf_text(got.content) if got is not None and _is_pdf(got) else ""
            if len(inner) >= _MIN_ATTACHED:
                text, doc = inner.replace("\n", ""), pdf      # a PDF breaks lines mid-sentence
                _seed(pdf, got, log)
    return text, printed, doc


def read_page(pacer, client, url: str, title: str, resp, log: Log) -> dict:
    """What one row's own text says: the screen's counts, and `doc` (see `read_text`)."""
    text, printed, doc = read_text(pacer, client, url, title, resp, log)
    rec = {**G.screen(text), "p7_ind": G.screen_p7_indicators(text), "wide": G.screen_p7_wide(text),
           "printed": printed, "sector": sector_of(resp.text), "v": [_VERSION, G.SCREEN_VERSION]}
    if doc:
        rec["doc"] = doc
    return rec


_SECTOR_RE = re.compile(r"主题分类\s*[：:]\s*([^\n]{2,60})")


def sector_of(html: str) -> str:
    """The library's own subject heading for a document ("科技、教育\\教育"), as its page prints it."""
    m = _SECTOR_RE.search(G._text_of(html))
    return m.group(1).strip() if m else ""


def by_sector(rows: list, sector: Callable, limit: int) -> list:
    """`rows` (best first) taken one sector at a time: the best of every sector, then the second
    best of every sector, up to `limit`. The library files each document under a subject heading,
    and one of them (information industry) held a quarter of what the screen kept: ranked in one
    line, education and health had no place at all (2026-12-27). The caller goes by the
    first half of the heading (19 of them); the 60 full ones would each get one place."""
    seen: dict[str, int] = {}
    turn = []
    for n, row in enumerate(rows):
        k = sector(row)
        seen[k] = seen.get(k, 0) + 1
        turn.append((seen[k], n, row))
    return [row for _, _, row in sorted(turn, key=lambda t: t[:2])[:limit]]


def _usable(rec: dict) -> bool:
    v = rec.get("v") or [0, 0]
    return v[0] in _USABLE and v[1] == G.SCREEN_VERSION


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
    from .adapter_china import issuance_notice_name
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
    from ..rdtii.query_terms_i18n import is_wide
    if is_wide(indicators):                    # the rules below know pillars 6 and 7 only
        from . import cn_term_screen
        return cn_term_screen.listing(
            client, pacer, rows, title_filter, src, economy, indicators, name,
            clock(float(src.get("screen_budget_s", _SCREEN_BUDGET_S))), log)
    cands = [r for r in rows if _candidate(r[1], title_filter)]
    cands.sort(key=lambda r: r[2], reverse=True)                  # newest first …
    cands.sort(key=lambda r: title_rank(r[1]), reverse=True)      # … among equals
    cands = cands[: int(src.get("max_screen") or len(cands) or 1)]

    screened = G._load(_SCREEN_FILE)
    version = [_VERSION, G.SCREEN_VERSION]
    late = clock(float(src.get("screen_budget_s", _SCREEN_BUDGET_S)))
    done = failed = in_a_row = unread = gone = 0
    todo = [c for c in cands if (screened.get(c[0]) or {}).get("v") != version
            and not (screened.get(c[0]) or {}).get("gone")]
    # what no run has read yet goes first; the pages of an earlier rule already count
    todo.sort(key=lambda c: _usable(screened.get(c[0]) or {}))
    for url, title, _ in todo:
        if late() or in_a_row >= _MAX_REFUSALS:
            unread += 1
            continue
        resp = pacer.get(client, url, log, tries=2)
        if resp is None:
            if portal.is_gone(url):
                screened[url] = {**(screened.get(url) or {}), "gone": True}
                gone, in_a_row = gone + 1, 0
            else:
                failed, in_a_row = failed + 1, in_a_row + 1
            continue
        in_a_row = 0
        screened[url] = read_page(pacer, client, url, title, resp, log)
        done += 1
        if done % 50 == 0:
            G._save(_SCREEN_FILE, {**G._load(_SCREEN_FILE), **screened})
    if done or gone:
        G._save(_SCREEN_FILE, {**G._load(_SCREEN_FILE), **screened})

    pillars = G._pillars(indicators)
    from ..rdtii.topic_split import part_of_pillar
    ids = [i.indicator_id for i in indicators] if part_of_pillar(indicators) else None

    def count(rec: dict) -> int:
        if ids:                                # one indicator: only its own rule counts
            return sum((G.hits_for({**rec, "p7": 0}, ids) or {}).values())
        return sum(int(rec.get(f"p{p}", 0)) for p in pillars)

    def inds_of(rec: dict) -> list[str]:
        got = G.screened_indicators(rec, pillars) or []
        return [i for i in got if ids is None or i in ids]
    best: dict[str, tuple] = {}
    wider: dict[str, tuple] = {}
    letters = 0
    for url, title, date in cands:
        rec = screened.get(url) or {}
        if not _usable(rec) or rec.get("gone"):
            continue
        inds = rec.get("wide") or rec.get("p7_ind") or {}
        full = {**rec, "p7": sum(inds.values()), "p7_ind": inds}
        hits, more = count(rec), count(full)
        if max(hits, more) <= 0:
            continue
        issued, doc = issuance_notice_name(title), rec.get("doc")
        own = issued if issued and (rec.get("printed") or doc) else None
        if not own and instrument.classify(title) is not instrument.Status.SCOREABLE:
            letters += bool(issued)
            continue
        law = own or title
        if hits > 0 and not doc and (law not in best or date > best[law][2]):
            best[law] = (hits, title_rank(title), date, url, rec)
        if law not in wider or date > wider[law][2]:
            wider[law] = (more, title_rank(title), date, doc or url, full)

    def order(kv) -> tuple:
        # Breadth before volume: a food-safety statute repeats one record-keeping duty, a
        # security statute states three different ones once each. A title about the subject
        # counts as one more.
        hits, rank, date, _url, rec = kv[1]
        return (len(inds_of(rec)) + (rank > 0), hits, rank, date)

    def docs_of(ranked, score) -> list[DiscoveredDoc]:
        out = []
        for law, (hits, _t, _d, url, rec) in ranked:
            d = portal.make_doc(economy, url, law, name, law_name=law, score=score(hits))
            per_indicator.attribute(d, per_indicator.Term(
                "cn_listing full-text screen", tuple(inds_of(rec))))
            out.append(d)
        return out

    limit = per_indicator.share(int(src.get("max_docs") or _MAX_DOCS), src, 4)
    docs = per_indicator.cap_with_floor(
        docs_of(sorted(best.items(), key=order, reverse=True), G.score), limit,
        [i.indicator_id for i in indicators])
    # Places of their own for the sectors, below the ones above: nothing those return is lost.
    # Two different duties at least: the wider wordings met once are mostly a plan's "strengthen
    # data security" (348 documents with one, 152 with two; 2026-12-27).
    have = {d.source_url for d in docs}
    two = [kv for kv in wider.items() if len(G.screened_indicators(kv[1][4], pillars) or ()) > 1]
    extra = by_sector(sorted(two, key=order, reverse=True),
                      lambda kv: (kv[1][4].get("sector") or "").split("\\")[0], len(two))
    extra = [kv for kv in extra if kv[1][3] not in have][: per_indicator.share(int(src.get("sector_docs") or 0), src)]
    added = docs_of(extra, lambda _hits: _SECTOR_SCORE)
    for n, d in enumerate(added):
        d.relevance_score = round(_SECTOR_SCORE - n * 1e-4, 4)     # the turns are the order
    docs += added
    log(f"{TAG} {name}: {len(cands)} candidate(s) by title; screened {done} now"
        + (f", {gone} no longer there" if gone else "")
        + (f", {failed} not received" if failed else "")
        + (f", {unread} left for the next run" if unread else "")
        + f"; {len(wider)} carry a duty of pillar(s) {'/'.join(map(str, pillars))}"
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
