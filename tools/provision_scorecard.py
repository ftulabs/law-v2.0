"""Per-PROVISION scorecard against the panel's database. Four numbers, not one.

    python tools/provision_scorecard.py SG AU MY CN IN MN
    python tools/provision_scorecard.py MN --detail

"Indicators reached" is too coarse to act on: one lucky row anywhere inside an indicator
scores it, and an indicator with five cited provisions counts the same as one with a single
provision. This counts the provisions themselves, and splits our output four ways:

  HIT              the panel cites this provision, and we cite it under the same indicator
  WRONG INDICATOR  we cite the same law and article, but filed under a different indicator —
                   the document was found and read, the classification is what went wrong
  MISSING          the panel cites it and we do not cite it anywhere at all
  NEW              we cite a provision the panel does not — either a genuine find (the brief
                   says finding more than the panel is an explicit goal) or a false positive.
                   It is counted, never scored, because only a lawyer can tell those apart.

The split matters because the three failures need three different fixes. WRONG INDICATOR is the
grader or the indicator definition: the text arrived and was misread. NEW is a question for a
human — see tools/audit_rows.py, which asks a different model.

MISSING was described here as "discovery or fetch: the text never arrived", and that was WRONG:
measured on 2026-08-31 with tools/missing_ladder.py, 44 of the 68 missing provisions were
already in the corpus, extracted and citable. Only 10 were never catalogued or never fetched.
Run the ladder before acting on this column — it separates the five failures that "missing"
conflates, and they take five different fixes with very different costs.

A provision is matched on (law, article), where the law matches by name OR by document URL —
see tools/compare_to_key.url_keys for why the URL is needed: the panel names laws in English
and the portals publish them in Mongolian, Chinese and Thai.
"""
from __future__ import annotations

import csv
import glob
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.eval.ground_truth import _ABSENCE_RE, load_labels   # noqa: E402
from backend.eval.harness import label_section_key, section_key   # noqa: E402
from backend import run_reach                                             # noqa: E402
from backend.eval import law_identity as li               # noqa: E402
from backend.eval.law_identity import norm_name as _norm   # noqa: E402,F401 (tools import it)
from backend.schemas import is_absence_note             # noqa: E402
from tools.compare_to_key import IND, url_keys             # noqa: E402

ROOT_DIR = Path(__file__).resolve().parent.parent

# Names are compared through `law_identity` (the same rule tools/stage_ledger.py uses):
# non-ASCII digits folded, Buddhist-era years dropped, combining marks kept, an
# "English (native)" citation split into its two names, spaceless keys, and containment
# guarded by year, instrument kind, amending-vs-principal and coverage. Plain `linkage._norm`
# left the panel's "พ.ศ. 2562" and the portal's "พ.ศ. ๒๕๖๒" as two different names, so Thai
# rows citing the right Act at the right article scored MISSING; bare containment credited a
# row from "X Act" to the panel's "X Code of Practice" / "X Standard" / "Notification under X".


def key_provisions(econ: str) -> list[dict]:
    """One entry per (indicator, law, cited article) the panel accepted."""
    out = []
    for r in load_labels():
        if r.economy != econ or r.kind != "provision" or not r.sections:
            continue
        laws = [x for x in r.laws if len(x) > 4]
        names = li.name_keys(laws)
        # The act number, read from the RAW name before `_norm` strips the word "act".
        # Malaysia's "Services Tax Act (Act 807) 2018" is catalogued as "SERVICE TAX ACT 2018":
        # a plural and a year-versus-number apart, so containment fails in both directions, and
        # the panel cites a mirror so the URLs never meet. The number is the exact key —
        # `linkage.link_law` has always tried it first — and without it the Act read as never
        # discovered when it was in the catalogue all along.
        act_nos = li.act_numbers(r.laws)
        urls = set()
        for u in r.portal_urls + r.other_urls:
            urls |= url_keys(u)
        # CONTESTED: the justification contains an absence statement. Some of these are real
        # targets — "the PDPA prohibits the transfer … there is no other rule" cites a genuine
        # provision — and some are the panel documenting that the economy has NOTHING and
        # citing the nearest thing to explain what it has instead. Mongolia's P7-I4 row opens
        # "Mongolia does not mandate DPO or DPIA requirement" and then cites five articles
        # about BREACH NOTIFICATION; our grader refused all five, correctly, and the scorecard
        # counted five wrong-indicator failures against it.
        #
        # A regex cannot tell those apart and neither can I from the prose alone, so this is
        # FLAGGED, not decided: the scorecard reports with and without, and the difference is
        # the size of the judgement call rather than a number asserted over it.
        contested = bool(_ABSENCE_RE.search(r.impact or ""))
        for sec in r.sections:
            k = label_section_key(sec)
            if k:
                out.append({"indicator": r.indicator_id, "names": names, "urls": urls,
                            "act_nos": act_nos, "section": k, "contested": contested,
                            "label": f"{r.indicator_id} {laws[:1]} s.{sec}"})
    return out


def our_rows(path: str) -> list[dict]:
    out = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            law = (row.get("Law Name") or "").strip()
            if not law or "no evidence" in law.lower() or is_absence_note(row.get("Notes")):
                continue
            ind = (row.get("Indicator ID") or "").strip()
            acts = li.act_numbers([law])
            out.append({
                "indicator": IND.get(ind, ind),
                "name": _norm(law), "names": li.name_keys([law]), "raw_name": law,
                "act_no": next(iter(acts)) if acts else None,
                "urls": url_keys(row.get("Source URL") or ""),
                "section": section_key(row.get("Article/Section") or
                                       row.get("Article / Section") or ""),
                "raw_section": (row.get("Article/Section") or
                                row.get("Article / Section") or "").strip(),
            })
    return out


def _same_law(k: dict, r: dict) -> bool:
    if any(li.names_match(n, ours) for n in k["names"] for ours in r["names"]):
        return True
    # An act number is an exact identifier and beats every fuzzy name rule: two instruments
    # never share one within an economy, which is what the number is for.
    if r.get("act_no") and r["act_no"] in k.get("act_nos", ()):
        return True
    return bool(k["urls"] & r["urls"])


def _same_provision(ours: str | None, theirs: str) -> bool:
    """Does our citation cover the article the panel cited?

    Not string equality, and getting that wrong cost Mongolia most of its score. The panel
    cites a CLAUSE — "20.2" is clause 2 of article 20 — while the splitter cuts at article
    level and labels the provision "20". Compared literally, every clause citation in
    Mongolia, and every "s.11(3)" in Singapore, reads as a miss even though the provision
    containing it was found, exported and quoted verbatim.

    A parent covering a cited child is a HIT: the row carries the article's whole text, so
    the clause is in the snippet. A child under a cited parent is also a hit — we cited more
    precisely than the panel did. `harness.section_matches` already encodes this rule for the
    retrieval harness; this is the same rule on the export side.
    """
    if not ours:
        return False
    if ours == theirs:
        return True
    return ours.startswith(theirs + ".") or theirs.startswith(ours + ".")


def score(econ: str, path: str, detail: bool = False) -> dict:
    keys, rows = key_provisions(econ), our_rows(path)
    matched_rows: set[int] = set()
    hit, wrong, missing = [], [], []

    for k in keys:
        same_prov = [i for i, r in enumerate(rows)
                     if _same_law(k, r) and _same_provision(r["section"], k["section"])]
        right = [i for i in same_prov if rows[i]["indicator"] == k["indicator"]]
        if right:
            hit.append(k)
            matched_rows.update(right)
        elif same_prov:
            wrong.append((k, rows[same_prov[0]]["indicator"]))
            matched_rows.update(same_prov)
        else:
            missing.append(k)

    new = [r for i, r in enumerate(rows) if i not in matched_rows]
    firm = [k for k in keys if not k["contested"]]
    res = {"economy": econ, "key_provisions": len(keys), "hit": len(hit),
           "wrong_indicator": len(wrong), "missing": len(missing),
           "our_rows": len(rows), "new": len(new),
           "firm_key": len(firm),
           "firm_hit": sum(1 for k in hit if not k["contested"]),
           "firm_wrong": sum(1 for k, _ in wrong if not k["contested"]),
           "firm_missing": sum(1 for k in missing if not k["contested"])}
    if detail:
        res["_wrong"] = [(k["label"], got) for k, got in wrong]
        res["_missing"] = [k["label"] for k in missing]
    return res


#: Where an exported run may live. Override for a one-off with VERITRADE_RUN_DIRS
#: (os.pathsep-separated, searched in the order given).
#:
#: The default used to be a FIXED list of directories, and when a batch landed somewhere new
#: every tool kept reporting the previous run's numbers — and once those directories were
#: cleaned away, reported "no run found" for every economy. The default is now whatever
#: exists: every directory under outputs/ holding a `<EC>_P67_<ts>.csv`, newest batch first.
_TS = re.compile(r"_(\d{8}-\d{6})\.csv$")


def run_dirs() -> list[str]:
    env = [d for d in (os.environ.get("VERITRADE_RUN_DIRS") or "").split(os.pathsep) if d]
    if env:
        for d in env:
            run_reach.refuse_set_aside(d)
        return env
    newest_in: dict[str, str] = {}
    for f in glob.glob(str(ROOT_DIR / "outputs" / "**" / "*_P67_*.csv"), recursive=True):
        m = _TS.search(f)
        if m and not run_reach.is_set_aside(f):
            d = os.path.dirname(f)
            newest_in[d] = max(newest_in.get(d, ""), m.group(1))
    return sorted(newest_in, key=lambda d: newest_in[d], reverse=True)


def newest(econ: str) -> str | None:
    """The newest `<econ>_P67_<ts>.csv` in the first run directory that has one."""
    for d in run_dirs():
        hits = [h for h in glob.glob(os.path.join(d, f"{econ}_P67_*.csv")) if _TS.search(h)]
        if hits:
            return max(hits, key=lambda h: _TS.search(h).group(1))
    return None


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    detail = "--detail" in sys.argv
    econs = [e.upper() for e in (args or ["SG", "AU", "MY", "CN", "IN", "MN"])]
    print(f"{'ec':4} {'key':>4} {'HIT':>4} {'WRG':>4} {'MISS':>5} | "
          f"{'firm':>5} {'HIT':>4} {'WRG':>4} {'MISS':>5} | {'rows':>5} {'NEW':>5}  recall")
    for econ in econs:
        path = newest(econ)
        if not path:
            print(f"{econ:4} no run found")
            continue
        r = score(econ, path, detail)
        rec = r["firm_hit"] / r["firm_key"] if r["firm_key"] else 0
        print(f"{econ:4} {r['key_provisions']:>4} {r['hit']:>4} {r['wrong_indicator']:>4} "
              f"{r['missing']:>5} | {r['firm_key']:>5} {r['firm_hit']:>4} {r['firm_wrong']:>4} "
              f"{r['firm_missing']:>5} | {r['our_rows']:>5} {r['new']:>5}  {rec:.0%}")
        if detail:
            for lab, got in r.get("_wrong", []):
                print(f"     WRONG  {lab}  -> filed as {got}")
            for lab in r.get("_missing", []):
                print(f"     MISS   {lab}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
