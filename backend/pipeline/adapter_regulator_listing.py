"""A regulator's OWN publication listing, walked and screened by FULL TEXT.

WHY THIS LANE EXISTS. Measured 2026-12-19 on the benchmark dev split (pillars 6-7): the
largest loss is laws never discovered, and for India and Thailand what is missing is almost
entirely NOT statutes. It is instruments a REGULATOR publishes on its own site — an IFSC
authority's regulations, a central bank's master directions, a securities regulator's
regulations, a telecom department's licence documents, a cyber-security committee's
notifications. No statute portal carries them, and no lane reached them.

WHAT IS CONFIGURED, AND WHAT IS NOT. Each `regulator_listing` source in data/sources.yaml names
background knowledge only: the regulator's official host and WHERE ON IT instruments are listed
(a server-rendered index page and its pagination rule, a JSON listing endpoint, a WordPress
REST collection), plus the URL SHAPE of a listing row's link. Never an instrument's URL, title,
number or abbreviation. Which documents come out is decided here, the way `cn_gazette` decides:

  1. WALK the listing (or the site's own sitemap, `kind: sitemap`), bounded (`pages`, `max_rows`), newest first where the site orders so;
     an optional date floor (`min_year`) drops rows older than it.
  2. PRE-RANK each row by its TITLE against the run's per-indicator vocabulary (the source's
     own `queries_by_indicator:` or `terms_from:` another source's, plus every indicator's
     `query_terms` and native-language terms) and the instrument's KIND (a regulation or a
     direction above a press release, a tender, a recruitment notice).
  3. SCREEN the best `max_screen` rows by their FULL TEXT: a row is kept when some passage of
     its text satisfies one of an indicator's terms. A row whose text is unreadable (an image
     PDF, a broken font map — Thailand's gazette PDFs extract as mojibake) falls back to its
     title, and the log says so.
  4. RETURN the best `max_docs`, each ATTRIBUTED to the indicator(s) and term(s) that matched
     (`found_by_indicators` / `found_by_terms`). The lane declares `adds_docs:` so these come
     with their own slots instead of competing with the statute lane's title-ranked ones.

Screen results are cached on disk by URL (a published instrument does not change), so a warm
run fetches the listing pages and only what is new. The text itself is not cached here — a
fetched body is handed to the fetch stage's cache (`fetch.seed_cache`) so it is not downloaded
twice, and every kept document is still extracted and graded like any other.

`in_subordinate` (below) is the India Code variant: Rules and Regulations India Code files
under a parent Act, followed for the Acts the statute lane (`in_dspace`) found in this run and
screened by India Code's own full-text index.

OFF SWITCH: `settings.discovery_regulator_lanes` (env DISCOVERY_REGULATOR_LANES=false) turns
the whole family off; each lane then returns nothing and says so once.

ROBOTS. Every request goes through `portal.portal_get` (robots.txt honoured, refusals logged).
A row whose document URL robots.txt forbids is dropped before ranking — it could never be
fetched — and counted in the log.
"""
from __future__ import annotations

import hashlib
import html as _html
import json
import os
import re
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Callable, Iterable, Sequence

from ..config import settings
from ..schemas import DiscoveredDoc, DocFormat, Economy
from . import portal, run_requests

Log = Callable[[str], None]
TAG = "[discovery] regulator_listing"

#: Bump when the screening rule changes: every cached screen is redone.
SCREEN_VERSION = 3
#: Documents in a row a host may leave unanswered before the screen stops asking it.
MAX_REFUSALS = 5
_CACHE_FILE = "screen.json"

# ─────────────────────────── defaults (each overridable per source) ───────────────────────────
_DEFAULT_PAGES = 5            # listing pages walked per listing spec
_DEFAULT_MAX_ROWS = 600       # rows kept from one source's listings
_DEFAULT_MAX_SCREEN = 25      # rows whose full text is read per call
#: Added to an instrument whose own title is about one of the source's subjects, so that among
#: texts matching about equally the one ABOUT the subject is kept.
_TOPIC_BONUS = 0.08
_DEFAULT_MAX_DOCS = 6         # documents returned per source
_DEFAULT_MIN_INTERVAL = 1.0   # seconds between two requests to one regulator
_DEFAULT_BUDGET_S = 300.0     # wall clock for one call (listing + screening)
_MAX_PDF_PAGES = 60           # pages of a PDF read for screening
_WINDOW = 600                 # passage window (characters) for term matching
_STEP = 300


def enabled() -> bool:
    return bool(getattr(settings, "discovery_regulator_lanes", True))


# ─────────────────────────── rows ───────────────────────────
@dataclass
class Row:
    """One entry of a regulator's listing."""
    url: str
    title: str
    date: str | None = None
    media_id: int | None = None          # WordPress: the file is a media item, resolved late
    extra: dict = field(default_factory=dict)


_WS = re.compile(r"\s+")


def _clean(text: str) -> str:
    return _WS.sub(" ", _html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


_DATE_RES = (
    re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-]((?:19|20)\d{2})\b"),                 # 18/09/2026
    re.compile(r"\b((?:19|20)\d{2})-(\d{2})-(\d{2})"),                                # 2026-09-18
    re.compile(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+"
               r"((?:19|20)\d{2})\b", re.I),                                          # Jul 03, 2018
)
_THAI_YEAR = re.compile(r"(?:พ\.ศ\.|พ\.ศ)\s*([๐-๙0-9]{4})")
_THAI_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")


def year_of(text: str) -> int | None:
    """The year a row's date or title states, Gregorian. A Thai Buddhist-era year (พ.ศ. 2567)
    is converted (−543). None when nothing reads as a date."""
    t = text or ""
    m = _DATE_RES[1].search(t)
    if m:
        return int(m.group(1))
    m = _DATE_RES[0].search(t)
    if m:
        return int(m.group(3))
    m = _DATE_RES[2].search(t)
    if m:
        return int(m.group(1))
    m = _THAI_YEAR.search(t)
    if m:
        y = int(m.group(1).translate(_THAI_DIGITS))
        return y - 543 if y > 2400 else y
    return None


# ─────────────────────────── listing parsers (pure; unit-tested on fixtures) ───────────────────
def _own_text(el) -> str:
    """The element's text without that of the rows nested inside it: a register drawn as a tree
    puts a whole branch inside its heading's <li>."""
    from bs4 import NavigableString
    out = []
    for c in el.children:
        if isinstance(c, NavigableString):
            out.append(str(c))
        elif c.name not in ("ul", "ol", "table"):
            out.append(c.get_text(" "))
    return _clean(" ".join(out))


def parse_attr_listing(html: str, page_url: str, link_pattern: str, link_attr: str,
                       heading_attr: str | None = None) -> list[Row]:
    """Rows whose link is not an <a href> but an attribute a script opens (`link_attr`, e.g.
    `data-link`). MDES draws its register of every instrument under the Acts it administers this
    way: 535 rows, not one of them a link, so the lane read the page and found nothing on it.

    `heading_attr` names the attribute that is "1" on a tree heading. A heading is not a row; the
    headings above a row are kept with it (`extra["section"]`), because they say what it is."""
    from bs4 import BeautifulSoup
    rx = re.compile(link_pattern, re.I)
    soup = BeautifulSoup(html or "", "html.parser")
    out: list[Row] = []
    seen: set[str] = set()
    for el in soup.find_all(attrs={link_attr: True}):
        if heading_attr and str(el.get(heading_attr) or "") == "1":
            continue
        url = urllib.parse.urljoin(page_url, str(el.get(link_attr)).strip())
        title = _own_text(el)
        if not title or url in seen or not rx.search(url):
            continue
        seen.add(url)
        above = [_own_text(p) for p in el.find_parents(attrs={link_attr: True})]
        out.append(Row(url=url, title=title[:400],
                       extra={"section": " > ".join(reversed([a for a in above if a]))}))
    return out


def parse_html_listing(html: str, page_url: str, link_pattern: str,
                       title_from: str = "anchor", title_cell: int | None = None,
                       url_template: str | None = None) -> list[Row]:
    """Rows of a server-rendered listing: every link whose absolute URL matches
    `link_pattern` (a URL SHAPE, e.g. a detail-page route or a document path).

    The title is the anchor's text; when that is too short to be a name (an icon, "PDF",
    "View"), or `title_from: row`, it is the text of the enclosing table row / list item.
    `title_cell` (0-based) names the table cell that holds the subject, where the link is a
    circular's number. `url_template` is the site's own address of the full page, filled from
    the named groups of `link_pattern`.
    """
    from bs4 import BeautifulSoup
    rx = re.compile(link_pattern, re.I)
    soup = BeautifulSoup(html or "", "html.parser")
    out: list[Row] = []
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("javascript:", "mailto:", "#")):
            continue
        url = urllib.parse.urljoin(page_url, href)
        m_url = rx.search(url)
        if m_url and url_template:
            url = url_template.format_map(_SafeDict(m_url.groupdict()))
        if not m_url or url in seen:
            continue
        anchor = _clean(a.get_text(" "))
        row_el = a.find_parent(["tr", "li"]) or a.parent
        row_text = _clean(row_el.get_text(" ")) if row_el is not None else anchor
        title = anchor
        if title_from == "row" or len(anchor) < 12:
            title = row_text or anchor
        if title_cell is not None and row_el is not None:
            cells = row_el.find_all("td", recursive=False)
            title = _clean(cells[title_cell].get_text(" ")) if len(cells) > title_cell else ""
        if not title:
            continue
        seen.add(url)
        date = None
        for rx_d in _DATE_RES:
            m = rx_d.search(row_text)
            if m:
                date = m.group(0)
                break
        out.append(Row(url=url, title=title[:400], date=date))
    return out


_SCRIPT_TAG = re.compile(r"</?script\b[^>]*>", re.I)


def unescape_page(html: str) -> str:
    """A page whose content stands in it as an escaped string inside a script, with that string
    read as markup. Singapore's agencies publish through one such publishing system: the body
    of a page, links to its PDFs included, is only in the script, so the page looked empty."""
    out = html or ""
    for _ in range(4):                         # the string is escaped once or twice over
        was = out
        for code, ch in (("003c", "<"), ("003e", ">"), ("0026", "&")):
            out = re.sub(r"\\+u" + code, ch, out, flags=re.I)
        out = re.sub(r'\\+"', '"', out)
        out = re.sub(r"\\+(?:[nrt]|u00a0)", " ", out)
        if out == was:
            break
    return _SCRIPT_TAG.sub(" ", out)


def _title_of_address(url: str) -> str:
    slug = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])
    return _clean(re.sub(r"[-_]+", " ", slug)).capitalize()


def parse_sitemap(xml: str, link_pattern: str) -> list[Row]:
    """Rows of a site's own sitemap: every address of the given SHAPE, named by its last part
    until the page itself is read."""
    rx = re.compile(link_pattern, re.I)
    out, seen = [], set()
    for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml or ""):
        url = _html.unescape(loc)
        if url not in seen and rx.search(url):
            seen.add(url)
            out.append(Row(url=url, title=_title_of_address(url)))
    return out


def page_title(html: str) -> str:
    """The page's own title without the site's name ("PDPC | Guide to …" -> "Guide to …")."""
    m = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.I | re.S)
    return max(_clean(m.group(1)).split(" | "), key=len).strip() if m else ""


def without_a_file(html: str, page_url: str, link_pattern: str) -> str:
    """The page without the table rows that link to a document of their own. Where every row also
    carries a "view all" link, only a row with no file has a page that is worth opening: of the
    50 rows India's Department of Financial Services lists, 32 name their file (2026-12-27)."""
    from bs4 import BeautifulSoup
    rx = re.compile(link_pattern, re.I)
    soup = BeautifulSoup(html or "", "html.parser")
    for tr in soup.find_all("tr"):
        if any(rx.search(urllib.parse.urljoin(page_url, a["href"]))
               for a in tr.find_all("a", href=True)):
            tr.decompose()
    return str(soup)


def follow_links(html: str, page_url: str, follow_pattern: str) -> list[str]:
    """Sub-listing pages (a category's "see all" page) linked from a listing page."""
    rx = re.compile(follow_pattern, re.I)
    host = urllib.parse.urlsplit(page_url).netloc.lower()
    out: list[str] = []
    for href in re.findall(r"""href\s*=\s*["']?([^"'\s>]+)""", html or "", re.I):
        url = urllib.parse.urljoin(page_url, _html.unescape(href))
        # Same host only: a validator link carrying the page's URL in its query string
        # (validator.w3.org/check?uri=…/law/117) matches the pattern but is not a listing.
        if urllib.parse.urlsplit(url).netloc.lower() != host:
            continue
        if rx.search(url) and url not in out:
            out.append(url)
    return out


def _walk(obj, path: str):
    """Values at a dotted path; a segment ending in `[]` flattens a list
    ("docgroup[].docitem[]" walks every docitem of every docgroup)."""
    cur = [obj]
    for seg in [s for s in (path or "").split(".") if s]:
        flat = seg.endswith("[]")
        key = seg[:-2] if flat else seg
        nxt = []
        for c in cur:
            v = c.get(key) if isinstance(c, dict) else None
            if v is None:
                continue
            if flat and isinstance(v, list):
                nxt.extend(v)
            else:
                nxt.append(v)
        cur = nxt
    return cur


def _field(item: dict, path: str):
    got = _walk(item, path)
    return got[0] if got else None


class _SafeDict(dict):
    def __missing__(self, key):
        return ""


def parse_json_listing(data, spec: dict, base_url: str) -> list[Row]:
    """Rows of a JSON listing: `items` (dotted path to the row list), `title_field`, and either
    `url_field` (a path holding the link) or `url_template` (built from the row's own fields,
    e.g. "/Download?id={FileID}")."""
    out: list[Row] = []
    items = _walk(data, spec.get("items", ""))
    if len(items) == 1 and isinstance(items[0], list):
        items = items[0]
    for it in items:
        if not isinstance(it, dict):
            continue
        title = _clean(str(_field(it, spec.get("title_field", "title")) or ""))
        if spec.get("url_template"):
            flat = _SafeDict({k: (urllib.parse.quote(str(v), safe="") if spec.get("quote_fields")
                                  else str(v)) for k, v in it.items()
                              if isinstance(v, (str, int, float))})
            url = spec["url_template"].format_map(flat)
        else:
            url = str(_field(it, spec.get("url_field", "url")) or "")
        if not (title and url):
            continue
        url = urllib.parse.urljoin(base_url, url)
        date = _field(it, spec["date_field"]) if spec.get("date_field") else None
        out.append(Row(url=url, title=title[:400], date=str(date) if date else None))
    return out


def parse_wp_items(items: list, spec: dict, base_url: str) -> list[Row]:
    """Rows of a WordPress REST collection page. The document is either linked from the item's
    content (a same-host PDF/Word href) or held as a MEDIA id in a custom field
    (`file_fields`, e.g. ["acf.pdf", "acf.file[].pdf"]) and resolved only for rows screened."""
    out: list[Row] = []
    host = urllib.parse.urlsplit(base_url).netloc.lower()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        title = _clean(str(_field(it, "acf.title") or "")) or \
            _clean(str((it.get("title") or {}).get("rendered") or ""))
        if not title:
            continue
        date = str(it.get("date") or "") or None
        media, url = None, None
        for path in spec.get("file_fields") or []:
            for v in _walk(it, path):
                if isinstance(v, list):
                    v = v[0] if v else None
                if isinstance(v, dict):        # the file itself (`acf_format=standard`), not its id
                    v = v.get("url") or v.get("id")
                if isinstance(v, str) and v.startswith(("http", "/")):
                    url = urllib.parse.urljoin(base_url, v)
                    break
                if v and (isinstance(v, int) or (isinstance(v, str) and v.isdigit())):  # not False
                    media = int(v)
                    break
            if media or url:
                break
        body = ((it.get("content") or {}).get("rendered") or "")
        for href in re.findall(r'href="([^"\s]+)"', body) if url is None else ():
            u = urllib.parse.urljoin(base_url, _html.unescape(href))
            if re.search(r"\.(pdf|docx?)(?:$|[?#])", u, re.I) and \
                    urllib.parse.urlsplit(u).netloc.lower().endswith(host.removeprefix("www.")):
                url = u
                break
        if url is None and media is None:
            continue
        out.append(Row(url=url or f"wp-media:{media}", title=title[:400], date=date,
                       media_id=media))
    return out


# ─────────────────────────── vocabulary ───────────────────────────
@dataclass(frozen=True)
class IndTerm:
    indicator: str
    text: str


def _src_by_adapter(name: str) -> dict:
    from .discovery import load_sources
    return next((s for s in load_sources() if s.get("adapter") == name), {})


def indicator_terms(src: dict, indicators: Sequence, *, economy: str | None = None,
                    all_pillars: bool = True) -> list[IndTerm]:
    """Every (indicator, term) pair this source screens with.

    Order per indicator: the source's own `queries_by_indicator:` (or `terms_from:` another
    source's — India's regulators reuse India Code's statutory phrases), picked through
    `per_indicator.pick_terms` so the switch semantics hold; then the indicator's English
    `query_terms`; then its native-language terms (`language:`). Screening always runs against
    pillars 6 AND 7 (`all_pillars`) so one cached screen serves both pillar runs; the CALLER
    keeps only the run's indicators.
    """
    from ..rdtii import get_indicators
    from ..rdtii.query_terms_i18n import lang_terms
    from . import per_indicator as PI
    inds = list(indicators)
    if all_pillars:
        have = {getattr(i, "indicator_id", i) for i in inds}
        inds += [i for p in (6, 7) for i in get_indicators(p) if i.indicator_id not in have]
    qsrc = src
    if not src.get("queries_by_indicator") and src.get("terms_from"):
        qsrc = _src_by_adapter(src["terms_from"]) or src
    out: list[IndTerm] = []
    seen: set[tuple[str, str]] = set()

    def _add(ind_id: str, text: str) -> None:
        t = " ".join(str(text or "").split())
        k = (ind_id, t.casefold())
        if t and k not in seen:
            seen.add(k)
            out.append(IndTerm(ind_id, t))

    if qsrc.get("queries_by_indicator"):
        for term in PI.pick_terms(qsrc, inds, per_indicator=True):
            for i in term.indicators:
                _add(i, term.text)
    lang = (src.get("language") or "").lower()
    for ind in inds:
        iid = getattr(ind, "indicator_id", str(ind))
        for t in getattr(ind, "query_terms", []) or []:
            _add(iid, t)
        for t in lang_terms(iid, lang):
            _add(iid, t)
    return out


def terms_key(terms: Iterable[IndTerm]) -> str:
    blob = "\n".join(sorted(f"{t.indicator}\t{t.text}" for t in terms))
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:12]


# ─────────────────────────── term matching (pure) ───────────────────────────
_OP = re.compile(r"\s+(AND|OR)\s+")


def compile_term(text: str) -> list[list[str]]:
    """A term as AND-clauses of OR-alternatives, lower-cased: '"monitor" OR "decrypt" AND
    "information"' -> [["monitor", "decrypt"], ["information"]]. A plain phrase is one clause
    of one alternative. Left-to-right, AND binding looser than OR — the way the India Code
    phrases in sources.yaml read."""
    parts = _OP.split(" ".join((text or "").split()))
    clauses: list[list[str]] = [[]]
    op = "AND"
    for i, p in enumerate(parts):
        if i % 2 == 1:
            op = p
            continue
        alt = p.strip().strip('"“”').strip().casefold()
        if not alt:
            continue
        if op == "OR" and clauses[-1]:
            clauses[-1].append(alt)
        else:
            if clauses[-1]:
                clauses.append([])
            clauses[-1].append(alt)
    return [c for c in clauses if c]


def term_in(compiled: list[list[str]], passage_lower: str) -> bool:
    return bool(compiled) and all(any(a in passage_lower for a in clause) for clause in compiled)


def passages(text: str, window: int = _WINDOW, step: int = _STEP) -> list[str]:
    """Overlapping fixed-size windows over whitespace-normalised text, lower-cased. Script-
    agnostic on purpose: Thai has no sentence punctuation, and a PDF's text layer breaks lines
    mid-sentence, so neither sentence nor line splitting is safe across the economies."""
    t = " ".join((text or "").split()).casefold()
    if len(t) <= window:
        return [t] if t else []
    return [t[i:i + window] for i in range(0, max(1, len(t) - step), step)]


def screen_text(text: str, terms: Sequence[IndTerm]) -> dict[str, dict[str, int]]:
    """{indicator: {term: passages matched}} — only terms that matched at least once."""
    ps = passages(text)
    out: dict[str, dict[str, int]] = {}
    for t in terms:
        c = compile_term(t.text)
        n = sum(1 for p in ps if term_in(c, p))
        if n:
            out.setdefault(t.indicator, {})[t.text] = n
    return out


_SUBJECT_TH = re.compile(r"(?:เรื่อง|ว่าด้วย)\s*(?=\S)")
_PARENT_ACT_TH = re.compile(r"\s*(?:ตาม|แห่ง|ภายใต้)(?:พระราชบัญญัติ|พระราชกำหนด|กฎหมายว่าด้วย|มาตรา).*$")


def subject_of(title: str) -> str:
    """What a Thai instrument is ABOUT: its title without the issuer that opens it and the
    parent Act that closes it. The Personal Data Protection Committee's name holds the words
    "personal data protection", so its notice on staff uniforms matched as well as its notice
    on cross-border transfer. Any other title is returned whole."""
    t = " ".join((title or "").split())
    m = _SUBJECT_TH.search(t)
    if not m or not _THAI.search(t):
        return t
    rest = t[m.end():]
    return _PARENT_ACT_TH.sub("", rest).strip() or rest


def screen_title(title: str, terms: Sequence[IndTerm]) -> dict[str, dict[str, int]]:
    low = subject_of(title).casefold()
    out: dict[str, dict[str, int]] = {}
    for t in terms:
        if term_in(compile_term(t.text), low):
            out.setdefault(t.indicator, {})[t.text] = 1
    return out


_THAI = re.compile(r"[\u0E00-\u0E7F]")
_LATIN = re.compile(r"[A-Za-z]")


def readable(text: str, language: str | None) -> bool:
    """Is this a text layer one can screen? Not: too short, or (for a Thai source) a text layer
    whose characters are not Thai — the mojibake a broken PDF font map produces."""
    t = "".join((text or "").split())
    if len(t) < 300:
        return False
    if (language or "").lower() == "th":
        return len(_THAI.findall(t)) / len(t) >= 0.30
    return len(_LATIN.findall(t)) / len(t) >= 0.40


# ─────────────────────────── title pre-rank (pure) ───────────────────────────
_KIND_BINDING = re.compile(
    r"\b(regulations?|rules|directions?|master direction|notifications?|orders?|circulars?|"
    r"guidelines?|licen[cs]e|code of practice|standards?|handbook|policy|act)\b|"
    r"ประกาศ|ระเบียบ|ข้อบังคับ|กฎกระทรวง|หลักเกณฑ์|มาตรฐาน", re.I)
_KIND_NOISE = re.compile(
    r"\b(press release|tender|recruitment|vacanc|corrigendum|result|walk[- ]in|seminar|"
    r"webinar|workshop|holiday|annual report|newsletter|speech|quiz|award|photo|video|"
    r"advertisement|empanelment|auction of|e-?auction|minutes of|conference|hosts|"
    r"employees\W{0,3}\s*service|inaugurat\w*|launch(?:es|ed)?|felicitat\w*)\b|"
    r"ประกวดราคา|จัดซื้อ|จัดจ้าง|รับสมัคร|ขายทอดตลาด|ราคากลาง|ผู้ชนะ|ข่าว(?!กรอง|สาร)|รับฟังความคิดเห็น|"
    r"รายงานการประเมินผล|^\s*(?:\d+[.)]\s*)?ร่าง|สรุปสาระ|ประกาศรายชื่อ|"
    # What a ministry prints ABOUT its Acts: leaflets, infographics, "the gist of …", a book.
    # (ข่าว above is "news"; ข่าวกรอง is intelligence and ข่าวสาร information, both law subjects.)
    r"แผ่นพับ|อินโฟกราฟิก|สาระสำคัญ|พิมพ์ครั้งที่", re.I)


def is_noise(title: str) -> bool:
    """A listing row that is not an instrument at all — a press release, a tender, a vacancy,
    a public-consultation notice, an evaluation report. Dropped before screening."""
    return bool(_KIND_NOISE.search(title or ""))


#: A row that only CHANGES another instrument: its text is "in regulation 5, for …", and what is
#: in force is the instrument it changes. Read and returned after every principal one.
_AMENDS_ONLY = re.compile(
    r"\bmodifications?\s+(?:to|in|of)\b|\bamendments?\s+(?:to|in)\b|\bextension of\b|"
    r"\bclarifications?\b|ฉบับที่\s*(?:[๒-๙2-9]|[๑1][๐-๙0-9])|แก้ไขเพิ่มเติม|แก้คำผิด", re.I)
#: … unless it is the principal instrument printed with its changes in it.
_CONSOLIDATED = re.compile(
    r"\bas amended\b|\bupdated (?:as on|up ?to|till)\b|\bconsolidated\b|\bamended up ?to\b", re.I)


def amends_only(title: str) -> bool:
    from ..rdtii import instrument
    t = title or ""
    if _CONSOLIDATED.search(t):
        return False
    return bool(_AMENDS_ONLY.search(t)) or \
        instrument.classify(t) is instrument.Status.AMENDING


def _title_words(terms: Sequence[IndTerm]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for t in terms:
        for clause in compile_term(t.text):
            for alt in clause:
                if _THAI.search(alt):
                    out.setdefault(t.indicator, set()).add(alt)
                else:
                    out.setdefault(t.indicator, set()).update(
                        w for w in re.findall(r"[a-z][a-z\-]{3,}", alt))
    return out


def content_key(row: Row) -> tuple:
    """Total order on what a row SAYS: newest first (the
    row's date, else the year its title names), then title, then URL. Undated rows last."""
    text = row.date or ""
    iso = ""
    m = _DATE_RES[1].search(text)
    if m:
        iso = "".join(m.groups())
    else:
        m = _DATE_RES[0].search(text)
        if m:
            iso = f"{m.group(3)}{int(m.group(2)):02d}{int(m.group(1)):02d}"
        else:
            named = re.findall(r"\b((?:19|20)\d{2})\b", row.title or "")   # "… Directions, 2025"
            iso = f"{year_of(text) or year_of(row.title) or (max(named) if named else 0)}0000"
    return (-int(iso), _norm_title(row.title), row.url)


def _norm_title(title: str) -> str:
    return " ".join((title or "").split()).casefold()


def prerank(rows: Sequence[Row], terms: Sequence[IndTerm], run_inds: Sequence[str],
            economy: str | None = None, indicators=None) -> list[tuple[float, Row]]:
    """Rows best-first by what their TITLE says. Pure.

    title vocabulary (per indicator, best of the run's indicators)  0.55
    `portal.title_relevance` name fragments                         0.25
    instrument kind (+binding / −noise)                             0.20
    Ties break on `content_key` (newest first, then title), never on arrival order: half of a
    regulator's titles tie, and the cut at `max_screen` falls inside a tie. Leaving it to the
    listing's order made the SCREENED SET, and with it every IDF weight in `rank_screened`,
    change with whatever order the site answered in.
    """
    words = _title_words([t for t in terms if t.indicator in set(run_inds)])
    scored: list[tuple[float, Row]] = []
    for r in rows:
        low = subject_of(r.title).casefold()
        voc = 0.0
        for ind in run_inds:
            ws = words.get(ind) or set()
            if not ws:
                continue
            hits = sum(1 for w in ws if w in low)
            voc = max(voc, min(1.0, hits / 3.0))
        try:
            name = portal.title_relevance(r.title, indicators or [], economy=economy)
        except Exception:                      # noqa: BLE001 — a ranking signal, never fatal
            name = 0.0
        kind = 0.5
        if _KIND_BINDING.search(r.title or ""):
            kind = 1.0
        if _KIND_NOISE.search(r.title or ""):
            kind = 0.0
        scored.append((round(0.55 * voc + 0.25 * name + 0.20 * kind, 4), r))
    scored.sort(key=lambda s: (-s[0], content_key(s[1])))
    whole = [s for s in scored if not amends_only(s[1].title)]
    return diversify(whole, key=lambda s: s[1].title) + \
        [s for s in scored if amends_only(s[1].title)]


def topic_count(title: str, topics: Sequence[str]) -> int:
    """How many of the source's general subject words (`title_topics:`) the title is about.
    Whole words only: matching parts of words ("account" in "accounting") put bond auctions above
    a rule on where payment data is kept. In "(Payments Banks – Branch Authorisation)" the class
    of institution is not the subject, so only what follows the dash is read. Pure."""
    about = _subject_in_brackets(title) or title or ""
    return sum(1 for t in topics if re.search(r"\b" + re.escape(t) + r"\b", about, re.I))


def by_topic(ranked: Sequence[tuple[float, Row]], topics: Sequence[str]
             ) -> list[tuple[float, Row]]:
    """`ranked` ordered by `topic_count`, the pre-rank deciding among equals; what only amends
    another instrument, or is a further copy of one, stays behind the rest. Nothing is dropped:
    this decides which full texts are read first. Pure."""
    def weight(s) -> int:
        return -topic_count(s[1].title, topics)
    whole = sorted((s for s in ranked if not amends_only(s[1].title)), key=weight)
    return diversify(whole, key=lambda s: s[1].title) + \
        sorted((s for s in ranked if amends_only(s[1].title)), key=weight)


_TITLE_TOKEN = re.compile(r"[^\W\d_]{3,}", re.U)


@lru_cache(maxsize=20000)      # one listing compares each title with hundreds of others
def _title_tokens(title: str) -> frozenset[str]:
    low = (title or "").casefold()
    toks = set(_TITLE_TOKEN.findall(low))
    if len(toks) < 4:                          # no-space scripts: character bigrams instead
        compact = re.sub(r"\s+", "", low)
        toks |= {compact[i:i + 2] for i in range(len(compact) - 1)}
    return frozenset(toks)


_SECTION_NAMED = re.compile(r"(?:มาตรา|\bsections?|\brules?|\bregulations?)\s*([๐-๙0-9]{1,3})(?![๐-๙0-9])",
                            re.I)


@lru_cache(maxsize=20000)
def _sections_named(title: str) -> frozenset[str]:
    return frozenset(m.translate(_THAI_DIGITS) for m in _SECTION_NAMED.findall(title or ""))


def boilerplate(titles: Sequence[str]) -> frozenset[str]:
    """Words more than a third of a listing's titles share: the issuer's own name. Counted as
    likeness, they made "<Authority> (Banking) Regulations" a copy of "<Authority>
    (Operations) Regulations" and sent the second behind two hundred circulars."""
    if len(titles) < 8:
        return frozenset()
    df: dict[str, int] = {}
    for t in titles:
        for w in _title_tokens(t):
            df[w] = df.get(w, 0) + 1
    return frozenset(w for w, n in df.items() if n * 3 > len(titles))


#: "<Issuer> (Local Area Banks – Credit Information Reporting) Directions": one text issued per
#: class of institution, its subject after the dash.
_ENTITY_SUBJECT = re.compile(r"[(\[]([^()\[\]]*?\w)\s+[–—-]\s+([^()\[\]]{4,})[)\]]")


@lru_cache(maxsize=20000)
def _subject_in_brackets(title: str) -> str | None:
    m = _ENTITY_SUBJECT.search(title or "")
    return _norm_title(m.group(2)) if m else None


def near_duplicate(a: str, b: str, threshold: float = 0.7,
                   ignore: frozenset[str] = frozenset()) -> bool:
    """Two listing titles that are one instrument issued per entity type (a regulator that
    re-issues one direction for commercial banks, payments banks, small finance banks …), or
    one instrument and its consolidated update. Token-set Jaccard over the words that are not
    `ignore` (`boilerplate`). Two notices made under DIFFERENT sections of an Act are two
    instruments, however alike they read. Pure."""
    if _sections_named(a) != _sections_named(b):
        return False
    sa, sb = _subject_in_brackets(a), _subject_in_brackets(b)
    if sa and sb:
        return sa == sb
    ta, tb = _title_tokens(a), _title_tokens(b)
    ta, tb = (ta - ignore) or ta, (tb - ignore) or tb
    if not ta or not tb:
        return False
    return len(ta & tb) / len(ta | tb) >= threshold


def diversify(items, key, threshold: float = 0.7):
    """Stable reorder: an item whose title near-duplicates an EARLIER item's moves behind every
    distinct one, so a screening or document budget covers instrument families, not one
    family's per-entity copies. Of two copies the one printed with its amendments goes first.
    Nothing is dropped. Pure."""
    items = list(items)
    common = boilerplate([key(it) for it in items])
    firsts, later = [], []
    for it in items:
        t = key(it)
        twin = next((k for k, f in enumerate(firsts)
                     if near_duplicate(t, key(f), threshold, common)), None)
        if twin is None:
            firsts.append(it)
        elif _CONSOLIDATED.search(t) and not _CONSOLIDATED.search(key(firsts[twin])):
            later.append(firsts[twin])
            firsts[twin] = it
        else:
            later.append(it)
    return firsts + later


# ─────────────────────────── cache ───────────────────────────
def _cache_dir():
    d = settings.cache_path / "regulator_listing"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _load() -> dict:
    try:
        return json.loads((_cache_dir() / _CACHE_FILE).read_text(encoding="utf-8"))
    except Exception:                          # noqa: BLE001 — absent/corrupt cache = cold run
        return {}


def _save(data: dict) -> None:
    """Written over what is on disk NOW: a run of another economy may have added its pages since
    this one read the file, and writing back only our own copy threw them away."""
    p = _cache_dir() / _CACHE_FILE
    data = {**_load(), **data}
    tmp = p.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


# ─────────────────────────── fetching ───────────────────────────
class _Pacer:
    """One request at a time to a regulator, `interval` seconds after the previous one ended
    (the same rule `cn_gazette` follows). Memoised pages skip the pause."""

    def __init__(self, interval: float):
        self.interval = interval
        self._done: float | None = None

    def get(self, client, url: str, log: Log, **kw):
        # Query parameters go INTO the URL: then a page is one string everywhere it is keyed
        # (portal's memo, the screen cache, a metering wrapper) — a `params=` dict is not.
        params = kw.pop("params", None)
        if params:
            sep = "&" if urllib.parse.urlsplit(url).query else "?"
            url = url + sep + urllib.parse.urlencode(params)
            kw.setdefault("memo", True)
        if self._done is not None and not (portal.memoized(url) and kw.get("memo")) \
                and not run_requests.holds(client, url):
            wait = self.interval - (time.monotonic() - self._done)
            if wait > 0:
                time.sleep(wait)
        try:
            return portal.portal_get(client, url, log, **kw)
        finally:
            self._done = time.monotonic()

    def post(self, client, url: str, data: dict, log: Log):
        """A listing page the site serves to a form (robots.txt honoured, kept as `memo=True`
        keeps a GET: the second pillar reads the same years). None when it did not arrive."""
        key = url + "#" + urllib.parse.urlencode({k: v for k, v in data.items()
                                                  if not k.startswith("__")})
        if portal.memoized(key):
            return portal._MEMO[key][1]
        if not portal._allowed(url, log):
            return None
        if self._done is not None:
            time.sleep(max(0.0, self.interval - (time.monotonic() - self._done)))

        def _read():
            r = portal.not_a_challenge(client.post(url, data=data))
            if r.status_code != 200:
                raise portal.Unanswered(f"HTTP {r.status_code}")
            return r
        try:
            out = portal.counted(url, _read)
        except Exception as exc:               # noqa: BLE001 — one year lost, said in the log
            log(f"{TAG}: {url[:80]} did not answer its form ({type(exc).__name__}: {exc})")
            return None
        finally:
            self._done = time.monotonic()
        portal._MEMO[key] = (time.monotonic(), out)
        return out


def _is_pdf(resp) -> bool:
    ct = (resp.headers.get("content-type") or "").lower()
    return "pdf" in ct or resp.content[:5] == b"%PDF-"


#: PDFium is not thread-safe.
_PDFIUM = threading.Lock()


def _pdf_text(data: bytes) -> str:
    try:
        import pypdfium2
        with _PDFIUM:
            doc = pypdfium2.PdfDocument(data)
            pages = [doc[i].get_textpage().get_text_bounded()
                     for i in range(min(len(doc), _MAX_PDF_PAGES))]
        return "\n".join(pages).replace("\r\n", "\n")
    except Exception:                          # noqa: BLE001 — unreadable = screened by title
        return ""


def _pages(data: bytes) -> int:
    try:
        import pypdfium2
        with _PDFIUM:
            return len(pypdfium2.PdfDocument(data))
    except Exception:                          # noqa: BLE001
        return 0


_ISSUED_ON = re.compile(r"\b(?:issued|granted)\s+on\b[^\n]{0,20}?\b((?:19|20)\d{2})\b", re.I)


def issued_year(text: str) -> int | None:
    """The year a licence was first issued, from its cover ("ISSUED ON 1 APRIL 1992 / RENEWED ON
    1 APRIL 2017"). Not the first year printed: that is the Act's own."""
    years = [int(y) for y in _ISSUED_ON.findall((text or "")[:4000])]
    return min(years) if years else None


def _held_text(url: str) -> str | None:
    """A PDF's text from the fetch stage's disk cache, when an earlier run downloaded it."""
    try:
        from .fetch import _load_index
        f = (_load_index().get(url) or {}).get("file")
        data = (settings.cache_path / f).read_bytes() if f else b""
        return _pdf_text(data) if data[:5] == b"%PDF-" else None
    except Exception:                          # noqa: BLE001 -- a miss, not an error
        return None


def few_of_a_register(kept: list, length_of: Callable, since_of: Callable) -> list:
    """`kept` with only the longest `keep_longest` documents of a listing that sets it, and its
    `keep_oldest` earliest issued. A register of licences holds one form ninety times over: the
    longest carry the most conditions, and the first ever issued is the incumbent operator's,
    which the register shows by the date on each cover (added 2026-12-27: only the two longest
    came back, and neither was the national operator's). The others only repeat
    what stands in these."""
    groups: dict[int, list] = {}
    for k in kept:
        groups.setdefault(id(k[1].extra.get("spec") or {}), []).append(k)
    keep: set[int] = set()
    for g in groups.values():
        spec = g[0][1].extra.get("spec") or {}
        limit = int(spec.get("keep_longest") or 0)
        if not limit:
            keep.update(id(k) for k in g)
            continue
        keep.update(id(k) for k in sorted(g, key=lambda k: -length_of(k[1]))[:limit])
        dated = sorted((k for k in g if since_of(k[1])),
                       key=lambda k: (since_of(k[1]), k[1].extra.get("place", 0)))
        keep.update(id(k) for k in dated[: int(spec.get("keep_oldest") or 0)])
    return [k for k in kept if id(k) in keep]


def _html_text(body: str) -> str:
    try:
        from .ocr import _html_to_text      # the SAME text the extraction stage will read
        return _html_to_text(body)
    except Exception:                          # noqa: BLE001
        return _clean(body)


_EMBED_RE = re.compile(r"""<(?:iframe|embed|object)[^>]+(?:src|data)\s*=\s*["']([^"']+)["']""",
                       re.I)
_DOCFILE_RE = re.compile(r"\.(pdf|docx?)(?:$|[?#&])", re.I)


def embedded_document(html: str, page_url: str) -> str | None:
    """The document a detail page SHOWS rather than contains: an <iframe>/<embed>/<object>
    whose source is a PDF, or a PDF viewer whose `file=` parameter names one (SEBI's
    regulation pages are an iframe around `/web/?file=<pdf>`). Same registrable host only.
    Pure."""
    host = urllib.parse.urlsplit(page_url).netloc.lower().removeprefix("www.")
    for src in _EMBED_RE.findall(html or ""):
        src = _html.unescape(src)
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(src).query)
        cand = (q.get("file") or [None])[0] or src
        url = urllib.parse.urljoin(page_url, cand)
        if _DOCFILE_RE.search(url) and \
                urllib.parse.urlsplit(url).netloc.lower().removeprefix("www.").endswith(host):
            return url
    return None


def _json(resp):
    """The response body as JSON, read from its bytes — not `resp.json()`, which only an httpx
    Response has (a memoised or metered response is a plain record of status/headers/body)."""
    import json
    body = getattr(resp, "content", None) or (getattr(resp, "text", "") or "").encode("utf-8")
    return json.loads(body.decode("utf-8-sig") if isinstance(body, bytes) else body)


def _seed(url: str, resp, log: Log) -> None:
    """Hand the body to the fetch stage's cache so a kept document is not downloaded twice."""
    try:
        from .fetch import seed_cache
        seed_cache(url, resp.content, "application/pdf" if _is_pdf(resp) else "text/html",
                   log=lambda _m: None)
    except Exception as exc:                   # noqa: BLE001 — discovery still stands
        log(f"{TAG}: could not seed {url[:80]} ({type(exc).__name__})")


# ─────────────────────────── the walk ───────────────────────────
def _page_urls(spec: dict) -> list[str]:
    url = spec["url"]
    if "{page}" not in url:
        return [url]
    start = int(spec.get("start_page", 1))
    return [url.replace("{page}", str(p)) for p in range(start, start + int(spec.get("pages")
                                                                          or _DEFAULT_PAGES))]


def _form_pages(client, spec: dict, pacer: _Pacer, log: Log, out_of_time: Callable[[], bool]):
    """The pages of a listing the site serves through its own form, one per year, newest first
    (`form: {year_field, first_year, fields}`): the form's hidden fields are read off the page
    and sent back with the year filled in, which is what the page's year menu does."""
    from bs4 import BeautifulSoup
    form = spec["form"]
    url = spec["url"]
    first = pacer.get(client, url, log, tries=2, memo=True)
    if first is None:
        yield url, None
        return
    el = BeautifulSoup(first.text, "html.parser").find("form")
    hidden = {i["name"]: i.get("value", "") for i in (el.find_all("input") if el else [])
              if i.get("name") and (i.get("type") or "").lower() == "hidden"}
    for year in range(time.localtime().tm_year, int(form["first_year"]) - 1, -1):
        if out_of_time():
            return
        yield url, pacer.post(client, url, {**hidden, **(form.get("fields") or {}),
                                            form["year_field"]: str(year)}, log)


def walk_listing(client, spec: dict, base_url: str, pacer: _Pacer, log: Log,
                 out_of_time: Callable[[], bool]) -> tuple[list[Row], int]:
    """(rows, requests) for one listing spec, bounded by `pages`. Stops early on a page that
    adds nothing new (the end of a listing, or a site that ignores its page parameter)."""
    kind = spec.get("kind", "html")
    rows: list[Row] = []
    seen: set[str] = set()
    n = 0

    def _take(new: list[Row]) -> int:
        added = 0
        for r in new:
            if r.url not in seen:
                seen.add(r.url)
                rows.append(r)
                added += 1
        return added

    if kind == "html" and spec.get("form"):
        for u, resp in _form_pages(client, spec, pacer, log, out_of_time):
            n += 1
            if resp is not None:
                _take(parse_html_listing(resp.text, u, spec["link_pattern"],
                                         spec.get("title_from", "anchor"),
                                         spec.get("title_cell"), spec.get("url_template")))
    elif kind == "html":
        queue = _page_urls(spec)
        followed = 0
        while queue and not out_of_time():
            u = queue.pop(0)
            resp = pacer.get(client, u, log, tries=2, memo=True)
            n += 1
            if resp is None:
                continue
            page = unescape_page(resp.text) if spec.get("escaped_links") else resp.text
            if spec.get("link_attr"):
                got = parse_attr_listing(resp.text, u, spec["link_pattern"], spec["link_attr"],
                                         spec.get("heading_attr"))
            else:
                got = parse_html_listing(page, u, spec["link_pattern"],
                                         spec.get("title_from", "anchor"),
                                         spec.get("title_cell"), spec.get("url_template"))
                if spec.get("title_template"):       # a register of licences lists its holders
                    for r in got:
                        r.title = spec["title_template"].replace("{title}", r.title)[:400]
            added = _take(got)
            if spec.get("follow_pattern") and followed < int(spec.get("follow_max") or 10):
                links_of = (without_a_file(resp.text, u, spec["link_pattern"])
                            if spec.get("follow_rows_without_a_file") else resp.text)
                for f in follow_links(links_of, u, spec["follow_pattern"]):
                    if f not in queue and followed < int(spec.get("follow_max") or 10):
                        queue.append(f)
                        followed += 1
            if "{page}" in spec["url"] and not added:
                queue = [q for q in queue if not q.startswith(spec["url"].split("{page}")[0])]
    elif kind == "sitemap":
        resp = pacer.get(client, spec["url"], log, tries=2, memo=True)
        n += 1
        pages = parse_sitemap(resp.text, spec["page_pattern" if spec.get("page_pattern")
                                              else "link_pattern"]) if resp is not None else []
        if not spec.get("page_pattern"):
            _take(pages)
        else:                                        # the pages list the documents, not the map
            skip = re.compile(spec["page_skip"], re.I) if spec.get("page_skip") else None
            pages = [r for r in pages if not (skip and skip.search(r.url))]
            silent = 0
            for r in pages[: int(spec.get("pages") or _DEFAULT_PAGES)]:
                if out_of_time() or silent >= MAX_REFUSALS:
                    break
                resp = pacer.get(client, r.url, log, tries=2, memo=True)
                n += 1
                silent = silent + 1 if resp is None else 0
                if resp is not None:
                    page = unescape_page(resp.text) if spec.get("escaped_links") else resp.text
                    got = parse_html_listing(page, r.url, spec["link_pattern"])
                    for g in got:
                        g.extra["section"] = page_title(resp.text) or r.title
                    _take(got)
    elif kind == "json":
        for p in range(int(spec.get("start_page", 1)),
                       int(spec.get("start_page", 1)) + int(spec.get("pages") or _DEFAULT_PAGES)):
            if out_of_time():
                break
            params = {k: str(v).replace("{page}", str(p)).replace(
                "{start}", str((p - 1) * int(spec.get("page_size") or 0)))
                for k, v in (spec.get("params") or {}).items()}
            resp = pacer.get(client, spec["url"], log, tries=2, params=params) if params else \
                pacer.get(client, spec["url"].replace("{page}", str(p)), log, tries=2, memo=True)
            n += 1
            if resp is None:
                break
            try:
                data = _json(resp)
            except Exception:                  # noqa: BLE001
                log(f"{TAG}: {spec['url'][:80]} did not answer JSON — listing skipped")
                break
            if not _take(parse_json_listing(data, spec, base_url)):
                break
            if "{page}" not in json.dumps(spec.get("params") or {}) and "{page}" not in spec["url"]:
                break
    elif kind == "wp":
        root = spec.get("api_root") or base_url.rstrip("/")
        for coll in spec.get("collections") or []:
            for p in range(1, int(spec.get("pages") or _DEFAULT_PAGES) + 1):
                if out_of_time():
                    break
                params = {"per_page": str(spec.get("per_page", 100)), "page": str(p),
                          "orderby": "date", "order": "desc"}
                params.update({k: str(v) for k, v in (spec.get("filters") or {}).items()})
                resp = pacer.get(client, f"{root}/wp-json/wp/v2/{coll}", log, tries=2,
                                 params=params)
                n += 1
                if resp is None:
                    break
                try:
                    items = _json(resp)
                except Exception:              # noqa: BLE001
                    break
                if not isinstance(items, list) or not items:
                    break
                _take(parse_wp_items(items, spec, base_url))
                total = int((resp.headers.get("X-WP-TotalPages") or resp.headers.get("x-wp-totalpages")) or 0)
                if total and p >= total:
                    break
    else:
        log(f"{TAG}: unknown listing kind {kind!r} — skipped")
    return rows, n


def _resolve_media(client, row: Row, spec: dict, base_url: str, pacer: _Pacer, log: Log) -> str:
    root = spec.get("api_root") or base_url.rstrip("/")
    resp = pacer.get(client, f"{root}/wp-json/wp/v2/media/{row.media_id}", log, tries=2)
    try:
        return str((_json(resp) or {}).get("source_url") or "") if resp is not None else ""
    except Exception:                          # noqa: BLE001
        return ""


def _robots_ok(url: str) -> bool:
    from . import robots
    try:
        return robots.allowed(url, settings.crawl_user_agent)[0]
    except Exception:                          # noqa: BLE001
        return False


_PRINT_NOTE = re.compile(
    r"^\s*consolidated\s+|[\s,(\[–-]*\b(?:as\s+)?(?:amended|updated)\s+(?:as on|up\s*to|upto|till)\b.*$",
    re.I)


_AMENDED_IN = re.compile(r"(?:amend|substitut|insert|omitted|w\.\s?e\.\s?f|G\.?\s?S\.?\s?R)[^\n]{0,80}?"
                         r"\b(20\d{2})\b", re.I)


def amended_to(text: str) -> int:
    """The latest year an amendment noted in the text bears, 0 when it notes none. Two undated
    files of one Rule stood on a ministry's page, one current to 2015, one to 2024."""
    this_year = time.localtime().tm_year
    return max((y for y in map(int, _AMENDED_IN.findall(text or "")) if y <= this_year), default=0)


def one_print_each(kept):
    """Of the prints of ONE instrument (the original and its texts "as amended up to …"), the
    newest amended one, with the best score any of them earned. Three prints of one regulation
    are one law, and they took three of the lane's places. Pure; input order is kept."""
    groups: dict[str, list] = {}
    for k in kept:
        base = " ".join(re.findall(r"\w+", _norm_title(_PRINT_NOTE.sub("", k[1].title))))
        groups.setdefault(base or k[1].url, []).append(k)
    out = []
    for g in groups.values():
        best = min(g, key=lambda k: (not _CONSOLIDATED.search(k[1].title),
                                     -k[1].extra.get("amended_to", 0), content_key(k[1])))
        out.append((max(k[0] for k in g), *best[1:]))
    out.sort(key=lambda k: (-k[0], content_key(k[1])))
    return out


#: Written after the title of a text the regulator no longer applies, so a reader sees it.
PAST = " [withdrawn by the regulator]"
EARLIER = " [an earlier edition]"
_VALIDITY = {PAST: "NOT IN FORCE: the regulator lists this instrument as withdrawn.",
             EARLIER: "EARLIER EDITION: the regulator lists a newer one under the same name."}
_YEAR_WORD = re.compile(r"\b(?:19|20)\d{2}\b")


def _name_without_year(title: str) -> str:
    return " ".join(re.findall(r"[^\W\d_]+", _YEAR_WORD.sub("", _PRINT_NOTE.sub("", title or ""))
                               .casefold()))


def earlier_editions(rows: Sequence[Row], matched: Sequence[Row]) -> list[Row]:
    """The listing's rows that are an earlier edition of one that `matched`: the same name, an
    older year. An authority that re-makes its regulations every few years lists both, and an
    assessment dated between them cites the older. Pure."""
    def year(r: Row) -> int:
        return max((int(y) for y in _YEAR_WORD.findall(_PRINT_NOTE.sub("", r.title))), default=0)
    newest: dict[str, int] = {}
    for r in matched:
        name = _name_without_year(r.title)
        newest[name] = max(newest.get(name, 0), year(r))
    return [r for r in rows if 0 < year(r) < newest.get(_name_without_year(r.title), 0)]


def _relevance(hits: int) -> float:
    """0.62–0.90: above a web-search hit, below a statute the statute portal matched by name
    (the same band the other screened lanes use — `cn_gazette.score`, `wp_regulator`)."""
    return round(0.62 + 0.28 * min(1.0, hits / 8.0), 4) if hits > 0 else 0.0


def rank_screened(results, run_inds: Sequence[str]) -> list[tuple[float, Row, dict, str]]:
    """Screened rows that matched one of the run's indicators, best first. Pure.

    A term's weight is its IDF over the rows screened in this call: a phrase every regulation
    contains ("not less than", "information") says little about any one of them, and counting
    it flat let every long regulation saturate the score (measured on IFSCA, 2026-12-19: 21 of
    30 rows tied at the ceiling). Passage counts are capped at 2 per term. The weighted sum is
    scaled to the best row of the call and mapped onto 0.62–0.90; the title pre-rank breaks ties,
    then `content_key`. The IDF sum is exact (`fsum`): a fresh screen and the same screen
    read back from the cache list their terms in different orders.
    """
    import math
    rows = [(r, {i: ts for i, ts in ih.items() if i in run_inds}, m, pre)
            for r, ih, m, pre in results]
    n = max(1, len(rows))
    df: dict[str, int] = {}
    for _, mine, _, _ in rows:
        for t in {t for ts in mine.values() for t in ts}:
            df[t] = df.get(t, 0) + 1
    raw: list[tuple[float, Row, dict, str, float]] = []
    for r, mine, mode, pre in rows:
        if not mine:
            continue
        s = math.fsum(math.log((n + 1) / (df.get(t, 0) + 0.5)) * min(2, c)
                      for ts in mine.values() for t, c in ts.items())
        raw.append((max(s, 0.0), r, mine, mode, pre))
    top = max((x[0] for x in raw), default=0.0) or 1.0
    out = [(round(0.62 + 0.28 * (s / top) + 0.02 * pre, 4), r, mine, mode)
           for s, r, mine, mode, pre in raw]
    out.sort(key=lambda k: (-k[0], content_key(k[1])))
    return out


def _family(row: Row, economy: Economy) -> str | None:
    """What kind of document a row is: as its listing files it (`family:`), else as its title
    says, else as the headings above it in the register say, else what the listing mostly holds
    (`default_family:` — a register of circulars, whose rows are titled by subject alone)."""
    from ..rdtii.document_family import classify
    spec = row.extra.get("spec") or {}
    if spec.get("family"):
        return spec["family"]
    got = classify(row.title, economy.value)
    for head in reversed((row.extra.get("section") or "").split(" > ")):
        got = got or classify(head, economy.value)
    return got or spec.get("default_family")


def search_regulator_listing(client, src: dict, query: str, economy: Economy, indicators,
                             log: Log) -> list[DiscoveredDoc]:
    """Adapter entry point (`PortalEnumerator` signature). `query` is unused: the lane walks
    the regulator's listing and screens with its own per-indicator vocabulary."""
    from . import per_indicator as PI
    from ..rdtii.query_terms_i18n import is_wide
    if is_wide(indicators):                    # these subject words are those of pillars 6 and 7
        src = {k: v for k, v in src.items() if k != "title_topics"}
    name = src.get("name") or src.get("base_url") or "regulator"
    if not enabled():
        log(f"{TAG}: {name}: OFF (discovery_regulator_lanes=false)")
        return []
    base = src.get("base_url") or ""
    started = time.monotonic()
    budget = float(src.get("budget_s") or _DEFAULT_BUDGET_S)

    def out_of_time() -> bool:
        return time.monotonic() - started > budget

    pacer = _Pacer(float(src.get("min_interval_s") or _DEFAULT_MIN_INTERVAL))
    language = src.get("language") or "en"
    run_inds = [i.indicator_id for i in indicators]
    terms = indicator_terms(src, indicators, economy=economy.value)
    tkey = terms_key(terms)

    # 1. walk
    rows: list[Row] = []
    withdrawn: dict[str, Row] = {}             # rows the regulator lists as no longer in force
    requests = 0
    for spec in src.get("listings") or []:
        got, n = walk_listing(client, spec, base, pacer, log, out_of_time)
        requests += n
        if spec.get("withdrawn"):
            if not got:
                log(f"{TAG}: {name}: the list of withdrawn instruments did not arrive — "
                    f"a withdrawn one may be returned")
            for r in got:
                r.extra["spec"] = spec
                withdrawn.setdefault(r.url, r)
            continue
        for place, r in enumerate(got):
            r.extra["spec"], r.extra["place"] = spec, place
        rows.extend(got)
    by_url: dict[str, Row] = {}
    for r in rows:
        by_url.setdefault(r.url, r)
    gone = sum(1 for u in by_url if u in withdrawn)
    rows = [r for r in by_url.values() if r.url not in withdrawn]
    rows = rows[: int(src.get("max_rows") or _DEFAULT_MAX_ROWS)]
    walked = len(rows)
    min_year = src.get("min_year")
    if min_year:
        rows = [r for r in rows
                if (year_of(r.date or "") or year_of(r.title) or 9999) >= int(min_year)]
    from ..rdtii import instrument
    drop = (instrument.Status.DRAFT, instrument.Status.REPEALED, instrument.Status.COMMENTARY)
    rows = [r for r in rows if instrument.classify(r.title) not in drop]
    noise = sum(1 for r in rows if is_noise(r.title))
    rows = [r for r in rows if not is_noise(r.title)]
    blocked = [r for r in rows if not r.media_id and not _robots_ok(r.url)]
    rows = [r for r in rows if r not in blocked]

    # 2. pre-rank by title
    def in_order(some: list[Row]) -> list[tuple[float, Row]]:
        out = prerank(some, terms, run_inds, economy=economy.value, indicators=indicators)
        return by_topic(out, src["title_topics"]) if src.get("title_topics") else out

    ranked = in_order(rows)

    # 3. screen the best by full text (cached by URL). Reading gets at least half the budget
    # whatever the listing took: on 2026-12-25 the Reserve Bank's yearly index used all of its
    # 480 s, and the lane returned nothing although every text it needed was already stored.
    stop_at = max(started + budget, time.monotonic() + budget / 2)
    cache = _load()
    max_screen = PI.share(int(src.get("max_screen") or _DEFAULT_MAX_SCREEN), src, 10)
    title_only = (src.get("screen") or "text") == "title"
    screened_now = cached_hits = unreadable = failed = 0
    unscreened = 0
    learned = False                            # a cached record was completed from a held body
    refusing: dict[str, int] = {}              # host -> requests in a row it did not answer

    def screen(some: Sequence[tuple[float, Row]]) -> list[tuple[Row, dict, str, float]]:
        nonlocal requests, screened_now, cached_hits, unreadable, failed, unscreened, learned
        results: list[tuple[Row, dict, str, float]] = []
        for pre, r in some:
            rec = cache.get(r.url)
            if rec and (r.extra.get("spec") or {}).get("keep_oldest") and "since" not in rec:
                held = _held_text(rec.get("doc_url") or r.url)      # screened before the date was kept
                if held:
                    rec["since"], learned = issued_year(held), True
                else:
                    rec = None
            if rec and rec.get("v") == SCREEN_VERSION and rec.get("terms") == tkey and not title_only:
                cached_hits += 1
                results.append((r, rec.get("ind") or {}, rec.get("mode", "text"), pre))
                if rec.get("doc_url"):
                    r.extra["doc_url"] = rec["doc_url"]
                if rec.get("title"):
                    r.title = rec["title"]
                if "is_pdf" in rec:
                    r.extra["is_pdf"] = rec["is_pdf"]
                r.extra["pages"] = rec.get("pages", 0)
                r.extra["amended_to"] = rec.get("amended_to", 0)
                r.extra["since"] = rec.get("since")
                continue
            if title_only:
                results.append((r, screen_title(r.title, terms), "title", pre))
                continue
            if time.monotonic() > stop_at:         # what is stored is still used, above
                unscreened += 1
                continue
            url = r.url
            if r.media_id:
                url = _resolve_media(client, r, r.extra.get("spec") or {}, base, pacer, log)
                requests += 1
                if not url or not _robots_ok(url):
                    failed += 1
                    continue
            at = urllib.parse.urlsplit(url).netloc
            if refusing.get(at, 0) >= MAX_REFUSALS:
                failed += 1                        # a host that refuses is not asked a sixth time
                continue
            resp = pacer.get(client, url, log, tries=2)
            requests += 1
            refusing[at] = refusing.get(at, 0) + 1 if resp is None else 0
            if resp is None:
                failed += 1
                continue
            text = _pdf_text(resp.content) if _is_pdf(resp) else _html_text(resp.text)
            linked = (r.extra.get("spec") or {}).get("document_pattern")
            if not _is_pdf(resp) and (linked or len(text) < 3000):
                inner = embedded_document(resp.text, url)
                if linked:                         # the page only introduces its document
                    r.title = page_title(resp.text) or r.title
                    own = parse_html_listing(unescape_page(resp.text), url, linked)
                    inner = own[0].url if own else None
                    if inner is None and len(text) < 3000:      # and here there is none
                        failed += 1
                        continue
                if inner and _robots_ok(inner):
                    r2 = pacer.get(client, inner, log, tries=2)
                    requests += 1
                    if r2 is not None and _is_pdf(r2):
                        url, resp, text = inner, r2, _pdf_text(r2.content)
                    elif linked:                   # its document did not come: not the page instead
                        failed += 1
                        continue
            if readable(text, language):
                ind_hits, mode = screen_text(text, terms), "text"
                # A document's own title is part of it; a cover-page-only PDF still names itself.
                for k, v in screen_title(r.title, terms).items():
                    ind_hits.setdefault(k, {}).update({t: max(n, ind_hits.get(k, {}).get(t, 0))
                                                       for t, n in v.items()})
            else:
                ind_hits, mode = screen_title(r.title, terms), "title"
                unreadable += 1
            _seed(url, resp, log)
            r.extra["doc_url"] = url
            r.extra["is_pdf"] = _is_pdf(resp)
            r.extra["pages"] = _pages(resp.content) if _is_pdf(resp) else 0
            r.extra["amended_to"] = amended_to(text)
            cache[r.url] = {"v": SCREEN_VERSION, "terms": tkey, "ind": ind_hits, "mode": mode,
                            "doc_url": url, "title": r.title, "is_pdf": _is_pdf(resp),
                            "pages": r.extra["pages"], "amended_to": r.extra["amended_to"]}
            if (r.extra.get("spec") or {}).get("keep_oldest"):
                r.extra["since"] = cache[r.url]["since"] = issued_year(text)
            screened_now += 1
            results.append((r, ind_hits, mode, pre))
        return results

    results = screen(ranked[:max_screen])
    if screened_now or learned:
        _save(cache)                           # before anything below can fail

    # 4. keep, rank, attribute
    kept = few_of_a_register(one_print_each(rank_screened(results, run_inds)),
                             lambda r: r.extra.get("pages", 0),
                             lambda r: r.extra.get("since"))
    max_docs = int(src.get("max_docs") or _DEFAULT_MAX_DOCS)
    shown: list[str] = []
    common = boilerplate([r.title for _, r in ranked])

    def as_docs(some: list, note: str = "") -> list[DiscoveredDoc]:
        if src.get("title_topics"):
            some = [(s + _TOPIC_BONUS * bool(topic_count(r.title, src["title_topics"])), r, m, mode)
                    for s, r, m, mode in some]
            some.sort(key=lambda k: -k[0])
        # Consolidated prints first among equals, so the copy that is demoted is the bare one.
        some.sort(key=lambda k: not _CONSOLIDATED.search(k[1].title))
        out: list[DiscoveredDoc] = []
        for score, r, mine, mode in some:
            # A per-entity copy of an instrument already kept ranks below every distinct one —
            # the score is what the run's final cut sorts by, so the demotion has to live there.
            if note or amends_only(r.title) or \
                    any(near_duplicate(r.title, t, ignore=common) for t in shown):
                score -= 0.15
            else:
                shown.append(r.title)
            url = r.extra.get("doc_url") or r.url
            if url.startswith("wp-media:"):
                continue
            is_pdf = r.extra.get("is_pdf")
            if is_pdf is None:
                is_pdf = bool(re.search(r"\.pdf(?:$|[?#&])", url, re.I))
            d = portal.make_doc(economy, url, r.title + note, name, law_name=r.title,
                                fmt=DocFormat.PDF_TEXT if is_pdf else DocFormat.HTML,
                                score=round(min(0.95, score), 4))
            d.document_family = _family(r, economy) or d.document_family
            d.validity_note = _VALIDITY.get(note)
            for ind, ts in mine.items():
                for t in ts:
                    PI.attribute(d, PI.Term(t, (ind,)))
            out.append(d)
        out.sort(key=lambda d: -float(d.relevance_score or 0.0))
        return out

    # The lane's own cut keeps a floor per indicator (the same rule as the run's final cut), so
    # one indicator's long regulations cannot take every slot the lane brings.
    every = as_docs(kept)
    docs = PI.cap_with_floor(every, max_docs, run_inds)

    # 5. texts no longer in force, in places of their own ON TOP of `max_docs`
    past: list[DiscoveredDoc] = []
    if src.get("past_docs"):
        slots = PI.share(int(src["past_docs"]), src)
        have = {d.source_url for d in docs}
        # By their titles, over the whole listing: a copy of a newer text stands behind every
        # distinct instrument, so most of them were never among the rows read above.
        older = earlier_editions(rows, [r for _, r, _, _ in kept])
        read = screen(in_order(older)[: 3 * slots])
        past = [d for d in as_docs(one_print_each(rank_screened(read, run_inds)), EARLIER)
                if d.source_url not in have][:slots]
        since = int(src.get("past_since") or 0)
        old = [r for r in withdrawn.values()
               if (year_of(r.date or "") or 0) >= since and not is_noise(r.title)
               and (not src.get("title_topics") or topic_count(r.title, src["title_topics"]))
               and _robots_ok(r.url)]
        stop_at = max(stop_at, time.monotonic() + budget / 4)
        read = screen(in_order(old)[: PI.share(int(src.get("past_screen") or _DEFAULT_MAX_SCREEN), src, 6)])
        past += PI.cap_with_floor(as_docs(one_print_each(rank_screened(read, run_inds)), PAST),
                                  slots - len(past), run_inds) if slots > len(past) else []
        docs += past
    if screened_now or learned:
        _save(cache)
    host = urllib.parse.urlsplit(base).netloc
    log(f"{TAG} {host}: walked {walked} row(s) in {requests} request(s)"
        + (f", {len(blocked)} refused by robots.txt" if blocked else "")
        + (f", {gone} withdrawn by the regulator" if gone else "")
        + (f", {noise} not an instrument (news/tender/consultation)" if noise else "")
        + f"; screened {screened_now} now + {cached_hits} cached"
        + (f" ({unreadable} unreadable -> title only)" if unreadable else "")
        + (f", {failed} unreachable" if failed else "")
        + (f", {unscreened} NOT screened (time budget {budget:.0f}s; the ranking will change "
           f"when a later run reads them)" if unscreened else "")
        + f"; {len(kept)} matched pillar indicator(s); returning {len(docs)}"
        + (f" ({len(past)} no longer in force)" if past else "") + ": "
        + "; ".join(d.title[:50] for d in docs[:4]))
    return docs


# ─────────────────────────── India Code: subordinate legislation ───────────────────────────
#: India Code files every Rule/Regulation under its parent Act (`dc.identifier.act_name`), in
#: its own collection, with the PDF and DSpace's extracted text as bitstreams. Its search index
#: covers that text, so "this Act's Rules that say X" is ONE query on the publisher's own index.
_SUB_COLLECTIONS = ("RULE", "REGULATION")


#: What a word in the instrument's own title is worth against the same word in its text.
_OWN_TITLE_WEIGHT = 3.0


def _sub_query(acts: Sequence[str], phrase: str, collections: Sequence[str]) -> str:
    """One India Code query: the phrase in the Rule/Regulation collections — under the given
    Acts, or (no Acts) across the whole subordinate index."""
    from .adapter_india import ACT_NAME_FIELD
    coll = " OR ".join(f"dc.identifier.collection:{c}" for c in collections)
    if not acts:
        return f"({coll}) AND ({phrase})"
    act = " OR ".join('%s:"%s"' % (ACT_NAME_FIELD, a.replace('"', " ")) for a in acts)
    return f"({coll}) AND ({act}) AND ({phrase})"


def _bitstream_pdf(client, item: dict) -> str | None:
    """The ORIGINAL bundle's PDF of a DSpace item (two API calls)."""
    from .adapter_india import API
    api_calls = f"{API}/core/items/{item.get('uuid') or item.get('id')}"
    href = (((item.get("_links") or {}).get("bundles") or {}).get("href")
            or f"{API}/core/items/{item.get('uuid') or item.get('id')}/bundles")
    try:
        b = portal.json_of(client.get(href, headers={"Accept": "application/json"}))
        for bu in (b.get("_embedded") or {}).get("bundles") or []:
            if bu.get("name") != "ORIGINAL":
                continue
            bs = portal.json_of(client.get(bu["_links"]["bitstreams"]["href"],
                                           headers={"Accept": "application/json"}))
            for x in (bs.get("_embedded") or {}).get("bitstreams") or []:
                if str(x.get("name", "")).lower().endswith(".pdf"):
                    portal.law_asked(api_calls, lost=False)
                    return x["_links"]["content"]["href"]
    except Exception:                          # noqa: BLE001
        portal.law_asked(api_calls, lost=True)
        return None
    portal.law_asked(api_calls, lost=False)    # answered: the item has no PDF
    return None


#: "… Rules, 2021 - as on 22.10.2025", "… Rules, 2021 updated as on 6.4.2023": what follows the
#: Rules' own year tells the prints of one text apart.
_RULE_NAME = re.compile(r"^(?:the\s+)?(.*?\b(?:rules|regulations)\b[\s,.(]*(?:18|19|20)\d{2})\b(.*)$",
                        re.I | re.S)
_DMY = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-]((?:19|20)\d{2})\b")


def _rule_subject(title: str) -> str:
    """What names a Rule and every amendment of it alike: "The Chit (Accounts) Second Amendment
    Rules, 2019" and "Chapter IV - The Chit (Accounts) Rules, 2014" are both "chit accounts"."""
    t = re.sub(r"^.*?[–—-]\s+(?=the\b)", "", title or "", flags=re.I)
    m = re.match(r"(.*?)[\s(]*\b(?:(?:first|second|third|fourth|fifth|sixth)\s+)?"
                 r"(?:amendments?|rules?|regulations?)\b", t, re.I | re.S)
    words = re.findall(r"[a-z]+", (m.group(1) if m else t).lower())
    return " ".join(w for w in words if w not in ("the", "of", "and"))


def changes_rule(title: str, rule: str) -> bool:
    """`title` names an amendment of `rule`. Some are filed under the Rule's own name with the
    amending year ("… Rules, 2023" for Rules of 2005), so a later year says it too. Pure."""
    if _rule_subject(title) != _rule_subject(rule):
        return False
    def year(t: str) -> int:
        return max((int(y) for y in _YEAR_WORD.findall(t)), default=0)
    return amends_only(title) or 0 < year(rule) < year(title)


def one_rule_each(ranked: Sequence, title_of: Callable) -> list:
    """`ranked` with one entry per Rule: its latest dated print, in the best place any print held.
    India Code files each consolidated text of the intermediary rules as an item of its own, and
    five of them took five of sixteen places (2026-12-24)."""
    place: dict[str, int] = {}
    out: list[tuple[tuple, object]] = []
    for r in ranked:
        t = " ".join((title_of(r) or "").split())
        m = _RULE_NAME.match(t)
        key = re.sub(r"s\b|\W+", " ", (m.group(1) if m else t).lower())
        key = " ".join(key.split())
        dates = [(int(y), int(mo), int(d)) for d, mo, y in _DMY.findall(m.group(2) if m else "")]
        as_on = max(dates, default=(0, 0, 0))
        if not key or key not in place:
            place[key] = len(out)
            out.append((as_on, r))
        elif as_on > out[place[key]][0]:
            out[place[key]] = (as_on, r)
    return [r for _, r in out]


#: Rules about an authority's own posts and pay bind nobody outside it.
_STAFF_RULES = re.compile(r"\brecruitment\b|\bposts\b|\bsalary\b|\ballowances\b|"
                          r"\bconditions of service\b", re.I)


def in_turn(ranked: Sequence, run_inds: Sequence[str], weight: Callable) -> list:
    """`ranked` reordered so each indicator in turn puts forward its own best remaining entry.
    One summed weight let the indicator with the most common phrases take every place: on
    pillar 7 the record-keeping rules stood behind thirty rules matched by "cyber"."""
    queues = [sorted((r for r in ranked if weight(r, i) > 0), key=lambda r: -weight(r, i))
              for i in run_inds]
    out: list = []
    seen: set[int] = set()
    while any(queues):
        for q in queues:
            while q and id(q[0]) in seen:
                q.pop(0)
            if q:
                seen.add(id(q[0]))
                out.append(q.pop(0))
    return out + [r for r in ranked if id(r) not in seen]


def search_in_subordinate(client, src: dict, query: str, economy: Economy, indicators,
                          log: Log) -> list[DiscoveredDoc]:
    """Rules/Regulations screened by India Code's own full-text index with the run's
    per-indicator phrases, in two scopes per phrase:

      * under the Acts `in_dspace` found in THIS run (a common phrase — "books of account" —
        only means something inside the right Act), and
      * across the whole Rule/Regulation index (a rare phrase — "transfer of personal data" —
        finds its Rules even when the run's Act ranking put their parent Act ninth).

    and once by the instruments' OWN titles (`title_topics_by_indicator`): a Rule about keeping
    records is one search away whatever its parent Act ranked and however common its wording.

    Each hit is weighted by the phrase's rarity (`adapter_india.phrase_weight`), with a bonus
    when its parent Act is one the statute lane scored. Must be listed AFTER the `in_dspace`
    source (it reads that lane's per-run state); alone it returns nothing and says why."""
    from . import adapter_india as A
    from . import per_indicator as PI
    name = src.get("name") or "India Code (subordinate legislation)"
    if not enabled():
        log(f"{TAG}: {name}: OFF (discovery_regulator_lanes=false)")
        return []
    state = A._run_state(client)
    acts = [a for a, _ in state["score"].most_common(int(src.get("max_acts") or 8))]
    if not acts:
        log(f"{TAG}: {name}: no Act found by the India Code lane in this run — nothing to "
            f"follow (is `in_dspace` listed before this source?)")
        return []
    run_inds = [i.indicator_id for i in indicators]
    terms = [t for t in indicator_terms(src, indicators, all_pillars=False)
             if t.indicator in run_inds]
    # Round-robin across indicators so a cap never starves one.
    per: dict[str, list[IndTerm]] = {}
    for t in terms:
        per.setdefault(t.indicator, []).append(t)
    order: list[IndTerm] = []
    for k in range(max((len(v) for v in per.values()), default=0)):
        for ind in run_inds:
            if k < len(per.get(ind, [])):
                order.append(per[ind][k])
    order = order[: int(src.get("max_queries") or 30)]
    colls = tuple(src.get("collections") or _SUB_COLLECTIONS)
    found: dict[str, dict] = {}       # handle -> {item, weight, ind: {term: 1}}
    requests = 0
    scopes = (acts, []) if src.get("whole_index", True) else (acts,)
    asks = [(t, sc, A.as_phrase(t.text), 1.0) for t in order for sc in scopes]
    asks += [(IndTerm(ind, topic), [], f'dc.title:("{topic}")', _OWN_TITLE_WEIGHT)
             for ind in run_inds
             for topic in (src.get("title_topics_by_indicator") or {}).get(ind) or ()]
    for t, scope, phrase, worth in asks:
        try:
            total, items = A._objects(A._get(client, "/discover/search/objects",
                                             query=_sub_query(scope, phrase, colls),
                                             dsoType="item", size=40))
            requests += 1
        except Exception as exc:               # noqa: BLE001 — one dead query is not fatal
            log(f"[discovery] in_subordinate: query failed ({type(exc).__name__}) "
                f"for {phrase[:60]!r}")
            continue
        w = A.phrase_weight(total) * worth
        for it in items:
            if A._md(it, "dc.identifier.collection") not in colls:
                continue
            if not A.is_central(it):
                continue
            if A._md(it, "dc.identifier.repealed", "dc.identifier.act_repealed") == "true":
                continue
            h = it.get("handle") or ""
            if not h:
                continue
            rec = found.setdefault(h, {"item": it, "w": 0.0, "ind": {}, "by": {}})
            add = w * (1.0 + 0.1 * min(10, state["score"].get(A.act_name(it), 0)))
            rec["w"] += add
            rec["by"][t.indicator] = rec["by"].get(t.indicator, 0.0) + add
            rec["ind"].setdefault(t.indicator, {})[t.text] = 1
    ranked = sorted(found.values(), key=lambda r: -r["w"])
    from ..rdtii import instrument
    keep = [r for r in ranked if instrument.classify(A._md(r["item"], "dc.title")) not in
            (instrument.Status.DRAFT, instrument.Status.REPEALED)]
    keep = [r for r in keep if not _STAFF_RULES.search(A._md(r["item"], "dc.title"))]
    keep = [r for r in keep if not amends_only(A._md(r["item"], "dc.title"))]
    keep = one_rule_each(keep, lambda r: A._md(r["item"], "dc.title"))
    keep = in_turn(keep, run_inds, lambda r, i: r["by"].get(i, 0.0))
    docs: list[DiscoveredDoc] = []

    def fill(some: Sequence[dict], limit: int, behind: float = 0.0) -> None:
        nonlocal requests
        full = len(docs) + limit
        for rec in some[: 2 * limit]:          # an item without a readable PDF takes no place
            if len(docs) >= full:
                break
            it = rec["item"]
            pdf = _bitstream_pdf(client, it)
            requests += 2
            if not pdf:
                continue
            title = A._md(it, "dc.title") or it.get("name") or ""
            score = _relevance(sum(len(v) for v in rec["ind"].values()) * 2) - behind
            d = portal.make_doc(economy, pdf, title, name, law_name=title,
                                fmt=DocFormat.PDF_TEXT, score=round(score, 4))
            for ind, ts in rec["ind"].items():
                for term in ts:
                    PI.attribute(d, PI.Term(term, (ind,)))
            docs.append(d)

    fill(keep, PI.share(int(src.get("max_docs") or 8), src, 4))
    # India Code never works an amendment into the Rule it changes, so the Rule alone is the text
    # as first made. Its amendments are asked for by its name, one request a Rule, and returned in
    # places of their own ON TOP of `max_docs`, one Rule after another (2026-12-27).
    extra = PI.share(int(src.get("amendment_docs") or 0), src)
    per_rule: list[list[dict]] = []
    for d in list(docs) if extra else ():
        title = d.law_name or d.title
        subject = _rule_subject(title)
        if len(subject.split()) < 2 or _DMY.search(title):     # "… as on 22.10.2025": worked in
            continue
        try:
            _, items = A._objects(A._get(
                client, "/discover/search/objects", dsoType="item", size=40,
                query=_sub_query((), f"dc.title:({' AND '.join(subject.split())})", colls)))
            requests += 1
        except Exception:                      # noqa: BLE001 — the Rule itself still stands
            continue
        same = [it for it in items if A.is_central(it) and changes_rule(A._md(it, "dc.title"), title)]
        same.sort(key=lambda it: A._md(it, "dc.date.issued", "dc.date") or "", reverse=True)
        of_rule = {i: {t: 1 for t in d.found_by_terms or [subject]} for i in d.found_by_indicators}
        per_rule.append([{"item": it, "ind": of_rule} for it in same])
    turns = [q[k] for k in range(max(map(len, per_rule), default=0)) for q in per_rule if k < len(q)]
    fill(turns, extra, behind=0.15)
    log(f"[discovery] in_subordinate: India Code Rules/Regulations, {len(acts)} found Act(s) "
        f"({'; '.join(a[:40] for a in acts[:3])}…) + whole index: {len(order)} phrase(s) and "
        f"{len(asks) - len(order) * len(scopes)} title subject(s), "
        f"{requests} "
        f"request(s), {len(found)} Rule/Regulation item(s) matched; returning {len(docs)}: "
        + "; ".join(d.title[:50] for d in docs[:4]))
    return docs


# Both walk their own listing / index and ignore `query`: once per source, not once per term.
portal.register("regulator_listing", search_regulator_listing, enumerates_portal=True)
portal.register("in_subordinate", search_in_subordinate, enumerates_portal=True)
