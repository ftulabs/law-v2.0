"""Stage ledger: for every gold item, the pipeline stage at which it is lost.

    python tools/stage_ledger.py                                  # panel key, 9 economies, P6+P7
    python tools/stage_ledger.py --source benchmark --split dev
    python tools/stage_ledger.py --source benchmark --economies SG MY --detail
    python tools/stage_ledger.py --run-dir outputs/rt_0930        # pin the run directory

This is `tools/missing_ladder.py` carried through to the end of the pipeline and over either
gold source (`backend/eval/gold_items.py`). The ladder splits only the MISSING column of the
scorecard and stops at "in corpus"; the ledger gives EVERY gold item exactly one stage, in
pipeline order, and checks them top-down from the output end:

  hit               an exported row cites this law (+ article) under the gold indicator
  wrong_indicator   an exported row cites this law (+ article), under a different indicator
  graded_away       it reached the grader for this indicator and no accepted row came out —
                    proven either by the run's own JSON (a QUARANTINED mapping: graded, set
                    aside), or by the stored corpus (in the current shortlist, not exported)
  not_shortlisted   the provision is in the stored corpus but not in retrieval's top-k for
                    the gold indicator (L4 `backend/corpus/select.py`: the shipped selector
                    over the WHOLE store, at the shipped per-economy budget)
  not_split         the law was fetched, but the cited article is not a provision (shell,
                    no headings, numbering the splitter missed)
  fetch_failed      the law is catalogued, its body never arrived
  not_catalogued    no catalogue law matches it — a discovery failure

The key holds two KINDS of item (`gold_items.finding_kind`), scored in the one table:

  measure   the cited law imposes the measure → the stages above. A row of ours that cites the
            law as evidence of ABSENCE is never a hit for it. An item we graded under its own
            indicator and set aside is `graded_away` even when the same article was accepted
            under another indicator: the grader saw it and refused it, it was not misfiled.
  absence   the law is cited to show the measure is NOT there → what our output must do is
            state the absence, so it has its own stages:
    absence_hit                    we state it, citing the same law (+ article)
    absence_stated_other_evidence  we state it, citing other provisions
    absence_stated_bare            we state it with a "No provision found" row and no citation
    absence_missed                 we do not state it: we filed a measure there, could not grade
                                   it, or have no row at all (`evidence` says which)
            Until 2026-12-22 these were scored as measures, so filing the cited article under
            the indicator — the wrong answer — counted as a hit.

Counter-check, printed under the table: how often our output states an absence for an (economy,
indicator) where the key records only measures. Without it a run that always said "absent" would
score every absence item.

When the corpus store holds nothing for an economy, every item the output side cannot place is
`unknown_no_corpus` — never guessed. Its `run_side` column still records the one fact the run
trace does hold: whether the cited law is among the documents that run fetched
(`law_in_run_docs`) or not (`law_not_in_run_docs`: never discovered, or discovered and not
fetched — the trace lists only fetched documents, so the two cannot be told apart from it).

Reach columns (every item, whatever the run exported): `corpus_stage` is the corpus ladder
asked of every item; `rank_1x` / `rank_2x` … are the best shortlist rank of the cited provision
at multiples of the shipped budget (`--k-mult`); `rank_rundocs` re-selects from ONLY the
catalogue laws that match the run's fetched documents, at the budget the shipped rule gives
that smaller corpus — same extraction, same selector, only the document set differs.

⚠ Mixed evidence, stated once: the output-side stages describe the RUN (a live crawl on its
date); the corpus-side stages describe the STORED CORPUS under TODAY's retrieval code. A
corpus-side `graded_away` means "the shortlist would include it now and the run did not export
it", not "the run's grader rejected it". The `basis` column says which evidence decided.

Matching rules (law identity; the rules are `backend/eval/law_identity.py`):
  vetoes first —
  · Indonesia: both sides carry an instrument key (type + number + year, read in English or
    Indonesian: "Government Regulation No. 7 … 2001" = "Peraturan Pemerintah Nomor 7 Tahun
    2001") → the keys decide, nothing else is consulted
  · both sides carry OWN compound numbers ("152-FZ") and none agree — with the year, when both
    write one — → not the same law. Own = the number FIELD of a document; for a title without
    one, the title's HEAD only (a number in the subject is a reference to another law)
  then any ONE of —
  · name: equal or containing keys (`law_identity.name_key`: digits folded, Buddhist-era
    years dropped, combining marks kept, spaces removed; "English (native)" split in two; a
    gold law-scoped URL whose slug is a title counts as a name), where containment needs the
    short key to cover ≥ 70% of the long one, and years (when both have one), instrument kind
    (act / rules / code of practice / notification …, same script only) and amending-vs-
    principal must agree
  · Act number from the name ("Act 709" — never "Act 2012") against the other's name or a
    document's bare number field ("709")
  · own compound number (as above), or a whole non-integer number field ("A1727"), exact
  · URL keys (`law_identity.url_identity_keys`: never a year, a date folder, a digit run
    inside a token, or a query-less path whose identity is in its query)
  · corpus side only, additionally `linkage.link_law` (token-overlap + type-word guard)
Article identity: `harness.label_section_key` on the gold side, `harness.section_key` on ours
("Section 26" / "s 26" / "§26" / "Article 26(1)" / "第二十六条" / "มาตรา ๒๖" → "26"), compared
with `provision_scorecard._same_provision` (equal, or dotted parent/child).
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from backend.eval.gold_items import (GoldItem, GoldSourceUnavailable,  # noqa: E402
                                     load_gold_items, norm_indicator)
from backend import run_reach                                             # noqa: E402
from backend.eval import law_identity as li                             # noqa: E402
from backend.eval.harness import label_section_key, section_key        # noqa: E402
from backend.schemas import is_absence_note                            # noqa: E402
from tools.provision_scorecard import _same_provision                  # noqa: E402

STAGES = ("not_catalogued", "fetch_failed", "not_split", "not_shortlisted",
          "graded_away", "wrong_indicator", "hit")
UNKNOWN = "unknown_no_corpus"
#: corpus present but the shortlist was not computed (--no-shortlist)
UNRANKED = "unknown_no_shortlist"
#: catalogued, but the store holds no version row for any matching law — a build that has not
#: reached it yet. Not a fetch failure: nothing was attempted, so nothing failed.
UNFETCHED = "unknown_not_fetched"
ABSENCE_STAGES = ("absence_hit", "absence_stated_other_evidence", "absence_stated_bare",
                  "absence_missed")
ALL_STAGES = STAGES + ABSENCE_STAGES + (UNRANKED, UNFETCHED, UNKNOWN)
NINE = ("SG", "AU", "MY", "CN", "IN", "MN", "TH", "RU", "ID")

# ─────────────────────────── identity keys ───────────────────────────
# The rules themselves live in backend/eval/law_identity.py (pure functions, each with its
# false-match guard); this section only decides WHICH text of a citation feeds which rule.
name_key = li.name_key
_MIN_KEY = li.MIN_KEY
_FIELD_ACTNO = re.compile(r"^[A-Z]?\d{1,4}[A-Z]?$")


def _num_keys(nums, names=()) -> set[str]:
    """Own compound number tokens alone, without their years."""
    return {n for n, _ in _own_numbers(list(nums), list(names))}


def _own_numbers(nums: list[str], names: list[str]) -> set[tuple[str, int | None]]:
    """(number, year) pairs that are the citation's OWN compound numbers ("152-FZ",
    "11/ABC.02/2020"): those in its number fields, and those in the HEAD of each name. A
    number in the subject part of a title is a reference to another law and is not read."""
    out: set[tuple[str, int | None]] = set()
    for n in nums:
        out |= li.number_keys(n)
    for n in names:
        out |= li.number_keys(li.title_head(n))
    return out


def _plain_numbers(nums) -> set[str]:
    """Number fields that are neither compound nor a bare integer ("A1727", "PDPA2012"):
    compared whole, by equality only."""
    return {p for p in (li.plain_number(n) for n in nums if not li.number_keys(n)) if p}


def _url_keys(urls) -> set[str]:
    out: set[str] = set()
    for u in urls:
        out |= li.url_identity_keys(u)
    return out


def _inst_keys(econ: str, texts) -> set[str]:
    """Indonesian instrument keys (type + number + year); other economies have none."""
    if econ != "ID":
        return set()
    return {k for k in (li.id_instrument_key(t) for t in texts if t) if k}


def _inst_keys_of_urls(econ: str, urls) -> set[str]:
    """The instrument the cited PAGE is, read from its address ("…/perpres-no-7-tahun-2015").

    A citation's written name and its link can disagree (the predecessor's number beside the
    successor's page). The veto in `same_law` then refused the very document the citation links
    to, whatever the run had found. Only when the links name exactly ONE instrument: a citation
    listing several pages does not say which of them it means."""
    segs = [unquote(urlsplit((u or "").strip()).path).rstrip("/").rsplit("/", 1)[-1]
            for u in urls]
    keys = _inst_keys(econ, [re.sub(r"[-_]+", " ", s) for s in segs])
    return keys if len(keys) == 1 else set()


def gold_key(it: GoldItem) -> dict:
    names = [n for n in it.law_names if n]
    # A law-scoped URL whose last segment is the portal's own title for the law is one more
    # name for it (only names: its numbers are not read).
    slugs = [s for s in (li.url_slug_name(u) for u in it.urls) if s]
    carried = _carried_by(it)
    section = label_section_key(_present_number(it)) if it.level == "article" else None
    return {"carried_by": carried,
            "indicator": it.indicator_id, "level": it.level, "kind": it.kind,
            "names": li.name_keys(names + slugs),
            "nums": _own_numbers([n for n in it.law_numbers if n], names),
            "plain": _plain_numbers(it.law_numbers),
            "act_nos": li.act_numbers(names), "urls": _url_keys(it.urls),
            "inst": _inst_keys(it.economy, names) | _inst_keys_of_urls(it.economy, it.urls),
            "section": (carried or {}).get("section") or section}


def _ident(names, nums=(), urls=(), econ: str = "") -> dict:
    """Identity of a document / exported row / catalogue law. Its own number is its number
    FIELD when it has one, else what the head of its title says."""
    names = [n for n in names if n]
    nums = [n for n in nums if n and n.strip()]
    own = _own_numbers(nums, [] if nums else names)
    own_years = frozenset().union(*(li.years(t) for t in (nums or
                                                            [li.title_head(n) for n in names])))
    acts = li.act_numbers(names) | {n.strip().upper() for n in nums
                                    if _FIELD_ACTNO.match(n.strip().upper())}
    return {"names": li.name_keys(names, own_years), "nums": own,
            "plain": _plain_numbers(nums), "act_nos": acts,
            "urls": _url_keys(u for u in urls if u), "inst": _inst_keys(econ, names + nums)}


def _has_identity(k: dict) -> bool:
    return bool(k["names"] or k["urls"] or k["nums"] or k.get("plain") or k["act_nos"]
                or k.get("inst"))


def _kinds_agree(a: dict, b: dict) -> bool:
    """False only when BOTH sides name an instrument kind and no kind is shared. A series
    number such as "No. 1/2025" is reused by every series of a regulator: on the first real
    corpus run a Commissioner's CIRCULAR No. 1/2025 matched the PUBLIC CONSULTATION PAPER
    No. 1/2025 on the number alone."""
    ka = {n.kind for n in a.get("names", ()) if getattr(n, "kind", None)}
    kb = {n.kind for n in b.get("names", ()) if getattr(n, "kind", None)}
    return not (ka and kb) or bool(ka & kb)


def _carried_by(it: GoldItem) -> dict | None:
    """The key of the principal law whose CONSOLIDATED text carries the amending law `it` cites.

    The pipeline reads the consolidated text by design, so the panel's "Amendment Act 2024" is the
    amended Act of 2010 under another name. Which text carries which amendment is a checked fact
    (the inserted articles were looked up in the text read), kept in `CONSOLIDATED`, never guessed
    from the names. `article` there is the article's number in the consolidated text."""
    for r in _consolidated():
        if r["economy"] == it.economy and r["amending_law"] in it.law_names:
            key = _ident([r["principal_law"]], [r["principal_number"]], [], it.economy)
            key["section"] = label_section_key(r["article"]) if r["article"] else None
            return key
    return None


CONSOLIDATED = ROOT_DIR / "research" / "benchmark" / "consolidated_in.csv"
RENUMBERED = ROOT_DIR / "research" / "benchmark" / "renumbered.csv"


def _present_number(it: GoldItem) -> str:
    """The cited article's number in the law's PRESENT text, which is the one the pipeline reads.

    A revision that inserts articles moves the later ones: the panel's "Article 37" is Article 39
    today, and today's 37 is about something else. So the new number REPLACES the old one and is
    never accepted beside it. Each line of `RENUMBERED` was checked on both texts."""
    for r in _renumbered():
        if (r["economy"] == it.economy and r["old_article"] == (it.article or "").strip()
                and any(r["law"] in n for n in it.law_names)):
            return r["new_article"]
    return it.article


@lru_cache(maxsize=1)
def _renumbered() -> tuple[dict, ...]:
    if not RENUMBERED.is_file():
        return ()
    with RENUMBERED.open(encoding="utf-8-sig", newline="") as f:
        return tuple(csv.DictReader(f))


@lru_cache(maxsize=1)
def _consolidated() -> tuple[dict, ...]:
    if not CONSOLIDATED.is_file():
        return ()
    with CONSOLIDATED.open(encoding="utf-8-sig", newline="") as f:
        return tuple(csv.DictReader(f))


def same_law(k: dict, ident: dict) -> str:
    """How `ident` (an output row, run document or catalogue law) is the gold law; '' if not.

    Two vetoes come first: an Indonesian instrument key on both sides that disagrees, or own
    compound numbers on both sides none of which agree, means two different instruments
    however the names or URLs look. An amending law is also its principal's consolidated text
    (`_carried_by`)."""
    if k.get("carried_by") and same_law(k["carried_by"], ident):
        return "consolidated"
    gi, di = k.get("inst") or set(), ident.get("inst") or set()
    if gi and di:
        return "instrument" if gi & di else ""
    gn = {n for n, _ in k["nums"]}
    dn = {n for n, _ in ident.get("nums", ())}
    if gn and dn and not li.numbers_match(k["nums"], ident["nums"]):
        return ""
    # Act numbers on both sides that disagree are two Acts, however alike the names: on the
    # first real corpus run "FINANCIAL SERVICES ACT 2013" (Act 758) name-contained into
    # "ISLAMIC FINANCIAL SERVICES ACT 2013" (Act 759) and each matched the other.
    ga, da = k["act_nos"], ident.get("act_nos", set())
    if ga and da and not ga & da:
        return ""
    if any(li.names_match(a, b) for a in k["names"] for b in ident.get("names", ())):
        return "name"
    if ga & da:
        return "act_no"
    if gn and dn and _kinds_agree(k, ident) or (k.get("plain", set()) & ident.get("plain", set())):
        return "number"
    if k["urls"] & ident.get("urls", set()):
        return "url"
    return ""


# ─────────────────────────── run outputs ───────────────────────────
_TS_RE = re.compile(r"_(\d{8}-\d{6})\.csv$")
_RANK_RE = re.compile(r"shortlist rank=(\d+)")


def find_runs(economies, run_dirs=None) -> dict[str, tuple[str, str | None]]:
    """{economy: (csv, json-or-None)} — the newest `<EC>_P67_<ts>.csv` by its timestamp,
    searched in `run_dirs` or, by default, everywhere under outputs/. Runs set aside as invalid
    (`not_a_result`) are skipped, and naming such a folder is an error."""
    for d in run_dirs or ():
        run_reach.refuse_set_aside(d)
    pats = [f"{d}/{{e}}_P67_*.csv" for d in run_dirs] if run_dirs \
        else [str(ROOT_DIR / "outputs" / "**" / "{e}_P67_*.csv")]
    out = {}
    for e in economies:
        hits = [h for p in pats for h in glob.glob(p.format(e=e), recursive=True)]
        hits = [h for h in hits if _TS_RE.search(h) and not run_reach.is_set_aside(h)]
        if not hits:
            continue
        best = max(hits, key=lambda h: _TS_RE.search(h).group(1))
        js = best[:-4] + ".json"
        out[e] = (best, js if os.path.isfile(js) else None)
    return out


def _row(ind, law, num, section, url, econ: str = "", **extra) -> dict:
    d = _ident([law], [num], [url], econ)
    d.update({"indicator": norm_indicator(ind) or ind, "raw_name": law, "raw_section": section,
              "section": section_key(section or "")}, **extra)
    return d


def _econ_of(path: str) -> str:
    return os.path.basename(path).split("_", 1)[0].upper()


def rows_from_csv(path: str) -> list[dict]:
    """Exported rows, each with what it states (`finding`): "measure", "absence" (a citation
    showing there is none), "bare_absence" ("No provision found": a statement, no citation)."""
    out = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            law = (r.get("Law Name") or "").strip()
            if not law or law == "Not assessed" or "no evidence" in law.lower():
                continue
            finding = ("bare_absence" if law == "No provision found" else
                       "absence" if is_absence_note(r.get("Notes")) else "measure")
            out.append(_row(r.get("Indicator ID") or "", law, r.get("Law Number / Ref") or "",
                            r.get("Article / Section") or r.get("Article/Section") or "",
                            r.get("Source URL") or "", econ=_econ_of(path),
                            confidence=r.get("Confidence") or "",
                            finding=finding, status="exported"))
    return out


def load_run_json(path: str) -> tuple[list[dict], list[dict]]:
    """(quarantined mapping rows, fetched-document identities) from a run's JSON trace."""
    with open(path, encoding="utf-8") as f:
        j = json.load(f)
    quar = []
    for m in j.get("mappings") or []:
        if (m.get("review_status") or "") != "quarantined":
            continue
        rank = next((int(x.group(1)) for s in (m.get("retrieval_log") or [])
                     for x in [_RANK_RE.search(str(s))] if x), None)
        quar.append(_row(m.get("indicator_id") or "", m.get("law_name") or "",
                         m.get("law_number") or "", m.get("article_section") or "",
                         m.get("source_url") or "", econ=_econ_of(path),
                         confidence=m.get("confidence_score"),
                         status="quarantined", rank=rank))
    docs = [_ident([d.get("title") or "", d.get("law_name") or ""], [d.get("law_number") or ""],
                   [d.get("source_url") or ""], _econ_of(path))
            for d in (j.get("run") or {}).get("documents") or []]
    return quar, docs


# ─────────────────────────── corpus view ───────────────────────────
@dataclass
class CorpusView:
    """What the stored corpus says about one economy. Plain data so tests can build one."""
    laws: list[dict]                                # law_id, title, law_number, urls, state, error
    sections: dict[str, list[str]]                  # law_id → section keys of its provisions
    # law_id → per provision (aligned with `sections`), the dotted clause labels its TEXT
    # carries ("3.1", "4.10"). Empty = not computed (old behaviour: a parent covers any child).
    clauses: dict[str, list[frozenset]] = field(default_factory=dict)
    shortlist: dict[str, dict[str, list[tuple[int, str | None]]]] | None = None
    #          indicator → law_id → [(rank, section key)]; None = not computed
    k: dict[str, int] = field(default_factory=dict)
    n_provisions: int = 0
    linked: dict[str, set[str]] = field(default_factory=dict)  # gold name → law_ids (linkage)
    # Further shortlists, for REACH columns only (they never decide the stage):
    # label ("2x", "rundocs" …) → (indicator → law_id → [(rank, section key)], indicator → k)
    extra: dict[str, tuple[dict, dict[str, int]]] = field(default_factory=dict)
    # law_ids each label's shortlist was drawn from (None = the whole store)
    extra_scope: dict[str, int] = field(default_factory=dict)


def _read_retry(fn, attempts: int = 8):
    """The store may be mid-write by a running corpus build: retry a locked read."""
    from sqlalchemy.exc import OperationalError
    for i in range(attempts):
        try:
            return fn()
        except OperationalError as e:
            if "locked" not in str(e).lower() or i == attempts - 1:
                raise
            time.sleep(0.5 * 2 ** i)


def load_corpus_view(econ: str, indicators: set[str], shortlist: bool = True,
                     k_mults: tuple[float, ...] = (1.0,)) -> CorpusView | None:
    """None when the store has no laws for `econ` — the caller reports unknown_no_corpus.

    The shortlist is L4 (`backend.corpus.select`) — the shipped selection path over the whole
    stored corpus, at the shipped per-economy budget; `k_mults` beyond the first add REACH
    columns at a multiple of that budget (they never decide the stage)."""
    from backend.corpus import select as l4
    from backend.corpus import store
    laws = _read_retry(lambda: store.list_laws(econ))
    if not laws:
        return None
    vers = _read_retry(lambda: store.versions_for([l["law_id"] for l in laws]))
    view_laws = []
    for l in laws:
        v = vers.get(l["law_id"]) or {}
        view_laws.append(catalogue_ident(l, v, econ))
    from backend.eval import harness
    provs = l4.load_economy(econ)
    v2l = _read_retry(lambda: harness.version_law_map(econ))
    secs: dict[str, list[str]] = defaultdict(list)
    cls: dict[str, list[frozenset]] = defaultdict(list)
    for p in provs:
        lid = v2l.get(p.doc_id)
        if lid:
            secs[lid].append(section_key(p.article_section or ""))
            cls[lid].append(clause_labels(p.verbatim_snippet))
    view = CorpusView(laws=view_laws, sections=dict(secs), clauses=dict(cls),
                      n_provisions=len(provs))
    view._provs, view._v2l = provs, v2l          # reused by add_shortlist
    if shortlist and provs:
        for i, m in enumerate(k_mults):
            sl_, ks = compute_shortlist(econ, provs, v2l, indicators, k_mult=m)
            if i == 0:
                view.shortlist, view.k = sl_, ks
            else:
                view.extra[f"{m:g}x"] = (sl_, ks)
    return view


def catalogue_ident(law: dict, version: dict, econ: str) -> dict:
    """Identity of a catalogue law. Its ACT NUMBER comes from its number field only: a title
    such as "List of Compound Cases Under the Personal Data Protection Act 2010 (Act 709)"
    names another law's number in its subject, and on the first real run (MY, 2026-12-19) that
    made a pdp.gov.my enforcement list count as the PDPA. A genuine copy without a number
    field ("Personal Data Protection Act 2010 [Act 709]") still matches by name."""
    field_no = (law.get("law_number") or "").strip()
    d = _ident([law.get("title") or ""], [field_no],
               [law.get("source_url") or "", law.get("body_url") or ""], econ)
    d["act_nos"] = {field_no.upper()} if _FIELD_ACTNO.match(field_no.upper()) else set()
    d.update(law_id=law["law_id"], title=law.get("title") or "", state=version.get("state"),
             error=(version.get("error") or "")[:80], _raw=law)
    return d


_CLAUSE_RE = re.compile(r"(?:^|(?<=\s))(\d{1,3}(?:\.\d{1,3})+)(?=[\s.):]|$)")


def clause_labels(text: str) -> frozenset:
    """Dotted clause labels a provision's text carries at a token start ("3.1", "4.10")."""
    return frozenset(m.group(1).lower() for m in _CLAUSE_RE.finditer(text or ""))


def _covers_clause(k: dict, sec: str | None, labels: frozenset | None) -> bool:
    """`_covers`, plus one guard for DOTTED citations (code-of-practice clauses "3.1", "4.10").

    The parent rule (a provision keyed "3" covers a cited "3.1") rests on the provision
    carrying the article's whole text. On a code of practice that is false: the splitter cut
    it at PART level (which section_key drops as structural) and the only provision keyed "3"
    was a table-of-contents line, "3. Data Correction Request Form" — so the ledger reported
    clauses 3.1/3.4/3.2 as present and shortlisted when their text was elsewhere. A
    parent-only match for a dotted citation now needs the clause label in the text."""
    if not _covers(k, sec):
        return False
    want = k.get("section")
    if k["level"] == "law" or labels is None or not want or "." not in want:
        return True
    if sec == want or (sec or "").startswith(want + "."):
        return True
    return want in labels


def compute_shortlist(econ: str, provs: list, v2l: dict[str, str], indicators,
                      k_mult: float = 1.0) -> tuple[dict, dict[str, int]]:
    """(indicator → law_id → [(rank, section key, clause labels)], indicator → k) through L4.

    The `@v2` selector ranks ONE copy of a text stored several times (`result["aliases"]`: copy →
    the provision ranked in its place). The grader then reads the copy's words too, so a law that
    holds only the copy is credited with the rank of the canonical provision, under ITS OWN
    article number. Without this, a law cited by the answer key vanished from the shortlist
    whenever another document's copy of the same section was the one ranked."""
    from backend.corpus import select as l4
    res = l4.select_economy(econ, indicator_ids=sorted(indicators), k_mult=k_mult,
                            provisions=provs, store_result=False, log=lambda _m: None)
    by_id = {p.provision_id: p for p in provs}
    copies: dict[str, list[str]] = defaultdict(list)
    for copy, canonical in (res.get("aliases") or {}).items():
        copies[canonical].append(copy)
    out: dict[str, dict] = {}
    for ind, cands in res["candidates"].items():
        by_law: dict[str, list] = defaultdict(list)
        for c in cands:
            for pid in (c.provision_id, *copies.get(c.provision_id, ())):
                p = by_id.get(pid)
                lid = v2l.get(p.doc_id) if p else None
                if lid:
                    by_law[lid].append((c.rank, section_key(p.article_section or ""),
                                        clause_labels(p.verbatim_snippet)))
        out[ind] = dict(by_law)
    return out, {ind: res["k"] for ind in res["candidates"]}


def add_subset_shortlist(view: CorpusView, econ: str, label: str, law_ids: set[str],
                         indicators) -> None:
    """A REACH column from a sub-corpus: only the provisions of `law_ids` (e.g. the laws the
    live run actually fetched), with the budget the shipped rule gives THAT corpus size. Same
    extraction, same selector — the only thing that differs is the document set."""
    provs = [p for p in view._provs if view._v2l.get(p.doc_id) in law_ids]
    view.extra_scope[label] = len(law_ids)
    if not provs:
        view.extra[label] = ({ind: {} for ind in indicators}, {ind: 0 for ind in indicators})
        return
    view.extra[label] = compute_shortlist(econ, provs, view._v2l, indicators)


_FILE_EXT = re.compile(r"\.(?:pdf|docx?|html?)$")


def _file_keys(ident: dict) -> set[str]:
    """host|file-name of each document URL, for a file whose name is specific enough
    (≥ 12 chars before the extension). pdp.gov.my moved every upload from
    /ppdpv1/wp-content/… to /wp-content/… between the September run and the corpus build, so
    the same PDF had two URLs and the literal URL key never met."""
    out = set()
    for u in ident.get("urls", ()):
        if "?" in u or "#" in u:
            continue
        host, _, path = u.partition("/")
        name = path.rsplit("/", 1)[-1]
        if _FILE_EXT.search(name) and len(_FILE_EXT.sub("", name)) >= 12:
            out.add(f"{host}|{name}")
    return out


def run_doc_law_ids(view: CorpusView, docs: list[dict]) -> set[str]:
    """Catalogue laws that are one of the run's fetched documents: the law identity rules, or
    the same file name on the same host (a portal that re-rooted its upload paths)."""
    out = set()
    for d in docs:
        fk = _file_keys(d)
        for l in view.laws:
            if (_has_identity(d) and same_law(d, l)) or (fk and fk & _file_keys(l)):
                out.add(l["law_id"])
    return out


def link_gold_names(view: CorpusView, econ: str, items: list[GoldItem]) -> None:
    """Fill view.linked through `linkage.link_law` (the conservative name linker)."""
    from backend.eval.linkage import link_law
    catalogue = [l["_raw"] for l in view.laws if "_raw" in l]
    for it in items:
        for nm in it.law_names:
            if nm not in view.linked:
                lk = link_law(econ, nm, catalogue, label_urls=it.urls)
                view.linked[nm] = {lk.law_id} if lk.law_id else set()


# ─────────────────────────── classification ───────────────────────────
def _covers(k: dict, sec: str | None) -> bool:
    return k["level"] == "law" or _same_provision(sec, k["section"])


def _states(r: dict) -> str:
    return r.get("finding") or "measure"


def classify_absence(k: dict, accepted: list[dict]):
    """The same four values as `classify_output`, for an item that records an ABSENCE."""
    here = [r for r in accepted if r["indicator"] == k["indicator"]]
    cited = [r for r in here if _states(r) == "absence"]
    right = [r for r in cited if _covers(k, r["section"]) and same_law(k, r)]
    if right:
        r = right[0]
        return "absence_hit", "absence_hit", f"via {same_law(k, r)}; conf {r.get('confidence')}", r
    if cited:
        n_law = sum(1 for r in cited if same_law(k, r))
        ev = f"{len(cited)} absence row(s), " + (f"{n_law} from this law at other articles"
                                                 if n_law else "none from this law")
        return "absence_stated_other_evidence", "absence_stated_other_evidence", ev, cited[0]
    bare = [r for r in here if _states(r) == "bare_absence"]
    if bare:
        return ("absence_stated_bare", "absence_stated_bare",
                "a 'No provision found' row, without a citation", bare[0])
    if here:
        this = [r for r in here if _covers(k, r["section"]) and same_law(k, r)]
        return ("absence_missed", "absence_missed", f"{len(here)} measure row(s) filed under it"
                + ("; one is this very provision" if this else ""), (this or here)[0])
    return "absence_missed", "absence_missed", "no row for this indicator", None


def classify_output(k: dict, accepted: list[dict], quarantined: list[dict]):
    """(output_stage, decided_stage | None, evidence, matched row) from the run's own files."""
    if k.get("kind") == "absence":
        return classify_absence(k, accepted)
    cites = [r for r in accepted if _covers(k, r["section"]) and same_law(k, r)]
    same = [r for r in cites if _states(r) == "measure"]
    right = [r for r in same if r["indicator"] == k["indicator"]]
    if right:
        r = right[0]
        return "hit", "hit", f"via {same_law(k, r)}; conf {r.get('confidence')}", r
    others = sorted({x["indicator"] for x in same})
    also = f"; also accepted under {','.join(others)}" if others else ""
    q = [r for r in quarantined if r["indicator"] == k["indicator"]
         and _covers(k, r["section"]) and same_law(k, r)]
    if q:
        r = q[0]
        return "missing", "graded_away", (f"quarantined in the run (conf {r.get('confidence')}, "
                                          f"shortlist rank {r.get('rank')}){also}"), r
    denied = [r for r in cites if _states(r) == "absence" and r["indicator"] == k["indicator"]]
    if denied:
        return "missing", "graded_away", f"cited as evidence of ABSENCE{also}", denied[0]
    if same:
        return "wrong_indicator", "wrong_indicator", f"filed as {','.join(others)}", same[0]
    return "missing", None, "", None


def classify_corpus(k: dict, view: CorpusView, gold_names=()) -> tuple[str, str, list[str]]:
    """(stage, evidence, matched law_ids) from the stored corpus, top-down."""
    linked = set().union(*(view.linked.get(n, set()) for n in gold_names)) if gold_names else set()
    hits = [l for l in view.laws if l["law_id"] in linked or same_law(k, l)]
    if not hits:
        return "not_catalogued", f"no catalogue law matches ({len(view.laws)} laws)", []
    ids = [l["law_id"] for l in hits]
    states = {l.get("state") for l in hits}
    if states == {None}:
        return UNFETCHED, "catalogued; no version row yet (build incomplete?)", ids
    if "split" not in states:
        if states & {"shell", "extracted", "fetched"}:
            return "not_split", f"state={sorted(s for s in states if s)}", ids
        err = next((l["error"] for l in hits if l.get("error")), "no error recorded")
        return "fetch_failed", err, ids
    secs = [s for lid in ids for s in view.sections.get(lid, [])]
    labs = [c for lid in ids for c in (view.clauses.get(lid)
                                       or [None] * len(view.sections.get(lid, [])))]
    if k["level"] == "article":
        if not any(_covers_clause(k, s, c) for s, c in zip(secs, labs)):
            buried = [s for s, c in zip(secs, labs) if c and k["section"] in c]
            return "not_split", (f"{len(secs)} provisions, none covering {k['section']}"
                                 + (f"; its label is in the text of {len(buried)} larger "
                                    f"chunk(s) - not split at clause level" if buried else "")), ids
    elif not secs:
        return "not_split", "law split into 0 current provisions", ids
    if view.shortlist is None:
        return UNRANKED, f"in corpus ({len(secs)} provisions); shortlist not computed", ids
    sl = view.shortlist.get(k["indicator"], {})
    kk = view.k.get(k["indicator"])
    ranks = [e[0] for lid in ids for e in sl.get(lid, [])
             if _covers_clause(k, e[1], e[2] if len(e) > 2 else None)]
    if ranks:
        return "graded_away", (f"corpus shortlist rank {min(ranks)} of {kk}; "
                               f"not exported by the run"), ids
    return "not_shortlisted", f"not in top {kk} of {view.n_provisions}", ids


def _best_rank(k: dict, sl: dict | None, ids: list[str]) -> int | None:
    if not sl:
        return None
    ranks = [e[0] for lid in ids for e in sl.get(lid, [])
             if _covers_clause(k, e[1], e[2] if len(e) > 2 else None)]
    return min(ranks) if ranks else None


def corpus_reach(k: dict, view: CorpusView, gold_names=()) -> dict:
    """The corpus-side ladder for EVERY item, whatever the run exported — the reach question
    ("could today's selector over the whole store put it in front of the grader?") is not the
    stage question, and an item the run hit says nothing about whether the store holds it.

    corpus_stage ∈ not_catalogued / unknown_not_fetched / fetch_failed / not_split /
    not_shortlisted / shortlisted / unknown_no_shortlist."""
    stage, ev, ids = classify_corpus(k, view, gold_names)
    if stage == "graded_away":
        stage = "shortlisted"
    out = {"corpus_stage": stage, "corpus_evidence": ev,
           "rank_1x": _best_rank(k, view.shortlist.get(k["indicator"]) if view.shortlist
                                 else None, ids)}
    for label, (sl_, _ks) in view.extra.items():
        out[f"rank_{label}"] = _best_rank(k, sl_.get(k["indicator"]), ids)
    return out


def load_run_data(runs: dict, economies) -> dict[str, tuple]:
    """{economy: (exported rows, quarantined rows, documents | None)}"""
    out = {}
    for e in economies:
        csv_p, json_p = runs.get(e, (None, None))
        quar, docs = load_run_json(json_p) if json_p else ([], None)
        out[e] = (rows_from_csv(csv_p) if csv_p else [], quar, docs)
    return out


def absence_guard(items: list[GoldItem], run_data: dict[str, tuple]) -> dict:
    """Do we state an absence where the key does, and only there? Over (economy, indicator)
    pairs of the economies that have a run: `both` pairs carry measures AND absences in the key,
    so neither answer is wrong there."""
    kinds: dict[tuple[str, str], set[str]] = defaultdict(set)
    for it in items:
        if run_data.get(it.economy, ([],))[0]:
            kinds[(it.economy, it.indicator_id)].add(it.kind)
    said = {(e, r["indicator"]) for e, d in run_data.items() for r in d[0]
            if _states(r) in ("absence", "bare_absence")}
    groups = {"measure": [], "absence": [], "both": []}
    for pair, ks in sorted(kinds.items()):
        groups["both" if len(ks) == 2 else next(iter(ks))].append(pair)
    return {g: {"pairs": len(ps), "stated": [p for p in ps if p in said]}
            for g, ps in groups.items()}


def ledger_rows(items: list[GoldItem], runs: dict, corpus: dict[str, CorpusView | None],
                run_data: dict | None = None) -> list[dict]:
    """One row per gold item. `run_data` = {econ: (accepted, quarantined, docs)} — passed in
    by tests; loaded from `runs` when absent."""
    given = set(run_data or {})
    run_data = dict(run_data or {})
    out = []
    for it in items:
        e = it.economy
        if e not in run_data:
            run_data.update(load_run_data(runs, [e]))
        acc, quar, docs = run_data[e]
        k = gold_key(it)
        has_run = bool(runs.get(e)) or e in given
        out_stage, stage, ev, row = classify_output(k, acc, quar)
        if it.kind == "absence" and not has_run:
            out_stage, stage, ev, row = "missing", UNKNOWN, "no run for this economy", None
        basis = ("output" if stage in ("hit", "wrong_indicator") + ABSENCE_STAGES
                 else ("run_json" if stage else ""))
        run_side, law_ids = "", []
        if docs is not None:
            run_side = "law_in_run_docs" if any(same_law(k, d) for d in docs) \
                else "law_not_in_run_docs"
        if stage is None:
            view = corpus.get(e)
            if view is None:
                stage, basis = UNKNOWN, "none"
                ev = "no corpus view (store empty for this economy, or --no-corpus)"
            else:
                stage, ev, law_ids = classify_corpus(k, view, it.law_names)
                basis = "corpus"
        if not _has_identity(k):
            ev = (ev + "; " if ev else "") + "gold item carries no usable law identity"
        view = corpus.get(e)
        reach = corpus_reach(k, view, it.law_names) if view is not None else {}
        out.append({
            "source": it.source, "split": it.split, "item_id": it.item_id, "economy": e,
            "pillar": it.pillar, "indicator": it.indicator_id, "level": it.level,
            "law": (it.law_names or [""])[0], "article": it.article,
            "section_key": k["section"] or "", "finding": it.finding, "kind": it.kind,
            "contested": int(it.contested), "stage": stage,
            "output_stage": out_stage if has_run else "no_run", "basis": basis,
            "evidence": ev, "run_side": run_side,
            "matched_row": (f"{row['indicator']} | {row['raw_name'][:60]} | {row['raw_section']}"
                            if row else ""),
            "corpus_law_ids": ";".join(law_ids),
            "run_file": os.path.relpath(runs[e][0], ROOT_DIR) if runs.get(e) else "",
            **{kk: ("" if v is None else v) for kk, v in reach.items()},
        })
    return out


def reach_table(rows: list[dict], views: dict[str, CorpusView | None]) -> str:
    """Per economy: how far the gold items get into the stored corpus and its shortlists.

    in_store = catalogued AND split with the cited article present (the whole-corpus ceiling:
    k = every provision); each rank column counts items whose cited provision is in that
    shortlist."""
    labels = sorted({c[5:] for r in rows for c in r if c.startswith("rank_")},
                    key=lambda s: (s != "1x", s))
    head = ["economy", "n", "law in run docs", "catalogued", "split (article present)"] + \
        [f"shortlist {lb}" for lb in labels]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for e in sorted({r["economy"] for r in rows}):
        rs = [r for r in rows if r["economy"] == e and r.get("corpus_stage")]
        if not rs:
            continue
        cat = sum(r["corpus_stage"] not in ("not_catalogued",) for r in rs)
        split = sum(r["corpus_stage"] in ("not_shortlisted", "shortlisted", UNRANKED) for r in rs)
        cells = [e, str(len(rs)), str(sum(r["run_side"] == "law_in_run_docs" for r in rs)),
                 str(cat), str(split)]
        v = views.get(e)
        for lb in labels:
            ks = (v.k if lb == "1x" else v.extra.get(lb, ({}, {}))[1]) if v else {}
            kv = sorted(set(ks.values())) if ks else []
            cells.append(f"{sum(r.get('rank_' + lb) not in ('', None) for r in rs)}"
                         + (f" (k={'/'.join(map(str, kv))})" if kv else ""))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


# ─────────────────────────── summary ───────────────────────────
_SHORT = {"not_catalogued": "not_cat", "fetch_failed": "fetch", "not_split": "not_split",
          "not_shortlisted": "not_sl", "graded_away": "graded", "wrong_indicator": "wrong",
          "hit": "hit", "absence_hit": "abs_hit", "absence_stated_other_evidence": "abs_other",
          "absence_stated_bare": "abs_bare", "absence_missed": "abs_missed", UNRANKED: "unranked", UNFETCHED: "unfetched", UNKNOWN: "unknown"}


def summarise(rows: list[dict]) -> list[dict]:
    """Per (economy, indicator) stage counts, plus per-economy and ALL totals."""
    groups: dict[tuple[str, str], Counter] = defaultdict(Counter)
    for r in rows:
        for key in ((r["economy"], r["indicator"]), (r["economy"], "ALL"), ("ALL", "ALL")):
            c = groups[key]
            c["n"] += 1
            c[r["stage"]] += 1
            if r["stage"] == UNKNOWN:
                c["unk_in_docs"] += r["run_side"] == "law_in_run_docs"
                c["unk_not_in_docs"] += r["run_side"] == "law_not_in_run_docs"
    order = lambda kv: (kv[0][0] == "ALL", kv[0][0], kv[0][1] == "ALL", kv[0][1])  # noqa: E731
    return [{"economy": e, "indicator": i, **c} for (e, i), c in sorted(groups.items(), key=order)]


def render_markdown(summary: list[dict], cols=ALL_STAGES) -> str:
    used = [c for c in cols if any(s.get(c) for s in summary)] or list(STAGES)
    head = ["economy", "indicator", "n"] + [_SHORT[c] for c in used] + \
        (["unk: law in run docs", "unk: law not in run docs"] if UNKNOWN in used else [])
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for s in summary:
        cells = [s["economy"], s["indicator"], str(s["n"])] + [str(s.get(c, 0)) for c in used]
        if UNKNOWN in used:
            cells += [str(s.get("unk_in_docs", 0)), str(s.get("unk_not_in_docs", 0))]
        bold = s["indicator"] == "ALL"
        lines.append("| " + " | ".join(f"**{c}**" if bold else c for c in cells) + " |")
    return "\n".join(lines)


def kind_table(rows: list[dict]) -> str:
    """The headline: per economy and in total, the two kinds side by side and combined. "lost
    later" = in the store or the run's documents and lost after discovery; "not discovered" =
    no document of the run is this law."""
    head = ["economy", "measure items", "hit", "wrong indicator", "graded away", "lost later",
            "not discovered", "absence items", "hit", "stated, other evidence",
            "stated, no citation", "missed", "ALL items", "ALL hit"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for e in sorted({r["economy"] for r in rows}) + ["ALL"]:
        rs = [r for r in rows if e in ("ALL", r["economy"])]
        me = [r for r in rs if r.get("kind") != "absence"]
        ab = [r for r in rs if r.get("kind") == "absence"]
        c, a = Counter(r["stage"] for r in me), Counter(r["stage"] for r in ab)
        rest = [r for r in me if r["stage"] not in ("hit", "wrong_indicator", "graded_away")]
        nd = sum(1 for r in rest if r["run_side"] == "law_not_in_run_docs")
        cells = [e, len(me), c["hit"], c["wrong_indicator"], c["graded_away"], len(rest) - nd, nd,
                 len(ab), a["absence_hit"], a["absence_stated_other_evidence"],
                 a["absence_stated_bare"], a["absence_missed"] + a[UNKNOWN], len(rs),
                 c["hit"] + a["absence_hit"]]
        lines.append("| " + " | ".join(f"**{x}**" if e == "ALL" else str(x) for x in cells) + " |")
    return "\n".join(lines)


def guard_lines(g: dict) -> str:
    name = lambda ps: ", ".join(f"{e} {i}" for e, i in ps) or "none"  # noqa: E731
    return "\n".join([
        f"- key records ONLY measures: absence stated in {len(g['measure']['stated'])} of "
        f"{g['measure']['pairs']} (each one is an error): {name(g['measure']['stated'])}",
        f"- key records ONLY absences: absence stated in {len(g['absence']['stated'])} of "
        f"{g['absence']['pairs']}",
        f"- key records both: absence stated in {len(g['both']['stated'])} of "
        f"{g['both']['pairs']}"])


# ─────────────────────────── CLI ───────────────────────────
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", choices=("panel", "benchmark"), default="panel")
    ap.add_argument("--split", nargs="*", default=None,
                    help="benchmark splits (default: dev)")
    ap.add_argument("--economies", nargs="*", default=list(NINE))
    ap.add_argument("--pillars", nargs="*", type=int, default=[6, 7])
    ap.add_argument("--run-dir", nargs="*", default=None,
                    help="directories holding <EC>_P67_<ts>.csv (default: newest under outputs/)")
    ap.add_argument("--no-shortlist", action="store_true",
                    help="skip recomputing the retrieval shortlist on the stored corpus")
    ap.add_argument("--no-corpus", nargs="*", default=None, metavar="EC",
                    help="ignore the corpus store (for these economies, or all if none named) "
                         "- e.g. while a build is still writing it")
    ap.add_argument("--k-mult", nargs="*", type=float, default=[1.0, 2.0],
                    help="shortlist depths as multiples of the shipped per-economy budget; the "
                         "FIRST decides the stage, the rest are reach columns (default 1 2)")
    ap.add_argument("--no-rundocs-reach", action="store_true",
                    help="skip the reach column computed on the run's own document set")
    ap.add_argument("--out-dir", default=str(ROOT_DIR / "logs"))
    ap.add_argument("--detail", action="store_true")
    a = ap.parse_args()

    econs = [e.upper() for e in a.economies]
    splits = a.split if a.split is not None else (["dev"] if a.source == "benchmark" else None)
    try:
        items = load_gold_items(a.source, splits=splits, economies=econs, pillars=a.pillars)
    except GoldSourceUnavailable as exc:
        print(f"[stage_ledger] {exc}", file=sys.stderr)
        return 2
    runs = find_runs(econs, a.run_dir)

    corpus: dict[str, CorpusView | None] = {}
    skip = set(econs) if a.no_corpus == [] else {x.upper() for x in (a.no_corpus or [])}
    for e in econs:
        if e in skip:
            corpus[e] = None
            continue
        its = [i for i in items if i.economy == e]
        inds = {i.indicator_id for i in its}
        view = load_corpus_view(e, inds, not a.no_shortlist, tuple(a.k_mult or [1.0]))
        if view is not None:
            link_gold_names(view, e, its)
            if not a.no_shortlist and not a.no_rundocs_reach and runs.get(e, (0, 0))[1]:
                # The live run's documents, re-selected from the store: same extraction and
                # selector as the whole-corpus column, only the document set differs.
                _q, docs = load_run_json(runs[e][1])
                add_subset_shortlist(view, e, "rundocs", run_doc_law_ids(view, docs), inds)
        corpus[e] = view

    run_data = load_run_data(runs, econs)
    rows = ledger_rows(items, runs, corpus, {e: d for e, d in run_data.items() if e in runs})
    summary = summarise(rows)

    ts = time.strftime("%Y%m%d-%H%M%S")
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    tag = f"{a.source}{'-' + '+'.join(splits) if splits else ''}"
    csv_path = out / f"stage_ledger_{tag}_{ts}.csv"
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        # The reach columns exist only for economies with a stored corpus, not for every row.
        cols = list(dict.fromkeys(k for r in rows for k in r)) or ["item_id"]
        w = csv.DictWriter(f, fieldnames=cols, restval="")
        w.writeheader()
        w.writerows(rows)

    run_lines = [f"- {e}: `{os.path.relpath(runs[e][0], ROOT_DIR)}`"
                 + ("" if runs[e][1] else " (no JSON trace)") if e in runs
                 else f"- {e}: no run found" for e in econs]
    corpus_lines = [f"- {e}: " + (("IGNORED (--no-corpus)" if e in skip else "EMPTY")
                                  + " - corpus stages are unknown_no_corpus" if corpus[e]
                                  is None else f"{len(corpus[e].laws)} laws "
                                  f"({sum(1 for l in corpus[e].laws if l.get('state'))} with a "
                                  f"version), {corpus[e].n_provisions} provisions")
                    for e in econs]
    md = "\n".join([
        f"# Stage ledger - source={a.source} splits={splits or '-'} pillars={a.pillars}",
        f"\nGenerated {ts} by `tools/stage_ledger.py`. {len(items)} gold items.\n",
        "Runs used:", *run_lines, "\nCorpus store:", *corpus_lines, "",
        kind_table(rows), "",
        "Absence statements against the key, per (economy, indicator):", "",
        guard_lines(absence_guard(items, run_data)), "",
        "## Every stage, per indicator", "",
        render_markdown(summary), "",
        "## Reach (corpus side, every item - whatever the run exported)", "",
        reach_table(rows, corpus), "",
        *[f"- {e} `rundocs`: the {corpus[e].extra_scope['rundocs']} catalogue laws matching "
          f"the run's fetched documents, re-selected from the store at the shipped budget"
          for e in econs if corpus.get(e) is not None and "rundocs" in corpus[e].extra_scope],
        ""])
    md_path = out / f"stage_ledger_{tag}_{ts}.md"
    md_path.write_text(md, encoding="utf-8")

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    print(md)
    if a.detail:
        for r in rows:
            if r["stage"] not in ("hit", "absence_hit"):
                print(f"  {r['economy']} {r['indicator']} {r['stage']:<16} "
                      f"{r['law'][:50]} s.{r['article']}  [{r['evidence']}]")
    print(f"ledger: {csv_path}\nsummary: {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
