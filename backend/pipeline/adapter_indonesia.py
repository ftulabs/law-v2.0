"""Indonesia — browser-first, because httpx is refused everywhere.

MEASURED 2026-09-07/08: `peraturan.bpk.go.id` (JDIH BPK — the national legal database run
by Indonesia's Supreme Audit Board) answers plain httpx with **HTTP 403 at the root, at
`/Search` and at `/sitemap.xml`**. `data/sources.yaml` has recorded this since 21 August; the
Scrapling browser lane (curl_cffi TLS-impersonation, no headless browser needed) gets **HTTP
200** on the same URL. So `search_id_bpk` calls `scrapling_fetch` FIRST — it never tries httpx
at all — because three wasted 403s per request is a real cost multiplied across a whole crawl,
not a fallback worth paying for on every call.

ROBOTS.TXT — read in full before this module was written, because it is the licence this lane
runs on, not a formality to clear:

    # As a condition of accessing this website, you agree to abide by the following
    # content signals:
    ...
    User-agent: *
    Content-Signal: search=yes,ai-train=no,use=reference
    Allow: /

    User-agent: Amazonbot
    Disallow: /
    User-agent: Applebot-Extended
    Disallow: /
    User-agent: Bytespider
    Disallow: /
    User-agent: CCBot
    Disallow: /
    User-agent: ClaudeBot
    Disallow: /
    User-agent: CloudflareBrowserRenderingCrawler
    Disallow: /
    User-agent: Google-Extended
    Disallow: /
    User-agent: GPTBot
    Disallow: /
    User-agent: meta-externalagent
    Disallow: /

    User-agent: *
    Disallow: /Admin/
    Disallow: /Identity/
    Disallow: /Account/
    Disallow: /Manage/

Nine NAMED agents are disallowed outright (ClaudeBot, GPTBot, CCBot, Bytespider, Amazonbot,
Applebot-Extended, Google-Extended, meta-externalagent, CloudflareBrowserRenderingCrawler).
The wildcard group `*` is granted `Allow: /` with `Content-Signal: search=yes, ai-train=no,
use=reference`.

CORRECTED (fix round 1, 2026-09-08): an earlier version of this paragraph said VeriTrade
"fetches as `VeriTrade-Research/0.2` ... and falls in the wildcard group" -- true of the
robots DECISION but not of the actual HTTP request this adapter ever makes, and stating it
that way here, ahead of the "SCRAPLING'S USER AGENT" section below that gets it right, let a
reader stop at the first, wrong claim. What is actually true, stated once and precisely:
`robots.allowed()` is asked, and answers, FOR `settings.crawl_user_agent`
(`VeriTrade-Research/0.2`) -- that identity is what the compliance decision below is computed
against, and it does fall in the wildcard group by product-token matching, none of the nine
named agents included. But `search_id_bpk` never sends an HTTP request with that string in a
`User-Agent` header, because it never calls httpx at all (see above) -- every fetch goes
through `scrapling_fetch`, whose impersonating fetcher sends its OWN randomised
Chrome/Brave-shaped fingerprint instead (measured live 2026-09-08, verbatim in "SCRAPLING'S
USER AGENT" below). That fetcher UA is not `VeriTrade-Research/0.2` and -- the fact that
actually matters for compliance -- it is also not any of the nine named agents, so it still
lands in the same permissive wildcard group under its own steam. The two UAs happen to agree
on the outcome here; they are not the same string, and this module does not pretend they are.
That group's own signals are exactly what this pipeline does: it references and cites every
provision back to its source URL (`use=reference`, `search=yes`) and it trains no model on the
text (`ai-train=no`). Both rules that follow are NOT optional and nothing in this module works
around them:
  1. Never fetch this host with an agent identifying as one of the nine named crawlers.
  2. Never use text fetched from this host to train a model.

`robots.allowed()` was called against our OWN configured user agent (not a substitute one to
get a friendlier answer) and returned **True, with no restricting reason**, for both the site
root and a `/Search?keywords=...` URL — measured live 2026-09-08. That is the compliance
answer this module is built on. Had it come back False the correct move would have been to
report BLOCKED and stop, per this phase's own rule — it did not.

SCRAPLING'S USER AGENT — checked, not assumed, because sending one of the nine named agents by
accident would be exactly the refusal this docstring says to honour. `scrapling.fetchers.
Fetcher.get(..., stealthy_headers=True)` calls `generate_headers()`, which fabricates a
randomised REAL-BROWSER fingerprint (measured live 2026-09-08: `Mozilla/5.0 (Macintosh; Intel
Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36`, with
matching `sec-ch-ua` Client Hints). That is a generic Chrome/Brave-shaped string — not
`VeriTrade-Research/0.2`, and not any of the nine named agents either. It falls in the SAME
wildcard robots group ours does (no product token in it names it specifically), so the fetch
this module makes is still governed by `Allow: /` either way; it does not, however, identify
itself as VeriTrade the way `portal.headers()` does for the httpx-based adapters, which is a
real gap recorded here rather than glossed over — see "WHAT THIS ADAPTER DOES NOT COVER" below.

ENCODING — checked, not assumed (Timor-Leste's `<meta charset>` vs httpx mismatch, in
`adapter_timor.py::_decode`, is the reason to check rather than trust a single title). The
saved fixture declares `charset=utf-8` in its `<meta http-equiv="Content-Type">` tag (the only
charset mentioned anywhere in the document, checked with a regex over the raw bytes) and
decodes cleanly under strict UTF-8 with no replacement characters — verified live 2026-09-08
against the raw response bytes, not the already-decoded text. Indonesian is Latin-script but
titles carry real diacritics-adjacent punctuation (e.g. the "&" in "Ajudan, Polisi ... &
Asisten Pribadi") that a wrong decode would corrupt, so this was checked rather than assumed
merely because the script looks ASCII-safe. No `_decode`-style override is needed here.

RESULT ROW SHAPE — measured against a real search fixture (`?keywords=data+pribadi`, saved
2026-09-08, "Menemukan 46.709 peraturan"): each result is a `div.card` holding TWO pieces of
text that both matter for the citation — a sibling div (class `fw-semibold`) carrying the
instrument's TYPE and NUMBER ("Undang-undang (UU) Nomor 27 Tahun 2022"), and the `<a
href="/Details/<id>/<slug>">` itself carrying the instrument's NAME ("Pelindungan Data
Pribadi"). Neither alone is a citation a reviewer could act on — the anchor text alone drops
the instrument number, and the number alone drops the subject. `_result_rows` joins both into
one title. It also has to avoid a real trap: a `div.card` for one result can carry a NESTED
"Status Peraturan" block ("Dicabut dengan" / revoked-by) linking to a DIFFERENT `/Details/<id>`
regulation — a related-document cross-reference, not a second search result. Taking `select_one`
(the FIRST `/Details/` anchor in DOM order, which measured live is always the title anchor,
appearing before any status/related block) rather than every `/Details/` anchor in the card is
what keeps that cross-reference out — proven against the fixture: 11 raw `/Details/` hrefs on
the page, 10 real result rows, the 11th is exactly that nested "Dicabut dengan" link inside the
Bank Indonesia PBI 7/6/PBI/2005 card.

PAGINATION — `/Search?keywords=<term>&p=<N>` is a real, plain query-string page parameter
(verified against the fixture's own "Next"/page-number links), so multi-page IS possible. This
adapter reads PAGE 1 ONLY per query term, a bounded choice matching `adapter_china.py`'s
"BOUNDED, NOT EXHAUSTIVE" precedent, not a discovered ceiling: with `discovery_max_docs=22` and
several query terms already run per pillar, page 1 of each term already supplies more rows than
the trim keeps, and each additional page is another Scrapling round trip against a host this
project has already measured as httpx-hostile. A future pass wanting deeper recall on a single
term should walk `p=2, 3, ...` explicitly rather than assume this module already does.
CONFIRMED, not assumed (fix round 1, 2026-09-08): `p=2` on a live term ("pusat data") returned
10 MORE rows, none repeating page 1 -- so this is a real, present ceiling this choice accepts,
not a page 2 that would have come back empty anyway. SUPERSEDED 2026-12-19 on a per-indicator
run: `search_depth:` walks the leading topic terms past page 1, and `type_passes:` re-runs them
under the search form's own `jenis` (instrument-type) filter — see "DEPTH" in `search_id_bpk`.
A legacy run (DISCOVERY_PER_INDICATOR=false) still reads page 1 only. See `task-7-report.md` for the multi-term
live count this produces (order of magnitude below the enumerate-the-whole-gazette lanes --
Timor-Leste, Laos, Thailand, Singapore -- and closer to `adapter_china.py`'s own search-pass
count, because both are top-K-per-query search endpoints, not catalogue walks).

WHAT THIS ADAPTER DOES NOT COVER, recorded rather than hidden:
  * Only `peraturan.bpk.go.id`'s own `/Search` endpoint. `jdihn.go.id` (JDIH Nasional, the
    other Indonesian entry in `data/sources.yaml`) did not resolve at all when last probed
    (2026-08-21) and is not attempted here.
  * Search results beyond page 1 of each query term (see PAGINATION above).
  * The `/Details/<id>` landing page is an ABSTRACT, not the statute text; the linked
    `/Download/<id>/....pdf` is the real instrument. Resolving that hop is `fetch.py`'s job —
    `fetch._BODY_ROUTES` already has a `peraturan.bpk.go.id` rule that reads the `/Details/`
    page's own body for its `/Download/....pdf` link (see that module, and its docstring's own
    note that nine of these abstract pages were once the WHOLE Indonesian corpus until this was
    fixed). This adapter deliberately does NOT re-implement that hop.
  * Regional/local instruments (Perda/Perbup/Perwali — provincial or municipal regulations)
    are not filtered OUT of results, only scored low relative to national instruments (see
    `_TYPE_WEIGHT`) — a genuinely relevant regional rule is not silently dropped, merely
    ranked below a national one when both are present.
  * The fetch itself does not self-identify as VeriTrade (see "SCRAPLING'S USER AGENT" above)
    — the robots DECISION is computed for `settings.crawl_user_agent`, but the HTTP request is
    made by Scrapling's impersonating fetcher under its own randomised browser fingerprint.
    Both land in the same permissive wildcard group, but they are not the same identity, and
    whether this project should change that is a decision above this module's scope.
"""
from __future__ import annotations

import re
import time
import urllib.parse
from typing import Callable

from bs4 import BeautifulSoup

from ..config import settings
from ..schemas import DiscoveredDoc, Economy
from . import per_indicator, portal, robots, scrapling_fetch

Log = Callable[[str], None]

#: Verified live 2026-09-08 (see module docstring). `search_id_bpk` reads `base_url` from
#: `src` first so `data/sources.yaml` stays the source of truth, falling back to this measured
#: default so a direct call (no `sources.yaml` row) and the unit tests both work unmodified.
_BASE = "https://peraturan.bpk.go.id"

#: Bounded, not exhaustive -- see module docstring's PAGINATION note. Mirrors
#: `adapter_china.py`'s `_SEARCH_MAX_TERMS` precedent for the same reason: each Scrapling round
#: trip is a real cost, and an adapter call already runs one per query term.
_SEARCH_MAX_TERMS = 6

#: Indonesia's own statutory hierarchy (Law 12/2011 on the Formation of Legislation: UU/Perpu
#: above PP, PP above Perpres, Perpres above ministerial and other national regulator
#: instruments, all of those above regional Perda/Perbup/Perwali). This is the FIRST signal
#: `_relevance` combines -- a national Act is far likelier to be an RDTII answer-key law than a
#: municipal staffing regulation, and the fixture's own "Ajudan, Polisi Pengamanan ... Staf
#: Pribadi Wali Kota" rows (Perbup/Perwali, matched only because "pribadi" is a substring of
#: "data pribadi") are the measured example of exactly that noise. Matched case-insensitively
#: against the combined type+title string; order matters, first match wins.
_TYPE_WEIGHT: tuple[tuple[str, float], ...] = (
    ("undang-undang", 0.95),
    ("perpu", 0.90),
    ("peraturan pemerintah", 0.85),
    ("peraturan presiden", 0.80),
    ("peraturan menteri", 0.65),
    # a national agency's regulation (BSSN, BPOM …) sits with ministerial regulations; at the
    # 0.35 default the BSSN cyber regulations lost the budget to state-enterprise PPs (2026-09-26)
    ("peraturan badan", 0.60),
    ("peraturan bank indonesia", 0.55),
    ("peraturan ojk", 0.55),
    ("keputusan presiden", 0.45),
    ("peraturan daerah", 0.15),
    ("peraturan bupati", 0.15),
    ("peraturan walikota", 0.15),
    ("peraturan gubernur", 0.20),
)
_DEFAULT_TYPE_WEIGHT = 0.35

#: `/Details/<id>/<slug>` only -- the abstract landing page `fetch._BODY_ROUTES` resolves to
#: its PDF (see module docstring). Anything else on this host (search filter chrome, modal
#: `#abstrak-<id>` anchors, etc.) is not a document.
_DETAILS_RE = re.compile(r"/Details/\d+")


def _result_rows(html: str, base_url: str) -> list[tuple[str, str]]:
    """Every (absolute /Details/ url, title) pair a JDIH BPK search-result page lists.

    Pure and network-free so the test suite can drive it against the saved fixture. One row
    per `div.card` that carries a `/Details/` anchor; the FIRST such anchor in the card (see
    module docstring's "RESULT ROW SHAPE" section for why first, not every, matters -- a card
    can carry a second, unrelated `/Details/` link in a nested "Status Peraturan" block). Title
    joins the instrument's type+number (sibling `div.fw-semibold`, e.g. "Undang-undang (UU)
    Nomor 27 Tahun 2022") with its name (the anchor text, e.g. "Pelindungan Data Pribadi") --
    neither alone is a usable citation. Deduplicates by the resolved absolute URL.
    """
    soup = BeautifulSoup(html, "html.parser")
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for card in soup.select("div.card"):
        a = card.select_one('a[href*="/Details/"]')
        if a is None:
            continue
        href = a.get("href") or ""
        if not _DETAILS_RE.search(href):
            continue
        absolute = urllib.parse.urljoin(base_url, href)
        if not absolute.startswith(("http://", "https://")):
            continue
        if absolute in seen:
            continue
        type_div = card.select_one("div.fw-semibold")
        type_number = " ".join(type_div.get_text(" ", strip=True).split()) if type_div else ""
        # By 2026-09-26 the card had moved the type+number INTO a first anchor and put the name
        # ("Dokumen Perusahaan") in a second anchor to the same page. Taking the first anchor
        # gave "UU No. 8 Tahun 1997 — UU No. 8 Tahun 1997": no subject in any title, every
        # search-term match 0, and the trim to the discovery budget kept Foreign Ministry
        # regulations over UU 8/1997 and Kominfo 20/2016. Same href only, so the nested
        # "Dicabut dengan" link to a different regulation still cannot become the name.
        texts = [" ".join(x.get_text(" ", strip=True).split())
                 for x in card.find_all("a", href=href)]
        name = next((t for t in texts if t and t != type_number), texts[0] if texts else "")
        title = f"{type_number} — {name}" if type_number else name
        seen.add(absolute)
        out.append((absolute, title))
    return out


def _relevance(title: str, terms: list[str], indicators: list,
               type_weights: tuple[tuple[str, float], ...] | None = None) -> float:
    """How much of the discovery budget this row deserves. See the module docstring's `_TYPE_
    WEIGHT` note for the statutory-hierarchy signal; combined with two more so a national Act
    that also happens to contain a search term outranks a plain hierarchy match, and a hit on
    an actual RDTII indicator phrase (rare in Indonesian, but not impossible for e.g. an
    English-titled sectoral circular) adds a little more on top.

    `type_weights` replaces `_TYPE_WEIGHT` (see `_type_weights`: the source's `type_weights:`,
    used only on a per-indicator run with `settings.discovery_type_weights` on).

    `discovery._score` is imported locally, matching the convention `adapter_china.py` and
    `adapter_timor.py` already use: `discovery.py` imports sibling adapters INSIDE its dispatch
    function rather than at its own module top, to avoid a circular import.
    """
    # "perlindungan" is the pre-2022 spelling of "pelindungan": Kominfo 20/2016, "Perlindungan
    # Data Pribadi dalam Sistem Elektronik", never matched the term "pelindungan data pribadi".
    low = title.lower().replace("perlindungan", "pelindungan")
    type_weight = _DEFAULT_TYPE_WEIGHT
    # The configured table is matched against the TYPE half of the title only ("Peraturan
    # Pemerintah (PP) Nomor 46 Tahun 2014" of "… — Sistem Informasi Kesehatan"): the legacy
    # table read the whole string, so a regulation whose SUBJECT names a law ("Pelaksanaan
    # Undang-Undang Nomor …") took the statute's weight.
    hay = low.split(" — ")[0] if type_weights else low
    for needle, weight in (type_weights or _TYPE_WEIGHT):
        if needle in hay:
            type_weight = weight
            break
    term_hits = sum(1 for t in terms if t and t.lower().replace("perlindungan", "pelindungan") in low)
    term_fit = min(1.0, term_hits / 2.0) if terms else 0.0
    topic_en = portal.title_relevance(title, indicators, economy="ID")
    return round(min(0.99, max(0.05, 0.55 * type_weight + 0.30 * term_fit + 0.15 * topic_en)), 4)


def _search_url(base: str, term: str, page: int = 1, jenis: tuple = ()) -> str:
    """`/Search?keywords=<term>[&jenis=<id>…][&p=<N>]`. `urlencode` matches the `+`-for-space
    form measured live off the portal's own search box (`?keywords=data+pribadi`).

    Page 1 with no type filter is exactly the URL this function always built (the legacy run's
    URL, and the in-process/disk caches' key). `jenis` is the search form's own multi-select
    instrument-type filter and `p` its own page parameter — both read off the live form and its
    pager links (2026-12-19; see "DEPTH" in `search_id_bpk`), repeated `jenis=` as a browser
    sends a multi-select."""
    params: list[tuple[str, str]] = [("keywords", term)]
    params += [("jenis", str(j)) for j in jenis]
    if page > 1:
        params.append(("p", str(page)))
    return base.rstrip("/") + "/Search?" + urllib.parse.urlencode(params)


#: A full result page. Measured on every saved page: ten rows, the pager below them.
_FULL_PAGE = 10


def _depth_config(src: dict) -> tuple[int, int]:
    """(pages per term, deepest term rank paginated) for this run; (1, 0) = page 1 only.

    Active only where per-indicator discovery is (`per_indicator.active_for`) AND
    `settings.discovery_search_depth` is on, so the switch-off run is the legacy run."""
    cfg = src.get("search_depth") or {}
    if not (per_indicator.active_for(src) and settings.discovery_search_depth and cfg):
        return 1, 0
    return max(1, int(cfg.get("pages") or 1)), int(cfg.get("max_rank") or 0)


def _type_passes(src: dict) -> tuple[list[dict], int, int]:
    """(groups, deepest term rank re-run, pages) of the source's `type_passes:`; no groups when
    inactive (same gating as `_depth_config`, own switch `discovery_type_passes`)."""
    cfg = src.get("type_passes") or {}
    if not (per_indicator.active_for(src) and settings.discovery_type_passes and cfg):
        return [], 0, 1
    groups = [g for g in (cfg.get("groups") or []) if g.get("jenis")]
    return groups, int(cfg.get("max_rank") or 1), max(1, int(cfg.get("pages") or 1))


def _type_weights(src: dict) -> tuple[tuple[str, float], ...] | None:
    """The source's `type_weights:` (ordered needle -> weight, first match wins), or None for
    the built-in `_TYPE_WEIGHT`. Same gating, own switch `discovery_type_weights`."""
    cfg = src.get("type_weights")
    if not (per_indicator.active_for(src) and settings.discovery_type_weights and cfg):
        return None
    if isinstance(cfg, dict):
        cfg = list(cfg.items())
    out = []
    for item in cfg:
        needle, weight = (item if isinstance(item, (list, tuple))
                          else next(iter(item.items())))
        out.append((str(needle).lower(), float(weight)))
    return tuple(out) or None


_ISSUER_STRIP = re.compile(r"\s*(?:\(|nomor\b|no\.).*$")


def _issuer_key(title: str) -> str:
    """The instrument type + issuer of a row ("peraturan badan siber dan sandi negara",
    "undang-undang"), from the TYPE half of the title with the number and abbreviation cut."""
    head = (title or "").split(" — ")[0].lower()
    return _ISSUER_STRIP.sub("", head).strip()


def _subject_key(title: str) -> tuple[str, str]:
    """(type + issuer, subject): two rows that share it are one rule and its re-issue."""
    return _issuer_key(title), " ".join(title.partition(" — ")[2].lower().split())


def _year(title: str) -> int:
    ys = re.findall(r"\b((?:19|20)\d{2})\b", title.partition(" — ")[0])
    return int(ys[-1]) if ys else 0


#: "Perubahan (Kedua) atas <instrument> Nomor N Tahun Y …"
_AMENDS = re.compile(r"^Perubahan\s+(?:\w+\s+)?atas\s+(.*)$", re.I)
_NUMBER = re.compile(r"\b(?:nomor|no\.?)\s*(\S+)\s+tahun\s+(\d{4})", re.I)


def _number_key(name: str) -> tuple:
    """(type and issuer, number, year) of the first instrument a title names."""
    m = _NUMBER.search(name or "")
    return (_issuer_key(name[:m.start()] + "nomor"), m.group(1).lower(), m.group(2)) if m else ()


def _rerank(docs: list[DiscoveredDoc], cfg: dict,
            best_pos: dict[str, int] | None = None) -> None:
    """Title-free corrections to the title score, in place (`ranking:` on the source; part of
    the `discovery_type_weights` switch, like the weights it corrects). Each is off at 0:

      POSITION   the PORTAL's own order: a row BPK lists first for a term (with or without a
                 type filter) gets + `position_bonus`, falling linearly to 0 at position
                 `position_span`. Our score reads only the title; BPK's ranking also reads
                 the abstract, and on a type-filtered topic search its first row is usually
                 the principal instrument (jenis=80 "teknologi informasi" -> OJK's IT rule for
                 commercial banks; jenis=78 "sistem pembayaran" -> BI's payment-system rule).
      AGREEMENT  a row that several DISTINCT terms found is more central to the run than a row
                 one term found: + `agreement_bonus` per extra term, at most `agreement_cap`.
      ISSUER     one agency's administrative rules can fill a small budget on their own —
                 measured 2026-12-19, pillar 7 at budget 22: seventeen rules of the cyber agency
                 (training, competence dictionaries, staff awards), every title carrying
                 "siber", above PP 71/2019. Past an issuer's first `issuer_free` rows, each
                 further row loses `issuer_decay` more than the one before it. `issuer_exempt`
                 names the types no agency issues (statutes, government regulations): each is on
                 a subject of its own, and the penalty cut an Act that had been found.
      HOUSEKEEPING  a rule about an agency's own staff (training, competences, allowances, code
                 of ethics: the source's `housekeeping:` words, read in the SUBJECT) binds nobody
                 outside it: - `housekeeping_penalty`.
      AMENDMENT  `amendment_follows`: "Amendment to Regulation 5 of 2020" names the regulation by
                 its number, not its subject, and scored as if about nothing; where that
                 regulation is among the rows, the amendment ranks just behind it.
      REISSUED   of rows with one type, issuer and subject, every one but the newest
                 - `reissued_penalty`: a rule issued anew under its old name replaces the old one.
    """
    bonus = float(cfg.get("agreement_bonus") or 0)
    cap = float(cfg.get("agreement_cap") or 0)
    free = int(cfg.get("issuer_free") or 0)
    decay = float(cfg.get("issuer_decay") or 0)
    exempt = set(cfg.get("issuer_exempt") or ())
    pbonus = float(cfg.get("position_bonus") or 0)
    span = max(1, int(cfg.get("position_span") or 10))
    if pbonus and best_pos:
        for d in docs:
            p = best_pos.get(d.doc_id)
            if p is not None and p < span:
                d.relevance_score = round(min(0.99, d.relevance_score
                                              + pbonus * (1 - p / span)), 4)
    if bonus:
        for d in docs:
            extra = max(0, len(d.found_by_terms) - 1)
            d.relevance_score = round(min(0.99, d.relevance_score + min(cap, bonus * extra)), 4)
    within = float(cfg.get("housekeeping_penalty") or 0)
    if within and cfg.get("housekeeping"):
        rx = re.compile("|".join(re.escape(w) for w in cfg["housekeeping"]), re.I)
        for d in docs:
            if rx.search(d.title.partition(" — ")[2]):
                d.relevance_score = round(max(0.05, d.relevance_score - within), 4)
    old = float(cfg.get("reissued_penalty") or 0)
    if old:
        newest: dict[tuple, int] = {}
        for d in docs:
            k = _subject_key(d.title)
            newest[k] = max(newest.get(k, 0), _year(d.title))
        for d in docs:
            if 0 < _year(d.title) < newest[_subject_key(d.title)]:
                d.relevance_score = round(max(0.05, d.relevance_score - old), 4)
    if decay:
        seen: dict[str, int] = {}
        for d in sorted(docs, key=lambda d: d.relevance_score, reverse=True):
            k = _issuer_key(d.title)
            # … when its title carries a term that found it: a bare-word search also returns
            # sixty-year-old Acts that share one word with the term.
            if k in exempt and any(t.casefold() in d.title.casefold() for t in d.found_by_terms):
                continue
            n = seen.get(k, 0)
            seen[k] = n + 1
            if n >= free:
                d.relevance_score = round(max(0.05, d.relevance_score - decay * (n - free + 1)), 4)
    if cfg.get("amendment_follows"):
        base = {_number_key(d.title): d.relevance_score for d in docs}
        for d in docs:
            m = _AMENDS.search(d.title.partition(" — ")[2])
            score = base.get(_number_key(m.group(1))) if m else None
            if score is not None and score > d.relevance_score:
                d.relevance_score = round(max(d.relevance_score, score - 0.01), 4)


def _term_ranks(src: dict) -> dict[str, int]:
    """Normalised term -> its best (lowest) position in any indicator's list. A term's rank says
    what kind of term it is: rank 0-1 are the TOPIC words each list leads with (see the id_bpk
    note in sources.yaml), later ranks are obligation phrases that return few rows anyway."""
    out: dict[str, int] = {}
    for terms in ((src.get("queries_by_indicator") or {}).values()):
        for r, t in enumerate(terms or []):
            k = " ".join(str(t).split()).casefold()
            out[k] = min(out.get(k, r), r)
    return out


def _search_terms(query: str, src: dict, indicators: list) -> list[per_indicator.Term]:
    """Terms for the search pass: the shared picker (`per_indicator.pick_terms`).

    Per indicator when `src` carries `queries_by_indicator:` and the switch is on — no cap.
    Otherwise the legacy behaviour, unchanged: `queries_p6`/`queries_p7` for the pillars in
    play, each capped at `_SEARCH_MAX_TERMS` (6) and interleaved, then `query`.
    """
    return per_indicator.pick_terms(src, indicators, query, legacy_pillar_cap=_SEARCH_MAX_TERMS)


#: BPK's search ranks by loose full-text match unless the term is quoted. Measured 2026-09-26:
#: "informasi dan transaksi elektronik" returned ten PPATK financial-reporting rules and not
#: the ITE Law; the same words in quotes returned UU 11/2008, UU 19/2016 and UU 1/2024 as rows
#: 1, 2 and 4. A phrase that returns almost nothing quoted ("transfer data pribadi ke luar
#: negeri": 0 rows) is searched again unquoted.
_PHRASE_MIN_ROWS = 3


#: Seconds before a search the site did not answer is put to it ONCE more. Measured 2027-01-01:
#: BPK answered most searches of a pass and sent its check page for about one in five; the
#: searches it left out were the ones on domestic content, and nine answers went with them. The
#: check page is not worked around: the same question is asked again later, more slowly.
_ASK_AGAIN_AFTER = 60.0
#: After this many unanswered questions in a row the second round stops: the site is refusing.
_STILL_REFUSING = 2


def _fetch_rows(url: str, label: str, log: Log,
                unanswered: list | None = None) -> list[tuple[str, str]] | None:
    """`unanswered`: the caller will ask again, so a miss is noted there and not yet counted."""
    res = scrapling_fetch.fetch(url, timeout=settings.crawl_timeout_seconds, log=log)
    if res is not None and portal.looks_like_a_challenge(res.body.decode("utf-8", "ignore")):
        log(f"[id_bpk] {label} -> BOT CHALLENGE instead of the result page")
        res = None
    if res is None and unanswered is not None:
        unanswered.append(url)
    else:
        portal.count(url, res is None)
    if res is None:
        log(f"[id_bpk] {label} -> no response from the browser lane")
        return None
    try:
        return _result_rows(res.body.decode("utf-8", errors="replace"), url)
    except Exception as exc:                          # noqa: BLE001 -- one dead term is not fatal
        log(f"[id_bpk] {label} parse failed: {type(exc).__name__}: {exc}")
        return []


def _search_rows(base: str, term: str, i: int, n: int, log: Log,
                 jenis: tuple = (), pages: int = 1, unanswered: list | None = None,
                 answered: dict | None = None) -> list[tuple[str, str]] | None:
    """Result rows for one term: the quoted phrase first, the bare words if that finds little.

    `pages > 1` walks pages 2..`pages` of whichever form (quoted or bare) gave page 1, and
    stops at the first page that is not full or brings nothing new — no request is made past
    the end of a result list. `jenis` restricts every page to those instrument types.

    `unanswered` collects the URLs that got no answer; `answered` keeps the pages that did, so
    that asking again costs only the missing requests."""
    def read(url: str, what: str) -> list[tuple[str, str]] | None:
        if answered is not None and url in answered:
            return answered[url]
        got = _fetch_rows(url, what, log, unanswered)
        if got is not None and answered is not None:
            answered[url] = got
        return got

    label = f"term {i + 1}/{n}" + (f" [jenis {','.join(map(str, jenis))}]" if jenis else "")
    tries = [f'"{term}"', term] if " " in term.strip() else [term]
    rows: list[tuple[str, str]] | None = None
    used = None
    for q in tries:
        url = _search_url(base, q, jenis=jenis)
        ok, why = robots.allowed(url, settings.crawl_user_agent)
        if not ok:
            log(f"[id_bpk] robots refused {label} ({url[:80]}) -- {why}")
            portal.robots_refused(url, why)
            return None
        got = read(url, label)
        if got is None:
            continue
        if rows is None or len(got) > len(rows):
            rows, used = got, q
        if len(got) >= _PHRASE_MIN_ROWS:
            break
    if rows is None or pages <= 1 or len(rows) < _FULL_PAGE:
        return rows
    seen = {u for u, _ in rows}
    for page in range(2, pages + 1):
        url = _search_url(base, used, page=page, jenis=jenis)
        ok, why = robots.allowed(url, settings.crawl_user_agent)
        if not ok:
            log(f"[id_bpk] robots refused {label} page {page} -- {why}")
            portal.robots_refused(url, why)
            break
        got = read(url, f"{label} page {page}") or []
        new = [(u, t) for u, t in got if u not in seen]
        seen.update(u for u, _ in new)
        rows = rows + new
        if len(got) < _FULL_PAGE or not new:
            break
    return rows


def search_twice(base: str, term: str, log: Log, jenis: tuple = (),
                 again: bool = True) -> tuple[list[tuple[str, str]], bool]:
    """One search on its own, asked again after a wait when any part of it got no answer.
    Returns the rows and whether everything was answered."""
    unanswered: list = []
    answered: dict = {}
    rows = _search_rows(base, term, 0, 1, log, jenis=jenis,
                        unanswered=unanswered if again else None, answered=answered)
    if again and unanswered:
        time.sleep(_ASK_AGAIN_AFTER)
        rows = _search_rows(base, term, 0, 1, log, jenis=jenis, answered=answered)
        return rows or [], all(u in answered for u in unanswered)
    return rows or [], rows is not None


def search_id_bpk(client, src: dict, query: str, economy: Economy, indicators: list,
                   log: Log) -> list[DiscoveredDoc]:
    """Adapter entry point, matching the `PortalEnumerator` signature `discovery` dispatches on.

    Goes to `scrapling_fetch` FIRST for every request -- never httpx -- because plain httpx is
    refused with HTTP 403 on every path this host has (root, `/Search`, `/sitemap.xml`,
    measured 2026-09-07; see module docstring). `client` (the httpx client other adapters use
    via `portal.portal_get`) is accepted for signature compatibility but never used.

    `portal.portal_get` is not used either, because it is built on that same httpx client --
    this function calls `robots.allowed(url, settings.crawl_user_agent)` itself before every
    browser fetch instead, the same pattern `adapter_china.py::_search_pass` set for a host
    reached only through Scrapling. A missing Scrapling install, a robots refusal, or a dead
    term each log why and the pass continues (or returns empty) rather than raising or silently
    returning nothing.
    """
    portal_name = src.get("name", "Database Peraturan JDIH BPK (BPK RI)")
    base = src.get("base_url") or _BASE

    if not scrapling_fetch.available():
        log("[id_bpk] browser lane unavailable -- scrapling is not installed, and this host "
            "refuses plain httpx on every path (403 at root/Search/sitemap.xml, measured "
            "2026-09-07), so no request can be made")
        portal.list_lost(base)
        return []

    terms = _search_terms(query, src, indicators)
    if not terms:
        log("[id_bpk] no query terms available -- nothing to search for")
        return []
    texts = [t.text for t in terms]

    # DEPTH (2026-12-19), each part its own switch and all three inert on a legacy run:
    #   * PAGINATION — BPK ranks ten rows a page by title match, so a topic word's page 1 is
    #     the ten titles that repeat it most, not the ten best instruments. Each indicator's
    #     leading TOPIC terms (rank < `search_depth.max_rank`) are walked to `pages`.
    #   * TYPE PASSES — the search form's own `jenis` filter (instrument type, a multi-select;
    #     read off the live form 2026-12-19: 78 = Peraturan Bank Indonesia, 80 = Peraturan OJK,
    #     11 = Perpres …). "teknologi informasi" unfiltered is a page of statutes and regional
    #     rules; with jenis=80 its first row is the OJK rule on IT in commercial banks. Each
    #     group in `type_passes:` re-runs the topic terms restricted to its types.
    #   * TYPE WEIGHTS — `type_weights:` replaces `_TYPE_WEIGHT` (see `_type_weights`).
    pages, deep_rank = _depth_config(src)
    groups, type_rank, type_pages = _type_passes(src)
    weights = _type_weights(src)
    ranks = _term_ranks(src) if (pages > 1 or groups) else {}

    def _rank(term) -> int:
        return ranks.get(" ".join(term.text.split()).casefold(), 1 << 30)

    out: list[DiscoveredDoc] = []
    seen: dict[str, DiscoveredDoc] = {}

    best_pos: dict[str, int] = {}

    def _admit(rows, term) -> int:
        added = 0
        for pos, (link_url, title) in enumerate(rows):
            score = _relevance(title, texts, indicators, weights)
            doc = portal.make_doc(economy, link_url, title, portal_name, score=score)
            best_pos[doc.doc_id] = min(best_pos.get(doc.doc_id, pos), pos)
            prev = seen.get(doc.doc_id)
            if prev is not None:
                per_indicator.attribute(prev, term)
                continue
            per_indicator.attribute(doc, term)
            seen[doc.doc_id] = doc
            out.append(doc)
            added += 1
        return added

    later: list[tuple] = []                     # searches with a part the site did not answer

    def _ask(term, i: int, n: int, **how):
        unanswered: list = []
        answered: dict = {}
        rows = _search_rows(base, term.text, i, n, log, unanswered=unanswered,
                            answered=answered, **how)
        if unanswered:
            later.append((term, i, n, how, unanswered, answered))
        return rows

    for i, term in enumerate(terms):
        deep = pages if _rank(term) < deep_rank else 1
        rows = _ask(term, i, len(terms), pages=deep)
        if rows is None:
            per_indicator.log_term_yield(log, "id_bpk", i + 1, len(terms), term, 0, 0)
            continue
        added = _admit(rows, term)
        log(f"[id_bpk] term {i + 1}/{len(terms)} ({term.text[:40]!r}) -> {added} new "
            f"({len(rows)} parsed)")
        per_indicator.log_term_yield(log, "id_bpk", i + 1, len(terms), term, len(rows), added)

    if groups:
        # A group may go further down the term lists than the rest (`max_rank` of its own):
        # there are few statutes, and a word that returns ten regional rules unfiltered
        # returns the Act when only Acts are asked for.
        topics = [[t for t in terms if _rank(t) < int(g.get("max_rank") or type_rank)]
                  for g in groups]
        n = sum(map(len, topics))
        k = 0
        for g, topic in zip(groups, topics):
            jenis = tuple(g.get("jenis") or ())
            label = g.get("label") or ",".join(map(str, jenis))
            for term in topic:
                rows = _ask(term, k, n, jenis=jenis, pages=type_pages)
                k += 1
                if rows is None:
                    continue
                added = _admit(rows, term)
                log(f"[id_bpk] type pass {label!r}: {term.text[:40]!r} -> {added} new "
                    f"({len(rows)} parsed)")
                per_indicator.log_term_yield(log, f"id_bpk/{label}", k, n, term, len(rows),
                                             added)

    silent = gaps = 0
    for term, i, n, how, unanswered, answered in later:
        if silent >= _STILL_REFUSING:
            for url in unanswered:
                portal.count(url, True)
            gaps += 1
            continue
        time.sleep(_ASK_AGAIN_AFTER)
        rows = _search_rows(base, term.text, i, n, log, answered=answered, **how)
        ok = all(u in answered for u in unanswered)
        silent = 0 if ok else silent + 1
        gaps += not ok
        added = _admit(rows or [], term)
        log(f"[id_bpk] asked again: {term.text[:40]!r} -> {added} new"
            + ("" if ok else " (still not answered in full)"))
    if later:
        log(f"[id_bpk] {len(later)} search(es) were asked again; {gaps} still not answered in full")

    if weights is not None and src.get("ranking"):
        _rerank(out, src.get("ranking") or {}, best_pos)
    return out


#: `enumerates_portal=True`: the adapter consumes the WHOLE term list `per_indicator.pick_terms`
#: returns for this source on one call (every indicator's terms with the switch on; the legacy
#: six per pillar with it off), and `query` matters only as a fallback when no terms are
#: configured. Without the flag `discovery` would call it once per term and each call would run
#: every term again — a quadratic number of Scrapling round trips against a WAF-fronted host.
portal.register("id_bpk", search_id_bpk, enumerates_portal=True)
