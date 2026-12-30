"""The mechanics every portal adapter shares.

Six economies get a portal-native lane in this phase, written by six separate hands. What
they have in common is not the portal — it is the fetching: a robots check that treats a
refusal as an answer, a backoff that understands a portal's own idea of "slow down", and one
way to build a DiscoveredDoc. Kept here so that a defect in any of the three is fixed once.

The precedent is Malaysia: `lom.agc.gov.my/robots.txt` answers HTTP 500, the fetcher read
"unreadable" as "disallowed", and every statute PDF on the primary portal was skipped in
silence. `robots.UNREACHABLE_OVERRIDE` now carries that carve-out (RFC 9309 §2.3.1.4:
a server error is not a refusal). One import, and no adapter has to remember it.
"""
from __future__ import annotations

import hashlib
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Callable, Protocol
from urllib.parse import urlsplit

from ..config import settings
from ..schemas import DiscoveredDoc, DiscoveryTag, DocFormat, Economy
from . import clearance, robots, run_requests

Log = Callable[[str], None]

#: Adapter name (as written in data/sources.yaml `adapter:`) -> callable.
_REGISTRY: dict[str, "PortalEnumerator"] = {}

#: Adapter name -> True when the callable walks the WHOLE portal on every call and ignores
#: its `query` argument (sg_sso, tl_gazette, la_gazette, th_law_api -- each says so in its own
#: module docstring). Absent/False is the safe default: an adapter not declared here is
#: assumed to consume `query` and must still be called once per query term.
_ENUMERATES_PORTAL: dict[str, bool] = {}


class PortalEnumerator(Protocol):
    """The one shape `discovery.discover_live` dispatches on.

    Deliberately identical to the signature the existing `_search_au_api`,
    `_search_my_catalogue`, `_search_in_dspace` and `_search_mn_legalinfo` already have, so
    the dispatch table stays one line and an adapter written to this protocol is
    indistinguishable to the caller from one written before it existed.
    """

    def __call__(self, client, src: dict, query: str, economy: Economy,
                 indicators: list, log: Log) -> list[DiscoveredDoc]:
        ...


def register(name: str, fn: "PortalEnumerator", *, enumerates_portal: bool = False) -> None:
    """Register a portal adapter under `name`.

    `enumerates_portal=True` is a property of how the adapter WORKS, not of the portal's YAML
    configuration -- it says the callable walks the whole portal on every call and ignores
    `query`. `discover_live`'s dispatch reads this back via `enumerates_portal(name)` to call
    such an adapter once per SOURCE instead of once per query term: for a source with no query
    override, that fallback is the generated ~52-term generic list, and 52 full portal crawls
    is the difference between a ~3-minute run and a multi-hour one (measured against
    Timor-Leste: ~183.5s standalone vs. ~2h40m at 52x). A YAML flag would risk disagreeing
    with the code it describes -- exactly the class of silent defect this phase exists to
    remove -- so the declaration lives here, next to the function it describes.
    """
    _REGISTRY[name] = fn
    _ENUMERATES_PORTAL[name] = enumerates_portal


def get_adapter(name: str):
    return _REGISTRY.get(name)


def enumerates_portal(name: str | None) -> bool:
    """True when the adapter registered under `name` walks the whole portal per call and
    ignores `query` (declared via `register(..., enumerates_portal=True)`).

    False for any name not found here -- including one dispatched through
    `discovery._ADAPTERS` rather than this registry (au_api, my_catalogue, in_dspace,
    mn_legalinfo all genuinely consume `query`) -- so an adapter that never opted in keeps
    being called once per query term, which is what the round-robin budget merge assumes.
    """
    return _ENUMERATES_PORTAL.get(name, False)


def headers() -> dict:
    return {
        "User-Agent": settings.crawl_user_agent,
        "Accept-Language": settings.crawl_accept_language,
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    }


def _allowed(url: str, log: Log) -> bool:
    """robots.txt, honoured. Separated out so tests can drive portal_get without a network
    round-trip for robots, and so a refusal is logged in one place with its reason."""
    ok, why = robots.allowed(url, settings.crawl_user_agent)
    if not ok:
        log(f"[portal] robots refuses {url[:90]} — {why}")
        if "unreadable" in why:            # the host did not answer; not a rule it gave us
            count(url, True)
    return ok


def list_allowed(url: str, log: Log) -> bool:
    """`_allowed` for a lane that keeps what it lists for the life of the process and starts with
    `url`: a host whose robots.txt could not be read lost this lane its whole list."""
    before = ledger().pages.get(_host(url), [0, 0])[1]
    ok = _allowed(url, log)
    if not ok and ledger().pages.get(_host(url), [0, 0])[1] > before:
        ledger().lists_lost.add(_host(url))
        ledger().heard.add(url)
        _KEPT_FAILURES[url] = True
    return ok


#: url -> (monotonic time stored, response). See `settings.discovery_page_memo_seconds`.
_MEMO: dict[str, tuple[float, object]] = {}


def memoized(url: str) -> bool:
    """True when `portal_get(..., memo=True)` would answer `url` without the network -- so an
    adapter can skip the politeness pause it only owes the portal before a REAL request."""
    ttl = settings.discovery_page_memo_seconds
    hit, run = _MEMO.get(url), run_requests.active()
    if hit is not None and run and hit[0] >= run.began:
        return True                            # read by this run, however long ago
    return bool(ttl > 0 and hit is not None and time.monotonic() - hit[0] <= ttl)


def clear_memo() -> None:
    _MEMO.clear()


def forget(url: str) -> None:
    """Drop one memoised page -- for a 200 the caller has judged to be a refusal (SSO's empty
    browse window), which must be asked again rather than replayed."""
    _MEMO.pop(url, None)
    if run_requests.active():
        run_requests.active().drop(url)


# A JS interstitial served INSTEAD of the page — the body is present and well-formed, so
# every "did I get content?" check passes, and the parser then finds no laws in it.
#
# Found 2026-09-14: `sso.agc.gov.sg` answers a burst with HTTP 202 and 2,432 bytes of AWS WAF
# challenge. The rule here used to read "202 with an EMPTY body is a throttle, 202 WITH content
# is a real response", which was true when it was written (2026-08-01) and is not true now: the
# throttle grew a body. A Singapore pillar-7 run then discovered SEVEN documents instead of
# twenty-two, extracted 434 provisions instead of 5,276, exported a clean CSV and logged nothing
# at all — while the web-search lane in the same run reported its own 202s loudly. Discovery is
# the primary lane for ten of eleven economies, so a silent short read here is the most
# expensive silence in the pipeline.
_CHALLENGE_MARKS = (
    "awswafcookiedomainlist", "gokuprops", ".awswaf.com",      # AWS WAF (SSO)
    "cf-browser-verification", "cdn-cgi/challenge-platform",    # Cloudflare
    "challenges.cloudflare.com", "cf-chl-", "<title>just a moment",
    "_incapsula_resource", "distil_r_captcha",                  # Imperva / Distil
)


_INVISIBLE_RE = re.compile(r"<(script|style|noscript|template)\b.*?</\1\s*>|<!--.*?-->",
                           re.I | re.S)
#: Either one is more than any interstitial carries.
_PAGE_LINKS, _PAGE_WORDS = 20, 300
#: Scripts written without spaces: `split()` sees a whole Chinese statute as a few words.
_NO_SPACE_RE = re.compile(r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff]")


def reads_as_a_page(body: str) -> bool:
    """True when the page has text to read or links to follow."""
    seen = _INVISIBLE_RE.sub(" ", body or "")
    if len(re.findall(r"<a\s[^>]*href", seen, re.I)) >= _PAGE_LINKS:
        return True
    text = re.sub(r"<[^>]*>", " ", seen)
    return len(text.split()) + len(_NO_SPACE_RE.findall(text)) // 2 >= _PAGE_WORDS


def looks_like_a_challenge(body: str) -> bool:
    """True when a body is a bot-check interstitial rather than the page that was asked for.

    Deliberately NOT a size heuristic: a short page can be a real short page, and a challenge
    can be padded. It matches the vendor's own client-side marker — and then asks whether the
    page says anything besides. The marker alone stopped being proof on 2026-12-22: SSO
    answered its Act index with HTTP 200 and 1,824,949 bytes that carry the marker in the head
    (the vendor's script on an ordinary page). Read as a challenge, the full index was thrown
    away and requested again six times in a row, and THAT burst drew the real challenge (HTTP
    202, 2,432 bytes). An interstitial has a sentence or two to read and nothing to follow.
    """
    body = body or ""
    head = re.sub(r"<title>\s+", "<title>", body[:20000].lower())
    return any(m in head for m in _CHALLENGE_MARKS) and not reads_as_a_page(body)


# ── what ONE run asked for and did not get ──────────────────────────────────────────────────
#
# Two runs can be under way in one process (the dashboard's worker threads). The counts were
# process-wide, so a run was marked incomplete because of the other one's failures. Each run now
# opens its own ledger and everything on its thread writes there. A ContextVar and not a global
# on purpose, the opposite of `metering`: a run searches and fetches on its own thread, and the
# worker threads it starts only extract and grade. Code that asks a portal from a worker thread
# must hand it `contextvars.copy_context()`, or its failures land in the ledger of no run.

@dataclass
class Ledger:
    pages: dict[str, list[int]] = field(default_factory=dict)  # host -> [asked, never answered]
    missed_docs: dict[str, tuple[str, str]] = field(default_factory=dict)  # see fetch.why_missing
    #: Hosts whose list of laws hangs on ONE request (Malaysia's catalogue) that did not arrive.
    lists_lost: set[str] = field(default_factory=set)
    #: Laws whose text the SEARCH itself asks for (India, Mongolia, Thailand): url -> not received.
    #: They never reach the fetch stage, so nobody else can say they are missing.
    laws: dict[str, bool] = field(default_factory=dict)
    #: Hosts of the economy's own statute portals, as opposed to a regulator's extra listing.
    main: set[str] = field(default_factory=set)
    #: A statute portal that did not answer -> the official host that supplied its laws instead.
    stood_in: dict[str, str] = field(default_factory=dict)
    in_main_lane: bool = False                                 # set by discovery per source
    heard: set[str] = field(default_factory=set)               # see `still_missing`


#: What is asked outside any run (tools, the precompute path) is counted here, for nobody.
_NO_RUN = Ledger()
_LEDGER: ContextVar[Ledger] = ContextVar("veritrade_run_ledger", default=_NO_RUN)


def open_ledger() -> Ledger:
    """A fresh ledger for the run starting on this thread; replaces the previous run's."""
    new = Ledger()
    _LEDGER.set(new)
    return new


def ledger() -> Ledger:
    return _LEDGER.get()


def answers() -> dict[str, tuple[int, int]]:
    """host -> (pages this run asked for, pages the host refused or never answered)."""
    return {h: (n[0], n[1]) for h, n in ledger().pages.items()}


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def count(url: str, missed: bool) -> None:
    """One question put to a portal while searching (however often it was retried), and whether
    the answer never came. Every adapter's requests come through here, by `portal_get`, by
    `counted`, or directly."""
    led = ledger()
    if run_requests.replayed():                # asked, and counted, by an earlier pass
        return
    n = led.pages.setdefault(_host(url), [0, 0])
    n[0] += 1
    n[1] += bool(missed)
    if led.in_main_lane:
        led.main.add(_host(url))


def list_lost(url: str) -> None:
    """A whole list of laws did not arrive: the one request that carries it failed, or the lane
    could not be opened at all."""
    count(url, True)
    ledger().lists_lost.add(_host(url))


def law_asked(url: str, lost: bool) -> None:
    """The search asked for the text of this law. A later success clears an earlier failure."""
    ledger().laws[url] = bool(lost)


def robots_refused(url: str, why: str, whole_list: bool = False) -> None:
    """For an adapter that asks robots.txt itself. A rule the host gave us is an answer; a host
    that could not even say its rules did not answer."""
    if "unreadable" in why:
        (list_lost if whole_list else lambda u: count(u, True))(url)


class Unanswered(RuntimeError):
    """The portal sent something, and it is not the answer."""


def not_a_challenge(resp):
    """`resp`, unless its body is a bot check served in place of the page."""
    if looks_like_a_challenge(resp.text):
        raise Unanswered(f"bot check (HTTP {resp.status_code})")
    return resp


def json_of(resp):
    """The JSON of an API answer. An error status is not one, though its body may parse."""
    if getattr(resp, "status_code", 200) >= 400:
        raise Unanswered(f"HTTP {resp.status_code}")
    return resp.json()


#: Failed answers an adapter keeps for the life of the process, as it keeps the good ones: key ->
#: whether a whole list was lost. A later run is served the gap without a request, so it has to
#: be told (`still_missing`).
_KEPT_FAILURES: dict[str, bool] = {}


def counted(url: str, read: Callable[[], object], *, whole_list: bool = False,
            keep: bool = False):
    """`read()`, counted: for an adapter that makes its own request. `read` returns what was
    asked for and raises when it did not get it; the exception goes on to the caller."""
    try:
        out = read()
    except Exception:
        (list_lost if whole_list else lambda u: count(u, True))(url)
        if keep:
            _KEPT_FAILURES[url] = whole_list
            ledger().heard.add(url)
        raise
    count(url, False)
    _KEPT_FAILURES.pop(url, None)
    return out


def still_missing(url: str) -> None:
    """Call when serving something kept from an earlier request made under `counted(url,
    keep=True)`: if that request failed, this run lacks the answer too. Said once per run."""
    whole, led = _KEPT_FAILURES.get(url), ledger()
    if whole is None or url in led.heard:
        return
    led.heard.add(url)
    (list_lost if whole else lambda u: count(u, True))(url)


#: Addresses that answered "no such page" to every attempt of one `portal_get` in this process.
_GONE: set[str] = set()


def is_gone(url: str) -> bool:
    """The portal said this page does not exist, as opposed to not answering. A lane that keeps
    what it has read can keep this too, instead of asking the same dead link every run."""
    return url in _GONE


def portal_get(client, url: str, log: Log, tries: int = 4, memo: bool = False, **kw):
    """Portal-friendly GET. Returns the response, or None when the portal never answered.

    Backs off exponentially, and treats a 202 with an EMPTY body as a throttle rather than a
    result: that is Singapore's SSO saying "slow down" — it does not use 429 (verified
    2026-08-01, the same behaviour `backend/corpus/catalogue._get` was written for). A 202
    WITH content is a real response and is returned as-is.

    `memo=True` is for QUERY-INDEPENDENT index pages only (a portal's browse list, a gazette's
    index): a 200 is kept in memory for `settings.discovery_page_memo_seconds`, so the second
    pillar of a two-pillar run does not re-crawl what the first read a minute ago. Only plain
    GETs with no extra arguments are memoised -- the URL must be the whole identity.
    """
    use_memo = memo and not kw and settings.discovery_page_memo_seconds > 0
    if use_memo and memoized(url):
        return _MEMO[url][1]
    if not _allowed(url, log):
        # `_allowed` already logs the robots.txt reason in production; this line exists so a
        # test driving `portal_get` with `_allowed` replaced (no network, no robots.txt) still
        # sees a "why" in the log rather than a silent None.
        log(f"[portal] robots refused {url[:90]} — not fetched")
        return None
    delay = settings.crawl_delay_seconds
    status = 0
    if run_requests.holds(client, url):
        tries = 1                              # kept from an earlier pass: asking again is no use
    for attempt in range(tries):
        try:
            cleared = clearance.headers_for(url, log)
            r = client.get(url, **({**kw, "headers": {**(kw.get("headers") or {}), **cleared}}
                                   if cleared else kw))
            status = r.status_code
            if r.status_code in (200, 202) and r.content:
                # A challenge body is not an answer, whatever the status code says. Checked
                # BEFORE the memo on purpose: SSO's challenge arrives as 202 and would escape
                # it, but Cloudflare's arrives as 200, and memoising one would replay a
                # throttled read for the whole memo window instead of retrying it.
                if looks_like_a_challenge(r.text):
                    clearance.forget(_host(url))
                    log(f"[portal] BOT CHALLENGE ({r.status_code}, {len(r.content)} bytes) "
                        f"— the portal is throttling, not answering "
                        f"(attempt {attempt + 1}/{tries}) {url[:80]}")
                else:
                    if use_memo and r.status_code == 200:
                        _MEMO[url] = (time.monotonic(), r)
                    count(url, False)
                    return r
            else:
                log(f"[portal] {r.status_code} len={len(r.content)} "
                    f"(attempt {attempt + 1}/{tries}) {url[:90]}")
        except Exception as e:  # noqa: BLE001 — network flake; retry, then give up
            status = 0
            log(f"[portal] {type(e).__name__} (attempt {attempt + 1}/{tries}) {url[:90]}")
        if attempt + 1 < tries:
            time.sleep(delay)
            delay *= 2.5
    if status in (404, 410):
        _GONE.add(url)
    # A dead link is an answer, and so is 204: pravo.gov.ru says "no title matches" with it.
    count(url, status not in (204, 404, 410))
    # Say it once, in the words the run's own error surface uses. A portal that refused us is
    # not an economy without law, and the difference has to survive into the log.
    log(f"[error] portal did not answer after {tries} attempts: {url[:90]} — this lane's "
        f"coverage is INCOMPLETE, and that is not evidence the economy has no such law")
    return None


def doc_id(economy: str, source_url: str) -> str:
    """The SAME id discovery already computes.

    Live-mode dedup keys on doc_id, so an adapter using a different scheme would make its
    documents look distinct from the same document reached by an existing lane, and both
    would be fetched, extracted and graded. Pinned by a test.
    """
    return f"{economy}-" + hashlib.sha1(source_url.encode()).hexdigest()[:10]


def make_doc(economy: Economy, url: str, title: str, portal_name: str, *,
             fmt: DocFormat | None = None, law_number: str | None = None,
             law_name: str | None = None, score: float = 1.0,
             amendment_date: str | None = None) -> DiscoveredDoc:
    """Build a DiscoveredDoc with the format inferred from the URL unless stated.

    `score` defaults to 1.0 because a portal-native hit is a match on the portal's OWN index —
    unlike a web-search hit, which is ranked later by content. An adapter that can rank its
    own results (Mongolia ranks by principal-statute-then-size) passes its own score.
    """
    if fmt is None:
        fmt = DocFormat.PDF_TEXT if url.lower().split("?")[0].endswith(".pdf") else DocFormat.HTML
    return DiscoveredDoc(
        doc_id=doc_id(economy.value, url), economy=economy, title=(title or url)[:200],
        source_url=url, portal=portal_name, fmt=fmt, relevance_score=score,
        discovery_tag=DiscoveryTag.NEW, law_number=law_number, law_name=law_name,
        amendment_date=amendment_date)


# ── ranking a candidate from its TITLE alone ────────────────────────────────────────────────
#
# Discovery ranks before it fetches, so a portal-native adapter has only the title. The two
# helpers below are shared by every such adapter so the ranking cannot drift per economy, and
# so the defect they replace cannot come back in one adapter while being fixed in another.
#
# WHAT THEY REPLACE. Six adapters used to reach into `discovery._score`, which counts how many
# of an indicator's `query_terms` appear in the text. Those terms are OPERATIVE PROVISION
# phrases and all forty-three of pillar 6's are multi-word, so a title matched none of them:
# measured 2026-09-11, "Personal Data Protection Act 2012" and "Animals and Birds Act 1965"
# both scored 0.000, and with the adapter's constant base weight added, all 524 of Singapore's
# current Acts tied at exactly 0.4000. `list.sort` is stable, so a constant key preserves input
# order, and `_cap`'s trim to `discovery_max_docs` kept the first twenty-two in SSO's own
# alphabetical browse order -- twenty-two Acts starting with "A", with the PDPA, the
# Cybersecurity Act and the Companies Act all dropped. See `backend/rdtii/title_terms.py`.

#: Scripts written without spaces between words (Thai, Lao, Chinese).
_NO_SPACES = re.compile(r"[\u0e00-\u0eff\u3400-\u9fff]")


def title_relevance(title: str, indicators, *, economy: str | None = None) -> float:
    """0.0-1.0: how much this TITLE looks like the name of a law relevant to `indicators`.

    Two signals, deliberately in this order:

    1. A NAME FRAGMENT hit ("personal data protection act", "criminal procedure code",
       个人信息保护, ข้อมูลส่วนบุคคล). These are contiguous title substrings by construction --
       `keywords.INDICATOR_SEARCH_TERMS[...]["name"]` was written that way for AU's name-only
       OData API -- so a hit is strong evidence and several hits are stronger. Saturates at
       three so a long omnibus title cannot outrank a precise one indefinitely.
    2. DISTINCTIVE WORD coverage over the same vocabulary, as a tie-break only. Without it
       every Act that matches no fragment ties again, which is the original defect in miniature:
       ties hand the ordering back to the portal's arrival order.

    Returns 0.0 when nothing matches -- an honest "this title says nothing about the topic",
    which the caller is free to combine with its own base weight.
    """
    from ..rdtii import title_terms as T
    from ..rdtii.query_terms_i18n import is_wide
    blob = T.normalise(title)
    if not blob:
        return 0.0
    frags = [T.normalise(f) for f in T.name_fragments(indicators)]
    frags += [T.normalise(f) for f in T.native_fragments(economy, indicators)]
    frags = [f for f in dict.fromkeys(frags) if f]
    if not frags:
        return 0.0
    # The other pillars' topics can be one short word: it must start a word of the title ("paten",
    # patent, is inside "kabupaten", regency).
    word_start = is_wide(indicators)

    def _in_title(f: str) -> bool:
        return f" {f}" in f" {blob}" if word_start and not _NO_SPACES.match(f) else f in blob

    hits = sum(1 for f in frags if _in_title(f))
    phrase = min(1.0, hits / 3.0)
    vocab = {w for f in frags for w in f.split() if len(w) > 3}
    words = sum(1 for w in vocab if _in_title(w)) / len(vocab) if vocab else 0.0
    # CJK/Thai/Lao fragments do not split into words, so `vocab` is empty or unhelpful there;
    # the phrase term carries the whole signal in that case, which is correct for those scripts.
    return round(min(1.0, 0.80 * phrase + 0.20 * min(1.0, words * 4)), 4)
