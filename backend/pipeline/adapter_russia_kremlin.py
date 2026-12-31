"""Russia — the President's bank of documents (`www.kremlin.ru/acts/bank`), read when
`pravo.gov.ru` does not answer.

WHY. `pravo.gov.ru` is the only lane Russia had, and from some networks it does not answer at all
(connect timeout, 2026-12-25). A run there read no Russian law. The President's own site
publishes every law, code and decree the President signed, answers from the same network, and its
robots.txt keeps closed `/search` and a few copies but not `/acts/bank`.

A FALLBACK, NOT A SECOND LANE. Both hosts publish the same laws. Read side by side, one law would
take two of the run's places as two documents. So this lane asks nothing when `pravo.gov.ru`
answered, and says so in the log (`should_run`). When it does stand in, the run's ledger records
it, and `run_reach` judges the run by the host that supplied the text.

WHICH TEXT (checked 2026-12-25 on five laws). The CONSOLIDATED one: the head of a law lists every
law that amended it ("В редакции федеральных законов от … № …"), 149-ФЗ up to 26.06.2026. The
date of the last of them is kept as `text_current_to` and `amendment_date`; a document without
that note is the text as signed and carries neither. The bank keeps repealed laws, marked at
their head, and sometimes a second, older copy of a law under another number: the first are
dropped, and of two copies the one amended last is used.

WHAT IT DOES NOT HOLD: Government resolutions and the orders of ministries and regulators.

THE BANK'S OWN SEARCH. `title=` alone returns the newest first, so the twenty rows for
"персональных данных" are all amending laws. With the same words in `query=` as well, the rows
are ordered by relevance and the principal law comes first. `query=` alone searches the text, and
finds the laws whose name does not carry the topic (health care, the Labour Code).
"""
from __future__ import annotations

import re
import time
import urllib.parse
from datetime import date
from typing import Callable

from ..schemas import DiscoveredDoc, Economy
from . import adapter_russia as ips
from . import per_indicator, portal

Log = Callable[[str], None]

BASE = "http://www.kremlin.ru"
STANDS_IN_FOR = "pravo.gov.ru"

#: The search form's own values for "Вид документа".
CODE, FEDERAL_LAW = "1", "5"

#: The site stopped answering when asked quickly (2026-12-25): one request at a time, and after
#: this many in a row without an answer the lane stops asking.
_DEFAULT_INTERVAL = 4.0
MAX_SILENT = 3

#: Rows taken from a search in the TEXT. It orders by relevance, and past the first few come
#: laws that only mention the words.
TEXT_ROWS = 4

_ROW = re.compile(r'<a href="/acts/bank/(?P<nd>\d+)"[^>]*>(?P<designation>.*?)'
                  r'<span class="hentry__meta_acts">(?P<subject>.*?)</span>', re.S)
#: A budget is a law of one year's figures. Long as it is, it matches every search in the text.
_BUDGET_LAW = re.compile(r"^\s*(?:о|об исполнении)\s+(?:федеральн\w+\s+)?бюджет", re.I)
_POLICY = re.compile(r"^\s*об\s+утверждении\s+(?:\w+\s+)?(?:доктрин|стратеги|концепци)", re.I)
_EDITION = re.compile(r"\(В\s+редакции\s+[^()]{0,40}закон[^()]*\)", re.I)
_DATE = re.compile(r"\b(\d{2})\.(\d{2})\.(\d{4})\b")
_HEADING = re.compile(r"(<p>\s*Статья(?:\s|&nbsp;)*)(\d+)")


def parse_rows(html: str) -> list[dict]:
    """Rows of one result page, in the shape `adapter_russia` ranks."""
    return [{"nd": m["nd"], "status": "", "designation": ips._clean(m["designation"]),
             "subject": ips._clean(m["subject"])} for m in _ROW.finditer(html or "")]


def search_url(term: str, *, in_title: bool, kind: str = "") -> str:
    q = {"title": term} if in_title else {}
    q["query"] = term
    if kind:
        q["type"] = kind
    return f"{BASE}/acts/bank/search?" + urllib.parse.urlencode(q, quote_via=urllib.parse.quote)


def print_url(nd: str) -> str:
    return f"{BASE}/acts/bank/{nd}/print"


def _head(html: str) -> str:
    body = re.sub(r"<(style|script|title)\b.*?</\1>", " ", html or "", flags=re.S | re.I)
    return ips._clean(body[:60_000])


def is_repealed(html: str) -> bool:
    """The bank writes "Утратил силу - Федеральный закон от …" ABOVE a repealed law's heading;
    the same words inside the law speak of one of its points."""
    return bool(re.match(r"\W*(?:Утратил|Отмен[её]н)", _head(html), re.I))


def edition_date(html: str) -> str | None:
    """ISO date of the last law whose changes the text carries, from the note at its head."""
    head = _head(html)
    m = _EDITION.search(head)
    # The note belongs to the law only above its first article.
    first = re.search(r"\bСтатья\s+\d", head)
    if not m or (first and first.start() < m.start()):
        return None
    days = []
    for d, mo, y in _DATE.findall(m.group(0)):
        try:
            days.append(date(int(y), int(mo), int(d)))
        except ValueError:
            continue
    return max(days).isoformat() if days else None


def restore_article_numbers(html: str) -> str:
    """"Статья 101." after article 10 -> "Статья 10.1.".

    The site drops superscripts, so an article inserted after the tenth stands under the number
    101, between 10 and 11. Its place tells which it is: numbers only ever grow by one, and one
    that begins with the number before it and is not the next is an insertion. Only headings are
    restored. A reference inside a sentence ("статьей 101") has no such place and is left as
    published."""
    last = 0

    def fix(m: re.Match) -> str:
        nonlocal last
        n = m.group(2)
        if int(n) != last + 1 and last and n.startswith(str(last)) and len(n) > len(str(last)):
            return f"{m.group(1)}{last}.{n[len(str(last)):]}"
        last = int(n)
        return m.group(0)
    return _HEADING.sub(fix, html or "")


def should_run() -> tuple[bool, str]:
    """Whether the main lane left this run without Russian law, from the run's own ledger."""
    led = portal.ledger()
    if any(not lost for url, lost in led.laws.items() if STANDS_IN_FOR in url):
        return False, f"{STANDS_IN_FOR} supplied the text of the laws"
    asked, lost = led.pages.get(STANDS_IN_FOR, (0, 0))
    if asked and lost * 2 < asked:
        return False, f"{STANDS_IN_FOR} answered"
    return True, (f"{STANDS_IN_FOR} left {lost} of {asked} requests unanswered" if asked
                  else f"{STANDS_IN_FOR} was not asked in this run")


def _score(row: dict, indicators: list) -> float:
    """The main lane's ranking. A row found by its text is not held to its name (that rule is
    for a search in names); instead its place in the site's own order counts a little."""
    named = {**row, "terms": row["terms"] if row["in_title"] else []}
    score = ips._relevance(named, indicators)
    if row["in_title"] and _POLICY.search(row["subject"]):
        score += 0.10                          # a decree approving the state's policy on the topic
    return round(max(0.05, score - (0 if row["in_title"] else 0.02 * (1 + row["rank"]))), 4)


def newest_copy(ask, copies: list[dict]) -> tuple[tuple[str, str, str] | None, int]:
    """((edition, url, html) of the copy amended last, how many copies are repealed)."""
    best, repealed = None, 0
    for copy in copies:
        url = print_url(copy["nd"])
        resp = ask(url, tries=2)
        portal.law_asked(url, lost=resp is None)
        if resp is None or is_repealed(resp.text):
            repealed += resp is not None
            continue
        found = (edition_date(resp.text) or "", url, resp.text)
        if best is None or found[0] > best[0]:
            best = found
    return best, repealed


def search_ru_kremlin(client, src: dict, query: str, economy: Economy, indicators: list,
                      log: Log) -> list[DiscoveredDoc]:
    """Adapter entry point. Terms, ranking and the treatment of amending laws are those of
    `adapter_russia`; codes and presidential decrees are admitted, because no type is asked for
    in the search by name and codes are searched in their text as well."""
    from ..rdtii import document_family, instrument                 # noqa: PLC0415
    from .adapter_regulator_listing import _Pacer, _src_by_adapter  # noqa: PLC0415
    from .fetch import seed_cache                                   # noqa: PLC0415
    go, why = should_run()
    if not go:
        log(f"[ru_kremlin] not needed: {why}")
        return []
    log(f"[ru_kremlin] standing in: {why}")
    vocabulary = src if src.get("queries_by_indicator") else _src_by_adapter("ru_ips")
    terms = per_indicator.pick_terms(vocabulary, indicators, query)
    pacer = _Pacer(float(src.get("min_interval_s") or _DEFAULT_INTERVAL))
    silent = 0

    def ask(url: str, tries: int = 1):
        nonlocal silent
        if silent >= MAX_SILENT:
            return None
        resp = pacer.get(client, url, log, tries=tries)
        silent = silent + 1 if resp is None else 0
        return resp

    rows: dict[str, dict] = {}
    codes_asked: set[str] = set()              # each indicator's first term is asked of the codes
    for i, t in enumerate(terms):
        searches = [(True, "", 20), (False, FEDERAL_LAW, TEXT_ROWS)]
        if set(t.indicators) - codes_asked:
            codes_asked |= set(t.indicators)
            searches.append((False, CODE, 2))
        returned = new = 0
        for in_title, kind, take in searches:
            resp = ask(search_url(t.text, in_title=in_title, kind=kind))
            got = parse_rows(resp.text) if resp is not None else []
            returned += len(got)
            for rank, row in enumerate(got[:take]):
                if ips.is_chamber_vote(row) or _BUDGET_LAW.search(row["subject"]):
                    continue
                if not in_title and ips.is_amending(row):
                    continue                   # its changes stand in the law it amends
                prev = rows.get(row["nd"])
                if prev is None:
                    rows[row["nd"]] = {**row, "terms": [t.text], "in_title": in_title,
                                       "rank": rank, "indicators": list(t.indicators)}
                    new += 1
                    continue
                prev["in_title"] = prev["in_title"] or in_title
                prev["rank"] = min(prev["rank"], rank)
                prev["terms"] += [t.text] if t.text not in prev["terms"] else []
                prev["indicators"] += [x for x in t.indicators if x not in prev["indicators"]]
        per_indicator.log_term_yield(log, "ru_kremlin", i + 1, len(terms), t, returned, new)
        if silent >= MAX_SILENT:
            log(f"[ru_kremlin] {MAX_SILENT} requests in a row without an answer — stopping")
            break

    no_measure = (instrument.Status.DRAFT, instrument.Status.REPEALED,
                  instrument.Status.COMMENTARY)
    ranked = sorted(((_score(r, indicators), r) for r in rows.values()
                     if instrument.classify(r["subject"] or r["designation"]) not in no_measure),
                    key=lambda x: (-x[0], int(x[1]["nd"])))
    budget = ips._budget(src)
    if per_indicator.active_for(vocabulary):
        first = per_indicator.cap_with_floor(ranked, budget, [i.indicator_id for i in indicators],
                                             indicators_of=lambda x: x[1]["indicators"])
        firsts = {id(x) for x in first}
        ranked = first + [x for x in ranked if id(x) not in firsts]
    twins: dict[str, list[dict]] = {}
    for _, r in ranked:
        twins.setdefault(r["designation"], []).append(r)

    out: list[DiscoveredDoc] = []
    done: set[str] = set()
    repealed = 0
    for score, row in ranked:
        if len(out) >= budget:
            break
        if row["designation"] in done:
            continue
        done.add(row["designation"])
        best, gone = newest_copy(ask, twins[row["designation"]])
        repealed += gone
        if best is None:
            continue
        edition, url, html = best
        seed_cache(url, restore_article_numbers(html).encode("utf-8"),
                   "text/html; charset=utf-8", log=lambda _m: None)
        doc = portal.make_doc(economy, url, row["subject"] or row["designation"],
                              src.get("name", "kremlin.ru"), law_number=row["designation"] or None,
                              score=score, amendment_date=edition or None)
        doc.text_current_to = edition or None
        # The name says the topic ("О связи"); the kind of instrument stands beside it.
        doc.document_family = doc.document_family or document_family.classify(
            row["designation"], "RU")
        doc.found_by_terms = list(row["terms"])
        doc.found_by_indicators = list(row["indicators"])
        out.append(doc)
    if out:
        portal.ledger().stood_in[STANDS_IN_FOR] = urllib.parse.urlsplit(BASE).hostname
    log(f"[ru_kremlin] {len(rows)} candidates, {repealed} repealed, {len(out)} documents "
        f"(budget {budget}); consolidated texts, no Government or ministry instruments here")
    return out


portal.register("ru_kremlin", search_ru_kremlin, enumerates_portal=True)
