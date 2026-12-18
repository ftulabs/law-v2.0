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
                    the gold indicator (current retrieval code, current per-economy budget)
  not_split         the law was fetched, but the cited article is not a provision (shell,
                    no headings, numbering the splitter missed)
  fetch_failed      the law is catalogued, its body never arrived
  not_catalogued    no catalogue law matches it — a discovery failure

When the corpus store holds nothing for an economy, every item the output side cannot place is
`unknown_no_corpus` — never guessed. Its `run_side` column still records the one fact the run
trace does hold: whether the cited law is among the documents that run fetched
(`law_in_run_docs`) or not (`law_not_in_run_docs`: never discovered, or discovered and not
fetched — the trace lists only fetched documents, so the two cannot be told apart from it).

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
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from backend.eval.gold_items import (GoldItem, GoldSourceUnavailable,  # noqa: E402
                                     load_gold_items, norm_indicator)
from backend.eval import law_identity as li                             # noqa: E402
from backend.eval.harness import label_section_key, section_key        # noqa: E402
from tools.provision_scorecard import _same_provision                  # noqa: E402

STAGES = ("not_catalogued", "fetch_failed", "not_split", "not_shortlisted",
          "graded_away", "wrong_indicator", "hit")
UNKNOWN = "unknown_no_corpus"
#: corpus present but the shortlist was not computed (--no-shortlist)
UNRANKED = "unknown_no_shortlist"
#: catalogued, but the store holds no version row for any matching law — a build that has not
#: reached it yet. Not a fetch failure: nothing was attempted, so nothing failed.
UNFETCHED = "unknown_not_fetched"
ALL_STAGES = STAGES + (UNRANKED, UNFETCHED, UNKNOWN)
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


def gold_key(it: GoldItem) -> dict:
    names = [n for n in it.law_names if n]
    # A law-scoped URL whose last segment is the portal's own title for the law is one more
    # name for it (only names: its numbers are not read).
    slugs = [s for s in (li.url_slug_name(u) for u in it.urls) if s]
    return {"indicator": it.indicator_id, "level": it.level,
            "names": li.name_keys(names + slugs),
            "nums": _own_numbers([n for n in it.law_numbers if n], names),
            "plain": _plain_numbers(it.law_numbers),
            "act_nos": li.act_numbers(names), "urls": _url_keys(it.urls),
            "inst": _inst_keys(it.economy, names),
            "section": label_section_key(it.article) if it.level == "article" else None}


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


def same_law(k: dict, ident: dict) -> str:
    """How `ident` (an output row, run document or catalogue law) is the gold law; '' if not.

    Two vetoes come first: an Indonesian instrument key on both sides that disagrees, or own
    compound numbers on both sides none of which agree, means two different instruments
    however the names or URLs look."""
    gi, di = k.get("inst") or set(), ident.get("inst") or set()
    if gi and di:
        return "instrument" if gi & di else ""
    gn = {n for n, _ in k["nums"]}
    dn = {n for n, _ in ident.get("nums", ())}
    if gn and dn and not li.numbers_match(k["nums"], ident["nums"]):
        return ""
    if any(li.names_match(a, b) for a in k["names"] for b in ident.get("names", ())):
        return "name"
    if k["act_nos"] & ident.get("act_nos", set()):
        return "act_no"
    if gn and dn or (k.get("plain", set()) & ident.get("plain", set())):
        return "number"
    if k["urls"] & ident.get("urls", set()):
        return "url"
    return ""


# ─────────────────────────── run outputs ───────────────────────────
_TS_RE = re.compile(r"_(\d{8}-\d{6})\.csv$")
_RANK_RE = re.compile(r"shortlist rank=(\d+)")


def find_runs(economies, run_dirs=None) -> dict[str, tuple[str, str | None]]:
    """{economy: (csv, json-or-None)} — the newest `<EC>_P67_<ts>.csv` by its timestamp,
    searched in `run_dirs` or, by default, everywhere under outputs/."""
    pats = [f"{d}/{{e}}_P67_*.csv" for d in run_dirs] if run_dirs \
        else [str(ROOT_DIR / "outputs" / "**" / "{e}_P67_*.csv")]
    out = {}
    for e in economies:
        hits = [h for p in pats for h in glob.glob(p.format(e=e), recursive=True)]
        hits = [h for h in hits if _TS_RE.search(h)]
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
    """Exported (accepted) rows. 'No evidence' placeholders are not citations."""
    out = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            law = (r.get("Law Name") or "").strip()
            if not law or "no evidence" in law.lower():
                continue
            out.append(_row(r.get("Indicator ID") or "", law, r.get("Law Number / Ref") or "",
                            r.get("Article / Section") or r.get("Article/Section") or "",
                            r.get("Source URL") or "", econ=_econ_of(path),
                            confidence=r.get("Confidence") or "",
                            status="exported"))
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
    shortlist: dict[str, dict[str, list[tuple[int, str | None]]]] | None = None
    #          indicator → law_id → [(rank, section key)]; None = not computed
    k: dict[str, int] = field(default_factory=dict)
    n_provisions: int = 0
    linked: dict[str, set[str]] = field(default_factory=dict)  # gold name → law_ids (linkage)


def load_corpus_view(econ: str, indicators: set[str], shortlist: bool = True) -> CorpusView | None:
    """None when the store has no laws for `econ` — the caller reports unknown_no_corpus."""
    from backend.corpus import store
    laws = store.list_laws(econ)
    if not laws:
        return None
    vers = store.versions_for([l["law_id"] for l in laws])
    view_laws = []
    for l in laws:
        v = vers.get(l["law_id"]) or {}
        d = _ident([l.get("title") or ""], [l.get("law_number") or ""],
                   [l.get("source_url") or "", l.get("body_url") or ""], econ)
        d.update(law_id=l["law_id"], title=l.get("title") or "", state=v.get("state"),
                 error=(v.get("error") or "")[:80], _raw=l)
        view_laws.append(d)
    from backend.eval import harness
    provs = harness.load_provisions(econ)
    v2l = harness.version_law_map(econ)
    secs: dict[str, list[str]] = defaultdict(list)
    for p in provs:
        lid = v2l.get(p.doc_id)
        if lid:
            secs[lid].append(section_key(p.article_section or ""))
    view = CorpusView(laws=view_laws, sections=dict(secs), n_provisions=len(provs))
    if shortlist and provs:
        from backend.config import settings
        from backend.pipeline import retrieval_budget
        from backend.pipeline.mapping import _diverse_shortlist
        n = len(provs)
        grade_all = n <= settings.grade_all_max_provisions
        k = n if grade_all else retrieval_budget.shortlist_size(econ, n, 5)[0]
        view.shortlist = {}
        for ind in sorted(indicators):
            picked = provs if grade_all else _diverse_shortlist(
                ind, provs, k, settings.retrieve_per_law_k, log=lambda _m: None)
            by_law: dict[str, list] = defaultdict(list)
            for rank, x in enumerate(picked, 1):
                p = getattr(x, "provision", x)
                lid = v2l.get(p.doc_id)
                if lid:
                    by_law[lid].append((rank, section_key(p.article_section or "")))
            view.shortlist[ind] = dict(by_law)
            view.k[ind] = k
    return view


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


def classify_output(k: dict, accepted: list[dict], quarantined: list[dict]):
    """(output_stage, decided_stage | None, evidence, matched row) from the run's own files."""
    same = [r for r in accepted if _covers(k, r["section"]) and same_law(k, r)]
    right = [r for r in same if r["indicator"] == k["indicator"]]
    if right:
        r = right[0]
        return "hit", "hit", f"via {same_law(k, r)}; conf {r.get('confidence')}", r
    if same:
        r = same[0]
        others = sorted({x["indicator"] for x in same})
        return "wrong_indicator", "wrong_indicator", f"filed as {','.join(others)}", r
    q = [r for r in quarantined if r["indicator"] == k["indicator"]
         and _covers(k, r["section"]) and same_law(k, r)]
    if q:
        r = q[0]
        return "missing", "graded_away", (f"quarantined in the run (conf {r.get('confidence')}, "
                                          f"shortlist rank {r.get('rank')})"), r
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
    if k["level"] == "article":
        if not any(_same_provision(s, k["section"]) for s in secs):
            return "not_split", f"{len(secs)} provisions, none covering {k['section']}", ids
    elif not secs:
        return "not_split", "law split into 0 current provisions", ids
    if view.shortlist is None:
        return UNRANKED, f"in corpus ({len(secs)} provisions); shortlist not computed", ids
    sl = view.shortlist.get(k["indicator"], {})
    kk = view.k.get(k["indicator"])
    ranks = [r for lid in ids for (r, s) in sl.get(lid, []) if _covers(k, s)]
    if ranks:
        return "graded_away", (f"corpus shortlist rank {min(ranks)} of {kk}; "
                               f"not exported by the run"), ids
    return "not_shortlisted", f"not in top {kk} of {view.n_provisions}", ids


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
            csv_p, json_p = runs.get(e, (None, None))
            acc = rows_from_csv(csv_p) if csv_p else []
            quar, docs = load_run_json(json_p) if json_p else ([], None)
            run_data[e] = (acc, quar, docs)
        acc, quar, docs = run_data[e]
        k = gold_key(it)
        has_run = bool(runs.get(e)) or e in given
        out_stage, stage, ev, row = classify_output(k, acc, quar)
        basis = "output" if stage in ("hit", "wrong_indicator") else ("run_json" if stage else "")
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
        out.append({
            "source": it.source, "split": it.split, "item_id": it.item_id, "economy": e,
            "pillar": it.pillar, "indicator": it.indicator_id, "level": it.level,
            "law": (it.law_names or [""])[0], "article": it.article,
            "section_key": k["section"] or "", "finding": it.finding,
            "contested": int(it.contested), "stage": stage,
            "output_stage": out_stage if has_run else "no_run", "basis": basis,
            "evidence": ev, "run_side": run_side,
            "matched_row": (f"{row['indicator']} | {row['raw_name'][:60]} | {row['raw_section']}"
                            if row else ""),
            "corpus_law_ids": ";".join(law_ids),
            "run_file": os.path.relpath(runs[e][0], ROOT_DIR) if runs.get(e) else "",
        })
    return out


# ─────────────────────────── summary ───────────────────────────
_SHORT = {"not_catalogued": "not_cat", "fetch_failed": "fetch", "not_split": "not_split",
          "not_shortlisted": "not_sl", "graded_away": "graded", "wrong_indicator": "wrong",
          "hit": "hit", UNRANKED: "unranked", UNFETCHED: "unfetched", UNKNOWN: "unknown"}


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
        view = load_corpus_view(e, {i.indicator_id for i in its}, not a.no_shortlist)
        if view is not None:
            link_gold_names(view, e, its)
        corpus[e] = view

    rows = ledger_rows(items, runs, corpus)
    summary = summarise(rows)

    ts = time.strftime("%Y%m%d-%H%M%S")
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    tag = f"{a.source}{'-' + '+'.join(splits) if splits else ''}"
    csv_path = out / f"stage_ledger_{tag}_{ts}.csv"
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["item_id"])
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
        render_markdown(summary), ""])
    md_path = out / f"stage_ledger_{tag}_{ts}.md"
    md_path.write_text(md, encoding="utf-8")

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    print(md)
    if a.detail:
        for r in rows:
            if r["stage"] != "hit":
                print(f"  {r['economy']} {r['indicator']} {r['stage']:<16} "
                      f"{r['law'][:50]} s.{r['article']}  [{r['evidence']}]")
    print(f"ledger: {csv_path}\nsummary: {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
