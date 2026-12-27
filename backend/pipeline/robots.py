"""robots.txt, enforced — not merely read for its Sitemap line.

Until now the only code that touched robots.txt was `corpus/regulator.py`, and it read the
file to HARVEST the `Sitemap:` directive. Nothing anywhere checked a `Disallow`. That is a
compliance gap rather than a bug in the ordinary sense: every fetch succeeded, no test failed,
and the README section the final round requires — "robots.txt respected | yes | file:line" —
could not have been filled in honestly.

It also stopped being theoretical the moment the live-test nine were probed. Three of those
portals carry rules that bite exactly where we want to go:

  publication.pravo.gov.ru   Disallow: /File   ← where the document bodies live
  adilet.zan.kz              Disallow: /*/search/, /*/list/docs/, /*/archive/
  peraturan.bpk.go.id        Disallow: / for nine NAMED agents (ClaudeBot, GPTBot, CCBot …)
                             while the wildcard group is Allow: / with
                             Content-Signal: search=yes, ai-train=no, use=reference

The last one is why matching has to be done properly rather than by searching the file for the
word "Disallow". VeriTrade sends `VeriTrade-Research/0.2` and falls in the wildcard group, so
it is permitted where a general-purpose AI crawler is not — and the difference is entirely in
which group the parser selects. Getting that wrong in the cautious direction loses an economy;
getting it wrong in the other direction breaks a promise we make in writing.

Rules implemented, per RFC 9309:
  * the MOST SPECIFIC matching user-agent group wins, and `*` is used only if no named group
    matches. Group selection is by longest matching product token, case-insensitive.
  * within the chosen group, the LONGEST matching path rule wins, and Allow beats Disallow on
    an equal-length tie — so `Allow: /docs/` genuinely carves an exception out of
    `Disallow: /`.
  * `*` and `$` wildcards in paths are honoured.
  * an empty `Disallow:` grants, an empty file grants, and a 4xx grants. A 5xx or a network
    failure DENIES, because "the server could not tell us the rules" is not permission. Where
    that state PERSISTS, §2.3.1.4 provides for proceeding, and `UNREACHABLE_OVERRIDE` is that
    provision written down with a date and its evidence rather than assumed.
  * `Crawl-delay` is read and reported, so a host asking for more space than our default gets
    it instead of being overridden by our own setting.

One deliberate non-goal: this never fetches on the caller's behalf and never raises. It
answers a question. The fetcher decides what to do with the answer, and logs it.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from urllib.parse import unquote, urlparse

from ..config import settings
from . import tls

_CACHE: dict[str, "Robots"] = {}          # host → parsed rules
_TTL_SECONDS = 3600.0


@dataclass
class Rule:
    allow: bool
    pattern: str

    def matches(self, path: str) -> bool:
        return bool(_compile(self.pattern).match(path))

    @property
    def weight(self) -> int:
        """Longest-match wins; a trailing $ counts as the character it anchors."""
        return len(self.pattern)


@dataclass
class Group:
    agents: list[str] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    crawl_delay: float | None = None


@dataclass
class Robots:
    groups: list[Group] = field(default_factory=list)
    fetched_at: float = 0.0
    #: True when we could not read the file for a reason that is not "it is absent".
    unknown: bool = False
    source: str = ""

    def _group_for(self, user_agent: str) -> Group | None:
        """The most specific group whose product token appears in our user agent."""
        ua = user_agent.lower()
        best: tuple[int, Group] | None = None
        star: Group | None = None
        for g in self.groups:
            for a in g.agents:
                if a == "*":
                    star = star or g
                elif a and a in ua and (best is None or len(a) > best[0]):
                    best = (len(a), g)
        return best[1] if best else star

    def allowed(self, url: str, user_agent: str | None = None) -> bool:
        if self.unknown:
            return False                       # no rules readable → not permission
        ua = user_agent or settings.crawl_user_agent
        group = self._group_for(ua)
        if group is None:
            return True                        # a file that names no applicable group grants
        path = _path_of(url)
        winner: Rule | None = None
        for r in group.rules:
            if not r.pattern:                  # "Disallow:" with an empty value grants all
                continue
            if r.matches(path) and (
                    winner is None
                    or r.weight > winner.weight
                    # equal length: Allow wins, so an exception can be carved out of Disallow: /
                    or (r.weight == winner.weight and r.allow and not winner.allow)):
                winner = r
        return winner.allow if winner else True

    def delay_for(self, user_agent: str | None = None) -> float | None:
        group = self._group_for(user_agent or settings.crawl_user_agent)
        return group.crawl_delay if group else None


def _path_of(url: str) -> str:
    p = urlparse(url)
    path = unquote(p.path) or "/"
    return f"{path}?{p.query}" if p.query else path


_RE_CACHE: dict[str, re.Pattern] = {}


def _compile(pattern: str) -> re.Pattern:
    """robots path pattern → regex. Only * and $ are special; everything else is literal."""
    if pattern in _RE_CACHE:
        return _RE_CACHE[pattern]
    anchored_end = pattern.endswith("$")
    body = pattern[:-1] if anchored_end else pattern
    rx = "".join(".*" if ch == "*" else re.escape(ch) for ch in body)
    _RE_CACHE[pattern] = re.compile(rx + ("$" if anchored_end else ""))
    return _RE_CACHE[pattern]


def parse(text: str) -> Robots:
    """Parse a robots.txt body. Tolerant by design: an unreadable line is skipped, never fatal."""
    robots, group, expecting_agent = Robots(), None, False
    # A byte-order mark hides the first "User-agent" line, and every rule under it with it: read
    # that way www.gov.cn's 22 Disallow lines were ignored (2026-12-25).
    for raw in text.lstrip("\ufeff").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field_name, _, value = line.partition(":")
        field_name, value = field_name.strip().lower(), value.strip()
        if field_name == "user-agent":
            # Consecutive User-agent lines share one group of rules.
            if group is None or not expecting_agent:
                group = Group()
                robots.groups.append(group)
            group.agents.append(value.lower())
            expecting_agent = True
            continue
        if group is None:                       # a rule before any User-agent line: ignore
            continue
        expecting_agent = False
        if field_name in ("allow", "disallow"):
            group.rules.append(Rule(allow=(field_name == "allow"), pattern=value))
        elif field_name == "crawl-delay":
            try:
                group.crawl_delay = float(value)
            except ValueError:
                pass
    return robots


#: How long an UNREADABLE robots.txt is remembered before it is asked again. The readable
#: answer is kept for `_TTL_SECONDS`; the unreadable one was kept just as long, so a single
#: network blip decided a whole run: measured 2026-09-25, laoofficialgazette.gov.la's
#: robots.txt timed out once, answered 200 in 1.9s a minute later, and the run had already
#: recorded "0 documents" for Laos. Still treated as disallowed while unreadable (RFC 9309).
_UNKNOWN_TTL_SECONDS = 60
_ATTEMPTS = 3


def _fetch_impersonating(url: str) -> str | None:
    """robots.txt through Scrapling's impersonating fetcher (no browser); None if it fails too
    or the answer is a server error. A 4xx body is not a rule set, so it is not returned."""
    try:
        from . import scrapling_fetch
        if not scrapling_fetch.available():
            return None
        res = scrapling_fetch.fetch(url, timeout=15, log=lambda *_: None)
    except Exception:  # noqa: BLE001
        return None
    if res is None or not (200 <= res.status < 300):
        return None
    body = res.body.decode("utf-8", "replace")
    # An HTML page (a challenge, an error page) holds no rules, and parsed as robots.txt it
    # would read as "everything allowed". Unknown is the honest answer to that.
    if re.search(r"<\s*(!doctype|html|head|body)\b", body[:2000], re.I):
        return None
    return body


def _fetch(base: str) -> Robots:
    url = base.rstrip("/") + "/robots.txt"
    r = None
    for attempt in range(_ATTEMPTS):
        try:
            import httpx
            with httpx.Client(follow_redirects=True, timeout=15, verify=tls.context(),
                              headers={"User-Agent": settings.crawl_user_agent}) as c:
                r = c.get(url)
        except Exception:
            r = None
        if r is not None and r.status_code < 500:
            break
        if attempt + 1 < _ATTEMPTS:
            time.sleep(2 * (attempt + 1))
    if r is None:
        # httpx could not even connect. The browser-impersonating fetcher has its own TLS stack,
        # and it is the one every CN page is read with: on 2026-09-27 httpx failed the TLS
        # handshake to search.cac.gov.cn three times, the whole search pass was skipped as
        # "robots.txt unreadable", and the run found 10 documents — while curl and this fetcher
        # read the same robots.txt (it disallows nothing we ask for) at the same minute.
        body = _fetch_impersonating(url)
        if body is not None:
            out = parse(body)
            out.fetched_at, out.source = time.monotonic(), url
            return out
    if r is None or r.status_code >= 500:
        # Could not ask. Treat as unknown rather than as permission — but see `for_url`, which
        # degrades to ALLOW when robots enforcement is switched off entirely.
        return Robots(unknown=True, fetched_at=time.monotonic(), source=url)
    if r.status_code >= 400:
        return Robots(fetched_at=time.monotonic(), source=url)      # absent → everything allowed
    out = parse(r.text)
    out.fetched_at, out.source = time.monotonic(), url
    return out


def for_url(url: str) -> Robots:
    """Cached rules for the URL's host. One fetch per host per hour."""
    p = urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    cached = _CACHE.get(base)
    ttl = _UNKNOWN_TTL_SECONDS if cached is not None and cached.unknown else _TTL_SECONDS
    if cached and (time.monotonic() - cached.fetched_at) < ttl:
        return cached
    _CACHE[base] = _fetch(base)
    return _CACHE[base]



# ── Hosts whose robots.txt is unreachable, with the ground for proceeding ────────────
#
# RFC 9309 §2.3.1.4 is deliberately strict: a 5xx means "unreachable", and a crawler SHOULD
# assume complete disallow. `allowed()` implements exactly that, and it is the right default —
# a server that cannot tell us its rules has not granted anything.
#
# The same section provides for the case where that state PERSISTS: if robots.txt stays
# unreachable, a crawler may fall back to a cached copy, or — with none available — may proceed.
# The provision exists because permanent denial on a permanent server fault is not a policy
# anyone chose; it is an accident that silently removes a site from the web.
#
# This table is that provision, made explicit rather than implicit. An entry is a written
# decision with a date and the evidence behind it, and every use is logged. It is NOT a way to
# skip a robots.txt that merely says no: `unknown` is the only state it can rescue, so a host
# that answers with a Disallow is still obeyed here.
UNREACHABLE_OVERRIDE: dict[str, dict[str, str]] = {
    "indiacode.gov.in": {
        "since": "2026-08-22",
        "reason": "robots.txt returns 502 on every attempt; only the DSpace REST API "
                  "(/server/api) is served. The web front end is down, not refusing us.",
        "evidence": "The same application at the previous host, www.indiacode.nic.in, serves a "
                    "readable robots.txt that grants the wildcard group and disallows only "
                    "/discover and /simple-search. We request neither: discovery uses "
                    "/server/api and cites /handle/ URLs. Six consecutive fetches of the new "
                    "host's robots.txt returned 502 (2026-08-22).",
    },
    "lom.agc.gov.my": {
        "since": "2026-08-25",
        "reason": "robots.txt returns nginx HTTP 500 on every attempt; the MIME catalogue "
                  "itself is served on the same host. A server error is not a refusal.",
        "evidence": "The catalogue we read is public and the fetch layer requests only "
                    "/ilims/upload/portal/akta/ document URLs — no listing/search paths. "
                    "Three consecutive fetches of robots.txt returned the nginx 500 page "
                    "(2026-08-25). The parent host www.agc.gov.my serves a readable "
                    "robots.txt; its rules apply to that host only, not to this subdomain.",
    },
    "rbi.org.in": {
        "since": "2026-08-25",
        "reason": "robots.txt serves an HTTP 418 'Unauthorised Access' error page on every "
                  "attempt while the site's document pages answer 200. An anti-scrape error "
                  "page is not a Disallow rule.",
        "evidence": "We request only the Master-Direction / circular document URLs discovery "
                    "names — no listing paths. Measured 2026-08-25: / 200 (public home page, "
                    "174 KB), /robots.txt 418. The error page names a support contact rather "
                    "than a Disallow group, so there is no wildcard rule to violate.",
    },
}


def _override_for(url: str) -> dict[str, str] | None:
    host = (urlparse(url).netloc or "").lower().split(":")[0]
    for h, entry in UNREACHABLE_OVERRIDE.items():
        if host == h or host.endswith("." + h):
            return entry
    return None


def allowed(url: str, user_agent: str | None = None) -> tuple[bool, str]:
    """(may we fetch it, why). The reason string is written into the run log verbatim, because
    a document missing from a submission needs an explanation a judge can check."""
    if not settings.crawl_respect_robots:
        return True, "robots checking disabled (CRAWL_RESPECT_ROBOTS=false)"
    rules = for_url(url)
    if rules.unknown:
        entry = _override_for(url)
        if entry:
            # Logged on EVERY use, not once: a standing exception that stops being visible
            # stops being a decision and becomes a habit.
            return True, (f"robots.txt unreachable at {rules.source} since {entry['since']}; "
                          f"proceeding under RFC 9309 §2.3.1.4 — {entry['reason']}")
        return False, f"robots.txt unreadable at {rules.source} — treating as disallowed"
    if rules.allowed(url, user_agent):
        return True, ""
    return False, (f"disallowed by {rules.source} for user-agent "
                   f"{(user_agent or settings.crawl_user_agent).split()[-1]}")


def clear_cache() -> None:
    _CACHE.clear()
