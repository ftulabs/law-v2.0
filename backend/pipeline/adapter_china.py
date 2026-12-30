"""China — cac.gov.cn's own server-rendered news/policy pages, plus gov.cn's policy aggregator.

Both CN entries in `data/sources.yaml` were `adapter: websearch`, and every search engine now
answers 403 (measured against the pre-existing lane before this adapter existed). This module
gives China its first portal-native lane.

ROUTE, verified live 2026-09-07/08:

    https://www.cac.gov.cn/                                     200, 59,987 bytes (`len(r.text)`),
                                                                  356 links, 82 raw /c_<id>.htm
                                                                  anchors (71 distinct after
                                                                  dedup) — server-rendered, NOT a
                                                                  JS shell.
      article pages   //www.cac.gov.cn/YYYY-MM/DD/c_<id>.htm     protocol-relative (see below)
      section indexes //www.cac.gov.cn/<path>/A<N>index_<N>.htm  do NOT paginate (see below)

    https://www.gov.cn/zhengce/xxgk/                             200, 209,014 bytes, 921 links,
                                                                  921 links, server-rendered. Its
                                                                  /c_<id>.html anchors point OUT to
                                                                  OTHER agencies' own domains
                                                                  (cidca.gov.cn, nea.gov.cn,
                                                                  gjxfj.gov.cn, ...) — it is a
                                                                  policy AGGREGATOR, not a document
                                                                  host itself. Those hrefs are
                                                                  already absolute (0 of 921 were
                                                                  protocol-relative), so no
                                                                  resolution trap here, but every
                                                                  one is a DIFFERENT host from
                                                                  cac.gov.cn and each is fetched
                                                                  and robots-checked independently
                                                                  by `portal.portal_get`, per host,
                                                                  by the downstream fetch stage.

PROTOCOL-RELATIVE HREFS: cac.gov.cn writes `//www.cac.gov.cn/...` — no scheme. Left unresolved
these are not fetchable URLs (`httpx.get("//www.cac.gov.cn/...")` is not a request any client can
make), and the economy would silently discover nothing off the front page. `_article_links`
resolves every href through `urllib.parse.urljoin(base_url, href)`, which turns `//host/path`
into `https://host/path` when `base_url` itself is `https://...` (verified: the two obviously
differ, `urljoin` is exercised directly by `test_protocol_relative_hrefs_are_resolved`, not just
implied by not crashing).

DO PAGE-2 SECTION INDEXES EXIST? NO — measured live 2026-09-08 against four real section
indexes discovered by walking the front page's own nav (not the placeholder `A0901index_N`
from the brief's recon script, which is not one of this portal's real sections and 404s at
n=1 too):

    https://www.cac.gov.cn/wxzw/zcfg/A093703index_1.htm            (政策法规 / policy & regs)
    https://www.cac.gov.cn/wxzw/sjzl/sjcjaqpg/A09370801index_1.htm (数据出境安全评估 / cross-
                                                                      border data-export security
                                                                      assessment — P6 core)
    https://www.cac.gov.cn/wxzw/wlaq/A093705index_1.htm            (网络安全 / cybersecurity —
                                                                      P7-I2 core)
    https://www.cac.gov.cn/wxzw/sjzl/A093708index_1.htm            (数据治理 / data governance)

Every one of the four answered `_1` with a real article list (10-20 rows each) and `_2` with a
bare HTTP 404 (one `sjcjaqpg` attempt returned no response at all rather than a clean 404, which
reads as the same "there is no page 2" rather than a portal that is merely slow — a genuinely
slow portal would have succeeded on `portal_get`'s retry, and a repeat probe of the same URL
came back 404 immediately). **So this lane reads the FRONT PAGE of each section only** — that is
a real coverage limit, not a defect papered over: whatever a section publishes past its first
10-20 rows is invisible to this adapter. `_SECTIONS` below lists exactly these four; nothing
here attempts `_2`, `_3`, ... because there is nothing there to attempt.

WHAT THIS ADAPTER DOES NOT COVER, recorded rather than hidden:
  * cac.gov.cn carries roughly 70 OTHER section indexes reachable from its own front page nav
    (leadership bios, photo galleries, regional bureaus, thematic campaign pages...) — see the
    front-page recon dump used to pick `_SECTIONS`. Only the four on-topic ones above are walked.
    A future pass that wants deeper coverage should widen `_SECTIONS`, not silently assume the
    four here are exhaustive.
  * Each section page is read ONCE at its front (page 1) — see the pagination finding above.
  * `flk.npc.gov.cn` is NOT a lane and never will be through this module. Its own API's
    permission block answers with a "download" field set to zero, which is the operator stating
    plainly that the documents are not to be downloaded — this project honours that rather than
    finding a way around it. (Naming the host here, in a docstring, is not the same thing as
    building a fetchable string that points at it — `test_the_npc_database_is_not_a_fetch_target`
    is what pins the difference.)

CORRECTION (2026-09-08 fix round 1): an earlier version of this docstring said "there is no
search endpoint on either host that this adapter uses" / "neither host exposes a search
endpoint this adapter can call". That was false, and it was false on evidence sitting in the
fixture this module's own tests read: `tests/fixtures/portals/cn_cac_index.html` carries a
keyword-search form (`<form id="zlb" ... action="//search.cac.gov.cn/cms/cmsadmin/infopub/
gjjs.jsp">`) and a 高级检索 ("advanced search") link in its header, and neither had been probed
before that claim was written. See "FULL-TEXT SEARCH" below for what was actually found once it
was. The gap this adapter has is not "no search exists on this portal" — it is "recency-sorted
feeds and a WAF-gated search endpoint, between them, do not surface a promulgation-era statute
without either full-text search or many pages of un-paginated recency"; the search pass below
closes most of that gap where the browser lane is available, and is honest about the rest where
it is not.

GOV.CN/ZHENGCE/XXGK/ PAGINATION (Finding 2, checked 2026-09-08): this page is a client-rendered
listing widget (script `.../trs_zfxx_20190820policyLibrarySearchResultPage.js`, markup carrying
`class="k-pagination-dot"` and inline JS testing `this.currentPage`/`this.totalPage`) backed by
an AJAX call this module does not reverse-engineer. It is NOT the simple `?page=N` shape
`cac.gov.cn`'s search endpoint turned out to have. The `javascript:;` year links visible in the
DOM (2019年..2025年) are client-side filter triggers for that same AJAX call, not fetchable
URLs; the few `year=2021`/`year=2023` query strings that DO appear on the page belong to OTHER
agencies' own sites (`nfra.gov.cn`, `safe.gov.cn`) reached through this page's cross-domain
aggregator links, not to gov.cn's own archive. So: **no**, this page does not paginate in a way
this adapter can walk without running its JS, and it offers no plain year-archive URL either.
`gov_aggregator` stays a front-page-only pass, same as before — recorded here as a checked
"no", not an unchecked one.

WHY `portal_strategies.paginated_index` IS NOT USED (Finding 3) even though it is named in this
task's own Interfaces block, following the precedent `adapter_laos.py` set for saying so rather
than leaving the question open: that helper reads the row's href AND its title off the SAME
anchor (`a.get("href")`, `a.get_text()`) and filters only on the href via `link_filter`. Every
page this adapter reads needs MORE than that from one anchor — the protocol-relative resolution,
the `/c_<id>.htm`-only filter, and the 答记者问 title-level noise drop all have to happen
together, in one pass, for the section walk, the front page AND the search-pass results to
agree on what a "row" is. `_article_links` is that one pass. Reusing `paginated_index` for the
sections would have meant a second, divergent extraction path with no title-noise filtering, for
a payoff that stopped applying once Step 1 measured `_2` as a 404 on every real section — there
is nothing here to paginate INTO.

ENCODING — checked, not assumed (Timor-Leste's `<meta charset>` vs httpx mismatch, in
`adapter_timor.py::_decode`, is the reason to check rather than trust). Both hosts declare UTF-8
in their `<meta http-equiv="Content-Type" ... charset=...>` tag, and httpx's own encoding guess
(`resp.encoding`) independently landed on `utf-8` for both when probed live 2026-09-08. They
AGREE, so there is no silent mis-decode here and no `_decode`-style override is needed — `resp.text`
is trusted as-is. (Verified against the raw response bytes, not the already-decoded `.text`, so a
disagreement would have shown up.)

答记者问 NOISE: cac.gov.cn mixes press-Q&A pages about its own measures into these same article
listings — they fetch and would otherwise split into a single undifferentiated block. A
title-level filter is obvious here (measured live: 2 of 71 front-page rows, 1 of 10 on the
data-export-security section, 1 of 20 on the cybersecurity section, 3 of 19 on the data-
governance section carried "答记者问" literally in the anchor text) so `_article_links` drops any
row whose title contains it, rather than leaving it for the LLM grader to reject at a dollar
cost per call.

ROBOTS.TXT — cac.gov.cn's own robots.txt (`Disallow: /zfz/ /wxb_zfz/ /wxzf/
/vmsfile/newVideo.html?vid=*`) does not touch any path this adapter reads, so every URL here is
robots-ALLOWED whenever the robots.txt fetch itself succeeds. The fetch itself is intermittently
flaky FROM THIS NETWORK — six back-to-back attempts (2026-09-08) split 3 succeeded / 3 raised
`httpcore.ConnectTimeout` on the TLS handshake — which is the same fact already on record in
`CLAUDE.md` ("cac.gov.cn ... TLS-times-out from some networks"). No `robots.UNREACHABLE_OVERRIDE`
entry is added here: unlike the MY/India/RBI entries in that table, this is not a server
returning a 4xx/5xx that PERSISTS — it is connection-level flakiness that a retried request
generally clears (observed: a stalled handshake was followed by a fast, cached-connection
success), and `robots.py`'s per-host cache means only the FIRST check in a given hour is at
risk. Recorded here so the next person who sees a CN run come back emptier than expected checks
this before assuming the adapter itself is broken.

FULL-TEXT SEARCH (added 2026-09-08, fix round 1): `search.cac.gov.cn/cms/cmsadmin/infopub/
gjjs.jsp` is a real keyword search over the whole `cac.gov.cn` corpus, found in the front-page
fixture's own header form (see the CORRECTION note above). It answers `?huopro=<query>&
templetid=1563339473064626&pubtype=S&pubpath=portal&webappcode=A09&searchdir=A09&sort=<0|1>
&page=<N>` with a paginated HTML result list in the SAME `/c_<id>.htm` shape `_article_links`
already parses. The host is `search.` — DNS resolves it to `*.vip.jiasule.org`, i.e. it sits
behind the Jiasule anti-bot CDN, confirmed live 2026-09-08: plain httpx/curl cannot even
complete the TLS handshake most attempts (`ConnectTimeout` on 3 of 3 raw attempts), and on the
one attempt that did connect, the JSP path answered a 403 Jiasule challenge page while the same
client's earlier request to the bare `https://search.cac.gov.cn/` (no query string) 301-redirected
straight to `www.cac.gov.cn` — i.e. only the actual search PATH is gated, not the whole host.

Cleared through `backend/pipeline/scrapling_fetch.py`'s impersonating Fetcher (curl_cffi,
`stealthy_headers=True`) — the same tool this project already documents as the answer to a
TLS/WAF-fingerprint block (see that module's own docstring; ID's portal in this same phase is
refused by httpx on every path and answers Scrapling 200). Measured live 2026-09-08, querying
the exact statute names with `sort=0` (relevance — see below for why not the form's own default
`sort=1`):

    "中华人民共和国个人信息保护法" (PIPL)  -> rank #1: cac.gov.cn/2021-08/20/c_1631050028355286.htm
                                              titled "中华人民共和国个人信息保护法" verbatim
    "中华人民共和国数据安全法" (DSL)       -> rank #1: cac.gov.cn/2021-06/11/c_1624994566919140.htm
                                              titled "中华人民共和国数据安全法" verbatim
    "中华人民共和国网络安全法" (CSL)       -> found (2016 original + a 2025-12-29 amended
                                              republication), on retry — the first attempt hit
                                              the same network-level flakiness `cac.gov.cn`
                                              already carries (both the Fetcher AND the
                                              StealthyFetcher escalation timed out before either
                                              reached the WAF; a bare retry of the same URL
                                              cleared it)

`sort=0` (relevance), not the form's own hidden default `sort=1` (date-descending), is the
choice that makes this work WITHOUT hardcoding a promulgation date: the form also exposes
`startDate`/`endDate`, and an earlier probe confirmed a date-window on PIPL's real 2021-08/09
promulgation month does surface it too — but shipping a per-statute date range in code would be
exactly the "hardcode a law's answer" this project's own rules forbid. `sort=0` with the plain
query text needs no such knowledge and is what `_search_url` uses; a query for "个人信息保护法"
on page 1 with the DEFAULT `sort=1` returns only 2026 news (495 total results, date-sorted, the
statute itself many pages back), which is the failure mode that made the original "no search
endpoint" docstring claim look superficially true if the endpoint were only tried the naive way.

BOUNDED, NOT EXHAUSTIVE (superseded 2026-12-19 for sources with `queries_by_indicator:`, which
run every configured term — see `per_indicator.py`; what follows is the legacy, switch-off
behaviour): `_search_pass` runs at most `_SEARCH_MAX_TERMS` (6) query terms, page 1
only (~20 results each), per call. This is a deliberate cap, not a discovered limit of the
endpoint (page 25 of an unfiltered "个人信息保护法" query was reached live, 495 results total —
the endpoint itself paginates fine). The cap exists because each Scrapling round trip against
this specific WAF was observed taking anywhere from ~15s to several retried minutes, and an
adapter call already does a 6-page front/section walk before this pass starts. `_search_terms`
prefers `src["queries_p6"]`/`src["queries_p7"]` (filtered to whichever pillar(s) `indicators`
covers) — the SAME vehicle `discovery._source_queries` already gives every other lane its own
query vocabulary through — and falls back to one native Chinese phrase per indicator from
`query_terms_i18n.NATIVE_QUERY_TERMS["zh"]` when `src` carries no queries yet (e.g. before
`data/sources.yaml` is wired to `cn_portal`), so the pass is not dead code waiting on that
wiring. If `scrapling_fetch.available()` is False, or `search.cac.gov.cn`'s own robots.txt is
unreadable/disallowing, the pass logs why and returns nothing — it never raises, and the
front/section pass above still runs regardless.

RELEVANCE SCORING — every document used to default to `relevance_score=1.0` in an adapter this
shape (see `adapter_timor.py`'s own note on what that does to `discovery._cap`'s trim to
`discovery_max_docs`); `_relevance` here combines three signals instead: which of the four
on-topic sections (or the generic front page / gov.cn aggregator) the row came from, how many of
the CN indicator vocabulary's own Chinese phrases (`backend/rdtii/query_terms_i18n.py`,
`NATIVE_QUERY_TERMS["zh"]` — PIPL/CSL articles quoted verbatim, not guessed) appear in the title,
and — for the rare English-titled row — `discovery._score` against the English `query_terms`.
"""
from __future__ import annotations

import re
import urllib.parse
from typing import Callable

from bs4 import BeautifulSoup

from ..config import settings
from ..rdtii import instrument
from ..rdtii.query_terms_i18n import NATIVE_QUERY_TERMS
from ..schemas import DiscoveredDoc, Economy
from . import per_indicator, portal, robots, scrapling_fetch

Log = Callable[[str], None]

#: The two hosts, verified live 2026-09-07/08 (see module docstring). `search_cn_portals` reads
#: these from `src` first (so `data/sources.yaml` can hold the two hosts, per the brief), and
#: falls back to these measured defaults so the unit tests and a direct call (no `sources.yaml`
#: row) both work unmodified.
_CAC_BASE = "https://www.cac.gov.cn/"
_GOV_BASE = "https://www.gov.cn/zhengce/xxgk/"

#: The four on-topic section indexes found by walking the cac.gov.cn front page's own nav (see
#: module docstring for why these four and not the ~70 others the site also links). Confirmed
#: NOT to paginate: `_2` on every one of these 404s or gets no response at all. `label` feeds
#: `_SECTION_WEIGHT` in `_relevance`.
_SECTIONS: tuple[tuple[str, str], ...] = (
    ("https://www.cac.gov.cn/wxzw/zcfg/A093703index_1.htm", "policy_regulations"),
    ("https://www.cac.gov.cn/wxzw/sjzl/sjcjaqpg/A09370801index_1.htm", "data_export_security"),
    ("https://www.cac.gov.cn/wxzw/wlaq/A093705index_1.htm", "cybersecurity"),
    ("https://www.cac.gov.cn/wxzw/sjzl/A093708index_1.htm", "data_governance"),
)

#: Base relevance by which page a row came from — the first of `_relevance`'s signals. The two
#: on-topic sections that map straight onto a pillar (data-export-security -> P6, cybersecurity
#: -> P7-I2) sit highest; the front page and gov.cn's cross-domain aggregator are the lowest
#: because they are general news/policy feeds, not a filtered index. A "search" hit sits above
#: those two: it is a DIRECTED match on a query term, not incidental recency, even before
#: `_relevance`'s own topic-fit bonus is added on top.
_SECTION_WEIGHT: dict[str, float] = {
    "data_export_security": 0.75,
    "cybersecurity": 0.72,
    "search": 0.68,
    "data_governance": 0.65,
    "policy_regulations": 0.60,
    "front": 0.40,
    "gov_aggregator": 0.35,
}

#: The keyword-search endpoint found in the fixture's own header form (see module docstring's
#: "FULL-TEXT SEARCH" section). `_SEARCH_TEMPLATE_ID` etc. are the form's own hidden field
#: values, read verbatim off `tests/fixtures/portals/cn_cac_index.html`, not guessed.
_SEARCH_ENDPOINT = "https://search.cac.gov.cn/cms/cmsadmin/infopub/gjjs.jsp"
_SEARCH_TEMPLATE_ID = "1563339473064626"
_SEARCH_WEBAPPCODE = "A09"
_SEARCH_DIR = "A09"
#: Bounded, not exhaustive — see module docstring's "BOUNDED, NOT EXHAUSTIVE" paragraph for why
#: this number and not "walk every page the endpoint offers" (which live testing found goes to
#: 25 pages / 495 results for one broad query alone).
_SEARCH_MAX_TERMS = 6

#: cac.gov.cn also carries 答记者问 (press Q&A) pages about its own measures alongside the real
#: instruments in the same listings — see the module docstring's "答记者问 NOISE" section for the
#: measured drop rate. `_article_links` drops any row whose anchor text contains this literally.
_NOISE_TITLE_MARKERS: tuple[str, ...] = ("答记者问",)

#: Article pages only — `/YYYY-MM/DD/c_<id>.htm(l)`, on ANY host (gov.cn's aggregator links out
#: to other agencies' domains under the same `/c_<id>.html` shape). Section index pages
#: (`A<N>index_<N>.htm`) never match this, so nothing extra is needed to keep them out.
_HAN = re.compile(r"[\u4e00-\u9fff]")
_ARTICLE_RE = re.compile(r"/c_\d+\.html?$", re.I)

#: Every Chinese phrase the indicator vocabulary carries for this economy (`query_terms_i18n.py`,
#: PROVENANCE section: quoted from PIPL/CSL articles, not guessed), flattened once at import time
#: rather than per title. Used by `_relevance` as the topic-fit signal — a title carrying
#: "数据出境安全评估" is doing real work an English-only `discovery._score` could never see, the
#: same gap `query_terms_i18n.py` exists to close for BM25.
_ZH_TERMS: tuple[str, ...] = tuple(
    sorted({t for terms in NATIVE_QUERY_TERMS.get("zh", {}).values() for t in terms}))


def _article_links(html: str, base_url: str) -> list[tuple[str, str]]:
    """Every (absolute article url, title) pair a cac.gov.cn or gov.cn page lists.

    Pure and network-free so the test suite can drive it against the saved fixture. Resolves
    protocol-relative (`//host/path`) and relative hrefs through `urljoin` against `base_url` —
    see the module docstring's "PROTOCOL-RELATIVE HREFS" section for why that step is not
    optional here. Keeps only `/c_<id>.htm(l)` article pages, drops `答记者问` noise rows (see
    `_NOISE_TITLE_MARKERS`), and deduplicates by the resolved absolute URL.
    """
    soup = BeautifulSoup(html, "html.parser")
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for a in soup.select("a[href]"):
        href = a.get("href") or ""
        if not href or not _ARTICLE_RE.search(href):
            continue
        absolute = urllib.parse.urljoin(base_url, href)
        if not absolute.startswith(("http://", "https://")):
            continue
        if absolute in seen:
            continue
        title = " ".join(a.get_text(" ", strip=True).split())
        # The search-result row shape (not the plain listing pages) prefixes every title with a
        # decorative "» " bullet in its own text node -- measured live 2026-09-08: 0/69 front-page
        # rows carry it, 20/20 search-result rows do. Pure UI noise, stripped rather than kept as
        # a leading character nobody asked to match on.
        title = title.lstrip("»").strip()
        if any(marker in title for marker in _NOISE_TITLE_MARKERS):
            continue
        seen.add(absolute)
        out.append((absolute, title))
    return out


#: A NOTICE OF ISSUANCE: "[issuer]关于印发《X》的通知" (also "…印发《X》的通知"). On cac.gov.cn the
#: notice page usually PRINTS X in full under the cover letter — measured 2026-12-19 on the
#: three gold instruments that reached the run only as such a row: 人口健康信息管理办法（试行）
#: (23 articles on the page), 会计师事务所数据安全管理暂行办法 (36 articles), 国家网络安全事件
#: 应急预案 (78 numbered sections). `rdtii/instrument.py` reads the title as a page REPORTING on
#: X (a quoted instrument plus the verb 印发) and discovery dropped all three before the budget.
#: But not every notice carries X: 金融信息服务数据分类分级指南 and 全国一体化大数据中心…实施方案
#: are a cover letter with X as an attachment (958 and 579 characters of page text, no
#: structure). So the title alone cannot decide — `_resolve_issuance_notices` reads the page.
#: News ABOUT an issuance ("…联合印发《X》", "中共中央 国务院印发《X》") does not match: the
#: pattern requires the notice's own closing 的通知.
_ISSUANCE_RE = re.compile(r"^(?:.*?关于)?印发《([^》]{2,80})》的通知\s*$")
#: Numbered sections of a plan or standard ("1.1 编制目的", "7.10 责任与奖惩") — the structure a
#: 预案 has instead of 第N条.
_NUMBERED_HEADING_RE = re.compile(r"(?m)^\s*\d+(?:\.\d+)+\s")
#: How many issuance notices one call may open to check (best score first). Each is one plain
#: httpx GET to www.cac.gov.cn (not the WAF-gated search host); the fetch stage would read the
#: same page later anyway for every one that is kept.
_ISSUANCE_MAX_CHECKS = 15


def issuance_notice_name(title: str) -> str | None:
    """X when `title` is a notice issuing X and X itself is a citable measure, else None."""
    t = re.sub(r"[\s\u200b]+", "", title or "")
    m = _ISSUANCE_RE.match(t)
    if not m:
        return None
    from ..rdtii import instrument
    name = m.group(1)
    return name if instrument.is_scoreable(name) else None


def carries_instrument_text(html: str) -> bool:
    """True when a page prints an instrument's own structured text, not just a cover letter:
    the extraction stage finds >= 3 article boundaries in it (第N条…), or it has >= 5 numbered
    section headings (a 预案). The SAME text and the same boundary rule extraction will use."""
    from .ocr import _html_to_text
    return _is_structured(_html_to_text(html or ""))


def _is_structured(text: str) -> bool:
    from .extraction import _boundaries
    if len(_boundaries(text, Economy.CN)) >= 3:
        return True
    return len(_NUMBERED_HEADING_RE.findall(text)) >= 5


def _resolve_issuance_notices(client, docs: list[DiscoveredDoc], src: dict,
                              log: Log) -> int:
    """Re-name each notice of issuance whose page carries the instrument to the instrument it
    issues (law_name = X), so `discovery._drop_unscoreable` keeps it and the citation names
    the measure. A notice whose page is a cover letter only is left as it was (dropped). Active
    only on a per-indicator run with `settings.discovery_cn_issuance_notices` on."""
    if not (per_indicator.active_for(src) and settings.discovery_cn_issuance_notices):
        return 0
    from . import adapter_regulator_listing as R
    from .adapter_cn_gazette import _fetch_cache_text
    limit = int(src.get("issuance_notice_checks") or _ISSUANCE_MAX_CHECKS)
    todo = [(d, n) for d in sorted(docs, key=lambda d: d.relevance_score, reverse=True)
            if not d.law_name and (n := issuance_notice_name(d.title))]
    kept = checked = 0
    for d, name in todo[:limit]:
        text = _fetch_cache_text(d.source_url)         # a page this machine already holds
        checked += 1
        if text is None:
            resp = portal.portal_get(client, d.source_url, log)
            if resp is None:
                continue
            R._seed(d.source_url, resp, log)
        try:
            ok = carries_instrument_text(resp.text) if text is None else _is_structured(text)
        except Exception as exc:                       # noqa: BLE001 -- one bad page is not fatal
            log(f"[cn_portal] issuance notice unreadable ({type(exc).__name__}): {d.title[:60]}")
            continue
        if ok:
            d.law_name = name
            kept += 1
    if todo:
        log(f"[cn_portal] notices of issuance: {len(todo)} found, {checked} opened, {kept} carry "
            f"the instrument's text and are kept under its own name"
            + (f", {len(todo) - checked} not opened (limit {limit})" if len(todo) > checked else ""))
    return kept


def _relevance(section: str, title: str, indicators: list) -> float:
    """How much of the discovery budget this row deserves. See the module docstring's
    "RELEVANCE SCORING" section for the reasoning; this is the mechanics.

    `discovery._score` is imported locally, matching the convention `adapter_timor.py` already
    uses: `discovery.py` imports sibling adapters INSIDE its dispatch function rather than at its
    own module top, to avoid a circular import.
    """
    base = _SECTION_WEIGHT.get(section, 0.35)
    from ..rdtii.query_terms_i18n import is_wide, native_terms
    from ..rdtii.topic_split import part_of_pillar
    terms = _ZH_TERMS
    if is_wide(indicators):                    # another pillar: its own words, not those of 6 and 7
        terms = {t for i in indicators for t in native_terms(i.indicator_id, "CN")}
    elif part_of_pillar(indicators):           # one indicator: its own words, not its neighbours'
        terms = {t for i in indicators for t in NATIVE_QUERY_TERMS["zh"].get(i.indicator_id, ())}
    hits = sum(1 for t in terms if t in title)
    topic_zh = min(1.0, hits / 2.0)
    topic_title = portal.title_relevance(title, indicators, economy="CN")
    return round(min(0.99, max(0.05, base + 0.35 * topic_zh + 0.25 * topic_title)), 4)


def _search_url(term: str, page: int = 1) -> str:
    """Build a `sort=0` (relevance) search URL. See the module docstring's "FULL-TEXT SEARCH"
    section for why relevance and not the form's own default `sort=1` (date)."""
    params = {
        "templetid": _SEARCH_TEMPLATE_ID, "pubtype": "S", "pubpath": "portal",
        "page": str(page), "webappcode": _SEARCH_WEBAPPCODE, "huopro": term,
        "mustpro": "", "notpro": "", "inpro": "", "startDate": "", "endDate": "",
        "sort": "0", "searchfield": "", "searchdir": _SEARCH_DIR,
    }
    # Spaces as %20, not "+". The endpoint (behind its WAF) never answers a "+"-encoded query:
    # measured 2026-09-27, "服务器 设在境内" timed out on every try with "+" and returned 20 KB in
    # 1.7 s with "%20" — so every multi-word term in this list had silently searched nothing.
    return _SEARCH_ENDPOINT + "?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


def _search_terms(query: str, src: dict, indicators: list) -> list[per_indicator.Term]:
    """Terms for the search pass: the shared picker (`per_indicator.pick_terms`).

    Per indicator when `src` carries `queries_by_indicator:` and the switch is on — no cap.
    Otherwise the legacy pillar list, capped at `_SEARCH_MAX_TERMS` (6), with the first native
    Chinese phrase per indicator as the last resort — exactly what this function did before
    2026-12-19, so the ablation (switch off) reproduces it.
    """
    return per_indicator.pick_terms(src, indicators, query, legacy_total_cap=_SEARCH_MAX_TERMS,
                                    native_lang="zh")


def _screen_terms(src: dict, indicators: list) -> list:
    """The run's vocabulary for reading a page: this source's phrases and the Chinese terms of
    each indicator. A phrase written with spaces is several words that must stand near each other
    ("网络日志 留存"), as it is for the site's own search."""
    from .adapter_regulator_listing import IndTerm, indicator_terms
    return [IndTerm(t.indicator, " AND ".join(t.text.split()) if _HAN.search(t.text) else t.text)
            for t in indicator_terms({**src, "language": "zh"}, indicators, economy="CN")]


def _screen_full_text(client, docs: list[DiscoveredDoc], src: dict, indicators: list,
                      log: Log) -> None:
    """Re-score, in place, the instruments this lane found by what their TEXT says.

    A title is a weak signal here: on 2026-12-22 one title score, 0.68, was shared by 32 of the 70
    instruments found for pillar 7, and the cut at 22 fell inside that tie, so which measures were
    read was an accident of list order. The pages are plain HTML on the same host and there are
    under a hundred of them, so each is read once (and kept: `regulator_listing`'s screen cache,
    `fetch.seed_cache`). Titles that name no instrument (news, Q&A) are left alone."""
    from . import adapter_regulator_listing as R
    from .adapter_cn_gazette import _fetch_cache_text
    limit = per_indicator.share(int(src.get("max_screen") or 0), src, 20)
    if not (settings.discovery_cn_full_text_screen and limit):
        return
    host = urllib.parse.urlsplit(src.get("base_url") or _CAC_BASE).netloc
    rows = [d for d in docs if urllib.parse.urlsplit(d.source_url).netloc == host
            and instrument.classify(d.law_name or d.title) is instrument.Status.SCOREABLE]
    rows.sort(key=lambda d: (-d.relevance_score, d.source_url))
    terms = _screen_terms(src, indicators)
    key, cache = R.terms_key(terms), R._load()
    pacer = R._Pacer(float(src.get("min_interval_s") or 1.0))
    run_inds = [i.indicator_id for i in indicators]
    results, read, lost, in_a_row = [], 0, 0, 0
    for d in rows[:limit]:
        rec = cache.get(d.source_url)
        if not (rec and rec.get("v") == R.SCREEN_VERSION and rec.get("terms") == key):
            text = _fetch_cache_text(d.source_url)     # a page this machine already holds
            if text is None:
                if in_a_row >= R.MAX_REFUSALS:
                    lost += 1                          # the site refuses: it is not asked again
                    continue
                resp = pacer.get(client, d.source_url, log, tries=2)
                if resp is None:
                    lost, in_a_row = lost + 1, in_a_row + 1
                    continue
                in_a_row = 0
                R._seed(d.source_url, resp, log)
                text = R._html_text(resp.text)
            rec = {"v": R.SCREEN_VERSION, "terms": key, "mode": "text",
                   "ind": R.screen_text(text, terms)}
            cache[d.source_url] = rec
            read += 1
        results.append((R.Row(url=d.source_url, title=d.title), rec["ind"], "text",
                        d.relevance_score))
    if read:
        R._save(cache)
    by_url = {r.url: (score, mine) for score, r, mine, _ in R.rank_screened(results, run_inds)}
    asked = {r.url for r, *_ in results}
    for d in rows:
        if d.source_url not in asked:
            continue                                   # not read: it keeps what its title earned
        score, mine = by_url.get(d.source_url, (0.40, {}))
        d.relevance_score = round(min(0.99, 0.35 * d.relevance_score + 0.65 * score), 4)
        for ind, ts in mine.items():
            for t in ts:
                per_indicator.attribute(d, per_indicator.Term(t, (ind,)))
    log(f"[cn_portal] full text: {len(asked)} instrument page(s) read ({read} now), "
        f"{len(by_url)} match an indicator"
        + (f", {lost} not received" if lost else "")
        + (f", {len(rows) - limit} beyond the limit of {limit}" if len(rows) > limit else ""))


def _search_pass(terms: list, portal_name: str, economy: Economy, seen: dict,
                  indicators: list, log: Log, pages: int = 1) -> list[DiscoveredDoc]:
    """Full-text search via `search.cac.gov.cn`, cleared through the Scrapling browser lane.

    See the module docstring's "FULL-TEXT SEARCH" section: plain httpx/curl cannot reliably
    reach this host (TLS handshake failures, and a Jiasule anti-bot 403 on the query path when
    it does connect); `scrapling_fetch.fetch` is what got through in live testing. Robots is
    checked explicitly here (via `robots.allowed`, not `portal.portal_get`) because this fetch
    does not go through `portal.portal_get`'s httpx client at all — Scrapling is a different
    transport, so the one place robots gets enforced for this host has to be this function.
    Never raises: a missing Scrapling install, a robots refusal, or a dead term each log why and
    the pass continues (or returns empty) rather than taking the whole call down with it.
    """
    if not terms:
        return []
    if not scrapling_fetch.available():
        log("[cn_portal] search pass skipped -- Scrapling not installed")
        portal.list_lost(_SEARCH_ENDPOINT)
        return []
    ok, why = robots.allowed(_SEARCH_ENDPOINT)
    if not ok:
        log(f"[cn_portal] search pass skipped -- robots: {why}")
        portal.robots_refused(_SEARCH_ENDPOINT, why, whole_list=True)
        return []

    out: list[DiscoveredDoc] = []
    for i, term in enumerate(terms):
        if not isinstance(term, per_indicator.Term):
            term = per_indicator.Term(str(term))
        rows, dead = [], False
        for page in range(1, pages + 1):
            url = _search_url(term.text, page)
            res = scrapling_fetch.fetch(url, timeout=45, browser=True, log=log)
            if res is not None and portal.looks_like_a_challenge(
                    res.body.decode("utf-8", "ignore")):
                log("[cn_portal] search pass: BOT CHALLENGE instead of the result page")
                res = None
            portal.count(url, res is None)
            if res is None:
                dead = page == 1
                log(f"[cn_portal] search pass: term {i + 1}/{len(terms)} -> no response"
                    + (f" (page {page})" if page > 1 else ""))
                break
            try:
                got = _article_links(res.body.decode("utf-8", errors="replace"), url)
            except Exception as exc:                  # noqa: BLE001 -- one dead term is not fatal
                log(f"[cn_portal] search pass: term {i + 1}/{len(terms)} parse failed: "
                    f"{type(exc).__name__}: {exc}")
                break
            known = {u for u, _ in rows}
            new = [r for r in got if r[0] not in known]
            rows += new
            if not new:
                break
        if dead:
            continue
        added = 0
        for link_url, title in rows:
            score = _relevance("search", title, indicators)
            doc = portal.make_doc(economy, link_url, title, portal_name, score=score)
            prev = seen.get(doc.doc_id)
            if prev is not None:
                per_indicator.attribute(prev, term)
                continue
            per_indicator.attribute(doc, term)
            seen[doc.doc_id] = doc
            out.append(doc)
            added += 1
        log(f"[cn_portal] search pass: term {i + 1}/{len(terms)} -> {added} new "
            f"({len(rows)} parsed)")
        per_indicator.log_term_yield(log, "cn_portal", i + 1, len(terms), term, len(rows), added)
    return out


def search_cn_portals(client, src: dict, query: str, economy: Economy, indicators: list,
                       log: Log) -> list[DiscoveredDoc]:
    """Adapter entry point, matching the `PortalEnumerator` signature `discovery` dispatches on.

    Two passes. First, the front page + `_SECTIONS` + the gov.cn aggregator, all read through
    `portal.portal_get` (plain httpx; these pages are not WAF-gated). Second, a full-text search
    pass over `_search_terms(query, src, indicators)` via `search.cac.gov.cn`, WHICH IS WAF-gated
    — see `_search_pass` and the module docstring's "FULL-TEXT SEARCH" section for why this
    needs the Scrapling browser lane rather than `portal.portal_get`, and why an earlier version
    of this function's docstring claiming no search endpoint existed was wrong. `indicators` is
    used by both passes, via `_relevance`.

    Reads its two base URLs from `src` (`base_url` for cac.gov.cn, `gov_base` for the gov.cn
    aggregator) so `data/sources.yaml` can hold them, falling back to the measured `_CAC_BASE` /
    `_GOV_BASE` when `src` does not carry them (e.g. a direct call, or the unit test's
    `src={"name": ...}`). Pass `gov_base=""` in `src` to skip the aggregator page entirely.
    """
    portal_name = src.get("name", "Cyberspace Administration of China")
    cac_base = src.get("base_url") or _CAC_BASE
    gov_base = src.get("gov_base", _GOV_BASE)

    pages: list[tuple[str, str]] = [(cac_base, "front")]
    pages.extend(_SECTIONS)
    if gov_base:
        pages.append((gov_base, "gov_aggregator"))

    out: list[DiscoveredDoc] = []
    seen: dict[str, DiscoveredDoc] = {}
    for url, label in pages:
        resp = portal.portal_get(client, url, log)
        if resp is None:
            log(f"[cn_portal] no response for {label} ({url[:70]})")
            continue
        try:
            rows = _article_links(resp.text, url)
        except Exception as exc:                      # noqa: BLE001 -- one dead page is not fatal
            log(f"[cn_portal] could not parse {label} ({url[:70]}): {type(exc).__name__}: {exc}")
            rows = []
        added = 0
        for link_url, title in rows:
            score = _relevance(label, title, indicators)
            doc = portal.make_doc(economy, link_url, title, portal_name, score=score)
            if doc.doc_id in seen:
                continue
            seen[doc.doc_id] = doc
            out.append(doc)
            added += 1
        log(f"[cn_portal] {label}: {url[:70]} -> {added} new ({len(rows)} parsed)")

    terms = _search_terms(query, src, indicators)
    if terms:
        pages = int(src.get("search_pages") or 1) if per_indicator.active_for(src) else 1
        out.extend(_search_pass(terms, portal_name, economy, seen, indicators, log, pages))
    else:
        log("[cn_portal] search pass: no query terms available")

    _resolve_issuance_notices(client, out, src, log)
    _screen_full_text(client, out, src, indicators, log)
    return out


# enumerates_portal=True — RE-EXAMINED 2026-12-19 when the 6-term cap went away, and still
# correct, for a different reason than the one first recorded. The flag means "call me once
# per SOURCE; I consume the whole term list myself". Both halves of this adapter do that: the
# front/section/aggregator walk ignores `query` by construction, and the search pass runs the
# ENTIRE list `per_indicator.pick_terms` returns for this source — every indicator's terms,
# uncapped — so `query` only matters as a fallback when the source configures no terms. (The
# 2026-09-07 justification, "the 6-term cap is exhausted before `query` is appended", no longer
# holds with the switch on; it still holds with it off.) Registering it per term instead would
# re-run the httpx walk AND the whole WAF-gated search list once per term: with ~30 terms per
# pillar that is ~900 search.cac.gov.cn crossings for one pillar. Attribution does not need
# per-term dispatch either — the search pass records each term on the documents it finds.
# See `tests/test_portal_enumeration_dispatch.py`.
portal.register("cn_portal", search_cn_portals, enumerates_portal=True)
