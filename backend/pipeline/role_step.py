"""ZONE 2f: which accepted provisions are core evidence, and which are extended reference.

Runs after the quote check. The accepted provisions of ONE law under ONE indicator go to the
grading model together, so it sees what stands beside each of them. It judges the use of a
provision to the analyst, not whether the mapping is right: confidence and quote never change here.

A call that fails, or an answer that leaves a provision out, leaves it core. Switch:
`EVIDENCE_ROLE_ENABLED`. Off for the mock grader, which cannot read.
"""
from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from ..config import settings
from ..evidence_role import is_accepted, is_reference, promote
from ..providers.llm_base import LLMTerminalError
from ..rdtii import get_indicator, get_rubric
from ..schemas import ECONOMY_UN_NAME, EVIDENCE_CORE, EVIDENCE_REFERENCE
from . import grade_cache, screen

SYSTEM = (
    "You help an analyst who scores an economy under the UNESCAP RDTII 2.1 framework. Provisions "
    "of ONE law were accepted for ONE indicator. That decision is made; do not repeat it. Sort them "
    "by how the analyst will use them.\n\n"
    "For EVERY numbered provision answer this question: to decide this indicator's score or its "
    "coverage, or to show what the measure consists of, would the analyst need to cite THIS "
    "provision?\n"
    "core = yes. It lays down the measure itself, says whom or what it covers, sets a main duty, "
    "right, power, condition or period of it, or names the authority that carries it. A rule that "
    "imposes the measure by its own words is core even when it stands alone in a law about "
    "something else.\n"
    "reference = no. It only mentions the subject, points to another provision or law, repeats what "
    "a provision beside it already lays down, or gives a small working detail, a form, a fee, "
    "staffing, training, funding, committee procedure or internal organisation.\n"
    "If you doubt that the analyst needs it, answer reference.\n\n"
    "Read the provisions beside each other before you answer: they show which ones carry the "
    "measure. All of them may be core, or none. Follow GUIDANCE where it is given. The text may be "
    "in any language and may be cut short; judge what is there.\n"
    "reason: ONE English sentence of at most 20 words, saying what this provision does and why it "
    "is or is not needed.\n"
    "Use the number in square brackets, not the article's own number. Return ONLY a JSON object with "
    "one entry for each number, for example "
    '{"1":{"role":"core","reason":"..."},"2":{"role":"reference","reason":"..."}}'
)

#: Only where the methodology, or the panel's legal expert, asks for something of its own.
GUIDANCE = {
    "P6-I2": (
        "core also: a duty to keep a copy, or statements drawn from the records, in the country when "
        "the originals may be kept abroad."),
    "P7-I1": (
        "The analyst lists ALL provisions that prove the framework is comprehensive, possibly across "
        "several laws. core: scope and application, key definitions, principles, lawful bases and "
        "consent, rights of individuals, duties of those who handle the data, transfers, the "
        "supervisory authority and its powers, remedies and penalties. reference: funding, committee "
        "procedure, internal organisation, a passing cross-reference to the privacy law, and similar."),
    "P7-I2": (
        "core: what establishes or defines the cybersecurity framework, who is bound, the main duties "
        "(protection, incident reporting, audits), the offences that enforce it, the authority. "
        "reference: detailed technical controls and housekeeping, and a one-off mention in a law about "
        "something else."),
    "P7-I5": (
        "core: a power of a public body to obtain personal data held by others, or to authorise or "
        "order that it be obtained or intercepted; say in the reason whether a court order is needed. reference: record keeping, routine reporting, internal "
        "sharing between public bodies."),
}

#: Provisions in one call. An answer costs about 50 tokens a provision and the self-hosted grader
#: stops at 2,000, so 20 leaves half of that free; the prompt stays under about 25,000 characters.
BATCH = 20
EXCERPT, SUMMARY, QUOTED, SIBLING = 500, 220, 260, 60
SIBLINGS_LISTED = 150
NO_ANSWER = "Kept as core: the model gave no usable answer for it."

_ECONOMY = re.compile("panel|cambodia|sri lanka|russia|" + "|".join(
    re.escape(n.split(",")[0].casefold()) for n in ECONOMY_UN_NAME.values()))
_QUOTED = re.compile(r"\[second-pass check quoted (.*)\]\s*$", re.S)


def wanted(llm) -> bool:
    return settings.evidence_role_enabled and getattr(llm, "name", "mock") != "mock"


def legal_test(ind) -> str:
    """The indicator's test. Some tests quote the panel's own citations; the model must not be shown
    an answer it is measured on, so those are replaced by the elements drawn from the same test."""
    test = ind.legal_test
    if _ECONOMY.search(test.casefold()):
        test = "It needs:\n" + "\n".join(
            f"- {re.split(' [—-] null ', e)[0]}" for e in ind.verify_elements)
    rb = get_rubric(ind.indicator_id)
    if rb:
        test += "\nScore: " + "; ".join(f"{t.score:g} = {t.criteria}" for t in rb.tiers)
    return test


def _flat(text: str) -> str:
    return re.sub(r"[\s\x1e\x0c]+", " ", text or "").strip()


def _cut(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n].rstrip() + "..."


def _item(n: int, m) -> str:
    """Label, what it does, the words the quote check relied on, and the opening of its text. The
    "Maps to ..." half of the rationale is left out: it argues for the row."""
    does = _cut(_flat(m.mapping_rationale).split("Maps to ")[0].strip(), SUMMARY)
    quoted = _QUOTED.search(m.confidence.explanation or "")
    return "\n".join(filter(None, [
        f"[{n}] {m.article_section}", does and f"Summary: {does}",
        quoted and f"Words relied on: {_cut(_flat(quoted.group(1)), QUOTED)}",
        f"Text: {_cut(_flat(m.verbatim_snippet), EXCERPT)}"]))


def _reading_order(m):
    return [int(n) for n in re.findall(r"\d+", m.article_section or "")[:4]], \
        m.article_section or "", m.provision_id


def batches(mappings) -> list[tuple[list, list]]:
    """[(provisions asked about, the same law's others)], in the law's own order so that a repeated
    run asks the same words and is answered from the cache."""
    groups: dict[tuple, list] = {}
    for m in filter(is_accepted, mappings):
        groups.setdefault((m.economy.value, m.indicator_id, m.law_name.casefold().strip()),
                          []).append(m)
    out = []
    for ms in groups.values():
        ms.sort(key=_reading_order)
        for i in range(0, len(ms), BATCH):
            out.append((ms[i:i + BATCH], ms[:i] + ms[i + BATCH:]))
    return out


def user_prompt(batch: list, others: list = ()) -> str:
    ind = get_indicator(batch[0].indicator_id)
    guide = GUIDANCE.get(ind.indicator_id)
    beside = ""
    if others:
        beside = ("\n<ALSO_ACCEPTED>Other provisions of this law under this indicator, asked about "
                  "separately:\n" + "\n".join(
                      f"- {m.article_section}: {_cut(_flat(m.verbatim_snippet), SIBLING)}"
                      for m in others[:SIBLINGS_LISTED]) + "\n</ALSO_ACCEPTED>")
    return (f"<INDICATOR>{ind.indicator_id} - {ind.title}\n{ind.description}</INDICATOR>\n"
            f"<LEGAL_TEST>{legal_test(ind)}</LEGAL_TEST>\n"
            + (f"<GUIDANCE>{guide}</GUIDANCE>\n" if guide else "")
            + f"<LAW>{batch[0].law_name}</LAW>{beside}\n<PROVISIONS>\n"
            + "\n\n".join(_item(n, m) for n, m in enumerate(batch, 1))
            + "\n</PROVISIONS>\nReturn the JSON object only.")


_SAID = re.compile(r'"(\d+)"\s*:\s*\{\s*"role"\s*:\s*"(core|reference)"'
                   r'(?:\s*,\s*"reason"\s*:\s*"((?:[^"\\]|\\.)*)")?')


def whole(got):
    """What a cut-off or endless answer said before it broke; the first word on a number counts."""
    if not isinstance(got, dict) or not got.get("_parse_error"):
        return got
    said: dict[str, dict] = {}
    for n, role, reason in _SAID.findall(got.get("_raw") or ""):
        said.setdefault(n, {"role": role, "reason": reason})
    return said or got


def read_answer(got, batch) -> dict[int, tuple[str, str]] | None:
    """{index in batch: (role, reason)}; None when it is not an answer. A provision named twice with
    different roles stays core."""
    if not isinstance(got, dict) or got.get("_parse_error"):
        return None
    said = {str(k): v for k, v in got.items()}
    items = [(m, "") for m in batch]
    # The numbers asked for, or the articles' own? A number beyond the list, with numbers of the
    # list missing, is an article's.
    ours = {str(i) for i in range(1, len(batch) + 1)}
    by_article = len(batch) > 1 and not ours <= set(said) and any(
        k.isdigit() and k not in ours for k in said)
    out: dict[int, tuple[str, str]] = {}
    for k, v in said.items():
        role, reason = (v.get("role"), v.get("reason")) if isinstance(v, dict) else (v, "")
        role = str(role or "").strip().lower()
        if role not in (EVIDENCE_CORE, EVIDENCE_REFERENCE):
            continue
        if by_article:
            named = [i for i, m in enumerate(batch)
                     if k in re.findall(r"\d+(?:\.\d+)*", m.article_section or "")]
            i = named[0] if len(named) == 1 else None
        else:
            i = screen._item(k, items)
        if i is None or (i in out and (out[i][0] == EVIDENCE_CORE or role == EVIDENCE_REFERENCE)):
            continue
        out[i] = (role, _cut(_flat(str(reason or "")), 240))
    return out or None


@dataclass
class RoleReport:
    asked: int = 0
    cached: int = 0
    failed: int = 0
    unanswered: int = 0             # provisions left core because no answer named them
    promoted: list = field(default_factory=list)


def mark_roles(mappings: list, llm, log=lambda *_: None) -> RoleReport:
    """Write `evidence_role` and its reason on every accepted mapping, in place."""
    rep, todo = RoleReport(), batches(mappings)
    lock, stop = threading.Lock(), threading.Event()

    def ask(job):
        batch, others = job
        user = user_prompt(batch, others)
        got, fresh = grade_cache.get(llm.model_version, SYSTEM, user, llm.name), False
        if got is None and not stop.is_set():
            fresh = True
            try:
                got = whole(llm.complete_json(SYSTEM, user))
            except LLMTerminalError as e:
                stop.set()
                log(f"[error] evidence roles stopped: {str(e)[:160]}")
            except Exception as e:  # noqa: BLE001 - one lost call must not end the run
                log(f"[warn] evidence-role call failed ({type(e).__name__}: {str(e)[:120]})")
        ans = read_answer(got, batch)
        if ans and fresh:
            grade_cache.put(llm.model_version, SYSTEM, user, got, llm.name)
        for i, m in enumerate(batch):
            m.evidence_role, m.evidence_role_reason = (ans or {}).get(i, (EVIDENCE_CORE, NO_ANSWER))
        with lock:
            rep.asked += fresh
            rep.cached += ans is not None and not fresh
            rep.failed += ans is None
            rep.unanswered += len(batch) - len(ans or {})

    try:
        workers = int(llm.suggested_concurrency())
    except Exception:  # noqa: BLE001 - a provider without an opinion
        workers = int(settings.mapping_concurrency)
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        list(ex.map(ask, todo))
    rep.promoted = promote(mappings)
    n = sum(map(is_accepted, mappings))
    ref = sum(is_accepted(m) and is_reference(m) for m in mappings)
    log(f"[role] {n} accepted provisions in {len(todo)} calls ({rep.cached} from the cache): "
        f"{n - ref} core, {ref} extended reference")
    if rep.promoted:
        log("[role] nothing but reference, so the strongest row stays core and goes to review: "
            + ", ".join(sorted(m.indicator_id for m in rep.promoted)))
    if rep.unanswered:
        log(f"[warn] {rep.unanswered} provision(s) got no evidence-role answer ({rep.failed} "
            f"call(s) failed) and stay core")
    return rep
