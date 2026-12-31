"""Screening: one short question per provision, about all nine indicators at once.

Why it exists. A run reads thousands of provisions and grades only the few hundred the ranking
puts first for each indicator. Measured on the run of 2026-12-27 (eight economies, the benchmark's
dev split): of 198 cited provisions the run did not return, 123 were in its documents, correctly
split, and had never been shown to the grader. Their ranks ran from 167 to beyond 6,000, so a
deeper shortlist reaches few of them at a cost that grows with every indicator: the ranking
compares words, and a statute that never uses the indicator's words (an interception power written
in Malay, a penalty for tapping a line in Thai) has nothing to be compared by.

What it does. The grading model reads EVERY provision once, several to a call, and names the
topics each may touch. A flagged pair joins the ranked shortlist and is then graded and checked
exactly like any other: the screen can add a candidate, it can never accept one, and it removes
nothing the ranking chose.

Cost: one call per batch instead of one per (provision, indicator) pair. Answers are kept in the
verdict cache, so a repeated run asks nothing twice.
"""
from __future__ import annotations

import re
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from ..config import settings
from ..providers.llm_base import LLMTerminalError
from ..rdtii.indicators_wide import INVERTED, WIDE_PILLARS
from ..schemas import Provision
from . import grade_cache

#: topic number in the prompt → indicator
TOPICS = {f"{p}.{i}": f"P{p}-I{i}" for p, n in ((6, 4), (7, 5)) for i in range(1, n + 1)}

SYSTEM = """You PRE-SCREEN provisions of national law for a digital-trade review. For every numbered provision, list the topics below that it MAY touch. A careful second reader checks each one you list, and never sees the ones you leave out. So list a topic whenever a reasonable lawyer would want it checked, and leave out provisions that plainly have nothing to do with any topic (most of them).

6.1 Data, records or transactions must not leave the country, or must be processed, handled, routed or settled inside it.
6.2 Data, records, books, accounts or copies must be kept or stored inside the country, at a named place in it, or not held outside it.
6.3 A provider must have servers, a data centre, a disaster-recovery site, equipment, a platform or other facilities inside the country.
6.4 Sending or disclosing data or information abroad, or to a foreign person or authority, is allowed on conditions (consent, adequacy, contract, approval, assessment, notification), or the government may set or restrict destinations.
7.1 Protection of personal data, privacy or confidentiality of a person's information: scope, consent, purpose, notice, use and disclosure limits, rights of access, correction or erasure, security of personal data, the regulator, and offences for misuse. Sector rules (credit, health, telecom, banking, consumers) count.
7.2 Cybersecurity: security of computers, networks, information or electronic systems, encryption, critical infrastructure, incidents and their reporting, security standards and audits, a cybersecurity authority and its powers, and computer-crime offences. In a law that is ABOUT cybersecurity or computer crime, list every provision that sets a duty, power, body or offence.
7.3 Records, data, logs, documents or accounts must be kept for a period of time (days, months, years, or until an event), including a period set in an annex or by a regulator.
7.4 A data protection officer or another person responsible for personal data or information security must be appointed, or an impact or risk assessment about data must be carried out.
7.5 A public authority (police, prosecutor, intelligence, tax, customs, regulator, inspector) may obtain, demand, inspect, copy, seize or intercept data, records, documents, computers or communications, or somebody must hand them over or give technical help.

Provisions may be in any language; read them as written. Judge what the provision says, using the law's title as context.
Return ONLY a JSON object from provision number to a list of topics, leaving out provisions with none, for example {"2":["7.3","7.5"],"5":["6.4"]}. Return {} if none has any."""

#: 7.1 asks whether a LAW is a data-protection framework, so a few of its provisions answer it.
#: The screening may bring a law up to this many in the shortlist, and no further. Unlimited, one
#: run gained 900 rows of 7.1, clause after clause of the same codes of practice.
PER_LAW = {"P7-I1": 3} | {code: 3 for code in INVERTED}


def plan(indicators=None) -> tuple[str, dict[str, str]]:
    """(system prompt, {topic: indicator}) for a run. Pillars 6 and 7 keep the one prompt they were
    measured with, whichever of the two is run, so their cached answers stay good. Until 2026-12-30
    a run of any other pillar was asked these same nine topics, and got no candidate from them."""
    wide = [i for i in indicators or () if i.pillar in WIDE_PILLARS]
    if not wide:
        return SYSTEM, TOPICS
    head, rest = SYSTEM.split("\n\n6.1 ", 1)
    rules = rest[rest.index("\n\nProvisions may be in any language"):]
    a, b = wide[0].indicator_id, wide[-1].indicator_id
    rules = rules.replace('{"2":["7.3","7.5"],"5":["6.4"]}', f'{{"2":["{a}","{b}"],"5":["{b}"]}}'
                          if a != b else f'{{"2":["{a}"]}}')
    lines = [f"{i.indicator_id} {i.title}. {i.description} Signs: {', '.join(i.query_terms[:8])}."
             for i in wide]
    return head + "\n\n" + "\n".join(lines) + rules, {i.indicator_id: i.indicator_id for i in wide}

_BATCH_CHARS = 5000        # text per call; a longer provision has a call of its own
_BATCH_ITEMS = 8
_WINDOW, _OVERLAP = 7000, 500


def _windows(text: str) -> list[str]:
    """A long provision is read whole, in overlapping pieces: its rule may stand at the end."""
    if len(text) <= _WINDOW:
        return [text]
    return [text[i:i + _WINDOW] for i in range(0, len(text) - _OVERLAP, _WINDOW - _OVERLAP)]


def batches(provisions: list[Provision]) -> list[list[tuple[Provision, str]]]:
    """Consecutive pieces of ONE law, so that its title is stated once and holds for all."""
    out, cur, size = [], [], 0
    for p in provisions:
        for text in _windows(p.verbatim_snippet or ""):
            if cur and (size + len(text) > _BATCH_CHARS or len(cur) >= _BATCH_ITEMS
                        or cur[-1][0].doc_id != p.doc_id):
                out.append(cur)
                cur, size = [], 0
            cur.append((p, text))
            size += len(text)
    if cur:
        out.append(cur)
    return out


def user_prompt(batch: list[tuple[Provision, str]]) -> str:
    return f"LAW: {batch[0][0].law_name}\n\n" + "\n\n".join(
        f"[{n}] {p.article_section}\n{text}" for n, (p, text) in enumerate(batch, 1))


_PAIR_RE = re.compile(r'"(\d+)"\s*:\s*\[([^\]]*)\]')


def _item(number: str, batch) -> int | None:
    """Which provision an answer's key means. The model is told to use the number in brackets, but
    at times it writes the article's own number instead, or, asked about one provision, anything."""
    if number == "read":
        return None
    if len(batch) == 1:
        return 0
    if number.isdecimal() and 1 <= int(number) <= len(batch):
        return int(number) - 1
    named = [n for n, (p, _t) in enumerate(batch)
             if number in re.findall(r"\d+(?:\.\d+)*", p.article_section or "")
             or number == (p.article_section or "").split(" ")[-1]]       # "Article 19¹"
    return named[0] if len(named) == 1 else None


def whole(got):
    """An answer cut off while the model counted on for ever: what it said first still counts."""
    if not isinstance(got, dict) or not got.get("_parse_error"):
        return got
    said = _PAIR_RE.findall(got.get("_raw") or "")
    return {n: re.findall(r"\d+(?:\.\d+)+", t) for n, t in said} if said else got


def read_answer(got, batch, topics_of=TOPICS) -> dict[str, set[str]] | None:
    """{indicator: provision ids} of one answer; None when it is not an answer."""
    if not isinstance(got, dict) or got.get("_parse_error"):
        return None
    out: dict[str, set[str]] = defaultdict(set)
    for number, topics in got.items():
        n = _item(str(number), batch)
        if n is None:
            continue
        for t in topics if isinstance(topics, list) else [topics]:
            ind = topics_of.get(str(t).strip())
            if ind:
                out[ind].add(batch[n][0].provision_id)
    return out


def screen(provisions: list[Provision], llm, log=lambda *_: None,
           indicators=None) -> dict[str, set[str]]:
    """The pillars-6-7 topics and the other pillars' are asked apart: two short questions."""
    core = [i for i in indicators or () if i.pillar not in WIDE_PILLARS]
    wide = [i for i in indicators or () if i.pillar in WIDE_PILLARS]
    found: dict[str, set[str]] = {}
    if core or not wide:
        found |= _screen(provisions, llm, log, *plan())
    if wide:
        found |= _screen(provisions, llm, log, *plan(wide))
    return found


def _screen(provisions, llm, log, system: str, topics_of: dict[str, str]) -> dict[str, set[str]]:
    """{indicator: ids of the provisions worth grading for it}. A batch that could not be asked
    leaves its provisions to the ranking alone, and the log says how many."""
    todo = batches(provisions)
    found: dict[str, set[str]] = defaultdict(set)
    count = {"cached": 0, "asked": 0, "lost": 0}
    lock, stop = threading.Lock(), threading.Event()

    def ask(batch):
        user = user_prompt(batch)
        got, how = grade_cache.get(llm.model_version, system, user, llm.name), "cached"
        if got is None:
            how = "asked"
            if stop.is_set():
                how = "lost"
            else:
                try:
                    got = whole(llm.complete_json(system, user))
                except LLMTerminalError as e:
                    stop.set()
                    log(f"[error] screening stopped: {str(e)[:160]}")
                except Exception as e:  # noqa: BLE001 — one lost call must not end the run
                    log(f"[warn] screening call failed ({type(e).__name__}: {str(e)[:120]})")
        ans = read_answer(got, batch, topics_of)
        if ans is None:
            how = "lost"
        elif how == "asked":
            # An empty answer is an answer here ("none of these"), but the cache takes {} for a
            # failed call, so the marker keeps it. `read_answer` skips a key that is no number.
            grade_cache.put(llm.model_version, system, user, {**got, "read": len(batch)}, llm.name)
        with lock:
            count[how] += 1
            for ind, ids in (ans or {}).items():
                found[ind] |= ids

    try:
        workers = int(llm.suggested_concurrency())
    except Exception:           # noqa: BLE001 — a provider without an opinion
        workers = int(settings.mapping_concurrency)
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        list(ex.map(ask, todo))
    log(f"[screen] {len(provisions)} provisions in {len(todo)} calls ({count['cached']} from the "
        f"cache): " + ", ".join(f"{i} {len(found.get(i, ()))}" for i in topics_of.values()))
    if count["lost"]:
        log(f"[warn] {count['lost']} of {len(todo)} screening call(s) gave no answer; their "
            f"provisions are graded only where the ranking chose them")
    return dict(found)


def wanted(llm, n_provisions: int) -> bool:
    """Off for the mock grader (it cannot read) and for a corpus small enough to grade whole."""
    return (settings.screen_enabled and getattr(llm, "name", "mock") != "mock"
            and n_provisions > settings.grade_all_max_provisions)
